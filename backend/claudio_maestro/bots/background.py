"""The conversations of the routines of a bot, a Look around and a tidy-up (milestone 51, SPEC 4.13).

Such a conversation is born with `sessions.background = 'look' | 'tidy'` (`chats.create_background_session`),
which hides it from every list of the person (`db.NOT_BACKGROUND`). This module answers whether a
conversation is one, and closes, when the app starts, the runs whose conversation was cut short by a stop of
the app: the hook that would have ended them belonged to the old process and does not come back.
"""

import asyncio
import logging
import sqlite3
from contextlib import closing
from typing import TYPE_CHECKING

from claudio_maestro import db
from claudio_maestro.bots import look_texts, tidy_texts
from claudio_maestro.bots import routines_store as routines
from claudio_maestro.sessions import SessionNotFoundError

if TYPE_CHECKING:
    from claudio_maestro.bots.service import BotService

logger = logging.getLogger(__name__)

# How a run that was cut short ends, by kind: `(error_code, text)`.
_INTERRUPTED = {
    "look": ("lookInterrupted", look_texts.LOOK_FAILURES["lookInterrupted"]),
    "tidy": ("tidyUpUnfinished", tidy_texts.TIDY_FAILURES["tidyUpUnfinished"]),
}


def is_background(conn: sqlite3.Connection, session_id: str) -> str | None:
    """`look` or `tidy` when the conversation is a Look around or a tidy-up, else `None`."""
    row = conn.execute("SELECT background FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
    return row["background"] if row is not None else None


def _abandoned(service: "BotService", now: int) -> list[str]:
    """Close every run with no end (blocking) and return the conversations to stop: those of the runs, and every
    background conversation still open (one whose run had ended while it lived on, a look stopped at its limit or
    a release cut short, comes back from the agentd with nobody to let it go)."""
    with closing(db.connect(service.db_path)) as conn, db.transaction(conn):
        rows = conn.execute(
            "SELECT id, kind, session_id FROM bot_background_runs WHERE ended_at IS NULL ORDER BY id"
        ).fetchall()
        for row in rows:
            code, text = _INTERRUPTED[row["kind"]]
            routines.end_background_run(
                conn, row["id"], now=now, error=text, error_code=code, alerted=False
            )
        left = conn.execute(
            "SELECT session_id FROM sessions WHERE background IS NOT NULL AND finished = 0 ORDER BY created_at"
        ).fetchall()
        return list(dict.fromkeys([row["session_id"] for row in rows] + [row["session_id"] for row in left]))


async def close_abandoned(service: "BotService", now: int) -> None:
    """On the start, after the sessions of the agentd were reattached: every run with no `ended_at` is closed
    as interrupted (`lookInterrupted` or `tidyUpUnfinished`, with the text of the appendix), not alerted: the
    person is told of the failure by the rules of the routines, not by this. Every background conversation still
    open is stopped, the process the agentd may have kept included, since nobody is left to end its run or let it
    go: at the start none is in legitimate use. `now` is in ms."""
    for session_id in await asyncio.to_thread(_abandoned, service, now):
        try:
            await service.sessions.close_silently(session_id, interrupt=True)
        except SessionNotFoundError:
            pass
        except Exception:
            logger.exception("Falha ao parar a conversa de fundo %s", session_id)
