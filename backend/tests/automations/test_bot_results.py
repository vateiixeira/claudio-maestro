"""The end of the turn of a run of a bot and the delivery of its result (reference L 2.4 to 2.6, 5.1, 5.2): nothing
for a quiet or empty result, a note in the Home Chat for a result of a new chat, a message that opens a turn with
`letBotReact`, the owner told when the turn did not finish, a run answered together with another message, the
reasons a result cannot be read, a turn that stands at a question. Real bot service on a fake agent."""

import asyncio
import itertools
from contextlib import closing

import pytest
from bots.conftest import bot_env  # noqa: F401
from bots.test_pending_sends import (
    hold_a_turn,
    pending_rows,
    ready_bot,
    set_script,
    wait_idle,
)

from automations.test_bot_target import make
from claudio_maestro import db
from claudio_maestro.agent.fake import FailStep, text_turn
from claudio_maestro.automations import bot_runs, store, texts
from claudio_maestro.automations.bot_runs import BotRunner
from claudio_maestro.bots import automation_notes, turns
from claudio_maestro.bots import store as bot_store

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
    assert pending_rows(env, chat) == []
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
    assert (final["status"], final["error"], final["error_code"]) == (
        "completed", texts.RESULT_TO_CHAT_FAILED, bot_runs.CODE_RESULT_TO_CHAT_FAILED,
    )
    assert final["output_snapshot"] == "Dois PRs parados."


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
