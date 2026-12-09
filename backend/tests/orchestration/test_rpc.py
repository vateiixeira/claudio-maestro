import asyncio
import json
import threading
from contextlib import closing

import pytest

from claudio_maestro.orchestration import texts
from claudio_maestro.runtime_rpc.protocol import RpcError, SessionCaller
from orchestration.rpc_env import COORD, OTHER, PERSON, WORKER, RpcEnv

pytestmark = pytest.mark.anyio


@pytest.fixture
def env(tmp_path) -> RpcEnv:
    return RpcEnv(tmp_path)


def coord() -> SessionCaller:
    return SessionCaller(COORD)


def worker() -> SessionCaller:
    return SessionCaller(WORKER)


async def refused(awaitable) -> RpcError:
    with pytest.raises(RpcError) as raised:
        await awaitable
    return raised.value


async def ready_worker(env: RpcEnv) -> tuple[dict, dict, dict]:
    """A Run with one Task dispatched to WORKER: returns (run, task, dispatch)."""
    run = await env.start_run()
    task = await env.add_task(run["id"])
    return run, task, env.dispatch(task["id"])


# --- Runs and tasks ---------------------------------------------------------------------------


async def test_run_create_binds_caller_and_task_create_ready(env):
    created = await env.call("runCreate", coord(), objective="Ship it")
    run = created["run"]
    assert run["objective"] == "Ship it" and run["coordinator_session_id"] == COORD
    assert run["consumer_generation"] == 1
    current = await env.call("runCurrent", coord())
    assert current["run"]["id"] == run["id"]

    first = (await env.call("taskCreate", coord(), spec="Write the parser"))["task"]
    assert first["status"] == "ready" and first["task_title"] == "Write the parser"
    second = (
        await env.call("taskCreate", coord(), spec="Test it", deps=json.dumps([first["id"]]))
    )["task"]
    assert second["status"] == "pending"
    listed = await env.call("taskList", coord(), ready=True)
    assert [row["id"] for row in listed["tasks"]] == [first["id"]]


async def test_run_create_from_session_without_project_is_refused(env):
    with closing(env.conn()) as conn:
        conn.execute(
            "INSERT INTO projects (id, name, path, color, position, created_at, kind)"
            " VALUES (9, 'Sem projeto', '/tmp/scratch', '#fff', 9, 0, 'scratch')"
        )
        conn.execute(
            "INSERT INTO sessions (session_id, project_id, cwd, title, created_at, last_activity_at)"
            " VALUES ('s_scratch', 9, '/tmp', 'S', 0, 0)"
        )
    error = await refused(env.call("runCreate", SessionCaller("s_scratch"), objective="x"))
    assert error.code == "invalid_argument" and error.message == texts.NO_PROJECT
    assert env.rows("SELECT * FROM orch_runs") == []


async def test_person_can_read_and_reset_but_not_write(env):
    run = await env.start_run()
    await env.add_task(run["id"])
    listed = await env.call("taskList", PERSON, run=run["id"])
    assert len(listed["tasks"]) == 1
    assert (await env.call("runList", PERSON))["runs"][0]["id"] == run["id"]
    assert (await env.call("runShow", PERSON, id=run["id"]))["run"]["id"] == run["id"]
    for method, params in (
        ("runCreate", {"objective": "x"}),
        ("taskCreate", {"spec": "x", "run": run["id"]}),
        ("gateCreate", {"task": "t", "question": "q"}),
    ):
        assert (await refused(env.call(method, PERSON, **params))).code == "run_required"
    reset = await env.call("reset", PERSON, tasks=True)
    assert reset["scope"] == "tasks" and reset["removed"]["tasks"] == 1
    assert env.rows("SELECT * FROM orch_tasks") == []


