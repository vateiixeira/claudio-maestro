import sqlite3

import pytest

from claudio_maestro import db
from claudio_maestro.orchestration import texts
from claudio_maestro.orchestration.errors import OrchestrationError
from claudio_maestro.orchestration.store.dispatches import (
    active_dispatch_for_session,
    claim_task_for_start,
    create_dispatch,
    fail_dispatch,
    get_dispatch,
    heartbeat,
    max_depth_check,
    set_progress_note,
    settle_worker_report,
    takes_follow_up,
)
from claudio_maestro.orchestration.store.questions import create_question, get_question
from claudio_maestro.orchestration.store.runs import create_run
from claudio_maestro.orchestration.store.tasks import (
    create_task,
    get_task,
    update_task_status,
)
from claudio_maestro.orchestration.store.workers import (
    abandon,
    begin_stop,
    create_worker,
    fail_worker_start,
    get_worker,
    has_active_worker,
    mark_start_unknown,
    mark_worker_ready,
    stop_outcome,
    strand_stops,
)
from orchestration.helpers import (
    insert_dispatch,
    insert_session,
    insert_task,
    insert_worker,
)

CLOCK = {"clock": lambda: 100}


def code_of(call) -> str:
    with pytest.raises(OrchestrationError) as raised:
        call()
    return raised.value.code


@pytest.fixture
def run(conn):
    for session in ("coord", "w1", "w2", "w3"):
        insert_session(conn, session)
    return create_run(conn, "objective", "coord", clock=lambda: 10)


def new_task(conn, run, spec="do the thing", deps=()):
    return create_task(conn, run["id"], spec, deps=deps, clock=lambda: 10)


def start(conn, task, session="w1", *, retry_of=None, depth=1):
    """A supervised start: the Dispatch (pending) and its worker (starting)."""
    dispatch = create_dispatch(
        conn, task["id"], session, creator_session_id="coord", retry_of=retry_of, depth=depth, **CLOCK
    )
    create_worker(conn, dispatch["id"])
    return dispatch


def start_ready(conn, task, session="w1", **kwargs):
    dispatch = start(conn, task, session, **kwargs)
    mark_worker_ready(conn, dispatch["id"])
    return dispatch


def report(conn, task, dispatch, outcome="succeeded", sender="w1", body="done"):
    return settle_worker_report(
        conn,
        task_id=task["id"],
        dispatch_id=dispatch["id"],
        sender_session_id=sender,
        outcome=outcome,
        body=body,
        **CLOCK,
    )


def status_of(conn, table, row_id, column="status", key="id"):
    return conn.execute(f"SELECT {column} FROM {table} WHERE {key} = ?", (row_id,)).fetchone()[0]


# --- claim_task_for_start --------------------------------------------------------------


def test_start_without_retry_needs_a_ready_task(conn, run):
    pending = new_task(conn, run)
    blocker = new_task(conn, run, "first")
    waiting = new_task(conn, run, "second", deps=[blocker["id"]])
    assert claim_task_for_start(conn, pending["id"], retry_of=None) == {"prior_failures": 0}
    assert code_of(lambda: claim_task_for_start(conn, waiting["id"], retry_of=None)) == "task_not_startable"
    assert code_of(lambda: claim_task_for_start(conn, "task_nope", retry_of=None)) == "task_not_found"


def test_retry_needs_the_latest_settled_dispatch_of_the_task(conn, run):
    task = new_task(conn, run)
    first = start_ready(conn, task)
    # Still running: not retriable (and the Task is dispatched, not failed).
    assert code_of(lambda: claim_task_for_start(conn, task["id"], retry_of=first["id"])) == "task_not_startable"
    report(conn, task, first, "failed")
    assert claim_task_for_start(conn, task["id"], retry_of=first["id"]) == {"prior_failures": 0}
    # A dispatch of another Task is not a retry of this one.
    other = new_task(conn, run, "other")
    foreign = start_ready(conn, other, "w2")
    report(conn, other, foreign, "failed", sender="w2")
    assert code_of(lambda: claim_task_for_start(conn, task["id"], retry_of=foreign["id"])) == "task_not_startable"
    assert code_of(lambda: claim_task_for_start(conn, task["id"], retry_of="ctx_nope")) == "task_not_startable"


def test_retry_must_name_the_most_recent_dispatch(conn, run):
    task = new_task(conn, run)
    first = start(conn, task)
    fail_worker_start(conn, first["id"], "boom", **CLOCK)
    second = start(conn, task, retry_of=first["id"])
    fail_worker_start(conn, second["id"], "boom", **CLOCK)
    assert code_of(lambda: claim_task_for_start(conn, task["id"], retry_of=first["id"])) == "task_not_startable"
    assert claim_task_for_start(conn, task["id"], retry_of=second["id"]) == {"prior_failures": 2}


