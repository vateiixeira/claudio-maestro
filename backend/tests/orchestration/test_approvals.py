"""The permission requests of the workers, taken to the coordinator (REF 6).

Real conversations on a scripted fake agent: a worker asks for a tool, the request is recorded and
escalated, and whoever answers first (the person, the coordinator, the worker's own chat) wins."""

import asyncio
import json
from contextlib import closing

import pytest

from claudio_maestro import db
from claudio_maestro.agent.fake import tool_turn
from claudio_maestro.orchestration import OrchestrationSettings, texts
from claudio_maestro.orchestration.errors import OrchestrationError
from claudio_maestro.orchestration.store.workers import stable_report_id
from claudio_maestro.sessions import PromptNotFoundError
from orchestration.rpc_env import COORD, OTHER, WORKER
from orchestration.test_delivery import wait_until
from orchestration.test_turnstops import TASK, WORKER_NAME, TurnEnv, brief

pytestmark = pytest.mark.anyio

TITLE = "Permitir Bash?"


@pytest.fixture
async def env(tmp_path):
    environment = TurnEnv(tmp_path)
    environment.scenario()
    yield environment
    await environment.service.aclose()
    await environment.sessions.shutdown()


def coordinator_approves(env: TurnEnv, on: bool = True) -> None:
    env.service._settings = lambda: OrchestrationSettings(coordinator_approvals=on)


async def ask(env: TurnEnv, tool: str = "Bash", **turn) -> str:
    """The worker asks for permission and waits; the id of the request."""
    turn.setdefault("tool_input", {"command": "ls -la"})
    env.queue(WORKER, tool_turn("s", tool_name=tool, ask_permission=True, **turn))
    await env.sessions.send(WORKER, "rode ls")
    await wait_until(lambda: env.sessions.get(WORKER).state == "awaiting_decision")
    await env.settle()
    return next(iter(env.sessions.get(WORKER).prompts))


def verdicts(env: TurnEnv) -> list[str]:
    """What the conversation's agent was told for each request it made."""
    return [type(r.result).__name__.removeprefix("PermissionResult").lower() for r in env.client().permission_results]


def approvals(env: TurnEnv) -> list[dict]:
    return env.rows("SELECT * FROM orch_approvals ORDER BY created_at, approval_id")


def escalations(env: TurnEnv) -> list[dict]:
    return [r for r in env.reports() if r["type"] == "escalation"]


def fyis(env: TurnEnv) -> list[dict]:
    return [r for r in env.reports() if r["type"] == "status"]


def reason_mail(env: TurnEnv) -> list[dict]:
    return env.rows(
        "SELECT * FROM orch_messages WHERE to_address = 'dispatch:ctx_w'"
        " AND from_address NOT LIKE 'maestro:%' ORDER BY sequence"
    )


async def answer(env: TurnEnv, approval_id: str, decision="deny", reason=None, by="coordinator", caller=COORD):
    return await env.service.approvals.answer(
        approval_id=approval_id, dispatch_id="ctx_w", decision=decision, reason=reason, by=by,
        caller_session_id=caller if by == "coordinator" else None,
    )


async def refused(env: TurnEnv, code: str, **kwargs) -> OrchestrationError:
    with pytest.raises(OrchestrationError) as caught:
        await answer(env, **kwargs)
    assert caught.value.code == code
    return caught.value


# --- A request becomes an approval ------------------------------------------------------------------


async def test_tool_prompt_opens_approval_and_escalates(env):
    prompt_id = await ask(env)

    [row] = approvals(env)
    assert (row["approval_id"], row["dispatch_id"], row["state"]) == (prompt_id, "ctx_w", "open")
    assert row["outcome"] is None and row["closed_at"] is None
    summary = json.loads(row["summary"])
    assert (summary["title"], summary["tool"]) == (TITLE, "Bash")
    assert "ls -la" in summary["detail"]

    [report] = env.reports()  # the escalation replaces the report of a prompt that needs a person
    assert report["type"] == "escalation" and report["priority"] == "high"
    assert report["id"] == stable_report_id("msg_stop", "ctx_w", f"approval:{prompt_id}")
    assert report["subject"] == texts.SUBJECT_APPROVAL_WAITING
    assert report["from_address"] == "maestro:ctx_w" and report["to_address"] == "run:run_a"
    assert texts.APPROVAL_WAITING.format(worker=WORKER_NAME, task=TASK, title=TITLE) in report["body"]
    assert texts.APPROVAL_PERSON_ONLY.format(dispatch_id="ctx_w", approval_id=prompt_id) in report["body"]
    assert "ls -la" in report["body"]
    assert env.worker_row()["presence"] == "prompt"

    # The same request again (an event seen twice) writes nothing new.
    prompt = env.sessions.get(WORKER).prompts[prompt_id].to_dict()
    env.service.on_session_event({"session_id": WORKER, "seq": 1, "type": "prompt.request", "data": prompt})
    await env.settle()
    assert len(approvals(env)) == 1 and len(env.reports()) == 1


