"""The runs of the memory tidy-up: the tick that launches the night a bot owes, "Arrumar agora", the session born hidden
and marked before its prompt goes, the draft checked and written, the end of the run (what moves and what does not),
the failures in a row, the limit and what the start of the app does with a run it finds open. Real conversations on
a scripted fake agent, a fake clock and fake timers: nothing sleeps. The chats are a stand-in (the reading of the
transcripts is `test_tidy_reads.py`)."""

import asyncio
import itertools
import time
from contextlib import closing

import pytest

from bots.test_tidy_draft import (
    EXAMPLE_INDEX,
    EXAMPLE_MEMORY,
    EXAMPLE_TOPIC,
    THURSDAYS,
    example_draft,
    reply,
)
from bots.test_turn_end import ready_bot, set_script  # noqa: F401
from claudio_maestro import db, sessions
from claudio_maestro.agent.base import AgentError
from claudio_maestro.agent.fake import (
    PauseStep,
    init_message,
    result_message,
    scripted,
    text_turn,
)
from claudio_maestro.automations.bot_runs import NOTICE_EVENT, BotNotices
from claudio_maestro.bots import (
    background,
    memory,
    store,
    tidy_draft,
    tidy_runner,
    tidy_slots,
    tidy_texts,
)
from claudio_maestro.bots import routines_store as routines
from claudio_maestro.bots.errors import BotError

pytestmark = pytest.mark.anyio

WAIT = 5.0
HOUR = 60 * 60 * 1000
MINUTE = 60 * 1000
# A Monday, 07:00 UTC: tonight's window of the night that began at 03:00 (the offset of a bot is inside the hour).
T0 = 1_797_231_600_000
DAY = "2026-12-14"
GOOD_REPLY = reply(EXAMPLE_INDEX, {"release": EXAMPLE_TOPIC}, [THURSDAYS])
CHATS = '## Chat "Release"\nDono: o release sai às sextas'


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
    def __init__(self, env, runner, clock, timers, events, notes) -> None:
        self.env, self.runner, self.clock, self.timers = env, runner, clock, timers
        self.events, self.notes = events, notes
        self.chats: tuple[str, int] | Exception = (CHATS, 1)
        self.reads: list[tuple[str, int, int]] = []  # (bot id, since, read_at)
        self.pauses: list[PauseStep] = []
        self.on_read = None  # called when the chats are read

    async def tick(self, now: int | None = None) -> None:
        """The tick of the scheduler at `now` (the clock of the runner goes with it)."""
        if now is not None:
            self.clock.now = now
        await self.runner.tick(self.clock.now)

    def runs(self, bot) -> list[dict]:
        with closing(self.env.conn()) as conn:
            return routines.background_runs(conn, bot.id, "tidy")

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
        """Everything a run that is let go does after it is closed has been done (the bot stops being the runner's)."""
        await self.until(lambda: not self.runner.is_running(bot.id))

    def failed_events(self) -> list[dict]:
        """The notices of a tidy-up that failed (`bots.automation_notice`, kind `tidyUpFailed`)."""
        return [data for name, data in self.events if name == NOTICE_EVENT and data["kind"] == "tidyUpFailed"]

    def memory(self, bot) -> str:
        return (self.env.service.home_of(bot) / "MEMORY.md").read_text(encoding="utf-8")

    def set_memory(self, bot, text: str = EXAMPLE_MEMORY) -> None:
        (self.env.service.home_of(bot) / "MEMORY.md").write_text(text, encoding="utf-8")
        with closing(self.env.conn()) as conn:
            conn.execute("UPDATE bots SET memory_snapshot = ? WHERE id = ?", (text, bot.id))

    def hold_turns(self, text: str = GOOD_REPLY) -> None:
        """The turns of the runs wait for the test: each gets a pause of its own, in `pauses`, and answers `text`
        once it is released."""

        def script(content):
            pause = PauseStep()
            self.pauses.append(pause)
            return [init_message("s"), pause, *text_turn("s", text)[1:]]

        set_script(self.env, script)

    async def paused(self, count: int = 1) -> None:
        await self.until(lambda: len(self.pauses) >= count and all(p.reached.is_set() for p in self.pauses[:count]))

    def answer(self, text: str = GOOD_REPLY) -> None:
        set_script(self.env, lambda content: text_turn("s", text))


@pytest.fixture
async def rig(bot_env, monkeypatch):
    env = bot_env
    clock, timers, events, notes = Clock(), Timers(), [], []
    runner = tidy_runner.TidyRunner(
        env.service, env.sessions, tidy_slots.TidySlots(), clock, "UTC", call_later=timers.call_later,
        notices=BotNotices(env.service, clock),
    )
    result = Rig(env, runner, clock, timers, events, notes)
    env.service.on_event = lambda name, data: events.append((name, data))
    forward = env.service.on_session_event

    def both(event: dict) -> None:
        forward(event)
        runner.on_session_event(event)

    env.service.on_session_event = both

    def read_chats(conn, sessions_, bot, since_ms, now):
        result.reads.append((bot.id, since_ms, now))
        if result.on_read is not None:
            result.on_read()
        if isinstance(result.chats, Exception):
            raise result.chats
        return result.chats

    monkeypatch.setattr(tidy_runner.tidy_reads, "chats_text", read_chats)
    monkeypatch.setattr(env.sessions, "add_automation_card", lambda *args: notes.append(args) or True)
    result.answer()
    yield result
    for pause in result.pauses:  # a test that failed with a turn held must not hang the teardown
        pause.release.set()
    await runner.aclose()


async def tidy_bot(rig, name: str = "Ada", **config):
    """A bot whose first run is over, with the tidy-up on since the beginning of time and the memory of the example."""
    bot = await ready_bot(rig.env, name=name)
    with closing(rig.env.conn()) as conn, db.transaction(conn):
        routines.patch_tidy(conn, bot.id, {"on": True, **config}, 0)
        conn.execute(
            "UPDATE bots SET tidy_up = json_set(tidy_up, '$.since', 0) WHERE id = ?", (bot.id,)
        )
    rig.set_memory(bot)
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


