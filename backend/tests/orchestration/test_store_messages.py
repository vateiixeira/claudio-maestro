import json

import pytest

from claudio_maestro.orchestration.errors import OrchestrationError
from claudio_maestro.orchestration.store.dispatches import (
    create_dispatch,
    settle_worker_report,
)
from claudio_maestro.orchestration.store.messages import (
    acknowledge_delivery,
    fence_deliveries,
    get_delivery,
    get_message,
    get_or_create_delivery,
    inbox,
    insert_message,
    mark_chat_send,
    peek,
    pending_chat_sends,
    queue_chat_send,
    retract_for_messages,
    take_delivery,
)
from claudio_maestro.orchestration.store.questions import create_question, get_question
from claudio_maestro.orchestration.store.runs import (
    bound_runs,
    create_run,
    resolve_run,
    use_run,
)
from claudio_maestro.orchestration.store.tasks import create_task
from claudio_maestro.orchestration.store.workers import create_worker
from orchestration.helpers import insert_session

CLOCK = {"clock": lambda: 100}


def code_of(call) -> str:
    with pytest.raises(OrchestrationError) as raised:
        call()
    return raised.value.code


@pytest.fixture
def run(conn):
    for session in ("coord", "other", "w1"):
        insert_session(conn, session)
    return create_run(conn, "objective", "coord", clock=lambda: 10)


def mailbox_of(run) -> str:
    return f"run:{run['id']}"


def send(conn, run, to=None, **fields):
    values = {
        "run_id": run["id"],
        "from_address": "dispatch:ctx_x",
        "to_address": to or mailbox_of(run),
        "subject": "s",
        "body": "b",
        "type": "status",
        **fields,
    }
    return insert_message(conn, **values, **CLOCK)


# --- insert_message --------------------------------------------------------------------------


def test_insert_message_defaults_and_ordering(conn, run):
    first = send(conn, run, subject="one")
    second = send(conn, run, subject="two", priority="urgent", thread_id="t", reply_to="msg_0",
                  payload={"taskId": "task_1"})
    assert first["id"].startswith("msg_") and len(first["id"]) == len("msg_") + 12
    assert first["read"] == 0 and first["priority"] == "normal" and first["delivered_at"] is None
    assert first["created_at"] == 100
    assert second["sequence"] > first["sequence"]
    assert second["priority"] == "urgent" and second["thread_id"] == "t" and second["reply_to"] == "msg_0"
    assert json.loads(second["payload"]) == {"taskId": "task_1"}
    assert get_message(conn, first["id"]) == first
    assert get_message(conn, "msg_nope") is None


def test_insert_message_validates_run_type_and_priority(conn, run):
    assert code_of(lambda: send(conn, run, type="gossip")) == "invalid_argument"
    assert code_of(lambda: send(conn, run, priority="loud")) == "invalid_argument"
    assert code_of(lambda: insert_message(
        conn, run_id="run_nope", from_address="a", to_address="b", subject="s", body="b",
        type="status",
    )) == "run_not_found"


def test_a_message_with_a_given_id_is_written_once(conn, run):
    first = send(conn, run, message_id="msg_rest_0123456789ab", subject="one")
    again = send(conn, run, message_id="msg_rest_0123456789ab", subject="two", body="other")

    assert first["id"] == "msg_rest_0123456789ab"
    assert again == first  # what was written first stays, and nothing new was written
    assert conn.execute("SELECT COUNT(*) AS n FROM orch_messages").fetchone()["n"] == 1


def test_heartbeat_born_read(conn, run):
    beat = send(conn, run, type="heartbeat")
    assert beat["read"] == 1 and beat["delivered_at"] == 100
    assert take_delivery(conn, mailbox_of(run), 1, **CLOCK) is None
    assert peek(conn, mailbox_of(run)) == []


# --- take_delivery / peek / inbox -----------------------------------------------------------------


