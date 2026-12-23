"""The routes of the person for the bots: create, list, rename, configure, pause, delete."""

import time
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from orchestration.helpers import (
    insert_dispatch,
    insert_run,
    insert_task,
    insert_worker,
)
from test_sessions_api import make_project, wait_state

from claudio_maestro import botnotes, db
from claudio_maestro.agent.fake import FakeAgentFactory, text_turn, tool_turn
from claudio_maestro.app import create_app
from claudio_maestro.automations import store as automations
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
    sent = [m for c in api.factory.clients for m in c.sent]
    assert [botnotes.split(m)[0] for m in sent] == [texts.KICKOFF]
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


def test_patch_changes_only_the_fields_of_the_routines_it_names(api):
    bot = create(api, name="Ana")
    assert bot["look_around"] == {"on": True, "every": "every-4h", "weekdaysOnly": True, "focus": ""}
    assert bot["tidy_up"] == {"on": True, "every": "night"}
    done = api.patch(
        f"/api/bots/{bot['id']}",
        json={"color": "#c9b8e8", "look_around": {"every": "twice-daily", "focus": "PRs"}, "tidy_up": {"on": False}},
    )
    assert done.status_code == 200, done.text
    body = done.json()
    assert body["color"] == "#c9b8e8"
    assert body["look_around"] == {"on": True, "every": "twice-daily", "weekdaysOnly": True, "focus": "PRs"}
    assert body["tidy_up"] == {"on": False, "every": "night"}
    # Another patch keeps what it does not name, and turning it on stamps `since`.
    again = api.patch(f"/api/bots/{bot['id']}", json={"look_around": {"on": False}})
    assert again.json()["look_around"]["every"] == "twice-daily" and again.json()["look_around"]["on"] is False
    back = api.patch(f"/api/bots/{bot['id']}", json={"look_around": {"on": True}}).json()["look_around"]
    assert isinstance(back["since"], int) and back["since"] > 1_700_000_000_000
    assert api.get(f"/api/bots/{bot['id']}").json()["look_around"] == back


@pytest.mark.parametrize(
    "body",
    [
        {"look_around": "off"}, {"look_around": ["on"]}, {"look_around": {"on": "no"}},
        {"look_around": {"every": "never"}}, {"look_around": {"weekdaysOnly": 1}},
        {"look_around": {"focus": "x" * 501}}, {"look_around": {"focus": 3}}, {"look_around": {"since": 1}},
        {"tidy_up": {"every": "day"}}, {"tidy_up": {"on": None}}, {"tidy_up": 5}, {"tidy_up": {"focus": "x"}},
    ],
)
def test_patch_refuses_a_routine_change_that_is_wrong_and_changes_nothing(api, body):
    bot = create(api, name="Ana")
    response = api.patch(f"/api/bots/{bot['id']}", json={"color": "#c9b8e8", **body})
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "invalid_argument"
    fresh = api.get(f"/api/bots/{bot['id']}").json()
    assert fresh["color"] == bot["color"]
    assert (fresh["look_around"], fresh["tidy_up"]) == (bot["look_around"], bot["tidy_up"])


def test_patch_of_only_a_routine_announces_the_change(api):
    bot = create(api, name="Ana")
    seen = []
    service = api.app_state.state.bots
    original = service.changed
    service.changed = lambda: (seen.append(1), original())
    try:
        assert api.patch(f"/api/bots/{bot['id']}", json={"look_around": {"on": False}}).status_code == 200
    finally:
        service.changed = original
    assert seen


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
    assert api.get("/api/bots/settings").json() == {"enabled": True, "confirm_new_home": True, "confirm_delete_automation": True}
    bot = create(api, name="Ana")
    saved = api.put("/api/bots/settings", json={"enabled": False})
    assert saved.json() == {"enabled": False, "confirm_new_home": True, "confirm_delete_automation": True}
    refused = api.post("/api/bots", json={"name": "Bia"})
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "bots_disabled"
    assert api.post(f"/api/bots/{bot['id']}/pause").status_code == 409
    assert api.get("/api/bots").status_code == 200
    assert api.put("/api/bots/settings", json={"enabled": "sim"}).status_code == 400
    assert api.put("/api/bots/settings", json={"ligado": True}).status_code == 400
    assert api.put("/api/bots/settings", json=[1]).status_code == 400
    assert api.put("/api/bots/settings", json={"enabled": True}).json()["enabled"] is True
    off = api.put("/api/bots/settings", json={"confirm_delete_automation": False})
    assert off.status_code == 200 and off.json()["confirm_delete_automation"] is False
    assert api.get("/api/bots/settings").json()["confirm_delete_automation"] is False


