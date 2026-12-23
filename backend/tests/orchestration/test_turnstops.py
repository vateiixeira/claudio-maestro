"""Watching the sessions of the workers (REF 5): what is reported to the coordinator when a worker
stops, when it is not, and what a restart leaves.

Real conversations on a scripted fake agent, and an injected clock: the timers of the observation
are manual, so a test moves the time by hand and nothing here waits for the real one."""

import asyncio
import json
from collections.abc import Callable
from contextlib import ExitStack, closing

import pytest
from claude_agent_sdk import RateLimitEvent
from claude_agent_sdk.types import RateLimitInfo

from claudio_maestro import db
from claudio_maestro.agent.fake import (
    FailStep,
    FakeAgentClient,
    FakeAgentFactory,
    PauseStep,
    init_message,
    text_turn,
    tool_turn,
)
from claudio_maestro.orchestration import (
    OrchestrationService,
    OrchestrationSettings,
    texts,
    turnstops,
)
from claudio_maestro.orchestration.preamble import build_preamble
from claudio_maestro.orchestration.store.messages import insert_message, mark_chat_send
from claudio_maestro.orchestration.store.questions import create_question
from claudio_maestro.orchestration.store.workers import abandon, stable_report_id
from claudio_maestro.sessions import SessionManager
from orchestration.helpers import insert_dispatch, insert_task, insert_worker
from orchestration.rpc_env import COORD, OTHER, WORKER
from orchestration.test_delivery import MailEnv, wait_until

pytestmark = pytest.mark.anyio

WORKER_NAME = f"maestro_session_id:{WORKER}"
TASK = texts.task_label("t", "task_a")
LIMIT = RateLimitEvent(
    rate_limit_info=RateLimitInfo(status="rejected", resets_at=1790000000, rate_limit_type="five_hour"),
    uuid="r", session_id="s",
)


class _Timer:
    def __init__(self, due: float, order: int, callback: Callable[[], None]) -> None:
        self.due, self.order, self.callback = due, order, callback
        self.cancelled = self.fired = False

    def cancel(self) -> None:
        self.cancelled = True


class ManualTimers:
    """The timers of the observation on the injected clock: they fire when a test moves the time."""

    def __init__(self, clock) -> None:
        self.clock = clock
        self._timers: list[_Timer] = []

    def schedule(self, seconds: float, callback: Callable[[], None]) -> _Timer:
        timer = _Timer(self.clock.now + seconds, len(self._timers), callback)
        self._timers.append(timer)
        return timer

    def pending(self) -> list[_Timer]:
        return [t for t in self._timers if not t.cancelled and not t.fired]

    async def advance(self, seconds: float, settle: Callable) -> None:
        """Move the clock, firing each timer at its own moment, and let what it set off finish."""
        target = self.clock.now + seconds
        while True:
            due = sorted((t for t in self.pending() if t.due <= target), key=lambda t: (t.due, t.order))
            if not due:
                break
            timer = due[0]
            timer.fired = True
            self.clock.now = max(self.clock.now, timer.due)
            timer.callback()
            await settle()
        self.clock.now = target
        await settle()


class TurnEnv(MailEnv):
    """The mail environment with the observation of the workers listening, a clock that only moves
    when told, and one script of turns for each conversation."""

    def __init__(self, tmp_path) -> None:
        super().__init__(tmp_path)
        self.timers = ManualTimers(self.clock)
        self.service.turnstops.schedule = self.timers.schedule
        self.on_event = self.service.on_session_event
        self.queues: dict[str, list] = {}
        self.sessions._agent_factory = self._build_client

    def _build_client(self, options) -> FakeAgentClient:
        session_id = options.session_id

        def script(content):
            queue = self.queues.get(session_id)
            return queue.pop(0) if queue else text_turn("s", "ok")

        client = FakeAgentClient(options, script, self.factory.connect_error, self.factory.server_info)
        self.factory.clients.append(client)
        return client

    def scenario(self) -> None:
        super().scenario()
        with closing(self.conn()) as conn, db.transaction(conn):
            insert_worker(conn, "ctx_w", "ready")

    # --- Driving the conversations ---------------------------------------------------------------

    def queue(self, session_id: str, steps: list) -> None:
        self.queues.setdefault(session_id, []).append(steps)

    def hold(self, session_id: str = WORKER) -> PauseStep:
        """The next turn of the conversation stops half way until the test releases it."""
        pause = PauseStep()
        done = text_turn("s", "ok")
        self.queue(session_id, [*done[:2], pause, *done[2:]])
        return pause

    def client(self, session_id: str = WORKER) -> FakeAgentClient:
        return [c for c in self.factory.clients if c.options.session_id == session_id][-1]

    async def until_idle(self, session_id: str = WORKER, said: str | None = None) -> None:
        def idle() -> bool:
            facts = self.sessions.worker_facts(session_id)
            return (
                facts is not None and facts["state"] == "idle"
                and (said is None or facts["last_output"] == said)
            )

        await wait_until(idle)
        await self.settle()

    async def work(self, said: str = "Terminei a leitura.", session_id: str = WORKER) -> None:
        """A whole turn of the conversation that ends saying `said`."""
        self.queue(session_id, text_turn("s", said))
        await self.sessions.send(session_id, "faça")
        await self.until_idle(session_id, said)

    async def settle(self) -> None:
        for _ in range(3):
            await self.service.turnstops.settled()
            await self.service.delivery.settled()
            await asyncio.sleep(0)

    async def advance(self, seconds: float) -> None:
        await self.timers.advance(seconds, self.settle)

    # --- Looking at the records ------------------------------------------------------------------

    def reports(self) -> list[dict]:
        return self.rows(
            "SELECT * FROM orch_messages WHERE to_address = 'run:run_a' AND from_address LIKE 'maestro:%'"
            " ORDER BY sequence"
        )

    def wakes(self) -> list[dict]:
        return self.rows(
            "SELECT * FROM orch_messages WHERE to_address = 'dispatch:ctx_w'"
            " AND from_address LIKE 'maestro:%' ORDER BY sequence"
        )

    def worker_row(self, dispatch_id: str = "ctx_w") -> dict:
        return self.rows("SELECT * FROM orch_workers WHERE dispatch_id = ?", dispatch_id)[0]

    def dispatch_row(self, dispatch_id: str = "ctx_w") -> dict:
        return self.rows("SELECT * FROM orch_dispatches WHERE id = ?", dispatch_id)[0]

    def event(self, session_id: str, kind: str, **data) -> None:
        """An event of the session, as the manager publishes it."""
        self.service.on_session_event({"session_id": session_id, "seq": 1, "type": kind, "data": data})


