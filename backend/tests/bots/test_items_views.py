"""The item views: stale rules, groups, dispatch link states, lists, show and the CLI lines."""

import itertools
import re
from types import SimpleNamespace

import pytest

from claudio_maestro import db
from claudio_maestro.bots import items_store as store
from claudio_maestro.bots import items_texts as T
from claudio_maestro.bots import items_views as views
from claudio_maestro.bots import store as bots_store
from claudio_maestro.bots.errors import BotError

DAY = 86_400_000
NOW = 100 * DAY
SOURCE = {"kind": "home", "title": None}
_counter = itertools.count(1)


def bot_actor(bot="bot-a", chat="chat-1"):
    return {"kind": "bot", "botId": bot, "chatId": chat}


def make(conn, *, bot="bot-a", chat="chat-1", title="Item", status="planned", at=NOW, source=SOURCE, **extra):
    with db.transaction(conn):
        item, _ = store.new_item(
            conn, owner_bot_id=bot, chat_id=chat, source=source, title=title, status=status,
            description=extra.get("description"), done_means=extra.get("done_means"),
            links=extra.get("links", []), made_by=extra.get("made_by"), actor=bot_actor(bot, chat), now=at,
        )
    return item


def move(conn, item, to, *, at, note=None, actor=None, question_event=None):
    with db.transaction(conn):
        return store.write_status(
            conn, item, to, actor=actor or bot_actor(), note=note, action=None, mail=False, now=at,
            question_event=question_event,
        )


def comment(conn, item, text, *, at, actor=None, ask=None):
    data = {"text": text}
    if ask is not None:
        data["ask"] = ask
    with db.transaction(conn):
        return store.append_event(
            conn, item, "commented", actor or bot_actor(), data, action=None, mail=False, now=at
        )


def link(conn, item, *refs, at=NOW):
    with db.transaction(conn):
        event = store.append_event(
            conn, item, "linked", bot_actor(), {"links": [f"{k}:{r}" for k, r in refs]},
            action=None, mail=False, now=at,
        )
        store.add_links(conn, item, list(refs), event["id"])


def needs_you(conn, item, *, at, text="Pode seguir?", ask=None):
    event = comment(conn, item, text, at=at, ask=ask)
    move(conn, item, "needs_you", at=at, question_event=event["id"])
    return event


def snooze(conn, item, until):
    conn.execute("UPDATE bot_items SET snoozed_until = ? WHERE uid = ?", (until, item["uid"]))
    item["snoozed_until"] = until


def make_bot(conn, name):
    """A bot row with its hidden `bot` project."""
    number = next(_counter)
    folder = f"/tmp/maestro-bots-views/{number}"
    cursor = conn.execute(
        "INSERT INTO projects (name, path, color, position, created_at, kind)"
        " VALUES (?, ?, '#b3dbf4', 0, 0, 'bot')",
        (name, folder),
    )
    return bots_store.insert_bot(
        conn, name=name, folder=folder, project_id=cursor.lastrowid, mascot="A1",
        color=bots_store.DEFAULT_COLOR, model=None, effort=None, permission_mode=None,
        clock=lambda: 100.0,
    )


def bot_of(period="5", seen=0, bot_id="bot-a", name="Revisor"):
    return SimpleNamespace(id=bot_id, name=name, items_stale=period, items_seen=seen)


# --- Orchestration rows ------------------------------------------------------------------------------


def dispatch(
    conn, did, *, status="dispatched", task="t1", title="Worker", created=100, follow_up_of=None,
    retry_of=None, termination=None, worker=None, failure=None, assignee=None,
):
    conn.execute("INSERT OR IGNORE INTO orch_runs (id, objective, created_at, updated_at) VALUES ('r1', 'o', 0, 0)")
    conn.execute(
        "INSERT OR IGNORE INTO orch_tasks (id, run_id, task_title, spec, status, created_at)"
        " VALUES (?, 'r1', ?, 'spec', 'dispatched', 0)",
        (task, title),
    )
    conn.execute(
        "INSERT INTO orch_dispatches (id, run_id, task_id, status, depth, created_at, dispatched_at,"
        " termination_reason, follow_up_of_dispatch_id, retry_of_dispatch_id, last_failure,"
        " assignee_session_id) VALUES (?, 'r1', ?, ?, 0, ?, ?, ?, ?, ?, ?, ?)",
        (did, task, status, created, created, termination, follow_up_of, retry_of, failure, assignee),
    )
    if worker:
        conn.execute("INSERT INTO orch_workers (dispatch_id, state) VALUES (?, ?)", (did, worker))


def report(conn, did, subject, body="", *, at=1):
    n = next(_counter)
    conn.execute(
        "INSERT INTO orch_messages (id, run_id, from_address, to_address, subject, body, type, created_at)"
        " VALUES (?, 'r1', ?, 'run:r1', ?, ?, 'worker_done', ?)",
        (f"m{n}", f"dispatch:{did}", subject, body, at),
    )


def dispatch_link(item_view, ref):
    return next(link for link in item_view["links"] if link["kind"] == "dispatch" and link["ref"] == ref)


# --- Stale ------------------------------------------------------------------------------------------


def row(status, *, idle_days, snoozed_until=None, now=NOW):
    return {"status": status, "last_activity_at": now - int(idle_days * DAY), "snoozed_until": snoozed_until}


def test_stale_rules():
    stale = lambda item, period="5", live=False: views.is_stale(item, period, now=NOW, live_worker=live)  # noqa: E731
    # Needs you: stale from N days on.
    assert stale(row("needs_you", idle_days=5))
    assert not stale(row("needs_you", idle_days=4.9))
    # In progress and Waiting: only without a live worker.
    assert stale(row("working", idle_days=6))
    assert not stale(row("working", idle_days=6), live=True)
    assert stale(row("waiting", idle_days=5))
    assert not stale(row("waiting", idle_days=5), live=True)
    assert not stale(row("working", idle_days=4))
    # Planned counts three times as long.
    assert not stale(row("planned", idle_days=14))
    assert stale(row("planned", idle_days=15))
    assert not stale(row("planned", idle_days=20), period="14")
    assert stale(row("planned", idle_days=42), period="14")
    # A snoozed item is never stale; one whose snooze is over counts from the wake time.
    assert not stale(row("needs_you", idle_days=30, snoozed_until=NOW + DAY))
    assert not stale(row("needs_you", idle_days=30, snoozed_until=NOW - DAY))
    assert stale(row("needs_you", idle_days=30, snoozed_until=NOW - 6 * DAY))
    # `never` (and no setting), and closed items.
    assert not stale(row("needs_you", idle_days=900), period="never")
    assert not stale(row("needs_you", idle_days=900), period=None)
    assert not stale(row("done", idle_days=900))
    assert not stale(row("canceled", idle_days=900))
    # The periods the setting allows, as text or as a number.
    assert stale(row("needs_you", idle_days=3), period="3")
    assert stale(row("needs_you", idle_days=7), period=7)
    assert not stale(row("needs_you", idle_days=6), period="7")
    # Unreadable setting falls back to the default of 5 days.
    assert stale(row("needs_you", idle_days=5), period="soon")


# --- The view of one item -----------------------------------------------------------------------------