def test_retry_is_allowed_from_a_stopped_worker_that_left_the_task_blocked(conn, run):
    task = new_task(conn, run)
    first = start_ready(conn, task)
    begin_stop(conn, first["id"], **CLOCK)
    stop_outcome(conn, first["id"], True, **CLOCK)
    assert get_task(conn, task["id"])["status"] == "blocked"
    assert claim_task_for_start(conn, task["id"], retry_of=first["id"]) == {"prior_failures": 0}


# --- create_dispatch -------------------------------------------------------------------


def test_create_dispatch_moves_the_task_and_records_the_creator(conn, run):
    task = new_task(conn, run)
    first = create_dispatch(
        conn, task["id"], "w1", creator_session_id="coord", depth=1, **CLOCK
    )
    assert first["id"].startswith("ctx_") and len(first["id"]) == len("ctx_") + 12
    assert first["status"] == "pending"
    assert first["run_id"] == run["id"] and first["task_id"] == task["id"]
    assert first["assignee_session_id"] == "w1" and first["creator_session_id"] == "coord"
    assert first["depth"] == 1 and first["failure_count"] == 0
    assert first["dispatched_at"] == 100 and first["created_at"] == 100
    assert get_task(conn, task["id"])["status"] == "dispatched"


def test_create_dispatch_can_start_already_dispatched_and_link_a_follow_up(conn, run):
    task = new_task(conn, run)
    done = start_ready(conn, task)
    report(conn, task, done)
    follow = new_task(conn, run, "follow")
    child = create_dispatch(
        conn, follow["id"], "w2", creator_session_id="w1", creator_dispatch_id=done["id"],
        follow_up_of=done["id"], depth=2, status="dispatched", **CLOCK,
    )
    assert child["status"] == "dispatched"
    assert child["creator_dispatch_id"] == done["id"]
    assert child["follow_up_of_dispatch_id"] == done["id"]


def test_create_dispatch_refuses_a_busy_agent_and_changes_nothing(conn, run):
    one, two = new_task(conn, run, "one"), new_task(conn, run, "two")
    start(conn, one, "w1")
    assert code_of(lambda: create_dispatch(conn, two["id"], "w1", creator_session_id="coord", depth=1)) == "terminal_busy"
    assert get_task(conn, two["id"])["status"] == "ready"
    assert conn.execute("SELECT COUNT(*) FROM orch_dispatches").fetchone()[0] == 1


def test_create_dispatch_refuses_a_task_that_is_not_ready(conn, run):
    task = new_task(conn, run)
    start(conn, task, "w1")
    assert code_of(lambda: create_dispatch(conn, task["id"], "w2", creator_session_id="coord", depth=1)) == "task_not_startable"


def test_create_dispatch_needs_a_depth_of_one_or_more(conn, run):
    task = new_task(conn, run)
    assert code_of(lambda: create_dispatch(conn, task["id"], "w1", creator_session_id="coord", depth=0)) == "invalid_argument"
    assert get_task(conn, task["id"])["status"] == "ready"


def test_only_a_retry_chain_inherits_failures(conn, run):
    task = new_task(conn, run)
    first = start(conn, task)
    fail_worker_start(conn, first["id"], "boom", **CLOCK)
    retry = start(conn, task, retry_of=first["id"])
    assert retry["failure_count"] == 1 and retry["retry_of_dispatch_id"] == first["id"]
    assert get_task(conn, task["id"])["completed_at"] is None


def test_active_dispatch_for_session_is_the_newest_active_one(conn, run):
    task = new_task(conn, run)
    assert active_dispatch_for_session(conn, "w1") is None
    dispatch = start(conn, task, "w1")
    assert active_dispatch_for_session(conn, "w1")["id"] == dispatch["id"]
    assert active_dispatch_for_session(conn, "w2") is None
    fail_worker_start(conn, dispatch["id"], "boom", **CLOCK)
    assert active_dispatch_for_session(conn, "w1") is None


# --- circuit breaker ----------------------------------------------------------------------


def test_breaker_opens_on_third_failure_in_retry_chain_and_refuses_retry(conn, run):
    task = new_task(conn, run)
    previous = None
    for expected_count in (1, 2, 3):
        dispatch = start(conn, task, retry_of=previous and previous["id"])
        assert dispatch["failure_count"] == expected_count - 1
        fail_worker_start(conn, dispatch["id"], "boom", **CLOCK)
        previous = get_dispatch(conn, dispatch["id"])
        assert previous["failure_count"] == expected_count
        assert previous["status"] == ("circuit_broken" if expected_count == 3 else "failed")
        assert get_task(conn, task["id"])["status"] == "failed"
    with pytest.raises(OrchestrationError) as raised:
        create_dispatch(conn, task["id"], "w1", creator_session_id="coord", retry_of=previous["id"], depth=1)
    assert raised.value.code == "task_not_startable"
    assert raised.value.message == texts.BREAKER_REFUSED.format(
        task_id=task["id"], failures=3, last_error="boom"
    )