def test_check_is_fifo_in_batches_of_50(conn, run):
    ids = [send(conn, run, subject=f"m{n}")["id"] for n in range(60)]
    first = take_delivery(conn, mailbox_of(run), 1, **CLOCK)
    assert [m["id"] for m in first["messages"]] == ids[:50]
    assert first["replayed"] is False
    assert first["delivery"]["status"] == "acknowledged"
    assert first["delivery"]["acknowledged_at"] == 100
    assert first["delivery"]["message_ids"] == ids[:50]
    assert first["delivery"]["mailbox"] == mailbox_of(run)
    assert first["delivery"]["consumer_generation"] == 1
    assert first["delivery"]["run_id"] == run["id"]
    assert all(get_message(conn, i)["read"] == 1 for i in ids[:50])
    second = take_delivery(conn, mailbox_of(run), 1, **CLOCK)
    assert [m["id"] for m in second["messages"]] == ids[50:]
    assert second["delivery"]["id"] != first["delivery"]["id"]
    assert take_delivery(conn, mailbox_of(run), 1, **CLOCK) is None
    assert conn.execute("SELECT COUNT(*) FROM orch_deliveries").fetchone()[0] == 2


def test_take_respects_a_smaller_limit_and_never_a_bigger_one(conn, run):
    for n in range(60):
        send(conn, run, subject=f"m{n}")
    assert len(take_delivery(conn, mailbox_of(run), 1, 3, **CLOCK)["messages"]) == 3
    assert len(take_delivery(conn, mailbox_of(run), 1, 500, **CLOCK)["messages"]) == 50


def test_take_only_reads_the_mailbox_asked(conn, run):
    mine = send(conn, run)
    send(conn, run, to="dispatch:ctx_x")
    result = take_delivery(conn, mailbox_of(run), 1, **CLOCK)
    assert [m["id"] for m in result["messages"]] == [mine["id"]]
    assert [m["to_address"] for m in peek(conn, "dispatch:ctx_x")] == ["dispatch:ctx_x"]


def test_wake_types_gate_the_delivery_but_take_all_unread(conn, run):
    status = send(conn, run, type="status")
    assert get_or_create_delivery(conn, mailbox_of(run), 1, wake_types=["escalation"], **CLOCK) is None
    escalation = send(conn, run, type="escalation")
    batch = get_or_create_delivery(conn, mailbox_of(run), 1, wake_types=["escalation"], **CLOCK)
    assert [m["id"] for m in batch["messages"]] == [status["id"], escalation["id"]]


def test_peek_does_not_consume(conn, run):
    ids = [send(conn, run, subject=f"m{n}", type=t)["id"]
           for n, t in enumerate(["status", "escalation", "status"])]
    assert [m["id"] for m in peek(conn, mailbox_of(run))] == ids
    assert [m["id"] for m in peek(conn, mailbox_of(run), types=["escalation"])] == [ids[1]]
    assert all(get_message(conn, i)["read"] == 0 for i in ids)
    assert conn.execute("SELECT COUNT(*) FROM orch_deliveries").fetchone()[0] == 0
    taken = take_delivery(conn, mailbox_of(run), 1, **CLOCK)
    assert [m["id"] for m in taken["messages"]] == ids
    # Once consumed, a plain peek is empty; `all=True` still shows them, newest first.
    assert peek(conn, mailbox_of(run)) == []
    assert [m["id"] for m in peek(conn, mailbox_of(run), all=True)] == ids[::-1]
    assert [m["id"] for m in peek(conn, mailbox_of(run), all=True, types=["escalation"])] == [ids[1]]


def test_peek_is_capped_at_one_hundred(conn, run):
    for n in range(105):
        send(conn, run, subject=f"m{n}")
    assert len(peek(conn, mailbox_of(run))) == 100
    assert len(peek(conn, mailbox_of(run), limit=7)) == 7
    assert len(peek(conn, mailbox_of(run), all=True, limit=1000)) == 100


