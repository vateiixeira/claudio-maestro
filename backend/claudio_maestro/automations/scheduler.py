"""The scheduler of the automations: the tick, the pass, the missed-run grace, the waits and the start-up.

Ported from the Orca's `automation-service.ts`, `automation-due-runs.ts`, `automation-trigger-runs.ts`,
`dispatch-refusal.ts`, `automation-wake-settle.ts` and `automation-restart-catch-up.ts` (reference G 5 to 8
and 14.2). The scheduler only decides *when* and writes the row of the run (`pending`); the `Launcher` of
dispatch does the rest (lane, revalidation, precheck, delivery) and is called detached, so a slow launch never
holds the tick (reference G 5.2: the schedule advances before the launch is waited for).

Clocks. `clock()` is the wall clock in ms since the epoch; `monotonic()` is a monotonic clock in **seconds**
(`time.monotonic`). Neither is ever slept on in the tests: the loop sleeps through the `sleep` it is given.

A pass reads and writes through its own connection (`db_path`), one per pass, so nothing is shared with the
request threads.
"""

import asyncio
import logging
import sqlite3
from collections.abc import Awaitable, Callable, Coroutine
from contextlib import closing
from pathlib import Path
from typing import Protocol

from claudio_maestro import db
from claudio_maestro.automations import schedule, store, texts, waits
from claudio_maestro.automations.changes import Changes

logger = logging.getLogger(__name__)

TICK_S = 60
HEARTBEAT_S = 20
# One tick to reach the occurrence and one of slack: a run may start this late past its grace.
LATE_START_TOLERANCE_MS = 2 * 60 * 1000
# A gap this long between the wall clock and the monotonic one is the machine having slept.
SLEEP_GAP_MS = 60 * 1000
# After waking, scheduled runs wait this long, so a dark wake never starts one the next sleep would freeze.
WAKE_SETTLE_S = 2 * 60

CODE_MISSED = "missedGraceWindow"
CODE_QUEUED = "earlierRunQueued"
CODE_UNEVALUABLE = "unevaluableSchedule"


class Launcher(Protocol):
    """Dispatch (task 5): takes the `pending` run, revalidates it and starts it. Called detached.

    Contract: `launch` does not raise once it has accepted the run (moved it out of `pending`); whatever goes
    wrong after that it records on the run itself. An exception therefore means the run never started, and the
    scheduler fails it (`dispatch_failed`) if it is still `pending` or `dispatching`.
    """

    async def launch(self, run_id: str) -> None: ...


class WaitEnds(Protocol):
    """The two ends of a wait besides its run (task 8): the card and the `wait_ended` of the linked items.

    The scheduler deletes the automation right after either call returns.
    """

    def expired(self, automation: dict) -> None: ...

    def finished(self, automation: dict, run: dict) -> None: ...


class _Edited(Exception):
    """The automation's `next_run_at` is not the one the pass read (see `Scheduler._advance`)."""


