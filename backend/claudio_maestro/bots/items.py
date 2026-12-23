"""What a bot writes on its items: `add`, `set`, `comment`, `done`, `cancel` and `link` (RB C.2.2,
C.2.3 and C.2.6).

Only a bot's own chat writes, named by the credential of its session (`writer`): a worker never does,
not even one started with `--worktree current` inside the bot's folder. Every function takes the
connection inside a transaction the caller opened (`db.transaction`) and gives back the
`items_store.WriteResult` of the write; a refusal is a `BotError` and leaves the caller to roll back.

The events of one write share an `action`, the id of the first. A write owes the item's chat a mail
(`mail="owed"` on its events) when it came from another chat of the same bot (RB C.2.6); the mail
itself is the job of whoever runs the write.

Ported from the Orca's `bot-items-edits.ts`, `bot-items-writes.ts`, `bot-items-tables.ts` and
`bot-item-ask-advice.ts`.
"""

import json
import re
import sqlite3
import uuid
from typing import Any

from claudio_maestro.bots import chats, items_mail, requests, store, titles
from claudio_maestro.bots import items_store as istore
from claudio_maestro.bots import items_texts as T
from claudio_maestro.bots.errors import BotError
from claudio_maestro.bots.store import Bot
from claudio_maestro.orchestration.store.dispatches import BOT_ITEM_ORIGIN

CLOSED = istore.CLOSED_STATUSES


# --- Who writes -------------------------------------------------------------------------------


def writer(conn: sqlite3.Connection, session_id: str) -> tuple[Bot, str]:
    """The bot and the chat a write comes from. Only a chat of the bot's own: a conversation of any
    other project is refused, and so is a worker, even one in the bot's folder (`--worktree current`)
    whose Dispatch is over: a conversation that is, or ever was, a worker the `worker-start` made.
    A chat that only received a low-level `dispatch --to session:` is still the bot's own chat, as
    in Orca, where only a structured worker (one with a terminal) is not (`isBotOwnChat`)."""
    bot = store.bot_of_session(conn, session_id)
    if bot is None or _was_worker(conn, session_id):
        raise BotError("forbidden", T.WRITER_ONLY_CHAT)
    return bot, session_id


def _was_worker(conn: sqlite3.Connection, session_id: str) -> bool:
    """Whether the conversation is, or ever was, the worker of a Dispatch `worker-start` made (the
    `orch_workers` row), in any state. A Dispatch sent to an existing chat has no such row."""
    row = conn.execute(
        "SELECT 1 FROM orch_dispatches d JOIN orch_workers w ON w.dispatch_id = d.id"
        " WHERE d.assignee_session_id = ? LIMIT 1",
        (session_id,),
    ).fetchone()
    return row is not None


def _actor(bot: Bot, chat_id: str) -> dict:
    return {"kind": "bot", "botId": bot.id, "chatId": chat_id}


def mails_item_chat(item: dict, chat_id: str) -> bool:
    """A change the item's own chat did not make mails that chat (RB C.2.6)."""
    return chat_id != item["chat_id"]


# --- Words ------------------------------------------------------------------------------------


def _status_of(value: str, *, add: bool = False) -> str:
    """The stored status of a `--status` word: `in-progress` (or `in_progress`) is `working`, and the
    stored word itself is not a flag."""
    return istore.parse_status(value, add=add)


def file_reference(path: str) -> str:
    """How a file path is named in a message: `@path`, quoted when the path has a space or an `@`."""
    if not re.search(r"[\s@]", path) and not re.match(r"""^["']""", path):
        return f"@{path}"
    if '"' not in path:
        return f'@"{path}"'
    if "'" not in path:
        return f"@'{path}'"
    return '@"' + path.replace('"', '\\"') + '"'


def _compose(text: str, files: list[dict] | None) -> tuple[str, list[dict]]:
    """The comment text with its files: images go to `data.images`, the other files join the text as
    `@path` after a blank line. The whole must fit the limit of a text, with files counted in it."""
    if not files:
        return text, []
    images = [{"path": f["path"], "name": f["name"], "bytes": f["bytes"]} for f in files if f.get("image")]
    refs = "\n".join(file_reference(f["path"]) for f in files if not f.get("image"))
    if not refs:
        body = text
    elif text.strip():
        body = f"{text.rstrip()}\n\n{refs}"
    else:
        body = refs
    if len(body) > istore.LIMITS["text"]:
        raise BotError("invalid_argument", T.FILES_TEXT_TOO_LONG.format(n=len(body)) + T.NOTHING_POSTED)
    return body, images


