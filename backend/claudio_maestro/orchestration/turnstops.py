"""Watching the sessions of the workers, and telling the coordinator when one stops (REF 5).

`TurnStops.handle` takes every event the sessions publish. It reacts to a few of them, and only
for a conversation that works an open Dispatch with a supervised worker:

- a turn starts: the worker is `ready` (the start was seen) and `working`;
- the session goes idle: if nothing starts again for 1.5 s, the worker is resting, and the
  coordinator hears of it once (unless the rest is deliberate, or the coordinator was already told
  and has not written since);
- a request error, the usage limit (with reminders) or the process going away: the coordinator
  hears of it once per failure, and the Dispatch stays open (a message restarts the worker);
- a prompt that needs a person (a question or a plan; a request for a tool goes to `approvals`,
  which tells the coordinator by its own escalation), or 10 minutes with no activity: the
  coordinator is told, nothing is stopped;
- the person finishes the conversation of a worker that had not reported: its Dispatch fails;
- a task left in the background ends while the session is idle: the worker is woken itself.

Everything that reads the conversation or the clock happens on the event loop, and every change of
the records happens in one transaction (`OrchestrationService.run`); the reports are written there
and reach the delivery only after the commit, with ids derived from what they report, so writing
one again changes nothing. Events of one conversation are handled in order, one at a time. What
only cancels a timer happens at once, when the event arrives, so a rest that was about to be
reported is cancelled by the work that resumed, whatever the handling is doing.
"""

import asyncio
import logging
import sqlite3
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from claudio_maestro.orchestration import texts
from claudio_maestro.orchestration.addressing import report_mailbox
from claudio_maestro.orchestration.delivery import take_back_worker_mail, unread_lines
from claudio_maestro.orchestration.preamble import is_brief_of
from claudio_maestro.orchestration.store.dispatches import (
    active_dispatch_for_session,
    fail_dispatch,
    get_dispatch,
    get_worker,
)
from claudio_maestro.orchestration.store.messages import get_message, insert_message
from claudio_maestro.orchestration.store.tasks import get_task
from claudio_maestro.orchestration.store.workers import (
    armed_for_session,
    last_sequence,
    mail_mark,
    mark_quiet,
    mark_start_unknown,
    mark_worker_ready,
    set_presence,
    stable_report_id,
    strand_stops,
    unstarted_mail,
    worker_presence,
)

if TYPE_CHECKING:
    from claudio_maestro.orchestration import OrchestrationService, Unit

logger = logging.getLogger(__name__)

# The session events that matter here (the rest only counts as activity).
OBSERVED = ("turn.started", "session.state", "session.updated", "prompt.request", "prompt.resolved")
# AGENT_DONE_QUIET_MS: how long a session stays idle before the worker counts as resting.
REST_QUIET_SECONDS = 1.5
# WORKER_MODEL_WAIT_MS: how long a running turn may be silent before it is reported.
MODEL_WAIT_SECONDS = 600.0
# The fallback of the wake for a finished background task (agents that wake themselves do so first).
BACKGROUND_FALLBACK_SECONDS = 30.0
# Usage limit: a reminder every 30 minutes while the worker is still stopped, at most this many,
# for at most this many workers at once (REF 5.6; the Maestro never continues by itself).
USAGE_LIMIT_REMINDER_SECONDS = 1800.0
USAGE_LIMIT_MAX_REMINDERS = 5
USAGE_LIMIT_MAX_CHAINS = 8
# What a worker may have written in its turn to count as having reported (REF 5.2).
REPORT_TYPES = ("worker_done", "status", "handoff", "merge_ready", "escalation", "decision_gate")
# The workers that are still on their Dispatch (a stop, an abandon or a settlement ends the watch).
WATCHED_WORKER_STATES = ("starting", "start_unknown", "ready")
# The `from` of what the Maestro writes by itself, as `delivery.SYSTEM_SENDER_PREFIX`.
SYSTEM_SENDER = "maestro:"
# How many per-conversation locks are kept before the unused ones are dropped.
LOCKS_KEPT = 256

Schedule = Callable[[float, Callable[[], None]], Any]


def _call_later(seconds: float, callback: Callable[[], None]) -> Any:
    """A timer on the running loop: what `schedule` is in the app, and in the tests a fake clock."""
    try:
        return asyncio.get_running_loop().call_later(seconds, callback)
    except RuntimeError:  # no loop (a callback from synchronous code)
        return None


@dataclass
class _Limit:
    """A worker stopped at the usage limit, reminded every 30 minutes while it stays so."""

    since: float
    reminders: int = 0


@dataclass
class _Watch:
    """What is known of a conversation, in memory: it is rebuilt from the events and the records."""

    last_activity: float
    dispatch_id: str | None = None  # None until the first look says the conversation is a worker's
    # Moves whenever something that cancels a pending rest happens (a turn, a prompt, an error).
    epoch: int = 0
    turn_open: bool = False
    mark: int | None = None  # the newest message when the turn started
    presence: str | None = None  # what was last written to the record
    background: bool = False
    waits: int = 0  # background waits that ended (each is woken once)
    stalled_at: float | None = None  # `last_activity` of the stretch already reported
    finish_seen: bool = False
    limit: _Limit | None = None