@pytest.fixture
async def env(tmp_path):
    environment = TurnEnv(tmp_path)
    environment.scenario()
    yield environment
    await environment.service.aclose()
    await environment.sessions.shutdown()


def assert_report(report: dict, *, subject: str, reason: str, prefix: str = "msg_stop") -> None:
    assert report["type"] == "escalation" and report["priority"] == "high"
    assert report["subject"] == subject
    assert report["from_address"] == "maestro:ctx_w" and report["to_address"] == "run:run_a"
    assert report["id"].startswith(prefix + "_") and len(report["id"]) == len(prefix) + 13
    assert json.loads(report["payload"]) == {
        "taskId": "task_a", "dispatchId": "ctx_w", "handle": WORKER_NAME, "stopReason": reason,
    }


# --- The first turn ---------------------------------------------------------------------------------


def brief(dispatch_id: str = "ctx_w") -> str:
    return build_preamble(
        coordinator_session_id=COORD, worker_session_id=WORKER, task_id="task_a",
        dispatch_id=dispatch_id, spec="Faça", can_dispatch_sub_workers=True, unread_mail=False,
        base_drift=None,
    )


async def brief_turn(env, text: str | None = None) -> None:
    """The turn a message opens in the conversation of the worker: its briefing, or `text`."""
    pause = env.hold()
    await env.sessions.send(WORKER, text or brief())
    await wait_until(pause.reached.is_set)
    await env.service.turnstops.settled()
    pause.release.set()


async def test_turn_started_marks_ready(env):
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("UPDATE orch_dispatches SET status = 'pending' WHERE id = 'ctx_w'")
        conn.execute("UPDATE orch_workers SET state = 'starting' WHERE dispatch_id = 'ctx_w'")

    await brief_turn(env)

    assert env.dispatch_row()["status"] == "dispatched"
    worker = env.worker_row()
    assert (worker["state"], worker["stage"], worker["presence"]) == ("ready", "input_accepted", "working")
    assert worker["rest_generation"] == 1


async def test_a_start_that_was_unknown_is_proven_by_its_turn(env):
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("UPDATE orch_dispatches SET status = 'pending' WHERE id = 'ctx_w'")
        conn.execute("UPDATE orch_workers SET state = 'start_unknown' WHERE dispatch_id = 'ctx_w'")
        conn.execute("UPDATE orch_tasks SET status = 'blocked' WHERE id = 'task_a'")

    # Another turn of the conversation, and the briefing of another Dispatch, prove nothing.
    for other in ("oi, é a pessoa", brief("ctx_old")):
        await brief_turn(env, other)
        assert env.worker_row()["state"] == "start_unknown"
        await wait_until(lambda: env.sessions.worker_facts(WORKER)["state"] == "idle")

    await brief_turn(env)

    assert env.worker_row()["state"] == "ready" and env.dispatch_row()["status"] == "dispatched"
    assert env.rows("SELECT status FROM orch_tasks WHERE id = 'task_a'")[0]["status"] == "dispatched"


async def test_a_conversation_that_is_not_a_worker_leaves_nothing_behind(env):
    await env.sessions.send(COORD, "oi")
    await wait_until(lambda: env.sessions.worker_facts(COORD)["state"] == "idle")
    await env.settle()

    assert env.service.turnstops._watches == {}
    assert env.timers.pending() == []
    assert env.reports() == []


# --- Rest ------------------------------------------------------------------------------------------


async def test_rest_without_report_escalates_after_quiet_once(env):
    await env.work("Terminei a leitura.")
    await env.advance(1.4)
    assert env.reports() == []

    await env.advance(0.2)
    [report] = env.reports()
    assert_report(report, subject=texts.SUBJECT_STOP_WITHOUT_REPORT, reason="finished", prefix="msg_rest")
    assert report["id"] == stable_report_id("msg_rest", "ctx_w", 2)  # the turn, then the rest
    assert report["body"] == texts.stop_without_report(
        worker=WORKER_NAME, task=TASK, dispatch_id="ctx_w", last_output="Terminei a leitura."
    )
    worker = env.worker_row()
    assert (worker["presence"], worker["rest_generation"]) == ("resting", 2)
    assert worker["quiet_until_mail"] == report["sequence"] and worker["last_report_at"] == 1001
    # Nothing was stopped or settled: the Dispatch is still open.
    assert env.dispatch_row()["status"] == "dispatched" and worker["state"] == "ready"
    # The coordinator is told in its conversation, as mail that asks for action.
    await wait_until(lambda: env.sent(COORD))
    assert "Assunto: Worker parou sem relatar" in env.sent(COORD)[0]
    await env.advance(60)
    assert len(env.reports()) == 1


