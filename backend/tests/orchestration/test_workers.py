"""Workers: starting one (session, worktree, preamble, receipt), watching it and closing it, giving
more work to one that finished, and interrupting its turn. Real conversations on a scripted fake
agent, and a real temporary git repository for the worktrees."""

import asyncio
import json
import re
from contextlib import closing
from types import SimpleNamespace

import pytest
from git_helpers import git, git_home, make_repo, set_identity  # noqa: F401

from claudio_maestro.agent.base import AgentError
from claudio_maestro.orchestration import (
    OrchestrationService,
    OrchestrationSettings,
    texts,
    worktrees,
)
from claudio_maestro.orchestration.delivery import report_hint
from claudio_maestro.orchestration.errors import OrchestrationError
from claudio_maestro.runtime_rpc.protocol import RpcError, SessionCaller
from orchestration.rpc_env import COORD, OTHER, PERSON, WORKER
from orchestration.test_delivery import PNG, WAIT, MailEnv

pytestmark = pytest.mark.anyio


class WorkerEnv(MailEnv):
    """The mail environment with the project folder a git repository."""

    def __init__(self, tmp_path) -> None:
        super().__init__(tmp_path)
        self.app = tmp_path / "app"
        make_repo(self.app)
        set_identity(self.app)
        self.settings = OrchestrationSettings()
        self.service._settings = lambda: self.settings

    def coord(self) -> SessionCaller:
        return SessionCaller(COORD)

    def session(self, session_id: str) -> SessionCaller:
        return SessionCaller(session_id)

    async def start(self, **params) -> dict:
        params.setdefault("agent", "claude")
        params.setdefault("spec", "Fix the bug")
        return await self.call("workerStart", self.coord(), **params)

    def worker_row(self, dispatch_id: str) -> dict:
        return self.rows("SELECT * FROM orch_workers WHERE dispatch_id = ?", dispatch_id)[0]

    def dispatch_row(self, dispatch_id: str) -> dict:
        return self.rows("SELECT * FROM orch_dispatches WHERE id = ?", dispatch_id)[0]

    def session_row(self, session_id: str) -> dict:
        return self.rows("SELECT * FROM sessions WHERE session_id = ?", session_id)[0]

    def counts(self) -> dict[str, int]:
        return {
            table: self.rows(f"SELECT COUNT(*) AS n FROM {table}")[0]["n"]
            for table in ("orch_runs", "orch_tasks", "orch_dispatches", "orch_workers", "sessions")
        }

    async def report(self, receipt: dict, outcome: str = "succeeded") -> None:
        payload = json.dumps(
            {"taskId": receipt["taskId"], "dispatchId": receipt["dispatchId"], "outcome": outcome}
        )
        await self.call(
            "send", self.session(receipt["sessionId"]), type="worker_done", subject="done",
            body="Fez, achou, falta nada.", payload=payload,
        )


@pytest.fixture
async def env(tmp_path, git_home):
    environment = WorkerEnv(tmp_path)
    yield environment
    await environment.service.aclose()
    await environment.sessions.shutdown()


async def refused(awaitable) -> RpcError:
    with pytest.raises(RpcError) as caught:
        await awaitable
    return caught.value


async def settle(predicate, timeout: float = WAIT) -> None:
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.02)


# --- Start -----------------------------------------------------------------------------------------


async def test_start_current_creates_session_sends_preamble_and_waits_turn(env):
    run = await env.start_run()
    receipt = await env.start(spec="Fix the bug\n\nIt crashes on save.", task_title="Crash ao salvar")
    assert receipt["state"] == "ready" and receipt["next"] == texts.NEXT_AWAIT_WAKE
    assert receipt["run"] == {"id": run["id"], "created": False} and receipt["agent"] == "claude"
    session_id = receipt["sessionId"]
    assert session_id not in (COORD, WORKER, OTHER)
    # The conversation lives in the project, titled after the Task, and got the preamble first.
    row = env.session_row(session_id)
    assert row["cwd"] == str(env.app) and row["title"] == "Crash ao salvar"
    assert row["provider"] == "claude"
    sent = env.sent(session_id)
    assert len(sent) == 1
    assert sent[0].startswith("Você está trabalhando dentro do Maestro")
    assert f"maestro_session_id:{COORD}" in sent[0] and f"maestro_session_id:{session_id}" in sent[0]
    assert sent[0].endswith("Fix the bug\n\nIt crashes on save.")
    # The records follow the turn: Dispatch dispatched, worker ready, Task dispatched.
    dispatch = env.dispatch_row(receipt["dispatchId"])
    assert dispatch["status"] == "dispatched" and dispatch["assignee_session_id"] == session_id
    assert dispatch["creator_session_id"] == COORD and dispatch["depth"] == 1
    worker = env.worker_row(receipt["dispatchId"])
    assert worker["state"] == "ready" and worker["stage"] == "input_accepted"
    assert env.rows("SELECT status FROM orch_tasks WHERE id = ?", receipt["taskId"])[0]["status"] == "dispatched"
    assert json.loads(worker["start_options"])["agent"] == "claude"


async def test_spec_without_a_run_creates_one_from_the_task_title(env):
    receipt = await env.start(spec="Corrigir o botão\n\nDetalhes aqui.")
    assert receipt["run"]["created"] is True and receipt["state"] == "ready"
    run = env.rows("SELECT * FROM orch_runs WHERE id = ?", receipt["runId"])[0]
    assert run["objective"] == "Corrigir o botão" and run["coordinator_session_id"] == COORD


async def test_start_an_existing_task_of_the_run(env):
    run = await env.start_run()
    task = await env.add_task(run["id"], spec="Existing task")
    receipt = await env.start(spec=None, task=task["id"])
    assert receipt["taskId"] == task["id"] and receipt["state"] == "ready"
    other = await refused(env.start(spec=None, task="task_missing"))
    assert other.code == "task_not_found"


async def test_start_without_agent_is_agent_unconfigured(env):
    await env.start_run()
    before = env.counts()
    error = await refused(env.call("workerStart", env.coord(), spec="x"))
    assert error.code == "agent_unconfigured" and "--agent" in error.message
    assert env.counts() == before
    other = await refused(env.start(agent="gpt"))
    assert other.code == "invalid_argument"


async def test_effort_requires_model(env):
    await env.start_run()
    before = env.counts()
    error = await refused(env.start(effort="high"))
    assert error.code == "invalid_argument" and error.message == texts.START_EFFORT_NEEDS_MODEL
    assert env.counts() == before
    receipt = await env.start(model="sonnet", effort="high")
    assert receipt["model"] == "sonnet" and receipt["effort"] == "high"
    assert env.session_row(receipt["sessionId"])["effort"] == "high"


@pytest.mark.parametrize(
    ("params", "message"),
    [
        ({"task": "task_x"}, texts.START_TASK_SPEC_EXCLUSIVE),
        ({"spec": None}, texts.START_NEEDS_TASK_OR_SPEC),
        ({"retry_of": "ctx_x"}, texts.START_RETRY_NEEDS_TASK),
        ({"model": " opus"}, texts.START_VALUE_LENGTH.format(flag="--model")),
        ({"model": "m" * 513}, texts.START_VALUE_LENGTH.format(flag="--model")),
        ({"terminal": "term_1"}, texts.START_NO_TERMINAL),
        ({"name": "x"}, texts.START_CREATION_OPTIONS),
        ({"repo": "x", "worktree": "current"}, texts.START_CREATION_OPTIONS),
        ({"worktree": "new-child", "name": "a..b"}, texts.WORKTREE_NAME_INVALID.format(name="a..b")),
        ({"timeout_ms": 2**31}, texts.START_TIMEOUT_TOO_LARGE.format(max=2**31 - 1 - 50_000)),
    ],
)
async def test_start_validation_refuses_without_effects(env, params, message):
    await env.start_run()
    before = env.counts()
    error = await refused(env.start(**params))
    assert error.code == "invalid_argument" and error.message == message
    assert env.counts() == before


async def test_spec_too_large_has_no_effects(env):
    await env.start_run()
    before = env.counts()
    huge = "x" * 1_214_465
    error = await refused(env.start(spec=huge))
    assert error.code == "worker_prompt_too_large"
    assert error.message == texts.SPEC_TOO_LARGE.format(max_bytes=1_214_464)
    assert env.counts() == before
    # Bytes, not characters: 405 155 three-byte characters pass 1 214 464 bytes.
    multibyte = "€" * 404_822
    assert len(multibyte) < 1_214_464 < len(multibyte.encode())
    assert (await refused(env.start(spec=multibyte))).code == "worker_prompt_too_large"
    assert env.counts() == before


async def test_a_person_cannot_start_a_worker(env):
    error = await refused(env.call("workerStart", PERSON, agent="claude", spec="x"))
    assert error.code == "run_required"


async def test_a_conversation_without_a_project_cannot_start_a_worker(env):
    await env.start_run()
    scratch = env.rows("SELECT id FROM projects")[0]["id"]
    with closing(env.conn()) as conn:
        conn.execute("UPDATE projects SET kind = 'scratch' WHERE id = ?", (scratch,))
    error = await refused(env.start())
    assert error.code == "invalid_argument" and error.message == texts.NO_PROJECT


# --- Worktrees ---------------------------------------------------------------------------------------


