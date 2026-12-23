"""What a start of the backend finds of the runs the last process left (`Recovery`, with the `BotService` that finds the
turns) and the sweep of the runs nobody finished in 6 hours (reference G 6.5, L 5.5; SPEC 3, decision 11). Real bot
service on a fake agent."""

import asyncio
import json
from contextlib import closing

import pytest
from bots.conftest import bot_env  # noqa: F401
from bots.test_pending_sends import ready_bot, set_script, wait_idle
from history_fakes import FakeHistory, assistant_entry, user_entry

from automations.test_bot_failures import Launcher, cards
from automations.test_bot_results import dispatched_run, note_rows, run_row
from automations.test_bot_target import make, run_of
from claudio_maestro import db
from claudio_maestro.agent.fake import PauseStep, text_turn
from claudio_maestro.automations import bot_runs, scheduler, store, texts
from claudio_maestro.automations.bot_runs import BotNotices, BotRunner
from claudio_maestro.automations.dispatch import Gate
from claudio_maestro.automations.recovery import OBSERVE_LIMIT_MS, Recovery
from claudio_maestro.bots import BotService, chats, turns
from claudio_maestro.orchestration import OrchestrationService
from claudio_maestro.sessions import SessionManager

pytestmark = pytest.mark.anyio

T0 = 1_800_000_000_000
HOUR = 60 * 60 * 1000
NEW_CHAT = {"runsIn": "new", "resultsTo": "chat"}
REACT = {"runsIn": "new", "resultsTo": "chat", "letBotReact": True}


class Notices:
    def __init__(self) -> None:
        self.not_launched_calls: list[tuple[dict, dict | None]] = []
        self.could_not_finish_calls: list[tuple] = []

    def refused(self, automation, refusal) -> None: ...

    def not_launched(self, automation, run=None) -> None:
        self.not_launched_calls.append((automation, run))

    def could_not_finish(self, bot_id, automation, session_id) -> None:
        self.could_not_finish_calls.append((bot_id, automation["id"], session_id))


@pytest.fixture(autouse=True)
def no_wait_for_dispatched(monkeypatch):
    monkeypatch.setattr(bot_runs, "DISPATCHED_WAIT_S", 0)


def said(history: FakeHistory, chat: str, text: str) -> None:
    """What the conversation of `chat` holds on disk: the prompt and the answer of one turn."""
    history.messages[chat] = [
        user_entry("prompt do run", chat), assistant_entry({"type": "text", "text": text}, f"m-{chat}", chat),
    ]


async def restart(env, notices, history: FakeHistory | None = None, held: tuple[str, ...] = ()) -> BotRunner:
    """The backend stops and starts again over the same database: a new `SessionManager`, which reads the
    conversations from the disk (`history`) as a backend that restarted does. `held` are the chats whose process
    the agentd kept: the new manager has them in memory (idle) when the service starts."""
    history = history or FakeHistory()
    await env.service.aclose()
    await env.orchestration.aclose()
    await env.sessions.shutdown()
    env.sessions = SessionManager(
        env.db_path, env._publish, agent_factory=env.factory, history_exists=lambda sid, cwd: sid in history.messages,
        get_session_messages=history.get_session_messages, read_tool_results=history.read_tool_results,
        scratch_root=env.sessions._scratch_root, default_permission_mode=lambda: None,
    )
    env.orchestration = OrchestrationService(env.db_path, env.sessions)
    env.service = BotService(
        env.db_path, env.data_dir, env.sessions, env.orchestration, on_changed=env._changed
    )
    runner = BotRunner(env.service, notices)
    env.service.release_grace = 0
    for chat in held:
        # What the attach to the process the agentd kept does: the history first, then the connection (idle).
        session = env.sessions.get(chat)
        await session.ensure_history(live=True)
        await session._connect(quiet=True)
    await env.service.start()
    return runner


def recovery_of(env, runner, notices, now: int = T0 + 10_000) -> Recovery:
    return Recovery(env.db_path, runner=runner, notices=notices, clock=lambda: now)


async def real_run(env, bot, target: dict = NEW_CHAT) -> tuple[dict, dict]:
    """A `dispatched` run whose chat is a real chat of the bot (the turns of a chat need its record)."""
    chat = await chats.start_side_chat(env.service, bot, title="run", first_message=None)
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute(
            "INSERT OR IGNORE INTO bot_session_context (session_id, bot_id, updated_at) VALUES (?, ?, 1)",
            (chat, bot.id),
        )
    return dispatched_run(env, bot, target=target, session_id=chat)


