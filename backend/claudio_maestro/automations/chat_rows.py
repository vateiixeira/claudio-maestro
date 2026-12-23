"""What a chat keeps of the automations, so it comes back when the conversation is read again.

A conversation file holds only what was said. Two things the Maestro adds to a chat would be lost on a reload:

- the lines it writes there (the card "Automação salva", the card of a run that did not start, the result note of
  a run): `automation_chat_rows`, one row per item, with the time (`at`, epoch seconds, as the items') that puts it
  back in its place;
- which message of the conversation a run sent: `automation_run_messages` keeps the hash of the exact text of the
  prompt, per run and chat, and `run_origins` tells that message from one of the person with the same words. It
  keeps the messages that tell a Home Chat what a round said too (`kind`), written before the agent is given
  them, so one is never sent twice.

Only the database is used here, so it is safe to import from anywhere.
"""

import hashlib
import json
import logging
import sqlite3
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

# The ids of the items, which are also the ids of the rows.
NOTE_ID_PREFIX = "automation-result:"
CARD_ID_PREFIX = "automation-card:"
CONNECTOR_OFFER_PREFIX = "connector-offer:"
# `UserItem.origin["kind"]` of the message a run sent.
RUN_KIND = "automation_run"
# ... and of a message that tells a Home Chat what a round said (`kind` of the ledger not NULL).
RESULT_KIND = "automation_result"


def save(
    conn: sqlite3.Connection, session_id: str, item_id: str, presentation: str, text: str,
    payload: dict[str, Any], at: int,
) -> None:
    """Keep a line of the chat. Written again, the row is replaced and keeps the `at` of the first time. Inside the
    caller's transaction."""
    conn.execute(
        "INSERT INTO automation_chat_rows (id, session_id, presentation, text, payload, at)"
        " VALUES (?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(id) DO UPDATE SET session_id = excluded.session_id, presentation = excluded.presentation,"
        " text = excluded.text, payload = excluded.payload",
        (item_id, session_id, presentation, text, json.dumps(payload, ensure_ascii=False), at),
    )


def save_note(conn: sqlite3.Connection, session_id: str, note: dict[str, Any], text: str, at: int) -> None:
    """Keep the result note of a run (`automation-result:<run id>`). Inside the caller's transaction."""
    save(conn, session_id, f"{NOTE_ID_PREFIX}{note['runId']}", "automation-result", text, note, at)


def card_item_id(card_id: str) -> str:
    if card_id.startswith(CONNECTOR_OFFER_PREFIX):
        return card_id
    return f"{CARD_ID_PREFIX}{card_id}"


def save_card(
    conn: sqlite3.Connection, session_id: str, card_id: str, card: dict[str, Any], text: str, at: int
) -> None:
    """Keep a card of an automation (`automation-card:<card id>`). Inside the caller's transaction."""
    save(conn, session_id, card_item_id(card_id), card.get("presentation") or "", text, card, at)


def for_session(conn: sqlite3.Connection, session_id: str, since: int | None = None) -> list[dict[str, Any]]:
    """The lines of the chat, oldest first (`id`, `presentation`, `text`, `payload` decoded, `at`); with `since`,
    only those from that time on. A row whose payload cannot be read is left out."""
    rows: list[dict[str, Any]] = []
    cursor = conn.execute(
        "SELECT id, presentation, text, payload, at FROM automation_chat_rows WHERE session_id = ? AND at >= ?"
        " ORDER BY at, rowid",
        (session_id, since if since is not None else -1),
    )
    for row in cursor:
        try:
            payload = json.loads(row["payload"])
        except ValueError:
            logger.warning("A linha %s da conversa %s tem um conteúdo ilegível", row["id"], session_id)
            continue
        if isinstance(payload, dict):
            rows.append({
                "id": row["id"], "presentation": row["presentation"], "text": row["text"],
                "payload": payload, "at": row["at"],
            })
    return rows


