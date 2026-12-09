import json

import pytest

from claudio_maestro.orchestration import texts
from claudio_maestro.orchestration.errors import OrchestrationError
from claudio_maestro.orchestration.store.runs import (
    bound_runs,
    create_run,
    resolve_run,
    retire_runs,
    use_run,
)
from claudio_maestro.orchestration.store.tasks import (
    create_task,
    list_tasks,
    promote_dependents,
    task_title,
    update_task_status,
)
from orchestration.helpers import (
    insert_dispatch,
    insert_message,
    insert_run,
    insert_session,
    insert_task,
)

NO_WORKER = {"active_worker": lambda task_id: False}
HOUR = 3600


def code_of(call) -> str:
    with pytest.raises(OrchestrationError) as raised:
        call()
    return raised.value.code


# --- Runs -------------------------------------------------------------------------------


def test_create_run_binds_the_coordinator_with_generation_one(conn):
    insert_session(conn, "s1")
    run = create_run(conn, "ship it", "s1", clock=lambda: 50)
    assert run["id"].startswith("run_") and len(run["id"]) == len("run_") + 12
    assert run["objective"] == "ship it"
    assert run["coordinator_session_id"] == "s1"
    assert run["consumer_generation"] == 1
    assert run["created_at"] == run["updated_at"] == 50


def test_new_run_keeps_previous_runs_bound(conn):
    insert_session(conn, "s1")
    first = create_run(conn, "a", "s1", clock=lambda: 10)
    second = create_run(conn, "b", "s1", clock=lambda: 20)
    assert [run["id"] for run in bound_runs(conn, "s1")] == [second["id"], first["id"]]
    # No --run: the newest Run of the coordinator.
    assert resolve_run(conn, "s1", None)["id"] == second["id"]
    assert resolve_run(conn, "s1", first["id"])["id"] == first["id"]


def test_resolve_run_without_binding_is_run_required(conn):
    insert_session(conn, "s1")
    assert code_of(lambda: resolve_run(conn, "s1", None)) == "run_required"
    assert code_of(lambda: resolve_run(conn, None, None)) == "run_required"
    insert_run(conn, "run_x")
    # Naming a Run does not bind a session that coordinates nothing.
    assert code_of(lambda: resolve_run(conn, "s1", "run_x")) == "run_required"


def test_resolve_run_unknown_or_retired_is_run_not_found(conn):
    insert_session(conn, "s1")
    insert_run(conn, "run_old", retired_at=5)
    assert code_of(lambda: resolve_run(conn, "s1", "run_nope")) == "run_not_found"
    assert code_of(lambda: resolve_run(conn, "s1", "run_old")) == "run_not_found"


def test_use_run_fences_other_runs(conn):
    insert_session(conn, "s1")
    first = create_run(conn, "a", "s1")
    second = create_run(conn, "b", "s1")
    used = use_run(conn, first["id"], "s1", clock=lambda: 99)
    assert used["coordinator_session_id"] == "s1"
    assert used["consumer_generation"] == 1
    assert [run["id"] for run in bound_runs(conn, "s1")] == [first["id"]]
    other = conn.execute("SELECT * FROM orch_runs WHERE id = ?", (second["id"],)).fetchone()
    assert other["coordinator_session_id"] is None
    assert other["consumer_generation"] == 2
    # The fenced Run is no longer this session's: an explicit --run is refused.
    assert code_of(lambda: resolve_run(conn, "s1", second["id"])) == "consumer_fenced"


def test_use_run_takes_a_run_from_another_session(conn):
    insert_session(conn, "s1")
    insert_session(conn, "s2")
    run = create_run(conn, "a", "s1")
    taken = use_run(conn, run["id"], "s2")
    assert taken["coordinator_session_id"] == "s2"
    assert taken["consumer_generation"] == 2
    assert bound_runs(conn, "s1") == []


def test_use_run_unknown_is_run_not_found(conn):
    insert_session(conn, "s1")
    assert code_of(lambda: use_run(conn, "run_nope", "s1")) == "run_not_found"


def test_resolve_run_without_coordinator_check_returns_the_named_run(conn):
    insert_run(conn, "run_a")
    run = resolve_run(conn, None, "run_a", require_coordinator=False)
    assert run["id"] == "run_a"