def test_sessions_of_a_bot_carry_it_in_the_listing(api):
    bot = create(api, name="Ana", mascot="B1")
    listed = api.get(f"/api/projects/{bot['project_id']}/sessions").json()
    assert listed[0]["bot"] == {
        "id": bot["id"], "name": "Ana", "mascot": "B1", "color": bot["color"], "home": True,
        "closed": False, "first_run": True, "paused": False, "notifications": store.DEFAULT_NOTIFICATIONS,
    }


def test_a_fresh_home_chat_is_titled_home_chat_in_every_listing(api):
    bot = create(api, name="Ana")
    home = bot["chat_session_id"]
    # The conversation of the bot stores the kickoff as its title; no listing says so.
    with closing(db.connect(api.app_state.state.settings.db_path)) as conn, conn:
        conn.execute("UPDATE sessions SET title = ? WHERE session_id = ?", (texts.KICKOFF, home))
    api.app_state.state.sessions.get(home).record.title = texts.KICKOFF
    everything = {row["session_id"]: row for row in api.get("/api/sessions").json()}
    assert everything[home]["title"] == "Home Chat"
    listed = api.get(f"/api/projects/{bot['project_id']}/sessions").json()
    assert [row["title"] for row in listed if row["session_id"] == home] == ["Home Chat"]
    assert api.get("/api/bots/overview").status_code == 200


def test_requests_without_the_maestro_header_are_refused(api):
    bare = TestClient(api.app_state, base_url=BACKEND_URL, headers={"origin": APP_ORIGIN})
    assert bare.get("/api/bots").status_code == 403
    assert bare.post("/api/bots", json={}).status_code == 403
    assert bare.get("/api/bots/settings").status_code == 403


# --- Chats -----------------------------------------------------------------------------------------


def test_chats_list_the_home_chat_first(api):
    bot = create(api, name="Ana")
    listed = api.get(f"/api/bots/{bot['id']}/chats")
    assert listed.status_code == 200
    rows_ = listed.json()
    assert [(r["id"], r["home"], r["title"], r["closed"]) for r in rows_] == [
        (f"chat:{bot['chat_session_id']}", True, "Home Chat", False)
    ]
    missing = api.get("/api/bots/bot_nope/chats")
    assert missing.status_code == 404 and missing.json()["detail"]["code"] == "bot_not_found"


def test_start_a_side_chat_and_list_it(api):
    bot = create(api, name="Ana")
    response = api.post(
        f"/api/bots/{bot['id']}/chats", json={"title": "Revisar", "first_message": "oi"}
    )
    assert response.status_code == 201
    chat = response.json()["session_id"]
    assert response.json()["id"] == f"chat:{chat}" and chat != bot["chat_session_id"]
    wait_for(lambda: any(
        botnotes.split(m)[0] == "oi"
        for c in api.factory.clients if c.options.session_id == chat for m in c.sent
    ))
    titles = {r["id"]: r["title"] for r in api.get(f"/api/bots/{bot['id']}/chats").json()}
    assert titles[f"chat:{chat}"] == "Revisar"
    # With no body at all: an empty chat.
    assert api.post(f"/api/bots/{bot['id']}/chats").status_code == 201