async def test_escalation_with_coordinator_approvals_on(env):
    coordinator_approves(env)
    prompt_id = await ask(env)

    [report] = env.reports()
    assert texts.APPROVAL_COORDINATOR_TOO.format(dispatch_id="ctx_w", approval_id=prompt_id) in report["body"]
    assert texts.APPROVAL_PERSON_ONLY.format(dispatch_id="ctx_w", approval_id=prompt_id) not in report["body"]


async def test_a_plan_keeps_the_needs_input_report(env):
    await ask(env, tool="ExitPlanMode", tool_input={"plan": "fazer"})

    assert approvals(env) == []
    [report] = env.reports()
    assert report["subject"] == texts.SUBJECT_STOP_NEEDS_INPUT
    assert report["body"] == texts.needs_input(worker=WORKER_NAME, task=TASK)


@pytest.mark.parametrize("own_turn", [True, False])
async def test_a_request_of_a_dispatch_that_is_not_running_is_not_an_approval(env, own_turn):
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("UPDATE orch_dispatches SET status = 'pending' WHERE id = 'ctx_w'")
        conn.execute("UPDATE orch_workers SET state = 'starting' WHERE dispatch_id = 'ctx_w'")
    env.queue(WORKER, tool_turn("s", tool_name="Bash", ask_permission=True))
    await env.sessions.send(WORKER, brief() if own_turn else "rode ls")
    await wait_until(lambda: env.sessions.get(WORKER).state == "awaiting_decision")
    await env.settle()

    if own_turn:
        # The turn of its briefing proved the start: the Dispatch is running by the time the request
        # is seen.
        assert env.dispatch_row()["status"] == "dispatched"
        assert len(approvals(env)) == 1
    else:
        # Another turn asks: it is not the Dispatch's, but it holds the conversation and is told.
        assert env.dispatch_row()["status"] == "pending" and approvals(env) == []
        assert [report["subject"] for report in env.reports()] == [texts.SUBJECT_STOP_NEEDS_INPUT]


# --- The coordinator answers --------------------------------------------------------------------------


async def test_coordinator_deny_sends_reason(env):
    prompt_id = await ask(env)

    receipt = await answer(env, prompt_id, "deny", "use o Read em vez disso")

    [mail] = reason_mail(env)
    assert mail["subject"] == texts.APPROVAL_REASON_SUBJECT["deny"].format(title=TITLE)
    assert mail["body"] == "use o Read em vez disso" and mail["type"] == "status"
    assert mail["from_address"] == f"maestro_session_id:{COORD}" and mail["run_id"] == "run_a"
    assert receipt == {
        "approvalId": prompt_id, "dispatchId": "ctx_w", "decision": "deny", "option": "deny",
        "reasonMessageId": mail["id"],
    }
    [row] = approvals(env)
    assert row["state"] == "answered" and row["closed_at"] == 1000
    assert json.loads(row["outcome"]) == {"decision": "deny", "by": "coordinator", "reason": "use o Read em vez disso"}
    # The worker was refused, and the prompt is gone.
    assert env.sessions.get(WORKER).prompts == {}
    await env.until_idle()
    await env.settle()
    assert verdicts(env) == ["deny"]

    [fyi] = fyis(env)
    assert fyi["subject"] == texts.SUBJECT_APPROVAL_ANSWERED and fyi["priority"] == "normal"
    assert fyi["to_address"] == "run:run_a"
    assert f"Negado pelo coordenador: pedido {prompt_id} do worker {WORKER_NAME} ({TITLE})." in fyi["body"]
    assert "Motivo: use o Read em vez disso" in fyi["body"] and texts.APPROVAL_OUTCOME_NEXT in fyi["body"]
    assert len(approvals(env)) == 1  # answering did not make the resolved event close it again


