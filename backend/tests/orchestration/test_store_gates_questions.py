import json

import pytest

from claudio_maestro.orchestration.errors import OrchestrationError
from claudio_maestro.orchestration.store.gates import (
    create_gate,
    list_gates,
    resolve_gate,
)
from claudio_maestro.orchestration.store.questions import (
    answer_question,
    close_questions_for_dispatch,
    create_question,
)
from orchestration.helpers import (
    insert_dispatch,
    insert_run,
    insert_session,
    insert_task,
)

NO_WORKER = {"active_worker": lambda task_id: False}


def code_of(call) -> str:
    with pytest.raises(OrchestrationError) as raised:
        call()
    return raised.value.code


def task_status(conn, task_id):
    return conn.execute("SELECT status FROM orch_tasks WHERE id = ?", (task_id,)).fetchone()[0]


# --- Gates ------------------------------------------------------------------------------


def test_gate_blocks_task_and_resolution_readies_it(conn):
    insert_run(conn, "run_a")
    insert_task(conn, "task_a", "run_a", "dispatched")
    insert_dispatch(conn, "ctx_a", "run_a", "task_a", "dispatched")

    gate = create_gate(
        conn, "task_a", "Which database?", ["sqlite", "postgres"], clock=lambda: 40, **NO_WORKER
    )

    assert gate["id"].startswith("gate_") and len(gate["id"]) == len("gate_") + 12
    assert gate["run_id"] == "run_a" and gate["task_id"] == "task_a"
    assert gate["status"] == "pending" and gate["created_at"] == 40
    assert gate["options"] == ["sqlite", "postgres"]
    assert task_status(conn, "task_a") == "blocked"
    # The active Dispatch of the Task is closed as completed.
    dispatch = conn.execute("SELECT * FROM orch_dispatches WHERE id = 'ctx_a'").fetchone()
    assert dispatch["status"] == "completed"

    resolved = resolve_gate(conn, gate["id"], "sqlite", clock=lambda: 90)
    assert resolved["status"] == "resolved" and resolved["resolution"] == "sqlite"
    assert resolved["resolved_at"] == 90
    assert task_status(conn, "task_a") == "ready"


def test_gate_without_options_stores_an_empty_list(conn):
    insert_run(conn, "run_a")
    insert_task(conn, "task_a", "run_a", "ready")
    gate = create_gate(conn, "task_a", "Proceed?", None, **NO_WORKER)
    assert gate["options"] == []
    assert conn.execute("SELECT options FROM orch_gates").fetchone()[0] == "[]"


def test_gate_first_answer_wins(conn):
    insert_run(conn, "run_a")
    insert_task(conn, "task_a", "run_a", "ready")
    gate = create_gate(conn, "task_a", "Ship?", ["yes", "no"], **NO_WORKER)
    first = resolve_gate(conn, gate["id"], "yes")
    assert first["resolution"] == "yes"
    # The same answer again is a no-op; the Task is not touched.
    conn.execute("UPDATE orch_tasks SET status = 'blocked' WHERE id = 'task_a'")
    again = resolve_gate(conn, gate["id"], "yes")
    assert again["status"] == "resolved" and again["resolution"] == "yes"
    assert task_status(conn, "task_a") == "blocked"
    with pytest.raises(OrchestrationError) as raised:
        resolve_gate(conn, gate["id"], "no")
    assert raised.value.code == "answer_conflict"
    assert raised.value.data["resolution"] == "yes"
    assert "já está resolvido com a resolução: yes" in raised.value.message


def test_gate_that_timed_out_refuses_an_answer(conn):
    insert_run(conn, "run_a")
    insert_task(conn, "task_a", "run_a", "blocked")
    conn.execute(
        "INSERT INTO orch_gates (id, run_id, task_id, question, status, created_at)"
        " VALUES ('gate_t', 'run_a', 'task_a', 'q', 'timeout', 1)"
    )
    assert code_of(lambda: resolve_gate(conn, "gate_t", "yes")) == "answer_conflict"


def test_gate_refused_with_active_worker(conn):
    insert_run(conn, "run_a")
    insert_task(conn, "task_a", "run_a", "dispatched")
    insert_dispatch(conn, "ctx_a", "run_a", "task_a", "dispatched")
    busy = {"active_worker": lambda task_id: True}
    assert code_of(lambda: create_gate(conn, "task_a", "q", None, **busy)) == "task_not_startable"
    assert conn.execute("SELECT COUNT(*) FROM orch_gates").fetchone()[0] == 0
    assert task_status(conn, "task_a") == "dispatched"


def test_gate_on_unknown_task_is_lifecycle_not_found(conn):
    assert code_of(lambda: create_gate(conn, "task_nope", "q", None, **NO_WORKER)) == (
        "lifecycle_not_found"
    )


def test_resolve_unknown_gate_is_refused(conn):
    assert code_of(lambda: resolve_gate(conn, "gate_nope", "x")) == "gate_not_found"