async def test_rest_cancelled_when_turn_resumes_within_quiet(env):
    await env.work("primeiro")
    await env.advance(1.0)
    pause = env.hold()
    await env.sessions.send(WORKER, "mais")
    await wait_until(pause.reached.is_set)

    await env.advance(5)
    assert env.reports() == []  # it is working again: the rest that was coming never was

    pause.release.set()
    await env.until_idle()
    await env.advance(1.6)
    [report] = env.reports()
    assert report["id"] == stable_report_id("msg_rest", "ctx_w", 3)  # two turns, then the rest


def arrange_question(env: TurnEnv, stack: ExitStack) -> None:
    with closing(env.conn()) as conn, db.transaction(conn):
        create_question(conn, "run_a", "ctx_w", WORKER, "Posso mexer no schema?", None)


def arrange_rejected_report(env: TurnEnv, stack: ExitStack) -> None:
    # A `worker_done` the Dispatch refused leaves it open, but the worker did try to report.
    with closing(env.conn()) as conn, db.transaction(conn):
        insert_message(
            conn, run_id="run_a", from_address="dispatch:ctx_w", to_address="run:run_a",
            subject="pronto", body="acabei", type="worker_done",
        )


def arrange_already_reported(env: TurnEnv, stack: ExitStack) -> None:
    with closing(env.conn()) as conn, db.transaction(conn):
        insert_message(
            conn, run_id="run_a", from_address="dispatch:ctx_w", to_address="run:run_a",
            subject="parcial", body="falta pouco", type="status",
        )


def arrange_open_helper(env: TurnEnv, stack: ExitStack) -> None:
    with closing(env.conn()) as conn, db.transaction(conn):
        insert_task(conn, "task_h", status="dispatched")
        insert_dispatch(
            conn, "ctx_h", task_id="task_h", assignee_session_id=OTHER, status="dispatched",
            creator_dispatch_id="ctx_w",
        )


def arrange_background_task(env: TurnEnv, stack: ExitStack) -> None:
    real = env.sessions.worker_facts
    env.sessions.worker_facts = lambda session_id: {**real(session_id), "subagents_running": True}
    stack.callback(setattr, env.sessions, "worker_facts", real)


def arrange_waiting_for_mail(env: TurnEnv, stack: ExitStack) -> None:
    stack.enter_context(env.service.listen(["dispatch:ctx_w"], WORKER))  # a blocking `check --wait`


@pytest.mark.parametrize(
    "arrange",
    [
        arrange_question, arrange_rejected_report, arrange_already_reported, arrange_open_helper,
        arrange_background_task, arrange_waiting_for_mail,
    ],
)
async def test_deliberate_rest_not_reported(env, arrange):
    pause = env.hold()
    await env.sessions.send(WORKER, "faça")
    await wait_until(pause.reached.is_set)
    await env.service.turnstops.settled()  # the start of the turn was seen

    with ExitStack() as stack:
        arrange(env, stack)
        pause.release.set()
        await env.until_idle()
        await env.advance(5)

        assert env.reports() == []
        # It rests all the same: only the report is left out.
        assert env.worker_row()["presence"] == "resting" and env.dispatch_row()["status"] == "dispatched"


async def test_later_rests_quiet_until_coordinator_writes(env):
    await env.work("um")
    await env.advance(2)
    [first] = env.reports()

    # The worker keeps resting after turns of its own: the coordinator already knows.
    for said in ("dois", "tres"):
        await env.work(said)
        await env.advance(2)
    assert [r["id"] for r in env.reports()] == [first["id"]]

    # The coordinator writes to it: the next rest is news again.
    env.queue(WORKER, text_turn("s", "quatro"))
    await env.post("dispatch:ctx_w", "continue", from_address="run:run_a", type="handoff")
    await env.until_idle(WORKER, "quatro")
    await env.advance(2)

    reports = env.reports()
    assert len(reports) == 2 and reports[1]["id"] != first["id"]
    assert "quatro" in reports[1]["body"]
    # What the Maestro wrote to the worker itself does not count as the coordinator writing.
    await env.work("cinco")
    await env.advance(2)
    assert len(env.reports()) == 2


# --- Failures --------------------------------------------------------------------------------------


async def test_request_error_escalates_dispatch_stays_open(env):
    env.queue(WORKER, [init_message("s"), FailStep()])
    await env.sessions.send(WORKER, "faça")
    await wait_until(lambda: env.sessions.get(WORKER).state == "error")
    await env.settle()

    error = env.sessions.get(WORKER).error
    [report] = env.reports()
    assert_report(report, subject=texts.SUBJECT_STOP_ON_ERROR, reason="error")
    assert report["body"] == texts.worker_error(worker=WORKER_NAME, task=TASK, error=error, detail=None)
    assert env.dispatch_row()["status"] == "dispatched"
    assert (env.worker_row()["state"], env.worker_row()["presence"]) == ("ready", "resting")

    # No rest follows an error, and the same failure again is the same report.
    await env.advance(60)
    env.event(WORKER, "session.state", state="error", error=error, error_kind="error")
    await env.settle()
    assert len(env.reports()) == 1


