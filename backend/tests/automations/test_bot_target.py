"""The run of a bot: where it goes (the target and its refusals), the chat it runs in, the text the agent
gets and the rule that moves an automation made in a side chat into that chat. Real bot service on a
fake agent."""

import asyncio
import itertools
import shutil
import time
from contextlib import closing

import pytest
from bots.conftest import bot_env  # noqa: F401
from bots.test_chats import side_chat
from bots.test_pending_sends import ready_bot, wait_idle

from claudio_maestro import db
from claudio_maestro.automations import bot_runs, store, texts
from claudio_maestro.automations.bot_runs import (
    BotRunner,
    prompt_text,
    target_in_caller_chat,
)
from claudio_maestro.automations.dispatch import Gate, LaunchWithdrawn, Refusal, Sent
from claudio_maestro.bots import chats, turns
from claudio_maestro.bots import store as bot_store

pytestmark = pytest.mark.anyio

T0 = 1_800_000_000_000
_ids = itertools.count(1)


def make(env, bot, *, name: str = "Revisão diária", target: dict | None = None, **extra) -> dict:
    row = {
        "id": f"auto-{next(_ids)}", "name": name, "prompt": "revise os PRs", "timezone": "UTC", "rrule": "* * * * *",
        "dtstart": T0, "created_at": T0, "next_run_at": T0 + 60_000, "bot_id": bot.id if bot else "gone",
        "bot_target": target, **extra,
    }
    with closing(env.conn()) as conn, db.transaction(conn):
        return store.insert_automation(conn, row, now=T0)


def run_of(env, automation: dict, *, trigger: str = "scheduled") -> dict:
    with closing(env.conn()) as conn, db.transaction(conn):
        run, _ = store.create_run(conn, automation, trigger=trigger, scheduled_for=T0 + next(_ids), now=T0 + 1_000)
        # A run is sent to its chat while the dispatcher holds it `dispatching`.
        return store.update_run(conn, run["id"], {"status": "dispatching"}, now=T0 + 2_000)


@pytest.fixture(autouse=True)
async def no_grace(bot_env, monkeypatch):
    """The chats of the runs are looked at as soon as their turn is over. These runs stay `dispatching` (no
    dispatcher marks them), so the delivery of a result does not wait for them to start."""
    bot_env.service.release_grace = 0
    monkeypatch.setattr(bot_runs, "DISPATCHED_WAIT_S", 0)
    yield


def open_gate() -> Gate:
    return Gate(lambda: True)


def fresh(env, bot):
    with closing(env.conn()) as conn:
        return bot_store.get_bot(conn, bot.id)


async def deliver(env, bot, automation: dict, run: dict | None = None, gate: Gate | None = None) -> Sent:
    runner = BotRunner(env.service)
    target = runner.resolve(automation)
    return await runner.send(run or run_of(env, automation), automation, target, gate or open_gate())


# --- The target ---------------------------------------------------------------------------------------


