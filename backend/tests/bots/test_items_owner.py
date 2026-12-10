"""The person's writes on the bots' items: status moves, comments and answers, snoozes, the seen cursor."""

import json
from contextlib import contextmanager

import pytest

from claudio_maestro import db
from claudio_maestro.bots import items_owner as owner
from claudio_maestro.bots import items_store as store
from claudio_maestro.bots import items_texts as T
from claudio_maestro.bots import store as bot_store
from claudio_maestro.bots.errors import BotError

BOT = {"kind": "bot", "botId": "bot-a", "chatId": "chat-1"}
PERSON = {"kind": "owner"}
SOURCE = {"kind": "home", "title": None}
DAY = 86_400_000


@contextmanager
def refused(conn, code: str, message: str):
    """A BotError with this code and exactly this message, and no event written meanwhile."""
    before = conn.execute("SELECT COUNT(*) FROM bot_item_events").fetchone()[0]
    with pytest.raises(BotError) as info:
        yield
    assert info.value.code == code
    assert info.value.message == message
    assert conn.execute("SELECT COUNT(*) FROM bot_item_events").fetchone()[0] == before


def make_bot(conn):
    cursor = conn.execute(
        "INSERT INTO projects (name, path, color, position, created_at, kind)"
        " VALUES ('Bot', '/tmp/maestro-bots/owner-test', '#b3dbf4', 0, 0, 'bot')"
    )
    return bot_store.insert_bot(
        conn, name="Bot", folder="/tmp/maestro-bots/owner-test", project_id=cursor.lastrowid, mascot="A1",
        color=bot_store.DEFAULT_COLOR, model=None, effort=None, permission_mode=None, clock=lambda: 100.0,
    )


def snooze(conn, number, until, now, seen=None):
    """The person's snooze, from a view that showed the item as it is now (unless `seen` says otherwise)."""
    if seen is None:
        seen = store.by_number(conn, number)["last_event_id"]
    with db.transaction(conn):
        return owner.owner_snooze(conn, number, until=until, seen_event=seen, now=now)


def make(conn, status="planned", now=1_000):
    with db.transaction(conn):
        item, _ = store.new_item(
            conn, owner_bot_id="bot-a", chat_id="chat-1", source=SOURCE, title="Item",
            status="planned", actor=BOT, now=now,
        )
    if status != "planned":
        _bot_move(conn, item, status)
    return store.get_item(conn, item["uid"])


def _bot_move(conn, item, to, *, note=None, now=1_500, **extra):
    item = store.get_item(conn, item["uid"])
    with db.transaction(conn):
        return store.write_status(
            conn, item, to, actor=BOT, note=note, action=None, mail=False, now=now, **extra
        )


def ask(conn, item, prompt="Qual?", options=("Sim", "Não"), *, now=1_600):
    """The bot asks: a `commented` event carrying the ask, and the move to Needs you."""
    parsed = store.parse_ask({"questions": [{"prompt": prompt, "options": [{"label": o} for o in options]}]})
    item = store.get_item(conn, item["uid"])
    with db.transaction(conn):
        event = store.append_event(
            conn, item, "commented", BOT, {"text": store.ask_text(parsed), "ask": parsed},
            action=None, mail=False, now=now,
        )
        store.write_status(
            conn, item, "needs_you", actor=BOT, note=None, action=event["id"], mail=False, now=now,
            question_event=event["id"],
        )
    return event


def status_of(conn, number):
    return store.by_number(conn, number)["status"]


def events_of(conn, item):
    return store.get_events(conn, item["uid"])


def move(conn, numbers, to, **kw):
    kw.setdefault("note", None)
    kw.setdefault("reason", None)
    kw.setdefault("comment", None)
    kw.setdefault("now", 3_000)
    with db.transaction(conn):
        return owner.owner_status(conn, numbers, to, **kw)


def comment(conn, number, text="oi", **kw):
    kw.setdefault("images", [])
    kw.setdefault("plain", False)
    kw.setdefault("answers", None)
    kw.setdefault("skipped", [])
    kw.setdefault("request_id", None)
    kw.setdefault("now", 3_000)
    with db.transaction(conn):
        return owner.owner_comment(conn, number, text=text, **kw)


# --- owner_status ---------------------------------------------------------------------------------


