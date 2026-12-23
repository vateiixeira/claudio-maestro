"""What the person sees of the orchestration: the dock of a coordinator and the strip of a worker."""

import json
from contextlib import closing
from types import SimpleNamespace

import pytest

from claudio_maestro import db
from claudio_maestro.orchestration import (
    OrchestrationService,
    OrchestrationSettings,
    dock,
)
from claudio_maestro.orchestration.errors import OrchestrationError
from orchestration.helpers import (
    insert_dispatch,
    insert_run,
    insert_session,
    insert_task,
    insert_worker,
)

pytestmark = pytest.mark.anyio

COORD = "11111111-1111-4111-8111-111111111111"
WORKER_A = "22222222-2222-4222-8222-222222222222"
WORKER_B = "33333333-3333-4333-8333-333333333333"
NOW = 100_000
HOUR = 3600


@pytest.fixture
def service(tmp_path):
    path = tmp_path / "maestro.db"
    db.init_db(path)
    with closing(db.connect(path)) as conn, conn:
        for session_id in (COORD, WORKER_A, WORKER_B):
            insert_session(conn, session_id)
        insert_run(conn, "run_a", coordinator_session_id=COORD)
    return OrchestrationService(path, SimpleNamespace(), OrchestrationSettings, clock=lambda: NOW)


def conn_of(service):
    return closing(db.connect(service.db_path))


MISSING = object()


def add_worker(
    service, n, *, status="dispatched", worker="ready", session=WORKER_A, run="run_a",
    ready_at=MISSING, **columns,
):
    """A Task with one Dispatch and its worker. The worker got ready (`ready_at`, by default the
    time of the Dispatch) unless the Dispatch is still `pending` or `ready_at=None`."""
    if ready_at is MISSING:
        ready_at = columns.get("dispatched_at", 1) if status in ("dispatched", "completed") else None
    with conn_of(service) as conn, conn:
        insert_task(conn, f"task_{n}", run, "dispatched", task_title=f"Tarefa {n}")
        insert_dispatch(
            conn, f"ctx_{n}", run, f"task_{n}", status, assignee_session_id=session, **columns
        )
        if worker:
            insert_worker(conn, f"ctx_{n}", worker)
            conn.execute("UPDATE orch_workers SET ready_at = ? WHERE dispatch_id = ?", (ready_at, f"ctx_{n}"))


def add_failure(service, n, ago, **columns):
    add_worker(
        service, n, status="failed", worker="failed", session=None,
        completed_at=NOW - ago, last_failure="falhou", **columns,
    )


def add_approval(service, approval_id, dispatch_id, *, state="open", outcome=None, created=NOW - 50, closed=None):
    summary = {"title": "Permitir Bash", "tool": "Bash", "detail": "ls -la", "reason": "listar"}
    with conn_of(service) as conn, conn:
        conn.execute(
            "INSERT INTO orch_approvals (approval_id, dispatch_id, state, summary, outcome, created_at, closed_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (approval_id, dispatch_id, state, json.dumps(summary),
             json.dumps(outcome) if outcome else None, created, closed),
        )


async def view(service, session_id=COORD):
    return await service.read(lambda unit: dock.coordinator_view(unit, session_id))


# --- Rows ------------------------------------------------------------------------------------------------


async def test_row_shape_of_a_working_worker(service):
    add_worker(service, 1, progress_note="lendo", progress_updated_at=NOW - 30, dispatched_at=NOW - 90)
    with conn_of(service) as conn, conn:
        conn.execute("UPDATE orch_workers SET presence = 'working' WHERE dispatch_id = 'ctx_1'")
        conn.execute("UPDATE sessions SET provider = 'codex' WHERE session_id = ?", (WORKER_A,))

    result = await view(service)

    assert result["rows"] == [{
        "dispatchId": "ctx_1", "taskId": "task_1", "title": "Tarefa 1", "dispatchStatus": "dispatched",
        "workerState": "ready", "presence": "working", "sessionId": WORKER_A, "agent": "codex",
        "progressNote": "lendo", "progressUpdatedAt": NOW - 30, "dispatchedAt": NOW - 90, "questionOpen": False,
        "approvalsOpen": 0, "failedAt": None, "lastFailure": None,
    }]
    assert result["approvals"] == []
    assert [entry["kind"] for entry in result["timeline"]] == ["start"]


