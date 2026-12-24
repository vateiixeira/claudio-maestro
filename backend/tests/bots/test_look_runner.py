"""The run of a Look around: the tick that arms a bot and launches the look that is due, "Olhar agora", the session
born hidden and marked before its prompt goes, the limit of 10 minutes with its two Stops, the end of the run (quiet
on success, a failure on any other), the failures in a row and what the start of the app does with a run it finds
open. Real conversations on a scripted fake agent, a fake clock and fake timers: nothing sleeps."""

import asyncio
import itertools
import time
from contextlib import closing

import pytest

from bots.test_rpc import side_chat
from bots.test_turn_context_items import item as make_item
from bots.test_turn_context_items import worker
from bots.test_turn_end import ready_bot, set_script  # noqa: F401
from claudio_maestro import db, sessions
from claudio_maestro.agent.base import AgentError
from claudio_maestro.agent.fake import (
    FailStep,
    PauseStep,
    init_message,
    result_message,
    scripted,
    text_turn,
)
from claudio_maestro.automations.bot_runs import NOTICE_EVENT, BotNotices
from claudio_maestro.bots import background, look_runner, look_texts, store, texts
from claudio_maestro.bots import routines_store as routines
from claudio_maestro.bots.errors import BotError

pytestmark = pytest.mark.anyio

WAIT = 5.0
HOUR = 60 * 60 * 1000
MINUTE = 60 * 1000
# A Monday, 07:00 UTC: the look of the 12:00 slot is the first one a bot armed now may make.
T0 = 1_797_231_600_000
NO_REPLY = "NO_REPLY"


@pytest.fixture(autouse=True)
def ticking_clock(monkeypatch):
    ticks = itertools.count(int(time.time()) + 1000)
    monkeypatch.setattr(sessions, "_now", lambda: next(ticks))


class Clock:
    def __init__(self, now: int = T0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, ms: int) -> int:
        self.now += ms
        return self.now


class Timer:
    def __init__(self, delay: float, callback) -> None:
        self.delay, self.callback, self.cancelled, self.fired = delay, callback, False, False

    def cancel(self) -> None:
        self.cancelled = True


class Timers:
    """`call_later` of the runner: nothing fires until the test says so."""

    def __init__(self) -> None:
        self.made: list[Timer] = []

    def call_later(self, delay: float, callback) -> Timer:
        timer = Timer(delay, callback)
        self.made.append(timer)
        return timer

    def live(self, delay: float) -> list[Timer]:
        return [t for t in self.made if t.delay == delay and not t.cancelled and not t.fired]

    def fire(self, delay: float) -> None:
        [timer] = self.live(delay)
        timer.fired = True
        timer.callback()


class Rig:
    def __init__(self, env, runner, clock, timers, ended, events) -> None:
        self.env, self.runner, self.clock, self.timers = env, runner, clock, timers
        self.ended, self.events = ended, events

    def runs(self, bot) -> list[dict]:
        with closing(self.env.conn()) as conn:
            return routines.background_runs(conn, bot.id, "look")

    def bot(self, bot):
        with closing(self.env.conn()) as conn:
            return store.get_bot(conn, bot.id)

    async def until(self, predicate) -> None:
        async with asyncio.timeout(WAIT):
            while not predicate():
                await asyncio.sleep(0.01)

    async def launched(self, bot, count: int = 1) -> dict:
        """The newest run of the bot, once `count` of them exist and the launch is over."""
        await self.until(lambda: len(self.runs(bot)) >= count)
        await self.runner.wait_launches()
        return self.runs(bot)[0]

    async def over(self, bot, count: int = 1) -> dict:
        """The newest run of the bot once it is closed."""
        await self.until(lambda: len(self.runs(bot)) >= count and self.runs(bot)[0]["ended_at"] is not None)
        return self.runs(bot)[0]

    async def settled(self, bot) -> None:
        """Everything a look that is let go does after its run is closed has been done: the failure told, the
        routine turned off, the conversation released (that is when the bot stops being the runner's)."""
        await self.until(lambda: not self.runner.is_running(bot.id))

    def failed_events(self) -> list[dict]:
        """The notices of a look that failed (`bots.automation_notice`, kind `lookFailed`)."""
        return [data for name, data in self.events if name == NOTICE_EVENT and data["kind"] == "lookFailed"]


@pytest.fixture
async def rig(bot_env):
    env = bot_env
    clock, timers, ended, events = Clock(), Timers(), [], []
    runner = look_runner.LookRunner(
        env.service, env.sessions, clock, "UTC", call_later=timers.call_later, notices=BotNotices(env.service, clock),
        on_look_end=lambda conn, bot_id, session_id, ok, now: ended.append((bot_id, session_id, ok, now)),
    )
    env.service.on_event = lambda name, data: events.append((name, data))
    forward = env.service.on_session_event

    def both(event: dict) -> None:
        forward(event)
        runner.on_session_event(event)

    env.service.on_session_event = both
    # A bot that is silent at its kickoff is sent it once more, and that send would take the script of a test:
    # only what comes after it is quiet.
    set_script(env, lambda content: text_turn("s", "Oi!" if texts.KICKOFF in str(content) else NO_REPLY))
    yield Rig(env, runner, clock, timers, ended, events)
    await runner.aclose()


