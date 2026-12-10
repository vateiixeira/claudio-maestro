"""The marks a bot's conversation lines carry for the screen (marco 48, task 3): the kickoff, the
notes of the turn (live as well as read back), the request between bots on the mail card, and the
`first_run` and `paused` of the bot on the summary of its conversations."""

import asyncio
from contextlib import closing

import pytest
from history_fakes import user_entry

from bots.test_requests import call, settle, two_bots
from bots.test_turn_context import _wait_idle, quiet_bot, write
from claudio_maestro import botnotes
from claudio_maestro.bots import chats, texts
from claudio_maestro.conversation import ConversationBuilder
from claudio_maestro.orchestration.origin import OriginResolver

pytestmark = pytest.mark.anyio


def users(env, chat):
    return [item for item in env.sessions.get(chat).builder.items if item.type == "user"]


# --- The kickoff ---------------------------------------------------------------------------------------


async def test_kickoff_marked_live_and_on_reload(bot_env):
    env = bot_env
    bot = await env.create(name="Ada")
    chat = bot.chat_session_id
    sent = (await env.sent(chat))[0]

    [live] = users(env, chat)
    assert live.text == texts.KICKOFF and live.kickoff is True

    # Read back from the saved conversation (the notes of the first run in front of the words).
    builder = ConversationBuilder(bot_chat=lambda: True)
    builder.load_history([user_entry(sent), user_entry("depois"), user_entry(texts.KICKOFF)])
    first, second, third = builder.items
    # The kickoff sent again (a retry) is marked too: the screen tells them apart by their order.
    assert (first.kickoff, second.kickoff, third.kickoff) == (True, False, True)
    # The marks of the live item and of the read one are the same.
    assert (first.kickoff, first.bot_notes) == (live.kickoff, live.bot_notes)


async def test_kickoff_text_is_only_a_kickoff_in_a_bot_conversation(bot_env):
    env = bot_env
    ordinary = ConversationBuilder()
    ordinary.load_history([user_entry(texts.KICKOFF)])
    assert ordinary.items[0].kickoff is False
    not_home = ConversationBuilder(bot_chat=lambda: False)
    not_home.load_history([user_entry(texts.KICKOFF)])
    assert not_home.items[0].kickoff is False
    # A person's message in a conversation that is no bot's is never marked, live either.
    plain = env.regular_session()
    await env.sessions.send(plain, texts.KICKOFF)
    await env.sent(plain)
    [item] = users(env, plain)
    assert item.kickoff is False


async def test_ordinary_user_lines_keep_their_shape(bot_env):
    env = bot_env
    plain = env.regular_session()
    await env.sessions.send(plain, "oi")
    await env.sent(plain)
    [item] = [i for i in env.sessions.get(plain).builder.snapshot() if i["type"] == "user"]
    assert item["kickoff"] is False and item["bot_notes"] == []


async def test_kickoff_sent_again_is_marked_live_and_on_reload(bot_env):
    env = bot_env
    bot = await env.create(name="Ada")
    chat = bot.chat_session_id
    await env.sent(chat)
    await _wait_idle(env, chat)
    await env.sessions.send(chat, texts.KICKOFF)
    sent = await env.sent(chat, 2)
    live = users(env, chat)
    assert [(item.text, item.kickoff) for item in live] == [(texts.KICKOFF, True)] * 2

    builder = ConversationBuilder(bot_chat=lambda: True)
    builder.load_history([user_entry(message) for message in sent])
    assert [item.kickoff for item in builder.items] == [True, True]


async def test_kickoff_stays_marked_when_the_home_chat_is_replaced(bot_env):
    env = bot_env
    bot = await env.create(name="Ada")
    old = bot.chat_session_id
    sent = (await env.sent(old))[0]
    await _wait_idle(env, old)
    new = await chats.new_home_chat(env.service, bot)
    assert new != old

    # The old conversation is no Home Chat any more, and still the bot's: read back, as it was live.
    builder = env.sessions.get(old)._new_builder()
    builder.load_history([user_entry(sent)])
    [item] = builder.items
    assert item.text == texts.KICKOFF and item.kickoff is True


