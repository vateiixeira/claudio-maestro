"""Runs: who coordinates them, which one a command means, and when an idle one is retired."""

import sqlite3
import time
from collections.abc import Callable

from claudio_maestro.orchestration.errors import OrchestrationError
from claudio_maestro.orchestration.ids import new_id
from claudio_maestro.orchestration.store.messages import fence_deliveries
from claudio_maestro.orchestration.store.savepoint import savepoint

# A Run with no work open and no activity in this long is retired.
RETENTION_SECONDS = 24 * 60 * 60

Clock = Callable[[], float]


def get_run(conn: sqlite3.Connection, run_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM orch_runs WHERE id = ?", (run_id,)).fetchone()
    return dict(row) if row else None


def create_run(
    conn: sqlite3.Connection,
    objective: str,
    coordinator_session_id: str,
    *,
    clock: Clock = time.time,
) -> dict:
    """Write a Run already bound to its coordinator, at generation 1.

    The Runs the session already coordinates stay bound: their mail keeps waking it.
    """
    run_id = new_id("run")
    now = int(clock())
    conn.execute(
        "INSERT INTO orch_runs (id, objective, coordinator_session_id, consumer_generation,"
        " created_at, updated_at) VALUES (?, ?, ?, 1, ?, ?)",
        (run_id, objective, coordinator_session_id, now, now),
    )
    return get_run(conn, run_id) or {}


def bound_runs(conn: sqlite3.Connection, session_id: str) -> list[dict]:
    """The live Runs `session_id` coordinates, newest first."""
    rows = conn.execute(
        "SELECT * FROM orch_runs WHERE coordinator_session_id = ? AND retired_at IS NULL"
        " ORDER BY created_at DESC, rowid DESC",
        (session_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def use_run(
    conn: sqlite3.Connection, run_id: str, session_id: str, *, clock: Clock = time.time
) -> dict:
    """Keep only `run_id` bound to `session_id`.

    Every other Run of the session loses its consumer and its generation goes up, which fences
    whoever was still reading its mail. A Run taken from another session is fenced the same way.
    Fencing also covers the mail: the `outstanding` Delivery of each of those Runs becomes
    `fenced`, so the old reader cannot acknowledge it, and its unread messages (worker
    questions included) stay unread and pending for whoever binds the Run next. Orca "drops" the
    questions of a Run left with no reader by stamping them as taken by no one; this schema has no
    such stamp, and a question that is neither read nor closed is that same state.
    """
    run = _live_run(conn, run_id)
    now = int(clock())
    with savepoint(conn):
        unbound = conn.execute(
            "SELECT id FROM orch_runs WHERE coordinator_session_id = ? AND id <> ?"
            " AND retired_at IS NULL ORDER BY created_at, rowid",
            (session_id, run_id),
        ).fetchall()
        conn.execute(
            "UPDATE orch_runs SET coordinator_session_id = NULL,"
            " consumer_generation = consumer_generation + 1, updated_at = ?"
            " WHERE coordinator_session_id = ? AND id <> ? AND retired_at IS NULL",
            (now, session_id, run_id),
        )
        for other in unbound:
            fence_deliveries(conn, other["id"])
        if run["coordinator_session_id"] != session_id:
            conn.execute(
                "UPDATE orch_runs SET coordinator_session_id = ?,"
                " consumer_generation = consumer_generation + 1, updated_at = ? WHERE id = ?",
                (session_id, now, run_id),
            )
            fence_deliveries(conn, run_id)
    return get_run(conn, run_id) or {}


def resolve_run(
    conn: sqlite3.Connection,
    session_id: str | None,
    run_id: str | None,
    *,
    require_coordinator: bool = True,
) -> dict:
    """The Run a command acts on.

    Without `run_id` it is the newest Run the session coordinates. Refusals: `run_not_found`
    (no such live Run), `run_required` (the caller coordinates nothing: a worker never binds a
    Run) and `consumer_fenced` (the caller coordinates another Run, not the one named).
    With `require_coordinator=False` a named Run is returned to anyone (reads by the person).
    """
    named = _live_run(conn, run_id) if run_id else None
    if named is not None and not require_coordinator:
        return named
    if session_id is None:
        raise _run_required()
    bound = bound_runs(conn, session_id)
    if named is None:
        if not bound:
            raise _run_required()
        return bound[0]
    if named["coordinator_session_id"] == session_id:
        return named
    if not bound:
        raise _run_required()
    raise OrchestrationError(
        "consumer_fenced",
        f"Esta sessão coordena o Run {bound[0]['id']}, não o Run {named['id']}. Nada mudou.",
        {"run_id": named["id"], "bound_run_id": bound[0]["id"]},
    )


def retire_runs(conn: sqlite3.Connection, now: float) -> list[str]:
    """Retire the Runs idle for 24 h, and return their ids.

    Idle means: created and updated more than 24 h ago, no Task open (`pending`, `ready`,
    `dispatched`, `blocked`), no Dispatch active, no question or gate pending, and no Task,
    Dispatch, question, gate, message or delivery touched inside the last 24 h.
    """
    cutoff = int(now) - RETENTION_SECONDS
    rows = conn.execute(
        "SELECT r.id FROM orch_runs r WHERE r.retired_at IS NULL"
        " AND r.created_at <= :cutoff AND r.updated_at <= :cutoff"
        " AND NOT EXISTS (SELECT 1 FROM orch_tasks t WHERE t.run_id = r.id AND ("
        "   t.status IN ('pending', 'ready', 'dispatched', 'blocked')"
        "   OR t.created_at > :cutoff OR t.completed_at > :cutoff))"
        " AND NOT EXISTS (SELECT 1 FROM orch_dispatches d WHERE d.run_id = r.id AND ("
        "   d.status IN ('pending', 'dispatched')"
        "   OR d.created_at > :cutoff OR d.dispatched_at > :cutoff"
        "   OR d.completed_at > :cutoff OR d.last_heartbeat_at > :cutoff))"
        " AND NOT EXISTS (SELECT 1 FROM orch_questions q WHERE q.run_id = r.id AND ("
        "   q.status = 'pending' OR q.created_at > :cutoff OR q.answered_at > :cutoff"
        "   OR q.closed_at > :cutoff))"
        " AND NOT EXISTS (SELECT 1 FROM orch_gates g WHERE g.run_id = r.id AND ("
        "   g.status = 'pending' OR g.created_at > :cutoff OR g.resolved_at > :cutoff))"
        " AND NOT EXISTS (SELECT 1 FROM orch_messages m WHERE m.run_id = r.id"
        "   AND m.created_at > :cutoff)"
        " AND NOT EXISTS (SELECT 1 FROM orch_deliveries v WHERE v.run_id = r.id AND ("
        "   v.created_at > :cutoff OR v.acknowledged_at > :cutoff))"
        " ORDER BY r.created_at, r.rowid",
        {"cutoff": cutoff},
    ).fetchall()
    retired = [row["id"] for row in rows]
    for run_id in retired:
        conn.execute("UPDATE orch_runs SET retired_at = ? WHERE id = ?", (int(now), run_id))
    return retired


def _live_run(conn: sqlite3.Connection, run_id: str) -> dict:
    run = get_run(conn, run_id)
    if run is None or run["retired_at"] is not None:
        raise OrchestrationError(
            "run_not_found", f"O Run {run_id} não foi encontrado.", {"run_id": run_id}
        )
    return run


def _run_required() -> OrchestrationError:
    return OrchestrationError(
        "run_required",
        "Esta sessão não coordena nenhum Run. Crie um com `maestro orchestration run-create`"
        " ou escolha um com `run-use`. Um worker nunca liga um Run: o correio dele chega por"
        " `check` e ele relata com `send`. Nenhum efeito foi aplicado.",
    )