async def test_start_new_child_creates_worktree_from_coordinator_head(env):
    await env.start_run()
    coordinator = await env.start(worktree="new-top-level", name="coord")
    coord_path = env.app / ".claude" / "worktrees" / "coord"
    assert coordinator["workspace"] == str(coord_path)
    # The coordinator moves into its own worktree and commits there.
    (coord_path / "c.txt").write_text("c\n")
    git(coord_path, "add", "c.txt")
    git(coord_path, "commit", "-q", "-m", "coordinator work")
    ahead = git(coord_path, "rev-parse", "HEAD").strip()
    with closing(env.conn()) as conn:
        conn.execute("UPDATE sessions SET cwd = ? WHERE session_id = ?", (str(coord_path), COORD))
    child = await env.start(worktree="new-child", name="filho")
    path = env.app / ".claude" / "worktrees" / "filho"
    assert child["workspace"] == str(path) and child["branch"] == "filho" and child["state"] == "ready"
    assert git(path, "rev-parse", "HEAD").strip() == ahead
    row = env.session_row(child["sessionId"])
    assert row["cwd"] == str(path) and row["worktree_path"] == str(path) and row["worktree_name"] == "filho"
    assert env.worker_row(child["dispatchId"])["worktree_path"] == str(path)
    # A worker in its own new workspace stays open after it reports.
    assert child["keptOpen"] is True
    worker = env.worker_row(child["dispatchId"])
    assert worker["release_state"] == "retained" and worker["retained_reason"] == "user_requested"


async def test_new_worktree_born_kept_open_reports_default(env):
    await env.start_run()
    child = await env.start(worktree="new-top-level", name="aberto")
    # The default of a worker in its own workspace: the receipt says so (REF 7.5).
    assert child["keepOpenByDefault"] is True and child["keptOpen"] is True
    plain = await env.start(spec="Outra")
    assert "keepOpenByDefault" not in plain and "keptOpen" not in plain

    await env.report(child)
    await env.report(plain)

    # Nothing is armed for the one that stays open; the other one is.
    kept = env.worker_row(child["dispatchId"])
    assert (kept["release_state"], kept["auto_release_at"]) == ("retained", None)
    assert env.worker_row(plain["dispatchId"])["release_state"] == "armed"


async def test_receipt_keeps_what_the_records_say_now(env):
    def prepared(kept: bool):
        return SimpleNamespace(
            task={"id": "task_a"}, dispatch_id="ctx_a", run={"id": "run_a"}, run_created=False,
            session_id="s", agent="claude", model=None, effort=None, mode={"mode": "default"},
            kept_open=kept, request=SimpleNamespace(creates_worktree=False), follow_up_of=None,
            delivery=None, linked_item=None,
        )

    def receipt(kept: bool, release_state: str | None) -> dict:
        worker = {"state": "ready", "stage": None, "last_error": None, "release_state": release_state}
        return env.service.workers._receipt(
            prepared(kept), "ready", worker=worker, workspace=None, branch=None
        )

    # The person chose "Manter aberta" while the worker was starting: the receipt shows it.
    assert receipt(False, "retained")["keptOpen"] is True
    # ... or allowed it to close: the request of the start is no longer the truth.
    assert "keptOpen" not in receipt(True, None)


async def test_new_top_level_uses_repo_head(env):
    await env.start_run()
    receipt = await env.start(worktree="new-top-level", name="topo")
    head = git(env.app, "rev-parse", "HEAD").strip()
    assert git(env.app / ".claude" / "worktrees" / "topo", "rev-parse", "HEAD").strip() == head
    assert receipt["state"] == "ready" and receipt["workspace"].endswith("/.claude/worktrees/topo")


async def test_generated_name_and_branch(env):
    await env.start_run()
    receipt = await env.start(worktree="new-top-level", spec="Corrigir o Botão de Salvar", task_title=None)
    assert re.fullmatch(r"corrigir-o-botao-de-salvar-[0-9a-f]{4}", receipt["branch"])
    assert receipt["workspace"] == str(env.app / ".claude" / "worktrees" / receipt["branch"])


async def test_a_selector_worktree_runs_the_worker_there(env):
    await env.start_run()
    made = await env.start(worktree="new-top-level", name="existente")
    path = made["workspace"]
    receipt = await env.start(worktree=path, spec="Other task")
    assert receipt["workspace"] == path
    assert env.session_row(receipt["sessionId"])["worktree_path"] == path
    # A folder that is neither the project nor a proven worktree of it is refused, with no effects.
    before = env.counts()
    refusal = await refused(env.start(worktree=str(env.app / "src")))
    assert refusal.code == "invalid_argument" and env.counts() == before


async def test_a_failed_worktree_fails_the_start_and_counts_toward_the_breaker(env):
    await env.start_run()
    receipt = await env.start(worktree="new-top-level", name="x", base_branch="nao-existe")
    assert receipt["state"] == "failed" and receipt["failedStage"] == "worktree_create"
    assert "nao-existe" in receipt["lastError"]
    dispatch = env.dispatch_row(receipt["dispatchId"])
    assert dispatch["status"] == "failed" and dispatch["failure_count"] == 1
    assert env.worker_row(receipt["dispatchId"])["state"] == "failed"
    assert env.rows("SELECT status FROM orch_tasks WHERE id = ?", receipt["taskId"])[0]["status"] == "failed"
    # The conversation made for it is closed, not left open for nothing.
    assert env.session_row(receipt["sessionId"])["finished"] == 1


async def test_repo_or_worktree_outside_project_refused_before_git(env, tmp_path, monkeypatch):
    calls: list[tuple] = []

    async def spy(*args, **kwargs):
        calls.append(args)
        raise AssertionError("git must not run")

    monkeypatch.setattr(worktrees, "run_git", spy)
    await env.start_run()
    outside = make_repo(tmp_path / "fora")
    link = env.app / "elo"
    link.symlink_to(outside)
    before = env.counts()
    for params in (
        {"worktree": "new-top-level", "repo": str(outside)},
        {"worktree": "new-top-level", "repo": "../fora"},
        {"worktree": "new-top-level", "repo": str(link)},
        {"worktree": "new-child", "repo": "elo"},
        {"worktree": "new-top-level", "name": "../../x"},
        {"worktree": "new-top-level", "name": ".."},
        {"worktree": str(outside)},
    ):
        error = await refused(env.start(**params))
        assert error.code == "invalid_argument", params
    # Nothing was written: no Task, Dispatch, worker or conversation, and git never ran.
    assert env.counts() == before and calls == []
    assert not (outside / ".claude").exists()


async def test_new_child_accepts_repo_in_a_folder_of_several_repositories(env, tmp_path):
    folder = tmp_path / "multi"
    folder.mkdir()
    repo = make_repo(folder / "uno")
    set_identity(repo)
    make_repo(folder / "dos")
    with closing(env.conn()) as conn:
        conn.execute("UPDATE projects SET path = ?", (str(folder),))
        conn.execute("UPDATE sessions SET cwd = ?", (str(folder),))
    await env.start_run()
    needs = await refused(env.start(worktree="new-child", name="a"))
    assert needs.code == "invalid_argument" and "--repo" in needs.message
    receipt = await env.start(worktree="new-child", name="a", repo="uno")
    assert receipt["workspace"] == str(repo / ".claude" / "worktrees" / "a")


# --- Mode and questions ------------------------------------------------------------------------------


def set_preferences(env, **values) -> None:
    with closing(env.conn()) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO app_state (key, value) VALUES ('preferences', ?)",
            (json.dumps(values),),
        )


async def test_plan_default_becomes_default_for_worker(env):
    await env.start_run()
    set_preferences(env, new_session_mode="plan")
    receipt = await env.start()
    assert env.factory.clients[-1].options.permission_mode == "default"
    assert receipt["mode"]["mode"] == "default" and receipt["mode"]["preferred"] == "plan"
    assert "ExitPlanMode" in receipt["mode"]["detail"]
    set_preferences(env, new_session_mode="acceptEdits")
    other = await env.start(spec="Second")
    assert env.factory.clients[-1].options.permission_mode == "acceptEdits"
    assert "preferred" not in other["mode"]


async def test_worker_session_denies_ask_user_question(env):
    await env.start_run()
    receipt = await env.start()
    context = SimpleNamespace(
        display_name=None, description=None, title=None, tool_use_id="toolu_1", suggestions=[]
    )
    session = env.sessions.get(receipt["sessionId"])
    denial = await session._can_use_tool("AskUserQuestion", {"questions": []}, context)
    assert denial.message == "Use `maestro orchestration ask` para perguntar ao coordenador."
    assert not session.prompts
    # The coordinator is not a worker: it may still ask the person.
    assert env.service.workers.question_denial(COORD) is None
    # Once the worker reported, the conversation answers to the person again.
    await env.report(receipt)
    assert env.service.workers.question_denial(receipt["sessionId"]) is None


async def test_worker_session_denies_enter_plan_mode_in_the_fallback(env):
    await env.start_run()
    receipt = await env.start()
    context = SimpleNamespace(
        display_name=None, description=None, title=None, tool_use_id="toolu_1", suggestions=[]
    )
    session = env.sessions.get(receipt["sessionId"])
    denial = await session._can_use_tool("EnterPlanMode", {}, context)
    assert denial.message == texts.WORKER_PLAN_DENIED
    assert not session.prompts


WORKER_TOOLS_OFF = ["AskUserQuestion", "EnterPlanMode"]


def tools_off(env, session_id: str) -> list[list[str]]:
    """`disallowed_tools` of every process started for the conversation, oldest first."""
    return [
        client.options.disallowed_tools
        for client in env.factory.clients
        if client.options.session_id == session_id
    ]