@pytest.mark.parametrize("target", store.STATUSES)
@pytest.mark.parametrize("origin", store.STATUSES)
def test_owner_status_any_to_any(conn, origin, target):
    item = make(conn, origin)
    note = "esperando o deploy" if target == "waiting" else None
    results = move(conn, [item["number"]], target, note=note, reason="motivo")
    assert len(results) == 1
    after = store.by_number(conn, item["number"])
    assert after["status"] == target
    if origin == target and target != "waiting":
        assert results[0].unchanged and results[0].events == []
        return
    if origin == target and target == "waiting":
        assert results[0].unchanged is False  # a new wait: another note than none
    status_events = [e for e in results[0].events if e["kind"] == "status"]
    assert len(status_events) == 1
    event = status_events[0]
    assert event["actor"] == PERSON and event["mail"] == "owed"
    assert event["data"]["from"] == origin and event["data"]["to"] == target
    closing = target in ("done", "canceled")
    assert event["data"].get("note") == ("motivo" if closing else note)
    assert after["close_note"] == ("motivo" if closing else None)
    assert (after["closed_at"] is not None) == closing
    assert after["wait_event"] == (event["id"] if target == "waiting" else None)
    # the person's writes never count as "others"
    assert after["others_last_event_id"] == item["others_last_event_id"]


def test_owner_status_bulk_limit(conn):
    items = [make(conn) for _ in range(3)]
    numbers = [i["number"] for i in items]
    results = move(conn, numbers, "working")
    assert [r.item["number"] for r in results] == numbers
    assert all(r.events[0]["kind"] == "status" for r in results)
    # each item has its own event, in the same transaction, in order
    ids = [r.events[0]["id"] for r in results]
    assert ids == sorted(ids) and len(set(ids)) == 3
    with refused(conn, "invalid_argument", T.OWNER_STATUS_COUNT):
        move(conn, [], "working")
    with refused(conn, "invalid_argument", T.OWNER_STATUS_COUNT):
        move(conn, list(range(1, 202)), "working")
    # 200 is the edge: it gets past the count, and fails later on the first missing item
    with refused(conn, "not_found", T.ITEM_NOT_FOUND.format(n=4)):
        move(conn, [1, 2, 3, *range(4, 201)], "done")
    # all or nothing: the first three did not move
    assert [e["kind"] for e in store.get_events(conn, items[0]["uid"])] == ["made", "status"]
    assert status_of(conn, 1) == "working"


def test_owner_status_bulk_edge_of_200_passes(conn):
    items = [make(conn) for _ in range(200)]
    results = move(conn, [i["number"] for i in items], "working")
    assert len(results) == 200


def test_owner_waiting_note(conn):
    item = make(conn)
    n = item["number"]
    for bad, message in [
        (None, T.WAIT_NOTE_NEEDED),
        ("   ", T.WAIT_NOTE_NEEDED),
        ("a\nb", T.WAIT_NOTE_LINE),
        ("x" * 201, T.WAIT_NOTE_LINE),
    ]:
        with refused(conn, "invalid_argument", message):
            move(conn, [n], "waiting", note=bad)
    assert status_of(conn, n) == "planned"
    results = move(conn, [n], "waiting", note="  o deploy  ")
    assert results[0].events[0]["data"]["note"] == "o deploy"
    assert results[0].item["wait_event"] == results[0].events[0]["id"]
    # the same note again: nothing; another note: a new wait
    again = move(conn, [n], "waiting", note="o deploy", now=3_100)
    assert again[0].unchanged and again[0].events == []
    other = move(conn, [n], "waiting", note="o review", now=3_200)
    assert other[0].events[0]["data"] == {"from": "waiting", "to": "waiting", "note": "o review"}
    assert other[0].item["wait_event"] == other[0].events[0]["id"]
    # 200 characters are fine
    assert move(conn, [n], "waiting", note="x" * 200)[0].events


def test_owner_status_comment_first_and_needs_you_question(conn):
    item = make(conn)
    result = move(conn, [item["number"]], "needs_you", comment="decida isto")[0]
    assert [e["kind"] for e in result.events] == ["commented", "status"]
    commented, moved = result.events
    assert commented["actor"] == PERSON and commented["mail"] == "owed"
    assert commented["data"] == {"text": "decida isto"}
    assert result.item["question_event"] == commented["id"]
    assert moved["action"] == commented["action"] == commented["id"]
    # the person's own note is no question of the bot: nothing waits on the person
    assert store.open_ask(events_of(conn, item)) is None


