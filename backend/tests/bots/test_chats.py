"""The chats of a bot: the Home Chat (made when missing), the side chats, the new Home Chat and its
steps, the list of chats, mail for a closed chat, and the other recent chats. Real conversations on
a scripted fake agent."""

import asyncio
import json
import os
import time
from pathlib import Path

import pytest
from orchestration.helpers import insert_run

from claudio_maestro import botnotes, history
from claudio_maestro.bots import chats, store, texts, titles
from claudio_maestro.bots.errors import BotError

pytestmark = pytest.mark.anyio

HOUR = 3600


def session(env, session_id: str) -> dict | None:
    rows = env.rows("SELECT * FROM sessions WHERE session_id = ?", session_id)
    return rows[0] if rows else None


def fresh(env, bot):
    with env.conn() as conn:
        return store.get_bot(conn, bot.id)


def side_chat(env, bot, *, title: str | None = None, activity: float | None = None) -> str:
    """A conversation in the bot's folder (a chat besides the Home Chat)."""
    with env.conn() as conn, conn:
        from claudio_maestro import projects

        record = env.sessions.create_session(projects.get_project(conn, bot.project_id))
        if title is not None:
            conn.execute("UPDATE sessions SET title = ? WHERE session_id = ?", (title, record.session_id))
        if activity is not None:
            conn.execute(
                "UPDATE sessions SET last_activity_at = ? WHERE session_id = ?",
                (int(activity), record.session_id),
            )
    return record.session_id


def rows_of(env, bot, **kwargs) -> list[dict]:
    with env.conn() as conn:
        return chats.list_chats(
            conn, fresh(env, bot), include_closed=kwargs.pop("include_closed", False),
            caller_session_id=kwargs.pop("caller_session_id", None), **kwargs,
        )


def insert_request(env, bot, session_id: str, message_id: str, state: str = "open") -> None:
    with env.conn() as conn, conn:
        conn.execute(
            "INSERT INTO bot_requests (message_id, from_address, from_session_id, to_bot_id,"
            " to_session_id, type, subject, state, created_at)"
            " VALUES (?, 'bot:other', 'orca-other', ?, ?, 'question', 'assunto', ?, 1)",
            (message_id, bot.id, session_id, state),
        )


# --- The Home Chat -----------------------------------------------------------------------------


def make_round(env, session_id: str, *, created_at: int = 0) -> None:
    """Marks a conversation as the one a run of an automation opened."""
    with env.conn() as conn, conn:
        conn.execute(
            "UPDATE sessions SET automation_run_id = ?, created_at = ? WHERE session_id = ?",
            (f"run-{session_id}", created_at, session_id),
        )