def test_item_view_shape_and_wire_status(conn):
    item = make(conn, title="Revisar", description="d", done_means="m", status="working")
    view = views.item_view(conn, item, now=NOW)
    assert view["uid"] == item["uid"] and view["number"] == item["number"]
    assert view["status"] == "in_progress"
    assert view["owner"] == {"botId": "bot-a", "name": None}
    assert view["title"] == "Revisar" and view["description"] == "d" and view["doneMeans"] == "m"
    assert view["question"] is None and view["wait"] is None and view["links"] == []
    assert view["madeBy"] is None and view["closeNote"] is None
    assert view["version"] == item["version"]
    assert view["lastEventId"] == f"e{item['last_event_id']}"
    assert view["othersLastEventId"] == f"e{item['others_last_event_id']}"
    assert view["snoozedUntil"] is None and view["snoozed"] is False
    assert (view["lastActivityAt"], view["createdAt"], view["updatedAt"], view["closedAt"]) == (NOW, NOW, NOW, None)
    other = make(conn, status="planned")
    needs = needs_you(conn, other, at=NOW + 1)
    assert views.item_view(conn, other, now=NOW)["status"] == "needs_you"
    assert views.item_view(conn, other, now=NOW)["question"]["eventId"] == f"e{needs['id']}"


def test_item_view_owner_made_by_and_chat(conn):
    bot = make_bot(conn, "Revisor")
    maker = make_bot(conn, "Criador")
    conn.execute("INSERT INTO projects (name, path, color, position, created_at) VALUES ('p', '/tmp/p', 'c', 0, 0)")
    project_id = conn.execute("SELECT id FROM projects WHERE path = '/tmp/p'").fetchone()[0]
    conn.execute(
        "INSERT INTO sessions (session_id, project_id, cwd, title, created_at, last_activity_at)"
        " VALUES ('sess-1', ?, '/tmp/p', 'Conversa de revisão', 0, 0)",
        (project_id,),
    )
    chat_item = make(conn, bot=bot.id, chat="sess-1", source={"kind": "chat", "title": "velho"},
                     made_by={"botId": maker.id, "chatId": "c9"})
    view = views.item_view(conn, chat_item, now=NOW)
    assert view["owner"] == {"botId": bot.id, "name": "Revisor"}
    assert view["madeBy"] == {"botId": maker.id, "name": "Criador", "chatId": "c9"}
    assert view["chat"] == {"id": "sess-1", "kind": "chat", "title": "Conversa de revisão"}
    home = make(conn, bot=bot.id, chat="sess-1", source={"kind": "home", "title": None})
    assert views.item_view(conn, home, now=NOW)["chat"] == {"id": "sess-1", "kind": "home", "title": None}
    gone = make(conn, bot=bot.id, chat="sess-deleted", source={"kind": "chat", "title": "Apagada"})
    assert views.item_view(conn, gone, now=NOW)["chat"] == {
        "id": "sess-deleted", "kind": "chat", "title": "Apagada", "gone": True,
    }


def test_item_view_of_an_earlier_home_chat_has_no_kickoff_title(conn):
    from claudio_maestro.bots import texts

    bot = make_bot(conn, "Revisor")
    conn.execute("INSERT INTO projects (name, path, color, position, created_at) VALUES ('p', '/tmp/p', 'c', 0, 0)")
    project_id = conn.execute("SELECT id FROM projects WHERE path = '/tmp/p'").fetchone()[0]
    conn.execute(
        "INSERT INTO sessions (session_id, project_id, cwd, title, created_at, last_activity_at)"
        " VALUES ('sess-old', ?, '/tmp/p', ?, 0, 0)",
        (project_id, texts.KICKOFF),
    )
    item = make(conn, bot=bot.id, chat="sess-old", source={"kind": "chat", "title": None})
    # An earlier Home Chat is an ordinary chat with no title of its own, never the kickoff text.
    assert views.item_view(conn, item, now=NOW)["chat"] == {"id": "sess-old", "kind": "chat", "title": None}


def test_item_view_question_wait_close_note_and_snooze(conn):
    ask = {"context": "ctx", "questions": [{"prompt": "Qual?", "options": [{"label": "A"}, {"label": "B"}]}]}
    item = make(conn, status="working")
    event = needs_you(conn, item, at=NOW + 10, text="ctx\n\nQual?\n   - A\n   - B", ask=ask)
    view = views.item_view(conn, item, now=NOW + 20)
    assert view["question"] == {
        "eventId": f"e{event['id']}", "text": "ctx\n\nQual?\n   - A\n   - B", "gist": "ctx",
        "decisions": ask["questions"], "open": [0],
    }
    plain = make(conn, status="working")
    plain_event = needs_you(conn, plain, at=NOW + 10, text="\n  Olhe isto\nlinha 2")
    question = views.item_view(conn, plain, now=NOW + 20)["question"]
    assert question["gist"] == "Olhe isto" and "decisions" not in question
    assert question["eventId"] == f"e{plain_event['id']}"
    # Waiting: the note of the wait event and when it was written.
    waiting = make(conn, status="working")
    move(conn, waiting, "waiting", at=NOW + 30, note="o deploy")
    assert views.item_view(conn, waiting, now=NOW + 40)["wait"] == {"text": "o deploy", "at": NOW + 30}
    # Closed: the close note.
    move(conn, waiting, "done", at=NOW + 50, note="entregue")
    closed = views.item_view(conn, waiting, now=NOW + 60)
    assert closed["closeNote"] == "entregue" and closed["wait"] is None and closed["closedAt"] == NOW + 50
    # Snoozed is derived from `now`.
    snooze(conn, plain, NOW + 100)
    assert views.item_view(conn, plain, now=NOW + 20)["snoozed"] is True
    assert views.item_view(conn, plain, now=NOW + 200)["snoozed"] is False
    assert views.item_view(conn, plain, now=NOW + 200)["snoozedUntil"] == NOW + 100


def test_full_view_question_open(conn):
    ask = {"questions": [
        {"prompt": "Qual banco?", "options": [{"label": "A"}, {"label": "B"}]},
        {"prompt": "Qual cor?", "options": [{"label": "Azul"}, {"label": "Verde"}]},
        {"prompt": "Qual dia?", "options": [{"label": "Hoje"}, {"label": "Amanhã"}]},
    ]}
    item = make(conn, status="working")
    needs_you(conn, item, at=NOW + 10, text="Três decisões", ask=ask)
    assert views.item_view(conn, item, now=NOW + 20)["question"]["open"] == [0, 1, 2]
    comment(conn, item, "Qual banco? → B", at=NOW + 30, actor={"kind": "owner"})
    assert views.item_view(conn, item, now=NOW + 40)["question"]["open"] == [1, 2]
    # A new question: every decision is open again.
    again = {"questions": [{"prompt": "Outra?", "options": [{"label": "X"}, {"label": "Y"}]}]}
    needs_you(conn, item, at=NOW + 50, text="Nova", ask=again)
    assert views.item_view(conn, item, now=NOW + 60)["question"]["open"] == [0]
    # Every decision answered by a comment, the item still in Needs you: none open.
    answered = make(conn, status="working")
    needs_you(conn, answered, at=NOW + 10, text="Três decisões", ask=ask)
    for at, line in enumerate(("Qual banco? → A", "Qual cor? → Verde", "Qual dia? → Hoje")):
        comment(conn, answered, line, at=NOW + 20 + at, actor={"kind": "owner"})
    assert answered["status"] == "needs_you"
    view = views.item_view(conn, answered, now=NOW + 40)
    assert view["status"] == "needs_you" and view["question"]["open"] == []
    # A question with no ask has none open.
    plain = make(conn, status="working")
    needs_you(conn, plain, at=NOW + 10, text="Olhe isto")
    assert views.item_view(conn, plain, now=NOW + 20)["question"]["open"] == []