def test_worker_done_failed_does_not_count_in_breaker(conn, run):
    task = new_task(conn, run)
    previous = None
    for _ in range(4):
        dispatch = start_ready(conn, task, retry_of=previous and previous["id"])
        assert report(conn, task, dispatch, "failed", body="could not finish")["action"] == "settled"
        previous = get_dispatch(conn, dispatch["id"])
        assert previous["status"] == "failed" and previous["failure_count"] == 0
        assert previous["last_failure"] == "could not finish"
    assert get_task(conn, task["id"])["status"] == "failed"


def test_reopening_task_starts_new_series_but_retry_of_broken_stays_refused(conn, run):
    task = new_task(conn, run)
    previous = None
    for _ in range(3):
        dispatch = start(conn, task, retry_of=previous and previous["id"])
        fail_worker_start(conn, dispatch["id"], "boom", **CLOCK)
        previous = get_dispatch(conn, dispatch["id"])
    assert previous["status"] == "circuit_broken"
    update_task_status(conn, task["id"], "ready", active_worker=lambda t: has_active_worker(conn, t))
    # Retrying from the broken Dispatch stays refused, even with the Task ready again...
    assert code_of(lambda: start(conn, task, retry_of=previous["id"])) == "task_not_startable"
    # ...but a plain start of the reopened Task begins a series at zero.
    fresh = start(conn, task)
    assert fresh["failure_count"] == 0
    fail_worker_start(conn, fresh["id"], "boom", **CLOCK)
    assert get_dispatch(conn, fresh["id"])["status"] == "failed"


# --- settle_worker_report -------------------------------------------------------------------


def test_settle_is_atomic_and_promotes_dependent(conn, run):
    first = new_task(conn, run, "first")
    dependent = new_task(conn, run, "second", deps=[first["id"]])
    assert dependent["status"] == "pending"
    dispatch = start_ready(conn, first)
    question = create_question(conn, run["id"], dispatch["id"], "w1", "which one?", None, clock=lambda: 1)

    result = report(conn, first, dispatch, body="all done")

    assert result["action"] == "settled" and result["outcome"] == "succeeded"
    assert result["duplicate"] is False
    done = get_task(conn, first["id"])
    assert done["status"] == "completed" and done["result"] == "all done" and done["completed_at"] == 100
    assert get_task(conn, dependent["id"])["status"] == "ready"
    closed = get_dispatch(conn, dispatch["id"])
    assert closed["status"] == "completed"
    assert closed["completed_at"] == 100 and closed["capability_revoked_at"] == 100
    assert closed["failure_count"] == 0
    assert get_worker(conn, dispatch["id"])["state"] == "succeeded"
    assert get_worker(conn, dispatch["id"])["stage"] == "settled"
    assert get_question(conn, question["question"]["message_id"])["status"] == "closed"
    assert has_active_worker(conn, first["id"]) is False


def test_settle_rolls_back_everything_when_a_step_fails(conn, run):
    first = new_task(conn, run, "first")
    new_task(conn, run, "second", deps=[first["id"]])
    dispatch = start_ready(conn, first)
    conn.execute(
        "CREATE TRIGGER boom BEFORE UPDATE OF status ON orch_tasks WHEN NEW.status = 'ready'"
        " BEGIN SELECT RAISE(ABORT, 'boom'); END"
    )
    with pytest.raises(sqlite3.IntegrityError):
        report(conn, first, dispatch)
    assert get_task(conn, first["id"])["status"] == "dispatched"
    assert get_task(conn, first["id"])["result"] is None
    assert get_dispatch(conn, dispatch["id"])["status"] == "dispatched"
    assert get_worker(conn, dispatch["id"])["state"] == "ready"


def test_a_failed_report_fails_dispatch_task_and_worker(conn, run):
    task = new_task(conn, run)
    dispatch = start_ready(conn, task)
    dependent = new_task(conn, run, "after", deps=[task["id"]])
    result = report(conn, task, dispatch, "failed", body="tests are red")
    assert result == {
        "action": "settled", "outcome": "failed", "duplicate": False, "promoted": [],
    }
    assert get_task(conn, task["id"])["status"] == "failed"
    assert get_task(conn, task["id"])["result"] == "tests are red"
    assert get_task(conn, dependent["id"])["status"] == "pending"
    assert get_worker(conn, dispatch["id"])["state"] == "failed"