async def test_task_update_note_only_by_worker_and_status_only_by_coordinator(env):
    run, task, dispatch = await ready_worker(env)
    error = await refused(env.call("taskUpdate", coord(), id=task["id"], note="halfway"))
    assert error.code == "forbidden"
    assert error.message == "Coordenadores não podem gravar notas de progresso de worker."
    noted = await env.call("taskUpdate", worker(), note="halfway there")
    assert noted["note"] == "halfway there" and noted["dispatchId"] == dispatch["id"]
    assert env.rows("SELECT progress_note FROM orch_dispatches")[0]["progress_note"] == "halfway there"
    assert env.rows("SELECT * FROM orch_messages") == []
    error = await refused(env.call("taskUpdate", worker(), id=task["id"], status="completed"))
    assert error.code == "run_required"
    error = await refused(env.call("taskUpdate", worker(), note="x" * 501))
    assert error.code == "invalid_argument"
    done = await env.call("taskUpdate", coord(), id=task["id"], status="failed", result="cancelled")
    assert done["task"]["status"] == "failed" and done["task"]["result"] == "cancelled"
    assert env.rows("SELECT status FROM orch_dispatches")[0]["status"] == "failed"


# --- send, check -------------------------------------------------------------------------------


async def test_worker_status_to_own_coordinator_becomes_note_and_does_not_wake(env):
    run, task, dispatch = await ready_worker(env)
    sent = await env.call("send", worker(), subject="Parsing done", body="Next: tests")
    assert sent["recorded"]["dispatchId"] == dispatch["id"]
    assert sent["recorded"]["progressNote"] == "Parsing done: Next: tests"
    assert sent["next"].startswith(f"Registrado como nota passiva de progresso na tarefa {task['id']}")
    assert env.rows("SELECT * FROM orch_messages") == []
    # A thread id (the answer to a question) is mail, and so is an escalation.
    threaded = await env.call("send", worker(), subject="Re", thread_id="msg_x")
    assert threaded["messageIds"]
    escalated = await env.call("send", worker(), subject="Blocked", type="escalation")
    assert escalated["messageIds"]
    assert {row["to_address"] for row in env.rows("SELECT to_address FROM orch_messages")} == {
        f"run:{run['id']}"
    }


async def test_check_fifo_next_texts(env):
    run, task, dispatch = await ready_worker(env)
    empty = await env.call("check", coord())
    assert empty["messages"] == [] and empty["count"] == 0
    assert empty["next"] == texts.NEXT_AWAIT_WORKER_REPORTS
    for index in range(51):
        await env.call("send", worker(), subject=f"m{index}", type="escalation")
    first = await env.call("check", coord())
    assert first["count"] == 50 and first["messages"][0]["subject"] == "m0"
    assert first["messages"][0]["from_handle"] == f"dispatch:{dispatch['id']}"
    assert first["messages"][0]["to_handle"] == f"run:{run['id']}"
    assert first["next"] == texts.NEXT_MORE_MAIL and first["deliveryId"]
    last = await env.call("check", coord())
    assert [row["subject"] for row in last["messages"]] == ["m50"]
    assert env.rows("SELECT COUNT(*) AS n FROM orch_messages WHERE read = 0")[0]["n"] == 0
    # A question in the batch asks for the rest of the mail.
    await env.call("ask", worker(), question="Which one?")
    asked = await env.call("check", coord())
    assert asked["next"] == texts.NEXT_FINISH_MAILBOX
    assert "Responder: maestro orchestration reply --id" in asked["formatted"]


async def test_check_wait_wakes_on_new_message(env):
    run, task, dispatch = await ready_worker(env)
    waiting = asyncio.create_task(env.call("check", coord(), wait=True, timeout_ms=5000))
    await asyncio.sleep(0.2)
    assert not waiting.done()
    await env.call("send", worker(), subject="Ping", type="escalation")
    answer = await asyncio.wait_for(waiting, 3)
    assert answer["count"] == 1 and answer["messages"][0]["subject"] == "Ping"
    assert "timedOut" not in answer or not answer["timedOut"]