def _wait_text(note: str | None) -> str:
    """What a Waiting item waits on: one line, up to 200 characters."""
    text = (note or "").strip()
    if not text:
        raise BotError("invalid_argument", T.WAIT_NOTE_NEEDED)
    if len(text) > istore.WAIT_LIMIT or re.search(r"[\r\n]", text):
        raise BotError("invalid_argument", T.WAIT_NOTE_LINE)
    return text


def _current_wait(conn: sqlite3.Connection, item: dict) -> str | None:
    """What a Waiting item waits on now, as its status event says."""
    if item["status"] != "waiting" or item["wait_event"] is None:
        return None
    row = conn.execute("SELECT data FROM bot_item_events WHERE id = ?", (item["wait_event"],)).fetchone()
    if row is None:
        return None
    note = json.loads(row["data"]).get("note")
    return note if isinstance(note, str) else None


# --- The rules of who may write ---------------------------------------------------------------


def _canceled_by_owner(conn: sqlite3.Connection, uid: str) -> bool:
    row = conn.execute(
        "SELECT actor FROM bot_item_events WHERE item_uid = ? AND kind = 'status' ORDER BY id DESC LIMIT 1",
        (uid,),
    ).fetchone()
    if row is None:
        return False
    return json.loads(row["actor"]).get("kind") == "owner"


def _require_owner_write(
    conn: sqlite3.Connection, item: dict, bot: Bot, *, reopen_to: str | None, closed_text: str = T.CLOSED_REOPEN
) -> None:
    """The item's own bot, on an open item, or a closed one this write reopens (to Planned or In
    progress, unless the person canceled it)."""
    if item["owner_bot_id"] != bot.id:
        raise BotError("not_owner", T.NOT_OWNER.format(n=item["number"]))
    if item["status"] not in CLOSED:
        return
    if reopen_to not in ("planned", "working"):
        raise BotError("item_closed", closed_text.format(n=item["number"], status=item["status"]))
    if item["status"] == "canceled" and _canceled_by_owner(conn, item["uid"]):
        raise BotError("item_closed", T.OWNER_CANCELED.format(n=item["number"]))


def _check_version(item: dict, expected: int | None) -> None:
    if expected is not None and item["version"] != expected:
        raise BotError(
            "item_changed",
            T.ITEM_CHANGED.format(n=item["number"], version=item["version"], expected=expected),
        )


# --- add --------------------------------------------------------------------------------------


def _source(conn: sqlite3.Connection, bot: Bot, chat_id: str) -> dict:
    if bot.chat_session_id == chat_id:
        return {"kind": "home", "title": None}
    row = conn.execute("SELECT title FROM sessions WHERE session_id = ?", (chat_id,)).fetchone()
    return {"kind": "chat", "title": row["title"] if row else None}


def _chat_of_new_item(conn: sqlite3.Connection, bot: Bot, chat_id: str) -> str:
    """The chat that takes an item the bot makes for itself in `chat_id`: that one, except that what a
    round makes belongs to the Home Chat (the owner does not follow the round). With no Home Chat it
    stays in the round."""
    home = bot.chat_session_id
    if home and chats.is_round(conn, chat_id) and chats.chat_records(conn, bot, home):
        return home
    return chat_id


def for_ref(value: str | None, bot: Bot) -> str | None:
    """The bot `--for` names (a name or id, with or without `bot:`; `me` is the bot that writes), or
    None without the flag. An empty name is refused."""
    if value is None:
        return None
    text = value.strip()
    ref = text[len("bot:"):].strip() if text.startswith("bot:") else text
    if not ref:
        raise BotError("invalid_argument", T.ITEM_FOR_FLAG)
    return bot.id if ref.lower() == "me" else ref