async def test_coordinator_allow_requires_setting(env):
    prompt_id = await ask(env)

    error = await refused(env, "approval_requires_person", approval_id=prompt_id, decision="allow", reason="ok")
    assert error.message == texts.APPROVAL_REQUIRES_PERSON.format(approval_id=prompt_id)

    coordinator_approves(env)
    error = await refused(env, "invalid_argument", approval_id=prompt_id, decision="allow")
    assert error.message == texts.APPROVAL_REASON_MISSING
    assert approvals(env)[0]["state"] == "open" and env.sessions.get(WORKER).prompts

    receipt = await answer(env, prompt_id, "allow", "pode, é só leitura")
    assert receipt["decision"] == "allow" and receipt["option"] == "allow_once"
    [mail] = reason_mail(env)
    assert mail["subject"] == texts.APPROVAL_REASON_SUBJECT["allow"].format(title=TITLE)
    await env.until_idle()
    await env.settle()
    assert verdicts(env) == ["allow"]
    assert "Permitido pelo coordenador" in fyis(env)[0]["body"]


async def test_coordinator_deny_needs_a_reason(env):
    prompt_id = await ask(env)

    error = await refused(env, "invalid_argument", approval_id=prompt_id, decision="deny")

    assert error.message == texts.APPROVAL_REASON_MISSING
    assert approvals(env)[0]["state"] == "open" and reason_mail(env) == []


async def test_a_reason_has_a_limit(env):
    prompt_id = await ask(env)

    await refused(env, "invalid_argument", approval_id=prompt_id, decision="deny", reason="x" * 4001)

    assert approvals(env)[0]["state"] == "open"


async def test_only_the_coordinator_of_the_run_answers(env):
    prompt_id = await ask(env)

    await refused(env, "forbidden", approval_id=prompt_id, decision="deny", reason="não", caller=OTHER)
    await refused(env, "forbidden", approval_id=prompt_id, decision="deny", reason="não", caller=WORKER)
    await refused(env, "forbidden", approval_id=prompt_id, decision="deny", reason="não", caller=None)

    assert approvals(env)[0]["state"] == "open" and env.sessions.get(WORKER).prompts


async def test_a_dispatch_that_is_not_running_has_nothing_to_answer(env):
    prompt_id = await ask(env)
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("UPDATE orch_dispatches SET status = 'completed' WHERE id = 'ctx_w'")

    await refused(env, "dispatch_inactive", approval_id=prompt_id, decision="deny", reason="não")
    with pytest.raises(OrchestrationError) as caught:
        await env.service.approvals.answer(
            approval_id=prompt_id, dispatch_id="ctx_nope", decision="deny", reason="não",
            by="coordinator", caller_session_id=COORD,
        )
    assert caught.value.code == "dispatch_not_found"


async def test_an_unknown_request_is_not_open(env):
    await ask(env)

    error = await refused(env, "approval_not_open", approval_id="nope", decision="deny", reason="não")

    assert error.message == texts.APPROVAL_NOT_OPEN.format(approval_id="nope")


async def test_the_person_answers_without_a_reason_message(env):
    prompt_id = await ask(env)

    receipt = await answer(env, prompt_id, "allow", "pode", by="person")

    assert receipt["reasonMessageId"] is None and receipt["decision"] == "allow"
    assert reason_mail(env) == []
    assert json.loads(approvals(env)[0]["outcome"]) == {"decision": "allow", "by": "person", "reason": "pode"}
    await env.until_idle()
    await env.settle()
    [fyi] = fyis(env)
    assert "Permitido pela pessoa" in fyi["body"] and "Motivo: pode" in fyi["body"]


async def test_the_same_answer_again_is_the_same_receipt(env):
    prompt_id = await ask(env)
    first = await answer(env, prompt_id, "deny", "não")

    again = await answer(env, prompt_id, "deny", "não")

    assert again == first and len(reason_mail(env)) == 1
    await refused(env, "approval_not_open", approval_id=prompt_id, decision="allow", by="person")
    await refused(env, "approval_not_open", approval_id=prompt_id, decision="deny", reason="não", by="person")


# --- Whoever answers first wins -----------------------------------------------------------------------


