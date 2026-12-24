"""The automatic closing of a worker that finished (REF 7.5 and 7.6): armed when the Dispatch settles,
suspended while the worker works, restarted by its rest, and fired two minutes later, silently.

Real conversations on a scripted fake agent, and an injected clock and timers: a test moves the time
by hand and nothing here waits for the real one."""

import json
from contextlib import closing

import pytest

from claudio_maestro import db
from claudio_maestro.agent.fake import FakeAgentFactory, init_message, text_turn
from claudio_maestro.orchestration import (
    OrchestrationService,
    OrchestrationSettings,
    texts,
)
from claudio_maestro.orchestration.autorelease import AUTO_RELEASE_GRACE_SECONDS
from claudio_maestro.orchestration.errors import OrchestrationError
from claudio_maestro.runtime_rpc.protocol import SessionCaller
from claudio_maestro.sessions import SessionManager
from orchestration.rpc_env import COORD, WORKER
from orchestration.test_delivery import wait_until
from orchestration.test_turnstops import LIMIT, ManualTimers, TurnEnv, assert_report

pytestmark = pytest.mark.anyio

GRACE = AUTO_RELEASE_GRACE_SECONDS


class AutoEnv(TurnEnv):
    """The observation environment with the automatic closing on the same manual timers."""

    def __init__(self, tmp_path) -> None:
        super().__init__(tmp_path)
        self.service.autorelease.schedule = self.timers.schedule
        self.settings = OrchestrationSettings()
        self.service._settings = lambda: self.settings
        self.closed: list[str] = []
        real = self.sessions.close_silently

        async def spy(session_id, **kwargs):
            self.closed.append(session_id)
            await real(session_id, **kwargs)

        self.sessions.close_silently = spy

    async def settle(self) -> None:
        await super().settle()
        await self.service.autorelease.settled()
        await super().settle()

    async def report(self, outcome: str = "succeeded") -> dict:
        payload = json.dumps({"taskId": "task_a", "dispatchId": "ctx_w", "outcome": outcome})
        answer = await self.call(
            "send", SessionCaller(WORKER), type="worker_done", subject="done",
            body="Fez, achou, falta nada.", payload=payload,
        )
        await self.settle()
        return answer

    def session_finished(self) -> bool:
        row = self.rows("SELECT finished FROM sessions WHERE session_id = ?", WORKER)[0]
        return bool(row["finished"])

    def release_timer_on(self) -> bool:
        """Whether the automatic closing has a timer running."""
        return self.service.autorelease._timer is not None

    def release_of(self, dispatch_id: str = "ctx_w") -> tuple:
        row = self.worker_row(dispatch_id)
        return row["release_state"], row["auto_release_at"]


@pytest.fixture
async def env(tmp_path):
    environment = AutoEnv(tmp_path)
    environment.scenario()
    yield environment
    await environment.service.aclose()
    await environment.sessions.shutdown()


async def finish_idle(env: AutoEnv) -> int:
    """The worker did a turn, rested, and reported. Returns the time of the report."""
    await env.work("pronto")
    await env.advance(2)
    await env.report()
    return int(env.clock.now)


# --- Arming -------------------------------------------------------------------------------------------


async def test_arms_on_worker_done(env):
    now = await finish_idle(env)

    # The session was already resting when the report settled: the grace runs from now.
    assert env.release_of() == ("armed", now + GRACE)
    assert env.dispatch_row()["status"] == "completed"

    # Reporting again does not extend it.
    env.clock.now += 30
    await env.report()
    assert env.release_of() == ("armed", now + GRACE)


async def test_failed_report_arms_too(env):
    await env.work("pronto")
    await env.report("failed")
    assert env.release_of()[0] == "armed"


async def test_setting_off_arms_nothing(env):
    env.settings = OrchestrationSettings(worker_auto_release=False)
    await env.work("pronto")
    await env.report()
    assert env.release_of() == (None, None)
    assert not env.release_timer_on()


