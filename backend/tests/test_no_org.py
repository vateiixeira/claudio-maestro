"""The old agents organization (`claudio_maestro.org`) is gone from the backend."""

import asyncio
import importlib.util
import re
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

import claudio_maestro
from claudio_maestro import db
from claudio_maestro.agent.fake import FakeAgentFactory, text_turn
from claudio_maestro.sessions import SessionManager

ROUTE_PREFIXES = (
    "/api/org",
    "/api/agents",
    "/api/tasks",
    "/api/decisions",
    "/api/agent-notices",
)


def org_package_is_gone(spec, org_dir: Path) -> bool:
    """No module of the old package.

    A folder with only `__pycache__` (git does not delete it in a checkout that had the
    package) imports as an empty namespace package: that still counts as gone.
    """
    if spec is None:
        return True
    return spec.origin is None and not (org_dir.exists() and any(org_dir.rglob("*.py")))


def test_org_package_is_gone():
    root = Path(claudio_maestro.__file__).parent
    spec = importlib.util.find_spec("claudio_maestro.org")
    assert org_package_is_gone(spec, root / "org")


def test_org_package_check_accepts_a_leftover_pycache(tmp_path: Path):
    namespace = SimpleNamespace(origin=None)
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "x.cpython-313.pyc").write_bytes(b"")
    assert org_package_is_gone(None, tmp_path)
    assert org_package_is_gone(namespace, tmp_path)
    assert org_package_is_gone(namespace, tmp_path / "missing")


def test_org_package_check_rejects_python_files(tmp_path: Path):
    (tmp_path / "service.py").write_text("")
    assert not org_package_is_gone(SimpleNamespace(origin=None), tmp_path)
    assert not org_package_is_gone(SimpleNamespace(origin=str(tmp_path / "__init__.py")), tmp_path)


def test_nothing_imports_org():
    root = Path(claudio_maestro.__file__).parent
    pattern = re.compile(r"claudio_maestro\.org\b|from \.+org\b")
    offenders = [path for path in root.rglob("*.py") if pattern.search(path.read_text())]
    assert offenders == []


def test_no_org_routes(client):
    # The OpenAPI schema lists every route, including the ones of included routers.
    paths = set(client.app.openapi()["paths"])
    assert paths, "the schema should list the app's routes"
    assert not any(path.startswith(ROUTE_PREFIXES) for path in paths)


def test_org_settings_are_gone():
    from claudio_maestro.config import Settings

    fields = Settings.__dataclass_fields__
    assert "routines_scheduler" not in fields
    assert "hooks_port" not in fields


async def wait_until(predicate) -> None:
    deadline = time.monotonic() + 2
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("condição não atingida")
        await asyncio.sleep(0.005)


@pytest.mark.anyio
async def test_old_session_with_an_agent_id_behaves_as_an_ordinary_one(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "data" / "maestro.db"
    db_path.parent.mkdir(parents=True)
    folder = tmp_path / "home" / "app"
    folder.mkdir(parents=True)
    # A database as the last version with the agents organization left it (version 38).
    with monkeypatch.context() as patch:
        patch.setattr(db, "MIGRATIONS", db.MIGRATIONS[:38])
        patch.setattr(db, "SCHEMA_VERSION", 38)
        db.init_db(db_path)
        with closing(db.connect(db_path)) as conn:
            project_id = conn.execute(
                "INSERT INTO projects (name, path, color, position, created_at)"
                " VALUES ('app', ?, '#ff8800', 0, 0)",
                (str(folder),),
            ).lastrowid
            agent_id = conn.execute(
                "INSERT INTO agents (slug, name, project_id, created_at, updated_at)"
                " VALUES ('antigo', 'Antigo', ?, 1, 1)",
                (project_id,),
            ).lastrowid
            conn.execute(
                "INSERT INTO sessions (session_id, project_id, cwd, title, created_at,"
                " last_activity_at, last_seen_at, finished, agent_id)"
                " VALUES ('old-agent', ?, ?, 'Antiga', 1, 2, 2, 0, ?)",
                (project_id, str(folder), agent_id),
            )
    # The next start migrates it: the column and the agents are gone, the session stays.
    db.init_db(db_path)
    with closing(db.connect(db_path)) as conn:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(sessions)")}
        assert "agent_id" not in columns
        assert conn.execute("SELECT title FROM sessions WHERE session_id = 'old-agent'").fetchone()[0] == "Antiga"
    factory = FakeAgentFactory(script=lambda content: text_turn("s", "ok"))
    manager = SessionManager(
        db_path, lambda event: None, agent_factory=factory, history_exists=lambda sid, cwd: False
    )
    try:
        await manager.send("old-agent", "oi")
        session = manager.get("old-agent")
        await wait_until(lambda: session.state == "idle")
        assert factory.clients[-1].sent == ["oi"]
        # An ordinary session takes any permission mode, which an agent's never did.
        assert await session.set_options(permission_mode="plan") is True
        assert session.record.permission_mode == "plan"
        assert "agent_id" not in session.snapshot()
    finally:
        await manager.shutdown()