def test_two_reports_promote_common_dependent_once(conn, run, tmp_path):
    path = conn.execute("PRAGMA database_list").fetchone()["file"]
    first, second = new_task(conn, run, "a"), new_task(conn, run, "b")
    common = new_task(conn, run, "c", deps=[first["id"], second["id"]])
    one, two = start_ready(conn, first, "w1"), start_ready(conn, second, "w2")
    conn.execute("CREATE TABLE promotions (task_id TEXT)")
    conn.execute(
        "CREATE TRIGGER promoted AFTER UPDATE OF status ON orch_tasks"
        " WHEN OLD.status = 'pending' AND NEW.status = 'ready'"
        " BEGIN INSERT INTO promotions VALUES (NEW.id); END"
    )
    other = db.connect(path)
    try:
        assert report(conn, first, one)["promoted"] == []
        assert get_task(conn, common["id"])["status"] == "pending"
        result = settle_worker_report(
            other, task_id=second["id"], dispatch_id=two["id"], sender_session_id="w2",
            outcome="succeeded", body="ok", **CLOCK,
        )
        assert result["promoted"] == [common["id"]]
    finally:
        other.close()
    assert get_task(conn, common["id"])["status"] == "ready"
    assert [row[0] for row in conn.execute("SELECT task_id FROM promotions")] == [common["id"]]


def test_duplicate_worker_done_is_idempotent(conn, run):
    task = new_task(conn, run)
    dispatch = start_ready(conn, task)
    assert report(conn, task, dispatch, body="first")["duplicate"] is False
    before = (dict(get_dispatch(conn, dispatch["id"])), dict(get_task(conn, task["id"])))
    again = settle_worker_report(
        conn, task_id=task["id"], dispatch_id=dispatch["id"], sender_session_id="w1",
        outcome="succeeded", body="first", clock=lambda: 999,
    )
    assert again["action"] == "settled" and again["duplicate"] is True
    assert (get_dispatch(conn, dispatch["id"]), get_task(conn, task["id"])) == before


def test_a_second_report_with_another_outcome_is_inactive_dispatch(conn, run):
    task = new_task(conn, run)
    dispatch = start_ready(conn, task)
    report(conn, task, dispatch)
    late = report(conn, task, dispatch, "failed")
    assert late["action"] == "rejected" and late["code"] == "inactive_dispatch"
    assert get_task(conn, task["id"])["status"] == "completed"


def test_a_failed_duplicate_after_the_breaker_opened_is_still_a_duplicate(conn, run):
    task = new_task(conn, run)
    dispatch = start_ready(conn, task)
    assert report(conn, task, dispatch, "failed")["duplicate"] is False
    # `circuit_broken` reads as `failed` for a repeated failed report.
    conn.execute("UPDATE orch_dispatches SET status = 'circuit_broken' WHERE id = ?", (dispatch["id"],))
    assert report(conn, task, dispatch, "failed")["duplicate"] is True


def test_report_from_other_session_is_sender_not_assignee(conn, run):
    task = new_task(conn, run)
    dispatch = start_ready(conn, task, "w1")
    for sender in ("w2", "coord", None):
        result = report(conn, task, dispatch, sender=sender)
        assert result["action"] == "rejected" and result["code"] == "sender_not_assignee"
    assert get_task(conn, task["id"])["status"] == "dispatched"
    assert get_dispatch(conn, dispatch["id"])["status"] == "dispatched"


def test_report_during_stopping_is_dispatch_inactive(conn, run):
    task = new_task(conn, run)
    dispatch = start_ready(conn, task)
    begin_stop(conn, dispatch["id"], **CLOCK)
    assert get_worker(conn, dispatch["id"])["state"] == "stopping"
    result = report(conn, task, dispatch)
    assert result["action"] == "rejected" and result["code"] == "dispatch_inactive"
    assert get_task(conn, task["id"])["status"] == "blocked"


def test_report_rejections_for_unknown_and_mismatched_ids(conn, run):
    task, other = new_task(conn, run, "one"), new_task(conn, run, "two")
    dispatch = start_ready(conn, task)

    def settle(task_id, dispatch_id):
        return settle_worker_report(
            conn, task_id=task_id, dispatch_id=dispatch_id, sender_session_id="w1",
            outcome="succeeded", body="x", **CLOCK,
        )

    assert settle("task_nope", dispatch["id"])["code"] == "unknown_task"
    assert settle(task["id"], "ctx_nope")["code"] == "unknown_dispatch"
    assert settle(other["id"], dispatch["id"])["code"] == "task_dispatch_mismatch"
    assert code_of(lambda: settle_worker_report(
        conn, task_id=task["id"], dispatch_id=dispatch["id"], sender_session_id="w1",
        outcome="maybe", body="x",
    )) == "invalid_argument"


def test_report_of_an_older_dispatch_is_stale_or_blocked_by_a_newer_worker(conn, run):
    insert_task(conn, "task_x", run["id"], "dispatched")
    insert_dispatch(conn, "ctx_old", run["id"], "task_x", "dispatched", assignee_session_id="w1")
    insert_dispatch(conn, "ctx_new", run["id"], "task_x", "dispatched", assignee_session_id="w2")
    old = {"id": "ctx_old"}
    assert report(conn, {"id": "task_x"}, old)["code"] == "stale_dispatch"
    insert_worker(conn, "ctx_new", "ready")
    assert report(conn, {"id": "task_x"}, old)["code"] == "inactive_dispatch"