async def test_first_answer_wins(env):
    prompt_id = await ask(env)

    outcomes = await asyncio.gather(
        answer(env, prompt_id, "allow", by="person"),
        answer(env, prompt_id, "deny", "não"),
        return_exceptions=True,
    )

    receipts = [o for o in outcomes if isinstance(o, dict)]
    errors = [o for o in outcomes if isinstance(o, OrchestrationError)]
    assert len(receipts) == 1 and len(errors) == 1 and errors[0].code == "approval_not_open"
    [row] = approvals(env)
    assert row["state"] == "answered" and json.loads(row["outcome"])["decision"] == receipts[0]["decision"]
    await env.until_idle()
    await env.settle()
    assert len(verdicts(env)) == 1  # the prompt was resolved once
    assert len(fyis(env)) == 1


async def test_answered_in_worker_chat_closes(env):
    prompt_id = await ask(env)

    env.sessions.get(WORKER).resolve_prompt(prompt_id, "allow_once")  # the person, in the chat
    await env.until_idle()
    await env.settle()

    [row] = approvals(env)
    assert row["state"] == "answered" and row["closed_at"] == 1000
    assert json.loads(row["outcome"]) == {"decision": "allow", "by": "worker_chat", "reason": None}
    [fyi] = fyis(env)
    assert fyi["subject"] == texts.SUBJECT_APPROVAL_ANSWERED
    assert f"Permitido no chat do worker: pedido {prompt_id}" in fyi["body"]
    await refused(env, "approval_not_open", approval_id=prompt_id, decision="deny", reason="tarde")
    assert reason_mail(env) == []


async def test_a_denial_in_worker_chat_is_a_denial(env):
    prompt_id = await ask(env)

    env.sessions.get(WORKER).resolve_prompt(prompt_id, "deny")
    await env.until_idle()
    await env.settle()

    assert json.loads(approvals(env)[0]["outcome"]) == {"decision": "deny", "by": "worker_chat", "reason": None}
    assert "Negado no chat do worker" in fyis(env)[0]["body"]


async def test_cancelled_prompt_closes(env):
    prompt_id = await ask(env)

    assert await env.sessions.interrupt_turn(WORKER)
    await env.until_idle()
    await env.settle()

    [row] = approvals(env)
    assert row["state"] == "closed" and row["closed_at"] == 1000
    assert json.loads(row["outcome"]) == {"decision": None, "by": "worker_ended", "reason": None}
    [fyi] = fyis(env)
    assert fyi["subject"] == texts.SUBJECT_APPROVAL_CLOSED
    assert f"Fechado porque o worker terminou: pedido {prompt_id}" in fyi["body"]
    await refused(env, "approval_not_open", approval_id=prompt_id, decision="deny", reason="tarde")


async def test_a_prompt_gone_when_answering_closes_the_approval(env):
    prompt_id = await ask(env)

    def gone(*args, **kwargs):
        raise PromptNotFoundError("já respondido")

    env.sessions.get(WORKER).resolve_prompt = gone
    await refused(env, "approval_not_open", approval_id=prompt_id, decision="deny", reason="não")

    [row] = approvals(env)
    assert row["state"] == "closed"
    assert json.loads(row["outcome"]) == {"decision": None, "by": "worker_ended", "reason": None}
    assert reason_mail(env) == []
    assert fyis(env)[0]["subject"] == texts.SUBJECT_APPROVAL_CLOSED


async def test_reconcile_closes_vanished(env):
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute(
            "INSERT INTO orch_approvals (approval_id, dispatch_id, state, summary, created_at)"
            " VALUES ('gone', 'ctx_w', 'open', ?, 5)",
            (json.dumps({"title": TITLE, "tool": "Bash", "detail": "", "reason": None}),),
        )
    prompt_id = await ask(env)  # a live request stays open

    await env.service.approvals.reconcile()
    await env.settle()

    states = {row["approval_id"]: row for row in approvals(env)}
    assert states[prompt_id]["state"] == "open"
    assert states["gone"]["state"] == "closed"
    assert json.loads(states["gone"]["outcome"]) == {"decision": None, "by": "worker_ended", "reason": None}
    [fyi] = fyis(env)
    assert "Fechado porque o worker terminou: pedido gone" in fyi["body"]

    await env.service.approvals.reconcile()  # nothing more to close, nothing written twice
    await env.settle()
    assert len(fyis(env)) == 1


