"""The end of the turn of a run of a bot and the delivery of its result (reference L 2.4 to 2.6, 5.1, 5.2): nothing
for a quiet or empty result, a note in the Home Chat for a result of a new chat, a message that opens a turn with
`letBotReact`, the owner told when the turn did not finish, a run answered together with another message, the
reasons a result cannot be read, a turn that stands at a question. Real bot service on a fake agent."""

import asyncio
import itertools
import json
import sqlite3
from contextlib import closing

import pytest
from bots.conftest import bot_env  # noqa: F401
from bots.test_chats import side_chat
from bots.test_pending_sends import (
    Gate,
    hold_a_turn,
    pending_rows,
    queue_empties,
    ready_bot,
    set_script,
    wait_idle,
)
from bots.test_turn_breaks import wait_state
from claude_agent_sdk import RateLimitEvent, RateLimitInfo, TextBlock, ThinkingBlock

from automations.test_bot_target import make, open_gate, run_of
from claudio_maestro import db
from claudio_maestro.agent.base import AgentError
from claudio_maestro.agent.fake import (
    FailStep,
    FakeAgentClient,
    PauseStep,
    init_message,
    response_messages,
    result_message,
    text_turn,
)
from claudio_maestro.automations import bot_runs, chat_rows, store, texts
from claudio_maestro.automations.bot_runs import BotRunner
from claudio_maestro.automations.recovery import Recovery
from claudio_maestro.bots import BotService, automation_notes, chats, turns
from claudio_maestro.bots import service as service_module
from claudio_maestro.bots import store as bot_store
from claudio_maestro.bots.errors import BotError
from claudio_maestro.sessions import InvalidImageError, SessionNotFoundError

pytestmark = pytest.mark.anyio

T0 = 1_800_000_000_000
_ids = itertools.count(1000)

NEW_CHAT = {"runsIn": "new", "resultsTo": "chat"}


