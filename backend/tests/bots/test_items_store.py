"""The item store: rows, events, links, limits and the ask, over the migrated database."""

import json
from contextlib import contextmanager

import pytest

from claudio_maestro import db
from claudio_maestro.bots import items_store as store
from claudio_maestro.bots import items_texts as T
from claudio_maestro.bots.errors import BotError

BOT = {"kind": "bot", "botId": "bot-a", "chatId": "chat-1"}
OTHER_CHAT = {"kind": "bot", "botId": "bot-a", "chatId": "chat-2"}
PERSON = {"kind": "owner"}
SOURCE = {"kind": "home", "title": None}


def make(conn, *, bot="bot-a", chat="chat-1", title="Item", status="planned", now=1_000, **extra):
    actor = {"kind": "bot", "botId": bot, "chatId": chat}
    with db.transaction(conn):
        return store.new_item(
            conn, owner_bot_id=bot, chat_id=chat, source=SOURCE, title=title, status=status,
            description=extra.get("description"), done_means=extra.get("done_means"),
            links=extra.get("links", []), made_by=extra.get("made_by"), actor=actor, now=now,
        )


@contextmanager
def refused(code: str, message: str):
    """A BotError with this code and exactly this message."""
    with pytest.raises(BotError) as info:
        yield
    assert info.value.code == code
    assert info.value.message == message


def test_numbers_are_global_and_never_reused(conn):
    first, events = make(conn, bot="bot-a", title="a")
    second, _ = make(conn, bot="bot-b", chat="chat-9", title="b")
    third, _ = make(conn, bot="bot-a", title="c")
    assert [first["number"], second["number"], third["number"]] == [1, 2, 3]
    assert [e["kind"] for e in events] == ["made"]
    assert events[0]["data"] == {"title": "a", "status": "planned"}
    assert first["version"] == 1 and first["last_event_id"] == events[0]["id"]
    assert conn.execute("SELECT COUNT(*) FROM bot_items").fetchone()[0] == 3


def test_new_item_stores_links_made_by_and_fields(conn):
    item, events = make(
        conn, description="d", done_means="m", made_by={"botId": "bot-b", "chatId": "x"},
        links=[("dispatch", "abc"), ("pr", "o/r#7")],
    )
    assert item["description"] == "d" and item["done_means"] == "m"
    assert item["made_by"] == {"botId": "bot-b", "chatId": "x"}
    assert item["source"] == SOURCE
    assert events[0]["data"]["links"] == ["dispatch:abc", "pr:o/r#7"]
    assert events[0]["data"]["description"] == "d" and events[0]["data"]["doneMeans"] == "m"
    rows = conn.execute("SELECT kind, ref, added_event FROM bot_item_links").fetchall()
    assert sorted((r["kind"], r["ref"]) for r in rows) == [("dispatch", "abc"), ("pr", "o/r#7")]
    assert {r["added_event"] for r in rows} == {events[0]["id"]}
    assert store.get_item(conn, item["uid"])["number"] == item["number"]
    assert store.by_number(conn, item["number"])["uid"] == item["uid"]
    assert store.by_number(conn, 99) is None


def test_new_item_status_and_field_limits(conn):
    with pytest.raises(BotError) as info:
        make(conn, status="needs_you")
    assert info.value.code == "invalid_argument" and info.value.message == T.ADD_STATUS_FLAG
    with refused("invalid_argument", T.FIELD_TOO_LONG.format(field="description", n=20_001, limit=20_000)):
        make(conn, description="x" * 20_001)
    assert conn.execute("SELECT COUNT(*) FROM bot_items").fetchone()[0] == 0


def test_a_number_beyond_sqlite_integers_is_an_unknown_item(conn):
    big = 2**63
    assert store.by_number(conn, big) is None
    assert store.by_number(conn, 99999999999999999999) is None
    with refused("not_found", T.ITEM_NOT_FOUND.format(n=big)):
        store.resolve(conn, str(big))
    with refused("not_found", T.ITEM_NOT_FOUND.format(n=99999999999999999999)):
        store.resolve(conn, "99999999999999999999")