async def test_a_conversation_that_cannot_connect_reports_once_until_written_to(env):
    env.queue(WORKER, [init_message("s"), FailStep()])
    await env.sessions.send(WORKER, "faça")
    await wait_until(lambda: env.sessions.get(WORKER).state == "error")
    await env.settle()
    assert len(env.reports()) == 1

    # Every attempt to connect fails and the state flips: still one report for the same silence.
    for _ in range(4):
        env.event(WORKER, "session.state", state="error", error="falha ao conectar", error_kind="connect")
        await env.settle()
    assert len(env.reports()) == 2  # a failure of another kind is news, once
    assert env.dispatch_row()["status"] == "dispatched"

    # The coordinator writes and the connection fails again: that is news again, once.
    env.post_quietly("dispatch:ctx_w", "tente", from_address="run:run_a", type="handoff")
    for _ in range(3):
        env.event(WORKER, "session.state", state="error", error="falha ao conectar", error_kind="connect")
        await env.settle()
    assert len(env.reports()) == 3


async def test_process_exit_escalates_and_mail_restarts(env):
    await env.work("pronto")
    env.client().die()
    await wait_until(lambda: env.sessions.get(WORKER).state == "error")
    await env.settle()

    error = env.sessions.get(WORKER).error
    [report] = env.reports()  # the rest that was coming is not: the process went away
    assert_report(report, subject=texts.SUBJECT_WORKER_EXITED, reason="exited")
    assert report["body"] == texts.worker_exited(
        worker=WORKER_NAME, task=TASK, cause=error.rstrip("."), dispatch_id="ctx_w"
    )
    assert "Uma mensagem a reinicia" in report["body"]
    assert env.dispatch_row()["status"] == "dispatched" and env.worker_row()["presence"] == "gone"
    await env.advance(60)
    assert len(env.reports()) == 1

    # A message restarts it, as the report says.
    env.queue(WORKER, text_turn("s", "voltei"))
    await env.post("dispatch:ctx_w", "volte", from_address="run:run_a", type="handoff")
    await env.until_idle(WORKER, "voltei")
    assert "Assunto: volte" in env.sent(WORKER)[-1]
    assert env.worker_row()["presence"] == "working" or env.worker_row()["presence"] == "resting"
    assert env.worker_row()["state"] == "ready"


async def test_person_finishing_unsettled_worker_fails_dispatch_operator_close(env):
    await env.work("pronto")
    await env.sessions.update(WORKER, finished=True)
    await env.settle()

    dispatch = env.dispatch_row()
    assert (dispatch["status"], dispatch["termination_reason"], dispatch["failure_count"]) == (
        "failed", "operator_close", 1,
    )
    assert dispatch["last_failure"] == texts.OPERATOR_CLOSE_FAILURE
    worker = env.worker_row()
    assert (worker["state"], worker["stage"]) == ("failed", "operator_close")
    assert env.rows("SELECT status FROM orch_tasks WHERE id = 'task_a'")[0]["status"] == "ready"
    [report] = env.reports()
    assert_report(report, subject=texts.SUBJECT_WORKER_LOST, reason="lost")
    assert report["body"] == texts.worker_closed(
        worker=WORKER_NAME, task=TASK, task_id="task_a", dispatch_id="ctx_w", breaker=False
    )
    assert "worker-start --task task_a --retry-of ctx_w" in report["body"]
    # The rest that was waiting is not reported: the Dispatch is over.
    await env.advance(60)
    assert len(env.reports()) == 1


async def test_the_third_close_by_the_person_opens_the_breaker(env):
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("UPDATE orch_dispatches SET failure_count = 2 WHERE id = 'ctx_w'")
    await env.work("pronto")
    await env.sessions.update(WORKER, finished=True)
    await env.settle()

    assert env.dispatch_row()["status"] == "circuit_broken"
    [report] = env.reports()
    assert texts.DISPATCH_FAILED_BREAKER in report["body"]


async def test_what_the_maestro_closes_itself_is_not_the_person_finishing(env):
    await env.work("pronto")
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("UPDATE orch_workers SET state = 'stopping' WHERE dispatch_id = 'ctx_w'")

    await env.sessions.close_silently(WORKER)
    await env.settle()

    assert env.dispatch_row()["status"] == "dispatched" and env.dispatch_row()["failure_count"] == 0
    assert env.reports() == []


async def test_finishing_a_settled_worker_is_only_closing(env):
    await env.work("pronto")
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("UPDATE orch_dispatches SET status = 'completed' WHERE id = 'ctx_w'")
        conn.execute("UPDATE orch_workers SET state = 'succeeded' WHERE dispatch_id = 'ctx_w'")

    await env.sessions.update(WORKER, finished=True)
    await env.advance(5)

    assert env.dispatch_row()["status"] == "completed" and env.dispatch_row()["failure_count"] == 0
    assert env.reports() == []


async def test_a_prompt_that_needs_a_person_is_reported_once(env):
    # A plan: the request for a tool is escalated by `approvals` (test_approvals.py).
    env.queue(WORKER, tool_turn("s", tool_name="ExitPlanMode", tool_input={"plan": "x"}, ask_permission=True))
    await env.sessions.send(WORKER, "rode ls")
    await wait_until(lambda: env.sessions.get(WORKER).state == "awaiting_decision")
    await env.settle()

    [report] = env.reports()
    assert_report(report, subject=texts.SUBJECT_STOP_NEEDS_INPUT, reason="needs_input")
    assert report["body"] == texts.needs_input(worker=WORKER_NAME, task=TASK)
    assert env.worker_row()["presence"] == "prompt"
    await env.advance(60 * 60)  # the clock does not run while a prompt holds the turn
    assert len(env.reports()) == 1

    session = env.sessions.get(WORKER)
    [prompt_id] = list(session.prompts)
    session.resolve_prompt(prompt_id, "approve")
    await env.until_idle()
    assert env.worker_row()["presence"] in ("working", "resting")


