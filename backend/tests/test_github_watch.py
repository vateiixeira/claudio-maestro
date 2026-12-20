"""Local GitHub polling against SQLite and a scripted reader. No github.com or real credentials."""

import json
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from claudio_maestro import db
from claudio_maestro.bots import store


def seed(conn, bot="b", n=1, *, run=False):
    project = conn.execute("INSERT INTO projects(name,path,color,position,created_at) VALUES (?,?, 'red',0,0)",
                           (bot, "/" + bot)).lastrowid
    conn.execute("""INSERT INTO bots(id,name,name_key,folder,project_id,mascot,color,notifications,created_at,updated_at)
                    VALUES (?,?,?,?,?,'cat','red','{}',0,0)""", (bot, bot, bot, bot, project))
    for i in range(n):
        rule = {"id": "r", "source": "github", "event": "comment", "subject": f"o/r#{i+1}"}
        if run:
            rule = {"id": "r", "source": "github", "event": "workflow_finished", "in": ["o/r"], "run": str(i+1)}
        conn.execute("""INSERT INTO automations(id,name,prompt,bot_id,timezone,dtstart,created_at,updated_at,on_rules)
                        VALUES (?, 'watch', 'go', ?, 'UTC', 0, 1, 1, ?)""", (bot + str(i), bot, json.dumps([rule])))


def test_upgrade_keeps_existing_automation(tmp_path, monkeypatch):
    path = tmp_path / "db"
    with monkeypatch.context() as patch:
        patch.setattr(db, "SCHEMA_VERSION", 47)
        db.init_db(path)
    with closing(db.connect(path)) as conn:
        seed(conn)
    db.init_db(path)
    with closing(db.connect(path)) as conn:
        assert conn.execute("SELECT id FROM automations").fetchone()[0] == "b0"
        for table in ("github_targets", "github_replies", "github_deliveries", "github_pending"):
            assert not conn.execute(f"SELECT * FROM {table}").fetchall()
        for table in ("automation_runs", "automation_run_messages"):
            conn.execute(f"SELECT place FROM {table}")


@pytest.fixture
def env(tmp_path, monkeypatch):
    from claudio_maestro.github import service

    path = tmp_path / "db"
    db.init_db(path)
    now = Mock(return_value=1000000)
    engine = SimpleNamespace(deliver_event=AsyncMock(), flush_events=AsyncMock())
    reader = AsyncMock(return_value={"kind": "pr", "state": "open", "verdict": "passed"})
    real_diff = service.diff.events
    events = Mock(return_value=[{"event": "comment", "deliveryId": "x"}])
    monkeypatch.setattr(service.signin, "status", AsyncMock(return_value="signed-in"))
    monkeypatch.setattr(service.signin, "login", AsyncMock(return_value="ana"))
    monkeypatch.setattr(service.gh, "budget_available", AsyncMock(return_value=True))
    monkeypatch.setattr(service.reader, "read", reader)
    monkeypatch.setattr(service.diff, "events", events)
    watcher = service.Watcher(path, engine, clock=now)
    with closing(db.connect(path)) as conn:
        yield SimpleNamespace(**locals())


@pytest.mark.anyio
async def test_one_read_shared_pause_resume_and_restart(env):
    from claudio_maestro.github import watch

    seed(env.conn)
    seed(env.conn, "c")
    assert watch.repositories(env.path, "b") == ["o/r"]
    await env.watcher.step()
    assert env.reader.await_count == 1
    assert env.engine.deliver_event.await_count == 2
    assert watch.counts(env.path, "b") == {"prs": 1, "issues": 0, "runs": 0, "unknown": 0}
    env.conn.execute("UPDATE bots SET paused=1")
    env.now.return_value += 121000
    await env.watcher.step()
    assert env.reader.await_count == 1
    env.conn.execute("UPDATE bots SET paused=0")
    store.save_bots_settings(env.conn, {"enabled": False})
    await env.watcher.step()
    assert env.reader.await_count == 1
    store.save_bots_settings(env.conn, {"enabled": True})
    await env.service.Watcher(env.path, env.engine, clock=env.now).step()
    assert env.reader.await_count == 2
    assert env.events.call_args.args[0] == env.reader.return_value
    env.conn.execute("UPDATE automations SET enabled=0")
    await env.watcher.step()
    assert env.conn.execute("SELECT count(*) FROM github_targets").fetchone()[0] == 1
    env.now.return_value += 86400000
    await env.watcher.step()
    assert env.conn.execute("SELECT count(*) FROM github_targets").fetchone()[0] == 0