async def test_the_process_of_a_worker_starts_without_the_question_and_plan_tools(env):
    # In `bypassPermissions` the CLI never calls `can_use_tool`, so the tools are taken away.
    await env.start_run()
    receipt = await env.start()
    assert tools_off(env, receipt["sessionId"]) == [WORKER_TOOLS_OFF]
    # The coordinator is no worker: its process keeps them.
    await env.sessions.send(COORD, "oi")
    assert tools_off(env, COORD) == [[]]


async def test_a_fresh_follow_up_conversation_starts_without_the_tools(env):
    await env.start_run()
    receipt = await env.start()
    await env.report(receipt)
    await env.call("workerRelease", env.coord(), dispatch=receipt["dispatchId"])

    async def gone(session_id: str) -> bool:
        return False

    env.sessions.can_resume = gone
    result = await follow_up(env, receipt)
    assert result["delivery"] == "started_fresh"
    assert tools_off(env, result["sessionId"]) == [WORKER_TOOLS_OFF]


async def test_the_process_made_again_for_a_worker_keeps_the_tools_off(env):
    await env.start_run()
    receipt = await env.start()
    session_id = receipt["sessionId"]
    await env.sessions.get(session_id).close()
    await env.sessions.send(session_id, "continue")  # the person reopens and resumes it
    await settle(lambda: len(tools_off(env, session_id)) == 2)
    assert tools_off(env, session_id) == [WORKER_TOOLS_OFF, WORKER_TOOLS_OFF]


# --- Retry, depth and helpers ------------------------------------------------------------------------


async def test_retry_of_inherits_agent_model_effort(env):
    await env.start_run()
    first = await env.start(model="sonnet", effort="high")
    await env.call("workerStop", env.coord(), dispatch=first["dispatchId"])
    retry = await env.call(
        "workerStart", env.coord(), task=first["taskId"], retry_of=first["dispatchId"]
    )
    assert retry["state"] == "ready" and retry["taskId"] == first["taskId"]
    assert (retry["agent"], retry["model"], retry["effort"]) == ("claude", "sonnet", "high")
    assert env.dispatch_row(retry["dispatchId"])["retry_of_dispatch_id"] == first["dispatchId"]
    # Naming a model on the retry replaces both; the agent still comes from the first attempt.
    await env.call("workerStop", env.coord(), dispatch=retry["dispatchId"])
    again = await env.call(
        "workerStart", env.coord(), task=first["taskId"], retry_of=retry["dispatchId"], model="opus"
    )
    assert again["model"] == "opus" and again.get("effort") != "high"


async def test_a_worker_starts_helpers_in_its_run_and_the_depth_limit_stops_the_chain(env):
    await env.start_run()
    first = await env.start()
    helper = await env.call(
        "workerStart", env.session(first["sessionId"]), agent="claude", spec="Helper task"
    )
    assert helper["state"] == "ready" and helper["runId"] == first["runId"]
    dispatch = env.dispatch_row(helper["dispatchId"])
    assert dispatch["depth"] == 2 and dispatch["creator_dispatch_id"] == first["dispatchId"]
    assert dispatch["creator_session_id"] == first["sessionId"]


async def test_depth_limit_blocks_sub_worker(env):
    env.settings = OrchestrationSettings(nested_worker_max_depth=1)
    await env.start_run()
    first = await env.start()
    before = env.counts()
    error = await refused(
        env.call("workerStart", env.session(first["sessionId"]), agent="claude", spec="Too deep")
    )
    assert error.code == "nested_worker_depth_exceeded"
    assert env.counts() == before


async def test_a_helper_cannot_take_a_task_it_did_not_start(env):
    run = await env.start_run()
    first = await env.start()
    task = await env.add_task(run["id"], spec="Not the helper's")
    error = await refused(
        env.call("workerStart", env.session(first["sessionId"]), agent="claude", task=task["id"])
    )
    assert error.code == "task_not_found"


# --- When the agent is slow ------------------------------------------------------------------------------


async def test_an_agent_that_is_not_ready_in_time_leaves_the_worker_starting(env):
    await env.start_run()
    env.factory.connect_error = AgentError("Não foi possível conectar ao agente.")
    receipt = await env.start(timeout_ms=150)
    assert receipt["state"] == "starting" and receipt["warning"]["code"] == "agent_not_ready"
    assert receipt["next"] == texts.START_AGENT_STARTING
    assert env.dispatch_row(receipt["dispatchId"])["status"] == "pending"
    assert env.worker_row(receipt["dispatchId"])["state"] == "starting"
    # The agent comes up later: the task is handed over and the worker is ready.
    env.factory.connect_error = None
    await settle(lambda: env.worker_row(receipt["dispatchId"])["state"] == "ready", 8)
    assert env.dispatch_row(receipt["dispatchId"])["status"] == "dispatched"
    assert len(env.sent(receipt["sessionId"])) == 1


async def test_stopping_a_worker_that_is_still_starting_ends_the_background_start(env):
    await env.start_run()
    env.factory.connect_error = AgentError("Não foi possível conectar ao agente.")
    receipt = await env.start(timeout_ms=100)
    await env.call("workerStop", env.coord(), dispatch=receipt["dispatchId"])
    env.factory.connect_error = None
    await asyncio.sleep(0.5)
    assert env.worker_row(receipt["dispatchId"])["state"] == "stopped"
    assert env.sent(receipt["sessionId"]) == []


async def stop_during(env, monkeypatch, outcome: str) -> dict:
    """Start a worker whose conversation is stopped while the start still waits."""
    from claudio_maestro.orchestration import workers as workers_module

    async def stopped_then(self, session_id, text, operation, budget):
        rows = env.rows("SELECT id FROM orch_dispatches WHERE assignee_session_id = ?", session_id)
        await env.call("workerStop", env.coord(), dispatch=rows[0]["id"])
        return outcome

    monkeypatch.setattr(workers_module.WorkerService, "_deliver", stopped_then)
    return await env.start()


@pytest.mark.parametrize("outcome", ["started", "unknown", "queued"])
async def test_a_worker_stopped_while_it_starts_gets_a_receipt_with_its_real_state(env, monkeypatch, outcome):
    await env.start_run()
    receipt = await stop_during(env, monkeypatch, outcome)
    assert receipt["state"] == "stopped" and "warning" not in receipt
    assert "worker-show" in receipt["next"] and receipt["dispatchId"] in receipt["next"]
    assert env.worker_row(receipt["dispatchId"])["state"] == "stopped"
    assert env.dispatch_row(receipt["dispatchId"])["status"] == "failed"
    await asyncio.sleep(0.2)  # nothing keeps trying in the background
    assert env.worker_row(receipt["dispatchId"])["state"] == "stopped"


async def test_a_worker_abandoned_while_its_worktree_is_made_gets_a_receipt(env, monkeypatch):
    await env.start_run()
    real = worktrees.create_worktree
    from claudio_maestro.orchestration import workers as workers_module

    async def abandoning(*args, **kwargs):
        rows = env.rows("SELECT id FROM orch_dispatches ORDER BY rowid DESC LIMIT 1")
        await env.call("workerAbandon", env.coord(), dispatch=rows[0]["id"])
        return await real(*args, base_branch="nao-existe", **{k: v for k, v in kwargs.items() if k != "base_branch"})

    monkeypatch.setattr(workers_module, "create_worktree", abandoning)
    receipt = await env.start(worktree="new-top-level", name="corrida")
    assert receipt["state"] == "abandoned"
    assert env.worker_row(receipt["dispatchId"])["state"] == "abandoned"


@pytest.mark.parametrize(("method", "state"), [("workerAbandon", "abandoned"), ("workerStop", "stopped")])
async def test_a_halt_while_the_worktree_is_made_sends_nothing_to_the_conversation(
    env, monkeypatch, method, state
):
    """The real delivery runs: the worker is stopped or abandoned while its worktree is created
    (successfully), and the task must never reach the conversation."""
    from claudio_maestro.orchestration import workers as workers_module

    await env.start_run()
    real = workers_module.create_worktree

    async def halting(*args, **kwargs):
        rows = env.rows("SELECT id FROM orch_dispatches ORDER BY rowid DESC LIMIT 1")
        await env.call(method, env.coord(), dispatch=rows[0]["id"])
        return await real(*args, **kwargs)

    monkeypatch.setattr(workers_module, "create_worktree", halting)
    receipt = await env.start(worktree="new-top-level", name="corrida2")
    await asyncio.sleep(0.3)  # a background start would have sent it by now
    assert receipt["state"] == state and "warning" not in receipt
    assert env.worker_row(receipt["dispatchId"])["state"] == state
    assert env.sent(receipt["sessionId"]) == []
    assert not [c for c in env.factory.clients if c.options.session_id == receipt["sessionId"]]
    assert env.rows("SELECT COUNT(*) AS n FROM orch_chat_sends")[0]["n"] == 0
    if method == "workerStop":
        assert env.session_row(receipt["sessionId"])["finished"] == 1


async def test_a_worker_halted_while_the_agent_is_not_ready_is_not_handed_the_task_later(env):
    await env.start_run()
    env.factory.connect_error = AgentError("Não foi possível conectar ao agente.")
    receipt = await env.start(timeout_ms=100)
    assert receipt["state"] == "starting"
    await env.call("workerAbandon", env.coord(), dispatch=receipt["dispatchId"])
    await asyncio.sleep(0.3)  # an attempt already under way ends (and fails) first
    env.factory.connect_error = None
    await asyncio.sleep(2.5)  # longer than the pause between attempts
    assert env.sent(receipt["sessionId"]) == []
    assert env.worker_row(receipt["dispatchId"])["state"] == "abandoned"