async def tick(rig, bot, *, at: int | None = None) -> dict:
    """A tick, and the run it launched."""
    await rig.tick(at)
    return await rig.launched(bot)


async def tidy_now(rig, bot) -> dict:
    await rig.runner.tidy_now(bot.id)
    return await rig.launched(bot)


# --- The schedule ------------------------------------------------------------------------------------------


async def test_scheduled_night_runs_once(rig):
    bot = await tidy_bot(rig)
    run = await tick(rig, bot)
    assert (run["scheduled"], run["started_at"], run["kind"]) == (True, T0, "tidy")
    done = await rig.over(bot)
    assert (done["error"], done["error_code"], done["alerted"]) == (None, None, False)
    await rig.settled(bot)
    # The same night is not made twice, not by the next minute and not by the next hour.
    await rig.tick(T0 + MINUTE)
    await rig.tick(T0 + HOUR)
    await rig.runner.wait_launches()
    assert len(rig.runs(bot)) == 1
    # The next night is owed again.
    rig.set_memory(bot)
    await rig.tick(T0 + 24 * HOUR)
    await rig.launched(bot, 2)
    assert len(rig.runs(bot)) == 2


async def test_before_the_hour_of_the_bot_nothing_runs(rig):
    bot = await tidy_bot(rig)
    # 03:00 sharp is before the offset of every bot but the one whose offset is zero.
    await rig.tick(T0 - 4 * HOUR + 1)
    await rig.runner.wait_launches()
    assert rig.runs(bot) == [] and rig.reads == []


async def test_night_without_chats_is_checked_without_session(rig):
    env = rig.env
    bot = await tidy_bot(rig)
    rig.chats = ("", 0)
    await rig.tick(T0)
    await rig.until(lambda: rig.bot(bot).tidy_checked_at == T0)
    await rig.settled(bot)
    assert rig.runs(bot) == [] and env.rows("SELECT 1 FROM sessions WHERE background IS NOT NULL") == []
    # The night is given: it is not looked at again, with chats or without.
    rig.chats = (CHATS, 1)
    await rig.tick(T0 + MINUTE)
    await rig.runner.wait_launches()
    assert rig.runs(bot) == []
    # Where the next reading starts is kept: nothing moved the watermark.
    state = rig.bot(bot)
    assert state.tidy_through is None and state.tidy_first_from == T0 - 24 * HOUR


async def chat_turn_held(rig, bot) -> PauseStep:
    """A chat of the bot in the middle of a turn."""
    pause = PauseStep()
    set_script(rig.env, scripted([init_message("s"), pause, *text_turn("s", "ok")[1:]]))
    await rig.env.sessions.send(bot.chat_session_id, "trabalhe")
    async with asyncio.timeout(WAIT):
        await pause.reached.wait()
    return pause


async def test_busy_bot_waits(rig):
    env = rig.env
    bot = await tidy_bot(rig)
    pause = await chat_turn_held(rig, bot)
    # A chat of the bot is in the middle of a turn: the night waits for it, and reads nothing.
    await rig.tick(T0)
    await rig.runner.wait_launches()
    assert rig.runs(bot) == [] and rig.reads == []
    pause.release.set()
    await rig.until(lambda: not env.rows("SELECT 1 FROM sessions WHERE turn_open = 1"))
    rig.answer()
    await tick(rig, bot, at=T0 + MINUTE)


async def test_a_chat_left_open_by_a_restart_does_not_hold_the_night(rig):
    env = rig.env
    bot = await tidy_bot(rig)
    # A chat the app found in the middle of a turn ("Interrompida"): the row says `turn_open`, but nothing is going.
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("UPDATE sessions SET turn_open = 1 WHERE session_id = ?", (bot.chat_session_id,))
    assert env.sessions.turn_live(bot.chat_session_id) is False  # the real one: the row says it, nothing is going
    real_turn_live = env.sessions.turn_live
    for facts in (None, {"state": "closed", "turn_open": True}, {"state": "error", "turn_open": True}):
        monkeypatch_facts(env, facts)
        assert (await rig.runner.view(bot.id))["running"] is False
        await rig.runner.tidy_now(bot.id)  # not `tidy_now_busy`
        await rig.launched(bot)
        await rig.over(bot)
        await rig.settled(bot)
        with closing(env.conn()) as conn, db.transaction(conn):
            conn.execute("DELETE FROM bot_background_runs WHERE bot_id = ?", (bot.id,))
    env.sessions.turn_live = real_turn_live
    await tick(rig, bot, at=T0 + MINUTE)  # and the night runs


def monkeypatch_facts(env, facts):
    """What the sessions say of a turn: None (not in memory), or the state of one that is held."""
    env.sessions.turn_live = lambda session_id: bool(
        facts and facts["turn_open"] and facts["state"] not in ("closed", "error")
    )


async def test_a_chat_with_a_live_turn_holds_the_night_and_tidy_now(rig):
    env = rig.env
    bot = await tidy_bot(rig)
    monkeypatch_facts(env, {"state": "running", "turn_open": True})
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("UPDATE sessions SET turn_open = 1 WHERE session_id = ?", (bot.chat_session_id,))
    await rig.tick(T0)
    await rig.runner.wait_launches()
    assert rig.runs(bot) == [] and rig.reads == []
    with pytest.raises(BotError) as refused:
        await rig.runner.tidy_now(bot.id)
    assert refused.value.code == "tidy_now_busy"


async def test_paused_off_and_disabled_bots_never_tidy(rig):
    env = rig.env
    paused = await tidy_bot(rig, "Ada")
    off = await tidy_bot(rig, "Bia", on=False)
    third = await tidy_bot(rig, "Cai")
    await env.service.set_paused(paused.id, True)
    bots_off(env)
    await rig.tick(T0)
    await rig.runner.wait_launches()
    assert rig.runs(paused) == [] and rig.runs(off) == [] and rig.runs(third) == [] and rig.reads == []


