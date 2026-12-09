"""The routes of the person for the bots: create, list, rename, configure, pause, delete."""

import time
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from claudio_maestro import db
from claudio_maestro.agent.fake import FakeAgentFactory, text_turn
from claudio_maestro.app import create_app
from claudio_maestro.bots import store, texts
from claudio_maestro.config import Settings

APP_ORIGIN = "http://localhost:6600"
BACKEND_URL = "http://127.0.0.1:6660"


@pytest.fixture
def api(home: Path, data_dir: Path) -> Iterator[TestClient]:
    factory = FakeAgentFactory(script=lambda content: text_turn("s", "ok"))
    app = create_app(
        settings=Settings(home_dir=home, data_dir=data_dir),
        agent_factory=factory,
        history_exists=lambda sid, cwd: any(
            c.options.session_id == sid and c.sent for c in factory.clients
        ),
    )
    with TestClient(
        app, base_url=BACKEND_URL, headers={"origin": APP_ORIGIN, "x-maestro": "1"}
    ) as client:
        client.app_state = app
        client.factory = factory
        yield client


def wait_for(predicate, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "tempo esgotado"
        time.sleep(0.02)


def rows(api: TestClient, sql: str, *params) -> list[dict]:
    with closing(db.connect(api.app_state.state.settings.db_path)) as conn:
        return [dict(row) for row in conn.execute(sql, params).fetchall()]


def create(api: TestClient, **body) -> dict:
    response = api.post("/api/bots", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def test_create_returns_the_bot_and_starts_its_home_chat(api):
    bot = create(api, name="Ana", identity="Revisa PRs.", mascot="B1", color="#f4c4cf")
    assert bot["id"].startswith("bot_") and bot["name"] == "Ana"
    assert bot["mascot"] == "B1" and bot["color"] == "#f4c4cf" and bot["paused"] is False
    assert bot["permission_mode"] is None and bot["items_stale"] == "5"
    assert bot["description"] == "Revisa PRs."
    assert bot["notifications"] == store.DEFAULT_NOTIFICATIONS
    assert Path(bot["home"]).is_dir() and Path(bot["home"]).parent.name == "bots"
    chat = bot["chat_session_id"]
    wait_for(lambda: any(c.sent for c in api.factory.clients if c.options.session_id == chat))
    assert [m for c in api.factory.clients for m in c.sent] == [texts.KICKOFF]
    # The hidden project is not in the project list.
    assert all(p["id"] != bot["project_id"] for p in api.get("/api/projects").json())


def test_create_with_nothing_names_it(api):
    assert create(api)["name"] == "Novo bot"
    assert create(api, name="")["name"] == "Novo bot 2"
    assert create(api, name="   ")["name"] == "Novo bot 3"


def test_list_and_get(api):
    first = create(api, name="Ana", identity="Revisa PRs.")
    second = create(api, name="Bia")
    listed = api.get("/api/bots").json()
    assert {b["id"] for b in listed} == {first["id"], second["id"]}
    by_id = {b["id"]: b for b in listed}
    assert by_id[first["id"]]["description"] == "Revisa PRs."
    assert by_id[second["id"]]["description"] is None  # the starter soul has none
    assert api.get(f"/api/bots/{first['id']}").json()["name"] == "Ana"
    missing = api.get("/api/bots/bot_nope")
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "bot_not_found"


def test_rename_to_a_taken_name_is_a_400_with_the_message(api):
    create(api, name="Ana")
    other = create(api, name="Bia")
    response = api.patch(f"/api/bots/{other['id']}", json={"name": "ana"})
    assert response.status_code == 400
    assert response.json()["detail"] == {"code": "invalid_argument", "message": store.NAME_TAKEN}
    renamed = api.patch(f"/api/bots/{other['id']}", json={"name": "Cléo"})
    assert renamed.status_code == 200 and renamed.json()["name"] == "Cléo"
    assert rows(api, "SELECT name FROM projects WHERE id = ?", other["project_id"])[0]["name"] == "Cléo"


def test_patch_changes_name_and_settings_together_or_not_at_all(api):
    bot = create(api, name="Ana")
    done = api.patch(
        f"/api/bots/{bot['id']}",
        json={"name": "Ani", "color": "#c9b8e8", "model": "opus", "permission_mode": "acceptEdits"},
    )
    assert done.status_code == 200
    body = done.json()
    assert (body["name"], body["color"], body["model"], body["permission_mode"]) == (
        "Ani", "#c9b8e8", "opus", "acceptEdits"
    )
    refused = api.patch(f"/api/bots/{bot['id']}", json={"name": "Nova", "permission_mode": "plan"})
    assert refused.status_code == 400
    assert api.get(f"/api/bots/{bot['id']}").json()["name"] == "Ani"
    cleared = api.patch(f"/api/bots/{bot['id']}", json={"model": None})
    assert cleared.json()["model"] is None


@pytest.mark.parametrize(
    "body",
    [{"name": 5}, {"name": ["x"]}, {"nome": "x"}, {"id": "x"}, {"paused": True}],
)
def test_patch_refuses_what_is_not_a_setting(api, body):
    bot = create(api, name="Ana")
    response = api.patch(f"/api/bots/{bot['id']}", json=body)
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "invalid_argument"


def test_create_refuses_a_name_that_is_not_text(api):
    assert api.post("/api/bots", json={"name": 7}).status_code == 400
    assert api.post("/api/bots", json=["x"]).status_code == 400
    assert api.post("/api/bots", content=b"{", headers={"content-type": "application/json"}).status_code == 400
    assert rows(api, "SELECT * FROM bots") == []


def test_pause_and_resume(api):
    bot = create(api, name="Ana")
    paused = api.post(f"/api/bots/{bot['id']}/pause")
    assert paused.status_code == 200 and paused.json()["paused"] is True
    resumed = api.post(f"/api/bots/{bot['id']}/resume")
    assert resumed.status_code == 200 and resumed.json()["paused"] is False
    assert api.post("/api/bots/bot_nope/pause").status_code == 404


def test_delete(api):
    bot = create(api, name="Ana")
    home = Path(bot["home"])
    response = api.delete(f"/api/bots/{bot['id']}")
    assert response.status_code == 204
    assert home.is_dir()
    assert api.get("/api/bots").json() == []
    assert rows(api, "SELECT * FROM sessions WHERE project_id = ?", bot["project_id"]) == []
    assert api.delete(f"/api/bots/{bot['id']}").status_code == 404


def test_settings_roundtrip_and_disabled(api):
    assert api.get("/api/bots/settings").json() == {"enabled": True, "confirm_new_home": True}
    bot = create(api, name="Ana")
    saved = api.put("/api/bots/settings", json={"enabled": False})
    assert saved.json() == {"enabled": False, "confirm_new_home": True}
    refused = api.post("/api/bots", json={"name": "Bia"})
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "bots_disabled"
    assert api.post(f"/api/bots/{bot['id']}/pause").status_code == 409
    assert api.get("/api/bots").status_code == 200
    assert api.put("/api/bots/settings", json={"enabled": "sim"}).status_code == 400
    assert api.put("/api/bots/settings", json={"ligado": True}).status_code == 400
    assert api.put("/api/bots/settings", json=[1]).status_code == 400
    assert api.put("/api/bots/settings", json={"enabled": True}).json()["enabled"] is True


def test_sessions_of_a_bot_carry_it_in_the_listing(api):
    bot = create(api, name="Ana", mascot="B1")
    listed = api.get(f"/api/projects/{bot['project_id']}/sessions").json()
    assert listed[0]["bot"] == {
        "id": bot["id"], "name": "Ana", "mascot": "B1", "color": bot["color"], "home": True,
    }


def test_requests_without_the_maestro_header_are_refused(api):
    bare = TestClient(api.app_state, base_url=BACKEND_URL, headers={"origin": APP_ORIGIN})
    assert bare.get("/api/bots").status_code == 403
    assert bare.post("/api/bots", json={}).status_code == 403
    assert bare.get("/api/bots/settings").status_code == 403