async def test_presence_resting_after_settle(env):
    # The report is written in the middle of the turn: the settlement already says it rests.
    pause = env.hold()
    await env.sessions.send(WORKER, "faça")
    await wait_until(pause.reached.is_set)
    await env.settle()
    assert env.worker_row()["presence"] == "working"

    await env.report()

    assert env.worker_row()["presence"] == "resting"
    # Working: the count has not started.
    assert env.release_of() == ("armed", None)
    pause.release.set()


# --- Working and resting ----------------------------------------------------------------------------------


async def test_report_inside_the_turn_waits_for_the_rest(env):
    pause = env.hold()
    await env.sessions.send(WORKER, "faça")
    await wait_until(pause.reached.is_set)
    await env.settle()
    await env.report()
    assert env.release_of() == ("armed", None)
    assert not env.release_timer_on()

    pause.release.set()
    await env.until_idle()
    await env.advance(1.5)

    state, deadline = env.release_of()
    assert state == "armed" and deadline == int(env.clock.now) + GRACE


async def test_turn_suspends_and_rest_restarts(env):
    start = await finish_idle(env)
    assert env.release_of() == ("armed", start + GRACE)

    await env.advance(60)
    pause = env.hold()
    await env.sessions.send(WORKER, "mais uma coisa")
    await wait_until(pause.reached.is_set)
    await env.settle()
    # A turn began: the count is suspended, and no timer is left to close it.
    assert env.release_of() == ("armed", None)
    assert not env.release_timer_on()

    await env.advance(30)
    pause.release.set()
    await env.until_idle()
    await env.advance(1.5)

    state, deadline = env.release_of()
    assert state == "armed" and deadline == int(env.clock.now) + GRACE
    assert deadline > start + GRACE  # it started over, it was not the old one
    assert env.closed == []


async def test_fire_rechecks_turn(env):
    start = await finish_idle(env)
    # A turn begins whose start the observation has not seen yet (its event is still on the way).
    env.on_event = lambda event: None
    pause = env.hold()
    await env.sessions.send(WORKER, "ainda trabalho")
    await wait_until(pause.reached.is_set)
    assert env.release_of() == ("armed", start + GRACE)

    await env.advance(GRACE + 1)

    # The deadline came, the records still said resting, the conversation did not: it is not closed.
    assert env.closed == []
    assert env.release_of() == ("armed", None)
    assert env.session_finished() is False
    pause.release.set()


async def test_fires_once_closes_silently(env):
    start = await finish_idle(env)
    finished: list = []
    env.sessions._on_finished = lambda *args: finished.append(args)
    messages = env.rows("SELECT COUNT(*) AS n FROM orch_messages")[0]["n"]

    await env.advance(GRACE - 1)
    assert env.closed == [] and env.release_of() == ("armed", start + GRACE)
    await env.advance(2)

    assert env.closed == [WORKER]
    assert env.release_of()[0] == "released"
    assert env.session_finished() is True
    # No Entrega, no summary, no mail to anyone.
    assert finished == []
    assert env.rows("SELECT COUNT(*) AS n FROM orch_messages")[0]["n"] == messages
    # The Dispatch is as it was settled, and the timer does not come back.
    assert env.dispatch_row()["status"] == "completed"
    await env.advance(10 * GRACE)
    assert env.closed == [WORKER]
    assert not env.release_timer_on()


async def test_a_turn_that_begins_before_closing_defers_it(env):
    start = await finish_idle(env)
    # The deadline was read as due, and a turn begins before the conversation is closed: the
    # last look (`release`) sees it, and nothing is closed.
    pause = env.hold()
    await env.sessions.send(WORKER, "ainda trabalho")
    await wait_until(pause.reached.is_set)
    await env.settle()  # the observation of that start clears the deadline: it has to come before the one set here
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("UPDATE orch_workers SET auto_release_at = ? WHERE dispatch_id = 'ctx_w'", (start,))

    receipt = await env.service.workers.release(None, {"dispatch": "ctx_w"}, person=True, auto=True)

    assert receipt["result"] == "deferred"
    assert env.closed == [] and env.session_finished() is False
    assert env.release_of() == ("armed", None)
    pause.release.set()