def test_owner_status_same_status_writes_only_the_comment(conn):
    item = make(conn, "working")
    result = move(conn, [item["number"]], "working", comment="só um aviso")[0]
    assert [e["kind"] for e in result.events] == ["commented"]
    assert result.unchanged is False
    assert status_of(conn, item["number"]) == "working"
    # without a comment: nothing at all
    nothing = move(conn, [item["number"]], "working")[0]
    assert nothing.unchanged and nothing.events == []


def test_owner_status_always_ends_the_snooze(conn):
    item = make(conn, "working")
    snooze(conn, item["number"], 9_000, 2_000)
    result = move(conn, [item["number"]], "planned", now=3_000)[0]
    kinds = [e["kind"] for e in result.events]
    assert kinds == ["unsnoozed", "status"]
    assert result.events[0]["data"] == {"early": True} and result.events[0]["mail"] is None
    assert result.item["snoozed_until"] is None
    assert len({e["action"] for e in result.events}) == 1
    # same status with a comment ends it too
    snooze(conn, item["number"], 9_000, 3_500)
    again = move(conn, [item["number"]], "planned", comment="volte", now=4_000)[0]
    assert [e["kind"] for e in again.events] == ["commented", "unsnoozed"]
    assert again.item["snoozed_until"] is None
    # a snooze already over leaves no event
    snooze(conn, item["number"], 4_100, 4_050)
    late = move(conn, [item["number"]], "working", now=5_000)[0]
    assert [e["kind"] for e in late.events] == ["status"]
    assert late.item["snoozed_until"] is None


def test_owner_status_checks_text_limits(conn):
    item = make(conn)
    with refused(conn, "invalid_argument", T.FIELD_TOO_LONG.format(field="text", n=8_001, limit=8_000)):
        move(conn, [item["number"]], "done", comment="x" * 8_001)
    with refused(conn, "invalid_argument", T.FIELD_TOO_LONG.format(field="note", n=8_001, limit=8_000)):
        move(conn, [item["number"]], "done", reason="x" * 8_001)
    assert status_of(conn, item["number"]) == "planned"


def test_owner_status_reason_only_closes(conn):
    item = make(conn)
    result = move(conn, [item["number"]], "working", reason="ignorada")[0]
    assert "note" not in result.events[0]["data"]
    done = move(conn, [item["number"]], "done", reason="   ")[0]
    assert "note" not in done.events[0]["data"] and done.item["close_note"] is None


# --- owner_comment --------------------------------------------------------------------------------


def test_owner_answer_moves_needs_you_to_working(conn):
    item = make(conn, "working")
    question = ask(conn, item)
    result = comment(conn, item["number"], "Sim", answers=f"e{question['id']}")
    assert [e["kind"] for e in result.events] == ["commented", "status"]
    commented, moved = result.events
    assert commented["data"] == {"text": "Sim", "answers": f"e{question['id']}"}
    assert commented["actor"] == PERSON and commented["mail"] == "owed"
    assert moved["data"] == {"from": "needs_you", "to": "working", "cause": "answer"}
    assert moved["actor"] == PERSON and moved["mail"] == "owed"
    assert moved["action"] == commented["id"]
    assert result.item["status"] == "working" and result.item["question_event"] is None
    # the ask is answered
    assert store.open_ask(events_of(conn, item)) is None


def test_answer_without_naming_the_question_takes_the_waiting_one(conn):
    item = make(conn, "working")
    question = ask(conn, item)
    result = comment(conn, item["number"], "Sim")
    assert result.events[0]["data"]["answers"] == f"e{question['id']}"
    assert result.events[1]["data"]["cause"] == "answer"


def test_answer_keeps_the_conversation_the_question_was_asked_in(conn):
    item = make(conn, "working")
    parsed = store.parse_ask({"questions": [{"prompt": "Q?", "options": []}]})
    with db.transaction(conn):
        event = store.append_event(
            conn, item, "commented", BOT,
            {"text": "Q?", "ask": parsed, "askedInConversation": "sess-1"}, action=None, mail=False, now=1_600,
        )
        store.write_status(conn, item, "needs_you", actor=BOT, note=None, action=event["id"], mail=False,
                           now=1_600, question_event=event["id"])
    result = comment(conn, item["number"], "ok")
    assert result.events[0]["data"]["askedInConversation"] == "sess-1"