# --- Watching ----------------------------------------------------------------------------------------------


async def test_show_read_and_list(env):
    await env.start_run()
    receipt = await env.start(spec="Look around")
    shown = await env.call("workerShow", env.coord(), dispatch=receipt["dispatchId"])
    assert shown["state"] == "ready" and shown["sessionId"] == receipt["sessionId"]
    assert shown["agent"] == "claude" and shown["workspace"] == str(env.app)
    assert shown["liveness"] in ("live", "closed") and shown["next"] == texts.NEXT_AWAIT_WAKE
    missing = await refused(env.call("workerShow", env.coord(), dispatch="ctx_nope"))
    assert missing.code == "dispatch_not_found"

    read = await env.call("workerRead", env.coord(), dispatch=receipt["dispatchId"])
    roles = [message["role"] for message in read["messages"]]
    assert roles[0] == "user" and "assistant" in roles
    assert read["messages"][0]["blocks"][0].startswith("Você está trabalhando dentro do Maestro")
    assert read["source"] == "transcript" and read["nextCursor"] is None
    one = await env.call("workerRead", env.coord(), dispatch=receipt["dispatchId"], limit=1)
    assert one["count"] == 1 and one["nextCursor"] == 1 and one["total"] == len(read["messages"])
    older = await env.call("workerRead", env.coord(), dispatch=receipt["dispatchId"], limit=1, cursor=1)
    assert older["messages"][0] != one["messages"][0]
    for params, code in (
        ({"source": "x"}, "invalid_argument"), ({"source": "terminal"}, "invalid_argument"),
        ({"limit": 51}, "invalid_argument"), ({"cursor": -1}, "invalid_argument"),
    ):
        error = await refused(env.call("workerRead", env.coord(), dispatch=receipt["dispatchId"], **params))
        assert error.code == code

    # A worker that finished has nothing that comes next, and does not break the list.
    listed = await env.call("workerList", env.coord())
    assert [item["dispatchId"] for item in listed["workers"]] == [receipt["dispatchId"]]
    assert listed["workers"][0]["state"] == "ready" and listed["workers"][0]["title"] == "Look around"
    assert (await env.call("workerList", env.coord(), run=receipt["runId"]))["count"] == 1
    assert (await env.call("workerList", PERSON, run="run_other"))["count"] == 0


async def test_read_is_limited_to_six_blocks_of_1200_characters_per_message(env):
    await env.start_run()
    receipt = await env.start(spec="a" * 5000)
    read = await env.call("workerRead", env.coord(), dispatch=receipt["dispatchId"])
    block = read["messages"][0]["blocks"][0]
    assert len(block) == 1200 and block.endswith("…")


# --- Stop, abandon, release, keep open --------------------------------------------------------------------------


async def test_stop_settles_failed_stopped_and_task_blocked(env):
    await env.start_run()
    receipt = await env.start()
    stopped = await env.call("workerStop", env.coord(), dispatch=receipt["dispatchId"])
    assert stopped["state"] == "stopped" and stopped["processAction"] == "closed"
    assert stopped["alreadySettled"] is False
    dispatch = env.dispatch_row(receipt["dispatchId"])
    assert dispatch["status"] == "failed" and dispatch["last_failure"] == "stopped"
    assert dispatch["failure_count"] == 0
    assert env.worker_row(receipt["dispatchId"])["state"] == "stopped"
    assert env.rows("SELECT status FROM orch_tasks WHERE id = ?", receipt["taskId"])[0]["status"] == "blocked"
    session = env.session_row(receipt["sessionId"])
    assert session["finished"] == 1
    again = await env.call("workerStop", env.coord(), dispatch=receipt["dispatchId"])
    assert again["alreadySettled"] is True and again["state"] == "stopped"


async def test_stop_cancels_the_running_turn(env):
    await env.start_run()
    pause = env.hold_next_turn()
    receipt = await env.start()
    await asyncio.wait_for(pause.reached.wait(), WAIT)
    await env.call("workerStop", env.coord(), dispatch=receipt["dispatchId"])
    assert env.factory.clients[-1].interrupts >= 1
    assert env.worker_row(receipt["dispatchId"])["state"] == "stopped"


async def test_stop_also_stops_the_helpers_of_the_worker(env):
    await env.start_run()
    first = await env.start()
    helper = await env.call(
        "workerStart", env.session(first["sessionId"]), agent="claude", spec="Helper task"
    )
    stopped = await env.call("workerStop", env.coord(), dispatch=first["dispatchId"])
    assert [item["dispatchId"] for item in stopped["helpers"]] == [helper["dispatchId"]]
    assert env.worker_row(helper["dispatchId"])["state"] == "stopped"


async def test_a_person_kept_worker_is_not_stopped_or_released(env):
    await env.start_run()
    receipt = await env.start()
    # The person's "Manter aberta" button is the API of a later task: the row is set directly.
    with closing(env.conn()) as conn:
        conn.execute(
            "UPDATE orch_workers SET release_state = 'retained', retained_reason = 'user_kept'"
            " WHERE dispatch_id = ?", (receipt["dispatchId"],),
        )
    error = await refused(env.call("workerStop", env.coord(), dispatch=receipt["dispatchId"]))
    assert error.code == "terminal_kept_open"
    assert "Manter aberta" in error.message
    assert env.worker_row(receipt["dispatchId"])["state"] == "ready"
    await env.report(receipt)
    released = await env.call("workerRelease", env.coord(), dispatch=receipt["dispatchId"])
    assert released["result"] == "retained"
    assert env.session_row(receipt["sessionId"])["finished"] == 0
    # What the coordinator asked (`worker-keep-open`) does not block a stop of another worker.
    other = await env.start(spec="Other")
    await env.call("workerKeepOpen", env.coord(), dispatch=other["dispatchId"])
    stopped = await env.call("workerStop", env.coord(), dispatch=other["dispatchId"])
    assert stopped["state"] == "stopped"


async def test_stop_that_cannot_prove_the_process_is_gone_is_stop_unknown(env, monkeypatch):
    await env.start_run()
    receipt = await env.start()

    async def broken(*args, **kwargs):
        raise RuntimeError("não fechou")

    monkeypatch.setattr(env.sessions, "close_silently", broken)
    stopped = await env.call("workerStop", env.coord(), dispatch=receipt["dispatchId"])
    assert stopped["state"] == "stop_unknown" and stopped["processAction"] == "unknown"
    assert "não fechou" in stopped["lastError"]
    assert env.worker_row(receipt["dispatchId"])["state"] == "stop_unknown"


async def test_abandon_by_self_refused(env):
    await env.start_run()
    receipt = await env.start()
    before = env.worker_row(receipt["dispatchId"])
    error = await refused(
        env.call("workerAbandon", env.session(receipt["sessionId"]), dispatch=receipt["dispatchId"])
    )
    assert error.code == "invalid_argument"
    assert error.message == texts.ABANDON_SELF.format(dispatch_id=receipt["dispatchId"])
    assert env.worker_row(receipt["dispatchId"]) == before


async def test_abandon_settles_the_dispatch_and_leaves_the_conversation_alone(env):
    await env.start_run()
    receipt = await env.start()
    abandoned = await env.call("workerAbandon", env.coord(), dispatch=receipt["dispatchId"])
    assert abandoned["state"] == "abandoned"
    dispatch = env.dispatch_row(receipt["dispatchId"])
    assert dispatch["status"] == "failed" and dispatch["last_failure"] == "abandoned"
    assert env.session_row(receipt["sessionId"])["finished"] == 0
    assert env.rows("SELECT status FROM orch_tasks WHERE id = ?", receipt["taskId"])[0]["status"] == "blocked"


async def test_only_the_coordinator_controls_a_worker(env):
    await env.start_run()
    receipt = await env.start()
    for method in ("workerStop", "workerAbandon", "workerRelease", "workerKeepOpen"):
        for caller in (env.session(OTHER), PERSON):
            error = await refused(env.call(method, caller, dispatch=receipt["dispatchId"]))
            assert error.code == "forbidden", method
    assert env.worker_row(receipt["dispatchId"])["state"] == "ready"


async def test_release_is_silent_no_delivery_no_digest(env):
    await env.start_run()
    receipt = await env.start()
    early = await refused(env.call("workerRelease", env.coord(), dispatch=receipt["dispatchId"]))
    assert early.code == "invalid_argument"
    await env.report(receipt)
    finished: list = []
    env.sessions._on_finished = lambda *args: finished.append(args)
    messages = env.rows("SELECT COUNT(*) AS n FROM orch_messages")[0]["n"]
    released = await env.call("workerRelease", env.coord(), dispatch=receipt["dispatchId"])
    assert released["result"] == "released" and released["next"] == texts.NEXT_RELEASED
    # The conversation left "Conversas abertas" with none of the effects of the person's Finalizar.
    session = env.session_row(receipt["sessionId"])
    assert session["finished"] == 1 and session["finished_at"] is not None
    assert finished == []
    assert env.rows("SELECT COUNT(*) AS n FROM orch_messages")[0]["n"] == messages
    assert env.worker_row(receipt["dispatchId"])["release_state"] == "released"
    again = await env.call("workerRelease", env.coord(), dispatch=receipt["dispatchId"])
    assert again["result"] == "already_released"
    # The history is still there for `worker-read`.
    read = await env.call("workerRead", env.coord(), dispatch=receipt["dispatchId"])
    assert read["count"] >= 1