async def test_check_wait_times_out_without_consuming(env):
    run, task, dispatch = await ready_worker(env)
    answer = await env.call("check", coord(), wait=True, timeout_ms=150)
    assert answer["timedOut"] is True and answer["messages"] == [] and answer["count"] == 0
    await env.call("send", worker(), subject="Late", type="escalation")
    assert env.rows("SELECT COUNT(*) AS n FROM orch_messages WHERE read = 0")[0]["n"] == 1
    assert (await env.call("check", coord(), peek=True))["count"] == 1
    assert env.rows("SELECT COUNT(*) AS n FROM orch_messages WHERE read = 0")[0]["n"] == 1
    assert (await env.call("check", coord(), all=True))["count"] == 1


async def test_check_wait_whose_client_left_does_not_consume_the_mail(env):
    run, task, dispatch = await ready_worker(env)
    closed = asyncio.Event()
    waiting = asyncio.create_task(env.call("check", coord(), closed=closed, wait=True, timeout_ms=5000))
    await asyncio.sleep(0.2)
    closed.set()
    error = await refused(asyncio.wait_for(waiting, 3))
    assert error.code == "check_connection_closed"
    await env.call("send", worker(), subject="Late", type="escalation")
    assert env.rows("SELECT read FROM orch_messages")[0]["read"] == 0
    assert (await env.call("check", coord()))["count"] == 1


async def test_check_does_not_consume_when_the_client_left_before_the_transaction(env):
    run, task, dispatch = await ready_worker(env)
    await env.call("send", worker(), subject="Waiting", type="escalation")
    closed = asyncio.Event()
    closed.set()
    error = await refused(env.call("check", coord(), closed=closed, wait=True, timeout_ms=1000))
    assert error.code == "check_connection_closed"
    assert env.rows("SELECT read FROM orch_messages")[0]["read"] == 0
    assert env.rows("SELECT COUNT(*) AS n FROM orch_deliveries")[0]["n"] == 0
    assert (await env.call("check", coord()))["count"] == 1


async def test_ask_wait_whose_client_left_keeps_the_answer_unread(env):
    run, task, dispatch = await ready_worker(env)
    closed = asyncio.Event()
    waiting = asyncio.create_task(
        env.call("ask", worker(), closed=closed, question="Which one?", wait=True, timeout_ms=5000)
    )
    await asyncio.sleep(0.3)
    closed.set()
    error = await refused(asyncio.wait_for(waiting, 3))
    assert error.code == "ask_connection_closed"
    [question] = env.rows("SELECT message_id FROM orch_questions")
    await env.call("reply", coord(), id=question["message_id"], body="the first")
    gone = asyncio.Event()
    gone.set()
    error = await refused(
        env.call("ask", worker(), closed=gone, resume=question["message_id"], wait=True, timeout_ms=1000)
    )
    assert error.code == "ask_connection_closed"
    answer = env.rows("SELECT read FROM orch_messages WHERE reply_to IS NOT NULL")
    assert [row["read"] for row in answer] == [0]
    resumed = await env.call("ask", worker(), resume=question["message_id"], wait=True, timeout_ms=1000)
    assert resumed["answer"] == "the first"


async def test_check_with_two_read_modes_is_refused(env):
    await env.start_run()
    error = await refused(env.call("check", coord(), peek=True, all=True))
    assert error.code == "invalid_argument"


async def test_a_run_create_cancels_the_waits_of_the_caller(env):
    await env.start_run()
    waiting = asyncio.create_task(env.call("check", coord(), wait=True, timeout_ms=5000))
    await asyncio.sleep(0.2)
    await env.call("runCreate", coord(), objective="Another")
    answer = await asyncio.wait_for(waiting, 3)
    assert answer["cancelled"] is True and answer["count"] == 0