# --- Usage limit ----------------------------------------------------------------------------------


async def stop_at_the_usage_limit(env: TurnEnv) -> None:
    env.queue(WORKER, [init_message("s"), LIMIT])
    await env.sessions.send(WORKER, "faça")
    await wait_until(lambda: env.sessions.get(WORKER).state == "error")
    await env.settle()


async def test_usage_limit_escalates_and_reminds_after_30min(env):
    await stop_at_the_usage_limit(env)
    stopped_at = env.clock.now
    error = env.sessions.get(WORKER).error

    [first] = env.reports()
    assert_report(first, subject=texts.SUBJECT_USAGE_LIMIT, reason="usage_limit")
    assert first["body"] == texts.usage_limit(
        worker=WORKER_NAME, task=TASK, error=error, detail=None, resets_at=texts.utc_time(1790000000),
        task_id="task_a", dispatch_id="ctx_w",
    )
    assert env.dispatch_row()["status"] == "dispatched"  # the Maestro does not continue by itself

    await env.advance(29 * 60)
    assert len(env.reports()) == 1
    await env.advance(61)
    [_, reminder] = env.reports()
    assert_report(reminder, subject=texts.SUBJECT_USAGE_LIMIT_STILL, reason="usage_limit")
    assert reminder["body"] == texts.usage_limit_still(
        worker=WORKER_NAME, task=TASK, error=error, detail=None, since=texts.utc_time(stopped_at),
        another_reminder=True, task_id="task_a", dispatch_id="ctx_w",
    )

    # The chain has an end: the last reminder says so, and nothing comes after it.
    await env.advance(10 * 3600)
    reminders = env.reports()[1:]
    assert len(reminders) == turnstops.USAGE_LIMIT_MAX_REMINDERS
    assert texts.USAGE_LIMIT_STILL_LAST in reminders[-1]["body"]
    assert env.timers.pending() == []
    await env.advance(3600)
    assert len(env.reports()) == 1 + turnstops.USAGE_LIMIT_MAX_REMINDERS



async def test_a_second_usage_limit_after_a_new_turn_gets_its_own_reminders(env):
    await stop_at_the_usage_limit(env)
    env.queue(WORKER, text_turn("s", "voltei"))
    await env.sessions.send(WORKER, "continue")
    await env.until_idle(WORKER, "voltei")
    await env.advance(2)
    assert env.service.turnstops._watches[WORKER].limit is None
    with closing(env.conn()) as conn, db.transaction(conn):
        insert_message(
            conn, run_id="run_a", from_address=f"maestro_session_id:{COORD}",
            to_address="dispatch:ctx_w", subject="x", body="y", type="status",
        )

    await stop_at_the_usage_limit(env)
    assert [r["subject"] for r in env.reports()].count(texts.SUBJECT_USAGE_LIMIT) == 2
    await env.advance(31 * 60)

    stills = [r for r in env.reports() if r["subject"] == texts.SUBJECT_USAGE_LIMIT_STILL]
    assert len(stills) == 1

async def test_a_new_turn_disarms_the_usage_limit_reminders(env):
    await stop_at_the_usage_limit(env)
    assert env.timers.pending()

    env.queue(WORKER, text_turn("s", "voltei"))
    await env.sessions.send(WORKER, "continue")
    await env.until_idle(WORKER, "voltei")
    await env.advance(3 * 3600)

    assert [r["subject"] for r in env.reports() if r["subject"] == texts.SUBJECT_USAGE_LIMIT_STILL] == []


# --- No progress ---------------------------------------------------------------------------------


async def test_model_wait_10min_escalates_once_per_stretch(env):
    pause = env.hold()
    await env.sessions.send(WORKER, "faça")
    await wait_until(pause.reached.is_set)
    await env.settle()

    await env.advance(9 * 60)
    assert env.reports() == []
    await env.advance(61)
    [report] = env.reports()
    assert_report(report, subject=texts.SUBJECT_MODEL_WAIT, reason="model_wait")
    last = env.sessions.worker_facts(WORKER)["last_action"]
    assert report["body"] == texts.model_wait(
        worker=WORKER_NAME, task=TASK, minutes=10, last_line=last if isinstance(last, str) and last else None
    )
    assert env.dispatch_row()["status"] == "dispatched"  # nothing is stopped
    assert env.sessions.get(WORKER).state == "running"

    # The same silence is the same report, however long it lasts.
    await env.advance(60 * 60)
    assert len(env.reports()) == 1

    # Activity ends the stretch; the next silence is a new one.
    env.event(WORKER, "conversation.item", text="voltou")
    await env.advance(11 * 60)
    assert len(env.reports()) == 2 and env.reports()[1]["id"] != report["id"]
    pause.release.set()
    await env.until_idle()


async def test_a_running_tool_pauses_the_model_wait_clock(env):
    pause = env.hold()
    await env.sessions.send(WORKER, "faça")
    await wait_until(pause.reached.is_set)
    await env.settle()
    real = env.sessions.worker_facts
    env.sessions.worker_facts = lambda session_id: {**real(session_id), "tool_running": True}

    await env.advance(60 * 60)

    assert env.reports() == []
    env.sessions.worker_facts = real
    pause.release.set()
    await env.until_idle()


# --- A task left in the background ----------------------------------------------------------------


def updated(running: bool) -> dict:
    return {
        "state": "idle", "subagents_running": running,
        "background_items": [{"kind": "command", "label": "make", "since": 1}] if running else [],
    }