def test_list_gates_filters_by_run_task_and_status(conn):
    insert_run(conn, "run_a")
    insert_run(conn, "run_b")
    insert_task(conn, "task_a", "run_a", "ready")
    insert_task(conn, "task_b", "run_a", "ready")
    insert_task(conn, "task_c", "run_b", "ready")
    one = create_gate(conn, "task_a", "1", ["a"], clock=lambda: 1, **NO_WORKER)
    two = create_gate(conn, "task_b", "2", None, clock=lambda: 2, **NO_WORKER)
    create_gate(conn, "task_c", "3", None, clock=lambda: 3, **NO_WORKER)
    resolve_gate(conn, two["id"], "ok")
    assert [g["id"] for g in list_gates(conn, "run_a")] == [one["id"], two["id"]]
    assert [g["id"] for g in list_gates(conn, "run_a", task_id="task_b")] == [two["id"]]
    assert [g["id"] for g in list_gates(conn, "run_a", status="pending")] == [one["id"]]
    assert list_gates(conn, "run_a", status="pending")[0]["options"] == ["a"]


# --- Questions --------------------------------------------------------------------------


def seed_dispatch(conn, status="dispatched"):
    insert_session(conn, "s_worker")
    insert_run(conn, "run_a", consumer_generation=3)
    insert_task(conn, "task_a", "run_a", "dispatched")
    insert_dispatch(conn, "ctx_a", "run_a", "task_a", status)


def ask(conn, **kwargs):
    return create_question(
        conn, "run_a", "ctx_a", "s_worker", "Use sqlite?", ["yes", "no"], **kwargs
    )


def test_create_question_writes_the_message_and_the_thread(conn):
    seed_dispatch(conn)
    created = ask(conn, clock=lambda: 12)
    message, question = created["message"], created["question"]
    assert message["id"].startswith("msg_")
    assert message["subject"] == "Question" and message["type"] == "question"
    assert message["from_address"] == "dispatch:ctx_a" and message["to_address"] == "run:run_a"
    assert message["thread_id"] == message["id"] and message["body"] == "Use sqlite?"
    assert json.loads(message["payload"]) == {
        "taskId": "task_a",
        "dispatchId": "ctx_a",
        "question": "Use sqlite?",
        "options": ["yes", "no"],
    }
    assert question["message_id"] == message["id"] and question["status"] == "pending"
    assert question["asker_session_id"] == "s_worker" and question["created_at"] == 12


def test_question_on_finished_dispatch_is_accepted(conn):
    seed_dispatch(conn, status="completed")
    assert ask(conn)["question"]["status"] == "pending"


def test_question_for_a_dispatch_of_another_run_is_dispatch_inactive(conn):
    seed_dispatch(conn)
    insert_run(conn, "run_b")
    assert code_of(lambda: create_question(conn, "run_b", "ctx_a", None, "q", None)) == (
        "dispatch_inactive"
    )
    assert code_of(lambda: create_question(conn, "run_a", "ctx_nope", None, "q", None)) == (
        "dispatch_inactive"
    )
    assert code_of(lambda: create_question(conn, "run_nope", "ctx_a", None, "q", None)) == (
        "run_not_found"
    )


def test_answer_question_replies_to_the_dispatch(conn):
    seed_dispatch(conn)
    asked = ask(conn)["message"]
    answered = answer_question(conn, "run_a", asked["id"], "yes", 3, clock=lambda: 30)
    assert answered["duplicate"] is False
    reply = answered["message"]
    assert reply["subject"] == "Re: Question" and reply["body"] == "yes"
    assert reply["from_address"] == "run:run_a" and reply["to_address"] == "dispatch:ctx_a"
    assert reply["thread_id"] == asked["id"] and reply["reply_to"] == asked["id"]
    question = answered["question"]
    assert question["status"] == "answered" and question["answer_body"] == "yes"
    assert question["answer_message_id"] == reply["id"] and question["answered_at"] == 30
    # The question itself is read now.
    assert conn.execute("SELECT read FROM orch_messages WHERE id = ?", (asked["id"],)).fetchone()[0] == 1


def test_question_answer_conflict_and_duplicate(conn):
    seed_dispatch(conn)
    asked = ask(conn)["message"]
    first = answer_question(conn, "run_a", asked["id"], "yes", 3)
    same = answer_question(conn, "run_a", asked["id"], "yes", 3)
    assert same["duplicate"] is True and same["message"]["id"] == first["message"]["id"]
    assert code_of(lambda: answer_question(conn, "run_a", asked["id"], "no", 3)) == "answer_conflict"
    assert conn.execute("SELECT COUNT(*) FROM orch_messages WHERE subject = 'Re: Question'").fetchone()[0] == 1


def test_answer_from_a_fenced_consumer_is_refused(conn):
    seed_dispatch(conn)
    asked = ask(conn)["message"]
    assert code_of(lambda: answer_question(conn, "run_a", asked["id"], "yes", 2)) == "consumer_fenced"
    assert conn.execute("SELECT status FROM orch_questions").fetchone()[0] == "pending"


