"""The routes of the person for the bots' items: the views, the comments and answers, the status moves,
the stale cancel, the snooze and the seen cursor."""

import base64
import json
import os
import stat
import time
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from claudio_maestro import db
from claudio_maestro.agent.fake import FakeAgentFactory, text_turn
from claudio_maestro.api.bot_items import AFTER_INVALID, SEEN_EVENT_INVALID
from claudio_maestro.app import create_app
from claudio_maestro.bots import items_store as store
from claudio_maestro.bots import items_texts as T
from claudio_maestro.config import Settings

APP_ORIGIN = "http://localhost:6600"
BACKEND_URL = "http://127.0.0.1:6660"
DAY = 86_400_000
SOURCE = {"kind": "home", "title": None}
# A 1x1 PNG.
PNG = base64.b64encode(
    bytes.fromhex(
        "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
        "0000000d4944415478da63fcffff3f0005fe02fea7d6a5640000000049454e44ae426082"
    )
).decode()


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
        client.published = []
        original = app.state.hub.publish

        def record(event):
            client.published.append(event)
            return original(event)

        app.state.hub.publish = record
        yield client


def wait_for(predicate, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "tempo esgotado"
        time.sleep(0.02)


def conn_of(api: TestClient):
    return closing(db.connect(api.app_state.state.settings.db_path))


def make_bot(api: TestClient, name: str = "Ana") -> dict:
    response = api.post("/api/bots", json={"name": name})
    assert response.status_code == 201, response.text
    bot = response.json()
    chat = bot["chat_session_id"]
    wait_for(lambda: any(c.sent for c in api.factory.clients if c.options.session_id == chat))
    return bot


def actor(bot: dict) -> dict:
    return {"kind": "bot", "botId": bot["id"], "chatId": bot["chat_session_id"]}


def make_item(api, bot, title="Item", status="planned", now=None, move=None):
    """An item of the bot, made by the bot in its home chat; `move` (a status) moves it right after."""
    now = int(time.time() * 1000) if now is None else now
    with conn_of(api) as conn:
        with db.transaction(conn):
            item, _ = store.new_item(
                conn, owner_bot_id=bot["id"], chat_id=bot["chat_session_id"], source=SOURCE,
                title=title, status="planned", actor=actor(bot), now=now,
            )
        if status != "planned" or move:
            with db.transaction(conn):
                store.write_status(
                    conn, item, move or status, actor=actor(bot), note="espera" if (move or status) == "waiting" else None,
                    action=None, mail=False, now=now + 1,
                )
        return store.get_item(conn, item["uid"])


def ask(api, bot, item, prompt="Qual?", options=("Sim", "Não"), now=None):
    """The bot asks the person: the question event and the move to Needs you."""
    now = int(time.time() * 1000) if now is None else now
    parsed = store.parse_ask({"questions": [{"prompt": prompt, "options": [{"label": o} for o in options]}]})
    with conn_of(api) as conn:
        item = store.get_item(conn, item["uid"])
        with db.transaction(conn):
            event = store.append_event(
                conn, item, "commented", actor(bot), {"text": store.ask_text(parsed), "ask": parsed},
                action=None, mail=False, now=now,
            )
            store.write_status(
                conn, item, "needs_you", actor=actor(bot), note=None, action=event["id"], mail=False,
                now=now, question_event=event["id"],
            )
    return event


def item_row(api, number):
    with conn_of(api) as conn:
        return store.by_number(conn, number)


def detail_of(response) -> dict:
    return response.json()["detail"]


# --- Reads ------------------------------------------------------------------------------------------


def test_groups_route(api):
    bot = make_bot(api)
    item = make_item(api, bot, "Pagar", move="working")
    ask(api, bot, make_item(api, bot, "Decidir"))
    body = api.get(f"/api/bots/{bot['id']}/items").json()
    assert list(body) == ["needs_you", "working", "waiting", "planned", "snoozed", "stale", "closed"]
    assert [i["number"] for i in body["working"]["items"]] == [item["number"]]
    assert body["needs_you"]["count"] == 1 and body["closed"]["count"] == 0
    missing = api.get("/api/bots/bot_nope/items")
    assert missing.status_code == 404 and detail_of(missing)["code"] == "bot_not_found"


def test_list_route_filters_and_pages(api):
    bot = make_bot(api)
    first = make_item(api, bot, "A", now=10_000)
    second = make_item(api, bot, "B", now=20_000, move="done")
    third = make_item(api, bot, "C", now=30_000)
    base = f"/api/bots/{bot['id']}/items/list"
    open_items = api.get(base).json()
    assert [i["number"] for i in open_items["items"]] == [third["number"], first["number"]]
    assert open_items["next_cursor"] is None
    everything = api.get(base, params={"all": "true"}).json()
    assert [i["number"] for i in everything["items"]] == [third["number"], second["number"], first["number"]]
    done = api.get(base, params={"status": "done"}).json()
    assert [i["number"] for i in done["items"]] == [second["number"]]
    paged = api.get(base, params={"all": "1", "limit": "2"}).json()
    assert len(paged["items"]) == 2 and paged["next_cursor"]
    rest = api.get(base, params={"all": "1", "limit": "2", "cursor": paged["next_cursor"]}).json()
    assert [i["number"] for i in rest["items"]] == [first["number"]]
    chat = bot["chat_session_id"]
    assert len(api.get(base, params={"chat": f"chat:{chat}"}).json()["items"]) == 2
    assert api.get(base, params={"chat": "outro"}).json()["items"] == []


def test_list_route_refusals(api):
    bot = make_bot(api)
    base = f"/api/bots/{bot['id']}/items/list"
    wrong = api.get(base, params={"status": "feito"})
    assert wrong.status_code == 400 and detail_of(wrong) == {"code": "invalid_argument", "message": T.STATUS_FLAG}
    for params in ({"limit": "muitos"}, {"all": "talvez"}, {"cursor": "xx"}):
        response = api.get(base, params=params)
        assert response.status_code == 400 and detail_of(response)["code"] == "invalid_argument"
    assert api.get("/api/bots/bot_nope/items/list").status_code == 404


def test_needs_you_inbox_route(api):
    bot = make_bot(api)
    asking = make_item(api, bot, "Decidir")
    ask(api, bot, asking)
    make_item(api, bot, "Outro", move="working")
    inbox = api.get("/api/bot-items/needs-you").json()
    assert [i["number"] for i in inbox] == [asking["number"]]
    assert inbox[0]["question"]["text"]


def test_show_route(api):
    bot = make_bot(api)
    item = make_item(api, bot, "Pagar", move="working")
    body = api.get(f"/api/bot-items/{item['number']}").json()
    assert body["item"]["number"] == item["number"] and body["item"]["status"] == "in_progress"
    assert [e["kind"] for e in body["events"]] == ["made", "status"]
    first = body["events"][0]["id"]
    after = api.get(f"/api/bot-items/{item['number']}", params={"after": first}).json()
    assert [e["kind"] for e in after["events"]] == ["status"]
    missing = api.get("/api/bot-items/999")
    assert missing.status_code == 404
    assert detail_of(missing) == {"code": "not_found", "message": T.ITEM_NOT_FOUND.format(n=999)}
    assert api.get(f"/api/bot-items/{item['number']}", params={"after": "x"}).status_code == 400


# --- Comments and answers ----------------------------------------------------------------------------


def test_comment_route(api):
    bot = make_bot(api)
    item = make_item(api, bot, "Pagar", move="working")
    response = api.post(f"/api/bot-items/{item['number']}/comments", json={"text": "Use o cartão", "request_id": "r1"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["item"]["number"] == item["number"] and body["unchanged"] is False
    assert [e["kind"] for e in body["events"]] == ["commented"]
    assert body["events"][0]["data"]["text"] == "Use o cartão"
    again = api.post(f"/api/bot-items/{item['number']}/comments", json={"text": "outro", "request_id": "r1"}).json()
    assert again["unchanged"] is True and again["events"][0]["id"] == body["events"][0]["id"]
    with conn_of(api) as conn:
        assert [e["kind"] for e in store.get_events(conn, item["uid"])].count("commented") == 1


def test_comment_route_refusals(api):
    bot = make_bot(api)
    item = make_item(api, bot, "Pagar", move="working")
    url = f"/api/bot-items/{item['number']}/comments"
    empty = api.post(url, json={"text": "  "})
    assert empty.status_code == 400 and detail_of(empty) == {"code": "invalid_argument", "message": T.OWNER_COMMENT_EMPTY}
    long = api.post(url, json={"text": "x" * 8_001})
    assert long.status_code == 400
    assert detail_of(long)["message"] == T.FIELD_TOO_LONG.format(field="text", n=8_001, limit=8_000)
    assert api.post("/api/bot-items/999/comments", json={"text": "oi"}).status_code == 404
    for body in ({"text": 3}, {"text": "oi", "plain": "sim"}, {"text": "oi", "skipped": "x"},
                 {"text": "oi", "images": "x"}, {"text": "oi", "request_id": 4}, {"text": "oi", "answers": 4},
                 {"text": "oi", "answers": ["e1"]}, {"text": "oi", "answers": {"id": 1}},
                 {"text": "oi", "inventado": 1}):
        response = api.post(url, json=body)
        assert response.status_code == 400 and detail_of(response)["code"] == "invalid_argument", body
    assert api.post(url, content=b"[1]", headers={"content-type": "application/json"}).status_code == 400
    closed = make_item(api, bot, "Velho", move="done")
    ok = api.post(f"/api/bot-items/{closed['number']}/comments", json={"text": "ainda"})
    assert ok.status_code == 200  # a comment on a closed item is fine
    stale_answer = api.post(url, json={"text": "oi", "answers": "e9999"})
    assert stale_answer.status_code == 409 and detail_of(stale_answer)["code"] == "item_changed"


def test_comment_images_are_stored_by_the_backend(api, data_dir):
    bot = make_bot(api)
    item = make_item(api, bot, "Pagar", move="working")
    response = api.post(
        f"/api/bot-items/{item['number']}/comments",
        json={"text": "", "images": [{"media_type": "image/png", "data": PNG, "name": "../../etc/x"}]},
    )
    assert response.status_code == 200, response.text
    stored = response.json()["events"][0]["data"]["images"]
    assert len(stored) == 1
    path = Path(stored[0]["path"])
    folder = data_dir / "bot-items" / "files" / item["uid"]
    assert path.parent == folder and path.is_file() and path.suffix == ".png"
    assert stored[0]["name"] == path.name and stored[0]["bytes"] == len(base64.b64decode(PNG))
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    for directory in (folder, folder.parent, folder.parent.parent):
        assert stat.S_IMODE(os.stat(directory).st_mode) == 0o700


def test_comment_with_a_bad_image_writes_nothing(api, data_dir):
    bot = make_bot(api)
    item = make_item(api, bot, "Pagar", move="working")
    url = f"/api/bot-items/{item['number']}/comments"
    bad = api.post(url, json={"text": "oi", "images": [{"media_type": "image/bmp", "data": PNG}]})
    assert bad.status_code == 400 and detail_of(bad)["code"] == "invalid_argument"
    garbage = api.post(url, json={"text": "oi", "images": [{"media_type": "image/png", "data": "@@@"}]})
    assert garbage.status_code == 400
    assert api.post(url, json={"text": "oi", "images": [{"media_type": "image/png"}]}).status_code == 400
    assert api.post(url, json={"text": "oi", "images": ["x"]}).status_code == 400
    with conn_of(api) as conn:
        assert [e["kind"] for e in store.get_events(conn, item["uid"])] == ["made", "status"]
    assert not (data_dir / "bot-items" / "files" / item["uid"]).exists() or not list(
        (data_dir / "bot-items" / "files" / item["uid"]).iterdir()
    )


def _big_image(megabytes: int) -> dict:
    """An image of that many MB once decoded (the check looks at the format and the size only)."""
    return {"media_type": "image/png", "data": base64.b64encode(bytes(megabytes * 1024 * 1024)).decode()}


def test_a_comment_takes_up_to_twenty_images_of_fifty_mb(api, data_dir):
    """RB C.1.5: the person's comment has a larger limit than a message (10 images, 5 MB each)."""
    bot = make_bot(api)
    item = make_item(api, bot, "Pagar", move="working")
    url = f"/api/bot-items/{item['number']}/comments"
    twenty = api.post(url, json={"text": "", "images": [{"media_type": "image/png", "data": PNG}] * 20})
    assert twenty.status_code == 200, twenty.text
    assert len(twenty.json()["events"][0]["data"]["images"]) == 20
    too_many = api.post(url, json={"text": "oi", "images": [{"media_type": "image/png", "data": PNG}] * 21})
    assert too_many.status_code == 400 and detail_of(too_many)["code"] == "invalid_argument"
    assert "20" in detail_of(too_many)["message"]
    # Past the 5 MB of a message, up to the 50 MB of the comment (the body past the 60 MB of the others).
    large = api.post(url, json={"text": "grande", "images": [_big_image(46)]})
    assert large.status_code == 200, large.text
    assert large.json()["events"][0]["data"]["images"][0]["bytes"] == 46 * 1024 * 1024
    too_large = api.post(url, json={"text": "maior", "images": [_big_image(51)]})
    assert too_large.status_code == 400 and "50 MB" in detail_of(too_large)["message"]
    # Whatever the images add up to is bounded too.
    heavy = api.post(url, json={"text": "soma", "images": [_big_image(33), _big_image(32)]})
    assert heavy.status_code == 400 and "64 MB" in detail_of(heavy)["message"]


def test_the_body_of_a_comment_has_its_own_limit(api):
    bot = make_bot(api)
    item = make_item(api, bot, "Pagar", move="working")
    body = b'{"text": "' + b"a" * (91 * 1024 * 1024) + b'"}'
    response = api.post(
        f"/api/bot-items/{item['number']}/comments", content=body,
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 413
    # The other routes keep the 60 MB limit.
    other = api.post(
        f"/api/bot-items/{item['number']}/snooze", content=b'{"until": "' + b"a" * (61 * 1024 * 1024) + b'"}',
        headers={"content-type": "application/json"},
    )
    assert other.status_code == 413


def test_a_refused_comment_leaves_no_file(api, data_dir):
    bot = make_bot(api)
    item = make_item(api, bot, "Pagar", move="working")
    url = f"/api/bot-items/{item['number']}/comments"
    refused = api.post(url, json={"text": "oi", "answers": "e9999", "images": [{"media_type": "image/png", "data": PNG}]})
    assert refused.status_code == 409
    again = api.post(url, json={"text": "a", "request_id": "r", "images": [{"media_type": "image/png", "data": PNG}]})
    replay = api.post(url, json={"text": "a", "request_id": "r", "images": [{"media_type": "image/png", "data": PNG}]})
    assert again.status_code == 200 and replay.json()["unchanged"] is True
    folder = data_dir / "bot-items" / "files" / item["uid"]
    assert len(list(folder.iterdir())) == 1  # only the first comment's image stays


def test_answer_flow_wakes_chat(api):
    bot = make_bot(api)
    chat = bot["chat_session_id"]
    item = make_item(api, bot, "Escolher cor", move="working")
    question = ask(api, bot, item, "Qual cor?", ("Azul", "Verde"))
    sent_before = len([m for c in api.factory.clients if c.options.session_id == chat for m in c.sent])
    response = api.post(
        f"/api/bot-items/{item['number']}/comments",
        json={"text": "Azul", "answers": f"e{question['id']}", "request_id": "r1"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["item"]["status"] == "in_progress"
    assert [e["kind"] for e in body["events"]] == ["commented", "status"]
    assert body["events"][0]["data"]["answers"] == f"e{question['id']}"
    assert item_row(api, item["number"])["status"] == "working"

    def cards():
        return [m for c in api.factory.clients if c.options.session_id == chat for m in c.sent][sent_before:]

    wait_for(lambda: any("Azul" in str(card) and "maestro:items" in str(card) for card in cards()))
    with conn_of(api) as conn:
        rows = conn.execute("SELECT * FROM orch_messages WHERE from_address = ?", (T.MAIL_SENDER,)).fetchall()
        assert len(rows) == 1
        mails = [e["mail"] for e in conn.execute("SELECT mail FROM bot_item_events WHERE item_uid = ?", (item["uid"],))]
        assert "owed" not in mails and "sent" in mails


# --- Status ----------------------------------------------------------------------------------------


def test_status_route(api):
    bot = make_bot(api)
    first, second = make_item(api, bot, "A"), make_item(api, bot, "B")
    response = api.post(
        "/api/bot-items/status", json={"numbers": [first["number"], second["number"]], "status": "in-progress"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert [r["item"]["number"] for r in body] == [first["number"], second["number"]]
    assert {r["item"]["status"] for r in body} == {"in_progress"}
    done = api.post(
        "/api/bot-items/status",
        json={"numbers": [first["number"]], "status": "done", "reason": "pronto", "comment": "Obrigado"},
    ).json()
    assert [e["kind"] for e in done[0]["events"]] == ["commented", "status"]
    waiting = api.post("/api/bot-items/status", json={"numbers": [second["number"]], "status": "waiting", "note": "o deploy"})
    assert waiting.json()[0]["item"]["wait"]["text"] == "o deploy"
    assert item_row(api, first["number"])["status"] == "done"
    same = api.post("/api/bot-items/status", json={"numbers": [first["number"]], "status": "done"}).json()
    assert same[0]["unchanged"] is True


def test_status_route_refusals(api):
    bot = make_bot(api)
    item = make_item(api, bot, "A")
    url = "/api/bot-items/status"
    for body, message in (
        ({"numbers": [], "status": "done"}, T.OWNER_STATUS_COUNT),
        ({"numbers": list(range(1, 202)), "status": "done"}, T.OWNER_STATUS_COUNT),
        ({"numbers": [item["number"]], "status": "feito"}, T.STATUS_FLAG),
        ({"numbers": [item["number"]], "status": "waiting"}, T.WAIT_NOTE_NEEDED),
    ):
        response = api.post(url, json=body)
        assert response.status_code == 400, body
        assert detail_of(response) == {"code": "invalid_argument", "message": message}
    missing = api.post(url, json={"numbers": [item["number"], 999], "status": "done"})
    assert missing.status_code == 404 and detail_of(missing)["message"] == T.ITEM_NOT_FOUND.format(n=999)
    assert item_row(api, item["number"])["status"] == "planned"  # all or nothing
    for body in ({"numbers": "1", "status": "done"}, {"numbers": ["1"], "status": "done"}, {"numbers": [True], "status": "done"},
                 {"numbers": [1]}, {"numbers": [1], "status": "done", "note": 3}, {"numbers": [1], "status": "done", "x": 1}):
        response = api.post(url, json=body)
        assert response.status_code == 400 and detail_of(response)["code"] == "invalid_argument", body


def test_stale_cancel_route(api):
    bot = make_bot(api)
    old = make_item(api, bot, "Velho", now=1_000, move="working")
    old_planned = make_item(api, bot, "Velho planejado", now=1_000)
    fresh = make_item(api, bot, "Novo", move="working")
    done = make_item(api, bot, "Feito", now=1_000, move="done")
    response = api.post("/api/bot-items/stale-cancel", json={"bot_id": bot["id"]})
    assert response.status_code == 200, response.text
    body = response.json()
    assert sorted(r["item"]["number"] for r in body) == sorted([old["number"], old_planned["number"]])
    assert item_row(api, old["number"])["status"] == "canceled"
    assert item_row(api, fresh["number"])["status"] == "working"
    assert item_row(api, done["number"])["status"] == "done"
    with conn_of(api) as conn:
        events = store.get_events(conn, old["uid"])
    assert events[-1]["kind"] == "status" and events[-1]["data"]["note"] == T.STALE_CANCEL_REASON.format(count=5)
    assert api.post("/api/bot-items/stale-cancel", json={"bot_id": bot["id"]}).json() == []
    assert api.post("/api/bot-items/stale-cancel", json={"bot_id": "bot_nope"}).status_code == 404
    assert api.post("/api/bot-items/stale-cancel", json={}).status_code == 400


# --- Snooze and opened ----------------------------------------------------------------------------


def test_snooze_route(api):
    bot = make_bot(api)
    item = make_item(api, bot, "A", move="working")
    url = f"/api/bot-items/{item['number']}/snooze"
    seen = item_row(api, item["number"])["last_event_id"]
    until = int(time.time() * 1000) + 2 * DAY
    response = api.post(url, json={"until": until, "seen_event": seen})
    assert response.status_code == 200, response.text
    assert response.json()["item"]["snoozedUntil"] == until and response.json()["item"]["snoozed"] is True
    back = api.post(url, json={"until": None, "seen_event": seen})
    assert back.status_code == 200 and back.json()["item"]["snoozedUntil"] is None
    assert api.post(url, json={"until": None}).json()["unchanged"] is True
    # the "e41" form of the event is accepted too
    assert api.post(url, json={"until": until, "seen_event": f"e{seen + 5}"}).status_code == 200


def test_snooze_route_refusals(api):
    bot = make_bot(api)
    item = make_item(api, bot, "A", move="working")
    url = f"/api/bot-items/{item['number']}/snooze"
    seen = item_row(api, item["number"])["last_event_id"]
    far = api.post(url, json={"until": int(time.time() * 1000) + 400 * DAY, "seen_event": seen})
    assert far.status_code == 400 and detail_of(far) == {"code": "invalid_argument", "message": T.OWNER_SNOOZE_RANGE}
    past = api.post(url, json={"until": 1, "seen_event": seen})
    assert past.status_code == 400
    ask(api, bot, item)  # the bot moved it to Needs you after the view the person saw
    changed = api.post(url, json={"until": int(time.time() * 1000) + DAY, "seen_event": seen})
    assert changed.status_code == 409
    assert detail_of(changed) == {"code": "item_changed", "message": T.OWNER_SNOOZE_CHANGED.format(n=item["number"])}
    closed = make_item(api, bot, "B", move="done")
    shut = api.post(f"/api/bot-items/{closed['number']}/snooze", json={"until": int(time.time() * 1000) + DAY, "seen_event": 1})
    assert shut.status_code == 409 and detail_of(shut)["code"] == "item_closed"
    assert api.post("/api/bot-items/999/snooze", json={"until": None}).status_code == 404
    for body in ({}, {"until": "amanhã"}, {"until": True}, {"until": int(time.time() * 1000) + DAY},
                 {"until": int(time.time() * 1000) + DAY, "seen_event": "x"}):
        response = api.post(url, json=body)
        assert response.status_code == 400 and detail_of(response)["code"] == "invalid_argument", body


def test_opened_route_uses_the_servers_cursor(api):
    bot = make_bot(api)
    other = make_bot(api, "Bia")
    first = make_item(api, bot, "A", move="working")
    make_item(api, other, "De outro bot", move="working")
    url = f"/api/bots/{bot['id']}/items/opened"
    def seen(bot_id):
        with conn_of(api) as conn:
            return conn.execute("SELECT items_seen FROM bots WHERE id = ?", (bot_id,)).fetchone()[0]

    expected = item_row(api, first["number"])["last_event_id"]
    # the client's cursor, far past the real one, is not taken
    response = api.post(url, json={"cursor": 10_000_000})
    assert response.status_code == 200 and response.json() == {"cursor": expected}
    assert seen(bot["id"]) == expected and seen(other["id"]) == 0
    # no body at all works, and the cursor only moves forward
    again = make_item(api, bot, "B", move="working")
    assert api.post(url).json() == {"cursor": item_row(api, again["number"])["last_event_id"]}
    assert seen(bot["id"]) == item_row(api, again["number"])["last_event_id"]
    assert api.post(url, json={"cursor": 1}).status_code == 200
    assert seen(bot["id"]) == item_row(api, again["number"])["last_event_id"]
    assert api.post("/api/bots/bot_nope/items/opened").status_code == 404


def test_opened_route_with_no_items(api):
    bot = make_bot(api)
    response = api.post(f"/api/bots/{bot['id']}/items/opened")
    assert response.status_code == 200 and response.json() == {"cursor": 0}


# --- Guards and events --------------------------------------------------------------------------------


def test_requires_maestro_header_and_origin(api, home, data_dir):
    bot = make_bot(api)
    item = make_item(api, bot, "A", move="working")
    app = api.app_state
    reads = [f"/api/bots/{bot['id']}/items", f"/api/bots/{bot['id']}/items/list", "/api/bot-items/needs-you",
             f"/api/bot-items/{item['number']}"]
    writes = [(f"/api/bot-items/{item['number']}/comments", {"text": "oi"}),
              ("/api/bot-items/status", {"numbers": [item["number"]], "status": "done"}),
              ("/api/bot-items/stale-cancel", {"bot_id": bot["id"]}),
              (f"/api/bot-items/{item['number']}/snooze", {"until": None}),
              (f"/api/bots/{bot['id']}/items/opened", {})]
    with TestClient(app, base_url=BACKEND_URL, headers={"origin": APP_ORIGIN}) as no_header:
        for url in reads:
            assert no_header.get(url).status_code == 403, url
        for url, body in writes:
            assert no_header.post(url, json=body).status_code == 403, url
    with TestClient(app, base_url=BACKEND_URL, headers={"x-maestro": "1"}) as no_origin:
        for url, body in writes:
            assert no_origin.post(url, json=body).status_code == 403, url
    with TestClient(app, base_url=BACKEND_URL, headers={"x-maestro": "1", "origin": "http://evil.example"}) as foreign:
        for url, body in writes:
            assert foreign.post(url, json=body).status_code == 403, url
    assert item_row(api, item["number"])["status"] == "working"
    with conn_of(api) as conn:
        assert [e["kind"] for e in store.get_events(conn, item["uid"])] == ["made", "status"]


def test_publishes_items_changed(api):
    bot = make_bot(api)
    other = make_bot(api, "Bia")
    mine = make_item(api, bot, "A", move="working")
    theirs = make_item(api, other, "B", move="working")

    def changed():
        return [e["data"] for e in api.published if e["type"] == "bots.items_changed"]

    assert changed() == []
    api.post(f"/api/bot-items/{mine['number']}/comments", json={"text": "oi"})
    assert changed() == [{"botId": bot["id"]}]
    event = [e for e in api.published if e["type"] == "bots.items_changed"][0]
    assert event["session_id"] is None and event["seq"] == 0
    api.post("/api/bot-items/status", json={"numbers": [mine["number"], theirs["number"]], "status": "done"})
    assert sorted(d["botId"] for d in changed()[1:]) == sorted([bot["id"], other["id"]])
    api.post(f"/api/bot-items/{mine['number']}/snooze", json={"until": None})
    # a refused write announces nothing
    before = len(changed())
    api.post("/api/bot-items/999/comments", json={"text": "oi"})
    api.post("/api/bot-items/status", json={"numbers": [], "status": "done"})
    assert len(changed()) == before


def test_a_body_too_large_is_a_refusal_with_code_and_message(api):
    big = b'{"numbers": [1], "status": "done", "note": "' + b"x" * (70 * 1024) + b'"}'
    response = api.post("/api/bot-items/status", content=big, headers={"content-type": "application/json"})
    assert response.status_code == 413
    detail = detail_of(response)
    assert detail["code"] == "body_too_large" and detail["message"]


def test_an_item_number_beyond_sqlite_integers_is_a_404(api):
    make_bot(api)
    huge = "99999999999999999999"
    for response in (
        api.get(f"/api/bot-items/{huge}"),
        api.post(f"/api/bot-items/{huge}/comments", json={"text": "oi"}),
        api.post(f"/api/bot-items/{huge}/snooze", json={"until": None}),
    ):
        assert response.status_code == 404 and detail_of(response)["code"] == "not_found"


def test_a_write_that_changed_nothing_announces_nothing(api):
    bot = make_bot(api)
    item = make_item(api, bot, "A", move="working")
    unsnooze = api.post(f"/api/bot-items/{item['number']}/snooze", json={"until": None})
    assert unsnooze.status_code == 200 and unsnooze.json()["unchanged"] is True
    same = api.post("/api/bot-items/status", json={"numbers": [item["number"]], "status": "in-progress"})
    assert same.json()[0]["unchanged"] is True
    replay_first = api.post(f"/api/bot-items/{item['number']}/comments", json={"text": "oi", "request_id": "r"})
    count = len([e for e in api.published if e["type"] == "bots.items_changed"])
    assert count == 1  # only the first comment
    replay = api.post(f"/api/bot-items/{item['number']}/comments", json={"text": "oi", "request_id": "r"})
    assert replay_first.status_code == 200 and replay.json()["unchanged"] is True
    assert len([e for e in api.published if e["type"] == "bots.items_changed"]) == 1
    # a bulk move where only one item changes announces only that item's bot
    other = make_bot(api, "Bia")
    stays = make_item(api, other, "B", move="working")
    moves = make_item(api, bot, "C")
    api.published.clear()
    api.post("/api/bot-items/status", json={"numbers": [stays["number"], moves["number"]], "status": "in-progress"})
    assert [e["data"] for e in api.published if e["type"] == "bots.items_changed"] == [{"botId": bot["id"]}]


def test_an_event_beyond_sqlite_integers_is_a_400(api):
    bot = make_bot(api)
    item = make_item(api, bot, "A", move="working")
    huge = 10**20
    for after in (str(huge), f"e{huge}", str(2**63)):
        response = api.get(f"/api/bot-items/{item['number']}", params={"after": after})
        assert response.status_code == 400, after
        assert detail_of(response) == {"code": "invalid_argument", "message": AFTER_INVALID}
    url = f"/api/bot-items/{item['number']}/snooze"
    until = int(time.time() * 1000) + DAY
    for seen in (huge, str(huge), f"e{huge}", 2**63):
        response = api.post(url, json={"until": until, "seen_event": seen})
        assert response.status_code == 400, seen
        assert detail_of(response) == {"code": "invalid_argument", "message": SEEN_EVENT_INVALID}
    edge = api.get(f"/api/bot-items/{item['number']}", params={"after": str(2**63 - 1)})
    assert edge.status_code == 200 and edge.json()["events"] == []


# --- The image of a comment ---------------------------------------------------------------------------


def comment_with_image(api, item) -> tuple[dict, Path]:
    """Comments on the item with one PNG; gives the event and the file the backend stored."""
    response = api.post(
        f"/api/bot-items/{item['number']}/comments",
        json={"text": "olha", "images": [{"media_type": "image/png", "data": PNG}]},
    )
    assert response.status_code == 200, response.text
    event = response.json()["events"][0]
    return event, Path(event["data"]["images"][0]["path"])


def event_number_of(event) -> int:
    """The number of an event, whether it came from the API (`e41`) or from the store (41)."""
    return store.parse_event_id(str(event["id"]))


def image_url(item, event, index=0) -> str:
    return f"/api/bot-items/{item['number']}/events/e{event_number_of(event)}/images/{index}"


def tamper_image_path(api, event, path) -> None:
    with conn_of(api) as conn:
        with db.transaction(conn):
            row = conn.execute("SELECT data FROM bot_item_events WHERE id = ?", (event_number_of(event),)).fetchone()
            data = json.loads(row["data"])
            data["images"][0]["path"] = str(path)
            conn.execute("UPDATE bot_item_events SET data = ? WHERE id = ?", (json.dumps(data), event_number_of(event)))


def assert_image_not_found(response) -> None:
    assert response.status_code == 404, response.text
    assert detail_of(response)["code"] == "not_found"
    assert response.headers["content-type"].startswith("application/json")


def test_comment_image_served(api):
    bot = make_bot(api)
    item = make_item(api, bot, "Pagar", move="working")
    event, path = comment_with_image(api, item)
    for event_id in (event["id"], str(event_number_of(event))):
        response = api.get(f"/api/bot-items/{item['number']}/events/{event_id}/images/0")
        assert response.status_code == 200, response.text
        assert response.content == base64.b64decode(PNG) == path.read_bytes()
        assert response.headers["content-type"] == "image/png"
        assert response.headers["cache-control"] == "private, max-age=31536000, immutable"
        assert response.headers["x-content-type-options"] == "nosniff"
    by_uid = api.get(f"/api/bot-items/{item['uid']}/events/{event['id']}/images/0")
    assert by_uid.status_code == 200


def test_comment_image_content_type_follows_the_extension(api):
    bot = make_bot(api)
    item = make_item(api, bot, "Pagar", move="working")
    event, path = comment_with_image(api, item)
    expected = {".jpg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp", ".png": "image/png"}
    for suffix, media_type in expected.items():
        renamed = path.with_suffix(suffix)
        path.rename(renamed)
        path = renamed
        tamper_image_path(api, event, path)
        response = api.get(image_url(item, event))
        assert response.status_code == 200 and response.headers["content-type"] == media_type, suffix
    other = path.with_suffix(".svg")
    path.rename(other)
    tamper_image_path(api, event, other)
    assert_image_not_found(api.get(image_url(item, event)))


def test_comment_image_needs_header(api):
    bot = make_bot(api)
    item = make_item(api, bot, "Pagar", move="working")
    event, _ = comment_with_image(api, item)
    app = api.app_state
    # No `with`: the app is running already, this client only has to reach the middleware.
    no_header = TestClient(app, base_url=BACKEND_URL, headers={"origin": APP_ORIGIN})
    assert no_header.get(image_url(item, event)).status_code == 403
    assert api.get(image_url(item, event)).status_code == 200


def test_comment_image_other_item_404(api):
    bot = make_bot(api)
    mine = make_item(api, bot, "Meu", move="working")
    other = make_item(api, bot, "Outro", move="working")
    event, _ = comment_with_image(api, mine)
    assert api.get(image_url(mine, event)).status_code == 200
    assert_image_not_found(api.get(image_url(other, event)))
    assert_image_not_found(api.get(f"/api/bot-items/{other['uid']}/events/{event['id']}/images/0"))
    assert_image_not_found(api.get(image_url({"number": 99999}, event)))


def test_comment_image_event_that_is_not_a_comment_404(api):
    bot = make_bot(api)
    item = make_item(api, bot, "Pagar", move="working")
    event, path = comment_with_image(api, item)
    with conn_of(api) as conn:
        events = store.get_events(conn, item["uid"])
        made = next(e for e in events if e["kind"] == "made")
        with db.transaction(conn):
            # The path of a real file in the item's folder, on an event that is not a comment.
            conn.execute(
                "UPDATE bot_item_events SET data = ? WHERE id = ?",
                (json.dumps({"images": [{"path": str(path), "name": path.name, "bytes": 1}]}), made["id"]),
            )
    assert_image_not_found(api.get(image_url(item, made)))
    for event_id in ("x", "e", "-1", "e1x", "99999999999999999999999", "99999"):
        response = api.get(f"/api/bot-items/{item['number']}/events/{event_id}/images/0")
        assert_image_not_found(response)


def test_comment_image_bad_index_404(api):
    bot = make_bot(api)
    item = make_item(api, bot, "Pagar", move="working")
    event, _ = comment_with_image(api, item)
    for index in ("1", "2", "-1", "x", "1.5", "99999999999999999999999"):
        assert_image_not_found(api.get(image_url(item, event, index)))
    plain = api.post(f"/api/bot-items/{item['number']}/comments", json={"text": "sem imagem"}).json()["events"][0]
    assert_image_not_found(api.get(image_url(item, plain)))


def test_comment_image_path_outside_404(api, data_dir, tmp_path):
    bot = make_bot(api)
    item = make_item(api, bot, "Pagar", move="working")
    other = make_item(api, bot, "Outro", move="working")
    event, path = comment_with_image(api, item)
    _, others_path = comment_with_image(api, other)
    secret = tmp_path / "secret.png"
    secret.write_bytes(b"segredo")
    folder = path.parent
    escape = folder / "escape.png"
    escape.symlink_to(secret)  # inside the folder, but it leads out of it
    linked_folder = data_dir / "linked-folder"
    linked_folder.symlink_to(tmp_path, target_is_directory=True)
    inside_link = folder / "inside-link.png"
    inside_link.symlink_to(path)  # a link to a file inside the folder is a link all the same
    hard = folder / "hard.png"
    os.link(secret, hard)  # a second name for a file that lives outside
    a_folder = folder / "x.png"
    a_folder.mkdir()  # a directory with the name of an image
    candidates = [
        hard,
        a_folder,
        secret,  # an absolute path outside
        escape,  # a symlink that leaves the folder
        inside_link,
        folder / ".." / ".." / ".." / ".." / secret.relative_to("/"),  # `..` walks out
        others_path,  # the folder of another item
        folder,  # a directory
        folder / "inside-link.png" / "..",
        "relative.png",
        "",
        "\x00.png",
    ]
    for candidate in candidates:
        tamper_image_path(api, event, candidate)
        assert_image_not_found(api.get(image_url(item, event)))
    tamper_image_path(api, event, path)
    assert api.get(image_url(item, event)).status_code == 200
    # Refusals leave no descriptor open (`/dev/fd` exists on Linux and on macOS).
    tamper_image_path(api, event, a_folder)
    before = len(os.listdir("/dev/fd"))
    for _ in range(30):
        assert_image_not_found(api.get(image_url(item, event)))
    assert len(os.listdir("/dev/fd")) <= before + 2
    tamper_image_path(api, event, path)
    with conn_of(api) as conn:
        with db.transaction(conn):
            conn.execute("UPDATE bot_item_events SET data = ? WHERE id = ?",
                         (json.dumps({"images": [7, {"name": "x"}, {"path": 3}, None]}), event_number_of(event)))
    for index in range(4):
        assert_image_not_found(api.get(image_url(item, event, index)))
    with conn_of(api) as conn:
        with db.transaction(conn):
            conn.execute("UPDATE bot_item_events SET data = ? WHERE id = ?",
                         (json.dumps({"images": "x"}), event_number_of(event)))
    assert_image_not_found(api.get(image_url(item, event)))


def test_comment_image_missing_file_404(api):
    bot = make_bot(api)
    item = make_item(api, bot, "Pagar", move="working")
    event, path = comment_with_image(api, item)
    path.unlink()
    assert_image_not_found(api.get(image_url(item, event)))