async def test_a_deferred_release_leaves_the_count_to_start_again_at_the_next_rest(env):
    """The turn that defers the closing began while the state was `requested`: the observation looked at
    that start then and dropped the conversation. The deferral has to watch it again, or nobody hears
    the rest that restarts the count."""
    start = await finish_idle(env)
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("UPDATE orch_workers SET auto_release_at = ? WHERE dispatch_id = 'ctx_w'", (start,))
    real_run = env.service.run
    began: list[bool] = []
    pause = env.hold()

    async def run(work):
        result = await real_run(work)
        if isinstance(result, dict) and result.get("result") == "released" and not began:
            began.append(True)
            # The turn starts after `requested` was written, and the observation hears it in that state.
            await env.sessions.send(WORKER, "ainda trabalho")
            await wait_until(pause.reached.is_set)
            await env.settle()
        return result

    env.service.run = run
    receipt = await env.service.workers.release(None, {"dispatch": "ctx_w"}, person=True, auto=True)
    env.service.run = real_run
    assert receipt["result"] == "deferred"
    assert env.release_of() == ("armed", None)

    await env.advance(30)
    pause.release.set()
    await env.until_idle()
    await env.advance(1.5)

    state, deadline = env.release_of()
    assert state == "armed" and deadline == int(env.clock.now) + GRACE
    assert env.closed == []


async def test_an_error_after_the_report_does_not_make_the_observation_forget_the_armed_worker(env):
    await finish_idle(env)
    env.queue(WORKER, [init_message("s"), LIMIT])
    await env.sessions.send(WORKER, "mais uma coisa")
    await wait_until(lambda: env.sessions.get(WORKER).state == "error")
    await env.settle()
    # The armed worker stays watched through the error (a turn would start a fresh watch, but the
    # rest of a turn that began inside the error is only heard by one that was kept).
    assert WORKER in env.service.turnstops._watches

    await env.advance(30)
    await env.work("pronto de novo")
    await env.advance(1.5)

    state, deadline = env.release_of()
    assert state == "armed" and deadline == int(env.clock.now) + GRACE


async def test_the_silent_turn_warning_does_not_make_the_observation_forget_the_armed_worker(env):
    pause = env.hold()
    await env.sessions.send(WORKER, "faça")
    await wait_until(pause.reached.is_set)
    await env.settle()
    await env.report()  # armed, still inside the turn
    assert env.release_of() == ("armed", None)

    await env.advance(11 * 60)  # the silent-turn look finds no open Dispatch
    pause.release.set()
    await env.until_idle()
    await env.advance(1.5)

    state, deadline = env.release_of()
    assert state == "armed" and deadline == int(env.clock.now) + GRACE


async def test_a_retained_worker_is_not_closed(env):
    await env.work("pronto")
    await env.service.workers.keep_open(None, {"dispatch": "ctx_w"}, person=True)
    await env.report()
    assert env.release_of() == ("retained", None)
    await env.advance(10 * GRACE)
    assert env.closed == []


# --- The person: "Manter aberta" and "Permitir fechar sozinha" ---------------------------------------------