def test_answer_unknown_question_is_question_not_found(conn):
    seed_dispatch(conn)
    assert code_of(lambda: answer_question(conn, "run_a", "msg_nope", "x", 3)) == "question_not_found"


def test_closed_question_reply_is_dispatch_inactive(conn):
    seed_dispatch(conn)
    asked = ask(conn)["message"]
    assert close_questions_for_dispatch(conn, "ctx_a", clock=lambda: 55) == 1
    closed = conn.execute("SELECT * FROM orch_questions").fetchone()
    assert closed["status"] == "closed" and closed["closed_at"] == 55
    assert code_of(lambda: answer_question(conn, "run_a", asked["id"], "yes", 3)) == "dispatch_inactive"
    # Nothing left to close.
    assert close_questions_for_dispatch(conn, "ctx_a") == 0


def test_close_questions_only_touches_pending_ones_of_that_dispatch(conn):
    seed_dispatch(conn)
    insert_dispatch(conn, "ctx_b", "run_a", "task_a", "dispatched")
    first = ask(conn)["message"]
    answer_question(conn, "run_a", first["id"], "yes", 3)
    ask(conn)
    create_question(conn, "run_a", "ctx_b", None, "other", None)
    assert close_questions_for_dispatch(conn, "ctx_a") == 1
    statuses = sorted(
        (row["dispatch_id"], row["status"]) for row in conn.execute("SELECT * FROM orch_questions")
    )
    assert statuses == [("ctx_a", "answered"), ("ctx_a", "closed"), ("ctx_b", "pending")]


def test_answer_from_another_run_is_question_not_found(conn):
    seed_dispatch(conn)
    insert_run(conn, "run_b")
    conn.execute("UPDATE orch_runs SET consumer_generation = 1 WHERE id = 'run_a'")
    asked = ask(conn)["message"]
    # Both Runs are at generation 1, but the coordinator of run_b does not own this question.
    assert code_of(lambda: answer_question(conn, "run_b", asked["id"], "yes", 1)) == (
        "question_not_found"
    )
    assert conn.execute("SELECT status FROM orch_questions").fetchone()[0] == "pending"
    assert conn.execute("SELECT COUNT(*) FROM orch_messages WHERE subject = 'Re: Question'").fetchone()[0] == 0


# --- A worker asks its helper's creator (nesting) --------------------------------------------


def seed_nested(conn):
    """`ctx_a` is a worker that started the helper `ctx_h` (both in `run_a`)."""
    seed_dispatch(conn)
    insert_task(conn, "task_h", "run_a", "dispatched")
    insert_dispatch(
        conn, "ctx_h", "run_a", "task_h", "dispatched", creator_dispatch_id="ctx_a",
        consumer_generation=5,
    )
    conn.execute("UPDATE orch_dispatches SET consumer_generation = 7 WHERE id = 'ctx_a'")


def test_question_goes_to_the_given_mailbox(conn):
    seed_nested(conn)
    created = create_question(
        conn, "run_a", "ctx_h", None, "Which file?", None, to="dispatch:ctx_a"
    )
    assert created["message"]["to_address"] == "dispatch:ctx_a"
    assert created["message"]["from_address"] == "dispatch:ctx_h"


def test_worker_answers_the_question_of_its_own_helper(conn):
    seed_nested(conn)
    asked = create_question(conn, "run_a", "ctx_h", None, "Which file?", None, to="dispatch:ctx_a")
    answered = answer_question(
        conn, "run_a", asked["message"]["id"], "main.py", 7, answerer_dispatch_id="ctx_a"
    )
    reply = answered["message"]
    assert reply["from_address"] == "dispatch:ctx_a" and reply["to_address"] == "dispatch:ctx_h"
    assert answered["question"]["status"] == "answered"


def test_only_the_addressed_worker_answers_a_nested_question(conn):
    seed_nested(conn)
    asked = create_question(conn, "run_a", "ctx_h", None, "q", None, to="dispatch:ctx_a")
    other = asked["message"]["id"]
    # Another dispatch is not the destination.
    assert code_of(
        lambda: answer_question(conn, "run_a", other, "x", 5, answerer_dispatch_id="ctx_h")
    ) == "question_not_found"
    # A stale generation of the right dispatch is fenced.
    assert code_of(
        lambda: answer_question(conn, "run_a", other, "x", 6, answerer_dispatch_id="ctx_a")
    ) == "consumer_fenced"
    assert conn.execute("SELECT status FROM orch_questions").fetchone()[0] == "pending"


def test_the_coordinator_cannot_answer_a_question_addressed_to_a_worker(conn):
    seed_nested(conn)
    asked = create_question(conn, "run_a", "ctx_h", None, "q", None, to="dispatch:ctx_a")
    assert code_of(
        lambda: answer_question(conn, "run_a", asked["message"]["id"], "x", 3)
    ) == "question_not_found"
