"""What the person sees of the orchestration: the dock of a coordinator conversation (its workers, the
permission requests waiting for the person and the entries of its timeline) and the strip of a worker.

Everything here reads and writes inside the transaction (or the reading) that `OrchestrationService`
gives it; the HTTP routes of `api/orchestration.py` are the only callers.
"""

import json
import sqlite3
from typing import TYPE_CHECKING

from claudio_maestro.orchestration import texts
from claudio_maestro.orchestration.errors import OrchestrationError
from claudio_maestro.orchestration.store.dispatches import require_dispatch

if TYPE_CHECKING:
    from claudio_maestro.orchestration import Unit

# A failure stays on the dock this long, until the person clears it (at most `FAILURES_SHOWN`).
FAILURE_WINDOW_SECONDS = 4 * 3600
FAILURES_SHOWN = 4
TIMELINE_MAX = 200
FAILED_STATUSES = ("failed", "circuit_broken")

DISPATCH_NOT_FAILED = "O Dispatch {dispatch_id} não falhou; só as falhas saem da lista."

# The Runs a conversation coordinates and that still count (the dock and the open approvals).
_LIVE_RUNS = "SELECT id FROM orch_runs WHERE coordinator_session_id = ? AND retired_at IS NULL"
# Whether the Run `r` is of a round of the bot whose Home Chat is `?`: its coordinator is a conversation a
# run of an automation of that bot opened (the same rule as `bots.chats.is_round`).
_RUN_OF_A_ROUND = """
    EXISTS (SELECT 1 FROM bots b JOIN sessions s ON s.project_id = b.project_id
            WHERE b.chat_session_id = ? AND s.session_id = r.coordinator_session_id
              AND s.automation_run_id IS NOT NULL)
"""
# A failure the dock shows (`?` 1: the coordinator, 2: the oldest time). As in Orca, a worker the
# person stopped leaves the dock like one that finished, and so does a failure whose Task was tried
# again (a newer Dispatch) or completed.
_DOCK_FAILURE = f"""
    d.run_id IN ({_LIVE_RUNS}) AND d.status IN ('failed', 'circuit_broken') AND d.dock_cleared_at IS NULL
    AND COALESCE(d.completed_at, d.created_at) >= ?
    AND NOT EXISTS (SELECT 1 FROM orch_workers sw WHERE sw.dispatch_id = d.id AND sw.state = 'stopped')
    AND NOT EXISTS (SELECT 1 FROM orch_dispatches later WHERE later.task_id = d.task_id AND later.rowid > d.rowid)
    AND NOT EXISTS (SELECT 1 FROM orch_tasks done WHERE done.id = d.task_id AND done.status = 'completed')
"""
_ROW_COLUMNS = """
    d.id AS dispatch_id, d.task_id, t.task_title, d.status AS dispatch_status, d.assignee_session_id,
    d.progress_note, d.progress_updated_at, d.completed_at, d.created_at, d.last_failure,
    COALESCE(d.dispatched_at, d.created_at) AS dispatched_at,
    w.state AS worker_state, w.presence, w.last_error, s.provider,
    EXISTS(SELECT 1 FROM orch_questions q WHERE q.dispatch_id = d.id AND q.status = 'pending') AS question_open,
    (SELECT COUNT(*) FROM orch_approvals a WHERE a.dispatch_id = d.id AND a.state = 'open') AS approvals_open
"""
_ROW_JOINS = """
    FROM orch_dispatches d
    JOIN orch_tasks t ON t.id = d.task_id
    LEFT JOIN orch_workers w ON w.dispatch_id = d.id
    LEFT JOIN sessions s ON s.session_id = d.assignee_session_id
"""


# --- The dock of a coordinator -----------------------------------------------------------------------


def coordinator_view(unit: "Unit", session_id: str) -> dict:
    """`{rows, approvals, timeline}` of the Runs `session_id` coordinates. The Home Chat of a bot also
    gets the `approvals` of the helpers of the bot's rounds (its owner follows only that chat);
    `rows` and `timeline` are its own."""
    return {
        "rows": _rows(unit, session_id),
        "approvals": _approvals(unit.conn, session_id),
        "timeline": _timeline(unit.conn, session_id),
    }


