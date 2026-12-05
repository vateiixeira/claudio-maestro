"""Periodic sweep of the CLI's per-session folders in the temp directory."""

import asyncio
import os
import threading
import time
import uuid
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_sessions import (
    env_cleanup,  # noqa: F401  (fixture)
    make_env,  # noqa: F401  (fixture)
    wait_until,
)

from claudio_maestro import db, sessiontemp
from claudio_maestro.agent.agentd_client import AgentdUnavailable
from claudio_maestro.agent.fake import text_turn
from claudio_maestro.cliwatch import history_folder_name

RETENTION = 24 * 3600


@pytest.fixture(autouse=True)
def temp_root(monkeypatch, tmp_path):
    monkeypatch.setattr(sessiontemp, "gettempdir", lambda: str(tmp_path))
    # No real `ps` by default: the tests that care replace it.
    monkeypatch.setattr(sessiontemp, "session_ids_in_processes", lambda: set())


def later(days: float = 3) -> float:
    """A `now` far ahead, so what was just created is old (ctime cannot be set)."""
    return time.time() + days * 86_400


def make_folder(tmp_path: Path, session_id: str, project: str) -> Path:
    """`/tmp/claude-<uid>/<slug>/<session_id>` with a scratchpad, tasks and a heavy venv."""
    folder = tmp_path / f"claude-{os.getuid()}"
    for part in (history_folder_name(project), session_id):
        folder.mkdir(mode=0o700, exist_ok=True)
        folder.chmod(0o700)
        folder = folder / part
    (folder / "scratchpad" / "venv").mkdir(parents=True, mode=0o700)
    (folder / "scratchpad" / "venv" / "pyvenv.cfg").write_text("x")
    (folder / "tasks").mkdir(mode=0o700)
    folder.chmod(0o700)
    return folder


@pytest.fixture
def env(make_env, env_cleanup):  # noqa: F811
    env = make_env(script=lambda content: text_turn("x", "ok"))
    env_cleanup.append(env.manager)
    return env


def folder_of(env, tmp_path: Path, session) -> Path:
    return make_folder(tmp_path, session.session_id, session.record.cwd)


@pytest.mark.anyio
async def test_deletes_the_whole_folder_of_an_old_closed_known_session(env, tmp_path):
    session = env.new_session()
    folder = folder_of(env, tmp_path, session)

    removed = await env.manager.sweep_scratchpads(RETENTION, later())

    assert removed == 1
    assert not folder.exists()


@pytest.mark.anyio
async def test_keeps_unknown_sessions(env, tmp_path):
    folder = make_folder(tmp_path, str(uuid.uuid4()), str(env.project.path))

    assert await env.manager.sweep_scratchpads(RETENTION, later()) == 0

    assert folder.exists()


@pytest.mark.anyio
async def test_keeps_recent_folders(env, tmp_path):
    session = env.new_session()
    folder = folder_of(env, tmp_path, session)

    assert await env.manager.sweep_scratchpads(RETENTION, time.time()) == 0

    assert folder.exists()


@pytest.mark.anyio
async def test_keeps_a_folder_whose_slug_is_not_the_sessions(env, tmp_path):
    session = env.new_session()
    folder = make_folder(tmp_path, session.session_id, str(tmp_path / "outro-projeto"))

    assert await env.manager.sweep_scratchpads(RETENTION, later()) == 0

    assert folder.exists()


@pytest.mark.anyio
async def test_matches_the_history_directory_slug_too(env, tmp_path):
    session = env.new_session()
    worktree = str(tmp_path / "home" / "app" / ".claude" / "worktrees" / "x")
    with closing(db.connect(env.db_path)) as conn:
        conn.execute(
            "UPDATE sessions SET history_dir = ? WHERE session_id = ?",
            (worktree, session.session_id),
        )
    env.manager._sessions.clear()
    folder = make_folder(tmp_path, session.session_id, worktree)

    assert await env.manager.sweep_scratchpads(RETENTION, later()) == 1

    assert not folder.exists()


