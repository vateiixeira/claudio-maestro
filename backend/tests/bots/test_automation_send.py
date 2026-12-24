"""The send of a run of an automation to a bot's chat (`BotService.run_send`): it queues like the
person's message and never joins a turn; the run it belongs to rides on the queue row and on the turn
it opens; the turn counts as one with no words of the person; the facts it writes carry the label of
the automation; the result of the turn names the messages it answered. Real conversations on a fake agent."""

import asyncio
import itertools
import time
import uuid
from contextlib import closing

import pytest

from bots.conftest import bot_env  # noqa: F401
from bots.test_chats import side_chat
from bots.test_pending_sends import (
    Gate,
    hold_a_turn,
    pending_rows,
    ready_bot,
    set_script,
    user_items,
    wait_idle,
)
from bots.test_turn_end import FACT, memory_text, memory_with, writing
from claudio_maestro import db
from claudio_maestro.agent.base import AgentError
from claudio_maestro.agent.fake import FailStep, FakeAgentClient, text_turn
from claudio_maestro.automations import chat_rows
from claudio_maestro.automations import store as automations
from claudio_maestro.bots import service as service_module
from claudio_maestro.bots import turns
from claudio_maestro.bots.errors import BotError
from claudio_maestro.sessions import SendWithdrawnError

pytestmark = pytest.mark.anyio

T0 = 1_800_000_000_000
_occurrence = itertools.count(1)


def new_run(env, bot, *, name: str = "Revisão diária", **extra) -> dict:
    """An automation of the bot with a run waiting, in the database."""
    row = {
        "id": f"auto-{name}", "name": name, "prompt": "revise os PRs", "timezone": "UTC", "rrule": "* * * * *",
        "dtstart": T0, "created_at": T0, "next_run_at": T0 + 60_000, "bot_id": bot.id, **extra,
    }
    with closing(env.conn()) as conn, db.transaction(conn):
        automation = automations.get_automation(conn, row["id"]) or automations.insert_automation(conn, row, now=T0)
        run, _ = automations.create_run(conn, automation, trigger="manual", scheduled_for=T0 + next(_occurrence), now=T0 + 1_000)
        # A run is sent to its chat while the dispatcher holds it `dispatching`.
        return automations.update_run(conn, run["id"], {"status": "dispatching"}, now=T0 + 2_000)


def open_turns(env, chat) -> list[dict]:
    return env.rows("SELECT * FROM bot_turns WHERE session_id = ? AND state = 'open'", chat)


async def until(check, what: str = "the condition"):
    async with asyncio.timeout(5):
        while not check():
            await asyncio.sleep(0.02)


def results_of(env, chat) -> list[dict]:
    return [e["data"] for e in env.events if e["type"] == "turn.result" and e["session_id"] == chat]