async def daily_bot(rig, **config):
    """A bot whose first run is over, looking every day (so the day of the week never matters)."""
    bot = await ready_bot(rig.env)
    await rig.env.service.set_look_around(bot.id, {"weekdaysOnly": False, **config})
    return rig.bot(bot)


def bots_off(env) -> None:
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute(
            "INSERT INTO app_state (key, value) VALUES ('bots_settings', '{\"enabled\": false}')"
            " ON CONFLICT(key) DO UPDATE SET value = excluded.value"
        )


def session_row(env, session_id: str) -> dict:
    [row] = env.rows("SELECT * FROM sessions WHERE session_id = ?", session_id)
    return row


async def look_now(rig, bot) -> dict:
    await rig.runner.look_now(bot.id)
    return await rig.launched(bot)


# --- The schedule ------------------------------------------------------------------------------------------


async def test_tick_arms_then_runs_one_interval_later(rig):
    bot = await daily_bot(rig)
    assert bot.look_armed_at is None

    await rig.runner.tick(T0)
    await rig.runner.wait_launches()
    # The first tick arms and runs nothing.
    assert rig.bot(bot).look_armed_at == T0
    assert rig.runs(bot) == []

    # Four hours later the 11:00 mark has not got a slot of its own (the hours are 8, 12, 16, 20).
    rig.clock.now = T0 + 4 * HOUR
    await rig.runner.tick(rig.clock.now)
    await rig.runner.wait_launches()
    assert rig.runs(bot) == []

    rig.clock.now = T0 + 5 * HOUR + MINUTE  # 12:01
    await rig.runner.tick(rig.clock.now)
    run = await rig.launched(bot)
    assert (run["scheduled"], run["started_at"], run["kind"]) == (True, rig.clock.now, "look")
    # The same slot is not made twice.
    await rig.over(bot)
    await rig.runner.tick(rig.clock.now + MINUTE)
    await rig.runner.wait_launches()
    assert len(rig.runs(bot)) == 1


async def test_an_armed_bot_is_never_armed_again(rig):
    bot = await daily_bot(rig)
    await rig.runner.tick(T0)
    await rig.runner.tick(T0 + 2 * HOUR)
    assert rig.bot(bot).look_armed_at == T0


async def test_a_bot_with_no_conversation_with_a_turn_is_not_armed(rig):
    env = rig.env
    bot = await daily_bot(rig)
    # Every conversation of the bot is as it was born: no turn has touched it. The bookkeeping of the turn that
    # ended touches the row a few times more, from the event loop, so the plan is made right after the reset, with
    # nothing awaited in between (what the tick does with the plan is the same call, in a thread).
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("UPDATE sessions SET last_activity_at = created_at, first_prompt = NULL WHERE project_id = ?",
                     (bot.project_id,))
    assert rig.runner._plan(T0, frozenset()) == []
    assert rig.bot(bot).look_armed_at is None
    side_chat(env, bot, "Uma conversa")
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("UPDATE sessions SET last_activity_at = created_at + 5 WHERE project_id = ?", (bot.project_id,))
    await rig.runner.tick(T0)
    assert rig.bot(bot).look_armed_at == T0


async def test_one_failing_bot_does_not_stop_the_others(rig, monkeypatch):
    first = await daily_bot(rig)
    second = rig.bot(await ready_bot(rig.env, name="Bia"))
    await rig.env.service.set_look_around(second.id, {"weekdaysOnly": False})
    real = routines.arm_look
    calls: list[str] = []

    def arm(conn, bot_id, now):
        calls.append(bot_id)
        if bot_id == first.id:
            raise RuntimeError("quebrou")
        real(conn, bot_id, now)

    monkeypatch.setattr(routines, "arm_look", arm)
    await rig.runner.tick(T0)
    assert set(calls) == {first.id, second.id}
    assert rig.bot(second).look_armed_at == T0


# --- The session of a look ---------------------------------------------------------------------------------