class Scheduler:
    def __init__(
        self,
        db_path: Path,
        *,
        launcher: Launcher,
        wait_ends: WaitEnds,
        clock: Callable[[], float],
        monotonic: Callable[[], float],
        recovery: Callable[[], Awaitable[None]] | None = None,
        sweeper: Callable[[int], Awaitable[None]] | None = None,
        refusal: Callable[[dict], tuple[str, str] | None] | None = None,
        changes: Changes | None = None,
        tick_s: float = TICK_S,
        heartbeat_s: float = HEARTBEAT_S,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self._db_path = db_path
        self._launcher = launcher
        self._wait_ends = wait_ends
        self._clock = clock
        self._monotonic = monotonic
        self._recovery = recovery
        # Called at the end of every pass with its `now` (ms): the runs that nobody finished are closed here (6 h).
        self._sweeper = sweeper
        # (error_code, text) when the automation cannot start a run now (its bot is paused or gone, ...), asked
        # before the row is made (reference G 6.3, `describeRefusal`). The scheduler only uses the text, to fold a
        # refusal that repeats the last row; the first one goes to the launcher, which records it and tells the owner.
        self._refusal = refusal
        # Tells the screens a run changed: what a pass writes is told once, when the pass ends.
        self._changes = changes or Changes()
        self._tick_s = tick_s
        self._heartbeat_s = heartbeat_s
        self._sleep = sleep or asyncio.sleep
        self._started = False
        self._stopped = False
        # The coalescing runner (reference G 6.2): one pass at a time, one more kept behind it.
        self._passing = False
        self._queued: tuple[int, int] | None = None
        self._queued_done: asyncio.Future[None] | None = None
        # The detached launches, and the runs they carry (a row still `pending` may be in flight).
        self._tasks: set[asyncio.Task] = set()
        self._launching: set[str] = set()
        # The wake gate: the last reading of both clocks, when the settle wait ends, since when passes are held.
        self._sample: tuple[float, float] | None = None
        self._settle_until: float | None = None
        self._held_since: float | None = None

    # --- the loop ---------------------------------------------------------------------------------

    async def run(self) -> None:
        """Start up, then pass once at once and again at every tick, until `stop()` or cancellation."""
        try:
            await self.start()
            wall, mono = self._clock(), self._monotonic()
            self._observe(wall, mono)
            self._tick(wall, mono)
            next_tick = mono + self._tick_s
            while not self._stopped:
                await self._sleep(min(self._heartbeat_s, max(0.0, next_tick - self._monotonic())))
                if self._stopped:
                    break
                wall, mono = self._clock(), self._monotonic()
                if mono >= next_tick:
                    next_tick += self._tick_s
                    if next_tick <= mono:  # a long stall never replays the ticks it missed
                        next_tick = mono + self._tick_s
                    self._tick(wall, mono)
                else:
                    self._observe(wall, mono)  # a heartbeat: it sees a sleep even between two ticks
        finally:
            self.stop()

    def stop(self) -> None:
        self._stopped = True
        for task in list(self._tasks):
            task.cancel()

    async def aclose(self) -> None:
        """Stop, and wait for the passes and launches in flight to end."""
        self.stop()
        await asyncio.gather(*list(self._tasks), return_exceptions=True)

    def _tick(self, wall: float, mono: float) -> None:
        admitted, credit_ms = self.awake_gate(wall, mono)
        if admitted:
            self._spawn(self.pass_once(int(wall), credit_ms=credit_ms))

    # --- the wake gate (SPEC 3, decision 10) --------------------------------------------------------

    def _observe(self, now_wall: float, now_mono: float) -> None:
        if self._sample is not None:
            wall_s, mono_s = self._sample
            if (now_wall - wall_s) - (now_mono - mono_s) * 1000 >= SLEEP_GAP_MS:
                # The monotonic clock does not run while the machine sleeps: the wall clock alone shows it.
                self._settle_until = now_mono + WAKE_SETTLE_S
        self._sample = (now_wall, now_mono)

    def awake_gate(self, now_wall: float, now_mono: float) -> tuple[bool, int]:
        """Whether a pass may start now, and the ms of waiting to credit to the grace of that pass.

        After a sleep the passes are held for 2 minutes. The first one admitted is credited with the wait since
        the first one held, at most the settle wait plus one tick (3 minutes): that wait is not lateness.
        """
        self._observe(now_wall, now_mono)
        if self._settle_until is not None and now_mono < self._settle_until:
            if self._held_since is None:
                self._held_since = now_wall
            return False, 0
        credit = 0
        if self._held_since is not None:
            cap = WAKE_SETTLE_S * 1000 + self._tick_s * 1000
            credit = int(max(0.0, min(now_wall - self._held_since, cap)))
        self._settle_until = None
        self._held_since = None
        return True, credit

    # --- the pass ---------------------------------------------------------------------------------

    async def pass_once(self, now: int, *, credit_ms: int = 0) -> None:
        """One pass at `now` (ms). Passes are serial: one asked for during a pass waits for it and keeps only
        the newest `now` (reference G 6.2), so a pass longer than the tick catches up once, never twice."""
        if self._passing:
            queued = self._queued
            self._queued = (now, max(credit_ms, queued[1]) if queued else credit_ms)
            if self._queued_done is None:
                self._queued_done = asyncio.get_running_loop().create_future()
            await asyncio.shield(self._queued_done)
            return
        self._passing = True
        try:
            await self._guarded_pass(now, credit_ms)
            while self._queued is not None and not self._stopped:
                (now, credit_ms), done = self._queued, self._queued_done
                self._queued = self._queued_done = None
                try:
                    await self._guarded_pass(now, credit_ms)
                finally:
                    if done is not None and not done.done():
                        done.set_result(None)
        finally:
            self._passing = False
            if self._queued_done is not None and not self._queued_done.done():
                self._queued_done.cancel()
            self._queued = self._queued_done = None

    async def _guarded_pass(self, now: int, credit_ms: int) -> None:
        if self._stopped:
            return
        try:
            # The sweeper is inside the hold: what it closes (the 6 h of several runs) is told with the rest, once.
            with self._changes.holding():
                with closing(db.connect(self._db_path)) as conn:
                    for listed in store.list_automations(conn):
                        if self._stopped:
                            break
                        try:
                            await self._evaluate(conn, listed["id"], now, credit_ms)
                        except asyncio.CancelledError:
                            raise
                        except sqlite3.OperationalError:
                            # The database, not the schedule (a lock that outlasted the busy timeout, say): nothing is
                            # given up; the next pass looks at this automation again.
                            logger.exception("[automations] the database failed while evaluating automation %s", listed["id"])
                        except Exception as error:
                            self._record_unevaluable(conn, listed["id"], now, error)
                        await asyncio.sleep(0)  # a long list never holds the loop
                if self._sweeper is not None and not self._stopped:
                    await self._sweeper(now)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("[automations] scheduler pass failed")

    async def _evaluate(self, conn, automation_id: str, now: int, credit_ms: int) -> None:
        automation = store.get_automation(conn, automation_id)
        if automation is None:
            return
        try:
            if automation["once"] is not None:
                self._wait(conn, automation, now)
            else:
                self._recurring(conn, automation, now, credit_ms)
        except _Edited:
            logger.info("[automations] automation %s changed during the pass; the next pass reads it again", automation_id)

    # --- a recurring automation (reference G 6.3) ---------------------------------------------------

    def _recurring(self, conn, automation: dict, now: int, credit_ms: int) -> None:
        if not automation["enabled"] or not automation["rrule"] or not schedule.has_schedule(automation["dtstart"]):
            return  # paused, or it starts on events only: its `next_run_at` is not read
        due = automation["next_run_at"]
        if due is None:
            # Never computed (a row written by hand): compute it and wait for the next occurrence.
            following = self._following(automation, now)
            if following is None:
                self._record_unevaluable(conn, automation["id"], now, "no next occurrence")
            else:
                self._advance(conn, automation, following, now)
            return
        if due > now:
            return
        # Both are read before anything is written: an automation this build cannot read changes nothing,
        # and its `next_run_at` stays (reference G 5.2) so the tick tries again once it is repaired.
        scheduled_for = schedule.latest_at_or_before(
            automation["rrule"], automation["dtstart"], automation["timezone"], now
        )
        following = self._following(automation, now)
        if following is None:
            self._record_unevaluable(conn, automation["id"], now, "no next occurrence")
            return
        if scheduled_for is None:
            self._advance(conn, automation, following, now)  # nothing to run yet (reference G 6.3, step 1)
            return
        runs = store.runs_page(conn, automation_id=automation["id"])[0]
        same = _occurrence(runs, scheduled_for)
        if same is not None and self._in_flight(same):
            # This occurrence is already running (a pass that did not advance the schedule, or a restart).
            self._advance(conn, automation, following, now)
            return
        if missed_beyond_grace(automation, scheduled_for, now, credit_ms):
            with db.transaction(conn):
                self._record_missed(conn, automation, scheduled_for, now)
                self._advance(conn, automation, following, now)
            self._changes.notify()
            return
        # A refusal that repeats the last row folds into it (reference G 6.3, step 3). The first one makes the
        # row and launches: the launcher refuses it, writes the skip and tells the owner, once.
        message = self._refused(automation)
        if message is not None:
            with db.transaction(conn):
                repeated = store.repeat_skip(
                    conn, automation, trigger="scheduled", error=message, scheduled_for=scheduled_for, now=now,
                )
                if repeated is not None:
                    self._advance(conn, automation, following, now)
            if repeated is not None:
                self._changes.notify()
                return
        if _queued_behind(runs, scheduled_for):
            with db.transaction(conn):
                store.fold_or_create_skip(
                    conn, automation, trigger="scheduled", status="skipped_unavailable",
                    error=texts.EARLIER_RUN_QUEUED, error_code=CODE_QUEUED, scheduled_for=scheduled_for, now=now,
                )
                self._advance(conn, automation, following, now)
            self._changes.notify()
            return
        with db.transaction(conn):
            run, _created = store.create_run(conn, automation, trigger="scheduled", scheduled_for=scheduled_for, now=now)
            self._advance(conn, automation, following, now)
        self._changes.notify()
        if run["status"] == "pending":  # the same occurrence found `pending` is reused: the start-up held it
            self._spawn_launch(run["id"])

    def _refused(self, automation: dict) -> str | None:
        """The text of the refusal when the automation cannot start a run now, else None."""
        refusal = self._refusal(automation) if self._refusal is not None else None
        return None if refusal is None else refusal[1]

    @staticmethod
    def _following(automation: dict, now: int) -> int | None:
        return schedule.next_after(automation["rrule"], automation["dtstart"], automation["timezone"], now)

    @staticmethod
    def _advance(conn, automation: dict, following: int, now: int) -> None:
        """Move the schedule on from the `next_run_at` the pass read. Raises `_Edited` when it is not that any more
        (an edit, or a delete, got there first): the evaluation is dropped, a transaction around it rolls back."""
        if not store.advance_next_run(conn, automation["id"], automation["next_run_at"], following):
            raise _Edited(automation["id"])

    def _in_flight(self, run: dict) -> bool:
        """A row that must not be skipped or rewritten: it is running, or a launch of this process carries it."""
        return run["status"] in ("dispatching", "dispatched") or run["id"] in self._launching

    def _record_missed(self, conn, automation: dict, scheduled_for: int, now: int) -> None:
        """One `skipped_missed` row per missed occurrence (they fold only for events, reference G 7)."""
        run, _created = store.create_run(conn, automation, trigger="scheduled", scheduled_for=scheduled_for, now=now)
        if run["status"] == "pending" and not self._in_flight(run):
            store.update_run(
                conn, run["id"],
                {"status": "skipped_missed", "error": texts.MISSED_GRACE_WINDOW, "error_code": CODE_MISSED}, now=now,
            )

    def _record_unevaluable(self, conn, automation_id: str, now: int, error: object) -> None:
        """A skip folded into the last row, written for an automation that still exists; never raises."""
        try:
            automation = store.get_automation(conn, automation_id)
            if automation is None:
                return
            logger.error("[automations] failed to evaluate automation %s: %s", automation_id, error)
            if automation["once"] is not None:
                # A wait's skip must not take the occurrence of its deadline run.
                store.skip_run_freeing_occurrence(
                    conn, None, automation, status="skipped_unavailable", error=texts.UNEVALUABLE_SCHEDULE,
                    error_code=CODE_UNEVALUABLE, now=now,
                )
                self._changes.notify()
                return
            scheduled_for = automation["next_run_at"] if automation["next_run_at"] is not None else now
            runs = store.runs_page(conn, automation_id=automation_id)[0]
            same = _occurrence(runs, scheduled_for)
            if same is not None and self._in_flight(same):
                return  # a skip written on it would end a run that is alive
            store.fold_or_create_skip(
                conn, automation, trigger="scheduled", status="skipped_unavailable",
                error=texts.UNEVALUABLE_SCHEDULE, error_code=CODE_UNEVALUABLE, scheduled_for=scheduled_for, now=now,
            )
            self._changes.notify()
        except Exception:
            logger.exception("[automations] failed to record the unevaluable automation %s", automation_id)

    # --- a wait (reference G 8.3, 8.4) --------------------------------------------------------------

    def _wait(self, conn, automation: dict, now: int) -> None:
        runs = store.runs_page(conn, automation_id=automation["id"])[0]
        if waits.run_finished(runs):
            # Its one run ended, however it ended (even a paused wait goes): the card, then the automation.
            ended = next(run for run in runs if run["trigger"] != "manual" and not run["status"].startswith("skipped_"))
            self._wait_ends.finished(automation, ended)
            store.delete_automation(conn, automation["id"])
            self._changes.notify()
            return
        due = waits.due_at(automation)
        if not automation["enabled"] or due is None or due > now or waits.claimed(runs):
            return  # paused never fires; a run now does not spend it; an event or the deadline got there first
        by = automation["once"].get("by")
        if by is None:
            self._wait_ends.expired(automation)
            store.delete_automation(conn, automation["id"])
            self._changes.notify()
            return
        # A refusal that repeats the last row folds into it and the wait keeps waiting; the first one makes the run
        # and launches, so the launcher refuses it, frees the occurrence of the deadline and tells the owner.
        message = self._refused(automation)
        if message is not None:
            with db.transaction(conn):
                repeated = store.repeat_skip(
                    conn, automation, trigger="scheduled", error=message, scheduled_for=None, now=now,
                )
            if repeated is not None:
                self._changes.notify()
                return
        # Claim the deadline under the same write lock as a GitHub event might claim the wait.
        # The deadline run has no grace: it runs when the backend is back, however late.
        with db.transaction(conn):
            current = store.get_automation(conn, automation["id"])
            if (
                current is None or not current["enabled"] or current["once"] != automation["once"]
                or store.wait_claimed(conn, automation["id"])
            ):
                return
            run, _created = store.create_run(conn, current, trigger="scheduled", scheduled_for=by, now=now)
        self._changes.notify()
        if run["status"] == "pending":
            self._spawn_launch(run["id"])

    # --- the detached launches ----------------------------------------------------------------------

    def _spawn(self, coroutine: Coroutine[None, None, None]) -> asyncio.Task:
        task = asyncio.get_running_loop().create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def launch_detached(self, run_id: str) -> None:
        """Launch a run the caller made (a Run now) the way a tick does: in a task of its own, with a launch that
        raises settling the row. Must be called on the event loop."""
        self._spawn_launch(run_id)

    def _spawn_launch(self, run_id: str) -> None:
        if run_id in self._launching or self._stopped:
            return
        self._launching.add(run_id)
        self._spawn(self._launch(run_id))

    async def _launch(self, run_id: str) -> None:
        try:
            await self._launcher.launch(run_id)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            logger.exception("[automations] the launch of run %s failed", run_id)
            self._fail_unlaunched(run_id, str(error) or type(error).__name__)
        finally:
            self._launching.discard(run_id)

    def _fail_unlaunched(self, run_id: str, message: str) -> None:
        """A launch that raised settles a run it never started; one that already started is left to its watcher."""
        try:
            with closing(db.connect(self._db_path)) as conn:
                run = store.get_run(conn, run_id)
                if run is not None and run["status"] in ("pending", "dispatching"):
                    store.update_run(
                        conn, run_id, {"status": "dispatch_failed", "error": message}, now=int(self._clock())
                    )
                    self._changes.notify()
        except Exception:
            logger.exception("[automations] could not record the failed launch of run %s", run_id)

    # --- the start-up (reference G 6.5) -------------------------------------------------------------

    async def start(self) -> None:
        """Settle what the last process left: the `Recovery` first (runs already started), then the catch-up
        of the `pending` rows. Done once, before the first pass."""
        if self._started:
            return
        self._started = True
        if self._recovery is not None:
            try:
                await self._recovery()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("[automations] the recovery of the runs left by the last process failed")
        try:
            # Only the catch-up is held (it is synchronous): the recovery may wait seconds for the deliveries, and
            # whatever another piece tells meanwhile must not wait with it.
            with self._changes.holding():
                relaunch = self._catch_up(int(self._clock()))
        except Exception:
            logger.exception("[automations] the start-up catch-up failed")
            return
        for run_id in relaunch:
            self._spawn_launch(run_id)

    def _catch_up(self, now: int) -> list[str]:
        """Per enabled recurring automation the newest scheduled row still `pending` is held: it gets its one try
        within the grace. Every other `pending` row fails. Returns the ids to launch."""
        relaunch: list[str] = []
        with closing(db.connect(self._db_path)) as conn:
            automations = {a["id"]: a for a in store.list_automations(conn)}
            runs = store.runs_page(conn)[0]
            newest: dict[str, dict] = {}
            for run in runs:
                # The skips for a slot behind a queued row do not supersede that row.
                if run["trigger"] != "scheduled" or run["error_code"] == CODE_QUEUED or run["scheduled_for"] is None:
                    continue
                current = newest.get(run["automation_id"])
                if current is None or run["scheduled_for"] > current["scheduled_for"]:
                    newest[run["automation_id"]] = run
            held: dict[str, dict] = {}
            for automation_id, run in newest.items():
                automation = automations.get(automation_id)
                if run["status"] == "pending" and automation and automation["enabled"] and automation["once"] is None:
                    held[automation_id] = run
            for run in runs:
                if run["status"] != "pending" or held.get(run["automation_id"], {}).get("id") == run["id"]:
                    continue
                if run["id"] in self._launching:
                    continue  # this process is launching it (a Run now clicked while the recovery waited): not the last one's
                automation = automations.get(run["automation_id"])
                if run["trigger"] == "event" and automation and automation["enabled"]:
                    relaunch.append(run["id"])
                elif _is_deadline_run(automation, run):
                    relaunch.append(run["id"])  # a wait's deadline run is relaunched whatever the delay (spec 4.4)
                else:
                    self._strand(conn, run, now)
            for automation_id, run in held.items():
                if run["id"] in self._launching:
                    continue
                decision = self._held_decision(automations[automation_id], run, now)
                if decision == "strand":
                    self._strand(conn, run, now)
                elif decision == "launch":
                    relaunch.append(run["id"])
                # "due": the first pass finds the same occurrence due and reuses the row.
        return relaunch

    def _strand(self, conn, run: dict, now: int) -> None:
        try:
            store.update_run(conn, run["id"], {"status": "dispatch_failed", "error": texts.STRANDED_BEFORE_LAUNCH}, now=now)
            self._changes.notify()
        except Exception:
            logger.exception("[automations] could not fail the stranded run %s", run["id"])

    @staticmethod
    def _held_decision(automation: dict, run: dict, now: int) -> str:
        if missed_beyond_grace(automation, run["scheduled_for"], now, 0):
            return "strand"
        due = automation["next_run_at"]
        if due is None or due > now:
            return "launch"
        # An occurrence is due: the same one reuses this row, a newer one replaces it.
        try:
            latest = schedule.latest_at_or_before(
                automation["rrule"], automation["dtstart"], automation["timezone"], now
            )
        except schedule.ScheduleError:
            return "strand"
        return "due" if latest == run["scheduled_for"] else "strand"


def missed_beyond_grace(automation: dict, scheduled_for: int, now: int, credit_ms: int) -> bool:
    """Late by more than the grace plus 2 minutes, not counting the wait the wake gate imposed (reference G 7)."""
    late = now - credit_ms - scheduled_for
    return late > automation["missed_run_grace_minutes"] * 60_000 + LATE_START_TOLERANCE_MS


def _is_deadline_run(automation: dict | None, run: dict) -> bool:
    """The one run of a wait's deadline: scheduled, for the `by` the wait was made with."""
    if automation is None or automation["once"] is None or run["trigger"] != "scheduled":
        return False
    return automation["once"].get("by") == run["scheduled_for"]


def _occurrence(runs: list[dict], scheduled_for: int) -> dict | None:
    for run in runs:
        if run["trigger"] == "scheduled" and run["scheduled_for"] == scheduled_for:
            return run
    return None


def _queued_behind(runs: list[dict], scheduled_for: int) -> bool:
    """A run still starting, and the row of another occurrence already waiting behind it (reference G 14.2)."""
    return any(run["status"] == "dispatching" for run in runs) and any(
        run["status"] == "pending" and run["trigger"] == "scheduled" and run["scheduled_for"] != scheduled_for
        for run in runs
    )