def test_answer_to_a_bot_question_without_ask(conn):
    item = make(conn, "working")
    with db.transaction(conn):
        event = store.append_event(conn, item, "commented", BOT, {"text": "Posso?"}, action=None, mail=False, now=1_600)
        store.write_status(conn, item, "needs_you", actor=BOT, note=None, action=event["id"], mail=False,
                           now=1_600, question_event=event["id"])
    result = comment(conn, item["number"], "pode")
    assert result.events[0]["data"]["answers"] == f"e{event['id']}"
    assert result.item["status"] == "working"


def test_owner_answer_refusals(conn):
    # closed
    closed = make(conn, "done")
    with refused(conn, "item_closed", T.OWNER_ITEM_CLOSED.format(n=closed["number"])):
        comment(conn, closed["number"], "Sim", answers="e1")
    # nothing asks
    quiet = make(conn, "working")
    with refused(conn, "item_changed", T.OWNER_NO_LONGER_WAITING.format(n=quiet["number"])):
        comment(conn, quiet["number"], "Sim", answers="e1")
    # Review Focus 1: the bot asks again between the read and the reply
    item = make(conn, "working")
    old = ask(conn, item, "Primeira?")
    new = ask(conn, item, "Segunda?", now=1_700)
    before = len(events_of(conn, item))
    with refused(conn, "item_changed", T.OWNER_NEW_QUESTION.format(n=item["number"])):
        comment(conn, item["number"], "Sim", answers=f"e{old['id']}")
    assert len(events_of(conn, item)) == before  # nothing was written
    assert status_of(conn, item["number"]) == "needs_you"
    assert store.get_item(conn, item["uid"])["question_event"] == new["id"]
    # and the reply to the new one is taken
    done = comment(conn, item["number"], "Sim", answers=f"e{new['id']}")
    assert done.item["status"] == "working"


def test_refused_answer_leaves_the_snooze_alone(conn):
    item = make(conn, "working")
    ask(conn, item)
    snooze(conn, item["number"], 9_000, 2_000)
    with refused(conn, "item_changed", T.OWNER_NEW_QUESTION.format(n=item["number"])):
        comment(conn, item["number"], "Sim", answers="e999999")
    assert store.by_number(conn, item["number"])["snoozed_until"] == 9_000


def test_owner_comment_idempotent(conn):
    item = make(conn, "working")
    first = comment(conn, item["number"], "oi", request_id="req-1")
    assert first.events[0]["data"] == {"text": "oi", "requestId": "req-1"}
    version = store.by_number(conn, item["number"])["version"]
    again = comment(conn, item["number"], "oi de novo", request_id="req-1", now=3_500)
    assert again.unchanged is True
    assert [e["id"] for e in again.events] == [first.events[0]["id"]]
    assert store.by_number(conn, item["number"])["version"] == version
    assert len(events_of(conn, item)) == 3  # made, status, one comment
    other = comment(conn, item["number"], "oi", request_id="req-2")
    assert other.events[0]["id"] != first.events[0]["id"]


def test_plain_comment_keeps_needs_you(conn):
    item = make(conn, "working")
    question = ask(conn, item)
    result = comment(conn, item["number"], "só uma nota", plain=True)
    assert [e["kind"] for e in result.events] == ["commented"]
    assert result.events[0]["data"] == {"text": "só uma nota", "plain": True}
    assert result.item["status"] == "needs_you" and result.item["question_event"] == question["id"]
    waiting = store.open_ask(events_of(conn, item))
    assert waiting is not None and waiting["event_id"] == question["id"]


def test_plain_comment_on_the_owners_own_needs_you_moves_to_working(conn):
    item = make(conn)
    move(conn, [item["number"]], "needs_you", comment="decida")
    result = comment(conn, item["number"], "pronto", plain=True)
    # no question of the bot: the comment hands the item back, with no `answers`
    assert [e["kind"] for e in result.events] == ["commented", "status"]
    assert "answers" not in result.events[0]["data"]
    assert result.events[1]["data"] == {"from": "needs_you", "to": "working"}
    assert result.item["status"] == "working"


def test_comment_in_other_statuses_only_writes(conn):
    for status in ("waiting", "planned", "working", "done", "canceled"):
        item = make(conn, status)
        result = comment(conn, item["number"], "oi")
        assert [e["kind"] for e in result.events] == ["commented"]
        assert result.item["status"] == status
        assert result.events[0]["mail"] == "owed"


