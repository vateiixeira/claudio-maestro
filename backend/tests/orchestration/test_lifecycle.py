import re
from itertools import product

import pytest

from claudio_maestro.orchestration.errors import OrchestrationError
from claudio_maestro.orchestration.ids import new_id
from claudio_maestro.orchestration.lifecycle import transition
from orchestration.helpers import (
    insert_dispatch,
    insert_run,
    insert_task,
    insert_worker,
)

TASK_STATES = ["pending", "ready", "dispatched", "completed", "failed", "blocked"]
DISPATCH_EDGES = {
    "pending": {"pending", "dispatched", "completed", "failed", "circuit_broken"},
    "dispatched": {"dispatched", "completed", "failed", "circuit_broken"},
    "completed": set(),
    "failed": set(),
    "circuit_broken": set(),
}
WORKER_EDGES = {
    "starting": {"starting", "ready", "start_unknown", "failed", "stopping", "stopped", "abandoned"},
    "start_unknown": {"start_unknown", "ready", "failed", "stopping", "stopped", "abandoned"},
    "ready": {"ready", "succeeded", "failed", "stopping", "abandoned"},
    "stopping": {"stopping", "stopped", "stop_unknown", "ready", "failed", "abandoned"},
    "stop_unknown": {"stop_unknown", "ready", "failed", "stopped", "abandoned"},
    "succeeded": set(),
    "failed": set(),
    "stopped": set(),
    "abandoned": set(),
}


def edge_cases(kind: str, edges: dict[str, set[str]]) -> list:
    states = list(edges)
    return [(kind, frm, to, to in edges[frm]) for frm, to in product(states, states)]


ALL_EDGES = (
    edge_cases("task", {state: set(TASK_STATES) for state in TASK_STATES})
    + edge_cases("dispatch", DISPATCH_EDGES)
    + edge_cases("worker", WORKER_EDGES)
)


def seed(conn, kind: str, state: str) -> str:
    insert_run(conn, "run_a")
    insert_task(conn, "task_a", status=state if kind == "task" else "ready")
    if kind == "task":
        return "task_a"
    insert_dispatch(conn, "ctx_a", status=state if kind == "dispatch" else "pending")
    if kind == "dispatch":
        return "ctx_a"
    insert_worker(conn, "ctx_a", state)
    return "ctx_a"


def current(conn, kind: str) -> str:
    table, column, key = {
        "task": ("orch_tasks", "status", "id"),
        "dispatch": ("orch_dispatches", "status", "id"),
        "worker": ("orch_workers", "state", "dispatch_id"),
    }[kind]
    return conn.execute(f"SELECT {column} FROM {table}").fetchone()[0]


@pytest.mark.parametrize(("kind", "frm", "to", "ok"), ALL_EDGES)
def test_transition_edges(conn, kind, frm, to, ok):
    row_id = seed(conn, kind, frm)
    if ok:
        assert transition(conn, kind, row_id, to) == frm
        assert current(conn, kind) == to
    else:
        with pytest.raises(OrchestrationError) as raised:
            transition(conn, kind, row_id, to)
        assert raised.value.code == "lifecycle_conflict"
        assert current(conn, kind) == frm


@pytest.mark.parametrize("kind", ["task", "dispatch", "worker"])
def test_transition_to_an_unknown_state_is_a_conflict(conn, kind):
    row_id = seed(conn, kind, "pending" if kind != "worker" else "starting")
    with pytest.raises(OrchestrationError) as raised:
        transition(conn, kind, row_id, "nope")
    assert raised.value.code == "lifecycle_conflict"


@pytest.mark.parametrize("kind", ["task", "dispatch", "worker"])
def test_transition_of_a_missing_row_is_not_found(conn, kind):
    with pytest.raises(OrchestrationError) as raised:
        transition(conn, kind, "missing", "failed")
    assert raised.value.code == "lifecycle_not_found"


def test_the_conflict_names_the_edge(conn):
    insert_run(conn, "run_a")
    insert_task(conn, "task_a")
    insert_dispatch(conn, "ctx_a", status="completed")
    with pytest.raises(OrchestrationError) as raised:
        transition(conn, "dispatch", "ctx_a", "pending")
    assert raised.value.data == {"kind": "dispatch", "id": "ctx_a", "from": "completed", "to": "pending"}
    assert "completed" in str(raised.value) and "pending" in str(raised.value)


def test_transition_rejects_an_unknown_kind(conn):
    with pytest.raises(ValueError):
        transition(conn, "run", "run_a", "x")


def test_new_id_shape():
    assert re.fullmatch(r"ctx_[0-9a-f]{12}", new_id("ctx"))
    assert new_id("run") != new_id("run")


def test_orchestration_error_carries_code_message_and_data():
    error = OrchestrationError("run_not_found", "No such run.", {"run": "run_x"})
    assert (error.code, error.message, error.data) == ("run_not_found", "No such run.", {"run": "run_x"})
    assert str(error) == "No such run."
    assert OrchestrationError("x", "y").data == {}
