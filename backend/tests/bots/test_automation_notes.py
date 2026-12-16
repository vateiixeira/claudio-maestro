"""The result notes of the automations in a bot's Home Chat and how the agent reads them: they ride along with the
next message of the person, once (a run's own prompt, mail and the kickoff leave them where they are), at most
10 results of 400 characters and 4 000 in all; the ones from before a `/clear` of the chat never go. Real
conversations on a fake agent."""

import os
import sqlite3
import time
from contextlib import closing

import pytest

from bots.conftest import bot_env  # noqa: F401
from bots.test_chats import side_chat
from bots.test_pending_sends import ready_bot, wait_idle
from claudio_maestro import botnotes, db
from claudio_maestro.automations import chat_rows
from claudio_maestro.automations import texts as automation_texts
from claudio_maestro.bots import automation_notes, turn_context

pytestmark = pytest.mark.anyio

T0 = 1_800_000_000_000
MINUTE = 60_000


@pytest.fixture(autouse=True)
def utc():
    """The times of the lines are told in local time: make it one the tests can read."""
    before = os.environ.get("TZ")
    os.environ["TZ"] = "UTC"
    time.tzset()
    yield
    if before is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = before
    time.tzset()


def note(number: int, *, result: str | None = None, outcome: str = "finished", name: str | None = None) -> dict:
    return {
        "automationId": f"auto-{number}", "automationName": name or f"Automação {number}", "botName": "Ada",
        "runId": f"run-{number}", "sessionId": f"chat-{number}", "trigger": "schedule", "outcome": outcome,
        "result": result if result is not None else f"resultado {number}", "at": T0 + number * MINUTE,
    }


def put(env, chat: str, *notes: dict) -> None:
    with closing(env.conn()) as conn, db.transaction(conn):
        for each in notes:
            automation_notes.save(conn, chat, each, now=each["at"])


def rows(env, chat: str) -> list[dict]:
    return env.rows("SELECT * FROM bot_automation_notes WHERE session_id = ? ORDER BY created_at, run_id", chat)


def head_many(count: int) -> str:
    return automation_texts.RESULTS_HEAD_MANY.format(count=count)


def line(number: int, *, verb: str = "terminou", result: str | None = None, name: str | None = None) -> str:
    when = time.strftime("%H:%M", time.gmtime((T0 + number * MINUTE) / 1000))
    return automation_texts.RESULTS_LINE.format(
        time=when, name=name or f"Automação {number}", verb=verb,
        result=result if result is not None else f"resultado {number}",
    )