async def test_a_row_is_dated_by_its_dispatch_not_by_the_conversation(service):
    # A follow-up reuses the worker conversation: the new Dispatch is recent, the conversation is not.
    add_worker(service, 1, status="pending", worker="starting", dispatched_at=NOW - 20, created_at=NOW - 25)
    # A Dispatch without `dispatched_at` falls back to its creation.
    add_worker(service, 2, session=WORKER_B, created_at=NOW - 70)

    rows = (await view(service))["rows"]

    assert [(row["dispatchId"], row["dispatchedAt"]) for row in rows] == [("ctx_1", NOW - 20), ("ctx_2", NOW - 70)]


async def test_dock_rows_window(service):
    add_worker(service, 1)
    add_worker(service, 2, status="pending", worker="starting", session=WORKER_B)
    add_failure(service, 3, ago=5 * HOUR)  # too old
    for n, ago in zip(range(4, 9), (50, 40, 30, 20, 10), strict=True):  # five fresh failures
        add_failure(service, n, ago=ago)

    rows = (await view(service))["rows"]

    # The two live ones first, then the four newest failures (newest first); the old one is out.
    assert [row["dispatchId"] for row in rows] == ["ctx_1", "ctx_2", "ctx_8", "ctx_7", "ctx_6", "ctx_5"]
    failed = rows[2]
    assert failed["dispatchStatus"] == "failed" and failed["workerState"] == "failed"
    assert failed["failedAt"] == NOW - 10 and failed["lastFailure"] == "falhou"


async def test_cleared_failure_leaves_dock(service):
    add_failure(service, 1, ago=60)
    add_failure(service, 2, ago=30)

    assert await service.run(lambda unit: dock.clear_failure(unit, "ctx_1")) == {"cleared": True}

    assert [row["dispatchId"] for row in (await view(service))["rows"]] == ["ctx_2"]
    with conn_of(service) as conn:
        assert conn.execute("SELECT dock_cleared_at FROM orch_dispatches WHERE id = 'ctx_1'").fetchone()[0] == NOW


async def test_clearing_everything_counts_what_was_on_the_dock(service):
    add_failure(service, 1, ago=60)
    add_failure(service, 2, ago=30)
    add_failure(service, 3, ago=6 * HOUR)  # never shown, never counted
    add_worker(service, 4)

    assert await service.run(lambda unit: dock.clear_failures(unit, COORD)) == {"cleared": 2}
    assert [row["dispatchId"] for row in (await view(service))["rows"]] == ["ctx_4"]
    assert await service.run(lambda unit: dock.clear_failures(unit, COORD)) == {"cleared": 0}


async def test_only_a_failure_can_be_cleared(service):
    add_worker(service, 1)
    with pytest.raises(OrchestrationError) as caught:
        await service.run(lambda unit: dock.clear_failure(unit, "ctx_1"))
    assert caught.value.code == "dispatch_not_failed"
    with pytest.raises(OrchestrationError) as missing:
        await service.run(lambda unit: dock.clear_failure(unit, "ctx_nada"))
    assert missing.value.code == "dispatch_not_found"


async def test_rows_of_retired_runs_and_other_coordinators_stay_out(service):
    with conn_of(service) as conn, conn:
        insert_run(conn, "run_old", coordinator_session_id=COORD, retired_at=5)
        insert_run(conn, "run_other", coordinator_session_id=WORKER_B)
    add_worker(service, 1, run="run_old")
    add_worker(service, 2, run="run_other", session=WORKER_A)
    add_worker(service, 3)

    assert [row["dispatchId"] for row in (await view(service))["rows"]] == ["ctx_3"]


async def test_open_question_and_approvals_are_counted(service):
    add_worker(service, 1)
    with conn_of(service) as conn, conn:
        insert_message_row(conn)
        conn.execute(
            "INSERT INTO orch_questions (message_id, run_id, dispatch_id, status, created_at)"
            " VALUES ('msg_q', 'run_a', 'ctx_1', 'pending', 1)"
        )
    add_approval(service, "req_1", "ctx_1")
    add_approval(service, "req_2", "ctx_1")
    add_approval(service, "req_3", "ctx_1", state="answered", outcome={"decision": "allow", "by": "person"}, closed=NOW)

    row = (await view(service))["rows"][0]

    assert row["questionOpen"] is True and row["approvalsOpen"] == 2


def insert_message_row(conn):
    from orchestration.helpers import insert_message

    insert_message(conn, "msg_q", type="question")


# --- Approvals --------------------------------------------------------------------------------------------