def _rows(unit: "Unit", session_id: str) -> list[dict]:
    live = unit.conn.execute(
        f"SELECT {_ROW_COLUMNS} {_ROW_JOINS}"
        f" WHERE d.run_id IN ({_LIVE_RUNS}) AND d.status IN ('pending', 'dispatched') ORDER BY d.rowid",
        (session_id,),
    ).fetchall()
    failures = unit.conn.execute(
        f"SELECT {_ROW_COLUMNS} {_ROW_JOINS}"
        f" WHERE {_DOCK_FAILURE}"
        " ORDER BY COALESCE(d.completed_at, d.created_at) DESC, d.rowid DESC LIMIT ?",
        (session_id, int(unit.clock()) - FAILURE_WINDOW_SECONDS, FAILURES_SHOWN),
    ).fetchall()
    return [_row(row) for row in (*live, *failures)]


def _row(row: sqlite3.Row) -> dict:
    failed = row["dispatch_status"] in FAILED_STATUSES
    return {
        "dispatchId": row["dispatch_id"],
        "taskId": row["task_id"],
        "title": row["task_title"],
        "dispatchStatus": row["dispatch_status"],
        "workerState": row["worker_state"],
        "presence": row["presence"],
        "sessionId": row["assignee_session_id"],
        "agent": row["provider"] or "claude",
        "progressNote": row["progress_note"],
        "progressUpdatedAt": row["progress_updated_at"],
        # When this Dispatch was made; a follow-up reuses the conversation, so its age says nothing about the start.
        "dispatchedAt": row["dispatched_at"],
        "questionOpen": bool(row["question_open"]),
        "approvalsOpen": row["approvals_open"],
        "failedAt": (row["completed_at"] if row["completed_at"] is not None else row["created_at"]) if failed else None,
        "lastFailure": (row["last_failure"] or row["last_error"]) if failed else None,
    }


def _approvals(conn: sqlite3.Connection, session_id: str) -> list[dict]:
    # One query from the open requests (`CROSS JOIN` keeps that order): a bot has hundreds of rounds.
    rows = conn.execute(
        "SELECT a.approval_id, a.dispatch_id, a.summary, a.created_at, d.assignee_session_id, t.task_title"
        " FROM orch_approvals a CROSS JOIN orch_dispatches d ON d.id = a.dispatch_id"
        " CROSS JOIN orch_runs r ON r.id = d.run_id"
        " JOIN orch_tasks t ON t.id = d.task_id"
        " WHERE a.state = 'open' AND r.retired_at IS NULL"
        f" AND (r.coordinator_session_id = ? OR {_RUN_OF_A_ROUND})"
        " ORDER BY a.created_at, a.rowid",
        (session_id, session_id),
    ).fetchall()
    result = []
    for row in rows:
        summary = _json(row["summary"])
        result.append({
            "approvalId": row["approval_id"],
            "dispatchId": row["dispatch_id"],
            "title": summary.get("title"),
            "detail": summary.get("detail"),
            "reason": summary.get("reason"),
            "tool": summary.get("tool"),
            "taskTitle": row["task_title"],
            "workerSessionId": row["assignee_session_id"],
            "createdAt": row["created_at"],
        })
    return result


def _timeline(conn: sqlite3.Connection, session_id: str) -> list[dict]:
    """Workers that became ready (`ready_at`) and approvals that closed, in the Runs the conversation coordinates
    (retired ones too: the entries belong to the conversation as it happened), oldest first."""
    runs = "SELECT id FROM orch_runs WHERE coordinator_session_id = ?"
    starts = conn.execute(
        "SELECT d.id, w.ready_at AS at, d.assignee_session_id,"
        " d.follow_up_of_dispatch_id, t.task_title, d.rowid AS position"
        " FROM orch_dispatches d JOIN orch_tasks t ON t.id = d.task_id"
        " JOIN orch_workers w ON w.dispatch_id = d.id"
        f" WHERE d.run_id IN ({runs}) AND w.ready_at IS NOT NULL",
        (session_id,),
    ).fetchall()
    closed = conn.execute(
        "SELECT a.approval_id, a.summary, a.outcome, a.closed_at AS at, t.task_title, a.rowid AS position"
        " FROM orch_approvals a JOIN orch_dispatches d ON d.id = a.dispatch_id"
        " JOIN orch_tasks t ON t.id = d.task_id"
        f" WHERE a.state IN ('answered', 'closed') AND a.closed_at IS NOT NULL AND d.run_id IN ({runs})",
        (session_id,),
    ).fetchall()
    entries: list[tuple[int, int, int, dict]] = []
    for row in starts:
        entries.append((row["at"], 0, row["position"], {
            "kind": "start", "at": row["at"], "dispatchId": row["id"], "title": row["task_title"],
            "workerSessionId": row["assignee_session_id"],
            "followUp": row["follow_up_of_dispatch_id"] is not None,
        }))
    for row in closed:
        outcome = _json(row["outcome"])
        entries.append((row["at"], 1, row["position"], {
            "kind": "approval", "at": row["at"], "approvalId": row["approval_id"],
            "title": _json(row["summary"]).get("title"), "taskTitle": row["task_title"],
            "decision": outcome.get("decision"), "by": outcome.get("by"), "reason": outcome.get("reason"),
        }))
    entries.sort(key=lambda entry: entry[:3])
    return [entry[3] for entry in entries[-TIMELINE_MAX:]]