async def test_two_at_a_time_tidy_now_first(rig):
    bots = [await tidy_bot(rig, name) for name in ("Ada", "Bia", "Cai")]
    off = await tidy_bot(rig, "Dan", on=False)
    rig.hold_turns()
    # Three bots owe the night, and two slots: two runs go, one waits.
    await rig.tick(T0)
    await rig.until(lambda: len(rig.pauses) == 2 and sum(bool(rig.runs(b)) for b in bots) == 2)
    [waiter] = [b for b in bots if not rig.runs(b)]
    await rig.until(lambda: rig.runner.slots.waiting(waiter.id))
    await rig.paused(2)
    assert len(rig.pauses) == 2
    # One asked for goes ahead of the scheduled one that waits, though it came later.
    await rig.runner.tidy_now(off.id)
    await rig.until(lambda: rig.runner.slots.waiting_now(off.id))
    assert rig.runs(off) == [] and rig.runs(waiter) == []
    rig.pauses[0].release.set()
    await rig.until(lambda: rig.runs(off))
    assert rig.runs(waiter) == [] and rig.runner.slots.waiting(waiter.id)
    for pause in rig.pauses:
        pause.release.set()
    await rig.until(lambda: rig.runs(waiter))


async def test_tidy_now_promotes_a_scheduled_run_waiting_for_a_slot(rig):
    bots = [await tidy_bot(rig, name) for name in ("Ada", "Bia", "Cai", "Dan")]
    rig.hold_turns()
    await rig.tick(T0)
    await rig.until(lambda: len(rig.pauses) == 2 and sum(bool(rig.runs(b)) for b in bots) == 2)
    first, second = [b for b in bots if not rig.runs(b)]
    await rig.until(lambda: rig.runner.slots.waiting(first.id) and rig.runner.slots.waiting(second.id))
    assert (await rig.runner.view(second.id))["running"] is False
    # `second` is turned into the run the person asked for: it is first in the line, and the screen sees it running.
    await rig.runner.tidy_now(second.id)
    assert rig.runner.slots.waiting_now(second.id)
    assert (await rig.runner.view(second.id))["running"] is True
    await rig.paused(2)
    rig.pauses[0].release.set()
    await rig.until(lambda: rig.runs(second))
    [run] = rig.runs(second)
    assert run["scheduled"] is False and rig.runs(first) == []
    for pause in rig.pauses:
        pause.release.set()


# --- The session of a run ----------------------------------------------------------------------------------


async def test_reply_only_session_marked_and_hidden(rig, monkeypatch):
    env = rig.env
    bot = await tidy_bot(rig)
    seen: list[dict] = []
    real_send = env.sessions.send

    async def send(session_id, text, *args, **kwargs):
        seen.append({
            "row": session_row(env, session_id),
            "runs": [r for r in rig.runs(bot) if r["session_id"] == session_id],
            "text": text,
            "kwargs": kwargs,
        })
        return await real_send(session_id, text, *args, **kwargs)

    monkeypatch.setattr(env.sessions, "send", send)
    run = await tick(rig, bot)
    [before] = seen
    # Written with the row of the conversation, and the run recorded, both before the prompt went.
    assert (before["row"]["background"], before["row"]["title"], before["row"]["title_custom"]) == (
        "tidy", tidy_texts.TIDY_SESSION_TITLE, 1
    )
    assert before["row"]["project_id"] == bot.project_id
    assert [r["id"] for r in before["runs"]] == [run["id"]] and before["runs"][0]["ended_at"] is None
    assert before["kwargs"].get("carried") is False
    assert not any(chat["session_id"] == run["session_id"] for chat in env.sessions.list_sessions())
    # The prompt is the one of the module: today, the memory as it was, and the chats it read.
    assert before["text"].startswith(tidy_texts.TIDY_PROMPT_OPENING)
    assert f"- {DAY} Passos de release e lições: memory/release.md" in before["text"]
    assert STEP_LINE in before["text"] and CHATS in before["text"]
    assert run["scheduled"] is True


STEP_LINE = "- 2026-10-01 Passo 1 do release: rodar o check.sh"


async def test_chats_are_read_from_a_day_back_the_first_time_and_from_through_after(rig):
    bot = await tidy_bot(rig)
    await tick(rig, bot)
    await rig.over(bot)
    await rig.settled(bot)
    assert rig.reads == [(bot.id, T0 - 24 * HOUR, T0)]
    # The first run applied: the next one reads from where this one read.
    rig.set_memory(bot)
    await rig.tick(T0 + 24 * HOUR)
    await rig.launched(bot, 2)
    assert rig.reads[-1][1:] == (T0, T0 + 24 * HOUR)


async def test_unreadable_chats_of_a_night_try_again_and_of_now_fail(rig):
    bot = await tidy_bot(rig)
    rig.chats = RuntimeError("sem banco")
    await rig.tick(T0)
    await rig.runner.wait_launches()
    await rig.settled(bot)
    # A scheduled run leaves no trace, and is tried again by the next tick.
    assert rig.runs(bot) == [] and rig.bot(bot).tidy_checked_at is None
    rig.chats = (CHATS, 1)
    await tick(rig, bot, at=T0 + MINUTE)
    await rig.over(bot)
    await rig.settled(bot)
    rig.set_memory(bot)
    # Asked for, it says why it did not run.
    rig.chats = RuntimeError("sem banco")
    await rig.runner.tidy_now(bot.id)
    failed = await rig.over(bot, 2)
    assert (failed["error_code"], failed["error"], failed["scheduled"]) == (
        "tidyUpUnreadChats", tidy_texts.TIDY_FAILURES["tidyUpUnreadChats"], False
    )
    await rig.settled(bot)
    assert rig.bot(bot).tidy_through == T0 + MINUTE  # nothing moved


