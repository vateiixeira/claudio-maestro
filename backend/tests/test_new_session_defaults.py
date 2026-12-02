"""Preferences for new sessions: model, effort and mode."""

import time
from contextlib import closing, contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from claudio_maestro import db
from claudio_maestro.agent.fake import FakeAgentFactory
from claudio_maestro.app import create_app

APP_ORIGIN = "http://localhost:6600"
BACKEND_URL = "http://127.0.0.1:6660"


@contextmanager
def client(monkeypatch: pytest.MonkeyPatch, cli_mode: str | None):
    # `SessionManager.__init__` reads `user_default_permission_mode` at construction,
    # so the patch has to come before `create_app`.
    monkeypatch.setattr("claudio_maestro.sessions.user_default_permission_mode", lambda: cli_mode)
    app = create_app(agent_factory=FakeAgentFactory(), history_exists=lambda sid, cwd: False)
    with TestClient(app, base_url=BACKEND_URL, headers={"origin": APP_ORIGIN, "x-maestro": "1"}) as c:
        yield c


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch):
    with client(monkeypatch, None) as c:
        yield c


def project(api: TestClient, home: Path) -> int:
    (home / "app").mkdir()
    r = api.post("/api/projects", json={"name": "app", "path": str(home / "app"), "color": "#ff8800"})
    return r.json()["id"]


def create(api: TestClient, pid: int) -> dict:
    r = api.post(f"/api/projects/{pid}/sessions")
    assert r.status_code == 201
    return r.json()


def write_raw_preferences(api: TestClient, raw: str) -> None:
    """Writes the row behind the validation, as an old or damaged database could hold it."""
    with closing(db.connect(api.app.state.settings.db_path)) as conn, db.transaction(conn):
        conn.execute(
            "INSERT INTO app_state (key, value) VALUES ('preferences', ?)"
            " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (raw,),
        )


def test_new_sessions_use_the_saved_defaults(api, home):
    pid = project(api, home)
    r = api.put("/api/state/preferences", json={
        "new_session_model": "opus", "new_session_effort": "high", "new_session_mode": "acceptEdits",
    })
    assert r.status_code == 200
    s = create(api, pid)
    assert (s["model"], s["effort"], s["permission_mode"]) == ("opus", "high", "acceptEdits")
    # Kept on the record, not only in the reply.
    again = api.get(f"/api/sessions/{s['session_id']}").json()
    assert (again["model"], again["effort"], again["permission_mode"]) == ("opus", "high", "acceptEdits")


def test_bypass_can_be_saved_and_new_sessions_start_in_it(api, home):
    # The confirmation happens in the interface, when the user picks it.
    pid = project(api, home)
    r = api.put("/api/state/preferences", json={"new_session_mode": "bypassPermissions"})
    assert r.status_code == 200
    s = create(api, pid)
    assert s["permission_mode"] == "bypassPermissions"
    again = api.get(f"/api/sessions/{s['session_id']}").json()
    assert again["permission_mode"] == "bypassPermissions"


def test_saved_bypass_wins_over_the_cli_default(monkeypatch, home):
    with client(monkeypatch, "plan") as api:
        pid = project(api, home)
        api.put("/api/state/preferences", json={"new_session_mode": "bypassPermissions"})
        assert create(api, pid)["permission_mode"] == "bypassPermissions"


def test_bypass_saved_in_the_database_is_read_back(api, home):
    pid = project(api, home)
    write_raw_preferences(api, '{"new_session_mode": "bypassPermissions"}')
    assert create(api, pid)["permission_mode"] == "bypassPermissions"


def test_the_agent_of_a_bypass_session_starts_in_bypass(monkeypatch, home):
    factory = FakeAgentFactory()
    monkeypatch.setattr("claudio_maestro.sessions.user_default_permission_mode", lambda: None)
    app = create_app(agent_factory=factory, history_exists=lambda sid, cwd: False)
    headers = {"origin": APP_ORIGIN, "x-maestro": "1"}
    with TestClient(app, base_url=BACKEND_URL, headers=headers) as api:
        pid = project(api, home)
        api.put("/api/state/preferences", json={"new_session_mode": "bypassPermissions"})
        sid = create(api, pid)["session_id"]
        r = api.post(f"/api/sessions/{sid}/messages", json={"text": "oi"})
        assert r.status_code < 300, r.text
        deadline = time.monotonic() + 5
        while not factory.clients and time.monotonic() < deadline:
            time.sleep(0.02)
        assert factory.clients
        assert factory.clients[0].options.permission_mode == "bypassPermissions"