async def test_keep_open_retains(env):
    await env.start_run()
    receipt = await env.start()
    kept = await env.call("workerKeepOpen", env.coord(), dispatch=receipt["dispatchId"])
    assert kept["retained"] is True and kept["reason"] == "user_requested"
    worker = env.worker_row(receipt["dispatchId"])
    assert worker["release_state"] == "retained" and worker["retained_reason"] == "user_requested"
    assert worker["auto_release_at"] is None
    await env.report(receipt)
    # An explicit release undoes it.
    released = await env.call("workerRelease", env.coord(), dispatch=receipt["dispatchId"])
    assert released["result"] == "released"
    assert env.worker_row(receipt["dispatchId"])["retained_reason"] is None
    # The flag at start does the same.
    other = await env.start(spec="Other", keep_open=True)
    assert other["keptOpen"] is True
    assert env.worker_row(other["dispatchId"])["retained_reason"] == "user_requested"


# --- Follow-up ---------------------------------------------------------------------------------------------------


async def follow_up(env, receipt: dict, **params) -> dict:
    return await env.call(
        "send", env.coord(), to=f"dispatch:{receipt['dispatchId']}", subject="Mais uma coisa",
        body="Agora ajuste o teste.", **params,
    )


async def test_follow_up_to_a_worker_that_is_still_open_goes_to_the_same_session(env):
    await env.start_run()
    receipt = await env.start()
    await env.report(receipt)
    result = await follow_up(env, receipt)
    assert result["delivery"] == "follow_up" and result["followUpOf"] == receipt["dispatchId"]
    assert result["state"] == "ready" and result["sessionId"] == receipt["sessionId"]
    sent = env.sent(receipt["sessionId"])
    assert len(sent) == 2 and sent[1].endswith("Mais uma coisa\n\nAgora ajuste o teste.")
    assert result["dispatchId"] in sent[1] and result["taskId"] in sent[1]
    new = env.dispatch_row(result["dispatchId"])
    assert new["follow_up_of_dispatch_id"] == receipt["dispatchId"]
    assert new["assignee_session_id"] == receipt["sessionId"] and new["status"] == "dispatched"
    assert new["creator_session_id"] == COORD and new["depth"] == 1
    assert env.worker_row(result["dispatchId"])["state"] == "ready"
    task = env.rows("SELECT * FROM orch_tasks WHERE id = ?", result["taskId"])[0]
    assert task["task_title"] == "Mais uma coisa" and task["run_id"] == receipt["runId"]


async def test_follow_up_to_settled_dispatch_reopens_same_session(env):
    await env.start_run()
    receipt = await env.start()
    await env.report(receipt)
    await env.call("workerRelease", env.coord(), dispatch=receipt["dispatchId"])
    assert env.session_row(receipt["sessionId"])["finished"] == 1
    result = await follow_up(env, receipt)
    assert result["delivery"] == "reopened" and result["sessionId"] == receipt["sessionId"]
    assert result["state"] == "ready"
    assert env.session_row(receipt["sessionId"])["finished"] == 0
    assert len(env.sent(receipt["sessionId"])) == 2


async def test_follow_up_starts_fresh_when_the_conversation_cannot_be_resumed(env):
    await env.start_run()
    receipt = await env.start(spec="Original spec of the work")
    await env.report(receipt)
    await env.call("workerRelease", env.coord(), dispatch=receipt["dispatchId"])
    # The history of the conversation is gone (the client that held it recorded nothing).
    async def gone(session_id: str) -> bool:
        return False

    env.sessions.can_resume = gone
    result = await follow_up(env, receipt)
    assert result["delivery"] == "started_fresh" and result["state"] == "ready"
    assert result["sessionId"] != receipt["sessionId"]
    first = env.sent(result["sessionId"])[0]
    assert texts.FOLLOW_UP_CONTEXT.format(previous_id=receipt["dispatchId"], previous_task=receipt["taskId"]).strip() in first
    assert "Original spec of the work" in first and "Fez, achou, falta nada." in first
    assert env.dispatch_row(result["dispatchId"])["assignee_session_id"] == result["sessionId"]
    assert env.dispatch_row(result["dispatchId"])["follow_up_of_dispatch_id"] == receipt["dispatchId"]


async def test_follow_up_starts_fresh_when_the_session_was_deleted(env):
    await env.start_run()
    receipt = await env.start()
    await env.report(receipt)
    with closing(env.conn()) as conn:
        conn.execute("DELETE FROM sessions WHERE session_id = ?", (receipt["sessionId"],))
    result = await follow_up(env, receipt)
    assert result["delivery"] == "started_fresh" and result["sessionId"] != receipt["sessionId"]


async def test_follow_up_refusals(env):
    await env.start_run()
    receipt = await env.start()
    # Still working: a message is plain mail, not a follow-up (no `delivery`).
    plain = await follow_up(env, receipt)
    assert "delivery" not in plain and plain["recipients"] == [f"dispatch:{receipt['dispatchId']}"]
    await env.service.delivery.settled()  # read: otherwise the report would continue the worker with it
    await env.report(receipt)
    # Only status, dispatch and handoff give a finished worker more work.
    error = await refused(
        env.call("send", env.coord(), to=f"dispatch:{receipt['dispatchId']}", subject="x", type="escalation")
    )
    assert error.code == "dispatch_inactive"
    # Neither a stranger, nor a worker of another branch of the Run.
    stranger = await refused(
        env.call("send", env.session(OTHER), to=f"dispatch:{receipt['dispatchId']}", subject="x")
    )
    assert stranger.code == "task_not_found" and "Nenhum efeito" in stranger.message
    # A stopped worker is retried, not followed up.
    other = await env.start(spec="Other")
    await env.call("workerStop", env.coord(), dispatch=other["dispatchId"])
    stopped = await refused(follow_up(env, other))
    assert stopped.code == "dispatch_inactive" and "--retry-of" in stopped.message


async def test_the_worker_that_started_a_helper_can_give_it_more_work(env):
    await env.start_run()
    first = await env.start()
    helper = await env.call(
        "workerStart", env.session(first["sessionId"]), agent="claude", spec="Helper task"
    )
    await env.report(helper)
    result = await env.call(
        "send", env.session(first["sessionId"]), to=f"dispatch:{helper['dispatchId']}", subject="Again"
    )
    assert result["delivery"] == "follow_up"
    new = env.dispatch_row(result["dispatchId"])
    assert new["creator_dispatch_id"] == first["dispatchId"] and new["depth"] == 2


async def test_a_second_message_to_an_old_dispatch_goes_to_the_active_follow_up(env):
    await env.start_run()
    receipt = await env.start()
    await env.report(receipt)
    first = await follow_up(env, receipt)
    assert first["delivery"] == "follow_up"
    before = env.counts()
    second = await follow_up(env, receipt)
    # The follow-up is still working: the message is mail to it, with no new Dispatch.
    assert "delivery" not in second and second["recipients"] == [f"dispatch:{first['dispatchId']}"]
    assert env.counts() == before
    await settle(lambda: len(env.sent(receipt["sessionId"])) == 3)


async def test_a_second_message_to_an_old_dispatch_follows_up_from_the_newest_one(env):
    await env.start_run()
    receipt = await env.start()
    await env.report(receipt)
    first = await follow_up(env, receipt)
    await env.report({**receipt, "taskId": first["taskId"], "dispatchId": first["dispatchId"]})
    second = await follow_up(env, receipt)
    assert second["delivery"] == "follow_up" and second["followUpOf"] == first["dispatchId"]
    assert env.dispatch_row(second["dispatchId"])["follow_up_of_dispatch_id"] == first["dispatchId"]
    # Sent to the middle of the chain, it still goes after the newest.
    await env.report({**receipt, "taskId": second["taskId"], "dispatchId": second["dispatchId"]})
    third = await follow_up(env, {**receipt, "dispatchId": first["dispatchId"]})
    assert third["followUpOf"] == second["dispatchId"]


# --- Mail a worker had not read when it reported -------------------------------------------------------


async def working(env, **params) -> tuple[dict, object]:
    """A worker in the middle of its turn (the pause to release when the turn may end)."""
    pause = env.hold_next_turn()
    receipt = await env.start(**params)
    await asyncio.wait_for(pause.reached.wait(), WAIT)
    return receipt, pause


async def steer(env, receipt: dict, subject: str = "Junte a develop", caller=None, **params) -> dict:
    return await env.call(
        "send", caller or env.coord(), to=f"dispatch:{receipt['dispatchId']}", subject=subject,
        body=params.pop("body", "E teste tudo junto."), **params,
    )


def follow_ups(env, receipt: dict) -> list[dict]:
    return env.rows(
        "SELECT * FROM orch_dispatches WHERE follow_up_of_dispatch_id = ?", receipt["dispatchId"]
    )


def message_row(env, message_id: str) -> dict:
    return env.rows("SELECT * FROM orch_messages WHERE id = ?", message_id)[0]


def notices(env, subject: str = texts.SUBJECT_MAIL_NOT_READ) -> list[dict]:
    return env.rows("SELECT * FROM orch_messages WHERE subject = ? ORDER BY sequence", subject)


