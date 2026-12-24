"""Retention (REF 1.9): idle Runs are retired by a sweep that runs at most once an hour."""

import asyncio
from contextlib import closing

import pytest

from claudio_maestro import db
from claudio_maestro.orchestration import (
    OrchestrationService,
    OrchestrationSettings,
    retention,
)
from orchestration.helpers import (
    insert_dispatch,
    insert_message,
    insert_run,
    insert_task,
    insert_worker,
)
from orchestration.rpc_env import COORD, OTHER, WORKER, RpcEnv

pytestmark = pytest.mark.anyio

HOUR = 3600
NOW = 1_000_000
OLD = NOW - 25 * HOUR


@pytest.fixture
def env(tmp_path):
    return RpcEnv(tmp_path)


def idle_run(env, run_id, coordinator=None, **columns):
    """A Run idle for 25 h with one settled Task and Dispatch."""
    with closing(env.conn()) as conn, db.transaction(conn):
        insert_run(
            conn, run_id, created_at=OLD, updated_at=OLD, coordinator_session_id=coordinator,
            **columns,
        )
        insert_task(conn, f"task_{run_id}", run_id, "completed", created_at=OLD, completed_at=OLD)
        insert_dispatch(
            conn, f"ctx_{run_id}", run_id, f"task_{run_id}", "completed",
            created_at=OLD, completed_at=OLD, assignee_session_id=WORKER,
        )


def retired(env) -> list[str]:
    return [row["id"] for row in env.rows("SELECT id FROM orch_runs WHERE retired_at IS NOT NULL ORDER BY id")]


def delete_session(env, session_id) -> None:
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))


async def test_prune_runs_at_most_hourly(env):
    idle_run(env, "run_a")
    assert await retention.prune(env.service, NOW) == ["run_a"]

    idle_run(env, "run_b")
    assert await retention.prune(env.service, NOW + 59 * 60) == []
    assert retired(env) == ["run_a"]
    assert await retention.prune(env.service, NOW + 60 * 60) == ["run_b"]


async def test_the_last_prune_survives_a_restart(env):
    idle_run(env, "run_a")
    await retention.prune(env.service, NOW)
    assert env.rows("SELECT value FROM app_state WHERE key = 'orchestration_last_prune'")[0]["value"] == str(NOW)

    idle_run(env, "run_b")
    restarted = OrchestrationService(env.db_path, env.sessions, OrchestrationSettings, clock=env.clock)
    assert await retention.prune(restarted, NOW + 600) == []
    assert await retention.prune(restarted, NOW + HOUR) == ["run_b"]


async def test_a_prune_that_finds_nothing_still_counts(env):
    assert await retention.prune(env.service, NOW) == []
    idle_run(env, "run_a")
    assert await retention.prune(env.service, NOW + 600) == []


async def test_prune_retires_idle_and_orphan_runs_keeps_active(env):
    idle_run(env, "run_idle")
    # The coordinator was deleted: the Run has no one to read it and goes after its 24 h.
    idle_run(env, "run_orphan", coordinator=OTHER)
    delete_session(env, OTHER)
    # Not idle: an open Task, recent activity.
    idle_run(env, "run_open_task")
    idle_run(env, "run_recent")
    with closing(env.conn()) as conn, db.transaction(conn):
        insert_task(conn, "task_open", "run_open_task", "blocked", created_at=OLD)
        conn.execute("UPDATE orch_runs SET updated_at = ? WHERE id = 'run_recent'", (NOW - HOUR,))
    # Orphan but young: waits for its 24 h.
    with closing(env.conn()) as conn, db.transaction(conn):
        insert_run(conn, "run_young_orphan", created_at=NOW - HOUR, updated_at=NOW - HOUR)

    assert await retention.prune(env.service, NOW) == ["run_idle", "run_orphan"]
    assert retired(env) == ["run_idle", "run_orphan"]


async def test_a_connected_coordinator_keeps_an_idle_run(env):
    idle_run(env, "run_bound", coordinator=COORD)
    idle_run(env, "run_finished", coordinator=OTHER)
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("UPDATE sessions SET finished = 1 WHERE session_id = ?", (OTHER,))

    assert await retention.prune(env.service, NOW) == ["run_finished"]