async def test_open_approvals(service):
    add_worker(service, 1)
    add_approval(service, "req_1", "ctx_1", created=NOW - 20)
    add_approval(service, "req_0", "ctx_1", created=NOW - 40)
    add_approval(service, "req_x", "ctx_1", state="closed", outcome={"decision": None, "by": "worker_ended"}, closed=NOW)

    approvals = (await view(service))["approvals"]

    assert approvals == [
        {
            "approvalId": approval_id, "dispatchId": "ctx_1", "title": "Permitir Bash", "detail": "ls -la",
            "reason": "listar", "tool": "Bash", "taskTitle": "Tarefa 1", "workerSessionId": WORKER_A,
            "createdAt": created,
        }
        for approval_id, created in (("req_0", NOW - 40), ("req_1", NOW - 20))
    ]


# --- Timeline ---------------------------------------------------------------------------------------------


async def test_timeline_has_starts_and_closed_approvals_oldest_first(service):
    add_worker(service, 1, dispatched_at=NOW - 500)
    add_worker(service, 2, session=WORKER_B, dispatched_at=NOW - 300, follow_up_of_dispatch_id="ctx_1")
    add_worker(service, 3, status="pending", worker="starting", dispatched_at=NOW - 10)  # not ready yet
    add_worker(service, 4, status="failed", worker="failed", dispatched_at=NOW - 200)  # never got ready
    add_worker(service, 5, status="failed", worker="stopped", dispatched_at=NOW - 190)  # stopped starting
    add_worker(service, 6, status="failed", worker="abandoned", dispatched_at=NOW - 180)  # abandoned starting
    add_worker(
        service, 7, status="failed", worker="failed", dispatched_at=NOW - 600, ready_at=NOW - 100
    )  # it worked, then died: it did start
    add_approval(
        service, "req_1", "ctx_1",
        state="answered", outcome={"decision": "deny", "by": "coordinator", "reason": "perigoso"},
        closed=NOW - 400,
    )
    add_approval(service, "req_2", "ctx_1")  # still open: not an entry

    timeline = (await view(service))["timeline"]

    assert timeline == [
        {"kind": "start", "at": NOW - 500, "dispatchId": "ctx_1", "title": "Tarefa 1",
         "workerSessionId": WORKER_A, "followUp": False},
        {"kind": "approval", "at": NOW - 400, "approvalId": "req_1", "title": "Permitir Bash",
         "taskTitle": "Tarefa 1", "decision": "deny", "by": "coordinator", "reason": "perigoso"},
        {"kind": "start", "at": NOW - 300, "dispatchId": "ctx_2", "title": "Tarefa 2",
         "workerSessionId": WORKER_B, "followUp": True},
        {"kind": "start", "at": NOW - 100, "dispatchId": "ctx_7", "title": "Tarefa 7",
         "workerSessionId": WORKER_A, "followUp": False},
    ]


async def test_the_start_card_is_dated_by_when_the_worker_got_ready(service):
    add_worker(service, 1, dispatched_at=NOW - 500, ready_at=NOW - 480)

    [entry] = (await view(service))["timeline"]

    assert entry["at"] == NOW - 480


async def test_a_worker_that_got_ready_is_marked_by_the_store(service):
    from claudio_maestro.orchestration.store.workers import mark_worker_ready

    add_worker(service, 1, status="pending", worker="starting")
    assert (await view(service))["timeline"] == []

    def ready(unit):
        mark_worker_ready(unit.conn, "ctx_1", clock=lambda: NOW - 7)

    await service.run(ready)

    assert [(e["kind"], e["at"]) for e in (await view(service))["timeline"]] == [("start", NOW - 7)]


async def test_timeline_keeps_the_newest_200(service):
    for n in range(210):
        add_worker(service, n, session=None, dispatched_at=1000 + n)

    timeline = (await view(service))["timeline"]

    assert len(timeline) == 200
    assert [entry["at"] for entry in timeline] == list(range(1010, 1210))


# --- The strip of a worker ----------------------------------------------------------------------------------


async def test_worker_view(service):
    add_worker(service, 1)
    with conn_of(service) as conn, conn:
        conn.execute(
            "UPDATE orch_workers SET release_state = 'armed', auto_release_at = ? WHERE dispatch_id = 'ctx_1'",
            (NOW + 100,),
        )
        conn.execute("UPDATE sessions SET title = 'Coordenador' WHERE session_id = ?", (COORD,))

    result = await service.read(lambda unit: dock.worker_view(unit, WORKER_A))

    assert result == {
        "dispatchId": "ctx_1", "status": "dispatched", "coordinatorSessionId": COORD,
        "coordinatorTitle": "Coordenador", "releaseState": "armed", "autoReleaseAt": NOW + 100,
        "keptOpenBy": None, "autoReleaseEnabled": True,
    }


