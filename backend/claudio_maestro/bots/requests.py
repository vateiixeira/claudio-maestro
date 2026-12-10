"""Mail between bots and chats: `send --to bot:<name|id>` on the orchestration's mail (RB D.2.2,
D.2.3, D.3.2, SPEC 4.8).

A send to a bot is mail like any other (`orch_messages`, with its card queued for the chat that
reads it) plus a row in `bot_requests` that follows the request until it ends: `open` (written),
`read` (the turn that took it ended), then `answered` (the bot replied), `unanswered` (it ended
without a reply: for a handoff when the turn ends, for a question when the chat is idle and nothing
would wake it, see `reconcile_questions`), `failed` (its turn failed) or `dropped` (nobody will read
it: the bot was paused or deleted, or a new Home Chat replaced the chat). The sender is told by a
notice of the Maestro (`maestro:<bot>`), once, when the request ends without an answer; the notice
and the end are written in the same transaction.

A status from a bot to a bot is no request: it is recorded on an item of the sender (`status_note`).
`--item <n>` addresses the chat that owns an item of the receiving bot.

What reaches the receiving bot: the message, whose payload is `{"botRequest": {...}}`, the view
of the request. The key is the Maestro's alone: `send` takes `botRequest` out of any `--payload` an
agent writes, and the banner trusts the key (to name the sender) only for a message that has a row
in `bot_requests`. No function here commits; the caller owns the transaction.
"""

import json
import re
import sqlite3
from dataclasses import dataclass
from typing import Any

from claudio_maestro.bots import chats, store, texts
from claudio_maestro.bots import items_store as istore
from claudio_maestro.bots import items_texts as T
from claudio_maestro.bots.errors import BotError
from claudio_maestro.bots.store import Bot
from claudio_maestro.orchestration import texts as orchestration_texts
from claudio_maestro.orchestration.addressing import (
    ensure_unbound_run,
    session_address,
)
from claudio_maestro.orchestration.delivery import resolve_session
from claudio_maestro.orchestration.ids import new_id
from claudio_maestro.orchestration.store.dispatches import (
    ACTIVE_DISPATCH_STATES,
    CREATOR_HOPS,
    creator_line,
    latest_worker_dispatch,
)
from claudio_maestro.orchestration.store.messages import (
    insert_message,
    retract_for_messages,
)

# A bot takes these kinds of mail from outside itself (RB `BOT_REQUEST_PURPOSES`).
PURPOSES = ("status", "handoff", "question")
# `--chat new` opens a chat for a job or a question, never for information.
NEW_CHAT_PURPOSES = ("handoff", "question")
NEW_CHAT = "new"
# `bot_requests.state` of the requests nobody has settled yet.
UNSETTLED = ("open", "read")
# What `bot_requests.reason` says when the request ended another way.
REASON_PAUSED = "paused"
REASON_DELETED = "deleted"
REASON_SENDER_DELETED = "sender_deleted"
REASON_ENDED = "ended"
# The sender of what the Maestro tells by itself, as `delivery.SYSTEM_SENDER_PREFIX`.
NOTICE_SENDER = "maestro:"
TITLE_MAX = 80
# A sender's share of a title, so the subject always has room.
TITLE_SENDER_MAX = 40
# How many ids one read of the helpers of a level takes (SQLite bounds its variables).
_IN_BATCH = 500

_USAGE_LIMIT = "usage_limit"


# --- Who sends, who receives -----------------------------------------------------------------


@dataclass(frozen=True)
class Acting:
    """Who a send is for. A worker acts for the chat that started it (up its line of creators), so
    for a bot's worker `session_id` is the bot's chat and `worker` is true. `session_id` is the
    sender's own chat for anyone else; `bot_id` is the bot it acts for, if any."""

    session_id: str | None
    bot_id: str | None
    worker: bool = False


@dataclass(frozen=True)
class Recipient:
    """Where a request lands: the bot and the chat (None for `--chat new`: the chat is made when
    the request is stored)."""

    bot: Bot
    session_id: str | None
    new_chat: bool


def dispatch_chain(conn: sqlite3.Connection, session_id: str) -> list[dict]:
    """The Dispatches of a worker conversation, from its own up through the Dispatches that started
    them (`creator_line`); empty for a conversation that is no worker. Only Dispatches `worker-start`
    made count (the `orch_workers` row), at the start and up the line: one sent to an existing chat
    (`dispatch --to session:`) makes it no worker, and the chat that holds it acts by itself, as in
    Orca, where only a structured worker acts for the bot that started it (`isBotOwnChat`, as
    `items.writer` and `items._was_worker` read it)."""
    dispatch = latest_worker_dispatch(conn, session_id, active=True)
    if dispatch is None:
        return []
    return creator_line(conn, dispatch, workers_only=True).dispatches