@pytest.mark.parametrize("asked", [False, True])
async def test_a_read_that_never_returns_times_out_and_frees_the_slot(rig, asked):
    import threading

    bot = await tidy_bot(rig)
    stuck = threading.Event()
    rig.on_read = lambda: stuck.wait(30)
    try:
        if asked:
            await rig.runner.tidy_now(bot.id)
        else:
            await rig.tick(T0)
        await rig.until(lambda: rig.reads)  # the read began and does not come back
        assert rig.runner.is_running(bot.id) and rig.runs(bot) == []
        rig.timers.fire(tidy_runner.LIMIT_S)
        failed = await rig.over(bot)
        await rig.settled(bot)  # the slot and the place are given back
        assert (failed["error_code"], failed["scheduled"], failed["alerted"]) == (
            "tidyUpTimedOut", not asked, False
        )
        assert failed["error"] == tidy_texts.TIDY_FAILURES["tidyUpTimedOut"].format(minutes=10, max=memory.CAP)
        assert rig.failed_events() == []
        assert rig.bot(bot).tidy_through is None  # nothing moved
        assert not rig.runner.slots.holds(bot.id)
    finally:
        stuck.set()
    # The read that came back late finds nothing to do: no conversation was made for it.
    await rig.runner.wait_launches()
    assert len(rig.runs(bot)) == 1
    assert rig.env.rows("SELECT 1 FROM sessions WHERE background IS NOT NULL") == []


async def test_the_bot_that_changed_while_the_chats_were_read_has_no_run(rig):
    env = rig.env
    bot = await tidy_bot(rig)

    def pause_the_bot() -> None:
        with closing(env.conn()) as conn:
            conn.execute("UPDATE bots SET paused = 1 WHERE id = ?", (bot.id,))

    rig.on_read = pause_the_bot
    await rig.tick(T0)
    await rig.runner.wait_launches()
    await rig.settled(bot)
    # Nothing was made, and the night is not given: it is owed when the bot is back.
    assert rig.reads != [] and rig.runs(bot) == [] and rig.bot(bot).tidy_checked_at is None
    assert env.rows("SELECT 1 FROM sessions WHERE background IS NOT NULL") == []


# --- What a reply does -------------------------------------------------------------------------------------


async def test_success_sets_through_last_and_note(rig):
    env = rig.env
    bot = await tidy_bot(rig)
    run = await tick(rig, bot)
    done = await rig.over(bot)
    await rig.settled(bot)
    assert (done["error"], done["chats"], done["read_at"]) == (None, 1, T0)
    assert rig.memory(bot) == EXAMPLE_INDEX
    state = rig.bot(bot)
    assert state.tidy_through == T0 and state.tidy_first_from is None
    [row] = env.service.memory_history(bot.id)
    assert row["author"] == {"kind": "tidy-up"}
    import json

    last = json.loads(state.tidy_last)
    assert last == {
        "at": T0, "tookMs": 0, "chats": 1, "rowId": row["id"],
        "learned": ["Marcar os releases com v"], "replaced": ["O release sai às quintas"],
        "filed": [{"topic": "release", "count": 2}], "moved": 1, "merged": 0,
    }
    # The note in the Home Chat, with the count the summary has; the conversation of the run is let go.
    [(chat_id, card_id, card, text)] = rig.notes
    assert chat_id == bot.chat_session_id and card_id.startswith("tidy-up:")
    assert card == {"presentation": "tidy-up", "tidyUp": {"botId": bot.id, "changes": 5}}
    assert text == tidy_texts.TIDY_NOTE.format(count=5)
    assert session_row(env, run["session_id"])["finished"] == 1
    assert rig.failed_events() == []


async def test_the_note_of_a_single_change_is_in_the_singular(rig):
    bot = await tidy_bot(rig)
    # One line marked as replaced and nothing else.
    rig.answer(reply(EXAMPLE_MEMORY.replace(THURSDAYS + "\n", ""), None, [THURSDAYS]))
    await tick(rig, bot)
    await rig.over(bot)
    await rig.settled(bot)
    [(_, _, card, text)] = rig.notes
    assert card["tidyUp"]["changes"] == 1 and text == tidy_texts.TIDY_NOTE_ONE


async def test_zero_changes_no_note(rig):
    bot = await tidy_bot(rig)
    rig.answer(reply(EXAMPLE_MEMORY))  # nothing to change
    await tick(rig, bot)
    done = await rig.over(bot)
    await rig.settled(bot)
    assert done["error"] is None
    state = rig.bot(bot)
    # The chats were read all the same, but there is no `last` and no line in the chat.
    assert state.tidy_through == T0 and state.tidy_last is None and rig.notes == []
    assert rig.memory(bot) == EXAMPLE_MEMORY and rig.env.service.memory_history(bot.id) == []


async def test_no_draft_failure(rig):
    bot = await tidy_bot(rig)
    rig.answer("Está tudo em ordem, não mudei nada.")
    await tick(rig, bot)
    done = await rig.over(bot)
    await rig.settled(bot)
    assert (done["error_code"], done["error"]) == ("tidyUpNoDraft", tidy_texts.TIDY_FAILURES["tidyUpNoDraft"])
    assert done["alerted"] is False  # only a turn that failed tells
    assert rig.bot(bot).tidy_through is None and rig.memory(bot) == EXAMPLE_MEMORY