def test_resolve_by_number_or_uid(conn):
    item, _ = make(conn)
    assert store.resolve(conn, item["number"])["uid"] == item["uid"]
    assert store.resolve(conn, str(item["number"]))["uid"] == item["uid"]
    assert store.resolve(conn, item["uid"])["number"] == item["number"]
    with refused("not_found", T.ITEM_NOT_FOUND.format(n=42)):
        store.resolve(conn, "42")
    with refused("not_found", T.ITEM_NEVER_MADE.format(uid="0000-ghost")):
        store.resolve(conn, "0000-ghost")


def test_field_limits_refuse_never_cut(conn):
    with refused("invalid_argument", T.FIELD_TOO_LONG.format(field="title", n=201, limit=200)):
        store.check_length("title", "x" * 201)
    store.check_length("title", "x" * 200)
    store.check_length("description", None)
    for field, limit in [("description", 20_000), ("doneMeans", 2_000), ("note", 8_000), ("text", 8_000)]:
        store.check_length(field, "x" * limit)
        with refused("invalid_argument", T.FIELD_TOO_LONG.format(field=field, n=limit + 1, limit=limit)):
            store.check_length(field, "x" * (limit + 1))


def test_canonical_links():
    assert store.canonical_link("https://github.com/o/r/pull/7") == ("pr", "o/r#7")
    assert store.canonical_link("https://github.com/o/r/pull/7/files?x=1") == ("pr", "o/r#7")
    assert store.canonical_link("pr:o/r#7") == ("pr", "o/r#7")
    assert store.canonical_link("https://example.com/a") == ("url", "https://example.com/a")
    assert store.canonical_link("file:/x") == ("file", "/x")
    assert store.canonical_link("/tmp/log.txt") == ("file", "/tmp/log.txt")
    assert store.canonical_link("dispatch:abc") == ("dispatch", "abc")
    with refused("invalid_argument", T.LINK_PR_INVALID.format(value="pr:bad")):
        store.canonical_link("pr:bad")
    with refused("invalid_argument", T.LINK_EMPTY):
        store.canonical_link("  ")


def test_add_links_dedups_and_bounds_at_a_thousand(conn):
    item, events = make(conn, links=[("url", "https://a")])
    added = store.add_links(conn, item, [("url", "https://a"), ("file", "/x"), ("file", "/x")], events[0]["id"])
    assert added == ["file:/x"]
    assert store.add_links(conn, item, [("file", "/x")], events[0]["id"]) == []
    many = [("file", f"/f{i}") for i in range(998)]
    assert len(store.add_links(conn, item, many, events[0]["id"])) == 998  # 1000 now
    with refused("invalid_argument", T.LINKS_LIMIT):
        store.add_links(conn, item, [("file", "/one-more")], events[0]["id"])
    assert conn.execute("SELECT COUNT(*) FROM bot_item_links").fetchone()[0] == 1000


def test_parse_status_words():
    assert store.parse_status("in-progress") == "working"
    assert store.parse_status("in_progress") == "working"
    assert store.parse_status("needs-you") == "needs_you"
    assert store.parse_status("needs_you") == "needs_you"
    assert [store.parse_status(s) for s in ("planned", "waiting", "done", "canceled")] == [
        "planned", "waiting", "done", "canceled",
    ]
    assert store.parse_status("planned", add=True) == "planned"
    assert store.parse_status("in-progress", add=True) == "working"
    with refused("invalid_argument", T.STATUS_FLAG):
        store.parse_status("working")
    with refused("invalid_argument", T.STATUS_FLAG):
        store.parse_status("later")
    with refused("invalid_argument", T.ADD_STATUS_FLAG):
        store.parse_status("done", add=True)
    assert store.OPEN_STATUSES == ("planned", "working", "waiting", "needs_you")
    assert store.STATUSES == ("planned", "working", "waiting", "needs_you", "done", "canceled")


