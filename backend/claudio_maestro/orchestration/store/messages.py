"""The mail: messages, the Deliveries that hand them to a reader, and the queue of chat sends.

A mailbox is an address: `run:<id>` (the coordinator), `dispatch:<id>` (a worker) or a session
address. A reader takes a batch of up to 50 unread messages, oldest first, as one Delivery; a
Run changing hands fences the Delivery the previous reader still held.
"""

import hashlib
import json
import sqlite3
import time
from collections.abc import Callable, Iterable, Sequence

from claudio_maestro.orchestration import texts
from claudio_maestro.orchestration.addressing import SESSION_PREFIX
from claudio_maestro.orchestration.errors import OrchestrationError
from claudio_maestro.orchestration.ids import new_id
from claudio_maestro.orchestration.store.savepoint import savepoint

BATCH_LIMIT = 50
LIST_LIMIT = 100
INBOX_DEFAULT_LIMIT = 20

MESSAGE_TYPES = (
    "status", "dispatch", "worker_done", "merge_ready", "escalation", "handoff",
    "decision_gate", "question", "heartbeat",
)
PRIORITIES = ("normal", "high", "urgent")
CHAT_SEND_STATES = ("queued", "offered", "delivered", "retracted")
# A card that reached the chat (or was taken back) is final; before that it can still move.
_CHAT_SEND_EDGES = {
    "queued": {"queued", "offered", "delivered", "retracted"},
    "offered": {"queued", "offered", "delivered", "retracted"},
    "delivered": {"delivered"},
    "retracted": {"retracted"},
}
_SQL_VARIABLES = 500

Clock = Callable[[], float]


def get_message(conn: sqlite3.Connection, message_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM orch_messages WHERE id = ?", (message_id,)).fetchone()
    return dict(row) if row else None


def insert_message(
    conn: sqlite3.Connection,
    *,
    run_id: str,
    from_address: str,
    to_address: str,
    subject: str,
    body: str,
    type: str,
    priority: str = "normal",
    thread_id: str | None = None,
    reply_to: str | None = None,
    payload: dict | list | str | None = None,
    message_id: str | None = None,
    clock: Clock = time.time,
) -> dict:
    """Write a message. A `heartbeat` only records liveness, so it is born read and delivered.

    `payload` is stored as JSON text (a string is taken as already encoded). The Run must exist.
    `message_id` is for the reports of the Maestro, whose id derives from what they report: a
    message already written under it is returned as it is, so writing it again changes nothing.
    """
    if type not in MESSAGE_TYPES:
        raise OrchestrationError(
            "invalid_argument",
            texts.MESSAGE_TYPE_INVALID.format(type=type, allowed=', '.join(MESSAGE_TYPES)),
            {"type": type},
        )
    if priority not in PRIORITIES:
        raise OrchestrationError(
            "invalid_argument",
            texts.PRIORITY_INVALID.format(priority=priority),
            {"priority": priority},
        )
    if conn.execute("SELECT 1 FROM orch_runs WHERE id = ?", (run_id,)).fetchone() is None:
        raise OrchestrationError(
            "run_not_found", texts.RUN_NOT_FOUND.format(run_id=run_id), {"run_id": run_id}
        )
    if message_id is not None:
        existing = get_message(conn, message_id)
        if existing is not None:
            return existing
    now = int(clock())
    heartbeat = type == "heartbeat"
    message_id = message_id or new_id("msg")
    conn.execute(
        "INSERT INTO orch_messages (id, run_id, from_address, to_address, subject, body, type,"
        " priority, thread_id, reply_to, payload, read, created_at, delivered_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            message_id,
            run_id,
            from_address,
            to_address,
            subject,
            body,
            type,
            priority,
            thread_id,
            reply_to,
            payload if payload is None or isinstance(payload, str) else json.dumps(payload),
            1 if heartbeat else 0,
            now,
            now if heartbeat else None,
        ),
    )
    return get_message(conn, message_id) or {}


# --- Reading without consuming ---------------------------------------------------------------