async def test_look_session_hidden_and_marked_before_send(rig, monkeypatch):
    env = rig.env
    bot = await daily_bot(rig)
    seen: list[dict] = []
    real_send = env.sessions.send

    async def send(session_id, text, *args, **kwargs):
        seen.append({
            "row": session_row(env, session_id),
            "runs": [r for r in rig.runs(bot) if r["session_id"] == session_id],
            "kwargs": kwargs,
        })
        return await real_send(session_id, text, *args, **kwargs)

    monkeypatch.setattr(env.sessions, "send", send)
    run = await look_now(rig, bot)
    [before] = seen
    # Written with the row of the conversation, and the run recorded, both before the prompt went.
    assert (before["row"]["background"], before["row"]["title"], before["row"]["title_custom"]) == (
        "look", look_texts.LOOK_SESSION_TITLE, 1
    )
    assert before["row"]["project_id"] == bot.project_id
    assert [r["id"] for r in before["runs"]] == [run["id"]] and before["runs"][0]["ended_at"] is None
    assert before["kwargs"].get("carried") is False
    assert not any(chat["session_id"] == run["session_id"] for chat in env.sessions.list_sessions())


async def test_a_look_that_could_not_be_made_leaves_nothing(rig, monkeypatch):
    env = rig.env
    bot = await daily_bot(rig)
    monkeypatch.setattr(look_runner.chats, "create_background_session", lambda *a, **k: 1 / 0)
    await rig.runner.look_now(bot.id)
    await rig.runner.wait_launches()
    assert rig.runs(bot) == [] and env.rows("SELECT 1 FROM sessions WHERE background IS NOT NULL") == []
    # The bot is free again.
    await rig.settled(bot)


async def test_a_start_that_fails_tells_the_screens_so_that_they_stop_waiting(rig, monkeypatch):
    # No run is written, so nothing else would tell them: "Olhando…" would stay on the screen.
    told: list[int] = []
    rig.env.service.on_changed = lambda: told.append(1)
    bot = await daily_bot(rig)
    monkeypatch.setattr(look_runner.chats, "create_background_session", lambda *a, **k: 1 / 0)
    told.clear()
    await rig.runner.look_now(bot.id)
    await rig.runner.wait_launches()
    assert told
    assert not rig.runner.is_running(bot.id)


async def test_a_start_that_always_fails_is_logged_once(rig, monkeypatch, caplog):
    bot = await daily_bot(rig)
    real = look_runner.chats.create_background_session
    monkeypatch.setattr(look_runner.chats, "create_background_session", lambda *a, **k: 1 / 0)
    for _ in range(3):
        await rig.runner.look_now(bot.id)
        await rig.runner.wait_launches()
    logged = [r for r in caplog.records if "Falha ao começar o Look around" in r.getMessage()]
    assert len(logged) == 1
    # Another error is news; so is the same one after a start that worked.
    monkeypatch.setattr(look_runner.chats, "create_background_session", lambda *a, **k: {}["x"])
    await rig.runner.look_now(bot.id)
    await rig.runner.wait_launches()
    assert len([r for r in caplog.records if "Falha ao começar o Look around" in r.getMessage()]) == 2
    monkeypatch.setattr(look_runner.chats, "create_background_session", real)
    set_script(rig.env, lambda content: text_turn("s", NO_REPLY))
    await look_now(rig, bot)
    await rig.over(bot)
    await rig.until(lambda: not rig.runner.is_running(bot.id))
    monkeypatch.setattr(look_runner.chats, "create_background_session", lambda *a, **k: {}["x"])
    await rig.runner.look_now(bot.id)
    await rig.runner.wait_launches()
    assert len([r for r in caplog.records if "Falha ao começar o Look around" in r.getMessage()]) == 3


async def test_the_prompt_is_the_focus_and_the_history(rig):
    env = rig.env
    bot = await daily_bot(rig, focus="PRs esperando por mim")
    now = T0
    with closing(env.conn()) as conn, db.transaction(conn):
        for number, (status, title, at, resolved) in enumerate([
            ("open", "Revisar o PR 12", now - 2 * 24 * HOUR, None),
            ("open", "Velha demais", now - 4 * 24 * HOUR, None),
            ("started", "Corrigir o teste instável", now - 20 * 24 * HOUR, now - 5 * 24 * HOUR),
            ("started", "Começada há muito", now - 40 * 24 * HOUR, now - 20 * 24 * HOUR),
            ("replaced", "Substituída", now - HOUR, now - 10),
        ]):
            conn.execute(
                "INSERT INTO bot_suggestions (id, bot_id, run_session_id, key, title, why, ask, status, created_at,"
                " resolved_at) VALUES (?, ?, 'r', ?, ?, 'w', 'a', ?, ?, ?)",
                (f"s{number}", bot.id, f"k{number}", title, status, at, resolved),
            )
        for key, title, at in (("d1", "Atualizar dependências", now - 29 * 24 * HOUR),
                               ("d2", "Dispensada há muito", now - 31 * 24 * HOUR)):
            conn.execute("INSERT INTO bot_suggestion_dismissals (bot_id, key, title, at) VALUES (?, ?, ?, ?)",
                         (bot.id, key, title, at))
    rig.clock.now = now
    run = await look_now(rig, bot)
    [text] = await env.sent(run["session_id"])
    assert "Procure: PRs esperando por mim" in text
    assert "- Revisar o PR 12\n" in text and "Velha demais" not in text
    assert "- Corrigir o teste instável\n" in text and "Começada há muito" not in text
    assert "- Atualizar dependências\n" in text and "Dispensada há muito" not in text
    assert "Substituída" not in text


