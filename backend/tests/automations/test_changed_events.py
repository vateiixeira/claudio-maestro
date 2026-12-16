"""The screens hear when a run changes (marco 52, task 2): `automations.changed` also comes from what the engine does by
itself (the dispatcher, the observer of the turn, the recovery, the tick), at most once per pass of the scheduler, and
the session view names the run that opened the conversation. Real bot service on a fake agent; the scheduler on fake
clocks."""

import asyncio
from contextlib import closing

import pytest
from bots.conftest import bot_env  # noqa: F401
from bots.test_pending_sends import ready_bot

from automations.test_bot_target import deliver, make, run_of
from automations.test_recovery import Notices
from automations.test_scheduler import (  # noqa: F401
    CREATED,
    DAY,
    at,
    db_path,
    ends,
    go,
    launcher,
    make_scheduler,
    make_wait,
    pass_and_settle,
    time_,
)
from automations.test_scheduler import make as make_automation
from automations.test_service import DAILY, PERSON, T0
from claudio_maestro.automations import store, texts
from claudio_maestro.automations.bot_runs import BotRunner
from claudio_maestro.automations.changes import Changes
from claudio_maestro.automations.engine import AutomationEngine
from claudio_maestro.automations.recovery import Recovery

pytestmark = pytest.mark.anyio

WAIT = 5.0


class Screens:
    """What the screens heard: one entry per event, with the status the run had when it came (read at once)."""

    def __init__(self, env) -> None:
        self.env = env
        self.run_id: str | None = None
        self.events: list[str | None] = []

    def __call__(self) -> None:
        status = None
        if self.run_id is not None:
            with closing(self.env.conn()) as conn:
                run = store.get_run(conn, self.run_id)
            status = run["status"] if run is not None else None
        self.events.append(status)


@pytest.fixture
async def watched(bot_env):
    env = bot_env
    screens = Screens(env)
    built = AutomationEngine(env.db_path, bots=env.service, sessions=env.sessions, on_changed=screens)
    forward = env.service.on_session_event

    def both(event: dict) -> None:
        forward(event)
        built.on_session_event(event)

    env.service.on_session_event = both
    yield built, screens
    await built.aclose()


async def until(predicate) -> None:
    async with asyncio.timeout(WAIT):
        while not predicate():
            await asyncio.sleep(0.01)


# --- The runs the engine moves -------------------------------------------------------------------------------


async def test_run_transitions_tell_the_screens(bot_env, watched):
    env = bot_env
    engine, screens = watched
    bot = await ready_bot(env)
    automation = await engine.service.create(
        {"name": "Lembrete", "prompt": "diga oi", "rrule": DAILY, "dtstart": T0, "bot": {"botId": bot.id}}, caller=PERSON,
    )
    screens.events.clear()
    run = await engine.service.run_now(automation["id"], caller=PERSON)
    screens.run_id = run["id"]
    # The action tells once, at once.
    assert len(screens.events) == 1

    def status() -> str:
        with closing(env.conn()) as conn:
            return store.get_run(conn, run["id"])["status"]

    await until(lambda: status() == "completed")
    await until(lambda: "completed" in screens.events)
    heard = [s for s in screens.events[1:] if s is not None]
    # Each change of status came with an event written after it: the screens read the new state.
    assert {"dispatching", "dispatched", "completed"} <= set(heard)
    assert heard[-1] == "completed"


async def test_a_project_run_tells_the_screens_as_well(bot_env, watched):
    from bots.test_rpc import project

    env = bot_env
    engine, screens = watched
    project(env, "alfa")
    automation = await engine.service.create(
        {"name": "Revisão", "prompt": "revise", "rrule": DAILY, "dtstart": T0, "repo": "name:alfa"}, caller=PERSON,
    )
    run = await engine.service.run_now(automation["id"], caller=PERSON)
    screens.run_id = run["id"]

    def status() -> str:
        with closing(env.conn()) as conn:
            return store.get_run(conn, run["id"])["status"]

    await until(lambda: status() == "completed")
    await until(lambda: "completed" in screens.events)
    assert {"dispatching", "dispatched", "completed"} <= {s for s in screens.events if s is not None}