async def test_person_keep_open_and_allow_again(env):
    start = await finish_idle(env)

    kept = await env.service.autorelease.keep_open_by_person("ctx_w", True)

    assert kept["keptOpen"] is True and kept["keptOpenBy"] == "user_kept"
    worker = env.worker_row()
    assert (worker["release_state"], worker["retained_reason"], worker["auto_release_at"]) == (
        "retained", "user_kept", None,
    )
    await env.advance(GRACE * 3)
    assert env.closed == []
    # Asking again, as the coordinator does, does not weaken what the person chose.
    again = await env.service.workers.keep_open(None, {"dispatch": "ctx_w"}, person=True)
    assert again["reason"] == "user_kept"

    allowed = await env.service.autorelease.keep_open_by_person("ctx_w", False)

    assert allowed["keptOpen"] is False
    now = int(env.clock.now)
    assert env.release_of() == ("armed", now + GRACE)
    assert env.worker_row()["retained_reason"] is None
    assert now > start
    await env.advance(GRACE + 1)
    assert env.closed == [WORKER] and env.release_of()[0] == "released"


async def test_allow_while_the_session_works_waits_for_the_rest(env):
    await env.work("pronto")
    await env.report()
    await env.service.autorelease.keep_open_by_person("ctx_w", True)
    pause = env.hold()
    await env.sessions.send(WORKER, "ainda")
    await wait_until(pause.reached.is_set)
    await env.settle()

    await env.service.autorelease.keep_open_by_person("ctx_w", False)

    assert env.release_of() == ("armed", None)
    pause.release.set()
    await env.until_idle()
    await env.advance(1.5)
    assert env.release_of()[1] == int(env.clock.now) + GRACE


async def test_keep_open_before_it_finishes_keeps_it_open(env):
    await env.work("pronto")

    await env.service.autorelease.keep_open_by_person("ctx_w", True)
    await env.report()

    assert env.release_of() == ("retained", None)
    await env.advance(GRACE * 3)
    assert env.closed == []


async def test_allowing_before_it_finishes_lets_the_report_arm_it(env):
    await env.work("pronto")
    await env.service.autorelease.keep_open_by_person("ctx_w", True)

    await env.service.autorelease.keep_open_by_person("ctx_w", False)
    assert env.release_of() == (None, None)  # nothing to close yet
    await env.report()

    assert env.release_of()[0] == "armed"


async def test_the_coordinator_cannot_stop_a_worker_the_person_kept(env):
    await env.work("pronto")
    await env.service.autorelease.keep_open_by_person("ctx_w", True)
    with pytest.raises(OrchestrationError) as caught:
        await env.service.workers.stop(COORD, {"dispatch": "ctx_w"}, person=True)
    assert caught.value.code == "terminal_kept_open"


async def test_the_person_stops_a_worker_they_kept_open(env):
    await env.work("pronto")
    await env.service.autorelease.keep_open_by_person("ctx_w", True)

    receipt = await env.service.workers.stop(None, {"dispatch": "ctx_w"}, person=True, override_kept=True)

    assert receipt["state"] == "stopped" and receipt["processAction"] == "closed"


# --- A restart --------------------------------------------------------------------------------------------


class Restarted:
    """The backend after a restart: new sessions and a new service over the same records."""

    def __init__(self, env: AutoEnv) -> None:
        self.factory = FakeAgentFactory(script=lambda content: text_turn("s", "ok"))
        self.sessions = SessionManager(
            env.db_path, lambda event: None, agent_factory=self.factory,
            history_exists=lambda session_id, cwd: False,
        )
        self.service = OrchestrationService(
            env.db_path, self.sessions, lambda: OrchestrationSettings(), clock=env.clock
        )
        self.timers = ManualTimers(env.clock)
        self.service.autorelease.schedule = self.timers.schedule
        self.closed: list[str] = []
        real = self.sessions.close_silently

        async def spy(session_id, **kwargs):
            self.closed.append(session_id)
            await real(session_id, **kwargs)

        self.sessions.close_silently = spy

    async def start(self) -> None:
        await self.service.autorelease.start()
        await self.service.autorelease.settled()

    async def close(self) -> None:
        await self.service.aclose()
        await self.sessions.shutdown()


@pytest.fixture
async def restarted(env):
    after = Restarted(env)
    yield after
    await after.close()