async def test_background_finished_wakes_worker_once(env):
    await env.work("deixei rodando")
    env.event(WORKER, "session.updated", **updated(True))
    env.event(WORKER, "session.updated", **updated(False))
    await env.advance(29.9)
    assert env.wakes() == []  # an agent that wakes itself has this long to do it

    env.queue(WORKER, text_turn("s", "li a saída"))
    await env.advance(0.2)
    [wake] = env.wakes()
    assert (wake["from_address"], wake["type"]) == ("maestro:ctx_w", "status")
    assert wake["subject"] == texts.SUBJECT_BACKGROUND_FINISHED and wake["body"] == texts.background_finished()
    await env.until_idle(WORKER, "li a saída")
    assert f"Assunto: {texts.SUBJECT_BACKGROUND_FINISHED}" in env.sent(WORKER)[-1]

    await env.advance(5 * 60)
    assert len(env.wakes()) == 1


async def test_background_finished_is_left_alone_when_the_agent_wakes_itself(env):
    await env.work("deixei rodando")
    env.event(WORKER, "session.updated", **updated(True))
    env.event(WORKER, "session.updated", **updated(False))
    await env.advance(10)

    env.queue(WORKER, text_turn("s", "continuei"))
    await env.sessions.send(WORKER, "acordei sozinho")
    await env.until_idle(WORKER, "continuei")
    await env.advance(5 * 60)

    assert env.wakes() == []


# --- After a restart ------------------------------------------------------------------------------


class Restarted:
    """The backend after a restart: new sessions and a new service over the same records."""

    def __init__(self, env: TurnEnv) -> None:
        self.factory = FakeAgentFactory(script=lambda content: text_turn("s", "ok"))
        self.sessions = SessionManager(
            env.db_path,
            self._hear,
            agent_factory=self.factory,
            history_exists=lambda session_id, cwd: any(
                c.options.session_id == session_id and c.sent for c in self.factory.clients
            ),
        )
        self.service = OrchestrationService(
            env.db_path, self.sessions, lambda: OrchestrationSettings(), clock=env.clock
        )
        self.timers = ManualTimers(env.clock)
        self.service.turnstops.schedule = self.timers.schedule
        # In the app the service is born after `reattach_all`: no event of the conversations
        # that came back reaches it until `turnstops.start()` has looked at them.
        self.deaf = False

    def _hear(self, event: dict) -> None:
        if not self.deaf:
            self.service.on_session_event(event)

    async def start(self, held: set[str] | None = None) -> None:
        """`turnstops.start()` as `app.py` calls it; the events of the sessions flow afterwards."""
        await self.service.turnstops.start(held)
        self.deaf = False

    def sent(self, session_id: str = COORD) -> list:
        return [
            content
            for client in self.factory.clients
            if client.options.session_id == session_id
            for content in client.sent
        ]

    async def close(self) -> None:
        await self.service.aclose()
        await self.sessions.shutdown()


@pytest.fixture
async def restarted(env):
    after = Restarted(env)
    yield after
    await after.close()


def cut_worker(env: TurnEnv) -> None:
    """A second worker, in the middle of a turn that the restart cut."""
    with closing(env.conn()) as conn, db.transaction(conn):
        insert_task(conn, "task_b", status="dispatched")
        insert_dispatch(conn, "ctx_x", task_id="task_b", assignee_session_id=OTHER, status="dispatched")
        insert_worker(conn, "ctx_x", "ready")
        conn.execute("UPDATE orch_workers SET presence = 'working' WHERE dispatch_id = 'ctx_x'")
        conn.execute("UPDATE sessions SET turn_open = 1 WHERE session_id = ?", (OTHER,))


async def test_restart_reconciles_without_duplicates(env, restarted):
    # Before the restart: a rest was reported and its card is in doubt (it was offered, and the
    # conversation of the coordinator was away).
    await env.sessions.update(COORD, finished=True)
    await env.work("Terminei a leitura.")
    await env.advance(2)
    [rest] = env.reports()
    cut_worker(env)
    with closing(env.conn()) as conn, db.transaction(conn):
        [row] = conn.execute("SELECT operation_id FROM orch_chat_sends").fetchall()
        mark_chat_send(conn, row["operation_id"], "offered")
        conn.execute("UPDATE sessions SET finished = 0 WHERE session_id = ?", (COORD,))
    before = env.worker_row()

    await restarted.service.turnstops.start(held=set())
    await restarted.service.delivery.start()
    await restarted.service.delivery.settled()  # it sees the card in doubt for the first time now

    # Only the conversation that did not come back is told: the rest report is not written again.
    [first, exited] = env.reports()
    assert first["id"] == rest["id"]
    assert_report_for(exited, "ctx_x", OTHER, "task_b", texts.SUBJECT_WORKER_EXITED, "exited")
    assert exited["body"] == texts.worker_exited(
        worker=f"maestro_session_id:{OTHER}", task=texts.task_label("t", "task_b"),
        cause=texts.RESTART_EXITED.format(cut=texts.RESTART_CUT_QUIT), dispatch_id="ctx_x",
    )
    assert env.worker_row() == before  # the one that rested is as it was
    gone = env.worker_row("ctx_x")
    assert gone["presence"] == "gone" and gone["state"] == "ready"
    assert env.dispatch_row("ctx_x")["status"] == "dispatched"
    # The process is proven gone and its coordinator told: a message may start it again.
    assert env.rows("SELECT turn_open FROM sessions WHERE session_id = ?", OTHER)[0]["turn_open"] == 0

    # The card in doubt comes back once, as a pointer, then the new report follows as a card.
    assert restarted.sent() == []
    env.clock.now += 61
    await restarted.service.delivery.deliver(COORD)
    await wait_until(lambda: len(restarted.sent()) == 2)
    assert restarted.sent()[0] == texts.POINTER.format(message_id=rest["id"], run_flag=" --run run_a")
    assert "Assunto: Worker saiu sem relatar" in restarted.sent()[1]
    assert "Terminei a leitura." not in "".join(map(str, restarted.sent()))
    await restarted.service.delivery.settled()
    assert env.send_states() == ["delivered", "delivered"]

    # Starting the observation again changes nothing: nothing is cut any more.
    await restarted.service.turnstops.start(held=set())
    assert len(env.reports()) == 2


