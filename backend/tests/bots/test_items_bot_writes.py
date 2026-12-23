"""The bot's writes on its items (`bots/items.py`): who may write, each legal and illegal move of
the status graph (RB C.2.3), the order of the events of one write, when a write owes a mail, comments
and links on another bot's item, and the tip back to a hard-to-read ask."""

import time
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from orchestration.helpers import (
    insert_dispatch,
    insert_run,
    insert_task,
    insert_worker,
)

from claudio_maestro import db
from claudio_maestro.bots import items, items_mail, items_owner, store
from claudio_maestro.bots import items_store as istore
from claudio_maestro.bots import items_texts as T
from claudio_maestro.bots.errors import BotError
from claudio_maestro.orchestration.addressing import session_address

NOW = 5_000
PERSON = {"kind": "owner"}


@contextmanager
def refused(conn, code: str, message: str):
    """A BotError with this code and exactly this message, and no event written meanwhile."""
    before = conn.execute("SELECT COUNT(*) FROM bot_item_events").fetchone()[0]
    with pytest.raises(BotError) as info:
        yield
    assert info.value.code == code
    assert info.value.message == message
    assert conn.execute("SELECT COUNT(*) FROM bot_item_events").fetchone()[0] == before


def tx(conn, fn, *args, **kwargs):
    with db.transaction(conn):
        return fn(*args, **kwargs)


def _project(conn, project_id: int, name: str) -> None:
    conn.execute(
        "INSERT INTO projects (id, name, path, color, position, created_at) VALUES (?, ?, ?, '#fff', 0, 0)",
        (project_id, name, f"/tmp/bots-items/{name}"),
    )


def _session(conn, session_id: str, project_id: int, title: str = "Conversa") -> None:
    conn.execute(
        "INSERT INTO sessions (session_id, project_id, cwd, title, created_at, last_activity_at)"
        " VALUES (?, ?, '/tmp', ?, 0, 0)",
        (session_id, project_id, title),
    )


def _bot(conn, project_id: int, name: str, home: str):
    bot = store.insert_bot(
        conn, name=name, folder=f"/tmp/bots-items/{name}", project_id=project_id, mascot="A1",
        color="#b3dbf4", model=None, effort=None, permission_mode=None,
    )
    conn.execute("UPDATE bots SET chat_session_id = ? WHERE id = ?", (home, bot.id))
    return store.get_bot(conn, bot.id)


@pytest.fixture
def w(conn):
    """Bot Ada (a home chat and a side chat), bot Bia (a home chat) and a conversation of a plain project."""
    for project_id, name in ((10, "ada"), (11, "bia"), (12, "plain")):
        _project(conn, project_id, name)
    _session(conn, "a-home", 10, "Home")
    _session(conn, "a-side", 10, "Lado")
    _session(conn, "b-home", 11, "Home")
    _session(conn, "plain", 12)
    ada = _bot(conn, 10, "Ada", "a-home")
    bia = _bot(conn, 11, "Bia", "b-home")
    return SimpleNamespace(ada=ada, bia=bia)


def add(conn, bot, chat="a-home", title="Item", status="planned", **kw):
    return tx(conn, items.add, conn, bot, chat, title=title, status=status, now=NOW, **kw)


def item_in(conn, bot, status, chat="a-home", *, by_person=False):
    """An item of `bot` in `status`, put there as `by_person` or the bot itself would."""
    result = add(conn, bot, chat, status="planned" if status in ("planned", "needs_you", "waiting", "done", "canceled") else "in-progress")
    item = result.item
    if status in ("needs_you", "waiting", "done", "canceled"):
        actor = PERSON if by_person else {"kind": "bot", "botId": bot.id, "chatId": chat}
        with db.transaction(conn):
            istore.write_status(
                conn, item, status, actor=actor, note="espera" if status == "waiting" else None,
                action=None, mail=False, now=NOW,
            )
    return item


def event_kinds(result) -> list[str]:
    return [event["kind"] for event in result.events]


def set_(conn, bot, item, chat="a-home", **kw):
    kw.setdefault("now", NOW + 1)
    return tx(conn, items.set_item, conn, bot, chat, item["number"], **kw)


