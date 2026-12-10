"""Dispatches: one attempt of a Task by an agent, its report, its failures and the breaker.

A Dispatch is the authority for `worker_done`. It is `pending` while the worker starts,
`dispatched` once its turn was seen, and ends `completed`, `failed` or `circuit_broken`. Only a
retry chain (`retry_of`) carries its failure count forward; three failures open the breaker.
The state of the supervised worker of a Dispatch lives in `workers.py`, which builds on the
helpers here.
"""

import json
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from claudio_maestro.orchestration import texts
from claudio_maestro.orchestration.errors import OrchestrationError
from claudio_maestro.orchestration.ids import new_id
from claudio_maestro.orchestration.lifecycle import transition
from claudio_maestro.orchestration.store.questions import close_questions_for_dispatch
from claudio_maestro.orchestration.store.savepoint import savepoint
from claudio_maestro.orchestration.store.tasks import (
    get_task,
    promote_dependents,
    settle_active_dispatches,
)

CIRCUIT_BREAK_FAILURES = 3
DEFAULT_MAX_DEPTH = 4
PROGRESS_NOTE_MAX = 500

ACTIVE_DISPATCH_STATES = ("pending", "dispatched")
# A worker in one of these states still has a process (or an unproven one) behind it.
ACTIVE_WORKER_STATES = ("starting", "start_unknown", "ready", "stopping", "stop_unknown")
SETTLED_WORKER_STATES = ("succeeded", "failed", "stopped", "abandoned")
# The worker states in which `worker_done` can still settle the Dispatch.
UNPROVEN_WORKER_STATES = ("start_unknown", "stop_unknown")
# Mail that a coordinator sends a working worker, and so what continues it after it reported.
FOLLOW_UP_MESSAGE_TYPES = ("status", "dispatch", "handoff")

Clock = Callable[[], float]
Outcome = Literal["succeeded", "failed"]

_WORKER_COLUMNS = frozenset({"stage", "last_error"})


# --- Reading ------------------------------------------------------------------------------------