def test_parse_ask_rules():
    ok = store.parse_ask({
        "context": " ctx ",
        "questions": [{"prompt": " A? ", "options": [{"label": " Sim ", "detail": " já "}, {"label": "Não"}],
                       "recommended": 0}],
    })
    assert ok == {
        "context": "ctx",
        "questions": [{"prompt": "A?", "options": [{"label": "Sim", "detail": "já"}, {"label": "Não"}],
                       "recommended": 0}],
    }

    def ask(**question):
        return {"questions": [{"prompt": "Q?", "options": [], **question}]}

    cases = [
        (ask(options=[{"label": "  "}]), T.ASK_OPTION_LABEL),
        (ask(prompt="  "), T.ASK_DECISION_PROMPT),
        (ask(options=[{"label": str(i)} for i in range(9)]), T.ASK_TOO_MANY_OPTIONS),
        (ask(options=[{"label": "a"}], recommended=1), T.ASK_RECOMMENDED),
        (ask(options=[{"label": "a"}, {"label": "a"}]), T.ASK_EACH_OPTION_LABEL),
        ({"questions": [{"prompt": f"q{i}", "options": []} for i in range(6)]}, T.ASK_TOO_MANY),
        ({"questions": [{"prompt": "same", "options": []}, {"prompt": "same", "options": []}]}, T.ASK_EACH_PROMPT),
        (ask(prompt="x" * 501), T.FIELD_TOO_LONG.format(field="prompt", n=501, limit=500)),
        (ask(options=[{"label": "x" * 151}]), T.FIELD_TOO_LONG.format(field="label", n=151, limit=150)),
        (ask(options=[{"label": "a", "detail": "x" * 501}]), T.FIELD_TOO_LONG.format(field="detail", n=501, limit=500)),
        ({"context": "x" * 8_001, "questions": [{"prompt": "q", "options": []}]},
         T.FIELD_TOO_LONG.format(field="context", n=8_001, limit=8_000)),
    ]
    for raw, message in cases:
        with refused("invalid_argument", message):
            store.parse_ask(raw)
    # eight options and five decisions are fine
    store.parse_ask(ask(options=[{"label": str(i)} for i in range(8)]))
    store.parse_ask({"questions": [{"prompt": f"q{i}", "options": []} for i in range(5)]})


def test_ask_text():
    ask = store.parse_ask({
        "context": "ctx",
        "questions": [
            {"prompt": "A?", "options": [{"label": "Sim", "detail": "já"}, {"label": "Não"}], "recommended": 0},
            {"prompt": "B?", "options": [{"label": "X"}]},
        ],
    })
    assert store.ask_text(ask) == "ctx\n\n1. A?\n   - Sim (recomendada): já\n   - Não\n\n2. B?\n   - X"
    one = store.parse_ask({"questions": [{"prompt": "Q?", "options": [{"label": "a"}]}]})
    assert store.ask_text(one) == "Q?\n   - a"


def _status(conn, item, to, *, actor=BOT, note=None, now=2_000, **extra):
    with db.transaction(conn):
        return store.write_status(
            conn, item, to, actor=actor, note=note, action=None, mail=False, now=now, **extra
        )