def add_turn(env, session_id: str, run: dict, *, ended: bool = False, failed: bool = False, reason: str | None = None):
    with closing(env.conn()) as conn, conn:
        turn = turns.open_turn(conn, session_id, turns.start_of(turns.AUTOMATION, None, None, run["id"]), 1)
        if ended:
            turns.end(
                conn, turn, bot_id=turn.bot_id, session_id=session_id, failed=failed, reason=reason, requests=[],
                now=2,
            )
    return turn


async def run_with_a_turn_on_hold(env, bot, notices, target: dict, pause: PauseStep, text: str):
    """A run handed to a new chat of the bot whose turn stays open until `pause` is released; the run is
    `dispatched`, as the dispatcher leaves it."""
    runner = BotRunner(env.service, notices)
    automation = make(env, bot, target=target)
    run = run_of(env, automation)
    steps = text_turn("s", text)
    set_script(env, lambda content: [*steps[:-1], pause, steps[-1]])
    sent = await runner.send(run, automation, runner.resolve(automation), Gate(lambda: True))
    with closing(env.conn()) as conn, db.transaction(conn):
        run = store.update_run(conn, run["id"], {
            "status": "dispatched", "dispatched_at": T0 + 3_000, "session_id": sent.session_id,
            "message_id": sent.message_id,
        }, now=T0 + 3_000)
    async with asyncio.timeout(5):
        await pause.reached.wait()
    return automation, run, sent


# --- A turn that ended while the backend was away -----------------------------------------------------------