def test_inbox_lists_newest_first_without_consuming(conn, run):
    ids = [send(conn, run, subject=f"m{n}")["id"] for n in range(25)]
    other = send(conn, run, to="dispatch:ctx_x")
    recent = inbox(conn, [mailbox_of(run)])
    assert [m["id"] for m in recent] == ids[::-1][:20]
    assert len(inbox(conn, [mailbox_of(run)], limit=500)) == 25
    both = inbox(conn, [mailbox_of(run), "dispatch:ctx_x"], limit=100)
    assert both[0]["id"] == other["id"] and len(both) == 26
    assert inbox(conn, None, limit=3)[0]["id"] == other["id"]
    assert inbox(conn, [], run_id="run_nope") == []
    assert all(get_message(conn, i)["read"] == 0 for i in ids)


# --- deliveries ---------------------------------------------------------------------------------


def test_an_outstanding_delivery_is_replayed_to_the_same_generation(conn, run):
    one = send(conn, run, subject="one")
    batch = get_or_create_delivery(conn, mailbox_of(run), 1, **CLOCK)
    assert batch["replayed"] is False and batch["delivery"]["status"] == "outstanding"
    late = send(conn, run, subject="late")
    again = get_or_create_delivery(conn, mailbox_of(run), 1, **CLOCK)
    assert again["replayed"] is True and again["delivery"]["id"] == batch["delivery"]["id"]
    assert [m["id"] for m in again["messages"]] == [one["id"]]
    # Taking acknowledges that very delivery; the late mail comes in the next one.
    taken = take_delivery(conn, mailbox_of(run), 1, **CLOCK)
    assert taken["replayed"] is True and taken["delivery"]["status"] == "acknowledged"
    assert get_message(conn, one["id"])["read"] == 1
    assert [m["id"] for m in take_delivery(conn, mailbox_of(run), 1, **CLOCK)["messages"]] == [late["id"]]


def test_only_one_delivery_is_outstanding_per_mailbox(conn, run):
    send(conn, run)
    first = get_or_create_delivery(conn, mailbox_of(run), 1, **CLOCK)
    second = get_or_create_delivery(conn, mailbox_of(run), 1, **CLOCK)
    assert first["delivery"]["id"] == second["delivery"]["id"]
    assert conn.execute(
        "SELECT COUNT(*) FROM orch_deliveries WHERE status = 'outstanding'"
    ).fetchone()[0] == 1


def test_acknowledge_delivery_marks_its_messages_read_and_is_idempotent(conn, run):
    one = send(conn, run)
    delivery = get_or_create_delivery(conn, mailbox_of(run), 1, **CLOCK)["delivery"]
    acked = acknowledge_delivery(conn, delivery["id"], mailbox_of(run), 1, **CLOCK)
    assert acked["duplicate"] is False and acked["delivery"]["status"] == "acknowledged"
    assert get_message(conn, one["id"])["read"] == 1
    assert acknowledge_delivery(conn, delivery["id"], mailbox_of(run), 1)["duplicate"] is True
    assert code_of(lambda: acknowledge_delivery(conn, "delivery_nope", mailbox_of(run), 1)) == "stale_delivery"
    elsewhere = create_run(conn, "elsewhere", "other", clock=lambda: 20)
    assert code_of(
        lambda: acknowledge_delivery(conn, delivery["id"], mailbox_of(elsewhere), 1)
    ) == "stale_delivery"
    assert get_delivery(conn, "delivery_nope") is None