async def test_the_recovery_tells_the_screens_when_it_closes_a_run(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    automation = make(env, bot, target={"runsIn": "new", "resultsTo": "chat"})
    run = run_of(env, automation)  # `dispatching`, with no turn: the last process stopped before it began
    heard: list[int] = []
    notices = Notices()
    recovery = Recovery(
        env.db_path, runner=BotRunner(env.service, notices), notices=notices, clock=lambda: T0 + 10_000,
        changes=Changes(lambda: heard.append(1)),
    )
    await recovery.reconcile()
    with closing(env.conn()) as conn:
        assert store.get_run(conn, run["id"])["error"] == texts.STRANDED_BEFORE_STARTED
    assert heard == [1]


# --- The pass of the scheduler -------------------------------------------------------------------------------


def test_a_pass_with_three_runs_tells_the_screens_once(conn, make_scheduler):
    heard: list[int] = []
    for number in (1, 2, 3):
        make_automation(conn, id=f"a{number}", name=f"Faxina {number}")
    go(pass_and_settle(make_scheduler(changes=Changes(lambda: heard.append(1))), at(8, 1, 20)))
    assert sum(len(store.runs_page(conn, automation_id=f"a{n}")[0]) for n in (1, 2, 3)) == 3
    assert heard == [1]


def test_a_pass_whose_sweep_closes_three_runs_tells_the_screens_once(conn, make_scheduler):
    heard: list[int] = []
    changes = Changes(lambda: heard.append(1))

    async def sweeper(now: int) -> None:
        # What `Recovery.sweep` and `ProjectRunner.sweep` do for each run of 6 hours: close it, tell.
        for _ in range(3):
            changes.notify()
            await asyncio.sleep(0)

    go(pass_and_settle(make_scheduler(changes=changes, sweeper=sweeper), at(8, 0, 20)))
    assert heard == [1]


def test_the_recovery_of_the_start_up_does_not_hold_the_other_pieces_back(conn, make_scheduler):
    heard: list[int] = []
    changes = Changes(lambda: heard.append(1))

    async def scenario() -> None:
        waiting = asyncio.Event()

        async def recovery() -> None:
            await waiting.wait()  # the deliveries `reconcile` waits for, up to seconds

        starting = asyncio.ensure_future(make_scheduler(changes=changes, recovery=recovery).start())
        await settle_loop()
        changes.notify()  # a Run now of the person, right after the boot
        assert heard == [1]
        waiting.set()
        await starting

    go(scenario())
    assert heard == [1]  # the catch-up found nothing to close


async def settle_loop() -> None:
    for _ in range(10):
        await asyncio.sleep(0)


def test_a_pass_that_changes_nothing_tells_nothing(conn, make_scheduler):
    heard: list[int] = []
    make_automation(conn)
    go(pass_and_settle(make_scheduler(changes=Changes(lambda: heard.append(1))), at(8, 0, 20)))
    assert heard == []


def test_expired_wait_tells_the_screens(conn, make_scheduler):
    heard: list[int] = []
    created = at(9, day=1)
    make_wait(conn, once={}, created_at=created)
    s = make_scheduler(changes=Changes(lambda: heard.append(1)))
    go(pass_and_settle(s, created + 30 * DAY - 60_000))
    assert heard == []
    go(pass_and_settle(s, created + 30 * DAY))
    assert store.get_automation(conn, "w1") is None
    assert heard == [1]


def test_a_wait_that_ended_with_its_run_tells_the_screens(conn, make_scheduler):
    heard: list[int] = []
    now = at(9)
    wait = make_wait(conn, once={"by": now - 3600_000}, created_at=now - DAY)
    run, _ = store.create_run(conn, wait, trigger="scheduled", scheduled_for=now - 3600_000, now=now - 3600_000)
    store.update_run(conn, run["id"], {"status": "completed"}, now=now - 1000)
    go(pass_and_settle(make_scheduler(changes=Changes(lambda: heard.append(1))), now))
    assert store.get_automation(conn, "w1") is None
    assert heard == [1]


def test_changes_outside_a_pass_are_told_one_each():
    heard: list[int] = []
    changes = Changes(lambda: heard.append(1))
    changes.notify()
    changes.notify()
    assert heard == [1, 1]
    with changes.holding():
        with changes.holding():
            changes.notify()
        assert heard == [1, 1]
    assert heard == [1, 1, 1]
    with changes.holding():
        pass
    assert heard == [1, 1, 1]


def test_a_failing_screen_hook_does_not_break_the_pass():
    def broken() -> None:
        raise RuntimeError("tela fora do ar")

    changes = Changes(broken)
    changes.notify()
    with changes.holding():
        changes.notify()


# --- The session view -----------------------------------------------------------------------------------------


async def test_session_view_names_the_run_that_opened_it(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    automation = make(env, bot, target={"runsIn": "new"})
    run = run_of(env, automation)
    sent = await deliver(env, bot, automation, run)
    listed = {item["session_id"]: item for item in env.sessions.list_sessions()}
    assert listed[sent.session_id]["automation_run"] == {
        "automation_id": automation["id"], "run_id": run["id"], "run_number": run["run_number"],
    }
    assert listed[bot.chat_session_id]["automation_run"] is None
    assert env.sessions.get(sent.session_id).summary()["automation_run"]["run_id"] == run["id"]