# --- The notes of the turn ------------------------------------------------------------------------------


async def test_bot_notes_live(bot_env):
    env = bot_env
    bot = await quiet_bot(env)
    chat = bot.chat_session_id
    await env.sessions.send(chat, "primeira")
    await env.sent(chat, 2)
    write(env, bot, "SOUL.md", "# Ada\n\nSó café.\n")
    await _wait_idle(env, chat)

    await env.sessions.send(chat, "segunda")
    wrapped = (await env.sent(chat, 3))[-1]
    assert wrapped.startswith(botnotes.NOTES_OPEN)
    first, second = users(env, chat)[-2:]
    assert first.bot_notes == [] and second.text == "segunda"
    assert second.bot_notes == ["soul"]

    # Read back from the saved conversation, the same item.
    reread = ConversationBuilder()
    reread.load_history([user_entry(wrapped)])
    assert reread.items[0].bot_notes == second.bot_notes
    # The screen heard of it: the last `item.upsert` of that item carries the kinds.
    snapshot = [i for i in env.sessions.get(chat).builder.snapshot() if i["id"] == second.id]
    assert snapshot[0]["bot_notes"] == ["soul"]


async def test_bot_notes_event_reaches_the_screen(bot_env):
    env = bot_env
    bot = await quiet_bot(env)
    chat = bot.chat_session_id
    await env.sessions.send(chat, "primeira")
    await env.sent(chat, 2)
    write(env, bot, "SOUL.md", "# Ada\n\nOutra alma.\n")
    await _wait_idle(env, chat)
    env.events.clear()
    await env.sessions.send(chat, "segunda")
    await env.sent(chat, 3)
    upserts = [
        e["data"] for e in env.events
        if e.get("type") == "item.upsert" and e["data"]["type"] == "user"
    ]
    assert [u["bot_notes"] for u in upserts if u["text"] == "segunda"] == [[], ["soul"]]
    assert all(u["text"] == "segunda" for u in upserts)


# --- The request between bots on the card ---------------------------------------------------------------


async def settle_after_timer(env) -> None:
    """Everything is over, the timer of the orchestration's commits (`CHANGED_DELAY`) too: it runs
    `reconcile_questions`, which changes the state of the requests, so a read before it and a read
    after it would disagree."""
    for _ in range(3):
        async with asyncio.timeout(5):
            while env.orchestration._changed_timer is not None:
                await asyncio.sleep(0.02)
        await settle(env)
        if env.orchestration._changed_timer is None:
            return


async def test_origin_has_bot_request(bot_env):
    env = bot_env
    resolver = OriginResolver(env.db_path)
    env.sessions.set_origin_provider(resolver.resolve, resolver.snapshot)
    hold, (ana, bia) = await two_bots(env, "Ana", "Bia")

    asked = await call(
        env, "send", bia.chat_session_id, to="bot:ana", type="question", subject="Revisar",
    )
    await env.sent(ana.chat_session_id, 2)
    handed = await call(
        env, "send", bia.chat_session_id, to="bot:ana", type="handoff", subject="Fazer",
    )
    await env.sent(ana.chat_session_id, 3)
    await settle_after_timer(env)

    def view(bot):
        return {"id": bot.id, "name": bot.name, "mascot": bot.mascot, "color": bot.color}

    cards = [item for item in users(env, ana.chat_session_id) if item.origin]
    messages = [m for card in cards for m in card.origin["messages"]]
    by_id = {m["id"]: m for m in messages}
    for message_id, verb in ((asked["messageId"], "asked"), (handed["messageId"], "handed_to")):
        request = by_id[message_id]["bot_request"]
        assert request["verb"] == verb
        assert request["fromBot"] == view(bia) and request["toBot"] == view(ana)
        assert isinstance(request["state"], str) and request["reason"] is None

    # Read back from the history: the same marks, with the state as it is now.
    snapshot = resolver.snapshot(ana.chat_session_id)
    sent = [m for c in env.clients(ana.chat_session_id) for m in c.sent if "botRequest" in str(m)]
    reread = []
    for text in sent:
        origin = snapshot(text)
        if origin:
            reread += origin["messages"]
    assert {m["id"] for m in reread} >= {asked["messageId"], handed["messageId"]}
    for message in reread:
        live = by_id[message["id"]]["bot_request"]
        assert message["bot_request"]["verb"] == live["verb"]
        assert message["bot_request"]["fromBot"] == live["fromBot"]
        row = env.rows("SELECT state FROM bot_requests WHERE message_id = ?", message["id"])[0]
        assert message["bot_request"]["state"] == row["state"]
    hold.release_all()