def test_a_stale_consumer_generation_is_fenced(conn, run):
    send(conn, run)
    assert code_of(lambda: take_delivery(conn, mailbox_of(run), 2, **CLOCK)) == "consumer_fenced"
    assert code_of(lambda: get_or_create_delivery(conn, mailbox_of(run), 0, **CLOCK)) == "consumer_fenced"
    assert code_of(lambda: take_delivery(conn, "run:run_nope", 1, **CLOCK)) == "run_not_found"
    # A worker mailbox is fenced by the generation of its Dispatch.
    task = create_task(conn, run["id"], "work", clock=lambda: 10)
    dispatch = create_dispatch(conn, task["id"], "w1", creator_session_id="coord", depth=1, **CLOCK)
    create_worker(conn, dispatch["id"])
    box = f"dispatch:{dispatch['id']}"
    send(conn, run, to=box)
    assert code_of(lambda: take_delivery(conn, box, dispatch["consumer_generation"] + 1)) == "consumer_fenced"
    assert len(take_delivery(conn, box, dispatch["consumer_generation"], **CLOCK)["messages"]) == 1
    # Session mailboxes have no generation to check.
    send(conn, run, to="maestro_session_id:w1")
    assert len(take_delivery(conn, "maestro_session_id:w1", 7, **CLOCK)["messages"]) == 1


def test_an_outstanding_delivery_of_another_generation_is_fenced(conn, run):
    send(conn, run)
    get_or_create_delivery(conn, mailbox_of(run), 1, **CLOCK)
    conn.execute("UPDATE orch_runs SET consumer_generation = 2 WHERE id = ?", (run["id"],))
    assert code_of(lambda: take_delivery(conn, mailbox_of(run), 2, **CLOCK)) == "consumer_fenced"


# --- fence on run-use ---------------------------------------------------------------------------------


def outstanding(conn, run) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM orch_deliveries WHERE mailbox = ? AND status = 'outstanding'",
        (mailbox_of(run),),
    ).fetchone()[0]


def test_use_run_fences_the_outstanding_delivery_of_the_runs_it_unbinds(conn, run):
    second = create_run(conn, "other objective", "coord", clock=lambda: 20)
    send(conn, run, subject="for the first")
    delivery = get_or_create_delivery(conn, mailbox_of(run), 1, **CLOCK)["delivery"]
    assert outstanding(conn, run) == 1

    use_run(conn, second["id"], "coord", clock=lambda: 30)

    assert get_delivery(conn, delivery["id"])["status"] == "fenced"
    assert outstanding(conn, run) == 0
    # The old reader is refused; the mail it never acknowledged is still unread.
    assert code_of(lambda: take_delivery(conn, mailbox_of(run), 1, **CLOCK)) == "consumer_fenced"
    assert len(peek(conn, mailbox_of(run))) == 1
    # Whoever binds the Run later gets that mail again.
    use_run(conn, run["id"], "coord", clock=lambda: 40)
    generation = resolve_run(conn, "coord", run["id"])["consumer_generation"]
    assert generation == 3
    taken = take_delivery(conn, mailbox_of(run), generation, **CLOCK)
    assert [m["subject"] for m in taken["messages"]] == ["for the first"]
    assert taken["delivery"]["id"] != delivery["id"]


def test_use_run_fences_the_delivery_of_a_run_taken_from_another_session(conn, run):
    send(conn, run)
    delivery = get_or_create_delivery(conn, mailbox_of(run), 1, **CLOCK)["delivery"]
    use_run(conn, run["id"], "other", clock=lambda: 30)
    assert get_delivery(conn, delivery["id"])["status"] == "fenced"
    assert bound_runs(conn, "coord") == []
    assert code_of(lambda: take_delivery(conn, mailbox_of(run), 1, **CLOCK)) == "consumer_fenced"
    assert len(take_delivery(conn, mailbox_of(run), 2, **CLOCK)["messages"]) == 1


def test_use_run_on_the_run_already_bound_fences_nothing(conn, run):
    send(conn, run)
    delivery = get_or_create_delivery(conn, mailbox_of(run), 1, **CLOCK)["delivery"]
    use_run(conn, run["id"], "coord", clock=lambda: 30)
    assert get_delivery(conn, delivery["id"])["status"] == "outstanding"


