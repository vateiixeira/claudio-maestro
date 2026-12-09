"""Questions a worker asks its coordinator (`ask`), and the answers (`reply`)."""

import json
import sqlite3
import time
from collections.abc import Callable

from claudio_maestro.orchestration import texts
from claudio_maestro.orchestration.errors import OrchestrationError
from claudio_maestro.orchestration.ids import new_id
from claudio_maestro.orchestration.store.messages import retract_for_messages
from claudio_maestro.orchestration.store.runs import get_run

Clock = Callable[[], float]


def get_question(conn: sqlite3.Connection, message_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM orch_questions WHERE message_id = ?", (message_id,)).fetchone()
    return dict(row) if row else None


def create_question(
    conn: sqlite3.Connection,
    run_id: str,
    dispatch_id: str,
    asker_session_id: str | None,
    question: str,
    options: list[str] | None,
    *,
    to: str | None = None,
    clock: Clock = time.time,
) -> dict:
    """Write the `question` message (from the Dispatch to `to`) and its thread.

    `to` is the report mailbox of the Dispatch: the Run (`run:<id>`, the default) or, for a
    worker that was started by another worker, the Dispatch of that creator.
    The Dispatch must be in the Run, but may be finished already: a worker keeps talking to the
    coordinator after it reports. Returns `{"question": ..., "message": ...}`.
    """
    if get_run(conn, run_id) is None:
        raise OrchestrationError(
            "run_not_found", texts.RUN_NOT_FOUND.format(run_id=run_id), {"run_id": run_id}
        )
    dispatch = conn.execute(
        "SELECT id, task_id, run_id FROM orch_dispatches WHERE id = ?", (dispatch_id,)
    ).fetchone()
    if dispatch is None or dispatch["run_id"] != run_id:
        raise OrchestrationError(
            "dispatch_inactive",
            texts.DISPATCH_NOT_IN_RUN.format(dispatch_id=dispatch_id, run_id=run_id),
            {"dispatch_id": dispatch_id, "run_id": run_id},
        )
    now = int(clock())
    message_id = new_id("msg")
    payload = {
        "taskId": dispatch["task_id"],
        "dispatchId": dispatch_id,
        "question": question,
        "options": options or [],
    }
    conn.execute(
        "INSERT INTO orch_messages (id, run_id, from_address, to_address, subject, body, type,"
        " thread_id, payload, created_at) VALUES (?, ?, ?, ?, 'Question', ?, 'question', ?, ?, ?)",
        (
            message_id,
            run_id,
            f"dispatch:{dispatch_id}",
            to or f"run:{run_id}",
            question,
            message_id,
            json.dumps(payload),
            now,
        ),
    )
    conn.execute(
        "INSERT INTO orch_questions (message_id, run_id, dispatch_id, asker_session_id, created_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (message_id, run_id, dispatch_id, asker_session_id, now),
    )
    return {"question": get_question(conn, message_id), "message": _message(conn, message_id)}


def answer_question(
    conn: sqlite3.Connection,
    run_id: str,
    message_id: str,
    body: str,
    by_generation: int,
    *,
    answerer_dispatch_id: str | None = None,
    clock: Clock = time.time,
) -> dict:
    """Answer a pending question with `body`, as the current consumer of Run `run_id`.

    `run_id` is the Run of whoever answers (already resolved). A question of another Run, or
    one addressed to someone else, is `question_not_found`; only then is `by_generation` checked
    against the Run.

    A worker answering the question of its own helper passes `answerer_dispatch_id`: the question
    must be addressed to `dispatch:<id>`, `by_generation` is that Dispatch's, and the reply
    comes from it instead of the Run.

    A second answer with the same text is a duplicate and returns the first reply; with another
    text it is `answer_conflict`. Returns `{"question", "message", "duplicate"}`.
    """
    question = get_question(conn, message_id)
    if question is None or question["run_id"] != run_id:
        raise OrchestrationError(
            "question_not_found",
            texts.QUESTION_NOT_IN_RUN.format(message_id=message_id, run_id=run_id),
            {"message_id": message_id, "run_id": run_id},
        )
    destination = f"dispatch:{answerer_dispatch_id}" if answerer_dispatch_id else f"run:{run_id}"
    if _message(conn, message_id)["to_address"] != destination:
        raise OrchestrationError(
            "question_not_found",
            texts.QUESTION_NOT_ADDRESSED.format(message_id=message_id, destination=destination),
            {"message_id": message_id, "run_id": run_id},
        )
    if answerer_dispatch_id:
        row = conn.execute(
            "SELECT consumer_generation FROM orch_dispatches WHERE id = ?"
            " AND status IN ('pending', 'dispatched')",
            (answerer_dispatch_id,),
        ).fetchone()
    else:
        row = get_run(conn, run_id)
    if row is None or row["consumer_generation"] != by_generation:
        raise OrchestrationError(
            "consumer_fenced",
            texts.MAILBOX_FENCED.format(mailbox=destination),
            {"run_id": run_id},
        )
    if question["status"] == "closed":
        raise OrchestrationError(
            "dispatch_inactive",
            texts.QUESTION_CLOSED.format(message_id=message_id),
            {"message_id": message_id},
        )
    conn.execute("UPDATE orch_messages SET read = 1 WHERE id = ?", (message_id,))
    # Answering reads the question, so the card still waiting for the chat is obsolete.
    retract_for_messages(conn, [message_id])
    if question["status"] == "answered":
        if question["answer_body"] != body or not question["answer_message_id"]:
            raise OrchestrationError(
                "answer_conflict",
                texts.QUESTION_ANSWER_CONFLICT.format(message_id=message_id),
                {"message_id": message_id},
            )
        return {
            "question": question,
            "message": _message(conn, question["answer_message_id"]),
            "duplicate": True,
        }
    now = int(clock())
    reply_id = new_id("msg")
    conn.execute(
        "INSERT INTO orch_messages (id, run_id, from_address, to_address, subject, body, type,"
        " thread_id, reply_to, created_at) VALUES (?, ?, ?, ?, 'Re: Question', ?, 'status', ?, ?, ?)",
        (
            reply_id,
            run_id,
            destination,
            f"dispatch:{question['dispatch_id']}",
            body,
            message_id,
            message_id,
            now,
        ),
    )
    conn.execute(
        "UPDATE orch_questions SET status = 'answered', answer_message_id = ?, answer_body = ?,"
        " answered_at = ? WHERE message_id = ? AND status = 'pending'",
        (reply_id, body, now, message_id),
    )
    return {
        "question": get_question(conn, message_id),
        "message": _message(conn, reply_id),
        "duplicate": False,
    }


def close_questions_for_dispatch(
    conn: sqlite3.Connection, dispatch_id: str, *, clock: Clock = time.time
) -> int:
    """Close the pending questions of a Dispatch that is settling; return how many."""
    closed = conn.execute(
        "UPDATE orch_questions SET status = 'closed', closed_at = ?"
        " WHERE dispatch_id = ? AND status = 'pending'",
        (int(clock()), dispatch_id),
    )
    return closed.rowcount


def _message(conn: sqlite3.Connection, message_id: str) -> dict:
    row = conn.execute("SELECT * FROM orch_messages WHERE id = ?", (message_id,)).fetchone()
    return dict(row)
