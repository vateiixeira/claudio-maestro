"""Retiring Runs that went quiet (REF 1.9).

A Run with no work open and no activity in the last 24 h is retired (`store.runs.retire_runs`).
`prune` is the sweep: it runs at most once an hour, and it keeps the time of the last one in
`app_state` so a restart does not sweep again at once. Orca leaves two checks to whoever retires,
and they are made here: a Run whose coordinator is still connected stays, and so does one with
mail that nobody has read yet and that someone can still read.

Retiring only marks the Run (`retired_at`); its Tasks, messages and the rest stay, and the Run
leaves the lists and no longer answers to commands.
"""

import asyncio
import logging
import sqlite3
from typing import TYPE_CHECKING

from claudio_maestro.orchestration import addressing
from claudio_maestro.orchestration.store.runs import retire_runs

if TYPE_CHECKING:
    from claudio_maestro.orchestration import OrchestrationService

logger = logging.getLogger(__name__)

# Where the time of the last sweep is kept (a number of seconds, as text).
LAST_PRUNE_KEY = "orchestration_last_prune"
# The sweep runs at most this often (PRUNE_INTERVAL_MS).
PRUNE_INTERVAL_SECONDS = 60 * 60
# How often the loop looks at whether a sweep is due (Orca looks once a minute).
CHECK_INTERVAL_SECONDS = 60


async def prune(service: "OrchestrationService", now: float | None = None) -> list[str]:
    """Retire the Runs that went quiet, unless a sweep already ran in the last hour; return the
    ids retired (nothing when it was not due).

    The time is recorded before the sweep, as Orca does, so a sweep that fails is tried again in an
    hour and not every minute.
    """
    moment = service.clock() if now is None else now

    def claim(unit) -> bool:
        if not _due(unit.conn, moment):
            return False
        unit.conn.execute(
            "INSERT INTO app_state (key, value) VALUES (?, ?)"
            " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (LAST_PRUNE_KEY, str(int(moment))),
        )
        return True

    if not await service.run(claim):
        return []
    return await service.run(lambda unit: retire_runs(unit.conn, moment, is_held=_holder(unit.conn)))


async def run_periodic(service: "OrchestrationService", interval: float | None = None) -> None:
    """Look every `interval` seconds whether a sweep is due, until cancelled (the first look is
    one interval after the start, as Orca arms its timer)."""
    while True:
        await asyncio.sleep(CHECK_INTERVAL_SECONDS if interval is None else interval)
        try:
            retired = await prune(service)
            if retired:
                logger.info("Runs de orquestração aposentados: %s", ", ".join(retired))
        except Exception:
            logger.exception("Falha ao aposentar os Runs da orquestração")


def _due(conn: sqlite3.Connection, now: float) -> bool:
    row = conn.execute("SELECT value FROM app_state WHERE key = ?", (LAST_PRUNE_KEY,)).fetchone()
    try:
        last = float(row["value"]) if row else None
    except (TypeError, ValueError):
        last = None
    return last is None or now - last >= PRUNE_INTERVAL_SECONDS


def _holder(conn: sqlite3.Connection):
    def is_held(run: dict) -> bool:
        return _coordinator_connected(conn, run) or _has_unread_mail(conn, run["id"])

    return is_held


def _coordinator_connected(conn: sqlite3.Connection, run: dict) -> bool:
    """The coordinator conversation exists and is not finished. A deleted one leaves the Run with
    no coordinator (the column is cleared), and a finished one counts as detached (SPEC 8.1)."""
    session_id = run["coordinator_session_id"]
    if session_id is None:
        return False
    row = conn.execute(
        "SELECT 1 FROM sessions WHERE session_id = ? AND finished = 0", (session_id,)
    ).fetchone()
    return row is not None


def _has_unread_mail(conn: sqlite3.Connection, run_id: str) -> bool:
    """Mail not read and not yet shown to its reader, whose conversation still exists (a finished
    one only waits for the person to reopen it; a deleted one never reads it)."""
    rows = conn.execute(
        "SELECT DISTINCT m.to_address FROM orch_messages m WHERE m.run_id = ? AND m.read = 0"
        " AND NOT EXISTS (SELECT 1 FROM orch_chat_sends c WHERE c.message_id = m.id"
        "   AND c.state = 'delivered')",
        (run_id,),
    ).fetchall()
    return any(_reader_exists(conn, row["to_address"]) for row in rows)


def _reader_exists(conn: sqlite3.Connection, address: str) -> bool:
    parsed = addressing.parse(address)
    if parsed is None:
        return False
    kind, key = parsed
    if kind == "session":
        session_id = key
    elif kind == "dispatch":
        row = conn.execute(
            "SELECT assignee_session_id FROM orch_dispatches WHERE id = ?", (key,)
        ).fetchone()
        session_id = row["assignee_session_id"] if row else None
    else:
        row = conn.execute(
            "SELECT coordinator_session_id FROM orch_runs WHERE id = ?", (key,)
        ).fetchone()
        session_id = row["coordinator_session_id"] if row else None
    if session_id is None:
        return False
    return conn.execute("SELECT 1 FROM sessions WHERE session_id = ?", (session_id,)).fetchone() is not None