async def test_restart_delivers_finished_turn(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    notices = Notices()
    pause = PauseStep()
    _, run, sent = await run_with_a_turn_on_hold(env, bot, notices, NEW_CHAT, pause, "Dois PRs parados.")
    assert [row["state"] for row in env.rows("SELECT state FROM bot_turns WHERE automation_run_id = ?", run["id"])] == ["open"]

    # The backend goes down; the turn goes on in the process and ends with nobody listening.
    await env.service.aclose()
    pause.release.set()
    await wait_idle_chat(env, sent.session_id)
    assert run_row(env, run["id"])["status"] == "dispatched" and note_rows(env) == []

    history = FakeHistory()
    said(history, sent.session_id, "Dois PRs parados.")
    runner = await restart(env, notices, history, held=(sent.session_id,))
    await recovery_of(env, runner, notices).reconcile()
    await env.service.settled()

    final = run_row(env, run["id"])
    assert (final["status"], final["output_snapshot"], final["error"]) == ("completed", "Dois PRs parados.", None)
    [note] = note_rows(env)
    assert note["run_id"] == run["id"]
    assert json.loads(note["note"])["outcome"] == "finished"
    assert env.rows("SELECT * FROM bot_turns") == []


    # Another start finds nothing to do: still one note, still `completed`.
    runner = await restart(env, notices, history, held=(sent.session_id,))
    await recovery_of(env, runner, notices).reconcile()
    await env.service.settled()
    assert len(note_rows(env)) == 1 and run_row(env, run["id"])["status"] == "completed"
    assert notices.not_launched_calls == [] and notices.could_not_finish_calls == []


async def wait_idle_chat(env, chat: str) -> None:
    async with asyncio.timeout(5):
        while env.sessions.get(chat).state != "idle" or env.sessions.get(chat).pending_turns:
            await asyncio.sleep(0.02)


async def test_restart_with_let_bot_react_sends_the_result_once(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    notices = Notices()
    pause = PauseStep()
    _, run, sent = await run_with_a_turn_on_hold(env, bot, notices, REACT, pause, "Dois PRs parados.")
    await env.service.aclose()
    pause.release.set()
    await wait_idle_chat(env, sent.session_id)
    before = len(await env.sent(home))
    set_script(env, lambda content: text_turn("s", "Entendi."))

    history = FakeHistory()
    said(history, sent.session_id, "Dois PRs parados.")
    runner = await restart(env, notices, history, held=(sent.session_id,))
    await recovery_of(env, runner, notices).reconcile()
    await env.service.settled()
    await wait_idle(env, home)
    assert run_row(env, run["id"])["status"] == "completed"
    messages = await env.sent(home, before + 1)
    assert len(messages) == before + 1 and "Dois PRs parados." in messages[-1]

    # The backend stopped after the message went and before the run was closed, and the turn of the bot's
    # reaction left its row, which carries the same run: a start that finds it never sends the result again.
    with closing(env.conn()) as conn, conn:
        conn.execute("UPDATE automation_runs SET status = 'dispatched' WHERE id = ?", (run["id"],))
    add_turn(env, home, run, ended=True)
    runner = await restart(env, notices, history, held=(home,))
    await recovery_of(env, runner, notices).reconcile()
    await env.service.settled()
    assert len(await env.sent(home)) == before + 1
    assert run_row(env, run["id"])["status"] == "completed"


async def test_the_result_is_marked_in_the_run_before_it_is_sent(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    runner = BotRunner(env.service)
    _, run = dispatched_run(env, bot, target=REACT)
    seen: list[dict] = []
    real = env.sessions.send

    async def watching(session_id, *args, **kwargs):
        if session_id == home:
            seen.append(run_row(env, run["id"]))
        return await real(session_id, *args, **kwargs)

    monkeypatch.setattr(env.sessions, "send", watching)
    await runner.deliver(run["id"], "success", "Dois PRs parados.", message_ids=[turns.run_message_id(run["id"])])
    await env.service.settled()
    assert [row["output_snapshot"] for row in seen] == ["Dois PRs parados."]
    assert run_row(env, run["id"])["status"] == "completed"


async def test_a_run_whose_result_was_on_its_way_is_closed_not_sent_again(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    notices = Notices()
    runner = BotRunner(env.service, notices)
    _, run = dispatched_run(env, bot, target=REACT)
    with closing(env.conn()) as conn, db.transaction(conn):
        store.update_run(conn, run["id"], {"output_snapshot": "Dois PRs parados."}, now=T0 + 3_000)
    before = len(await env.sent(home))

    # The turn is told again (a start found its row): the result is not sent again.
    await runner.deliver(run["id"], "success", "Dois PRs parados.")
    final = run_row(env, run["id"])
    assert (final["status"], final["output_snapshot"]) == ("completed", "Dois PRs parados.")
    assert len(await env.sent(home)) == before and pending(env, home) == []

    # The recovery closes one nobody told.
    _, other = dispatched_run(env, bot, target=REACT)
    with closing(env.conn()) as conn, db.transaction(conn):
        store.update_run(conn, other["id"], {"output_snapshot": "x"}, now=T0 + 3_000)
    await recovery_of(env, runner, notices).reconcile()
    assert run_row(env, other["id"])["status"] == "completed"
    assert len(await env.sent(home)) == before


def pending(env, chat) -> list[dict]:
    return env.rows("SELECT * FROM bot_pending_sends WHERE session_id = ?", chat)


async def test_a_turn_that_ended_while_the_backend_was_away_and_failed_fails_the_run_with_its_reason(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    notices = Notices()
    automation, run = await real_run(env, bot)
    chat = run["session_id"]
    env.sessions.get(chat)
    add_turn(env, chat, run, ended=True, failed=True, reason="o processo caiu")
    runner = await restart(env, notices)
    await recovery_of(env, runner, notices).reconcile()
    await env.service.settled()
    final = run_row(env, run["id"])
    assert (final["status"], final["error"], final["error_code"]) == (
        "dispatch_failed", "o processo caiu", "turnEndedUnfinished",
    )
    assert [call[:2] for call in notices.could_not_finish_calls] == [(bot.id, automation["id"])]


async def test_a_turn_with_no_readable_end_is_stranded_before_the_result(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    notices = Notices()
    _, run = await real_run(env, bot)
    chat = run["session_id"]
    add_turn(env, chat, run, ended=True)

    async def unreadable(self, session_id):
        return None

    monkeypatch.setattr(SessionManager, "read_final_words", unreadable)
    runner = await restart(env, notices, held=(chat,))
    await recovery_of(env, runner, notices).reconcile()
    await env.service.settled()
    final = run_row(env, run["id"])
    assert (final["status"], final["error"], final["error_code"]) == (
        "dispatch_failed", texts.STRANDED_BEFORE_RESULT, "strandedBeforeResult",
    )
    assert note_rows(env) == [] and notices.could_not_finish_calls == []


async def test_a_turn_closed_by_the_start_with_the_process_gone_fails_the_run_once(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    notices = Notices()
    pause = PauseStep()
    _automation, run, sent = await run_with_a_turn_on_hold(env, bot, notices, NEW_CHAT, pause, "x")
    await env.service.aclose()
    await env.sessions.get(sent.session_id).close()  # the process goes away with nobody listening
    runner = await restart(env, notices)  # and the agentd lost it too: no chat is held
    await recovery_of(env, runner, notices).reconcile()
    await env.service.settled()
    final = run_row(env, run["id"])
    # Nothing it said can be read: the Maestro stopped before the run knew its result (spec 8.1), not "ended badly".
    assert (final["status"], final["error"], final["error_code"]) == (
        "dispatch_failed", texts.STRANDED_BEFORE_RESULT, "strandedBeforeResult",
    )
    assert final["error_params"] is None
    assert notices.could_not_finish_calls == [] and notices.not_launched_calls == []
    assert env.rows("SELECT * FROM bot_turns") == []


# --- A turn still open, and the 6 hours ---------------------------------------------------------------------


async def test_restart_open_turn_observed_then_6h(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    notices = Notices()
    runner = BotRunner(env.service, notices)
    _, run = await real_run(env, bot)  # dispatched at T0 + 2 000
    add_turn(env, run["session_id"], run)
    dispatched_at = run["dispatched_at"]

    # A start 1 h after it was handed over leaves it watched, and remembers it found it.
    sweeper = recovery_of(env, runner, notices, dispatched_at + HOUR)
    await sweeper.reconcile()
    assert run_row(env, run["id"])["status"] == "dispatched"
    # The sweep of a tick just before the limit leaves it too; at the limit it fails, once.
    await sweeper.sweep(dispatched_at + OBSERVE_LIMIT_MS - 1)
    assert run_row(env, run["id"])["status"] == "dispatched"
    await sweeper.sweep(dispatched_at + OBSERVE_LIMIT_MS)
    final = run_row(env, run["id"])
    assert (final["status"], final["error"], final["error_code"]) == (
        "dispatch_failed", texts.OBSERVE_TIMED_OUT.format(agent="Claude"), "observeTimedOut",
    )
    assert notices.not_launched_calls == []
    # Its turn ending later changes nothing.
    await runner.deliver(run["id"], "success", "tarde demais")
    assert run_row(env, run["id"])["status"] == "dispatch_failed"


async def test_a_start_after_the_6_hours_fails_the_run_that_is_still_open(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    notices = Notices()
    runner = BotRunner(env.service, notices)
    _, run = await real_run(env, bot)
    add_turn(env, run["session_id"], run)
    await recovery_of(env, runner, notices, run["dispatched_at"] + OBSERVE_LIMIT_MS + 1).reconcile()
    assert run_row(env, run["id"])["error_code"] == "observeTimedOut"


async def test_the_scheduler_sweeps_on_every_pass(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    notices = Notices()
    runner = BotRunner(env.service, notices)
    _, run = await real_run(env, bot)
    add_turn(env, run["session_id"], run)
    now = run["dispatched_at"] + OBSERVE_LIMIT_MS
    recovery = recovery_of(env, runner, notices, run["dispatched_at"] + HOUR)
    await recovery.reconcile()  # it finds the run still going: the 6 h are for it
    sweeper = scheduler.Scheduler(
        env.db_path, launcher=Launcher(), wait_ends=BotWaitEndsStub(), clock=lambda: now, monotonic=lambda: 1.0,
        sweeper=recovery.sweep,
    )
    await sweeper.pass_once(now)
    assert run_row(env, run["id"])["error_code"] == "observeTimedOut"


async def test_a_run_launched_in_this_process_has_no_deadline(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    notices = Notices()
    runner = BotRunner(env.service, notices)
    _, watched = await real_run(env, bot)
    add_turn(env, watched["session_id"], watched)
    # Another, whose prompt waits in the queue of a chat the usage limit holds: also launched here.
    _, queued = dispatched_run(env, bot, target=NEW_CHAT)
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute(
            "INSERT INTO bot_pending_sends (session_id, text, images, created_at, automation_run_id)"
            " VALUES (?, 'x', '[]', 1, ?)", (bot.chat_session_id, queued["id"]),
        )
    recovery = recovery_of(env, runner, notices, T0 + 10_000)
    far = watched["dispatched_at"] + 3 * OBSERVE_LIMIT_MS
    # No `reconcile` found them (they were launched after it ran): the sweep never fails them, however late.
    await recovery.sweep(far)
    assert run_row(env, watched["id"])["status"] == "dispatched"
    assert run_row(env, queued["id"])["status"] == "dispatched"
    # The same sweep, after a start that did find them, does.
    await recovery_of(env, runner, notices, far).reconcile()  # past the limit at once
    assert run_row(env, watched["id"])["error_code"] == "observeTimedOut"
    assert run_row(env, queued["id"])["error_code"] == "observeTimedOut"


class BotWaitEndsStub:
    def expired(self, automation) -> None: ...

    def finished(self, automation, run) -> None: ...


async def test_a_sweep_that_fails_does_not_stop_the_pass(bot_env):
    env = bot_env

    async def broken(now: int) -> None:
        raise RuntimeError("x")

    await ready_bot(env)
    sweeper = scheduler.Scheduler(
        env.db_path, launcher=Launcher(), wait_ends=BotWaitEndsStub(), clock=lambda: T0, monotonic=lambda: 1.0,
        sweeper=broken,
    )
    await sweeper.pass_once(T0)


# --- What is left of a run nobody can find --------------------------------------------------------------------


async def test_restart_lost_run(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    notices = BotNotices(env.service)
    heard: list = []
    env.service.on_event = lambda type_, data: heard.append((type_, data))
    runner = BotRunner(env.service, notices)
    automation, run = dispatched_run(env, bot, target=NEW_CHAT)
    run_with_row = dispatched_run(env, bot, target=NEW_CHAT)[1]
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute(
            "INSERT INTO bot_pending_sends (session_id, text, images, created_at, automation_run_id)"
            " VALUES (?, 'x', '[]', 1, ?)", (home, f"again:abc:{run_with_row['id']}"),
        )

    await recovery_of(env, runner, notices).reconcile()

    final = run_row(env, run["id"])
    assert (final["status"], final["error"], final["error_code"]) == (
        "dispatch_failed", texts.RESTART_UNCONFIRMED.format(agent="Claude"), "restartUnconfirmed",
    )
    # The owner hears it did not start; a restart leaves no card (nothing failed in a send).
    assert [d["body"] for t, d in heard if t == bot_runs.NOTICE_EVENT] == [
        texts.NOTICE_NOT_STARTED.format(automation=automation["name"]),
    ]
    assert cards(env, home, "automation-run-not-started") == []
    assert env.rows("SELECT * FROM automation_not_started") == []
    # A run whose prompt still waits in the queue is watched, not lost.
    assert run_row(env, run_with_row["id"])["status"] == "dispatched"


async def test_a_run_that_was_handed_over_but_whose_turn_has_a_row_is_watched(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    notices = Notices()
    runner = BotRunner(env.service, notices)
    _, run = await real_run(env, bot)
    add_turn(env, run["session_id"], run, ended=True)
    await recovery_of(env, runner, notices).reconcile()
    assert run_row(env, run["id"])["status"] == "dispatched" and notices.not_launched_calls == []


async def test_a_dispatching_run_is_stranded_and_the_owner_hears_it(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    notices = Notices()
    runner = BotRunner(env.service, notices)
    automation = make(env, bot, target=NEW_CHAT)
    run = run_of(env, automation)
    await recovery_of(env, runner, notices).reconcile()
    final = run_row(env, run["id"])
    assert (final["status"], final["error"], final["error_code"]) == (
        "dispatch_failed", texts.STRANDED_BEFORE_STARTED, "strandedBeforeStarted",
    )
    [(told, card_run)] = notices.not_launched_calls
    assert told["id"] == automation["id"] and card_run is None  # the notice alone: a restart leaves no card


async def test_the_scheduler_start_settles_every_state_the_last_process_left(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    notices = Notices()
    runner = BotRunner(env.service, notices)
    automation = make(env, bot, target=NEW_CHAT)
    dispatching = run_of(env, automation)
    with closing(env.conn()) as conn, db.transaction(conn):
        manual, _ = store.create_run(conn, automation, trigger="manual", scheduled_for=None, now=T0 + 1_000)
    _, watching = await real_run(env, bot)
    add_turn(env, watching["session_id"], watching)

    started = scheduler.Scheduler(
        env.db_path, launcher=Launcher(), wait_ends=BotWaitEndsStub(), clock=lambda: T0 + HOUR, monotonic=lambda: 1.0,
        recovery=recovery_of(env, runner, notices, T0 + HOUR).reconcile,
    )
    await started.start()
    await started.aclose()

    assert run_row(env, dispatching["id"])["error"] == texts.STRANDED_BEFORE_STARTED
    # A `pending` row that is no scheduled occurrence (Run now) is stranded by the catch-up of the same start.
    assert (run_row(env, manual["id"])["status"], run_row(env, manual["id"])["error"]) == (
        "dispatch_failed", texts.STRANDED_BEFORE_LAUNCH,
    )
    assert run_row(env, watching["id"])["status"] == "dispatched"


# --- The runs of projects ------------------------------------------------------------------------------------


async def test_the_runs_of_projects_are_left_to_their_own_recovery(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    notices = Notices()
    runner = BotRunner(env.service, notices)
    project = make(env, bot, name="Projeto", bot_id=None)
    with closing(env.conn()) as conn, db.transaction(conn):
        run, _ = store.create_run(conn, project, trigger="manual", scheduled_for=None, now=T0 + 1_000)
        run = store.update_run(
            conn, run["id"], {"status": "dispatched", "dispatched_at": T0 + 2_000, "session_id": "s"}, now=T0 + 2_000,
        )
    # Without a delegate they are ignored, even past the 6 hours.
    far = T0 + 30 * HOUR
    await recovery_of(env, runner, notices, far).reconcile()
    await recovery_of(env, runner, notices, far).sweep(far)
    assert run_row(env, run["id"])["status"] == "dispatched"
    # With one, it is handed the run and its automation.
    handed: list[tuple[str, str]] = []

    async def delegate(run, automation):
        handed.append((run["id"], automation["id"]))

    await Recovery(env.db_path, runner=runner, notices=notices, clock=lambda: far, project_recovery=delegate).reconcile()
    assert handed == [(run["id"], project["id"])]


# --- What a start reads of the run, without waiting ---------------------------------------------------------


async def test_a_dispatching_run_whose_prompt_went_is_watched_not_stranded(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    notices = Notices()
    runner = BotRunner(env.service, notices, lambda: T0 + 10_000)
    automation = make(env, bot, target=NEW_CHAT)
    with_turn = run_of(env, automation)
    in_queue = run_of(env, automation)
    nothing = run_of(env, automation)
    chat = (await real_run(env, bot))[1]["session_id"]
    add_turn(env, chat, with_turn)
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute(
            "INSERT INTO bot_pending_sends (session_id, text, images, created_at, automation_run_id)"
            " VALUES (?, 'x', '[]', 1, ?)", (bot.chat_session_id, f"again:abc:{in_queue['id']}"),
        )
    recovery = recovery_of(env, runner, notices)
    await recovery.reconcile()

    # The receipt says it went: it is `dispatched` (in its chat, when the turn names it) and watched.
    turn_run, queued_run = run_row(env, with_turn["id"]), run_row(env, in_queue["id"])
    assert (turn_run["status"], turn_run["session_id"], turn_run["error"]) == ("dispatched", chat, None)
    assert queued_run["status"] == "dispatched"
    # With none, it did not start: the notice alone, no card, nothing to send again.
    final = run_row(env, nothing["id"])
    assert (final["status"], final["error_code"]) == ("dispatch_failed", "strandedBeforeStarted")
    # (The run of `real_run` that carries the chat has no turn: it is the other notice.)
    assert automation["id"] in [call[0]["id"] for call in notices.not_launched_calls]
    assert all(call[1] is None for call in notices.not_launched_calls)
    assert env.rows("SELECT * FROM automation_not_started") == []
    # What it found is what the sweep may close, after the 6 h.
    await recovery.sweep(T0 + 2 * OBSERVE_LIMIT_MS)
    assert run_row(env, with_turn["id"])["error_code"] == "observeTimedOut"


async def test_a_run_with_its_note_already_written_is_completed(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    notices = Notices()
    runner = BotRunner(env.service, notices)
    _, run = dispatched_run(env, bot, target=NEW_CHAT)
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute(
            "INSERT INTO bot_automation_notes (run_id, session_id, note, created_at) VALUES (?, ?, ?, 1)",
            (run["id"], bot.chat_session_id, json.dumps({"outcome": "finished", "result": "Dois PRs parados."})),
        )
    await recovery_of(env, runner, notices).reconcile()
    final = run_row(env, run["id"])
    assert (final["status"], final["error"], final["output_snapshot"]) == ("completed", None, "Dois PRs parados.")
    assert notices.not_launched_calls == []


async def test_a_run_whose_note_says_it_could_not_finish_is_failed_not_completed(bot_env):
    """The note is written before the run is closed: a stop between the two must leave the run as it would have."""
    env = bot_env
    bot = await ready_bot(env)
    notices = Notices()
    runner = BotRunner(env.service, notices)
    _, run = dispatched_run(env, bot, target=NEW_CHAT)
    unfinished = texts.TURN_ENDED_UNFINISHED.format(outcome="interrupted")
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute(
            "INSERT INTO bot_automation_notes (run_id, session_id, note, created_at) VALUES (?, ?, ?, 1)",
            (run["id"], bot.chat_session_id, json.dumps({"outcome": "couldNotFinish", "result": unfinished})),
        )
    await recovery_of(env, runner, notices).reconcile()
    final = run_row(env, run["id"])
    assert (final["status"], final["error"], final["error_code"], final["output_snapshot"]) == (
        "dispatch_failed", unfinished, "turnEndedUnfinished", None,
    )
    assert notices.not_launched_calls == []  # it did start: no "Não começou"


async def test_a_turn_that_ended_and_was_settled_before_the_stop_is_not_a_run_that_did_not_start(bot_env):
    """The row of the turn goes once it is settled, maybe before the run is closed: the end of the turn is marked in
    the run when it is recorded, so a start that finds nothing of the turn does not say the run never began."""
    env = bot_env
    bot = await ready_bot(env)
    notices = Notices()
    _, run = await real_run(env, bot)
    chat = run["session_id"]
    add_turn(env, chat, run)
    assert run_row(env, run["id"])["turn_ended_at"] is None

    env.service._on_turn_result(chat, {})  # the turn ends: its end is recorded, then settled
    await env.service.settled()
    assert env.rows("SELECT * FROM bot_turns") == []  # nothing of the turn is left...
    assert run_row(env, run["id"])["turn_ended_at"] is not None  # ...but the run knows it ended

    runner = BotRunner(env.service, notices)  # the stop came before the runner closed the run
    await recovery_of(env, runner, notices).reconcile()
    final = run_row(env, run["id"])
    assert (final["status"], final["error"], final["error_code"]) == (
        "dispatch_failed", texts.STRANDED_BEFORE_RESULT, "strandedBeforeResult",
    )
    assert notices.not_launched_calls == []  # no "Não começou": it did begin


async def test_a_dispatching_run_whose_turn_ended_is_adopted_not_stranded_before_started(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    notices = Notices()
    runner = BotRunner(env.service, notices)
    run = run_of(env, make(env, bot, target=NEW_CHAT))
    with closing(env.conn()) as conn, db.transaction(conn):
        store.update_run(conn, run["id"], {"turn_ended_at": T0 + 5_000}, now=T0 + 5_000)
    await recovery_of(env, runner, notices).reconcile()
    final = run_row(env, run["id"])
    assert (final["status"], final["error_code"]) == ("dispatch_failed", "strandedBeforeResult")
    assert notices.not_launched_calls == []


async def test_reconcile_does_not_wait_for_the_queue_of_the_service(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    notices = Notices()
    runner = BotRunner(env.service, notices)
    _, run = dispatched_run(env, bot, target=NEW_CHAT)
    held = env.service.spawn(asyncio.sleep(3600))  # a send of the queue that takes as long as a turn
    try:
        async with asyncio.timeout(2):
            await recovery_of(env, runner, notices).reconcile()
    finally:
        held.cancel()
    assert run_row(env, run["id"])["error_code"] == "restartUnconfirmed"


async def test_reconcile_waits_for_the_deliveries_of_the_runner_and_leaves_alone_the_run_being_delivered(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    notices = Notices()
    runner = BotRunner(env.service, notices)
    _, run = dispatched_run(env, bot, target=NEW_CHAT)
    release = asyncio.Event()

    async def slow(*args, **kwargs):
        await release.wait()

    runner.deliver = slow  # type: ignore[method-assign]
    runner.on_run_turn_end(run["id"], "success", "Pronto.", False, message_ids=None)
    waiting = asyncio.create_task(recovery_of(env, runner, notices).reconcile())
    for _ in range(20):
        await asyncio.sleep(0)  # it gets to the wait for what the runner has in flight
    assert not waiting.done()
    release.set()
    await asyncio.wait_for(waiting, 2)
    # A delivery that is still on is not judged: the run is not failed under it.
    _, other = dispatched_run(env, bot, target=NEW_CHAT)
    runner._delivering.add(other["id"])
    await recovery_of(env, runner, notices).reconcile()
    assert run_row(env, other["id"])["status"] == "dispatched"


async def test_a_run_this_process_launched_while_reconcile_waits_is_not_stranded(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    notices = Notices()
    runner = BotRunner(env.service, notices)
    automation = make(env, bot, target=NEW_CHAT)
    _, delivering = dispatched_run(env, bot, target=NEW_CHAT)
    left = run_of(env, automation)  # the last process's: `dispatching` with no receipt
    release = asyncio.Event()

    async def slow(*args, **kwargs):
        await release.wait()

    runner.deliver = slow  # type: ignore[method-assign]
    runner.on_run_turn_end(delivering["id"], "success", "Pronto.", False, message_ids=None)
    waiting = asyncio.create_task(recovery_of(env, runner, notices).reconcile())
    for _ in range(20):
        await asyncio.sleep(0)  # reconcile is now waiting for the delivery
    assert not waiting.done()
    launched = run_of(env, automation)  # a Run now, launched by this process in these seconds
    release.set()
    await asyncio.wait_for(waiting, 2)
    assert run_row(env, launched["id"])["status"] == "dispatching"
    assert run_row(env, left["id"])["error_code"] == "strandedBeforeStarted"
    # The one run of this automation that was told about is the stranded one (the other call is the delivered run's).
    assert [call[0]["id"] for call in notices.not_launched_calls].count(automation["id"]) == 1


async def test_a_turn_that_ended_in_failure_is_not_delivered_as_a_result_after_a_restart(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    notices = Notices()
    automation, run = await real_run(env, bot)
    chat = run["session_id"]
    add_turn(env, chat, run, ended=True)

    async def failed_words(self, session_id):
        return {"text": "Erro de API: 529", "asked": False, "interrupted": True}

    monkeypatch.setattr(SessionManager, "read_final_words", failed_words)
    runner = await restart(env, notices, held=(chat,))
    await recovery_of(env, runner, notices).reconcile()
    await env.service.settled()
    final = run_row(env, run["id"])
    assert (final["status"], final["error_code"], final["output_snapshot"]) == ("dispatch_failed", "turnEndedUnfinished", None)
    assert final["error_params"] == {"outcome": "interrupted"}
    # The note says it did not finish, in the standard words: what the failed turn said is no result.
    [note] = note_rows(env)
    assert json.loads(note["note"])["outcome"] == "couldNotFinish"
    assert "Erro de API" not in note["note"]
    assert [call[:2] for call in notices.could_not_finish_calls] == [(bot.id, automation["id"])]


async def test_what_a_round_said_later_waiting_in_the_queue_is_no_receipt_of_the_prompt(bot_env):
    """A `followup` row of the queue is in the Home Chat and says nothing of where the prompt went."""
    env = bot_env
    bot = await ready_bot(env)
    notices = Notices()
    runner = BotRunner(env.service, notices, lambda: T0 + 10_000)
    run = run_of(env, make(env, bot, target=NEW_CHAT))
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute(
            "INSERT INTO bot_pending_sends (session_id, text, images, created_at, automation_run_id)"
            " VALUES (?, 'x', '[]', 1, ?)", (bot.chat_session_id, f"followup:m-1:{run['id']}"),
        )
    await recovery_of(env, runner, notices).reconcile()
    assert run_row(env, run["id"])["error_code"] == "strandedBeforeStarted"


async def test_a_note_of_later_turns_alone_is_not_the_end_of_the_run(bot_env):
    """What the round said or how it broke says nothing of the run's own prompt: it did not start."""
    env = bot_env
    bot = await ready_bot(env)
    automation, run = dispatched_run(env, bot)
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute(
            "INSERT INTO bot_automation_notes (run_id, session_id, note, created_at) VALUES (?, ?, ?, 1)",
            (run["id"], bot.chat_session_id, json.dumps({
                "runId": run["id"], "outcome": "couldNotFinish", "result": "caiu",
                "followups": ["a"], "followupsOnly": True,
            })),
        )
    notices = Notices()
    runner = await restart(env, notices)

    await recovery_of(env, runner, notices).reconcile()

    row = run_row(env, run["id"])
    assert (row["status"], row["error_code"]) == ("dispatch_failed", "restartUnconfirmed")
    assert [call[0]["id"] for call in notices.not_launched_calls] == [automation["id"]]


@pytest.mark.parametrize("own_first", [True, False])
@pytest.mark.parametrize("outcome", ["finished", "couldNotFinish"])
async def test_what_a_round_said_later_does_not_change_how_the_run_ended(bot_env, outcome, own_first):
    """The note of the run is written, the run not closed yet, and a later turn of its round fails: the run ends
    by what it said itself."""
    env = bot_env
    bot = await ready_bot(env)
    notices = Notices()
    runner = BotRunner(env.service, notices)
    automation, run = dispatched_run(env, bot, target={**NEW_CHAT, "letBotReact": False})
    writes = [
        {"outcome": outcome, "result": "Abri o PR."},
        {"outcome": "couldNotFinish", "result": "morreu", "followup": turns.followup_message_id("turn_later")},
    ]
    for each in writes if own_first else writes[::-1]:
        await runner._add_note(
            bot, automation, run, each["outcome"], each["result"], followup=each.get("followup")
        )
    runner = await restart(env, notices)

    await recovery_of(env, runner, notices).reconcile()

    final = run_row(env, run["id"])
    assert (final["status"], final["error"], final["output_snapshot"]) == (
        ("completed", None, "Abri o PR.") if outcome == "finished" else ("dispatch_failed", "Abri o PR.", None)
    )
    assert notices.not_launched_calls == []