def acting_sender(conn: sqlite3.Connection, session_id: str | None) -> Acting:
    """Who `session_id` sends for (RB `readOwnActingSender`)."""
    if session_id is None:
        return Acting(None, None)
    chain = dispatch_chain(conn, session_id)
    if not chain:
        bot = store.bot_of_session(conn, session_id)
        return Acting(session_id, bot.id if bot else None)
    creator_session = chain[-1].get("creator_session_id")
    bot = store.bot_of_session(conn, creator_session) if creator_session else None
    if bot is None:
        # A worker of a chat that is no bot's, or whose starter is unknown: the owner's own.
        return Acting(session_id, None)
    return Acting(creator_session, bot.id, worker=True)


def sender_route(conn: sqlite3.Connection, session_id: str, clock: Any) -> tuple[str, str]:
    """`(from address, run id)` of the mail `session_id` sends: its own address and Run, as `send`
    writes them (the placeholder Run when it has none)."""
    from claudio_maestro.orchestration import Unit
    from claudio_maestro.orchestration.access import identify
    from claudio_maestro.orchestration.rpc_mail import sender_address, sender_run_id

    sender = identify(conn, session_id)
    return sender_address(sender), sender_run_id(Unit(conn, clock, None), sender)  # type: ignore[arg-type]


def check_request(
    *, chat: str | None, item: str | None, type: str | None, from_worker: bool
) -> None:
    """The refusals that depend on the request alone, not on the bot or its chats (the same ones
    `resolve_recipient` raises): they come before anything is made for it, as a Home Chat."""
    if chat is not None and item is not None:
        raise BotError("invalid_argument", texts.REQUEST_CHAT_AND_ITEM)
    if chat == NEW_CHAT and type not in NEW_CHAT_PURPOSES:
        raise BotError("invalid_argument", texts.REQUEST_CHAT_NEW_ONLY)
    if type not in PURPOSES:
        raise BotError("bot_request_type", texts.REQUEST_TYPE_REFUSED)
    if from_worker and type == "handoff":
        raise BotError("bot_request_worker", texts.REQUEST_WORKER_HANDOFF)


def resolve_recipient(
    conn: sqlite3.Connection,
    ref: str,
    *,
    chat: str | None,
    sender_session: str | None,
    bots_enabled: bool,
    type: str | None = None,
    from_worker: bool = False,
    item: str | None = None,
    recorded: bool = False,
) -> Recipient:
    """The bot named by `ref` (its name or id) and the chat the request lands in, or `BotError`
    with one of `invalid_argument`, `bots_disabled`, `bot_not_found`, `bot_chat_not_found`,
    `bot_self`, `bot_paused`, `bot_request_type` or `bot_request_worker`.

    `chat` is a chat id (`chat:<id>`, or the bare id) or `new`; without it the request lands in the
    Home Chat. `item` (an item number) lands in the chat that owns the item, the Home Chat when that
    one is closed or gone; the item must be the bot's own (`REQUEST_ITEM_OTHER_BOT`). A chat the bot
    closed takes no mail: it goes to the Home Chat (RB D.1.4). `sender_session` is the chat the
    sender acts from (see `Acting`), so that a chat cannot mail itself; `type` is the kind of mail,
    `from_worker` whether the sender is a bot's worker. `recorded` is a status that is written on an
    item of the sender instead of delivered: it lands in no chat, so a bot with no Home Chat is no
    refusal."""
    if chat is not None and item is not None:
        raise BotError("invalid_argument", texts.REQUEST_CHAT_AND_ITEM)
    if chat == NEW_CHAT and type not in NEW_CHAT_PURPOSES:
        raise BotError("invalid_argument", texts.REQUEST_CHAT_NEW_ONLY)
    if not bots_enabled:
        raise BotError("bots_disabled", texts.REQUEST_BOTS_DISABLED)
    bot = store.find_bot(conn, ref)
    if bot is None:
        raise BotError("bot_not_found", texts.REQUEST_BOT_NOT_FOUND.format(ref=ref), {"ref": ref})
    new_chat = chat == NEW_CHAT
    session_id: str | None = None
    if item is not None:
        record = istore.resolve(conn, item)
        if record["owner_bot_id"] != bot.id:
            raise BotError(
                "invalid_argument", T.REQUEST_ITEM_OTHER_BOT.format(n=record["number"], bot=bot.name)
            )
        session_id = chats.mail_session(conn, bot, record["chat_id"])
    elif not new_chat:
        if chat is not None:
            session_id = chats.mail_session(conn, bot, chats.chat_session(conn, bot, chat))
        elif bot.chat_session_id:
            session_id = chats.mail_session(conn, bot, bot.chat_session_id)
        elif not recorded:
            raise BotError(
                "bot_chat_not_found", chats.NO_HOME_CHAT.format(name=bot.name), {"bot": bot.id}
            )
    if session_id is not None and session_id == sender_session:
        text = texts.REQUEST_SELF_WORKER if from_worker else texts.REQUEST_SELF
        raise BotError("bot_self", text, {"bot": bot.id})
    if bot.paused:
        raise BotError(
            "bot_paused", texts.REQUEST_BOT_PAUSED.format(name=bot.name), {"bot": bot.id}
        )
    if type not in PURPOSES:
        raise BotError("bot_request_type", texts.REQUEST_TYPE_REFUSED)
    if from_worker and type == "handoff":
        raise BotError("bot_request_worker", texts.REQUEST_WORKER_HANDOFF)
    return Recipient(bot, session_id, new_chat)


