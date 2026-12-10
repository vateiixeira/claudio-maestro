"""A status from a bot to a bot is written on an item of the sender, not delivered (RB D.2.2 and
`bot-status-note.ts`): the receiving bot reads it when it reads that item. It is passive progress, a
note, so it wakes nobody; whoever needs the other bot to act sends a handoff or a question.

Which item takes it, in this order:

1. `--item <n>`: that item, which must be one of the sender's bot, and open.
2. A worker sending: the one open item of the bot that the worker (or the worker that started it) is
   linked to, in any of its chats. Two linked ones are not guessed.
3. The item of the request `bot item add --for` made (`msg_item_<uid>`) that woke the turn the sender
   is in, while it is the bot's own and open.
4. The one open item of the sender's chat.

More than one candidate, or none, refuses with the list, and nothing is written. The note is a
`commented` event by the Maestro (`{"kind": "maestro", "why": "bot-status"}`), written in the same
transaction as the rest of the send, and owes no mail.
"""

import sqlite3

from claudio_maestro.bots import items_store as istore
from claudio_maestro.bots import items_texts as T
from claudio_maestro.bots import requests
from claudio_maestro.bots.errors import BotError
from claudio_maestro.bots.store import Bot

CANDIDATES_SHOWN = 6
ACTOR = {"kind": "maestro", "why": "bot-status"}


def _list(items: list[dict]) -> str:
    """`1 (Title), 2 (Title)`, at most `CANDIDATES_SHOWN` of them and how many there are in all."""
    shown = items[:CANDIDATES_SHOWN]
    text = ", ".join(T.STATUS_LIST_ENTRY.format(n=item["number"], title=item["title"]) for item in shown)
    if len(items) > len(shown):
        text += T.STATUS_LIST_SHOWN.format(shown=len(shown), total=len(items))
    return text


def _open_items(conn: sqlite3.Connection, bot_id: str, chat_id: str | None = None) -> list[dict]:
    """The bot's open items by number: of one chat, or of all of them."""
    marks = ",".join("?" for _ in istore.OPEN_STATUSES)
    where, params = ("AND chat_id = ? ", (chat_id,)) if chat_id is not None else ("", ())
    rows = conn.execute(
        f"SELECT uid FROM bot_items WHERE owner_bot_id = ? {where}AND status IN ({marks})"
        " ORDER BY number",
        (bot_id, *params, *istore.OPEN_STATUSES),
    ).fetchall()
    return [item for row in rows if (item := istore.get_item(conn, row["uid"])) is not None]


def _several(items: list[dict]) -> BotError:
    return BotError("invalid_argument", T.STATUS_SEVERAL.format(list=_list(items)))


def _named(conn: sqlite3.Connection, sender: Bot, chat_id: str, ref: str) -> dict:
    """The item `--item` names, checked as the target of a note."""
    text = ref.strip()
    item = None
    if text.isascii() and text.isdigit():
        item = istore.by_number(conn, int(text))
    elif text:
        item = istore.get_item(conn, text)
    if item is None:
        raise BotError("not_found", T.STATUS_ITEM_NOT_FOUND.format(n=text))
    if item["owner_bot_id"] != sender.id:
        raise BotError(
            "invalid_argument", T.REQUEST_ITEM_OTHER_BOT.format(n=item["number"], bot=sender.name)
        )
    if item["status"] in istore.CLOSED_STATUSES:
        others = _open_items(conn, sender.id, chat_id)
        raise BotError(
            "item_closed",
            T.STATUS_ITEM_CLOSED.format(
                n=item["number"],
                others=T.STATUS_OPEN_HERE.format(list=_list(others)) if others else "",
            ),
        )
    return item


def target_item(
    conn: sqlite3.Connection,
    sender: Bot,
    acting: requests.Acting,
    sender_session: str,
    item: str | None,
) -> dict:
    """The item of the sender that takes the status, or a `BotError` that says why none does.
    `acting.session_id` is the chat the sender acts from (its creator's, for a worker);
    `sender_session` is the conversation that sends."""
    chat_id = acting.session_id or ""
    if item is not None:
        return _named(conn, sender, chat_id, item)
    if acting.worker:
        # `acting_sender` looked at the chain from the worker's own Dispatch up: all of them count.
        chain = {d["id"] for d in requests.dispatch_chain(conn, sender_session)}
        linked = [
            candidate for candidate in _open_items(conn, sender.id)
            if any(
                link["kind"] == "dispatch" and link["ref"] in chain
                for link in istore.get_links(conn, candidate["uid"])
            )
        ]
        if len(linked) == 1:
            return linked[0]
        if linked:
            raise _several(linked)
    woken = _woken(conn, sender, chat_id)
    if woken is not None:
        return woken
    candidates = _open_items(conn, sender.id, chat_id)
    if not candidates:
        raise BotError("invalid_argument", T.STATUS_NONE)
    if len(candidates) > 1:
        raise _several(candidates)
    return candidates[0]


def _woken(conn: sqlite3.Connection, sender: Bot, chat_id: str) -> dict | None:
    """The item of the request that woke the turn the chat is in (the newest `msg_item_` one it read),
    when it is the sender's own and still open."""
    for message_id in reversed(requests.read_by_turn(conn, chat_id)):
        uid = requests.item_uid_of_request(message_id)
        if uid is None:
            continue
        item = istore.get_item(conn, uid)
        if item is not None and item["owner_bot_id"] == sender.id and item["status"] in istore.OPEN_STATUSES:
            return item
    return None


def comment_text(sender: str, target: str, subject: str, body: str) -> str:
    """The comment a status becomes. A text over the limit of a comment is refused, never cut."""
    text = T.STATUS_COMMENT.format(sender=sender, target=target, subject=subject)
    if body.strip():
        text += "\n\n" + body
    istore.check_length("text", text)
    return text


def record(
    conn: sqlite3.Connection,
    item: dict,
    *,
    target_name: str,
    subject: str,
    body: str,
    sender_label: str,
    now_ms: int,
) -> dict:
    """Writes the note on `item`; the event written."""
    return istore.append_event(
        conn, item, "commented", dict(ACTOR),
        {"text": comment_text(sender_label, target_name, subject, body)},
        action=None, mail=False, now=now_ms,
    )