def test_use_run_leaves_the_deliveries_of_the_run_it_keeps_and_of_acknowledged_ones(conn, run):
    second = create_run(conn, "other", "coord", clock=lambda: 20)
    send(conn, run)
    send(conn, second, subject="kept")
    done = take_delivery(conn, mailbox_of(run), 1, **CLOCK)["delivery"]
    live = get_or_create_delivery(conn, mailbox_of(second), 1, **CLOCK)["delivery"]
    use_run(conn, second["id"], "coord", clock=lambda: 30)
    assert get_delivery(conn, done["id"])["status"] == "acknowledged"
    assert get_delivery(conn, live["id"])["status"] == "outstanding"


def test_fence_deliveries_only_touches_the_run_mailbox(conn, run):
    task = create_task(conn, run["id"], "work", clock=lambda: 10)
    dispatch = create_dispatch(conn, task["id"], "w1", creator_session_id="coord", depth=1, **CLOCK)
    box = f"dispatch:{dispatch['id']}"
    send(conn, run)
    send(conn, run, to=box)
    run_delivery = get_or_create_delivery(conn, mailbox_of(run), 1, **CLOCK)["delivery"]
    worker_delivery = get_or_create_delivery(conn, box, dispatch["consumer_generation"], **CLOCK)["delivery"]
    assert fence_deliveries(conn, run["id"]) == 1
    assert get_delivery(conn, run_delivery["id"])["status"] == "fenced"
    assert get_delivery(conn, worker_delivery["id"])["status"] == "outstanding"
    assert fence_deliveries(conn, run["id"]) == 0


def test_questions_of_a_run_left_without_a_reader_stay_pending_and_answerable(conn, run):
    second = create_run(conn, "other", "coord", clock=lambda: 20)
    task = create_task(conn, run["id"], "work", clock=lambda: 10)
    dispatch = create_dispatch(conn, task["id"], "w1", creator_session_id="coord", depth=1, **CLOCK)
    asked = create_question(conn, run["id"], dispatch["id"], "w1", "which?", None, clock=lambda: 1)
    message_id = asked["question"]["message_id"]

    use_run(conn, second["id"], "coord", clock=lambda: 30)

    # Dropped as a take, never closed: nothing was read and the worker still waits for an answer.
    assert get_question(conn, message_id)["status"] == "pending"
    assert get_message(conn, message_id)["read"] == 0
    assert [m["id"] for m in peek(conn, mailbox_of(run))] == [message_id]


# --- chat sends ---------------------------------------------------------------------------------------


def test_chat_send_operation_is_idempotent(conn, run):
    message = send(conn, run)
    first = queue_chat_send(conn, mailbox_of(run), message["id"], "coord")
    again = queue_chat_send(conn, mailbox_of(run), message["id"], "coord")
    assert first == again and first.startswith("op_")
    assert queue_chat_send(conn, mailbox_of(run), message["id"], "other") != first
    rows = conn.execute("SELECT * FROM orch_chat_sends WHERE operation_id = ?", (first,)).fetchall()
    assert len(rows) == 1 and rows[0]["state"] == "queued" and rows[0]["session_id"] == "coord"
    # A send already offered is not pushed back to `queued` by a repeat.
    mark_chat_send(conn, first, "offered")
    queue_chat_send(conn, mailbox_of(run), message["id"], "coord")
    assert conn.execute("SELECT state FROM orch_chat_sends WHERE operation_id = ?", (first,)).fetchone()[0] == "offered"


def test_pending_chat_sends_lists_the_undelivered_ones_of_a_session_in_mail_order(conn, run):
    one, two, three = (send(conn, run, subject=s) for s in "abc")
    ops = {}
    for message in (two, one, three):
        ops[message["id"]] = queue_chat_send(conn, mailbox_of(run), message["id"], "coord")
    queue_chat_send(conn, mailbox_of(run), send(conn, run)["id"], "other")
    mark_chat_send(conn, ops[two["id"]], "offered")
    mark_chat_send(conn, ops[three["id"]], "delivered")
    pending = pending_chat_sends(conn, "coord")
    assert [(p["message_id"], p["state"]) for p in pending] == [
        (one["id"], "queued"), (two["id"], "offered"),
    ]
    assert pending[0]["operation_id"] == ops[one["id"]] and pending[0]["mailbox"] == mailbox_of(run)
    assert pending_chat_sends(conn, "w1") == []


