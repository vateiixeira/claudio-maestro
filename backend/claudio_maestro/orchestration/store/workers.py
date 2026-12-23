"""Workers: the supervision of the agent behind a Dispatch (start, stop, abandon).

A worker is the `orch_workers` row of a Dispatch the Maestro started itself. It moves along
`starting -> ready -> (stopping ->) succeeded | failed | stopped | abandoned`, with
`start_unknown` and `stop_unknown` for the moments the outcome could not be observed. The
Dispatch and the Task follow it; `dispatches.py` holds what they share.
"""

import hashlib
import json
import sqlite3
import time
from collections.abc import Callable

from claudio_maestro.orchestration import texts
from claudio_maestro.orchestration.errors import OrchestrationError
from claudio_maestro.orchestration.lifecycle import transition
from claudio_maestro.orchestration.store.dispatches import (
    ACTIVE_DISPATCH_STATES,
    ACTIVE_WORKER_STATES,
    CIRCUIT_BREAK_FAILURES,
    SETTLED_WORKER_STATES,
    active_dispatch_for_task,
    close_dispatch,
    get_dispatch,
    get_worker,
    latest_dispatch,
    mark_unread_follow_up_mail,
    move_task,
    reconcile_task_after_interruption,
    require_dispatch,
    set_worker_state,
)
from claudio_maestro.orchestration.store.questions import close_questions_for_dispatch
from claudio_maestro.orchestration.store.savepoint import savepoint
from claudio_maestro.orchestration.store.tasks import get_task

__all__ = [
    "CARRIED_MAIL",
    "KEPT_BY_PERSON",
    "KEPT_BY_REQUEST",
    "abandon",
    "arm_deadline",
    "armed_for_session",
    "begin_stop",
    "create_worker",
    "fail_worker_start",
    "get_worker",
    "has_active_worker",
    "last_sequence",
    "mail_mark",
    "mark_quiet",
    "mark_start_unknown",
    "mark_worker_ready",
    "next_release_deadline",
    "retain",
    "set_presence",
    "stable_report_id",
    "stop_outcome",
    "unstarted_mail",
    "worker_presence",
]

Clock = Callable[[], float]

# The key of `start_options` with the ids of the unread messages a follow-up was made of.
CARRIED_MAIL = "unread_mail"

START_UNKNOWN_DEFAULT = texts.WORKER_START_UNKNOWN
STOP_UNKNOWN_DEFAULT = texts.WORKER_STOP_UNKNOWN


def create_worker(
    conn: sqlite3.Connection,
    dispatch_id: str,
    *,
    stage: str = "accepted",
    worktree_path: str | None = None,
    start_options: dict | None = None,
) -> dict:
    """Start supervising the agent of an active Dispatch: the worker begins `starting`."""
    dispatch = require_dispatch(conn, dispatch_id)
    if dispatch["status"] not in ACTIVE_DISPATCH_STATES:
        raise OrchestrationError(
            "dispatch_inactive",
            texts.WORKER_DISPATCH_INACTIVE.format(dispatch_id=dispatch_id),
            {"dispatch_id": dispatch_id},
        )
    if get_worker(conn, dispatch_id) is not None:
        raise OrchestrationError(
            "invalid_argument",
            texts.WORKER_EXISTS.format(dispatch_id=dispatch_id),
            {"dispatch_id": dispatch_id},
        )
    conn.execute(
        "INSERT INTO orch_workers (dispatch_id, state, stage, worktree_path, start_options)"
        " VALUES (?, 'starting', ?, ?, ?)",
        (
            dispatch_id,
            stage,
            worktree_path,
            None if start_options is None else json.dumps(start_options),
        ),
    )
    return get_worker(conn, dispatch_id) or {}


def unstarted_mail(conn: sqlite3.Connection, dispatch_id: str) -> list[str]:
    """The messages the Task of a follow-up carries (`continue_unread_mail`), while its worker was
    not seen starting: nobody can say they were read."""
    worker = get_worker(conn, dispatch_id)
    if worker is None or worker["ready_at"] is not None:
        return []
    return list((worker["start_options"] or {}).get(CARRIED_MAIL, []))


def has_active_worker(conn: sqlite3.Connection, task_id: str) -> bool:
    """Whether a supervised worker of the Task is still alive, or at least unproven dead.

    It feeds the `active_worker` guard of `update_task_status` and `create_gate`.
    """
    marks = ", ".join("?" for _ in ACTIVE_WORKER_STATES)
    row = conn.execute(
        "SELECT 1 FROM orch_workers w JOIN orch_dispatches d ON d.id = w.dispatch_id"
        f" WHERE d.task_id = ? AND w.state IN ({marks}) LIMIT 1",
        (task_id, *ACTIVE_WORKER_STATES),
    ).fetchone()
    return row is not None