async def test_run_send_queues_behind_turn(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    gate = await hold_a_turn(env, bot)
    run = new_run(env, bot)
    sent_before = await env.sent(chat, 2)

    result = await env.service.run_send(chat, "revise os PRs", run_id=run["id"])
    assert result == {"queued": True, "message_id": turns.run_message_id(run["id"])}
    # Nothing reached the agent; the row waits and says which run it is, and the screen shows it as pending.
    assert await env.sent(chat, 2) == sent_before
    rows = pending_rows(env, chat)
    assert [(row["text"], row["automation_run_id"]) for row in rows] == [("revise os PRs", run["id"])]
    assert env.sessions.get(chat).builder.items[-1].pending is True

    gate.steps[0].release.set()
    await gate.reached(2)
    assert (await env.sent(chat, 3))[2].endswith("revise os PRs")
    await until(lambda: pending_rows(env, chat) == [])  # the row goes once the send returned
    await until(lambda: open_turns(env, chat))
    [turn] = open_turns(env, chat)
    assert (turn["source"], turn["automation_run_id"]) == (turns.AUTOMATION, run["id"])
    gate.steps[1].release.set()
    await wait_idle(env, chat)
    await until(lambda: env.rows("SELECT * FROM bot_turns WHERE session_id = ?", chat) == [])  # settled


async def test_run_send_never_joins_turn(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    gate = await hold_a_turn(env, bot)
    run = new_run(env, bot)
    await env.service.run_send(chat, "do run", run_id=run["id"])
    await env.service.person_send(chat, "da pessoa", [])
    assert [row["text"] for row in pending_rows(env, chat)] == ["do run", "da pessoa"]
    assert len(await env.sent(chat, 2)) == 2

    # One message per turn: the run goes first, the person's waits for the end of the run's turn.
    gate.steps[0].release.set()
    await gate.reached(2)
    # The agent reached the gate, but the queue removes the run row after its send returns.
    async with asyncio.timeout(5):
        await env.service.settled()
    assert [row["text"] for row in pending_rows(env, chat)] == ["da pessoa"]
    sent = await env.sent(chat, 3)
    assert len(sent) == 3 and sent[2].endswith("do run")
    gate.steps[1].release.set()
    await gate.reached(3)
    assert (await env.sent(chat, 4))[3].endswith("da pessoa")
    gate.steps[2].release.set()
    await wait_idle(env, chat)


@pytest.mark.parametrize("how", ["cancelled", "finished", "automation_deleted"])
async def test_a_queued_prompt_of_a_run_that_is_over_is_never_sent(bot_env, how):
    """The reminder waits behind a turn; the person cancels the run (or deletes the wait or the automation): when the
    chat frees up, the prompt is dropped and the next message goes, as the project runner does."""
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    gate = await hold_a_turn(env, bot)
    run = new_run(env, bot)
    await env.service.run_send(chat, "lembrete velho", run_id=run["id"])
    await env.service.person_send(chat, "da pessoa", [])
    assert [row["text"] for row in pending_rows(env, chat)] == ["lembrete velho", "da pessoa"]
    with closing(env.conn()) as conn, db.transaction(conn):
        if how == "automation_deleted":
            automations.delete_automation(conn, run["automation_id"])
        else:
            status = "dispatch_failed" if how == "cancelled" else "completed"
            automations.update_run(conn, run["id"], {"status": status}, now=T0 + 3_000)

    gate.steps[0].release.set()
    await gate.reached(2)
    sent = await env.sent(chat, 3)
    assert sent[2].endswith("da pessoa") and not any(text.endswith("lembrete velho") for text in sent)
    # The agent reached the gate, but the queue removes the row after its send returns.
    async with asyncio.timeout(5):
        await env.service.settled()
    assert pending_rows(env, chat) == []
    gate.steps[1].release.set()
    await wait_idle(env, chat)
    assert open_turns(env, chat) == []


async def test_run_send_idle_goes_at_once_as_a_turn_with_no_words_of_the_person(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    gate = Gate(env)
    set_script(env, gate)
    run = new_run(env, bot)

    result = await env.service.run_send(chat, "revise os PRs", run_id=run["id"])
    assert result == {"sent": True, "message_id": turns.run_message_id(run["id"])}
    await gate.reached(1)
    await until(lambda: open_turns(env, chat))
    [turn] = open_turns(env, chat)
    assert (turn["source"], turn["automation_run_id"]) == (turns.AUTOMATION, run["id"])
    assert pending_rows(env, chat) == []
    gate.steps[0].release.set()
    await wait_idle(env, chat)
    # It is not the owner's turn: the first run of the bot did not end with it.
    with closing(env.conn()) as conn:
        assert (conn.execute("SELECT first_run FROM bots WHERE id = ?", (bot.id,)).fetchone()[0]) == 0


async def test_run_send_refuses_a_paused_bot(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    await env.service.set_paused(bot.id, True)
    run = new_run(env, bot)
    with pytest.raises(BotError) as raised:
        await env.service.run_send(bot.chat_session_id, "revise", run_id=run["id"])
    assert raised.value.code == "bot_paused"
    assert pending_rows(env, bot.chat_session_id) == []


async def test_run_send_ignores_a_conversation_that_is_no_bots(bot_env):
    env = bot_env
    run_id = "run-x"
    with pytest.raises(BotError) as raised:
        await env.service.run_send(env.regular_session(), "oi", run_id=run_id)
    assert raised.value.code == "bot_chat_not_found"


async def test_turn_result_carries_the_message_id_of_the_run(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    run = new_run(env, bot)
    queued = new_run(env, bot)  # a second run of the same automation
    before = len(results_of(env, chat))
    await env.service.run_send(chat, "um", run_id=run["id"])
    await wait_idle(env, chat)
    await env.service.run_send(chat, "dois", run_id=queued["id"])
    await wait_idle(env, chat)
    after = results_of(env, chat)[before:]
    assert [data["message_ids"] for data in after] == [
        [turns.run_message_id(run["id"])], [turns.run_message_id(queued["id"])],
    ]
    # What the person says has an id of its own too, and it is not the run's.
    await env.sessions.send(chat, "oi")
    await wait_idle(env, chat)
    [own] = results_of(env, chat)[-1]["message_ids"]
    assert own not in (turns.run_message_id(run["id"]), turns.run_message_id(queued["id"]))


async def test_memory_label(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    run = new_run(env, bot, name="Revisão diária")
    set_script(env, writing(env, bot, memory_with(FACT)))
    await env.service.run_send(bot.chat_session_id, "revise", run_id=run["id"])
    await wait_idle(env, bot.chat_session_id)
    assert f"{FACT} · from: Automação Revisão diária" in memory_text(env, bot)


async def test_memory_label_of_a_run_whose_automation_is_gone(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    run = new_run(env, bot, name="Efêmera")
    set_script(env, writing(env, bot, memory_with(FACT)))
    await env.service.run_send(bot.chat_session_id, "revise", run_id=run["id"])
    with closing(env.conn()) as conn, db.transaction(conn):
        automations.delete_automation(conn, run["automation_id"])
    await wait_idle(env, bot.chat_session_id)
    assert f"{FACT} · from: automação" in memory_text(env, bot)


async def test_person_turn_keeps_no_label_after_a_run(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    run = new_run(env, bot)
    await env.service.run_send(bot.chat_session_id, "revise", run_id=run["id"])
    await wait_idle(env, bot.chat_session_id)
    set_script(env, writing(env, bot, memory_with(FACT)))
    await env.sessions.send(bot.chat_session_id, "anota")
    await wait_idle(env, bot.chat_session_id)
    assert memory_text(env, bot) == memory_with(FACT)


# --- The prompt can be taken back until the chat has it (the gate of the launch) ----------------------------


class Wanted:
    """`still_wanted` of a test: a flag, and how many times it was asked."""

    def __init__(self, value: bool = True) -> None:
        self.value = value
        self.asked = 0

    def __call__(self) -> bool:
        self.asked += 1
        return self.value


def user_texts(env, chat) -> list[str]:
    return [item.text for item in env.sessions.get(chat).builder.items if item.type == "user"]


async def test_on_accepted_when_the_row_of_the_queue_is_written(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    gate = await hold_a_turn(env, bot)
    run = new_run(env, bot)
    seen = []
    await env.service.run_send(
        chat, "revise", run_id=run["id"], still_wanted=Wanted(),
        on_accepted=lambda message_id: seen.append((message_id, len(pending_rows(env, chat)))),
    )
    # Called once, with the row already there.
    assert seen == [(turns.run_message_id(run["id"]), 1)]
    gate.steps[0].release.set()
    await gate.reached(2)
    gate.steps[1].release.set()
    await wait_idle(env, chat)


async def test_on_accepted_when_the_agent_took_the_message(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    run = new_run(env, bot)
    seen = []

    def accepted(message_id):
        seen.append((message_id, [m for c in env.clients(chat) for m in c.sent]))

    await env.service.run_send(chat, "revise", run_id=run["id"], still_wanted=Wanted(), on_accepted=accepted)
    [(message_id, sent)] = seen
    assert message_id == turns.run_message_id(run["id"])
    assert sent[-1].endswith("revise")  # the agent had it when it was told
    await wait_idle(env, chat)


async def test_withdrawn_before_anything_sends_nothing(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    run = new_run(env, bot)
    sent_before = await env.sent(chat)
    accepted = []
    with pytest.raises(SendWithdrawnError):
        await env.service.run_send(
            chat, "revise", run_id=run["id"], still_wanted=Wanted(False), on_accepted=accepted.append
        )
    assert accepted == []
    assert await env.sent(chat) == sent_before
    assert pending_rows(env, chat) == []
    assert "revise" not in user_texts(env, chat)
    # The chat is free for the next message, and the mail is not held back by the refused one.
    assert env.service._reserved == {} and chat not in env.service._owed


async def test_withdrawn_while_the_chat_connects_sends_nothing(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    side = side_chat(env, bot)  # no process yet: the send has to connect one
    run = new_run(env, bot)
    connecting, release = asyncio.Event(), asyncio.Event()
    real_connect = FakeAgentClient.connect

    async def slow_connect(self):
        connecting.set()
        await release.wait()
        await real_connect(self)

    monkeypatch.setattr(FakeAgentClient, "connect", slow_connect)
    wanted, accepted = Wanted(), []
    task = asyncio.ensure_future(
        env.service.run_send(side, "revise", run_id=run["id"], still_wanted=wanted, on_accepted=accepted.append)
    )
    await asyncio.wait_for(connecting.wait(), 5)
    wanted.value = False  # the launch gave up while the connect was under way
    release.set()
    with pytest.raises(SendWithdrawnError):
        await task
    assert accepted == [] and pending_rows(env, side) == []
    assert [m for c in env.clients(side) for m in c.sent] == []
    assert user_texts(env, side) == []
    assert env.sessions.get(side).pending_turns == 0


async def test_withdrawn_before_the_row_of_the_queue_is_written(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    gate = await hold_a_turn(env, bot)
    run = new_run(env, bot)
    wanted = Wanted(False)
    with pytest.raises(SendWithdrawnError):
        await env.service.run_send(chat, "revise", run_id=run["id"], still_wanted=wanted)
    assert pending_rows(env, chat) == [] and chat not in env.service._owed
    gate.steps[0].release.set()
    await wait_idle(env, chat)


# --- The usage limit ----------------------------------------------------------------------------------------


def limit(env, chat, seconds: float | None) -> None:
    """The chat is held by the usage limit, which says it lifts in `seconds` (None: no time given)."""
    session = env.sessions.get(chat)
    session.usage_limited = True
    session.usage_resets_at = None if seconds is None else int(time.time() + seconds)


async def test_a_usage_limited_chat_queues_the_run_and_still_takes_the_person(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    run = new_run(env, bot)
    limit(env, chat, seconds=3600)
    sent_before = len(await env.sent(chat))
    accepted = []
    result = await env.service.run_send(
        chat, "revise", run_id=run["id"], still_wanted=Wanted(), on_accepted=accepted.append
    )
    # Queued, and counted as taken: the run waits for the chat as it would for a turn.
    assert result == {"queued": True, "message_id": turns.run_message_id(run["id"])}
    assert accepted == [turns.run_message_id(run["id"])]
    assert [row["automation_run_id"] for row in pending_rows(env, chat)] == [run["id"]]
    await env.service.settled()  # the flush the queueing started found the chat held
    assert len(await env.sent(chat)) == sent_before  # the limit holds it

    # The message of the person is the retry: it goes at once, past the queued run, and lifts the limit.
    answer = await env.service.person_send(chat, "tenta de novo", [])
    assert answer.get("send_started") and not answer.get("queued")
    await env.sent(chat, sent_before + 1)
    # The turn of the person ends, the chat is free, and the run goes out.
    await env.sent(chat, sent_before + 2)
    await wait_idle(env, chat)
    assert pending_rows(env, chat) == []
    assert (await env.sent(chat))[-1].endswith("revise")


# --- The ids of the messages ---------------------------------------------------------------------------------


async def test_every_message_to_a_bot_chat_has_an_id_of_its_own(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    before = len(results_of(env, chat))
    await env.sessions.send(chat, "oi")
    await wait_idle(env, chat)
    [first] = results_of(env, chat)[before:]
    assert len(first["message_ids"]) == 1
    await env.service.person_send(chat, "de novo", [])
    await wait_idle(env, chat)
    assert len(results_of(env, chat)[-1]["message_ids"]) == 1
    assert results_of(env, chat)[-1]["message_ids"] != first["message_ids"]
    # An ordinary conversation is left as it was: its messages carry no id of their own.
    plain = env.regular_session()
    await env.sessions.send(plain, "oi")
    async with asyncio.timeout(5):
        while not results_of(env, plain):
            await asyncio.sleep(0.02)
    assert results_of(env, plain)[-1]["message_ids"] == []


async def test_the_id_of_a_turn_that_died_does_not_go_to_the_next_turn(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    run = new_run(env, bot)
    set_script(env, lambda content: [FailStep("o processo caiu")])
    await env.service.run_send(chat, "revise", run_id=run["id"])
    async with asyncio.timeout(5):
        while env.sessions.get(chat).state != "error":
            await asyncio.sleep(0.02)
    set_script(env, lambda content: text_turn("s", "ok"))
    before = len(results_of(env, chat))
    await env.sessions.send(chat, "e agora?")
    await wait_idle(env, chat)
    [after] = results_of(env, chat)[before:]
    assert len(after["message_ids"]) == 1
    assert turns.run_message_id(run["id"]) not in after["message_ids"]


async def test_the_id_of_a_message_that_never_connected_is_not_kept(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    side = side_chat(env, bot)
    run = new_run(env, bot)
    env.factory.connect_error = AgentError("Não foi possível conectar ao agente.")
    with pytest.raises(BotError) as refused:
        await env.service.run_send(side, "revise", run_id=run["id"])
    assert refused.value.code == "bot_chat_refused"
    env.factory.connect_error = None
    await env.sessions.send(side, "agora vai")
    async with asyncio.timeout(5):
        while not results_of(env, side):
            await asyncio.sleep(0.02)
    ids = results_of(env, side)[-1]["message_ids"]
    assert len(ids) == 1 and turns.run_message_id(run["id"]) not in ids


async def test_a_limit_with_no_time_to_end_does_not_hold_the_run(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    run = new_run(env, bot)
    limit(env, chat, seconds=None)
    result = await env.service.run_send(chat, "revise", run_id=run["id"], still_wanted=Wanted())
    assert result == {"sent": True, "message_id": turns.run_message_id(run["id"])}
    assert pending_rows(env, chat) == []
    await wait_idle(env, chat)


async def test_a_run_held_by_a_limit_goes_out_by_itself_when_the_limit_ends(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    run = new_run(env, bot)
    # The clock of the chat is the test's: no real time passes, and nothing depends on the load.
    clock = [1_000.0]
    session = env.sessions.get(chat)
    session._wall_clock = lambda: clock[0]
    session.usage_limited = True
    session.usage_resets_at = 1_060
    sent_before = len(await env.sent(chat))

    result = await env.service.run_send(chat, "revise", run_id=run["id"], still_wanted=Wanted())
    assert result["queued"] is True
    await env.service.settled()  # the flush the queueing started found the chat held
    # The queue is looked at again when the limit ends (plus a moment), and not before.
    timer = env.service._limit_timers[chat]
    delay = timer.when() - asyncio.get_running_loop().time()
    assert 60 < delay <= 60 + service_module.LIMIT_FLUSH_SLACK_SECONDS
    await env.service._flush(chat)  # looked at while the limit holds: it stays
    assert len(await env.sent(chat)) == sent_before
    assert [row["automation_run_id"] for row in pending_rows(env, chat)] == [run["id"]]

    # The clock goes past `resets_at`; the timer fires. Nobody writes to the chat, and the run goes out.
    clock[0] = 1_061.0
    timer.cancel()
    env.service._limit_fired(chat)
    sent = await env.sent(chat, sent_before + 1)
    assert sent[-1].endswith("revise") and len(sent) == sent_before + 1
    await wait_idle(env, chat)
    assert pending_rows(env, chat) == []
    assert chat not in env.service._limit_timers


# --- The run must still be waiting on the launch when its row is written -----------------------------------------


@pytest.mark.parametrize("status", ["pending", "dispatch_failed", "dispatched"])
async def test_no_row_is_written_for_a_run_that_is_not_dispatching(bot_env, status):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    gate = await hold_a_turn(env, bot)
    run = new_run(env, bot)
    with closing(env.conn()) as conn, db.transaction(conn):
        automations.update_run(conn, run["id"], {"status": status}, now=T0 + 3_000)
    accepted = []
    with pytest.raises(SendWithdrawnError):
        await env.service.run_send(
            chat, "revise", run_id=run["id"], on_accepted=accepted.append, still_wanted=lambda: True
        )
    assert pending_rows(env, chat) == [] and accepted == [] and chat not in env.service._owed
    gate.steps[0].release.set()
    await wait_idle(env, chat)


async def test_no_row_is_written_for_a_run_that_is_gone(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    gate = await hold_a_turn(env, bot)
    with pytest.raises(SendWithdrawnError):
        await env.service.run_send(chat, "revise", run_id="nao-existe", still_wanted=lambda: True)
    assert pending_rows(env, chat) == []
    gate.steps[0].release.set()
    await wait_idle(env, chat)


# --- A message that is taken back leaves the chat as the person had it --------------------------------------------


async def test_a_withdrawn_message_does_not_reopen_a_finished_home_chat(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    await env.sessions.update(chat, finished=True)
    run = new_run(env, bot)

    class SecondLookNo:
        calls = 0

        def __call__(self) -> bool:
            self.calls += 1
            return self.calls == 1  # the first look (before the message is recorded) says yes

    look = SecondLookNo()
    with pytest.raises(SendWithdrawnError):
        await env.service.run_send(chat, "revise", run_id=run["id"], still_wanted=look)
    assert look.calls == 2
    assert env.sessions.loaded_record(chat).finished is True
    assert "revise" not in user_texts(env, chat)
    # A message that goes does reopen it.
    await env.service.run_send(chat, "agora sim", run_id=new_run(env, bot)["id"], still_wanted=Wanted())
    assert not env.sessions.loaded_record(chat).finished
    await wait_idle(env, chat)


# --- A later turn of a round, told to the Home Chat (`followup`) ------------------------------------------


def recorded(env, chat: str, run: dict, message_id: str) -> None:
    """The message as the ledger keeps it once the agent was given it."""
    with closing(env.conn()) as conn, db.transaction(conn):
        chat_rows.note_run_message(
            conn, chat, run["id"], message_id, "já foi", 1, chat_rows.run_facts(conn, run["id"]), kind="followup"
        )


def test_the_ref_of_a_later_turn():
    message_id = turns.followup_message_id("turn_1")
    assert message_id == turns.followup_message_id("turn_1") != turns.followup_message_id("turn_2")
    assert str(uuid.UUID(message_id)) == message_id
    ref = f"{service_module.FOLLOWUP_REF}{message_id}:run-1"
    assert ref == f"followup:{message_id}:run-1"
    assert service_module.run_ref_parts(ref) == ("run-1", message_id, "followup")


async def test_a_later_turn_is_queued_once_and_goes_with_its_id(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    run = new_run(env, bot)
    message_id = turns.followup_message_id("turn_1")
    gate = await hold_a_turn(env, bot)

    for _ in range(2):
        result = await env.service.run_send(chat, "o PR", run_id=run["id"], followup=message_id)
        assert result == {"queued": True, "message_id": message_id}
    assert [row["automation_run_id"] for row in pending_rows(env, chat)] == [f"followup:{message_id}:{run['id']}"]
    assert [i.text for i in env.sessions.get(chat).builder.items if getattr(i, "pending", False)] == ["o PR"]

    gate.steps[0].release.set()
    await gate.reached(2)
    gate.steps[1].release.set()
    await wait_idle(env, chat)
    assert results_of(env, chat)[-1]["message_ids"] == [message_id]
    # Sent and gone from the queue: asked again, it is not sent again.
    await env.service.run_send(chat, "o PR", run_id=run["id"], followup=message_id)
    await wait_idle(env, chat)
    assert pending_rows(env, chat) == [] and len(await env.sent(chat, 1)) == 3


async def test_a_later_turn_goes_at_once_when_the_chat_is_idle(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    run = new_run(env, bot)
    message_id = turns.followup_message_id("turn_1")
    await env.service.run_send(chat, "o PR", run_id=run["id"], followup=message_id)
    await wait_idle(env, chat)
    assert (await env.sent(chat, 2))[-1].endswith("o PR") and pending_rows(env, chat) == []


@pytest.mark.parametrize("kind", ["followup", "result"])
async def test_a_queued_message_the_agent_was_already_given_is_not_sent_again(bot_env, kind):
    """A backend that stopped between handing the message to the agent and taking its row off the queue."""
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    run = new_run(env, bot)
    message_id = turns.followup_message_id("turn_1") if kind == "followup" else turns.result_message_id(run["id"])
    ref = f"followup:{message_id}:{run['id']}" if kind == "followup" else f"result:{run['id']}"
    recorded(env, chat, run, message_id)
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute(
            "INSERT INTO bot_pending_sends (session_id, text, images, created_at, automation_run_id)"
            " VALUES (?, 'já foi', '[]', 1, ?)", (chat, ref),
        )
    sent = await env.sent(chat, 1)

    await env.service.requeue(chat)
    await wait_idle(env, chat)

    assert await env.sent(chat, 1) == sent and pending_rows(env, chat) == []
    assert all(not getattr(i, "pending", False) for i in env.sessions.get(chat).builder.items)


async def test_the_message_is_recorded_before_the_agent_is_given_it(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    run = new_run(env, bot)
    message_id = turns.followup_message_id("turn_1")
    seen: list[list] = []
    real = FakeAgentClient.send

    async def send(self, content, *, message_id=None):
        seen.append(env.rows("SELECT message_id, kind FROM automation_run_messages"))
        await real(self, content, message_id=message_id)

    monkeypatch.setattr(FakeAgentClient, "send", send)
    await env.service.run_send(chat, "o PR", run_id=run["id"], followup=message_id)
    await wait_idle(env, chat)
    assert seen == [[{"message_id": message_id, "kind": "followup"}]]


async def test_a_later_turn_given_up_by_the_queue_loses_no_run(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    run = new_run(env, bot)
    lost: list[str] = []
    env.service.on_run_turn_end = lambda run_id, *args, **kwargs: lost.append(run_id)
    env.service._lose_run_message({"automation_run_id": f"followup:m-1:{run['id']}"})
    assert lost == []


# --- What waits in the queue says where it comes from -----------------------------------------------------


def dispatched(env, run: dict, at: int = T0 + 3_000) -> dict:
    with closing(env.conn()) as conn, db.transaction(conn):
        return automations.update_run(conn, run["id"], {"dispatched_at": at}, now=at)


async def reload(env, chat) -> None:
    """The conversation built again from the saved one: the queue is not in the file."""
    session = env.sessions.get(chat)
    session.builder = session._new_builder()
    session._history_loaded = False
    await session.ensure_history()


@pytest.mark.parametrize(
    ("extra", "kind"),
    [
        ({}, "automation_run"),
        ({"again_id": str(uuid.UUID(int=7))}, "automation_run"),
        ({"result": True}, "automation_result"),
        ({"followup": turns.followup_message_id("turn_1")}, "automation_result"),
    ],
    ids=["prompt", "again", "result", "followup"],
)
async def test_a_queued_message_of_a_run_says_where_it_comes_from(bot_env, extra, kind):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    run = dispatched(env, new_run(env, bot))
    gate = await hold_a_turn(env, bot)

    await env.service.run_send(chat, "o PR", run_id=run["id"], **extra)
    shown = user_items(env, chat)[-1]
    assert shown.pending is True
    assert shown.origin == {
        "kind": kind, "runId": run["id"], "automationId": run["automation_id"], "name": "Revisão diária",
        "trigger": "manual", "scheduledFor": run["scheduled_for"], "dispatchedAt": T0 + 3_000,
    }

    await reload(env, chat)
    [rebuilt] = [i for i in user_items(env, chat) if i.pending]
    assert (rebuilt.id, rebuilt.origin) == (shown.id, shown.origin)

    gate.steps[0].release.set()
    await gate.reached(2)
    await until(lambda: pending_rows(env, chat) == [])
    [sent] = [i for i in user_items(env, chat) if i.text == "o PR"]
    assert (sent.pending, sent.origin) == (False, shown.origin)
    gate.steps[1].release.set()
    await wait_idle(env, chat)


async def test_the_queue_read_again_keeps_where_it_comes_from(bot_env):
    """`requeue`: the rows changed in the database (a new Home Chat took them)."""
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    run = dispatched(env, new_run(env, bot))
    gate = await hold_a_turn(env, bot)
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute(
            "INSERT INTO bot_pending_sends (session_id, text, images, created_at, automation_run_id)"
            " VALUES (?, 'o PR', '[]', 1, ?)", (chat, f"result:{run['id']}"),
        )

    await env.service.requeue(chat)
    shown = user_items(env, chat)[-1]
    assert (shown.pending, shown.origin["kind"], shown.origin["runId"]) == (True, "automation_result", run["id"])

    gate.steps[0].release.set()
    await gate.reached(2)
    gate.steps[1].release.set()
    await wait_idle(env, chat)


async def test_a_queued_message_of_a_run_nothing_knows_goes_with_no_origin(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    gate = await hold_a_turn(env, bot)

    await env.service.run_send(chat, "o PR", run_id="sumido", result=True)
    shown = user_items(env, chat)[-1]
    assert (shown.text, shown.pending, shown.origin) == ("o PR", True, None)
    await reload(env, chat)
    [rebuilt] = [i for i in user_items(env, chat) if i.pending]
    assert (rebuilt.text, rebuilt.origin) == ("o PR", None)

    gate.steps[0].release.set()
    await gate.reached(2)
    gate.steps[1].release.set()
    await wait_idle(env, chat)
