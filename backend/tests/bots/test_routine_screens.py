"""What the screens of the routines of a bot need from the backend (marco 53, task 1): the screens hear when a look
starts, a routine that failed is announced as a notice that follows the switches, the lines the routines leave in a
chat come back after a reload, and the refusals of the `PATCH` name no flag. Real conversations on a scripted fake
agent, a fake clock and fake timers (the runners are the ones of `test_look_runner.py` and `test_tidy_runner.py`)."""

import asyncio
from contextlib import closing

import pytest
from automations.test_bot_failures import set_switches

from bots.test_look_runner import (
    MINUTE,
    T0,
    daily_bot,
    fail_before,
    failing_look,
    look_now,
    ticking_clock,  # noqa: F401
)
from bots.test_look_runner import rig as look_rig  # noqa: F401
from bots.test_rpc import as_session, call
from bots.test_tidy_draft import EXAMPLE_MEMORY
from bots.test_tidy_runner import Clock as TidyClock
from bots.test_tidy_runner import Rig as TidyRig
from bots.test_tidy_runner import Timers as TidyTimers
from bots.test_tidy_runner import tick as tidy_tick
from bots.test_tidy_runner import tidy_bot
from bots.test_turn_end import ready_bot, set_script
from claudio_maestro import db
from claudio_maestro.agent.fake import (
    PauseStep,
    init_message,
    result_message,
    scripted,
    text_turn,
)
from claudio_maestro.automations import chat_rows
from claudio_maestro.automations.bot_runs import NOTICE_EVENT, BotNotices
from claudio_maestro.bots import (
    look_config,
    look_texts,
    store,
    tidy_runner,
    tidy_slots,
    tidy_texts,
)
from claudio_maestro.bots import routines_store as routines
from claudio_maestro.bots.errors import BotError
from claudio_maestro.runtime_rpc.protocol import RpcError

pytestmark = pytest.mark.anyio

NOTICE_TITLE = "{bot} não conseguiu terminar"


# --- A look that starts ------------------------------------------------------------------------------------


async def test_look_start_tells_the_screens(look_rig):
    rig = look_rig
    env = rig.env
    bot = await daily_bot(rig)
    before = env.changes
    pause = PauseStep()
    set_script(env, scripted([init_message("s"), pause, *text_turn("s", "NO_REPLY")[1:]]))
    run = await look_now(rig, bot)
    async with asyncio.timeout(5):
        await pause.reached.wait()
    # The look is made and its turn is still open: the screens were told once already (a bot that is looking).
    assert run["ended_at"] is None
    assert env.changes > before
    started = env.changes
    pause.release.set()
    await rig.over(bot)
    await rig.settled(bot)
    assert env.changes > started


# --- The failure of a routine is a notice ------------------------------------------------------------------


def notices_of(env, kind: str) -> list[dict]:
    return [data for name, data in env.announced if name == NOTICE_EVENT and data["kind"] == kind]


@pytest.fixture
def heard(look_rig):
    """The events of the bot service, from the ones the rig already records."""
    look_rig.env.announced = look_rig.events
    return look_rig.events


async def test_routine_failure_notice_follows_the_switches(look_rig, heard):
    rig = look_rig
    env = rig.env
    bot = await daily_bot(rig)
    notice = {
        "id": f"bot-routine-failed:{bot.id}:look", "kind": "lookFailed", "botId": bot.id,
        "title": NOTICE_TITLE.format(bot=bot.name), "body": look_texts.LOOK_FAILURES["lookUnfinished"],
        "sessionId": bot.chat_session_id,
    }
    # The first failure of the turn tells, with the text of the failure as its body.
    await failing_look(rig, bot, 1)
    assert notices_of(env, "lookFailed") == [notice]
    # The second to the ninth are quiet.
    for count in range(2, 10):
        await failing_look(rig, bot, count)
    assert notices_of(env, "lookFailed") == [notice]


@pytest.mark.parametrize("silence", ["muted", "couldNotFinish", "paused", "bots off"])
async def test_routine_failure_notice_is_silent_with_the_switches_off(look_rig, heard, silence):
    rig = look_rig
    env = rig.env
    bot = await daily_bot(rig)
    notices = BotNotices(env.service)
    if silence == "muted":
        await set_switches(env, bot, muted=True)
    elif silence == "couldNotFinish":
        await set_switches(env, bot, couldNotFinish=False)
    elif silence == "paused":
        await env.service.set_paused(bot.id, True)
    else:
        with closing(env.conn()) as conn, db.transaction(conn):
            store.save_bots_settings(conn, {"enabled": False})
    for kind in ("look", "tidy"):
        assert notices.routine_failed(bot.id, kind, "falhou") is False
    assert [n for n in env.announced if n[0] == NOTICE_EVENT] == []