async def test_notes_ride_next_person_message(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    put(env, chat, *[note(number) for number in range(1, 13)])

    text = env.service.turn_notes(chat, True, None, "msg-1")
    expected = "\n".join([
        head_many(12),
        automation_texts.RESULTS_EARLIER.format(count=2),
        *[line(number) for number in range(3, 13)],
    ]) + automation_texts.RESULTS_CLOSE
    assert text == expected
    # Held until the agent takes the message: nothing is read yet.
    assert all(row["read_with"] is None for row in rows(env, chat))

    env.service.turn_notes_accepted(chat)
    assert {row["read_with"] for row in rows(env, chat)} == {"msg-1"}
    # The next message carries nothing: they were read once, and the 2 that only counted are read with them.
    assert env.service.turn_notes(chat, True, None, "msg-2") is None


async def test_the_notes_go_ahead_of_the_words_of_the_person(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    put(env, chat, note(1), note(2, outcome="couldNotFinish", result="deu errado"))
    await env.sessions.send(chat, "e então?")
    sent = (await env.sent(chat, 2))[-1]
    block = "\n".join([
        head_many(2), line(1), line(2, verb="não conseguiu terminar", result="deu errado"),
    ]) + automation_texts.RESULTS_CLOSE
    assert sent == botnotes.wrap(block, "e então?")
    await wait_idle(env, chat)
    assert {row["read_with"] is not None for row in rows(env, chat)} == {True}
    # The screen keeps the words only.
    shown = [item for item in env.sessions.get(chat).builder.items if item.type == "user"]
    assert shown[-1].text == "e então?"


async def test_one_result_says_it_in_the_singular(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    put(env, chat, note(1))
    assert env.service.turn_notes(chat, True) == "\n".join(
        [automation_texts.RESULTS_HEAD_ONE, line(1)]
    ) + automation_texts.RESULTS_CLOSE


async def test_a_message_without_the_words_of_the_person_does_not_read_the_notes(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    put(env, chat, note(1))
    # The prompt of a run and mail are `carried=False`.
    assert env.service.turn_notes(chat, False, "run-9", "msg-run") is None
    env.service.turn_notes_accepted(chat)
    assert env.service.turn_notes(chat, False) is None
    assert [row["read_with"] for row in rows(env, chat)] == [None]
    # The person's own message still reads them.
    assert env.service.turn_notes(chat, True) is not None


async def test_a_message_the_agent_did_not_take_gives_the_notes_back(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    put(env, chat, note(1))
    first = env.service.turn_notes(chat, True, None, "msg-1")
    env.service.turn_notes_refused(chat)
    assert [row["read_with"] for row in rows(env, chat)] == [None]
    assert env.service.turn_notes(chat, True, None, "msg-2") == first
    env.service.turn_notes_accepted(chat)
    assert [row["read_with"] for row in rows(env, chat)] == ["msg-2"]


async def test_a_new_note_after_the_message_is_for_the_next_one(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    put(env, chat, note(1))
    env.service.turn_notes(chat, True, None, "msg-1")
    put(env, chat, note(2))  # arrives while the message is on its way
    env.service.turn_notes_accepted(chat)
    assert [row["read_with"] for row in rows(env, chat)] == ["msg-1", None]
    second = env.service.turn_notes(chat, True, None, "msg-2")
    assert second == "\n".join([automation_texts.RESULTS_HEAD_ONE, line(2)]) + automation_texts.RESULTS_CLOSE


async def test_notes_before_clear_never_go(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    put(env, chat, note(1), note(2))
    await env.service.person_send(chat, "/clear", [])
    await env.sent(chat, 2)
    await wait_idle(env, chat)
    # They stay as they were (the screen of marco 52 says they arrived before the clear), but they do not go.
    assert all(row["cleared_at"] is not None and row["read_with"] is None for row in rows(env, chat))
    assert env.service.turn_notes(chat, True) is None
    # What arrives after the clear goes.
    put(env, chat, note(3))
    assert env.service.turn_notes(chat, True) == "\n".join(
        [automation_texts.RESULTS_HEAD_ONE, line(3)]
    ) + automation_texts.RESULTS_CLOSE


def shown(env, chat: str) -> dict[str, dict]:
    """The result notes the live chat shows, by run id."""
    return {
        item.automation_result["runId"]: item.automation_result
        for item in env.sessions.get(chat).builder.items if getattr(item, "presentation", None) == "automation-result"
    }


async def test_a_clear_marks_the_notes_the_chat_shows_as_cleared_and_keeps_them_for_a_reload(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    first, second, read = note(1), note(2), note(3)
    put(env, chat, first, second, read)
    with closing(env.conn()) as conn, db.transaction(conn):
        automation_notes.mark_read(conn, chat, ["run-3"], "msg-9")
    for each in (first, second, read):
        env.sessions.add_automation_note(chat, each, automation_notes.old_client_text(each))
    assert all("cleared" not in value for value in shown(env, chat).values())

    await env.service.person_send(chat, "/clear", [])
    await env.sent(chat, 2)
    await wait_idle(env, chat)

    # The ones the agent never read are rewritten with `cleared`; the one it read stays as it was.
    live = shown(env, chat)
    assert live["run-1"]["cleared"] is True and live["run-2"]["cleared"] is True
    assert "cleared" not in live["run-3"]
    # The line is kept with the chat, so a reload shows the same.
    with closing(env.conn()) as conn:
        kept = {r["payload"]["runId"]: r["payload"] for r in chat_rows.for_session(conn, chat)}
    assert kept["run-1"]["cleared"] is True and kept["run-2"]["cleared"] is True and "cleared" not in kept["run-3"]
    # What the agent is told of is unchanged: nothing, they never go.
    assert env.service.turn_notes(chat, True) is None


async def test_a_clear_adds_nothing_to_the_live_chat_for_a_note_it_does_not_show(bot_env):
    """The history of a long chat is cut: an old unread note is kept with the chat but is not among its live items.
    The clear must not put it at the end of the conversation."""
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    old = note(1)
    put(env, chat, old)
    with closing(env.conn()) as conn, db.transaction(conn):
        chat_rows.save_note(conn, chat, old, automation_notes.old_client_text(old), 5)
    before = [item.id for item in env.sessions.get(chat).builder.items]

    await env.service.person_send(chat, "/clear", [])
    await env.sent(chat, 2)
    await wait_idle(env, chat)

    assert shown(env, chat) == {}
    assert "automation-result:run-1" not in [item.id for item in env.sessions.get(chat).builder.items]
    assert [item.id for item in env.sessions.get(chat).builder.items][: len(before)] == before
    # The kept line is rewritten all the same, so a reload that does show it says it was cleared.
    with closing(env.conn()) as conn:
        [kept] = chat_rows.for_session(conn, chat)
    assert kept["payload"]["cleared"] is True and kept["at"] == 5


async def test_a_line_that_cannot_be_rewritten_does_not_undo_the_clear(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    put(env, chat, note(1), note(2))

    def broken(*args, **kwargs):
        raise sqlite3.OperationalError("disco cheio")

    monkeypatch.setattr(chat_rows, "save_note", broken)
    await env.service.person_send(chat, "/clear", [])
    await env.sent(chat, 2)
    await wait_idle(env, chat)

    assert all(row["cleared_at"] is not None for row in rows(env, chat))
    assert env.service.turn_notes(chat, True) is None


def show(env, chat: str, each: dict, at: int = 1_800_000_000) -> None:
    """As the runner does it: keep the note and its line of the chat, then show it."""
    with closing(env.conn()) as conn, db.transaction(conn):
        kept = automation_notes.save(conn, chat, each, now=each["at"])
        chat_rows.save_note(conn, chat, kept, automation_notes.old_client_text(kept), at)
    env.sessions.add_automation_note(chat, kept, automation_notes.old_client_text(kept), saved=True)


async def test_a_note_the_agent_read_shows_as_read_live_and_after_a_reload(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    show(env, chat, note(1))
    assert "readWith" not in shown(env, chat)["run-1"]

    await env.service.person_send(chat, "e então?", [])
    await env.sent(chat, 1)
    await wait_idle(env, chat)

    [row] = rows(env, chat)
    assert row["read_with"] is not None
    # The chat that is open learns it was read, with the id the agent was given.
    assert shown(env, chat)["run-1"]["readWith"] == row["read_with"]
    # The line that is kept says the same, with the time it was first written.
    with closing(env.conn()) as conn:
        [kept] = chat_rows.for_session(conn, chat)
    assert kept["payload"]["readWith"] == row["read_with"] and kept["at"] == 1_800_000_000


async def test_a_note_read_that_the_chat_does_not_show_is_not_put_at_its_end(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    old = note(1)
    put(env, chat, old)
    with closing(env.conn()) as conn, db.transaction(conn):
        chat_rows.save_note(conn, chat, old, automation_notes.old_client_text(old), 5)

    await env.service.person_send(chat, "e então?", [])
    await env.sent(chat, 1)
    await wait_idle(env, chat)

    assert shown(env, chat) == {}
    with closing(env.conn()) as conn:
        [kept] = chat_rows.for_session(conn, chat)
    assert kept["payload"]["readWith"] and kept["at"] == 5


async def test_a_line_that_cannot_be_rewritten_does_not_undo_the_read(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    put(env, chat, note(1))

    def broken(*args, **kwargs):
        raise sqlite3.OperationalError("disco cheio")

    monkeypatch.setattr(chat_rows, "save_note", broken)
    await env.service.person_send(chat, "e então?", [])
    await env.sent(chat, 1)
    await wait_idle(env, chat)

    assert all(row["read_with"] is not None for row in rows(env, chat))
    assert env.service.turn_notes(chat, True) is None


async def test_a_clear_with_no_unread_notes_writes_nothing_to_the_chat(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    await env.service.person_send(chat, "/clear", [])
    await env.sent(chat, 1)
    await wait_idle(env, chat)
    assert shown(env, chat) == {}


async def test_a_clear_of_a_side_chat_leaves_the_home_chat_notes(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    side = side_chat(env, bot, title="lateral")
    put(env, chat, note(1))
    await env.service.person_send(side, "/clear", [])
    assert [row["cleared_at"] for row in rows(env, chat)] == [None]


async def test_a_note_is_saved_once_per_run(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    put(env, chat, note(1, result="primeiro"))
    put(env, chat, {**note(1, result="segundo"), "at": T0 + 9 * MINUTE})
    [row] = rows(env, chat)
    assert row["run_id"] == "run-1" and '"segundo"' in row["note"]


# --- The limits ----------------------------------------------------------------------------------------


async def test_a_result_is_cut_at_400_with_its_spaces_joined(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    long = "palavra  \n  " * 100
    put(env, chat, note(1, result=long))
    text = env.service.turn_notes(chat, True)
    [_, only] = text.removesuffix("]").split("\n")
    result = only.split(": ", 1)[1]
    assert len(result) == 400 and result.endswith("…") and "\n" not in result and "  " not in result


async def test_the_whole_stays_under_4000_and_the_oldest_are_only_counted(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    put(env, chat, *[note(number, result="x" * 390) for number in range(1, 11)])
    text = env.service.turn_notes(chat, True)
    assert len(text) <= 4_000 and text.endswith("]")
    lines = text.split("\n")
    assert lines[0] == head_many(10)
    earlier = automation_texts.RESULTS_EARLIER.format(count=10 - (len(lines) - 2))
    assert lines[1] == earlier
    # The ones that stay are the newest.
    assert lines[-1].startswith("- 00:10") or "Automação 10" in lines[-1]
    assert len(lines) - 2 < 10


async def test_the_notes_come_after_the_other_notes_of_the_turn(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    home = env.service.home_of(bot)
    (home / "SOUL.md").write_text("# Ada\n\nOutra alma.\n", encoding="utf-8")
    put(env, chat, note(1))
    text = env.service.turn_notes(chat, True)
    assert text.index(automation_texts.RESULTS_HEAD_ONE) > text.index("Outra alma.")


async def test_plan_reads_nothing_for_a_message_that_is_not_the_persons(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    put(env, chat, note(1))
    with closing(env.conn()) as conn:
        fresh = automation_notes_bot(conn, env, bot)
        found = turn_context.plan(conn, fresh, chat, carried=False, home=env.service.home_of(fresh), now=T0 / 1000)
    assert found is None


def automation_notes_bot(conn, env, bot):
    from claudio_maestro.bots import store

    return store.get_bot(conn, bot.id)