def test_retire_run_after_24h_without_activity_keeps_active_ones(conn):
    now = 1_000_000
    old = now - 25 * HOUR
    insert_run(conn, "run_idle", created_at=old, updated_at=old)
    insert_run(conn, "run_young", created_at=now - HOUR, updated_at=now - HOUR)
    insert_run(conn, "run_open_task", created_at=old, updated_at=old)
    insert_task(conn, "task_open", "run_open_task", "blocked", created_at=old)
    insert_run(conn, "run_recent_task", created_at=old, updated_at=old)
    insert_task(conn, "task_done", "run_recent_task", "completed", created_at=old, completed_at=now - HOUR)
    insert_run(conn, "run_active_dispatch", created_at=old, updated_at=old)
    insert_task(conn, "task_d", "run_active_dispatch", "completed", created_at=old, completed_at=old)
    insert_dispatch(conn, "ctx_d", "run_active_dispatch", "task_d", "dispatched", created_at=old)
    insert_run(conn, "run_recent_mail", created_at=old, updated_at=old)
    insert_message(conn, "msg_r", "run_recent_mail", created_at=now - HOUR)
    insert_run(conn, "run_settled", created_at=old, updated_at=old)
    insert_task(conn, "task_s", "run_settled", "completed", created_at=old, completed_at=old)

    retired = retire_runs(conn, now)

    assert sorted(retired) == ["run_idle", "run_settled"]
    rows = {
        row["id"]: row["retired_at"] for row in conn.execute("SELECT id, retired_at FROM orch_runs")
    }
    assert rows["run_idle"] == now and rows["run_settled"] == now
    assert all(rows[run] is None for run in rows if run not in retired)
    # Already retired Runs are not retired twice.
    assert retire_runs(conn, now + 1) == []


# --- Tasks ------------------------------------------------------------------------------


def make_run(conn, run_id="run_a"):
    insert_run(conn, run_id)
    return run_id


def test_task_ready_without_deps_pending_with_open_dep(conn):
    make_run(conn)
    first = create_task(conn, "run_a", "Do the first thing")
    assert first["status"] == "ready" and first["id"].startswith("task_")
    assert first["deps"] == []
    dependent = create_task(conn, "run_a", "Then this", deps=[first["id"]])
    assert dependent["status"] == "pending"
    assert dependent["deps"] == [first["id"]]
    insert_task(conn, "task_done", "run_a", "completed")
    after_done = create_task(conn, "run_a", "Follows done", deps=["task_done"])
    assert after_done["status"] == "ready"


def test_completed_dep_promotes_all_waiting_dependents_once(conn):
    make_run(conn)
    dep_a = create_task(conn, "run_a", "A")
    dep_b = create_task(conn, "run_a", "B")
    only_a = create_task(conn, "run_a", "needs a", deps=[dep_a["id"]])
    also_a = create_task(conn, "run_a", "needs a too", deps=[dep_a["id"]])
    both = create_task(conn, "run_a", "needs both", deps=[dep_a["id"], dep_b["id"]])

    update_task_status(conn, dep_a["id"], "completed", **NO_WORKER)

    def statuses():
        return {
            task["id"]: task["status"] for task in list_tasks(conn, "run_a")
        }

    now = statuses()
    assert now[only_a["id"]] == "ready" and now[also_a["id"]] == "ready"
    assert now[both["id"]] == "pending"
    assert promote_dependents(conn, dep_a["id"]) == []

    update_task_status(conn, dep_b["id"], "completed", **NO_WORKER)
    assert statuses()[both["id"]] == "ready"


def test_promote_dependents_returns_the_promoted_ids(conn):
    make_run(conn)
    insert_task(conn, "task_dep", "run_a", "completed")
    insert_task(conn, "task_w", "run_a", "pending", deps=json.dumps(["task_dep"]))
    assert promote_dependents(conn, "task_dep") == ["task_w"]


def test_failed_dep_keeps_dependent_pending(conn):
    make_run(conn)
    dep = create_task(conn, "run_a", "A")
    dependent = create_task(conn, "run_a", "B", deps=[dep["id"]])
    update_task_status(conn, dep["id"], "failed", "boom", **NO_WORKER)
    assert list_tasks(conn, "run_a", status="pending")[0]["id"] == dependent["id"]
    assert promote_dependents(conn, dep["id"]) == []