def test_report_while_start_was_unknown_reconnects_the_blocked_task(conn, run):
    task = new_task(conn, run)
    dispatch = start(conn, task)
    mark_start_unknown(conn, dispatch["id"])
    assert get_task(conn, task["id"])["status"] == "blocked"
    result = report(conn, task, dispatch)
    assert result["action"] == "settled" and result["duplicate"] is False
    assert get_task(conn, task["id"])["status"] == "completed"
    assert get_worker(conn, dispatch["id"])["state"] == "succeeded"
    assert get_dispatch(conn, dispatch["id"])["status"] == "completed"


def test_report_before_the_turn_was_seen_settles_a_starting_worker(conn, run):
    task = new_task(conn, run)
    dispatch = start(conn, task)
    assert get_dispatch(conn, dispatch["id"])["status"] == "pending"
    assert report(conn, task, dispatch)["action"] == "settled"
    assert get_worker(conn, dispatch["id"])["state"] == "succeeded"


def test_report_marks_unread_coordinator_mail_for_a_follow_up(conn, run):
    task = new_task(conn, run)
    dispatch = start_ready(conn, task)
    conn.execute(
        "INSERT INTO orch_messages (id, run_id, from_address, to_address, subject, body, type,"
        " created_at) VALUES ('msg_m', ?, ?, ?, 's', 'b', 'status', 1)",
        (run["id"], f"run:{run['id']}", f"dispatch:{dispatch['id']}"),
    )
    report(conn, task, dispatch)
    assert get_dispatch(conn, dispatch["id"])["follow_up_mail_at"] == 100


# --- fail_dispatch ---------------------------------------------------------------------------


def test_fail_dispatch_returns_task_to_ready_then_failed_on_breaker(conn, run):
    task = new_task(conn, run)
    for count in (1, 2, 3):
        # The low-level `dispatch` has no retry_of: the Task itself carries the count.
        dispatch = create_dispatch(
            conn, task["id"], "w1", creator_session_id="coord", depth=1, status="dispatched", **CLOCK
        )
        assert dispatch["failure_count"] == count - 1
        failed = fail_dispatch(conn, dispatch["id"], reason="exited", termination_reason="lost", **CLOCK)
        assert failed["failure_count"] == count
        assert failed["last_failure"] == "exited" and failed["termination_reason"] == "lost"
        assert failed["completed_at"] == 100 and failed["capability_revoked_at"] == 100
        task_now = get_task(conn, task["id"])
        if count < 3:
            assert failed["status"] == "failed"
            assert task_now["status"] == "ready" and task_now["completed_at"] is None
        else:
            assert failed["status"] == "circuit_broken"
            assert task_now["status"] == "failed" and task_now["completed_at"] == 100


def test_a_supervised_start_without_retry_of_does_not_inherit_failures(conn, run):
    task = new_task(conn, run)
    dispatch = create_dispatch(
        conn, task["id"], "w1", creator_session_id="coord", depth=1, status="dispatched", **CLOCK
    )
    fail_dispatch(conn, dispatch["id"], reason="exited", **CLOCK)
    assert get_task(conn, task["id"])["status"] == "ready"
    # Only the retry chain carries the count in a supervised start.
    assert start(conn, task)["failure_count"] == 0


def test_the_low_level_dispatch_with_a_retry_of_takes_the_higher_count(conn, run):
    task = new_task(conn, run)
    first = create_dispatch(
        conn, task["id"], "w1", creator_session_id="coord", depth=1, status="dispatched", **CLOCK
    )
    fail_dispatch(conn, first["id"], reason="x", **CLOCK)
    again = create_dispatch(
        conn, task["id"], "w1", creator_session_id="coord", depth=1, status="dispatched",
        retry_of=first["id"], **CLOCK,
    )
    assert again["failure_count"] == 1


def test_fail_dispatch_leaves_the_task_alone_when_another_attempt_is_active(conn, run):
    insert_task(conn, "task_x", run["id"], "dispatched")
    insert_dispatch(conn, "ctx_old", run["id"], "task_x", "dispatched", assignee_session_id="w1")
    insert_dispatch(conn, "ctx_new", run["id"], "task_x", "dispatched", assignee_session_id="w2")
    fail_dispatch(conn, "ctx_old", reason="x", **CLOCK)
    assert get_task(conn, "task_x")["status"] == "dispatched"