async def test_worker_view_of_something_that_is_no_worker(service):
    add_worker(service, 1)
    assert await service.read(lambda unit: dock.worker_view(unit, COORD)) is None
    assert await service.read(lambda unit: dock.worker_view(unit, WORKER_B)) is None


async def test_worker_view_without_its_coordinator(service):
    add_worker(service, 1)
    with conn_of(service) as conn, conn:
        conn.execute("UPDATE orch_runs SET coordinator_session_id = NULL")

    result = await service.read(lambda unit: dock.worker_view(unit, WORKER_A))

    assert result["coordinatorSessionId"] is None and result["coordinatorTitle"] is None


async def test_worker_view_tells_whether_closing_is_on(tmp_path):
    path = tmp_path / "maestro.db"
    db.init_db(path)
    service = OrchestrationService(
        path, SimpleNamespace(), lambda: OrchestrationSettings(worker_auto_release=False)
    )
    with closing(db.connect(path)) as conn, conn:
        insert_session(conn, WORKER_A)
        insert_run(conn, "run_a")
        insert_task(conn, "task_1", "run_a")
        insert_dispatch(conn, "ctx_1", "run_a", "task_1", "dispatched", assignee_session_id=WORKER_A)
        insert_worker(conn, "ctx_1", "ready")

    result = await service.read(lambda unit: dock.worker_view(unit, WORKER_A))

    assert result["autoReleaseEnabled"] is False


async def test_the_newest_dispatch_of_a_session_is_the_one_shown(service):
    add_worker(service, 1, status="completed", worker="succeeded")
    add_worker(service, 2)

    assert (await service.read(lambda unit: dock.worker_view(unit, WORKER_A)))["dispatchId"] == "ctx_2"


# --- What leaves the dock ------------------------------------------------------------------------------------


async def test_a_stopped_worker_leaves_the_dock_and_an_abandoned_one_stays(service):
    add_worker(service, 1, status="failed", worker="stopped", completed_at=NOW - 10, last_failure="stopped")
    add_worker(service, 2, status="failed", worker="abandoned", completed_at=NOW - 20, last_failure="abandoned")

    rows = (await view(service))["rows"]

    assert [(row["dispatchId"], row["workerState"]) for row in rows] == [("ctx_2", "abandoned")]
    assert await service.run(lambda unit: dock.clear_failures(unit, COORD)) == {"cleared": 1}


async def test_a_failure_of_a_task_tried_again_leaves_the_dock(service):
    add_failure(service, 1, ago=60)
    with conn_of(service) as conn, conn:
        insert_dispatch(conn, "ctx_9", "run_a", "task_1", "dispatched", assignee_session_id=WORKER_B)
        insert_worker(conn, "ctx_9", "ready")

    assert [row["dispatchId"] for row in (await view(service))["rows"]] == ["ctx_9"]
    assert await service.run(lambda unit: dock.clear_failures(unit, COORD)) == {"cleared": 0}


async def test_a_failure_of_a_completed_task_leaves_the_dock(service):
    add_failure(service, 1, ago=60)
    add_failure(service, 2, ago=30)
    with conn_of(service) as conn, conn:
        conn.execute("UPDATE orch_tasks SET status = 'completed' WHERE id = 'task_1'")

    assert [row["dispatchId"] for row in (await view(service))["rows"]] == ["ctx_2"]
    assert await service.run(lambda unit: dock.clear_failures(unit, COORD)) == {"cleared": 1}


# --- The Home Chat of a bot shows what the helpers of its rounds ask -------------------------------------

HOME = "44444444-4444-4444-8444-444444444444"
ROUND = "55555555-5555-4555-8555-555555555555"
SIDE = "66666666-6666-4666-8666-666666666666"
OTHER_HOME = "77777777-7777-4777-8777-777777777777"
OTHER_ROUND = "88888888-8888-4888-8888-888888888888"