class Notices:
    """The notices of the owner, as a test hears them."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def refused(self, automation, refusal) -> None: ...

    def not_launched(self, automation, run=None) -> None: ...

    def could_not_finish(self, bot_id: str, automation: dict, session_id: str) -> None:
        self.calls.append((bot_id, automation["id"], session_id))


@pytest.fixture
def notices() -> Notices:
    return Notices()


def dispatched_run(env, bot, *, target: dict | None = NEW_CHAT, session_id: str = "run-chat", **extra) -> tuple[dict, dict]:
    """An automation of the bot and a run of it that was handed to its chat: `dispatched`."""
    automation = make(env, bot, target=target, **extra)
    with closing(env.conn()) as conn, db.transaction(conn):
        run, _ = store.create_run(conn, automation, trigger="scheduled", scheduled_for=T0 + next(_ids), now=T0 + 1_000)
        run = store.update_run(
            conn, run["id"], {
                "status": "dispatched", "session_id": session_id, "message_id": turns.run_message_id(run["id"]),
                "dispatched_at": T0 + 2_000,
            }, now=T0 + 2_000,
        )
    return automation, run


def run_row(env, run_id: str) -> dict:
    with closing(env.conn()) as conn:
        return store.get_run(conn, run_id)


def note_rows(env) -> list[dict]:
    return env.rows("SELECT * FROM bot_automation_notes ORDER BY created_at, run_id")


def own_ids(run: dict) -> list[str]:
    return [turns.run_message_id(run["id"])]


def home_notes(env, bot) -> list:
    return [
        item for item in env.sessions.get(bot.chat_session_id).builder.items
        if getattr(item, "presentation", None) == "automation-result"
    ]


# --- Nothing to deliver ----------------------------------------------------------------------------------


async def test_quiet_result_delivers_nothing(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    _, run = dispatched_run(env, bot)
    await BotRunner(env.service).deliver(run["id"], "success", "Nada novo.\n\nNO_REPLY", message_ids=own_ids(run))
    final = run_row(env, run["id"])
    assert (final["status"], final["output_snapshot"], final["error"]) == ("completed", "Nada novo.\n\nNO_REPLY", None)
    assert note_rows(env) == [] and home_notes(env, bot) == []


@pytest.mark.parametrize("text", [None, "", "  \n\t"])
async def test_a_result_with_no_words_delivers_nothing(bot_env, text):
    env = bot_env
    bot = await ready_bot(env)
    _, run = dispatched_run(env, bot)
    await BotRunner(env.service).deliver(run["id"], "success", text)
    final = run_row(env, run["id"])
    assert (final["status"], final["output_snapshot"]) == ("completed", None)
    assert note_rows(env) == []


async def test_the_snapshot_is_the_trimmed_text(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    _, run = dispatched_run(env, bot, target={"runsIn": "new", "resultsTo": "none"})
    await BotRunner(env.service).deliver(run["id"], "success", "\n  Feito.  \n")
    assert run_row(env, run["id"])["output_snapshot"] == "Feito."


async def test_results_to_none_delivers_nothing(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    _, run = dispatched_run(env, bot, target={"runsIn": "new", "resultsTo": "none"})
    await BotRunner(env.service).deliver(run["id"], "success", "Dois PRs parados.")
    final = run_row(env, run["id"])
    assert (final["status"], final["output_snapshot"], final["error"]) == ("completed", "Dois PRs parados.", None)
    assert note_rows(env) == []


@pytest.mark.parametrize("react", [False, True])
async def test_runs_in_chat_result_stays(bot_env, react):
    env = bot_env
    bot = await ready_bot(env)
    _, run = dispatched_run(env, bot, target={"runsIn": "chat", "resultsTo": "chat", "letBotReact": react})
    sent = len(await env.sent(bot.chat_session_id))
    await BotRunner(env.service).deliver(run["id"], "success", "Dois PRs parados.")
    assert run_row(env, run["id"])["status"] == "completed"
    # The result is already in the chat where the run ran: no note and no message.
    assert note_rows(env) == [] and len(await env.sent(bot.chat_session_id)) == sent


# --- A note in the Home Chat ----------------------------------------------------------------------------


async def test_new_chat_result_becomes_note(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    automation, run = dispatched_run(env, bot, name="Varredura diária")
    await BotRunner(env.service, clock=lambda: T0 + 5_000).deliver(
        run["id"], "success", "Dois PRs parados.\n\n- #12\n- #15", message_ids=own_ids(run)
    )
    final = run_row(env, run["id"])
    assert (final["status"], final["output_snapshot"], final["error"]) == (
        "completed", "Dois PRs parados.\n\n- #12\n- #15", None,
    )
    [row] = note_rows(env)
    assert (row["run_id"], row["session_id"], row["read_with"]) == (run["id"], bot.chat_session_id, None)
    with closing(env.conn()) as conn:
        saved = automation_notes.get(conn, run["id"])
    assert saved == {
        "automationId": automation["id"], "automationName": "Varredura diária", "botName": "Ada",
        "runId": run["id"], "sessionId": "run-chat", "trigger": "schedule", "outcome": "finished",
        "result": "Dois PRs parados.\n\n- #12\n- #15", "at": T0 + 5_000,
    }
    # The chat shows it as a status item of its own, with the line an old client paints.
    [item] = home_notes(env, bot)
    assert item.id == f"automation-result:{run['id']}"
    assert item.automation_result == saved
    assert item.text == texts.RESULT_NOTE_TEXT.format(
        name="Varredura diária", verb=texts.RESULT_VERB["finished"], line="Dois PRs parados."
    )


async def test_an_event_run_is_an_event_note(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    _, run = dispatched_run(env, bot, dtstart=bot_runs.schedule.EVENT_ONLY_DTSTART, rrule="")
    await BotRunner(env.service).deliver(run["id"], "success", "Visto.")
    with closing(env.conn()) as conn:
        assert automation_notes.get(conn, run["id"])["trigger"] == "event"


async def test_the_result_of_the_note_is_cut_at_8000(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    _, run = dispatched_run(env, bot)
    await BotRunner(env.service).deliver(run["id"], "success", "x" * 9_000)
    with closing(env.conn()) as conn:
        saved = automation_notes.get(conn, run["id"])
    assert len(saved["result"]) == 8_000 and saved["result"].endswith("…")
    # The run keeps it whole.
    assert run_row(env, run["id"])["output_snapshot"] == "x" * 9_000


async def test_a_note_that_cannot_be_written_keeps_the_run_completed_with_the_reason(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    _, run = dispatched_run(env, bot)

    def broken(*args, **kwargs):
        raise OSError("disco cheio")

    monkeypatch.setattr(automation_notes, "save", broken)
    await BotRunner(env.service).deliver(run["id"], "success", "Dois PRs parados.")
    final = run_row(env, run["id"])
    assert (final["status"], final["error"], final["error_code"]) == (
        "completed", texts.RESULT_NOTE_FAILED, bot_runs.CODE_RESULT_NOTE_FAILED,
    )
    assert final["output_snapshot"] == "Dois PRs parados."


async def test_a_result_is_delivered_once(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    _, run = dispatched_run(env, bot)
    runner = BotRunner(env.service)
    await runner.deliver(run["id"], "success", "Primeiro.")
    await runner.deliver(run["id"], "success", "Segundo.")
    assert run_row(env, run["id"])["output_snapshot"] == "Primeiro."
    assert len(note_rows(env)) == 1


# --- letBotReact -----------------------------------------------------------------------------------------

REACT = {"runsIn": "new", "resultsTo": "chat", "letBotReact": True}


async def test_let_bot_react_opens_turn(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    automation, run = dispatched_run(env, bot, name="Varredura diária", target=REACT)
    runner = BotRunner(env.service)
    ended: list[tuple] = []
    real = runner.on_run_turn_end
    env.service.on_run_turn_end = lambda *args, **kwargs: (ended.append(args), real(*args, **kwargs))[1]
    gate_script = []
    set_script(env, lambda content: (gate_script.append(content), text_turn("s", "Entendi."))[1])

    await runner.deliver(run["id"], "success", "Dois PRs parados.", message_ids=own_ids(run))
    final = run_row(env, run["id"])
    assert (final["status"], final["output_snapshot"], final["error"]) == ("completed", "Dois PRs parados.", None)
    # The Home Chat got the result as a message, and no note.
    assert (await env.sent(chat, 2))[-1].endswith(
        texts.RESULT_MESSAGE.format(automation="Varredura diária", message="Dois PRs parados.")
    )
    assert note_rows(env) == [] and home_notes(env, bot) == []
    await wait_idle(env, chat)
    # Its turn ended with the id of the result, not of the prompt: it is the bot's reaction, not the end of the run.
    result = [e["data"] for e in env.events if e["type"] == "turn.result" and e["session_id"] == chat][-1]
    assert result["message_ids"] == [turns.result_message_id(run["id"])]
    assert ended == []
    assert run_row(env, run["id"])["status"] == "completed"
    assert len(await env.sent(chat, 2)) == 2  # nothing was sent again


async def test_let_bot_react_with_a_busy_home_chat(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    _, run = dispatched_run(env, bot, name="Varredura diária", target=REACT)
    runner = BotRunner(env.service)
    ended: list[tuple] = []
    real = runner.on_run_turn_end
    env.service.on_run_turn_end = lambda *args, **kwargs: (ended.append(args), real(*args, **kwargs))[1]
    gate = await hold_a_turn(env, bot)

    await runner.deliver(run["id"], "success", "Dois PRs parados.")
    # The run is `dispatched`, not `dispatching`: the busy chat takes the message in its queue all the same.
    final = run_row(env, run["id"])
    assert (final["status"], final["error"]) == ("completed", None)
    [row] = pending_rows(env, chat)
    assert row["automation_run_id"] == f"result:{run['id']}"
    assert row["text"] == texts.RESULT_MESSAGE.format(automation="Varredura diária", message="Dois PRs parados.")

    gate.steps[0].release.set()
    await gate.reached(2)
    assert (await env.sent(chat, 3))[-1] == row["text"]
    await queue_empties(env, chat)
    gate.steps[1].release.set()
    await wait_idle(env, chat)
    result = [e["data"] for e in env.events if e["type"] == "turn.result" and e["session_id"] == chat][-1]
    assert result["message_ids"] == [turns.result_message_id(run["id"])]
    assert ended == []


async def test_the_result_can_be_sent_again_to_a_chat_while_the_run_failed(bot_env):
    """A run in `dispatch_failed` (task 8's "Enviar de novo") still queues its message: only a send with a gate
    asks that the run be `dispatching`."""
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    _, run = dispatched_run(env, bot, target=REACT)
    with closing(env.conn()) as conn, db.transaction(conn):
        store.update_run(conn, run["id"], {"status": "dispatch_failed", "error": "x"}, now=T0 + 3_000)
    gate = await hold_a_turn(env, bot)
    await env.service.run_send(chat, "de novo", run_id=run["id"], again_id="again-1")  # "Enviar de novo" has its own id
    assert [row["text"] for row in pending_rows(env, chat)] == ["de novo"]
    gate.steps[0].release.set()
    await gate.reached(2)
    gate.steps[1].release.set()
    await wait_idle(env, chat)


async def test_let_bot_react_that_cannot_be_sent(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    _, run = dispatched_run(env, bot, target=REACT)
    await env.service.set_paused(bot.id, True)
    await BotRunner(env.service).deliver(run["id"], "success", "Dois PRs parados.")
    final = run_row(env, run["id"])
    assert (final["status"], final["error"], final["error_code"]) == ("completed", None, None)
    assert final["output_snapshot"] == "Dois PRs parados."
    # The words are not lost: the note of the run keeps them for the Home Chat.
    assert (note_of(env, run)["outcome"], note_of(env, run)["result"]) == ("finished", "Dois PRs parados.")
    assert pending_rows(env, bot.chat_session_id) == []


# --- A turn that did not finish ---------------------------------------------------------------------------


async def test_failed_turn_notice_and_note(bot_env, notices):
    env = bot_env
    bot = await ready_bot(env)
    automation, run = dispatched_run(env, bot, name="Checagem do build")
    await BotRunner(env.service, notices).deliver(run["id"], "failure", "O build quebrou: falta o token.")
    final = run_row(env, run["id"])
    assert (final["status"], final["error"], final["error_code"]) == (
        "dispatch_failed", texts.TURN_ENDED_UNFINISHED.format(outcome="failure"), bot_runs.CODE_TURN_ENDED_UNFINISHED,
    )
    assert final["error_params"] == {"outcome": "failure"}
    assert notices.calls == [(bot.id, automation["id"], "run-chat")]
    # The delivery was a note: it says the run could not finish, with its last words.
    with closing(env.conn()) as conn:
        saved = automation_notes.get(conn, run["id"])
    assert (saved["outcome"], saved["result"]) == ("couldNotFinish", "O build quebrou: falta o token.")


async def test_a_turn_with_no_words_that_did_not_finish_says_how_it_ended(bot_env, notices):
    env = bot_env
    bot = await ready_bot(env)
    _, run = dispatched_run(env, bot)
    await BotRunner(env.service, notices).deliver(run["id"], "interrupted", None)
    with closing(env.conn()) as conn:
        saved = automation_notes.get(conn, run["id"])
    assert saved["result"] == texts.TURN_ENDED_UNFINISHED.format(outcome="interrupted")
    assert run_row(env, run["id"])["error_params"] == {"outcome": "interrupted"}


@pytest.mark.parametrize("target", [
    {"runsIn": "chat", "resultsTo": "chat"}, {"runsIn": "new", "resultsTo": "none"},
    {"runsIn": "chat", "resultsTo": "chat", "letBotReact": True},
])
async def test_a_turn_that_did_not_finish_leaves_no_note_when_the_result_was_no_note(bot_env, notices, target):
    env = bot_env
    bot = await ready_bot(env)
    _, run = dispatched_run(env, bot, target=target)
    await BotRunner(env.service, notices).deliver(run["id"], "failure", "caiu")
    assert run_row(env, run["id"])["status"] == "dispatch_failed"
    assert note_rows(env) == [] and len(notices.calls) == 1


async def test_a_run_the_bot_reacts_to_that_did_not_finish_leaves_a_note_and_opens_no_turn(bot_env, notices):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    _, run = dispatched_run(env, bot, target=REACT)
    told = await env.sent(chat, 1)
    await BotRunner(env.service, notices).deliver(run["id"], "failure", "O build quebrou.")
    assert run_row(env, run["id"])["status"] == "dispatch_failed"
    with closing(env.conn()) as conn:
        saved = automation_notes.get(conn, run["id"])
    assert (saved["outcome"], saved["result"]) == ("couldNotFinish", "O build quebrou.")
    assert len(home_notes(env, bot)) == 1
    await wait_idle(env, chat)
    assert await env.sent(chat, 1) == told and pending_rows(env, chat) == []


async def test_a_run_the_home_chat_has_a_note_of_is_not_told_again_as_a_message(bot_env):
    """A backend that stopped between the note and the close of the run, and came back with the bot reacting
    (the upgrade turns it on): the run is closed, never told twice."""
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    automation, run = dispatched_run(env, bot, target=REACT)
    runner = BotRunner(env.service)
    await runner._add_note(bot, automation, run, "finished", "Dois PRs parados.")
    told = await env.sent(chat, 1)
    await runner.deliver(run["id"], "success", "Dois PRs parados.", message_ids=own_ids(run))
    final = run_row(env, run["id"])
    assert (final["status"], final["output_snapshot"], final["error"]) == ("completed", "Dois PRs parados.", None)
    await wait_idle(env, chat)
    assert await env.sent(chat, 1) == told and pending_rows(env, chat) == []
    assert len(note_rows(env)) == 1


async def test_the_notice_follows_the_switch_of_the_bot(bot_env, notices):
    env = bot_env
    bot = await ready_bot(env)
    _, run = dispatched_run(env, bot)
    switches = {**bot.notifications, "couldNotFinish": False}
    await env.service.update_settings(bot.id, {"notifications": switches})
    await BotRunner(env.service, notices).deliver(run["id"], "failure", "caiu")
    assert run_row(env, run["id"])["status"] == "dispatch_failed"
    assert notices.calls == []  # the owner turned it off
    # The run still failed and the note is there.
    assert len(note_rows(env)) == 1


async def test_a_paused_bot_does_not_tell_its_owner(bot_env, notices):
    env = bot_env
    bot = await ready_bot(env)
    _, run = dispatched_run(env, bot)
    await env.service.set_paused(bot.id, True)
    await BotRunner(env.service, notices).deliver(run["id"], "failure", "caiu")
    assert run_row(env, run["id"])["status"] == "dispatch_failed"
    assert notices.calls == []


async def test_without_a_notices_object_the_run_still_fails(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    _, run = dispatched_run(env, bot)
    await BotRunner(env.service).deliver(run["id"], "failure", "caiu")
    assert run_row(env, run["id"])["status"] == "dispatch_failed"


# --- Answered together, and what cannot be read ---------------------------------------------------------


@pytest.mark.parametrize("outcome", ["success", "failure"])
async def test_answered_together(bot_env, notices, outcome):
    env = bot_env
    bot = await ready_bot(env)
    _, run = dispatched_run(env, bot)
    await BotRunner(env.service, notices).deliver(
        run["id"], outcome, "Respondi tudo.", message_ids=[*own_ids(run), "outra-mensagem"]
    )
    final = run_row(env, run["id"])
    assert (final["status"], final["output_snapshot"], final["error"], final["error_code"]) == (
        "completed", None, texts.ANSWERED_TOGETHER, bot_runs.CODE_ANSWERED_TOGETHER,
    )
    assert note_rows(env) == [] and notices.calls == []


@pytest.mark.parametrize(("reason", "literal"), [
    ("removed", "A mensagem deste run foi removida do chat antes de ser enviada, então nenhum resultado foi enviado."),
    ("edited", "A mensagem deste run foi editada no chat antes de ser enviada, então nenhum resultado foi enviado."),
    (
        "unattributed",
        "O Maestro não conseguiu saber qual resposta do chat era a deste run, então nenhum resultado foi enviado.",
    ),
    (
        "unread",
        "O Maestro não conseguiu ler como o turno deste run terminou, então nenhum resultado foi enviado.",
    ),
])
async def test_unreadable_result_reasons(bot_env, notices, reason, literal):
    env = bot_env
    bot = await ready_bot(env)
    _, run = dispatched_run(env, bot)
    await BotRunner(env.service, notices).deliver(run["id"], "success", "Algo.", unavailable=reason)
    final = run_row(env, run["id"])
    assert (final["status"], final["error"], final["error_code"], final["error_params"]) == (
        "dispatch_failed", literal, bot_runs.CODE_RESULT_UNAVAILABLE, {"reason": reason},
    )
    assert final["output_snapshot"] is None and note_rows(env) == [] and notices.calls == []


async def test_a_reply_that_is_not_the_runs_is_unattributed(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    _, run = dispatched_run(env, bot)
    await BotRunner(env.service).deliver(run["id"], "success", "Algo.", message_ids=["de-outro-run"])
    assert run_row(env, run["id"])["error"] == texts.UNAVAILABLE_UNATTRIBUTED


async def test_a_turn_that_names_no_message_is_not_judged(bot_env):
    """After a restart the conversation no longer remembers the ids it sent: nothing says the reply is not the run's."""
    env = bot_env
    bot = await ready_bot(env)
    _, run = dispatched_run(env, bot)
    await BotRunner(env.service).deliver(run["id"], "success", "Algo.", message_ids=[])
    assert run_row(env, run["id"])["status"] == "completed"


# --- Which runs are closed --------------------------------------------------------------------------------


@pytest.mark.parametrize("status", ["dispatch_failed", "completed", "skipped_unavailable"])
async def test_a_settled_run_stays_as_it_is(bot_env, status):
    env = bot_env
    bot = await ready_bot(env)
    _, run = dispatched_run(env, bot)
    with closing(env.conn()) as conn, db.transaction(conn):
        store.update_run(conn, run["id"], {"status": status, "error": "antes"}, now=T0 + 3_000)
    await BotRunner(env.service).deliver(run["id"], "success", "Dois PRs parados.")
    final = run_row(env, run["id"])
    assert (final["status"], final["error"], final["output_snapshot"]) == (status, "antes", None)
    assert note_rows(env) == []


async def test_a_turn_that_ends_before_the_run_is_marked_started_waits_for_it(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    _, run = dispatched_run(env, bot)
    with closing(env.conn()) as conn, db.transaction(conn):
        store.update_run(conn, run["id"], {"status": "dispatching"}, now=T0 + 3_000)
    runner = BotRunner(env.service)
    runner._launched.add(run["id"])  # this process handed the prompt over (`send` does it): the dispatcher is about to write
    loop = asyncio.get_running_loop()
    looked_twice = asyncio.Event()
    reads: list[str] = []
    read = runner._read

    def counting(run_id: str):
        found = read(run_id)
        reads.append(found[0]["status"] if found else "gone")
        if len(reads) == 2:  # it looked, found the run still `dispatching`, waited, and looked again
            loop.call_soon_threadsafe(looked_twice.set)
        return found

    runner._read = counting  # type: ignore[method-assign]
    monkeypatch.setattr(bot_runs, "DISPATCHED_POLL_S", 0.001)
    delivering = asyncio.ensure_future(runner.deliver(run["id"], "success", "Pronto."))
    await asyncio.wait_for(looked_twice.wait(), 5)
    assert not delivering.done() and run_row(env, run["id"])["status"] == "dispatching"
    with closing(env.conn()) as conn, db.transaction(conn):
        store.update_run(conn, run["id"], {"status": "dispatched"}, now=T0 + 4_000)
    await asyncio.wait_for(delivering, 5)
    assert run_row(env, run["id"])["status"] == "completed"


async def test_a_turn_that_answered_a_run_the_last_process_left_starting_does_not_wait(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    _, run = dispatched_run(env, bot)
    with closing(env.conn()) as conn, db.transaction(conn):
        store.update_run(conn, run["id"], {"status": "dispatching"}, now=T0 + 3_000)
    # This process never handed the prompt over: the turn that answers it is the receipt, and the dispatcher that
    # would have written `dispatched` is gone. No waiting for the 30 s.
    monkeypatch.setattr(bot_runs, "DISPATCHED_WAIT_S", 30.0)
    async with asyncio.timeout(2):
        await BotRunner(env.service).deliver(run["id"], "success", "Pronto.")
    assert run_row(env, run["id"])["status"] == "completed"


async def test_a_run_whose_automation_is_gone_is_left_alone(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    automation, run = dispatched_run(env, bot)
    with closing(env.conn()) as conn, db.transaction(conn):
        store.delete_automation(conn, automation["id"])
    await BotRunner(env.service).deliver(run["id"], "success", "Pronto.")
    assert note_rows(env) == []


# --- A turn that stands at a question ---------------------------------------------------------------------


async def test_waits_past_question(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    _, run = dispatched_run(env, bot)
    runner = BotRunner(env.service)
    runner.on_run_turn_end(run["id"], "success", "Posso apagar a branch?", True)
    await env.service.settled()
    assert run_row(env, run["id"])["status"] == "dispatched" and note_rows(env) == []
    # The next end closes it, with what the turn said then.
    runner.on_run_turn_end(run["id"], "success", "Apaguei a branch.", False)
    await env.service.settled()
    final = run_row(env, run["id"])
    assert (final["status"], final["output_snapshot"]) == ("completed", "Apaguei a branch.")


async def test_the_service_tells_the_runner_when_the_turn_stood_at_a_question(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    _, run = dispatched_run(env, bot)
    seen: list[tuple] = []
    BotRunner(env.service)
    env.service.on_run_turn_end = lambda *args, **kwargs: seen.append((args, kwargs))
    real = env.sessions.final_words
    monkeypatch.setattr(env.sessions, "final_words", lambda session_id: {**real(session_id), "asked": True})
    await env.service.run_send(chat, "revise", run_id=run["id"])
    await wait_idle(env, chat)
    [(args, kwargs)] = seen
    assert args == (run["id"], "success", "ok", True)
    assert kwargs == {"message_ids": own_ids(run), "unavailable": None, "error": None}


# --- The service: the end of a real turn ------------------------------------------------------------------


async def end_of(env, bot, run: dict, script, *, state: str = "idle") -> None:
    set_script(env, script)
    await env.service.run_send(bot.chat_session_id, "revise", run_id=run["id"])
    if state == "idle":
        await wait_idle(env, bot.chat_session_id)
    else:
        async with asyncio.timeout(5):
            while env.sessions.get(bot.chat_session_id).state != state:
                await asyncio.sleep(0.02)
    await env.service.settled()


async def test_the_end_of_a_run_turn_delivers_the_note(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    BotRunner(env.service)
    _, run = dispatched_run(env, bot, name="Varredura diária")
    await end_of(env, bot, run, lambda content: text_turn("s", "Dois PRs parados."))
    final = run_row(env, run["id"])
    assert (final["status"], final["output_snapshot"], final["error"]) == ("completed", "Dois PRs parados.", None)
    [note] = home_notes(env, bot)
    assert note.automation_result["result"] == "Dois PRs parados."


async def test_the_end_of_a_quiet_run_turn_keeps_the_marker_in_the_snapshot(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    BotRunner(env.service)
    _, run = dispatched_run(env, bot)
    await end_of(env, bot, run, lambda content: text_turn("s", "Nada novo.\n\nNO_REPLY"))
    final = run_row(env, run["id"])
    assert (final["status"], final["output_snapshot"]) == ("completed", "Nada novo.\n\nNO_REPLY")
    assert note_rows(env) == []


async def test_the_end_of_a_run_turn_that_said_only_the_marker(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    BotRunner(env.service)
    _, run = dispatched_run(env, bot)
    await end_of(env, bot, run, lambda content: text_turn("s", "NO_REPLY"))
    final = run_row(env, run["id"])
    assert (final["status"], final["output_snapshot"]) == ("completed", "NO_REPLY")
    assert note_rows(env) == []


async def test_the_end_of_a_run_turn_that_died_fails_the_run(bot_env, notices):
    env = bot_env
    bot = await ready_bot(env)
    BotRunner(env.service, notices)
    automation, run = dispatched_run(env, bot)
    await end_of(env, bot, run, lambda content: [FailStep("o processo caiu")], state="error")
    final = run_row(env, run["id"])
    assert final["status"] == "dispatch_failed"
    # What the chat says broke the turn is the error of the run (reference L 5.2: `ended.error` first).
    assert final["error"] == "o processo caiu"
    assert [call[:2] for call in notices.calls] == [(bot.id, automation["id"])]


async def test_a_turn_that_is_not_a_runs_closes_no_run(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    BotRunner(env.service)
    _, run = dispatched_run(env, bot)
    await env.sessions.send(bot.chat_session_id, "oi")
    await wait_idle(env, bot.chat_session_id)
    await env.service.settled()
    assert run_row(env, run["id"])["status"] == "dispatched"


async def test_a_prompt_given_up_by_the_queue_is_reported_removed(bot_env, monkeypatch):
    from bots.test_pending_sends import hold_a_turn

    from claudio_maestro.bots import service as service_module
    from claudio_maestro.sessions import ContinuedElsewhereError

    monkeypatch.setattr(service_module, "POLL_SECONDS", 0.01)
    monkeypatch.setattr(service_module, "POLL_CEILING_SECONDS", 0.02)
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    BotRunner(env.service)
    _, run = dispatched_run(env, bot)
    gate = await hold_a_turn(env, bot)
    await env.service.run_send(chat, "revise", run_id=run["id"])
    real = env.sessions.send

    async def flaky(session_id, text, *args, **kwargs):
        if text == "revise":
            raise ContinuedElsewhereError("outro processo")
        return await real(session_id, text, *args, **kwargs)

    monkeypatch.setattr(env.sessions, "send", flaky)
    gate.steps[0].release.set()
    async with asyncio.timeout(5):
        while run_row(env, run["id"])["status"] == "dispatched":
            await asyncio.sleep(0.02)
        await env.service.settled()
    final = run_row(env, run["id"])
    assert (final["status"], final["error"]) == ("dispatch_failed", texts.UNAVAILABLE_REMOVED)
    assert bot_store.get_bot  # (the bot is still there)


# --- What a round says later (a helper it started finished) ----------------------------------------------

WOKE = "O ajudante terminou."
PR_READY = "O PR está pronto"
NOTE_ONLY = {"runsIn": "new", "resultsTo": "chat", "letBotReact": False}


def answers(env, reply: str = PR_READY, *, is_error: bool = False) -> None:
    """The round answers `reply` when its helper wakes it; any other turn says it understood."""

    def script(content):
        if WOKE not in content:
            return text_turn("s", "Entendi.")
        steps = text_turn("s", reply)
        return [*steps[:-1], result_message("s", is_error=True, subtype="error_during_execution")] if is_error else steps

    set_script(env, script)


async def round_of(
    env, bot, *, target: dict | None = REACT, name: str = "Varredura diária", status: str = "completed",
) -> tuple[dict, dict, str]:
    """An automation, a run of it whose first turn is over, and the round (the conversation the run opened)."""
    automation, run = dispatched_run(env, bot, target=target, name=name, session_id=None)
    chat = await chats.start_side_chat(
        env.service, bot, title="Ronda", first_message=None, automation_run_id=run["id"]
    )
    with closing(env.conn()) as conn, db.transaction(conn):
        run = store.update_run(conn, run["id"], {"status": status, "session_id": chat}, now=T0 + 3_000)
    return automation, run, chat


async def wake(env, chat: str, operation_id: str = "helper-1") -> None:
    """The mail of a helper wakes the round, and everything that follows its turn happens."""
    assert await env.sessions.send_mail(chat, WOKE, operation_id=operation_id) == "started"
    await wait_idle(env, chat)


async def home_messages(env, bot) -> list[str]:
    """What the Home Chat was sent after the kickoff, once nothing is on its way."""
    home = fresh_bot(env, bot).chat_session_id
    await wait_idle(env, home)
    return [m for c in env.clients(home) for m in c.sent][1:]


def fresh_bot(env, bot):
    with closing(env.conn()) as conn:
        return bot_store.get_bot(conn, bot.id)


def result_of(text: str, name: str = "Varredura diária") -> str:
    return texts.RESULT_MESSAGE.format(automation=name, message=text)


def watch_runs(env, runner: BotRunner) -> list[tuple]:
    ended: list[tuple] = []
    real = runner.on_run_turn_end
    env.service.on_run_turn_end = lambda *args, **kwargs: (ended.append(args), real(*args, **kwargs))[1]
    return ended


def note_of(env, run: dict) -> dict | None:
    with closing(env.conn()) as conn:
        return automation_notes.get(conn, run["id"])


async def restart(env) -> BotRunner:
    """The backend comes back: a new service and runner over the same database and conversations."""
    await env.service.aclose()
    env.service = BotService(
        env.db_path, env.data_dir, env.sessions, env.orchestration, on_changed=env._changed
    )
    runner = BotRunner(env.service)
    await env.service.start()
    await env.service.settled()
    return runner


def stop_in_delivery(runner: BotRunner, *, after: bool) -> asyncio.Event:
    """The backend stops with the delivery of a later turn under way: before it recorded anything, or right
    after (`after`), in both cases with the row of the turn still there."""
    real = runner.deliver_round
    reached = asyncio.Event()

    async def hang(*args):
        if after:
            await real(*args)
        reached.set()
        await asyncio.Event().wait()

    runner.deliver_round = hang  # type: ignore[method-assign]
    return reached


def ended_turns(env, chat: str) -> list[dict]:
    return env.rows("SELECT * FROM bot_turns WHERE session_id = ? AND state = 'ended'", chat)


async def test_a_later_turn_of_a_round_reaches_the_home_chat(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    runner = BotRunner(env.service)
    ended = watch_runs(env, runner)
    _, run, chat = await round_of(env, bot, status="dispatched")
    before = run_row(env, run["id"])
    answers(env)

    await wake(env, chat)

    assert [m.endswith(result_of(PR_READY)) for m in await home_messages(env, bot)] == [True]
    assert note_rows(env) == [] and pending_rows(env, bot.chat_session_id) == []
    # The turn it opens in the Home Chat is the bot's reaction: the run does not move.
    result = [e["data"] for e in env.events if e["type"] == "turn.result" and e["session_id"] == bot.chat_session_id][-1]
    assert len(result["message_ids"]) == 1 and result["message_ids"][0] not in (
        turns.run_message_id(run["id"]), turns.result_message_id(run["id"]),
    )
    assert ended == [] and run_row(env, run["id"]) == before


async def test_each_later_turn_is_told_once_even_with_the_same_words(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    BotRunner(env.service)
    _, _, chat = await round_of(env, bot)
    answers(env)
    await wake(env, chat, "helper-1")
    await home_messages(env, bot)
    await wake(env, chat, "helper-2")
    assert len(await home_messages(env, bot)) == 2


@pytest.mark.parametrize("reply", ["NO_REPLY", "Nada novo.\n\nNO_REPLY"])
@pytest.mark.parametrize("target", [REACT, NOTE_ONLY])
async def test_a_quiet_later_turn_tells_nothing(bot_env, reply, target):
    env = bot_env
    bot = await ready_bot(env)
    BotRunner(env.service)
    _, _, chat = await round_of(env, bot, target=target)
    answers(env, reply)
    await wake(env, chat)
    assert await home_messages(env, bot) == [] and note_rows(env) == []


async def test_a_later_turn_with_no_words_tells_nothing(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    BotRunner(env.service)
    _, _, chat = await round_of(env, bot)
    set_script(env, lambda content: [init_message("s"), result_message("s")])
    await wake(env, chat)
    assert await home_messages(env, bot) == [] and note_rows(env) == []


async def test_a_turn_with_no_words_does_not_repeat_what_the_turn_before_said(bot_env):
    """A turn the CLI opens by itself has no message ahead of it: the words of the turn before are not its own."""
    env = bot_env
    bot = await ready_bot(env)
    BotRunner(env.service)
    _, _, chat = await round_of(env, bot)
    answers(env)
    await wake(env, chat)
    assert len(await home_messages(env, bot)) == 1
    ran = len([e for e in env.events if e["type"] == "turn.result" and e["session_id"] == chat])
    env.clients(chat)[-1].push([
        *response_messages("s", [ThinkingBlock(thinking="nada a dizer", signature="sig")]), result_message("s"),
    ])
    async with asyncio.timeout(5):
        while len([e for e in env.events if e["type"] == "turn.result" and e["session_id"] == chat]) == ran:
            await asyncio.sleep(0.02)
    await wait_idle(env, chat)
    assert len(await home_messages(env, bot)) == 1


@pytest.mark.parametrize("target", [
    {"runsIn": "new", "resultsTo": "none"}, {"runsIn": "chat", "resultsTo": "chat", "letBotReact": True},
])
async def test_an_automation_that_tells_the_home_chat_nothing_keeps_the_words_in_the_round(bot_env, target):
    """The target at the moment of the delivery counts (the automation may have been edited after the run)."""
    env = bot_env
    bot = await ready_bot(env)
    BotRunner(env.service)
    _, _, chat = await round_of(env, bot, target=target)
    answers(env)
    await wake(env, chat)
    assert await home_messages(env, bot) == [] and note_rows(env) == []


async def test_a_turn_the_owner_opened_in_a_round_stays_there(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    BotRunner(env.service)
    _, _, chat = await round_of(env, bot)
    set_script(env, lambda content: text_turn("s", PR_READY))
    await env.sessions.send(chat, "e o PR?")
    await wait_idle(env, chat)
    assert await home_messages(env, bot) == [] and note_rows(env) == []


async def test_a_side_chat_is_no_round(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    BotRunner(env.service)
    chat = side_chat(env, bot)
    answers(env)
    await wake(env, chat)
    assert await home_messages(env, bot) == [] and note_rows(env) == []


async def test_a_round_whose_run_left_the_history_is_still_told(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    BotRunner(env.service)
    automation, run, chat = await round_of(env, bot)
    with closing(env.conn()) as conn, db.transaction(conn):
        chat_rows.note_run_message(
            conn, chat, run["id"], turns.run_message_id(run["id"]), "revise", 1, chat_rows.run_facts(conn, run["id"])
        )
        conn.execute("DELETE FROM automation_runs WHERE id = ?", (run["id"],))
    answers(env)
    await wake(env, chat)
    assert [m.endswith(result_of(PR_READY)) for m in await home_messages(env, bot)] == [True]


async def test_an_automation_deleted_before_the_delivery_sends_nothing(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    runner = BotRunner(env.service)
    automation, _, chat = await round_of(env, bot)
    real = runner.deliver_round

    async def delete_first(*args):
        with closing(env.conn()) as conn, db.transaction(conn):
            store.delete_automation(conn, automation["id"])
        await real(*args)

    runner.deliver_round = delete_first
    answers(env)
    await wake(env, chat)
    assert await home_messages(env, bot) == [] and note_rows(env) == []
    assert env.rows("SELECT * FROM bot_turns") == []


async def test_a_paused_bot_keeps_the_later_turn_in_the_note_once(bot_env):
    """The message is refused while the bot is paused: the note of the run keeps the words."""
    env = bot_env
    bot = await ready_bot(env)
    runner = BotRunner(env.service)
    _, run, chat = await round_of(env, bot)
    real = runner.deliver_round

    async def pause_first(*args):
        await env.service.set_paused(bot.id, True)  # paused after the round was woken: its mail is held otherwise
        await real(*args)

    runner.deliver_round = pause_first
    answers(env)
    await wake(env, chat)

    saved = note_of(env, run)
    assert (saved["result"], saved["outcome"]) == (PR_READY, "finished")
    assert await home_messages(env, bot) == [] and pending_rows(env, bot.chat_session_id) == []
    assert env.rows("SELECT * FROM bot_turns") == []
    await restart(env)
    assert note_of(env, run)["result"] == PR_READY


async def test_a_send_that_is_refused_keeps_the_words_in_the_note(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    BotRunner(env.service)
    _, run, chat = await round_of(env, bot)

    async def refuse(*args, **kwargs):
        raise BotError("bots_disabled", "Os bots estão desligados.")

    monkeypatch.setattr(env.service, "run_send", refuse)
    answers(env)
    await wake(env, chat)

    assert note_of(env, run)["result"] == PR_READY
    assert await home_messages(env, bot) == [] and env.rows("SELECT * FROM bot_turns") == []


async def test_a_send_that_fails_after_the_queue_took_it_leaves_no_note(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    BotRunner(env.service)
    _, _, chat = await round_of(env, bot)
    real = env.service.run_send

    async def fail_after(*args, **kwargs):
        await real(*args, **kwargs)
        raise RuntimeError("falha depois de enfileirar")

    monkeypatch.setattr(env.service, "run_send", fail_after)
    answers(env)
    await wake(env, chat)

    assert [m.endswith(result_of(PR_READY)) for m in await home_messages(env, bot)] == [True]
    assert note_rows(env) == []


async def test_a_busy_home_chat_takes_the_later_turn_in_a_turn_of_its_own(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    BotRunner(env.service)
    _, run, chat = await round_of(env, bot)
    gate = Gate(env)

    def script(content):
        return text_turn("s", PR_READY) if WOKE in content else gate(content)

    set_script(env, script)
    await env.sessions.send(home, "primeira")
    await gate.reached(1)
    await wake(env, chat)
    [row] = pending_rows(env, home)
    kind, message_id, run_id = row["automation_run_id"].split(":")
    assert (kind, run_id) == ("followup", run["id"]) and row["text"] == result_of(PR_READY)

    gate.steps[0].release.set()
    await gate.reached(2)
    assert (await env.sent(home, 3))[-1].endswith(result_of(PR_READY))
    gate.steps[1].release.set()
    await wait_idle(env, home)
    result = [e["data"] for e in env.events if e["type"] == "turn.result" and e["session_id"] == home][-1]
    assert result["message_ids"] == [message_id]
    assert pending_rows(env, home) == []


async def test_a_bot_with_no_home_chat_gets_one(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    BotRunner(env.service)
    _, _, chat = await round_of(env, bot)
    with closing(env.conn()) as conn, db.transaction(conn):
        bot_store.update_bot(conn, bot.id, chat_session_id=None)
    answers(env)
    await wake(env, chat)
    home = fresh_bot(env, bot).chat_session_id
    assert home not in (None, bot.chat_session_id, chat)
    assert (await env.sent(home))[0].endswith(result_of(PR_READY))


# --- A later turn that is a note -------------------------------------------------------------------------


async def test_without_the_bot_reacting_the_note_of_the_run_gets_the_new_words(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    runner = BotRunner(env.service, clock=lambda: T0 + 5_000)
    automation, run, chat = await round_of(env, bot, target=NOTE_ONLY)
    await runner._add_note(bot, automation, run, "finished", "Abri o PR.")
    with closing(env.conn()) as conn, db.transaction(conn):
        automation_notes.mark_read(conn, bot.chat_session_id, [run["id"]], "m-read")
    runner._clock = lambda: T0 + 9_000
    answers(env)

    await wake(env, chat)

    saved = note_of(env, run)
    assert (saved["result"], saved["outcome"], saved["at"]) == (f"Abri o PR.\n\n{PR_READY}", "finished", T0 + 9_000)
    # It is news again: the agent is told with the next message of the person.
    assert "readWith" not in saved
    assert len(note_rows(env)) == 1
    [item] = home_notes(env, bot)
    assert item.automation_result == saved
    assert await home_messages(env, bot) == []


async def test_a_later_turn_of_a_run_with_no_note_makes_one(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    BotRunner(env.service, clock=lambda: T0 + 9_000)
    _, run, chat = await round_of(env, bot, target=NOTE_ONLY)
    answers(env)
    await wake(env, chat)
    saved = note_of(env, run)
    assert (saved["result"], saved["outcome"], saved["runId"], saved["sessionId"]) == (
        PR_READY, "finished", run["id"], chat,
    )
    [item] = home_notes(env, bot)
    assert item.automation_result == saved


@pytest.mark.parametrize("target", [REACT, NOTE_ONLY])
async def test_a_later_turn_that_failed_is_a_note_that_says_so(bot_env, target):
    env = bot_env
    bot = await ready_bot(env)
    runner = BotRunner(env.service)
    ended = watch_runs(env, runner)
    automation, run, chat = await round_of(env, bot, target=target)
    await runner._add_note(bot, automation, run, "finished", "Abri o PR.")
    answers(env, "O deploy quebrou.", is_error=True)

    await wake(env, chat)

    saved = note_of(env, run)
    assert (saved["result"], saved["outcome"]) == ("Abri o PR.\n\nO deploy quebrou.", "couldNotFinish")
    assert await home_messages(env, bot) == [] and ended == []


async def test_a_long_note_keeps_the_new_words(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    runner = BotRunner(env.service)
    automation, run, chat = await round_of(env, bot, target=NOTE_ONLY)
    await runner._add_note(bot, automation, run, "finished", "x" * 9_000)
    answers(env)
    await wake(env, chat)
    result = note_of(env, run)["result"]
    assert len(result) <= automation_notes.MAX_RESULT_CHARS and result.endswith(f"…\n\n{PR_READY}")


# --- A restart between the end of a later turn and its delivery ------------------------------------------


async def test_a_restart_before_the_delivery_delivers_once(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    reached = stop_in_delivery(BotRunner(env.service), after=False)
    _, _, chat = await round_of(env, bot)
    answers(env)
    await env.sessions.send_mail(chat, WOKE, operation_id="helper-1")
    async with asyncio.timeout(5):
        await reached.wait()
    # The row of the turn stays while the delivery is under way, however long it takes.
    await asyncio.sleep(0.3)
    assert len(ended_turns(env, chat)) == 1

    await restart(env)

    assert [m.endswith(result_of(PR_READY)) for m in await home_messages(env, bot)] == [True]
    assert env.rows("SELECT * FROM bot_turns") == []
    await restart(env)
    assert len(await home_messages(env, bot)) == 1


async def test_a_restart_with_the_message_in_the_queue_does_not_queue_it_again(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    reached = stop_in_delivery(BotRunner(env.service), after=True)
    _, _, chat = await round_of(env, bot)
    gate = Gate(env)
    set_script(env, lambda content: text_turn("s", PR_READY) if WOKE in content else gate(content))
    await env.sessions.send(home, "primeira")
    await gate.reached(1)
    await env.sessions.send_mail(chat, WOKE, operation_id="helper-1")
    async with asyncio.timeout(5):
        await reached.wait()
    assert len(pending_rows(env, home)) == 1 and len(ended_turns(env, chat)) == 1
    await env.service.aclose()
    env.service = BotService(env.db_path, env.data_dir, env.sessions, env.orchestration, on_changed=env._changed)
    BotRunner(env.service)
    await env.service.start()
    async with asyncio.timeout(5):
        while ended_turns(env, chat):
            await asyncio.sleep(0.02)
    assert len(pending_rows(env, home)) == 1
    gate.steps[0].release.set()
    await gate.reached(2)
    gate.steps[1].release.set()
    assert len(await home_messages(env, bot)) == 2  # "primeira" and the later turn, once


async def test_a_restart_with_the_message_already_sent_does_not_send_it_again(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    reached = stop_in_delivery(BotRunner(env.service), after=True)
    _, _, chat = await round_of(env, bot)
    answers(env)
    await env.sessions.send_mail(chat, WOKE, operation_id="helper-1")
    async with asyncio.timeout(5):
        await reached.wait()
    await env.sent(home, 2)
    async with asyncio.timeout(5):
        while pending_rows(env, home) or env.sessions.get(home).state != "idle":
            await asyncio.sleep(0.02)
    assert len(ended_turns(env, chat)) == 1

    await restart(env)

    assert len(await home_messages(env, bot)) == 1
    assert env.rows("SELECT * FROM bot_turns") == []


async def test_a_restart_does_not_add_the_words_to_the_note_twice(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    reached = stop_in_delivery(BotRunner(env.service), after=True)
    _, run, chat = await round_of(env, bot, target=NOTE_ONLY)
    answers(env)
    await env.sessions.send_mail(chat, WOKE, operation_id="helper-1")
    async with asyncio.timeout(5):
        await reached.wait()
    assert note_of(env, run)["result"] == PR_READY

    await restart(env)

    assert note_of(env, run)["result"] == PR_READY
    assert env.rows("SELECT * FROM bot_turns") == []


async def test_words_put_in_a_note_are_not_sent_as_a_message_by_the_restart(bot_env):
    """The automation is edited (the bot reacts now) between the note and the restart."""
    env = bot_env
    bot = await ready_bot(env)
    reached = stop_in_delivery(BotRunner(env.service), after=True)
    automation, run, chat = await round_of(env, bot, target=NOTE_ONLY)
    answers(env)
    await env.sessions.send_mail(chat, WOKE, operation_id="helper-1")
    async with asyncio.timeout(5):
        await reached.wait()
    with closing(env.conn()) as conn, db.transaction(conn):
        store.update_automation(conn, automation["id"], {"bot_target": REACT}, now=T0 + 8_000)

    await restart(env)

    assert await home_messages(env, bot) == []


async def test_a_later_turn_that_ends_after_the_backend_came_back_is_delivered(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    BotRunner(env.service)
    _, _, chat = await round_of(env, bot)
    pause = PauseStep()

    def script(content):
        if WOKE not in content:
            return text_turn("s", "Entendi.")
        steps = text_turn("s", PR_READY)
        return [*steps[:-1], pause, steps[-1]]

    set_script(env, script)
    await env.sessions.send_mail(chat, WOKE, operation_id="helper-1")
    async with asyncio.timeout(5):
        await pause.reached.wait()
    await restart(env)
    pause.release.set()
    await wait_idle(env, chat)
    assert [m.endswith(result_of(PR_READY)) for m in await home_messages(env, bot)] == [True]


async def test_a_turn_of_a_reaction_never_closes_a_run_after_a_restart(bot_env):
    """After a restart the end names no message: the Home Chat only got the reaction, never the prompt."""
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    BotRunner(env.service)
    _, run, chat = await round_of(env, bot, status="dispatched")
    pause = PauseStep()

    def script(content):
        if WOKE in content:
            return text_turn("s", PR_READY)
        steps = text_turn("s", "Entendi.")
        return [*steps[:-1], pause, steps[-1]]

    set_script(env, script)
    await env.sessions.send_mail(chat, WOKE, operation_id="helper-1")
    async with asyncio.timeout(5):
        await pause.reached.wait()
    seen: list[tuple] = []
    await env.service.aclose()
    env.service = BotService(env.db_path, env.data_dir, env.sessions, env.orchestration, on_changed=env._changed)
    BotRunner(env.service)
    env.service.on_run_turn_end = lambda *args, **kwargs: seen.append(args)
    with closing(env.conn()) as conn:
        assert [t.automation_run_id for t in turns.every(conn, turns.OPEN)] == [run["id"]]
    await env.service.start()
    pause.release.set()
    await wait_idle(env, home)
    assert seen == [] and run_row(env, run["id"])["status"] == "dispatched"


# --- A later turn that did not finish: the owner is told, words or none ----------------------------------

UNFINISHED = texts.TURN_ENDED_UNFINISHED.format(outcome="failure")
DIED = "O processo do agente caiu."


def rate_limit() -> RateLimitEvent:
    return RateLimitEvent(
        rate_limit_info=RateLimitInfo(status="rejected", resets_at=1790000000, rate_limit_type="five_hour"),
        uuid="limit-1", session_id="s",
    )


def on_wake(env, *steps) -> None:
    """What the round does when its helper wakes it; any other turn says it understood."""
    set_script(env, lambda content: list(steps) if WOKE in content else text_turn("s", "Entendi."))


def failure_note(env, run: dict) -> tuple[str, str] | None:
    saved = note_of(env, run)
    return None if saved is None else (saved["outcome"], saved["result"])


async def wait_broken(env, chat: str) -> None:
    async with asyncio.timeout(5):
        while env.sessions.get(chat).state not in ("error", "closed") or env.rows("SELECT * FROM bot_turns"):
            await asyncio.sleep(0.02)
    await env.service.settled()


async def quiet_wake(env, chat: str) -> None:
    """The round gets a process: its helper wakes it once, with nothing to tell."""
    on_wake(env, *text_turn("s", "NO_REPLY"))
    await wake(env, chat, "helper-0")


async def assert_nothing_told(env, bot) -> None:
    await env.service.settled()
    assert note_rows(env) == [] and await home_messages(env, bot) == []


@pytest.mark.parametrize(("subtype", "said"), [
    ("error_max_turns", "O limite de turnos foi atingido."), ("error_unknown", UNFINISHED),
])
async def test_a_later_turn_that_failed_with_no_words_is_noted(bot_env, subtype, said):
    env = bot_env
    bot = await ready_bot(env)
    runner = BotRunner(env.service)
    ended = watch_runs(env, runner)
    _, run, chat = await round_of(env, bot)
    on_wake(env, init_message("s"), result_message("s", is_error=True, subtype=subtype))

    await wake(env, chat)

    assert failure_note(env, run) == ("couldNotFinish", said)
    assert await home_messages(env, bot) == [] and ended == []


async def test_a_failure_whose_words_are_no_reply_is_noted_without_them(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    BotRunner(env.service)
    _, run, chat = await round_of(env, bot)
    on_wake(
        env, *text_turn("s", "Nada novo.\n\nNO_REPLY")[:-1],
        result_message("s", is_error=True, subtype="error_max_turns"),
    )

    await wake(env, chat)

    assert failure_note(env, run) == ("couldNotFinish", "O limite de turnos foi atingido.")


async def test_a_process_that_dies_in_a_later_turn_is_noted_once(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    BotRunner(env.service)
    _, run, chat = await round_of(env, bot)
    on_wake(env, init_message("s"), FailStep(DIED))

    await env.sessions.send_mail(chat, WOKE, operation_id="helper-1")
    await wait_broken(env, chat)

    outcome, said = failure_note(env, run)
    assert outcome == "couldNotFinish" and DIED in said and "Entendi." not in said
    assert await home_messages(env, bot) == []
    await restart(env)
    assert failure_note(env, run) == (outcome, said)


async def test_a_process_that_dies_in_a_turn_it_opened_by_itself_is_noted(bot_env):
    """A helper in the background wakes the round: no message of ours, so no row until the turn ends."""
    env = bot_env
    bot = await ready_bot(env)
    BotRunner(env.service)
    _, run, chat = await round_of(env, bot)
    await quiet_wake(env, chat)
    # The CLI opens the turn by itself: it starts with the first message of an answer.
    env.clients(chat)[-1].push([*response_messages("s", [TextBlock(text="vendo o PR")]), FailStep(DIED)])

    await wait_broken(env, chat)

    outcome, said = failure_note(env, run)
    assert outcome == "couldNotFinish" and DIED in said


async def test_a_later_turn_the_usage_limit_stopped_is_noted(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    BotRunner(env.service)
    _, run, chat = await round_of(env, bot)
    on_wake(env, init_message("s"), rate_limit())

    await env.sessions.send_mail(chat, WOKE, operation_id="helper-1")
    await wait_broken(env, chat)

    outcome, said = failure_note(env, run)
    assert outcome == "couldNotFinish" and "Limite da assinatura" in said


async def test_a_process_that_dies_while_idle_is_no_failed_turn(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    BotRunner(env.service)
    _, _, chat = await round_of(env, bot)
    await quiet_wake(env, chat)
    env.clients(chat)[-1].die()
    await wait_state(env, chat, "error")
    await assert_nothing_told(env, bot)
    assert env.rows("SELECT * FROM bot_turns") == []


@pytest.mark.parametrize("stop", ["button", "chat closed"])
async def test_a_later_turn_stopped_on_purpose_tells_nothing(bot_env, stop):
    env = bot_env
    bot = await ready_bot(env)
    BotRunner(env.service)
    _, _, chat = await round_of(env, bot)
    pause = PauseStep()
    on_wake(env, *text_turn("s", "trabalhando")[:-1], pause, result_message("s"))
    await env.sessions.send_mail(chat, WOKE, operation_id="helper-1")
    async with asyncio.timeout(5):
        await pause.reached.wait()

    if stop == "button":
        assert await env.sessions.interrupt_turn(chat)
        await wait_idle(env, chat)
    else:
        await env.sessions.close_silently(chat)
    await env.service.settled()

    await assert_nothing_told(env, bot)
    assert env.rows("SELECT * FROM bot_turns") == []


async def test_a_turn_of_the_owner_that_dies_in_a_round_tells_nothing(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    BotRunner(env.service)
    _, _, chat = await round_of(env, bot)
    set_script(env, lambda content: [init_message("s"), FailStep(DIED)])
    await env.sessions.send(chat, "e o PR?")
    await wait_broken(env, chat)
    await assert_nothing_told(env, bot)


async def test_a_failed_later_turn_of_an_automation_with_no_results_tells_nothing(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    BotRunner(env.service)
    _, _, chat = await round_of(env, bot, target={"runsIn": "new", "resultsTo": "none"})
    on_wake(env, init_message("s"), FailStep(DIED))
    await env.sessions.send_mail(chat, WOKE, operation_id="helper-1")
    await wait_broken(env, chat)
    await assert_nothing_told(env, bot)


# --- A restart that finds a later turn over ---------------------------------------------------------------


async def held_later_turn(env, *, last=None) -> tuple:
    """A round woken by its helper, its turn held before the end (`last`)."""
    bot = await ready_bot(env)
    BotRunner(env.service)
    _, run, chat = await round_of(env, bot)
    pause = PauseStep()
    on_wake(env, *text_turn("s", "trabalhando")[:-1], pause, last or result_message("s"))
    await env.sessions.send_mail(chat, WOKE, operation_id="helper-1")
    async with asyncio.timeout(5):
        await pause.reached.wait()
    return bot, run, chat, pause


async def test_a_restart_that_finds_the_turn_dead_notes_it_once(bot_env):
    env = bot_env
    bot, run, chat, _ = await held_later_turn(env)
    await env.service.aclose()
    await env.sessions.get(chat).close()

    await restart(env)

    assert failure_note(env, run) == ("couldNotFinish", UNFINISHED)
    assert env.rows("SELECT * FROM bot_turns") == []
    await restart(env)
    assert failure_note(env, run) == ("couldNotFinish", UNFINISHED)


async def test_a_restart_leaves_a_turn_in_doubt_alone(bot_env):
    env = bot_env
    bot, run, chat, _ = await held_later_turn(env)
    await env.service.aclose()
    await env.sessions.get(chat).close()
    env.service = BotService(env.db_path, env.data_dir, env.sessions, env.orchestration, on_changed=env._changed)
    BotRunner(env.service)
    await env.service.start(agentd_held={chat})
    await env.service.settled()

    assert failure_note(env, run) is None
    assert len(env.rows("SELECT * FROM bot_turns WHERE state = 'open'")) == 1


async def test_a_turn_that_failed_while_the_backend_was_away_is_noted(bot_env):
    env = bot_env
    bot, run, chat, pause = await held_later_turn(
        env, last=result_message("s", is_error=True, subtype="error_max_turns")
    )
    await env.service.aclose()
    pause.release.set()
    await wait_idle(env, chat)

    await restart(env)

    outcome, said = failure_note(env, run)
    assert outcome == "couldNotFinish" and said
    assert await home_messages(env, bot) == []


async def test_a_turn_stopped_while_the_backend_was_away_tells_nothing(bot_env):
    env = bot_env
    bot, _, chat, _ = await held_later_turn(env)
    await env.service.aclose()
    assert await env.sessions.interrupt_turn(chat)
    await wait_idle(env, chat)

    await restart(env)

    await assert_nothing_told(env, bot)


async def test_a_failure_already_noted_is_not_noted_again_by_the_restart(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    reached = stop_in_delivery(BotRunner(env.service), after=True)
    _, run, chat = await round_of(env, bot)
    on_wake(env, init_message("s"), FailStep(DIED))
    await env.sessions.send_mail(chat, WOKE, operation_id="helper-1")
    async with asyncio.timeout(5):
        await reached.wait()
    before = failure_note(env, run)
    assert before is not None

    await restart(env)

    assert failure_note(env, run) == before
    assert env.rows("SELECT * FROM bot_turns") == []


# --- A prompt the agent did not take, and a turn nobody was running ---------------------------------------


def refuse_sends(monkeypatch) -> None:
    async def refuse(self, *args, **kwargs):
        raise AgentError("caiu no envio")

    monkeypatch.setattr(FakeAgentClient, "send", refuse)


async def test_a_run_prompt_the_agent_did_not_take_is_no_later_turn(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    BotRunner(env.service)
    _, run, chat = await round_of(env, bot, status="dispatched")
    refuse_sends(monkeypatch)

    await env.service.run_send(chat, "revise", run_id=run["id"])
    await env.service.settled()

    assert note_of(env, run) is None and env.rows("SELECT * FROM bot_turns") == []


async def test_a_usage_limit_that_arrives_with_the_round_idle_is_no_failed_turn(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    BotRunner(env.service)
    _, _, chat = await round_of(env, bot)
    await quiet_wake(env, chat)
    env.clients(chat)[-1].push([rate_limit()])
    await wait_state(env, chat, "error")
    await assert_nothing_told(env, bot)
    assert env.rows("SELECT * FROM bot_turns") == []


# --- A delivery that fails keeps what the turn said ------------------------------------------------------


@pytest.fixture
def quick_retries(monkeypatch) -> None:
    monkeypatch.setattr(service_module, "ROUND_RETRY_SECONDS", (0.01, 0.01), raising=False)


def failing_reads(runner: BotRunner, times: int = 10_000, error: Exception | None = None) -> list[int]:
    """The delivery cannot read the database `times` times; what it was asked is counted."""
    real = runner._read_round
    calls: list[int] = []

    def read(*args):
        calls.append(1)
        if len(calls) <= times:
            raise error or sqlite3.OperationalError("database is locked")
        return real(*args)

    runner._read_round = read  # type: ignore[method-assign]
    return calls


async def test_a_delivery_that_fails_once_is_tried_again(bot_env, quick_retries):
    env = bot_env
    bot = await ready_bot(env)
    runner = BotRunner(env.service)
    _, _, chat = await round_of(env, bot)
    failing_reads(runner, times=1)
    answers(env)

    await wake(env, chat)

    assert [m.endswith(result_of(PR_READY)) for m in await home_messages(env, bot)] == [True]
    assert env.rows("SELECT * FROM bot_turns") == []


async def test_a_delivery_that_keeps_failing_waits_for_the_next_start(bot_env, quick_retries):
    env = bot_env
    bot = await ready_bot(env)
    runner = BotRunner(env.service)
    _, _, chat = await round_of(env, bot)
    calls = failing_reads(runner)
    answers(env)

    await wake(env, chat)

    assert len(calls) == 3 and await home_messages(env, bot) == []
    [kept] = env.rows("SELECT * FROM bot_turns")
    # A column of its own says the row is parked: who opened the turn and the files of its beginning are not its.
    assert json.loads(kept["parked"]) == {"words": PR_READY, "starts": 0}
    assert (kept["source"], kept["topics_start"], kept["memory_start"]) == ("agent", None, None)
    # It is nobody's turn now: the facts of the bot are not taken for another agent's because of it.
    with closing(env.conn()) as conn:
        assert turns.outside_beside(conn, bot.id, None) is False and turns.memory_floor(conn, bot.id) is None
    # The round goes on: its next turn is told, and the one that waits stays.
    set_script(env, lambda content: text_turn("s", "Publicado."))
    runner._read_round = BotRunner._read_round.__get__(runner)  # type: ignore[method-assign]
    await wake(env, chat, "helper-2")
    assert [m.endswith(result_of("Publicado.")) for m in await home_messages(env, bot)] == [True]
    assert [row["id"] for row in env.rows("SELECT * FROM bot_turns")] == [kept["id"]]

    await restart(env)

    told = await home_messages(env, bot)
    assert len(told) == 2 and told[-1].endswith(result_of(PR_READY))
    assert env.rows("SELECT * FROM bot_turns") == []
    await restart(env)
    assert len(await home_messages(env, bot)) == 2


async def test_a_delivery_that_can_never_work_is_dropped_after_a_few_starts(bot_env, quick_retries, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    failing_reads(BotRunner(env.service), error=ValueError("linha inválida"))
    _, _, chat = await round_of(env, bot)
    answers(env)
    await wake(env, chat)
    tried: list[int] = []

    async def fail(self, *args):
        tried.append(1)
        raise ValueError("linha inválida")

    monkeypatch.setattr(BotRunner, "deliver_round", fail)
    for _ in range(5):
        await restart(env)

    assert env.rows("SELECT * FROM bot_turns") == [] and len(tried) == 9  # three starts, three tries each


# --- Turns nobody saw end ---------------------------------------------------------------------------------


def insert_turn(env, bot, chat: str, turn_id: str, *, state: str = "ended", failed: bool = False, at: int = 1) -> None:
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute(
            "INSERT INTO bot_turns (id, session_id, bot_id, source, state, failed, reason, requests, ended_at,"
            " created_at) VALUES (?, ?, ?, 'agent', ?, ?, ?, '[]', ?, ?)",
            (turn_id, chat, bot.id, state, int(failed), "caiu" if failed else None, at, at),
        )


async def test_an_older_turn_that_failed_is_told_at_the_start(bot_env):
    """Its words are those of the newer turn by now, but that it failed is in its row."""
    env = bot_env
    bot = await ready_bot(env)
    BotRunner(env.service)
    _, run, chat = await round_of(env, bot)
    await quiet_wake(env, chat)
    await env.service.aclose()
    insert_turn(env, bot, chat, "turn_1", failed=True, at=1)
    insert_turn(env, bot, chat, "turn_2", at=2)

    await restart(env)

    assert failure_note(env, run) == ("couldNotFinish", "caiu")
    assert await home_messages(env, bot) == [] and env.rows("SELECT * FROM bot_turns") == []


async def test_a_turn_left_open_and_closed_by_the_next_message_is_told(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    BotRunner(env.service)
    _, run, chat = await round_of(env, bot)
    await quiet_wake(env, chat)
    insert_turn(env, bot, chat, "turn_stale", state="open")

    await wake(env, chat, "helper-1")

    assert failure_note(env, run) == ("couldNotFinish", UNFINISHED)


# --- The note of a run and what its round said before it was written --------------------------------------


async def test_the_note_of_the_run_keeps_what_a_later_turn_said_before_it(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    runner = BotRunner(env.service)
    automation, run, _ = await round_of(env, bot, target=NOTE_ONLY)
    later = turns.followup_message_id("turn_later")
    await runner._add_note(bot, automation, run, "finished", "Deploy feito.", followup=later)
    assert automation_notes.only_followups(note_of(env, run))

    await runner._add_note(bot, automation, run, "finished", "Abri o PR.")

    saved = note_of(env, run)
    assert saved["result"] == "Abri o PR.\n\nDeploy feito." and saved["followups"] == [later]
    assert not automation_notes.only_followups(saved)


async def test_the_result_of_the_run_is_sent_though_a_later_turn_left_a_note(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    runner = BotRunner(env.service)
    automation, run, _ = await round_of(env, bot, status="dispatched")
    await runner._add_note(bot, automation, run, "couldNotFinish", "caiu", followup=turns.followup_message_id("t"))
    set_script(env, lambda content: text_turn("s", "Entendi."))

    runner.on_run_turn_end(run["id"], "success", "Abri o PR.", False)
    await runner.settled()
    await env.service.settled()

    assert [m.endswith(result_of("Abri o PR.")) for m in await home_messages(env, bot)] == [True]


async def test_a_failure_told_before_the_note_of_the_run_stays_in_it(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    runner = BotRunner(env.service)
    automation, run, _ = await round_of(env, bot, target=NOTE_ONLY)
    later = turns.followup_message_id("turn_later")
    await runner._add_note(bot, automation, run, "couldNotFinish", "caiu", followup=later)

    await runner._add_note(bot, automation, run, "finished", "Abri o PR.")

    assert failure_note(env, run) == ("couldNotFinish", "Abri o PR.\n\ncaiu")


# --- The result of a run goes by the queue: what a stop in each point leaves -------------------------------

RESULT = "Dois PRs parados."
MADE = "Revisão diária"  # the name `make` gives the automation of `dispatched_run`


class Silent:
    def __getattr__(self, name):
        return lambda *args, **kwargs: None


async def recover(env, runner: BotRunner) -> None:
    await Recovery(env.db_path, runner=runner, notices=Silent(), clock=lambda: 1_900_000_000_000).reconcile()
    await env.service.settled()


async def until(check) -> None:
    async with asyncio.timeout(5):
        while not check():
            await asyncio.sleep(0.01)


def refs(env, chat: str) -> list[str]:
    return [row["automation_run_id"] for row in pending_rows(env, chat)]


def ledger(env) -> list[dict]:
    return env.rows("SELECT * FROM automation_run_messages WHERE kind IS NOT NULL")


def said_to(env, chat: str) -> list[str]:
    """Every message an agent of the chat was given after the kickoff."""
    return [m for c in env.clients(chat) for m in c.sent][1:]


async def test_a_stop_before_the_result_is_marked_is_left_to_the_recovery(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    runner = BotRunner(env.service)
    _, run = dispatched_run(env, bot, target=REACT)
    reached = asyncio.Event()
    real = chats.ensure_home_chat

    async def hang(*args, **kwargs):
        reached.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(chats, "ensure_home_chat", hang)
    runner.on_run_turn_end(run["id"], "success", RESULT, False, message_ids=own_ids(run))
    async with asyncio.timeout(5):
        await reached.wait()
    monkeypatch.setattr(chats, "ensure_home_chat", real)
    assert run_row(env, run["id"])["output_snapshot"] is None and pending_rows(env, home) == []

    runner = await restart(env)
    await recover(env, runner)

    final = run_row(env, run["id"])
    assert (final["status"], final["output_snapshot"]) == ("dispatch_failed", None)
    assert pending_rows(env, home) == [] and said_to(env, home) == []


async def test_a_stop_with_the_result_in_the_queue_delivers_it_once(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    runner = BotRunner(env.service)
    _, run = dispatched_run(env, bot, target=REACT)
    await env.sessions.close_silently(home)  # a cold Home Chat: the send has to start its process
    connecting = asyncio.Event()
    real = FakeAgentClient.connect

    async def stuck(self, *args, **kwargs):
        connecting.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(FakeAgentClient, "connect", stuck)
    runner.on_run_turn_end(run["id"], "success", RESULT, False, message_ids=own_ids(run))
    async with asyncio.timeout(5):
        await connecting.wait()
    # Marked and queued together.
    assert run_row(env, run["id"])["output_snapshot"] == RESULT
    assert refs(env, home) == [f"result:{run['id']}"] and ledger(env) == []
    monkeypatch.setattr(FakeAgentClient, "connect", real)

    runner = await restart(env)
    await recover(env, runner)
    await until(lambda: not pending_rows(env, home))
    await wait_idle(env, home)

    final = run_row(env, run["id"])
    assert (final["status"], final["error"]) == ("completed", None)
    assert [m.endswith(result_of(RESULT, MADE)) for m in said_to(env, home)] == [True]
    assert note_rows(env) == []
    runner = await restart(env)
    await recover(env, runner)
    await wait_idle(env, home)
    assert len(said_to(env, home)) == 1


async def test_the_mark_of_the_result_and_its_row_are_one_write(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    _, run = dispatched_run(env, bot, target=REACT)

    def claim(conn) -> bool:
        store.update_run(conn, run["id"], {"output_snapshot": RESULT}, now=T0 + 5_000)
        return True

    def broken(*args):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(BotService, "_queued_origin", staticmethod(broken))
    with pytest.raises(sqlite3.OperationalError):
        await env.service.run_send(home, result_of(RESULT, MADE), run_id=run["id"], result=True, claim=claim)

    assert run_row(env, run["id"])["output_snapshot"] is None and pending_rows(env, home) == []


async def test_a_stop_before_the_row_of_a_delivered_result_goes_does_not_send_it_again(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    runner = BotRunner(env.service)
    _, run = dispatched_run(env, bot, target=REACT)

    async def never(*args):
        await asyncio.Event().wait()

    monkeypatch.setattr(env.service, "_drop_row", never)
    await runner.deliver(run["id"], "success", RESULT, message_ids=own_ids(run))
    await env.sent(home, 2)
    await until(lambda: env.sessions.get(home).state == "idle")
    assert refs(env, home) == [f"result:{run['id']}"] and len(ledger(env)) == 1

    runner = await restart(env)
    await recover(env, runner)
    await until(lambda: not pending_rows(env, home))

    assert len(said_to(env, home)) == 1 and note_rows(env) == []
    assert run_row(env, run["id"])["status"] == "completed"


async def test_a_run_that_stopped_waiting_queues_no_result(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    _, run = dispatched_run(env, bot, target=REACT)
    real = chats.ensure_home_chat

    async def cancelled_meanwhile(*args, **kwargs):
        with closing(env.conn()) as conn, db.transaction(conn):
            store.update_run(conn, run["id"], {"status": "dispatch_failed"}, now=T0 + 4_000)
        return await real(*args, **kwargs)

    monkeypatch.setattr(chats, "ensure_home_chat", cancelled_meanwhile)
    await BotRunner(env.service).deliver(run["id"], "success", RESULT, message_ids=own_ids(run))

    final = run_row(env, run["id"])
    assert (final["status"], final["output_snapshot"]) == ("dispatch_failed", None)
    assert pending_rows(env, home) == [] and note_rows(env) == [] and said_to(env, home) == []


async def test_a_result_waits_its_turn_behind_the_busy_home_chat_in_order(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    _, run = dispatched_run(env, bot, target=REACT)
    gate = await hold_a_turn(env, bot)

    await BotRunner(env.service).deliver(run["id"], "success", RESULT, message_ids=own_ids(run))
    await env.service.person_send(home, "e depois?", [])

    assert [row["automation_run_id"] for row in pending_rows(env, home)] == [f"result:{run['id']}", None]
    shown = [i for i in env.sessions.get(home).builder.items if i.type == "user" and i.pending]
    assert [i.origin and i.origin["kind"] for i in shown] == ["automation_result", None]

    for number in (1, 2, 3):
        await gate.reached(number)
        gate.steps[number - 1].release.set()
    await wait_idle(env, home)
    said = said_to(env, home)
    assert [m.endswith(t) for m, t in zip(said, ["primeira", result_of(RESULT, MADE), "e depois?"], strict=True)] == [True] * 3


# --- A result that is refused, or whose row is given up, is kept in a note ---------------------------------


@pytest.mark.parametrize("error", [
    BotError("bots_disabled", "Os bots estão desligados."),
    BotError("bot_chat_refused", "A conversa não recebeu."),
    SessionNotFoundError("Sessão não encontrada."),
])
async def test_a_result_that_is_refused_is_a_note(bot_env, monkeypatch, error):
    env = bot_env
    bot = await ready_bot(env)
    _, run = dispatched_run(env, bot, target=REACT)

    async def refuse(*args, **kwargs):
        raise error

    monkeypatch.setattr(env.service, "run_send", refuse)
    await BotRunner(env.service).deliver(run["id"], "success", RESULT, message_ids=own_ids(run))

    final = run_row(env, run["id"])
    assert (final["status"], final["output_snapshot"], final["error"]) == ("completed", RESULT, None)
    assert [(r["run_id"]) for r in note_rows(env)] == [run["id"]]
    assert note_of(env, run)["result"] == RESULT
    assert said_to(env, bot.chat_session_id) == []


async def test_a_result_that_is_neither_sent_nor_noted_says_so_on_the_run(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    _, run = dispatched_run(env, bot, target=REACT)
    await env.service.set_paused(bot.id, True)
    runner = BotRunner(env.service)

    async def broken(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(runner, "_add_note", broken)
    await runner.deliver(run["id"], "success", RESULT, message_ids=own_ids(run))

    final = run_row(env, run["id"])
    assert (final["status"], final["error"], final["error_code"]) == (
        "completed", texts.RESULT_TO_CHAT_FAILED, bot_runs.CODE_RESULT_TO_CHAT_FAILED,
    )


async def test_a_send_of_the_result_that_fails_after_the_queue_took_it_leaves_no_note(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    _, run = dispatched_run(env, bot, target=REACT)
    real = env.service.run_send

    async def fail_after(*args, **kwargs):
        await real(*args, **kwargs)
        raise RuntimeError("falha depois de enfileirar")

    monkeypatch.setattr(env.service, "run_send", fail_after)
    await BotRunner(env.service).deliver(run["id"], "success", RESULT, message_ids=own_ids(run))
    await until(lambda: not pending_rows(env, home))
    await wait_idle(env, home)

    assert [m.endswith(result_of(RESULT, MADE)) for m in said_to(env, home)] == [True]
    assert note_rows(env) == []


async def test_a_bot_paused_with_the_result_in_the_queue_keeps_it(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    _, run = dispatched_run(env, bot, target=REACT)
    gate = await hold_a_turn(env, bot)
    await BotRunner(env.service).deliver(run["id"], "success", RESULT, message_ids=own_ids(run))
    await env.service.set_paused(bot.id, True)
    gate.steps[0].release.set()
    await wait_idle(env, home)
    assert refs(env, home) == [f"result:{run['id']}"] and len(said_to(env, home)) == 1

    await env.service.set_paused(bot.id, False)
    await gate.reached(2)
    gate.steps[1].release.set()
    await wait_idle(env, home)

    assert pending_rows(env, home) == [] and note_rows(env) == []
    assert [m.endswith(result_of(RESULT, MADE)) for m in said_to(env, home)][1:] == [True]


async def test_a_paused_bot_keeps_the_queued_result_across_a_restart(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    _, run = dispatched_run(env, bot, target=REACT)
    gate = await hold_a_turn(env, bot)
    await BotRunner(env.service).deliver(run["id"], "success", RESULT, message_ids=own_ids(run))
    await env.service.set_paused(bot.id, True)
    gate.steps[0].release.set()
    await wait_idle(env, home)
    await env.service.aclose()
    await env.sessions.close_silently(home)
    env.sessions._sessions.pop(home)  # as after a restart: no conversation is in memory yet

    await restart(env)

    assert refs(env, home) == [f"result:{run['id']}"] and len(said_to(env, home)) == 1


def refuse_to_connect(monkeypatch, chat: str, times: int | None = None) -> list[int]:
    """The process of the chat does not start (`times` attempts, else every one); the attempts made."""
    tried: list[int] = []
    real = FakeAgentClient.connect

    async def connect(self, *args, **kwargs):
        if self.options.session_id != chat or (times is not None and len(tried) >= times):
            return await real(self, *args, **kwargs)
        tried.append(1)
        raise AgentError("login expirado")

    monkeypatch.setattr(FakeAgentClient, "connect", connect)
    return tried


async def queued_message(env, bot, which: str) -> tuple[BotRunner, dict, str, str]:
    """A result, or a later turn of a round, on its way to a cold Home Chat: `(runner, run, words, message_id)`,
    with `deliver` still to be called through the returned coroutine."""
    runner = BotRunner(env.service)
    if which == "result":
        _, run = dispatched_run(env, bot, target=REACT)
        return runner, run, RESULT, turns.result_message_id(run["id"])
    _, run, chat = await round_of(env, bot)
    answers(env)
    return runner, run, PR_READY, chat


async def start_delivery(env, runner, run, which: str, extra: str) -> None:
    if which == "result":
        await runner.deliver(run["id"], "success", RESULT, message_ids=own_ids(run))
    else:
        await wake(env, extra)


@pytest.mark.parametrize("which", ["result", "followup"])
async def test_a_chat_that_never_takes_it_gets_a_note_instead(bot_env, monkeypatch, which):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    runner, run, words, extra = await queued_message(env, bot, which)
    await env.sessions.close_silently(home)
    monkeypatch.setattr(service_module, "POLL_SECONDS", 0.01)
    tried = refuse_to_connect(monkeypatch, home)

    await start_delivery(env, runner, run, which, extra)
    await until(lambda: note_of(env, run) is not None and not pending_rows(env, home))
    await env.service.settled()

    assert len(tried) == service_module.PENDING_SEND_ATTEMPTS
    assert (note_of(env, run)["outcome"], note_of(env, run)["result"]) == ("finished", words)
    assert said_to(env, home) == [] and ledger(env) == []
    assert [i for i in env.sessions.get(home).builder.items if i.type == "user" and i.pending] == []
    assert not [
        i for i in env.sessions.get(home).builder.items
        if i.type == "user" and i.origin and i.origin["kind"] == "automation_result"
    ]


@pytest.mark.parametrize("which", ["result", "followup"])
async def test_a_chat_that_takes_it_later_gets_it_once(bot_env, monkeypatch, which):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    runner, run, words, extra = await queued_message(env, bot, which)
    await env.sessions.close_silently(home)
    monkeypatch.setattr(service_module, "POLL_SECONDS", 0.01)
    tried = refuse_to_connect(monkeypatch, home, times=2)

    await start_delivery(env, runner, run, which, extra)
    await until(lambda: not pending_rows(env, home))
    await wait_idle(env, home)

    assert len(tried) == 2 and note_rows(env) == []
    assert [m.endswith(result_of(words, MADE if which == "result" else "Varredura diária")) for m in said_to(env, home)] == [True]
    assert len(ledger(env)) == 1


async def test_a_failed_start_waits_before_the_next_and_the_message_stays_pending(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    _, run = dispatched_run(env, bot, target=REACT)
    await env.sessions.close_silently(home)
    monkeypatch.setattr(service_module, "POLL_SECONDS", 60.0)
    tried = refuse_to_connect(monkeypatch, home)

    await BotRunner(env.service).deliver(run["id"], "success", RESULT, message_ids=own_ids(run))
    await until(lambda: bool(tried))
    await asyncio.sleep(0.2)
    await env.service.settled()

    assert len(tried) == 1
    [row] = pending_rows(env, home)
    assert (row["automation_run_id"], row["failures"]) == (f"result:{run['id']}", 1)
    shown = [i for i in env.sessions.get(home).builder.items if i.type == "user" and i.pending]
    assert [i.origin["kind"] for i in shown] == ["automation_result"]


@pytest.mark.parametrize("which", ["result", "followup"])
@pytest.mark.parametrize("error", [RuntimeError("falhou"), SessionNotFoundError("Sessão não encontrada.")])
async def test_a_row_that_is_given_up_leaves_a_note(bot_env, monkeypatch, which, error):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    runner, run, words, extra = await queued_message(env, bot, which)
    monkeypatch.setattr(service_module, "POLL_SECONDS", 0.01)
    real = env.sessions.send

    async def fail(session_id, *args, **kwargs):
        if session_id == home:
            raise error
        return await real(session_id, *args, **kwargs)

    monkeypatch.setattr(env.sessions, "send", fail)
    await start_delivery(env, runner, run, which, extra)
    await until(lambda: note_of(env, run) is not None and not pending_rows(env, home))

    assert (note_of(env, run)["outcome"], note_of(env, run)["result"]) == ("finished", words)


async def test_a_row_whose_note_cannot_be_written_stays(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    runner, run, _, extra = await queued_message(env, bot, "result")
    monkeypatch.setattr(service_module, "POLL_SECONDS", 0.01)
    real = env.sessions.send
    noted: list[int] = []

    async def fail(session_id, *args, **kwargs):
        if session_id == home:
            raise RuntimeError("falhou")
        return await real(session_id, *args, **kwargs)

    async def broken(*args, **kwargs):
        noted.append(1)
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(env.sessions, "send", fail)
    monkeypatch.setattr(runner, "_add_note", broken)
    await start_delivery(env, runner, run, "result", extra)
    await until(lambda: len(noted) >= 2)

    assert refs(env, home) == [f"result:{run['id']}"]


@pytest.mark.parametrize("which", ["result", "followup"])
async def test_a_send_that_breaks_after_the_record_is_not_repeated_and_leaves_a_note(bot_env, monkeypatch, which):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    runner, run, words, extra = await queued_message(env, bot, which)
    monkeypatch.setattr(service_module, "POLL_SECONDS", 0.01)
    real = FakeAgentClient.send
    tried: list[int] = []

    async def breaks(self, content, *args, **kwargs):
        if self.options.session_id == home:
            tried.append(1)
            raise RuntimeError("o socket caiu")
        return await real(self, content, *args, **kwargs)

    monkeypatch.setattr(FakeAgentClient, "send", breaks)
    await start_delivery(env, runner, run, which, extra)
    await until(lambda: note_of(env, run) is not None and not pending_rows(env, home))
    await asyncio.sleep(0.1)

    assert len(tried) == 1 and note_of(env, run)["result"] == words and len(ledger(env)) == 1


async def test_a_note_of_a_given_up_row_is_not_followed_by_the_message(bot_env, monkeypatch):
    """The backend stops between the note and the removal of the row: the start drops the row."""
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    runner, run, words, extra = await queued_message(env, bot, "result")
    real = env.sessions.send

    async def gone(session_id, *args, **kwargs):
        if session_id == home:
            raise SessionNotFoundError("Sessão não encontrada.")
        return await real(session_id, *args, **kwargs)

    async def never(*args):
        await asyncio.Event().wait()

    monkeypatch.setattr(env.sessions, "send", gone)
    monkeypatch.setattr(env.service, "_drop_row", never)
    await start_delivery(env, runner, run, "result", extra)
    await until(lambda: note_of(env, run) is not None)
    monkeypatch.setattr(env.sessions, "send", real)

    await restart(env)
    await until(lambda: not pending_rows(env, home))

    assert said_to(env, home) == [] and note_of(env, run)["result"] == words


# --- A run sent to a round: the owner chose the chat, and it stays unread ----------------------------------


def is_unread(env, chat: str) -> bool:
    return not env.sessions.get(chat)._is_read()


async def turn_over(env, chat: str) -> None:
    """The turn of the chat of a run is over and settled (a chat made for a run is let go after it)."""
    await env.sent(chat)
    await until(lambda: env.sessions.get(chat).state in ("idle", "closed") and not env.sessions.get(chat).pending_turns)
    await env.service.settled()


async def run_into(env, runner: BotRunner, automation: dict) -> None:
    run = run_of(env, automation)
    sent = await runner.send(run, automation, runner.resolve(automation), open_gate())
    await turn_over(env, sent.session_id)


async def test_a_run_sent_to_a_round_leaves_it_unread(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    runner = BotRunner(env.service)
    _, _, chat = await round_of(env, bot)
    set_script(env, lambda content: text_turn("s", "O CI falhou: preciso que você decida."))
    assert not is_unread(env, chat)
    automation = make(env, bot, name="Espera o CI", target={"runsIn": "chat", "chat": {"sessionId": chat}})
    await asyncio.sleep(1.1)  # activity is stamped in seconds

    await run_into(env, runner, automation)

    assert is_unread(env, chat)


async def test_the_run_that_opened_the_round_leaves_it_read(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    runner = BotRunner(env.service)
    set_script(env, lambda content: text_turn("s", "Nada urgente."))
    automation = make(env, bot, target=REACT)
    run = run_of(env, automation)

    sent = await runner.send(run, automation, runner.resolve(automation), open_gate())
    await turn_over(env, sent.session_id)

    assert env.rows("SELECT automation_run_id FROM sessions WHERE session_id = ?", sent.session_id) == [
        {"automation_run_id": run["id"]}
    ]
    assert not is_unread(env, sent.session_id)


@pytest.mark.parametrize("opener, unread", [("outro-run", True), (None, False), ("proprio", False)])
async def test_the_run_of_an_open_turn_decides_after_a_restart(bot_env, monkeypatch, opener, unread):
    env = bot_env
    bot = await ready_bot(env)
    _, run, chat = await round_of(env, bot)
    answers(env)
    await wake(env, chat)  # the conversation has its record of the bot
    run_id = run["id"] if opener == "proprio" else opener
    monkeypatch.setattr(env.sessions, "turn_by_owner", lambda session_id: None)
    monkeypatch.setattr(env.sessions, "turn_run_id", lambda session_id: None, raising=False)
    with closing(env.conn()) as conn, db.transaction(conn):
        turns.open_turn(conn, chat, turns.start_of(turns.AUTOMATION, "", {}, run_id), 1.0)

    assert env.service.turn_unread(chat, False, False) is unread


# --- The lock of the queue of a chat is never held while the lock of the bot is waited for ------------------
# "Nova conversa" (`chats.new_home_chat`) holds the lock of the bot and waits for the queue of the old Home Chat.


@pytest.fixture
async def unstuck(bot_env):
    """A task of the service left waiting for a lock would hang the teardown of a test that failed."""
    yield
    for task in list(bot_env.service._tasks):
        task.cancel()


def fail_the_home(monkeypatch, env, chat: str, error: Exception) -> None:
    real = env.sessions.send

    async def send(session_id, *args, **kwargs):
        if session_id == chat:
            raise error
        return await real(session_id, *args, **kwargs)

    monkeypatch.setattr(env.sessions, "send", send)


async def nothing_is_stuck(env, bot) -> None:
    """The lock of the bot is free: what takes it comes back."""
    await asyncio.wait_for(chats.ensure_home_chat(env.service, fresh_bot(env, bot)), 2)
    await asyncio.wait_for(env.service.set_paused(bot.id, True), 2)
    await asyncio.wait_for(env.service.set_paused(bot.id, False), 2)


async def test_a_new_home_chat_during_the_last_try_takes_the_result_with_it(bot_env, monkeypatch, unstuck):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    runner = BotRunner(env.service)
    monkeypatch.setattr(service_module, "POLL_SECONDS", 0.01)
    _, run = dispatched_run(env, bot, target=REACT)
    await env.sessions.close_silently(home)
    real = FakeAgentClient.connect
    tries: list[int] = []
    last, go = asyncio.Event(), asyncio.Event()

    async def connect(self, *args, **kwargs):
        if self.options.session_id != home:
            return await real(self, *args, **kwargs)
        tries.append(1)
        if len(tries) == service_module.PENDING_SEND_ATTEMPTS:
            last.set()
            await go.wait()
        raise AgentError("login expirado")

    monkeypatch.setattr(FakeAgentClient, "connect", connect)
    await runner.deliver(run["id"], "success", RESULT, message_ids=own_ids(run))
    async with asyncio.timeout(5):
        await last.wait()
    click = asyncio.create_task(chats.new_home_chat(env.service, fresh_bot(env, bot)))
    await asyncio.sleep(0.1)
    go.set()
    new = await asyncio.wait_for(click, 3)

    # The row went to the new Home Chat: it stays in the queue there, and is no note.
    await until(lambda: not env.rows("SELECT * FROM bot_pending_sends"))
    await wait_idle(env, new)
    assert [m.endswith(result_of(RESULT, MADE)) for c in env.clients(new) for m in c.sent] == [True]
    assert note_rows(env) == [] and len(ledger(env)) == 1
    await nothing_is_stuck(env, bot)


async def test_a_new_home_chat_during_a_send_that_breaks_after_the_record_gets_the_note(bot_env, monkeypatch, unstuck):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    runner = BotRunner(env.service)
    _, run = dispatched_run(env, bot, target=REACT)
    at, go = asyncio.Event(), asyncio.Event()
    real = FakeAgentClient.send
    tried: list[int] = []

    async def breaks(self, content, *args, **kwargs):
        if self.options.session_id != home:
            return await real(self, content, *args, **kwargs)
        tried.append(1)
        at.set()
        await go.wait()
        raise RuntimeError("o socket caiu")

    monkeypatch.setattr(FakeAgentClient, "send", breaks)
    await runner.deliver(run["id"], "success", RESULT, message_ids=own_ids(run))
    async with asyncio.timeout(5):
        await at.wait()
    click = asyncio.create_task(chats.new_home_chat(env.service, fresh_bot(env, bot)))
    await asyncio.sleep(0.1)
    go.set()
    new = await asyncio.wait_for(click, 3)

    await until(lambda: note_of(env, run) is not None and not env.rows("SELECT * FROM bot_pending_sends"))
    await env.service.settled()
    # The agent may have it: it never goes again, and the note is the new Home Chat's.
    assert len(tried) == 1 and [m for c in env.clients(new) for m in c.sent] == []
    assert [(r["session_id"], r["run_id"]) for r in note_rows(env)] == [(new, run["id"])]
    assert [i for i in env.sessions.get(new).builder.items if i.type == "user" and i.pending] == []
    await nothing_is_stuck(env, bot)


@pytest.mark.parametrize("way", ["last_try", "after_record", "gone", "refused"])
async def test_the_queue_is_let_go_before_a_note_waits_for_the_bot(bot_env, monkeypatch, way, unstuck):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    runner = BotRunner(env.service)
    _, run = dispatched_run(env, bot, target=REACT)
    monkeypatch.setattr(service_module, "POLL_SECONDS", 0.01)
    noting = asyncio.Event()
    real_note = runner._add_note

    async def add_note(*args, **kwargs):
        noting.set()
        await real_note(*args, **kwargs)

    monkeypatch.setattr(runner, "_add_note", add_note)
    if way == "after_record":
        async def breaks(self, content, *args, **kwargs):
            raise RuntimeError("o socket caiu")

        monkeypatch.setattr(FakeAgentClient, "send", breaks)
    else:
        error = {
            "last_try": RuntimeError("falhou"), "gone": SessionNotFoundError("Sessão não encontrada."),
            "refused": InvalidImageError("imagem ruim"),
        }[way]
        fail_the_home(monkeypatch, env, home, error)
    real_run_send = env.service.run_send
    queued = asyncio.Event()

    async def run_send(*args, **kwargs):
        sent = await real_run_send(*args, **kwargs)
        queued.set()
        # As "Nova conversa" does: the lock of the bot is taken before the queue goes.
        await chats._lock(env.service, bot.id).acquire()
        return sent

    monkeypatch.setattr(env.service, "run_send", run_send)
    delivery = asyncio.create_task(runner.deliver(run["id"], "success", RESULT, message_ids=own_ids(run)))
    async with asyncio.timeout(5):
        await queued.wait()
        await noting.wait()
    lock = chats._lock(env.service, bot.id)
    try:
        await asyncio.wait_for(env.service.hold_queue(home), 2)
        assert note_of(env, run) is None and len(refs(env, home)) == 1  # the row waits with its words
    finally:
        env.service.release_queue(home)
        lock.release()
    await delivery

    await until(lambda: note_of(env, run) is not None and not pending_rows(env, home))
    assert note_of(env, run)["result"] == RESULT


async def test_the_queue_of_a_round_is_let_go_while_its_turn_is_told(bot_env, unstuck):
    """The end of a turn of a round tells the Home Chat, which takes the lock of the bot."""
    env = bot_env
    bot = await ready_bot(env)
    BotRunner(env.service)
    _, _, chat = await round_of(env, bot)
    gate = Gate(env)
    set_script(env, gate)
    assert await env.sessions.send_mail(chat, WOKE, operation_id="helper-1") == "started"
    await gate.reached(1)
    await env.service.person_send(chat, "e agora?", [])  # waits in the queue of the round
    lock = chats._lock(env.service, bot.id)
    await lock.acquire()
    try:
        gate.steps[0].release.set()
        await until(lambda: chat in env.service._settling)
        await asyncio.sleep(0.2)  # the queue of the round is looked at meanwhile
        await asyncio.wait_for(env.service.hold_queue(chat), 2)
    finally:
        env.service.release_queue(chat)
        lock.release()
    await gate.reached(2)
    gate.steps[1].release.set()
    await until(lambda: not env.rows("SELECT * FROM bot_pending_sends"))
    await wait_idle(env, chat)


@pytest.mark.parametrize("way", ["last_try", "after_record"])
async def test_a_note_that_fails_once_is_written_later_and_the_row_is_not_sent(bot_env, monkeypatch, way, unstuck):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    runner = BotRunner(env.service)
    _, run = dispatched_run(env, bot, target=REACT)
    monkeypatch.setattr(service_module, "POLL_SECONDS", 0.01)
    tried: list[int] = []
    real_send, real_note = FakeAgentClient.send, runner._add_note
    failed: list[int] = []

    async def breaks(self, content, *args, **kwargs):
        if self.options.session_id != home:
            return await real_send(self, content, *args, **kwargs)
        tried.append(1)
        raise RuntimeError("o socket caiu")

    async def add_note(*args, **kwargs):
        if not failed:
            failed.append(1)
            raise sqlite3.OperationalError("database is locked")
        await real_note(*args, **kwargs)

    if way == "after_record":
        monkeypatch.setattr(FakeAgentClient, "send", breaks)
    else:
        fail_the_home(monkeypatch, env, home, RuntimeError("falhou"))
    monkeypatch.setattr(runner, "_add_note", add_note)
    await runner.deliver(run["id"], "success", RESULT, message_ids=own_ids(run))

    await until(lambda: note_of(env, run) is not None and not pending_rows(env, home))
    assert failed == [1] and note_of(env, run)["result"] == RESULT
    assert len(tried) == (1 if way == "after_record" else 0)


async def test_the_messages_of_the_owner_behind_a_given_up_row_go_out(bot_env, monkeypatch, unstuck):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    runner = BotRunner(env.service)
    _, run = dispatched_run(env, bot, target=REACT)
    monkeypatch.setattr(service_module, "POLL_SECONDS", 0.01)
    real = env.sessions.send

    async def send(session_id, text, *args, **kwargs):
        if text == result_of(RESULT, MADE):
            raise RuntimeError("falhou")
        return await real(session_id, text, *args, **kwargs)

    monkeypatch.setattr(env.sessions, "send", send)
    await runner.deliver(run["id"], "success", RESULT, message_ids=own_ids(run))
    await env.service.person_send(home, "do dono", [])

    await until(lambda: not env.rows("SELECT * FROM bot_pending_sends"))
    await wait_idle(env, home)
    assert [m.endswith("do dono") for m in said_to(env, home)] == [True]
    assert note_of(env, run)["result"] == RESULT


async def test_a_row_that_goes_while_the_new_chat_shows_it_is_not_left_pending(bot_env, monkeypatch, unstuck):
    """The note of a row given up may take it between the read of the queue and the screen."""
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    gate = await hold_a_turn(env, bot)
    await env.service.person_send(home, "na fila", [])
    env.sessions.get(home).remove_pending_message(f"queued-{pending_rows(env, home)[0]['id']}")
    real = env.sessions.show_pending_message

    async def gone_meanwhile(*args, **kwargs):
        with closing(env.conn()) as conn, db.transaction(conn):
            conn.execute("DELETE FROM bot_pending_sends")
        await real(*args, **kwargs)

    monkeypatch.setattr(env.sessions, "show_pending_message", gone_meanwhile)
    await env.service.requeue(home)

    assert [i for i in env.sessions.get(home).builder.items if i.type == "user" and i.pending] == []
    gate.steps[0].release.set()
    await wait_idle(env, home)