# --- What each side reads --------------------------------------------------------------------


def clip_at_word(value: str, limit: int) -> str:
    """At most `limit` characters, cut at the last word break with `…` when it does not fit; one
    word longer than the limit is cut inside it. Whitespace is folded into single spaces."""
    line = " ".join(value.split())
    if len(line) <= limit:
        return line
    room = line[: max(limit - 1, 0)]
    last_space = len(room) if line[len(room): len(room) + 1] == " " else room.rfind(" ")
    cut = room[:last_space] if last_space > len(room) / 2 else room
    return re.sub(r"[\s,;:–—-]+$", "", cut.rstrip()) + "…"


def sender_name(conn: sqlite3.Connection, acting: Acting) -> str:
    """Who sent it, as the receiving bot reads it (RB `botRequestSenderName`)."""
    bot = store.get_bot(conn, acting.bot_id) if acting.bot_id else None
    if bot is None:
        return texts.SENDER_OWNER_AGENT
    return texts.SENDER_WORKER.format(bot=bot.name) if acting.worker else bot.name


def chat_title(acting_bot_id: str | None, sender: str, bot_id: str, subject: str) -> str:
    """The title of a chat `--chat new` starts (RB `botRequestChatTitle`): the subject alone when
    the bot sends it to itself, else who sent it first. Cut on a word."""
    if acting_bot_id == bot_id:
        return clip_at_word(subject, TITLE_MAX)
    head = clip_at_word(sender, TITLE_SENDER_MAX) + ": "
    return head + clip_at_word(subject, TITLE_MAX - len(head))


def request_view(purpose: str, message_id: str, sender: str) -> dict[str, str]:
    """What the receiving bot reads beside the request (RB `botRequestView`)."""
    view = {
        "type": purpose,
        "from": sender,
        "for": texts.ASKER_OWNER,
        "kind": texts.REQUEST_KIND[purpose],
    }
    if purpose == "status":
        view["next"] = texts.REQUEST_STATUS_NEXT
        return view
    view["answer"] = texts.REQUEST_ANSWER.format(message_id=message_id)
    view["answerAppears"] = texts.REQUEST_ANSWER_APPEARS[purpose].format(sender=sender)
    return view


def sent_next(purpose: str, bot_name: str, *, held: str | None = None) -> str:
    """The sender's receipt once the request is sent. `held` names the chat (`Home Chat` or
    `chat <id>`) when a usage limit holds it: the request waits there (RB `heldChatSentNext`)."""
    if held is not None:
        return texts.REQUEST_HELD_USAGE_LIMIT.format(chat=held, bot=bot_name)
    return texts.REQUEST_SENT[purpose].format(bot=bot_name)


def held_chat_label(recipient: Recipient, session_id: str) -> str:
    """How the receipt names the chat that holds the request."""
    if session_id == recipient.bot.chat_session_id:
        return texts.REQUEST_HELD_HOME_CHAT
    return texts.REQUEST_HELD_CHAT.format(chat=f"{chats.CHAT_ID_PREFIX}{session_id}")


def usage_limited(facts: dict[str, Any] | None) -> bool:
    """Whether the facts of a conversation (`SessionManager.worker_facts`) say it stopped at the
    usage limit: the mail waits there until the chat continues."""
    if not facts:
        return False
    return bool(facts.get("usage_limited")) or (
        facts.get("state") == "error" and facts.get("error_kind") == _USAGE_LIMIT
    )