def get_dispatch(conn: sqlite3.Connection, dispatch_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM orch_dispatches WHERE id = ?", (dispatch_id,)).fetchone()
    return dict(row) if row else None


def require_dispatch(conn: sqlite3.Connection, dispatch_id: str) -> dict:
    dispatch = get_dispatch(conn, dispatch_id)
    if dispatch is None:
        raise OrchestrationError(
            "dispatch_not_found",
            texts.DISPATCH_NOT_FOUND.format(dispatch_id=dispatch_id),
            {"dispatch_id": dispatch_id},
        )
    return dispatch


def latest_dispatch(conn: sqlite3.Connection, task_id: str) -> dict | None:
    """The newest attempt of the Task, whatever its state."""
    row = conn.execute(
        "SELECT * FROM orch_dispatches WHERE task_id = ? ORDER BY rowid DESC LIMIT 1", (task_id,)
    ).fetchone()
    return dict(row) if row else None


def active_dispatch_for_task(conn: sqlite3.Connection, task_id: str) -> dict | None:
    """The newest `pending` or `dispatched` attempt of the Task."""
    row = conn.execute(
        "SELECT * FROM orch_dispatches WHERE task_id = ? AND status IN ('pending', 'dispatched')"
        " ORDER BY rowid DESC LIMIT 1",
        (task_id,),
    ).fetchone()
    return dict(row) if row else None


def active_dispatch_for_session(conn: sqlite3.Connection, session_id: str) -> dict | None:
    """The Dispatch a conversation is working on now (`pending` or `dispatched`), if any."""
    row = conn.execute(
        "SELECT * FROM orch_dispatches WHERE assignee_session_id = ?"
        " AND status IN ('pending', 'dispatched') ORDER BY rowid DESC LIMIT 1",
        (session_id,),
    ).fetchone()
    return dict(row) if row else None


# How many Dispatches `creator_line` climbs through: a worker that starts a worker is one level more.
CREATOR_HOPS = 100


@dataclass(frozen=True)
class CreatorLine:
    """A Dispatch and the ones that started it, from the Dispatch itself up. `end` says why the climb
    stopped: `root` (the last one was started by a conversation, not by a Dispatch), `gone` (the
    Dispatch that started the last one is no longer there), `loop` (it started itself again: `again`
    is the Dispatch met a second time) or `limit` (more levels than `CREATOR_HOPS`)."""

    dispatches: list[dict]
    end: Literal["root", "gone", "loop", "limit"]
    again: dict | None = None


def latest_worker_dispatch(
    conn: sqlite3.Connection, session_id: str, *, active: bool = False
) -> dict | None:
    """The newest Dispatch of the conversation that `worker-start` made (it has an `orch_workers`
    row), the active one when `active`. A Dispatch sent to an existing chat (`dispatch --to
    session:`) makes it no worker and is not counted: the bots' lines of workers start here."""
    states = ", ".join("?" for _ in ACTIVE_DISPATCH_STATES)
    row = conn.execute(
        "SELECT d.* FROM orch_dispatches d JOIN orch_workers w ON w.dispatch_id = d.id"
        " WHERE d.assignee_session_id = ?"
        + (f" AND d.status IN ({states})" if active else "")
        + " ORDER BY d.rowid DESC LIMIT 1",
        (session_id, *(ACTIVE_DISPATCH_STATES if active else ())),
    ).fetchone()
    return dict(row) if row else None


def creator_line(
    conn: sqlite3.Connection, first: dict, *, hops: int = CREATOR_HOPS, workers_only: bool = False
) -> CreatorLine:
    """Climbs from `first` through `creator_dispatch_id`, each Dispatch once, at most `hops` of them.
    The one climb the bots' lines of workers share (`started_for_bot`, `acting_sender`, the
    `worktree ps` bot of a conversation and `bots.rpc`). With `workers_only` the climb stops, as at
    a root, before a Dispatch no `worker-start` made: the chat that holds it acted by itself, and
    the `creator_session_id` of the Dispatch below is that chat."""
    line = [first]
    seen = {first["id"]}
    while True:
        creator = line[-1].get("creator_dispatch_id")
        if not creator:
            return CreatorLine(line, "root")
        if creator in seen:
            return CreatorLine(line, "loop", next(d for d in line if d["id"] == creator))
        if len(line) >= hops:
            return CreatorLine(line, "limit")
        row = conn.execute("SELECT * FROM orch_dispatches WHERE id = ?", (creator,)).fetchone()
        if row is None:
            return CreatorLine(line, "gone")
        if workers_only and not conn.execute(
            "SELECT 1 FROM orch_workers WHERE dispatch_id = ?", (creator,)
        ).fetchone():
            return CreatorLine(line, "root")
        line.append(dict(row))
        seen.add(creator)


def takes_follow_up(dispatch_status: str, worker_state: str | None) -> bool:
    """Whether a Dispatch that is over continues as a follow-up: it completed or failed and its worker
    (if it has one) settled. The rule of `prepare_follow_up`, and what the bots' notes read."""
    return dispatch_status in ("completed", "failed") and (
        worker_state is None or worker_state in ("succeeded", "failed")
    )


def get_worker(conn: sqlite3.Connection, dispatch_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM orch_workers WHERE dispatch_id = ?", (dispatch_id,)).fetchone()
    if row is None:
        return None
    worker = dict(row)
    if worker["start_options"] is not None:
        worker["start_options"] = json.loads(worker["start_options"])
    return worker


def max_depth_check(depth: int, limit: int) -> int:
    """`depth` as is when a worker may start at that depth (a root coordinator is 0, its first
    workers are 1), else `nested_worker_depth_exceeded` with the text the agent reads."""
    if depth > limit:
        raise OrchestrationError(
            "nested_worker_depth_exceeded",
            texts.depth_exceeded(depth=depth, max_depth=limit),
            {
                "effects_applied": False,
                "next_steps": [texts.DEPTH_NEXT_FINISH, texts.DEPTH_NEXT_RAISE],
            },
        )
    return depth


# --- Starting an attempt ---------------------------------------------------------------------------


def claim_task_for_start(
    conn: sqlite3.Connection, task_id: str, *, retry_of: str | None = None
) -> dict:
    """Check that the Task can start now, and return `{"prior_failures": n}`.

    Without `retry_of` the Task must be `ready` and a fresh series begins at zero failures. With
    it, the Dispatch named must be the Task's newest, already ended (its worker `failed`,
    `stopped` or `abandoned`; a Dispatch with no worker, `failed`) and the Task `failed`,
    `blocked` or `ready`; only that chain inherits the failure count. A `circuit_broken`
    Dispatch is never retried. Anything else is `task_not_startable`.
    """
    task = get_task(conn, task_id)
    if task is None:
        raise OrchestrationError(
            "task_not_found", texts.TASK_NOT_FOUND.format(task_id=task_id), {"task_id": task_id}
        )
    if retry_of is None:
        if task["status"] != "ready":
            raise _not_startable(
                task_id,
                texts.TASK_NOT_READY.format(task_id=task_id, task_status=task['status']),
            )
        return {"prior_failures": 0}
    prior = get_dispatch(conn, retry_of)
    if prior is not None and prior["task_id"] == task_id and prior["status"] == "circuit_broken":
        raise _not_startable(
            task_id,
            texts.BREAKER_REFUSED.format(
                task_id=task_id,
                failures=prior["failure_count"],
                last_error=prior["last_failure"] or "desconhecido",
            ),
            retry_of,
            failures=prior["failure_count"],
        )
    worker = get_worker(conn, retry_of) if prior is not None else None
    ended = (
        worker["state"] in ("failed", "stopped", "abandoned")
        if worker is not None
        else prior is not None and prior["status"] == "failed"
    )
    latest = latest_dispatch(conn, task_id)
    if (
        prior is None
        or prior["task_id"] != task_id
        or latest is None
        or latest["id"] != prior["id"]
        or not ended
        or task["status"] not in ("failed", "blocked", "ready")
    ):
        raise _not_startable(
            task_id, texts.TASK_RETRY_REFUSED.format(task_id=task_id, retry_of=retry_of), retry_of
        )
    return {"prior_failures": prior["failure_count"]}


# What a Dispatch started for an item of a bot keeps as its `origin_ref`: `bot-item:<uid>`.
BOT_ITEM_ORIGIN = "bot-item:"


def create_dispatch(
    conn: sqlite3.Connection,
    task_id: str,
    assignee_session_id: str,
    *,
    creator_session_id: str | None,
    creator_dispatch_id: str | None = None,
    retry_of: str | None = None,
    depth: int,
    follow_up_of: str | None = None,
    status: Literal["pending", "dispatched"] = "pending",
    origin_ref: str | None = None,
    clock: Clock = time.time,
) -> dict:
    """Give the Task to a conversation: write the Dispatch and move the Task to `dispatched`.

    The Task must pass `claim_task_for_start` (a plain start needs it `ready`), and the agent
    must have no active Dispatch (`terminal_busy`). `depth` is the one this worker will have
    (the caller checked it with `max_depth_check`). A supervised start leaves the Dispatch
    `pending` until `mark_worker_ready`; a Task handed to an agent that already works
    (`status="dispatched"`, the low-level `dispatch`) has no turn to wait for.

    `origin_ref` says where the work comes from (`BOT_ITEM_ORIGIN` + the uid of the item a bot started
    the worker for).

    The failure count differs by path, as in Orca: a supervised start (`pending`) inherits only
    its `retry_of` chain, so reopening a Task begins a new series; the low-level `dispatch` has
    no `--retry-of` and inherits the highest `failure_count` of every attempt of the Task, so a
    worker closed over and over still opens the breaker on the third time.
    """
    if not isinstance(depth, int) or depth < 1:
        raise OrchestrationError(
            "invalid_argument",
            texts.DEPTH_INVALID.format(depth=depth),
            {"depth": depth},
        )
    if status not in ACTIVE_DISPATCH_STATES:
        raise OrchestrationError(
            "invalid_argument", texts.DISPATCH_BIRTH_STATE.format(status=status), {"status": status}
        )
    now = int(clock())
    with savepoint(conn):
        claim = claim_task_for_start(conn, task_id, retry_of=retry_of)
        busy = active_dispatch_for_session(conn, assignee_session_id)
        if busy is not None:
            raise OrchestrationError(
                "terminal_busy",
                texts.TERMINAL_BUSY.format(assignee_session_id=assignee_session_id, busy_id=busy['id'], busy_task_id=busy['task_id']),
                {"session_id": assignee_session_id, "dispatch_id": busy["id"], "task_id": busy["task_id"]},
            )
        task = get_task(conn, task_id) or {}
        failure_count = claim["prior_failures"]
        if status == "dispatched":
            worst = conn.execute(
                "SELECT MAX(failure_count) FROM orch_dispatches WHERE task_id = ?", (task_id,)
            ).fetchone()[0]
            failure_count = max(failure_count, worst or 0)
        dispatch_id = new_id("ctx")
        conn.execute(
            "INSERT INTO orch_dispatches (id, run_id, task_id, assignee_session_id,"
            " retry_of_dispatch_id, creator_dispatch_id, creator_session_id, status, failure_count,"
            " depth, dispatched_at, created_at, follow_up_of_dispatch_id, origin_ref)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                dispatch_id,
                task["run_id"],
                task_id,
                assignee_session_id,
                retry_of,
                creator_dispatch_id,
                creator_session_id,
                status,
                failure_count,
                depth,
                now,
                now,
                follow_up_of,
                origin_ref,
            ),
        )
        move_task(conn, task_id, "dispatched", now=now)
    return get_dispatch(conn, dispatch_id) or {}


# --- The report of the worker ---------------------------------------------------------------------------


def settle_worker_report(
    conn: sqlite3.Connection,
    *,
    task_id: str,
    dispatch_id: str,
    sender_session_id: str | None,
    outcome: Outcome,
    body: str,
    clock: Clock = time.time,
    auto_release: bool = False,
) -> dict:
    """Settle the Task and the Dispatch from a `worker_done`, all or nothing.

    `succeeded` takes the Dispatch and the Task to `completed` and promotes the dependents;
    `failed` takes both to `failed` with `body` as the failure (it does not count in the
    breaker). The worker (if supervised) ends `succeeded` or `failed`, and the questions of the
    Dispatch close. The same report again is `{"duplicate": True}` and changes nothing.

    A refusal comes back as `{"action": "rejected", "code", "reason"}` instead of an exception,
    because the report is recorded as mail first: `unknown_task`, `unknown_dispatch`,
    `task_dispatch_mismatch`, `sender_not_assignee`, `dispatch_inactive` (the worker is
    stopping), `inactive_dispatch` (already settled, or another attempt of the Task still has a
    live worker), `stale_dispatch` (not the Task's current attempt). A worker whose start or
    stop is unproven still reports: its report outranks the uncertainty.

    A supervised worker rests from the report on, and with `auto_release` it is also armed to be
    closed by itself (`release_state = 'armed'`, count suspended while it works), unless it was
    already armed, kept open or released. The report that repeats settles nothing, so it never
    extends the count (REF 7.6).
    """
    if outcome not in ("succeeded", "failed"):
        raise OrchestrationError(
            "invalid_argument",
            texts.OUTCOME_INVALID.format(outcome=outcome),
            {"outcome": outcome},
        )
    task = get_task(conn, task_id)
    if task is None:
        return _rejected("unknown_task", texts.REPORT_TASK_UNKNOWN.format(task_id=task_id))
    dispatch = get_dispatch(conn, dispatch_id)
    if dispatch is None:
        return _rejected("unknown_dispatch", texts.REPORT_DISPATCH_UNKNOWN.format(dispatch_id=dispatch_id))
    if dispatch["task_id"] != task_id:
        return _rejected(
            "task_dispatch_mismatch",
            texts.REPORT_DISPATCH_OTHER_TASK.format(
                dispatch_id=dispatch_id, owner_task_id=dispatch["task_id"], task_id=task_id
            ),
        )
    if sender_session_id is None or dispatch["assignee_session_id"] != sender_session_id:
        return _rejected(
            "sender_not_assignee",
            texts.REPORT_NOT_ASSIGNEE.format(dispatch_id=dispatch_id),
        )
    worker = get_worker(conn, dispatch_id)
    worker_state = worker["state"] if worker else None
    if worker_state == "stopping":
        return _rejected(
            "dispatch_inactive",
            texts.REPORT_WORKER_STOPPING.format(dispatch_id=dispatch_id),
        )
    expected = "completed" if outcome == "succeeded" else "failed"
    settled_status = "failed" if dispatch["status"] == "circuit_broken" else dispatch["status"]
    if settled_status == expected and task["status"] == expected:
        return {"action": "settled", "outcome": outcome, "duplicate": True, "promoted": []}
    unproven = worker_state in UNPROVEN_WORKER_STATES
    reconnecting = dispatch["status"] in ACTIVE_DISPATCH_STATES and task["status"] == "blocked" and unproven
    reporting_start = (
        dispatch["status"] == "pending" and task["status"] == "dispatched" and worker_state == "starting"
    )
    previous_dispatch = dispatch["status"] if reconnecting or reporting_start else "dispatched"
    previous_task = "blocked" if reconnecting else "dispatched"
    if dispatch["status"] != previous_dispatch or task["status"] != previous_task:
        return _rejected(
            "inactive_dispatch",
            texts.REPORT_DISPATCH_SETTLED.format(dispatch_id=dispatch_id, task_id=task_id),
        )
    rival = _conflicting_active_attempt(conn, task_id, dispatch_id)
    if rival is not None:
        return _rejected(
            "inactive_dispatch",
            texts.REPORT_RIVAL_ACTIVE.format(task_id=task_id, rival=rival, dispatch_id=dispatch_id),
        )
    latest = active_dispatch_for_task(conn, task_id)
    if worker is None and (latest is None or latest["id"] != dispatch_id):
        return _rejected(
            "stale_dispatch",
            texts.REPORT_DISPATCH_STALE.format(dispatch_id=dispatch_id, task_id=task_id),
        )
    now = int(clock())
    failure = body if outcome == "failed" else None
    with savepoint(conn):
        siblings = [
            row["id"]
            for row in conn.execute(
                "SELECT id FROM orch_dispatches WHERE task_id = ? AND id <> ?"
                " AND status IN ('pending', 'dispatched')",
                (task_id, dispatch_id),
            )
        ]
        if reconnecting:
            move_task(conn, task_id, "dispatched", now=now)
        close_dispatch(conn, dispatch, expected, last_failure=failure, clock=clock)
        move_task(conn, task_id, expected, now=now, result=body)
        promoted = promote_dependents(conn, task_id) if outcome == "succeeded" else []
        if worker is not None:
            _settle_reporting_worker(conn, dispatch_id, outcome, unproven or reporting_start, now)
            conn.execute(
                "UPDATE orch_workers SET presence = 'resting' WHERE dispatch_id = ?", (dispatch_id,)
            )
            if auto_release:
                conn.execute(
                    "UPDATE orch_workers SET release_state = 'armed', auto_release_at = NULL"
                    " WHERE dispatch_id = ? AND release_state IS NULL",
                    (dispatch_id,),
                )
        settle_active_dispatches(conn, task_id, expected, failure, clock=clock)
        close_questions_for_dispatch(conn, dispatch_id, clock=clock)
        for sibling in siblings:
            close_questions_for_dispatch(conn, sibling, clock=clock)
        mark_unread_follow_up_mail(conn, dispatch_id, clock=clock)
    return {"action": "settled", "outcome": outcome, "duplicate": False, "promoted": promoted}


def _settle_reporting_worker(
    conn: sqlite3.Connection, dispatch_id: str, outcome: Outcome, needs_proof: bool, now: int
) -> None:
    if outcome == "succeeded":
        if needs_proof:
            # The report is the proof the start (or stop) never gave.
            set_worker_state(conn, dispatch_id, "ready", last_error=None)
            conn.execute(
                "UPDATE orch_workers SET ready_at = COALESCE(ready_at, ?) WHERE dispatch_id = ?",
                (now, dispatch_id),
            )
        set_worker_state(conn, dispatch_id, "succeeded", stage="settled")
    else:
        set_worker_state(conn, dispatch_id, "failed", stage="settled")


def _conflicting_active_attempt(conn: sqlite3.Connection, task_id: str, dispatch_id: str) -> str | None:
    """Another active attempt of the Task whose worker still runs: its result is still to come."""
    row = conn.execute(
        "SELECT d.id FROM orch_dispatches d JOIN orch_workers w ON w.dispatch_id = d.id"
        " WHERE d.task_id = ? AND d.id <> ? AND d.status IN ('pending', 'dispatched')"
        " AND w.state IN ('starting', 'start_unknown', 'ready', 'stopping', 'stop_unknown')"
        " ORDER BY d.rowid DESC LIMIT 1",
        (task_id, dispatch_id),
    ).fetchone()
    return row["id"] if row else None


# --- A worker that did not report ----------------------------------------------------------------------


def fail_dispatch(
    conn: sqlite3.Connection,
    dispatch_id: str,
    *,
    reason: str,
    termination_reason: str | None = None,
    worker_process_exited: bool = False,
    worker_stage: str | None = None,
    clock: Clock = time.time,
) -> dict:
    """Close an active Dispatch as failed: one more failure, `circuit_broken` on the third, and
    the Task back to `ready` (or `failed` when the breaker opened) unless another attempt runs.

    A worker still alive refuses it (`task_not_startable`) unless `worker_process_exited`, which
    says the process is gone and ends the worker as `failed` (`worker_stage`, default
    `process_exited`). A Dispatch already settled is returned as it is.
    """
    dispatch = require_dispatch(conn, dispatch_id)
    worker = get_worker(conn, dispatch_id)
    alive = worker is not None and worker["state"] in ACTIVE_WORKER_STATES
    if alive and not worker_process_exited:
        raise _not_startable(
            dispatch["task_id"],
            texts.DISPATCH_WORKER_ACTIVE.format(dispatch_id=dispatch_id),
            dispatch_id,
        )
    if dispatch["status"] not in ACTIVE_DISPATCH_STATES:
        return dispatch
    now = int(clock())
    failures = dispatch["failure_count"] + 1
    status = "circuit_broken" if failures >= CIRCUIT_BREAK_FAILURES else "failed"
    with savepoint(conn):
        close_dispatch(
            conn,
            dispatch,
            status,
            failure_count=failures,
            last_failure=reason,
            termination_reason=termination_reason,
            clock=clock,
        )
        if worker is not None and worker_process_exited and alive:
            set_worker_state(
                conn, dispatch_id, "failed", stage=worker_stage or "process_exited", last_error=reason
            )
        # A late failure must not reopen a Task that was completed or retried meanwhile.
        task = get_task(conn, dispatch["task_id"])
        if (
            task is not None
            and task["status"] == "dispatched"
            and active_dispatch_for_task(conn, dispatch["task_id"]) is None
        ):
            move_task(conn, dispatch["task_id"], "failed" if status == "circuit_broken" else "ready", now=now)
        close_questions_for_dispatch(conn, dispatch_id, clock=clock)
    return get_dispatch(conn, dispatch_id) or {}


# --- Heartbeat and progress ---------------------------------------------------------------------------------


def heartbeat(conn: sqlite3.Connection, dispatch_id: str, *, clock: Clock = time.time) -> bool:
    """Record that the worker is alive. Only a `dispatched` Dispatch takes it (a late beat from a
    settled one must not mask a hung retry); returns whether it did."""
    updated = conn.execute(
        "UPDATE orch_dispatches SET last_heartbeat_at = ? WHERE id = ? AND status = 'dispatched'",
        (int(clock()), dispatch_id),
    )
    return updated.rowcount == 1


def set_progress_note(
    conn: sqlite3.Connection, dispatch_id: str, note: str, *, clock: Clock = time.time
) -> None:
    """The passive progress line of an active Dispatch: 1 to 500 characters."""
    dispatch = require_dispatch(conn, dispatch_id)
    text = note.strip()
    if not text or len(text) > PROGRESS_NOTE_MAX:
        raise OrchestrationError(
            "invalid_argument",
            texts.PROGRESS_NOTE_LENGTH.format(progress_note_max=PROGRESS_NOTE_MAX),
            {"length": len(text)},
        )
    if dispatch["status"] not in ACTIVE_DISPATCH_STATES:
        raise OrchestrationError(
            "dispatch_inactive",
            texts.NOTE_DISPATCH_INACTIVE.format(dispatch_id=dispatch_id),
            {"dispatch_id": dispatch_id},
        )
    conn.execute(
        "UPDATE orch_dispatches SET progress_note = ?, progress_updated_at = ? WHERE id = ?",
        (text, int(clock()), dispatch_id),
    )


def mark_unread_follow_up_mail(
    conn: sqlite3.Connection, dispatch_id: str, *, clock: Clock = time.time
) -> None:
    """Stamp `follow_up_mail_at` when the Dispatch has unread coordinator mail (status, dispatch or
    handoff) it never got to read: that mail is what continues the worker after its report."""
    types = ", ".join("?" for _ in FOLLOW_UP_MESSAGE_TYPES)
    conn.execute(
        "UPDATE orch_dispatches SET follow_up_mail_at = ? WHERE id = ? AND EXISTS ("
        "  SELECT 1 FROM orch_messages WHERE to_address = 'dispatch:' || orch_dispatches.id"
        f"  AND read = 0 AND type IN ({types}))",
        (int(clock()), dispatch_id, *FOLLOW_UP_MESSAGE_TYPES),
    )


# --- Helpers shared with workers.py --------------------------------------------------------------------------


def close_dispatch(
    conn: sqlite3.Connection,
    dispatch: dict,
    status: str,
    *,
    last_failure: str | None = None,
    failure_count: int | None = None,
    termination_reason: str | None = None,
    clock: Clock = time.time,
) -> None:
    """End an active Dispatch in `status`: revoke its capability and stamp when it ended.

    `dispatch` is the row as read. What is left `None` keeps the value it had.
    """
    now = int(clock())
    transition(conn, "dispatch", dispatch["id"], status)
    conn.execute(
        "UPDATE orch_dispatches SET completed_at = ?, capability_revoked_at = ?, last_failure = ?,"
        " failure_count = ?, termination_reason = ? WHERE id = ?",
        (
            dispatch["completed_at"] if dispatch["completed_at"] is not None else now,
            dispatch["capability_revoked_at"] if dispatch["capability_revoked_at"] is not None else now,
            last_failure if last_failure is not None else dispatch["last_failure"],
            failure_count if failure_count is not None else dispatch["failure_count"],
            termination_reason if termination_reason is not None else dispatch["termination_reason"],
            dispatch["id"],
        ),
    )


def move_task(
    conn: sqlite3.Connection, task_id: str, status: str, *, now: int, result: str | None = None
) -> None:
    """Move a Task along an edge of the lifecycle. `completed_at` is set on `completed` and
    `failed`, and cleared on any other state; `result` is only written when given."""
    transition(conn, "task", task_id, status)
    conn.execute(
        "UPDATE orch_tasks SET completed_at = ?, result = COALESCE(?, result) WHERE id = ?",
        (now if status in ("completed", "failed") else None, result, task_id),
    )


def reconcile_task_after_interruption(
    conn: sqlite3.Connection, task_id: str, dispatch_id: str, *, now: int
) -> None:
    """A stopped or abandoned attempt leaves its Task `dispatched` when another attempt is active,
    else `blocked`."""
    task = get_task(conn, task_id)
    if task is None or task["status"] not in ("dispatched", "blocked"):
        return
    other = conn.execute(
        "SELECT 1 FROM orch_dispatches WHERE task_id = ? AND id <> ?"
        " AND status IN ('pending', 'dispatched')",
        (task_id, dispatch_id),
    ).fetchone()
    status = "dispatched" if other else "blocked"
    if task["status"] != status:
        move_task(conn, task_id, status, now=now)


def set_worker_state(conn: sqlite3.Connection, dispatch_id: str, to: str, **columns: str | None) -> None:
    """Move a worker along its lifecycle and set `stage` and/or `last_error` with it."""
    unknown = set(columns) - _WORKER_COLUMNS
    if unknown:
        raise ValueError(f"Unknown worker columns: {sorted(unknown)}")
    transition(conn, "worker", dispatch_id, to)
    if columns:
        assignments = ", ".join(f"{name} = ?" for name in columns)
        conn.execute(
            f"UPDATE orch_workers SET {assignments} WHERE dispatch_id = ?",
            (*columns.values(), dispatch_id),
        )


def _rejected(code: str, reason: str) -> dict:
    return {"action": "rejected", "code": code, "reason": reason}


def _not_startable(
    task_id: str, message: str, dispatch_id: str | None = None, *, failures: int | None = None
) -> OrchestrationError:
    data: dict = {"task_id": task_id}
    if dispatch_id is not None:
        data["dispatch_id"] = dispatch_id
    if failures is not None:
        data["failures"] = failures
    return OrchestrationError("task_not_startable", message, data)