def test_full_view_question_open_matches_the_backend_over_every_event(conn):
    """`open` is worked out over all the item's events, as `owner_comment` does: a line that names an
    earlier question is never taken by order for the new ask."""
    old = {"questions": [{"prompt": "Qual banco?", "options": [{"label": "A"}, {"label": "B"}]}]}
    new = {"questions": [
        {"prompt": "Qual cor?", "options": [{"label": "Azul"}, {"label": "Verde"}]},
        {"prompt": "Qual dia?", "options": [{"label": "Hoje"}, {"label": "Amanhã"}]},
    ]}
    item = make(conn, status="working")
    needs_you(conn, item, at=NOW + 10, text="Antiga", ask=old)
    comment(conn, item, "Qual banco? → A", at=NOW + 20, actor={"kind": "owner"})
    needs_you(conn, item, at=NOW + 30, text="Nova", ask=new)
    comment(conn, item, "Qual banco? → x", at=NOW + 40, actor={"kind": "owner"})
    events = store.get_events(conn, item["uid"])
    expected = store.open_ask(events)["open"]
    assert expected == [0, 1]
    assert views.item_view(conn, item, now=NOW + 50)["question"]["open"] == expected


def test_summary_view_has_no_open(conn):
    ask = {"questions": [{"prompt": "Qual?", "options": [{"label": "A"}, {"label": "B"}]}]}
    owner = make_bot(conn, "Revisor")
    item = make(conn, bot=owner.id, status="working")
    needs_you(conn, item, at=NOW + 10, text="ctx", ask=ask)
    grouped = views.groups(conn, bot_of(bot_id=owner.id), now=NOW + 20)
    [summary] = grouped["needs_you"]["items"]
    assert summary["question"]["eventId"] and "open" not in summary["question"]
    [inbox] = views.needs_you_inbox(conn, now=NOW + 20)
    assert "open" not in inbox["question"]
    [listed] = views.list_items(
        conn, bot=bot_of(bot_id=owner.id), chat_id=None, statuses=["needs_you"], all=False, link=None, limit=None,
        cursor=None, now=NOW + 20,
    )["items"]
    assert "open" not in listed["question"]


def test_non_dispatch_links_in_the_view(conn):
    item = make(conn)
    link(conn, item, ("pr", "o/r#7"), ("url", "https://example.com/a"), ("file", "/tmp/log.txt"))
    kinds = {(entry["kind"], entry["ref"]) for entry in views.item_view(conn, item, now=NOW)["links"]}
    assert kinds == {("pr", "o/r#7"), ("url", "https://example.com/a"), ("file", "/tmp/log.txt")}


# --- Dispatch links -------------------------------------------------------------------------------------


def test_dispatch_link_states(conn):
    dispatch(conn, "d-work", status="dispatched", worker="ready", title="Em curso")
    dispatch(conn, "d-pend", status="pending", task="t2", worker="starting")
    dispatch(conn, "d-ok", status="completed", task="t3", worker="succeeded", title="Pronto")
    dispatch(conn, "d-bad", status="failed", task="t4", failure="quebrou")
    dispatch(conn, "d-break", status="circuit_broken", task="t5")
    dispatch(conn, "d-stop", status="failed", task="t6", termination="operator_close", worker="stopped")
    dispatch(conn, "d-stopw", status="dispatched", task="t7", worker="stopped")
    report(conn, "d-ok", "feito", "tudo certo", at=5)
    report(conn, "d-ok", "feito de novo", "corrigido", at=9)
    item = make(conn)
    refs = ["d-work", "d-pend", "d-ok", "d-bad", "d-break", "d-stop", "d-stopw", "d-ghost"]
    link(conn, item, *[("dispatch", ref) for ref in refs])
    view = views.item_view(conn, item, now=NOW)
    states = {ref: dispatch_link(view, ref)["state"] for ref in refs}
    assert states == {
        "d-work": "working", "d-pend": "working", "d-ok": "completed", "d-bad": "failed",
        "d-break": "failed", "d-stop": "stopped", "d-stopw": "stopped", "d-ghost": "missing",
    }
    ok = dispatch_link(view, "d-ok")
    assert ok["title"] == "Pronto" and ok["latest"] is None
    assert ok["report"] == {"subject": "feito de novo", "body": "corrigido"}
    assert dispatch_link(view, "d-work")["report"] is None
    assert dispatch_link(view, "d-bad")["reason"] == "quebrou"
    assert dispatch_link(view, "d-stop")["reason"] == "operator_close"
    ghost = dispatch_link(view, "d-ghost")
    assert ghost["title"] is None and ghost["report"] is None and ghost["latest"] is None


def test_dispatch_link_state_one_per_chain(conn):
    dispatch(conn, "d1", status="completed", created=100, title="Primeiro")
    dispatch(conn, "d2", status="completed", task="t2", created=200, follow_up_of="d1", title="Segundo")
    dispatch(conn, "d3", status="dispatched", task="t3", created=300, follow_up_of="d2", title="Terceiro")
    dispatch(conn, "d9", status="completed", task="t9", created=150, title="Outra cadeia")
    report(conn, "d1", "r1")
    report(conn, "d3", "r3", "corpo 3")
    item = make(conn)
    link(conn, item, ("dispatch", "d1"), ("dispatch", "d2"), ("dispatch", "d3"), ("dispatch", "d9"))
    view = views.item_view(conn, item, now=NOW)
    dispatches = [entry for entry in view["links"] if entry["kind"] == "dispatch"]
    assert [entry["ref"] for entry in dispatches] == ["d1", "d9"]
    chain = dispatches[0]
    assert chain["latest"] == "d3" and chain["state"] == "working" and chain["title"] == "Terceiro"
    assert chain["report"] == {"subject": "r3", "body": "corpo 3"}
    assert dispatches[1]["latest"] is None and dispatches[1]["state"] == "completed"
    # Linking only a later step shows the same chain, once.
    other = make(conn)
    link(conn, other, ("dispatch", "d2"))
    only = dispatch_link(views.item_view(conn, other, now=NOW), "d2")
    assert only["latest"] == "d3" and only["state"] == "working"


def test_dispatch_chain_follows_retries_and_takes_the_newest(conn):
    dispatch(conn, "a", status="failed", created=100)
    dispatch(conn, "b", status="completed", task="t1", created=200, retry_of="a")
    item = make(conn)
    link(conn, item, ("dispatch", "a"))
    only = dispatch_link(views.item_view(conn, item, now=NOW), "a")
    assert only["latest"] == "b" and only["state"] == "completed"


def session_row(conn, session_id):
    conn.execute("INSERT OR IGNORE INTO projects (name, path, color, position, created_at) VALUES ('p', '/tmp/p', 'c', 0, 0)")
    project_id = conn.execute("SELECT id FROM projects WHERE path = '/tmp/p'").fetchone()[0]
    conn.execute(
        "INSERT INTO sessions (session_id, project_id, cwd, title, created_at, last_activity_at)"
        " VALUES (?, ?, '/tmp/p', 'Worker', 0, 0)",
        (session_id, project_id),
    )


