"""The Home Chat is never closed (SPEC 8.1): finished by the person, it is still the bot's chat, and
the next message or mail resumes it. A finished side chat, on the other hand, stays parked and ends
the questions it read."""

import asyncio
from collections import OrderedDict
from contextlib import closing

import pytest

from bots.test_chats import side_chat
from bots.test_pending_sends import ready_bot
from bots.test_requests import notices_of, two_bots, wait_for
from bots.test_requests_items import _read_question, requests_of
from claudio_maestro import db
from claudio_maestro.bots import chats, items, items_owner

pytestmark = pytest.mark.anyio


def write(env, chat, operation, *args, **kwargs):
    with closing(env.conn()) as conn, db.transaction(conn):
        bot, chat_id = items.writer(conn, chat)
        return operation(conn, bot, chat_id, *args, **kwargs)


def person(env, operation, *args, **kwargs):
    with closing(env.conn()) as conn, db.transaction(conn):
        return operation(conn, *args, **kwargs)


async def _answer_arrives(env, finish: bool) -> tuple[bool, str]:
    bot = await ready_bot(env)
    home = bot.chat_session_id
    write(env, home, items.add, title="Pagar a conta", now=1000, clock=lambda: 1.0)
    before = len(await env.sent(home))
    if finish:
        await env.sessions.update(home, finished=True)
        await asyncio.sleep(0.2)
    result = person(
        env, items_owner.owner_comment, 1, text="Pode pagar", images=[], plain=False, answers=None,
        skipped=[], request_id=None, now=2000,
    )
    await env.service.items_written([result], actor_session=None)
    try:
        await env.sent(home, before + 1)
        return True, home
    except TimeoutError:
        return False, home


async def test_answer_reaches_open_home_chat(bot_env):
    assert (await _answer_arrives(bot_env, finish=False))[0]


async def test_the_answer_of_the_person_resumes_a_finished_home_chat(bot_env):
    env = bot_env
    arrived, home = await _answer_arrives(env, finish=True)
    assert arrived
    # The agent has the message before the card is marked: the receipt is written after the send returns.
    async with asyncio.timeout(5):
        while [row["state"] for row in env.rows("SELECT state FROM orch_chat_sends")] != ["delivered"]:
            await asyncio.sleep(0.02)
    # The mail reopened the conversation, as a message of the person would.
    assert not env.sessions.loaded_record(home).finished


async def test_a_finished_home_chat_is_not_parked_but_a_finished_side_chat_is(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    side = side_chat(env, bot)
    await env.sessions.update(home, finished=True)
    await env.sessions.update(side, finished=True)
    assert await env.sessions.mail_state(home) != "parked"
    assert await env.sessions.mail_state(home, for_person=True) != "parked"
    assert await env.sessions.mail_state(side) == "parked"
    # The mail meant for the finished side chat goes to the Home Chat, which takes it.
    with closing(env.conn()) as conn:
        assert chats.mail_session(conn, bot, side) == home


async def test_a_home_chat_that_is_being_replaced_or_whose_bot_is_being_deleted_stays_parked(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    await env.sessions.update(home, finished=True)
    env.service._no_flush.add(home)
    assert await env.sessions.mail_state(home) == "parked"
    env.service._no_flush.discard(home)
    env.service._deleting.add(bot.id)
    assert await env.sessions.mail_state(home) == "parked"
    env.service._deleting.discard(bot.id)
    assert await env.sessions.mail_state(home) != "parked"


async def test_an_earlier_home_chat_is_parked_once_a_new_one_took_its_place(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    old = bot.chat_session_id
    await env.sessions.update(old, finished=True)
    new = await chats.new_home_chat(env.service, bot)
    assert new != old
    assert await env.sessions.mail_state(old) == "parked"


async def test_finishing_the_home_chat_leaves_the_questions_it_read_open(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    _read_question(env, ana, bia)  # read by Ana's Home Chat
    await env.sessions.update(ana.chat_session_id, finished=True)
    await asyncio.sleep(0.4)
    await env.service.reconcile_questions()
    assert requests_of(env)[0]["state"] == "read"
    assert not notices_of(env)
    hold.release_all()


async def test_finishing_a_side_chat_still_ends_the_questions_it_read(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    side = side_chat(env, ana)
    _read_question(env, ana, bia, side)
    await env.sessions.update(side, finished=True)
    await wait_for(lambda: requests_of(env)[0]["state"] == "unanswered", "the question to end")
    hold.release_all()


async def test_mail_that_was_on_its_way_does_not_reopen_a_side_chat_the_person_just_finished(bot_env):
    """The check of `mail_state` and the send are two steps: a side chat finished between them stays
    finished (only the Home Chat resumes with mail)."""
    env = bot_env
    bot = await ready_bot(env)
    side = side_chat(env, bot)
    session = env.sessions.get(side)
    await env.sessions.update(side, finished=True)
    await session.send_mail("cartão", None, "op_side", OrderedDict())
    assert session.record.finished