@pytest.mark.anyio
async def test_keeps_sessions_of_other_providers(env, tmp_path):
    session = env.new_session()
    folder = folder_of(env, tmp_path, session)
    with closing(db.connect(env.db_path)) as conn:
        conn.execute("UPDATE sessions SET provider = 'codex' WHERE session_id = ?", (session.session_id,))
    env.manager._sessions.clear()

    assert await env.manager.sweep_scratchpads(RETENTION, later()) == 0

    assert folder.exists()


@pytest.mark.anyio
async def test_keeps_a_session_with_a_live_client_and_cleans_it_after_closing(env, tmp_path):
    session = env.new_session()
    await session.send("oi")
    await wait_until(lambda: session.state == "idle")
    folder = folder_of(env, tmp_path, session)

    assert await env.manager.sweep_scratchpads(RETENTION, later()) == 0
    assert folder.exists()

    await session.close()
    # Closing already dropped the heavy folders; the rest waits for the sweep.
    assert not (folder / "scratchpad" / "venv").exists()
    assert (folder / "tasks").exists()
    assert await env.manager.sweep_scratchpads(RETENTION, later()) == 1
    assert not folder.exists()


@pytest.mark.anyio
async def test_keeps_sessions_that_may_still_have_a_process(env, tmp_path):
    held = env.new_session()
    unclosed = env.new_session()
    turn = env.new_session()
    folders = [folder_of(env, tmp_path, item) for item in (held, unclosed, turn)]
    env.manager._agentd_held.add(held.session_id)
    unclosed._unclosed_clients.append(object())  # a client whose close failed
    turn.record.turn_open = True

    assert await env.manager.sweep_scratchpads(RETENTION, later()) == 0

    assert all(folder.exists() for folder in folders)


@pytest.mark.anyio
async def test_keeps_sessions_the_agentd_holds(env, tmp_path):
    session = env.new_session()
    other = env.new_session()
    kept = folder_of(env, tmp_path, session)
    removed = folder_of(env, tmp_path, other)

    async def live_children(**_):
        return [SimpleNamespace(session_id=session.session_id, exit_code=None)]

    env.manager._agentd = SimpleNamespace(live_children=live_children)

    assert await env.manager.sweep_scratchpads(RETENTION, later()) == 1

    assert kept.exists()
    assert not removed.exists()


@pytest.mark.anyio
async def test_a_child_that_already_exited_does_not_protect_the_folder(env, tmp_path):
    session = env.new_session()
    folder = folder_of(env, tmp_path, session)

    async def live_children(**_):
        return [SimpleNamespace(session_id=session.session_id, exit_code=0)]

    env.manager._agentd = SimpleNamespace(live_children=live_children)

    assert await env.manager.sweep_scratchpads(RETENTION, later()) == 1
    assert not folder.exists()


@pytest.mark.anyio
async def test_does_nothing_when_the_agentd_cannot_be_asked(env, tmp_path):
    session = env.new_session()
    folder = folder_of(env, tmp_path, session)

    async def live_children(**_):
        raise RuntimeError("socket quebrado")

    env.manager._agentd = SimpleNamespace(live_children=live_children)

    assert await env.manager.sweep_scratchpads(RETENTION, later()) == 0
    assert folder.exists()


@pytest.mark.anyio
async def test_a_failed_deletion_is_logged_and_the_sweep_goes_on(env, tmp_path, monkeypatch, caplog):
    first = env.new_session()
    second = env.new_session()
    folders = {item.session_id: folder_of(env, tmp_path, item) for item in (first, second)}
    original = sessiontemp.delete_session_folder

    def flaky(folder, retention, now=None):
        if folder.session_id == first.session_id:
            raise PermissionError("sem permissão")
        return original(folder, retention, now)

    monkeypatch.setattr(sessiontemp, "delete_session_folder", flaky)

    with caplog.at_level("WARNING"):
        removed = await env.manager.sweep_scratchpads(RETENTION, later())

    assert removed == 1
    assert folders[first.session_id].exists()
    assert not folders[second.session_id].exists()
    assert any(first.session_id in record.getMessage() for record in caplog.records)