async def test_a_restart_settles_what_the_agent_left_open(env):
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute(
            "INSERT INTO orch_approvals (approval_id, dispatch_id, state, summary, created_at)"
            " VALUES ('gone', 'ctx_w', 'open', ?, 5)",
            (json.dumps({"title": TITLE, "tool": "Bash", "detail": "", "reason": None}),),
        )

    await env.service.turnstops.start(set())

    assert approvals(env)[0]["state"] == "closed"


# --- A restart that leaves the worker waiting ---------------------------------------------------------


def ask_again(env: TurnEnv, old_id: str, *, announce: bool = True) -> str:
    """What a restart does to a request that is still open: the agentd gives the control request
    again and the session makes a new prompt for it, with a new id."""
    import uuid

    from claudio_maestro.sessions import PendingPrompt

    session = env.sessions.get(WORKER)
    old = session.prompts.pop(old_id)
    new = PendingPrompt(
        prompt_id=uuid.uuid4().hex, future=asyncio.get_running_loop().create_future(),
        tool_name=old.tool_name, input=old.input, display_name=old.display_name,
        description=old.description, title=old.title, tool_use_id=old.tool_use_id,
        suggestions=list(old.suggestions),
    )
    session.prompts[new.prompt_id] = new
    if announce:
        env.service.on_session_event(
            {"session_id": WORKER, "seq": 1, "type": "prompt.request", "data": new.to_dict()}
        )
    return new.prompt_id


async def test_a_request_asked_again_after_a_restart_keeps_its_approval(env):
    old_id = await ask(env)

    new_id = ask_again(env, old_id)
    await env.settle()
    await env.service.approvals.reconcile()
    await env.settle()

    [row] = approvals(env)
    assert (row["approval_id"], row["state"]) == (new_id, "open")
    assert len(escalations(env)) == 1 and fyis(env) == []  # nothing told twice, nothing falsely closed
    receipt = await answer(env, new_id, "allow", by="person")
    assert receipt["approvalId"] == new_id
    assert env.sessions.get(WORKER).prompts == {}


async def test_the_old_id_the_coordinator_was_told_still_answers(env):
    old_id = await ask(env)
    new_id = ask_again(env, old_id)
    await env.settle()

    receipt = await answer(env, old_id, "deny", "use o Read")

    assert receipt["approvalId"] == new_id and receipt["reasonMessageId"]
    assert approvals(env)[0]["state"] == "answered" and env.sessions.get(WORKER).prompts == {}
    assert (await answer(env, old_id, "deny", "use o Read")) == receipt


async def test_an_identical_request_after_one_answered_in_the_chat_is_not_a_readoption(env):
    """A was answered in the worker's chat, and an identical request B comes right behind it, before the
    record of A was settled: B is a request of its own, not A asked again under a new id."""
    a_id = await ask(env)
    b_id = ask_again(env, a_id, announce=False)
    prompt_b = env.sessions.get(WORKER).prompts[b_id].to_dict()

    env.service.on_session_event(
        {"session_id": WORKER, "seq": 1, "type": "prompt.resolved", "data": {"prompt_id": a_id, "decision": "allow_once"}}
    )
    env.service.on_session_event({"session_id": WORKER, "seq": 2, "type": "prompt.request", "data": prompt_b})
    await env.settle()

    states = {row["approval_id"]: row["state"] for row in approvals(env)}
    assert states == {a_id: "answered", b_id: "open"}
    assert len(escalations(env)) == 2


async def test_a_request_seen_only_by_the_sweep_is_recorded_and_told(env):
    # The request came back before the orchestration was watching: no event reached it.
    env.service.approvals.on_request = lambda *args: None
    prompt_id = await ask(env)
    assert approvals(env) == []
    assert [r["subject"] for r in env.reports()] == [texts.SUBJECT_STOP_NEEDS_INPUT]  # no record, so the old report
    del env.service.approvals.on_request

    await env.service.approvals.reconcile()
    await env.settle()

    [row] = approvals(env)
    assert (row["approval_id"], row["state"]) == (prompt_id, "open")
    told = [r for r in escalations(env) if r["subject"] == texts.SUBJECT_APPROVAL_WAITING]
    assert [r["id"] for r in told] == [stable_report_id("msg_stop", "ctx_w", f"approval:{prompt_id}")]
    assert fyis(env) == []
    await env.service.approvals.reconcile()  # nothing new the second time
    await env.settle()
    assert len(escalations(env)) == 2 and len(approvals(env)) == 1