def text_sha(text: str) -> str:
    """The hash of the exact text of a message (UTF-8)."""
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def run_facts(conn: sqlite3.Connection, run_id: str) -> dict[str, Any] | None:
    """The facts of a run a message of it keeps (`automation_id`, `name`, `trigger`, `scheduled_for`,
    `dispatched_at`), None when nothing knows the run. In order: the run itself (with the name of its automation);
    a message the run sent before; the card "Não começou" of the chat (it keeps the run and the automation as they
    were); the card of `automation_not_started`, which is what "Enviar de novo" reads and outlives the run and its
    automation (a wait is deleted with its runs; nothing but the card says what the run was, and it is a
    manual send)."""
    run = conn.execute(
        "SELECT r.automation_id, COALESCE(a.name, r.title) AS name, r.trigger, r.scheduled_for, r.dispatched_at, r.place"
        " FROM automation_runs r LEFT JOIN automations a ON a.id = r.automation_id WHERE r.id = ?",
        (run_id,),
    ).fetchone()
    if run is not None:
        return {**dict(run), "place": json.loads(run["place"]) if run["place"] else None}
    kept = conn.execute(
        "SELECT automation_id, name, trigger, scheduled_for, place FROM automation_run_messages WHERE run_id = ?"
        " ORDER BY id DESC LIMIT 1",
        (run_id,),
    ).fetchone()
    if kept is not None:
        return {**dict(kept), "dispatched_at": None, "place": json.loads(kept["place"]) if kept["place"] else None}
    card = conn.execute(
        "SELECT payload FROM automation_chat_rows WHERE id = ?", (f"{CARD_ID_PREFIX}not-started:{run_id}",)
    ).fetchone()
    if card is not None:
        try:
            facts = json.loads(card["payload"]).get("run") or {}
            automation = facts["automation"]
            return {
                "automation_id": automation["id"], "name": automation["name"], "trigger": facts["trigger"],
                "scheduled_for": facts.get("scheduledFor"), "dispatched_at": None, "place": facts.get("place"),
            }
        except (ValueError, KeyError, TypeError, AttributeError):
            logger.warning("O cartão do run %s tem um conteúdo ilegível", run_id)
    row = conn.execute(
        "SELECT automation_id, automation_name FROM automation_not_started WHERE run_id = ?", (run_id,)
    ).fetchone()
    if row is not None:
        return {
            "automation_id": row["automation_id"], "name": row["automation_name"], "trigger": "manual",
            "scheduled_for": None, "dispatched_at": None,
        }
    return None


def origin_of(run_id: str, facts: dict[str, Any], at: int, message_kind: str | None = None) -> dict[str, Any]:
    """The origin (`UserItem.origin`) of a message of the run sent at `at` (epoch seconds) with these facts;
    `message_kind` is None for the prompt, else what the message tells of the run (`result`, `followup`)."""
    dispatched = facts["dispatched_at"] if facts["dispatched_at"] is not None else at * 1000
    return {
        "kind": RUN_KIND if message_kind is None else RESULT_KIND,
        "runId": run_id, "automationId": facts["automation_id"], "name": facts["name"],
        "trigger": facts["trigger"], "scheduledFor": facts["scheduled_for"], "dispatchedAt": dispatched,
        **({"place": facts["place"]} if facts.get("place") else {}),
    }