async def test_target_ok(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    target = BotRunner(env.service).resolve(make(env, bot, target={"runsIn": "chat"}))
    assert (target.kind, target.bot_id, target.runs_in) == ("bot", bot.id, "chat")
    assert target.cwd == env.service.home_of(bot)
    # No saved target: a new conversation.
    assert BotRunner(env.service).resolve(make(env, bot)).runs_in == "new"


async def test_target_refusals_order(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    runner = BotRunner(env.service)
    automation = make(env, bot)

    shutil.rmtree(env.service.home_of(bot))
    await env.service.set_paused(bot.id, True)
    # Paused is tested before the folder: a folder deleted during the pause is told only after it.
    with pytest.raises(Refusal) as refused:
        runner.resolve(automation)
    assert (refused.value.code, refused.value.message) == ("botPaused", texts.BOT_PAUSED.format(bot=bot.name))

    await env.service.set_paused(bot.id, False)
    with pytest.raises(Refusal) as refused:
        runner.resolve(automation)
    assert (refused.value.code, refused.value.message) == ("botFolderMissing", texts.BOT_FOLDER_MISSING)

    with pytest.raises(Refusal) as refused:
        runner.resolve(make(env, None))
    assert (refused.value.code, refused.value.message) == ("botMissing", texts.BOT_MISSING)

    # The bots turned off come before everything else, the missing bot included.
    with closing(env.conn()) as conn, db.transaction(conn):
        bot_store.save_bots_settings(conn, {"enabled": False})
    with pytest.raises(Refusal) as refused:
        runner.resolve(make(env, None))
    assert (refused.value.code, refused.value.message) == ("botsOff", texts.BOTS_OFF)


# --- The text -----------------------------------------------------------------------------------------


async def test_prompt_texts():
    base = {"prompt": "Check the PRs.", "once": None, "on_rules": None}
    scheduled, manual = {"trigger": "scheduled"}, {"trigger": "manual"}
    by = 1_796_999_400_000  # 2026-12-11T14:30:00.000Z
    assert prompt_text(base, scheduled) == "Check the PRs."
    assert prompt_text({**base, "once": {"by": by}}, manual) == "Check the PRs."
    reminder = prompt_text({**base, "once": {"by": by}}, scheduled)
    assert reminder == texts.REMINDER_PROMPT.format(prompt="Check the PRs.", by="2026-12-11T14:30:00.000Z")
    assert reminder.startswith("Check the PRs.\n\n[Maestro: agora é 2026-12-11T14:30:00.000Z")
    deadline = prompt_text({**base, "once": {"by": by}, "on_rules": [{"event": "x"}]}, scheduled)
    assert deadline == texts.DEADLINE_PROMPT.format(prompt="Check the PRs.", by="2026-12-11T14:30:00.000Z")
    assert "o prazo 2026-12-11T14:30:00.000Z chegou" in deadline
    # A wait with no deadline, and a prompt with braces, go as they are.
    assert prompt_text({**base, "once": {}, "prompt": "{x}"}, scheduled) == "{x}"
    assert bot_runs.iso_utc(by + 7) == "2026-12-11T14:30:00.007Z"


# --- The chat of the run -------------------------------------------------------------------------------


async def test_new_side_chat_title(bot_env):
    env = bot_env
    bot = await ready_bot(env, "Ada")
    automation = make(env, bot, name="Revisão diária", target={"runsIn": "new"})
    run_of(env, automation), run_of(env, automation)
    run = run_of(env, automation)
    assert run["title"] == "Revisão diária run 3"

    sent = await deliver(env, bot, automation, run)

    assert sent.session_id not in (None, bot.chat_session_id)
    assert sent.message_id == turns.run_message_id(run["id"])
    with closing(env.conn()) as conn:
        row = conn.execute("SELECT title, project_id FROM sessions WHERE session_id = ?", (sent.session_id,)).fetchone()
    assert (row["title"], row["project_id"]) == ("Revisão diária run 3", bot.project_id)
    assert (await env.sent(sent.session_id))[0].endswith("revise os PRs")
    # The chat answers for the bot (acts for its owner) and is no conversation for the summaries agent.
    summary = {s["session_id"]: s for s in env.sessions.list_sessions()}[sent.session_id]
    assert summary["bot"]
    # When the turn is over and nobody looks at it, its process is let go: the client is closed, not just idle.
    await closed_client(env, sent.session_id)
    assert env.sessions.get(sent.session_id).client is None
    assert env.sessions.get(sent.session_id).state == "closed"


async def closed_client(env, session_id: str) -> None:
    async with asyncio.timeout(5):
        while not all(client.closed for client in env.clients(session_id)):
            await asyncio.sleep(0.02)


async def test_the_new_chat_stays_open_for_whoever_is_looking(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    env.service.release_grace = 0
    # The look at the chat (after the grace, in the service) waits for the screen to have said it is looking, and the
    # test waits for that look to be over: no clock decides who comes first.
    screen_looked = asyncio.Event()
    looked_at_the_chat = asyncio.Event()
    unwatched = env.service._release_unwatched

    async def after_the_screen(session_id: str, since: float) -> None:
        await screen_looked.wait()
        await unwatched(session_id, since)
        looked_at_the_chat.set()

    monkeypatch.setattr(env.service, "_release_unwatched", after_the_screen)
    automation = make(env, bot, target={"runsIn": "new"})
    sent = await deliver(env, bot, automation)
    async with asyncio.timeout(5):
        while not [e for e in env.events if e["type"] == "turn.result" and e["session_id"] == sent.session_id]:
            await asyncio.sleep(0.02)
    await env.sessions.mark_seen(sent.session_id)  # a screen showing the chat says so after the turn
    screen_looked.set()
    await asyncio.wait_for(looked_at_the_chat.wait(), 5)
    assert env.sessions.get(sent.session_id).client is not None
    assert not any(client.closed for client in env.clients(sent.session_id))


async def test_release_if_unwatched(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = side_chat(env, bot)
    await env.sessions.send(chat, "oi")
    await wait_idle(env, chat)
    since = time.monotonic()
    await env.sessions.mark_seen(chat)
    assert await env.sessions.release_if_unwatched(chat, since) is False  # looked at since
    assert await env.sessions.release_if_unwatched(chat, time.monotonic() + 1) is True
    assert env.sessions.get(chat).client is None
    # The conversation is still there, and the next message resumes it.
    assert await env.sessions.release_if_unwatched(chat, time.monotonic()) is False
    await env.sessions.send(chat, "volta")
    assert env.sessions.get(chat).client is not None


async def test_a_chat_that_is_not_new_is_not_released(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    await deliver(env, bot, make(env, bot, target={"runsIn": "chat"}))
    await wait_idle(env, bot.chat_session_id)
    await env.service.settled()
    # Nothing was asked to let go of it: the chat is not marked, so no look at it is ever scheduled.
    assert bot.chat_session_id not in env.service._release_chats
    assert bot.chat_session_id not in env.service._release_since
    assert env.sessions.get(bot.chat_session_id).client is not None


async def test_new_chat_with_its_own_agent(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    automation = make(env, bot, target={"runsIn": "new", "agentSetup": {"model": "haiku", "effort": "low"}})
    sent = await deliver(env, bot, automation)
    record = env.sessions.loaded_record(sent.session_id)
    assert (record.model, record.effort) == ("haiku", "low")


async def test_home_chat_when_no_chat_was_chosen(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    sent = await deliver(env, bot, make(env, bot, target={"runsIn": "chat"}))
    assert sent.session_id == bot.chat_session_id
    assert (await env.sent(bot.chat_session_id, 2))[-1].endswith("revise os PRs")


async def test_chosen_chat(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    side = side_chat(env, bot)
    automation = make(env, bot, target={"runsIn": "chat", "chat": {"sessionId": side}})
    assert (await deliver(env, bot, automation)).session_id == side


async def test_home_chat_closed_is_resumed(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    await env.sessions.update(home, finished=True)
    sent = await deliver(env, bot, make(env, bot, target={"runsIn": "chat"}))
    assert sent.session_id == home
    assert (await env.sent(home, 2))[-1].endswith("revise os PRs")
    assert not env.sessions.loaded_record(home).finished


async def test_chat_gone_home_if_gone(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    side = side_chat(env, bot)
    await env.sessions.update(side, finished=True)
    automation = make(env, bot, target={"runsIn": "chat", "chat": {"sessionId": side, "homeIfGone": True}})
    assert (await deliver(env, bot, automation)).session_id == bot.chat_session_id
    # A chat that is no more at all goes the same way.
    gone = make(env, bot, target={"runsIn": "chat", "chat": {"sessionId": "nao-existe", "homeIfGone": True}})
    assert (await deliver(env, bot, gone)).session_id == bot.chat_session_id


async def test_chat_gone_without_home_fails(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    side = side_chat(env, bot)
    await env.sessions.update(side, finished=True)
    automation = make(env, bot, target={"runsIn": "chat", "chat": {"sessionId": side}})
    with pytest.raises(Refusal) as refused:
        await deliver(env, bot, automation)
    assert refused.value.code == "botChatGone"
    assert refused.value.message == texts.BOT_CHAT_GONE.format(bot=bot.name, id=side)
    assert env.rows("SELECT * FROM bot_pending_sends") == []
    assert len(await env.sent(bot.chat_session_id)) == 1  # nothing but the kickoff


# --- The gate -----------------------------------------------------------------------------------------


async def test_a_withdrawn_gate_sends_nothing(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    automation = make(env, bot, target={"runsIn": "new"})
    gate = open_gate()
    gate.withdraw()
    chats_before = env.rows("SELECT session_id FROM sessions WHERE project_id = ?", bot.project_id)
    with pytest.raises(LaunchWithdrawn):
        await deliver(env, bot, automation, gate=gate)
    assert env.rows("SELECT session_id FROM sessions WHERE project_id = ?", bot.project_id) == chats_before
    assert env.rows("SELECT * FROM bot_pending_sends") == []


async def test_the_gate_is_accepted_with_what_was_sent(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    gate = open_gate()
    sent = await deliver(env, bot, make(env, bot, target={"runsIn": "chat"}), gate=gate)
    assert gate.accepted and gate.sent == sent


async def test_a_queued_prompt_is_accepted_too(bot_env):
    from bots.test_pending_sends import hold_a_turn

    env = bot_env
    bot = await ready_bot(env)
    gate_of_turn = await hold_a_turn(env, bot)
    gate = open_gate()
    sent = await deliver(env, bot, make(env, bot, target={"runsIn": "chat"}), gate=gate)
    assert gate.accepted and gate.sent == sent and sent.session_id == bot.chat_session_id
    assert len(env.rows("SELECT * FROM bot_pending_sends")) == 1
    gate_of_turn.steps[0].release.set()
    await gate_of_turn.reached(2)
    gate_of_turn.steps[1].release.set()
    await wait_idle(env, bot.chat_session_id)


async def test_a_refusal_of_the_chat_is_a_refusal(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    automation = make(env, bot, target={"runsIn": "chat"})
    runner = BotRunner(env.service)
    target = runner.resolve(automation)
    await env.service.set_paused(bot.id, True)  # paused between the last look and the send
    with pytest.raises(Refusal) as refused:
        await runner.send(run_of(env, automation), automation, target, open_gate())
    assert refused.value.code == "botPaused"


# --- Made in a chat (RA L 2.3) ---------------------------------------------------------------------------


async def test_caller_chat_rule(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    other = await env.create(name="Bia")
    side = side_chat(env, bot)
    home = bot.chat_session_id
    wait = {"runsIn": "chat"}
    recurring = {"runsIn": "new", "resultsTo": "chat"}

    def moved(target, caller, **kwargs):
        with closing(env.conn()) as conn:
            return target_in_caller_chat(conn, fresh(env, bot), target, caller, **kwargs)

    in_side = {"runsIn": "chat", "chat": {"sessionId": side, "homeIfGone": True}}
    # A wait made in a side chat waits there.
    assert moved(wait, side, wait=True) == in_side
    # A recurring one made without --runs-in runs there; the rest of the target stays.
    assert moved(recurring, side, wait=False, runs_in_default=True) == {**in_side, "resultsTo": "chat"}
    # A run in a chat is never reacted to: moving it there takes the switch off the target.
    reacting = {**recurring, "letBotReact": True}
    assert moved(reacting, side, wait=False, runs_in_default=True) == {**in_side, "resultsTo": "chat"}
    assert moved(reacting, home, wait=False, runs_in_default=True) == reacting  # not moved: it stays
    # ... but not when the person said where to run, or when it asks for its own agent.
    assert moved(recurring, side, wait=False, runs_in_default=False) == recurring
    own_agent = {**recurring, "agentSetup": {"model": "haiku"}}
    assert moved(own_agent, side, wait=False, runs_in_default=True) == own_agent
    # Made in the Home Chat: the recurring one stays new, the wait stays in the Home Chat.
    assert moved(recurring, home, wait=False, runs_in_default=True) == recurring
    assert moved(wait, home, wait=True) == wait
    # Made by another bot's chat, by no chat, from a chat that is closed, or with the chat already chosen: no change.
    assert moved(wait, other.chat_session_id, wait=True) == wait
    assert moved(wait, None, wait=True) == wait
    chosen = {"runsIn": "chat", "chat": {"sessionId": "x"}}
    assert moved(chosen, side, wait=True) == chosen
    await env.sessions.update(side, finished=True)
    assert moved(wait, side, wait=True) == wait
    # A recurring one that runs in a new conversation but asks nothing of the caller: not a wait, no flag.
    assert moved(recurring, side, wait=False) == recurring


async def test_caller_chat_rule_from_a_round(bot_env):
    """A round holds nothing for the owner: nothing an automation made in one does is left there."""
    env = bot_env
    bot = await ready_bot(env)
    round_chat = await chats.start_side_chat(
        env.service, bot, title="Ronda", first_message=None, automation_run_id="run-da-ronda"
    )
    wait = {"runsIn": "chat", "resultsTo": "chat"}
    recurring = {"runsIn": "new", "resultsTo": "chat", "letBotReact": True}
    with closing(env.conn()) as conn:
        assert target_in_caller_chat(conn, fresh(env, bot), wait, round_chat, wait=True) == wait
        assert target_in_caller_chat(
            conn, fresh(env, bot), recurring, round_chat, wait=False, runs_in_default=True
        ) == recurring


# --- A prompt that is taken back, and refusals of the chat ---------------------------------------------------


async def test_a_chat_made_for_a_run_that_is_withdrawn_is_put_away(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    automation = make(env, bot, target={"runsIn": "new"})
    wanted = [True]
    gate = Gate(lambda: wanted[0])
    real = chats.start_side_chat

    async def made_then_withdrawn(*args, **kwargs):
        session_id = await real(*args, **kwargs)
        wanted[0] = False  # the run stopped waiting on this launch right after the chat was made
        return session_id

    monkeypatch.setattr(chats, "start_side_chat", made_then_withdrawn)
    with pytest.raises(LaunchWithdrawn):
        await deliver(env, bot, automation, gate=gate)
    [made] = [r for r in env.rows("SELECT session_id, mark FROM sessions WHERE project_id = ?", bot.project_id)
              if r["session_id"] != bot.chat_session_id]
    assert made["mark"] == "discarded"
    assert env.rows("SELECT * FROM bot_pending_sends") == []
    assert [m for c in env.clients(made["session_id"]) for m in c.sent] == []
    assert not gate.accepted
    # Nothing is left waiting to let that chat go.
    assert made["session_id"] not in env.service._release_chats
    assert made["session_id"] not in env.service._release_since


async def test_the_registrations_to_release_do_not_pile_up(bot_env):
    env = bot_env
    service = env.service
    service.release_when_done("a")
    service._release_since["a"] -= 25 * 3600  # registered a day ago, its turn never opened
    service.release_when_done("b")
    assert set(service._release_chats) == {"b"} and set(service._release_since) == {"b"}
    # With no loop to wait in (a thread), the end of the turn only drops the registration.
    service._release_chats["b"] = time.monotonic()
    await asyncio.to_thread(service._schedule_release, "b")
    assert service._release_chats == {} and service._release_since == {}


async def test_a_bot_paused_before_the_chat_is_made_is_a_refusal(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    automation = make(env, bot, target={"runsIn": "new"})
    runner = BotRunner(env.service)
    target = runner.resolve(automation)
    await env.service.set_paused(bot.id, True)
    before = env.rows("SELECT session_id FROM sessions WHERE project_id = ?", bot.project_id)
    with pytest.raises(Refusal) as refused:
        await runner.send(run_of(env, automation), automation, target, open_gate())
    assert refused.value.code == "botPaused"
    assert env.rows("SELECT session_id FROM sessions WHERE project_id = ?", bot.project_id) == before


async def test_bots_turned_off_before_the_home_chat_is_asked_is_a_refusal(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    automation = make(env, bot, target={"runsIn": "chat", "chat": {"sessionId": "nao-existe", "homeIfGone": True}})
    runner = BotRunner(env.service)
    target = runner.resolve(automation)
    with closing(env.conn()) as conn, db.transaction(conn):
        bot_store.save_bots_settings(conn, {"enabled": False})
    with pytest.raises(Refusal) as refused:
        await runner.send(run_of(env, automation), automation, target, open_gate())
    assert refused.value.code == "botsOff"