@pytest.mark.anyio
async def test_disk_work_runs_off_the_event_loop(env, tmp_path, monkeypatch):
    session = env.new_session()
    folder_of(env, tmp_path, session)
    loop_thread = threading.get_ident()
    seen = []
    original = sessiontemp.list_session_folders

    def spy(*args, **kwargs):
        seen.append(threading.get_ident())
        return original(*args, **kwargs)

    monkeypatch.setattr(sessiontemp, "list_session_folders", spy)
    await env.manager.sweep_scratchpads(RETENTION, later())

    assert seen and seen[0] != loop_thread


@pytest.mark.anyio
async def test_the_loop_sweeps_once_per_interval(env, monkeypatch):
    calls = []
    sleeps = []

    async def sweep(retention, now=None):
        calls.append(retention)
        return 0

    async def fake_sleep(delay):
        sleeps.append(delay)
        if len(sleeps) > 3:
            raise asyncio.CancelledError

    monkeypatch.setattr(env.manager, "sweep_scratchpads", sweep)

    with pytest.raises(asyncio.CancelledError):
        await env.manager.run_scratchpad_sweep(3600, RETENTION, sleep=fake_sleep)

    assert sleeps[1:] == [3600, 3600, 3600]
    assert sleeps[0] <= 60  # a short wait after startup, not a full hour
    assert calls == [RETENTION] * 3


@pytest.mark.anyio
async def test_the_loop_survives_a_failing_sweep(env, monkeypatch):
    calls = []
    sleeps = []

    async def sweep(retention, now=None):
        calls.append(1)
        raise RuntimeError("falhou")

    async def fake_sleep(delay):
        sleeps.append(delay)
        if len(sleeps) > 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(env.manager, "sweep_scratchpads", sweep)

    with pytest.raises(asyncio.CancelledError):
        await env.manager.run_scratchpad_sweep(3600, RETENTION, sleep=fake_sleep)

    assert len(calls) == 2


# Review fixes ---------------------------------------------------------------------


@pytest.mark.anyio
async def test_keeps_everything_when_the_agentd_does_not_answer(env, tmp_path):
    session = env.new_session()
    folder = folder_of(env, tmp_path, session)

    async def live_children(**_):
        return None  # a hung agentd looks like this (timeout), not like "no agentd"

    async def ensure_running(*, start=True):
        return None  # the socket accepts the connection

    env.manager._agentd = SimpleNamespace(live_children=live_children, ensure_running=ensure_running)

    assert await env.manager.sweep_scratchpads(RETENTION, later()) == 0
    assert folder.exists()


@pytest.mark.anyio
async def test_no_agentd_running_means_nothing_is_held(env, tmp_path):
    session = env.new_session()
    folder = folder_of(env, tmp_path, session)
    asked = []

    async def live_children(**_):
        asked.append(1)
        return None

    async def ensure_running(*, start=True):
        assert start is False  # the sweep never starts an agentd
        raise AgentdUnavailable("agentd não está rodando")

    env.manager._agentd = SimpleNamespace(live_children=live_children, ensure_running=ensure_running)

    assert await env.manager.sweep_scratchpads(RETENTION, later()) == 1
    assert not folder.exists()
    assert asked == []


@pytest.mark.anyio
async def test_keeps_everything_when_the_agentd_connect_hangs(env, tmp_path, monkeypatch):
    session = env.new_session()
    folder = folder_of(env, tmp_path, session)

    async def ensure_running(*, start=True):
        await asyncio.sleep(60)

    async def live_children(**_):
        return []

    monkeypatch.setattr("claudio_maestro.sessions.SCRATCHPAD_AGENTD_TIMEOUT", 0.05)
    env.manager._agentd = SimpleNamespace(live_children=live_children, ensure_running=ensure_running)

    assert await env.manager.sweep_scratchpads(RETENTION, later()) == 0
    assert folder.exists()