@pytest.mark.anyio
async def test_spacing_and_rolling_budget(env):
    seed(env.conn, n=22)
    for _ in range(30):
        await env.watcher.step()
        env.now.return_value += 9999
        await env.watcher.step()
        env.now.return_value += 1
    assert env.reader.await_count == 20
    await env.watcher.step()
    assert env.reader.await_count == 21
    assert len({call.args[1] for call in env.reader.await_args_list}) == 21


@pytest.mark.anyio
async def test_no_access_or_quota_does_not_lose_snapshot(env):
    seed(env.conn)
    env.service.gh.budget_available.return_value = False
    await env.watcher.step()
    env.reader.assert_not_awaited()
    env.service.gh.budget_available.return_value = True
    env.now.return_value += 60000
    await env.watcher.step()
    env.now.return_value += 120000
    env.reader.side_effect = env.service.reader.ReadError(inaccessible=True)
    await env.watcher.step()
    env.now.return_value += 899999
    await env.watcher.step()
    assert env.reader.await_count == 2
    env.now.return_value += 1
    env.reader.side_effect = None
    await env.watcher.step()
    assert env.reader.await_count == 3
    assert env.events.call_args.args[0] == env.reader.return_value


@pytest.mark.anyio
async def test_completed_run_retires(env):
    seed(env.conn, run=True)
    env.reader.return_value = {"kind": "run", "state": "completed"}
    env.events.return_value = [{"event": "workflow_finished"}]
    await env.watcher.step()
    env.now.return_value += 86400000
    await env.watcher.step()
    env.now.return_value += 86400000
    await env.watcher.step()
    env.now.return_value += 10000
    await env.watcher.step()
    assert env.reader.await_count == 1
    assert env.engine.deliver_event.await_count == 1


def test_github_api(client, monkeypatch):
    from claudio_maestro.github import signin

    with closing(db.connect(client.app.state.settings.db_path)) as conn:
        seed(conn)
    status = AsyncMock(return_value="signed-in")
    monkeypatch.setattr(signin, "status", status)
    monkeypatch.setattr(signin, "login", AsyncMock(return_value="ana"))
    assert client.get("/api/bots/b/github?refresh=true").json() == {
        "status": "signed-in", "login": "ana", "watching": {"unknown": 1, "prs": 0, "issues": 0, "runs": 0},
    }
    status.assert_awaited_with(refresh=True)
    assert client.get("/api/bots/missing/github").status_code == 404
    status.return_value = "unread"
    assert client.get("/api/bots/b/github").json()["login"] is None


@pytest.mark.anyio
async def test_shared_target_keeps_a_paused_bots_baseline(env):
    seed(env.conn)
    seed(env.conn, "c")
    env.reader.return_value = {"kind": "issue", "state": "open", "readAt": 1}
    await env.watcher.step()
    env.conn.execute("UPDATE bots SET paused=1 WHERE id='b'")
    env.now.return_value += 120000
    env.reader.return_value = {"kind": "issue", "state": "open", "readAt": 2}
    await env.watcher.step()
    env.conn.execute("UPDATE bots SET paused=0")
    env.now.return_value += 120000
    env.reader.return_value = {"kind": "issue", "state": "open", "readAt": 3}
    env.events.reset_mock()
    await env.watcher.step()
    assert sorted(call.args[0]["readAt"] for call in env.events.call_args_list) == [1, 2]


