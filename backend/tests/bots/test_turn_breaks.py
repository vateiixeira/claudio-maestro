"""A bot's turn that ends with no result (its process dies, the usage limit stops it, a new Home Chat
closes it), the origin of a fact written while another chat of the same bot runs a turn of mail, and
a restart of the backend in the middle of a turn (review of milestone 46: I1, I2, I3; RB A.4.4).
Real conversations on a scripted fake agent."""

import asyncio
import threading
from contextlib import closing

import pytest
from claude_agent_sdk import RateLimitEvent, RateLimitInfo

from bots.test_requests import (
    call,
    notice_to,
    notices_of,
    requests_of,
    settle,
    two_bots,
    wait_for,
)
from bots.test_turn_end import (  # noqa: F401  (ticking_clock: every mark gets its own second)
    FACT,
    fresh,
    history,
    memory_text,
    memory_with,
    person_turn,
    ready_bot,
    set_script,
    ticking_clock,
    wait_idle,
    writing,
)
from claudio_maestro.agent.fake import FailStep, PauseStep, init_message, text_turn
from claudio_maestro.bots import BotService, chats, store, turn_context, turns
from claudio_maestro.bots import service as service_module

pytestmark = pytest.mark.anyio

LABELED = f"{FACT} · from: outro agente"


async def wait_state(env, chat, *states: str) -> None:
    async with asyncio.timeout(5):
        while env.sessions.get(chat).state not in states:
            await asyncio.sleep(0.02)
    await env.service.settled()


def open_turns(env) -> list[dict]:
    return env.rows("SELECT * FROM bot_turns ORDER BY created_at, id")


def given(env, chat) -> dict:
    with closing(env.conn()) as conn:
        return turn_context.load_given(conn, chat)


# --- A turn that ends with no result (I1) --------------------------------------------------------------


async def test_crash_of_mail_turn_leaks_outside_label_into_next_owner_turn(bot_env):
    """A mail turn whose process dies (no ResultMessage) is closed all the same: the person's next
    turn gets no mark of another agent's on its facts."""
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    set_script(env, lambda content: [init_message("s"), FailStep()])
    await env.sessions.send_mail(chat, "oi", operation_id="op-crash")
    await wait_state(env, chat, "error")
    assert open_turns(env) == []
    set_script(env, writing(env, bot, memory_with(FACT)))
    await person_turn(env, bot)
    assert memory_text(env, bot) == memory_with(FACT)


async def test_a_person_turn_that_dies_does_not_make_the_next_mail_turn_the_persons(bot_env):
    """The mark of the person's turn goes with the turn that died: a mail turn that ends well after it
    does not end the first run."""
    env = bot_env
    bot = await env.create(name="Ada")
    chat = bot.chat_session_id
    await env.sent(chat)
    await wait_idle(env, chat)
    assert fresh(env, bot).first_run
    set_script(env, lambda content: [init_message("s"), FailStep()])
    await env.sessions.send(chat, "oi")
    await wait_state(env, chat, "error")
    assert turn_context.OWNER_TURN not in given(env, chat)
    set_script(env, lambda content: text_turn("s", "ok"))
    started = await env.sessions.send_mail(chat, "correio", operation_id="op-mail")
    assert started == "started"
    await wait_idle(env, chat)
    assert fresh(env, bot).first_run