# --- Start ----------------------------------------------------------------------------------------


def mark_worker_ready(
    conn: sqlite3.Connection, dispatch_id: str, *, clock: Clock = time.time
) -> dict:
    """The worker's turn was seen: the Dispatch goes `pending -> dispatched` and the worker
    `starting` (or `start_unknown`) `-> ready`. Seeing it after an unknown start lifts the block
    the doubt put on the Task."""
    dispatch = get_dispatch(conn, dispatch_id)
    worker = get_worker(conn, dispatch_id)
    origin = worker["state"] if worker else None
    if dispatch is None or dispatch["status"] != "pending" or origin not in ("starting", "start_unknown"):
        raise OrchestrationError(
            "dispatch_inactive",
            texts.WORKER_NOT_STARTING_OR_UNKNOWN.format(dispatch_id=dispatch_id),
            {"dispatch_id": dispatch_id},
        )
    with savepoint(conn):
        transition(conn, "dispatch", dispatch_id, "dispatched")
        if origin == "start_unknown":
            set_worker_state(conn, dispatch_id, "ready", stage="input_accepted", last_error=None)
            task = get_task(conn, dispatch["task_id"])
            if task is not None and task["status"] == "blocked":
                move_task(conn, dispatch["task_id"], "dispatched", now=int(clock()))
        else:
            set_worker_state(conn, dispatch_id, "ready", stage="input_accepted")
        conn.execute(
            "UPDATE orch_workers SET ready_at = COALESCE(ready_at, ?) WHERE dispatch_id = ?",
            (int(clock()), dispatch_id),
        )
    return get_worker(conn, dispatch_id) or {}


def fail_worker_start(
    conn: sqlite3.Connection,
    dispatch_id: str,
    error: str,
    *,
    stage: str = "start_failed",
    clock: Clock = time.time,
) -> dict:
    """The start failed: the Dispatch fails (one more failure; `circuit_broken` on the third),
    the worker too, and the Task goes to `failed` unless another attempt is active. A start that
    never ran still counts toward the breaker, or a loop of failed starts would never end."""
    dispatch = get_dispatch(conn, dispatch_id)
    worker = get_worker(conn, dispatch_id)
    if dispatch is None or worker is None or worker["state"] != "starting":
        raise OrchestrationError(
            "dispatch_inactive",
            texts.WORKER_NOT_STARTING.format(dispatch_id=dispatch_id),
            {"dispatch_id": dispatch_id},
        )
    now = int(clock())
    failures = dispatch["failure_count"] + 1
    with savepoint(conn):
        close_dispatch(
            conn,
            dispatch,
            "circuit_broken" if failures >= CIRCUIT_BREAK_FAILURES else "failed",
            failure_count=failures,
            last_failure=error,
            clock=clock,
        )
        set_worker_state(conn, dispatch_id, "failed", stage=stage, last_error=error)
        task = get_task(conn, dispatch["task_id"])
        if (
            task is not None
            and task["status"] != "completed"
            and active_dispatch_for_task(conn, dispatch["task_id"]) is None
        ):
            move_task(conn, dispatch["task_id"], "failed", now=now)
        close_questions_for_dispatch(conn, dispatch_id, clock=clock)
    return get_worker(conn, dispatch_id) or {}


def mark_start_unknown(
    conn: sqlite3.Connection,
    dispatch_id: str,
    *,
    reason: str | None = None,
    stage: str = "start_unknown",
    clock: Clock = time.time,
) -> dict:
    """The turn of the worker could not be observed. It keeps its authority (its questions stay
    open and its report is still accepted), and the Task `dispatched` waits as `blocked`."""
    dispatch = get_dispatch(conn, dispatch_id)
    worker = get_worker(conn, dispatch_id)
    if dispatch is None or worker is None or worker["state"] != "starting":
        raise OrchestrationError(
            "dispatch_inactive",
            texts.WORKER_NOT_STARTING.format(dispatch_id=dispatch_id),
            {"dispatch_id": dispatch_id},
        )
    with savepoint(conn):
        set_worker_state(
            conn, dispatch_id, "start_unknown", stage=stage, last_error=reason or START_UNKNOWN_DEFAULT
        )
        task = get_task(conn, dispatch["task_id"])
        if task is not None and task["status"] == "dispatched":
            move_task(conn, dispatch["task_id"], "blocked", now=int(clock()))
    return get_worker(conn, dispatch_id) or {}