def test_write_status_columns(conn):
    item, _ = make(conn)
    # needs_you keeps the question event
    events = _status(conn, item, "needs_you", question_event=77)
    assert item["status"] == "needs_you" and item["question_event"] == 77
    assert [e["kind"] for e in events] == ["status"]
    assert events[0]["data"] == {"from": "planned", "to": "needs_you"}
    # any move clears the wait; moving off needs_you clears the question
    events = _status(conn, item, "waiting", note="CI")
    assert item["status"] == "waiting" and item["question_event"] is None
    assert item["wait_event"] == events[0]["id"] and events[0]["data"]["note"] == "CI"
    _status(conn, item, "working")
    assert item["wait_event"] is None
    # closing: close_note and closed_at; reopening clears them
    events = _status(conn, item, "canceled", note="sem sentido", now=3_000)
    assert (item["close_note"], item["closed_at"]) == ("sem sentido", 3_000)
    assert events[0]["data"] == {"from": "working", "to": "canceled", "note": "sem sentido"}
    _status(conn, item, "working", now=4_000)
    assert (item["close_note"], item["closed_at"], item["status"]) == (None, None, "working")
    row = conn.execute("SELECT * FROM bot_items WHERE uid = ?", (item["uid"],)).fetchone()
    assert row["status"] == "working" and row["close_note"] is None and row["wait_event"] is None
    # cause is kept on the event
    events = _status(conn, item, "working", cause="answer")
    assert events[0]["data"]["cause"] == "answer"


def test_closing_ends_an_active_snooze_but_other_moves_do_not(conn):
    item, _ = make(conn)
    conn.execute("UPDATE bot_items SET snoozed_until = 9_000 WHERE uid = ?", (item["uid"],))
    item["snoozed_until"] = 9_000
    assert [e["kind"] for e in _status(conn, item, "working", now=2_000)] == ["status"]
    assert item["snoozed_until"] == 9_000  # moving to working keeps the owner's snooze
    events = _status(conn, item, "done", now=3_000)
    assert [e["kind"] for e in events] == ["unsnoozed", "status"]
    assert events[0]["data"] == {"early": True}
    assert item["snoozed_until"] is None
    # an action groups the whole write
    assert events[0]["action"] == events[0]["id"] == events[1]["action"]


def test_needs_you_ends_snooze_and_a_lapsed_snooze_leaves_no_event(conn):
    item, _ = make(conn)
    item["snoozed_until"] = 1_500  # already over at now=2_000
    conn.execute("UPDATE bot_items SET snoozed_until = 1_500 WHERE uid = ?", (item["uid"],))
    events = _status(conn, item, "needs_you", question_event=5)
    assert [e["kind"] for e in events] == ["status"]
    assert item["snoozed_until"] is None


def test_version_and_others_last_event(conn):
    item, [made] = make(conn)
    assert item["others_last_event_id"] == made["id"]  # the bot's own made event counts as not the person's
    with db.transaction(conn):
        person = store.append_event(conn, item, "commented", PERSON, {"text": "oi"}, action=None, mail=True, now=2_000)
    assert item["version"] == 2 and item["last_event_id"] == person["id"]
    assert item["others_last_event_id"] == made["id"]  # the person's event does not move it
    assert (item["last_activity_at"], item["updated_at"]) == (2_000, 2_000)
    assert person["mail"] == "owed" and person["action"] == person["id"]
    with db.transaction(conn):
        other = store.append_event(conn, item, "commented", OTHER_CHAT, {"text": "x"}, action=person["id"], mail=False, now=3_000)
    assert item["others_last_event_id"] == other["id"]
    assert other["mail"] is None and other["action"] == person["id"]
    stored = store.get_item(conn, item["uid"])
    assert stored["version"] == 3 and stored["others_last_event_id"] == other["id"]
    row = conn.execute("SELECT actor, data FROM bot_item_events WHERE id = ?", (other["id"],)).fetchone()
    assert json.loads(row["actor"]) == OTHER_CHAT and json.loads(row["data"]) == {"text": "x"}


# --- The ask that still waits ----------------------------------------------------------------------


def _ev(id, kind, actor, data):
    return {"id": id, "kind": kind, "actor": actor, "data": data}


def _ask(*prompts, options=None):
    return store.parse_ask({"questions": [
        {"prompt": p, "options": [{"label": label} for label in (options or [])]} for p in prompts
    ]})


def _asked(id, *prompts, options=None):
    ask = _ask(*prompts, options=options)
    return _ev(id, "commented", BOT, {"text": store.ask_text(ask), "ask": ask})


