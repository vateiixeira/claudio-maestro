"""What follows a write on the items, in the bot service (`BotService.items_written`): the note each
chat shows of a change (RB C.2.5.8), the notice that a bot asked its owner (C.2.5.3), the screens told
and the journal of what closed (C.2.5 and 4.5 of the bots reference)."""

import os
import stat
from contextlib import closing
from datetime import date

import pytest

from bots.test_pending_sends import ready_bot, wait_idle
from claudio_maestro import db
from claudio_maestro.bots import chats, items, items_notes, items_owner, store
from claudio_maestro.bots import items_texts as T
from claudio_maestro.conversation import NoticeItem

pytestmark = pytest.mark.anyio

NOW = 5_000
# One day a local clock reads the same in every time zone of the test machine.
CLOCK = 1_800_000_000.0

NOTE_WORDS = {
    "made": "Adicionou {refs}", "edited": "Atualizou {refs}", "commented": "Comentou em {refs}",
    "linked": "Ligou trabalho a {refs}", "moved": "Moveu {refs} para {Status}",
    "done": "Marcou {refs} como feito", "canceled": "Cancelou {refs}",
    "reopened": "Reabriu {refs} como {Status}", "answered": "Respondeu {refs}",
}
NOTE_ACTOR = {"bot": "", "owner": "Você ", "other_chat": "Outro chat ", "agent": "Outro agente "}


# --- The words ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("actor", sorted(NOTE_ACTOR))
@pytest.mark.parametrize("key", sorted(NOTE_WORDS))
def test_item_note_words(key, actor):
    two = [
        {"uid": "u1", "number": 12, "title": "Um"},
        {"uid": "u2", "number": 13, "title": "Dois"},
    ]
    for refs, chosen in (("#12", two[:1]), ("#12, #13", two)):
        note = items_notes.compose(actor, key, chosen, status="working")
        words = NOTE_WORDS[key].format(refs=refs, Status="In progress")
        assert note == {"actor": actor, "words": words, "items": chosen}
        # With an actor the first letter of the words is lower case: "Você marcou #12 como feito".
        lowered = words[0].lower() + words[1:]
        assert items_notes.line(note) == (NOTE_ACTOR[actor] + (lowered if actor != "bot" else words))


def test_the_words_come_from_the_texts():
    assert T.NOTE_WORDS == NOTE_WORDS and T.NOTE_ACTOR == NOTE_ACTOR


# --- The chats that show a note -----------------------------------------------------------------------


def write(env, chat, operation, *args, **kwargs):
    """One write of the bot's own chat, committed, as the RPC makes it."""
    with closing(env.conn()) as conn, db.transaction(conn):
        bot, chat_id = items.writer(conn, chat)
        return operation(conn, bot, chat_id, *args, **kwargs)


def person(env, operation, *args, **kwargs):
    with closing(env.conn()) as conn, db.transaction(conn):
        return operation(conn, *args, **kwargs)


def notes_of(env, chat: str) -> list[NoticeItem]:
    return [
        item for item in env.sessions.get(chat).builder.items
        if isinstance(item, NoticeItem) and item.item_note is not None
    ]


def lines_of(env, chat: str) -> list[str]:
    return [item.text for item in notes_of(env, chat)]


async def two_bots(env):
    ana = await ready_bot(env, "Ana")
    bia = await ready_bot(env, "Bia")
    return ana, bia


async def side_chat(env, bot):
    chat = await chats.start_side_chat(env.service, bot, title="Lado", first_message="oi")
    await env.sent(chat)
    await wait_idle(env, chat)
    return chat