def assert_report_for(
    report: dict, dispatch_id: str, session_id: str, task_id: str, subject: str, reason: str
) -> None:
    assert report["type"] == "escalation" and report["priority"] == "high"
    assert report["subject"] == subject and report["to_address"] == "run:run_a"
    assert json.loads(report["payload"]) == {
        "taskId": task_id, "dispatchId": dispatch_id, "handle": f"maestro_session_id:{session_id}",
        "stopReason": reason,
    }


async def attach_worker(
    env: TurnEnv, restarted: Restarted, *, hold: bool, presence: str
) -> PauseStep | None:
    """What `reattach_all` leaves of a worker: its conversation is in memory, with its client, and
    no event of it reaches the service until `start` (the turn is running, or it ended while the
    Maestro was away)."""
    restarted.deaf = True
    pause = PauseStep() if hold else None
    done = text_turn("s", "Terminei a leitura.")
    restarted.factory.script = lambda content: [*done[:2], pause, *done[2:]] if hold else done
    await restarted.sessions.send(WORKER, "faça")
    if hold:
        await wait_until(pause.reached.is_set)
        assert restarted.sessions.worker_facts(WORKER)["state"] == "running"
    else:
        await wait_until(lambda: restarted.sessions.worker_facts(WORKER)["state"] == "idle")
    # What the records said when the backend went down.
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("UPDATE orch_workers SET presence = ? WHERE dispatch_id = 'ctx_w'", (presence,))
    return pause


async def test_restart_watches_a_worker_that_came_back_running(env, restarted):
    pause = await attach_worker(env, restarted, hold=True, presence="resting")
    assert env.worker_row()["presence"] == "resting"  # not working: nothing has told the service

    # `reattach_all` returns only what it could not attach or kill: this one is not in it.
    await restarted.start(held=set())

    assert env.reports() == []
    assert env.worker_row()["presence"] == "working"  # aligned with what the conversation does
    assert env.rows("SELECT turn_open FROM sessions WHERE session_id = ?", WORKER)[0]["turn_open"] == 1
    # The clock of silence is armed again, and the rest after the turn is reported.
    await restarted.timers.advance(601, restarted.service.turnstops.settled)
    [stall] = env.reports()
    assert stall["subject"] == texts.SUBJECT_MODEL_WAIT
    pause.release.set()
    await wait_until(lambda: restarted.sessions.worker_facts(WORKER)["state"] == "idle")
    await restarted.service.turnstops.settled()
    await restarted.timers.advance(2, restarted.service.turnstops.settled)
    assert [r["subject"] for r in env.reports()][-1] == texts.SUBJECT_STOP_WITHOUT_REPORT
    assert env.worker_row()["presence"] == "resting"


async def test_restart_evaluates_the_rest_of_a_worker_that_finished_meanwhile(env, restarted):
    await attach_worker(env, restarted, hold=False, presence="working")
    assert env.reports() == []

    await restarted.start(held=set())
    await restarted.timers.advance(2, restarted.service.turnstops.settled)

    [rest] = env.reports()
    assert_report(rest, subject=texts.SUBJECT_STOP_WITHOUT_REPORT, reason="finished", prefix="msg_rest")
    assert "Terminei a leitura." in rest["body"]
    assert env.worker_row()["presence"] == "resting"


async def test_restart_remembers_that_the_worker_already_reported(env, restarted):
    await attach_worker(env, restarted, hold=False, presence="working")
    with closing(env.conn()) as conn, db.transaction(conn):
        insert_message(
            conn, run_id="run_a", from_address="dispatch:ctx_w", to_address="run:run_a",
            subject="parcial", body="falta pouco", type="status",
        )

    await restarted.start(held=set())
    await restarted.timers.advance(2, restarted.service.turnstops.settled)

    # It said where it was before the restart: the rest is not "stopped without reporting".
    assert env.reports() == []


async def test_restart_does_not_trust_a_held_session_nobody_drives(env, restarted):
    cut_worker(env)

    # The agentd still holds a process this backend could not attach or kill: it may still run.
    await restarted.service.turnstops.start(held={OTHER})

    [lost] = env.reports()
    assert_report_for(lost, "ctx_x", OTHER, "task_b", texts.SUBJECT_WORKER_LOST, "lost")
    assert env.worker_row("ctx_x")["presence"] == "gone"
    assert env.rows("SELECT turn_open FROM sessions WHERE session_id = ?", OTHER)[0]["turn_open"] == 1


async def test_restart_with_the_agentd_unreachable_says_the_agent_may_still_run(env, restarted):
    cut_worker(env)

    await restarted.service.turnstops.start(held=None)

    [lost] = env.reports()
    assert_report_for(lost, "ctx_x", OTHER, "task_b", texts.SUBJECT_WORKER_LOST, "lost")
    assert lost["body"] == texts.worker_lost(
        worker=f"maestro_session_id:{OTHER}", task=texts.task_label("t", "task_b"),
        cause=texts.RESTART_LOST.format(cut=texts.RESTART_CUT_CRASH), dispatch_id="ctx_x",
    )
    assert env.worker_row("ctx_x")["presence"] == "gone"
    # It may still be alive: nothing is done that would start a second process beside it.
    assert env.rows("SELECT turn_open FROM sessions WHERE session_id = ?", OTHER)[0]["turn_open"] == 1