def test_open_ask_none_without_an_ask():
    assert store.open_ask([]) is None
    assert store.open_ask([_ev(1, "commented", BOT, {"text": "só texto"})]) is None


def test_open_ask_replaced_and_closed():
    first = _asked(1, "Primeira?")
    second = _asked(3, "Segunda?")
    waiting = store.open_ask([first])
    assert waiting["event_id"] == 1 and waiting["open"] == [0]
    # a new ask replaces the earlier one
    waiting = store.open_ask([first, _ev(2, "status", BOT, {"from": "planned", "to": "needs_you"}), second])
    assert waiting["event_id"] == 3 and waiting["ask"]["questions"][0]["prompt"] == "Segunda?"
    # a move that no answer made, or a close, ends it
    for to in ("working", "waiting", "planned", "done", "canceled"):
        assert store.open_ask([first, _ev(2, "status", BOT, {"from": "needs_you", "to": to})]) is None
    # a move onto needs_you keeps it
    assert store.open_ask([first, _ev(2, "status", BOT, {"from": "working", "to": "needs_you"})]) is not None
    # an answer's move ends it only once no line is open
    answer = _ev(2, "commented", PERSON, {"text": "ok", "answers": "e1"})
    move = _ev(3, "status", PERSON, {"from": "needs_you", "to": "working", "cause": "answer"})
    assert store.open_ask([first, answer, move]) is None


def test_open_ask_answers_by_text_and_order():
    two = _asked(1, "Qual?", "Quando?", options=["Sim", "Não"])
    # a quick reply with several decisions names its line
    waiting = store.open_ask([two, _ev(2, "commented", PERSON, {"text": "Quando? → Não", "answers": "e1"})])
    assert waiting["open"] == [0] and waiting["answers"] == [None, 2]
    # a typed reply answers the first open line
    waiting = store.open_ask([two, _ev(2, "commented", PERSON, {"text": "tanto faz", "answers": "e1"})])
    assert waiting["open"] == [1] and waiting["answers"] == [2, None]
    # a plain comment answers nothing
    waiting = store.open_ask([two, _ev(2, "commented", PERSON, {"text": "tanto faz", "plain": True})])
    assert waiting["open"] == [0, 1]
    # every line answered: nothing waits
    done = [two, _ev(2, "commented", PERSON, {"text": "a", "answers": "e1"}),
            _ev(3, "commented", PERSON, {"text": "b", "answers": "e1"})]
    assert store.open_ask(done) is None
    # an answer that names another event answers none
    waiting = store.open_ask([two, _ev(2, "commented", PERSON, {"text": "a", "answers": "e99"})])
    assert waiting["open"] == [0, 1]
    # a single decision: any reply answers it
    assert store.open_ask([_asked(1, "Só?"), _ev(2, "commented", PERSON, {"text": "x", "answers": "e1"})]) is None


def test_open_ask_skipped_closes_the_rest():
    two = _asked(1, "Qual?", "Quando?")
    reply = _ev(2, "commented", PERSON, {"text": "Qual? → a", "answers": "e1", "skipped": ["Quando?"]})
    assert store.open_ask([two, reply]) is None
    # without `skipped`, the second line stays open
    reply = _ev(2, "commented", PERSON, {"text": "Qual? → a", "answers": "e1"})
    assert store.open_ask([two, reply])["open"] == [1]
    # a later ask is not touched by an earlier skip
    later = _asked(3, "Outra?")
    assert store.open_ask([two, _ev(2, "commented", PERSON,
                                    {"text": "Qual? → a", "answers": "e1", "skipped": ["Quando?"]}), later])["event_id"] == 3


# --- Minors of the milestone (task 13b) -------------------------------------------------------------


def test_an_event_id_is_ascii_digits_only():
    assert store.parse_event_id("e12") == 12
    assert store.parse_event_id(" 12 ") == 12
    assert store.parse_event_id("e\u0661\u0662") is None  # Arabic-Indic digits
    assert store.parse_event_id("\u0661\u0662") is None
    assert store.parse_event_id("e\uff11") is None  # fullwidth digit
    assert store.parse_event_id(12) is None
    assert store.parse_event_id(["e1"]) is None


