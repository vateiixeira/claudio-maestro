"""The messages of the person to a bot's chat never join a turn under way: they wait in a queue and
leave one per turn, when the chat is idle, ahead of the mail of the orchestration. A paused bot takes
none. An ordinary conversation is left alone. Real conversations on a scripted fake agent."""

import asyncio
import threading
import time
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from claudio_maestro import botnotes, db
from claudio_maestro.agent.fake import FakeAgentFactory, PauseStep, text_turn
from claudio_maestro.app import create_app
from claudio_maestro.bots import chats, store, texts
from claudio_maestro.bots import items_texts as item_texts
from claudio_maestro.bots import service as service_module
from claudio_maestro.bots.errors import BotError
from claudio_maestro.config import Settings
from claudio_maestro.orchestration import addressing
from claudio_maestro.orchestration.store.messages import insert_message
from claudio_maestro.sessions import (
    ContinuedElsewhereError,
    EmptyMessageError,
    InvalidImageError,
)

pytestmark = pytest.mark.anyio

APP_ORIGIN = "http://localhost:6600"
BACKEND_URL = "http://127.0.0.1:6660"


def set_script(env, script) -> None:
    env.factory.script = script
    for client in env.factory.clients:
        client.script = script


async def wait_idle(env, chat):
    """Idle, with nothing pending, and the end of its last turn settled (memory and requests are
    written in threads, after the conversation reads as idle)."""
    async with asyncio.timeout(5):
        while env.sessions.get(chat).state != "idle" or env.sessions.get(chat).pending_turns:
            await asyncio.sleep(0.02)
        await env.service.settled()


async def ready_bot(env, name="Ada"):
    bot = await env.create(name=name)
    chat = bot.chat_session_id
    await env.sent(chat)
    await wait_idle(env, chat)
    with closing(env.conn()) as conn:
        store.update_bot(conn, bot.id, first_run=False)
    return bot


def pending_rows(env, chat) -> list[dict]:
    return env.rows("SELECT * FROM bot_pending_sends WHERE session_id = ? ORDER BY id", chat)


async def queue_empties(env, chat) -> None:
    """The agent has a message before the queue lets go of its row: the row goes once the send returns."""
    async with asyncio.timeout(5):
        while pending_rows(env, chat):
            await asyncio.sleep(0.02)


def user_items(env, chat):
    return [i for i in env.sessions.get(chat).builder.items if i.type == "user"]


class Gate:
    """A script whose turns hold until released, one gate per message."""

    def __init__(self, env):
        self.env = env
        self.steps: list[PauseStep] = []

    def __call__(self, content):
        step = PauseStep()
        self.steps.append(step)
        return [*text_turn("s", "ok")[:-1], step, text_turn("s", "ok")[-1]]

    async def reached(self, number: int):
        async with asyncio.timeout(5):
            while len(self.steps) < number or not self.steps[number - 1].reached.is_set():
                await asyncio.sleep(0.02)


async def hold_a_turn(env, bot):
    """A turn of the chat that stays open until the gate is released."""
    gate = Gate(env)
    set_script(env, gate)
    await env.sessions.send(bot.chat_session_id, "primeira")
    await gate.reached(1)
    return gate


