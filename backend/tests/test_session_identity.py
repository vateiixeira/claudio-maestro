"""Identity of a session process: token (stored hashed) and environment."""

import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from test_sessions import fake_history, make_project

from claudio_maestro import db
from claudio_maestro.agent.base import AttachInfo
from claudio_maestro.agent.fake import FakeAgentFactory, text_turn
from claudio_maestro.runtime_rpc import identity
from claudio_maestro.sessions import SessionManager

IDENTITY_KEYS = {
    "MAESTRO_SESSION_ID", "MAESTRO_SESSION_TOKEN", "MAESTRO_RUNTIME_SOCKET", "PATH",
}


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "data" / "maestro.db"
    db.init_db(path)
    make_project(path, tmp_path / "home" / "app")
    return path


@pytest.fixture
def session_id(db_path: Path) -> str:
    sid = "11111111-1111-4111-8111-111111111111"
    with closing(db.connect(db_path)) as conn:
        conn.execute(
            "INSERT INTO sessions (session_id, project_id, cwd, title, created_at, last_activity_at)"
            " VALUES (?, 1, ?, 't', 0, 0)",
            (sid, "/tmp"),
        )
    return sid


def test_issue_token_replaces_previous(db_path: Path, session_id: str):
    first = identity.issue_token(db_path, session_id)
    second = identity.issue_token(db_path, session_id)
    assert first != second
    assert identity.session_for_token(db_path, first) is None
    assert identity.session_for_token(db_path, second) == session_id


def test_unknown_token_resolves_to_nothing(db_path: Path, session_id: str):
    identity.issue_token(db_path, session_id)
    assert identity.session_for_token(db_path, "nope") is None
    assert identity.session_for_token(db_path, "") is None


def test_token_stored_hashed(db_path: Path, session_id: str):
    token = identity.issue_token(db_path, session_id)
    with closing(sqlite3.connect(db_path)) as conn:
        [raw] = conn.execute("SELECT token_hash FROM session_tokens").fetchone()
    assert raw != token
    assert raw == hashlib.sha256(token.encode()).hexdigest()


def test_session_env_path_prefix(tmp_path: Path, db_path: Path, session_id: str):
    env = identity.session_env(db_path, tmp_path, session_id, "/usr/bin:/bin")
    assert env["PATH"] == f"{tmp_path / 'bin'}:/usr/bin:/bin"
    assert env["MAESTRO_SESSION_ID"] == session_id
    assert env["MAESTRO_RUNTIME_SOCKET"] == str(tmp_path / "runtime.sock")
    assert identity.session_for_token(db_path, env["MAESTRO_SESSION_TOKEN"]) == session_id


def test_session_env_empty_base_path_leaves_no_trailing_separator(
    tmp_path: Path, db_path: Path, session_id: str
):
    env = identity.session_env(db_path, tmp_path, session_id, "")
    assert env["PATH"] == str(tmp_path / "bin")


def test_session_env_drops_the_maestro_venv_bin(
    tmp_path: Path, db_path: Path, session_id: str, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("VIRTUAL_ENV", "/x/venv")
    env = identity.session_env(db_path, tmp_path, session_id, "/x/venv/bin:/usr/bin:/bin")
    assert env["PATH"] == f"{tmp_path / 'bin'}:/usr/bin:/bin"


def test_session_env_keeps_the_path_without_a_venv(
    tmp_path: Path, db_path: Path, session_id: str, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    env = identity.session_env(db_path, tmp_path, session_id, "/x/venv/bin:/usr/bin:/bin")
    assert env["PATH"] == f"{tmp_path / 'bin'}:/x/venv/bin:/usr/bin:/bin"


def test_token_deleted_with_session(db_path: Path, session_id: str):
    token = identity.issue_token(db_path, session_id)
    with closing(db.connect(db_path)) as conn:
        conn.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))
        [count] = conn.execute("SELECT COUNT(*) FROM session_tokens").fetchone()
    assert count == 0
    assert identity.session_for_token(db_path, token) is None


# In the manager -----------------------------------------------------------


class Env:
    def __init__(self, tmp_path: Path, db_path: Path) -> None:
        self.tmp_path = tmp_path
        self.db_path = db_path
        self.project = db_project(db_path)
        self.factory = FakeAgentFactory(script=lambda content: text_turn("x", "oi"))
        self.calls: list[str] = []
        self.manager = self.build()

    def session_env(self, session_id: str) -> dict[str, str]:
        self.calls.append(session_id)
        return identity.session_env(self.db_path, self.tmp_path, session_id, "/usr/bin")

    def build(self) -> SessionManager:
        return SessionManager(
            self.db_path,
            lambda event: None,
            agent_factory=self.factory,
            history_exists=fake_history(self.factory),
            session_env=self.session_env,
        )