async def test_rejected_worker_done_records_the_message_then_raises_the_code(env):
    run, task, dispatch = await ready_worker(env)
    payload = json.dumps({"taskId": task["id"], "dispatchId": dispatch["id"], "outcome": "succeeded"})
    error = await refused(
        env.call("send", SessionCaller(OTHER), type="worker_done", subject="Done", body="ok", payload=payload)
    )
    assert error.code == "sender_not_assignee" or error.code == "runtime_error"
    assert len(env.rows("SELECT * FROM orch_messages WHERE type = 'worker_done'")) == 1
    assert env.rows("SELECT status FROM orch_tasks")[0]["status"] == "dispatched"


async def test_worker_done_settles_and_answers_next(env):
    run, task, dispatch = await ready_worker(env)
    payload = json.dumps({"taskId": task["id"], "dispatchId": dispatch["id"], "outcome": "succeeded"})
    sent = await env.call("send", worker(), type="worker_done", subject="Done", body="ok", payload=payload)
    assert sent["next"] == texts.NEXT_WORKER_DONE_RECORDED and sent["lifecycle"]["action"] == "settled"
    assert env.rows("SELECT status FROM orch_tasks")[0]["status"] == "completed"
    missing = await refused(env.call("send", worker(), type="worker_done", subject="Done", body="ok"))
    assert missing.code == "invalid_argument"


async def test_mail_from_a_caller_without_run_goes_through_run_unbound(env):
    sent = await env.call("send", SessionCaller(OTHER), to=f"maestro_session_id:{COORD}", subject="Hi", body="b")
    row = env.rows("SELECT run_id, from_address, to_address FROM orch_messages")[0]
    assert row["run_id"] == "run_unbound" and row["to_address"] == f"maestro_session_id:{COORD}"
    assert row["from_address"] == f"maestro_session_id:{OTHER}" and sent["messageIds"]
    await env.start_run()
    answer = await env.call("check", coord())
    assert answer["count"] == 1 and answer["messages"][0]["subject"] == "Hi"
    assert "run_unbound" not in [run["id"] for run in (await env.call("runList", PERSON))["runs"]]


async def test_send_groups_reach_live_dispatches_of_the_run(env):
    run, task, dispatch = await ready_worker(env)
    sent = await env.call("send", coord(), to="@all", subject="All hands", body="x")
    assert sent["recipients"] == [f"dispatch:{dispatch['id']}"]
    claude = await env.call("send", coord(), to="@claude", subject="Claude", body="x")
    assert len(claude["messageIds"]) == 1
    error = await refused(env.call("send", coord(), to="@codex", subject="Nobody", body="x"))
    assert error.code == "terminal_not_found"
    error = await refused(env.call("send", coord(), to="@all", subject="d", type="worker_done", body="x"))
    assert error.code == "invalid_argument"


# --- ask, reply -------------------------------------------------------------------------------


async def test_ask_without_wait_is_pending_and_reply_answers(env):
    run, task, dispatch = await ready_worker(env)
    asked = await env.call("ask", worker(), question="Use sqlite?", options="yes,no")
    assert asked["pending"] is True and asked["next"] == texts.NEXT_ASKED and asked["timedOut"] is False
    message_id = asked["messageId"]
    delivered = await env.call("check", coord())
    assert delivered["messages"][0]["type"] == "question"
    replied = await env.call("reply", coord(), id=message_id, body="yes")
    assert replied["message"]["to_handle"] == f"dispatch:{dispatch['id']}"
    assert replied["next"] == texts.NEXT_FINISH_MAILBOX
    mail = await env.call("check", worker())
    assert mail["messages"][0]["body"] == "yes"
    resumed = await env.call("ask", worker(), resume=message_id, wait=True, timeout_ms=1000)
    assert resumed["answer"] == "yes" and resumed["timedOut"] is False