# --- Sending ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Sent:
    message: dict
    recipient: Recipient
    session_id: str


def admit(
    conn: sqlite3.Connection,
    *,
    recipient: Recipient,
    session_id: str,
    acting: Acting,
    sender_session: str,
    from_address: str,
    run_id: str,
    purpose: str,
    subject: str,
    body: str,
    priority: str,
    thread_id: str | None,
    now: int,
    clock: Any,
    message_id: str | None = None,
) -> Sent:
    """Write the request: the message (which the caller wakes: `unit.wake`) and its `bot_requests`
    row. `session_id` is the chat it lands in (the recipient's, or the one just made for
    `--chat new`). `message_id` names it when its id says what it is for (the request of an item
    made `--for` another bot, `msg_item_<uid>`)."""
    message_id = message_id or new_id("msg")
    view = request_view(purpose, message_id, sender_name(conn, acting))
    message = insert_message(
        conn, run_id=run_id, from_address=from_address, to_address=session_address(session_id),
        subject=subject, body=body, type=purpose, priority=priority, thread_id=thread_id,
        payload=json.dumps({"botRequest": view}, ensure_ascii=False), message_id=message_id,
        clock=clock,
    )
    conn.execute(
        "INSERT INTO bot_requests (message_id, run_id, from_address, from_session_id, from_bot_id,"
        " from_worker, to_bot_id, to_bot_name, to_session_id, type, subject, state, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?)",
        (message_id, run_id, from_address, sender_session, acting.bot_id, int(acting.worker),
         recipient.bot.id, recipient.bot.name, session_id, purpose, subject, now),
    )
    return Sent(message, recipient, session_id)


# --- Answering -------------------------------------------------------------------------------


def record_answer(conn: sqlite3.Connection, original_id: str, now: int) -> dict | None:
    """The reply to `original_id` is the answer to a request: the request is `answered` (once; a
    later reply is an answer too, but only the first ends it) and what the sender reads beside the
    reply is returned (RB `botAnswerView`). None for a reply to other mail."""
    row = conn.execute("SELECT * FROM bot_requests WHERE message_id = ?", (original_id,)).fetchone()
    if row is None:
        return None
    conn.execute(
        "UPDATE bot_requests SET state = 'answered', settled_at = ? WHERE message_id = ?"
        " AND state IN ('open', 'read', 'unanswered')",
        (now, original_id),
    )
    purpose = row["type"]
    view = {
        "from": row["to_bot_name"],
        "answers": texts.REQUEST_ANSWER_ANSWERS.get(purpose, texts.REQUEST_YOUR.get(purpose, purpose)),
        "next": texts.REQUEST_ANSWER_NEXT.get(purpose, "").format(asker=texts.ASKER_OWNER),
    }
    return {"requestId": original_id, "botAnswer": view}


# --- Telling the sender ------------------------------------------------------------------------


def _who(conn: sqlite3.Connection, row: sqlite3.Row | dict) -> str:
    """Whom the sender tells that the bot could not take it: the owner, or the bot whose worker
    sent it (the answer goes to the worker)."""
    if row["from_worker"] and row["from_bot_id"]:
        bot = store.get_bot(conn, row["from_bot_id"])
        if bot is not None:
            return bot.name
    return texts.ASKER_OWNER


def _reachable(conn: sqlite3.Connection, row: sqlite3.Row | dict, now: int) -> tuple[str, str] | None:
    """`(mailbox, run id)` a notice to the sender of the request goes to: where it came from while
    that is read by someone, else the sender's own conversation; None when the sender is gone."""
    mailbox = None
    if resolve_session(conn, row["from_address"]) is not None:
        mailbox = row["from_address"]
    elif row["from_session_id"] and conn.execute(
        "SELECT 1 FROM sessions WHERE session_id = ?", (row["from_session_id"],)
    ).fetchone():
        mailbox = session_address(row["from_session_id"])
    if mailbox is None:
        return None
    run_id = row["run_id"]
    if not run_id or conn.execute("SELECT 1 FROM orch_runs WHERE id = ?", (run_id,)).fetchone() is None:
        run_id = ensure_unbound_run(conn, now)
    return mailbox, run_id