def _json(text: str | None) -> dict:
    try:
        value = json.loads(text or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


# --- The strip of a worker -------------------------------------------------------------------------------


def worker_view(unit: "Unit", session_id: str) -> dict | None:
    """What the strip of a worker conversation shows (its newest Dispatch with a supervised worker),
    or None when the conversation is no worker."""
    row = unit.conn.execute(
        "SELECT d.id, d.status, r.coordinator_session_id, c.title AS coordinator_title,"
        " w.release_state, w.auto_release_at, w.retained_reason"
        " FROM orch_dispatches d JOIN orch_workers w ON w.dispatch_id = d.id"
        " JOIN orch_runs r ON r.id = d.run_id"
        " LEFT JOIN sessions c ON c.session_id = r.coordinator_session_id"
        " WHERE d.assignee_session_id = ? ORDER BY d.rowid DESC LIMIT 1",
        (session_id,),
    ).fetchone()
    if row is None:
        return None
    return {
        "dispatchId": row["id"],
        "status": row["status"],
        "coordinatorSessionId": row["coordinator_session_id"],
        "coordinatorTitle": row["coordinator_title"] if row["coordinator_session_id"] else None,
        "releaseState": row["release_state"],
        "autoReleaseAt": row["auto_release_at"],
        "keptOpenBy": row["retained_reason"],
        "autoReleaseEnabled": unit.settings.worker_auto_release,
    }


# --- Clearing failures ---------------------------------------------------------------------------------------


def clear_failure(unit: "Unit", dispatch_id: str) -> dict:
    """Take a failed Dispatch off the dock (it stays in the records)."""
    dispatch = require_dispatch(unit.conn, dispatch_id)
    if dispatch["status"] not in FAILED_STATUSES:
        raise OrchestrationError(
            "dispatch_not_failed", DISPATCH_NOT_FAILED.format(dispatch_id=dispatch_id),
            {"dispatch_id": dispatch_id},
        )
    unit.conn.execute(
        "UPDATE orch_dispatches SET dock_cleared_at = COALESCE(dock_cleared_at, ?) WHERE id = ?",
        (int(unit.clock()), dispatch_id),
    )
    return {"cleared": True}


def clear_failures(unit: "Unit", session_id: str) -> dict:
    """Take every failure the dock could show off it; the number that left."""
    changed = unit.conn.execute(
        f"UPDATE orch_dispatches AS d SET dock_cleared_at = ? WHERE {_DOCK_FAILURE}",
        (int(unit.clock()), session_id, int(unit.clock()) - FAILURE_WINDOW_SECONDS),
    ).rowcount
    return {"cleared": changed}


# --- Approvals -----------------------------------------------------------------------------------------------------


def dispatch_of_approval(conn: sqlite3.Connection, approval_id: str) -> str | None:
    """The Dispatch of a permission request by the id the person was shown: its current one, or one
    it had before a restart asked the same request again."""
    row = conn.execute("SELECT dispatch_id FROM orch_approvals WHERE approval_id = ?", (approval_id,)).fetchone()
    if row is not None:
        return row["dispatch_id"]
    for found in conn.execute(
        "SELECT dispatch_id, summary FROM orch_approvals WHERE summary LIKE ? ORDER BY rowid",
        (f'%"{approval_id}"%',),
    ):
        if approval_id in _json(found["summary"]).get("previous", []):
            return found["dispatch_id"]
    return None


def approval_not_open(approval_id: str) -> OrchestrationError:
    return OrchestrationError(
        "approval_not_open", texts.APPROVAL_NOT_OPEN.format(approval_id=approval_id),
        {"approval_id": approval_id, "effects_applied": False},
    )