def peek(
    conn: sqlite3.Connection,
    mailbox: str,
    *,
    all: bool = False,
    types: Sequence[str] | None = None,
    limit: int = LIST_LIMIT,
) -> list[dict]:
    """The mailbox without consuming anything, at most 100 messages.

    By default the unread ones, oldest first; with `all` every message, newest first.
    `types` narrows either.
    """
    sql = "SELECT * FROM orch_messages WHERE to_address = ?"
    params: list = [mailbox]
    if not all:
        sql += " AND read = 0"
    if types:
        sql += f" AND type IN ({_marks(types)})"
        params.extend(types)
    sql += f" ORDER BY sequence {'DESC' if all else 'ASC'} LIMIT ?"
    params.append(_clamp(limit, LIST_LIMIT))
    return [dict(row) for row in conn.execute(sql, params).fetchall()]


def inbox(
    conn: sqlite3.Connection,
    mailboxes: Sequence[str] | None,
    limit: int = INBOX_DEFAULT_LIMIT,
    *,
    run_id: str | None = None,
) -> list[dict]:
    """Past mail, newest first, read or not and never consumed: 20 by default, 100 at most.

    `mailboxes` narrows it to those addresses; without any it is every message (of `run_id`,
    when given).
    """
    sql = "SELECT * FROM orch_messages WHERE 1 = 1"
    params: list = []
    if mailboxes:
        sql += f" AND to_address IN ({_marks(mailboxes)})"
        params.extend(mailboxes)
    if run_id is not None:
        sql += " AND run_id = ?"
        params.append(run_id)
    sql += " ORDER BY sequence DESC LIMIT ?"
    params.append(_clamp(limit, LIST_LIMIT))
    return [dict(row) for row in conn.execute(sql, params).fetchall()]


# --- Deliveries ------------------------------------------------------------------------------