def test_a_chat_a_run_opened_carries_its_run_and_the_others_carry_none(api):
    bot = create(api, name="Ana")
    chat = api.post(f"/api/bots/{bot['id']}/chats", json={"title": "Resumo"}).json()["session_id"]
    now = int(time.time() * 1000)
    with closing(db.connect(api.app_state.state.settings.db_path)) as conn, db.transaction(conn):
        row = {
            "id": "auto-1", "name": "Revisão diária", "prompt": "p", "timezone": "UTC", "rrule": "* * * * *",
            "dtstart": now, "created_at": now, "next_run_at": now + 60_000, "bot_id": bot["id"],
        }
        automation = automations.insert_automation(conn, row, now=now)
        run, _ = automations.create_run(conn, automation, trigger="manual", scheduled_for=now, now=now)
        conn.execute("UPDATE sessions SET automation_run_id = ? WHERE session_id = ?", (run["id"], chat))
    # A loaded conversation is described from memory, where the run was put when the conversation was made.
    api.app_state.state.sessions.get(chat).record.automation_run = {
        "automation_id": "auto-1", "run_id": run["id"], "run_number": run["run_number"],
    }
    listed = {r["id"]: r for r in api.get(f"/api/bots/{bot['id']}/chats").json()}
    assert listed[f"chat:{chat}"]["automation_run"] == {
        "automation_id": "auto-1", "run_id": run["id"], "run_number": run["run_number"],
    }
    assert listed[f"chat:{bot['chat_session_id']}"]["automation_run"] is None
    # The closed chats read through the same rows.
    everything = {r["id"]: r for r in api.get(f"/api/bots/{bot['id']}/chats?include_closed=true").json()}
    assert everything[f"chat:{chat}"]["automation_run"]["run_id"] == run["id"]


def test_start_a_side_chat_refusals(api):
    bot = create(api, name="Ana")
    url = f"/api/bots/{bot['id']}/chats"
    assert api.post(url, json={"titulo": "x"}).status_code == 400
    assert api.post(url, json={"title": 3}).status_code == 400
    assert api.post(url, json=[1]).status_code == 400
    assert api.post("/api/bots/bot_nope/chats", json={}).status_code == 404
    api.post(f"/api/bots/{bot['id']}/pause")
    paused = api.post(url, json={})
    assert paused.status_code == 409 and paused.json()["detail"]["code"] == "bot_paused"


def test_new_home_chat_closes_the_old_one(api):
    bot = create(api, name="Ana")
    old = bot["chat_session_id"]
    response = api.post(f"/api/bots/{bot['id']}/home-chat")
    assert response.status_code == 201
    new = response.json()["session_id"]
    assert new != old and api.get(f"/api/bots/{bot['id']}").json()["chat_session_id"] == new
    assert [r["id"] for r in api.get(f"/api/bots/{bot['id']}/chats").json()] == [f"chat:{new}"]
    everything = {
        r["id"]: r for r in api.get(f"/api/bots/{bot['id']}/chats?include_closed=true").json()
    }
    assert everything[f"chat:{old}"]["closed"] is True and everything[f"chat:{old}"]["home"] is False
    assert api.post("/api/bots/bot_nope/home-chat").status_code == 404
    api.put("/api/bots/settings", json={"enabled": False})
    assert api.post(f"/api/bots/{bot['id']}/home-chat").status_code == 409


def test_chats_include_closed_must_be_a_boolean(api):
    bot = create(api, name="Ana")
    url = f"/api/bots/{bot['id']}/chats"
    for value in ("true", "1", "false", "0"):
        assert api.get(url, params={"include_closed": value}).status_code == 200
    bad = api.get(url, params={"include_closed": "talvez"})
    assert bad.status_code == 400
    assert bad.json()["detail"]["code"] == "invalid_argument" and bad.json()["detail"]["message"]


def test_a_failed_first_message_is_a_400_that_names_the_chat(api, monkeypatch):
    bot = create(api, name="Ana")

    async def broken(session_id, text, *args, **kwargs):
        raise RuntimeError("falhou")

    monkeypatch.setattr(api.app_state.state.sessions, "send", broken)
    response = api.post(f"/api/bots/{bot['id']}/chats", json={"first_message": "oi"})
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "bot_chat_first_message_failed"