def test_app_starts_and_cancels_watcher_after_engine(monkeypatch):
    from fastapi.testclient import TestClient

    from claudio_maestro.app import create_app
    from claudio_maestro.github.service import Watcher

    started = []
    closed = []

    async def step(watcher):
        started.append(watcher.engine.ready.is_set())
        try:
            import asyncio
            await asyncio.Event().wait()
        finally:
            closed.append(True)

    monkeypatch.setenv("MAESTRO_AUTOMATIONS", "1")
    monkeypatch.setattr(Watcher, "step", step)
    with TestClient(create_app()) as client:
        import time
        for _ in range(100):
            if started:
                break
            time.sleep(0.01)
        assert client.app.state.settings.automations
    assert started == closed == [True]


@pytest.mark.anyio
async def test_last_workflow_read_admits_paused_recipient_to_pending_queue(env):
    seed(env.conn, run=True)
    seed(env.conn, "c", run=True)
    env.conn.execute("UPDATE bots SET paused=1 WHERE id='b'")
    env.reader.return_value = {"kind": "run", "state": "completed"}
    env.events.return_value = [{"event": "workflow_finished"}]
    await env.watcher.step()
    # The engine defers a paused recipient, so it can resume even though the run is retired.
    assert {c.args[0] for c in env.engine.deliver_event.await_args_list} == {"b0", "c0"}
    assert not env.conn.execute("SELECT * FROM github_targets WHERE next_read_at IS NOT NULL").fetchall()


@pytest.mark.anyio
async def test_bad_response_for_one_target_cannot_starve_others(env):
    seed(env.conn, n=2)
    env.reader.side_effect = [KeyError("state"), {"kind": "issue", "state": "open"}]
    await env.watcher.step()
    env.now.return_value += 10000
    await env.watcher.step()
    assert [c.args[1] for c in env.reader.await_args_list] == [1, 2]


@pytest.mark.anyio
async def test_watcher_replays_after_interrupted_delivery(env):
    seed(env.conn)
    env.engine.deliver_event.side_effect = RuntimeError("interrupted")
    with pytest.raises(RuntimeError, match="interrupted"):
        await env.watcher.step()
    env.engine.deliver_event.side_effect = None
    env.now.return_value += 10000
    await env.service.Watcher(env.path, env.engine, clock=env.now).step()
    assert env.engine.deliver_event.await_count == 2
    assert all(c.args[0] is None for c in env.events.call_args_list)


@pytest.mark.anyio
async def test_filtered_workflow_keeps_watching_until_a_matching_attempt(env, monkeypatch):
    from claudio_maestro.github import diff

    seed(env.conn, run=True)
    # Use the real comparison, the engine acknowledges only the requested result.
    monkeypatch.setattr(diff, "events", env.real_diff)
    env.engine.deliver_event.side_effect = lambda a, r, event: event["result"] == "failure"
    assert diff.events is not env.events
    env.reader.return_value = {
        "kind": "run", "state": "completed", "conclusion": "success", "repo": "o/r", "number": 1,
        "updatedAt": 1000000, "readAt": 1000000,
    }
    await env.watcher.step()
    env.now.return_value += 61000
    env.reader.return_value.update(conclusion="failure", updatedAt=1060000, readAt=1061000)
    await env.watcher.step()
    env.now.return_value += 61000
    await env.watcher.step()
    assert env.reader.await_count == 2
    assert [c.args[2]["result"] for c in env.engine.deliver_event.await_args_list] == ["success", "failure"]


@pytest.mark.anyio
async def test_each_bots_workflow_counts_track_its_own_subscription(env):
    from claudio_maestro.github import watch

    seed(env.conn, run=True)
    seed(env.conn, "c", run=True)
    env.reader.return_value = {"kind": "run", "state": "completed"}
    env.events.return_value = [{"event": "workflow_finished"}]
    env.engine.deliver_event.side_effect = lambda a, r, e: a == "b0"
    await env.watcher.step()
    assert watch.counts(env.path, "b")["runs"] == 0
    assert watch.repositories(env.path, "b") == []
    assert watch.counts(env.path, "c")["runs"] == 1
    assert watch.repositories(env.path, "c") == ["o/r"]
    env.now.return_value += 60_000
    env.engine.deliver_event.side_effect = lambda a, r, e: True
    await env.watcher.step()
    seed(env.conn, "d", run=True)
    assert watch.counts(env.path, "d")["runs"] == 1
    assert watch.repositories(env.path, "d") == ["o/r"]