@pytest.mark.parametrize("override,expected", [(None, "plan"), ("acceptEdits", "acceptEdits")])
def test_codex_starts_in_the_saved_mode_or_the_conversation_override(monkeypatch, home, override, expected):
    factory = FakeAgentFactory()
    monkeypatch.setattr("claudio_maestro.providers.codex_binary", lambda: "/absolute/bin/codex")
    app = create_app(agent_factory=factory, history_exists=lambda sid, cwd: False)
    headers = {"origin": APP_ORIGIN, "x-maestro": "1"}
    with TestClient(app, base_url=BACKEND_URL, headers=headers) as api:
        pid = project(api, home)
        assert api.put("/api/state/preferences", json={
            "codex_enabled": True, "codex_new_session_mode": "plan",
        }).is_success
        created = api.post(f"/api/projects/{pid}/sessions", json={"provider": "codex"})
        assert created.is_success, created.text
        sid = created.json()["session_id"]
        if override is not None:
            assert api.patch(f"/api/sessions/{sid}", json={"permission_mode": override}).is_success
        assert api.post(f"/api/sessions/{sid}/messages", json={"text": "oi"}).is_success
        deadline = time.monotonic() + 5
        while not factory.clients and time.monotonic() < deadline:
            time.sleep(0.02)
        assert factory.clients
        assert factory.clients[0].options.provider == "codex"
        assert factory.clients[0].options.permission_mode == expected


def test_without_defaults_sessions_start_as_before(monkeypatch, home):
    with client(monkeypatch, "plan") as api:
        s = create(api, project(api, home))
    assert (s["model"], s["effort"], s["permission_mode"]) == (None, None, "plan")


def test_saved_mode_wins_over_the_cli_default(monkeypatch, home):
    with client(monkeypatch, "plan") as api:
        pid = project(api, home)
        api.put("/api/state/preferences", json={"new_session_mode": "acceptEdits"})
        assert create(api, pid)["permission_mode"] == "acceptEdits"


def test_null_mode_falls_back_to_the_cli_default(monkeypatch, home):
    with client(monkeypatch, "plan") as api:
        pid = project(api, home)
        api.put("/api/state/preferences", json={"new_session_mode": None})
        assert create(api, pid)["permission_mode"] == "plan"


@pytest.mark.parametrize("raw", [
    "{not json",
    "[]",
    '{"new_session_model": 7, "new_session_effort": ["high"], "new_session_mode": {}}',
    '{"new_session_model": "", "new_session_effort": "turbo", "new_session_mode": "inventado"}',
])
def test_unreadable_preferences_are_ignored(monkeypatch, home, raw):
    with client(monkeypatch, "plan") as api:
        pid = project(api, home)
        write_raw_preferences(api, raw)
        s = create(api, pid)
    assert (s["model"], s["effort"], s["permission_mode"]) == (None, None, "plan")


def test_valid_keys_survive_invalid_neighbours(api, home):
    pid = project(api, home)
    write_raw_preferences(api, '{"new_session_model": "opus", "new_session_effort": "turbo"}')
    s = create(api, pid)
    assert (s["model"], s["effort"]) == ("opus", None)


@pytest.mark.parametrize("body", [
    {"new_session_model": ""},
    {"new_session_model": "   "},
    {"new_session_model": "x" * 101},
    {"new_session_model": 7},
    {"new_session_effort": "turbo"},
    {"new_session_effort": 3},
    {"new_session_mode": "qualquer"},
])
def test_invalid_defaults_are_refused(api, body):
    assert api.put("/api/state/preferences", json=body).status_code == 400


def test_null_defaults_are_accepted(api):
    body = {"new_session_model": None, "new_session_effort": None, "new_session_mode": None}
    assert api.put("/api/state/preferences", json=body).status_code == 200