# --- What the rounds ask permission for ------------------------------------------------------------


def start_round(api: TestClient, bot: dict) -> str:
    """A chat of the bot marked as the one a run of an automation opened."""
    wait_state(api, bot["chat_session_id"], "idle")
    session_id = api.post(f"/api/bots/{bot['id']}/chats", json={"title": "Ronda"}).json()["session_id"]
    with closing(db.connect(api.app_state.state.settings.db_path)) as conn, conn:
        conn.execute(
            "UPDATE sessions SET automation_run_id = 'run-1' WHERE session_id = ?", (session_id,)
        )
    return session_id


def ask_for_ls(api: TestClient, session_id: str) -> None:
    """The conversation asks to run `ls` when it is told "liste" (and only then)."""
    api.factory.script = lambda content: (
        tool_turn(session_id, tool_name="Bash", tool_input={"command": "ls"}, ask_permission=True)
        if "liste" in str(content) else text_turn("s", "ok")
    )
    assert api.post(f"/api/sessions/{session_id}/messages", json={"text": "liste"}).status_code < 300
    wait_state(api, session_id, "awaiting_decision")


def test_round_prompts_of_a_bot(api):
    bot = create(api, name="Ana")
    url = f"/api/bots/{bot['id']}/round-prompts"
    round_ = start_round(api, bot)
    empty = api.get(url)
    assert empty.status_code == 200 and empty.json() == []

    ask_for_ls(api, round_)

    [entry] = api.get(url).json()
    assert (entry["sessionId"], entry["title"]) == (round_, "Ronda")
    [asked] = entry["prompts"]
    assert (asked["kind"], asked["tool_name"], asked["input"]) == ("tool", "Bash", {"command": "ls"})

    answered = api.post(
        f"/api/sessions/{round_}/prompts/{asked['prompt_id']}", json={"decision": "allow_once"}
    )
    assert answered.status_code < 300, answered.text
    assert api.get(url).json() == []


def test_round_prompts_refusals(api):
    bot = create(api, name="Ana")
    missing = api.get("/api/bots/bot_nope/round-prompts")
    assert missing.status_code == 404 and missing.json()["detail"]["code"] == "bot_not_found"
    bare = TestClient(api.app_state, base_url=BACKEND_URL, headers={"origin": APP_ORIGIN})
    assert bare.get(f"/api/bots/{bot['id']}/round-prompts").status_code == 403


def test_answering_the_helper_of_a_round_takes_the_request_off_both_docks(api, home: Path):
    bot = create(api, name="Ana")
    round_ = start_round(api, bot)
    project = make_project(api, home)
    helper = api.post(f"/api/projects/{project['id']}/sessions").json()["session_id"]
    with closing(db.connect(api.app_state.state.settings.db_path)) as conn, db.transaction(conn):
        insert_run(conn, "run_a", coordinator_session_id=round_)
        insert_task(conn, "task_a", "run_a", "dispatched", task_title="Listar")
        insert_dispatch(conn, "ctx_a", "run_a", "task_a", "dispatched", assignee_session_id=helper)
        insert_worker(conn, "ctx_a", "ready")
    ask_for_ls(api, helper)

    def approvals(session_id: str) -> list[dict]:
        return api.get(f"/api/orchestration/sessions/{session_id}/coordinator").json()["approvals"]

    wait_for(lambda: approvals(bot["chat_session_id"]))
    [approval] = approvals(bot["chat_session_id"])
    assert approval["workerSessionId"] == helper and approvals(round_) == [approval]

    answered = api.post(
        f"/api/orchestration/approvals/{approval['approvalId']}", json={"decision": "allow"}
    )

    assert answered.status_code == 200, answered.text
    assert approvals(bot["chat_session_id"]) == [] and approvals(round_) == []
    wait_state(api, helper, "idle")