def add(
    conn: sqlite3.Connection,
    bot: Bot,
    chat_id: str,
    *,
    title: str,
    description: str | None = None,
    done_means: str | None = None,
    status: str | None = None,
    links=(),
    for_bot: str | None = None,
    chat: str | None = None,
    now: int,
    clock: Any = None,
) -> istore.WriteResult:
    """Makes an item of the bot in this chat (in the Home Chat, when this one is a round): Planned
    unless it is In progress already.

    `--for bot:<name>` makes it for another bot, `--chat <id>` in another chat (of that bot, or of this
    one when alone). The item then belongs to the chat that takes it, and is made together with the
    handoff that tells that chat (`msg_item_<uid>`), in the one transaction the caller opened: a request
    the bot refuses (paused, no such chat, itself) makes no item, and spends no number. `--chat new`
    is not an item's."""
    target = "planned" if status is None else _status_of(status, add=True)
    istore.check_length("title", title)
    istore.check_length("description", description)
    istore.check_length("doneMeans", done_means)
    if not title.strip():
        raise BotError("invalid_argument", T.TITLE_EMPTY)
    ref = for_ref(for_bot, bot)
    if chat == requests.NEW_CHAT:
        raise BotError("invalid_argument", T.ITEM_CHAT_NEW)
    named = store.find_bot(conn, ref) if ref is not None else bot
    # For oneself with no chat named: an ordinary item of the chat it is made from (`_chat_of_new_item`).
    if chat is None and (named is not None and named.id == bot.id):
        item_chat = _chat_of_new_item(conn, bot, chat_id)
        item, events = istore.new_item(
            conn, owner_bot_id=bot.id, chat_id=item_chat, source=_source(conn, bot, item_chat),
            title=title, status=target, description=description or None,
            done_means=done_means or None,
            links=[istore.canonical_link(link) for link in links], actor=_actor(bot, chat_id), now=now,
        )
        return istore.WriteResult(item, events)
    acting = requests.acting_sender(conn, chat_id)
    recipient = requests.resolve_recipient(
        conn, ref or bot.id, chat=chat, sender_session=chat_id,
        bots_enabled=store.bots_enabled(conn), type="handoff", from_worker=False,
    )
    assert recipient.session_id is not None
    uid = str(uuid.uuid4())
    item, events = istore.new_item(
        conn, owner_bot_id=recipient.bot.id, chat_id=recipient.session_id,
        source=_source(conn, recipient.bot, recipient.session_id), title=title, status=target,
        description=description or None, done_means=done_means or None,
        links=[istore.canonical_link(link) for link in links], actor=_actor(bot, chat_id), now=now,
        made_by={"botId": bot.id, "chatId": chat_id}, uid=uid,
    )
    mail = items_mail.request_mail(item)
    from_address, run_id = requests.sender_route(conn, chat_id, clock)
    sent = requests.admit(
        conn, recipient=recipient, session_id=recipient.session_id, acting=acting,
        sender_session=chat_id, from_address=from_address, run_id=run_id, purpose="handoff",
        subject=mail["subject"], body=mail["body"], priority="normal", thread_id=None,
        now=int(clock()), clock=clock, message_id=requests.ITEM_MESSAGE_PREFIX + uid.replace("-", ""),
    )
    return istore.WriteResult(item, events, sent=[sent.message])


# --- set --------------------------------------------------------------------------------------

_FIELDS = (("title", "title"), ("description", "description"), ("doneMeans", "done_means"))


def _ask_of(asks: Any, context: str | None) -> dict | None:
    """The ask a write carries: a whole `{context?, questions}`, or the questions of the `--ask`
    flags, with the `--comment` as their context."""
    if not asks:
        return None
    if isinstance(asks, dict):
        return asks
    ask: dict = {"questions": list(asks)}
    if context and context.strip():
        ask["context"] = context
    return ask