def _notice(
    conn: sqlite3.Connection, row: sqlite3.Row | dict, text: str, tag: str, now: int, clock: Any
) -> dict | None:
    """The notice of `text` to the sender of the request, written once (its id derives from the
    request and the `tag`). None when nobody is left to read it."""
    target = _reachable(conn, row, now)
    if target is None:
        return None
    mailbox, run_id = target
    original = conn.execute(
        "SELECT thread_id FROM orch_messages WHERE id = ?", (row["message_id"],)
    ).fetchone()
    thread_id = (original["thread_id"] if original else None) or row["message_id"]
    return insert_message(
        conn, run_id=run_id, from_address=f"{NOTICE_SENDER}{row['to_bot_id']}", to_address=mailbox,
        subject=orchestration_texts.REPLY_PREFIX + row["subject"], body=text, type="status",
        thread_id=thread_id, reply_to=row["message_id"],
        message_id=f"notice_{tag}_{row['message_id']}", clock=clock,
    )


def _failed_text(conn: sqlite3.Connection, row: sqlite3.Row | dict, reason: str | None) -> str:
    bot = row["to_bot_name"]
    if reason:
        failed = texts.REQUEST_FAILED_TURN.format(bot=bot, reason=reason.strip().rstrip("."))
    else:
        failed = texts.REQUEST_FAILED_TURN_NO_REASON.format(bot=bot)
    return texts.REQUEST_FAILED.format(
        failed=failed, to_your=_to_your(row["type"]), who=_who(conn, row), bot=bot
    )


def _your(purpose: str) -> str:
    return texts.REQUEST_YOUR.get(purpose, purpose)


def _to_your(purpose: str) -> str:
    return texts.REQUEST_TO_YOUR.get(purpose, purpose)


def finish_drops(conn: sqlite3.Connection, rows: list[dict]) -> None:
    """Nobody will read the dropped requests: their messages count as read and their cards that
    never reached a chat are taken back (the chat never starts a turn on them)."""
    ids = [row["message_id"] for row in rows]
    if not ids:
        return
    marks = ",".join("?" for _ in ids)
    conn.execute(f"UPDATE orch_messages SET read = 1 WHERE id IN ({marks}) AND read = 0", ids)
    retract_for_messages(conn, ids)


def tell_dropped(
    conn: sqlite3.Connection, rows: list[dict], *, now: int, clock: Any
) -> list[dict]:
    """The senders of requests that were `dropped` (`reason` says why) are told, and the requests
    are closed (`finish_drops`). A sender that is gone, or a request that awaits no answer
    (status), is told nothing. The notices written are returned: the caller wakes them."""
    finish_drops(conn, rows)
    written = []
    for row in rows:
        template = texts.REQUEST_DROPPED.get(row["reason"] or "")
        if template is None or row["type"] == "status":
            continue
        text = template.format(
            bot=row["to_bot_name"], your=_your(row["type"]), who=_who(conn, row)
        )
        message = _notice(conn, row, text, "dropped", now, clock)
        if message is not None:
            written.append(message)
    return written


def _drop(
    conn: sqlite3.Connection, rows: list[sqlite3.Row], reason: str, now: int
) -> list[dict]:
    dropped = []
    for row in rows:
        conn.execute(
            "UPDATE bot_requests SET state = 'dropped', reason = ?, settled_at = ?"
            " WHERE message_id = ?",
            (reason, now, row["message_id"]),
        )
        dropped.append({**dict(row), "state": "dropped", "reason": reason, "settled_at": now})
    return dropped


def drop_unread(conn: sqlite3.Connection, bot_id: str, reason: str, now: int) -> list[dict]:
    """The requests to the bot's chats that no chat has read yet become `dropped` with `reason`
    (the bot was paused: RB `dropUnreadBotRequests`); the rows as they now are are returned, to tell
    their senders (`tell_dropped`). A request the chat is reading now stays: its turn settles it."""
    rows = conn.execute(
        "SELECT b.* FROM bot_requests b JOIN orch_messages m ON m.id = b.message_id"
        " WHERE b.to_bot_id = ? AND b.state = 'open' AND m.read = 0 ORDER BY b.created_at, b.message_id",
        (bot_id,),
    ).fetchall()
    dropped = _drop(conn, rows, reason, now)
    finish_drops(conn, dropped)
    return dropped


def drop_for_deletion(conn: sqlite3.Connection, bot_id: str, now: int) -> list[dict]:
    """The bot is being deleted. What it was asked and did not settle becomes `dropped` with
    `deleted`: the rows are returned, to tell their senders. What it asked others and they have
    not settled becomes `dropped` with `sender_deleted`: nobody is told, and the requests that were
    still unread never reach their chats."""
    asked = conn.execute(
        "SELECT * FROM bot_requests WHERE to_bot_id = ? AND state IN ('open', 'read')"
        " ORDER BY created_at, message_id",
        (bot_id,),
    ).fetchall()
    dropped = _drop(conn, asked, REASON_DELETED, now)
    finish_drops(conn, dropped)
    sent = conn.execute(
        "SELECT * FROM bot_requests WHERE from_bot_id = ? AND state IN ('open', 'read')",
        (bot_id,),
    ).fetchall()
    finish_drops(conn, _drop(conn, sent, REASON_SENDER_DELETED, now))
    return dropped


