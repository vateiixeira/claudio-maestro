"""The routes of the person for the Suggestions of a Look around: Up next of a bot, Start (the draft of the
message, nothing is sent), Dismiss, "seen", the unseen counts of every bot, and the header of the app they all
need. A real app on a fake agent; the runs and the suggestions are written through the module that owns them."""

import time
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from claudio_maestro import db
from claudio_maestro.agent.fake import FakeAgentFactory, text_turn
from claudio_maestro.app import create_app
from claudio_maestro.bots import look_texts, store, suggestions
from claudio_maestro.bots import routines_store as routines
from claudio_maestro.config import Settings

BACKEND_URL = "http://127.0.0.1:6660"
APP_ORIGIN = "http://localhost:6600"
HEADERS = {"origin": APP_ORIGIN, "x-maestro": "1"}
DAY = 24 * 60 * 60 * 1000


@pytest.fixture
def api(home: Path, data_dir: Path) -> Iterator[TestClient]:
    app = create_app(
        settings=Settings(home_dir=home, data_dir=data_dir, automations=False),
        agent_factory=FakeAgentFactory(script=lambda content: text_turn("s", "ok")),
    )
    with TestClient(app, base_url=BACKEND_URL, headers=HEADERS) as client:
        client.app_state = app
        client.changes = []
        original = app.state.hub.publish

        def record(event):
            client.changes.append(event)
            return original(event)

        app.state.hub.publish = record
        yield client


def conn_of(api: TestClient):
    return closing(db.connect(api.app_state.state.settings.db_path))


