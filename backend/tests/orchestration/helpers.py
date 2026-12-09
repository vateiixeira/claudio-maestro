"""Row builders for the orchestration tables; each takes the columns a test cares about."""

import sqlite3


def insert_session(conn: sqlite3.Connection, session_id: str) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO projects (id, name, path, color, position, created_at)"
        " VALUES (1, 'app', '/tmp/app', '#fff', 0, 0)"
    )
    conn.execute(
        "INSERT INTO sessions (session_id, project_id, cwd, title, created_at, last_activity_at)"
        " VALUES (?, 1, '/tmp/app', 'S', 0, 100)",
        (session_id,),
    )


def insert_run(conn: sqlite3.Connection, run_id: str, **columns) -> None:
    values = {"objective": "o", "created_at": 1, "updated_at": 1, **columns}
    _insert(conn, "orch_runs", {"id": run_id, **values})


def insert_task(
    conn: sqlite3.Connection, task_id: str, run_id: str = "run_a", status: str = "ready", **columns
) -> None:
    values = {"task_title": "t", "spec": "s", "created_at": 1, **columns}
    _insert(conn, "orch_tasks", {"id": task_id, "run_id": run_id, "status": status, **values})


def insert_dispatch(
    conn: sqlite3.Connection,
    dispatch_id: str,
    run_id: str = "run_a",
    task_id: str = "task_a",
    status: str = "pending",
    **columns,
) -> None:
    values = {"depth": 1, "created_at": 1, **columns}
    _insert(
        conn,
        "orch_dispatches",
        {"id": dispatch_id, "run_id": run_id, "task_id": task_id, "status": status, **values},
    )


def insert_worker(conn: sqlite3.Connection, dispatch_id: str, state: str = "starting") -> None:
    _insert(conn, "orch_workers", {"dispatch_id": dispatch_id, "state": state})


def insert_message(conn: sqlite3.Connection, message_id: str, run_id: str = "run_a", **columns) -> None:
    values = {
        "from_address": "run:run_a", "to_address": "dispatch:ctx_a", "subject": "s", "body": "b",
        "type": "status", "created_at": 1, **columns,
    }
    _insert(conn, "orch_messages", {"id": message_id, "run_id": run_id, **values})


def _insert(conn: sqlite3.Connection, table: str, values: dict) -> None:
    names = ", ".join(values)
    marks = ", ".join("?" for _ in values)
    conn.execute(f"INSERT INTO {table} ({names}) VALUES ({marks})", tuple(values.values()))