# --- The end of a turn -----------------------------------------------------------------------


def _live_workers(conn: sqlite3.Connection, session_id: str) -> bool:
    """The chat started workers that still run, or helpers of theirs, however far down (as the Orca's
    `linkedDispatches`): the report of a worker wakes the chat again, still on its requests, and a
    helper still running keeps the one that started it from being the last word. The line is followed
    level by level, a batch of reads each, up to `CREATOR_HOPS` levels."""
    rows = conn.execute(
        "SELECT id, status FROM orch_dispatches WHERE creator_session_id = ?", (session_id,)
    ).fetchall()
    seen: set[str] = set()
    for _ in range(CREATOR_HOPS):
        fresh = [row for row in rows if row["id"] not in seen]
        if any(row["status"] in ACTIVE_DISPATCH_STATES for row in fresh):
            return True
        seen.update(row["id"] for row in fresh)
        if not fresh:
            return False
        for start in range(0, len(fresh), _IN_BATCH):
            ids = [row["id"] for row in fresh[start:start + _IN_BATCH]]
            found = conn.execute(
                "SELECT id, status FROM orch_dispatches WHERE creator_dispatch_id IN (%s)"
                % ",".join("?" for _ in ids),
                ids,
            ).fetchall()
            if start == 0:
                rows = list(found)
            else:
                rows += found
    return False


# The requests the end of a turn of the chat settles: read (their card reached the chat whole, or was
# handed to it and the delivery has not marked it yet), and either never settled or a handoff its
# workers still kept open.
_TURN_READ_OFFERED = (
    "SELECT b.* FROM bot_requests b JOIN orch_messages m ON m.id = b.message_id"
    " WHERE b.to_session_id = ?"
    " AND (m.read = 1 OR EXISTS (SELECT 1 FROM orch_chat_sends s WHERE s.message_id = b.message_id"
    " AND s.session_id = b.to_session_id AND s.state = 'offered'))"
    " AND (b.state = 'open' OR (b.state = 'read' AND b.type = 'handoff'))"
)
# The same, without the cards handed to the chat and not yet marked read.
_TURN_READ_MARKED = (
    "SELECT b.* FROM bot_requests b JOIN orch_messages m ON m.id = b.message_id"
    " WHERE b.to_session_id = ? AND m.read = 1"
    " AND (b.state = 'open' OR (b.state = 'read' AND b.type = 'handoff'))"
)
_TURN_READ = _TURN_READ_OFFERED


def read_by_turn(conn: sqlite3.Connection, session_id: str, *, offered: bool = True) -> list[str]:
    """The message ids of the requests the turn of the chat that just ended read: what its end
    settles (`settle_turn(only=...)`), and nothing a later turn reads. With `offered` false only the
    messages already marked read count: a turn left open that is closed because the next message
    was just taken has not read the card of that message, which is handed to the chat and not yet
    marked."""
    query = _TURN_READ_OFFERED if offered else _TURN_READ_MARKED
    return [
        row["message_id"]
        for row in conn.execute(query + " ORDER BY b.created_at, b.message_id", (session_id,))
    ]