# --- Stop and abandon ---------------------------------------------------------------------------------


def begin_stop(conn: sqlite3.Connection, dispatch_id: str, *, clock: Clock = time.time) -> dict:
    """`worker-stop` asks the worker to stop: it goes `stopping` (it can no longer report), the
    capability of the Dispatch is revoked, its questions close and the Task is left `blocked`
    (or `dispatched`, when another attempt is active). Returns `{"disposition", "worker",
    "dispatch"}`: `stopping`, `already_settled`, or `context_only` for a Dispatch with no worker,
    which is released at once.
    """
    dispatch = require_dispatch(conn, dispatch_id)
    worker = get_worker(conn, dispatch_id)
    now = int(clock())
    if worker is None:
        with savepoint(conn):
            return _release_without_worker(conn, dispatch, "stopped", clock)
    if worker["state"] in SETTLED_WORKER_STATES:
        return {"disposition": "already_settled", "worker": worker, "dispatch": dispatch}
    if worker["state"] not in ("starting", "start_unknown", "ready"):
        raise OrchestrationError(
            "dispatch_inactive",
            texts.WORKER_CANNOT_STOP.format(dispatch_id=dispatch_id, worker_state=worker['state']),
            {"dispatch_id": dispatch_id, "state": worker["state"]},
        )
    with savepoint(conn):
        set_worker_state(conn, dispatch_id, "stopping", stage="stop_requested")
        conn.execute(
            "UPDATE orch_dispatches SET capability_revoked_at = COALESCE(capability_revoked_at, ?)"
            " WHERE id = ?",
            (now, dispatch_id),
        )
        reconcile_task_after_interruption(conn, dispatch["task_id"], dispatch_id, now=now)
        close_questions_for_dispatch(conn, dispatch_id, clock=clock)
    return {
        "disposition": "stopping",
        "worker": get_worker(conn, dispatch_id),
        "dispatch": get_dispatch(conn, dispatch_id),
    }


def stop_outcome(
    conn: sqlite3.Connection,
    dispatch_id: str,
    confirmed: bool,
    *,
    reason: str | None = None,
    clock: Clock = time.time,
) -> dict:
    """What came of the stop. Confirmed (the process is gone): the worker is `stopped` and its
    Dispatch fails as `stopped` (no failure counted); the Task stays as `begin_stop` left it.
    Not confirmed: the worker is `stop_unknown`, still holding its Dispatch, and a late report
    can still settle it. Returns the worker."""
    worker = get_worker(conn, dispatch_id)
    dispatch = get_dispatch(conn, dispatch_id)
    allowed = ("stopping", "stop_unknown") if confirmed else ("stopping",)
    if worker is None or dispatch is None or worker["state"] not in allowed:
        raise OrchestrationError(
            "dispatch_inactive",
            texts.WORKER_NOT_STOPPING.format(dispatch_id=dispatch_id),
            {"dispatch_id": dispatch_id},
        )
    now = int(clock())
    with savepoint(conn):
        if not confirmed:
            set_worker_state(
                conn,
                dispatch_id,
                "stop_unknown",
                stage="stop_outcome_unknown",
                last_error=reason or STOP_UNKNOWN_DEFAULT,
            )
        else:
            columns = {"last_error": None} if worker["state"] == "stop_unknown" else {}
            set_worker_state(conn, dispatch_id, "stopped", stage="process_stopped", **columns)
            if dispatch["status"] in ACTIVE_DISPATCH_STATES:
                close_dispatch(conn, dispatch, "failed", last_failure="stopped", clock=clock)
            reconcile_task_after_interruption(conn, dispatch["task_id"], dispatch_id, now=now)
            close_questions_for_dispatch(conn, dispatch_id, clock=clock)
            mark_unread_follow_up_mail(conn, dispatch_id, clock=clock)
    return get_worker(conn, dispatch_id) or {}


def strand_stops(conn: sqlite3.Connection) -> list[str]:
    """After a restart, every worker still `stopping` is `stop_unknown`; return their Dispatch ids.

    A `stopping` row is a stop in flight: the process that began it closes the conversation and
    records the outcome. When the backend restarts in between, nobody is left to do that, and the
    row would refuse both `abandon` and a report forever. Orca tells such a stop apart by the
    `runtime_epoch` that began it and lets another runtime abandon it; the Maestro has no epoch,
    but a restart is exactly when every stop in flight is lost, so it takes them all to the state
    that says the outcome is not known, which `abandon` and a report can leave.
    """
    rows = conn.execute("SELECT dispatch_id FROM orch_workers WHERE state = 'stopping'").fetchall()
    stranded = [row["dispatch_id"] for row in rows]
    with savepoint(conn):
        for dispatch_id in stranded:
            set_worker_state(
                conn, dispatch_id, "stop_unknown", stage="stop_outcome_unknown",
                last_error=texts.WORKER_STOP_RESTARTED,
            )
    return stranded