async def test_prompt_carries_idle_items(rig):
    env = rig.env
    bot = await daily_bot(rig)
    docs = side_chat(env, bot, "Docs")
    make_item(env, bot, "Redesenhar os ícones", "working")  # in the Home Chat
    make_item(env, bot, "Publicar docs", "working", chat=docs)
    make_item(env, bot, "Sem chat", "working", chat="chat-que-sumiu")
    make_item(env, bot, "Esperando", "waiting")  # not In progress: not idle
    run = await look_now(rig, bot)
    [text] = await env.sent(run["session_id"])
    head, _, _ = text.partition("\n\nLook around:")
    assert head == (
        look_texts.LOOK_IDLE_HEAD + "\n<<<\n"
        'Item 1 "Redesenhar os ícones" está In progress com nada rodando. Chat dono: "Home Chat".\n'
        'Item 2 "Publicar docs" está In progress com nada rodando. Chat dono: "Docs".\n'
        'Item 3 "Sem chat" está In progress com nada rodando. Chat dono: "Chat" (o chat registrado não existe mais).\n'
        ">>>"
    )


async def test_idle_items_leave_out_what_something_runs_for(rig):
    env = rig.env
    bot = await daily_bot(rig)
    worker(env, bot, "a")
    make_item(env, bot, "Com worker vivo", "working", links=[("dispatch", "d_a")])
    make_item(env, bot, "Adiado", "working", snoozed=True)
    make_item(env, bot, "Planejado", "planned")
    make_item(env, bot, "Parado", "working")
    with closing(env.conn()) as conn:
        idle = look_runner.idle_items(conn, bot, T0)
    assert [(i["number"], i["title"], i["home"], i["gone"]) for i in idle] == [(4, "Parado", True, False)]


# --- The end of a look -------------------------------------------------------------------------------------


async def test_success_is_quiet_and_replaces_suggestions(rig):
    env = rig.env
    bot = await daily_bot(rig)
    run = await look_now(rig, bot)
    done = await rig.over(bot)
    assert (done["error"], done["error_code"], done["alerted"]) == (None, None, False)
    assert done["ended_at"] == rig.clock.now
    # The callback of the Suggestions is told in the transaction that closes the run, and the failure channels
    # stay silent.
    assert rig.ended == [(bot.id, run["session_id"], True, rig.clock.now)]
    assert rig.failed_events() == []
    # The conversation is let go: nothing is left running for it.
    await rig.settled(bot)
    assert session_row(env, run["session_id"])["finished"] == 1


async def test_the_callback_of_the_suggestions_writes_in_the_same_transaction(rig):
    env = rig.env
    bot = await daily_bot(rig)

    def replace(conn, bot_id, session_id, ok, now):
        conn.execute("UPDATE bot_suggestions SET status = 'replaced' WHERE bot_id = ? AND status = 'open'"
                     " AND run_session_id != ?", (bot_id, session_id))

    rig.runner.on_look_end = replace
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute(
            "INSERT INTO bot_suggestions (id, bot_id, run_session_id, key, title, why, ask, status, created_at)"
            " VALUES ('s1', ?, 'antigo', 'k', 'T', 'w', 'a', 'open', 1)", (bot.id,))
    await look_now(rig, bot)
    await rig.over(bot)
    assert [r["status"] for r in env.rows("SELECT status FROM bot_suggestions")] == ["replaced"]


async def test_the_suggestions_end_the_look_unless_told_otherwise(rig):
    """By default a look that ends calls `suggestions.end_look`: a success replaces what older looks left open."""
    env = rig.env
    bot = await daily_bot(rig)
    assert look_runner.LookRunner(env.service, env.sessions, rig.clock, "UTC").on_look_end is (
        look_runner._end_suggestions)
    rig.runner.on_look_end = look_runner._end_suggestions
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute(
            "INSERT INTO bot_suggestions (id, bot_id, run_session_id, key, title, why, ask, status, created_at)"
            " VALUES ('s1', ?, 'antigo', 'k', 'T', 'w', 'a', 'open', ?)", (bot.id, rig.clock.now))
    await look_now(rig, bot)
    await rig.over(bot)
    assert [r["status"] for r in env.rows("SELECT status FROM bot_suggestions")] == ["replaced"]