async def test_routine_failure_notice_speaks_when_nothing_is_off(look_rig, heard):
    env = look_rig.env
    bot = await daily_bot(look_rig)
    notices = BotNotices(env.service)
    assert notices.routine_failed(bot.id, "tidy", "A última arrumação não terminou.") is True
    assert notices.routine_failed("bot_que_nao_existe", "look", "x") is False
    [notice] = notices_of(env, "tidyUpFailed")
    assert notice == {
        "id": f"bot-routine-failed:{bot.id}:tidy", "kind": "tidyUpFailed", "botId": bot.id,
        "title": NOTICE_TITLE.format(bot=bot.name), "body": "A última arrumação não terminou.",
        "sessionId": bot.chat_session_id,
    }


async def test_the_tenth_failure_of_a_look_tells_again_and_the_event_of_the_51_is_gone(look_rig, heard):
    rig = look_rig
    env = rig.env
    bot = await daily_bot(rig)
    fail_before(rig, bot, 9)
    done = await failing_look(rig, bot, 10)
    assert done["alerted"] is True
    assert len(notices_of(env, "lookFailed")) == 1
    assert [name for name, _ in env.announced if name == "bots.routine_failed"] == []


async def test_a_look_that_fails_with_the_notices_muted_tells_nobody(look_rig, heard):
    rig = look_rig
    env = rig.env
    bot = await daily_bot(rig)
    await set_switches(env, bot, couldNotFinish=False)
    done = await failing_look(rig, bot, 1)
    assert done["alerted"] is True  # the run still counts it as told (the streak is the run's business)
    assert notices_of(env, "lookFailed") == []


# --- The same for the tidy-up ------------------------------------------------------------------------------


@pytest.fixture
async def tidy_rig(bot_env, monkeypatch):
    """The rig of `test_tidy_runner.py`, but the lines of the chat are really written (not recorded)."""
    env = bot_env
    clock, timers, events = TidyClock(), TidyTimers(), []
    runner = tidy_runner.TidyRunner(
        env.service, env.sessions, tidy_slots.TidySlots(), clock, "UTC", call_later=timers.call_later,
        notices=BotNotices(env.service, clock),
    )
    result = TidyRig(env, runner, clock, timers, events, [])
    env.service.on_event = lambda name, data: events.append((name, data))
    env.announced = events
    forward = env.service.on_session_event

    def both(event: dict) -> None:
        forward(event)
        runner.on_session_event(event)

    env.service.on_session_event = both
    monkeypatch.setattr(tidy_runner.tidy_reads, "chats_text", lambda conn, sessions_, bot, since, now: (
        '## Chat "Release"\nDono: o release sai às sextas', 1
    ))
    result.answer()
    yield result
    for pause in result.pauses:
        pause.release.set()
    await runner.aclose()


def tidy_fail_before(rig, bot, count: int) -> None:
    with closing(rig.env.conn()) as conn, db.transaction(conn):
        for number in range(count):
            run_id = routines.begin_background_run(
                conn, bot.id, "tidy", f"old-{number}", scheduled=True, now=number
            )
            routines.end_background_run(
                conn, run_id, now=number, error="falhou", error_code="tidyUpNoDraft", alerted=number == 0
            )


async def test_a_tidy_up_that_failed_tells_once_and_follows_the_switches(tidy_rig):
    rig = tidy_rig
    env = rig.env
    bot = await tidy_bot(rig)
    set_script(env, lambda content: [init_message("s"), result_message("s", is_error=True)])
    await tidy_tick(rig, bot)
    await rig.over(bot)
    await rig.settled(bot)
    assert notices_of(env, "tidyUpFailed") == [{
        "id": f"bot-routine-failed:{bot.id}:tidy", "kind": "tidyUpFailed", "botId": bot.id,
        "title": NOTICE_TITLE.format(bot=bot.name), "body": tidy_texts.TIDY_FAILURES["tidyUpUnfinished"],
        "sessionId": bot.chat_session_id,
    }]
    # The second failure of the streak is quiet.
    rig.set_memory(bot)
    await rig.tick(T0 + 24 * 60 * MINUTE)
    await rig.over(bot, 2)
    await rig.settled(bot)
    assert len(notices_of(env, "tidyUpFailed")) == 1


async def test_a_tidy_up_that_failed_with_the_notices_muted_tells_nobody(tidy_rig):
    rig = tidy_rig
    env = rig.env
    bot = await tidy_bot(rig)
    await set_switches(env, bot, muted=True)
    set_script(env, lambda content: [init_message("s"), result_message("s", is_error=True)])
    await tidy_tick(rig, bot)
    done = await rig.over(bot)
    await rig.settled(bot)
    assert done["alerted"] is True
    assert notices_of(env, "tidyUpFailed") == []
    assert [name for name, _ in env.announced if name == "bots.routine_failed"] == []


# --- The lines the routines leave in the chat come back ----------------------------------------------------


def reloaded_rows(env, session_id: str) -> list[dict]:
    """What a read of the conversation puts back: the rows the chat kept, as the builder restores them."""
    builder = env.sessions.get(session_id)._new_builder()
    with closing(env.conn()) as conn:
        builder.restore_automation_rows(chat_rows.for_session(conn, session_id))
    return [
        {"id": item.id, "presentation": item.presentation, "text": item.text, "card": item.automation_card}
        for item in builder.items
    ]