def count_events(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM bot_item_events").fetchone()[0]


# --- Who writes -------------------------------------------------------------------------------


def test_writer_is_a_chat_of_the_bot(conn, w):
    assert items.writer(conn, "a-home")[0].id == w.ada.id
    assert items.writer(conn, "a-home")[1] == "a-home"
    assert items.writer(conn, "a-side")[0].id == w.ada.id


def test_writer_refuses_a_conversation_of_nobody(conn, w):
    with refused(conn, "forbidden", T.WRITER_ONLY_CHAT):
        items.writer(conn, "plain")


def _worker(conn, session_id: str, creator: str | None, project_id: int, dispatch="ctx_w"):
    _session(conn, session_id, project_id, "Worker")
    insert_run(conn, f"run_{dispatch}")
    insert_task(conn, f"task_{dispatch}", f"run_{dispatch}")
    insert_dispatch(
        conn, dispatch, f"run_{dispatch}", f"task_{dispatch}", status="dispatched",
        assignee_session_id=session_id, creator_session_id=creator,
    )
    insert_worker(conn, dispatch)  # what `worker-start` adds: a Dispatch sent to a chat has no such row


def test_writer_refuses_worker_in_bot_folder(conn, w):
    # A worker started with `--worktree current` lives in the bot's own folder, so the folder alone
    # would make it a chat of the bot; its Dispatch says it is a worker.
    _worker(conn, "a-worker", "a-home", 10)
    assert store.bot_of_session(conn, "a-worker").id == w.ada.id
    with refused(conn, "forbidden", T.WRITER_ONLY_CHAT):
        items.writer(conn, "a-worker")


def test_writer_refuses_worker_in_bot_folder_started_by_nobody_of_a_bot(conn, w):
    _worker(conn, "a-worker", "plain", 10)
    with refused(conn, "forbidden", T.WRITER_ONLY_CHAT):
        items.writer(conn, "a-worker")


@pytest.mark.parametrize("state", ["completed", "failed", "circuit_broken"])
def test_writer_refuses_a_worker_whose_dispatch_ended(conn, w, state):
    # It is, or was, a worker: the folder it lives in does not make it a chat of the bot.
    _worker(conn, "a-late", "a-home", 10)
    conn.execute("UPDATE orch_dispatches SET status = ?", (state,))
    with refused(conn, "forbidden", T.WRITER_ONLY_CHAT):
        items.writer(conn, "a-late")


# --- add --------------------------------------------------------------------------------------


def test_add_makes_a_planned_item_with_its_made_event(conn, w):
    result = tx(
        conn, items.add, conn, w.ada, "a-home", title="  Fazer isto ", description="d", done_means="m",
        status=None, links=["https://github.com/o/r/pull/7", "dispatch:ctx_1", "notas.md"], now=NOW,
    )
    item = result.item
    assert (item["status"], item["owner_bot_id"], item["chat_id"]) == ("planned", w.ada.id, "a-home")
    assert item["title"] == "  Fazer isto "
    assert item["source"] == {"kind": "home", "title": None}
    assert event_kinds(result) == ["made"] and not result.unchanged
    assert result.events[0]["actor"] == {"kind": "bot", "botId": w.ada.id, "chatId": "a-home"}
    assert result.events[0]["data"]["links"] == ["pr:o/r#7", "dispatch:ctx_1", "file:notas.md"]
    assert result.events[0]["mail"] is None


def test_add_in_a_side_chat_names_the_chat_as_source(conn, w):
    item = add(conn, w.ada, "a-side", status="in-progress").item
    assert item["status"] == "working"
    assert item["source"] == {"kind": "chat", "title": "Lado"}


def _round(conn, session_id: str = "a-round", project_id: int = 10) -> str:
    """A conversation a run of an automation opened in the bot's folder."""
    _session(conn, session_id, project_id, "Ronda")
    conn.execute("UPDATE sessions SET automation_run_id = 'run-1' WHERE session_id = ?", (session_id,))
    return session_id


def _messages(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM orch_messages").fetchone()[0]


@pytest.mark.parametrize("for_bot", [None, "me", "bot:Ada"])
def test_add_in_a_round_makes_an_item_of_the_home_chat(conn, w, for_bot):
    chat = _round(conn)
    result = add(conn, w.ada, chat, for_bot=for_bot)
    assert result.item["chat_id"] == "a-home"
    assert result.item["source"] == {"kind": "home", "title": None}
    # The round is still who made it, and nobody is mailed.
    assert result.events[0]["actor"] == {"kind": "bot", "botId": w.ada.id, "chatId": chat}
    assert result.events[0]["mail"] is None
    assert result.sent == [] and _messages(conn) == 0


@pytest.mark.parametrize("home", [None, "a-gone"])
def test_add_in_a_round_of_a_bot_without_a_home_chat_stays_in_the_round(conn, w, home):
    chat = _round(conn)
    conn.execute("UPDATE bots SET chat_session_id = ? WHERE id = ?", (home, w.ada.id))
    item = add(conn, store.get_bot(conn, w.ada.id), chat).item
    assert item["chat_id"] == chat
    assert item["source"] == {"kind": "chat", "title": "Ronda"}


@pytest.mark.parametrize(
    ("flags", "owner", "expected"),
    [({"chat": "a-side"}, "ada", "a-side"), ({"for_bot": "bia"}, "bia", "b-home")],
)
def test_add_in_a_round_for_a_named_chat_or_bot_is_as_from_any_chat(conn, w, flags, owner, expected):
    chat = _round(conn)
    item = tx(
        conn, items.add, conn, w.ada, chat, title="Item", now=NOW, clock=lambda: float(NOW), **flags
    ).item
    assert item["chat_id"] == expected
    assert item["owner_bot_id"] == {"ada": w.ada.id, "bia": w.bia.id}[owner]
    assert item["made_by"] == {"botId": w.ada.id, "chatId": chat}


def test_the_answer_to_a_rounds_question_goes_to_the_home_chat(conn, w):
    chat = _round(conn)
    item = add(conn, w.ada, chat).item
    set_(conn, w.ada, item, chat, status="needs-you", asks=[{"prompt": "Reinicio o serviço?"}])
    tx(conn, items_mail.send_owed, conn, now=NOW, clock=lambda: float(NOW))
    before = _messages(conn)
    tx(
        conn, items_owner.owner_comment, conn, item["number"], text="Sim", images=[], plain=False,
        answers=None, skipped=[], request_id=None, now=NOW + 1,
    )
    tx(conn, items_mail.send_owed, conn, now=NOW + 1, clock=lambda: float(NOW + 1))
    rows = conn.execute("SELECT to_address, body FROM orch_messages ORDER BY rowid").fetchall()[before:]
    assert [row["to_address"] for row in rows] == [session_address("a-home")]
    assert "Sim" in rows[0]["body"]


@pytest.mark.parametrize("title", ["", "   ", "\n"])
def test_add_refuses_an_empty_title(conn, w, title):
    with refused(conn, "invalid_argument", T.TITLE_EMPTY):
        add(conn, w.ada, title=title)
    assert conn.execute("SELECT COUNT(*) FROM bot_items").fetchone()[0] == 0


def test_add_status_and_limits(conn, w):
    with refused(conn, "invalid_argument", T.ADD_STATUS_FLAG):
        add(conn, w.ada, status="needs-you")
    with refused(conn, "invalid_argument", T.STATUS_FLAG):
        add(conn, w.ada, status="soon")
    with refused(conn, "invalid_argument", T.FIELD_TOO_LONG.format(field="title", n=201, limit=200)):
        add(conn, w.ada, title="x" * 201)
    with refused(conn, "invalid_argument", T.LINK_PR_INVALID.format(value="pr:nope")):
        add(conn, w.ada, links=["pr:nope"])


# --- set: the status graph --------------------------------------------------------------------

FLAG = {"working": "in-progress"}  # the flag word of a stored status
OPEN = ["planned", "working", "waiting", "needs_you"]
TARGETS = {
    "planned": {},
    "working": {},
    "waiting": {"note": "o deploy"},
    "needs_you": {"comment": "Posso seguir?"},
    "done": {"note": "pronto"},
    "canceled": {"reason": "não vale mais"},
}


def _edges():
    for origin in OPEN:
        for target in TARGETS:
            if target == origin or (origin, target) == ("needs_you", "waiting"):
                continue
            yield origin, target


@pytest.mark.parametrize("origin,target", list(_edges()))
def test_an_open_item_goes_to_any_other_status(conn, w, origin, target):
    item = item_in(conn, w.ada, origin)
    result = set_(conn, w.ada, item, status=FLAG.get(target, target), **TARGETS[target])
    assert not result.unchanged
    assert result.item["status"] == target
    assert event_kinds(result)[-1] == "status"
    status_event = result.events[-1]
    assert (status_event["data"]["from"], status_event["data"]["to"]) == (origin, target)
    assert event_kinds(result) == (["commented", "status"] if target == "needs_you" else ["status"])
    assert result.item["version"] == item["version"] + len(result.events)


@pytest.mark.parametrize("closed", ["done", "canceled"])
@pytest.mark.parametrize("target", ["planned", "working"])
def test_a_closed_item_reopens_to_planned_or_working(conn, w, closed, target):
    item = item_in(conn, w.ada, closed)
    result = set_(conn, w.ada, item, status=FLAG.get(target, target))
    assert result.item["status"] == target
    assert result.item["closed_at"] is None and result.item["close_note"] is None
    assert result.events[0]["data"] == {"from": closed, "to": target}


def test_in_progress_is_the_working_status_of_the_flag(conn, w):
    item = item_in(conn, w.ada, "planned")
    assert set_(conn, w.ada, item, status="in-progress").item["status"] == "working"
    assert set_(conn, w.ada, item, status="in_progress").unchanged


ILLEGAL = [
    ("needs_you", {"status": "waiting", "note": "x"}, "invalid_argument",
     lambda n: T.NEEDS_YOU_TO_WAITING.format(n=n)),
    ("done", {"status": "canceled", "reason": "r"}, "item_closed", lambda n: T.CLOSED_REOPEN.format(n=n, status="done")),
    ("canceled", {"status": "done"}, "item_closed", lambda n: T.CLOSED_REOPEN.format(n=n, status="canceled")),
    ("done", {"status": "done"}, "item_closed", lambda n: T.CLOSED_REOPEN.format(n=n, status="done")),
    ("done", {"status": "waiting", "note": "x"}, "item_closed", lambda n: T.CLOSED_REOPEN.format(n=n, status="done")),
    ("canceled", {"status": "needs_you", "comment": "c"}, "item_closed",
     lambda n: T.CLOSED_REOPEN.format(n=n, status="canceled")),
    ("done", {"title": "outro"}, "item_closed", lambda n: T.CLOSED_FIELDS.format(n=n, status="done")),
    ("canceled", {"description": "d"}, "item_closed", lambda n: T.CLOSED_FIELDS.format(n=n, status="canceled")),
]


@pytest.mark.parametrize("origin,kwargs,code,message", ILLEGAL)
def test_illegal_moves_are_refused_and_write_nothing(conn, w, origin, kwargs, code, message):
    item = item_in(conn, w.ada, origin)
    before = count_events(conn)
    with refused(conn, code, message(item["number"])):
        set_(conn, w.ada, item, **kwargs)
    assert count_events(conn) == before
    assert istore.get_item(conn, item["uid"])["status"] == origin


def test_the_owner_canceled_item_is_not_reopened_by_the_bot(conn, w):
    item = item_in(conn, w.ada, "canceled", by_person=True)
    with refused(conn, "item_closed", T.OWNER_CANCELED.format(n=item["number"])):
        set_(conn, w.ada, item, status="planned")
    # The bot can still comment on it.
    assert tx(conn, items.comment, conn, w.ada, "a-home", item["number"], text="oi", files=None, now=NOW).events
    # And one it canceled itself reopens.
    own = item_in(conn, w.ada, "canceled")
    assert set_(conn, w.ada, own, status="in-progress").item["status"] == "working"


@pytest.mark.parametrize("status", OPEN)
def test_the_same_status_with_nothing_new_changes_nothing(conn, w, status):
    item = item_in(conn, w.ada, status)
    before = count_events(conn)
    kwargs = {"waiting": {"note": "espera"}}.get(status, {})
    result = set_(conn, w.ada, item, status=FLAG.get(status, status), **kwargs)
    assert result.unchanged and result.events == []
    assert count_events(conn) == before
    assert istore.get_item(conn, item["uid"])["version"] == item["version"]


def test_the_stored_word_is_not_a_status_flag(conn, w):
    item = item_in(conn, w.ada, "planned")
    with refused(conn, "invalid_argument", T.STATUS_FLAG):
        set_(conn, w.ada, item, status="working")
    with refused(conn, "invalid_argument", T.STATUS_FLAG):
        add(conn, w.ada, status="working")


def test_set_checks_its_input_before_it_looks_for_the_item(conn, w):
    # `set 999 --status done --reason r`: the flags are wrong whatever item 999 is.
    with refused(conn, "invalid_argument", T.REASON_WITH_CANCELED):
        tx(conn, items.set_item, conn, w.ada, "a-home", 999, status="done", reason="r", now=NOW)
    with refused(conn, "invalid_argument", T.WAIT_NOTE_NEEDED):
        tx(conn, items.set_item, conn, w.ada, "a-home", 999, status="waiting", now=NOW)
    with refused(conn, "not_found", T.ITEM_NOT_FOUND.format(n=999)):
        tx(conn, items.set_item, conn, w.ada, "a-home", 999, status="done", now=NOW)


def test_nothing_given_changes_nothing(conn, w):
    item = item_in(conn, w.ada, "working")
    assert set_(conn, w.ada, item).unchanged
    assert set_(conn, w.ada, item, title=item["title"]).unchanged


def test_needs_you_again_with_an_ask_writes_again(conn, w):
    item = item_in(conn, w.ada, "needs_you")
    asks = [{"prompt": "Qual?", "options": [{"label": "A"}, {"label": "B"}]}]
    result = set_(conn, w.ada, item, status="needs_you", comment="contexto", asks=asks)
    assert not result.unchanged
    assert event_kinds(result) == ["commented", "status"]
    comment = result.events[0]
    assert comment["data"]["ask"]["questions"][0]["prompt"] == "Qual?"
    assert comment["data"]["ask"]["context"] == "contexto"
    assert comment["data"]["text"] == istore.ask_text(comment["data"]["ask"])
    assert result.item["question_event"] == comment["id"]
    # needs_you with a plain comment is a new question too.
    again = set_(conn, w.ada, result.item, status="needs_you", comment="e agora?")
    assert event_kinds(again) == ["commented", "status"]


def test_waiting_with_another_note_writes_again(conn, w):
    item = item_in(conn, w.ada, "waiting")
    assert set_(conn, w.ada, item, status="waiting", note="espera").unchanged
    result = set_(conn, w.ada, item, status="waiting", note="  outra coisa ")
    assert not result.unchanged
    assert result.events[0]["data"] == {"from": "waiting", "to": "waiting", "note": "outra coisa"}
    assert result.item["wait_event"] == result.events[0]["id"]
    assert set_(conn, w.ada, result.item, status="waiting", note="outra coisa").unchanged


def test_expected_version_must_match(conn, w):
    item = item_in(conn, w.ada, "planned")
    version = item["version"]
    with refused(conn, "item_changed", T.ITEM_CHANGED.format(n=item["number"], version=version, expected=version + 1)):
        set_(conn, w.ada, item, status="in-progress", expected_version=version + 1)
    assert istore.get_item(conn, item["uid"])["status"] == "planned"
    assert set_(conn, w.ada, item, status="in-progress", expected_version=version).item["status"] == "working"


def test_a_bot_does_not_set_another_bots_item(conn, w):
    item = item_in(conn, w.ada, "planned")
    with refused(conn, "not_owner", T.NOT_OWNER.format(n=item["number"])):
        set_(conn, w.bia, item, "b-home", status="done")


def test_waiting_needs_one_short_line(conn, w):
    item = item_in(conn, w.ada, "working")
    with refused(conn, "invalid_argument", T.WAIT_NOTE_NEEDED):
        set_(conn, w.ada, item, status="waiting")
    with refused(conn, "invalid_argument", T.WAIT_NOTE_NEEDED):
        set_(conn, w.ada, item, status="waiting", note="   ")
    for note in ("duas\nlinhas", "x" * 201):
        with refused(conn, "invalid_argument", T.WAIT_NOTE_LINE):
            set_(conn, w.ada, item, status="waiting", note=note)
    assert set_(conn, w.ada, item, status="waiting", note="x" * 200).item["status"] == "waiting"


def test_canceling_needs_a_reason(conn, w):
    item = item_in(conn, w.ada, "working")
    with refused(conn, "invalid_argument", T.CANCEL_NEEDS_REASON):
        set_(conn, w.ada, item, status="canceled")
    with refused(conn, "invalid_argument", T.CANCEL_NEEDS_REASON):
        tx(conn, items.cancel, conn, w.ada, "a-home", item["number"], reason="  ", now=NOW)
    result = set_(conn, w.ada, item, status="canceled", reason="não vale")
    assert (result.item["status"], result.item["close_note"]) == ("canceled", "não vale")
    assert result.events[0]["data"]["note"] == "não vale"


def test_flags_that_go_together(conn, w):
    item = item_in(conn, w.ada, "working")
    with refused(conn, "invalid_argument", T.REASON_WITH_CANCELED):
        set_(conn, w.ada, item, status="done", reason="r")
    with refused(conn, "invalid_argument", T.ASK_WITH_NEEDS_YOU):
        set_(conn, w.ada, item, status="in-progress", asks=[{"prompt": "Qual?", "options": []}])
    with refused(conn, "invalid_argument", T.COMMENT_WITH_STATUS):
        set_(conn, w.ada, item, comment="oi")
    with refused(conn, "invalid_argument", T.FILES_WITH_COMMENT):
        set_(conn, w.ada, item, status="needs_you", files=[{"path": "/a.txt", "name": "a.txt", "bytes": 1, "image": False}])
    with refused(conn, "invalid_argument", T.TITLE_EMPTY):
        set_(conn, w.ada, item, title="  ")
    with refused(conn, "invalid_argument", T.STATUS_FLAG):
        set_(conn, w.ada, item, status="almost")


def test_fields_limits_and_clearing(conn, w):
    item = add(conn, w.ada, description="velha", done_means="pronto").item
    with refused(conn, "invalid_argument", T.FIELD_TOO_LONG.format(field="doneMeans", n=2001, limit=2000)):
        set_(conn, w.ada, item, done_means="x" * 2001)
    with refused(conn, "invalid_argument", T.FIELD_TOO_LONG.format(field="text", n=8001, limit=8000)):
        set_(conn, w.ada, item, status="in-progress", comment="x" * 8001)
    result = set_(conn, w.ada, item, description="", done_means="novo", title="Outro")
    assert event_kinds(result) == ["edited"]
    assert result.events[0]["data"]["fields"] == {
        "title": {"from": "Item", "to": "Outro"},
        "description": {"from": "velha", "to": None},
        "doneMeans": {"from": "pronto", "to": "novo"},
    }
    assert (result.item["title"], result.item["description"], result.item["done_means"]) == ("Outro", None, "novo")


# --- set: the events of one write -------------------------------------------------------------


def test_set_event_order_and_action(conn, w):
    # A reopen comes first, then the edit, the comment, and the move last for a Needs you.
    closed = item_in(conn, w.ada, "done")
    reopened = set_(conn, w.ada, closed, status="in-progress", title="Reaberto", comment="voltei", note="porque sim")
    assert event_kinds(reopened) == ["status", "edited", "commented"]
    # With an edit in the same write, the note belongs to the edit, not to the reopen.
    assert reopened.events[0]["data"] == {"from": "done", "to": "working"}
    assert reopened.events[1]["data"]["note"] == "porque sim"
    first = reopened.events[0]["id"]
    assert {event["action"] for event in reopened.events} == {first}

    item = item_in(conn, w.ada, "working")
    result = set_(conn, w.ada, item, title="Novo", comment="ctx", status="needs_you", asks=[{"prompt": "Vai?", "options": []}])
    assert event_kinds(result) == ["edited", "commented", "status"]
    assert {event["action"] for event in result.events} == {result.events[0]["id"]}
    assert result.item["question_event"] == result.events[1]["id"]
    assert result.item["last_event_id"] == result.events[2]["id"]
    rows = conn.execute("SELECT id, action FROM bot_item_events WHERE item_uid = ? ORDER BY id", (item["uid"],)).fetchall()
    assert [row["action"] for row in rows[-3:]] == [result.events[0]["id"]] * 3


def test_a_close_with_a_comment_moves_last_and_ends_a_snooze(conn, w):
    item = item_in(conn, w.ada, "working")
    conn.execute("UPDATE bot_items SET snoozed_until = ? WHERE uid = ?", (NOW * 10, item["uid"]))
    result = set_(conn, w.ada, istore.get_item(conn, item["uid"]), status="done", comment="feito", note="ok")
    assert event_kinds(result) == ["commented", "unsnoozed", "status"]
    assert {event["action"] for event in result.events} == {result.events[0]["id"]}
    assert result.item["snoozed_until"] is None
    assert result.item["close_note"] == "ok"


def test_set_mail_is_owed_only_from_another_chat(conn, w):
    item = item_in(conn, w.ada, "working", chat="a-home")
    same = set_(conn, w.ada, item, "a-home", title="Um")
    assert [event["mail"] for event in same.events] == [None]
    other = set_(conn, w.ada, item, "a-side", title="Dois", comment="c", status="done")
    assert [event["mail"] for event in other.events] == ["owed", "owed", "owed"]
    rows = conn.execute("SELECT mail FROM bot_item_events WHERE item_uid = ? ORDER BY id", (item["uid"],)).fetchall()
    assert [row["mail"] for row in rows][-3:] == ["owed"] * 3


def test_mail_owed_only_from_other_chat(conn, w):
    # done, cancel, comment and link follow the same rule as set.
    item = item_in(conn, w.ada, "working", chat="a-home")
    comment = tx(conn, items.comment, conn, w.ada, "a-home", item["number"], text="a", files=None, now=NOW)
    assert comment.events[0]["mail"] is None
    comment = tx(conn, items.comment, conn, w.ada, "a-side", item["number"], text="b", files=None, now=NOW)
    assert comment.events[0]["mail"] == "owed"
    link = tx(conn, items.link, conn, w.ada, "a-side", item["number"], ["notas.md"], now=NOW)
    assert link.events[0]["mail"] == "owed"
    done = tx(conn, items.done, conn, w.ada, "a-side", item["number"], note="n", now=NOW)
    assert done.events[0]["mail"] == "owed"
    other = item_in(conn, w.ada, "working", chat="a-home")
    cancel = tx(conn, items.cancel, conn, w.ada, "a-side", other["number"], reason="r", now=NOW)
    assert cancel.events[0]["mail"] == "owed"


# --- done and cancel --------------------------------------------------------------------------


def test_done_closes_with_an_optional_note(conn, w):
    item = item_in(conn, w.ada, "needs_you")
    result = tx(conn, items.done, conn, w.ada, "a-home", item["number"], note="resolvido", now=NOW)
    assert result.item["status"] == "done"
    assert (result.item["close_note"], result.item["closed_at"]) == ("resolvido", NOW)
    assert result.events[0]["data"] == {"from": "needs_you", "to": "done", "note": "resolvido"}
    plain = item_in(conn, w.ada, "working")
    result = tx(conn, items.done, conn, w.ada, "a-home", plain["number"], note=None, now=NOW)
    assert result.events[0]["data"] == {"from": "working", "to": "done"}
    with refused(conn, "item_closed", T.CLOSED_REOPEN.format(n=plain["number"], status="done")):
        tx(conn, items.done, conn, w.ada, "a-home", plain["number"], note=None, now=NOW)
    with refused(conn, "not_owner", T.NOT_OWNER.format(n=item["number"])):
        tx(conn, items.done, conn, w.bia, "b-home", item["number"], note=None, now=NOW)
    with refused(conn, "invalid_argument", T.FIELD_TOO_LONG.format(field="note", n=8001, limit=8000)):
        tx(conn, items.done, conn, w.ada, "a-home", item["number"], note="x" * 8001, now=NOW)


def test_cancel_keeps_the_reason_as_the_close_note(conn, w):
    item = item_in(conn, w.ada, "planned")
    result = tx(conn, items.cancel, conn, w.ada, "a-home", item["number"], reason="mudou", now=NOW)
    assert (result.item["status"], result.item["close_note"]) == ("canceled", "mudou")
    with refused(conn, "item_closed", T.CLOSED_REOPEN.format(n=item["number"], status="canceled")):
        tx(conn, items.cancel, conn, w.ada, "a-home", item["number"], reason="de novo", now=NOW)


# --- comment ----------------------------------------------------------------------------------


def comment(conn, bot, item, chat, text="oi", files=None):
    return tx(
        conn, items.comment, conn, bot, chat, item["number"], text=text, files=files, now=NOW,
        clock=time.time,
    )


def test_comment_goes_on_any_status_and_changes_nothing_else(conn, w):
    for status in ("planned", "needs_you", "done"):
        item = item_in(conn, w.ada, status)
        result = comment(conn, w.ada, item, "a-home", "uma nota")
        assert event_kinds(result) == ["commented"]
        assert result.events[0]["data"] == {"text": "uma nota"}
        assert result.item["status"] == status
    with refused(conn, "invalid_argument", T.COMMENT_EMPTY):
        comment(conn, w.ada, item, "a-home", "  ")
    with refused(conn, "invalid_argument", T.FIELD_TOO_LONG.format(field="text", n=8001, limit=8000)):
        comment(conn, w.ada, item, "a-home", "x" * 8001)


def test_comment_on_other_bot_item(conn, w):
    made_for_bia = item_in(conn, w.bia, "working", chat="b-home")
    made_for_bia_by_ada = istore.get_item(conn, made_for_bia["uid"])
    conn.execute(
        "UPDATE bot_items SET made_by = ? WHERE uid = ?",
        ('{"botId": "%s", "chatId": "a-home"}' % w.ada.id, made_for_bia["uid"]),
    )
    # The bot that made it with --for comments: the event owes no mail of the items, the comment goes
    # as a status request to the chat of the item.
    result = comment(conn, w.ada, made_for_bia_by_ada, "a-home", "andamento")
    assert result.events[0]["mail"] is None
    [message] = result.sent
    assert (message["type"], message["to_address"]) == ("status", "maestro_session_id:b-home")
    assert result.events[0]["actor"]["botId"] == w.ada.id
    # Any other bot does not.
    stranger = tx(conn, store.insert_bot, conn, name="Cris", folder="/tmp/x", project_id=12, mascot="A1",
                  color="#b3dbf4", model=None, effort=None, permission_mode=None)
    with refused(conn, "not_owner", T.OTHER_COMMENT.format(n=made_for_bia["number"])):
        comment(conn, stranger, made_for_bia_by_ada, "plain")
    unmade = item_in(conn, w.bia, "working", chat="b-home")
    with refused(conn, "not_owner", T.OTHER_COMMENT.format(n=unmade["number"])):
        comment(conn, w.ada, unmade, "a-home")


def test_files_ride_in_the_comment(conn, w):
    item = item_in(conn, w.ada, "working")
    files = [
        {"path": "/d/one.png", "name": "one.png", "bytes": 10, "image": True},
        {"path": "/d/two.txt", "name": "two.txt", "bytes": 20, "image": False},
        {"path": "/d/with space.txt", "name": "with space.txt", "bytes": 5, "image": False},
        {"path": "/d/shot.png", "name": "shot.png", "bytes": 7, "image": True},
    ]
    result = comment(conn, w.ada, item, "a-home", "veja\n", files)
    assert result.events[0]["data"] == {
        "text": 'veja\n\n@/d/two.txt\n@"/d/with space.txt"',
        "images": [
            {"path": "/d/one.png", "name": "one.png", "bytes": 10},
            {"path": "/d/shot.png", "name": "shot.png", "bytes": 7},
        ],
    }
    # Files alone make a comment; an image alone too.
    only = comment(conn, w.ada, item, "a-home", "", [files[1]])
    assert only.events[0]["data"] == {"text": "@/d/two.txt"}
    image = comment(conn, w.ada, item, "a-home", "", [files[0]])
    assert image.events[0]["data"] == {"text": "", "images": [{"path": "/d/one.png", "name": "one.png", "bytes": 10}]}


def test_files_must_fit_the_text_limit(conn, w):
    item = item_in(conn, w.ada, "working")
    files = [{"path": "/d/" + "n" * 100 + ".txt", "name": "n.txt", "bytes": 1, "image": False}]
    text = "x" * 7_950
    with pytest.raises(BotError) as info:
        comment(conn, w.ada, item, "a-home", text, files)
    assert info.value.code == "invalid_argument"
    total = len(text) + 2 + len("@" + files[0]["path"])
    assert info.value.message == T.FILES_TEXT_TOO_LONG.format(n=total) + T.NOTHING_POSTED
    assert count_events(conn) == 1  # the item's own `made`


def test_set_with_files_and_an_ask_puts_them_in_the_context(conn, w):
    item = item_in(conn, w.ada, "working")
    files = [{"path": "/d/plan.md", "name": "plan.md", "bytes": 3, "image": False}]
    result = set_(
        conn, w.ada, item, status="needs_you", comment="o plano", files=files,
        asks=[{"prompt": "Vai?", "options": [{"label": "Sim"}]}],
    )
    ask = result.events[0]["data"]["ask"]
    assert ask["context"] == "o plano\n\n@/d/plan.md"
    result = set_(conn, w.ada, result.item, status="in-progress", comment="visto", files=files)
    assert result.events[0]["data"]["text"] == "visto\n\n@/d/plan.md"


def test_an_ask_whose_whole_text_is_over_the_limit_is_refused(conn, w):
    item = item_in(conn, w.ada, "working")
    big = {"context": "c" * 7_990, "questions": [{"prompt": "Vai mesmo?", "options": []}]}
    with pytest.raises(BotError) as info:
        set_(conn, w.ada, item, status="needs_you", asks=big)
    assert info.value.code == "invalid_argument"
    text = istore.ask_text(istore.parse_ask(big))
    assert info.value.message == T.FIELD_TOO_LONG.format(field="text", n=len(text), limit=8000)
    assert istore.get_item(conn, item["uid"])["status"] == "working"


# --- link -------------------------------------------------------------------------------------


def link(conn, bot, item, chat, refs):
    return tx(conn, items.link, conn, bot, chat, item["number"], refs, now=NOW)


def test_link_adds_each_ref_once_and_repeats_change_nothing(conn, w):
    item = item_in(conn, w.ada, "working")
    result = link(conn, w.ada, item, "a-home", ["pr:o/r#1", "https://github.com/o/r/pull/1", "notas.md", "dispatch:ctx_x"])
    assert event_kinds(result) == ["linked"]
    assert result.events[0]["data"] == {"links": ["pr:o/r#1", "file:notas.md", "dispatch:ctx_x"]}
    assert {(row["kind"], row["ref"]) for row in istore.get_links(conn, item["uid"])} == {
        ("pr", "o/r#1"), ("file", "notas.md"), ("dispatch", "ctx_x")}
    again = link(conn, w.ada, item, "a-home", ["pr:o/r#1"])
    assert again.unchanged and again.events == []


def test_link_to_a_step_of_a_linked_chain_is_that_worker_again(conn, w):
    insert_run(conn, "run_1")
    insert_task(conn, "task_1", "run_1")
    insert_dispatch(conn, "ctx_first", "run_1", "task_1", status="completed")
    insert_dispatch(conn, "ctx_next", "run_1", "task_1", status="dispatched", follow_up_of_dispatch_id="ctx_first")
    item = item_in(conn, w.ada, "working")
    assert link(conn, w.ada, item, "a-home", ["dispatch:ctx_first"]).events
    assert link(conn, w.ada, item, "a-home", ["dispatch:ctx_next"]).unchanged
    both = item_in(conn, w.ada, "working")
    result = link(conn, w.ada, both, "a-home", ["dispatch:ctx_next", "dispatch:ctx_first"])
    assert result.events[0]["data"]["links"] == ["dispatch:ctx_next"]


def test_link_waiting_moves_to_working(conn, w):
    item = item_in(conn, w.ada, "waiting")
    result = link(conn, w.ada, item, "a-side", ["dispatch:ctx_w"])
    assert event_kinds(result) == ["linked", "status"]
    assert result.events[1]["data"] == {"from": "waiting", "to": "working"}
    assert result.item["status"] == "working" and result.item["wait_event"] is None
    assert result.events[1]["action"] == result.events[0]["id"] == result.events[0]["action"]
    assert [event["mail"] for event in result.events] == ["owed", "owed"]
    # A PR alone does not pick a Waiting item up.
    held = item_in(conn, w.ada, "waiting")
    assert link(conn, w.ada, held, "a-home", ["pr:o/r#2"]).item["status"] == "waiting"
    # Nor does a needs_you item move.
    ask = item_in(conn, w.ada, "needs_you")
    assert link(conn, w.ada, ask, "a-home", ["dispatch:ctx_q"]).item["status"] == "needs_you"


def test_link_on_a_closed_own_item_is_refused(conn, w):
    item = item_in(conn, w.ada, "done")
    with refused(conn, "item_closed", T.CLOSED_REOPEN.format(n=item["number"], status="done")):
        link(conn, w.ada, item, "a-home", ["pr:o/r#3"])


def test_link_on_another_bots_item(conn, w):
    insert_run(conn, "run_o")
    insert_task(conn, "task_o", "run_o")
    insert_dispatch(conn, "ctx_ada", "run_o", "task_o", status="dispatched", creator_session_id="a-side")
    insert_dispatch(conn, "ctx_bia", "run_o", "task_o", status="dispatched", creator_session_id="b-home")
    insert_dispatch(conn, "ctx_plain", "run_o", "task_o", status="dispatched", creator_session_id="plain")
    _worker(conn, "a-folder-worker", "a-home", 10, "ctx_deep")
    insert_dispatch(conn, "ctx_by_worker", "run_o", "task_o", status="dispatched", creator_session_id="a-folder-worker")
    theirs = item_in(conn, w.bia, "working", chat="b-home")
    # PRs, URLs, files and the workers of the bot's own chats are fine.
    result = link(conn, w.ada, theirs, "a-home", ["pr:o/r#9", "dispatch:ctx_ada", "https://example.com/x"])
    assert event_kinds(result) == ["linked"]
    assert result.item["status"] == "working"
    assert result.events[0]["mail"] == "owed"
    for ref in ("ctx_bia", "ctx_plain", "ctx_by_worker", "ctx_nobody"):
        with refused(conn, "not_owner", T.OTHER_DISPATCH.format(n=theirs["number"], id=ref)):
            link(conn, w.ada, theirs, "a-home", [f"dispatch:{ref}"])
    # One bad worker fails the whole call, even beside good ones.
    with refused(conn, "not_owner", T.OTHER_DISPATCH.format(n=theirs["number"], id="ctx_bia")):
        link(conn, w.ada, theirs, "a-home", ["pr:o/r#10", "dispatch:ctx_bia"])
    assert ("pr", "o/r#10") not in {(r["kind"], r["ref"]) for r in istore.get_links(conn, theirs["uid"])}
    # A waiting item of the other bot is not moved by Ada.
    waiting = item_in(conn, w.bia, "waiting", chat="b-home")
    assert link(conn, w.ada, waiting, "a-home", ["dispatch:ctx_ada"]).item["status"] == "waiting"
    closed = item_in(conn, w.bia, "done", chat="b-home")
    with refused(conn, "item_closed", T.OTHER_CLOSED.format(n=closed["number"])):
        link(conn, w.ada, closed, "a-home", ["pr:o/r#11"])


def test_link_bad_refs_and_the_limit(conn, w):
    item = item_in(conn, w.ada, "working")
    with refused(conn, "invalid_argument", T.LINK_EMPTY):
        link(conn, w.ada, item, "a-home", ["  "])
    with refused(conn, "invalid_argument", T.LINK_PR_INVALID.format(value="pr:x")):
        link(conn, w.ada, item, "a-home", ["pr:x"])
    link(conn, w.ada, item, "a-home", [f"f{i}.md" for i in range(1000)])
    with refused(conn, "invalid_argument", T.LINKS_LIMIT):
        link(conn, w.ada, item, "a-home", ["one-more.md"])
    assert len(istore.get_links(conn, item["uid"])) == 1000


# --- The tip on a hard-to-read ask ------------------------------------------------------------


def ask(prompt="Vai?", options=(), **kw):
    return {"prompt": prompt, "options": [{"label": label} for label in options], **kw}


@pytest.mark.parametrize(
    "asks,comment,code",
    [
        ([ask("Qual caminho? Responda **A** ou **B**")], None, "prose_choices"),
        ([ask("Qual? Opções: (a) um (b) dois")], None, "prose_choices"),
        ([ask("Reply A or B?")], None, "prose_choices"),
        ([ask("Qual caminho?", ["um", "dois"])], "Escolha: (a) um", None),  # buttons already hold the choices
        ([ask("Posso seguir")], None, "no_question"),
        ([ask("Posso seguir com o plano", ["sim"]), ask("E agora?")], None, "no_question"),
        ([ask("Posso `ver?` isto")], None, "no_question"),  # a mark inside code is not the question's
        ([ask("Q" + "u" * 139 + "?")], None, "long_question"),
        ([ask("Q" + "u" * 138 + "?")], None, None),
        ([ask("Vai?")], "c" * 301, "long_context"),
        ([ask("Vai?")], "\n".join(f"linha {i}" for i in range(6)), "long_context"),
        ([ask("Vai?")], "\n".join(f"linha {i}" for i in range(5)), None),
        ([ask("Vai?")], "Veja o commit a1b2c3d4e5f6 antes", "jargon"),
        ([ask("Vai?")], "A decisão D4 e o ctx_abc123", "jargon"),
        ([ask("Vai?")], "Veja `a1b2c3d4e5f6` e https://x.io/a1b2c3d4e5f6 e /tmp/a1b2c3d4e5f6", None),
        ([ask("Vai?", ["sim", "não"])], "Contexto curto.", None),
        (None, "Posso seguir?", None),
        (None, "Posso seguir", "no_question"),
        (None, "Responda A ou B? Escolha: (a) um", "prose_choices"),
        (None, "x" * 301 + "?", "long_question"),
        (None, "Curta?\n\n" + "y" * 400, None),
    ],
)
def test_ask_tip_codes(asks, comment, code):
    assert items.ask_codes(asks, comment)[:1] == ([code] if code else [])
    expected = T.CLI_TIPS[code] if code else None
    assert items.ask_tip(asks, comment) == expected


def test_ask_tip_leads_with_the_first_code_by_priority():
    # prose_choices, then no_question, long_question, long_context, jargon.
    hard = [ask("Responda **A** ou **B** sobre o commit a1b2c3d4e5f6")]
    assert items.ask_codes(hard, "c" * 301) == ["prose_choices", "no_question", "long_context", "jargon"]
    assert items.ask_tip(hard, "c" * 301) == T.CLI_TIPS["prose_choices"]


def test_ask_tip_takes_the_whole_ask_as_well(conn):
    whole = {"context": "x" * 301, "questions": [ask("Vai?")]}
    assert items.ask_codes(whole, None) == ["long_context"]


def test_the_tip_comes_back_with_a_needs_you_write(conn, w):
    item = item_in(conn, w.ada, "working")
    result = set_(conn, w.ada, item, status="needs_you", comment="Posso seguir")
    assert result.tip == T.CLI_TIPS["no_question"]
    good = set_(conn, w.ada, item, status="needs_you", comment="Posso seguir?")
    assert good.tip is None
    # Not on a write that changed nothing, nor on another status.
    assert set_(conn, w.ada, good.item, status="needs_you").tip is None
    assert set_(conn, w.ada, good.item, status="in-progress", comment="Posso seguir").tip is None


# --- Minors of the milestone (task 13b) -------------------------------------------------------------


def test_repeated_link_refs_count_once_against_the_limit(conn, w):
    item = item_in(conn, w.ada, "working")
    result = link(conn, w.ada, item, "a-home", ["same.md"] * 1500 + ["other.md"])
    assert [e["kind"] for e in result.events] == ["linked"]
    assert result.events[0]["data"]["links"] == ["file:same.md", "file:other.md"]
    assert len(istore.get_links(conn, item["uid"])) == 2