async def test_a_callback_that_breaks_never_leaves_the_run_open(rig):
    bot = await daily_bot(rig)

    def broken(conn, bot_id, session_id, ok, now):
        conn.execute("UPDATE bot_suggestions SET nope = 1")

    rig.runner.on_look_end = broken
    await look_now(rig, bot)
    assert (await rig.over(bot))["error"] is None


async def test_a_failed_turn_is_unfinished_and_tells_the_owner(rig):
    env = rig.env
    bot = await daily_bot(rig)
    set_script(env, lambda content: [
        init_message("s"), result_message("s", is_error=True, subtype="error_during_execution", result="x"),
    ])
    run = await look_now(rig, bot)
    done = await rig.over(bot)
    assert (done["error_code"], done["error"], done["alerted"]) == (
        "lookUnfinished", look_texts.LOOK_FAILURES["lookUnfinished"], True
    )
    assert rig.ended == [(bot.id, run["session_id"], False, rig.clock.now)]
    await rig.settled(bot)  # the owner is told, then the conversation is let go
    assert rig.failed_events() == [{
        "id": f"bot-routine-failed:{bot.id}:look", "kind": "lookFailed", "botId": bot.id,
        "title": f"{bot.name} não conseguiu terminar", "body": look_texts.LOOK_FAILURES["lookUnfinished"],
        "sessionId": bot.chat_session_id,
    }]
    assert session_row(env, run["session_id"])["finished"] == 1


async def test_only_a_failed_turn_tells_the_owner(rig, monkeypatch):
    """A timeout and a look that could not start are failures all the same, and tell nobody."""
    env = rig.env
    bot = await daily_bot(rig)
    stops = spy_interrupts(env, monkeypatch)
    run, pause = await held_look(rig, bot)
    await rig.runner.tick(rig.clock.advance(10 * MINUTE))
    timed_out = await rig.over(bot)
    assert (timed_out["error_code"], timed_out["alerted"]) == ("lookTimedOut", False)
    await rig.until(lambda: stops)
    assert rig.failed_events() == []
    rig.timers.fire(look_runner.GIVE_UP_S)
    await rig.until(lambda: not rig.runner.is_running(bot.id))
    pause.release.set()

    env.factory.connect_error = AgentError("sem processo")
    await rig.runner.look_now(bot.id)
    could_not = await rig.over(bot, 2)
    assert (could_not["error_code"], could_not["alerted"]) == ("lookCouldNotStart", False)
    await rig.settled(bot)
    assert rig.failed_events() == []

    # The first failure of the turn is the one that tells, though it is the third of the streak.
    env.factory.connect_error = None
    done = await failing_look(rig, bot, 3)
    assert (done["error_code"], done["alerted"]) == ("lookUnfinished", True)
    assert [e["body"] for e in rig.failed_events()] == [look_texts.LOOK_FAILURES["lookUnfinished"]]
    # And the next turn failures are quiet.
    done = await failing_look(rig, bot, 4)
    assert done["alerted"] is False and len(rig.failed_events()) == 1


async def test_a_process_that_dies_is_unfinished(rig):
    env = rig.env
    bot = await daily_bot(rig)
    set_script(env, lambda content: [FailStep()])
    await look_now(rig, bot)
    done = await rig.over(bot)
    assert done["error_code"] == "lookUnfinished"


async def test_a_prompt_the_agent_never_took_could_not_start(rig):
    env = rig.env
    bot = await daily_bot(rig)
    env.factory.connect_error = AgentError("sem processo")
    await look_now(rig, bot)
    done = await rig.over(bot)
    assert (done["error_code"], done["error"]) == ("lookCouldNotStart", look_texts.LOOK_FAILURES["lookCouldNotStart"])
    await rig.settled(bot)


async def test_a_send_that_raises_could_not_start(rig, monkeypatch):
    env = rig.env
    bot = await daily_bot(rig)

    async def send(*args, **kwargs):
        raise RuntimeError("quebrou")

    monkeypatch.setattr(env.sessions, "send", send)
    await look_now(rig, bot)
    done = await rig.over(bot)
    assert done["error_code"] == "lookCouldNotStart"
    await rig.settled(bot)


# --- The limit ---------------------------------------------------------------------------------------------


def spy_interrupts(env, monkeypatch, *, real: bool = False) -> list[str]:
    calls: list[str] = []
    real_interrupt = env.sessions.interrupt_turn

    async def interrupt_turn(session_id: str) -> bool:
        calls.append(session_id)
        return await real_interrupt(session_id) if real else True

    monkeypatch.setattr(env.sessions, "interrupt_turn", interrupt_turn)
    return calls


async def held_look(rig, bot, *after):
    """A look whose turn does not end by itself (`after`: what it does once the pause is let go)."""
    pause = PauseStep()
    set_script(rig.env, scripted([init_message("s"), pause, *after]))
    run = await look_now(rig, bot)
    async with asyncio.timeout(WAIT):
        await pause.reached.wait()
    return run, pause