@pytest.mark.anyio
async def test_a_connect_waits_for_the_deletion_in_progress(env, tmp_path, monkeypatch):
    session = env.new_session()
    folder = folder_of(env, tmp_path, session)
    started = threading.Event()
    release = threading.Event()
    original = sessiontemp.delete_session_folder

    def slow(*args, **kwargs):
        started.set()
        release.wait(2)
        return original(*args, **kwargs)

    monkeypatch.setattr(sessiontemp, "delete_session_folder", slow)
    sweeping = asyncio.create_task(env.manager.sweep_scratchpads(RETENTION, later()))
    assert await asyncio.to_thread(started.wait, 2)
    sending = asyncio.create_task(session.send("de novo"))
    await asyncio.sleep(0.05)

    try:
        assert env.factory.clients == []  # the process only starts after the deletion
    finally:
        release.set()
    assert await sweeping == 1
    await sending
    await wait_until(lambda: session.state == "idle")

    assert not folder.exists()
    assert len(env.factory.clients) == 1


@pytest.mark.anyio
async def test_a_session_that_started_meanwhile_is_not_deleted(env, tmp_path):
    session = env.new_session()
    folder = folder_of(env, tmp_path, session)
    await session.send("oi")
    await wait_until(lambda: session.state == "idle")

    # The guard inside the session itself, right before the thread starts.
    assert await session.delete_temp_folder(lambda: True) is False
    assert folder.exists()


@pytest.mark.anyio
async def test_does_not_walk_the_tree_of_folders_it_would_never_delete(env, tmp_path, monkeypatch):
    session = env.new_session()
    known = folder_of(env, tmp_path, session)
    unknown = make_folder(tmp_path, str(uuid.uuid4()), str(env.project.path))
    elsewhere = make_folder(tmp_path, session.session_id, str(tmp_path / "outro-projeto"))
    walked = []
    original = sessiontemp._tree_is_older_than

    def spy(root, cutoff):
        walked.append(root)
        return original(root, cutoff)

    monkeypatch.setattr(sessiontemp, "_tree_is_older_than", spy)

    assert await env.manager.sweep_scratchpads(RETENTION, later()) == 1

    assert unknown not in walked and elsewhere not in walked
    assert unknown.exists() and elsewhere.exists()
    assert not known.exists()


@pytest.mark.anyio
async def test_keeps_a_session_whose_id_is_in_a_running_command_line(env, tmp_path, monkeypatch):
    held = env.new_session()
    other = env.new_session()
    kept = folder_of(env, tmp_path, held)
    removed = folder_of(env, tmp_path, other)
    monkeypatch.setattr(sessiontemp, "session_ids_in_processes", lambda: {held.session_id})

    assert await env.manager.sweep_scratchpads(RETENTION, later()) == 1

    assert kept.exists()
    assert not removed.exists()


@pytest.mark.anyio
async def test_keeps_everything_when_the_process_list_fails(env, tmp_path, monkeypatch):
    session = env.new_session()
    folder = folder_of(env, tmp_path, session)

    def broken():
        raise OSError("ps indisponível")

    monkeypatch.setattr(sessiontemp, "session_ids_in_processes", broken)

    assert await env.manager.sweep_scratchpads(RETENTION, later()) == 0
    assert folder.exists()


@pytest.mark.anyio
async def test_lists_the_processes_only_when_there_are_candidates(env, tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(sessiontemp, "session_ids_in_processes", lambda: calls.append(1) or set())
    session = env.new_session()
    folder_of(env, tmp_path, session)

    assert await env.manager.sweep_scratchpads(RETENTION, time.time()) == 0  # recent
    assert calls == []
    assert await env.manager.sweep_scratchpads(RETENTION, later()) == 1
    assert calls == [1]
