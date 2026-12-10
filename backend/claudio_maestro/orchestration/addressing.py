"""Mailbox addresses: who a message comes from and where it goes.

`run:<id>` is the coordinator of a Run, `dispatch:<id>` a worker, `maestro_session_id:<id>` a
conversation that is neither (or not yet), `bot:<name|id>` a bot (the sender names it; the mail
lands in one of its chats, see `bots/requests.py`) and `@...` a group the sender expands.
"""

import sqlite3
import time
from collections.abc import Callable, Iterable

SESSION_PREFIX = "maestro_session_id:"
BOT_PREFIX = "bot:"
# Mail from a caller with no Run belongs to this placeholder Run (created when first needed).
UNBOUND_RUN_ID = "run_unbound"
PROVIDER_GROUPS = {"@claude": "claude", "@codex": "codex", "@kimi": "kimi"}
GROUPS = ("@all", "@idle", *PROVIDER_GROUPS, "@worktree:<pasta>")


def run_address(run_id: str) -> str:
    return f"run:{run_id}"


def dispatch_address(dispatch_id: str) -> str:
    return f"dispatch:{dispatch_id}"


def session_address(session_id: str) -> str:
    return f"{SESSION_PREFIX}{session_id}"


def parse(address: str) -> tuple[str, str] | None:
    """`(kind, key)` with kind `run`, `dispatch`, `session` or `bot` (the name or id of a bot), or
    None for anything else."""
    for kind, prefix in (
        ("run", "run:"), ("dispatch", "dispatch:"), ("session", SESSION_PREFIX), ("bot", BOT_PREFIX),
    ):
        key = address[len(prefix) :]
        if address.startswith(prefix) and (key.strip() if kind == "bot" else key):
            return kind, key.strip() if kind == "bot" else key
    return None


def ensure_unbound_run(conn: sqlite3.Connection, now: float = 0) -> str:
    """The placeholder Run for mail with no Run, written the first time it is needed."""
    stamp = int(now or time.time())
    conn.execute(
        "INSERT OR IGNORE INTO orch_runs (id, objective, consumer_generation, created_at,"
        " updated_at) VALUES (?, 'Correio sem Run', 1, ?, ?)",
        (UNBOUND_RUN_ID, stamp, stamp),
    )
    return UNBOUND_RUN_ID


def report_mailbox(conn: sqlite3.Connection, dispatch: dict) -> str:
    """Where a worker reports: the Dispatch of the worker that started it (a helper), while that
    one is active, or else the Run."""
    creator = dispatch.get("creator_dispatch_id")
    if creator:
        row = conn.execute(
            "SELECT 1 FROM orch_dispatches WHERE id = ? AND status IN ('pending', 'dispatched')",
            (creator,),
        ).fetchone()
        if row is not None:
            return dispatch_address(creator)
    return run_address(dispatch["run_id"])


def live_dispatches(conn: sqlite3.Connection, run_id: str) -> list[dict]:
    """The active Dispatches of a Run with the provider of their conversation, oldest first."""
    rows = conn.execute(
        "SELECT d.*, s.provider AS provider FROM orch_dispatches d"
        " LEFT JOIN sessions s ON s.session_id = d.assignee_session_id"
        " WHERE d.run_id = ? AND d.status IN ('pending', 'dispatched')"
        " ORDER BY d.rowid",
        (run_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def group_recipients(
    conn: sqlite3.Connection,
    group: str,
    *,
    run_id: str | None,
    sender_session_id: str | None,
    state_of: Callable[[str], str | None],
    worktree_sessions: Callable[[str], Iterable[str]],
) -> list[str] | None:
    """The mailboxes a group reaches, never the sender; None for a group that does not exist.

    The Run groups (`@all`, `@idle` and the providers) reach the live Dispatches of the sender's
    Run. `@worktree:<pasta>` reaches the conversations of that folder, wherever they are.
    """
    if group.startswith("@worktree:") and len(group) > len("@worktree:"):
        sessions = worktree_sessions(group.removeprefix("@worktree:"))
        return [session_address(sid) for sid in sessions if sid != sender_session_id]
    if group not in ("@all", "@idle", *PROVIDER_GROUPS):
        return None
    if run_id is None:
        return []
    found = []
    for dispatch in live_dispatches(conn, run_id):
        session_id = dispatch["assignee_session_id"]
        if session_id == sender_session_id:
            continue
        if group == "@idle" and state_of(session_id) != "idle":
            continue
        if group in PROVIDER_GROUPS and dispatch["provider"] != PROVIDER_GROUPS[group]:
            continue
        found.append(dispatch_address(dispatch["id"]))
    return found


__all__ = [
    "GROUPS",
    "SESSION_PREFIX",
    "UNBOUND_RUN_ID",
    "dispatch_address",
    "ensure_unbound_run",
    "group_recipients",
    "live_dispatches",
    "parse",
    "report_mailbox",
    "run_address",
    "session_address",
]