def set_item(
    conn: sqlite3.Connection,
    bot: Bot,
    chat_id: str,
    ref: int | str,
    *,
    expected_version: int | None = None,
    title: str | None = None,
    description: str | None = None,
    done_means: str | None = None,
    status: str | None = None,
    comment: str | None = None,
    files: list[dict] | None = None,
    asks: Any = None,
    note: str | None = None,
    reason: str | None = None,
    now: int,
) -> istore.WriteResult:
    """Changes fields, status and comment of the bot's own item in one write. The events come in
    this order, all of one `action`: [the reopen] -> `edited` -> `commented` -> `status`.

    `description` and `done_means` given empty clear the field. A Needs you move carries its question
    in `comment`, or in `asks` (the questions of the `--ask` flags, `comment` being their context)."""
    target = _status_of(status) if status is not None else None
    # What the input alone refuses comes before the item is read (the Orca's `assertBotItemSetInput`).
    ask, comment_text, images = _check_set_input(
        title=title, description=description, done_means=done_means, target=target,
        comment=comment, files=files, asks=asks, note=note, reason=reason,
    )
    wait_note = _wait_text(note) if target == "waiting" else None
    item = istore.resolve(conn, ref)
    closed_text = T.CLOSED_REOPEN if target is not None else T.CLOSED_FIELDS
    _require_owner_write(conn, item, bot, reopen_to=target, closed_text=closed_text)
    _check_version(item, expected_version)
    if wait_note is not None and item["status"] == "needs_you":
        raise BotError("invalid_argument", T.NEEDS_YOU_TO_WAITING.format(n=item["number"]))

    actor = _actor(bot, chat_id)
    mail = mails_item_chat(item, chat_id)
    fields: dict[str, dict] = {}
    for key, column in _FIELDS:
        value = {"title": title, "description": description, "doneMeans": done_means}[key]
        if value is None:
            continue
        to = None if value == "" and key != "title" else value
        if to != item[column]:
            fields[key] = {"from": item[column], "to": to}
    comment_data = _comment_data(ask, comment_text, images)
    move_to = (
        target
        if target is not None
        and (
            target != item["status"]
            or (target == "needs_you" and comment_data is not None)
            or (wait_note is not None and wait_note != _current_wait(conn, item))
        )
        else None
    )
    if not fields and move_to is None and comment_data is None:
        return istore.WriteResult(item, [], unchanged=True)

    closing = move_to in CLOSED
    close_note = ((reason if move_to == "canceled" else note) or None) if closing else None
    move_note = close_note if closing else (None if fields else note)
    events: list[dict] = []
    action: int | None = None

    def keep(written: list[dict]) -> None:
        nonlocal action
        events.extend(written)
        if action is None:
            action = written[0]["id"]

    def move(question_event: int | None) -> None:
        assert move_to is not None
        keep(
            istore.write_status(
                conn, item, move_to, actor=actor, note=wait_note if wait_note is not None else move_note,
                action=action, mail=mail, now=now, question_event=question_event,
            )
        )

    reopening = move_to is not None and item["status"] in CLOSED
    if reopening:
        move(None)
    if fields:
        conn.execute(
            "UPDATE bot_items SET title = ?, description = ?, done_means = ? WHERE uid = ?",
            tuple(
                (fields[key]["to"] if key in fields else item[column])
                for key, column in _FIELDS
            ) + (item["uid"],),
        )
        edited: dict = {"fields": fields}
        if note and move_to != "done" and wait_note is None:
            edited["note"] = note
        keep([istore.append_event(conn, item, "edited", actor, edited, action=action, mail=mail, now=now)])
    comment_id = None
    if comment_data is not None:
        written = istore.append_event(conn, item, "commented", actor, comment_data, action=action, mail=mail, now=now)
        keep([written])
        comment_id = written["id"]
    if move_to is not None and not reopening:
        move(comment_id)
    tip = ask_tip(asks, comment) if target == "needs_you" else None
    return istore.WriteResult(item, events, tip=tip)


def _check_set_input(
    *, title, description, done_means, target, comment, files, asks, note, reason
) -> tuple[dict | None, str | None, list[dict]]:
    """What `set` refuses from its input alone. Gives back the ask, the text of a plain comment (None
    when there is none) and the images, with the files already in the text."""
    istore.check_length("title", title)
    istore.check_length("description", description)
    istore.check_length("doneMeans", done_means)
    istore.check_length("note", note)
    istore.check_length("note", reason)
    istore.check_length("text", comment)
    if target == "canceled" and not (reason or "").strip():
        raise BotError("invalid_argument", T.CANCEL_NEEDS_REASON)
    if reason is not None and target != "canceled":
        raise BotError("invalid_argument", T.REASON_WITH_CANCELED)
    if asks and target != "needs_you":
        raise BotError("invalid_argument", T.ASK_WITH_NEEDS_YOU)
    if comment is not None and target is None:
        raise BotError("invalid_argument", T.COMMENT_WITH_STATUS)
    if title is not None and not title.strip():
        raise BotError("invalid_argument", T.TITLE_EMPTY)
    if files and not (comment or "").strip() and not asks:
        raise BotError("invalid_argument", T.FILES_WITH_COMMENT)
    raw_ask = _ask_of(asks, comment)
    if raw_ask is not None:
        body, images = _compose((raw_ask.get("context") or ""), files)
        ask = istore.parse_ask({**raw_ask, "context": body} if body.strip() else raw_ask)
        return ask, None, images
    body, images = _compose(comment or "", files)
    return None, (body if body.strip() else None), images


def _comment_data(ask: dict | None, text: str | None, images: list[dict]) -> dict | None:
    """The data of the comment a status move carries: an ask is spelled out as its text, and the
    whole must fit the limit of a text."""
    if ask is not None:
        body = istore.ask_text(ask)
        istore.check_length("text", body)
        data: dict = {"text": body, "ask": ask}
    elif text is not None:
        data = {"text": text}
    else:
        return None
    if images:
        data["images"] = images
    return data


