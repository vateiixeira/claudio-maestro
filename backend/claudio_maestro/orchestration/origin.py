"""Where a user message of a conversation came from, when the orchestration wrote it.

A card handed to a conversation is an ordinary user message in its history. The delivery saves
the hash of the card's exact text on the sends that carried it (`orch_chat_sends.card_sha256`);
a message of that conversation whose text hashes the same is the card, and the screen shows it
as agent mail. The hash is looked up per conversation: the same text written by the person to
another conversation is only text.
"""

import hashlib
import logging
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

from claudio_maestro import db
from claudio_maestro.orchestration import formatting

logger = logging.getLogger(__name__)

FIRST_LINE_LIMIT = 200
# How much of a body is read to find its first line.
BODY_PREFIX = 2000
KIND = "orchestration"


def card_sha(text: str) -> str:
    """The hash of the exact text of a card (UTF-8)."""
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def first_line(body: str) -> str:
    """The first line of `body` that has something in it, cut to `FIRST_LINE_LIMIT`."""
    for line in (body or "").splitlines():
        stripped = line.strip()
        if stripped:
            return stripped[:FIRST_LINE_LIMIT]
    return ""


class OriginResolver:
    """Tells whether a user message of a conversation is a card of the orchestration."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path

    def resolve(self, session_id: str, text: str) -> dict | None:
        """The origin of `text` in the conversation `session_id`, or None when no card of the
        orchestration was handed (`delivered`) or is in doubt (`offered`) with that text there.

        The messages are those of the cards with that text, oldest first. `pointer` is true
        when the card only pointed at them (each one is a pointer to `check`). One query: for
        a message at a time (a card just sent)."""
        if not text:
            return None
        return _origin(self._read(session_id, card_sha(text)), text)

    def snapshot(self, session_id: str) -> Callable[[str], dict | None]:
        """What `resolve` says for every text of the conversation `session_id`, as it is now,
        read with one query (the lookup of a whole history). A conversation that never got a
        card answers None to everything."""
        by_sha: dict[str, list[sqlite3.Row]] = {}
        for row in self._read(session_id, None):
            by_sha.setdefault(row["card_sha256"], []).append(row)
        if not by_sha:
            return _no_origin
        return lambda text: _origin(by_sha.get(card_sha(text), []), text) if text else None

    def _read(self, session_id: str, sha: str | None) -> list[sqlite3.Row]:
        try:
            with closing(db.connect(self._db_path)) as conn:
                return _card_rows(conn, session_id, sha)
        except sqlite3.Error:
            logger.exception("Falha ao ler a origem de uma mensagem da sessão %s", session_id)
            return []


def _no_origin(text: str) -> None:
    return None


def _origin(rows: list[sqlite3.Row], text: str) -> dict | None:
    if not rows:
        return None
    messages: list[dict] = []
    pointer = True
    seen: set[str] = set()
    for row in rows:
        if row["id"] in seen:
            continue
        seen.add(row["id"])
        run_id = row["mailbox"].removeprefix("run:") if row["mailbox"].startswith("run:") else None
        pointer = pointer and formatting.pointer(row["id"], run_id) in text
        messages.append({
            "id": row["id"],
            "from": row["from_address"],
            "type": row["type"],
            "priority": row["priority"],
            "subject": row["subject"],
            "first_line": first_line(row["body"]),
        })
    return {"kind": KIND, "pointer": pointer, "messages": messages}


def _card_rows(conn: sqlite3.Connection, session_id: str, sha: str | None) -> list[sqlite3.Row]:
    """The sends of the conversation that reached its chat (or are in doubt) with the card hash
    `sha` (any hash when None), oldest message first. Only the start of a body is read: its first line is
    all that is shown."""
    return conn.execute(
        "SELECT m.id, m.from_address, m.type, m.priority, m.subject,"
        f" substr(m.body, 1, {BODY_PREFIX}) AS body, s.mailbox, s.card_sha256"
        " FROM orch_chat_sends s JOIN orch_messages m ON m.id = s.message_id"
        " WHERE s.session_id = ? AND s.card_sha256 IS NOT NULL"
        " AND (? IS NULL OR s.card_sha256 = ?) AND s.state IN ('delivered', 'offered')"
        " ORDER BY m.sequence",
        (session_id, sha, sha),
    ).fetchall()