async def test_bad_draft_keeps_through(rig):
    bot = await tidy_bot(rig)
    # The bot had read its chats up to a moment before: a failed run does not move it.
    with closing(rig.env.conn()) as conn:
        routines.set_tidy_state(conn, bot.id, tidy_through=T0 - 6 * HOUR, tidy_first_from=T0 - 7 * HOUR)
    too_many = EXAMPLE_INDEX.replace("- 2026-09-01 Detalhe antigo do staging\n", "")
    rig.answer(reply(too_many, {"release": EXAMPLE_TOPIC}, [THURSDAYS]))
    await tick(rig, bot)
    done = await rig.over(bot)
    await rig.settled(bot)
    assert (done["error_code"], done["error"]) == (
        "tidyUpTooManyRemoved", tidy_texts.TIDY_FAILURES["tidyUpTooManyRemoved"]
    )
    state = rig.bot(bot)
    assert (state.tidy_through, state.tidy_first_from, state.tidy_last) == (T0 - 6 * HOUR, T0 - 7 * HOUR, None)
    assert rig.memory(bot) == EXAMPLE_MEMORY and rig.notes == []
    # The topics are not written either.
    assert not (rig.env.service.home_of(bot) / "memory" / "release.md").exists()


async def test_the_failure_texts_with_a_number_are_filled_in(rig):
    bot = await tidy_bot(rig)
    crowded = EXAMPLE_MEMORY + "".join(f"- 2026-01-02 fato {n}\n" for n in range(300))
    rig.set_memory(bot, crowded)
    rig.answer(reply(crowded))  # nothing shorter
    await tick(rig, bot)
    done = await rig.over(bot)
    assert done["error"] == tidy_texts.TIDY_FAILURES["tidyUpTooLong"].format(max=200)


async def test_memory_that_changed_meanwhile_is_a_failure_that_writes_nothing(rig):
    bot = await tidy_bot(rig)

    def script(content):
        # A chat took a line the draft files, while the run was thinking.
        rig.set_memory(bot, EXAMPLE_MEMORY.replace("- 2026-10-01 Passo 1 do release: rodar o check.sh\n", ""))
        return text_turn("s", GOOD_REPLY)

    set_script(rig.env, script)
    await tick(rig, bot)
    done = await rig.over(bot)
    await rig.settled(bot)
    assert (done["error_code"], done["error"]) == ("tidyUpChanged", tidy_texts.TIDY_FAILURES["tidyUpChanged"])
    assert "Passo 2" in rig.memory(bot) and rig.bot(bot).tidy_through is None
    assert not (rig.env.service.home_of(bot) / "memory" / "release.md").exists()


async def test_a_turn_that_failed_tells_the_owner_once(rig):
    env = rig.env
    bot = await tidy_bot(rig)
    set_script(env, lambda content: [init_message("s"), result_message("s", is_error=True)])
    run = await tick(rig, bot)
    done = await rig.over(bot)
    await rig.settled(bot)
    assert (done["error_code"], done["error"], done["alerted"]) == (
        "tidyUpUnfinished", tidy_texts.TIDY_FAILURES["tidyUpUnfinished"], True
    )
    assert rig.failed_events() == [{
        "id": f"bot-routine-failed:{bot.id}:tidy", "kind": "tidyUpFailed", "botId": bot.id,
        "title": f"{bot.name} não conseguiu terminar", "body": tidy_texts.TIDY_FAILURES["tidyUpUnfinished"],
        "sessionId": bot.chat_session_id,
    }]
    assert session_row(env, run["session_id"])["finished"] == 1
    assert rig.bot(bot).tidy_through is None and rig.bot(bot).tidy_first_from == T0 - 24 * HOUR


async def test_a_start_that_failed_could_not_start_and_tells_nobody(rig):
    env = rig.env
    bot = await tidy_bot(rig)
    env.factory.connect_error = AgentError("sem processo")
    await rig.tick(T0)
    done = await rig.over(bot)
    await rig.settled(bot)
    assert (done["error_code"], done["alerted"]) == ("tidyUpCouldNotStart", False)
    assert rig.failed_events() == []


# --- The failures in a row ---------------------------------------------------------------------------------


def fail_before(rig, bot, count: int, *, since: int = 0) -> None:
    """`count` runs that failed, the oldest first, as the schedule would have left them."""
    with closing(rig.env.conn()) as conn, db.transaction(conn):
        for number in range(count):
            run_id = routines.begin_background_run(
                conn, bot.id, "tidy", f"old-{since}-{number}", scheduled=True, now=since + number
            )
            routines.end_background_run(
                conn, run_id, now=since + number, error="falhou", error_code="tidyUpNoDraft", alerted=number == 0
            )


async def test_tenth_failure_turns_off(rig, monkeypatch):
    env = rig.env
    bot = await tidy_bot(rig)
    notes: list[tuple[str, str]] = []
    monkeypatch.setattr(env.service, "note_in_chat", lambda session_id, text: notes.append((session_id, text)))
    fail_before(rig, bot, 9)
    rig.answer("Nada a fazer.")
    await tick(rig, bot)
    done = await rig.over(bot, 10)
    await rig.settled(bot)
    assert done["error_code"] == "tidyUpNoDraft"
    assert routines.tidy_config(rig.bot(bot))["on"] is False
    await rig.until(lambda: notes)
    assert notes == [(
        bot.chat_session_id,
        tidy_texts.TIDY_TURNED_OFF.format(count=10, error=tidy_texts.TIDY_FAILURES["tidyUpNoDraft"]),
    )]
    # Off, it never tidies again: not on the schedule, and the view says why.
    await rig.tick(T0 + 30 * HOUR)
    await rig.runner.wait_launches()
    assert len(rig.runs(bot)) == 10
    view = await rig.runner.view(bot.id)
    assert view["turnedOff"] == tidy_texts.TIDY_FAILURES["tidyUpNoDraft"]
    assert view["turnedOffFailure"] == "tidyUpNoDraft"
    assert view["setting"] == {"on": False, "every": "night"}


async def test_the_tenth_failure_of_a_turn_tells_the_owner(rig):
    env = rig.env
    bot = await tidy_bot(rig)
    fail_before(rig, bot, 9)
    set_script(env, lambda content: [init_message("s"), result_message("s", is_error=True)])
    await tick(rig, bot)
    done = await rig.over(bot, 10)
    await rig.settled(bot)
    assert done["alerted"] is True
    assert [e["body"] for e in rig.failed_events()] == [tidy_texts.TIDY_FAILURES["tidyUpUnfinished"]]