def test_dep_from_other_run_is_refused(conn):
    make_run(conn, "run_a")
    make_run(conn, "run_b")
    foreign = create_task(conn, "run_b", "elsewhere")
    assert code_of(lambda: create_task(conn, "run_a", "x", deps=[foreign["id"]])) == "invalid_argument"
    assert code_of(lambda: create_task(conn, "run_a", "x", parent_id=foreign["id"])) == "invalid_argument"
    assert code_of(lambda: create_task(conn, "run_a", "x", deps=["task_missing"])) == "invalid_argument"
    own = create_task(conn, "run_a", "mine")
    child = create_task(conn, "run_a", "child", parent_id=own["id"], created_by=None)
    assert child["parent_id"] == own["id"]


def test_create_task_in_unknown_run_is_run_not_found(conn):
    assert code_of(lambda: create_task(conn, "run_nope", "x")) == "run_not_found"


def test_title_from_first_spec_line_cut_at_80_with_dots(conn):
    assert task_title("# Fix the **login** bug\nmore", None) == "Fix the login bug"
    assert task_title("\n\n  - [docs](http://x) page  \n", None) == "docs page"
    long_line = "word " * 40
    title = task_title(long_line + "\nsecond", None)
    assert len(title) == 80 and title.endswith("...")
    assert title == ("word " * 40).strip()[:77].rstrip() + "..."
    assert task_title("x", "  Explicit \n title ") == "Explicit title"
    make_run(conn)
    task = create_task(conn, "run_a", "First line\nsecond line")
    assert task["task_title"] == "First line" and task["display_name"] == "First line"


def test_display_name_cut_at_160(conn):
    make_run(conn)
    task = create_task(conn, "run_a", "spec", title="Short", display_name="d" * 200)
    assert len(task["display_name"]) == 160 and task["display_name"].endswith("...")
    assert task["task_title"] == "Short"
    long_title = create_task(conn, "run_a", "spec", title="t" * 100)
    assert len(long_title["task_title"]) == 80


def test_list_tasks_filters_and_brief(conn):
    make_run(conn)
    spec = "Verify the ledger.\n" + "x" * 300
    first = create_task(conn, "run_a", spec)
    second = create_task(conn, "run_a", "second", deps=[first["id"]])
    assert [t["id"] for t in list_tasks(conn, "run_a")] == [first["id"], second["id"]]
    assert [t["id"] for t in list_tasks(conn, "run_a", ready=True)] == [first["id"]]
    assert [t["id"] for t in list_tasks(conn, "run_a", status="pending")] == [second["id"]]
    brief = list_tasks(conn, "run_a", brief=True)[0]
    assert len(brief["spec"]) == 160 and brief["spec"].endswith("…")
    assert "\n" not in brief["spec"] and brief["spec_truncated"] is True
    short = list_tasks(conn, "run_a", brief=True)[1]
    assert short["spec"] == "second" and short["spec_truncated"] is False
    assert "spec_truncated" not in list_tasks(conn, "run_a")[0]
    assert len(list_tasks(conn, "run_a")[0]["spec"]) > 160


# --- Task status invariants -------------------------------------------------------------


def test_status_dispatched_requires_active_dispatch(conn):
    make_run(conn)
    insert_task(conn, "task_a", "run_a", "ready")
    assert code_of(lambda: update_task_status(conn, "task_a", "dispatched", **NO_WORKER)) == (
        "task_not_startable"
    )
    insert_dispatch(conn, "ctx_a", "run_a", "task_a", "dispatched")
    task = update_task_status(conn, "task_a", "dispatched", **NO_WORKER)
    assert task["status"] == "dispatched"
    # Any other non-terminal state cannot coexist with an active Dispatch.
    assert code_of(lambda: update_task_status(conn, "task_a", "ready", **NO_WORKER)) == (
        "task_not_startable"
    )
    assert code_of(lambda: update_task_status(conn, "task_a", "blocked", **NO_WORKER)) == (
        "task_not_startable"
    )