async def test_the_usage_limit_closes_the_turn(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    limit = RateLimitEvent(
        rate_limit_info=RateLimitInfo(status="rejected", resets_at=1790000000, rate_limit_type="five_hour"),
        uuid="r", session_id="s",
    )
    set_script(env, lambda content: [init_message("s"), limit])
    await env.sessions.send_mail(chat, "oi", operation_id="op-limit")
    await wait_state(env, chat, "error")
    assert env.sessions.get(chat).error_kind == "usage_limit"
    assert open_turns(env) == []
    set_script(env, writing(env, bot, memory_with(FACT)))
    await person_turn(env, bot)
    assert memory_text(env, bot) == memory_with(FACT)


async def test_a_new_home_chat_in_the_middle_of_a_mail_turn_closes_it(bot_env):
    """The old Home Chat is closed in the middle of a turn of mail: that turn ends there, and leaves no
    mark of another agent's on what the person's turns write afterwards."""
    env = bot_env
    bot = await ready_bot(env)
    old = bot.chat_session_id
    pause = PauseStep()

    def mail_script(content):
        steps = text_turn("s", "ok")
        return [*steps[:-1], pause, steps[-1]]

    set_script(env, mail_script)
    assert await env.sessions.send_mail(old, "oi", operation_id="op-home") == "started"
    async with asyncio.timeout(5):
        await pause.reached.wait()
    new = await chats.new_home_chat(env.service, fresh(env, bot))
    pause.release.set()
    await env.service.settled()
    assert open_turns(env) == []
    set_script(env, writing(env, bot, memory_with(FACT)))
    await env.sessions.send(new, "anota isso")
    await wait_idle(env, new)
    assert memory_text(env, bot) == memory_with(FACT)


async def test_a_request_read_by_a_turn_that_died_fails_and_tells_the_sender(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")

    def dying(content):
        text = content if isinstance(content, str) else str(content)
        if "Tarefa que cai" in text and "Re: Tarefa que cai" not in text:
            return [init_message("s"), FailStep("O processo caiu")]
        return hold(content)

    set_script(env, dying)
    await call(env, "send", bia.chat_session_id, to="bot:ana", type="handoff", subject="Tarefa que cai")
    await wait_for(lambda: requests_of(env)[0]["state"] == "failed", "the request to fail")
    row = requests_of(env)[0]
    assert row["reason"] == "O processo caiu"
    await settle(env)
    notice = await notice_to(env, bia.chat_session_id, 2)
    assert "O turno de Ana falhou: O processo caiu." in notice
    assert len(notices_of(env)) == 1
    await wait_idle(env, bia.chat_session_id)
    assert open_turns(env) == []


async def test_a_result_then_the_process_dying_closes_the_turn_once(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    home = env.service.home_of(bot)

    def script(content):
        (home / "MEMORY.md").write_text(memory_with(FACT), encoding="utf-8")
        return [*text_turn("s", "ok"), FailStep()]

    set_script(env, script)
    await env.sessions.send_mail(chat, "oi", operation_id="op-once")
    await wait_state(env, chat, "error")
    await env.service.settled()
    assert memory_text(env, bot) == memory_with(LABELED)
    assert len(history(env, bot)) == 1
    cards = [event for event in env.events if event["type"] == "bot.memory_updated"]
    assert len(cards) == 1
    assert open_turns(env) == []


async def test_the_failure_of_a_turn_goes_with_that_turn_only(bot_env, monkeypatch):
    """Turn 1 read a handoff and ended well; its end is still being settled when turn 2 fails. The
    handoff is turn 1's: it ends unanswered, not failed, and turn 2's end does not touch it."""
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    chat = ana.chat_session_id
    gate = threading.Event()
    calls = []
    real = service_module.turn_end.settle_memory

    def slow(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            gate.wait(5)
        return real(*args, **kwargs)

    monkeypatch.setattr(service_module.turn_end, "settle_memory", slow)
    try:
        await call(env, "send", bia.chat_session_id, to="bot:ana", type="handoff", subject="Tarefa leve")
        await wait_for(lambda: calls, "the end of turn 1 to start")
        await env.sessions.send(chat, "quebra")
        async with asyncio.timeout(5):
            while env.sessions.get(chat).pending_turns or env.sessions.get(chat).state != "idle":
                await asyncio.sleep(0.02)
    finally:
        gate.set()
    await wait_for(lambda: requests_of(env)[0]["state"] != "read", "the request to end")
    await settle(env)
    row = requests_of(env)[0]
    assert (row["state"], row["reason"]) == ("unanswered", "ended")
    hold.release_all()


# --- The origin of a fact across the chats of a bot (I2) ----------------------------------------------


async def test_owner_turn_of_one_chat_strips_provenance_of_other_chat_mail_fact(bot_env):
    """Chat B (mail from another agent) writes a fact and is still running when chat A (the person)
    ends its turn: A's end takes the fact with the mark of another agent's."""
    env = bot_env
    bot = await ready_bot(env)
    home_chat = bot.chat_session_id
    side = await chats.start_side_chat(env.service, fresh(env, bot), title="lado", first_message=None)
    home = env.service.home_of(bot)
    pause = PauseStep()

    def mail_script(content):
        (home / "MEMORY.md").write_text(memory_with(FACT), encoding="utf-8")
        steps = text_turn("s", "ok")
        return [*steps[:-1], pause, steps[-1]]

    set_script(env, mail_script)
    assert await env.sessions.send_mail(side, "oi", operation_id="op-side") == "started"
    async with asyncio.timeout(5):
        await pause.reached.wait()
    # The person's turn in the Home Chat ends meanwhile (it writes nothing).
    set_script(env, lambda content: text_turn("s", "ok"))
    await env.sessions.send(home_chat, "oi")
    await wait_idle(env, home_chat)
    pause.release.set()
    await wait_idle(env, side)
    assert memory_text(env, bot) == memory_with(LABELED)


async def test_a_mail_turn_ended_and_not_yet_settled_marks_the_facts_another_chat_takes(
    bot_env, monkeypatch
):
    """Chat B's turn of mail ended and its end waits for the memory lock while chat A's end runs:
    A takes B's fact with the mark of another agent's."""
    env = bot_env
    bot = await ready_bot(env)
    home_chat = bot.chat_session_id
    side = await chats.start_side_chat(env.service, fresh(env, bot), title="lado", first_message=None)
    with closing(env.conn()) as conn, conn:
        turn = turns.open_turn(conn, side, {"source": turns.AGENT, "memory": None, "topics": None}, 1)
        turns.end(conn, turn, bot_id=bot.id, session_id=side, failed=False, reason=None, requests=[], now=2)
    set_script(env, writing(env, bot, memory_with(FACT)))
    await person_turn(env, bot)
    assert memory_text(env, bot) == memory_with(LABELED)
    assert home_chat != side


# --- A restart in the middle of a turn (I3) ------------------------------------------------------------


async def test_a_restart_between_the_promotion_and_the_end_keeps_the_label(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    home = env.service.home_of(bot)
    pause = PauseStep()

    def mail_script(content):
        (home / "MEMORY.md").write_text(memory_with(FACT), encoding="utf-8")
        steps = text_turn("s", "ok")
        return [*steps[:-1], pause, steps[-1]]

    set_script(env, mail_script)
    assert await env.sessions.send_mail(chat, "oi", operation_id="op-restart") == "started"
    async with asyncio.timeout(5):
        await pause.reached.wait()
    # The backend restarts; the process (in the agentd) goes on with the turn.
    await env.service.aclose()
    env.service = BotService(
        env.db_path, env.data_dir, env.sessions, env.orchestration, on_changed=env._changed
    )
    await env.service.start()
    pause.release.set()
    await wait_idle(env, chat)
    assert memory_text(env, bot) == memory_with(LABELED)
    assert open_turns(env) == []


async def test_an_end_the_restart_cut_short_is_settled_at_the_start(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    (env.service.home_of(bot) / "MEMORY.md").write_text(memory_with(FACT), encoding="utf-8")
    with closing(env.conn()) as conn, conn:
        turn = turns.open_turn(conn, chat, {"source": turns.AGENT, "memory": None, "topics": None}, 1)
        turns.end(conn, turn, bot_id=bot.id, session_id=chat, failed=False, reason=None, requests=[], now=2)
    await env.service.aclose()
    env.service = BotService(
        env.db_path, env.data_dir, env.sessions, env.orchestration, on_changed=env._changed
    )
    await env.service.start()
    await env.service.settled()
    assert memory_text(env, bot) == memory_with(LABELED)
    assert open_turns(env) == []


async def test_a_turn_left_open_without_a_process_is_closed_at_the_start(bot_env):
    """The restart found no process for a turn that was open (the agentd was gone): it is closed as a
    turn that failed, and its mark of the person's turn goes with it."""
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    chat = ana.chat_session_id
    receipt = await call(env, "send", bia.chat_session_id, to="bot:ana", type="handoff", subject="Tarefa segura")
    await hold.reached()
    await env.service.aclose()
    # The process of Ana's chat goes away while no backend is there to hear it.
    env.service = None
    await env.sessions.get(chat).close()
    assert [row["state"] for row in open_turns(env)] == ["open"]
    env.service = BotService(
        env.db_path, env.data_dir, env.sessions, env.orchestration, on_changed=env._changed
    )
    await env.service.start()
    await wait_for(lambda: requests_of(env)[0]["state"] == "failed", "the request to fail")
    await settle(env)
    assert requests_of(env)[0]["message_id"] == receipt["messageId"]
    assert "O turno de Ana falhou com um erro." in await notice_to(env, bia.chat_session_id, 2)
    hold.release_all()
    await wait_idle(env, bia.chat_session_id)
    assert open_turns(env) == []
    with closing(env.conn()) as conn:
        assert store.get_bot(conn, ana.id) is not None