async def test_restart_marks_an_unseen_start_as_unknown_once(env, restarted):
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("UPDATE orch_dispatches SET status = 'pending' WHERE id = 'ctx_w'")
        conn.execute("UPDATE orch_workers SET state = 'starting' WHERE dispatch_id = 'ctx_w'")

    await restarted.service.turnstops.start(held=set())
    await restarted.service.turnstops.start(held=set())

    worker = env.worker_row()
    assert (worker["state"], worker["stage"]) == ("start_unknown", "restart_unobserved")
    [report] = env.reports()
    assert_report(report, subject=texts.SUBJECT_START_UNCONFIRMED, reason="start_unconfirmed")
    assert report["body"] == texts.start_unconfirmed(worker=WORKER_NAME, task=TASK, dispatch_id="ctx_w")


async def test_restart_frees_a_stop_it_cut_so_the_worker_can_be_abandoned(env, restarted):
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute(
            "UPDATE orch_workers SET state = 'stopping', stage = 'stop_requested'"
            " WHERE dispatch_id = 'ctx_w'"
        )

    await restarted.service.turnstops.start(held=set())

    worker = env.worker_row()
    assert (worker["state"], worker["stage"]) == ("stop_unknown", "stop_outcome_unknown")
    assert worker["last_error"] == texts.WORKER_STOP_RESTARTED
    result = await restarted.service.run(lambda unit: abandon(unit.conn, "ctx_w", None, clock=unit.clock))
    assert result["disposition"] == "abandoned"
    assert env.worker_row()["state"] == "abandoned"


async def test_restart_finds_a_start_whose_turn_is_there(env, restarted):
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("UPDATE orch_dispatches SET status = 'pending' WHERE id = 'ctx_w'")
        conn.execute("UPDATE orch_workers SET state = 'starting' WHERE dispatch_id = 'ctx_w'")
    # The conversation came back with the turn of its briefing, before anyone observed it.
    restarted.deaf = True
    await restarted.sessions.send(WORKER, brief())

    await restarted.start(held=set())

    assert env.worker_row()["state"] == "ready" and env.dispatch_row()["status"] == "dispatched"
    assert env.reports() == []


async def test_restart_does_not_take_another_open_turn_for_the_start(env, restarted):
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("UPDATE orch_dispatches SET status = 'pending' WHERE id = 'ctx_w'")
        conn.execute("UPDATE orch_workers SET state = 'starting' WHERE dispatch_id = 'ctx_w'")
        conn.execute("UPDATE sessions SET turn_open = 1 WHERE session_id = ?", (WORKER,))

    await restarted.start(held=set())

    assert env.worker_row()["state"] == "start_unknown"
    [report] = env.reports()
    assert_report(report, subject=texts.SUBJECT_START_UNCONFIRMED, reason="start_unconfirmed")


# --- Delivery of the reports ---------------------------------------------------------------------


async def test_a_turn_of_a_conversation_that_is_no_worker_opens_no_write_transaction(env):
    writes = []
    real = env.service.run

    async def counting(work):
        writes.append(work)
        return await real(work)

    env.service.run = counting
    env.event(COORD, "turn.started")
    await env.settle()

    assert writes == []
    assert COORD not in env.service.turnstops._watches
    # A worker's turn still records its presence.
    env.event(WORKER, "turn.started")
    await env.settle()
    assert len(writes) == 1 and env.worker_row()["presence"] == "working"


async def test_a_report_that_reaches_the_delivery_twice_arrives_once(env):
    await env.work("Terminei a leitura.")
    await env.advance(2)
    [report] = env.reports()
    await wait_until(lambda: len(env.sent(COORD)) == 1)
    await wait_until(lambda: env.sessions.worker_facts(COORD)["state"] == "idle")

    # The start path (the message written) and the idle edge (the queue read again) both see it.
    env.service.notify_message(report)
    await env.service.delivery.start()
    env.service.delivery.on_idle(COORD)
    await env.settle()
    await asyncio.sleep(0.05)

    assert len(env.sent(COORD)) == 1
    assert env.send_states() == ["delivered"]
    assert env.rows("SELECT COUNT(*) AS n FROM orch_chat_sends")[0]["n"] == 1


def test_report_ids_derive_from_what_they_report():
    first = stable_report_id("msg_rest", "ctx_w", 2)
    assert first == stable_report_id("msg_rest", "ctx_w", 2)
    assert first != stable_report_id("msg_rest", "ctx_w", 3)
    assert first != stable_report_id("msg_rest", "ctx_x", 2)
    assert first.startswith("msg_rest_") and len(first) == len("msg_rest_") + 12


# --- Nothing left running -------------------------------------------------------------------------


async def test_aclose_leaves_no_timer_or_task_behind(env):
    await env.work("pronto")  # the rest is waiting for its 1.5 s
    env.event(WORKER, "session.updated", **updated(True))
    env.event(WORKER, "session.updated", **updated(False))
    assert env.timers.pending()

    await env.service.aclose()

    assert env.timers.pending() == []
    assert not env.service.turnstops._tasks
    # Events after the close are ignored.
    env.event(WORKER, "turn.started", started_at=1)
    assert not env.service.turnstops._tasks and env.timers.pending() == []
    await env.service.aclose()  # and closing again is harmless