def test_completed_closes_active_dispatches_and_promotes(conn):
    make_run(conn)
    insert_task(conn, "task_a", "run_a", "dispatched")
    insert_task(conn, "task_b", "run_a", "pending", deps=json.dumps(["task_a"]))
    insert_dispatch(conn, "ctx_a", "run_a", "task_a", "dispatched")
    insert_message(conn, "msg_q", "run_a", type="question")
    conn.execute(
        "INSERT INTO orch_questions (message_id, run_id, dispatch_id, created_at)"
        " VALUES ('msg_q', 'run_a', 'ctx_a', 1)"
    )

    task = update_task_status(conn, "task_a", "completed", "all good", clock=lambda: 77, **NO_WORKER)

    assert task["status"] == "completed" and task["result"] == "all good"
    assert task["completed_at"] == 77
    dispatch = conn.execute("SELECT * FROM orch_dispatches WHERE id = 'ctx_a'").fetchone()
    assert dispatch["status"] == "completed" and dispatch["completed_at"] == 77
    assert dispatch["capability_revoked_at"] == 77
    question = conn.execute("SELECT * FROM orch_questions").fetchone()
    assert question["status"] == "closed" and question["closed_at"] == 77
    assert conn.execute("SELECT status FROM orch_tasks WHERE id = 'task_b'").fetchone()[0] == "ready"


def test_failed_records_the_failure_on_the_dispatch(conn):
    make_run(conn)
    insert_task(conn, "task_a", "run_a", "dispatched")
    insert_dispatch(conn, "ctx_a", "run_a", "task_a", "pending")
    update_task_status(conn, "task_a", "failed", "it broke", **NO_WORKER)
    dispatch = conn.execute("SELECT * FROM orch_dispatches WHERE id = 'ctx_a'").fetchone()
    assert dispatch["status"] == "failed" and dispatch["last_failure"] == "it broke"
    insert_task(conn, "task_b", "run_a", "dispatched")
    insert_dispatch(conn, "ctx_b", "run_a", "task_b", "dispatched")
    update_task_status(conn, "task_b", "failed", **NO_WORKER)
    assert conn.execute(
        "SELECT last_failure FROM orch_dispatches WHERE id = 'ctx_b'"
    ).fetchone()[0] == texts.TASK_MARKED_FAILED


def test_cannot_complete_with_active_worker(conn):
    make_run(conn)
    insert_task(conn, "task_a", "run_a", "dispatched")
    insert_dispatch(conn, "ctx_a", "run_a", "task_a", "dispatched")
    busy = {"active_worker": lambda task_id: task_id == "task_a"}
    for status in ("completed", "failed"):
        assert code_of(lambda status=status: update_task_status(conn, "task_a", status, **busy)) == (
            "task_not_startable"
        )
    # Reopening to dispatched from another state is refused too; a dispatched no-op is legal.
    assert update_task_status(conn, "task_a", "dispatched", **busy)["status"] == "dispatched"
    insert_task(conn, "task_b", "run_a", "ready")
    insert_dispatch(conn, "ctx_b", "run_a", "task_b", "dispatched")
    busy_b = {"active_worker": lambda task_id: True}
    assert code_of(lambda: update_task_status(conn, "task_b", "dispatched", **busy_b)) == (
        "task_not_startable"
    )
    assert conn.execute("SELECT status FROM orch_tasks WHERE id = 'task_a'").fetchone()[0] == (
        "dispatched"
    )


def test_same_status_is_a_noop_but_a_new_result_is_stored(conn):
    make_run(conn)
    insert_task(conn, "task_a", "run_a", "blocked", result="old")
    same = update_task_status(conn, "task_a", "blocked", **NO_WORKER)
    assert same["result"] == "old" and same["completed_at"] is None
    updated = update_task_status(conn, "task_a", "blocked", "new", **NO_WORKER)
    assert updated["result"] == "new"


def test_reopening_a_task_keeps_its_result(conn):
    make_run(conn)
    insert_task(conn, "task_a", "run_a", "failed", result="why")
    reopened = update_task_status(conn, "task_a", "ready", **NO_WORKER)
    assert reopened["status"] == "ready" and reopened["result"] == "why"


def test_update_unknown_task_is_task_not_found(conn):
    assert code_of(lambda: update_task_status(conn, "task_nope", "ready", **NO_WORKER)) == (
        "task_not_found"
    )