def make_bot(api: TestClient, name: str = "Ana") -> str:
    response = api.post("/api/bots", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def now_ms() -> int:
    return int(time.time() * 1000)


def suggest(api: TestClient, bot_id: str, title: str = "Revisar o PR 12", session: str = "r1", **fields) -> str:
    """A suggestion of a look that is going, made now."""
    with conn_of(api) as conn, db.transaction(conn):
        if not conn.execute("SELECT 1 FROM bot_background_runs WHERE session_id = ?", (session,)).fetchone():
            routines.begin_background_run(conn, bot_id, "look", session, scheduled=True, now=now_ms())
        done = suggestions.suggest(
            conn, session, title, fields.get("why", "Está esperando"), fields.get("ask", "Revise o PR 12"),
            fields.get("link"), now_ms(),
        )
    return done["suggestion"]["id"]


def rows(api: TestClient, bot_id: str) -> list[dict]:
    with conn_of(api) as conn:
        return routines.suggestions(conn, bot_id)


# --- Up next of a bot ----------------------------------------------------------------------------------------


def test_up_next_of_a_bot(api):
    bot_id = make_bot(api)
    sid = suggest(api, bot_id, link="https://github.com/acme/repo/pull/12")
    answer = api.get(f"/api/bots/{bot_id}/up-next")
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["state"]["running"] is True and body["state"]["runSessionId"] == "r1"
    assert body["state"]["seenAt"] == 0 and body["state"]["dueNow"] is False
    [item] = body["items"]
    assert (item["id"], item["title"], item["ask"], item["source"]) == (sid, "Revisar o PR 12", "Revise o PR 12", "github")
    assert set(item) == {"id", "title", "why", "ask", "link", "source", "createdAt"}


def test_up_next_is_null_while_the_look_is_off(api):
    bot_id = make_bot(api)
    assert api.patch(f"/api/bots/{bot_id}", json={"look_around": {"on": False}}).status_code == 200
    answer = api.get(f"/api/bots/{bot_id}/up-next")
    assert (answer.status_code, answer.json()) == (200, None)


def test_up_next_of_a_bot_that_does_not_exist(api):
    answer = api.get("/api/bots/bot_nao_existe/up-next")
    assert answer.status_code == 404
    assert answer.json()["detail"]["code"] == "bot_not_found"


# --- Start and Dismiss ---------------------------------------------------------------------------------------


def test_start_gives_the_ask_and_sends_nothing(api):
    bot_id = make_bot(api)
    sid = suggest(api, bot_id, ask="Revise o PR 12 agora")
    answer = api.post(f"/api/bots/{bot_id}/suggestions/{sid}/start")
    assert (answer.status_code, answer.json()) == (200, {"ask": "Revise o PR 12 agora"})
    [row] = rows(api, bot_id)
    assert row["status"] == "started" and row["resolved_at"] is not None
    # The Home Chat is the screen's to fill in: nothing is sent from here.
    again = api.post(f"/api/bots/{bot_id}/suggestions/{sid}/start")
    assert again.status_code == 400
    assert again.json()["detail"] == {
        "code": "already_started", "message": look_texts.SUGGESTION_REFUSALS["already_started"]}


def test_dismiss(api):
    bot_id = make_bot(api)
    sid = suggest(api, bot_id)
    answer = api.post(f"/api/bots/{bot_id}/suggestions/{sid}/dismiss")
    assert (answer.status_code, answer.json()) == (200, {"dismissed": True})
    [row] = rows(api, bot_id)
    assert row["status"] == "dismissed"
    with conn_of(api) as conn:
        assert [d["title"] for d in routines.dismissals(conn, bot_id)] == ["Revisar o PR 12"]
    assert api.get(f"/api/bots/{bot_id}/up-next").json()["items"] == []
    again = api.post(f"/api/bots/{bot_id}/suggestions/{sid}/dismiss")
    assert (again.status_code, again.json()["detail"]["code"]) == (400, "already_dismissed")


def test_refusals_of_start_and_dismiss(api):
    bot_id = make_bot(api)
    other = make_bot(api, "Bea")
    sid = suggest(api, bot_id)
    for verb in ("start", "dismiss"):
        missing = api.post(f"/api/bots/{bot_id}/suggestions/nao-existe/{verb}")
        assert missing.status_code == 404
        assert missing.json()["detail"] == {
            "code": "not_found", "message": look_texts.SUGGESTION_REFUSALS["not_found"]}
        # Another bot's suggestion is not found through this bot.
        assert api.post(f"/api/bots/{other}/suggestions/{sid}/{verb}").status_code == 404
        gone = api.post(f"/api/bots/bot_nao_existe/suggestions/{sid}/{verb}")
        assert (gone.status_code, gone.json()["detail"]["code"]) == (404, "bot_not_found")
    assert [r["status"] for r in rows(api, bot_id)] == ["open"]
    # Replaced by a later look: no longer listed.
    with conn_of(api) as conn, db.transaction(conn):
        routines.begin_background_run(conn, bot_id, "look", "r2", scheduled=True, now=now_ms())
        suggestions.end_look(conn, bot_id, "r2", ok=True, now=now_ms())
    listed = api.post(f"/api/bots/{bot_id}/suggestions/{sid}/start")
    assert (listed.status_code, listed.json()["detail"]["code"]) == (400, "no_longer_listed")


# --- Seen and unseen -----------------------------------------------------------------------------------------


def test_unseen_counts_and_seen_clears_them(api):
    ana = make_bot(api, "Ana")
    bea = make_bot(api, "Bea")
    make_bot(api, "Cris")
    suggest(api, ana, "Um")
    suggest(api, ana, "Dois")
    suggest(api, bea, "Três", session="r9")
    answer = api.get("/api/bots/up-next/unseen")
    assert (answer.status_code, answer.json()) == (200, {"unseen": {ana: 2, bea: 1}})

    seen = api.post(f"/api/bots/{ana}/up-next/seen")
    assert (seen.status_code, seen.json()) == (200, {"seen": True})
    assert api.get("/api/bots/up-next/unseen").json() == {"unseen": {bea: 1}}
    with conn_of(api) as conn:
        assert store.get_bot(conn, ana).look_seen_at is not None
    assert api.get(f"/api/bots/{ana}/up-next").json()["state"]["seenAt"] > 0

    # Nothing new: the cursor stays where it was.
    with conn_of(api) as conn:
        before = store.get_bot(conn, ana).look_seen_at
    time.sleep(0.01)
    assert api.post(f"/api/bots/{ana}/up-next/seen").json() == {"seen": True}
    with conn_of(api) as conn:
        assert store.get_bot(conn, ana).look_seen_at == before


def test_unseen_leaves_out_a_bot_whose_look_is_off(api):
    ana = make_bot(api)
    suggest(api, ana)
    assert api.patch(f"/api/bots/{ana}", json={"look_around": {"on": False}}).status_code == 200
    assert api.get("/api/bots/up-next/unseen").json() == {"unseen": {}}


def test_seen_of_a_bot_that_does_not_exist(api):
    answer = api.post("/api/bots/bot_nao_existe/up-next/seen")
    assert (answer.status_code, answer.json()["detail"]["code"]) == (404, "bot_not_found")


# --- The screens are told ------------------------------------------------------------------------------------


def test_the_screens_are_told_when_the_list_changes(api):
    bot_id = make_bot(api)
    sid = suggest(api, bot_id)
    calls: list[int] = []
    service = api.app_state.state.bots
    service.on_changed = lambda: calls.append(1)
    api.post(f"/api/bots/{bot_id}/suggestions/{sid}/dismiss")
    assert len(calls) == 1
    suggest(api, bot_id, "Outra")
    api.post(f"/api/bots/{bot_id}/up-next/seen")
    assert len(calls) == 2
    api.get(f"/api/bots/{bot_id}/up-next")
    assert len(calls) == 2


# --- The header ------------------------------------------------------------------------------------------------


def test_requires_header(api):
    bot_id = make_bot(api)
    sid = suggest(api, bot_id)
    bare = {"origin": APP_ORIGIN}
    for verb, path in (
        ("GET", f"/api/bots/{bot_id}/up-next"),
        ("GET", "/api/bots/up-next/unseen"),
        ("POST", f"/api/bots/{bot_id}/suggestions/{sid}/start"),
        ("POST", f"/api/bots/{bot_id}/suggestions/{sid}/dismiss"),
        ("POST", f"/api/bots/{bot_id}/up-next/seen"),
    ):
        answer = api.request(verb, path, headers={"x-maestro": "0"} | bare)
        assert answer.status_code == 403, (verb, path)
    assert [r["status"] for r in rows(api, bot_id)] == ["open"]