async def test_mail_unread_when_the_worker_reports_becomes_its_follow_up_once(env):
    await env.start_run()
    receipt, pause = await working(env)
    sent = await steer(env, receipt)
    assert "delivery" not in sent  # plain mail: the worker is still in its turn
    await env.report(receipt)  # ... and it reports in that same turn, without having seen it

    [new] = follow_ups(env, receipt)
    assert new["assignee_session_id"] == receipt["sessionId"]
    # The Task holds the message now, so its own card is taken back in the same transaction.
    assert message_row(env, sent["messageId"])["read"] == 1
    assert env.send_states(receipt["sessionId"]) == ["retracted"]
    assert env.sent(receipt["sessionId"])[1:] == []  # nothing goes in before the turn ends

    pause.release.set()
    await settle(lambda: env.dispatch_row(new["id"])["status"] == "dispatched")
    await env.service.delivery.settled()
    [briefing] = env.sent(receipt["sessionId"])[1:]
    assert "Junte a develop" in briefing and "E teste tudo junto." in briefing
    assert new["id"] in briefing and new["task_id"] in briefing  # it can report this work
    assert notices(env) == []
    # The conversation is the follow-up's now: the finished Dispatch does not close it.
    assert env.worker_row(receipt["dispatchId"])["release_state"] is None

    # The coordinator learns of it in the report itself, so it does not send the request again.
    [report] = env.rows("SELECT * FROM orch_messages WHERE type = 'worker_done'")
    with closing(env.conn()) as conn:
        hint = report_hint(conn, report)
    assert new["id"] in hint and new["task_id"] in hint

    # The new Task has its own report, and nothing is left behind it.
    await env.report({**receipt, "taskId": new["task_id"], "dispatchId": new["id"]})
    assert env.dispatch_row(new["id"])["status"] == "completed"
    assert follow_ups(env, {"dispatchId": new["id"]}) == []


async def test_several_unread_messages_become_one_follow_up_in_order(env):
    await env.start_run()
    receipt, pause = await working(env)
    await steer(env, receipt, "Primeiro", body="corpo um")
    await steer(env, receipt, "Segundo", body="corpo dois", type="handoff", payload='{"pr": 7}')
    await env.report(receipt)
    pause.release.set()
    [new] = follow_ups(env, receipt)
    await settle(lambda: env.dispatch_row(new["id"])["status"] == "dispatched")
    await env.service.delivery.settled()
    [briefing] = env.sent(receipt["sessionId"])[1:]
    places = [briefing.index(part) for part in ("corpo um", "Segundo", "corpo dois", '{"pr": 7}')]
    assert places == sorted(places)


@pytest.mark.parametrize("order", ["send_first", "report_first", "together"])
async def test_a_message_that_races_the_report_reaches_the_worker_exactly_once(env, order):
    await env.start_run()
    receipt, pause = await working(env)
    # The send may wait for the worker to be free, which only happens once its turn ends.
    if order == "send_first":
        await steer(env, receipt)
        await env.report(receipt)
        sending = None
    elif order == "report_first":
        await env.report(receipt)
        sending = asyncio.ensure_future(steer(env, receipt))
    else:
        sending = asyncio.ensure_future(steer(env, receipt))
        await env.report(receipt)
    await asyncio.sleep(0.05)
    pause.release.set()
    if sending is not None:
        await asyncio.wait_for(sending, WAIT)
    [new] = follow_ups(env, receipt)
    await settle(lambda: env.dispatch_row(new["id"])["status"] == "dispatched")
    await env.service.delivery.settled()
    await asyncio.sleep(0.05)
    # The same conversation, one more turn, the text once.
    assert new["assignee_session_id"] == receipt["sessionId"]
    texts_sent = env.sent(receipt["sessionId"])
    assert len(texts_sent) == 2 and texts_sent[1].count("E teste tudo junto.") == 1
    assert notices(env) == []


async def test_a_report_between_the_look_and_the_write_of_a_send_keeps_the_conversation(env):
    """The send looks at the worker (still working) before its transaction, and the report lands in
    between: the follow-up goes to the same conversation, not to a new one."""
    await env.start_run()
    receipt = await env.start()
    read = env.service.read

    async def read_then_report(work):
        env.service.read = read
        answer = await read(work)
        await env.report(receipt)
        return answer

    env.service.read = read_then_report
    result = await steer(env, receipt)
    assert result["delivery"] == "follow_up" and result["sessionId"] == receipt["sessionId"]


async def test_mail_the_worker_read_with_check_starts_nothing(env):
    await env.start_run()
    receipt, pause = await working(env)
    await steer(env, receipt)
    await env.call("check", env.session(receipt["sessionId"]))
    await env.report(receipt)
    pause.release.set()
    await env.service.delivery.settled()
    assert follow_ups(env, receipt) == [] and notices(env) == []


async def test_a_late_answer_continues_the_worker_with_its_question(env):
    await env.start_run()
    receipt, pause = await working(env)
    asked = await env.call(
        "ask", env.session(receipt["sessionId"]), question="Uso a porta A\nou a B?", timeout_ms=1
    )
    await env.call("reply", env.coord(), id=asked["messageId"], body="A de cima")
    await env.report(receipt)
    pause.release.set()
    [new] = follow_ups(env, receipt)
    [task] = env.rows("SELECT * FROM orch_tasks WHERE id = ?", new["task_id"])
    question, answer = task["spec"].index("> Uso a porta A\n> ou a B?"), task["spec"].index("A de cima")
    assert question < answer


async def test_a_repeated_report_that_names_no_dispatch_does_not_end_the_follow_up(env):
    await env.start_run()
    receipt, pause = await working(env)
    await steer(env, receipt)
    report = dict(type="worker_done", subject="d", body="x", payload='{"outcome": "succeeded"}')
    await env.call("send", env.session(receipt["sessionId"]), **report)
    error = await refused(env.call("send", env.session(receipt["sessionId"]), **report))
    assert (error.code, error.message) == ("invalid_argument", texts.WORKER_DONE_NEEDS_IDS)
    [new] = follow_ups(env, receipt)
    pause.release.set()
    await settle(lambda: env.dispatch_row(new["id"])["status"] == "dispatched")
    assert "E teste tudo junto." in env.sent(receipt["sessionId"])[1]
    # Once it began, the report of its own turn needs no ids, as always.
    await env.call("send", env.session(receipt["sessionId"]), **report)
    assert env.dispatch_row(new["id"])["status"] == "completed"


async def test_the_same_report_twice_continues_the_mail_once(env):
    await env.start_run()
    receipt, pause = await working(env)
    await steer(env, receipt)
    await env.report(receipt)
    await env.report(receipt)
    pause.release.set()
    assert len(follow_ups(env, receipt)) == 1


async def test_mail_that_cannot_continue_the_worker_is_told_to_the_coordinator(env):
    """Who has no right to give the worker more work (another worker of the Run), and what is not
    work at all: the report settles, no Task starts, and the coordinator hears once of each message
    (in one notice, or in two when their cards are taken back in separate passes)."""
    await env.start_run()
    receipt, pause = await working(env)
    peer = await env.start(spec="Other")
    first = await steer(env, receipt, "Do colega", caller=env.session(peer["sessionId"]))
    second = await steer(env, receipt, "Decida", type="escalation")
    await env.report(receipt)
    assert env.dispatch_row(receipt["dispatchId"])["status"] == "completed"
    assert follow_ups(env, receipt) == []
    pause.release.set()
    ids = (first["messageId"], second["messageId"])
    await settle(lambda: all(any(i in told["body"] for told in notices(env)) for i in ids))
    await env.service.delivery.settled()
    told = notices(env)
    assert {notice["to_address"] for notice in told} == {f"run:{receipt['runId']}"}
    assert all(receipt["dispatchId"] in notice["body"] for notice in told)
    bodies = "\n".join(notice["body"] for notice in told)
    assert [bodies.count(i) for i in ids] == [1, 1]
    assert "Do colega" in bodies and "Decida" in bodies
    assert env.sent(receipt["sessionId"])[1:] == []


async def test_mail_with_an_image_is_told_and_does_not_hold_the_rest(env):
    """A Task is text: the image cannot go in it, and is not dropped without a word."""
    await env.start_run()
    receipt, pause = await working(env)
    images = json.dumps({"images": [{"media_type": "image/png", "data": PNG}]})
    pictured = await steer(env, receipt, "Veja a tela", payload=images)
    await steer(env, receipt, "Só texto")
    await env.report(receipt)
    [new] = follow_ups(env, receipt)
    pause.release.set()
    await settle(lambda: len(notices(env)) == 1)
    [task] = env.rows("SELECT * FROM orch_tasks WHERE id = ?", new["task_id"])
    assert task["task_title"] == "Só texto" and "Veja a tela" not in task["spec"]
    assert pictured["messageId"] in notices(env)[0]["body"]


async def test_a_reply_to_a_worker_that_is_over_is_refused_not_lost(env):
    await env.start_run()
    receipt, pause = await working(env)
    asked = await env.call(
        "send", env.session(receipt["sessionId"]), type="escalation", subject="Travei", body="Ajuda"
    )
    await env.report(receipt, "failed")
    pause.release.set()
    before = env.rows("SELECT COUNT(*) AS n FROM orch_messages")
    error = await refused(env.call("reply", env.coord(), id=asked["messageId"], body="Use a outra API"))
    assert error.code == "dispatch_inactive" and f"send --to dispatch:{receipt['dispatchId']}" in error.message
    assert env.rows("SELECT COUNT(*) AS n FROM orch_messages") == before