async def test_a_success_ends_the_streak_and_failures_before_turning_it_on_do_not_count(rig):
    env = rig.env
    bot = await tidy_bot(rig)
    fail_before(rig, bot, 9)
    await env.service.update(bot.id, {"tidy_up": {"on": False}})
    await env.service.update(bot.id, {"tidy_up": {"on": True}})
    since = routines.tidy_config(rig.bot(bot))["since"]
    assert since > 0
    # The nine failures are older than the last time it was turned on: this one is the first of a new streak.
    rig.clock.now = since + 1
    rig.answer("Nada a fazer.")
    await rig.runner.tidy_now(bot.id)
    done = await rig.over(bot, 10)
    await rig.settled(bot)
    assert done["error_code"] == "tidyUpNoDraft"
    assert routines.tidy_config(rig.bot(bot))["on"] is True


# --- Arrumar agora -----------------------------------------------------------------------------------------


async def test_tidy_now_runs_unscheduled_even_with_no_chats_and_off_hours(rig):
    bot = await tidy_bot(rig, on=False)
    rig.chats = ("", 0)
    rig.clock.now = T0 + 9 * HOUR  # past the window, with the tidy-up off
    run = await tidy_now(rig, bot)
    assert run["scheduled"] is False and run["started_at"] == rig.clock.now
    done = await rig.over(bot)
    assert done["error"] is None
    # No chat at all: the prompt says so.
    [text] = await rig.env.sent(run["session_id"])
    assert tidy_texts.TIDY_NONE_CHATS in text


async def test_tidy_now_refusals_in_order(rig):
    env = rig.env
    bot = await tidy_bot(rig)

    async def refusal(bot_id: str) -> tuple[str, str]:
        with pytest.raises(BotError) as refused:
            await rig.runner.tidy_now(bot_id)
        return refused.value.code, refused.value.message

    assert await refusal("bot_que_nao_existe") == (
        "tidy_now_not_found", tidy_texts.TIDY_NOW_REFUSALS["tidy_now_not_found"]
    )
    # Paused wins over running, and running over busy.
    await env.service.set_paused(bot.id, True)
    assert await refusal(bot.id) == ("tidy_now_paused", tidy_texts.TIDY_NOW_REFUSALS["tidy_now_paused"])
    await env.service.set_paused(bot.id, False)

    rig.hold_turns()
    await tidy_now(rig, bot)
    await rig.paused()
    assert await refusal(bot.id) == ("tidy_now_running", tidy_texts.TIDY_NOW_REFUSALS["tidy_now_running"])
    await env.service.set_paused(bot.id, True)
    assert (await refusal(bot.id))[0] == "tidy_now_paused"
    assert len(rig.runs(bot)) == 1  # a refusal starts nothing
    rig.pauses[0].release.set()
    await rig.over(bot)
    await rig.settled(bot)

    # A chat of the bot is in the middle of a turn: busy.
    await env.service.set_paused(bot.id, False)
    pause = await chat_turn_held(rig, bot)
    assert await refusal(bot.id) == ("tidy_now_busy", tidy_texts.TIDY_NOW_REFUSALS["tidy_now_busy"])
    pause.release.set()


async def test_tidy_now_with_the_bots_off_is_the_refusal_of_the_bots(rig):
    bot = await tidy_bot(rig)
    bots_off(rig.env)
    with pytest.raises(BotError) as refused:
        await rig.runner.tidy_now(bot.id)
    assert refused.value.code == "bots_disabled"


async def test_tidy_now_is_refused_while_the_runner_closes(rig):
    bot = await tidy_bot(rig)
    await rig.runner.aclose()
    with pytest.raises(BotError) as refused:
        await rig.runner.tidy_now(bot.id)
    assert refused.value.code == "tidy_now_closing"
    assert rig.runs(bot) == []


async def test_two_asks_at_once_make_one_run(rig):
    bot = await tidy_bot(rig)
    rig.hold_turns()
    results = await asyncio.gather(
        rig.runner.tidy_now(bot.id), rig.runner.tidy_now(bot.id), return_exceptions=True
    )
    assert sorted(type(r).__name__ for r in results) == ["BotError", "NoneType"]
    await rig.launched(bot)
    assert len(rig.runs(bot)) == 1


# --- The limit ---------------------------------------------------------------------------------------------


def spy_interrupts(env, monkeypatch, *, real: bool = False) -> list[str]:
    calls: list[str] = []
    real_interrupt = env.sessions.interrupt_turn

    async def interrupt_turn(session_id: str) -> bool:
        calls.append(session_id)
        return await real_interrupt(session_id) if real else True

    monkeypatch.setattr(env.sessions, "interrupt_turn", interrupt_turn)
    return calls


async def held_run(rig, bot):
    rig.hold_turns()
    run = await tick(rig, bot)
    await rig.paused()
    return run, rig.pauses[0]


async def test_timeout_stops(rig, monkeypatch):
    env = rig.env
    bot = await tidy_bot(rig)
    stops = spy_interrupts(env, monkeypatch)
    run, pause = await held_run(rig, bot)
    assert rig.timers.live(tidy_runner.LIMIT_S)
    await rig.tick(rig.clock.advance(10 * MINUTE - 1))
    assert stops == [] and rig.runs(bot)[0]["ended_at"] is None
    await rig.tick(rig.clock.advance(1))
    await rig.until(lambda: stops == [run["session_id"]])
    done = await rig.over(bot)
    assert (done["error_code"], done["error"], done["alerted"]) == (
        "tidyUpTimedOut", "A última arrumação foi parada depois de 10 min.", False
    )
    assert rig.failed_events() == []
    # The turn has not ended: the bot is still the runner's, and its conversation is kept until it does.
    assert rig.runner.is_running(bot.id)
    assert session_row(env, run["session_id"])["finished"] == 0
    rig.timers.fire(tidy_runner.STOP_GRACE_S)
    await rig.until(lambda: len(stops) == 2)
    rig.timers.fire(tidy_runner.GIVE_UP_S)
    await rig.settled(bot)
    assert session_row(env, run["session_id"])["finished"] == 1
    assert rig.bot(bot).tidy_through is None
    pause.release.set()