def test_dispatch_link_has_session_id(conn):
    session_row(conn, "sess-w1")
    session_row(conn, "sess-w2")
    # The newest of the chain gives the session; the first one's own is not the worker shown.
    dispatch(conn, "d1", status="completed", created=100, assignee="sess-w1")
    dispatch(conn, "d2", status="dispatched", task="t2", created=200, follow_up_of="d1", worker="ready", assignee="sess-w2")
    dispatch(conn, "d-solo", status="dispatched", task="t3", worker="ready", assignee="sess-w1")
    dispatch(conn, "d-none", status="pending", task="t4")
    item = make(conn)
    link(conn, item, ("dispatch", "d1"), ("dispatch", "d-solo"), ("dispatch", "d-none"), ("dispatch", "d-ghost"))
    view = views.item_view(conn, item, now=NOW)
    assert dispatch_link(view, "d1")["sessionId"] == "sess-w2"
    assert dispatch_link(view, "d-solo")["sessionId"] == "sess-w1"
    assert dispatch_link(view, "d-none")["sessionId"] is None
    assert dispatch_link(view, "d-ghost")["sessionId"] is None  # missing
    # The summary views of the groups carry it too.
    bot = bot_of()
    grouped = views.groups(conn, bot, now=NOW)
    entry = next(link for g in grouped.values() for i in g["items"] for link in i["links"] if link["ref"] == "d-solo")
    assert entry["sessionId"] == "sess-w1"
    # Unreadable orchestration: unknown, no session.
    conn.execute("DROP TABLE orch_chat_sends")
    conn.execute("DROP TABLE orch_messages")
    unknown = dispatch_link(views.item_view(conn, item, now=NOW), "d1")
    assert unknown["state"] == "unknown" and unknown["sessionId"] is None


def test_dispatch_state_unknown_when_orchestration_is_unreadable(conn):
    dispatch(conn, "d1", status="completed")
    item = make(conn)
    link(conn, item, ("dispatch", "d1"), ("pr", "o/r#1"))
    conn.execute("DROP TABLE orch_chat_sends")
    conn.execute("DROP TABLE orch_messages")
    view = views.item_view(conn, item, now=NOW)
    entry = dispatch_link(view, "d1")
    assert entry["state"] == "unknown" and entry["title"] is None and entry["report"] is None
    assert any(link["kind"] == "pr" for link in view["links"])


# --- Groups -----------------------------------------------------------------------------------------------


def test_group_order_and_unseen(conn):
    a = make(conn, title="a", status="working", at=NOW - 3 * DAY)
    b = make(conn, title="b", status="working", at=NOW - 2 * DAY)
    c = make(conn, title="c", status="working", at=NOW - 2 * DAY)  # same activity as b: higher number first
    d = make(conn, title="d", status="working", at=NOW - DAY)
    # `a` was changed by someone else after the owner last looked; `d` only by the owner.
    comment(conn, a, "oi", at=NOW - 3 * DAY + 5)
    conn.execute("UPDATE bot_items SET others_last_event_id = 0 WHERE uid = ?", (d["uid"],))
    seen = max(b["others_last_event_id"], c["others_last_event_id"], d["others_last_event_id"])
    result = views.groups(conn, bot_of(seen=seen), now=NOW)
    assert [v["title"] for v in result["working"]["items"]] == ["a", "d", "c", "b"]
    assert result["working"]["count"] == 4
    # Everything seen: the latest activity first, then the highest number.
    far = views.groups(conn, bot_of(seen=10_000), now=NOW)
    assert [v["title"] for v in far["working"]["items"]] == ["d", "c", "b", "a"]


def test_groups_cover_every_group_in_order(conn):
    needs = make(conn, title="needs", status="working", at=NOW - DAY)
    needs_you(conn, needs, at=NOW - DAY)
    make(conn, title="work", status="working", at=NOW - DAY)
    wait = make(conn, title="wait", status="working", at=NOW - DAY)
    move(conn, wait, "waiting", at=NOW - DAY, note="ci")
    make(conn, title="plan", status="planned", at=NOW - DAY)
    nap = make(conn, title="nap", status="working", at=NOW - DAY)
    snooze(conn, nap, NOW + DAY)
    make(conn, title="old", status="working", at=NOW - 9 * DAY)
    done = make(conn, title="done", status="working", at=NOW - DAY)
    move(conn, done, "done", at=NOW - DAY, note="ok")
    make(conn, title="elsewhere", bot="bot-b", status="working", at=NOW - DAY)
    result = views.groups(conn, bot_of(seen=10_000), now=NOW)
    assert list(result) == ["needs_you", "working", "waiting", "planned", "snoozed", "stale", "closed"]
    titles = {gid: [v["title"] for v in group["items"]] for gid, group in result.items()}
    assert titles == {
        "needs_you": ["needs"], "working": ["work"], "waiting": ["wait"], "planned": ["plan"],
        "snoozed": ["nap"], "stale": ["old"], "closed": ["done"],
    }
    assert {gid: group["count"] for gid, group in result.items()} == {gid: 1 for gid in titles}


def test_groups_needs_you_oldest_first_and_snoozed_by_wake_time(conn):
    first = make(conn, title="first", status="working", at=NOW - 3 * DAY)
    needs_you(conn, first, at=NOW - 3 * DAY)
    second = make(conn, title="second", status="working", at=NOW - 2 * DAY)
    needs_you(conn, second, at=NOW - 2 * DAY)
    third = make(conn, title="third", status="working", at=NOW - DAY)
    needs_you(conn, third, at=NOW - DAY)
    for name, wake in [("late", NOW + 3 * DAY), ("soon", NOW + DAY), ("mid", NOW + 2 * DAY)]:
        snooze(conn, make(conn, title=name, status="working"), wake)
    result = views.groups(conn, bot_of(seen=10_000), now=NOW)
    assert [v["title"] for v in result["needs_you"]["items"]] == ["first", "second", "third"]
    assert [v["title"] for v in result["snoozed"]["items"]] == ["soon", "mid", "late"]


def test_groups_stale_uses_the_bot_period_and_live_workers(conn):
    old = NOW - 8 * DAY
    live = make(conn, title="live", status="working", at=old)
    dead = make(conn, title="dead", status="working", at=old)
    gone = make(conn, title="gone", status="working", at=old)
    dispatch(conn, "w1", status="dispatched", worker="ready")
    dispatch(conn, "w2", status="completed", task="t2", worker="succeeded")
    link(conn, live, ("dispatch", "w1"), at=old)
    link(conn, dead, ("dispatch", "w2"), at=old)
    link(conn, gone, ("dispatch", "w-ghost"), at=old)
    conn.execute("UPDATE bot_items SET last_activity_at = ?", (old,))
    result = views.groups(conn, bot_of(period="5", seen=10_000), now=NOW)
    assert [v["title"] for v in result["working"]["items"]] == ["live"]
    assert sorted(v["title"] for v in result["stale"]["items"]) == ["dead", "gone"]
    # A longer period keeps them all in progress; `never` too.
    assert views.groups(conn, bot_of(period="14", seen=10_000), now=NOW)["stale"]["count"] == 0
    assert views.groups(conn, bot_of(period="never", seen=10_000), now=NOW)["stale"]["count"] == 0
    # An unreadable orchestration reads `unknown`, which counts as a live worker.
    conn.execute("DROP TABLE orch_chat_sends")
    conn.execute("DROP TABLE orch_messages")
    unknown = views.groups(conn, bot_of(period="5", seen=10_000), now=NOW)
    assert unknown["stale"]["count"] == 0 and unknown["working"]["count"] == 3


def test_groups_cap_the_closed_page_but_count_all(conn):
    for index in range(60):
        item = make(conn, title=f"c{index}", status="working", at=NOW - 60 * DAY + index)
        move(conn, item, "done", at=NOW - 60 * DAY + index, note=None)
    result = views.groups(conn, bot_of(seen=10_000), now=NOW)
    assert result["closed"]["count"] == 60
    assert len(result["closed"]["items"]) == 50
    assert result["closed"]["items"][0]["title"] == "c59"
    everything = views.groups(conn, bot_of(seen=10_000), now=NOW, closed_limit=None)
    assert len(everything["closed"]["items"]) == 60