async def test_a_reply_to_a_worker_that_is_over_goes_to_whoever_still_reads_it(env):
    """The follow-up of the worker, or its coordinator when a colleague answers it."""
    await env.start_run()
    receipt, pause = await working(env)
    peer = await env.start(spec="Other")
    asked = [
        (await env.call(
            "send", env.session(receipt["sessionId"]), to=f"dispatch:{peer['dispatchId']}",
            subject=subject, body="Qual porta?",
        ))["messageId"]
        for subject in ("Uma", "Duas")
    ]
    await env.report(receipt)
    await env.call("reply", env.session(peer["sessionId"]), id=asked[0], body="A 6620")
    [told] = env.rows("SELECT * FROM orch_messages WHERE body LIKE '%A 6620'")
    assert told["to_address"] == f"run:{receipt['runId']}" and '"Uma"' in told["body"]

    sending = asyncio.ensure_future(steer(env, receipt))
    await settle(lambda: follow_ups(env, receipt) != [])
    [new] = follow_ups(env, receipt)
    await env.call("reply", env.session(peer["sessionId"]), id=asked[1], body="A 6630")
    [told] = env.rows("SELECT * FROM orch_messages WHERE body = 'A 6630'")
    assert told["to_address"] == f"dispatch:{new['id']}"
    pause.release.set()
    await asyncio.wait_for(sending, WAIT)
    await settle(lambda: any("A 6630" in text for text in env.sent(receipt["sessionId"])))


async def test_a_follow_up_that_cannot_be_made_does_not_lose_the_report_or_the_mail(env, monkeypatch):
    await env.start_run()
    receipt, pause = await working(env)
    await steer(env, receipt)

    def broken(*args, **kwargs):
        raise RuntimeError("quebrou no meio")

    monkeypatch.setattr("claudio_maestro.orchestration.workers.create_worker", broken)
    before = env.counts()
    await env.report(receipt)
    assert env.dispatch_row(receipt["dispatchId"])["status"] == "completed"
    assert env.counts() == before  # what the attempt wrote was undone
    pause.release.set()
    await settle(lambda: len(notices(env)) == 1)


@pytest.mark.parametrize("ending", ["workerStop", "workerAbandon", "person"])
async def test_mail_unread_when_the_worker_ends_without_a_report_is_told(env, ending):
    env.on_event = env.service.on_session_event
    await env.start_run()
    receipt, pause = await working(env)
    sent = await steer(env, receipt)
    if ending == "person":
        await env.sessions.update(receipt["sessionId"], finished=True)
    else:
        await env.call(ending, env.coord(), dispatch=receipt["dispatchId"])
    pause.release.set()
    await settle(lambda: notices(env) != [])
    await env.service.delivery.settled()
    [notice] = notices(env)
    assert sent["messageId"] in notice["body"]
    assert env.sent(receipt["sessionId"])[1:] == []


# Another turn that begins before the briefing of the follow-up proves nothing about it.


def times_sent(env, receipt: dict, words: str) -> int:
    return "\n".join(env.sent(receipt["sessionId"])).count(words)


async def reported_with_mail(env) -> tuple[dict, object, dict, dict]:
    """A worker that reported with a message unread and is still in that turn: what the start gave,
    the pause that holds the turn, the message and the Dispatch of the follow-up. The turns are
    observed, as in the app."""
    env.on_event = env.service.on_session_event
    await env.start_run()
    receipt, pause = await working(env)
    sent = await steer(env, receipt, "Primeiro", body="pedido-um")
    await env.report(receipt)
    [new] = follow_ups(env, receipt)
    return receipt, pause, sent, new


async def started(env, dispatch_id: str) -> None:
    await settle(lambda: env.dispatch_row(dispatch_id)["status"] == "dispatched")
    await settle(lambda: env.worker_row(dispatch_id)["state"] == "ready")


@pytest.mark.parametrize("to", ["dispatch", "conversation"])
async def test_a_card_that_opens_a_turn_first_does_not_take_the_place_of_the_briefing(env, to):
    receipt, pause, _, new = await reported_with_mail(env)
    if to == "dispatch":
        # The lineage takes it to the follow-up, which has not started.
        await steer(env, receipt, "Segundo", body="pedido-dois")
    else:
        await env.call(
            "send", env.coord(), to=f"maestro_session_id:{receipt['sessionId']}", subject="Segundo",
            body="pedido-dois",
        )
    await asyncio.sleep(0.2)  # the delivery of the briefing is between two looks when the turn ends
    pause.release.set()
    await settle(lambda: times_sent(env, receipt, "pedido-um") and times_sent(env, receipt, "pedido-dois"))
    await started(env, new["id"])
    await env.service.delivery.settled()
    assert (times_sent(env, receipt, "pedido-um"), times_sent(env, receipt, "pedido-dois")) == (1, 1)
    assert len(env.sent(receipt["sessionId"])) == 3  # each in a turn of its own
    if to == "dispatch":
        # What is written to the Dispatch comes after what the Dispatch is.
        assert "pedido-um" in env.sent(receipt["sessionId"])[1]
    assert notices(env) == []


async def test_a_message_of_the_person_does_not_take_the_place_of_the_briefing(env):
    receipt, pause, _, new = await reported_with_mail(env)
    await asyncio.sleep(0.2)
    pause.release.set()
    await settle(lambda: env.sessions.worker_facts(receipt["sessionId"])["state"] == "idle")
    await env.sessions.send(receipt["sessionId"], "oi, é a pessoa")
    await settle(lambda: times_sent(env, receipt, "pedido-um"))
    await started(env, new["id"])
    assert times_sent(env, receipt, "pedido-um") == times_sent(env, receipt, "oi, é a pessoa") == 1
    assert notices(env) == []


async def test_mail_waits_for_the_briefing_of_a_worker_that_is_starting(env):
    """A first start is no different: what is written to the Dispatch goes in after its briefing."""
    env.on_event = env.service.on_session_event
    await env.start_run()
    real = env.sessions.send_mail
    ready = asyncio.Event()

    async def not_ready(session_id, text, **options):
        if options["operation_id"].startswith("worker-start:") and not ready.is_set():
            return "queued"
        return await real(session_id, text, **options)

    env.sessions.send_mail = not_ready
    starting = asyncio.ensure_future(env.start())
    await settle(lambda: env.counts()["orch_workers"] == 1)
    [dispatch] = env.rows("SELECT * FROM orch_dispatches")
    receipt = {"dispatchId": dispatch["id"], "sessionId": dispatch["assignee_session_id"]}
    await steer(env, receipt, "Segundo", body="pedido-dois")
    await env.service.delivery.settled()
    assert env.sent(receipt["sessionId"]) == [] and env.send_states(receipt["sessionId"]) == ["queued"]
    ready.set()
    assert (await starting)["state"] == "ready"
    await settle(lambda: len(env.sent(receipt["sessionId"])) == 2)
    assert "Fix the bug" in env.sent(receipt["sessionId"])[0]
    assert "pedido-dois" in env.sent(receipt["sessionId"])[1]


async def test_the_turn_open_at_a_restart_does_not_prove_that_the_follow_up_began(env):
    """The agentd keeps the turn in which the worker reported: it is older than the follow-up."""
    receipt, pause, sent, new = await reported_with_mail(env)
    await env.service.aclose()  # the backend goes, and the delivery in flight with it
    env.service = OrchestrationService(
        env.db_path, env.sessions, lambda: env.settings, clock=env.clock
    )
    env.state.orchestration = env.service
    env.on_event = env.service.on_session_event

    await env.service.turnstops.start(set())
    await env.service.delivery.start()

    assert env.worker_row(new["id"])["state"] == "start_unknown"
    [notice] = [row for row in env.rows("SELECT * FROM orch_messages") if "Primeiro" in row["body"]
                and row["from_address"] == f"maestro:{new['id']}"]
    assert notice["to_address"] == f"run:{receipt['runId']}" and sent["messageId"] in notice["body"]
    # Neither the end of that turn nor another one changes it.
    pause.release.set()
    await settle(lambda: env.sessions.worker_facts(receipt["sessionId"])["state"] == "idle")
    await env.sessions.send(receipt["sessionId"], "oi, é a pessoa")
    await env.service.turnstops.settled()
    assert env.worker_row(new["id"])["state"] == "start_unknown"


@pytest.mark.parametrize("ending", ["workerStop", "workerAbandon", "person", "person_unheard", "deleted"])
async def test_mail_of_a_follow_up_that_never_started_is_told_when_it_ends(env, ending):
    """Right after the report the message is only in the Task of a follow-up that has not begun."""
    receipt, pause, sent, new = await reported_with_mail(env)
    second = await steer(env, receipt, "Segundo", body="pedido-dois")
    if ending == "person_unheard":
        # No event of it is heard: the delivery of the briefing finds the conversation finished.
        env.on_event = lambda event: None
    if ending.startswith("person"):
        await env.sessions.update(receipt["sessionId"], finished=True)
    elif ending == "deleted":
        with closing(env.conn()) as conn:
            conn.execute("DELETE FROM sessions WHERE session_id = ?", (receipt["sessionId"],))
        await env.service.turnstops.close_deleted()
    else:
        await env.call(ending, env.coord(), dispatch=new["id"])
    pause.release.set()
    await settle(lambda: notices(env) != [])
    await asyncio.sleep(1.2)  # another look of the delivery of the briefing
    await env.service.delivery.settled()
    [notice] = notices(env)
    assert notice["to_address"] == f"run:{receipt['runId']}"
    for part in (sent["messageId"], "Primeiro", second["messageId"], "Segundo", new["id"]):
        assert part in notice["body"]
    assert env.dispatch_row(new["id"])["status"] == "failed"
    assert times_sent(env, receipt, "pedido-um") == times_sent(env, receipt, "pedido-dois") == 0


