"""The dispatch of the runs: the lane of each automation, the revalidations, the precheck and the hand-off.

Ported from the Orca's `automation-dispatch-request.ts`, `automation-launch-runner.ts`,
`automation-launch-steps.ts`, `automation-launch-gate.ts` and `automation-run-cancel.ts` (reference G 14 and
L 1). The `Dispatcher` is the `Launcher` of the scheduler: the scheduler writes the `pending` row and calls
`launch(run_id)` detached; everything up to the prompt being taken by the agent happens here.

Order of a launch, inside the lane of the automation (one queue per `automation_id`, released as soon as the
run is `dispatched`; nobody waits a whole turn in it):

1. read the run and the automation; the service stopped, or either one gone, ends it silently;
2. resolve the target (a `Refusal` before `dispatching` is a `skipped_unavailable`), write `dispatching`;
3. read again and compare the definition (all but `last_run_at`, `updated_at`, `next_run_at`) and the destination;
4. the precheck, only for a `scheduled` run, bounded by its timeout plus 15 s;
5. resolve once more (a bot paused during the precheck is a skip, not a failure);
6. `Runner.send` within 120 s. Past that, the gate is withdrawn and the run fails, unless the runner had already
   called `gate.accept()`: then the chat has the prompt and the run is `dispatched`.

Contract: `launch` does not raise once the prompt is taken. Before that, whatever goes wrong becomes a state written
on the run (a skip, `dispatch_failed`), even from `pending`. Only a cancellation (the service stopping) leaves through
an exception, and it writes nothing: the run stays as it is (`dispatching`, or `pending`) for the recovery of the
next start, as in the Orca. The deadlines run on `sleep` (injected, so the tests never wait), on a clock that does
not count the time the machine sleeps.
"""

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from claudio_maestro import db
from claudio_maestro.automations import events, precheck, store, texts
from claudio_maestro.automations.changes import Changes
from claudio_maestro.automations.scheduler import Launcher

logger = logging.getLogger(__name__)

# How long a chat has to take the prompt (reference L 1.3, `STRUCTURED_AGENT_SESSION_START_WAIT_MS`).
SEND_LIMIT_S = 120

CODE_BOTS_OFF = "botsOff"
CODE_BOT_PAUSED = "botPaused"
PAUSED_CODES = {CODE_BOTS_OFF, CODE_BOT_PAUSED}
CODE_AUTOMATION_CHANGED = "automationChanged"
CODE_DESTINATION_CHANGED = "destinationChanged"
# The codes of the failures this module writes (`automationRunFailure` of the Orca); the `seconds` ride in `error_params`.
CODE_PRECHECK_DID_NOT_EXIT = "precheckDidNotExit"
CODE_CHAT_DID_NOT_TAKE_RUN = "chatDidNotTakeRun"
CODE_RUN_CANCELLED = "runCancelled"
CODE_LAUNCH_WITHDRAWN = "launchWithdrawn"

# What a launch may find changed without it being a change of the definition (reference G 14.3).
_MOVING_COLUMNS = frozenset({"last_run_at", "updated_at", "next_run_at"})


@dataclass(frozen=True)
class Target:
    """Where a run goes: the validated folder and who owns it. Two targets are the same destination when equal."""

    cwd: Path
    kind: Literal["bot", "project"]
    bot_id: str | None = None
    project_id: int | None = None
    runs_in: str | None = None


@dataclass(frozen=True)
class Sent:
    """What `Runner.send` hands back once the chat took the prompt."""

    session_id: str
    message_id: str