async def test_busy_bot_chat_queues(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    gate = await hold_a_turn(env, bot)
    sent_before = await env.sent(chat, 2)

    result = await env.service.person_send(chat, "e a segunda?", [])
    assert result == {"queued": True, "state": env.sessions.get(chat).state}
    assert result["state"] == "running"
    # Nothing reached the agent; the row waits, and the screen already shows it, as pending.
    assert await env.sent(chat, 2) == sent_before
    assert [row["text"] for row in pending_rows(env, chat)] == ["e a segunda?"]
    shown = user_items(env, chat)[-1]
    assert (shown.text, shown.pending) == ("e a segunda?", True)

    gate.steps[0].release.set()
    await gate.reached(2)
    sent = await env.sent(chat, 3)
    assert sent[2] == "e a segunda?"
    await queue_empties(env, chat)
    # The same item, now sent.
    again = user_items(env, chat)[-1]
    assert (again.id, again.text, again.pending) == (shown.id, "e a segunda?", False)
    assert [i.text for i in user_items(env, chat)].count("e a segunda?") == 1
    gate.steps[1].release.set()
    await wait_idle(env, chat)


async def test_an_idle_bot_chat_takes_the_message_straight(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    result = await env.service.person_send(chat, "oi", [])
    assert result["send_started"] is True and "queued" not in result
    assert (await env.sent(chat, 2))[-1] == "oi"
    assert pending_rows(env, chat) == []


async def test_two_queued_and_mail_order(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    gate = await hold_a_turn(env, bot)

    await env.service.person_send(chat, "pessoa 1", [])
    await env.service.person_send(chat, "pessoa 2", [])
    # The mail comes while the turn is still open: it waits behind the person's messages too.
    assert await env.sessions.send_mail(chat, "correio", operation_id="mail-1") == "queued"
    assert await env.sessions.mail_state(chat) == "busy"

    gate.steps[0].release.set()
    await gate.reached(2)
    assert (await env.sent(chat, 3))[2] == "pessoa 1"
    # Mail is held while anything of the person's is still owed, even with the chat quiet.
    assert await env.sessions.mail_state(chat) == "busy"
    assert await env.sessions.send_mail(chat, "correio", operation_id="mail-1") == "queued"

    gate.steps[1].release.set()
    await gate.reached(3)
    assert (await env.sent(chat, 4))[3] == "pessoa 2"
    await queue_empties(env, chat)

    gate.steps[2].release.set()
    await wait_idle(env, chat)
    set_script(env, lambda content: text_turn("s", "ok"))
    assert await env.sessions.send_mail(chat, "correio", operation_id="mail-1") == "started"
    # Four turns ended: this one is the fifth, and a turn with no words of the person still takes the
    # note about the owner's unanswered questions.
    assert (await env.sent(chat, 5))[4] == botnotes.wrap(item_texts.UNANSWERED_NOTE, "correio")
    await wait_idle(env, chat)


async def test_the_orchestration_delivers_after_the_person_queue(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    gate = await hold_a_turn(env, bot)
    await env.service.person_send(chat, "pessoa", [])

    def write(unit):
        run = addressing.ensure_unbound_run(unit.conn, unit.clock())
        message = insert_message(
            unit.conn, clock=unit.clock, run_id=run, from_address="dispatch:ctx_w",
            to_address=addressing.session_address(chat), subject="assunto do correio", body="corpo", type="escalation",
        )
        unit.wake.append(message)
        return message

    await env.orchestration.run(write)
    await env.orchestration.delivery.settled()
    # The turn is still open: neither the queue nor the mail went in.
    assert len(await env.sent(chat, 2)) == 2

    gate.steps[0].release.set()
    await gate.reached(2)
    await queue_empties(env, chat)
    gate.steps[1].release.set()
    await gate.reached(3)
    gate.steps[2].release.set()
    await wait_idle(env, chat)
    sent = await env.sent(chat, 4)
    assert sent[2] == "pessoa"
    assert "assunto do correio" in sent[3] and len(sent) == 4


async def test_mail_never_joins_a_turn_under_way(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    gate = await hold_a_turn(env, bot)
    sent = await env.sent(chat, 2)
    assert await env.sessions.mail_state(chat) in ("busy", "soon")
    assert await env.sessions.send_mail(chat, "correio", operation_id="m") == "queued"
    assert await env.sent(chat, 2) == sent
    gate.steps[0].release.set()
    await wait_idle(env, chat)


async def test_paused_refuses(bot_env):
    env = bot_env
    bot = await ready_bot(env, "Ana")
    chat = bot.chat_session_id
    await env.service.set_paused(bot.id, True)
    with pytest.raises(BotError) as caught:
        await env.service.person_send(chat, "oi", [])
    assert caught.value.code == "bot_paused"
    assert caught.value.message == "Ana está pausado. Retome-o para conversar."
    assert pending_rows(env, chat) == []


async def test_the_queue_waits_while_the_bot_is_paused_and_goes_on_when_it_resumes(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    gate = await hold_a_turn(env, bot)
    await env.service.person_send(chat, "espera", [])
    await env.service.set_paused(bot.id, True)
    gate.steps[0].release.set()
    await wait_idle(env, chat)
    await asyncio.sleep(0.2)
    assert [row["text"] for row in pending_rows(env, chat)] == ["espera"]
    await env.service.set_paused(bot.id, False)
    await gate.reached(2)
    assert (await env.sent(chat, 3))[2] == "espera"
    gate.steps[1].release.set()
    await wait_idle(env, chat)
    await queue_empties(env, chat)


async def test_regular_session_unchanged(bot_env):
    env = bot_env
    plain = env.regular_session()
    gate = Gate(env)
    set_script(env, gate)
    await env.sessions.send(plain, "um")
    await gate.reached(1)
    # Not a bot's: the caller sends it, as always.
    assert await env.service.person_send(plain, "dois", []) is None
    await env.sessions.send(plain, "dois")
    # Straight into the turn under way, as before.
    assert (await env.sent(plain, 2))[1] == "dois"
    assert env.rows("SELECT * FROM bot_pending_sends") == []
    for step in gate.steps:
        step.release.set()
    await gate.reached(2)
    gate.steps[1].release.set()
    await wait_idle(env, plain)


async def test_a_chat_a_restart_interrupted_takes_the_message_and_resumes(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    await env.sessions.close_silently(chat)
    env.sessions.get(chat).save(turn_open=True)
    result = await env.service.person_send(chat, "continua", [])
    assert result["send_started"] is True and "queued" not in result
    assert pending_rows(env, chat) == []


async def test_a_chat_at_the_usage_limit_takes_the_message_as_the_retry(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    session = env.sessions.get(chat)
    session.usage_limited = True
    result = await env.service.person_send(chat, "de novo", [])
    assert result["send_started"] is True and "queued" not in result
    assert (await env.sent(chat, 2))[-1] == "de novo"


async def test_the_queue_refuses_what_a_send_would_refuse(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    gate = await hold_a_turn(env, bot)
    with pytest.raises(EmptyMessageError):
        await env.service.person_send(chat, "   ", [])
    with pytest.raises(InvalidImageError):
        await env.service.person_send(chat, "oi", [{"media_type": "text/plain", "data": "aGk="}])
    assert pending_rows(env, chat) == []
    gate.steps[0].release.set()
    await wait_idle(env, chat)


async def test_images_wait_with_the_message(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    gate = await hold_a_turn(env, bot)
    image = {"media_type": "image/png", "data": "aGk="}
    await env.service.person_send(chat, "olha", [image])
    gate.steps[0].release.set()
    await gate.reached(2)
    content = (await env.sent(chat, 3))[2]
    assert content[0] == {"type": "text", "text": "olha"}
    assert content[1]["type"] == "image" and content[1]["source"]["data"] == "aGk="
    gate.steps[1].release.set()
    await wait_idle(env, chat)


async def test_a_queued_message_carries_the_notes_of_a_person_turn(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    gate = await hold_a_turn(env, bot)
    (env.service.home_of(bot) / "SOUL.md").write_text("# Ada\n\nMudou.\n", encoding="utf-8")
    await env.service.person_send(chat, "depois", [])
    gate.steps[0].release.set()
    await gate.reached(2)
    sent = (await env.sent(chat, 3))[2]
    assert sent == botnotes.wrap(texts.SOUL_UPDATE_HEAD + "\n\n# Ada\n\nMudou.", "depois")
    gate.steps[1].release.set()
    await wait_idle(env, chat)


async def test_a_new_home_chat_takes_the_queue_with_it(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    old = bot.chat_session_id
    await hold_a_turn(env, bot)
    await env.service.person_send(old, "leva", [])
    # The process that opens for the new chat answers at once.
    env.factory.script = lambda content: text_turn("s", "ok")
    new = await chats.new_home_chat(env.service, env.service.get(bot.id))
    async with asyncio.timeout(5):
        while pending_rows(env, new) or pending_rows(env, old):
            await asyncio.sleep(0.02)
    assert (await env.sent(new))[0].endswith("leva")


async def test_the_queue_survives_a_restart_of_the_service(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute(
            "INSERT INTO bot_pending_sends (session_id, text, images, created_at) VALUES (?, ?, '[]', ?)",
            (chat, "esquecida", int(time.time())),
        )
    await env.service.start()
    async with asyncio.timeout(5):
        while pending_rows(env, chat):
            await asyncio.sleep(0.02)
    assert (await env.sent(chat, 2))[1] == "esquecida"


# --- The order on the screen ---------------------------------------------------------------------------


def conversation_order(env, chat) -> list[str]:
    return [
        i.text for i in env.sessions.get(chat).builder.items if i.type in ("user", "text") and i.text
    ]


async def test_a_queued_message_takes_its_place_after_the_reply_it_waited_for(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    steps: list[PauseStep] = []

    def script(content):
        step = PauseStep()
        steps.append(step)
        reply = text_turn("s", f"resposta {len(steps)}")
        return [reply[0], step, *reply[1:]]

    set_script(env, script)
    await env.sessions.send(chat, "pessoa 1")

    async def reached(number):
        async with asyncio.timeout(5):
            while len(steps) < number or not steps[number - 1].reached.is_set():
                await asyncio.sleep(0.02)

    await reached(1)
    await env.service.person_send(chat, "pessoa 2", [])
    steps[0].release.set()
    await reached(2)
    # Turn 2 is under way: the screen has the same order the saved conversation will give...
    assert conversation_order(env, chat)[-3:] == ["pessoa 1", "resposta 1", "pessoa 2"]
    # ...and the words of turn 1 are not turn 2's last words.
    assert env.sessions.get(chat).builder.last_assistant_text() is None
    steps[1].release.set()
    await wait_idle(env, chat)
    assert conversation_order(env, chat)[-4:] == ["pessoa 1", "resposta 1", "pessoa 2", "resposta 2"]
    removed = [e for e in env.events if e["type"] == "item.remove" and e["session_id"] == chat]
    assert len(removed) == 1 and removed[0]["data"]["item_id"].startswith("user-queued-")


# --- A message the chat cannot take now, and one it will never take -----------------------------------


async def test_a_passing_error_keeps_the_message_and_tries_again(bot_env, monkeypatch):
    monkeypatch.setattr(service_module, "POLL_SECONDS", 0.05)
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    gate = await hold_a_turn(env, bot)
    await env.service.person_send(chat, "tenta de novo", [])
    real = env.sessions._prepare_send
    attempts = {"failed": 0, "failing": True}

    async def flaky(session):
        if attempts["failing"]:
            attempts["failed"] += 1
            raise ContinuedElsewhereError("outro processo")
        return await real(session)

    monkeypatch.setattr(env.sessions, "_prepare_send", flaky)
    gate.steps[0].release.set()
    # It fails more than once: the row stays, and the message stays on the screen, as pending.
    async with asyncio.timeout(5):
        while attempts["failed"] < 2:
            await asyncio.sleep(0.02)
    assert [row["text"] for row in pending_rows(env, chat)] == ["tenta de novo"]
    assert user_items(env, chat)[-1].pending is True
    attempts["failing"] = False
    # Then it goes.
    await gate.reached(2)
    assert (await env.sent(chat, 3))[2] == "tenta de novo"
    await queue_empties(env, chat)
    assert user_items(env, chat)[-1].pending is False
    gate.steps[1].release.set()
    await wait_idle(env, chat)


async def test_a_message_the_chat_will_never_take_is_dropped_and_leaves_the_screen(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    gate = await hold_a_turn(env, bot)
    await env.service.person_send(chat, "ruim", [])
    await env.service.person_send(chat, "boa", [])
    real = env.sessions.send

    async def picky(session_id, text, *args, **kwargs):
        if text == "ruim":
            raise InvalidImageError("imagem inválida")
        return await real(session_id, text, *args, **kwargs)

    monkeypatch.setattr(env.sessions, "send", picky)
    gate.steps[0].release.set()
    await gate.reached(2)
    assert (await env.sent(chat, 3))[2] == "boa"
    await queue_empties(env, chat)
    assert "ruim" not in [i.text for i in user_items(env, chat)]
    gate.steps[1].release.set()
    await wait_idle(env, chat)


# --- The hold on the mail ---------------------------------------------------------------------------------


async def test_the_mail_is_held_while_the_message_is_being_written_to_the_queue(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    gate = await hold_a_turn(env, bot)
    inserting = threading.Event()
    go = threading.Event()
    real = env.service._insert_pending

    def slow(*args):
        inserting.set()
        go.wait(5)
        return real(*args)

    monkeypatch.setattr(env.service, "_insert_pending", slow)
    queued = asyncio.ensure_future(env.service.person_send(chat, "primeiro", []))
    await asyncio.to_thread(inserting.wait, 5)
    # The turn ends while the row is still being written: the mail must not slip in front of it.
    gate.steps[0].release.set()
    await asyncio.sleep(0.3)
    assert await env.sessions.mail_state(chat) == "busy"
    assert await env.sessions.send_mail(chat, "correio", operation_id="m-1") == "queued"
    go.set()
    await queued
    await gate.reached(2)
    assert (await env.sent(chat, 3))[2] == "primeiro"
    gate.steps[1].release.set()
    await wait_idle(env, chat)


async def test_a_failed_write_to_the_queue_does_not_hold_the_mail_for_good(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    gate = await hold_a_turn(env, bot)

    def broken(*args):
        raise RuntimeError("disco cheio")

    monkeypatch.setattr(env.service, "_insert_pending", broken)
    with pytest.raises(RuntimeError):
        await env.service.person_send(chat, "perdida", [])
    assert not env.service.mail_hold(chat)
    gate.steps[0].release.set()
    await wait_idle(env, chat)
    assert await env.sessions.mail_state(chat) == "idle"


async def post_mail(env, chat, subject: str):
    """A card of mail for the chat, handed to the orchestration as a worker's report is."""

    def write(unit):
        run = addressing.ensure_unbound_run(unit.conn, unit.clock())
        message = insert_message(
            unit.conn, clock=unit.clock, run_id=run, from_address="dispatch:ctx_w",
            to_address=addressing.session_address(chat), subject=subject, body="corpo", type="escalation",
        )
        unit.wake.append(message)
        return message

    return await env.orchestration.run(write)


async def test_mail_held_back_for_a_message_that_failed_to_be_written_goes_at_once(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    gate = await hold_a_turn(env, bot)
    inserting = threading.Event()
    go = threading.Event()

    def broken(*args):
        inserting.set()
        go.wait(5)
        raise RuntimeError("disco cheio")

    monkeypatch.setattr(env.service, "_insert_pending", broken)
    sending = asyncio.ensure_future(env.service.person_send(chat, "perdida", []))
    await asyncio.to_thread(inserting.wait, 5)
    gate.steps[0].release.set()
    await asyncio.sleep(0.3)
    # The chat is idle again, but the mail waits for the message that is being written.
    await post_mail(env, chat, "correio retido")
    await env.orchestration.delivery.settled()
    assert len(await env.sent(chat, 2)) == 2
    go.set()
    with pytest.raises(RuntimeError):
        await sending
    # Nothing is owed any more: the mail does not wait for a change of state that never comes.
    assert "correio retido" in (await env.sent(chat, 3))[2]
    await gate.reached(2)
    gate.steps[1].release.set()
    await wait_idle(env, chat)


async def test_mail_waits_no_longer_when_the_last_queued_message_is_refused(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    gate = await hold_a_turn(env, bot)
    await env.service.person_send(chat, "ruim", [])
    await post_mail(env, chat, "correio retido")
    await env.orchestration.delivery.settled()
    real = env.sessions.send

    async def picky(session_id, text, *args, **kwargs):
        if text == "ruim":
            raise InvalidImageError("imagem inválida")
        return await real(session_id, text, *args, **kwargs)

    monkeypatch.setattr(env.sessions, "send", picky)
    gate.steps[0].release.set()
    # Refusing the only message in the queue frees the mail that waited behind it.
    assert "correio retido" in (await env.sent(chat, 3))[2]
    await queue_empties(env, chat)
    await gate.reached(2)
    gate.steps[1].release.set()
    await wait_idle(env, chat)


async def test_requeue_reads_the_old_chat_under_the_lock_of_the_queue(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    seen: list[bool] = []
    real = env.service._queued_rows

    def watching(session_id):
        seen.append(env.service._queue_lock.locked())
        return real(session_id)

    monkeypatch.setattr(env.service, "_queued_rows", watching)
    await env.service.requeue(chat, "old-chat")
    assert seen == [True, True]


async def test_reading_the_queue_again_keeps_what_another_task_is_writing(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    env.service._owed.add("a-chat-being-written")
    await env.service.requeue(chat)
    assert "a-chat-being-written" in env.service._owed


# --- The queue and the new Home Chat ---------------------------------------------------------------------


async def test_a_new_home_chat_shows_the_queue_and_the_old_one_does_not(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    old = bot.chat_session_id
    await hold_a_turn(env, bot)
    await env.service.person_send(old, "leva", [])
    assert [(i.text, i.pending) for i in user_items(env, old)][-1] == ("leva", True)
    env.factory.script = lambda content: text_turn("s", "ok")

    sent = []

    async def not_yet(session_id):
        sent.append(session_id)

    monkeypatch.setattr(env.service, "_flush", not_yet)
    new = await chats.new_home_chat(env.service, env.service.get(bot.id))
    assert [(i.text, i.pending) for i in user_items(env, new)] == [("leva", True)]
    assert "leva" not in [i.text for i in user_items(env, old)]
    assert new in sent


async def test_the_screen_rebuilt_from_disk_shows_the_queue_again(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    gate = await hold_a_turn(env, bot)
    await env.service.person_send(chat, "espera", [])
    session = env.sessions.get(chat)
    # The conversation is built again (from the saved one): the queue is not in the file.
    session.builder = session._new_builder()
    session._history_loaded = False
    await session.ensure_history()
    assert [(i.text, i.pending) for i in user_items(env, chat)] == [("espera", True)]
    gate.steps[0].release.set()
    await gate.reached(2)
    assert [(i.text, i.pending) for i in user_items(env, chat)][-1] == ("espera", False)
    gate.steps[1].release.set()
    await wait_idle(env, chat)


# --- The route ----------------------------------------------------------------------------------------


@pytest.fixture
def api(home: Path, data_dir: Path) -> Iterator[TestClient]:
    factory = FakeAgentFactory(script=lambda content: text_turn("s", "ok"))
    app = create_app(
        settings=Settings(home_dir=home, data_dir=data_dir),
        agent_factory=factory,
        history_exists=lambda sid, cwd: any(
            c.options.session_id == sid and c.sent for c in factory.clients
        ),
    )
    with TestClient(
        app, base_url=BACKEND_URL, headers={"origin": APP_ORIGIN, "x-maestro": "1"}
    ) as client:
        client.app_state = app
        client.factory = factory
        yield client


def wait_for(predicate, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "tempo esgotado"
        time.sleep(0.02)


def test_the_route_queues_and_refuses(api):
    created = api.post("/api/bots", json={"name": "Ana"})
    assert created.status_code == 201
    bot = created.json()
    chat = bot["chat_session_id"]
    wait_for(lambda: api.get(f"/api/sessions/{chat}").json()["state"] == "idle")
    pause = PauseStep()
    api.factory.script = lambda content: [*text_turn("s", "ok")[:-1], pause, text_turn("s", "ok")[-1]]
    for client in api.factory.clients:
        client.script = api.factory.script
    assert api.post(f"/api/sessions/{chat}/messages", json={"text": "um"}).status_code == 202
    wait_for(pause.reached.is_set)

    queued = api.post(f"/api/sessions/{chat}/messages", json={"text": "dois"})
    assert queued.status_code == 202
    assert queued.json() == {"queued": True, "state": "running"}

    assert api.post(f"/api/bots/{bot['id']}/pause").status_code in (200, 204)
    refused = api.post(f"/api/sessions/{chat}/messages", json={"text": "tres"})
    assert refused.status_code == 409
    assert refused.json()["detail"] == {
        "code": "bot_paused", "message": "Ana está pausado. Retome-o para conversar.",
    }
    api.portal.call(pause.release.set)


# --- settled() ----------------------------------------------------------------------------------------------


async def test_settled_lets_the_loop_forget_a_task_that_finished_on_its_own(bot_env, monkeypatch):
    env = bot_env

    async def nothing():
        return None

    env.service._spawn(nothing())
    await asyncio.sleep(0)  # the task ran to its end; the callback that forgets it has not run yet
    assert env.service._tasks and all(task.done() for task in env.service._tasks)
    real = asyncio.gather
    calls = []

    def counted(*args, **kwargs):
        calls.append(1)
        if len(calls) > 20:
            raise RuntimeError("settled() spins without giving the loop a turn")
        return real(*args, **kwargs)

    monkeypatch.setattr(asyncio, "gather", counted)
    async with asyncio.timeout(5):
        await env.service.settled()
    assert not env.service._tasks