async def test_a_stopped_run_whose_turn_ends_is_let_go_and_writes_nothing(rig, monkeypatch):
    env = rig.env
    bot = await tidy_bot(rig)
    run, pause = await held_run(rig, bot)
    spy_interrupts(env, monkeypatch, real=True)
    await rig.tick(rig.clock.advance(10 * MINUTE))
    done = await rig.over(bot)
    assert done["error_code"] == "tidyUpTimedOut"
    # The turn ends (the Stop does it; the pause is let go too, as a Stop that finds the turn not yet listening
    # leaves it to run on): the conversation is let go and what it replied is not written.
    pause.release.set()
    await rig.settled(bot)
    assert session_row(env, run["session_id"])["finished"] == 1
    assert len(rig.runs(bot)) == 1 and rig.memory(bot) == EXAMPLE_MEMORY


async def test_a_run_closed_while_its_reply_was_being_checked_writes_nothing(rig, monkeypatch):
    bot = await tidy_bot(rig)
    run, pause = await held_run(rig, bot)
    [live] = rig.runner._runs.values()
    real = rig.runner._bot
    reached = []

    def closed_meanwhile(bot_id):
        live.finished = True  # the limit closed it while the reads were going
        reached.append(bot_id)
        return real(bot_id)

    monkeypatch.setattr(rig.runner, "_bot", closed_meanwhile)
    pause.release.set()
    await rig.until(lambda: reached)
    await rig.runner.wait_launches()
    assert rig.memory(bot) == EXAMPLE_MEMORY and rig.bot(bot).tidy_through is None
    assert rig.runs(bot)[0]["ended_at"] is None  # whoever closed it writes the end, not this


async def test_an_apply_that_goes_over_its_limit_is_settled_when_it_ends(rig, monkeypatch):
    import threading

    from claudio_maestro.bots import tidy_apply

    bot = await tidy_bot(rig)
    gate = threading.Event()
    real = tidy_apply.apply

    def slow(*args, **kwargs):
        gate.wait(WAIT)
        return real(*args, **kwargs)

    monkeypatch.setattr(tidy_apply, "apply", slow)
    await tick(rig, bot)
    await rig.until(lambda: rig.timers.live(tidy_apply.APPLY_LIMIT_S))
    rig.timers.fire(tidy_apply.APPLY_LIMIT_S)
    done = await rig.over(bot)
    assert done["error_code"] == "tidyUpTimedOut" and rig.bot(bot).tidy_through is None
    # The write goes through after all: the run is what it would have been.
    gate.set()
    await rig.until(lambda: rig.bot(bot).tidy_through == T0)
    after = rig.runs(bot)[0]
    assert (after["error"], after["error_code"]) == (None, None)
    assert rig.memory(bot) == EXAMPLE_INDEX
    await rig.until(lambda: len(rig.notes) == 1)  # the note comes after the state is written


async def test_the_app_closing_in_the_middle_of_an_apply_waits_for_it_and_closes_the_run(rig, monkeypatch):
    import threading

    from claudio_maestro.bots import tidy_apply

    bot = await tidy_bot(rig)
    gate = threading.Event()
    real = tidy_apply.apply

    def slow(*args, **kwargs):
        gate.wait(WAIT)
        return real(*args, **kwargs)

    monkeypatch.setattr(tidy_apply, "apply", slow)
    await tick(rig, bot)
    await rig.until(lambda: rig.timers.live(tidy_apply.APPLY_LIMIT_S))
    closing_down = asyncio.ensure_future(rig.runner.aclose())
    for _ in range(20):
        await asyncio.sleep(0)
    assert not closing_down.done()  # it waits for what is being written
    gate.set()
    async with asyncio.timeout(WAIT):
        await closing_down
    # What was written is not left as an unfinished run: it has its end and the state of the schedule.
    [done] = rig.runs(bot)
    assert (done["ended_at"] is not None, done["error"], done["error_code"]) == (True, None, None)
    state = rig.bot(bot)
    assert state.tidy_through == T0 and state.tidy_last is not None
    assert rig.memory(bot) == EXAMPLE_INDEX


async def test_nothing_is_spawned_once_the_runner_is_closed(rig):
    ran = []

    async def work():
        ran.append(1)

    await rig.runner.aclose()
    rig.runner._spawn(work())
    await asyncio.sleep(0)
    assert ran == [] and not rig.runner._tasks


async def test_a_closing_that_fails_once_is_tried_again(rig, monkeypatch):
    bot = await tidy_bot(rig)
    real = rig.runner._end_run
    calls = []

    def flaky(*args):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("banco ocupado")
        return real(*args)

    monkeypatch.setattr(rig.runner, "_end_run", flaky)
    await tick(rig, bot)
    done = await rig.over(bot)
    await rig.settled(bot)
    assert len(calls) == 2 and (done["error"], done["error_code"]) == (None, None)
    assert rig.bot(bot).tidy_through == T0 and rig.bot(bot).tidy_last is not None


async def test_a_closing_that_keeps_failing_still_ends_the_run(rig, monkeypatch):
    bot = await tidy_bot(rig)

    def broken(*args):
        raise RuntimeError("banco ocupado")

    monkeypatch.setattr(rig.runner, "_end_run", broken)
    await tick(rig, bot)
    # Not left open with `running: true` until the next start: it is closed with its end and nothing else.
    done = await rig.over(bot)
    await rig.settled(bot)
    assert done["ended_at"] is not None and (done["error"], done["error_code"]) == (None, None)
    assert (await rig.runner.view(bot.id))["running"] is False