def settled_armed(env: AutoEnv, deadline: int | None) -> None:
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute(
            "UPDATE orch_dispatches SET status = 'completed' WHERE id = 'ctx_w'"
        )
        conn.execute(
            "UPDATE orch_workers SET state = 'succeeded', release_state = 'armed',"
            " auto_release_at = ? WHERE dispatch_id = 'ctx_w'", (deadline,),
        )


async def test_restart_fires_overdue_once(env, restarted):
    settled_armed(env, int(env.clock.now) - 10)

    await restarted.start()

    assert restarted.closed == [WORKER]
    assert env.release_of()[0] == "released"
    await restarted.start()
    assert restarted.closed == [WORKER]


async def test_restart_reschedules_pending(env, restarted):
    settled_armed(env, int(env.clock.now) + 50)

    await restarted.start()

    assert restarted.closed == []
    [timer] = restarted.timers.pending()
    assert timer.due == env.clock.now + 50
    await restarted.timers.advance(49, restarted.service.autorelease.settled)
    assert restarted.closed == []
    await restarted.timers.advance(2, restarted.service.autorelease.settled)
    assert restarted.closed == [WORKER] and env.release_of()[0] == "released"


async def test_restart_gives_the_count_to_a_worker_that_was_working(env, restarted):
    # It was armed in the middle of a turn, and the backend went down: nothing runs it now.
    settled_armed(env, None)

    await restarted.start()

    assert env.release_of() == ("armed", int(env.clock.now) + GRACE)
    [timer] = restarted.timers.pending()
    assert timer.due == env.clock.now + GRACE


async def test_overdue_with_the_setting_off_is_not_closed(env, restarted):
    settled_armed(env, int(env.clock.now) - 10)
    restarted.service._settings = lambda: OrchestrationSettings(worker_auto_release=False)

    await restarted.start()

    assert restarted.closed == []
    assert env.release_of() == ("armed", None)


# --- A deleted conversation ---------------------------------------------------------------------------------


async def test_deleted_worker_conversation_fails_dispatch(env):
    await env.work("pronto")
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("DELETE FROM sessions WHERE session_id = ?", (WORKER,))

    env.service.on_sessions_changed({WORKER})
    await env.settle()

    dispatch = env.dispatch_row()
    assert (dispatch["status"], dispatch["termination_reason"], dispatch["failure_count"]) == (
        "failed", "operator_close", 1,
    )
    worker = env.worker_row()
    assert (worker["state"], worker["stage"]) == ("failed", "operator_close")
    assert env.rows("SELECT status FROM orch_tasks WHERE id = 'task_a'")[0]["status"] == "ready"
    [report] = env.reports()
    assert_report(report, subject=texts.SUBJECT_WORKER_LOST, reason="lost")
    # Doing it again changes nothing.
    env.service.on_sessions_changed({WORKER})
    await env.settle()
    assert env.dispatch_row()["failure_count"] == 1 and len(env.reports()) == 1


async def test_deleted_conversation_of_a_settled_worker_is_only_closing(env):
    await finish_idle(env)
    told = env.reports()
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("DELETE FROM sessions WHERE session_id = ?", (WORKER,))

    env.service.on_sessions_changed({WORKER})
    await env.settle()

    assert env.dispatch_row()["status"] == "completed" and env.dispatch_row()["failure_count"] == 0
    assert env.reports() == told
    # What was armed ends as released: there is nothing left to close.
    await env.advance(GRACE + 1)
    assert env.release_of()[0] == "released"


async def test_restart_finds_the_conversation_deleted_meanwhile(env, restarted):
    await env.work("pronto")
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("DELETE FROM sessions WHERE session_id = ?", (WORKER,))

    await restarted.service.turnstops.start(held=set())

    assert env.dispatch_row()["termination_reason"] == "operator_close"
    assert len(env.reports()) == 1