def db_project(db_path: Path):
    from claudio_maestro import projects

    with closing(db.connect(db_path)) as conn:
        return projects.list_projects(conn)[0]


@pytest.fixture
async def env(tmp_path: Path, db_path: Path):
    env = Env(tmp_path, db_path)
    managers = [env.manager]
    env.managers = managers
    yield env
    for manager in managers:
        await manager.shutdown()


@pytest.mark.anyio
async def test_new_process_gets_identity_env(env: Env):
    session = env.manager.get(env.manager.create_session(env.project).session_id)

    await session.send("oi")

    [client] = env.factory.clients
    got = client.options.env
    assert IDENTITY_KEYS <= set(got)
    assert got["MAESTRO_SESSION_ID"] == session.session_id
    assert got["PATH"] == f"{env.tmp_path / 'bin'}:/usr/bin"
    assert identity.session_for_token(env.db_path, got["MAESTRO_SESSION_TOKEN"]) == session.session_id


@pytest.mark.anyio
async def test_reattach_keeps_token(env: Env):
    session = env.manager.get(env.manager.create_session(env.project).session_id)
    await session.send("oi")
    token = env.factory.clients[0].options.env["MAESTRO_SESSION_TOKEN"]
    assert env.calls == [session.session_id]

    # The backend restarts: a new manager on the same database attaches to the process
    # the agentd kept. No process starts, so no token is issued.
    restarted = env.build()
    env.managers.append(restarted)
    again = restarted.get(session.session_id)
    again._new_client(
        resume=True, attach=AttachInfo(agentd_id="abc", from_pos=0, init_response=None)
    )

    assert env.calls == [session.session_id]
    assert env.factory.clients[-1].options.env == {}
    assert identity.session_for_token(env.db_path, token) == session.session_id


@pytest.mark.anyio
async def test_resume_issues_new_token(env: Env):
    session = env.manager.get(env.manager.create_session(env.project).session_id)
    await session.send("oi")
    first = env.factory.clients[0].options.env["MAESTRO_SESSION_TOKEN"]
    await session.close()

    await session.send("de novo")

    second = env.factory.clients[1].options.env["MAESTRO_SESSION_TOKEN"]
    assert first != second
    assert identity.session_for_token(env.db_path, first) is None
    assert identity.session_for_token(env.db_path, second) == session.session_id


@pytest.mark.anyio
async def test_without_session_env_the_process_gets_no_identity(tmp_path: Path, db_path: Path):
    factory = FakeAgentFactory(script=lambda content: text_turn("x", "oi"))
    manager = SessionManager(
        db_path, lambda event: None, agent_factory=factory, history_exists=fake_history(factory)
    )
    try:
        session = manager.get(manager.create_session(db_project(db_path)).session_id)
        await session.send("oi")
        assert factory.clients[0].options.env == {}
    finally:
        await manager.shutdown()


def test_app_wires_the_identity_into_the_session_manager(tmp_path: Path):
    from fastapi.testclient import TestClient

    from claudio_maestro.app import create_app

    app = create_app(agent_factory=FakeAgentFactory())
    with TestClient(app, base_url="http://127.0.0.1:6660"):
        settings = app.state.settings
        with closing(db.connect(settings.db_path)) as conn:
            conn.execute(
                "INSERT INTO projects (name, path, color, position, created_at)"
                " VALUES ('p', ?, '#fff', 0, 0)",
                (str(tmp_path),),
            )
            conn.execute(
                "INSERT INTO sessions (session_id, project_id, cwd, title, created_at,"
                " last_activity_at) VALUES ('s1', last_insert_rowid(), ?, 't', 0, 0)",
                (str(tmp_path),),
            )
        env = app.state.sessions._session_env("s1")
        assert env["MAESTRO_SESSION_ID"] == "s1"
        assert env["MAESTRO_RUNTIME_SOCKET"] == str(settings.data_dir / "runtime.sock")
        assert env["PATH"].startswith(f"{settings.data_dir / 'bin'}:")
        assert identity.session_for_token(settings.db_path, env["MAESTRO_SESSION_TOKEN"]) == "s1"


def test_session_env_drops_the_released_venv_bin(
    tmp_path: Path, db_path: Path, session_id: str, monkeypatch: pytest.MonkeyPatch
):
    """After the app took `VIRTUAL_ENV` out of the environment, its `bin` is still dropped."""
    from claudio_maestro import envpath

    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.setattr(envpath, "_released_venv", "/x/venv")
    env = identity.session_env(db_path, tmp_path, session_id, "/x/venv/bin:/usr/bin:/bin")
    assert env["PATH"] == f"{tmp_path / 'bin'}:/usr/bin:/bin"