def test_made_by_keeps_accents_readable_in_the_table(conn):
    item, _ = make(conn, made_by={"botId": "bot-b", "name": "Assistente Vovó"})
    raw = conn.execute("SELECT made_by FROM bot_items WHERE uid = ?", (item["uid"],)).fetchone()[0]
    assert "Vovó" in raw and "\\u" not in raw
    assert store.get_item(conn, item["uid"])["made_by"] == {"botId": "bot-b", "name": "Assistente Vovó"}


def test_new_item_with_over_a_thousand_links_is_refused_and_writes_nothing(conn):
    links = [("file", f"/f{i}") for i in range(1001)]
    with pytest.raises(BotError) as info:
        make(conn, links=links)
    assert (info.value.code, info.value.message) == ("invalid_argument", T.LINKS_LIMIT)
    for table in ("bot_items", "bot_item_events", "bot_item_links"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    # the edge: 1000 get through
    item, _ = make(conn, links=links[:1000])
    assert len(store.get_links(conn, item["uid"])) == 1000


def test_repeated_links_are_counted_once_against_the_limit(conn):
    links = [("file", "/same")] * 1500 + [("file", "/other")]
    item, events = make(conn, links=links)
    assert sorted(link["ref"] for link in store.get_links(conn, item["uid"])) == ["/other", "/same"]
    assert events[0]["data"]["links"] == ["file:/same", "file:/other"]


# --- Automations linked to items (milestone 50) ------------------------------------------------------


def automation(conn, automation_id="aut-1", *, name="Resposta da Nora", enabled=1, on_rules=None):
    """A row of `automations`, as the store of the automations writes it (only what an item reads)."""
    with db.transaction(conn):
        conn.execute(
            "INSERT INTO automations (id, name, prompt, timezone, dtstart, enabled, on_rules, created_at, updated_at)"
            " VALUES (?, ?, 'p', 'UTC', 0, ?, ?, 1, 1)",
            (automation_id, name, enabled, json.dumps(on_rules) if on_rules is not None else None),
        )
    return {"id": automation_id, "name": name, "enabled": bool(enabled), "on_rules": on_rules}


def link_event(conn, item, refs, *, now=2_000):
    with db.transaction(conn):
        event = store.append_event(
            conn, item, "linked", BOT, {"links": [store.link_words(ref) for ref in refs]},
            action=None, mail=False, now=now,
        )
        store.add_links(conn, item, refs, event["id"])
    return event


def test_automation_link_kind(conn):
    assert store.canonical_link("automation:aut-1") == ("automation", "aut-1")
    assert store.canonical_link("  automation:aut-1 ") == ("automation", "aut-1")
    # a bare scheme is still a file, as `dispatch:` is
    assert store.canonical_link("automation:") == ("file", "automation:")
    item, events = make(conn, links=[("automation", "aut-1")])
    assert events[0]["data"]["links"] == ["automation:aut-1"]
    rows = conn.execute("SELECT kind, ref FROM bot_item_links").fetchall()
    assert [(row["kind"], row["ref"]) for row in rows] == [("automation", "aut-1")]


def test_linked_event_keeps_the_facts_of_the_automation(conn):
    automation(conn, on_rules=[{"source": "github", "event": "pr_review"}])
    item, _ = make(conn)
    event = link_event(conn, item, [("automation", "aut-1"), ("file", "/x")])
    assert event["data"] == {
        "links": ["automation:aut-1", "file:/x"],
        "automations": [{
            "id": "aut-1", "name": "Resposta da Nora", "on": [{"source": "github", "event": "pr_review"}],
        }],
    }
    stored = json.loads(conn.execute("SELECT data FROM bot_item_events WHERE id = ?", (event["id"],)).fetchone()["data"])
    assert stored == event["data"]
    # no `--on`: no `on`; an automation that is not there is named by its id only
    other = link_event(conn, item, [("automation", "gone-1")], now=3_000)
    assert other["data"]["automations"] == [{"id": "gone-1", "name": None}]
    automation(conn, "aut-2", name="Lembrete")
    third = link_event(conn, item, [("automation", "aut-2")], now=4_000)
    assert third["data"]["automations"] == [{"id": "aut-2", "name": "Lembrete"}]


def _ended(kind="deadline", at=9_000):
    return {"kind": kind, "at": at}


def test_record_wait_ended_no_mail(conn):
    wait = automation(conn)
    open_item, _ = make(conn, title="aberto", links=[("automation", "aut-1")])
    waiting_item, _ = make(conn, title="esperando", status="working", links=[("automation", "aut-1"), ("pr", "o/r#1")])
    _status(conn, waiting_item, "waiting", note="a wait")
    closed_item, _ = make(conn, title="fechado", links=[("automation", "aut-1")])
    _status(conn, closed_item, "done", note="feito")
    unrelated, _ = make(conn, title="outro")
    other_wait, _ = make(conn, title="de outra", links=[("automation", "aut-2")])
    before = {item["uid"]: (item["status"], item["version"]) for item in (open_item, waiting_item, closed_item)}
    with db.transaction(conn):
        ids = store.record_wait_ended(
            conn, wait, ending=_ended("event"), chat_id="chat-7", run_id="run-1", now=9_500
        )
    assert len(ids) == 3
    rows = conn.execute("SELECT * FROM bot_item_events WHERE kind = 'wait_ended' ORDER BY id").fetchall()
    assert [row["id"] for row in rows] == ids
    assert {row["item_uid"] for row in rows} == {open_item["uid"], waiting_item["uid"], closed_item["uid"]}
    for row in rows:
        assert json.loads(row["actor"]) == {"kind": "maestro", "why": "wait"}
        assert row["mail"] is None and row["created_at"] == 9_500
        assert json.loads(row["data"]) == {
            "id": "aut-1", "name": "Resposta da Nora", "ending": {"kind": "event", "at": 9_000},
            "chatId": "chat-7", "runId": "run-1",
        }
    # the status is untouched, the item counts the event
    for item in (open_item, waiting_item, closed_item):
        fresh = store.get_item(conn, item["uid"])
        assert fresh["status"] == before[item["uid"]][0]
        assert fresh["version"] == before[item["uid"]][1] + 1
    assert store.get_item(conn, closed_item["uid"])["status"] == "done"
    assert store.get_item(conn, unrelated["uid"])["version"] == unrelated["version"]
    assert store.get_item(conn, other_wait["uid"])["version"] == other_wait["version"]
    # nothing is owed to any chat
    assert conn.execute("SELECT COUNT(*) FROM bot_item_events WHERE mail IS NOT NULL").fetchone()[0] == 0


def test_record_wait_ended_without_a_run_and_only_once(conn):
    wait = automation(conn, on_rules=[{"source": "github", "event": "pr_merged"}])
    item, _ = make(conn, links=[("automation", "aut-1")])
    with db.transaction(conn):
        first = store.record_wait_ended(conn, wait, ending=_ended("expired"), chat_id=None, run_id=None, now=9_500)
        again = store.record_wait_ended(conn, wait, ending=_ended("cancelled"), chat_id=None, run_id=None, now=9_600)
    assert len(first) == 1 and again == []
    data = json.loads(conn.execute("SELECT data FROM bot_item_events WHERE id = ?", (first[0],)).fetchone()["data"])
    assert data == {
        "id": "aut-1", "name": "Resposta da Nora", "on": [{"source": "github", "event": "pr_merged"}],
        "ending": {"kind": "expired", "at": 9_000},
    }
    assert store.get_item(conn, item["uid"])["version"] == item["version"] + 1