# --- comment, done, cancel --------------------------------------------------------------------


def comment(
    conn: sqlite3.Connection,
    bot: Bot,
    chat_id: str,
    ref: int | str,
    *,
    text: str,
    files: list[dict] | None = None,
    now: int,
    clock: Any = None,
) -> istore.WriteResult:
    """A comment on any item of the bot, closed ones too, and on an item of another bot that this bot
    made for it with `--for`. The comment of the maker goes to the bot as a status request to the
    chat of the item (`MAKER_MAIL_*`), in the same transaction, and is refused as a request is (a
    paused bot) without posting it."""
    text = text or ""
    istore.check_length("text", text)
    body, images = _compose(text, files)
    if not body.strip() and not images:
        raise BotError("invalid_argument", T.COMMENT_EMPTY)
    item = istore.resolve(conn, ref)
    maker = item["owner_bot_id"] != bot.id and (item["made_by"] or {}).get("botId") == bot.id
    if item["owner_bot_id"] != bot.id and not maker:
        raise BotError("not_owner", T.OTHER_COMMENT.format(n=item["number"]))
    data: dict = {"text": body}
    if images:
        data["images"] = images
    mail = not maker and mails_item_chat(item, chat_id)
    event = istore.append_event(
        conn, item, "commented", _actor(bot, chat_id), data, action=None, mail=mail, now=now
    )
    result = istore.WriteResult(item, [event])
    if maker:
        result.sent.append(_maker_status(conn, bot, chat_id, item, data, clock))
    return result


def _maker_status(
    conn: sqlite3.Connection, bot: Bot, chat_id: str, item: dict, data: dict, clock: Any
) -> dict:
    """The status request that carries the maker's comment to the chat of the item."""
    acting = requests.acting_sender(conn, chat_id)
    recipient = requests.resolve_recipient(
        conn, item["owner_bot_id"], chat=None, item=str(item["number"]), sender_session=chat_id,
        bots_enabled=store.bots_enabled(conn), type="status", from_worker=False,
    )
    if recipient.session_id != item["chat_id"]:
        # Never another chat: the comment is about the work of the chat that took the item.
        raise BotError(
            "item_closed", T.MAKER_CHAT_CLOSED.format(n=item["number"], bot=recipient.bot.name)
        )
    mail = items_mail.maker_mail(bot.name, item, data)
    from_address, run_id = requests.sender_route(conn, chat_id, clock)
    return requests.admit(
        conn, recipient=recipient, session_id=recipient.session_id, acting=acting,
        sender_session=chat_id, from_address=from_address, run_id=run_id, purpose="status",
        subject=mail["subject"], body=mail["body"], priority="normal", thread_id=None,
        now=int(clock()), clock=clock,
    ).message


def _close(
    conn: sqlite3.Connection, bot: Bot, chat_id: str, ref: int | str, to: str, note: str | None, now: int
) -> istore.WriteResult:
    item = istore.resolve(conn, ref)
    _require_owner_write(conn, item, bot, reopen_to=None)
    events = istore.write_status(
        conn, item, to, actor=_actor(bot, chat_id), note=note or None, action=None,
        mail=mails_item_chat(item, chat_id), now=now,
    )
    return istore.WriteResult(item, events)


def done(
    conn: sqlite3.Connection, bot: Bot, chat_id: str, ref: int | str, *, note: str | None, now: int
) -> istore.WriteResult:
    """Done, with an optional note that becomes the close note."""
    istore.check_length("note", note)
    return _close(conn, bot, chat_id, ref, "done", note, now)


def cancel(
    conn: sqlite3.Connection, bot: Bot, chat_id: str, ref: int | str, *, reason: str, now: int
) -> istore.WriteResult:
    """Canceled, with the reason that becomes the close note."""
    istore.check_length("note", reason)
    if not (reason or "").strip():
        raise BotError("invalid_argument", T.CANCEL_NEEDS_REASON)
    return _close(conn, bot, chat_id, ref, "canceled", reason, now)


# --- link -------------------------------------------------------------------------------------

_CHAIN_HOPS = 100


