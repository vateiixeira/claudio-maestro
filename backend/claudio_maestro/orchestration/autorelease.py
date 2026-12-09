"""Closing the conversation of a worker by itself, two minutes after it finished (REF 7.6).

A `worker_done` that settles the Dispatch arms its worker (`release_state = 'armed'`). While the
worker works the count is suspended (`auto_release_at` is NULL); when its conversation rests it
runs for two minutes. One timer waits for the nearest deadline; when it fires, the records and the
conversation are read again, and a turn that began meanwhile only suspends the count. What is due
is closed the way `worker-release` closes it: silently, with no Entrega and no summary, the history
and the worktree staying where they are.

The person can keep a worker open (`keep_open_by_person`, "Manter aberta"), which the coordinator
cannot undo, and allow it to close by itself again. Everything that changes the records happens in
one transaction (`OrchestrationService.run`); what looks at the conversations happens on the event
loop.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from claudio_maestro.orchestration import texts
from claudio_maestro.orchestration.errors import OrchestrationError
from claudio_maestro.orchestration.store.dispatches import get_worker, require_dispatch
from claudio_maestro.orchestration.store.workers import (
    KEPT_BY_PERSON,
    arm_deadline,
    armed_for_session,
    next_release_deadline,
    retain,
)

if TYPE_CHECKING:
    from claudio_maestro.orchestration import OrchestrationService, Unit
    from claudio_maestro.orchestration.workers import WorkerService

logger = logging.getLogger(__name__)

# WORKER_AUTO_CLOSE_GRACE_MS: how long a worker that finished rests before it is closed.
AUTO_RELEASE_GRACE_SECONDS = 120
# The states of a conversation in which a turn is going on (or about to).
WORKING_STATES = ("connecting", "running", "awaiting_decision")

Schedule = Callable[[float, Callable[[], None]], Any]


def _call_later(seconds: float, callback: Callable[[], None]) -> Any:
    """A timer on the running loop: what `schedule` is in the app, and in the tests a fake clock."""
    try:
        return asyncio.get_running_loop().call_later(seconds, callback)
    except RuntimeError:  # no loop (a callback from synchronous code)
        return None


class AutoRelease:
    def __init__(
        self,
        service: "OrchestrationService",
        workers: "WorkerService | None" = None,
        schedule: Schedule = _call_later,
    ) -> None:
        self.service = service
        self._workers = workers
        # How the timer is made (a fake in the tests, where the clock is injected too).
        self.schedule = schedule
        self._timer: Any = None
        # Changes of the counts and the timer that follows them happen one at a time.
        self._lock = asyncio.Lock()
        self._tasks: set[asyncio.Task] = set()
        self._closed = False

    @property
    def workers(self) -> "WorkerService":
        return self._workers or self.service.workers

    # --- What the conversations say ----------------------------------------------------------------

    def _working(self, session_id: str | None) -> bool:
        """Whether the conversation is in a turn (one that is not in memory is not)."""
        if session_id is None:
            return False
        facts = self.service.sessions.worker_facts(session_id)
        return facts is not None and facts["state"] in WORKING_STATES

    async def on_turn_started(self, dispatch_id: str) -> None:
        """The worker works again: its count is suspended until it rests."""
        await self.suspend([dispatch_id])

    async def suspend(self, dispatch_ids: list[str]) -> None:
        if not dispatch_ids:
            return
        async with self._lock:
            await self.service.run(lambda unit: arm_deadline(unit.conn, dispatch_ids, None))
            await self._reschedule()

    async def on_rest(self, dispatch_id: str) -> None:
        """The worker rests: the two minutes start (a count already running is left as it is)."""
        await self._start_count(lambda unit: [dispatch_id])

    async def on_session_rest(self, session_id: str) -> None:
        """The conversation rests: every worker of it that is armed starts its count."""
        armed = await self.service.read(lambda unit: armed_for_session(unit.conn, session_id))
        if armed:
            await self._start_count(lambda unit: armed)

    async def on_armed(self, dispatch_id: str) -> None:
        """A report armed the worker (the transaction committed): a conversation that already
        rests starts its count at once; one in a turn waits for the rest."""
        session_id = await self.service.read(
            lambda unit: (require_dispatch(unit.conn, dispatch_id)["assignee_session_id"])
        )
        if not self._working(session_id):
            await self.on_rest(dispatch_id)

    async def _start_count(self, pick: Callable[["Unit"], list[str]]) -> None:
        async with self._lock:
            def work(unit: "Unit") -> int:
                deadline = int(unit.clock()) + AUTO_RELEASE_GRACE_SECONDS
                return arm_deadline(unit.conn, pick(unit), deadline, unset_only=True)

            if await self.service.run(work):
                await self._reschedule()

    # --- The person -----------------------------------------------------------------------------------

    async def keep_open_by_person(self, dispatch_id: str, keep: bool) -> dict:
        """"Manter aberta" (`keep`) or "Permitir fechar sozinha". Kept, the worker stays open and
        the coordinator's `worker-stop` is refused; allowed again, a worker that finished gets a
        new two minutes if its conversation rests, and starts counting at its next rest if not."""
        session_id = await self.service.read(
            lambda unit: require_dispatch(unit.conn, dispatch_id)["assignee_session_id"]
        )
        resting = not self._working(session_id)
        async with self._lock:
            def work(unit: "Unit") -> dict:
                worker = get_worker(unit.conn, dispatch_id)
                if worker is None:
                    raise OrchestrationError(
                        "invalid_argument", texts.WORKER_NO_WORKER.format(dispatch_id=dispatch_id)
                    )
                if worker["release_state"] not in ("released", "requested", "release_unknown"):
                    if keep:
                        retain(unit.conn, dispatch_id, KEPT_BY_PERSON)
                    elif (
                        worker["release_state"] == "retained"
                        and worker["retained_reason"] == KEPT_BY_PERSON
                    ):
                        # Only what the person chose is undone here; what the coordinator asked
                        # for is undone by `worker-release` (REF 7.5).
                        self._allow(unit, worker, resting)
                worker = get_worker(unit.conn, dispatch_id) or {}
                return {
                    "dispatchId": dispatch_id,
                    "keptOpen": worker["release_state"] == "retained",
                    "keptOpenBy": worker["retained_reason"],
                    "release": worker["release_state"],
                    "autoReleaseAt": worker["auto_release_at"],
                }

            result = await self.service.run(work)
            await self._reschedule()
        if result["release"] == "armed" and result["autoReleaseAt"] is None and session_id and not resting:
            # Allowed in the middle of a turn: its rest has to be heard.
            self.service.turnstops.watch_for_release(session_id)
        return result

    @staticmethod
    def _allow(unit: "Unit", worker: dict, resting: bool) -> None:
        """What "Permitir fechar sozinha" leaves: armed (with two minutes when the conversation
        rests) for a worker that finished, nothing yet for one that has not (or with the setting
        off: nothing is armed)."""
        if worker["state"] in ("succeeded", "failed") and unit.settings.worker_auto_release:
            deadline = int(unit.clock()) + AUTO_RELEASE_GRACE_SECONDS if resting else None
            unit.conn.execute(
                "UPDATE orch_workers SET release_state = 'armed', auto_release_at = ?,"
                " retained_reason = NULL WHERE dispatch_id = ?", (deadline, worker["dispatch_id"]),
            )
        else:
            unit.conn.execute(
                "UPDATE orch_workers SET release_state = NULL, auto_release_at = NULL,"
                " retained_reason = NULL WHERE dispatch_id = ?", (worker["dispatch_id"],),
            )

    async def changed(self) -> None:
        """The records of the counts were changed from outside (a worker was kept open): the timer
        follows them."""
        async with self._lock:
            await self._reschedule()

    # --- The timer -------------------------------------------------------------------------------------

    async def start(self) -> None:
        """After a restart: a count that was running goes on (the ones overdue fire once), and one
        that was suspended for a worker whose turn ended with the backend down starts now."""
        def load(unit: "Unit") -> list[dict]:
            rows = unit.conn.execute(
                "SELECT w.dispatch_id, d.assignee_session_id AS session_id FROM orch_workers w"
                " JOIN orch_dispatches d ON d.id = w.dispatch_id"
                " WHERE w.release_state = 'armed' AND w.auto_release_at IS NULL"
            ).fetchall()
            return [dict(row) for row in rows]

        suspended = await self.service.read(load)
        resting: list[str] = []
        for row in suspended:
            if self._working(row["session_id"]):
                # Its rest has to be heard: the conversation is watched again.
                self.service.turnstops.watch_for_release(row["session_id"])
            else:
                resting.append(row["dispatch_id"])
        if resting:
            await self._start_count(lambda unit: resting)
        await self._fire()

    def _spawn(self, coroutine: Awaitable[None]) -> None:
        if self._closed:
            if hasattr(coroutine, "close"):
                coroutine.close()
            return
        try:
            task = asyncio.ensure_future(coroutine)
        except RuntimeError:  # no running loop
            if hasattr(coroutine, "close"):
                coroutine.close()
            return
        self._tasks.add(task)
        task.add_done_callback(self._finished)

    def _finished(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logger.error("Falha no fechamento automático de um worker", exc_info=task.exception())

    async def _reschedule(self) -> None:
        """One timer, for the nearest deadline (the caller holds the lock)."""
        deadline = await self.service.read(lambda unit: next_release_deadline(unit.conn))
        self._cancel()
        if deadline is None or self._closed:
            return
        delay = max(0.0, deadline - self.service.clock())
        self._timer = self.schedule(delay, self._on_timer)

    def _cancel(self) -> None:
        timer, self._timer = self._timer, None
        if timer is not None:
            timer.cancel()

    def _on_timer(self) -> None:
        self._timer = None
        self._spawn(self._fire())

    async def _fire(self) -> None:
        """Close what is due. The records and the conversation are looked at again first: a
        worker whose turn began meanwhile is only suspended, and `release` looks once more
        right before it closes. A worker due twice (the timer and a restart) closes once."""
        def due(unit: "Unit") -> list[dict]:
            rows = unit.conn.execute(
                "SELECT w.dispatch_id, d.assignee_session_id AS session_id FROM orch_workers w"
                " JOIN orch_dispatches d ON d.id = w.dispatch_id"
                " WHERE w.release_state = 'armed' AND w.auto_release_at IS NOT NULL"
                " AND w.auto_release_at <= ? ORDER BY w.auto_release_at, d.rowid",
                (int(unit.clock()),),
            ).fetchall()
            return [dict(row) for row in rows]

        for row in await self.service.read(due):
            dispatch_id = row["dispatch_id"]
            try:
                if self._working(row["session_id"]):
                    await self.suspend([dispatch_id])
                else:
                    await self.workers.release(None, {"dispatch": dispatch_id}, person=True, auto=True)
            except Exception:
                logger.exception("Falha ao fechar sozinho o worker %s", dispatch_id)
        async with self._lock:
            await self._reschedule()

    async def settled(self) -> None:
        """Wait until nothing of the automatic closing is in flight (the timer does not count)."""
        while self._tasks:
            pending = [task for task in self._tasks if not task.done()]
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            else:
                await asyncio.sleep(0)

    async def aclose(self) -> None:
        self._closed = True
        self._cancel()
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
