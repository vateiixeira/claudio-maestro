import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from claudio_maestro import db
from orchestration.helpers import (
    insert_dispatch,
    insert_message,
    insert_run,
    insert_session,
    insert_task,
)

ORCH_TABLES = {
    "orch_runs", "orch_tasks", "orch_dispatches", "orch_workers", "orch_messages",
    "orch_deliveries", "orch_chat_sends", "orch_questions", "orch_gates", "orch_approvals",
}


def columns(conn, table: str) -> dict[str, sqlite3.Row]:
    return {row["name"]: row for row in conn.execute(f"PRAGMA table_info({table})")}


def test_migration_41_creates_orchestration_tables(tmp_path: Path):
    db_path = tmp_path / "m.db"
    db.init_db(db_path)
    with closing(db.connect(db_path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert ORCH_TABLES <= names


def test_migration_41_from_version_40_keeps_existing_data(tmp_path: Path):
    with closing(db.connect(tmp_path / "up.db")) as conn:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(db, "MIGRATIONS", db.MIGRATIONS[:40])
            patch.setattr(db, "SCHEMA_VERSION", 40)
            db.migrate(conn)
        assert not ORCH_TABLES & {
            r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        db.migrate(conn)
        assert db.schema_version(conn) == db.SCHEMA_VERSION
        assert conn.execute("SELECT COUNT(*) FROM orch_runs").fetchone()[0] == 0


def test_extra_columns_from_the_brief(conn):
    assert columns(conn, "orch_dispatches")["depth"]["notnull"] == 1
    workers = columns(conn, "orch_workers")
    assert workers["presence"]["notnull"] == 0
    assert (workers["rest_generation"]["notnull"], workers["rest_generation"]["dflt_value"]) == (1, "0")
    assert workers["last_report_at"]["notnull"] == 0
    assert (workers["quiet_until_mail"]["notnull"], workers["quiet_until_mail"]["dflt_value"]) == (1, "0")


def test_one_outstanding_delivery_per_mailbox(conn):
    insert_run(conn, "run_a")

    def deliver(delivery_id: str, mailbox: str, status: str) -> None:
        conn.execute(
            "INSERT INTO orch_deliveries (id, run_id, mailbox, consumer_generation, message_ids,"
            " status, created_at) VALUES (?, 'run_a', ?, 1, '[]', ?, 1)",
            (delivery_id, mailbox, status),
        )

    deliver("delivery_1", "run:run_a", "outstanding")
    with pytest.raises(sqlite3.IntegrityError):
        deliver("delivery_2", "run:run_a", "outstanding")
    deliver("delivery_3", "run:run_a", "acknowledged")  # only the outstanding ones are unique
    deliver("delivery_4", "run:run_a", "fenced")
    deliver("delivery_5", "dispatch:ctx_x", "outstanding")  # another mailbox
    conn.execute("UPDATE orch_deliveries SET status = 'acknowledged' WHERE id = 'delivery_1'")
    deliver("delivery_6", "run:run_a", "outstanding")  # the slot is free again


def test_message_sequence_is_separate_from_the_text_id(conn):
    insert_run(conn, "run_a")
    insert_message(conn, "msg_b")
    insert_message(conn, "msg_a")
    rows = conn.execute("SELECT sequence, id FROM orch_messages ORDER BY sequence").fetchall()
    assert [(r["sequence"], r["id"]) for r in rows] == [(1, "msg_b"), (2, "msg_a")]
    with pytest.raises(sqlite3.IntegrityError):
        insert_message(conn, "msg_a")  # id is UNIQUE


def test_chat_send_state_is_checked(conn):
    insert_run(conn, "run_a")
    insert_message(conn, "msg_a")
    for index, state in enumerate(("queued", "offered", "delivered", "retracted")):
        conn.execute(
            "INSERT INTO orch_chat_sends (mailbox, message_id, session_id, operation_id, state)"
            " VALUES ('run:run_a', 'msg_a', NULL, ?, ?)",
            (f"op_{index}", state),
        )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO orch_chat_sends (mailbox, message_id, session_id, operation_id, state)"
            " VALUES ('run:run_a', 'msg_a', NULL, 'op_x', 'sent')"
        )


@pytest.mark.parametrize(
    ("table", "column", "bad"),
    [
        ("orch_tasks", "status", "done"),
        ("orch_dispatches", "status", "running"),
        ("orch_workers", "state", "running"),
        ("orch_workers", "presence", "sleeping"),
        ("orch_messages", "type", "chat"),
        ("orch_messages", "priority", "low"),
        ("orch_deliveries", "status", "pending"),
        ("orch_questions", "status", "open"),
        ("orch_gates", "status", "open"),
    ],
)
def test_state_columns_reject_unknown_values(conn, table, column, bad):
    insert_run(conn, "run_a")
    insert_task(conn, "task_a")
    insert_dispatch(conn, "ctx_a")
    insert_message(conn, "msg_a")
    conn.execute(
        "INSERT INTO orch_workers (dispatch_id, state) VALUES ('ctx_a', 'starting')"
    )
    conn.execute(
        "INSERT INTO orch_deliveries (id, run_id, mailbox, consumer_generation, message_ids,"
        " status, created_at) VALUES ('delivery_a', 'run_a', 'run:run_a', 1, '[]', 'outstanding', 1)"
    )
    conn.execute(
        "INSERT INTO orch_questions (message_id, run_id, dispatch_id, status, created_at)"
        " VALUES ('msg_a', 'run_a', 'ctx_a', 'pending', 1)"
    )
    conn.execute(
        "INSERT INTO orch_gates (id, run_id, task_id, question, status, created_at)"
        " VALUES ('gate_a', 'run_a', 'task_a', 'q', 'pending', 1)"
    )
    key = {
        "orch_tasks": "id = 'task_a'", "orch_dispatches": "id = 'ctx_a'",
        "orch_workers": "dispatch_id = 'ctx_a'", "orch_messages": "id = 'msg_a'",
        "orch_deliveries": "id = 'delivery_a'", "orch_questions": "message_id = 'msg_a'",
        "orch_gates": "id = 'gate_a'",
    }[table]
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(f"UPDATE {table} SET {column} = ? WHERE {key}", (bad,))


def test_session_columns_are_nulled_when_the_session_is_deleted(conn):
    insert_session(conn, "s-coord")
    insert_session(conn, "s-worker")
    insert_run(conn, "run_a", coordinator_session_id="s-coord")
    insert_task(conn, "task_a", created_by_session_id="s-coord")
    insert_dispatch(conn, "ctx_a", assignee_session_id="s-worker", creator_session_id="s-coord")
    insert_message(conn, "msg_a")
    conn.execute(
        "INSERT INTO orch_questions (message_id, run_id, dispatch_id, asker_session_id, status,"
        " created_at) VALUES ('msg_a', 'run_a', 'ctx_a', 's-worker', 'pending', 1)"
    )
    conn.execute(
        "INSERT INTO orch_chat_sends (mailbox, message_id, session_id, operation_id, state)"
        " VALUES ('run:run_a', 'msg_a', 's-coord', 'op_1', 'queued')"
    )
    conn.execute("DELETE FROM sessions WHERE session_id IN ('s-coord', 's-worker')")
    assert conn.execute("SELECT coordinator_session_id FROM orch_runs").fetchone()[0] is None
    assert conn.execute("SELECT created_by_session_id FROM orch_tasks").fetchone()[0] is None
    row = conn.execute("SELECT assignee_session_id, creator_session_id FROM orch_dispatches").fetchone()
    assert tuple(row) == (None, None)
    assert conn.execute("SELECT asker_session_id FROM orch_questions").fetchone()[0] is None
    assert conn.execute("SELECT session_id FROM orch_chat_sends").fetchone()[0] is None


def test_deleting_a_run_removes_its_records(conn):
    insert_run(conn, "run_a")
    insert_task(conn, "task_a")
    insert_dispatch(conn, "ctx_a")
    conn.execute("INSERT INTO orch_workers (dispatch_id, state) VALUES ('ctx_a', 'starting')")
    conn.execute("DELETE FROM orch_runs WHERE id = 'run_a'")
    for table in ("orch_tasks", "orch_dispatches", "orch_workers"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0


def test_migration_43_adds_ready_at_and_dates_the_workers_that_got_ready(tmp_path: Path):
    from orchestration.helpers import (
        insert_dispatch,
        insert_run,
        insert_session,
        insert_task,
        insert_worker,
    )

    with closing(db.connect(tmp_path / "up.db")) as conn:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(db, "MIGRATIONS", db.MIGRATIONS[:42])
            patch.setattr(db, "SCHEMA_VERSION", 42)
            db.migrate(conn)
        assert "ready_at" not in columns(conn, "orch_workers")
        insert_session(conn, "s1")
        insert_run(conn, "run_a")
        for n, status, stamp in ((1, "dispatched", 50), (2, "completed", 60), (3, "pending", 70), (4, "failed", 80)):
            insert_task(conn, f"task_{n}", "run_a")
            insert_dispatch(conn, f"ctx_{n}", "run_a", f"task_{n}", status, dispatched_at=stamp)
            insert_worker(conn, f"ctx_{n}", "ready")
        conn.commit()

        db.migrate(conn)

        assert db.schema_version(conn) == db.SCHEMA_VERSION
        assert columns(conn, "orch_workers")["ready_at"]
        ready = dict(conn.execute("SELECT dispatch_id, ready_at FROM orch_workers").fetchall())
        assert ready == {"ctx_1": 50, "ctx_2": 60, "ctx_3": None, "ctx_4": None}