def _starter_bot_id(conn: sqlite3.Connection, dispatch_id: str) -> str | None:
    """The bot whose own chat started a Dispatch; a conversation that is or was a worker, even one
    running in the bot's folder, is not it."""
    row = conn.execute(
        "SELECT creator_session_id FROM orch_dispatches WHERE id = ?", (dispatch_id,)
    ).fetchone()
    creator = row["creator_session_id"] if row else None
    owner = store.bot_of_session(conn, creator) if creator else None
    if owner is None or _was_worker(conn, creator):
        return None
    return owner.id


def _chain_root(conn: sqlite3.Connection, dispatch_id: str) -> str:
    """The first Dispatch of the chain a Dispatch belongs to: every follow-up and every retry of one
    worker shares it."""
    seen = [dispatch_id]
    while len(seen) < _CHAIN_HOPS:
        row = conn.execute(
            "SELECT follow_up_of_dispatch_id AS follow, retry_of_dispatch_id AS retry"
            " FROM orch_dispatches WHERE id = ?",
            (seen[-1],),
        ).fetchone()
        parent = (row["follow"] or row["retry"]) if row else None
        if not parent or parent in seen:
            break
        seen.append(parent)
    return seen[-1]


def link(
    conn: sqlite3.Connection, bot: Bot, chat_id: str, ref: int | str, refs, *, now: int, check: bool = False
) -> istore.WriteResult:
    """Links work to an open item. On another bot's item only PRs, URLs, files and the workers this
    bot's own chats started; a Dispatch of a chain already linked is the same worker again, so no
    new link. A worker its own bot links picks a Waiting item back up. With `check`, every refusal
    stands but nothing is written (`maestro automations create --item` tries `automation:new` first,
    so a link that would be refused stops the create before it)."""
    item = istore.resolve(conn, ref)
    requested: dict[str, tuple[str, str]] = {}
    for entry in refs:
        parsed = istore.canonical_link(entry) if isinstance(entry, str) else (entry[0], entry[1])
        requested.setdefault(istore.link_words(parsed), parsed)
    own = item["owner_bot_id"] == bot.id
    if not own:
        for kind, target in requested.values():
            if kind == "dispatch" and _starter_bot_id(conn, target) != bot.id:
                raise BotError("not_owner", T.OTHER_DISPATCH.format(n=item["number"], id=target))
    if item["status"] in CLOSED:
        text = T.CLOSED_REOPEN if own else T.OTHER_CLOSED
        raise BotError("item_closed", text.format(n=item["number"], status=item["status"]))
    held = istore.get_links(conn, item["uid"])
    chains = {_chain_root(conn, link["ref"]) for link in held if link["kind"] == "dispatch"}
    held_words = {istore.link_words((link["kind"], link["ref"])) for link in held}
    fresh = []
    for kind, target in requested.values():
        if kind == "dispatch":
            root = _chain_root(conn, target)
            known = root in chains
            chains.add(root)
            if known:
                continue
        if istore.link_words((kind, target)) not in held_words:
            fresh.append((kind, target))
    if not fresh:
        return istore.WriteResult(item, [], unchanged=True)
    if len(held) + len(fresh) > istore.LINKS_MAX:
        raise BotError("invalid_argument", T.LINKS_LIMIT)
    if check:
        return istore.WriteResult(item, [], unchanged=True)
    actor = _actor(bot, chat_id)
    mail = mails_item_chat(item, chat_id)
    event = istore.append_event(
        conn, item, "linked", actor, {"links": [istore.link_words(entry) for entry in fresh]},
        action=None, mail=mail, now=now,
    )
    istore.add_links(conn, item, fresh, event["id"])
    events = [event]
    if item["status"] == "waiting" and own and any(kind == "dispatch" for kind, _ in fresh):
        events += istore.write_status(
            conn, item, "working", actor=actor, note=None, action=event["action"], mail=mail, now=now
        )
    return istore.WriteResult(item, events)


# --- Workers started for an item ----------------------------------------------------------------



def _chain_linked(conn: sqlite3.Connection, dispatch_id: str, held: list[dict]) -> bool:
    """Whether the item already links the worker chain `dispatch_id` belongs to."""
    root = _chain_root(conn, dispatch_id)
    return any(
        link["kind"] == "dispatch" and _chain_root(conn, link["ref"]) == root for link in held
    )