def settle_turn(
    conn: sqlite3.Connection,
    session_id: str,
    *,
    failed: bool = False,
    reason: str | None = None,
    now: int,
    clock: Any,
    only: list[str] | None = None,
) -> list[dict]:
    """The turn of a bot's chat ended: the requests it read (their messages are read, and no reply
    answered them) end, and their senders are told (RB `settleBotRequests`). A handoff the bot
    read and did not answer is `unanswered`: the job is still the bot's. A question it did not
    answer is left `read`: whether it went unanswered is for the reconciler of questions
    (`reconcile_questions`, RB D.3.2). A turn that `failed` makes both `failed` (with `reason`, as the
    chat words it), but only the ones it read itself. `only` (from `read_by_turn` at the end of the
    turn) keeps it to what that turn read: a later turn's reading is that turn's to settle. While the
    chat has workers running nothing ends: they report to it, still on these requests. The notices
    written are returned: the caller wakes them."""
    if only is not None and not only:
        return []
    restrict = ""
    params: list[Any] = [session_id]
    if only is not None:
        restrict = " AND b.message_id IN (%s)" % ",".join("?" for _ in only)
        params += only
    rows = conn.execute(
        _TURN_READ + restrict + " ORDER BY b.created_at, b.message_id", params
    ).fetchall()
    if not rows:
        return []
    conn.execute(
        "UPDATE bot_requests SET state = 'read', read_at = COALESCE(read_at, ?)"
        " WHERE message_id IN (%s) AND state = 'open'" % ",".join("?" for _ in rows),
        [now, *(row["message_id"] for row in rows)],
    )
    if _live_workers(conn, session_id):
        return []
    written = []
    for row in rows:
        if failed:
            outcome, why = "failed", reason
            text = _failed_text(conn, row, reason)
        elif row["type"] == "handoff":
            outcome, why = "unanswered", REASON_ENDED
            text = texts.REQUEST_UNANSWERED.format(bot=row["to_bot_name"])
        else:
            continue  # a question stays read
        conn.execute(
            "UPDATE bot_requests SET state = ?, reason = ?, settled_at = ? WHERE message_id = ?",
            (outcome, why, now, row["message_id"]),
        )
        message = _notice(conn, row, text, outcome, now, clock)
        if message is not None:
            written.append(message)
    return written


# --- The questions nobody answered -------------------------------------------------------------


def chats_with_read_questions(
    conn: sqlite3.Connection, session_id: str | None = None, *, except_bots: frozenset[str] = frozenset()
) -> list[tuple[str, str]]:
    """`(chat, bot id)` of the chats (`session_id` alone, when given) that read a question and have
    not settled it, but those of the bots in `except_bots` (being deleted: what they were asked is
    dropped, not ended)."""
    sql = "SELECT DISTINCT to_session_id, to_bot_id FROM bot_requests WHERE state = 'read' AND type = 'question'"
    params: list[str] = []
    if session_id is not None:
        sql += " AND to_session_id = ?"
        params.append(session_id)
    if except_bots:
        sql += " AND to_bot_id NOT IN (%s)" % ",".join("?" for _ in except_bots)
        params += sorted(except_bots)
    return [(row["to_session_id"], row["to_bot_id"]) for row in conn.execute(sql, params)]


def _card_waits(conn: sqlite3.Connection, session_id: str) -> bool:
    """A card of mail is queued for the chat (or handed to it and not yet marked): it will wake it.
    A card whose message was read another way wakes nobody."""
    return conn.execute(
        "SELECT 1 FROM orch_chat_sends s JOIN orch_messages m ON m.id = s.message_id"
        " WHERE s.session_id = ? AND s.state IN ('queued', 'offered') AND m.read = 0 LIMIT 1",
        (session_id,),
    ).fetchone() is not None


def _turn_possible(conn: sqlite3.Connection, session_id: str) -> bool:
    """A turn of the chat is open, or a message is held for it and about to go (`turn_context.hold`):
    either may still answer what it read. Read again inside the write that closes a question: the
    look at the loop may be a moment old."""
    return conn.execute(
        "SELECT 1 FROM bot_turns WHERE session_id = ? AND state = 'open'"
        " UNION ALL SELECT 1 FROM bot_session_context WHERE session_id = ? AND pending IS NOT NULL"
        " LIMIT 1",
        (session_id, session_id),
    ).fetchone() is not None


def _holds_questions(conn: sqlite3.Connection, session_id: str, closed: frozenset[str] | set[str]) -> bool:
    """Whether something may still answer what the chat read, so its questions stay open: a worker it
    started that still runs (its report comes back to the chat, closed or not, and a chat nobody
    reads again answers nothing itself), and for a chat still in use also a turn open or held and a
    card waiting for it."""
    if _live_workers(conn, session_id):
        return True
    return session_id not in closed and (_turn_possible(conn, session_id) or _card_waits(conn, session_id))


def undecided(
    conn: sqlite3.Connection, session_ids: list[str], closed: frozenset[str] | set[str] = frozenset()
) -> list[str]:
    """The chats among `session_ids` whose questions nothing holds open right now. The same look
    `reconcile_questions` takes in the write, made on a connection without the write lock: it only
    spares the write for the chats that would be left alone, and never decides."""
    return [chat for chat in session_ids if not _holds_questions(conn, chat, closed)]