async def test_a_late_apply_does_not_move_back_what_a_newer_run_applied(rig, monkeypatch):
    import threading

    from claudio_maestro.bots import tidy_apply

    bot = await tidy_bot(rig)
    gate = threading.Event()
    real = tidy_apply.apply
    calls = []

    def slow_first(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            gate.wait(WAIT)
        return real(*args, **kwargs)

    monkeypatch.setattr(tidy_apply, "apply", slow_first)
    await tick(rig, bot)
    await rig.until(lambda: rig.timers.live(tidy_apply.APPLY_LIMIT_S))
    rig.timers.fire(tidy_apply.APPLY_LIMIT_S)
    await rig.over(bot)
    await rig.settled(bot)
    # The next night applies before the first one's write comes back.
    rig.set_memory(bot)
    await rig.tick(T0 + 24 * HOUR)
    await rig.over(bot, 2)
    await rig.settled(bot)
    newer = rig.bot(bot)
    assert newer.tidy_through == T0 + 24 * HOUR and newer.tidy_last is not None
    notes = len(rig.notes)
    rig.set_memory(bot)  # (the memory as the late write expects to find it)
    gate.set()
    await rig.until(lambda: next(r for r in rig.runs(bot) if r["scheduled"] and r["started_at"] == T0)["error"] is None)
    after = rig.bot(bot)
    assert (after.tidy_through, after.tidy_last) == (newer.tidy_through, newer.tidy_last)
    assert len(rig.notes) == notes


async def test_a_run_that_ends_in_time_cancels_its_limit(rig):
    bot = await tidy_bot(rig)
    await tick(rig, bot)
    await rig.over(bot)
    assert rig.timers.live(tidy_runner.LIMIT_S) == []


# --- The start of the app ----------------------------------------------------------------------------------


async def test_restart_closes_running_tidy_as_unfinished(rig):
    bot = await tidy_bot(rig)
    run, pause = await held_run(rig, bot)
    # A new process found the run open and closed it as interrupted, stopping its conversation.
    await background.close_abandoned(rig.env.service, rig.clock.now + 5)
    interrupted = await rig.over(bot)
    assert (interrupted["error_code"], interrupted["alerted"]) == (
        "tidyUpUnfinished", False
    )
    assert interrupted["error"] == tidy_texts.TIDY_FAILURES["tidyUpUnfinished"]
    await rig.settled(bot)
    # The end of the turn of the old process found the run closed: nothing was written, nobody was told.
    assert rig.runs(bot) == [interrupted] and rig.failed_events() == []
    assert rig.memory(bot) == EXAMPLE_MEMORY and rig.notes == []
    pause.release.set()


# --- What the screens read ---------------------------------------------------------------------------------


async def test_view_of_a_bot_that_never_tidied(rig):
    bot = await tidy_bot(rig)
    assert await rig.runner.view(bot.id) == {
        "setting": {"on": True, "every": "night"}, "last": None, "running": False, "turnedOff": None, "error": None,
    }
    with pytest.raises(BotError) as refused:
        await rig.runner.view("bot_que_nao_existe")
    assert refused.value.code == "bot_not_found"


async def test_view_after_a_success_and_after_a_failure(rig):
    bot = await tidy_bot(rig)
    await tick(rig, bot)
    await rig.over(bot)
    await rig.settled(bot)
    view = await rig.runner.view(bot.id)
    assert view["running"] is False and view["error"] is None and "failure" not in view
    assert view["last"]["rowId"] is not None and view["last"]["undone"] is False
    assert tidy_draft.change_count(view["last"]) == 5

    # A failure afterwards shows the error and its code, and keeps the last that changed something.
    rig.answer("Nada a fazer.")
    await rig.runner.tidy_now(bot.id)
    await rig.over(bot, 2)
    await rig.settled(bot)
    view = await rig.runner.view(bot.id)
    assert (view["error"], view["failure"]) == (tidy_texts.TIDY_FAILURES["tidyUpNoDraft"], "tidyUpNoDraft")
    assert view["last"]["rowId"] is not None


async def test_view_says_running_while_a_run_is_open(rig):
    bot = await tidy_bot(rig)
    run, pause = await held_run(rig, bot)
    assert (await rig.runner.view(bot.id))["running"] is True
    pause.release.set()


async def test_undo_through_the_runner(rig):
    bot = await tidy_bot(rig)
    await tick(rig, bot)
    await rig.over(bot)
    await rig.settled(bot)
    row_id = (await rig.runner.view(bot.id))["last"]["rowId"]
    with pytest.raises(BotError) as stale:
        await rig.runner.undo(bot.id, row_id + 100)
    assert (stale.value.code, stale.value.message) == ("tidy_up_stale", tidy_texts.TIDY_UNDO_STALE)

    done = await rig.runner.undo(bot.id, row_id)

    assert done["undone"] is True and done["tidyUp"]["last"]["undone"] is True
    # (the history keeps the lines without their mark of origin, so that is how they come back)
    assert sorted(memory.fact_lines(rig.memory(bot))) == sorted(memory.fact_lines(EXAMPLE_MEMORY))


def test_the_draft_of_the_example_is_the_one_these_tests_stand_on():
    assert tidy_draft.parse(GOOD_REPLY) == example_draft()


async def test_a_reply_that_comes_after_the_run_was_closed_writes_nothing_and_lets_go(rig):
    env = rig.env
    bot = await tidy_bot(rig)
    run, pause = await held_run(rig, bot)
    # The run was closed under its feet (a start of the app), but its conversation is still talking: when the
    # reply comes it is not applied, and the conversation is released.
    with closing(env.conn()) as conn, db.transaction(conn):
        routines.end_background_run(conn, run["id"], now=T0 + 5, error="x", error_code="tidyUpUnfinished")
    pause.release.set()
    await rig.settled(bot)
    assert rig.memory(bot) == EXAMPLE_MEMORY and rig.notes == []
    assert session_row(env, run["session_id"])["finished"] == 1
