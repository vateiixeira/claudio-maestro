"""Who is calling, and which Run a command may act on.

A session coordinates the Runs bound to it and works at most one active Dispatch. The person
at the terminal has no session: they read anything and write nothing.
"""

import sqlite3
from dataclasses import dataclass, field

from claudio_maestro.orchestration.errors import OrchestrationError
from claudio_maestro.orchestration.store.dispatches import (
    active_dispatch_for_session,
    get_dispatch,
)
from claudio_maestro.orchestration.store.runs import bound_runs, resolve_run


@dataclass
class Sender:
    """The facts about a caller that decide what it may do."""

    session_id: str | None
    # The Dispatch it works now (pending or dispatched), and the newest one of any state.
    dispatch: dict | None = None
    latest: dict | None = None
    runs: list[dict] = field(default_factory=list)

    @property
    def is_person(self) -> bool:
        return self.session_id is None

    @property
    def run(self) -> dict | None:
        """The Run it coordinates (the newest one), if any."""
        return self.runs[0] if self.runs else None


def identify(conn: sqlite3.Connection, session_id: str | None) -> Sender:
    if session_id is None:
        return Sender(None)
    latest = conn.execute(
        "SELECT * FROM orch_dispatches WHERE assignee_session_id = ? ORDER BY rowid DESC LIMIT 1",
        (session_id,),
    ).fetchone()
    return Sender(
        session_id,
        dispatch=active_dispatch_for_session(conn, session_id),
        latest=dict(latest) if latest else None,
        runs=bound_runs(conn, session_id),
    )


def coordinated_run(conn: sqlite3.Connection, sender: Sender, run_id: str | None) -> dict:
    """The Run a write acts on: the one named, or the newest, and the caller must coordinate it
    (`run_required`, `run_not_found`, `consumer_fenced`)."""
    return resolve_run(conn, sender.session_id, run_id)


def inspected_run(conn: sqlite3.Connection, sender: Sender, run_id: str | None) -> dict:
    """The Run a read looks at: any Run when it is named; else the one the caller coordinates or,
    for a worker, the one it works in."""
    if run_id:
        return resolve_run(conn, sender.session_id, run_id, require_coordinator=False)
    if sender.run is not None:
        return sender.run
    if sender.dispatch is not None:
        return resolve_run(conn, None, sender.dispatch["run_id"], require_coordinator=False)
    return resolve_run(conn, sender.session_id, None)


def creator_chain_runs(conn: sqlite3.Connection, dispatch: dict) -> set[str]:
    """The Run of a Dispatch and of every Dispatch that started it, up the chain."""
    runs: set[str] = set()
    seen: set[str] = set()
    row: dict | None = dispatch
    while row is not None and row["id"] not in seen:
        seen.add(row["id"])
        runs.add(row["run_id"])
        creator = row.get("creator_dispatch_id")
        row = get_dispatch(conn, creator) if creator else None
    return runs


def require_session(sender: Sender, message: str, code: str = "no_active_sender_terminal") -> str:
    if sender.session_id is None:
        raise OrchestrationError(code, message)
    return sender.session_id