def reconcile_questions(
    conn: sqlite3.Connection, session_ids: list[str], *, now: int, clock: Any,
    closed: frozenset[str] | set[str] = frozenset(),
) -> list[dict]:
    """The questions the given chats read and did not answer end as `unanswered` (RB D.3.2), and
    their senders are told. The caller says the chats are idle (no turn, nothing owed to the
    person) and looked at them a moment ago, so what may still wake a chat is read again here, in
    the write: no turn open or message held for it, no worker it started still running and no card
    waiting. A chat in `closed` (finished, discarded) is read by nobody again, so it has no turn or
    card to wait for, but the workers it started still hold its questions until they finish (as the
    Orca's `linkedWorking`). A turn that read a question and ended with a reply is `answered`
    already, so what is still `read` was not answered. In doubt it stays open: a later turn or
    report may still answer it. The notices written are returned: the caller wakes them."""
    written: list[dict] = []
    for session_id in session_ids:
        rows = conn.execute(
            "SELECT * FROM bot_requests WHERE to_session_id = ? AND state = 'read'"
            " AND type = 'question' ORDER BY created_at, message_id",
            (session_id,),
        ).fetchall()
        if not rows or _holds_questions(conn, session_id, closed):
            continue
        for row in rows:
            changed = conn.execute(
                "UPDATE bot_requests SET state = 'unanswered', reason = ?, settled_at = ?"
                " WHERE message_id = ? AND state = 'read'",
                (REASON_ENDED, now, row["message_id"]),
            ).rowcount
            if not changed:
                continue
            text = texts.REQUEST_QUESTION_UNANSWERED.format(
                bot=row["to_bot_name"], to_your=_to_your(row["type"]), who=_who(conn, row)
            )
            message = _notice(conn, row, text, "unanswered", now, clock)
            if message is not None:
                written.append(message)
    return written


# --- A status to a bot that waits for the answer ------------------------------------------------

ASK_WAIT_SECONDS = 24 * 60 * 60  # an ask waits this long after it was sent (RB BOT_ASK_WAIT_HOURS)
ITEM_MESSAGE_PREFIX = "msg_item_"  # + the item's uid, no dashes: the handoff of an item made for a bot


def item_uid_of_request(message_id: str | None) -> str | None:
    """The uid of the item a `msg_item_<hex>` request made, with its dashes; None for any other id."""
    if not message_id or not message_id.startswith(ITEM_MESSAGE_PREFIX):
        return None
    hex_part = message_id[len(ITEM_MESSAGE_PREFIX):]
    if len(hex_part) != 32 or any(c not in "0123456789abcdef" for c in hex_part):
        return None
    return f"{hex_part[:8]}-{hex_part[8:12]}-{hex_part[12:16]}-{hex_part[16:20]}-{hex_part[20:]}"


def assert_no_waiting_ask(
    conn: sqlite3.Connection,
    *,
    asker: Bot,
    asker_session: str | None,
    asked_bot_id: str,
    session_id: str,
    named_uid: str | None,
    now: int,
) -> None:
    """Refuses a status to `asker` from `session_id` (a chat of `asked_bot_id`) while `asker` waits for
    the answer (RB `assertNoWaitingAsk`): a question or handoff it sent to this chat in the last 24
    hours, whatever was replied, unless the item it is about is closed (or the status names another
    item). `asker_session` is the chat asking when it is another chat of the same bot, else None and
    any chat of the asker bot counts. Asks that were dropped or failed are not waited for: the asker
    was told. `BotError` `bot_ask_waiting`."""
    if asker_session:
        rows = conn.execute(
            "SELECT * FROM bot_requests WHERE from_bot_id = ? AND to_bot_id = ? AND from_session_id = ?"
            " AND to_session_id = ? AND type IN ('question', 'handoff') AND created_at >= ?"
            " AND state NOT IN ('dropped', 'failed') ORDER BY created_at DESC, rowid DESC",
            (asker.id, asker.id, asker_session, session_id, now - ASK_WAIT_SECONDS),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM bot_requests WHERE from_bot_id = ? AND to_bot_id = ? AND to_session_id = ?"
            " AND type IN ('question', 'handoff') AND created_at >= ?"
            " AND state NOT IN ('dropped', 'failed') ORDER BY created_at DESC, rowid DESC",
            (asker.id, asked_bot_id, session_id, now - ASK_WAIT_SECONDS),
        ).fetchall()
    closed: set[str] = set()
    for row in rows:
        uid = item_uid_of_request(row["message_id"])
        if uid:
            if uid in closed or (named_uid is not None and named_uid != uid):
                continue
            item = istore.get_item(conn, uid)
            if item is None or item["status"] in istore.CLOSED_STATUSES:
                closed.add(uid)
                continue
        raise BotError(
            "bot_ask_waiting",
            T.ASK_WAITING.format(asker=asker.name, purpose=row["type"], id=row["message_id"]),
        )
