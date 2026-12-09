"""The role of a conversation in the orchestration (worker or coordinator), and what it changes."""

from contextlib import closing

import pytest

from claudio_maestro.orchestration.roles import Roles
from orchestration.helpers import insert_dispatch, insert_run, insert_task
from orchestration.rpc_env import COORD, OTHER, WORKER, RpcEnv

pytestmark = pytest.mark.anyio


@pytest.fixture
def env(tmp_path):
    return RpcEnv(tmp_path)


def start_worker(env: RpcEnv, run_id: str = "run_a", task_id: str = "task_a") -> None:
    with closing(env.conn()) as conn:
        insert_task(conn, task_id, run_id)
        insert_dispatch(conn, f"disp_{task_id}", run_id, task_id, assignee_session_id=WORKER)


def test_role_of_worker_and_coordinator(env):
    roles = Roles(env.db_path)
    with closing(env.conn()) as conn:
        insert_run(conn, "run_a", coordinator_session_id=COORD)
    start_worker(env)
    assert roles.role_of(COORD) == "coordinator"
    assert roles.role_of(WORKER) == "worker"
    assert roles.role_of(OTHER) is None
    with closing(env.conn()) as conn:
        conn.execute("UPDATE orch_runs SET retired_at = 5 WHERE id = 'run_a'")
    roles.invalidate()
    assert roles.role_of(COORD) is None
    assert roles.role_of(WORKER) == "worker"


def test_worker_wins_over_coordinator(env):
    roles = Roles(env.db_path)
    with closing(env.conn()) as conn:
        insert_run(conn, "run_a", coordinator_session_id=WORKER)
        insert_run(conn, "run_b", coordinator_session_id=COORD)
        insert_task(conn, "task_b", "run_b")
        insert_dispatch(conn, "disp_b", "run_b", "task_b", assignee_session_id=WORKER)
    assert roles.role_of(WORKER) == "worker"
    assert roles.role_of(COORD) == "coordinator"


def test_invalidate_reports_changed_sessions(env):
    roles = Roles(env.db_path)
    with closing(env.conn()) as conn:
        insert_run(conn, "run_a", coordinator_session_id=COORD)
    assert roles.invalidate() == {COORD}
    assert roles.invalidate() == set()
    start_worker(env)
    assert roles.invalidate() == {WORKER}
    with closing(env.conn()) as conn:
        conn.execute("UPDATE orch_runs SET retired_at = 5 WHERE id = 'run_a'")
    assert roles.invalidate() == {COORD}


async def test_the_service_announces_the_sessions_whose_role_changed(env):
    announced: list[str] = []

    async def announce(session_id: str) -> None:
        announced.append(session_id)

    env.sessions.announce_session = announce
    await env.start_run(COORD)
    assert announced == [COORD]
    task = await env.add_task(env.rows("SELECT id FROM orch_runs")[0]["id"])
    announced.clear()
    env.dispatch(task["id"], WORKER)
    # The dispatch was written outside `run`; the next command that commits reports the change.
    await env.service.run(lambda unit: None)
    assert announced == [WORKER]
    await env.service.run(lambda unit: None)
    assert announced == [WORKER]
    assert env.service.roles.role_of(WORKER) == "worker"


async def test_the_manager_reads_the_role_from_the_provider(env):
    await env.start_run(COORD)
    assert env.sessions.orchestration_role(COORD) == "coordinator"
    assert env.sessions.orchestration_role(OTHER) is None


def test_a_session_with_no_provider_has_no_role(tmp_path):
    from claudio_maestro.agent.fake import FakeAgentFactory
    from claudio_maestro.sessions import SessionManager

    manager = SessionManager(tmp_path / "x.db", lambda event: None, agent_factory=FakeAgentFactory())
    assert manager.orchestration_role("anything") is None