def test_comment_ends_the_snooze(conn):
    item = make(conn, "working")
    snooze(conn, item["number"], 9_000, 2_000)
    result = comment(conn, item["number"], "acorda", now=3_000)
    assert [e["kind"] for e in result.events] == ["commented", "unsnoozed"]
    assert result.item["snoozed_until"] is None
    assert result.events[1]["action"] == result.events[0]["id"]


def test_comment_empty_and_images(conn):
    item = make(conn, "working")
    with refused(conn, "invalid_argument", T.OWNER_COMMENT_EMPTY):
        comment(conn, item["number"], "   ")
    with refused(conn, "invalid_argument", T.FIELD_TOO_LONG.format(field="text", n=8_001, limit=8_000)):
        comment(conn, item["number"], "x" * 8_001)
    images = [{"path": "/data/bot-items/files/u/img.png", "name": "img.png", "bytes": 12}]
    result = comment(conn, item["number"], "", images=images)
    assert result.events[0]["data"] == {"text": "", "images": images}
    with refused(conn, "not_found", T.ITEM_NOT_FOUND.format(n=99)):
        comment(conn, 99, "oi")


def test_skipped_closes_rest(conn):
    item = make(conn, "working")
    parsed = store.parse_ask({"questions": [
        {"prompt": "Primeira?", "options": [{"label": "a"}]},
        {"prompt": "Segunda?", "options": [{"label": "b"}]},
        {"prompt": "Terceira?", "options": []},
    ]})
    with db.transaction(conn):
        event = store.append_event(conn, item, "commented", BOT, {"text": store.ask_text(parsed), "ask": parsed},
                                   action=None, mail=False, now=1_600)
        store.write_status(conn, item, "needs_you", actor=BOT, note=None, action=event["id"], mail=False,
                           now=1_600, question_event=event["id"])
    answers = f"e{event['id']}"
    # a quick reply to the first line, closing what is left (and naming one it did not leave open)
    result = comment(conn, item["number"], "Primeira? → a", answers=answers,
                     skipped=["Segunda?", "Terceira?", "Primeira?", "Inventada?"])
    commented = result.events[0]
    assert commented["data"]["skipped"] == ["Segunda?", "Terceira?"]
    assert result.item["status"] == "working"
    assert store.open_ask(events_of(conn, item)) is None


def test_skipped_needs_the_answer_to_name_its_ask(conn):
    item = make(conn, "working")
    question = ask(conn, item, "Q?", ())
    # a plain note names nothing: no skipped
    note = comment(conn, item["number"], "nota", plain=True, skipped=["Q?"])
    assert "skipped" not in note.events[0]["data"]
    # an answer that does not name its ask in the call (the reply goes to the waiting one) skips nothing
    other = make(conn, "working")
    ask(conn, other, "A?", ())
    unnamed = comment(conn, other["number"], "resposta", skipped=["A?"])
    assert "skipped" not in unnamed.events[0]["data"]
    # a naming answer that leaves nothing open skips nothing either
    done = comment(conn, item["number"], "resposta", answers=f"e{question['id']}", skipped=["Q?"])
    assert "skipped" not in done.events[0]["data"]


# --- owner_snooze ---------------------------------------------------------------------------------


def test_snooze_rules(conn):
    item = make(conn, "working")
    n = item["number"]
    now = 10_000
    for bad in (now, now - 1, now + 366 * DAY + 1):
        with refused(conn, "invalid_argument", T.OWNER_SNOOZE_RANGE):
            snooze(conn, n, bad, now)
    edge = snooze(conn, n, now + 366 * DAY, now)
    assert edge.item["snoozed_until"] == now + 366 * DAY
    assert [e["kind"] for e in edge.events] == ["snoozed"]
    assert edge.events[0]["data"] == {"until": now + 366 * DAY}
    assert edge.events[0]["actor"] == PERSON and edge.events[0]["mail"] is None
    assert edge.item["others_last_event_id"] == item["others_last_event_id"]
    # un-snooze
    back = snooze(conn, n, None, now + 5)
    assert [e["kind"] for e in back.events] == ["unsnoozed"]
    assert back.events[0]["data"] == {} and back.item["snoozed_until"] is None
    assert back.events[0]["mail"] is None
    # un-snooze with nothing running: nothing
    none = snooze(conn, n, None, now + 6)
    assert none.unchanged and none.events == []
    # a snooze already over counts as none
    snooze(conn, n, now + 50, now)
    gone = snooze(conn, n, None, now + 100)
    assert gone.unchanged and gone.events == []


