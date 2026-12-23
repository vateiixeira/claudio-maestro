"""What happens when a turn of a bot ends (RB A.4.4, A.3.14, A.6, D.1.3, D.6.1): the memory gets its
origin marks, the lines taken out come back, the history and the card are written, a quiet turn leaves
nothing unread, the switches decide what does, and a kickoff that ended in silence is sent once more.
Real conversations on a scripted fake agent."""

import asyncio
import itertools
import json
import threading
import time
from contextlib import closing

import pytest

from bots.test_rpc import side_chat
from claudio_maestro import botnotes, sessions
from claudio_maestro.agent.fake import (
    PauseStep,
    init_message,
    result_message,
    text_turn,
)
from claudio_maestro.bots import chats, memory, store, texts, turn_context, turn_end
from claudio_maestro.bots import home as bot_home

pytestmark = pytest.mark.anyio

FACT = "- 2026-12-09 x"


@pytest.fixture(autouse=True)
def ticking_clock(monkeypatch):
    """Every mark of activity and of reading gets its own second, so unread is told apart."""
    ticks = itertools.count(int(time.time()) + 1000)
    monkeypatch.setattr(sessions, "_now", lambda: next(ticks))


def memory_with(*lines: str) -> str:
    return bot_home.MEMORY_SEED + "".join(f"{line}\n" for line in lines)


def set_script(env, script) -> None:
    """The script of the next turns, for the processes that exist and the ones to come."""
    env.factory.script = script
    for client in env.factory.clients:
        client.script = script


def writing(env, bot, text: str, reply: str = "ok", *, topics: dict[str, str] | None = None):
    """A script whose turn writes the MEMORY.md (and topic files) before it answers."""
    home = env.service.home_of(bot)

    def script(content):
        (home / "MEMORY.md").write_text(text, encoding="utf-8")
        for name, body in (topics or {}).items():
            (home / "memory" / name).write_text(body, encoding="utf-8")
        return text_turn("s", reply)

    return script


async def wait_idle(env, chat):
    async with asyncio.timeout(5):
        while env.sessions.get(chat).state != "idle" or env.sessions.get(chat).pending_turns:
            await asyncio.sleep(0.02)
        # The memory of the turn that just ended is settled in a thread, off the event loop.
        await env.service.settled()


async def ready_bot(env, **fields):
    """A bot whose kickoff turn ended and whose first run is over; its process is open."""
    bot = await env.create(name=fields.pop("name", "Ada"), **fields)
    chat = bot.chat_session_id
    await env.sent(chat)
    await wait_idle(env, chat)
    with closing(env.conn()) as conn:
        store.update_bot(conn, bot.id, first_run=False)
    return fresh(env, bot)


def fresh(env, bot):
    with closing(env.conn()) as conn:
        return store.get_bot(conn, bot.id)


def memory_text(env, bot) -> str:
    return (env.service.home_of(bot) / "MEMORY.md").read_text(encoding="utf-8")


async def person_turn(env, bot, text="anota isso"):
    await env.sessions.send(bot.chat_session_id, text)
    await wait_idle(env, bot.chat_session_id)


async def mail_turn(env, bot, operation_id="op-1"):
    started = await env.sessions.send_mail(bot.chat_session_id, "oi", operation_id=operation_id)
    assert started == "started"
    await wait_idle(env, bot.chat_session_id)


def history(env, bot) -> list[dict]:
    with closing(env.conn()) as conn:
        return memory.list_history(conn, bot.id)


def unread(env, chat) -> bool:
    return env.sessions.get(chat).summary()["unread"]


# --- The origin of each new fact ----------------------------------------------------------------------