def abandon(
    conn: sqlite3.Connection,
    dispatch_id: str,
    caller_session_id: str | None,
    *,
    clock: Clock = time.time,
) -> dict:
    """`worker-abandon`: stop supervising and hand the agent back, without waiting for it.

    The worker is `abandoned` (its last error names who did it), the Dispatch fails as
    `abandoned` (no failure counted) and the Task is left `blocked` unless another attempt is
    active. Refused while a stop is in flight (`dispatch_inactive`). Returns `{"disposition",
    "worker", "dispatch", "superseded"}`: `abandoned`, `already_abandoned`, `already_settled` or
    `context_only` (no worker), and `superseded` when a newer attempt of the Task exists.
    """
    dispatch = require_dispatch(conn, dispatch_id)
    worker = get_worker(conn, dispatch_id)
    now = int(clock())
    newest = latest_dispatch(conn, dispatch["task_id"])
    superseded = newest is not None and newest["id"] != dispatch_id
    if worker is None:
        with savepoint(conn):
            released = _release_without_worker(conn, dispatch, "abandoned", clock)
        return {**released, "superseded": superseded}
    if worker["state"] == "stopping":
        raise OrchestrationError(
            "dispatch_inactive",
            texts.WORKER_STOPPING_ABANDON.format(dispatch_id=dispatch_id),
            {"dispatch_id": dispatch_id},
        )
    if worker["state"] in SETTLED_WORKER_STATES:
        disposition = "already_abandoned" if worker["state"] == "abandoned" else "already_settled"
        return {"disposition": disposition, "worker": worker, "dispatch": dispatch, "superseded": superseded}
    who = (
        texts.WORKER_CALLER_SESSION.format(session_id=caller_session_id)
        if caller_session_id else texts.WORKER_CALLER_ANONYMOUS
    )
    note = " ".join(part for part in (worker["last_error"], texts.WORKER_ABANDONED_BY.format(who=who)) if part)
    with savepoint(conn):
        set_worker_state(conn, dispatch_id, "abandoned", stage="abandoned", last_error=note)
        if dispatch["status"] in ACTIVE_DISPATCH_STATES:
            close_dispatch(conn, dispatch, "failed", last_failure="abandoned", clock=clock)
        reconcile_task_after_interruption(conn, dispatch["task_id"], dispatch_id, now=now)
        close_questions_for_dispatch(conn, dispatch_id, clock=clock)
    return {
        "disposition": "abandoned",
        "worker": get_worker(conn, dispatch_id),
        "dispatch": get_dispatch(conn, dispatch_id),
        "superseded": superseded,
    }


def _release_without_worker(
    conn: sqlite3.Connection, dispatch: dict, reason: str, clock: Clock
) -> dict:
    """A Dispatch with no supervised worker (a Task handed to an agent that already worked):
    stopping or abandoning it just fails it with `reason`."""
    if dispatch["status"] in ACTIVE_DISPATCH_STATES:
        close_dispatch(conn, dispatch, "failed", last_failure=reason, clock=clock)
        reconcile_task_after_interruption(
            conn, dispatch["task_id"], dispatch["id"], now=int(clock())
        )
        close_questions_for_dispatch(conn, dispatch["id"], clock=clock)
    return {
        "disposition": "context_only",
        "worker": None,
        "dispatch": get_dispatch(conn, dispatch["id"]),
    }


# --- Presence: what the observation of the session says the worker is doing ----------------------------

PRESENCES = ("working", "resting", "prompt", "gone")
# What is not mail from a person or an agent: notices the Maestro wrote itself.
_SYSTEM_SENDER = "maestro:%"


def worker_presence(conn: sqlite3.Connection, dispatch_id: str) -> dict:
    """`presence`, `rest_generation`, `last_report_at` and `quiet_until_mail` of a worker."""
    row = conn.execute(
        "SELECT presence, rest_generation, last_report_at, quiet_until_mail FROM orch_workers"
        " WHERE dispatch_id = ?",
        (dispatch_id,),
    ).fetchone()
    return dict(row) if row else {
        "presence": None, "rest_generation": 0, "last_report_at": None, "quiet_until_mail": 0,
    }