async def test_the_bots_own_write_shows_in_the_chat_that_made_it(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    chat = ana.chat_session_id
    result = write(env, chat, items.add, title="Pagar a conta", now=NOW)

    await env.service.items_written([result], actor_session=chat)

    [note] = notes_of(env, chat)
    assert note.item_note == {
        "actor": "bot", "words": "Adicionou #1",
        "items": [{"uid": result.item["uid"], "number": 1, "title": "Pagar a conta"}],
    }
    assert note.text == "Adicionou #1" and note.level == "info"
    # A conversation reloaded from the live record keeps it: it is an item of the conversation.
    snapshot = env.sessions.get(chat).snapshot()["items"]
    assert [i["item_note"]["words"] for i in snapshot if i.get("item_note")] == ["Adicionou #1"]
    # The agent is not told: the note is no message, and the chat took nothing to say.
    assert len(await env.sent(chat, 1)) == 1


async def test_each_move_of_the_bot_has_its_words(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    chat = ana.chat_session_id
    number = write(env, chat, items.add, title="Item", now=NOW).item["number"]
    expected = []
    for status, kwargs, words in (
        ("in-progress", {}, "Moveu #1 para In progress"),
        ("waiting", {"note": "o CI"}, "Moveu #1 para Waiting"),
        ("done", {}, "Marcou #1 como feito"),
        ("planned", {}, "Reabriu #1 como Planned"),
        ("canceled", {"reason": "não vale"}, "Cancelou #1"),
    ):
        if status == "canceled":
            result = write(env, chat, items.cancel, number, reason="não vale", now=NOW + 5)
        elif status == "done":
            result = write(env, chat, items.done, number, note=None, now=NOW + 3)
        else:
            result = write(env, chat, items.set_item, number, status=status, now=NOW + 1, **kwargs)
        await env.service.items_written([result], actor_session=chat)
        expected.append(words)
    assert lines_of(env, chat) == expected


async def test_edits_comments_and_links_are_told(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    chat = ana.chat_session_id
    number = write(env, chat, items.add, title="Item", now=NOW).item["number"]
    steps = [
        write(env, chat, items.set_item, number, description="Mais detalhes", now=NOW + 1),
        write(env, chat, items.comment, number, text="Olhei", files=None, now=NOW + 2),
        write(env, chat, items.link, number, ["pr:o/r#1"], now=NOW + 3),
        # A write that changes nothing has no events and no note.
        write(env, chat, items.set_item, number, description="Mais detalhes", now=NOW + 4),
    ]
    for result in steps:
        await env.service.items_written([result], actor_session=chat)
    assert lines_of(env, chat) == ["Atualizou #1", "Comentou em #1", "Ligou trabalho a #1"]


async def test_the_person_and_the_other_chats_show_where_the_mail_lands(bot_env):
    env = bot_env
    ana, bia = await two_bots(env)
    home = ana.chat_session_id
    side = await side_chat(env, ana)
    rival = bia.chat_session_id
    number = write(env, home, items.add, title="Item", now=NOW).item["number"]

    # The person marks it done: the chat that owns it says so, with "Você".
    result = person(
        env, items_owner.owner_status, [number], "working", note=None, reason=None, comment=None, now=NOW + 1
    )
    await env.service.items_written(result, actor_session=None)
    assert lines_of(env, home) == ["Você moveu #1 para In progress"]
    assert notes_of(env, home)[0].item_note["actor"] == "owner"

    # Another chat of the same bot comments: the item's chat reads "Outro chat", the author "Comentou".
    result = write(env, side, items.comment, number, text="ola", files=None, now=NOW + 2)
    await env.service.items_written([result], actor_session=side)
    assert lines_of(env, side) == ["Comentou em #1"]
    assert lines_of(env, home)[-1] == "Outro chat comentou em #1"

    # Another agent links its own PR: "Outro agente" in the chat that owns the item.
    result = write(env, rival, items.link, number, ["pr:o/r#2"], now=NOW + 3)
    await env.service.items_written([result], actor_session=rival)
    assert lines_of(env, rival) == ["Ligou trabalho a #1"]
    assert lines_of(env, home)[-1] == "Outro agente ligou trabalho a #1"
    assert notes_of(env, home)[-1].item_note["actor"] == "agent"


async def test_the_chat_of_the_item_gone_the_home_chat_shows_it(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    home = ana.chat_session_id
    side = await side_chat(env, ana)
    number = write(env, side, items.add, title="Item", now=NOW).item["number"]
    await env.sessions.update(side, finished=True)

    result = person(
        env, items_owner.owner_status, [number], "done", note=None, reason=None, comment=None, now=NOW + 1
    )
    await env.service.items_written(result, actor_session=None)

    assert lines_of(env, home) == ["Você marcou #1 como feito"]
    assert lines_of(env, side) == []


async def test_one_note_for_the_items_one_change_moved(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    home = ana.chat_session_id
    for title in ("Um", "Dois", "Três"):
        write(env, home, items.add, title=title, now=NOW)
    result = person(
        env, items_owner.owner_status, [1, 2, 3], "done", note=None, reason=None, comment=None, now=NOW + 1
    )
    await env.service.items_written(result, actor_session=None)
    [note] = notes_of(env, home)
    assert note.text == "Você marcou #1, #2, #3 como feito"
    assert [i["number"] for i in note.item_note["items"]] == [1, 2, 3]


async def test_an_answer_and_what_has_no_note(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    home = ana.chat_session_id
    number = write(env, home, items.add, title="Item", now=NOW).item["number"]
    result = write(
        env, home, items.set_item, number, status="needs-you", now=NOW + 1,
        asks=[{"prompt": "Qual?", "options": [{"label": "A"}]}],
    )
    await env.service.items_written([result], actor_session=home)
    answered = person(
        env, items_owner.owner_comment, number, text="A", images=[], plain=False, answers=None,
        skipped=[], request_id=None, now=NOW + 2,
    )
    await env.service.items_written([answered], actor_session=None)
    snoozed = person(
        env, items_owner.owner_snooze, number, until=NOW + 10 * 86_400_000,
        seen_event=answered.item["last_event_id"], now=NOW + 3,
    )
    await env.service.items_written([snoozed], actor_session=None)
    assert lines_of(env, home) == ["Moveu #1 para Needs you", "Você respondeu #1"]


async def test_no_note_without_a_conversation_to_show_it(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    home = ana.chat_session_id
    result = write(env, home, items.add, title="Item", now=NOW)
    env.sessions.add_item_note("00000000-0000-4000-8000-000000000000", "x", {"actor": "bot"})
    env.sessions.add_item_note(home, "x", {"actor": "bot"})
    assert lines_of(env, home) == ["x"]
    await env.service.items_written([result], actor_session="ffffffff-ffff-4fff-8fff-ffffffffffff")
    assert env.sessions.get(home) is not None


# --- The question of the bot --------------------------------------------------------------------------

ASK = [{"prompt": "Qual caminho?", "options": [{"label": "A"}, {"label": "B"}]}]


def asked(env):
    seen: list[tuple[str, dict]] = []
    env.service.on_event = lambda type_, data: seen.append((type_, data))
    return seen


def ask(env, chat, number, **kwargs):
    return write(env, chat, items.set_item, number, status="needs-you", now=NOW + 1, **kwargs)


async def test_asked_you_respects_switches(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    chat = ana.chat_session_id
    seen = asked(env)
    number = write(env, chat, items.add, title="Escolher", now=NOW).item["number"]

    async def asking(**kwargs):
        seen.clear()
        result = ask(env, chat, number, **kwargs)
        await env.service.items_written([result], actor_session=chat)
        write(env, chat, items.set_item, number, status="in-progress", now=NOW + 2)
        return [data for type_, data in seen if type_ == "bots.item_asked"], result

    # An ask: the first line of its first question.
    [data], result = await asking(asks=ASK)
    status = [e for e in result.events if e["kind"] == "status"][-1]
    assert data == {
        "botId": ana.id, "uid": result.item["uid"], "number": 1, "title": "Escolher",
        "question": "Qual caminho?", "eventId": f"e{status['id']}",
    }
    # A question in plain words: its first line.
    [data], _ = await asking(comment="Primeiro isso?\nDepois aquilo.")
    assert data["question"] == "Primeiro isso?"
    # The bots.items_changed goes with it, once.
    seen.clear()
    result = ask(env, chat, number, asks=ASK)
    await env.service.items_written([result], actor_session=chat)
    assert [type_ for type_, _ in seen] == ["bots.item_asked", "bots.items_changed"]
    write(env, chat, items.set_item, number, status="in-progress", now=NOW + 2)

    with closing(env.conn()) as conn:
        original = store.get_bot(conn, ana.id).notifications

    async def with_switch(**changes):
        with closing(env.conn()) as conn:
            store.update_bot(conn, ana.id, notifications={**original, **changes})
        env.service._load()
        got, _ = await asking(asks=ASK)
        return got

    assert await with_switch(needsPermission=False) == []
    assert await with_switch(needsPermission=True, muted=True) == []
    assert len(await with_switch(muted=False)) == 1
    with closing(env.conn()) as conn:
        store.update_bot(conn, ana.id, paused=True)
    env.service._load()
    assert (await asking(asks=ASK))[0] == []


async def test_the_person_moving_to_needs_you_asks_nothing(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    chat = ana.chat_session_id
    seen = asked(env)
    number = write(env, chat, items.add, title="Item", now=NOW).item["number"]
    result = person(
        env, items_owner.owner_status, [number], "needs_you", note=None, reason=None, comment=None, now=NOW + 1
    )
    await env.service.items_written(result, actor_session=None)
    assert [type_ for type_, _ in seen] == ["bots.items_changed"]
    # A write that moves nowhere asks nothing either.
    seen.clear()
    result = write(env, chat, items.comment, number, text="oi", files=None, now=NOW + 2)
    await env.service.items_written([result], actor_session=chat)
    assert [type_ for type_, _ in seen] == ["bots.items_changed"]


# --- The journal --------------------------------------------------------------------------------------


def journal(env, bot) -> str | None:
    home = env.service.home_of(bot)
    month = date.fromtimestamp(CLOCK).strftime("%Y-%m")
    path = home / "memory" / "journal" / f"{month}.md"
    return path.read_text(encoding="utf-8") if path.exists() else None


async def test_journal_on_close(bot_env):
    env = bot_env
    env.service.clock = lambda: CLOCK
    ana = await ready_bot(env, "Ana")
    chat = ana.chat_session_id
    day = date.fromtimestamp(CLOCK).isoformat()
    month = day[:7]
    number = write(env, chat, items.add, title='Corrigir "o" [bug] | `agora`', now=NOW).item["number"]

    # Opening and moving write nothing.
    result = write(env, chat, items.set_item, number, status="in-progress", now=NOW + 1)
    await env.service.items_written([result], actor_session=chat)
    assert journal(env, ana) is None

    write(env, chat, items.link, number, ["pr:o/r#47", "pr:p/q#47", "pr:o/r#9"], now=NOW + 2)
    result = write(env, chat, items.done, number, note=None, now=NOW + 3)
    await env.service.items_written([result], actor_session=chat)
    head = f"- {day} | item #{number} | done | "
    lines = journal(env, ana).splitlines()
    assert lines[0] == f"# Journal {month}"
    # One line per PR, by its number, or by its whole reference when two share one (the order is the
    # links', not the test's).
    assert sorted(lines[1:]) == sorted([
        f"{head}PR o/r#47 | Corrigir o bug / agora",
        f"{head}PR p/q#47 | Corrigir o bug / agora",
        f"{head}PR #9 | Corrigir o bug / agora",
    ])
    # The same close again (a reopened item closed the same day, or the news told twice): once.
    await env.service.items_written([result], actor_session=chat)
    assert journal(env, ana).count(f"item #{number}") == 3

    # A canceled item, closed by the person, with no PR.
    other = write(env, chat, items.add, title="Outro", now=NOW + 4).item["number"]
    closed = person(
        env, items_owner.owner_status, [other], "canceled", note=None, reason="não vale", comment=None, now=NOW + 5
    )
    await env.service.items_written(closed, actor_session=None)
    assert journal(env, ana).splitlines()[-1] == f"- {day} | item #{other} | canceled | Outro"


async def test_journal_title_is_one_clean_line_of_at_most_120(bot_env):
    env = bot_env
    env.service.clock = lambda: CLOCK
    ana = await ready_bot(env, "Ana")
    chat = ana.chat_session_id
    number = write(env, chat, items.add, title=("palavra  " * 20).strip(), now=NOW).item["number"]
    result = write(env, chat, items.done, number, note=None, now=NOW + 1)
    await env.service.items_written([result], actor_session=chat)
    line = journal(env, ana).splitlines()[-1]
    title = line.rsplit(" | ", 1)[1]
    assert 100 < len(title) <= 120 and "  " not in line and title.startswith("palavra palavra")


async def test_journal_refuses_a_fifo_or_a_link_in_place_of_the_month_file(bot_env, caplog):
    env = bot_env
    env.service.clock = lambda: CLOCK
    ana = await ready_bot(env, "Ana")
    chat = ana.chat_session_id
    seen = asked(env)
    month = date.fromtimestamp(CLOCK).strftime("%Y-%m")
    folder = env.service.home_of(ana) / "memory" / "journal"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{month}.md"
    outside = env.data_dir / "alvo.md"
    outside.write_text("intacto\n", encoding="utf-8")

    for index, make in enumerate((lambda: os.mkfifo(target), lambda: target.symlink_to(outside))):
        make()
        number = write(env, chat, items.add, title=f"Item {index}", now=NOW).item["number"]
        result = write(env, chat, items.done, number, note=None, now=NOW + 1)
        seen.clear()
        caplog.clear()
        # The write was committed and the screens told: the journal never takes the write down.
        await env.service.items_written([result], actor_session=chat)
        assert ("bots.items_changed", {"botId": ana.id}) in seen
        assert any("diário" in record.getMessage().lower() for record in caplog.records)
        assert outside.read_text(encoding="utf-8") == "intacto\n"
        if index == 0:
            assert stat.S_ISFIFO(os.lstat(target).st_mode)
        target.unlink()
    assert not target.exists()


async def test_journal_of_a_bot_whose_folder_is_not_ours_is_only_logged(bot_env, caplog):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    chat = ana.chat_session_id
    seen = asked(env)
    number = write(env, chat, items.add, title="Item", now=NOW).item["number"]
    result = write(env, chat, items.done, number, note=None, now=NOW + 1)
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("UPDATE bots SET folder = '../fora' WHERE id = ?", (ana.id,))
    env.service._load()
    await env.service.items_written([result], actor_session=chat)
    assert ("bots.items_changed", {"botId": ana.id}) in seen
    assert any("diário" in record.getMessage().lower() for record in caplog.records)
    assert not (env.data_dir / "fora").exists() and not (env.data_dir.parent / "fora").exists()