def worker_origin(
    conn: sqlite3.Connection, session_id: str | None, ref: int | str, *, continues: str | None = None
) -> tuple[Bot, str, dict]:
    """The check of `worker-start --item` (RB C.5.1): the caller is a chat of a bot (by its session,
    never a worker), the item exists, is open, and has room for one more link (a follow-up of a
    worker it already links needs none). Gives `(bot, chat id, item)`; a refusal is a `BotError`
    that leaves nothing behind."""
    try:
        if session_id is None:
            raise BotError("forbidden", T.WRITER_ONLY_CHAT)
        bot, chat_id = writer(conn, session_id)
    except BotError as error:
        raise BotError("invalid_argument", T.ITEM_ORIGIN_ONLY_BOT) from error
    item = istore.resolve(conn, ref)
    if item["status"] in CLOSED:
        text = T.ITEM_ORIGIN_CLOSED_OWN if item["owner_bot_id"] == bot.id else T.ITEM_ORIGIN_CLOSED_OTHER
        raise BotError("item_closed", text.format(n=item["number"], status=item["status"]))
    held = istore.get_links(conn, item["uid"])
    if continues is None or not _chain_linked(conn, continues, held):
        istore._check_link_room(len(held), 1)
    return bot, chat_id, item


def link_started_worker(
    conn: sqlite3.Connection, bot: Bot, chat_id: str, item: dict, dispatch_id: str, *, now: int
) -> istore.WriteResult:
    """Links the worker just started for the item (RB C.2.5.1), as a write of the chat that started
    it. A chain already linked (a follow-up or a retry) is the same worker: nothing is written, and a
    closed item takes no link. The item moves to In progress only when its own bot started the worker
    and it was Planned, Waiting, or Needs you with no ask still open: another bot's worker never moves
    it, and a question still open keeps the item on its owner."""
    item = istore.get_item(conn, item["uid"]) or item
    held = istore.get_links(conn, item["uid"])
    if item["status"] in CLOSED or _chain_linked(conn, dispatch_id, held):
        return istore.WriteResult(item, [], unchanged=True)
    istore._check_link_room(len(held), 1)
    actor = _actor(bot, chat_id)
    mail = mails_item_chat(item, chat_id)
    event = istore.append_event(
        conn, item, "linked", actor, {"links": [f"dispatch:{dispatch_id}"]}, action=None, mail=mail, now=now
    )
    istore.add_links(conn, item, [("dispatch", dispatch_id)], event["id"])
    events = [event]
    movable = item["status"] in ("planned", "waiting") or (
        item["status"] == "needs_you"
        and istore.open_ask(istore.get_events(conn, item["uid"])) is None
    )
    if item["owner_bot_id"] == bot.id and movable:
        events += istore.write_status(
            conn, item, "working", actor=actor, note=None, action=event["action"], mail=mail, now=now
        )
    return istore.WriteResult(item, events)


def chat_title(conn: sqlite3.Connection, item: dict) -> str:
    """How the chat that owns the item reads in a line: `Home Chat`, or its title."""
    if item["source"].get("kind") == "home":
        return T.CLI_HOME_CHAT
    row = conn.execute("SELECT title FROM sessions WHERE session_id = ?", (item["chat_id"],)).fetchone()
    title = titles.session_title(row["title"], home=False) if row else ""
    return title or item["source"].get("title") or item["chat_id"]


def report_hint(conn: sqlite3.Connection, dispatch_id: str) -> str | None:
    """The line under the report of a worker started for an item (RB C.5.3): which item, as it is
    now (closed ones too), what Done means for it, and what to do with the result. None for a
    Dispatch with no item, or one whose item is gone."""
    row = conn.execute("SELECT origin_ref FROM orch_dispatches WHERE id = ?", (dispatch_id,)).fetchone()
    ref = row["origin_ref"] if row else None
    if not ref or not ref.startswith(BOT_ITEM_ORIGIN):
        return None
    item = istore.get_item(conn, ref[len(BOT_ITEM_ORIGIN):])
    if item is None:
        return None
    means = " ".join((item["done_means"] or "").split())
    if means and means[-1] not in ".!?":
        means += "."
    return T.REPORT_HINT.format(
        n=item["number"], title=" ".join(item["title"].split()), Status=T.STATUS_NAMES[item["status"]],
        done_means=T.REPORT_HINT_DONE_MEANS.format(text=means) if means else "",
    )


# --- The tip on a hard-to-read ask ------------------------------------------------------------
# Why a Needs you ask may be hard for its owner to read at a glance, as one tip back to the bot.
# Advice only: the ask is already posted as written. Code, links and paths are skipped, since the
# bot marked or linked them.

_SCAN_LIMIT = 8_000
_QUESTION_LIMIT = 140
_LEAD_LIMIT = 300
_CONTEXT_LIMIT = 300
_CONTEXT_LINES = 5
_ORDER = ("prose_choices", "no_question", "long_question", "long_context", "jargon")