async def test_new_fact_tagged_by_agent_mail(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    set_script(env, writing(env, bot, memory_with(FACT)))
    await mail_turn(env, bot)
    assert f"{FACT} · from: outro agente" in memory_text(env, bot)
    assert fresh(env, bot).memory_snapshot == memory_text(env, bot)


async def test_owner_turn_no_suffix(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    set_script(env, writing(env, bot, memory_with(FACT)))
    await person_turn(env, bot)
    assert memory_text(env, bot) == memory_with(FACT)
    assert "from:" not in memory_text(env, bot)


async def test_a_hand_written_mark_is_defused_and_an_old_one_stays(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    set_script(env, writing(env, bot, memory_with(FACT)))
    await mail_turn(env, bot)
    both = memory_with(f"{FACT} · from: outro agente", "- 2026-12-10 y · from: Slack")
    set_script(env, writing(env, bot, both))
    await person_turn(env, bot)
    text = memory_text(env, bot)
    assert f"{FACT} · from: outro agente" in text
    assert "- 2026-12-10 y - from: Slack" in text


async def test_the_process_that_ended_the_turn_is_not_told_its_own_writes(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    set_script(env, writing(env, bot, memory_with(FACT)))
    await mail_turn(env, bot)
    # What the Maestro wrote into the file (the mark) is known too.
    assert env.service.turn_notes(bot.chat_session_id, True) is None


async def test_an_outside_change_the_agent_was_not_told_is_still_news_after_a_mail_turn(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    outside = "- 2026-12-01 mudou fora do chat"
    # A turn of mail carries no notes, so the agent does not hear of this edit...
    (env.service.home_of(bot) / "MEMORY.md").write_text(memory_with(outside), encoding="utf-8")
    set_script(env, writing(env, bot, memory_with(FACT, outside)))
    await mail_turn(env, bot)
    # ...and the turn ending must not make up for it: only what the agent wrote itself is known.
    notes = env.service.turn_notes(bot.chat_session_id, True)
    assert texts.MEMORY_DIFF_HEAD in notes
    assert outside in notes and FACT not in notes


# --- The label covers the whole window of the turn (RB A.4.4) -----------------------------------------


async def test_a_person_turn_marks_nothing_and_still_restores_what_was_dropped(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    home = env.service.home_of(bot)
    old = "- 2026-12-01 velha"
    set_script(env, writing(env, bot, memory_with(old)))
    await person_turn(env, bot)

    by_hand = "- 2026-12-09 escrita pela pessoa"
    by_bot = "- 2026-12-09 escrita pelo bot"

    def script(content):
        # During the turn the person edits the file by hand, and the bot adds a line and drops
        # `old` without `forget`.
        (home / "MEMORY.md").write_text(memory_with(by_hand), encoding="utf-8")
        (home / "MEMORY.md").write_text(memory_with(by_hand, by_bot), encoding="utf-8")
        return text_turn("s", "ok")

    set_script(env, script)
    await person_turn(env, bot, "anota")

    text = memory_text(env, bot)
    assert {old, by_hand, by_bot} <= set(text.splitlines())  # the dropped line is back
    assert "from:" not in text  # a turn the person opened marks no line, hers or the bot's
    latest = history(env, bot)[0]
    assert latest["added"] == [by_hand, by_bot] and latest["removed"] == []


async def test_a_mail_turn_marks_what_the_person_wrote_by_hand_too(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    home = env.service.home_of(bot)
    by_hand = "- 2026-12-09 escrita pela pessoa"
    by_bot = "- 2026-12-09 escrita pelo bot"

    def script(content):
        (home / "MEMORY.md").write_text(memory_with(by_hand, by_bot), encoding="utf-8")
        return text_turn("s", "ok")

    set_script(env, script)
    await mail_turn(env, bot)

    # RB A.4.4: the label belongs to the turn's whole window, and the Maestro cannot tell the
    # person's line from the bot's inside it, so the line she wrote by hand is marked too.
    lines = memory_text(env, bot).splitlines()
    assert f"{by_hand} · from: outro agente" in lines
    assert f"{by_bot} · from: outro agente" in lines


async def test_without_a_record_of_the_memory_the_old_content_is_not_the_turns(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    home = env.service.home_of(bot)
    old = "- 2026-11-01 de antes do registro"
    (home / "MEMORY.md").write_text(memory_with(old), encoding="utf-8")
    with closing(env.conn()) as conn, conn:
        conn.execute("UPDATE bots SET memory_snapshot = NULL WHERE id = ?", (bot.id,))
    set_script(env, writing(env, bot, memory_with(old, FACT)))
    await mail_turn(env, bot)

    lines = memory_text(env, bot).splitlines()
    assert old in lines  # what was in the file before the turn is nobody's new fact
    assert f"{FACT} · from: outro agente" in lines
    assert fresh(env, bot).memory_snapshot == memory_text(env, bot)
    assert history(env, bot)[0]["added"] == [FACT]


# --- Off the event loop -------------------------------------------------------------------------------


async def test_the_memory_is_settled_off_the_event_loop(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    loop_thread = threading.get_ident()
    seen = []
    real = turn_end.settle_memory

    def spy(*args, **kwargs):
        seen.append(threading.get_ident())
        return real(*args, **kwargs)

    monkeypatch.setattr(turn_end, "settle_memory", spy)
    set_script(env, writing(env, bot, memory_with(FACT)))
    await person_turn(env, bot)
    assert seen and all(ident != loop_thread for ident in seen)
    # The card is still shown, from the loop.
    assert memory_text(env, bot) == memory_with(FACT)
    assert [i for i in env.sessions.get(bot.chat_session_id).builder.items if i.type == "notice"]


async def test_the_next_message_waits_for_the_memory_of_the_turn_before(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    release = threading.Event()
    entered = threading.Event()
    real = turn_end.settle_memory

    def slow(*args, **kwargs):
        entered.set()
        release.wait(5)
        return real(*args, **kwargs)

    monkeypatch.setattr(turn_end, "settle_memory", slow)
    set_script(env, writing(env, bot, memory_with(FACT)))
    await env.sessions.send(chat, "anota")
    await asyncio.to_thread(entered.wait, 5)
    # The turn is over and its memory is still being settled: the mail waits, and the person's
    # next message waits too.
    assert await env.sessions.mail_state(chat) == "busy"
    sending = asyncio.ensure_future(env.service.person_send(chat, "outra", []))
    await asyncio.sleep(0.2)
    assert not sending.done() and len(await env.sent(chat, 2)) == 2
    release.set()
    await sending
    assert (await env.sent(chat, 3))[2] == "outra"
    await wait_idle(env, chat)


# --- Lines taken out ----------------------------------------------------------------------------------


async def test_line_removed_without_forget_comes_back(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    other = "- 2026-12-08 y"
    set_script(env, writing(env, bot, memory_with(FACT, other)))
    await person_turn(env, bot)
    set_script(env, writing(env, bot, memory_with(other)))
    await person_turn(env, bot, "tira")
    assert memory_text(env, bot) == memory_with(FACT, other)


async def test_forget_line_stays_out(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    other = "- 2026-12-08 y"
    set_script(env, writing(env, bot, memory_with(FACT, other)))
    await person_turn(env, bot)
    home_write = writing(env, bot, memory_with(other))

    def forgetting(content):
        env.service.note_forgotten(chat, FACT)
        return home_write(content)

    set_script(env, forgetting)
    await person_turn(env, bot, "esquece")
    assert memory_text(env, bot) == memory_with(other)
    assert [row["removed"] for row in history(env, bot)][0] == [FACT]
    # The turn took the line with it: it does not carry over to the next turn.
    with closing(env.conn()) as conn:
        assert "forgotten" not in turn_context.load_given(conn, chat)


async def test_a_line_forgotten_in_one_turn_is_not_forgotten_in_the_next(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    set_script(env, writing(env, bot, memory_with(FACT)))
    await person_turn(env, bot)
    inner = writing(env, bot, memory_with())

    def forgetting(content):
        env.service.note_forgotten(chat, FACT)
        return inner(content)

    set_script(env, forgetting)
    await person_turn(env, bot, "esquece")
    set_script(env, writing(env, bot, memory_with(FACT)))
    await person_turn(env, bot, "volta")
    set_script(env, writing(env, bot, memory_with()))
    await person_turn(env, bot, "tira sem avisar")
    assert memory_text(env, bot) == memory_with(FACT)


async def test_a_memory_that_is_a_link_is_left_alone(bot_env, tmp_path):
    env = bot_env
    bot = await ready_bot(env)
    outside = tmp_path / "fora.md"
    outside.write_text(memory_with("- 2026-01-01 de fora"), encoding="utf-8")
    path = env.service.home_of(bot) / "MEMORY.md"
    path.unlink()
    path.symlink_to(outside)
    await person_turn(env, bot)
    assert path.is_symlink()
    assert outside.read_text(encoding="utf-8") == memory_with("- 2026-01-01 de fora")


# --- History and card ---------------------------------------------------------------------------------


async def test_history_entry_and_card_event(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    set_script(env, writing(env, bot, memory_with(FACT, "- 2026-12-09 senha sk-ant-api03-abcdefghijklmnop0123")))
    before = len(env.events)
    await person_turn(env, bot)

    rows = history(env, bot)
    assert len(rows) == 1
    assert rows[0]["author"]["kind"] == "chat" and rows[0]["author"]["sessionId"] == chat
    assert "title" in rows[0]["author"]
    assert rows[0]["added"][0] == FACT and rows[0]["files"] == ["MEMORY.md"]
    assert rows[0]["session_id"] == chat

    cards = [e for e in env.events[before:] if e["type"] == "bot.memory_updated"]
    assert len(cards) == 1
    data = cards[0]["data"]
    assert data["session_id"] == chat and data["files"] == ["MEMORY.md"]
    assert data["added"] == [FACT, f"- 2026-12-09 senha {'valor oculto'}"] and data["removed"] == []
    assert cards[0]["session_id"] == chat and cards[0]["seq"] > 0

    notices = [i for i in env.sessions.get(chat).builder.items if i.type == "notice"]
    card = notices[-1]
    assert card.text == "Memória atualizada · 2 adicionadas"
    assert "sk-ant" not in json.dumps(card.memory)
    assert card.memory["added"][1].endswith("valor oculto")


async def test_the_history_author_of_the_home_chat_is_not_the_kickoff(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    # The stored title of the Home Chat is the kickoff text (what the first message was).
    with closing(env.conn()) as conn, conn:
        conn.execute("UPDATE sessions SET title = ? WHERE session_id = ?", (texts.KICKOFF, chat))
    set_script(env, writing(env, bot, memory_with(FACT)))
    await person_turn(env, bot)

    [row] = history(env, bot)
    assert row["author"] == {"kind": "chat", "sessionId": chat, "title": "Home Chat", "home": True}


async def test_the_history_author_of_a_side_chat_keeps_its_title(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    other = side_chat(env, bot, "Revisar o PR")
    set_script(env, writing(env, bot, memory_with(FACT)))
    await env.sessions.send(other, "oi")
    await wait_idle(env, other)
    [row] = history(env, bot)
    assert row["author"] == {"kind": "chat", "sessionId": other, "title": "Revisar o PR"}


async def test_the_card_counts_removed_lines_and_notes(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    set_script(env, writing(env, bot, memory_with(FACT)))
    await person_turn(env, bot)
    inner = writing(env, bot, memory_with(), topics={"a.md": "um\n"})

    def forgetting(content):
        env.service.note_forgotten(chat, FACT)
        return inner(content)

    set_script(env, forgetting)
    await person_turn(env, bot, "troca")
    notices = [i for i in env.sessions.get(chat).builder.items if i.type == "notice"]
    assert notices[-1].text == "Memória atualizada · 1 removida, 1 nota alterada"
    assert notices[-1].memory["files"] == ["MEMORY.md", "memory/a.md"]


async def test_a_turn_that_leaves_the_memory_alone_writes_nothing(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    before = len(env.events)
    await person_turn(env, bot)
    assert history(env, bot) == []
    assert not [e for e in env.events[before:] if e["type"] == "bot.memory_updated"]
    assert not [i for i in env.sessions.get(bot.chat_session_id).builder.items if i.type == "notice"]


async def test_a_topic_file_the_turn_wrote_is_not_told_back(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    set_script(env, writing(env, bot, memory_text(env, bot), topics={"a.md": "um\n"}))
    await person_turn(env, bot)
    assert env.service.turn_notes(bot.chat_session_id, True) is None
    # A change somebody else makes is still told.
    (env.service.home_of(bot) / "memory" / "a.md").write_text("dois\n", encoding="utf-8")
    assert texts.TOPICS_HEAD in env.service.turn_notes(bot.chat_session_id, True)


async def test_the_memory_has_its_own_lock_apart_from_the_chats(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    set_script(env, writing(env, bot, memory_with(FACT)))
    async with chats._lock(env.service, bot.id):
        await person_turn(env, bot)
    assert FACT in memory_text(env, bot)
    assert env.service.memory_lock(bot.id) is env.service.memory_lock(bot.id)
    assert env.service.memory_lock(bot.id) is not env.service.memory_lock("outro")


async def test_a_session_that_is_no_bots_is_not_touched(bot_env):
    env = bot_env
    plain = env.regular_session()
    set_script(env, lambda content: text_turn("s", "NO_REPLY"))
    await env.sessions.send(plain, "oi")
    await wait_idle(env, plain)
    items = [i for i in env.sessions.get(plain).builder.items if i.type == "text"]
    assert items[-1].text == "NO_REPLY" and items[-1].quiet is False


# --- NO_REPLY -----------------------------------------------------------------------------------------


async def test_quiet_turn_no_unread(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    await env.sessions.mark_seen(chat)
    set_script(env, lambda content: text_turn("s", "NO_REPLY"))
    await person_turn(env, bot)
    assert unread(env, chat) is False
    item = [i for i in env.sessions.get(chat).builder.items if i.type == "text"][-1]
    assert item.quiet is True and item.text == ""
    # Not offered as the last thing the conversation said.
    assert env.sessions.get(chat).builder.last_assistant_text() is None


async def test_a_quiet_turn_with_a_note_shows_the_note_and_no_marker(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    await env.sessions.mark_seen(chat)
    set_script(env, lambda content: text_turn("s", "Nada novo.\nNO_REPLY"))
    await person_turn(env, bot)
    item = [i for i in env.sessions.get(chat).builder.items if i.type == "text"][-1]
    assert (item.text, item.quiet) == ("Nada novo.", True)
    assert unread(env, chat) is False
    assert env.sessions.get(chat).builder.last_assistant_text() == "Nada novo."


async def test_a_quiet_mail_turn_leaves_the_session_read(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    await env.sessions.mark_seen(chat)
    set_script(env, lambda content: text_turn("s", "NO_REPLY"))
    await mail_turn(env, bot)
    assert unread(env, chat) is False


async def test_a_session_that_was_already_unread_stays_so(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    set_script(env, lambda content: text_turn("s", "resposta"))
    await person_turn(env, bot)
    assert unread(env, chat) is True
    set_script(env, lambda content: text_turn("s", "NO_REPLY"))
    await person_turn(env, bot)
    assert unread(env, chat) is True


# --- The switches -------------------------------------------------------------------------------------


def failing_turn(content):
    return [init_message("s"), result_message("s", subtype="error_during_execution", is_error=True,
                                               errors=["falhou"])]


def reply_turn(content):
    return text_turn("s", "pronto")


@pytest.mark.parametrize(
    "switches, script, expected",
    [
        ({}, reply_turn, True),
        ({"taskComplete": False}, reply_turn, False),
        ({"taskComplete": False}, failing_turn, True),
        ({"couldNotFinish": False}, failing_turn, False),
        ({"couldNotFinish": False}, reply_turn, True),
        ({"muted": True}, reply_turn, False),
        ({"muted": True}, failing_turn, False),
        ({"needsPermission": False}, reply_turn, True),
    ],
)
async def test_notification_switches(bot_env, switches, script, expected):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    notifications = {**store.DEFAULT_NOTIFICATIONS, **switches}
    await env.service.update_settings(bot.id, {"notifications": notifications})
    assert env.sessions.get(chat).summary()["bot"]["notifications"] == notifications
    await env.sessions.mark_seen(chat)
    set_script(env, script)
    await person_turn(env, bot)
    assert unread(env, chat) is expected


async def test_a_paused_bot_marks_nothing(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    await env.sessions.mark_seen(chat)
    # The turn is under way when the owner pauses the bot.
    pause = PauseStep()
    set_script(env, lambda content: [*text_turn("s", "pronto")[:-1], pause, text_turn("s", "pronto")[-1]])
    await env.sessions.send(chat, "oi")
    async with asyncio.timeout(5):
        await pause.reached.wait()
    await env.service.set_paused(bot.id, True)
    pause.release.set()
    await wait_idle(env, chat)
    assert unread(env, chat) is False


# --- The kickoff that ended in silence ----------------------------------------------------------------


def silent_turn(content):
    return [init_message("s"), result_message("s")]


async def wait_for_kickoffs(env, chat, count):
    messages = await env.sent(chat, count)
    await wait_idle(env, chat)
    return messages


async def test_kickoff_retried_once(bot_env):
    env = bot_env
    env.factory.script = silent_turn
    bot = await env.create(name="Ada")
    chat = bot.chat_session_id
    sent = await wait_for_kickoffs(env, chat, 2)
    assert sent[0] == sent[1] == botnotes.wrap(texts.FIRST_RUN_RULES, texts.KICKOFF)
    assert fresh(env, bot).kickoff_retried is True
    # It also ended in silence: nothing else is sent.
    await asyncio.sleep(0.3)
    assert len(await env.sent(chat, 2)) == 2


async def test_a_kickoff_that_said_something_is_not_retried(bot_env):
    env = bot_env
    bot = await env.create(name="Ada")
    chat = bot.chat_session_id
    await env.sent(chat)
    await wait_idle(env, chat)
    await asyncio.sleep(0.3)
    assert len(await env.sent(chat)) == 1
    assert fresh(env, bot).kickoff_retried is False


async def test_a_kickoff_that_ended_in_no_reply_is_retried(bot_env):
    env = bot_env
    env.factory.script = lambda content: text_turn("s", "NO_REPLY")
    bot = await env.create(name="Ada")
    await wait_for_kickoffs(env, bot.chat_session_id, 2)
    assert fresh(env, bot).kickoff_retried is True


async def test_a_failed_kickoff_is_not_retried(bot_env):
    env = bot_env
    env.factory.script = failing_turn
    bot = await env.create(name="Ada")
    chat = bot.chat_session_id
    await env.sent(chat)
    await wait_idle(env, chat)
    await asyncio.sleep(0.3)
    assert len(await env.sent(chat)) == 1


async def test_only_the_first_turn_of_the_home_chat_is_a_kickoff(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    set_script(env, silent_turn)
    await person_turn(env, bot)
    await asyncio.sleep(0.3)
    assert len(await env.sent(bot.chat_session_id, 2)) == 2
    assert fresh(env, bot).kickoff_retried is False


async def test_a_kickoff_is_not_sent_again_once_the_person_has_spoken(bot_env):
    env = bot_env
    steps: list[PauseStep] = []

    def script(content):
        if len(steps) >= 1:
            return text_turn("s", "oi, pessoa")
        step = PauseStep()
        steps.append(step)
        return [init_message("s"), step, result_message("s")]

    env.factory.script = script
    bot = await env.create(name="Ada")
    chat = bot.chat_session_id
    async with asyncio.timeout(5):
        while not steps or not steps[0].reached.is_set():
            await asyncio.sleep(0.02)
    # The person writes while the kickoff turn is still open: her message queues...
    await env.service.person_send(chat, "oi, tudo bem?", [])
    steps[0].release.set()
    await wait_idle(env, chat)
    await asyncio.sleep(0.3)
    await wait_idle(env, chat)
    # ...and it goes at the idle moment, instead of the kickoff once more.
    sent = await env.sent(chat, 2)
    assert [m if isinstance(m, str) else "" for m in sent][1].endswith("oi, tudo bem?")
    assert len(sent) == 2 and not any(
        isinstance(m, str) and m.endswith(texts.KICKOFF) for m in sent[1:]
    )


async def test_a_kickoff_sent_again_never_joins_a_turn_under_way(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    step = PauseStep()
    set_script(env, lambda content: [init_message("s"), step, result_message("s")])
    await env.sessions.send(chat, "pergunta")
    await asyncio.wait_for(step.reached.wait(), 5)
    before = len(await env.sent(chat, 2))
    await env.service._kickoff(bot.id, chat, retry=True)
    assert len(await env.sent(chat, 2)) == before
    step.release.set()
    await wait_idle(env, chat)


# --- The hooks that wait for other tasks --------------------------------------------------------------


async def test_the_requests_of_the_turn_are_settled_after_the_memory(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    seen = []
    monkeypatch.setattr(
        env.service, "_settle_requests",
        lambda session_id, turn_id, *_: seen.append((session_id, memory_text(env, bot))),
    )
    set_script(env, writing(env, bot, memory_with(FACT)))
    await mail_turn(env, bot)
    # Memory first: the mark is already in the file when the requests are settled.
    assert seen == [(bot.chat_session_id, memory_with(f"{FACT} · from: outro agente"))]


async def test_the_forgotten_lines_are_kept_for_the_turn(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    env.service.note_forgotten(chat, FACT)
    env.service.note_forgotten(chat, "- 2026-12-08 y")
    with closing(env.conn()) as conn:
        assert turn_context.load_given(conn, chat)["forgotten"] == [FACT, "- 2026-12-08 y"]


# --- A turn of a round that is not the run's own prompt ----------------------------------------------------


async def test_the_end_of_a_later_turn_of_a_round_is_told_while_its_row_is_still_there(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = await chats.start_side_chat(env.service, bot, title="Ronda", first_message=None, automation_run_id="run-1")
    told: list[tuple] = []

    def hook(turn_id, session_id, text):
        told.append((session_id, text, env.rows("SELECT state FROM bot_turns WHERE id = ?", turn_id)))

    env.service.on_round_turn_end = hook
    set_script(env, lambda content: text_turn("s", "O PR está pronto"))
    await env.sessions.send_mail(chat, "oi", operation_id="op-1")
    await wait_idle(env, chat)
    assert told == [(chat, "O PR está pronto", [{"state": "ended"}])]
    assert env.rows("SELECT * FROM bot_turns") == []


@pytest.mark.parametrize("how", ["owner", "home", "side", "run"])
async def test_the_other_turns_tell_nothing_of_a_round(bot_env, how):
    env = bot_env
    bot = await ready_bot(env)
    ronda = await chats.start_side_chat(env.service, bot, title="Ronda", first_message=None, automation_run_id="run-1")
    told: list[tuple] = []
    env.service.on_round_turn_end = lambda *args: told.append(args)
    if how == "owner":
        await env.sessions.send(ronda, "e o PR?")
        chat = ronda
    elif how == "run":
        await env.service.run_send(ronda, "revise", run_id="run-1")
        chat = ronda
    else:
        chat = bot.chat_session_id if how == "home" else side_chat(env, bot)
        await env.sessions.send_mail(chat, "oi", operation_id="op-1")
    await wait_idle(env, chat)
    assert told == []