def test_fail_dispatch_refuses_a_live_worker_unless_its_process_exited(conn, run):
    task = new_task(conn, run)
    dispatch = start_ready(conn, task)
    assert code_of(lambda: fail_dispatch(conn, dispatch["id"], reason="gone")) == "task_not_startable"
    assert get_dispatch(conn, dispatch["id"])["status"] == "dispatched"
    secret = create_question(conn, run["id"], dispatch["id"], "w1", "q?", None, clock=lambda: 1)
    failed = fail_dispatch(
        conn, dispatch["id"], reason="gone", worker_process_exited=True, **CLOCK
    )
    assert failed["status"] == "failed"
    worker = get_worker(conn, dispatch["id"])
    assert worker["state"] == "failed" and worker["stage"] == "process_exited"
    assert worker["last_error"] == "gone"
    assert get_question(conn, secret["question"]["message_id"])["status"] == "closed"


def test_fail_dispatch_on_a_settled_dispatch_changes_nothing(conn, run):
    task = new_task(conn, run)
    dispatch = start_ready(conn, task)
    report(conn, task, dispatch)
    again = fail_dispatch(conn, dispatch["id"], reason="late", **CLOCK)
    assert again["status"] == "completed" and again["failure_count"] == 0
    assert get_task(conn, task["id"])["status"] == "completed"
    assert code_of(lambda: fail_dispatch(conn, "ctx_nope", reason="x")) == "dispatch_not_found"


# --- depth, heartbeat, progress note -----------------------------------------------------------


def test_depth_over_limit_refused_with_text(conn):
    assert max_depth_check(4, 4) == 4
    with pytest.raises(OrchestrationError) as raised:
        max_depth_check(5, 4)
    assert raised.value.code == "nested_worker_depth_exceeded"
    assert raised.value.message == texts.depth_exceeded(depth=5, max_depth=4)
    assert raised.value.data["effects_applied"] is False
    assert raised.value.data["next_steps"] == [texts.DEPTH_NEXT_FINISH, texts.DEPTH_NEXT_RAISE]


def test_heartbeat_touches_only_a_dispatched_dispatch(conn, run):
    task = new_task(conn, run)
    dispatch = start(conn, task)
    assert heartbeat(conn, dispatch["id"], **CLOCK) is False  # still pending
    assert get_dispatch(conn, dispatch["id"])["last_heartbeat_at"] is None
    mark_worker_ready(conn, dispatch["id"])
    assert heartbeat(conn, dispatch["id"], clock=lambda: 150) is True
    assert get_dispatch(conn, dispatch["id"])["last_heartbeat_at"] == 150
    report(conn, task, dispatch)
    assert heartbeat(conn, dispatch["id"], clock=lambda: 900) is False
    assert get_dispatch(conn, dispatch["id"])["last_heartbeat_at"] == 150


def test_progress_note_is_one_to_five_hundred_characters_on_an_active_dispatch(conn, run):
    task = new_task(conn, run)
    dispatch = start_ready(conn, task)
    set_progress_note(conn, dispatch["id"], "x" * 500, **CLOCK)
    stored = get_dispatch(conn, dispatch["id"])
    assert stored["progress_note"] == "x" * 500 and stored["progress_updated_at"] == 100
    for bad in ("", "   ", "x" * 501):
        assert code_of(lambda bad=bad: set_progress_note(conn, dispatch["id"], bad)) == "invalid_argument"
    assert code_of(lambda: set_progress_note(conn, "ctx_nope", "ok")) == "dispatch_not_found"
    report(conn, task, dispatch)
    assert code_of(lambda: set_progress_note(conn, dispatch["id"], "late")) == "dispatch_inactive"


# --- workers ---------------------------------------------------------------------------------------


def test_has_active_worker_feeds_the_task_status_guard(conn, run):
    task = new_task(conn, run)
    dispatch = start_ready(conn, task)
    guard = {"active_worker": lambda t: has_active_worker(conn, t)}
    assert has_active_worker(conn, task["id"]) is True
    assert code_of(lambda: update_task_status(conn, task["id"], "failed", **guard)) == "task_not_startable"
    report(conn, task, dispatch, "failed")
    assert has_active_worker(conn, task["id"]) is False
    assert update_task_status(conn, task["id"], "ready", **guard)["status"] == "ready"


def test_mark_worker_ready_moves_dispatch_and_worker(conn, run):
    task = new_task(conn, run)
    dispatch = start(conn, task)
    worker = mark_worker_ready(conn, dispatch["id"])
    assert worker["state"] == "ready" and worker["stage"] == "input_accepted"
    assert get_dispatch(conn, dispatch["id"])["status"] == "dispatched"
    assert code_of(lambda: mark_worker_ready(conn, dispatch["id"])) == "dispatch_inactive"
    assert code_of(lambda: mark_worker_ready(conn, "ctx_nope")) == "dispatch_inactive"


