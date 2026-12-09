"""Decision gates: a question for the person that holds a Task until it is answered."""

import json
import sqlite3
import time
from collections.abc import Callable

from claudio_maestro.orchestration import texts
from claudio_maestro.orchestration.errors import OrchestrationError
from claudio_maestro.orchestration.ids import new_id
from claudio_maestro.orchestration.lifecycle import transition
from claudio_maestro.orchestration.store.tasks import (
    ActiveWorker,
    get_task,
    settle_active_dispatches,
    update_task_status,
)

Clock = Callable[[], float]


def get_gate(conn: sqlite3.Connection, gate_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM orch_gates WHERE id = ?", (gate_id,)).fetchone()
    return _gate(row) if row else None


def create_gate(
    conn: sqlite3.Connection,
    task_id: str,
    question: str,
    options: list[str] | None,
    *,
    active_worker: ActiveWorker,
    clock: Clock = time.time,
) -> dict:
    """Open a gate on the Task: close its active Dispatches and put it in `blocked`.

    Refused with `task_not_startable` while a supervised worker of the Task is alive, and with
    `lifecycle_not_found` when the Task does not exist.
    """
    task = get_task(conn, task_id)
    if task is None:
        raise OrchestrationError(
            "lifecycle_not_found",
            texts.GATE_TASK_NOT_FOUND.format(task_id=task_id),
            {"task_id": task_id},
        )
    if active_worker(task_id):
        raise OrchestrationError(
            "task_not_startable",
            texts.GATE_WORKER_ACTIVE.format(task_id=task_id),
            {"task_id": task_id},
        )
    gate_id = new_id("gate")
    conn.execute(
        "INSERT INTO orch_gates (id, run_id, task_id, question, options, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (gate_id, task["run_id"], task_id, question, json.dumps(options or []), int(clock())),
    )
    settle_active_dispatches(conn, task_id, "completed", clock=clock)
    transition(conn, "task", task_id, "blocked")
    return get_gate(conn, gate_id) or {}


def resolve_gate(
    conn: sqlite3.Connection, gate_id: str, resolution: str, *, clock: Clock = time.time
) -> dict:
    """Answer a gate and put its Task back in `ready`. The first answer wins: the same answer
    again changes nothing, another one is `answer_conflict`."""
    gate = get_gate(conn, gate_id)
    if gate is None:
        raise OrchestrationError(
            "gate_not_found", texts.GATE_NOT_FOUND.format(gate_id=gate_id), {"gate_id": gate_id}
        )
    # Only the caller that moves the gate out of `pending` reopens the Task.
    claimed = conn.execute(
        "UPDATE orch_gates SET status = 'resolved', resolution = ?, resolved_at = ?"
        " WHERE id = ? AND status = 'pending'",
        (resolution, int(clock()), gate_id),
    ).rowcount
    if claimed:
        # `ready` is no terminal state and not `dispatched`: no worker check applies here.
        update_task_status(
            conn, gate["task_id"], "ready", active_worker=lambda _task_id: False, clock=clock
        )
        return get_gate(conn, gate_id) or {}
    gate = get_gate(conn, gate_id) or gate
    if not (gate["status"] == "resolved" and gate["resolution"] == resolution):
        suffix = (
            texts.GATE_RESOLUTION_SUFFIX.format(resolution=gate["resolution"]) if gate["resolution"] else ""
        )
        raise OrchestrationError(
            "answer_conflict",
            texts.GATE_CONFLICT.format(gate_id=gate_id, status_name=_STATUS_NAMES.get(gate['status'], gate['status']), suffix=suffix),
            {"gate_id": gate_id, "status": gate["status"], "resolution": gate["resolution"]},
        )
    return get_gate(conn, gate_id) or {}


def list_gates(
    conn: sqlite3.Connection,
    run_id: str,
    *,
    task_id: str | None = None,
    status: str | None = None,
) -> list[dict]:
    """The gates of a Run in creation order, optionally of one Task or one status."""
    sql = "SELECT * FROM orch_gates WHERE run_id = ?"
    params: list = [run_id]
    if task_id is not None:
        sql += " AND task_id = ?"
        params.append(task_id)
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    rows = conn.execute(sql + " ORDER BY created_at, rowid", params).fetchall()
    return [_gate(row) for row in rows]


_STATUS_NAMES = {"pending": "pendente", "resolved": "resolvido", "timeout": "expirado"}


def _gate(row: sqlite3.Row) -> dict:
    gate = dict(row)
    gate["options"] = json.loads(gate["options"]) if gate["options"] else []
    return gate