class Refusal(Exception):
    """The run cannot start now (the bot is paused, its folder is gone, ...). Before `dispatching` it is a skip."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class LaunchWithdrawn(Exception):
    """The run already failed to start: whoever was still working on it must not send, post or start anything."""

    def __init__(self) -> None:
        super().__init__(texts.LAUNCH_WITHDRAWN)


class RunStillStarting(Exception):
    """`cancel` of a run that is `pending` or `dispatching` (reference G 14.5)."""

    def __init__(self) -> None:
        super().__init__(texts.RUN_STILL_STARTING)


class Runner(Protocol):
    """One for the bots and one for the projects (tasks 6 and 9)."""

    def resolve(self, automation: dict) -> Target:
        """The target the automation runs on now. Raises `Refusal`."""
        ...

    async def send(self, run: dict, automation: dict, target: Target, gate: "Gate") -> Sent:
        """Deliver the prompt; returning means the chat took it. A refusal that comes at once is an exception
        (`Refusal`, or whatever went wrong). Asks the gate (`gate.check()`) right before every step that has an
        effect, and calls `gate.accept(Sent(...))` the moment the chat took the prompt, so a slow tail after that
        does not fail the run."""
        ...


class Notices(Protocol):
    """What the owner hears (task 8). The same object ignores the automations of projects."""

    def refused(self, automation: dict, refusal: Refusal) -> None: ...

    def not_launched(self, automation: dict, run: dict | None = None) -> None:
        """A run that did not start. `run` is given only when the send failed before the chat took the prompt: its
        row as it was left (`dispatch_failed`, with its error), for the card "Não começou" the chat gets. Without it
        the owner is told and no card is left."""
        ...

    def could_not_finish(self, bot_id: str, automation: dict, session_id: str) -> None: ...


class Gate:
    """The door of a launch (reference L 1.3). It closes for good when the run stops waiting on this launch."""

    def __init__(self, still_waiting: Callable[[], bool]) -> None:
        self._still_waiting = still_waiting
        self._withdrawn = False
        self._accepted = False
        self._sent: Sent | None = None

    @property
    def accepted(self) -> bool:
        return self._accepted

    @property
    def withdrawn(self) -> bool:
        return self._withdrawn

    @property
    def sent(self) -> Sent | None:
        """What the runner reported with `accept`, if it did."""
        return self._sent

    def open(self) -> bool:
        """False, never raising, once the run stopped waiting on this launch."""
        if self._withdrawn:
            return False
        try:
            waiting = bool(self._still_waiting())
        except Exception:
            waiting = False
        if not waiting:
            self.withdraw()
        return waiting

    def check(self) -> None:
        if not self.open():
            raise LaunchWithdrawn

    def accept(self, sent: Sent | None = None) -> None:
        """The chat took the prompt: from now on a deadline that runs out does not fail the run."""
        if self._withdrawn or self._accepted:
            return
        self._accepted = True
        self._sent = sent

    def withdraw(self) -> None:
        self._withdrawn = True


class _Gone(Exception):
    """The automation was removed under a launch: it ends without a trace."""


class _ResolveFailed(Exception):
    """Where the run goes could not be worked out (something broke, it is no refusal): the owner is told, with no card
    (reference L 5.3), because the run never reached a chat to leave one in."""

    def __init__(self, error: Exception) -> None:
        super().__init__(str(error))
        self.error = error


@dataclass
class _Lane:
    lock: asyncio.Lock
    users: int = 0


@dataclass
class _Flight:
    """What one launch has in hand, for the paths that close it (a failure, the service stopping)."""

    run_id: str
    automation: dict
    gate: Gate | None = None
    dispatched: bool = False


def _definition(automation: dict) -> dict:
    return {key: value for key, value in automation.items() if key not in _MOVING_COLUMNS}


def _describe(error: BaseException) -> str:
    return str(error) or type(error).__name__


class Dispatcher(Launcher):
    def __init__(
        self,
        db_path: Path,
        *,
        bot_runner: Runner,
        project_runner: Runner,
        notices: Notices,
        clock: Callable[[], float],
        sleep: Callable[[float], Awaitable[None]] | None = None,
        changes: Changes | None = None,
    ) -> None:
        self._db_path = db_path
        # Tells the screens the run moved (right after each write of its status).
        self._changes = changes or Changes()
        self._bot_runner = bot_runner
        self._project_runner = project_runner
        self._notices = notices
        self._clock = clock
        self._sleep = sleep or asyncio.sleep
        self._closed = False
        self._lanes: dict[str, _Lane] = {}
        self._launches: set[asyncio.Task] = set()
        # The precheck and the send run as tasks of their own: a deadline abandons them, it does not wait for them.
        self._children: set[asyncio.Task] = set()

    # --- the lane -----------------------------------------------------------------------------------

    @contextlib.asynccontextmanager
    async def _lane(self, key: str) -> AsyncIterator[None]:
        lane = self._lanes.get(key)
        if lane is None:
            lane = self._lanes[key] = _Lane(asyncio.Lock())
        lane.users += 1
        try:
            async with lane.lock:  # FIFO: the runs of one automation start in the order they came
                yield
        finally:
            lane.users -= 1
            if lane.users == 0 and self._lanes.get(key) is lane:
                del self._lanes[key]

    # --- launch ---------------------------------------------------------------------------------------

    async def launch(self, run_id: str) -> None:
        """Whoever calls it must run it in a task of its own (the scheduler does): `aclose` cancels the task that is
        registered here, so it would cancel the caller too."""
        if self._closed:
            logger.info("[automations] %s (run %s)", texts.SERVICE_STOPPED, run_id)
            return
        task = asyncio.current_task()
        if task is not None:
            self._launches.add(task)
        try:
            seen = self._read(run_id)
            if seen is None:
                return
            async with self._lane(seen[0]["id"]):
                await self._launch_in_lane(run_id)
        finally:
            if task is not None:
                self._launches.discard(task)

    async def _launch_in_lane(self, run_id: str) -> None:
        seen = self._read(run_id)  # the run may have changed while it waited for its turn
        if seen is None:
            return
        automation, run = seen
        if run["status"] != "pending":
            return
        event = run.get("event") or {}
        if run["trigger"] == "event" and event.get("source") == "github":
            # The run may have waited behind another launch, or survived a
            # restart, before the first read of the automation in this lane.
            rules = {rule["id"]: rule for rule in automation["on_rules"] or ()}
            if not automation["enabled"] or automation["cancelled_wait_at"] is not None or any(
                item.get("triggerId") not in rules or not events.matches(rules[item["triggerId"]], item)
                for item in event.get("batch") or [event]
            ):
                self._skip(run_id, automation, Refusal(CODE_AUTOMATION_CHANGED, texts.AUTOMATION_CHANGED))
                return
        flight = _Flight(run_id, automation)
        try:
            await self._steps(flight, run)
        except _Gone:
            logger.info("[automations] %s (run %s)", texts.AUTOMATION_REMOVED, run_id)
        except _ResolveFailed as failed:
            logger.error("[automations] the target of run %s could not be resolved", run_id, exc_info=failed.error)
            if flight.gate is not None:
                flight.gate.withdraw()
            self._fail(flight, _describe(failed.error), notify=True)
        except Exception as error:
            if flight.dispatched:
                logger.exception("[automations] run %s failed after it was dispatched", run_id)
                return
            logger.exception("[automations] the launch of run %s failed", run_id)
            if flight.gate is not None:
                flight.gate.withdraw()
            self._fail(flight, _describe(error))  # from `pending` too: a run left there would hold the queue

    async def _steps(self, flight: _Flight, run: dict) -> None:
        run_id, automation = flight.run_id, flight.automation
        # 1. The first look: a refusal here is a skip.
        try:
            _, expected = self._revalidate(automation, None)
        except Refusal as refusal:
            self._skip(run_id, automation, refusal)
            return
        # 2. Claim the run, then look again at everything the claim could have outlived.
        if not self._claim(run_id):
            return
        seen = self._read(run_id)
        if seen is None or seen[1]["status"] != "dispatching":
            return
        run = seen[1]
        flight.gate = gate = Gate(lambda: flight.dispatched or self._is_dispatching(run_id))
        try:
            current, target = self._revalidate(automation, expected)
        except Refusal as refusal:
            self._skip(run_id, automation, refusal)
            return
        # 3. The precheck (only a scheduled run has one).
        result = None
        spec = current["precheck"]
        if run["trigger"] == "scheduled" and spec:
            limit = spec["timeoutSeconds"] + precheck.EXIT_MARGIN_S
            probe = self._spawn(precheck.run(spec, cwd=target.cwd, clock=self._clock))
            try:
                in_time = await self._within(probe, limit)
            except BaseException:
                probe.cancel()  # kills the process group (`precheck.run` does it on cancellation)
                raise
            if not in_time:
                gate.withdraw()
                probe.cancel()
                await asyncio.gather(probe, return_exceptions=True)
                seconds = round(limit)
                self._fail(
                    flight, texts.PRECHECK_DID_NOT_EXIT.format(seconds=seconds), code=CODE_PRECHECK_DID_NOT_EXIT,
                    params={"seconds": str(seconds)}, notify=True,
                )
                return
            result = probe.result()
            if not precheck.passed(result):
                self._transition(run_id, {
                    "status": "skipped_precheck", "precheck_result": result, "error": precheck.failure_text(result),
                })
                return
        # 4. The last look: a bot paused during the precheck skips the run instead of failing it.
        seen = self._read(run_id)
        if seen is None:
            return
        if seen[1]["status"] != "dispatching":
            logger.info("[automations] %s (run %s)", texts.RUN_CHANGED, run_id)
            return
        run = seen[1]
        try:
            current, target = self._revalidate(automation, expected)
        except Refusal as refusal:
            if automation["bot_id"]:
                self._skip(run_id, automation, refusal)
            else:  # the Orca: only a bot's refusal at this point is a skip (`automation-dispatch-request.ts:216-225`)
                gate.withdraw()
                self._fail(flight, refusal.message, code=refusal.code)
            return
        # 5. The hand-off.
        dispatched_at = int(self._clock())
        sending = self._spawn(self._runner_for(current).send(run, current, target, gate))
        try:
            in_time = await self._within(sending, SEND_LIMIT_S)
        except BaseException:
            if not gate.accepted:
                gate.withdraw()
                sending.cancel()
            raise
        landed: Sent | None
        if in_time:
            try:
                landed = sending.result()
            except asyncio.CancelledError:
                raise  # the service is stopping and cancelled the send: the run stays as it is
            except Exception as error:
                # Any error of the send before the chat took the prompt tells the owner, with the card (reference
                # L 5.3): a refusal, a chat that is gone, a failure of the disk. A withdrawn launch does not: the
                # path that withdrew it (the deadline) tells already.
                refused = not gate.accepted and not isinstance(error, LaunchWithdrawn)
                gate.withdraw()
                code = CODE_LAUNCH_WITHDRAWN if isinstance(error, LaunchWithdrawn) else getattr(error, "code", None)
                if refused and run["trigger"] == "event" and isinstance(error, Refusal) and code in PAUSED_CODES:
                    self._skip(run_id, automation, error)
                    return
                self._fail(flight, _describe(error), code=code, notify=refused, card=refused)
                return
        elif gate.accepted:
            # The chat has the prompt; only what the runner still does after that is slow. It ends on its own, and
            # the ids it ends with are recorded then.
            landed = gate.sent
            sending.add_done_callback(lambda finished: self._late_settle(run_id, finished))
        else:
            gate.withdraw()
            sending.add_done_callback(self._swallow)
            self._fail(
                flight, texts.CHAT_DID_NOT_TAKE_RUN.format(seconds=SEND_LIMIT_S), code=CODE_CHAT_DID_NOT_TAKE_RUN,
                params={"seconds": str(SEND_LIMIT_S)}, notify=True,
            )
            return
        fields = {
            "status": "dispatched", "dispatched_at": dispatched_at, "error": None,
            "session_id": landed.session_id if landed else None, "message_id": landed.message_id if landed else None,
        }
        if result is not None:
            fields["precheck_result"] = result
        if self._transition(run_id, fields):
            flight.dispatched = True

    # --- the steps ------------------------------------------------------------------------------------

    def _runner_for(self, automation: dict) -> Runner:
        return self._bot_runner if automation["bot_id"] else self._project_runner

    def _revalidate(self, expected_automation: dict, expected_target: Target | None) -> tuple[dict, Target]:
        """The automation as it is now and where it runs now; a `Refusal` when either changed or is refused."""
        with closing(db.connect(self._db_path)) as conn:
            current = store.get_automation(conn, expected_automation["id"])
        if current is None:
            raise _Gone
        if _definition(current) != _definition(expected_automation):
            raise Refusal(CODE_AUTOMATION_CHANGED, texts.AUTOMATION_CHANGED)
        try:
            target = self._runner_for(current).resolve(current)
        except Refusal:
            raise
        except Exception as error:
            raise _ResolveFailed(error) from error
        if expected_target is not None and target != expected_target:
            raise Refusal(CODE_DESTINATION_CHANGED, texts.DESTINATION_CHANGED)
        return current, target

    def _read(self, run_id: str) -> tuple[dict, dict] | None:
        """`(automation, run)`, or None (and nothing to do) when the service stopped or either one is gone."""
        if self._closed:
            logger.info("[automations] %s (run %s)", texts.SERVICE_STOPPED, run_id)
            return None
        with closing(db.connect(self._db_path)) as conn:
            run = store.get_run(conn, run_id)
            automation = None if run is None else store.get_automation(conn, run["automation_id"])
        if run is None or automation is None:
            logger.info("[automations] %s (run %s)", texts.AUTOMATION_REMOVED, run_id)
            return None
        return automation, run

    def _is_dispatching(self, run_id: str) -> bool:
        if self._closed:
            return False
        with closing(db.connect(self._db_path)) as conn:
            run = store.get_run(conn, run_id)
        return run is not None and run["status"] == "dispatching"

    def _claim(self, run_id: str) -> bool:
        """`pending` to `dispatching`, once: False when the run is no longer there to claim."""
        now = int(self._clock())
        with closing(db.connect(self._db_path)) as conn, db.transaction(conn):
            run = store.get_run(conn, run_id)
            if run is None or run["status"] != "pending":
                return False
            store.update_run(conn, run_id, {"status": "dispatching", "started_at": now, "error": None}, now=now)
        self._changes.notify()
        return True

    def _transition(self, run_id: str, fields: dict, *, from_pending: bool = False) -> bool:
        """Write `fields` only while the run is still `dispatching` (a settled run stays settled). A failure may
        also come from `pending`: an error before the claim must not leave the row there."""
        now = int(self._clock())
        allowed = ("dispatching", "pending") if from_pending else ("dispatching",)
        with closing(db.connect(self._db_path)) as conn, db.transaction(conn):
            run = store.get_run(conn, run_id)
            if run is None or run["status"] not in allowed:
                return False
            if run["started_at"] is None:
                fields = {**fields, "started_at": now}
            store.update_run(conn, run_id, fields, now=now)
        self._changes.notify()
        return True

    def _skip(self, run_id: str, automation: dict, refusal: Refusal) -> None:
        """A refusal is a `skipped_unavailable`, folded into the last row when it repeats it; the owner hears of it
        only when it did not fold (reference G 14.3, 13.4)."""
        now = int(self._clock())
        fields = {"status": "skipped_unavailable", "error": refusal.message, "error_code": refusal.code, "now": now}
        with closing(db.connect(self._db_path)) as conn, db.transaction(conn):
            run = store.get_run(conn, run_id)
            if run is None or run["status"] in store.FINAL_STATUSES:
                return
            if run["trigger"] == "event" and (refusal.code in PAUSED_CODES or refusal.code == CODE_AUTOMATION_CHANGED):
                # A pause or edit can race the launch. Readmit every item under
                # the same lock so the engine can filter out only removed rules.
                store.requeue_event(conn, run)
            if run["trigger"] == "scheduled" and automation["once"] is not None:
                # The deadline of a wait: a refusal frees its occurrence and the wait keeps waiting.
                _, folded = store.skip_run_freeing_occurrence(conn, run_id, automation, **fields)
            else:
                _, folded = store.skip_run_folding_repeat(conn, run_id, automation, **fields)
        self._changes.notify()
        if not folded:
            self._notify(self._notices.refused, automation, refusal)

    def _fail(
        self, flight: _Flight, message: str, *, code: str | None = None, params: dict | None = None,
        notify: bool = False, card: bool = False,
    ) -> None:
        """`dispatch_failed` while the run still waited on this launch (`pending` included). The owner hears it only
        when `notify` (a step that ran out of time, a chat that refused at once), and only if the write applied.
        The card "Não começou" is left only when the send itself failed before the chat took the prompt (`card`:
        a refusal, a chat that is gone); a step that ran out of time gives the notice alone (reference L 5.4, 5.7)."""
        fields: dict = {"status": "dispatch_failed", "error": message}
        if code is not None:
            fields.update(error_code=code, error_params=params)
        if self._transition(flight.run_id, fields, from_pending=True) and notify:
            self._notify(
                self._notices.not_launched, flight.automation, self._failed_row(flight.run_id) if card else None,
            )

    def _failed_row(self, run_id: str) -> dict | None:
        try:
            with closing(db.connect(self._db_path)) as conn:
                return store.get_run(conn, run_id)
        except Exception:
            logger.exception("[automations] could not read the failed run %s", run_id)
            return None

    def _late_settle(self, run_id: str, finished: asyncio.Task) -> None:
        """The send that outlived its deadline after the chat took the prompt: record the ids it ended with."""
        try:
            if finished.cancelled():
                return
            error = finished.exception()
            if error is not None:
                logger.warning("[automations] the send of run %s ended with an error after it was accepted: %s", run_id, error)
                return
            sent = finished.result()
            with closing(db.connect(self._db_path)) as conn, db.transaction(conn):
                run = store.get_run(conn, run_id)
                recorded = run is not None and run["status"] == "dispatched" and run["session_id"] is None
                if recorded:
                    store.update_run(
                        conn, run_id, {"session_id": sent.session_id, "message_id": sent.message_id},
                        now=int(self._clock()),
                    )
            if recorded:
                self._changes.notify()
        except Exception:
            logger.exception("[automations] could not record the end of the send of run %s", run_id)

    @staticmethod
    def _swallow(finished: asyncio.Task) -> None:
        """The send of a run that already failed: its end (a withdrawal, as a rule) changes nothing."""
        if finished.cancelled():
            return
        error = finished.exception()
        if error is not None and not isinstance(error, LaunchWithdrawn):
            logger.warning("[automations] a send that outlived its run ended with an error: %s", error)

    def _notify(self, notice: Callable, *args) -> None:
        try:
            notice(*args)
        except Exception:
            logger.exception("[automations] a notice to the owner failed")

    # --- tasks and deadlines ------------------------------------------------------------------------------

    def _spawn(self, coroutine: Coroutine) -> asyncio.Task:
        task = asyncio.get_running_loop().create_task(coroutine)
        self._children.add(task)
        task.add_done_callback(self._children.discard)
        return task

    async def _within(self, task: asyncio.Task, limit_s: float) -> bool:
        """Wait for `task` at most `limit_s`; True when it finished. It is never cancelled here."""
        timer = asyncio.ensure_future(self._sleep(limit_s))
        try:
            await asyncio.wait({task, timer}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            timer.cancel()
        return task.done()

    # --- cancel and close ---------------------------------------------------------------------------------

    async def cancel(self, automation_id: str, run_id: str) -> dict:
        """Cancel a run that has started (reference G 14.5): `dispatch_failed` with `RUN_CANCELLED`. The agent keeps
        working; only the watching ends. A final run comes back as it is; one still starting is refused."""
        now = int(self._clock())
        with closing(db.connect(self._db_path)) as conn, db.transaction(conn):
            run = store.get_run(conn, run_id)
            if run is None or run["automation_id"] != automation_id:
                raise store.RunNotFound(run_id)
            if run["status"] in ("pending", "dispatching"):
                raise RunStillStarting
            if run["status"] in store.FINAL_STATUSES:
                return run
            return store.update_run(
                conn, run_id, {"status": "dispatch_failed", "error": texts.RUN_CANCELLED, "error_code": CODE_RUN_CANCELLED},
                now=now,
            )

    async def aclose(self) -> None:
        """Stop: the launches that have not happened are cancelled and the tasks are awaited. Nothing is written
        and nobody is told: a run stays as it is (`pending` or `dispatching`) for the recovery of the next start."""
        self._closed = True
        launches = list(self._launches)
        for task in launches:
            task.cancel()
        await asyncio.gather(*launches, return_exceptions=True)
        children = list(self._children)
        for task in children:
            task.cancel()
        await asyncio.gather(*children, return_exceptions=True)