async def test_timeout_stops_and_records_timed_out(rig, monkeypatch):
    env = rig.env
    bot = await daily_bot(rig)
    stops = spy_interrupts(env, monkeypatch)
    run, pause = await held_look(rig, bot)
    # Ten minutes from the start the look is stopped, once. The timer of the limit is armed for them.
    assert rig.timers.live(look_runner.LIMIT_S)
    await rig.runner.tick(rig.clock.advance(10 * MINUTE - 1))
    assert stops == [] and rig.runs(bot)[0]["ended_at"] is None
    await rig.runner.tick(rig.clock.advance(1))
    await rig.until(lambda: stops == [run["session_id"]])
    done = await rig.over(bot)
    assert (done["error_code"], done["error"], done["alerted"]) == (
        "lookTimedOut", "A última ronda foi parada depois de 10 min.", False
    )
    assert rig.failed_events() == []  # only a turn that failed tells the owner
    # The turn has not ended: the bot is still looking, and its conversation is kept until it does.
    assert rig.runner.is_running(bot.id)
    assert session_row(env, run["session_id"])["finished"] == 0
    # Ten seconds later the Stop is asked again, only once.
    rig.timers.fire(look_runner.STOP_GRACE_S)
    await rig.until(lambda: len(stops) == 2)
    assert rig.timers.live(look_runner.STOP_GRACE_S) == []
    # Past the end of the wait the conversation is let go all the same.
    rig.timers.fire(look_runner.GIVE_UP_S)
    await rig.until(lambda: not rig.runner.is_running(bot.id))
    assert session_row(env, run["session_id"])["finished"] == 1
    assert [call[2] for call in rig.ended] == [False]
    pause.release.set()


async def test_the_timer_of_the_limit_stops_the_look_too(rig, monkeypatch):
    env = rig.env
    bot = await daily_bot(rig)
    stops = spy_interrupts(env, monkeypatch)
    run, pause = await held_look(rig, bot)
    rig.clock.advance(10 * MINUTE)
    rig.timers.fire(look_runner.LIMIT_S)
    await rig.until(lambda: stops == [run["session_id"]])
    assert (await rig.over(bot))["error_code"] == "lookTimedOut"
    # The tick finds it already timed out and stops nothing more.
    await rig.runner.tick(rig.clock.advance(MINUTE))
    assert stops == [run["session_id"]]
    pause.release.set()


async def test_a_stopped_look_whose_turn_ends_is_let_go(rig, monkeypatch):
    env = rig.env
    bot = await daily_bot(rig)
    run, pause = await held_look(rig, bot, result_message("s", is_error=True))
    spy_interrupts(env, monkeypatch, real=True)
    await rig.runner.tick(rig.clock.advance(10 * MINUTE))
    done = await rig.over(bot)
    assert done["error_code"] == "lookTimedOut"
    # The turn ends, by the Stop or by itself: the pause is let go too, as a Stop that finds the turn not yet
    # listening leaves it to run on, and the second Stop of the limit is a timer these tests do not fire. Either way
    # it ends with a result, as a real one does.
    pause.release.set()
    await rig.settled(bot)
    assert session_row(env, run["session_id"])["finished"] == 1
    # The end of its turn did not make a second failure of it.
    assert len(rig.runs(bot)) == 1 and len(rig.ended) == 1
    assert rig.timers.live(look_runner.STOP_GRACE_S) == [] and rig.timers.live(look_runner.GIVE_UP_S) == []


async def test_a_look_that_ends_in_time_cancels_its_limit(rig):
    bot = await daily_bot(rig)
    await look_now(rig, bot)
    await rig.over(bot)
    assert rig.timers.live(look_runner.LIMIT_S) == []


# --- The failures in a row -----------------------------------------------------------------------------------


def fail_before(rig, bot, count: int, *, since: int = 0) -> None:
    """`count` looks that failed, the oldest first, as the schedule would have left them."""
    with closing(rig.env.conn()) as conn, db.transaction(conn):
        for number in range(count):
            run_id = routines.begin_background_run(
                conn, bot.id, "look", f"old-{since}-{number}", scheduled=True, now=since + number
            )
            routines.end_background_run(
                conn, run_id, now=since + number, error="falhou", error_code="lookUnfinished", alerted=number == 0
            )


async def failing_look(rig, bot, count: int = 1) -> dict:
    set_script(rig.env, lambda content: [init_message("s"), result_message("s", is_error=True)])
    await rig.runner.look_now(bot.id)
    done = await rig.over(bot, count)
    await rig.settled(bot)
    return done


async def test_only_the_first_failure_tells_and_the_second_to_the_ninth_are_quiet(rig):
    bot = await daily_bot(rig)
    fail_before(rig, bot, 1)
    done = await failing_look(rig, bot, 2)
    assert done["alerted"] is False and rig.failed_events() == []
    assert routines.look_config(rig.bot(bot))["on"] is True