_PROSE_CHOICES = [
    re.compile(r"""\b(?:reply|answer|say|responda|diga)\s+(?:with\s+|com\s+)?(?:e\.g\.\s*)?[*"“'`]""", re.I),
    re.compile(r"\b(?:pick(?: one)?|choose|options?|escolha|op[cç](?:ão|ao|ões|oes)|alternativas?)\s*:", re.I),
    re.compile(r"\(\s*[a-dA-D1-4]\s*\)\s"),
    re.compile(r"(?:^|\s)[A-D]\)\s", re.M),
    re.compile(r"\b(?:Option|Opção|Opcao) [A-D1-4]\b"),
    re.compile(r"\b[A-D]/[A-D]\b"),
    re.compile(r"\(recommended\)|\(recomendada\)|,\s*recommended\)", re.I),
]
_REPLY_WITH = re.compile(r"\b(?:reply|answer|say|responda|diga)\s+(?:with\s+|com\s+)?([a-d1-4])(?=[\s,.;]|$)", re.I)
_JARGON = re.compile(r"\b[0-9a-f]{7,40}\b|\b[A-Z]\d\b|ctx_\w+")
_QUESTION_MARK = re.compile("[?？؟]")


def _prose(text: str) -> str:
    """The words a reader sees: closed code, link targets, URLs and paths are hidden."""
    text = text[:_SCAN_LIMIT]
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"`[^`\n]*`", " ", text)
    text = re.sub(r"\]\([^\s()\[\]]*\)", "]", text)
    text = re.sub(r"\b[A-Za-z][A-Za-z0-9+.-]*://\S*", " ", text)
    return re.sub(r"""(?<!\S)[("'\[<`]*(?:/|~/|\./|\.\./)\S*""", " ", text)


def _has_prose_choices(words: str) -> bool:
    if any(pattern.search(words) for pattern in _PROSE_CHOICES):
        return True
    return any(m.group(1) != m.group(1).lower() or m.group(1).isdigit() for m in _REPLY_WITH.finditer(words))


def _lead_length(text: str) -> int:
    rest = text.lstrip()
    match = re.search(r"\n\s*\n|\n\s*(?:[-*]|\d+[.)])\s", rest)
    return match.start() if match else len(rest)


def ask_codes(asks: Any, comment: str | None) -> list[str]:
    """Every tip code that fires for a Needs you write, in priority order. `asks` is the whole ask or
    the questions of the `--ask` flags (then `comment` is their context); without one, `comment` is
    the question itself."""
    ask = _ask_of(asks, comment)
    found: set[str] = set()
    if ask is not None:
        context = (ask.get("context") or "").strip()
        questions = [q for q in ask.get("questions", []) if isinstance(q, dict)]
        prompts = [str(q.get("prompt") or "") for q in questions]
        if any(not _QUESTION_MARK.search(_prose(prompt)) for prompt in prompts):
            found.add("no_question")
        if any(len(prompt) > _QUESTION_LIMIT for prompt in prompts):
            found.add("long_question")
        lines = [line for line in context.split("\n") if line.strip()]
        if len(context) > _CONTEXT_LIMIT or len(lines) > _CONTEXT_LINES:
            found.add("long_context")
        bare = [str(q.get("prompt") or "") for q in questions if not q.get("options")]
        if bare and _has_prose_choices("\n".join(_prose(part) for part in [context, *bare])):
            found.add("prose_choices")
        options = [
            str(option.get(field) or "")
            for q in questions
            for option in (q.get("options") or [])
            if isinstance(option, dict)
            for field in ("label", "detail")
        ]
        words = "\n".join(_prose(part) for part in [context, *prompts, *options])
    else:
        text = comment or ""
        words = _prose(text)
        if _has_prose_choices(words):
            found.add("prose_choices")
        if not _QUESTION_MARK.search(words):
            found.add("no_question")
        if _lead_length(text[:_SCAN_LIMIT]) > _LEAD_LIMIT:
            found.add("long_question")
    if _JARGON.search(words):
        found.add("jargon")
    return [code for code in _ORDER if code in found]


def ask_tip(asks: Any, comment: str | None) -> str | None:
    """The tip of the first code that fires (`CLI_TIPS`), or None when the ask reads fine."""
    codes = ask_codes(asks, comment)
    return T.CLI_TIPS[codes[0]] if codes else None