def test_unknown_start_blocks_the_task_and_ready_lifts_it(conn, run):
    task = new_task(conn, run)
    dispatch = start(conn, task)
    secret = create_question(conn, run["id"], dispatch["id"], "w1", "q?", None, clock=lambda: 1)
    worker = mark_start_unknown(conn, dispatch["id"], reason="turn not seen")
    assert worker["state"] == "start_unknown" and worker["last_error"] == "turn not seen"
    assert get_task(conn, task["id"])["status"] == "blocked"
    assert get_dispatch(conn, dispatch["id"])["status"] == "pending"
    # The authority survives the uncertainty: the question stays open.
    assert get_question(conn, secret["question"]["message_id"])["status"] == "pending"
    assert has_active_worker(conn, task["id"]) is True
    ready = mark_worker_ready(conn, dispatch["id"])
    assert ready["state"] == "ready" and ready["last_error"] is None
    assert get_task(conn, task["id"])["status"] == "dispatched"
    assert get_dispatch(conn, dispatch["id"])["status"] == "dispatched"


def test_failed_start_fails_the_dispatch_the_worker_and_the_task(conn, run):
    task = new_task(conn, run)
    dispatch = start(conn, task)
    secret = create_question(conn, run["id"], dispatch["id"], "w1", "q?", None, clock=lambda: 1)
    worker = fail_worker_start(conn, dispatch["id"], "no agent", stage="agent_missing", **CLOCK)
    assert worker["state"] == "failed" and worker["stage"] == "agent_missing"
    assert worker["last_error"] == "no agent"
    failed = get_dispatch(conn, dispatch["id"])
    assert failed["status"] == "failed" and failed["failure_count"] == 1
    assert failed["last_failure"] == "no agent" and failed["completed_at"] == 100
    assert get_task(conn, task["id"])["status"] == "failed"
    assert get_task(conn, task["id"])["completed_at"] == 100
    assert get_question(conn, secret["question"]["message_id"])["status"] == "closed"
    assert code_of(lambda: fail_worker_start(conn, dispatch["id"], "again")) == "dispatch_inactive"


def test_stop_confirmed_fails_the_dispatch_as_stopped_and_blocks_the_task(conn, run):
    task = new_task(conn, run)
    dispatch = start_ready(conn, task)
    secret = create_question(conn, run["id"], dispatch["id"], "w1", "q?", None, clock=lambda: 1)
    begun = begin_stop(conn, dispatch["id"], **CLOCK)
    assert begun["disposition"] == "stopping" and begun["worker"]["stage"] == "stop_requested"
    assert get_dispatch(conn, dispatch["id"])["capability_revoked_at"] == 100
    assert get_task(conn, task["id"])["status"] == "blocked"
    assert get_question(conn, secret["question"]["message_id"])["status"] == "closed"
    worker = stop_outcome(conn, dispatch["id"], True, **CLOCK)
    assert worker["state"] == "stopped" and worker["stage"] == "process_stopped"
    stopped = get_dispatch(conn, dispatch["id"])
    assert stopped["status"] == "failed" and stopped["last_failure"] == "stopped"
    assert stopped["failure_count"] == 0
    assert has_active_worker(conn, task["id"]) is False
    assert begin_stop(conn, dispatch["id"])["disposition"] == "already_settled"


def test_stop_unconfirmed_keeps_the_dispatch_and_a_report_still_wins(conn, run):
    task = new_task(conn, run)
    dispatch = start_ready(conn, task)
    begin_stop(conn, dispatch["id"], **CLOCK)
    worker = stop_outcome(conn, dispatch["id"], False, reason="no exit seen")
    assert worker["state"] == "stop_unknown" and worker["last_error"] == "no exit seen"
    assert get_dispatch(conn, dispatch["id"])["status"] == "dispatched"
    # "The worker's report outranks uncertainty": the blocked Task is reconnected.
    assert report(conn, task, dispatch)["action"] == "settled"
    assert get_task(conn, task["id"])["status"] == "completed"
    assert get_worker(conn, dispatch["id"])["state"] == "succeeded"


def test_stop_outcome_needs_a_stop_in_flight(conn, run):
    task = new_task(conn, run)
    dispatch = start_ready(conn, task)
    assert code_of(lambda: stop_outcome(conn, dispatch["id"], True)) == "dispatch_inactive"
    assert code_of(lambda: begin_stop(conn, "ctx_nope")) == "dispatch_not_found"


def test_stop_keeps_the_task_dispatched_when_another_attempt_runs(conn, run):
    insert_task(conn, "task_x", run["id"], "dispatched")
    insert_dispatch(conn, "ctx_old", run["id"], "task_x", "dispatched", assignee_session_id="w1")
    insert_worker(conn, "ctx_old", "ready")
    insert_dispatch(conn, "ctx_new", run["id"], "task_x", "dispatched", assignee_session_id="w2")
    begin_stop(conn, "ctx_old", **CLOCK)
    assert get_task(conn, "task_x")["status"] == "dispatched"