async def test_tenth_failure_turns_off_with_home_chat_note(rig, monkeypatch):
    env = rig.env
    bot = await daily_bot(rig)
    notes: list[tuple[str, str]] = []
    monkeypatch.setattr(env.service, "note_in_chat", lambda session_id, text: notes.append((session_id, text)))
    fail_before(rig, bot, 9)
    done = await failing_look(rig, bot, 10)
    assert done["alerted"] is True
    assert routines.look_config(rig.bot(bot))["on"] is False
    await rig.until(lambda: notes)
    assert notes == [(bot.chat_session_id, look_texts.LOOK_TURNED_OFF.format(count=10))]
    assert [e["body"] for e in rig.failed_events()] == [look_texts.LOOK_FAILURES["lookUnfinished"]]
    # Off, it never looks again: not on the schedule, and not when asked.
    rig.clock.now = T0 + 30 * HOUR
    await rig.runner.tick(rig.clock.now)
    await rig.runner.wait_launches()
    assert len(rig.runs(bot)) == 10
    with pytest.raises(BotError) as refused:
        await rig.runner.look_now(bot.id)
    assert refused.value.code == "look_now_off"


async def test_the_tenth_failure_turns_off_whatever_it_was(rig, monkeypatch):
    env = rig.env
    bot = await daily_bot(rig)
    notes: list[tuple[str, str]] = []
    monkeypatch.setattr(env.service, "note_in_chat", lambda session_id, text: notes.append((session_id, text)))
    fail_before(rig, bot, 9)
    env.factory.connect_error = AgentError("sem processo")
    await rig.runner.look_now(bot.id)
    done = await rig.over(bot, 10)
    assert (done["error_code"], done["alerted"]) == ("lookCouldNotStart", False)
    await rig.until(lambda: notes)
    assert routines.look_config(rig.bot(bot))["on"] is False
    assert notes[0][1] == look_texts.LOOK_TURNED_OFF.format(count=10)


async def test_a_success_ends_the_streak(rig):
    bot = await daily_bot(rig)
    fail_before(rig, bot, 9)
    with closing(rig.env.conn()) as conn, db.transaction(conn):
        run_id = routines.begin_background_run(conn, bot.id, "look", "good", scheduled=True, now=100)
        routines.end_background_run(conn, run_id, now=101)
    # The success is newer than the nine failures: they count for nothing, and this one is the first of a new streak.
    done = await failing_look(rig, bot, 11)
    assert done["alerted"] is True  # the first failure of a new streak
    assert routines.look_config(rig.bot(bot))["on"] is True


async def test_failures_before_turning_it_back_on_do_not_count(rig):
    env = rig.env
    bot = await daily_bot(rig)
    fail_before(rig, bot, 9)
    # The person turned it off and back on after those nine failures.
    await env.service.set_look_around(bot.id, {"on": False})
    await env.service.set_look_around(bot.id, {"on": True})
    since = routines.look_config(rig.bot(bot))["since"]
    assert since > 0
    rig.clock.now = since + 1
    done = await failing_look(rig, bot, 10)
    assert done["alerted"] is True
    assert routines.look_config(rig.bot(bot))["on"] is True


async def test_a_run_the_start_closed_is_tolerated_by_its_finish(rig):
    bot = await daily_bot(rig)
    run, pause = await held_look(rig, bot)
    # A new process found the run open and closed it as interrupted, stopping its conversation.
    await background.close_abandoned(rig.env.service, rig.clock.now + 5)
    interrupted = (await rig.over(bot))
    assert (interrupted["error_code"], interrupted["alerted"]) == ("lookInterrupted", False)
    assert interrupted["ended_at"] == rig.clock.now + 5
    await rig.until(lambda: not rig.runner.is_running(bot.id))
    # The end of the turn of the old process found the run closed: nothing was written again, nobody was told.
    assert rig.runs(bot)[0] == interrupted and len(rig.runs(bot)) == 1
    assert rig.ended == [] and rig.failed_events() == []
    pause.release.set()


# --- Olhar agora -------------------------------------------------------------------------------------------


async def test_look_now_arms_and_runs_unscheduled(rig):
    bot = await daily_bot(rig)
    run = await look_now(rig, bot)
    assert run["scheduled"] is False
    assert rig.bot(bot).look_armed_at == run["started_at"] == rig.clock.now