async def test_ask_wait_returns_answer(env):
    run, task, dispatch = await ready_worker(env)
    waiting = asyncio.create_task(
        env.call("ask", worker(), question="Which one?", wait=True, timeout_ms=5000)
    )
    await asyncio.sleep(0.3)
    [question] = env.rows("SELECT message_id FROM orch_questions")
    await env.call("reply", coord(), id=question["message_id"], body="the first")
    answer = await asyncio.wait_for(waiting, 3)
    assert answer["answer"] == "the first" and answer["messageId"] == question["message_id"]
    timed_out = await env.call("ask", worker(), question="Again?", wait=True, timeout_ms=100)
    assert timed_out["timedOut"] is True and timed_out["answer"] is None
    assert timed_out["next"].startswith("Volte a esperar; não pergunte de novo:")


async def test_ask_limits_and_refusals(env):
    run, task, dispatch = await ready_worker(env)
    error = await refused(env.call("ask", worker(), question="q", wait=True, timeout_ms=1_800_001))
    assert error.code == "invalid_argument"
    error = await refused(env.call("ask", worker(), question="q", resume="msg_x"))
    assert error.code == "invalid_argument"
    error = await refused(env.call("ask", SessionCaller(OTHER), question="q"))
    assert error.code == "dispatch_inactive"
    error = await refused(env.call("ask", worker(), resume="msg_nope", wait=True, timeout_ms=100))
    assert error.code == "question_not_found"
    error = await refused(env.call("ask", worker(), to="@all", question="q"))
    assert error.code == "invalid_argument"


async def test_a_worker_answers_the_question_of_its_own_helper(env):
    run, task, dispatch = await ready_worker(env)
    helper_task = await env.add_task(run["id"], spec="Helper job")
    env.add_session("44444444-4444-4444-8444-444444444444")
    helper = env.dispatch(
        helper_task["id"], "44444444-4444-4444-8444-444444444444", creator_dispatch_id=dispatch["id"]
    )
    helper_caller = SessionCaller("44444444-4444-4444-8444-444444444444")
    asked = await env.call("ask", helper_caller, question="Which file?")
    [message] = env.rows("SELECT to_address FROM orch_messages WHERE type = 'question'")
    assert message["to_address"] == f"dispatch:{dispatch['id']}"
    heard = await env.call("check", worker())
    assert heard["messages"][0]["type"] == "question"
    replied = await env.call("reply", worker(), id=asked["messageId"], body="main.py")
    assert replied["message"]["from_handle"] == f"dispatch:{dispatch['id']}"
    mail = await env.call("check", helper_caller)
    assert mail["messages"][0]["body"] == "main.py" and helper["id"]
    # The coordinator is not the destination of that question.
    other = await env.call("ask", helper_caller, question="Again?")
    error = await refused(env.call("reply", coord(), id=other["messageId"], body="x"))
    assert error.code == "question_not_found"


@pytest.mark.parametrize("kind", ["worker_done", "heartbeat"])
async def test_a_helpers_report_goes_to_its_parent_even_with_to(env, kind):
    # Orca (send-methods.ts): worker_done and heartbeat of a Dispatch go to its report mailbox,
    # whatever `--to` says.
    run, task, dispatch = await ready_worker(env)
    helper_task = await env.add_task(run["id"], spec="Helper job")
    helper_id = "44444444-4444-4444-8444-444444444444"
    env.add_session(helper_id)
    env.dispatch(helper_task["id"], helper_id, creator_dispatch_id=dispatch["id"])
    fields = {"outcome": "succeeded"} if kind == "worker_done" else {}

    await env.call(
        "send", SessionCaller(helper_id), to=f"run:{run['id']}", type=kind, subject="oi",
        body="feito", payload=json.dumps(fields) if fields else None,
    )

    [row] = env.rows("SELECT to_address FROM orch_messages WHERE type = ?", kind)
    assert row["to_address"] == f"dispatch:{dispatch['id']}"


# --- gates, reset, run-use, dispatch -------------------------------------------------------------