async def test_a_round_is_a_conversation_a_run_of_a_bot_opened(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    round_ = await chats.start_side_chat(
        env.service, bot, title="Ronda", first_message=None, automation_run_id="run-1"
    )
    lateral = side_chat(env, bot)
    helper = env.regular_session()
    project_run = env.regular_session()
    make_round(env, project_run)  # a run of a project's automation: no bot
    with env.conn() as conn:
        assert chats.is_round(conn, round_) is True
        for other in (bot.chat_session_id, lateral, helper, project_run, "nope"):
            assert chats.is_round(conn, other) is False, other


async def test_round_sessions_lists_the_rounds_of_the_bot_newest_first(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    other = await env.create(name="Bia")
    old, new = side_chat(env, bot), side_chat(env, bot)
    theirs = side_chat(env, other)
    make_round(env, old, created_at=100)
    make_round(env, new, created_at=200)
    make_round(env, theirs, created_at=300)
    with env.conn() as conn:
        assert chats.round_sessions(conn, bot) == [new, old]
        assert chats.round_sessions(conn, other) == [theirs]


async def test_home_chat_is_kept_when_it_exists(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    assert await chats.ensure_home_chat(env.service, bot) == bot.chat_session_id


async def test_home_chat_recreated_when_deleted(bot_env):
    env = bot_env
    bot = await env.create(name="Ana", model="haiku")
    old = bot.chat_session_id
    await env.sent(old)
    with env.conn() as conn, conn:
        conn.execute("DELETE FROM sessions WHERE session_id = ?", (old,))

    new = await chats.ensure_home_chat(env.service, bot)

    assert new != old and fresh(env, bot).chat_session_id == new
    record = session(env, new)
    assert record["project_id"] == bot.project_id and record["model"] == "haiku"
    # The screens and the in-memory bot follow.
    assert env.service.bot_of_conversation(new, bot.project_id)["home"] is True
    assert env.changes >= 2


async def test_home_chat_is_recreated_once_for_concurrent_calls(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    with env.conn() as conn, conn:
        conn.execute("UPDATE bots SET chat_session_id = NULL WHERE id = ?", (bot.id,))

    ids = await asyncio.gather(*(chats.ensure_home_chat(env.service, bot) for _ in range(5)))

    assert len(set(ids)) == 1
    count = env.rows("SELECT COUNT(*) AS n FROM sessions WHERE project_id = ?", bot.project_id)[0]["n"]
    assert count == 2  # the one made at creation and the one made now


async def test_ensure_home_chat_of_a_bot_that_is_gone(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    await env.service.delete(bot.id)
    with pytest.raises(BotError) as caught:
        await chats.ensure_home_chat(env.service, bot)
    assert caught.value.code == "bot_not_found"


# --- Side chats --------------------------------------------------------------------------------


async def test_start_side_chat_with_title_and_first_message(bot_env):
    env = bot_env
    bot = await env.create(name="Ana", model="haiku", effort="low")

    chat = await chats.start_side_chat(env.service, bot, title="  Revisar o PR  ", first_message="olá")

    assert chat != bot.chat_session_id
    record = session(env, chat)
    assert record["project_id"] == bot.project_id and record["title"] == "Revisar o PR"
    assert (record["model"], record["effort"]) == ("haiku", "low")
    first = (await env.sent(chat))[0]
    # The Home Chat is another chat of the bot: the first turn tells it so.
    assert botnotes.split(first)[0] == "olá" and texts.RECENT_CHATS_HEAD in first
    assert fresh(env, bot).chat_session_id == bot.chat_session_id


async def test_start_side_chat_without_title_or_message(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    chat = await chats.start_side_chat(env.service, bot, title=None, first_message=None)
    assert session(env, chat)["title"] == "Nova sessão"
    assert not env.clients(chat) or not any(c.sent for c in env.clients(chat))


async def test_a_side_chat_is_never_born_in_plan_mode(bot_env):
    env = bot_env
    env.set_preferences(new_session_mode="plan")
    bot = await env.create(name="Ana")
    chat = await chats.start_side_chat(env.service, bot, title=None, first_message=None)
    assert session(env, chat)["permission_mode"] == "default"


async def test_a_paused_bot_starts_no_side_chat(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    paused = await env.service.set_paused(bot.id, True)
    with pytest.raises(BotError) as caught:
        await chats.start_side_chat(env.service, paused, title=None, first_message="oi")
    assert caught.value.code == "bot_paused"


async def test_disabled_bots_start_no_chat(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    with env.conn() as conn, conn:
        store.save_bots_settings(conn, {"enabled": False})
    for call in (
        chats.start_side_chat(env.service, bot, title=None, first_message=None),
        chats.new_home_chat(env.service, bot),
    ):
        with pytest.raises(BotError) as caught:
            await call
        assert caught.value.code == "bots_disabled"


# --- The new Home Chat -------------------------------------------------------------------------


async def test_new_home_chat_steps(bot_env, monkeypatch):
    env = bot_env
    bot = await env.create(name="Ana", model="haiku")
    old = bot.chat_session_id
    await env.sent(old)
    # The kickoff is over (its end has run the reconciler) before a question is read: the setup
    # must not race the reconciler it did not mean to test (a read question of an idle chat is
    # exactly what it ends).
    async with asyncio.timeout(5):
        while await env.sessions.mail_state(old) != "idle":
            await asyncio.sleep(0.02)
    await env.service.settled()
    with env.conn() as conn, conn:
        conn.execute(
            "INSERT INTO bot_pending_sends (session_id, text, images, created_at)"
            " VALUES (?, 'primeiro', '[]', 1), (?, 'segundo', '[]', 2)",
            (old, old),
        )
        insert_run(conn, "run_old", coordinator_session_id=old)
    insert_request(env, bot, old, "m_open", "open")
    insert_request(env, bot, old, "m_read", "read")
    insert_request(env, bot, old, "m_done", "answered")
    dropped: list = []

    async def notify(rows):
        dropped.extend(rows)

    monkeypatch.setattr(env.service, "notify_dropped_requests", notify)

    new = await chats.new_home_chat(env.service, bot)

    # 2 and 3: a new conversation in the bot's folder, with the bot's options, becomes the Home Chat.
    assert new != old and fresh(env, bot).chat_session_id == new
    record = session(env, new)
    assert record["project_id"] == bot.project_id and record["model"] == "haiku"
    # 1: the old one was closed (process and "finished").
    assert session(env, old)["finished"] == 1
    assert all(client.closed for client in env.clients(old))
    # 4: what the person queued goes with the Home Chat, in order.
    sends = env.rows("SELECT session_id, text FROM bot_pending_sends ORDER BY id")
    assert sends == [{"session_id": new, "text": "primeiro"}, {"session_id": new, "text": "segundo"}]
    # 5: unread requests are dropped (the answered one is not), and the senders are told.
    states = {r["message_id"]: (r["state"], r["reason"]) for r in env.rows("SELECT * FROM bot_requests")}
    assert states == {
        "m_open": ("dropped", "new-chat"), "m_read": ("dropped", "new-chat"),
        "m_done": ("answered", None),
    }
    assert {row["message_id"] for row in dropped} == {"m_open", "m_read"}
    assert all(row["reason"] == "new-chat" and row["from_address"] == "bot:other" for row in dropped)
    # 6: the old one is a closed chat and no longer the Home Chat.
    listed = {row["id"]: row for row in rows_of(env, bot, include_closed=True)}
    assert listed[f"chat:{new}"]["home"] is True and listed[f"chat:{new}"]["title"] == chats.HOME_CHAT_TITLE
    assert listed[f"chat:{old}"]["home"] is False and listed[f"chat:{old}"]["closed"] is True
    # It is an ordinary chat now (as in the Orca): no name, and none made up. With no words of the
    # person after the kickoff it has no title, never the text of the kickoff.
    assert listed[f"chat:{old}"]["title"] is None
    summaries = {s["session_id"]: s for s in env.sessions.list_sessions()}
    assert summaries[new]["title"] == "Home Chat"
    assert summaries[old]["title"] == history.DEFAULT_APP_TITLE
    assert env.sessions.get(old).summary()["title"] == history.DEFAULT_APP_TITLE
    # 7: the Runs the old one coordinated are retired.
    assert env.rows("SELECT retired_at FROM orch_runs WHERE id = 'run_old'")[0]["retired_at"] is not None
    assert env.changes >= 2
    # The old conversation stays in the history (the row is kept).
    assert session(env, old) is not None


async def test_new_home_chat_works_from_a_bot_whose_home_is_gone(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    with env.conn() as conn, conn:
        conn.execute("DELETE FROM sessions WHERE session_id = ?", (bot.chat_session_id,))
    new = await chats.new_home_chat(env.service, bot)
    assert fresh(env, bot).chat_session_id == new and session(env, new) is not None


async def test_new_home_chat_keeps_the_old_home_when_it_cannot_close_it(bot_env, monkeypatch):
    env = bot_env
    bot = await env.create(name="Ana")
    old = bot.chat_session_id

    async def broken(session_id, *, interrupt=False):
        raise RuntimeError("o processo não parou")

    monkeypatch.setattr(env.sessions, "close_silently", broken)

    with pytest.raises(BotError) as caught:
        await chats.new_home_chat(env.service, bot)

    assert caught.value.code == "bot_chat_close_failed" and "o processo não parou" in caught.value.message
    assert fresh(env, bot).chat_session_id == old
    assert env.rows("SELECT COUNT(*) AS n FROM sessions WHERE project_id = ?", bot.project_id)[0]["n"] == 1


async def test_two_new_home_chats_at_once_run_one_after_the_other(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    first = bot.chat_session_id

    a, b = await asyncio.gather(
        chats.new_home_chat(env.service, bot), chats.new_home_chat(env.service, bot)
    )

    assert a != b and fresh(env, bot).chat_session_id in (a, b)
    # Three conversations, the oldest two closed: nobody lost a step to the other.
    closed = [row for row in rows_of(env, bot, include_closed=True) if row["closed"]]
    assert len(closed) == 2 and {row["id"] for row in closed} >= {f"chat:{first}"}


async def test_the_old_home_stays_closed_even_when_the_person_reopens_it(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    old = bot.chat_session_id
    await chats.new_home_chat(env.service, bot)
    await env.sessions.update(old, finished=False)
    row = next(r for r in rows_of(env, bot, include_closed=True) if r["id"] == f"chat:{old}")
    assert row["closed"] is True


# --- The list ----------------------------------------------------------------------------------


async def test_display_title_of_a_chat(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    home = bot.chat_session_id
    # The current Home Chat is "Home Chat", whatever the session stored (the kickoff, as it is).
    assert chats.display_title(bot, home, texts.KICKOFF) == "Home Chat"
    assert chats.display_title(bot, home, None) == "Home Chat"
    # An earlier Home Chat that only has the kickoff for a title has none; a title of its own stays.
    assert chats.display_title(bot, "antigo", texts.KICKOFF) is None
    assert chats.display_title(bot, "antigo", f"  {texts.KICKOFF}  ") is None
    assert chats.display_title(bot, "antigo", "  Revisar o PR ") == "Revisar o PR"
    # A chat with no title yet has none.
    assert chats.display_title(bot, "lateral", None) is None
    assert chats.display_title(bot, "lateral", "  ") is None
    assert chats.display_title(bot, "lateral", history.DEFAULT_APP_TITLE) is None


def test_one_rule_for_the_name_of_a_chat():
    """`titles.session_title` and `chats.display_title` agree on the spaces and on what is empty."""
    for raw in (None, "", "   ", texts.KICKOFF, f" {texts.KICKOFF}\n"):
        assert titles.session_title(raw, home=False) == ""
    assert titles.session_title("  Revisar o PR\n", home=False) == "Revisar o PR"
    assert titles.session_title(texts.KICKOFF, home=True) == "Home Chat"


async def test_the_old_home_chat_is_titled_by_its_first_words_after_the_kickoff(bot_env, tmp_path, monkeypatch):
    env = bot_env
    bot = await env.create(name="Ana")
    old = bot.chat_session_id
    await env.sent(old)
    path = tmp_path / "old.jsonl"
    write_transcript(path, [
        line("user", texts.KICKOFF),
        line("assistant", text_block("Pronto, o que vamos fazer?")),
        line("user", text_block("cartão de um agente")),
        line("user", text_block("  Revisar   o PR de hoje\ne depois almoçar  ")),
        line("user", text_block("outra coisa")),
    ])
    monkeypatch.setattr(history, "sdk_session_file", lambda session_id, directory: path)
    monkeypatch.setattr(
        "claudio_maestro.orchestration.origin.OriginResolver.snapshot",
        lambda self, session_id: (lambda text: {"kind": "orchestration"} if text == "cartão de um agente" else None),
    )

    new = await chats.new_home_chat(env.service, bot)

    # What a chat that begins with its first message is called; the mail of agents is not the person's.
    assert session(env, old)["title"] == "Revisar o PR de hoje e depois almoçar"
    assert session(env, old)["title_custom"] == 0
    listed = {row["id"]: row for row in rows_of(env, bot, include_closed=True)}
    assert listed[f"chat:{old}"]["title"] == "Revisar o PR de hoje e depois almoçar"
    assert env.sessions.get(old).summary()["title"] == "Revisar o PR de hoje e depois almoçar"
    assert listed[f"chat:{new}"]["title"] == "Home Chat"


async def test_the_old_home_chat_the_person_named_keeps_the_name(bot_env, tmp_path, monkeypatch):
    env = bot_env
    bot = await env.create(name="Ana")
    old = bot.chat_session_id
    await env.sent(old)
    await env.sessions.update(old, title="Meu nome")
    path = tmp_path / "old.jsonl"
    write_transcript(path, [line("user", texts.KICKOFF), line("user", text_block("outra coisa"))])
    monkeypatch.setattr(history, "sdk_session_file", lambda session_id, directory: path)

    await chats.new_home_chat(env.service, bot)

    assert session(env, old)["title"] == "Meu nome"


async def test_the_summary_of_the_home_chat_is_titled_home_chat(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    home = bot.chat_session_id
    await env.sent(home)
    # The stored title is the kickoff (the conversations of the bots are out of the summaries agent)...
    assert session(env, home)["title"] == texts.KICKOFF
    # ...and no summary of the conversation says so: the listing, the one of the session and the event.
    assert {s["session_id"]: s["title"] for s in env.sessions.list_sessions()}[home] == "Home Chat"
    assert env.sessions.get(home).summary()["title"] == "Home Chat"
    other = side_chat(env, bot, title="Revisar o PR")
    assert {s["session_id"]: s["title"] for s in env.sessions.list_sessions()}[other] == "Revisar o PR"
    # A conversation of an ordinary project keeps its title, kickoff text or not.
    plain = env.regular_session()
    with env.conn() as conn, conn:
        conn.execute("UPDATE sessions SET title = ? WHERE session_id = ?", (texts.KICKOFF, plain))
    assert {s["session_id"]: s["title"] for s in env.sessions.list_sessions()}[plain] == texts.KICKOFF


async def test_list_chats_rows(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    now = int(time.time())
    first = side_chat(env, bot, title="Primeiro", activity=now - 600)
    second = side_chat(env, bot, title="Segundo", activity=now - 60)
    ended = side_chat(env, bot, title="Encerrado", activity=now - 30)
    await env.sessions.update(ended, finished=True)

    rows = rows_of(env, bot, caller_session_id=second)

    assert [row["id"] for row in rows] == [
        f"chat:{bot.chat_session_id}", f"chat:{second}", f"chat:{first}"
    ]
    home = rows[0]
    assert home["home"] is True and home["title"] == "Home Chat" and home["closed"] is False
    assert set(home) == {
        "id", "title", "lastActivityAt", "lastAsked", "lastSaid", "home", "self", "closed", "reason"
    }
    assert [row["self"] for row in rows] == [False, True, False]
    assert rows[1]["lastActivityAt"] == now - 60 and rows[1]["reason"] is None

    with_closed = rows_of(env, bot, include_closed=True)
    closed = next(row for row in with_closed if row["id"] == f"chat:{ended}")
    assert closed["closed"] is True and closed["reason"] == "ended" and closed["home"] is False
    assert len(with_closed) == 4


async def test_an_untitled_chat_has_no_title(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    chat = await chats.start_side_chat(env.service, bot, title=None, first_message=None)
    row = next(r for r in rows_of(env, bot) if r["id"] == f"chat:{chat}")
    assert row["title"] is None


async def test_list_chats_has_the_last_asked_and_the_last_said(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    seen = []

    def last_texts(session_id, directory):
        seen.append((session_id, directory))
        return "pergunta", "resposta"

    with env.conn() as conn:
        rows = chats.list_chats(
            conn, fresh(env, bot), include_closed=False, caller_session_id=None, last_texts=last_texts
        )

    assert (rows[0]["lastAsked"], rows[0]["lastSaid"]) == ("pergunta", "resposta")
    assert seen[0][0] == bot.chat_session_id and seen[0][1] == bot.project_path


async def test_without_a_reader_the_last_texts_are_empty(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    row = rows_of(env, bot)[0]
    assert row["lastAsked"] is None and row["lastSaid"] is None


def line(kind: str, content, **extra) -> str:
    return json.dumps({"type": kind, "message": {"role": kind, "content": content}, **extra}) + "\n"


def text_block(text: str) -> list[dict]:
    return [{"type": "text", "text": text}]


def write_transcript(path: Path, lines: list[str], tail: str = "") -> None:
    path.write_text("".join(lines) + tail, encoding="utf-8")


@pytest.fixture(autouse=True)
def fresh_last_texts_cache():
    chats.clear_last_texts_cache()
    yield
    chats.clear_last_texts_cache()


def test_tail_last_texts_picks_the_last_human_ask_and_the_last_answer(tmp_path):
    path = tmp_path / "t.jsonl"
    write_transcript(path, [
        line("user", "primeira"),
        line("assistant", text_block("ok\n  certo")),
        line("user", text_block("a   última\npergunta")),
        line("assistant", [{"type": "tool_use", "name": "Bash", "input": {}}]),
        line("user", [{"type": "tool_result", "tool_use_id": "x", "content": "saída"}]),
        line("assistant", text_block("resposta de um subagente"), isSidechain=True),
        line("user", text_block("nota do sistema"), isMeta=True),
        line("user", "<system-reminder>lembrete</system-reminder>"),
    ], tail='{"type": "assistant", "message": {"content": [{"type": "te')  # a line still being written
    assert chats.tail_last_texts(path, path.stat().st_size) == ("a última pergunta", "ok certo")


def test_tail_last_texts_without_any_text(tmp_path):
    path = tmp_path / "t.jsonl"
    write_transcript(path, ["não é json\n", line("assistant", [{"type": "tool_use", "name": "Bash"}])])
    assert chats.tail_last_texts(path, path.stat().st_size) == (None, None)
    empty = tmp_path / "e.jsonl"
    empty.write_text("")
    assert chats.tail_last_texts(empty, 0) == (None, None)


def test_tail_last_texts_reads_only_the_end_of_a_large_transcript(tmp_path):
    path = tmp_path / "big.jsonl"
    filler = [
        line("user" if n % 2 == 0 else "assistant", text_block(f"mensagem {n} " + "x" * 200))
        for n in range(6000)
    ]
    write_transcript(path, [line("user", "pergunta antiga"), *filler,
                            line("user", text_block("pergunta final")),
                            line("assistant", text_block("resposta final"))])
    size = path.stat().st_size
    assert size > 1_000_000
    spent = []

    def counting(file, offset, length):
        spent.append(length)
        return chats.read_block(file, offset, length)

    assert chats.tail_last_texts(path, size, read=counting) == ("pergunta final", "resposta final")
    assert sum(spent) <= 2 * chats.TAIL_BLOCK_BYTES and sum(spent) < size / 20


def test_tail_last_texts_walks_back_over_a_line_larger_than_a_block(tmp_path):
    path = tmp_path / "t.jsonl"
    write_transcript(path, [
        line("user", text_block("a pergunta")),
        line("assistant", text_block("a resposta")),
        line("user", [{"type": "tool_result", "tool_use_id": "x", "content": "y" * 5000}]),
    ])
    assert chats.tail_last_texts(path, path.stat().st_size, block=256) == ("a pergunta", "a resposta")


def test_tail_last_texts_stops_at_the_byte_limit(tmp_path):
    path = tmp_path / "t.jsonl"
    write_transcript(path, [line("user", "antiga"), *[line("system", "x" * 200) for _ in range(200)]])
    spent = []

    def counting(file, offset, length):
        spent.append(length)
        return chats.read_block(file, offset, length)

    result = chats.tail_last_texts(path, path.stat().st_size, read=counting, block=1024, limit=4096)
    assert result == (None, None) and sum(spent) <= 4096


def test_read_last_texts_uses_the_session_file_and_the_cache(tmp_path, monkeypatch):
    path = tmp_path / "s.jsonl"
    write_transcript(path, [line("user", "p1"), line("assistant", text_block("r1"))])
    monkeypatch.setattr(history, "sdk_session_file", lambda session_id, directory: path)
    calls = []
    real = chats.tail_last_texts

    def counting(*args, **kwargs):
        calls.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(chats, "tail_last_texts", counting)

    assert chats.read_last_texts("s", "/d") == ("p1", "r1")
    assert chats.read_last_texts("s", "/d") == ("p1", "r1") and len(calls) == 1
    # Another conversation is another entry, even for the same file.
    assert chats.read_last_texts("other", "/d") == ("p1", "r1") and len(calls) == 2
    # The file grew: size and mtime changed.
    with path.open("a", encoding="utf-8") as file:
        file.write(line("user", "p2"))
    assert chats.read_last_texts("s", "/d") == ("p2", "r1") and len(calls) == 3
    # Only the mtime changed (same size): the cache is invalidated all the same.
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
    chats.read_last_texts("s", "/d")
    assert len(calls) == 4


def test_read_last_texts_when_the_file_is_unknown_or_gone(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "sdk_session_file", lambda session_id, directory: None)
    assert chats.read_last_texts("s", "/d") == (None, None)
    monkeypatch.setattr(history, "sdk_session_file", lambda session_id, directory: tmp_path / "nope.jsonl")
    assert chats.read_last_texts("s", "/d") == (None, None)

    def broken(session_id, directory):
        raise OSError("sem arquivo")

    monkeypatch.setattr(history, "sdk_session_file", broken)
    assert chats.read_last_texts("s", "/d") == (None, None)


async def test_finishing_the_home_chat_does_not_close_it(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    home = bot.chat_session_id
    await env.sessions.update(home, finished=True)
    row = rows_of(env, bot)[0]
    assert row["id"] == f"chat:{home}" and row["closed"] is False and row["home"] is True
    with env.conn() as conn:
        assert chats.mail_session(conn, fresh(env, bot), home) == home


# --- Mail and `--chat` ---------------------------------------------------------------------------


async def test_mail_to_closed_chat_goes_home(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    home = bot.chat_session_id
    open_chat = side_chat(env, bot)
    ended = side_chat(env, bot)
    await env.sessions.update(ended, finished=True)
    with env.conn() as conn:
        current = fresh(env, bot)
        assert chats.mail_session(conn, current, open_chat) == open_chat
        assert chats.mail_session(conn, current, home) == home
        assert chats.mail_session(conn, current, ended) == home
        # A conversation that is gone, or that is not the bot's, goes home too.
        assert chats.mail_session(conn, current, "nao-existe") == home
        assert chats.mail_session(conn, current, env.regular_session()) == home

    old = home
    await chats.new_home_chat(env.service, bot)
    with env.conn() as conn:
        assert chats.mail_session(conn, fresh(env, bot), old) == fresh(env, bot).chat_session_id


async def test_a_discarded_chat_takes_no_mail(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    chat = side_chat(env, bot)
    await env.sessions.update(chat, mark="discarded")
    with env.conn() as conn:
        assert chats.mail_session(conn, fresh(env, bot), chat) == bot.chat_session_id


async def test_mail_session_without_a_home_is_an_error(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    with env.conn() as conn, conn:
        conn.execute("DELETE FROM sessions WHERE session_id = ?", (bot.chat_session_id,))
    with env.conn() as conn, pytest.raises(BotError) as caught:
        chats.mail_session(conn, fresh(env, bot), "nao-existe")
    assert caught.value.code == "bot_chat_not_found"


async def test_chat_session_finds_the_chat_by_its_id(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    chat = side_chat(env, bot)
    with env.conn() as conn:
        current = fresh(env, bot)
        assert chats.chat_session(conn, current, f"chat:{chat}") == chat
        assert chats.chat_session(conn, current, chat) == chat
        plain = env.regular_session()
        for wrong in ("chat:nao-existe", "", "chat:", plain, f"chat:{plain}"):
            with pytest.raises(BotError) as caught:
                chats.chat_session(conn, current, wrong)
            assert caught.value.code == "bot_chat_not_found"
            assert caught.value.message == (
                f"Ana não tem o chat {wrong}. `maestro bot chats --bot Ana` lista os chats."
            )


async def test_a_chat_of_another_bot_is_not_found(bot_env):
    env = bot_env
    ana = await env.create(name="Ana")
    rex = await env.create(name="Rex")
    with env.conn() as conn, pytest.raises(BotError) as caught:
        chats.chat_session(conn, fresh(env, ana), f"chat:{rex.chat_session_id}")
    assert caught.value.code == "bot_chat_not_found"


# --- Recent chats ------------------------------------------------------------------------------


async def test_recent_chats_window(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    now = time.time()
    caller = side_chat(env, bot, title="Quem chama", activity=now - 60)
    recent = side_chat(env, bot, title="Recente", activity=now - HOUR)
    old = side_chat(env, bot, title="Velho", activity=now - 49 * HOUR)
    ended = side_chat(env, bot, title="Encerrado", activity=now - 120)
    await env.sessions.update(ended, finished=True)
    with env.conn() as conn:
        with env.conn() as inner, inner:
            inner.execute(
                "UPDATE sessions SET last_activity_at = ? WHERE session_id = ?",
                (int(now - 30), bot.chat_session_id),
            )
        rows = chats.recent_chats(conn, fresh(env, bot), exclude=caller, now=now)

    ids = [row["id"] for row in rows]
    assert ids == [f"chat:{bot.chat_session_id}", f"chat:{recent}"]
    assert f"chat:{old}" not in ids and f"chat:{caller}" not in ids and f"chat:{ended}" not in ids
    assert rows[0]["home"] is True and rows[0]["title"] == "Home Chat"
    assert rows[1]["title"] == "Recente" and rows[1]["lastActivityAt"] == int(now - HOUR)


async def test_recent_chats_are_at_most_ten_newest_first(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    now = time.time()
    made = [side_chat(env, bot, title=f"c{n}", activity=now - 100 - n * 60) for n in range(12)]
    with env.conn() as conn:
        rows = chats.recent_chats(conn, fresh(env, bot), exclude="", now=now)
    assert len(rows) == 10
    assert [row["id"] for row in rows] == [f"chat:{bot.chat_session_id}"] + [
        f"chat:{chat}" for chat in made[:9]
    ]
    stamps = [row["lastActivityAt"] for row in rows]
    assert stamps == sorted(stamps, reverse=True)


async def test_recent_chats_carry_the_last_said(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    with env.conn() as conn:
        rows = chats.recent_chats(
            conn, fresh(env, bot), exclude="", now=time.time(),
            last_texts=lambda session_id, directory: ("p", "r"),
        )
    assert rows[0]["lastSaid"] == "r"


async def test_recent_chats_cut_the_title_and_the_reply(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    now = time.time()
    side_chat(env, bot, title="T" * 200, activity=now - 60)
    with env.conn() as conn:
        rows = chats.recent_chats(
            conn, fresh(env, bot), exclude="", now=now,
            last_texts=lambda session_id, directory: ("p", "r" * 400),
        )
    long = next(row for row in rows if not row["home"])
    assert len(long["title"]) == 80 and long["title"].endswith("…")
    assert len(long["lastSaid"]) == 150 and long["lastSaid"].endswith("…")
    # What fits is kept as it is.
    short = next(row for row in rows if row["home"])
    assert short["title"] == "Home Chat"


async def test_a_failed_first_message_leaves_the_chat_and_says_so(bot_env, monkeypatch):
    env = bot_env
    bot = await env.create(name="Ana")

    async def broken(session_id, text, *args, **kwargs):
        raise RuntimeError("o processo não abriu")

    monkeypatch.setattr(env.sessions, "send", broken)

    with pytest.raises(BotError) as caught:
        await chats.start_side_chat(env.service, bot, title="Novo", first_message="oi")

    error = caught.value
    assert error.code == "bot_chat_first_message_failed" and "o processo não abriu" in error.message
    created = error.data["session_id"]
    assert session(env, created)["title"] == "Novo"
    assert f"chat:{created}" in error.message
    assert any(row["id"] == f"chat:{created}" for row in rows_of(env, bot))