# --- Needs you across bots ------------------------------------------------------------------------------


def test_needs_you_inbox_skips_stale_and_snoozed(conn):
    bot_a = make_bot(conn, "Alfa").id
    bot_b = make_bot(conn, "Beta").id
    fresh = make(conn, title="fresh", bot=bot_a, status="working", at=NOW - DAY)
    needs_you(conn, fresh, at=NOW - DAY)
    other = make(conn, title="other", bot=bot_b, chat="chat-9", status="working", at=NOW - 2 * DAY)
    needs_you(conn, other, at=NOW - 2 * DAY)
    stale = make(conn, title="stale", bot=bot_a, status="working", at=NOW - 9 * DAY)
    needs_you(conn, stale, at=NOW - 9 * DAY)
    asleep = make(conn, title="asleep", bot=bot_a, status="working", at=NOW - DAY)
    needs_you(conn, asleep, at=NOW - DAY)
    snooze(conn, asleep, NOW + DAY)
    make(conn, title="working", bot=bot_a, status="working", at=NOW - DAY)
    inbox = views.needs_you_inbox(conn, now=NOW)
    assert [v["title"] for v in inbox] == ["other", "fresh"]
    assert [v["owner"]["botId"] for v in inbox] == [bot_b, bot_a]


def test_needs_you_inbox_skips_the_items_of_a_deleted_bot(conn):
    """As in the Orca (`botItemsNeedingOwnerByBot` skips unknown bots): nobody is left to answer."""
    kept = make_bot(conn, "Alfa").id
    here = make(conn, title="here", bot=kept, status="working", at=NOW - DAY)
    needs_you(conn, here, at=NOW - DAY)
    gone = make(conn, title="gone", bot="bot-deleted", status="working", at=NOW - 2 * DAY)
    needs_you(conn, gone, at=NOW - 2 * DAY)
    assert [v["title"] for v in views.needs_you_inbox(conn, now=NOW)] == ["here"]


def test_needs_you_inbox_uses_each_bots_period(conn):
    strict = make_bot(conn, "Rigido")
    lax = make_bot(conn, "Folgado")
    conn.execute("UPDATE bots SET items_stale = '3' WHERE id = ?", (strict.id,))
    conn.execute("UPDATE bots SET items_stale = 'never' WHERE id = ?", (lax.id,))
    a = make(conn, title="strict", bot=strict.id, status="working", at=NOW - 4 * DAY)
    needs_you(conn, a, at=NOW - 4 * DAY)
    b = make(conn, title="lax", bot=lax.id, status="working", at=NOW - 40 * DAY)
    needs_you(conn, b, at=NOW - 40 * DAY)
    assert [v["title"] for v in views.needs_you_inbox(conn, now=NOW)] == ["lax"]


# --- Lists ----------------------------------------------------------------------------------------------


def test_list_items_default_open_all_and_statuses(conn):
    open_item = make(conn, title="open", status="working", at=NOW - 3)
    done = make(conn, title="done", status="working", at=NOW - 2)
    move(conn, done, "done", at=NOW - 2, note="ok")
    cancel = make(conn, title="canceled", status="planned", at=NOW - 1)
    move(conn, cancel, "canceled", at=NOW - 1, note="não")
    make(conn, title="other bot", bot="bot-b", at=NOW)
    bot = bot_of()
    titles = lambda result: [v["title"] for v in result["items"]]  # noqa: E731
    default = views.list_items(conn, bot=bot, chat_id=None, statuses=None, all=False, link=None, limit=None, cursor=None)
    assert titles(default) == ["open"] and default["next_cursor"] is None
    everything = views.list_items(conn, bot=bot, chat_id=None, statuses=None, all=True, link=None, limit=None, cursor=None)
    assert titles(everything) == ["canceled", "done", "open"]
    picked = views.list_items(conn, bot=bot, chat_id=None, statuses=["done"], all=False, link=None, limit=None, cursor=None)
    assert titles(picked) == ["done"]
    # `--status` wins over `--all`, and accepts the words of the flag.
    wins = views.list_items(conn, bot=bot, chat_id=None, statuses=["in-progress", "canceled"], all=True, link=None, limit=None, cursor=None)
    assert titles(wins) == ["canceled", "open"]
    assert open_item["number"] > 0
    with pytest.raises(BotError) as info:
        views.list_items(conn, bot=bot, chat_id=None, statuses=["nope"], all=False, link=None, limit=None, cursor=None)
    assert info.value.message == T.STATUS_FLAG
    # Summaries leave out the long fields.
    assert default["items"][0]["description"] is None and default["items"][0]["closeNote"] is None


def test_list_items_filters_by_chat_and_link(conn):
    a = make(conn, title="a", chat="chat-1", at=NOW - 2)
    b = make(conn, title="b", chat="chat-2", at=NOW - 1)
    link(conn, a, ("pr", "o/r#7"), ("dispatch", "d1"))
    link(conn, b, ("url", "https://example.com/x"), ("file", "/tmp/a.txt"))
    bot = bot_of()

    def listed(**kwargs):
        params = dict(bot=bot, chat_id=None, statuses=None, all=False, link=None, limit=None, cursor=None)
        return [v["title"] for v in views.list_items(conn, **{**params, **kwargs})["items"]]

    assert listed(chat_id="chat-2") == ["b"]
    assert listed(chat_id="chat:chat-2") == ["b"]
    assert listed(link="pr:o/r#7") == ["a"]
    assert listed(link="https://github.com/o/r/pull/7") == ["a"]
    assert listed(link="https://example.com/x") == ["b"]
    assert listed(link="/tmp/a.txt") == ["b"]
    assert listed(link="dispatch:d1") == ["a"]
    assert listed(link="pr:o/r#8") == []
    assert listed(chat_id="chat-1", link="pr:o/r#7") == ["a"]
    assert listed(chat_id="chat-2", link="pr:o/r#7") == []