def test_stopping_a_dispatch_without_a_worker_releases_it(conn, run):
    task = new_task(conn, run)
    dispatch = create_dispatch(
        conn, task["id"], "w1", creator_session_id="coord", depth=1, status="dispatched", **CLOCK
    )
    result = begin_stop(conn, dispatch["id"], **CLOCK)
    assert result["disposition"] == "context_only"
    assert get_dispatch(conn, dispatch["id"])["last_failure"] == "stopped"
    assert get_task(conn, task["id"])["status"] == "blocked"


def test_abandon_fails_the_dispatch_and_blocks_the_task(conn, run):
    task = new_task(conn, run)
    dispatch = start_ready(conn, task)
    result = abandon(conn, dispatch["id"], "coord", **CLOCK)
    assert result["disposition"] == "abandoned" and result["superseded"] is False
    assert result["worker"]["state"] == "abandoned" and result["worker"]["stage"] == "abandoned"
    assert "coord" in result["worker"]["last_error"]
    abandoned = get_dispatch(conn, dispatch["id"])
    assert abandoned["status"] == "failed" and abandoned["last_failure"] == "abandoned"
    assert abandoned["capability_revoked_at"] == 100 and abandoned["failure_count"] == 0
    assert get_task(conn, task["id"])["status"] == "blocked"
    assert abandon(conn, dispatch["id"], "coord")["disposition"] == "already_abandoned"


def test_abandon_is_refused_during_a_stop_and_reports_other_settled_states(conn, run):
    task = new_task(conn, run)
    dispatch = start_ready(conn, task)
    begin_stop(conn, dispatch["id"], **CLOCK)
    assert code_of(lambda: abandon(conn, dispatch["id"], "coord")) == "dispatch_inactive"
    stop_outcome(conn, dispatch["id"], True, **CLOCK)
    assert abandon(conn, dispatch["id"], None)["disposition"] == "already_settled"
    assert code_of(lambda: abandon(conn, "ctx_nope", "coord")) == "dispatch_not_found"


def test_a_stop_left_by_a_restart_becomes_unknown_and_can_be_abandoned(conn, run):
    task = new_task(conn, run)
    dispatch = start_ready(conn, task)
    begin_stop(conn, dispatch["id"], **CLOCK)
    other = start_ready(conn, new_task(conn, run, "other"), "w2")

    assert strand_stops(conn) == [dispatch["id"]]

    worker = get_worker(conn, dispatch["id"])
    assert (worker["state"], worker["stage"]) == ("stop_unknown", "stop_outcome_unknown")
    assert worker["last_error"] == texts.WORKER_STOP_RESTARTED
    # Nothing else moved: the Dispatch is still open and the other worker untouched.
    assert get_dispatch(conn, dispatch["id"])["status"] == "dispatched"
    assert get_worker(conn, other["id"])["state"] == "ready"
    assert strand_stops(conn) == []
    result = abandon(conn, dispatch["id"], "coord", **CLOCK)
    assert result["disposition"] == "abandoned"
    assert result["worker"]["last_error"].startswith(texts.WORKER_STOP_RESTARTED)


def test_abandon_after_an_unknown_stop_keeps_the_diagnosis_beside_the_attribution(conn, run):
    task = new_task(conn, run)
    dispatch = start_ready(conn, task)
    begin_stop(conn, dispatch["id"], **CLOCK)
    stop_outcome(conn, dispatch["id"], False, reason="no exit seen")
    result = abandon(conn, dispatch["id"], None, **CLOCK)
    assert result["worker"]["last_error"].startswith("no exit seen")
    assert result["worker"]["state"] == "abandoned"


def test_create_worker_needs_a_dispatch_without_one(conn, run):
    task = new_task(conn, run)
    dispatch = create_dispatch(conn, task["id"], "w1", creator_session_id="coord", depth=1)
    worker = create_worker(
        conn, dispatch["id"], worktree_path="/tmp/wt", start_options={"agent": "claude"}
    )
    assert worker["state"] == "starting" and worker["stage"] == "accepted"
    assert worker["worktree_path"] == "/tmp/wt" and worker["start_options"] == {"agent": "claude"}
    assert code_of(lambda: create_worker(conn, dispatch["id"])) == "invalid_argument"
    assert code_of(lambda: create_worker(conn, "ctx_nope")) == "dispatch_not_found"


@pytest.mark.parametrize(("status", "worker_state", "expected"), [
    ("completed", None, True), ("completed", "succeeded", True), ("failed", "failed", True),
    ("failed", None, True), ("failed", "ready", False), ("failed", "stopped", False),
    ("completed", "abandoned", False), ("circuit_broken", "failed", False),
    ("dispatched", "ready", False), ("pending", None, False),
])
def test_takes_follow_up_rule(status, worker_state, expected):
    assert takes_follow_up(status, worker_state) is expected