async def test_look_now_refusals_in_order(rig):
    env = rig.env
    bot = await daily_bot(rig)

    async def refusal(bot_id: str) -> tuple[str, str]:
        with pytest.raises(BotError) as refused:
            await rig.runner.look_now(bot_id)
        return refused.value.code, refused.value.message

    assert await refusal("bot_que_nao_existe") == ("look_now_not_found", look_texts.LOOK_NOW_REFUSALS["look_now_not_found"])

    # Off wins over paused, paused over running.
    await env.service.set_paused(bot.id, True)
    await env.service.set_look_around(bot.id, {"on": False})
    assert await refusal(bot.id) == ("look_now_off", look_texts.LOOK_NOW_REFUSALS["look_now_off"])
    await env.service.set_look_around(bot.id, {"on": True})
    assert await refusal(bot.id) == ("look_now_paused", look_texts.LOOK_NOW_REFUSALS["look_now_paused"])
    await env.service.set_paused(bot.id, False)

    run, pause = await held_look(rig, bot)
    assert await refusal(bot.id) == ("look_now_running", look_texts.LOOK_NOW_REFUSALS["look_now_running"])
    await env.service.set_paused(bot.id, True)
    assert (await refusal(bot.id))[0] == "look_now_paused"
    # A refusal arms nothing and starts nothing.
    assert len(rig.runs(bot)) == 1
    pause.release.set()


async def test_look_now_is_refused_while_the_runner_closes(rig):
    bot = await daily_bot(rig)
    await rig.runner.aclose()
    with pytest.raises(BotError) as refused:
        await rig.runner.look_now(bot.id)
    assert refused.value.code == "look_now_closing"
    assert rig.runs(bot) == []


async def test_look_now_with_the_bots_off_is_the_refusal_of_the_bots(rig):
    env = rig.env
    bot = await daily_bot(rig)
    bots_off(env)
    with pytest.raises(BotError) as refused:
        await rig.runner.look_now(bot.id)
    assert refused.value.code == "bots_disabled"


async def test_one_look_per_bot(rig):
    env = rig.env
    bot = await daily_bot(rig)
    run, pause = await held_look(rig, bot)
    # Not asked for twice, and not by the schedule either.
    await rig.runner.tick(T0)
    rig.clock.now = T0 + 5 * HOUR + MINUTE
    await rig.runner.tick(rig.clock.now)
    await rig.runner.wait_launches()
    assert [r["session_id"] for r in rig.runs(bot)] == [run["session_id"]]
    assert len(env.rows("SELECT 1 FROM sessions WHERE background = 'look'")) == 1
    pause.release.set()


async def test_two_asks_at_once_make_one_look(rig):
    bot = await daily_bot(rig)
    set_script(rig.env, scripted([init_message("s"), PauseStep()]))
    results = await asyncio.gather(rig.runner.look_now(bot.id), rig.runner.look_now(bot.id), return_exceptions=True)
    assert sorted(type(r).__name__ for r in results) == ["BotError", "NoneType"]
    await rig.launched(bot)
    assert len(rig.runs(bot)) == 1


async def test_paused_bot_never_looks(rig):
    env = rig.env
    bot = await daily_bot(rig)
    await rig.runner.tick(T0)
    await env.service.set_paused(bot.id, True)
    rig.clock.now = T0 + 5 * HOUR + MINUTE
    await rig.runner.tick(rig.clock.now)
    await rig.runner.wait_launches()
    assert rig.runs(bot) == []
    # Turned back on, the slot of today is still owed.
    await env.service.set_paused(bot.id, False)
    await rig.runner.tick(rig.clock.now)
    assert (await rig.launched(bot))["scheduled"] is True


async def test_a_bot_with_the_look_off_never_looks(rig):
    env = rig.env
    bot = await daily_bot(rig, on=False)
    await rig.runner.tick(T0)
    rig.clock.now = T0 + 5 * HOUR + MINUTE
    await rig.runner.tick(rig.clock.now)
    await rig.runner.wait_launches()
    assert rig.runs(bot) == [] and rig.bot(bot).look_armed_at is None
    assert env.rows("SELECT 1 FROM sessions WHERE background IS NOT NULL") == []


async def test_bots_off_never_look(rig):
    env = rig.env
    bot = await daily_bot(rig)
    await rig.runner.tick(T0)
    bots_off(env)
    rig.clock.now = T0 + 5 * HOUR + MINUTE
    await rig.runner.tick(rig.clock.now)
    await rig.runner.wait_launches()
    assert rig.runs(bot) == []


async def test_ticks_do_not_overlap(rig, monkeypatch):
    bot = await daily_bot(rig)
    entered: list[int] = []
    real = look_runner.LookRunner._plan

    def plan(self, now, running):
        entered.append(now)
        return real(self, now, running)

    monkeypatch.setattr(look_runner.LookRunner, "_plan", plan)
    first = asyncio.create_task(rig.runner.tick(T0))
    await asyncio.sleep(0)
    await rig.runner.tick(T0)  # while the first is still in: nothing
    await first
    assert entered == [T0]
    assert rig.bot(bot).look_armed_at == T0