async def test_routine_status_lines_come_back_after_reload(look_rig):
    rig = look_rig
    env = rig.env
    bot = await daily_bot(rig)
    home = bot.chat_session_id
    fail_before(rig, bot, 9)
    await failing_look(rig, bot, 10)
    assert routines.look_config(rig.bot(bot))["on"] is False
    off = look_texts.LOOK_TURNED_OFF.format(count=10)

    live = [i for i in env.sessions.get(home).builder.items if i.text == off]
    assert len(live) == 1 and live[0].presentation == "bot-status"
    [row] = [r for r in reloaded_rows(env, home) if r["text"] == off]
    assert row["presentation"] == "bot-status" and row["id"].startswith("automation-card:bot-status:")
    assert row["card"] == {"presentation": "bot-status"}


async def test_the_tidy_up_note_and_the_line_of_a_tidy_up_that_was_turned_off_come_back(tidy_rig):
    rig = tidy_rig
    env = rig.env
    bot = await tidy_bot(rig)
    home = bot.chat_session_id
    await tidy_tick(rig, bot)
    done = await rig.over(bot)
    await rig.settled(bot)
    assert done["error"] is None
    [note] = [r for r in reloaded_rows(env, home) if r["presentation"] == "tidy-up"]
    assert note["id"].startswith("automation-card:tidy-up:")
    assert note["card"]["tidyUp"]["botId"] == bot.id and note["card"]["tidyUp"]["changes"] > 0

    # Ten failures in a row turn it off, and the line that says so is kept too.
    tidy_fail_before(rig, bot, 9)
    set_script(env, lambda content: [init_message("s"), result_message("s", is_error=True)])
    rig.set_memory(bot, EXAMPLE_MEMORY)
    await rig.tick(T0 + 24 * 60 * MINUTE)
    await rig.over(bot, 11)
    await rig.settled(bot)
    off = tidy_texts.TIDY_TURNED_OFF.format(count=10, error=tidy_texts.TIDY_FAILURES["tidyUpUnfinished"])
    assert routines.tidy_config(rig.bot(bot))["on"] is False
    rows = reloaded_rows(env, home)
    assert [r["presentation"] for r in rows if r["presentation"] in ("tidy-up", "bot-status")] == ["tidy-up", "bot-status"]
    assert [r["text"] for r in rows if r["presentation"] == "bot-status"] == [off]


async def test_look_around_set_line_is_kept(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    answer = await call(env, as_session(home), "bots.lookAround.set", every="mornings")
    assert answer["change"]
    [row] = [r for r in reloaded_rows(env, home) if r["text"] == answer["change"]]
    assert row["presentation"] == "bot-status"


async def test_a_double_that_cannot_keep_lines_still_shows_them(bot_env, monkeypatch):
    """`note_in_chat` falls back to the live line only when the sessions have no `add_automation_card`."""
    env = bot_env
    bot = await ready_bot(env)
    shown: list[tuple[str, str]] = []

    class Old:
        def add_info(self, session_id: str, text: str) -> None:
            shown.append((session_id, text))

    monkeypatch.setattr(env.service, "sessions", Old())
    env.service.note_in_chat(bot.chat_session_id, "uma linha")
    assert shown == [(bot.chat_session_id, "uma linha")]


# --- The refusals of the PATCH name no flag ----------------------------------------------------------------


async def test_patch_refusals_name_no_flag(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    refusals = {}
    for name, changes in {
        "every": {"look_around": {"every": "x"}},
        "focus": {"look_around": {"focus": "x" * 501}},
        "tidy": {"tidy_up": {"every": "x"}},
    }.items():
        with pytest.raises(BotError) as caught:
            await env.service.update(bot.id, changes)
        assert caught.value.code == "invalid_argument"
        refusals[name] = caught.value.message
    assert refusals == {
        "every": "Escolha uma das frequências da lista.",
        "focus": "“Procurar por” passa de 500 caracteres.",
        "tidy": "Escolha toda noite ou uma vez por semana.",
    }
    assert not any(message.startswith("--") or " --" in message for message in refusals.values())
    assert refusals["every"] == look_config.LOOK_EVERY_INVALID_SCREEN
    assert refusals["focus"] == look_config.LOOK_FOCUS_LONG_SCREEN
    assert refusals["tidy"] == look_config.TIDY_EVERY_INVALID


async def test_the_cli_keeps_its_flags_in_its_refusals(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    with pytest.raises(RpcError) as refused:
        await call(env, as_session(bot.chat_session_id), "bots.lookAround.set", every="x")
    assert refused.value.message == look_texts.LOOK_SET_EVERY_VALUES
    with pytest.raises(BotError) as caught:
        await env.service.set_look_around(bot.id, {"focus": "x" * 501})
    assert caught.value.message == look_texts.LOOK_SET_FOCUS_LONG
    assert look_config.check_look_patch({"every": "mornings"}) == {"every": "mornings"}
    with pytest.raises(BotError) as caught:
        look_config.check_look_patch({"every": "x"}, screen=True)
    assert caught.value.message == look_config.LOOK_EVERY_INVALID_SCREEN