def note_run_message(
    conn: sqlite3.Connection, session_id: str, run_id: str, message_id: str | None, text: str, at: int,
    facts: dict[str, Any], kind: str | None = None,
) -> None:
    """Remember a message a run sent to a chat, once the chat took it (one that tells a result, `kind`, right
    before): `message_id` is the uuid the conversation file
    keeps for it (None when the send had none), `text` its words as the file keeps them, `facts` those of
    `run_facts` as they were when it went (`dispatched_at` None is `at` in ms). A message with an id is written
    once (again, it replaces its row); the messages of a run that have none keep only the last. Inside the
    caller's transaction."""
    values = (
        session_id, run_id, message_id, text_sha(text), at, facts["automation_id"], facts["name"],
        facts["trigger"], facts["scheduled_for"],
        facts["dispatched_at"] if facts["dispatched_at"] is not None else at * 1000,
        json.dumps(facts["place"], ensure_ascii=False) if facts.get("place") else None, kind,
    )
    if message_id is None:
        conn.execute(
            "DELETE FROM automation_run_messages WHERE session_id = ? AND run_id = ? AND message_id IS NULL",
            (session_id, run_id),
        )
    conn.execute(
        "INSERT INTO automation_run_messages (session_id, run_id, message_id, text_sha256, at, automation_id, name,"
        " trigger, scheduled_for, dispatched_at, place, kind) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(session_id, message_id) WHERE message_id IS NOT NULL DO UPDATE SET run_id = excluded.run_id,"
        " text_sha256 = excluded.text_sha256, at = excluded.at, automation_id = excluded.automation_id,"
        " name = excluded.name, trigger = excluded.trigger, scheduled_for = excluded.scheduled_for,"
        " dispatched_at = excluded.dispatched_at, place = excluded.place, kind = excluded.kind",
        values,
    )


def was_recorded(conn: sqlite3.Connection, run_id: str, message_id: str) -> bool:
    """Whether the message of the run with this id is in the ledger, in any chat."""
    return conn.execute(
        "SELECT 1 FROM automation_run_messages WHERE run_id = ? AND message_id = ?", (run_id, message_id)
    ).fetchone() is not None


def run_origins(conn: sqlite3.Connection, session_id: str) -> Callable[[str, str | None], dict[str, Any] | None]:
    """What the conversation `session_id` says of its messages, read now with one query (the lookup of a whole
    load): `lookup(text, message_id)` is the origin of the message the file keeps under `message_id`, or None.

    The origin is the row's snapshot, completed by the run and the automation while they exist (the name the
    automation has now, the moment the run was dispatched once the dispatcher wrote it). A message is told by its
    id; only a row that has none falls back to the hash of the exact text, taken by the oldest run (by creation)
    that was not taken yet, so a message of the person with the same words keeps none once they are all taken.
    Take a lookup per load: it remembers what it gave."""
    by_id: dict[str, dict[str, Any]] = {}
    by_sha: dict[str, list[dict[str, Any]]] = {}
    # A run that is gone is placed by the moment its message was sent.
    cursor = conn.execute(
        "SELECT m.message_id, m.text_sha256, m.run_id, m.automation_id, COALESCE(a.name, m.name) AS name, m.trigger,"
        " m.scheduled_for, COALESCE(r.dispatched_at, m.dispatched_at) AS dispatched_at,"
        " COALESCE(r.place, m.place) AS place, m.kind"
        " FROM automation_run_messages m LEFT JOIN automation_runs r ON r.id = m.run_id"
        " LEFT JOIN automations a ON a.id = m.automation_id WHERE m.session_id = ?"
        " ORDER BY COALESCE(r.created_at, m.at * 1000), m.id",
        (session_id,),
    )
    for row in cursor:
        origin = {
            "kind": RUN_KIND if row["kind"] is None else RESULT_KIND,
            "runId": row["run_id"], "automationId": row["automation_id"], "name": row["name"],
            "trigger": row["trigger"], "scheduledFor": row["scheduled_for"], "dispatchedAt": row["dispatched_at"],
            **({"place": json.loads(row["place"])} if row["place"] else {}),
        }
        if row["message_id"] is not None:
            by_id[row["message_id"]] = origin
        else:
            by_sha.setdefault(row["text_sha256"], []).append(origin)
    if not by_id and not by_sha:
        return _no_origin

    def lookup(text: str, message_id: str | None = None) -> dict[str, Any] | None:
        if message_id is not None and message_id in by_id:
            return by_id[message_id]
        waiting = by_sha.get(text_sha(text)) if text else None
        return waiting.pop(0) if waiting else None

    return lookup


def _no_origin(text: str, message_id: str | None = None) -> None:
    return None