async def test_the_sweep_readopts_a_request_whose_event_was_missed(env):
    old_id = await ask(env)
    new_id = ask_again(env, old_id, announce=False)

    await env.service.approvals.reconcile()
    await env.settle()

    [row] = approvals(env)
    assert (row["approval_id"], row["state"]) == (new_id, "open")
    assert len(escalations(env)) == 1 and fyis(env) == []


async def test_a_different_request_after_a_restart_is_a_new_approval(env):
    old_id = await ask(env)
    session = env.sessions.get(WORKER)
    del session.prompts[old_id]  # the old request is gone, and the worker asks for something else
    other = ask_something_else(session, {"command": "rm -rf build"})

    await env.service.approvals.reconcile()
    await env.settle()

    states = {row["approval_id"]: row["state"] for row in approvals(env)}
    assert states == {old_id: "closed", other: "open"}
    assert len(escalations(env)) == 2


def ask_something_else(session, tool_input: dict) -> str:
    import uuid

    from claudio_maestro.sessions import PendingPrompt

    new = PendingPrompt(
        prompt_id=uuid.uuid4().hex, future=asyncio.get_running_loop().create_future(),
        tool_name="Bash", input=tool_input, display_name="Bash", description=None, title=None,
        tool_use_id=None, suggestions=[],
    )
    session.prompts[new.prompt_id] = new
    return new.prompt_id


# --- Corrections of the first review ---------------------------------------------------------------------


async def test_the_person_answering_in_the_chat_first_wins_over_a_claimed_answer(env):
    prompt_id = await ask(env)
    session = env.sessions.get(WORKER)
    original = session.resolve_prompt

    def chat_first(prompt, decision, **kwargs):
        original(prompt, "allow_once")  # the person, in the chat, just before the coordinator's reaches it
        raise PromptNotFoundError("já respondido")

    session.resolve_prompt = chat_first
    await refused(env, "approval_not_open", approval_id=prompt_id, decision="deny", reason="não")
    await env.settle()

    [row] = approvals(env)
    assert row["state"] == "answered"
    assert json.loads(row["outcome"]) == {"decision": "allow", "by": "worker_chat", "reason": None}
    [fyi] = fyis(env)
    assert "Permitido no chat do worker" in fyi["body"]
    assert reason_mail(env) == []


async def test_a_prompt_resolved_outside_the_orchestration_writes_nothing(env):
    writes = []
    run = env.service.run

    async def counted(work):
        writes.append(work)
        return await run(work)

    env.service.run = counted
    await env.sessions.send(COORD, "oi")
    await wait_until(lambda: env.sessions.worker_facts(COORD)["state"] == "idle")
    await env.settle()
    writes.clear()
    locks = dict(env.service.turnstops._locks)

    env.service.on_session_event(
        {"session_id": COORD, "seq": 1, "type": "prompt.resolved",
         "data": {"prompt_id": "x" * 32, "decision": "allow_once"}}
    )
    await env.settle()

    assert writes == [] and env.service.turnstops._locks == locks


async def test_a_resolution_right_after_its_request_still_closes_it(env):
    env.service.approvals.on_request = lambda *args: None
    prompt_id = await ask(env)
    prompt = env.sessions.get(WORKER).prompts[prompt_id].to_dict()
    del env.service.approvals.on_request

    # The request and its cancellation arrive back to back, before the record of the first is made.
    env.service.on_session_event({"session_id": WORKER, "seq": 1, "type": "prompt.request", "data": prompt})
    env.service.on_session_event({"session_id": WORKER, "seq": 2, "type": "prompt.resolved",
                                  "data": {"prompt_id": prompt_id, "decision": "cancelled"}})
    await env.settle()

    [row] = approvals(env)
    assert row["state"] == "closed"


async def test_who_asks_is_checked_before_the_dispatch_is(env):
    prompt_id = await ask(env)
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("UPDATE orch_dispatches SET status = 'completed' WHERE id = 'ctx_w'")

    await refused(env, "forbidden", approval_id=prompt_id, decision="deny", reason="não", caller=OTHER)
    await refused(env, "dispatch_inactive", approval_id=prompt_id, decision="deny", reason="não")


async def test_the_reason_comes_from_the_conversation_that_answered(env):
    prompt_id = await ask(env)

    await answer(env, prompt_id, "deny", "não")

    assert reason_mail(env)[0]["from_address"] == f"maestro_session_id:{COORD}"