def test_list_cursor_pages(conn):
    made = [make(conn, title=f"i{n}", status="working", at=NOW + n // 2) for n in range(7)]
    bot = bot_of()

    def page(limit, cursor=None):
        return views.list_items(conn, bot=bot, chat_id=None, statuses=None, all=False, link=None, limit=limit, cursor=cursor)

    first = page(3)
    assert [v["title"] for v in first["items"]] == ["i6", "i5", "i4"]
    # Newest activity first, then the highest number; the cursor is `<lastActivityAt>:<number>`.
    assert first["next_cursor"] == f"{NOW + 2}:{made[4]['number']}"
    second = page(3, first["next_cursor"])
    assert [v["title"] for v in second["items"]] == ["i3", "i2", "i1"]
    third = page(3, second["next_cursor"])
    assert [v["title"] for v in third["items"]] == ["i0"] and third["next_cursor"] is None
    exact = page(7)
    assert len(exact["items"]) == 7 and exact["next_cursor"] is None
    # The default page is 50 and the most is 100.
    for n in range(7, 120):
        make(conn, title=f"i{n}", status="working", at=NOW + n)
    assert len(page(None)["items"]) == 50
    assert len(page(500)["items"]) == 100
    assert len(page(0)["items"]) == 1
    with pytest.raises(BotError) as info:
        page(3, "abc")
    assert info.value.code == "invalid_argument" and info.value.message == T.CURSOR_INVALID


# --- Show -----------------------------------------------------------------------------------------------


def test_show_after_pages_the_events(conn):
    item = make(conn, title="Mostrar", status="working")
    events = [comment(conn, item, f"c{n}", at=NOW + n) for n in range(60)]
    shown = views.show(conn, item["number"], after=None)
    assert shown["item"]["title"] == "Mostrar" and shown["item"]["description"] is None
    assert len(shown["events"]) == 50
    assert shown["events"][0]["kind"] == "made"
    assert shown["more_after"] == shown["events"][-1]["id"]
    assert shown["events"][-1]["id"] == f"e{events[48]['id']}"
    nxt = views.show(conn, str(item["number"]), after=events[48]["id"])
    assert [e["data"]["text"] for e in nxt["events"]] == [f"c{n}" for n in range(49, 60)]
    assert nxt["more_after"] is None
    assert views.show(conn, item["uid"], after=events[59]["id"])["events"] == []
    first = shown["events"][1]
    assert first["actor"] == bot_actor() and first["data"] == {"text": "c0"} and first["at"] == NOW
    with pytest.raises(BotError) as info:
        views.show(conn, 999, after=None)
    assert info.value.code == "not_found" and info.value.message == T.ITEM_NOT_FOUND.format(n=999)


# --- The CLI lines --------------------------------------------------------------------------------------


def test_format_write(conn):
    item = make(conn, title="  Revisar\n o PR ", status="working")
    result = store.WriteResult(item=item, events=[])
    assert views.format_write(result, "Revisor", "Home Chat") == "item 1 · In progress · Revisar o PR · Home Chat"
    unchanged = store.WriteResult(item=item, events=[], unchanged=True)
    assert views.format_write(unchanged, "Revisor", "Home Chat").endswith(" · Home Chat · nada mudou")
    other = make(conn, title="Para outro", made_by={"botId": "bot-z", "chatId": "c"})
    text = views.format_write(store.WriteResult(item=other, events=[]), "Revisor", 'chat:c1 "Conversa"')
    assert text == f'item {other["number"]} · Planned · para Revisor · Para outro · chat:c1 "Conversa"'
    # A maker that is the owner itself is not "para".
    same = make(conn, title="Meu", made_by={"botId": "bot-a", "chatId": "c"})
    assert "para" not in views.format_write(store.WriteResult(item=same, events=[]), "Revisor", "Home Chat")
    tipped = store.WriteResult(item=item, events=[], tip="no_question")
    lines = views.format_write(tipped, "Revisor", "Home Chat").split("\n")
    assert lines[1] == T.CLI_TIP.format(tip=T.CLI_TIPS["no_question"])


def test_chat_label():
    assert views.chat_label({"id": "c", "kind": "home", "title": None}) == T.CLI_HOME_CHAT
    assert views.chat_label({"id": "c", "kind": "chat", "title": "Conversa"}) == T.CLI_CHAT.format(id="c", title="Conversa")
    assert views.chat_label({"id": "c", "kind": "chat", "title": None}) == "chat:c"


def test_format_list(conn):
    item = make(conn, title="Revisar", status="working", at=NOW - 3 * 3_600_000)
    dispatch(conn, "w1", worker="ready")
    link(conn, item, ("dispatch", "w1"), ("pr", "o/r#41"), ("pr", "o/r#42"), at=NOW - 3 * 3_600_000)
    other = make(conn, title="Perguntar", status="working", at=NOW - 30 * 60_000)
    needs_you(conn, other, at=NOW - 30 * 60_000, text="Pode seguir?\nmais")
    wait = make(conn, title="Esperar", status="working", at=NOW - 2 * DAY)
    move(conn, wait, "waiting", at=NOW - 2 * DAY, note="o deploy")
    nap = make(conn, title="Dormir", status="planned", at=NOW - DAY)
    snooze(conn, nap, NOW + DAY)
    result = views.list_items(conn, bot=bot_of(), chat_id=None, statuses=None, all=False, link=None, limit=None, cursor=None)
    lines = views.format_list(result, "Revisor", now=NOW).split("\n")
    by_title = {re.search(r"^\d+  \S+(?: \S+)?  (\S+)", line).group(1): line for line in lines}
    assert by_title["Revisar"] == "1  In progress  Revisar · 1 workers · #41 · #42  Home Chat  3h"
    assert by_title["Perguntar"].endswith("  Home Chat  30m pergunta: Pode seguir?")
    assert " Needs you  " in by_title["Perguntar"]
    assert by_title["Esperar"].endswith("  Home Chat  2d espera: o deploy")
    assert by_title["Dormir"].endswith(f"  Home Chat  24h adiado até {views.local_time(NOW + DAY)}")
    assert len(lines) == 4
    empty = {"items": [], "next_cursor": None}
    assert views.format_list(empty, "Revisor", now=NOW) == T.CLI_LIST_EMPTY.format(bot="Revisor")
    paged = {"items": result["items"][:1], "next_cursor": "12:3"}
    assert views.format_list(paged, "Revisor", now=NOW).split("\n")[-1] == T.CLI_MORE_CURSOR.format(c="12:3")


def test_format_show(conn):
    ask = {"questions": [{"prompt": "Qual?", "options": [{"label": "A"}]}]}
    item = make(conn, title="Mostrar", status="working", description="Corpo da descrição", done_means="PR aberto")
    dispatch(conn, "w1", status="completed", worker="succeeded", title="Faz tudo")
    dispatch(conn, "w2", status="dispatched", task="t2", created=200, follow_up_of="w1", worker="ready", title="Faz tudo")
    report(conn, "w2", "andando", "corpo")
    link(conn, item, ("dispatch", "w1"), ("pr", "o/r#7"), ("url", "https://example.com/a"), ("file", "/tmp/a"))
    comment(conn, item, "Olá\nem duas linhas", at=NOW + 1)
    comment(conn, item, "Dono fala", at=NOW + 2, actor={"kind": "owner"})
    needs_you(conn, item, at=NOW + 3, text="Qual?\n   - A", ask=ask)
    move(conn, item, "working", at=NOW + 4, actor={"kind": "owner"})
    snooze(conn, item, NOW + DAY)
    move(conn, item, "done", at=NOW + 5, note="entregue", actor={"kind": "maestro", "why": "x"})
    item = store.get_item(conn, item["uid"])
    shown = views.show(conn, item["number"], after=None)
    text = views.format_show(shown, now=NOW + 10)
    lines = text.split("\n")
    assert lines[0] == f"item {item['number']} · Done · Mostrar · Home Chat · dono bot-a"
    assert lines[1] == f"Version: {item['version']}"
    assert lines[2] == f"Link as: [Mostrar](item:{item['number']})"
    assert "Corpo da descrição" in lines and "Done means: PR aberto" in lines
    assert "Fechado: entregue" in lines
    assert not any(line.startswith("Adiado pelo seu dono") for line in lines)
    at = lines.index("  dispatch:w1 (agora w2) · Faz tudo · working")
    assert lines[at + 1] == "    relato: andando"
    assert "  pr:o/r#7" in lines and "  url:https://example.com/a" in lines and "  file:/tmp/a" in lines
    blank = lines.index("")
    events = lines[blank + 1:]
    assert events[0].startswith("e") and events[0].split("  ", 1)[1] == 'criou "Mostrar"'
    assert "Olá\nem duas linhas" in text
    assert any(line.split("  ", 1)[1] == "Dono: Dono fala" for line in events if "  " in line)
    assert any(line.endswith("  In progress → Needs you") for line in events)
    assert any("Dono: Needs you → In progress" in line for line in events)
    assert any(line.endswith("Maestro: In progress → Done: entregue") for line in events)
    assert not any(line.startswith("Mais:") for line in lines)


def test_format_show_open_item_lines(conn):
    ask = {"questions": [{"prompt": "Qual?", "options": []}]}
    item = make(conn, title="Aberto", status="working")
    needs_you(conn, item, at=NOW + 1, text="Qual?", ask=ask)
    nap = make(conn, title="Dorme", status="working")
    move(conn, nap, "waiting", at=NOW + 1, note="a CI")
    snooze(conn, nap, NOW + DAY)
    lines = views.format_show(views.show(conn, item["number"], after=None), now=NOW + 2).split("\n")
    assert T.CLI_SHOW_ASKS.format(text="Qual?") in lines
    sleepy = views.format_show(views.show(conn, nap["number"], after=None), now=NOW + 2).split("\n")
    assert T.CLI_SHOW_WAITS.format(text="a CI") in sleepy
    assert T.CLI_SHOW_SNOOZED.format(when=views.local_time(NOW + DAY)) in sleepy
    assert not any("Adiado pelo seu dono" in line for line in views.format_show(
        views.show(conn, nap["number"], after=None), now=NOW + 2 * DAY).split("\n"))


def test_format_show_caps_links_and_pages_events(conn):
    item = make(conn, title="Muitos", status="working")
    link(conn, item, *[("file", f"/f{n:03d}") for n in range(60)])
    for n in range(55):
        comment(conn, item, f"c{n}", at=NOW + n)
    shown = views.show(conn, item["number"], after=None)
    lines = views.format_show(shown, now=NOW + 100).split("\n")
    assert T.CLI_SHOW_EARLIER_LINKS.format(k=10) in lines
    file_lines = [line for line in lines if line.startswith("  file:")]
    assert len(file_lines) == 50 and file_lines[0] == "  file:/f010" and file_lines[-1] == "  file:/f059"
    assert lines[-1] == T.CLI_MORE_AFTER.format(id=shown["more_after"][1:])


def test_link_as_is_cleaned_like_the_orcas_reference(conn):
    def link_as(title):
        item = make(conn, title=title)
        lines = views.format_show(views.show(conn, item["number"], after=None), now=NOW).split("\n")
        return lines[2], item["number"]

    line, n = link_as("Fix [x] a\\b\n  c")
    assert line == f"Link as: [Fix (x) a\\\\b c](item:{n})"
    line, n = link_as("   ")
    assert line == f"Link as: [#{n}](item:{n})"


def test_groups_needs_you_unseen_first(conn):
    old = make(conn, title="old", status="working", at=NOW - 3 * DAY)
    needs_you(conn, old, at=NOW - 3 * DAY)
    new = make(conn, title="new", status="working", at=NOW - DAY)
    needs_you(conn, new, at=NOW - DAY)
    # Only the newer one changed after the owner last opened the tab.
    result = views.groups(conn, bot_of(seen=old["others_last_event_id"]), now=NOW)
    assert [v["title"] for v in result["needs_you"]["items"]] == ["new", "old"]
    seen_all = views.groups(conn, bot_of(seen=new["others_last_event_id"]), now=NOW)
    assert [v["title"] for v in seen_all["needs_you"]["items"]] == ["old", "new"]


def test_list_items_refuses_an_unknown_bot(conn):
    with pytest.raises(BotError) as info:
        views.list_items(conn, bot="bot_nope", chat_id=None, statuses=None, all=False, link=None, limit=None, cursor=None)
    assert info.value.code == "bot_not_found"
    with pytest.raises(BotError) as info:
        views.groups(conn, "bot_nope", now=NOW)
    assert info.value.code == "bot_not_found"
    bot = make_bot(conn, "Real")
    make(conn, bot=bot.id, title="x")
    found = views.list_items(conn, bot=bot.id, chat_id=None, statuses=None, all=False, link=None, limit=None, cursor=None)
    assert [v["title"] for v in found["items"]] == ["x"]


def _count_queries(conn, call):
    seen = []
    conn.set_trace_callback(seen.append)
    try:
        call()
    finally:
        conn.set_trace_callback(None)
    return len(seen)


def _items_with_workers(conn, count):
    """`count` In progress items, each with 3 dispatch links (a follow-up chain, a PR) and a report."""
    for n in range(count):
        dispatch(conn, f"a{n}", status="completed", task=f"ta{n}", created=100, worker="succeeded")
        dispatch(conn, f"b{n}", status="dispatched", task=f"tb{n}", created=200, follow_up_of=f"a{n}", worker="ready")
        dispatch(conn, f"c{n}", status="failed", task=f"tc{n}", created=100)
        report(conn, f"b{n}", "r", "corpo")
        item = make(conn, title=f"i{n}", status="working")
        done = make(conn, title=f"d{n}", status="working")
        move(conn, done, "done", at=NOW, note="ok")
        link(conn, item, ("dispatch", f"a{n}"), ("dispatch", f"c{n}"), ("pr", f"o/r#{n + 1}"))
        link(conn, done, ("dispatch", f"c{n}"))


def test_queries_do_not_grow_with_the_number_of_links(conn):
    _items_with_workers(conn, 1)
    bot = bot_of(seen=10_000)
    one = {
        "groups": _count_queries(conn, lambda: views.groups(conn, bot, now=NOW)),
        "list": _count_queries(conn, lambda: views.list_items(
            conn, bot=bot, chat_id=None, statuses=None, all=True, link=None, limit=None, cursor=None)),
        "inbox": _count_queries(conn, lambda: views.needs_you_inbox(conn, now=NOW)),
    }
    first = views.groups(conn, bot, now=NOW)
    assert dispatch_link(first["working"]["items"][0], "a0")["state"] == "working"
    # Closed items read their workers' states too, in the same batch.
    assert dispatch_link(first["closed"]["items"][0], "c0")["state"] == "failed"
    _items_with_workers_more(conn, 29)
    many = {
        "groups": _count_queries(conn, lambda: views.groups(conn, bot, now=NOW)),
        "list": _count_queries(conn, lambda: views.list_items(
            conn, bot=bot, chat_id=None, statuses=None, all=True, link=None, limit=100, cursor=None)),
        "inbox": _count_queries(conn, lambda: views.needs_you_inbox(conn, now=NOW)),
    }
    assert many == one
    assert len(views.groups(conn, bot, now=NOW)["working"]["items"]) == 30
    item = store.by_number(conn, 1)
    assert _count_queries(conn, lambda: views.item_view(conn, item, now=NOW)) <= one["groups"]
    # The reads that matter use an index, not a scan of the orchestration's tables.
    plan = " ".join(
        row[3] for row in conn.execute(
            "EXPLAIN QUERY PLAN SELECT subject FROM orch_messages WHERE type = 'worker_done'"
            " AND from_address IN ('dispatch:x') ORDER BY sequence"
        )
    )
    assert "SCAN" not in plan
    plan = " ".join(
        row[3] for row in conn.execute(
            "EXPLAIN QUERY PLAN SELECT id FROM orch_dispatches WHERE follow_up_of_dispatch_id = 'x'"
            " UNION SELECT id FROM orch_dispatches WHERE retry_of_dispatch_id = 'x'"
        )
    )
    assert "SCAN" not in plan.replace("SCAN CONSTANT ROW", "")


def _items_with_workers_more(conn, count):
    for n in range(1, count + 1):
        k = 1000 + n
        dispatch(conn, f"a{k}", status="completed", task=f"ta{k}", created=100, worker="succeeded")
        dispatch(conn, f"b{k}", status="dispatched", task=f"tb{k}", created=200, follow_up_of=f"a{k}", worker="ready")
        dispatch(conn, f"c{k}", status="failed", task=f"tc{k}", created=100)
        report(conn, f"b{k}", "r", "corpo")
        item = make(conn, title=f"i{k}", status="working")
        link(conn, item, ("dispatch", f"a{k}"), ("dispatch", f"c{k}"), ("pr", f"o/r#{k}"))


# --- Automations an item links, and `wait_ended` (milestone 50) --------------------------------------------


def automation(conn, automation_id, *, name="Resposta da Nora", enabled=1):
    conn.execute(
        "INSERT INTO automations (id, name, prompt, timezone, dtstart, enabled, created_at, updated_at)"
        " VALUES (?, ?, 'p', 'UTC', 0, ?, 1, 1)",
        (automation_id, name, enabled),
    )


def automation_link(item_view, ref):
    return next(link for link in item_view["links"] if link["kind"] == "automation" and link["ref"] == ref)


def test_automation_links_in_the_view_and_in_show(conn):
    automation(conn, "on-1")
    automation(conn, "off-1", name="Desligada", enabled=0)
    item = make(conn, status="working")
    link(conn, item, ("automation", "on-1"), ("automation", "off-1"), ("automation", "gone-1"), ("pr", "o/r#7"))
    view = views.item_view(conn, item, now=NOW)
    assert automation_link(view, "on-1") == {"kind": "automation", "ref": "on-1", "name": "Resposta da Nora", "active": True}
    assert automation_link(view, "off-1") == {"kind": "automation", "ref": "off-1", "name": "Desligada", "active": False}
    assert automation_link(view, "gone-1") == {"kind": "automation", "ref": "gone-1", "name": None, "active": False}
    assert {"kind": "pr", "ref": "o/r#7"} in view["links"]
    text = views.format_show(views.show(conn, item["number"], after=None), now=NOW)
    lines = text.split("\n")
    assert "  automation:on-1 · Resposta da Nora · ativa" in lines
    assert "  automation:off-1 · Desligada · apagada ou desligada" in lines
    assert "  automation:gone-1 · automação · apagada ou desligada" in lines
    # the Activity says what was linked, and the name each automation had
    assert any(
        line.endswith("ligou automation:on-1, automation:off-1, automation:gone-1, pr:o/r#7 (Resposta da Nora) (Desligada)")
        for line in lines
    )


def test_the_automation_read_is_one_query_whatever_the_number_of_links(conn):
    item = make(conn, status="working")
    link(conn, item, ("automation", "a0"))
    automation(conn, "a0")
    one = _count_queries(conn, lambda: views.item_view(conn, item, now=NOW))
    other = make(conn, title="Outro", status="working")
    for n in range(1, 30):
        automation(conn, f"a{n}")
        link(conn, other, ("automation", f"a{n}"))
    assert _count_queries(conn, lambda: views.item_view(conn, other, now=NOW)) == one


def ended_event(conn, item, data, *, at=NOW + 1):
    with db.transaction(conn):
        return store.append_event(
            conn, item, "wait_ended", {"kind": "maestro", "why": "wait"}, data, action=None, mail=False, now=at
        )


def test_wait_event_words(conn):
    item = make(conn, status="working")
    cases = [
        ({"kind": "event", "at": 1, "event": {"source": "github", "event": "pr_merged"}},
         "A wait Resposta da Nora acordou quando github.pr_merged"),
        ({"kind": "event", "at": 1}, "A wait Resposta da Nora acordou"),
        ({"kind": "deadline", "at": 1}, "A wait Resposta da Nora acordou no prazo"),
        ({"kind": "expired", "at": 1}, "A wait Resposta da Nora expirou sem acordar"),
        ({"kind": "cancelled", "at": 1}, "A wait Resposta da Nora foi cancelada"),
    ]
    for ending, words in cases:
        event = ended_event(conn, item, {"id": "a1", "name": "Resposta da Nora", "ending": ending})
        assert views._event_words({**event, "id": f"e{event['id']}"}) == words
    # the chat the run woke ends the line, and the event is the Maestro's own
    event = ended_event(conn, item, {
        "id": "a1", "name": "Resposta da Nora", "ending": {"kind": "deadline", "at": 1}, "chatId": "chat-7",
    })
    text = views.format_show(views.show(conn, item["number"], after=None), now=NOW + 10)
    assert "  Maestro: A wait Resposta da Nora acordou no prazo · chat chat-7" in text
    assert text.count("Maestro: A wait Resposta da Nora") == 6
    # an event without a readable ending says nothing
    broken = ended_event(conn, item, {"id": "a1", "name": "x", "ending": {"kind": "other"}})
    assert views._event_words({**broken, "id": f"e{broken['id']}"}) is None


def test_wait_ended_event_carries_its_words(conn):
    item = make(conn, status="working")
    data = {
        "id": "a1", "name": "Resposta da Nora", "chatId": "chat-7",
        "ending": {"kind": "event", "at": 1, "event": {"source": "github", "event": "pr_merged"}},
    }
    ended_event(conn, item, data)
    comment(conn, item, "Um comentário", at=NOW + 2)
    events = views.show(conn, item["number"], after=None)["events"]
    [woke] = [event for event in events if event["kind"] == "wait_ended"]
    assert woke["words"] == store.wait_ended_words(data)
    assert woke["words"] == "A wait Resposta da Nora acordou quando github.pr_merged · chat chat-7"
    assert woke["data"] == data
    # An ending nobody can read says nothing, and the other events carry no words.
    broken = ended_event(conn, item, {"id": "a1", "name": "x", "ending": {"kind": "other"}}, at=NOW + 3)
    shown = {event["id"]: event for event in views.show(conn, item["number"], after=None)["events"]}
    assert shown[f"e{broken['id']}"]["words"] == ""
    assert all("words" not in event for event in shown.values() if event["kind"] != "wait_ended")


def test_the_item_is_not_idle_while_a_linked_automation_is_on(conn):
    automation(conn, "on-1")
    automation(conn, "off-1", enabled=0)
    bare = make(conn, title="Sem nada", status="working")
    with_wait = make(conn, title="Com wait", status="working")
    link(conn, with_wait, ("automation", "on-1"))
    switched_off = make(conn, title="Desligada", status="working")
    link(conn, switched_off, ("automation", "off-1"))
    gone = make(conn, title="Apagada", status="working")
    link(conn, gone, ("automation", "gone-1"))
    other_chat = make(conn, title="Outro chat", status="working", chat="chat-2")
    turn = views.TurnItems(conn, "bot-a", now=NOW)
    assert [number for number, _ in turn.idle("chat-1")] == [
        bare["number"], switched_off["number"], gone["number"],
    ]
    assert [number for number, _ in turn.idle("chat-2")] == [other_chat["number"]]


def test_idle_note_skips_linked_automation(conn):
    automation(conn, "on-1")
    item = make(conn, status="working")
    link(conn, item, ("automation", "on-1"))
    assert views.TurnItems(conn, "bot-a", now=NOW).idle("chat-1") == []
    # the wait ended and is gone: nothing runs for the item any more
    conn.execute("DELETE FROM automations WHERE id = 'on-1'")
    assert [number for number, _ in views.TurnItems(conn, "bot-a", now=NOW).idle("chat-1")] == [item["number"]]