def add_bot(conn, bot_id, project_id, home, *, rounds=(), others=()):
    """A bot with its Home Chat, the conversations runs of its automations opened and other chats."""
    conn.execute(
        "INSERT INTO projects (id, name, path, color, position, created_at, kind)"
        " VALUES (?, ?, ?, '#fff', 0, 0, 'bot')",
        (project_id, bot_id, f"/tmp/{bot_id}"),
    )
    conn.execute(
        "INSERT INTO bots (id, name, name_key, folder, project_id, mascot, color, notifications,"
        " chat_session_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'B1', '#fff', '{}', ?, 0, 0)",
        (bot_id, bot_id, bot_id, bot_id, project_id, home),
    )
    for session_id in (home, *rounds, *others):
        conn.execute(
            "INSERT INTO sessions (session_id, project_id, cwd, title, created_at, last_activity_at,"
            " automation_run_id) VALUES (?, ?, ?, 'S', 0, 100, ?)",
            (session_id, project_id, f"/tmp/{bot_id}", f"run-{session_id}" if session_id in rounds else None),
        )


def add_helper(service, n, coordinator, *, created=NOW - 50, **run_columns):
    """A Run `coordinator` coordinates, with one helper waiting on the permission `req_{n}`."""
    with conn_of(service) as conn, conn:
        insert_run(conn, f"run_{n}", coordinator_session_id=coordinator, **run_columns)
    add_worker(service, n, run=f"run_{n}")
    add_approval(service, f"req_{n}", f"ctx_{n}", created=created)


async def approvals_of(service, session_id):
    return [entry["approvalId"] for entry in (await view(service, session_id))["approvals"]]


@pytest.fixture
def bots(service):
    with conn_of(service) as conn, conn:
        add_bot(conn, "bot_a", 2, HOME, rounds=(ROUND,), others=(SIDE,))
        add_bot(conn, "bot_b", 3, OTHER_HOME, rounds=(OTHER_ROUND,))
    return service


async def test_the_home_chat_shows_the_approvals_of_the_helpers_of_its_rounds(bots):
    add_helper(bots, 1, ROUND)

    home = await view(bots, HOME)

    assert home["approvals"] == (await view(bots, ROUND))["approvals"]
    [approval] = home["approvals"]
    assert (approval["approvalId"], approval["taskTitle"], approval["workerSessionId"]) == (
        "req_1", "Tarefa 1", WORKER_A,
    )
    # The helpers and the history of the round stay with the round.
    assert home["rows"] == [] and home["timeline"] == []
    assert [row["approvalsOpen"] for row in (await view(bots, ROUND))["rows"]] == [1]


async def test_the_home_chat_adds_them_to_its_own_oldest_first(bots):
    add_helper(bots, 1, ROUND, created=NOW - 10)
    add_helper(bots, 2, HOME, created=NOW - 20)
    add_helper(bots, 3, ROUND, created=NOW - 30)

    assert await approvals_of(bots, HOME) == ["req_3", "req_2", "req_1"]
    assert await approvals_of(bots, ROUND) == ["req_3", "req_1"]
    assert [row["dispatchId"] for row in (await view(bots, HOME))["rows"]] == ["ctx_2"]


async def test_the_home_chat_takes_only_the_open_requests_of_live_runs_of_its_own_rounds(bots):
    add_helper(bots, 1, OTHER_ROUND)  # the round of another bot
    add_helper(bots, 2, SIDE)  # a side chat of this bot
    add_helper(bots, 3, COORD)  # a conversation that is no bot's
    add_helper(bots, 4, ROUND, retired_at=5)
    add_helper(bots, 5, ROUND)
    with conn_of(bots) as conn, conn:
        conn.execute("UPDATE orch_approvals SET state = 'answered' WHERE approval_id = 'req_5'")

    assert await approvals_of(bots, HOME) == []
    assert await approvals_of(bots, OTHER_HOME) == ["req_1"]


async def test_only_the_home_chat_of_the_bot_gets_them(bots):
    add_helper(bots, 1, ROUND)

    assert await approvals_of(bots, SIDE) == []
    with conn_of(bots) as conn, conn:  # a new Home Chat took the place of this one
        conn.execute("UPDATE bots SET chat_session_id = ? WHERE id = 'bot_a'", (SIDE,))
    assert await approvals_of(bots, HOME) == []
    assert await approvals_of(bots, SIDE) == ["req_1"]


async def test_a_project_automation_run_reaches_no_home_chat(bots):
    with conn_of(bots) as conn, conn:
        conn.execute("UPDATE sessions SET automation_run_id = 'run-p' WHERE session_id = ?", (COORD,))
    add_helper(bots, 1, COORD)

    assert await approvals_of(bots, HOME) == [] and await approvals_of(bots, OTHER_HOME) == []
    assert await approvals_of(bots, COORD) == ["req_1"]