class TurnStops:
    def __init__(self, service: "OrchestrationService", schedule: Schedule = _call_later) -> None:
        self.service = service
        # How a timer is made (a fake in the tests, where the clock is injected too).
        self.schedule = schedule
        self._watches: dict[str, _Watch] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._timers: dict[tuple[str, str], Any] = {}
        self._tasks: set[asyncio.Task] = set()
        self._closed = False

    # --- What the sessions publish ----------------------------------------------------------------

    def handle(self, envelope: dict) -> None:
        """An event of a session (`{session_id, seq, type, data}`). Never raises."""
        try:
            self._handle(envelope)
        except Exception:
            logger.exception("Falha ao observar o evento de uma sessão")

    def _handle(self, envelope: dict) -> None:
        session_id = envelope.get("session_id")
        if self._closed or not session_id:
            return
        watch = self._watches.get(session_id)
        if watch is not None:
            watch.last_activity = self.service.clock()
        kind = envelope.get("type")
        if kind not in OBSERVED:
            return
        data = envelope.get("data") or {}
        if kind == "prompt.request":
            # What a worker asks permission for is taken to its coordinator (`approvals`).
            if watch is not None:
                self.service.approvals.on_request(session_id, data)
        elif kind == "prompt.resolved":
            self.service.approvals.on_resolved(session_id, data.get("prompt_id"), data.get("decision"))
        elif kind == "turn.started":
            if watch is None:
                # Not known to be a worker's yet: the first look decides, and drops it if not.
                watch = self._watches[session_id] = _Watch(last_activity=self.service.clock())
            watch.epoch += 1
            watch.turn_open = True
            watch.mark = None
            self._cancel(session_id, "rest", "stall", "bg", "limit")
            watch.limit = None
            # What opened this turn is the newest message now, and may not be by the time it is looked at.
            opening = next(self.service.sessions.request_texts(session_id), None)
            self._spawn(self._on_turn_started(session_id, opening))
        elif watch is None:
            return
        elif kind == "session.state":
            self._on_state(session_id, watch, data)
        else:
            self._on_updated(session_id, watch, data)

    def _on_state(self, session_id: str, watch: _Watch, data: dict) -> None:
        state = data.get("state")
        if state == "idle":
            self._cancel(session_id, "stall")
            if watch.turn_open:
                watch.turn_open = False
                epoch = watch.epoch
                self._arm(session_id, "rest", REST_QUIET_SECONDS, lambda: self._spawn(
                    self._rest_check(session_id, epoch)
                ))
        elif state == "running":
            watch.epoch += 1
            self._cancel(session_id, "rest")
            if watch.presence != "working":
                self._spawn(self._on_running(session_id))
        elif state == "awaiting_decision":
            watch.epoch += 1
            self._cancel(session_id, "rest", "stall")
            self._spawn(self._on_prompt(session_id))
        elif state == "error":
            watch.epoch += 1
            watch.turn_open = False
            self._cancel(session_id, "rest", "stall", "bg")
            self._spawn(self._on_error(session_id, data))
        elif state == "closed":
            watch.epoch += 1
            watch.turn_open = False
            self._cancel(session_id, "rest", "stall", "bg", "limit")
            watch.limit = None

    def _on_updated(self, session_id: str, watch: _Watch, data: dict) -> None:
        """The description of the session: what still runs in the background (a wait that ended
        with the session idle wakes the worker after the fallback), and whether the person
        finished it."""
        running = bool(data.get("subagents_running")) or bool(data.get("background_items"))
        if watch.background and not running:
            watch.waits += 1
            if data.get("state") == "idle":
                epoch, waits = watch.epoch, watch.waits
                self._arm(session_id, "bg", BACKGROUND_FALLBACK_SECONDS, lambda: self._spawn(
                    self._wake_background(session_id, epoch, waits)
                ))
        elif running and not watch.background:
            self._cancel(session_id, "bg")
        watch.background = running
        if data.get("finished"):
            if not watch.finish_seen:
                watch.finish_seen = True
                self._spawn(self._on_finished(session_id))
        else:
            watch.finish_seen = False

    # --- Records ---------------------------------------------------------------------------------

    @staticmethod
    def _find(conn: sqlite3.Connection, session_id: str) -> dict | None:
        """The open Dispatch the conversation works, with its worker and Task, while the worker is
        still on it."""
        dispatch = active_dispatch_for_session(conn, session_id)
        if dispatch is None:
            return None
        worker = get_worker(conn, dispatch["id"])
        if worker is None or worker["state"] not in WATCHED_WORKER_STATES:
            return None
        return {"dispatch": dispatch, "worker": worker, "task": get_task(conn, dispatch["task_id"]) or {}}

    async def _look(self, session_id: str) -> dict | None:
        return await self.service.read(lambda unit: self._find(unit.conn, session_id))

    @staticmethod
    def _names(info: dict, session_id: str | None) -> tuple[str, str]:
        """How the reports call the worker and the task (by its Dispatch when the conversation
        is gone)."""
        task = info["task"]
        return (
            f"maestro_session_id:{session_id}" if session_id else f"dispatch:{info['dispatch']['id']}",
            texts.task_label(task.get("task_title", ""), task.get("id", info["dispatch"]["task_id"])),
        )

    def _report(
        self, unit: "Unit", info: dict, session_id: str | None, *, prefix: str, key: str | int,
        subject: str, body: str, reason: str, extra: dict | None = None,
    ) -> dict | None:
        """Write a report to whoever the Dispatch reports to: an escalation of high priority, with
        an id that derives from `key`. Returns the message, or None when it already existed. The
        delivery hears of it after the commit. `extra` adds to what the message carries."""
        dispatch = info["dispatch"]
        message_id = stable_report_id(prefix, dispatch["id"], key)
        if get_message(unit.conn, message_id) is not None:
            return None
        worker, _ = self._names(info, session_id)
        message = insert_message(
            unit.conn,
            run_id=dispatch["run_id"],
            from_address=f"{SYSTEM_SENDER}{dispatch['id']}",
            to_address=report_mailbox(unit.conn, dispatch),
            subject=subject,
            body=body,
            type="escalation",
            priority="high",
            payload={
                "taskId": dispatch["task_id"], "dispatchId": dispatch["id"], "handle": worker,
                "stopReason": reason, **(extra or {}),
            },
            message_id=message_id,
            clock=unit.clock,
        )
        unit.wake.append(message)
        return message

    # --- A turn starts -----------------------------------------------------------------------------

    async def _on_turn_started(self, session_id: str, opening: str | None) -> None:
        # Nearly every turn of every chat comes through here: the first look drops the ones that
        # are not a worker's.
        async with self._lock(session_id):
            watch = self._watches.get(session_id)
            if watch is None:
                return

            # A look with no write transaction first: only a worker's turn is written down. A
            # worker that finished and is armed to close by itself works again: its count stops.
            info, armed = await self.service.read(
                lambda unit: (self._find(unit.conn, session_id), armed_for_session(unit.conn, session_id))
            )
            if armed:
                await self.service.autorelease.suspend(armed)
            if info is None:
                if not armed:
                    self._forget(session_id)
                # Armed: it stays watched, because its rest is what starts the count again.
                return

            def work(unit: "Unit") -> int | None:
                info = self._find(unit.conn, session_id)
                if info is None:
                    return None
                dispatch, worker = info["dispatch"], info["worker"]
                if (
                    dispatch["status"] == "pending" and worker["state"] in ("starting", "start_unknown")
                    and opening is not None and is_brief_of(opening, dispatch["task_id"], dispatch["id"])
                ):
                    # The start was not seen when it was handed over (it took too long): it is now.
                    # Only its own briefing proves it: a card or a message of the person may open a
                    # turn first, and so does whatever the conversation worked on before.
                    mark_worker_ready(unit.conn, dispatch["id"], clock=unit.clock)
                    unit.deliver.append(session_id)
                set_presence(unit.conn, dispatch["id"], "working")
                watch.dispatch_id = dispatch["id"]
                return last_sequence(unit.conn)

            mark = await self.service.run(work)
            if mark is None:
                self._forget(session_id)
                return
            watch.mark = mark
            watch.presence = "working"
            self._arm_stall(session_id, watch)

    async def _on_running(self, session_id: str) -> None:
        """Work resumed with no new turn (a prompt was answered): the worker is working again."""
        async with self._lock(session_id):
            watch = self._watches.get(session_id)
            if watch is None:
                return

            def work(unit: "Unit") -> bool:
                info = self._find(unit.conn, session_id)
                if info is None:
                    return False
                if worker_presence(unit.conn, info["dispatch"]["id"])["presence"] != "working":
                    set_presence(unit.conn, info["dispatch"]["id"], "working")
                return True

            if not await self.service.run(work):
                await self._forget_unless_armed(session_id)
                return
            watch.presence = "working"
            self._arm_stall(session_id, watch)

    # --- A prompt that needs a person ---------------------------------------------------------------

    async def _on_prompt(self, session_id: str) -> None:
        async with self._lock(session_id):
            watch = self._watches.get(session_id)
            if watch is None:
                return
            asked = self.service.approvals.pending(session_id)

            def work(unit: "Unit") -> bool:
                info = self._find(unit.conn, session_id)
                if info is None:
                    return False
                dispatch_id = info["dispatch"]["id"]
                if worker_presence(unit.conn, dispatch_id)["presence"] != "prompt":
                    generation = set_presence(unit.conn, dispatch_id, "prompt")
                else:
                    generation = worker_presence(unit.conn, dispatch_id)["rest_generation"]
                # A permission request of a tool is told by its own escalation (`approvals`); a
                # question or a plan still needs a person, and says so here.
                if asked and all(
                    kind == "tool" and unit.conn.execute(
                        "SELECT 1 FROM orch_approvals WHERE approval_id = ?", (prompt_id,)
                    ).fetchone()
                    for prompt_id, kind in asked.items()
                ):
                    return True
                worker, task = self._names(info, session_id)
                self._report(
                    unit, info, session_id, prefix="msg_stop", key=f"prompt:{generation}",
                    subject=texts.SUBJECT_STOP_NEEDS_INPUT,
                    body=texts.needs_input(worker=worker, task=task), reason="needs_input",
                )
                return True

            if not await self.service.run(work):
                await self._forget_unless_armed(session_id)
                return
            watch.presence = "prompt"

    # --- Rest ----------------------------------------------------------------------------------------

    async def _rest_check(self, session_id: str, epoch: int) -> None:
        """The session stayed idle for the quiet time: the worker rests. Report it, unless the rest
        is deliberate or the coordinator already knows."""
        async with self._lock(session_id):
            watch = self._watches.get(session_id)
            if watch is None or watch.epoch != epoch:
                return
            facts = self.service.sessions.worker_facts(session_id)
            if facts is None or facts["state"] != "idle" or facts["finished"]:
                return
            # A worker that finished and is armed to close by itself starts its two minutes.
            try:
                await self.service.autorelease.on_session_rest(session_id)
            except Exception:
                logger.exception("Falha ao contar o repouso do worker da sessão %s", session_id)

            def work(unit: "Unit") -> bool:
                info = self._find(unit.conn, session_id)
                if info is None:
                    return False
                dispatch_id = info["dispatch"]["id"]
                known = worker_presence(unit.conn, dispatch_id)
                if known["presence"] == "resting":
                    return True  # this rest was looked at already
                if info["worker"]["state"] != "ready":
                    return True
                generation = set_presence(unit.conn, dispatch_id, "resting")
                if self._deliberate(unit.conn, info, session_id, watch, facts):
                    return True
                quiet = known["quiet_until_mail"]
                if quiet and mail_mark(unit.conn, dispatch_id, session_id) <= quiet:
                    return True  # told already; silent until the coordinator writes
                worker, task = self._names(info, session_id)
                written = self._report(
                    unit, info, session_id, prefix="msg_rest", key=generation,
                    subject=texts.SUBJECT_STOP_WITHOUT_REPORT,
                    body=texts.stop_without_report(
                        worker=worker, task=task, dispatch_id=dispatch_id,
                        last_output=facts["last_output"],
                    ),
                    reason="finished",
                )
                if written is not None:
                    mark_quiet(unit.conn, dispatch_id, clock=unit.clock)
                return True

            if not await self.service.run(work):
                self._forget(session_id)
                return
            watch.presence = "resting"

    def _deliberate(
        self, conn: sqlite3.Connection, info: dict, session_id: str, watch: _Watch, facts: dict
    ) -> str | None:
        """Why the rest is on purpose (REF 5.2), or None. Such a worker is not reported."""
        dispatch_id = info["dispatch"]["id"]
        if self.service.is_waiting(session_id):
            return "waiting_for_mail"
        if conn.execute(
            "SELECT 1 FROM orch_questions WHERE dispatch_id = ? AND status = 'pending'", (dispatch_id,)
        ).fetchone():
            return "awaiting_answer"
        if facts["subagents_running"] or facts["background_items"]:
            return "background"
        marks = ", ".join("?" for _ in REPORT_TYPES)
        if watch.mark is not None and conn.execute(
            "SELECT 1 FROM orch_messages WHERE from_address = ? AND sequence > ?"
            f" AND type IN ({marks}) LIMIT 1",
            (f"dispatch:{dispatch_id}", watch.mark, *REPORT_TYPES),
        ).fetchone():
            return "reported"  # also a `worker_done` the Dispatch refused: it is still open
        if conn.execute(
            "SELECT 1 FROM orch_dispatches WHERE creator_dispatch_id = ?"
            " AND status IN ('pending', 'dispatched') LIMIT 1",
            (dispatch_id,),
        ).fetchone():
            return "helper_open"
        return None

    # --- Failures -----------------------------------------------------------------------------------

    async def _on_error(self, session_id: str, data: dict) -> None:
        """A request error, the usage limit, or the process going away. One report per failure:
        the key holds what repeats (the turn and the last word of the coordinator), so a session
        that cannot connect and flips in and out of error reports once until it is written to."""
        kind = data.get("error_kind") or "error"
        error = (data.get("error") or "").strip()
        async with self._lock(session_id):
            watch = self._watches.get(session_id)
            if watch is None:
                return

            def work(unit: "Unit") -> dict | None:
                info = self._find(unit.conn, session_id)
                if info is None:
                    return None
                if kind in ("connect", "exited") and info["worker"]["state"] != "ready":
                    return {"written": None}  # a start that did not get going is the start's
                dispatch = info["dispatch"]
                dispatch_id = dispatch["id"]
                generation = set_presence(
                    unit.conn, dispatch_id, "gone" if kind == "exited" else "resting", bump=False
                )
                key = f"{kind}:{generation}:{mail_mark(unit.conn, dispatch_id, session_id)}"
                worker, task = self._names(info, session_id)
                if kind == "usage_limit":
                    resets = data.get("resets_at")
                    subject, reason = texts.SUBJECT_USAGE_LIMIT, "usage_limit"
                    body = texts.usage_limit(
                        worker=worker, task=task, error=error, detail=None,
                        resets_at=texts.utc_time(resets) if isinstance(resets, int | float) else None,
                        task_id=dispatch["task_id"], dispatch_id=dispatch_id,
                    )
                elif kind == "exited":
                    subject, reason = texts.SUBJECT_WORKER_EXITED, "exited"
                    body = texts.worker_exited(
                        worker=worker, task=task, cause=error.rstrip(".") or None,
                        dispatch_id=dispatch_id,
                    )
                else:
                    subject, reason = texts.SUBJECT_STOP_ON_ERROR, "error"
                    body = texts.worker_error(worker=worker, task=task, error=error, detail=None)
                written = self._report(
                    unit, info, session_id, prefix="msg_stop", key=key, subject=subject,
                    body=body, reason=reason,
                )
                return {"written": written}

            result = await self.service.run(work)
            if result is None:
                await self._forget_unless_armed(session_id)
                return
            watch.presence = "gone" if kind == "exited" else "resting"
            if kind == "usage_limit" and result["written"] is not None and watch.limit is None:
                self._remind_usage_limit(session_id, watch)

    def _remind_usage_limit(self, session_id: str, watch: _Watch) -> None:
        if sum(1 for other in self._watches.values() if other.limit is not None) >= USAGE_LIMIT_MAX_CHAINS:
            return
        watch.limit = _Limit(since=self.service.clock())
        self._arm(session_id, "limit", USAGE_LIMIT_REMINDER_SECONDS, lambda: self._spawn(
            self._limit_check(session_id)
        ))

    async def _limit_check(self, session_id: str) -> None:
        async with self._lock(session_id):
            watch = self._watches.get(session_id)
            if watch is None or watch.limit is None:
                return
            limit = watch.limit
            facts = self.service.sessions.worker_facts(session_id)
            if facts is None or facts["state"] != "error" or facts["error_kind"] != "usage_limit":
                watch.limit = None
                return
            limit.reminders += 1
            number = limit.reminders

            def work(unit: "Unit") -> bool:
                info = self._find(unit.conn, session_id)
                if info is None:
                    return False
                dispatch = info["dispatch"]
                generation = worker_presence(unit.conn, dispatch["id"])["rest_generation"]
                worker, task = self._names(info, session_id)
                self._report(
                    unit, info, session_id, prefix="msg_stop",
                    key=f"limit:{generation}:{int(limit.since)}:{number}",
                    subject=texts.SUBJECT_USAGE_LIMIT_STILL,
                    body=texts.usage_limit_still(
                        worker=worker, task=task, error=facts["error"] or "", detail=None,
                        since=texts.utc_time(limit.since),
                        another_reminder=number < USAGE_LIMIT_MAX_REMINDERS,
                        task_id=dispatch["task_id"], dispatch_id=dispatch["id"],
                    ),
                    reason="usage_limit",
                )
                return True

            if not await self.service.run(work):
                watch.limit = None
                self._forget(session_id)
                return
            if number < USAGE_LIMIT_MAX_REMINDERS:
                self._arm(session_id, "limit", USAGE_LIMIT_REMINDER_SECONDS, lambda: self._spawn(
                    self._limit_check(session_id)
                ))
            else:
                watch.limit = None

    # --- The person finishes the conversation of a worker -----------------------------------------

    async def _on_finished(self, session_id: str) -> None:
        """The person finished the conversation. A worker that had not reported loses its Dispatch
        (+1 failure, REF 5.4). What the Maestro closes itself (a stop, an abandon, a failed start)
        marks the worker first, so it is no longer watched by the time this looks."""
        async with self._lock(session_id):
            watch = self._watches.get(session_id)
            if watch is None:
                return

            def work(unit: "Unit") -> bool:
                info = self._find(unit.conn, session_id)
                if info is None:
                    return False
                return self._operator_close(unit, info, session_id, cause=texts.OPERATOR_CLOSE_CAUSE)

            if not await self.service.run(work):
                self._forget(session_id)

    async def close_finished(self, session_id: str) -> None:
        """The briefing of a worker found its conversation finished (or gone): the same as the person
        finishing it, whether or not the event was heard (the conversation of a worker that never
        ran is not watched yet)."""
        async with self._lock(session_id):

            def work(unit: "Unit") -> None:
                info = self._find(unit.conn, session_id)
                row = unit.conn.execute(
                    "SELECT finished FROM sessions WHERE session_id = ?", (session_id,)
                ).fetchone()
                if info is not None and row is not None and row["finished"]:
                    self._operator_close(unit, info, session_id, cause=texts.OPERATOR_CLOSE_CAUSE)

            await self.service.run(work)
        await self.close_deleted()

    def _operator_close(self, unit: "Unit", info: dict, session_id: str | None, *, cause: str) -> bool:
        """The conversation of a worker that had not reported was closed by the person: its
        Dispatch fails (`operator_close`) and its coordinator is told. Returns whether the worker
        is still watched (it is not once its Dispatch failed)."""
        if info["worker"]["state"] not in WATCHED_WORKER_STATES:
            return True
        dispatch = info["dispatch"]
        failed = fail_dispatch(
            unit.conn, dispatch["id"], reason=texts.OPERATOR_CLOSE_FAILURE,
            termination_reason="operator_close", worker_process_exited=True,
            worker_stage="operator_close", clock=unit.clock,
        )
        worker, task = self._names(info, session_id)
        self._report(
            unit, info, session_id, prefix="msg_stop", key="closed",
            subject=texts.SUBJECT_WORKER_LOST,
            body=texts.worker_closed(
                worker=worker, task=task, task_id=dispatch["task_id"],
                dispatch_id=dispatch["id"], breaker=failed["status"] == "circuit_broken",
                cause=cause,
            ),
            reason="lost",
        )
        take_back_worker_mail(unit, dispatch["id"])
        return False

    async def close_deleted(self) -> None:
        """A worker whose conversation was deleted (the history sync dropped it, so its Dispatch
        lost the session) fails its Dispatch like one the person finished, if it had not
        reported. A settled one has nothing to fail."""

        def look(unit: "Unit") -> list[str]:
            rows = unit.conn.execute(
                "SELECT d.id FROM orch_dispatches d JOIN orch_workers w ON w.dispatch_id = d.id"
                " WHERE d.assignee_session_id IS NULL AND d.status IN ('pending', 'dispatched')"
                " AND w.state IN ('starting', 'ready', 'start_unknown') ORDER BY d.rowid"
            ).fetchall()
            return [row["id"] for row in rows]

        for dispatch_id in await self.service.read(look):
            # The conversation is named by what was seen of it while it lived, if anything was.
            session_id = next(
                (key for key, watch in self._watches.items() if watch.dispatch_id == dispatch_id), None
            )

            def work(unit: "Unit", dispatch_id: str = dispatch_id, name: str | None = session_id) -> bool:
                dispatch = get_dispatch(unit.conn, dispatch_id)
                worker = get_worker(unit.conn, dispatch_id)
                if (
                    dispatch is None or worker is None or dispatch["assignee_session_id"] is not None
                    or dispatch["status"] not in ("pending", "dispatched")
                ):
                    return True
                task = get_task(unit.conn, dispatch["task_id"]) or {}
                info = {"dispatch": dispatch, "worker": worker, "task": task}
                return self._operator_close(unit, info, name, cause=texts.DELETED_CAUSE)

            async with self._lock(session_id or f"dispatch:{dispatch_id}"):
                await self.service.run(work)
            if session_id:
                self._forget(session_id)

    def watch_for_release(self, session_id: str) -> None:
        """A worker that finished and is armed to close by itself is working as the backend starts:
        its conversation is watched, so its rest is heard."""
        watch = self._watches.setdefault(session_id, _Watch(last_activity=self.service.clock()))
        watch.turn_open = True

    # --- No progress ---------------------------------------------------------------------------------

    def _arm_stall(self, session_id: str, watch: _Watch, seconds: float = MODEL_WAIT_SECONDS) -> None:
        """Watch a turn for silence. Only a turn that is open is watched: one that ended while the
        look at its start was in flight is not."""
        if watch.turn_open:
            self._arm(session_id, "stall", seconds, lambda: self._spawn(self._stall_check(session_id)))

    async def _stall_check(self, session_id: str) -> None:
        """The turn has been silent for a while. A tool, a subagent or a prompt that holds it
        pauses the clock; one report per silent stretch, and nothing is stopped."""
        async with self._lock(session_id):
            watch = self._watches.get(session_id)
            if watch is None:
                return
            facts = self.service.sessions.worker_facts(session_id)
            if facts is None or facts["state"] != "running":
                return
            if facts["tool_running"] or facts["prompts"] or facts["subagents_running"]:
                self._arm_stall(session_id, watch)
                return
            silent = self.service.clock() - watch.last_activity
            if silent < MODEL_WAIT_SECONDS:
                self._arm_stall(session_id, watch, MODEL_WAIT_SECONDS - silent)
                return
            if watch.stalled_at != watch.last_activity:
                stretch = watch.last_activity

                def work(unit: "Unit") -> bool:
                    info = self._find(unit.conn, session_id)
                    if info is None:
                        return False
                    dispatch_id = info["dispatch"]["id"]
                    generation = worker_presence(unit.conn, dispatch_id)["rest_generation"]
                    worker, task = self._names(info, session_id)
                    last = facts["last_action"]
                    self._report(
                        unit, info, session_id, prefix="msg_stop", key=f"stall:{generation}:{int(stretch)}",
                        subject=texts.SUBJECT_MODEL_WAIT,
                        body=texts.model_wait(
                            worker=worker, task=task, minutes=max(1, int(silent // 60)),
                            last_line=last if isinstance(last, str) and last else None,
                        ),
                        reason="model_wait",
                    )
                    return True

                if not await self.service.run(work):
                    await self._forget_unless_armed(session_id)
                    return
                watch.stalled_at = stretch
            self._arm_stall(session_id, watch)

    # --- A task left in the background ended --------------------------------------------------------

    async def _wake_background(self, session_id: str, epoch: int, waits: int) -> None:
        """The task ended and the session stayed idle for the fallback time: the agent did not
        wake itself, so the worker is told, once for this wait."""
        async with self._lock(session_id):
            watch = self._watches.get(session_id)
            if watch is None or watch.epoch != epoch:
                return
            facts = self.service.sessions.worker_facts(session_id)
            if (
                facts is None or facts["state"] != "idle" or facts["subagents_running"]
                or facts["background_items"]
            ):
                return

            def work(unit: "Unit") -> bool:
                info = self._find(unit.conn, session_id)
                if info is None or info["worker"]["state"] != "ready":
                    return False
                dispatch_id = info["dispatch"]["id"]
                generation = worker_presence(unit.conn, dispatch_id)["rest_generation"]
                message_id = stable_report_id("msg_wake", dispatch_id, f"{generation}:{waits}")
                if get_message(unit.conn, message_id) is None:
                    message = insert_message(
                        unit.conn,
                        run_id=info["dispatch"]["run_id"],
                        from_address=f"{SYSTEM_SENDER}{dispatch_id}",
                        to_address=f"dispatch:{dispatch_id}",
                        subject=texts.SUBJECT_BACKGROUND_FINISHED,
                        body=texts.background_finished(),
                        type="status",
                        message_id=message_id,
                        clock=unit.clock,
                    )
                    unit.wake.append(message)
                return True

            if not await self.service.run(work):
                self._forget(session_id)

    # --- A start nobody saw ------------------------------------------------------------------------

    def _start_unconfirmed(self, unit: "Unit", info: dict, session_id: str) -> None:
        dispatch_id = info["dispatch"]["id"]
        worker, task = self._names(info, session_id)
        self._report(
            unit, info, session_id, prefix="msg_stop", key="start",
            subject=texts.SUBJECT_START_UNCONFIRMED,
            body=texts.start_unconfirmed(
                worker=worker, task=task, dispatch_id=dispatch_id,
                messages=unread_lines(unit.conn, [], unstarted_mail(unit.conn, dispatch_id)),
            ),
            reason="start_unconfirmed",
        )

    async def tell_start_unconfirmed(self, dispatch_id: str) -> None:
        """Nobody can say whether the briefing went in, and no one waits for the receipt that would
        say so: whoever hears from the worker is told, once."""

        def work(unit: "Unit") -> None:
            dispatch = get_dispatch(unit.conn, dispatch_id)
            worker = get_worker(unit.conn, dispatch_id)
            if dispatch is None or worker is None or worker["state"] != "start_unknown":
                return
            task = get_task(unit.conn, dispatch["task_id"]) or {}
            self._start_unconfirmed(
                unit, {"dispatch": dispatch, "worker": worker, "task": task},
                dispatch["assignee_session_id"],
            )

        await self.service.run(work)

    # --- After a restart ------------------------------------------------------------------------------

    async def start(self, held: set[str] | None = None) -> None:
        """Settle what a restart left: the workers whose conversation did not come back.

        `held` is what `reattach_all` could not attach or kill (None when the agentd could not be
        asked); a conversation that came back is in memory, with its client. A worker whose turn
        was cut and whose conversation did not come back is `gone` (`exited` when the process is
        proven gone, `lost` when it may still run: `held` or not asked); a start that was never
        seen becomes unknown. Whatever came back is watched again. Reports have stable ids, so one already written is not
        written twice.
        """

        # A stop the restart cut cannot be finished by anyone: it leaves `stopping` for a state
        # that `abandon` and a report can leave (no stop is in flight yet at this point).
        await self.service.run(lambda unit: strand_stops(unit.conn))

        def load(unit: "Unit") -> list[dict]:
            rows = unit.conn.execute(
                "SELECT d.assignee_session_id AS session_id, COALESCE(s.turn_open, 0) AS turn_open"
                " FROM orch_workers w JOIN orch_dispatches d ON d.id = w.dispatch_id"
                " LEFT JOIN sessions s ON s.session_id = d.assignee_session_id"
                " WHERE d.status IN ('pending', 'dispatched') AND d.assignee_session_id IS NOT NULL"
                " AND w.state IN ('starting', 'start_unknown', 'ready')"
            ).fetchall()
            return [dict(row) for row in rows]

        for row in await self.service.read(load):
            try:
                await self._reconcile(row["session_id"], bool(row["turn_open"]), held)
            except Exception:
                logger.exception("Falha ao conferir o worker da sessão %s", row["session_id"])
        try:
            await self.service.approvals.reconcile()
        except Exception:
            logger.exception("Falha ao conferir os pedidos de permissão dos workers")
        try:
            # A conversation deleted while the backend was down.
            await self.close_deleted()
        except Exception:
            logger.exception("Falha ao conferir os workers de conversas apagadas")

    async def _reconcile(self, session_id: str, turn_open: bool, held: set[str] | None) -> None:
        # Alive = the conversation is attached again in memory, with its process (what
        # `reattach_all` leaves; its `held` is only what it could not attach or kill).
        facts = self.service.sessions.worker_facts(session_id)
        alive = facts is not None and facts["state"] not in ("closed", "error")
        outcome = {"settle": False}
        # What the conversation was sent: a turn left open may be older than the start.
        requests = list(self.service.sessions.request_texts(session_id))

        def work(unit: "Unit") -> dict | None:
            info = self._find(unit.conn, session_id)
            if info is None:
                return None
            dispatch, worker = info["dispatch"], info["worker"]
            dispatch_id = dispatch["id"]
            name, task = self._names(info, session_id)
            if worker["state"] in ("starting", "start_unknown"):
                if any(is_brief_of(text, dispatch["task_id"], dispatch_id) for text in requests):
                    # The briefing is there: the start did happen.
                    mark_worker_ready(unit.conn, dispatch_id, clock=unit.clock)
                    set_presence(unit.conn, dispatch_id, "working")
                    unit.deliver.append(session_id)
                elif worker["state"] == "starting":
                    # The Maestro that was handing the task over is gone: nobody knows if it arrived.
                    mark_start_unknown(
                        unit.conn, dispatch_id, stage="restart_unobserved", clock=unit.clock
                    )
                    self._start_unconfirmed(unit, info, session_id)
                    unit.deliver.append(session_id)
                return info
            if alive or not turn_open:
                return info
            # The turn was cut and the conversation did not come back.
            generation = set_presence(unit.conn, dispatch_id, "gone", bump=False)
            key = f"restart:{generation}:{mail_mark(unit.conn, dispatch_id, session_id)}"
            if held is None or session_id in held:
                # The agentd was not asked, or still holds a process this backend does not
                # drive: it may still run, so nothing is done that could start a second one.
                cause = texts.RESTART_LOST.format(cut=texts.RESTART_CUT_CRASH)
                subject, reason = texts.SUBJECT_WORKER_LOST, "lost"
                body = texts.worker_lost(
                    worker=name, task=task, cause=cause, dispatch_id=dispatch_id
                )
            else:
                cause = texts.RESTART_EXITED.format(cut=texts.RESTART_CUT_QUIT)
                subject, reason = texts.SUBJECT_WORKER_EXITED, "exited"
                body = texts.worker_exited(
                    worker=name, task=task, cause=cause, dispatch_id=dispatch_id
                )
                outcome["settle"] = True
            self._report(
                unit, info, session_id, prefix="msg_stop", key=key, subject=subject, body=body,
                reason=reason,
            )
            return info

        info = await self.service.run(work)
        if info is None:
            return
        if outcome["settle"]:
            # The process is proven gone and the person was told: a message may start it again.
            self.service.sessions.settle_interrupted(session_id)
        watch = self._watches.setdefault(session_id, _Watch(last_activity=self.service.clock()))
        watch.dispatch_id = info["dispatch"]["id"]
        if alive:
            await self._adopt(session_id, watch, facts)

    async def _adopt(self, session_id: str, watch: _Watch, facts: dict) -> None:
        """Take over a conversation that came back with the restart (no event of it was seen): a
        turn still running is recorded as work and watched for silence, one that ended while the
        Maestro was away is looked at as a rest."""
        watch.background = bool(facts["subagents_running"] or facts["background_items"])
        if watch.mark is None:
            # No event of this turn was seen, so where it began is not known: the reports the
            # worker wrote since the coordinator last spoke to it count as its report.
            dispatch_id = watch.dispatch_id
            watch.mark = await self.service.read(
                lambda unit: mail_mark(unit.conn, dispatch_id, session_id) if dispatch_id else None
            )
        if facts["state"] == "running":
            watch.turn_open = True
            async with self._lock(session_id):

                def work(unit: "Unit") -> bool:
                    info = self._find(unit.conn, session_id)
                    if info is None:
                        return False
                    dispatch_id = info["dispatch"]["id"]
                    if worker_presence(unit.conn, dispatch_id)["presence"] != "working":
                        set_presence(unit.conn, dispatch_id, "working")
                    return True

                if not await self.service.run(work):
                    self._forget(session_id)
                    return
                watch.presence = "working"
                self._arm_stall(session_id, watch)
        elif facts["state"] == "idle":
            epoch = watch.epoch
            self._arm(session_id, "rest", REST_QUIET_SECONDS, lambda: self._spawn(
                self._rest_check(session_id, epoch)
            ))

    # --- Timers, tasks and locks ---------------------------------------------------------------------

    def _arm(self, session_id: str, kind: str, seconds: float, callback: Callable[[], None]) -> None:
        """Start the timer `kind` of the session, replacing the one that was running."""
        self._cancel(session_id, kind)
        if self._closed:
            return
        key = (session_id, kind)

        def fire() -> None:
            self._timers.pop(key, None)
            callback()

        handle = self.schedule(max(seconds, 0.0), fire)
        if handle is not None:
            self._timers[key] = handle

    def _cancel(self, session_id: str, *kinds: str) -> None:
        for kind in kinds:
            handle = self._timers.pop((session_id, kind), None)
            if handle is not None:
                handle.cancel()

    def _lock(self, session_id: str) -> asyncio.Lock:
        lock = self._locks.get(session_id)
        if lock is None:
            if len(self._locks) > LOCKS_KEPT:
                # Locks of conversations that are not watched and not in use.
                for other in [k for k, v in self._locks.items() if k not in self._watches and not v.locked()]:
                    del self._locks[other]
            lock = self._locks[session_id] = asyncio.Lock()
        return lock

    async def _forget_unless_armed(self, session_id: str) -> None:
        """The conversation is not a worker at work, but one that finished and is armed to close
        by itself is still watched: its rest is what starts the count."""
        armed = await self.service.read(lambda unit: armed_for_session(unit.conn, session_id))
        if not armed:
            self._forget(session_id)

    def _forget(self, session_id: str) -> None:
        """The conversation is not a worker's (any more): drop what is known of it."""
        self._cancel(session_id, "rest", "stall", "bg", "limit")
        watch = self._watches.pop(session_id, None)
        if watch is not None:
            watch.limit = None

    def spawn_in_order(self, session_id: str, step: Callable[[], Awaitable[None]]) -> None:
        """Run `step` after what was started before it for the same conversation (the events of
        one conversation are handled in order, one at a time)."""

        self._spawn(self.run_in_order(session_id, step))

    async def run_in_order(self, session_id: str, step: Callable[[], Awaitable[None]]) -> None:
        """`step`, once what is running for this conversation has finished."""
        async with self._lock(session_id):
            await step()

    def spawn(self, coroutine: Awaitable[None]) -> None:
        """Run a step of the observation in the background (it is awaited by `settled` and cancelled
        by `aclose`)."""
        self._spawn(coroutine)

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
            logger.error("Falha ao observar um worker", exc_info=task.exception())

    async def settled(self) -> None:
        """Wait until no step of the observation is in flight (timers do not count)."""
        while self._tasks:
            pending = [task for task in self._tasks if not task.done()]
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            else:
                # Finished, but the loop has not yet run the callback that forgets them: awaiting
                # a gather of finished tasks would not give it the chance.
                await asyncio.sleep(0)

    async def aclose(self) -> None:
        """Cancel every timer and step in flight; nothing is left running."""
        self._closed = True
        for handle in list(self._timers.values()):
            handle.cancel()
        self._timers.clear()
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._watches.clear()
        self._locks.clear()