async def test_a_follow_up_whose_briefing_is_in_doubt_is_told_with_its_mail(env, monkeypatch):
    """No receipt waits for the follow-up of unread mail, so the coordinator is told instead."""
    receipt, pause, sent, new = await reported_with_mail(env)
    real = env.sessions.send_mail

    async def broken(session_id, text, **options):
        if options["operation_id"].startswith("worker-start:"):
            raise RuntimeError("quebrou no meio")
        return await real(session_id, text, **options)

    monkeypatch.setattr(env.sessions, "send_mail", broken)
    pause.release.set()
    await settle(lambda: notices(env, texts.SUBJECT_START_UNCONFIRMED) != [])
    [notice] = notices(env, texts.SUBJECT_START_UNCONFIRMED)
    assert sent["messageId"] in notice["body"] and new["id"] in notice["body"]
    assert env.worker_row(new["id"])["state"] == "start_unknown"


async def test_mail_to_a_worker_whose_worktree_could_not_be_made_is_told(env, monkeypatch):
    from claudio_maestro.orchestration import workers as workers_module

    await env.start_run()
    reached, go = asyncio.Event(), asyncio.Event()

    async def failing(*args, **kwargs):
        reached.set()
        await go.wait()
        raise OrchestrationError("worktree_create_failed", "sem espaço")

    monkeypatch.setattr(workers_module, "create_worktree", failing)
    starting = asyncio.ensure_future(env.start(worktree="new-top-level", name="cheia"))
    await reached.wait()
    [dispatch] = env.rows("SELECT * FROM orch_dispatches")
    sent = await steer(env, {"dispatchId": dispatch["id"]})
    go.set()
    receipt = await starting
    assert receipt["state"] == "failed" and env.send_states(receipt["sessionId"]) == ["retracted"]
    [notice] = notices(env)
    assert sent["messageId"] in notice["body"]


async def test_a_start_in_doubt_or_under_way_is_shown_with_the_command_that_follows_it(env, monkeypatch):
    await env.start_run()
    receipt, pause = await working(env)
    await env.report(receipt)
    sending = asyncio.ensure_future(steer(env, receipt))
    await settle(lambda: follow_ups(env, receipt) != [])
    [new] = follow_ups(env, receipt)
    shown = await env.call("workerShow", env.coord(), dispatch=new["id"])
    assert (shown["state"], shown["next"]) == ("starting", texts.START_AGENT_STARTING)
    # A worker that finished has nothing that comes next, and does not break the list.
    listed = await env.call("workerList", env.coord())
    assert [item["next"] for item in listed["workers"] if item["dispatchId"] == new["id"]] == [shown["next"]]

    async def broken(*args, **kwargs):
        raise RuntimeError("quebrou no meio")

    monkeypatch.setattr(env.sessions, "send_mail", broken)
    pause.release.set()
    result = await asyncio.wait_for(sending, WAIT)
    command = f"maestro orchestration worker-show --dispatch {new['id']}"
    assert result["state"] == "outcome_unknown" and command in result["next"]
    shown = await env.call("workerShow", env.coord(), dispatch=new["id"])
    assert shown["state"] == "start_unknown" and command in shown["next"]
    assert notices(env, texts.SUBJECT_START_UNCONFIRMED) == []  # the receipt said it


# --- Interrupt ---------------------------------------------------------------------------------------------------------


async def test_interrupt_cancels_turn_and_delivers_next(env):
    await env.start_run()
    pause = env.hold_next_turn()
    receipt = await env.start()
    await asyncio.wait_for(pause.reached.wait(), WAIT)
    client = env.factory.clients[-1]
    result = await env.call(
        "send", env.coord(), to=f"dispatch:{receipt['dispatchId']}", subject="Muda o rumo",
        body="Faça outra coisa.", interrupt=True,
    )
    assert result["interrupt"] == {"interrupted": True} and result["next"] == texts.NEXT_INTERRUPTED
    assert client.interrupts == 1
    await settle(lambda: len(env.sent(receipt["sessionId"])) == 2)
    assert "Muda o rumo" in env.sent(receipt["sessionId"])[1]
    # Written right after the conversation takes the text.
    await settle(lambda: env.send_states(receipt["sessionId"]) == ["delivered"])


async def test_interrupt_of_an_idle_worker_is_plain_mail_and_never_twice_per_turn(env):
    await env.start_run()
    receipt = await env.start()
    result = await env.call(
        "send", env.coord(), to=f"dispatch:{receipt['dispatchId']}", subject="Oi", interrupt=True
    )
    assert result["interrupt"] == {"interrupted": False}
    assert result["next"] == texts.NEXT_INTERRUPT_NOT_RUNNING
    await settle(lambda: len(env.sent(receipt["sessionId"])) == 2)


async def test_interrupt_refusals(env):
    await env.start_run()
    receipt = await env.start()
    for params, message in (
        ({"to": f"maestro_session_id:{OTHER}"}, texts.INTERRUPT_ONLY_DISPATCH),
        ({"to": "@all"}, texts.INTERRUPT_ONLY_DISPATCH),
        ({"to": f"dispatch:{receipt['dispatchId']}", "type": "worker_done"}, texts.INTERRUPT_NO_REPORTS),
        ({"to": f"dispatch:{receipt['dispatchId']}", "type": "heartbeat"}, texts.INTERRUPT_NO_REPORTS),
        ({"to": f"dispatch:{receipt['dispatchId']}", "type": "escalation"}, texts.INTERRUPT_NO_REPORTS),
        ({"to": f"dispatch:{receipt['dispatchId']}", "type": "decision_gate"}, texts.INTERRUPT_NO_REPORTS),
    ):
        error = await refused(env.call("send", env.coord(), subject="s", interrupt=True, **params))
        assert error.code == "invalid_argument" and error.message == message
    with closing(env.conn()) as conn:
        conn.execute("UPDATE sessions SET provider = 'terminal' WHERE session_id = ?", (receipt["sessionId"],))
    error = await refused(
        env.call("send", env.coord(), to=f"dispatch:{receipt['dispatchId']}", subject="s", interrupt=True)
    )
    assert error.code == "unsupported_capability"
    assert env.rows("SELECT COUNT(*) AS n FROM orch_messages WHERE subject = 's'")[0]["n"] == 0


# --- dispatch --inject -----------------------------------------------------------------------------------------------


async def test_dispatch_inject_types_the_task_to_a_conversation(env):
    run = await env.start_run()
    task = await env.add_task(run["id"], spec="Typed task")
    env.add_session("44444444-4444-4444-8444-444444444444")
    with closing(env.conn()) as conn:
        conn.execute("UPDATE sessions SET cwd = ? WHERE session_id LIKE '4444%'", (str(env.app),))
    sent = await env.call(
        "dispatch", env.coord(), task=task["id"], to="maestro_session_id:44444444-4444-4444-8444-444444444444",
        inject=True,
    )
    assert sent["injected"] is True
    await settle(lambda: len(env.sent("44444444-4444-4444-8444-444444444444")) == 1)
    assert "Typed task" in env.sent("44444444-4444-4444-8444-444444444444")[0]



async def test_old_armed_dispatch_does_not_close_a_follow_up_kept_open(env):
    await env.start_run()
    first = await env.start()
    await env.report(first)
    assert env.worker_row(first["dispatchId"])["release_state"] == "armed"

    result = await follow_up(env, first)

    # The conversation passed to the new Dispatch: the old count was disarmed.
    assert result["delivery"] == "follow_up"
    old = env.worker_row(first["dispatchId"])
    assert (old["release_state"], old["auto_release_at"]) == (None, None)
    # The person keeps the follow-up open, and it reports.
    new = {**first, "dispatchId": result["dispatchId"], "taskId": result["taskId"]}
    await env.service.autorelease.keep_open_by_person(new["dispatchId"], True)
    await env.report(new)
    assert env.worker_row(new["dispatchId"])["release_state"] == "retained"
    # Even a count the old one still had (a restart left it) cannot close that conversation.
    with closing(env.conn()) as conn:
        conn.execute(
            "UPDATE orch_workers SET release_state = 'armed', auto_release_at = 1 WHERE dispatch_id = ?",
            (first["dispatchId"],),
        )
    released = await env.service.workers.release(
        None, {"dispatch": first["dispatchId"]}, person=True, auto=True
    )
    assert released["result"] == "retained"
    assert env.session_row(first["sessionId"])["finished"] == 0
    assert env.worker_row(first["dispatchId"])["auto_release_at"] is None


async def test_allow_does_not_undo_what_the_coordinator_kept_open(env):
    await env.start_run()
    receipt = await env.start(keep_open=True)
    await env.report(receipt)

    result = await env.service.autorelease.keep_open_by_person(receipt["dispatchId"], False)

    worker = env.worker_row(receipt["dispatchId"])
    assert (worker["release_state"], worker["retained_reason"]) == ("retained", "user_requested")
    assert result["keptOpen"] is True and result["keptOpenBy"] == "user_requested"


async def test_allow_with_the_setting_off_arms_nothing(env):
    env.settings = OrchestrationSettings(worker_auto_release=False)
    await env.start_run()
    receipt = await env.start()
    await env.service.autorelease.keep_open_by_person(receipt["dispatchId"], True)
    await env.report(receipt)

    await env.service.autorelease.keep_open_by_person(receipt["dispatchId"], False)

    worker = env.worker_row(receipt["dispatchId"])
    assert (worker["release_state"], worker["auto_release_at"], worker["retained_reason"]) == (
        None, None, None,
    )