def test_mark_chat_send_follows_the_flow_and_refuses_unknown_things(conn, run):
    message = send(conn, run)
    operation = queue_chat_send(conn, mailbox_of(run), message["id"], "coord")
    assert mark_chat_send(conn, operation, "offered")["state"] == "offered"
    assert mark_chat_send(conn, operation, "queued")["state"] == "queued"  # nothing reached the chat
    mark_chat_send(conn, operation, "delivered")
    assert mark_chat_send(conn, operation, "delivered")["state"] == "delivered"
    assert code_of(lambda: mark_chat_send(conn, operation, "queued")) == "lifecycle_conflict"
    assert code_of(lambda: mark_chat_send(conn, operation, "retracted")) == "lifecycle_conflict"
    assert code_of(lambda: mark_chat_send(conn, operation, "sideways")) == "invalid_argument"
    assert code_of(lambda: mark_chat_send(conn, "op_nope", "offered")) == "invalid_argument"


def test_retract_marks_offered_cards_retracted(conn, run):
    queued, offered, delivered, untouched = (send(conn, run, subject=s) for s in "abcd")
    ops = {
        m["id"]: queue_chat_send(conn, mailbox_of(run), m["id"], "coord")
        for m in (queued, offered, delivered, untouched)
    }
    mark_chat_send(conn, ops[offered["id"]], "offered")
    mark_chat_send(conn, ops[delivered["id"]], "delivered")

    retracted = retract_for_messages(conn, [queued["id"], offered["id"], delivered["id"], "msg_nope"])

    assert sorted(r["operation_id"] for r in retracted) == sorted([ops[queued["id"]], ops[offered["id"]]])
    states = {r["message_id"]: r["state"] for r in conn.execute("SELECT * FROM orch_chat_sends")}
    assert states == {
        queued["id"]: "retracted",
        offered["id"]: "retracted",
        delivered["id"]: "delivered",
        untouched["id"]: "queued",
    }
    assert retract_for_messages(conn, []) == []
    assert retract_for_messages(conn, [queued["id"]]) == []


def test_a_worker_mailbox_is_only_readable_while_its_dispatch_is_active(conn, run):
    task = create_task(conn, run["id"], "work", clock=lambda: 10)
    dispatch = create_dispatch(conn, task["id"], "w1", creator_session_id="coord", depth=1, **CLOCK)
    create_worker(conn, dispatch["id"])
    box = f"dispatch:{dispatch['id']}"
    generation = dispatch["consumer_generation"]
    mail = send(conn, run, to=box)
    # The Run the reader names must be the Dispatch's own.
    elsewhere = create_run(conn, "elsewhere", "other", clock=lambda: 20)
    assert code_of(
        lambda: take_delivery(conn, box, generation, run_id=elsewhere["id"])
    ) == "consumer_fenced"
    assert code_of(
        lambda: acknowledge_delivery(conn, "delivery_x", box, generation, run_id=elsewhere["id"])
    ) == "consumer_fenced"
    outstanding = get_or_create_delivery(conn, box, generation, run_id=run["id"], **CLOCK)
    assert [m["id"] for m in outstanding["messages"]] == [mail["id"]]

    # Once the worker reported, its mailbox is closed to it and the unread mail stays for a follow-up.
    settle_worker_report(
        conn, task_id=task["id"], dispatch_id=dispatch["id"], sender_session_id="w1",
        outcome="succeeded", body="done", **CLOCK,
    )
    assert code_of(lambda: take_delivery(conn, box, generation, **CLOCK)) == "consumer_fenced"
    assert code_of(lambda: get_or_create_delivery(conn, box, generation)) == "consumer_fenced"
    assert get_message(conn, mail["id"])["read"] == 0
    assert code_of(lambda: take_delivery(conn, "dispatch:ctx_nope", 1)) == "consumer_fenced"