def get_delivery(conn: sqlite3.Connection, delivery_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM orch_deliveries WHERE id = ?", (delivery_id,)).fetchone()
    return _delivery(row) if row else None


def get_or_create_delivery(
    conn: sqlite3.Connection,
    mailbox: str,
    consumer_generation: int,
    limit: int = BATCH_LIMIT,
    *,
    wake_types: Sequence[str] | None = None,
    run_id: str | None = None,
    clock: Clock = time.time,
) -> dict | None:
    """The batch the reader of `mailbox` has to take now, or `None` when there is no mail.

    A mailbox has at most one `outstanding` Delivery: it is handed again (`replayed`) to the
    same consumer generation, and refused to any other (`consumer_fenced`). Otherwise a new
    Delivery takes the oldest unread messages, at most `limit` (never over 50). With
    `wake_types` there is only a batch while an unread message of one of those types waits, and
    the batch is then everything unread. Returns `{"delivery", "messages", "replayed"}`.
    """
    _require_consumer(conn, mailbox, consumer_generation, run_id)
    existing = conn.execute(
        "SELECT * FROM orch_deliveries WHERE mailbox = ? AND status = 'outstanding'", (mailbox,)
    ).fetchone()
    if existing is not None:
        if existing["consumer_generation"] != consumer_generation:
            raise _fenced(mailbox)
        delivery = _delivery(existing)
        return {
            "delivery": delivery,
            "messages": _messages(conn, delivery["message_ids"]),
            "replayed": True,
        }
    if wake_types and conn.execute(
        f"SELECT 1 FROM orch_messages WHERE to_address = ? AND read = 0"
        f" AND type IN ({_marks(wake_types)}) LIMIT 1",
        (mailbox, *wake_types),
    ).fetchone() is None:
        return None
    rows = conn.execute(
        "SELECT id, run_id FROM orch_messages WHERE to_address = ? AND read = 0"
        " ORDER BY sequence ASC LIMIT ?",
        (mailbox, _clamp(limit, BATCH_LIMIT)),
    ).fetchall()
    if not rows:
        return None
    delivery_id = new_id("delivery")
    conn.execute(
        "INSERT INTO orch_deliveries (id, run_id, mailbox, consumer_generation, message_ids,"
        " status, created_at) VALUES (?, ?, ?, ?, ?, 'outstanding', ?)",
        (
            delivery_id,
            rows[0]["run_id"],
            mailbox,
            consumer_generation,
            json.dumps([row["id"] for row in rows]),
            int(clock()),
        ),
    )
    delivery = get_delivery(conn, delivery_id) or {}
    return {
        "delivery": delivery,
        "messages": _messages(conn, delivery["message_ids"]),
        "replayed": False,
    }


def take_delivery(
    conn: sqlite3.Connection,
    mailbox: str,
    consumer_generation: int,
    limit: int = BATCH_LIMIT,
    *,
    wake_types: Sequence[str] | None = None,
    run_id: str | None = None,
    clock: Clock = time.time,
) -> dict | None:
    """What `check` does: the batch of `get_or_create_delivery`, taken at once.

    The messages become read and the Delivery `acknowledged`. `None` when the mailbox is empty.
    """
    with savepoint(conn):
        batch = get_or_create_delivery(
            conn, mailbox, consumer_generation, limit,
            wake_types=wake_types, run_id=run_id, clock=clock,
        )
        if batch is None:
            return None
        _acknowledge(conn, batch["delivery"], clock)
    batch["delivery"] = get_delivery(conn, batch["delivery"]["id"]) or {}
    return batch


def acknowledge_delivery(
    conn: sqlite3.Connection,
    delivery_id: str,
    mailbox: str,
    consumer_generation: int,
    *,
    run_id: str | None = None,
    clock: Clock = time.time,
) -> dict:
    """Take a Delivery the reader was handed: its messages become read. Repeating is a no-op
    (`duplicate`). Returns `{"delivery", "duplicate"}`.

    `stale_delivery` when the id is no Delivery of this mailbox; `consumer_fenced` when the
    Delivery was fenced or belongs to another generation.
    """
    _require_consumer(conn, mailbox, consumer_generation, run_id)
    delivery = get_delivery(conn, delivery_id)
    if delivery is None or delivery["mailbox"] != mailbox:
        raise OrchestrationError(
            "stale_delivery",
            texts.DELIVERY_STALE.format(delivery_id=delivery_id),
            {"delivery_id": delivery_id, "mailbox": mailbox},
        )
    if delivery["consumer_generation"] != consumer_generation or delivery["status"] == "fenced":
        raise _fenced(mailbox)
    if delivery["status"] == "acknowledged":
        return {"delivery": delivery, "duplicate": True}
    _acknowledge(conn, delivery, clock)
    return {"delivery": get_delivery(conn, delivery_id) or {}, "duplicate": False}


def fence_deliveries(conn: sqlite3.Connection, run_id: str) -> int:
    """Fence the `outstanding` Delivery of the Run's own mailbox (`run:<id>`) and return how many.

    Called when the Run changes consumer. The messages of a fenced Delivery stay unread, so
    whoever reads the Run next is handed them again. Worker mailboxes are not touched.
    """
    fenced = conn.execute(
        "UPDATE orch_deliveries SET status = 'fenced' WHERE mailbox = ? AND status = 'outstanding'",
        (f"run:{run_id}",),
    )
    return fenced.rowcount


# --- Delivery to a conversation -------------------------------------------------------------------


def queue_chat_send(
    conn: sqlite3.Connection, mailbox: str, message_id: str, session_id: str
) -> str:
    """Queue `message_id` to be handed to the conversation `session_id`, and return the id of
    that send. The id derives from the message and the session, so queuing again is a no-op
    (whatever state the first send reached)."""
    operation_id = "op_" + hashlib.sha256(f"{message_id}\0{session_id}".encode()).hexdigest()[:24]
    conn.execute(
        "INSERT INTO orch_chat_sends (mailbox, message_id, session_id, operation_id, state)"
        " VALUES (?, ?, ?, ?, 'queued') ON CONFLICT(operation_id) DO NOTHING",
        (mailbox, message_id, session_id, operation_id),
    )
    return operation_id


def queue_unread_cards(conn: sqlite3.Connection, mailbox: str, session_id: str) -> int:
    """Queue, for the conversation `session_id` that now reads `mailbox`, a card for each unread
    message there (heartbeats open no turn). What the conversation was owed before is its to read
    now, as new mail would be: a send it had taken back (`retracted`, because the mailbox was not
    its own then) is queued again. Returns how many messages have a card waiting."""
    rows = conn.execute(
        "SELECT id FROM orch_messages WHERE to_address = ? AND read = 0 AND type <> 'heartbeat'"
        " ORDER BY sequence",
        (mailbox,),
    ).fetchall()
    for row in rows:
        operation_id = queue_chat_send(conn, mailbox, row["id"], session_id)
        conn.execute(
            "UPDATE orch_chat_sends SET state = 'queued' WHERE operation_id = ? AND state = 'retracted'",
            (operation_id,),
        )
    return len(rows)


def pending_chat_sends(conn: sqlite3.Connection, session_id: str) -> list[dict]:
    """The sends of a session that have not reached the chat yet (`queued` or `offered`), in mail
    order."""
    rows = conn.execute(
        "SELECT s.* FROM orch_chat_sends s JOIN orch_messages m ON m.id = s.message_id"
        " WHERE s.session_id = ? AND s.state IN ('queued', 'offered') ORDER BY m.sequence",
        (session_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def mark_chat_send(
    conn: sqlite3.Connection, operation_id: str, state: str, *, card_sha256: str | None = None
) -> dict:
    """Move a send to `queued`, `offered`, `delivered` or `retracted`.

    `delivered` and `retracted` are final: another state is a `lifecycle_conflict`.
    `card_sha256` (the hash of the card's text, see `origin`) is saved with the move when given.
    """
    if state not in CHAT_SEND_STATES:
        raise OrchestrationError(
            "invalid_argument", texts.CHAT_SEND_STATE_INVALID.format(state=state), {"state": state}
        )
    row = conn.execute(
        "SELECT * FROM orch_chat_sends WHERE operation_id = ?", (operation_id,)
    ).fetchone()
    if row is None:
        raise OrchestrationError(
            "invalid_argument",
            texts.CHAT_SEND_NOT_FOUND.format(operation_id=operation_id),
            {"operation_id": operation_id},
        )
    if state not in _CHAT_SEND_EDGES[row["state"]]:
        raise OrchestrationError(
            "lifecycle_conflict",
            texts.CHAT_SEND_CONFLICT.format(operation_id=operation_id, row_state=row['state'], state=state),
            {"kind": "chat_send", "id": operation_id, "from": row["state"], "to": state},
        )
    conn.execute("UPDATE orch_chat_sends SET state = ? WHERE operation_id = ?", (state, operation_id))
    if card_sha256 is not None:
        conn.execute(
            "UPDATE orch_chat_sends SET card_sha256 = ? WHERE operation_id = ?",
            (card_sha256, operation_id),
        )
    return dict(
        conn.execute("SELECT * FROM orch_chat_sends WHERE operation_id = ?", (operation_id,)).fetchone()
    )


def retract_for_messages(conn: sqlite3.Connection, message_ids: Iterable[str]) -> list[dict]:
    """Take back the sends of these messages that never reached the chat (`queued` or
    `offered`), as `retracted`, and return those rows (a delivered card cannot be taken back)."""
    ids = list(message_ids)
    retracted: list[dict] = []
    with savepoint(conn):
        for start in range(0, len(ids), _SQL_VARIABLES):
            batch = ids[start : start + _SQL_VARIABLES]
            rows = conn.execute(
                f"SELECT * FROM orch_chat_sends WHERE state IN ('queued', 'offered')"
                f" AND message_id IN ({_marks(batch)})",
                batch,
            ).fetchall()
            for row in rows:
                conn.execute(
                    "UPDATE orch_chat_sends SET state = 'retracted' WHERE operation_id = ?",
                    (row["operation_id"],),
                )
                retracted.append({**dict(row), "state": "retracted"})
    return retracted


# --- Internals ---------------------------------------------------------------------------------------


def _acknowledge(conn: sqlite3.Connection, delivery: dict, clock: Clock) -> None:
    ids = delivery["message_ids"]
    with savepoint(conn):
        for start in range(0, len(ids), _SQL_VARIABLES):
            batch = ids[start : start + _SQL_VARIABLES]
            conn.execute(f"UPDATE orch_messages SET read = 1 WHERE id IN ({_marks(batch)})", batch)
        conn.execute(
            "UPDATE orch_deliveries SET status = 'acknowledged', acknowledged_at = ? WHERE id = ?",
            (int(clock()), delivery["id"]),
        )
        # Read here, so the card still waiting to be handed to the chat is obsolete.
        retract_for_messages(conn, ids)


def _require_consumer(
    conn: sqlite3.Connection, mailbox: str, generation: int, run_id: str | None = None
) -> None:
    """The generation of the reader must be the current one of the Run (`run:<id>`) or of the
    Dispatch (`dispatch:<id>`) the mailbox belongs to. A worker mailbox can only be read while
    its Dispatch is active (a settled worker has no mail to take, and its unread mail is what a
    follow-up continues with) and, when `run_id` is given, of that Run. Other addresses have no
    generation."""
    kind, _, key = mailbox.partition(":")
    if kind == "run":
        row = conn.execute("SELECT consumer_generation FROM orch_runs WHERE id = ?", (key,)).fetchone()
        if row is None:
            raise OrchestrationError(
                "run_not_found", texts.RUN_NOT_FOUND.format(run_id=key), {"run_id": key}
            )
        if run_id is not None and run_id != key:
            raise _fenced(mailbox)
    elif kind == "dispatch":
        row = conn.execute(
            "SELECT run_id, consumer_generation FROM orch_dispatches"
            " WHERE id = ? AND status IN ('pending', 'dispatched')",
            (key,),
        ).fetchone()
        if row is None or (run_id is not None and row["run_id"] != run_id):
            raise _fenced(mailbox)
    else:
        return
    if row["consumer_generation"] != generation:
        raise _fenced(mailbox)


def _fenced(mailbox: str) -> OrchestrationError:
    return OrchestrationError(
        "consumer_fenced",
        texts.MAILBOX_FENCED.format(mailbox=mailbox),
        {"mailbox": mailbox},
    )


def _messages(conn: sqlite3.Connection, ids: list[str]) -> list[dict]:
    """The messages of a Delivery, in the order it lists them."""
    found: dict[str, dict] = {}
    for start in range(0, len(ids), _SQL_VARIABLES):
        batch = ids[start : start + _SQL_VARIABLES]
        rows = conn.execute(
            f"SELECT * FROM orch_messages WHERE id IN ({_marks(batch)})", batch
        ).fetchall()
        found.update({row["id"]: dict(row) for row in rows})
    return [found[i] for i in ids if i in found]


def _delivery(row: sqlite3.Row) -> dict:
    delivery = dict(row)
    delivery["message_ids"] = json.loads(delivery["message_ids"])
    return delivery


def _marks(values: Sequence) -> str:
    return ", ".join("?" for _ in values)


def _clamp(limit: int, ceiling: int) -> int:
    return max(1, min(int(limit), ceiling))


def sender_names(conn: sqlite3.Connection, addresses: list[str]) -> dict[str, str]:
    """The names the Maestro knows for these senders, by address: a conversation of a bot's folder
    (`maestro_session_id:<id>` of a bot's chat) is that bot (RB `homeBotName`). From the database
    only: the address is the Maestro's own record of who wrote, never what the message says."""
    ids = {
        address[len(SESSION_PREFIX):]: address
        for address in set(addresses)
        if isinstance(address, str) and address.startswith(SESSION_PREFIX)
    }
    if not ids:
        return {}
    marks = ",".join("?" for _ in ids)
    rows = conn.execute(
        "SELECT s.session_id, b.name FROM sessions s JOIN bots b ON b.project_id = s.project_id"
        f" WHERE s.session_id IN ({marks})",
        list(ids),
    ).fetchall()
    return {ids[row["session_id"]]: row["name"] for row in rows}


def bot_request_ids(conn: sqlite3.Connection, message_ids: list[str]) -> set[str]:
    """Which of the messages are requests between bots the Maestro recorded (`bot_requests`): the
    only ones whose payload may name their sender."""
    if not message_ids:
        return set()
    marks = ",".join("?" for _ in message_ids)
    rows = conn.execute(
        f"SELECT message_id FROM bot_requests WHERE message_id IN ({marks})", message_ids
    ).fetchall()
    return {row["message_id"] for row in rows}