async def test_unread_mail_keeps_the_run_while_someone_can_still_read_it(env):
    for run_id in ("run_to_run", "run_to_worker", "run_to_session", "run_read", "run_nobody"):
        idle_run(env, run_id, coordinator=OTHER if run_id == "run_to_run" else None)
    with closing(env.conn()) as conn, db.transaction(conn):
        # The coordinator finished the conversation (not deleted it): the mail waits for it.
        conn.execute("UPDATE sessions SET finished = 1 WHERE session_id = ?", (OTHER,))
        insert_message(conn, "msg_1", "run_to_run", to_address="run:run_to_run", created_at=OLD)
        insert_message(conn, "msg_2", "run_to_worker", to_address="dispatch:ctx_run_to_worker", created_at=OLD)
        insert_message(conn, "msg_3", "run_to_session", to_address=f"maestro_session_id:{COORD}", created_at=OLD)
        insert_message(conn, "msg_4", "run_read", to_address="dispatch:ctx_run_read", created_at=OLD, read=1)
        # Unread, but its reader (the worker's conversation) is gone.
        insert_message(conn, "msg_5", "run_nobody", to_address="dispatch:ctx_run_nobody", created_at=OLD)
        conn.execute("UPDATE orch_dispatches SET assignee_session_id = NULL WHERE id = 'ctx_run_nobody'")

    assert sorted(await retention.prune(env.service, NOW)) == ["run_nobody", "run_read"]


async def test_mail_already_shown_in_the_conversation_does_not_keep_the_run(env):
    idle_run(env, "run_shown", coordinator=OTHER)
    idle_run(env, "run_waiting", coordinator=OTHER)
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("UPDATE sessions SET finished = 1 WHERE session_id = ?", (OTHER,))
        for message_id, run_id, state in (("msg_a", "run_shown", "delivered"), ("msg_b", "run_waiting", "queued")):
            insert_message(conn, message_id, run_id, to_address=f"run:{run_id}", created_at=OLD)
            conn.execute(
                "INSERT INTO orch_chat_sends (mailbox, message_id, session_id, operation_id, state)"
                " VALUES (?, ?, ?, ?, ?)", (f"run:{run_id}", message_id, OTHER, f"op_{message_id}", state),
            )

    assert await retention.prune(env.service, NOW) == ["run_shown"]


async def test_the_run_of_mail_without_a_run_stays(env):
    with closing(env.conn()) as conn, db.transaction(conn):
        insert_run(conn, "run_unbound", created_at=1, updated_at=1)
    assert await retention.prune(env.service, NOW) == []


async def test_a_worker_that_is_still_alive_keeps_the_run(env):
    idle_run(env, "run_live")
    with closing(env.conn()) as conn, db.transaction(conn):
        insert_worker(conn, "ctx_run_live", "ready")
    assert await retention.prune(env.service, NOW) == []


async def test_the_periodic_sweep_prunes_and_stops_when_cancelled(env):
    idle_run(env, "run_a")
    env.clock.now = NOW
    task = asyncio.create_task(retention.run_periodic(env.service, 0.01))
    try:
        for _ in range(200):
            if retired(env):
                break
            await asyncio.sleep(0.01)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert retired(env) == ["run_a"]


def test_the_app_sweeps_in_the_background_and_shuts_it_down(monkeypatch):
    import time

    from conftest import APP_ORIGIN, BACKEND_URL
    from fastapi.testclient import TestClient

    from claudio_maestro.app import create_app

    monkeypatch.setattr(retention, "CHECK_INTERVAL_SECONDS", 0.01)
    # The first sweep may come before the Run is written: the next one does not wait an hour.
    monkeypatch.setattr(retention, "PRUNE_INTERVAL_SECONDS", 0)
    with TestClient(
        create_app(), base_url=BACKEND_URL, headers={"origin": APP_ORIGIN, "x-maestro": "1"}
    ) as client:
        db_path = client.app.state.settings.db_path
        with closing(db.connect(db_path)) as conn, db.transaction(conn):
            insert_run(conn, "run_old", created_at=1, updated_at=1)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            with closing(db.connect(db_path)) as conn:
                row = conn.execute("SELECT retired_at FROM orch_runs WHERE id = 'run_old'").fetchone()
            if row["retired_at"] is not None:
                break
            time.sleep(0.02)
        assert row["retired_at"] is not None