def test_snooze_refuses_a_closed_item(conn):
    item = make(conn, "done")
    with refused(conn, "item_closed", T.OWNER_ITEM_CLOSED.format(n=item["number"])):
        snooze(conn, item["number"], 9_000, 2_000)
    with refused(conn, "item_closed", T.OWNER_ITEM_CLOSED.format(n=item["number"])):
        snooze(conn, item["number"], None, 2_000)
    with refused(conn, "not_found", T.ITEM_NOT_FOUND.format(n=77)):
        snooze(conn, 77, 9_000, 2_000, seen=0)


def test_snooze_refused_after_a_move_by_someone_else(conn):
    item = make(conn, "working")
    n = item["number"]
    seen = store.by_number(conn, n)["last_event_id"]
    # a comment of the bot after the view does not refuse
    with db.transaction(conn):
        store.append_event(conn, item, "commented", BOT, {"text": "nota"}, action=None, mail=False, now=1_800)
    snooze(conn, n, 9_000, 2_000, seen=seen)
    seen_now = store.by_number(conn, n)["last_event_id"]
    # a new question after the view does, and the snooze it brought back is not set again
    ask(conn, item, now=2_100)
    with refused(conn, "item_changed", T.OWNER_SNOOZE_CHANGED.format(n=n)):
        snooze(conn, n, 9_500, 2_200, seen=seen_now)
    assert store.by_number(conn, n)["snoozed_until"] is None
    # the person's own move never refuses
    after_view = store.by_number(conn, n)["last_event_id"]
    move(conn, [n], "working", now=2_300)
    snooze(conn, n, 9_500, 2_400, seen=after_view)
    # a move of the bot that keeps the snooze after the view: an un-snooze is not checked
    _bot_move(conn, store.by_number(conn, n), "planned", now=2_500)
    assert store.by_number(conn, n)["snoozed_until"] == 9_500
    back = snooze(conn, n, None, 2_600, seen=0)
    assert [e["kind"] for e in back.events] == ["unsnoozed"]
    # a bot's move of the same kind refuses a snooze, too
    view = store.by_number(conn, n)["last_event_id"]
    _bot_move(conn, store.by_number(conn, n), "working", now=2_700)
    with refused(conn, "item_changed", T.OWNER_SNOOZE_CHANGED.format(n=n)):
        snooze(conn, n, 9_500, 2_800, seen=view)


# --- owner_opened ---------------------------------------------------------------------------------


def test_opened_never_goes_back(conn):
    bot = make_bot(conn)
    assert store_seen(conn, bot.id) == 0
    owner.owner_opened(conn, bot.id, 40)
    assert store_seen(conn, bot.id) == 40
    owner.owner_opened(conn, bot.id, 25)
    assert store_seen(conn, bot.id) == 40
    owner.owner_opened(conn, bot.id, 41)
    assert store_seen(conn, bot.id) == 41
    owner.owner_opened(conn, "bot_nobody", 99)  # no such bot: nothing happens
    assert store_seen(conn, bot.id) == 41


def store_seen(conn, bot_id):
    return conn.execute("SELECT items_seen FROM bots WHERE id = ?", (bot_id,)).fetchone()["items_seen"]


def test_event_actor_is_always_the_person(conn):
    item = make(conn, "working")
    ask(conn, item)
    result = comment(conn, item["number"], "Sim")
    stored = conn.execute(
        "SELECT actor FROM bot_item_events WHERE id IN (%s)" % ",".join(str(e["id"]) for e in result.events)
    ).fetchall()
    assert {json.loads(row["actor"])["kind"] for row in stored} == {"owner"}


# --- Minors of the milestone (task 13b) -------------------------------------------------------------


@pytest.mark.parametrize("answers", [4, 4.5, ["e1"], {"id": 1}, True])
def test_answers_that_is_not_a_text_is_an_invalid_argument(conn, answers):
    item = make(conn, "working")
    ask(conn, item)
    with refused(conn, "invalid_argument", T.OWNER_ANSWERS_NOT_TEXT):
        comment(conn, item["number"], "Sim", answers=answers)


def test_repeated_numbers_count_once_against_the_bulk_limit(conn):
    items = [make(conn) for _ in range(2)]
    numbers = [items[0]["number"]] * 150 + [items[1]["number"]] * 150  # 300 given, 2 distinct
    results = move(conn, numbers, "working")
    assert [r.item["number"] for r in results] == [i["number"] for i in items]
    assert all(len(r.events) == 1 for r in results)