async def test_gate_create_resolve_list_via_rpc(env):
    run = await env.start_run()
    task = await env.add_task(run["id"])
    created = (await env.call("gateCreate", coord(), task=task["id"], question="Which db?", options=json.dumps(["a", "b"])))["gate"]
    assert created["status"] == "pending" and created["options"] == ["a", "b"]
    assert env.rows("SELECT status FROM orch_tasks")[0]["status"] == "blocked"
    listed = await env.call("gateList", PERSON, run=run["id"], status="pending")
    assert [gate["id"] for gate in listed["gates"]] == [created["id"]]
    resolved = (await env.call("gateResolve", coord(), id=created["id"], resolution="a"))["gate"]
    assert resolved["status"] == "resolved" and resolved["resolution"] == "a"
    assert env.rows("SELECT status FROM orch_tasks")[0]["status"] == "ready"
    conflict = await refused(env.call("gateResolve", coord(), id=created["id"], resolution="b"))
    assert conflict.code == "answer_conflict"
    unknown = await refused(env.call("gateResolve", coord(), id="gate_nope", resolution="b"))
    assert unknown.code == "runtime_error" and "Gate" in unknown.message
    bad = await refused(env.call("gateCreate", coord(), task=task["id"], question="q", options="[1]"))
    assert bad.code == "invalid_argument"


async def test_reset_scopes(env):
    run, task, dispatch = await ready_worker(env)
    await env.call("send", worker(), subject="Mail", type="escalation")
    refused_scope = await refused(env.call("reset", PERSON))
    assert refused_scope.code == "invalid_argument"
    assert (await refused(env.call("reset", PERSON, all=True, tasks=True))).code == "invalid_argument"
    messages = await env.call("reset", PERSON, messages=True)
    assert messages["scope"] == "messages" and messages["removed"]["messages"] == 1
    assert env.rows("SELECT * FROM orch_messages") == [] and len(env.rows("SELECT * FROM orch_tasks")) == 1
    tasks = await env.call("reset", PERSON, tasks=True)
    assert tasks["removed"] == {"runs": 1, "tasks": 1, "dispatches": 1, "workers": 0, "messages": 0}
    assert "não para processos" in tasks["next"].lower() or "não para" in tasks["next"]
    assert len(env.rows("SELECT * FROM orch_runs")) == 1
    await env.call("reset", PERSON, all=True)
    assert env.rows("SELECT * FROM orch_runs") == []


async def test_run_use_keeps_one_run_and_refuses_a_worker_on_its_own_run(env):
    first = await env.start_run()
    second = (await env.call("runCreate", coord(), objective="Second"))["run"]
    assert (await env.call("runCurrent", coord()))["run"]["id"] == second["id"]
    used = await env.call("runUse", coord(), id=first["id"])
    assert used["run"]["id"] == first["id"]
    assert env.rows("SELECT coordinator_session_id AS c FROM orch_runs WHERE id = ?", second["id"])[0]["c"] is None
    task = await env.add_task(first["id"])
    env.dispatch(task["id"])
    error = await refused(env.call("runUse", worker(), id=first["id"]))
    assert error.code == "worker_cannot_coordinate_own_run"
    error = await refused(env.call("runUse", coord(), id="run_nope"))
    assert error.code == "run_not_found"