async def test_origin_bot_request_states_and_a_bot_that_is_gone(bot_env):
    env = bot_env
    resolver = OriginResolver(env.db_path)
    env.sessions.set_origin_provider(resolver.resolve, resolver.snapshot)
    hold, (ana, bia) = await two_bots(env, "Ana", "Bia")
    sent = await call(env, "send", bia.chat_session_id, to="bot:ana", type="question", subject="Um")
    await env.sent(ana.chat_session_id, 2)
    await settle(env)
    [card] = [m for m in env.clients(ana.chat_session_id)[0].sent if "botRequest" in str(m)]
    message_id = sent["messageId"]

    def request():
        return resolver.snapshot(ana.chat_session_id)(card)["messages"][0]["bot_request"]

    def set_row(**values):
        assignments = ", ".join(f"{name} = ?" for name in values)
        with closing(env.conn()) as conn, conn:
            conn.execute(
                f"UPDATE bot_requests SET {assignments} WHERE message_id = ?",
                (*values.values(), message_id),
            )

    # A request whose turn failed was sent: it keeps its verb and says why it ended.
    set_row(state="failed", reason="quebrou")
    assert (request()["verb"], request()["state"], request()["reason"]) == ("asked", "failed", "quebrou")
    # A request nobody took has its message, so it was sent: the verb stays, the state says the rest.
    set_row(state="dropped", reason="paused")
    assert (request()["verb"], request()["state"], request()["reason"]) == ("asked", "dropped", "paused")
    # The receiving bot is gone: the name the request saved stays, nothing else of it.
    set_row(to_bot_id="bot_gone")
    assert request()["toBot"] == {"id": None, "name": "Ana", "mascot": None, "color": None}
    # An owner's agent sent it: no bot.
    set_row(from_bot_id=None)
    assert request()["fromBot"] is None
    hold.release_all()


async def test_origin_without_a_request_says_none(bot_env):
    env = bot_env
    resolver = OriginResolver(env.db_path)
    env.sessions.set_origin_provider(resolver.resolve, resolver.snapshot)
    # Mail that is no request between bots: a card whose message has no row in bot_requests.
    from orchestration.helpers import insert_message, insert_run

    from claudio_maestro.orchestration.origin import card_sha
    bot = await env.create(name="Ada")
    chat = bot.chat_session_id
    await env.sent(chat)
    text = "cartão de correio comum"
    with closing(env.conn()) as conn, conn:
        insert_run(conn, "run_x")
        insert_message(conn, "msg_plain", "run_x")
        conn.execute(
            "INSERT INTO orch_chat_sends (operation_id, message_id, session_id, mailbox, state,"
            " card_sha256) VALUES ('op1', 'msg_plain', ?, 'run:run_x', 'delivered', ?)",
            (chat, card_sha(text)),
        )
    origin = resolver.resolve(chat, text)
    assert origin["messages"][0]["bot_request"] is None


# --- The bot on the summary of its conversations --------------------------------------------------------


async def test_session_bot_out_first_run_paused(bot_env):
    env = bot_env
    bot = await env.create(name="Ada")
    chat = bot.chat_session_id
    await env.sent(chat)
    summary = env.sessions.get(chat).summary()["bot"]
    assert summary["first_run"] is True and summary["paused"] is False

    await env.service.set_paused(bot.id, True)
    summary = env.sessions.get(chat).summary()["bot"]
    assert summary["paused"] is True and summary["first_run"] is True

    from claudio_maestro.api.sessions import SessionBotOut

    out = SessionBotOut(**summary)
    assert out.first_run is True and out.paused is True
    assert SessionBotOut(id="b", name="n", mascot="B1", color="c", home=True).paused is False
    await asyncio.sleep(0)