def set_presence(
    conn: sqlite3.Connection, dispatch_id: str, presence: str, *, bump: bool = True
) -> int:
    """Record what the worker is doing and return its generation. The generation counts the
    changes of presence and the turns, and the reports take their ids from it, so a change that
    only repeats what is known (`bump=False`) must not move it."""
    if presence not in PRESENCES:
        raise ValueError(f"Unknown presence: {presence}")
    conn.execute(
        "UPDATE orch_workers SET presence = ?, rest_generation = rest_generation + ?"
        " WHERE dispatch_id = ?",
        (presence, 1 if bump else 0, dispatch_id),
    )
    return worker_presence(conn, dispatch_id)["rest_generation"]


def last_sequence(conn: sqlite3.Connection) -> int:
    """The sequence of the newest message (0 when there is none)."""
    return conn.execute("SELECT COALESCE(MAX(sequence), 0) AS n FROM orch_messages").fetchone()["n"]


def mail_mark(conn: sqlite3.Connection, dispatch_id: str, session_id: str) -> int:
    """The sequence of the newest message written to the worker by someone (not by the Maestro
    itself): the moment the coordinator last spoke to it."""
    row = conn.execute(
        "SELECT COALESCE(MAX(sequence), 0) AS n FROM orch_messages"
        " WHERE to_address IN (?, ?) AND from_address NOT LIKE ?",
        (f"dispatch:{dispatch_id}", f"maestro_session_id:{session_id}", _SYSTEM_SENDER),
    ).fetchone()
    return row["n"]


def mark_quiet(conn: sqlite3.Connection, dispatch_id: str, *, clock: Clock = time.time) -> None:
    """A rest was reported: the later ones stay silent until someone writes to the worker."""
    conn.execute(
        "UPDATE orch_workers SET quiet_until_mail = ?, last_report_at = ? WHERE dispatch_id = ?",
        (last_sequence(conn), int(clock()), dispatch_id),
    )


def stable_report_id(prefix: str, dispatch_id: str, key: str | int) -> str:
    """The id of a report the Maestro writes about a worker: `<prefix>_<12 hex>` derived from the
    Dispatch and what is reported, so reporting it twice writes it once (REF 5.2)."""
    digest = hashlib.sha256(f"{dispatch_id}:{key}".encode()).hexdigest()[:12]
    return f"{prefix}_{digest}"


# --- Keeping a worker open and closing it by itself (REF 7.5, 7.6) ------------------------------------------

# The `retained_reason` of a worker the coordinator asked to keep open, and of one the person did.
KEPT_BY_REQUEST = "user_requested"
KEPT_BY_PERSON = "user_kept"


def retain(conn: sqlite3.Connection, dispatch_id: str, reason: str) -> None:
    """Keep the conversation of the worker open once it finishes (REF 7.5): the automatic closing
    is cancelled. What the person chose (`user_kept`) is never weakened to a request."""
    conn.execute(
        "UPDATE orch_workers SET release_state = 'retained', auto_release_at = NULL,"
        " retained_reason = CASE WHEN retained_reason = ? THEN retained_reason ELSE ? END"
        " WHERE dispatch_id = ?",
        (KEPT_BY_PERSON, reason, dispatch_id),
    )


def armed_for_session(conn: sqlite3.Connection, session_id: str) -> list[str]:
    """The Dispatches of the conversation whose worker is armed to be closed by itself."""
    rows = conn.execute(
        "SELECT w.dispatch_id FROM orch_workers w JOIN orch_dispatches d ON d.id = w.dispatch_id"
        " WHERE d.assignee_session_id = ? AND w.release_state = 'armed' ORDER BY d.rowid",
        (session_id,),
    ).fetchall()
    return [row["dispatch_id"] for row in rows]


def arm_deadline(
    conn: sqlite3.Connection, dispatch_ids: list[str], deadline: int | None, *, unset_only: bool = False
) -> int:
    """Set when the armed workers close by themselves (None: the count is suspended). With
    `unset_only` only a suspended count starts, so a rest seen twice does not extend it. Returns
    how many changed."""
    changed = 0
    for dispatch_id in dispatch_ids:
        changed += conn.execute(
            "UPDATE orch_workers SET auto_release_at = ? WHERE dispatch_id = ?"
            " AND release_state = 'armed'" + (" AND auto_release_at IS NULL" if unset_only else ""),
            (deadline, dispatch_id),
        ).rowcount
    return changed


def next_release_deadline(conn: sqlite3.Connection) -> int | None:
    """The nearest moment an armed worker is due to close (None when no count is running)."""
    row = conn.execute(
        "SELECT MIN(auto_release_at) AS due FROM orch_workers"
        " WHERE release_state = 'armed' AND auto_release_at IS NOT NULL"
    ).fetchone()
    return row["due"] if row else None