async def test_dispatch_hands_a_task_to_a_session_and_dispatch_show_reads_it(env):
    run = await env.start_run()
    task = await env.add_task(run["id"])
    dry = await env.call("dispatch", coord(), task=task["id"], to=f"maestro_session_id:{WORKER}", dry_run=True)
    assert dry["dispatch"]["id"] == "ctx_dryrun" and env.rows("SELECT * FROM orch_dispatches") == []
    # Without --inject the Dispatch only records who works the Task: nothing is typed to the worker.
    sent = await env.call("dispatch", coord(), task=task["id"], to=f"maestro_session_id:{WORKER}", return_preamble=True)
    assert sent["dispatch"]["status"] == "dispatched" and sent["dispatch"]["assignee_session_id"] == WORKER
    assert sent["injected"] is False and "messageId" not in sent
    assert (await env.call("check", worker()))["messages"] == []
    assert sent["preamble"].startswith("Você está trabalhando dentro do Maestro")
    shown = await env.call("dispatchShow", coord(), task=task["id"], preamble=True)
    assert shown["dispatch"]["id"] == sent["dispatch"]["id"] and "TAREFA" in shown["preamble"]
    injected_task = await env.add_task(run["id"], spec="Typed in")
    env.add_session("44444444-4444-4444-8444-444444444444")
    typed = await env.call(
        "dispatch", coord(), task=injected_task["id"], inject=True,
        to="maestro_session_id:44444444-4444-4444-8444-444444444444",
    )
    assert typed["injected"] is True and typed["messageId"]
    mail = await env.call("check", SessionCaller("44444444-4444-4444-8444-444444444444"))
    assert mail["messages"][0]["type"] == "dispatch"
    self_dispatch = await env.add_task(run["id"], spec="Mine")
    error = await refused(env.call("dispatch", coord(), task=self_dispatch["id"], to=f"maestro_session_id:{COORD}"))
    assert error.code == "terminal_is_coordinator"


# --- Transactions ------------------------------------------------------------------------------


async def test_completing_two_dependencies_at_once_promotes_the_common_dependent(env):
    run = await env.start_run()
    a = await env.add_task(run["id"], spec="A")
    b = await env.add_task(run["id"], spec="B")
    c = await env.add_task(run["id"], spec="C", deps=json.dumps([a["id"], b["id"]]))
    assert c["status"] == "pending"
    for _ in range(5):
        with closing(env.conn()) as conn:
            conn.execute("UPDATE orch_tasks SET status = 'ready', completed_at = NULL WHERE id IN (?, ?)", (a["id"], b["id"]))
            conn.execute("UPDATE orch_tasks SET status = 'pending' WHERE id = ?", (c["id"],))
        await asyncio.gather(
            env.call("taskUpdate", coord(), id=a["id"], status="completed"),
            env.call("taskUpdate", coord(), id=b["id"], status="completed"),
        )
        assert env.rows("SELECT status FROM orch_tasks WHERE id = ?", c["id"])[0]["status"] == "ready"


async def test_a_failing_command_rolls_back_everything_it_wrote(env):
    run = await env.start_run()
    task = await env.add_task(run["id"])
    before = env.rows("SELECT * FROM orch_tasks")
    # The gate is written, then the status change is refused: nothing may stay.
    env.dispatch(task["id"])
    with closing(env.conn()) as conn:
        conn.execute("INSERT INTO orch_workers (dispatch_id, state) SELECT id, 'ready' FROM orch_dispatches")
    error = await refused(env.call("gateCreate", coord(), task=task["id"], question="q"))
    assert error.code in ("task_not_startable", "runtime_error")
    assert env.rows("SELECT * FROM orch_gates") == []
    assert [row["status"] for row in env.rows("SELECT status FROM orch_tasks")] == ["dispatched"]
    assert before[0]["id"] == task["id"]


async def test_ending_the_task_releases_a_worker_waiting_for_an_answer(env):
    run, task, dispatch = await ready_worker(env)
    waiting = asyncio.create_task(
        env.call("ask", worker(), question="Which one?", wait=True, timeout_ms=5000)
    )
    await asyncio.sleep(0.3)
    await env.call("taskUpdate", coord(), id=task["id"], status="failed", result="cancelled")
    answer = await asyncio.wait_for(waiting, 3)
    assert answer["answer"] is None and answer["told"] == "unanswered"
    assert answer["notice"] == texts.ASK_CLOSED


async def test_send_refusals_for_destinations(env):
    run, task, dispatch = await ready_worker(env)
    assert (await refused(env.call("send", coord(), subject="s"))).code == "run_required"
    assert (await refused(env.call("send", coord(), to="@nope", subject="s"))).code == "invalid_argument"
    assert (await refused(env.call("send", coord(), to="task:x", subject="s"))).code == "invalid_argument"
    assert (await refused(env.call("send", coord(), to="nobody", subject="s"))).code == "terminal_not_found"
    assert (await refused(env.call("send", PERSON, to=f"run:{run['id']}", subject="s"))).code == (
        "no_active_sender_terminal"
    )
    done = json.dumps({"taskId": task["id"], "dispatchId": dispatch["id"], "outcome": "succeeded"})
    await env.call("send", worker(), type="worker_done", subject="d", body="ok", payload=done)
    # Only status, dispatch and handoff give a finished worker more work; anything else is refused.
    finished = await refused(
        env.call("send", coord(), to=f"dispatch:{dispatch['id']}", subject="more", type="escalation")
    )
    assert finished.code == "dispatch_inactive"
    # A finished worker may still tell its coordinator something, as plain mail.
    late = await env.call("send", worker(), subject="One more thing", body="x")
    assert late["next"] == texts.NEXT_FINISHED_WORKER_MAIL


async def test_inbox_cannot_read_a_mailbox_it_does_not_own(env):
    run, task, dispatch = await ready_worker(env)
    await env.call("send", worker(), subject="Private", type="escalation")
    seen = await env.call("inbox", SessionCaller(OTHER), terminal=f"run:{run['id']}")
    assert seen["count"] == 0
    assert (await env.call("inbox", coord()))["count"] == 1


async def test_two_workers_finishing_together_promote_the_common_dependent_once(env):
    """Decision 1: each command runs whole in one transaction, so two `worker_done` that race
    from separate threads and connections never leave the dependent half-promoted nor raise
    `lifecycle_conflict`."""
    run = await env.start_run()
    for _ in range(4):
        a = await env.add_task(run["id"], spec="A")
        b = await env.add_task(run["id"], spec="B")
        c = await env.add_task(run["id"], spec="C", deps=json.dumps([a["id"], b["id"]]))
        assert c["status"] == "pending"
        da, db_ = env.dispatch(a["id"], WORKER), env.dispatch(b["id"], OTHER)
        barrier = threading.Barrier(2)
        outcomes: list[object] = []

        def finish(session_id: str, task: dict, dispatch: dict) -> None:
            payload = json.dumps(
                {"taskId": task["id"], "dispatchId": dispatch["id"], "outcome": "succeeded"}
            )
            barrier.wait(5)
            try:
                outcomes.append(asyncio.run(env.call(
                    "send", SessionCaller(session_id), type="worker_done", subject="Done",
                    body="ok", payload=payload,
                )))
            except Exception as error:  # the test reads what came back
                outcomes.append(error)

        threads = [
            threading.Thread(target=finish, args=(WORKER, a, da)),
            threading.Thread(target=finish, args=(OTHER, b, db_)),
        ]
        for thread in threads:
            thread.start()
        await asyncio.to_thread(lambda: [thread.join(15) for thread in threads])
        assert len(outcomes) == 2 and all(isinstance(item, dict) for item in outcomes), outcomes
        assert {item["lifecycle"]["action"] for item in outcomes} == {"settled"}
        status = {
            row["id"]: row["status"] for row in env.rows("SELECT id, status FROM orch_tasks")
        }
        assert status[a["id"]] == status[b["id"]] == "completed" and status[c["id"]] == "ready"


@pytest.mark.parametrize(
    "code",
    ["stale_delivery", "task_run_mismatch", "recipient_run_mismatch", "nested_worker_depth_exceeded"],
)
def test_the_codes_orca_lets_reach_the_cli_keep_their_name(code):
    from claudio_maestro.orchestration.errors import OrchestrationError
    from claudio_maestro.orchestration.rpc import to_rpc_error

    assert to_rpc_error(OrchestrationError(code, "texto", {"a": 1})).code == code
    assert to_rpc_error(OrchestrationError("coisa_nova", "texto")).code == "runtime_error"
