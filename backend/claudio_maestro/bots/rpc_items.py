"""The methods of the runtime socket about the bots' items: `bots.items.add|set|comment|done|cancel|link`
(what a bot writes), `bots.items.list|show` (what anyone reads) and `bots.items.files.begin|chunk|end`
(the files of a comment, in pieces). What `maestro bot item ...` calls (RB C.3.4; SPEC 4.9).

Who writes is never a parameter: it is the bot of the calling chat, named by the credential of its
session (`items.writer`). A worker never writes, nor does the person here (the person writes through
the HTTP API) nor a conversation that is no bot's. Each write is one `BEGIN IMMEDIATE` transaction; the
mail it owes goes out, and the screens are told, only after the commit (`BotService.items_written`).
Reading needs a bot to read: `bot`, or else the bot of the calling conversation (a worker in the bot's
folder included).

A write answers `{item, events, unchanged, tip?, next, short}` (`link` on another bot's item adds
`for`); `short` is the text `maestro bot item` prints. Item views use the wire spelling (`in_progress`,
`e41`).

The files of a comment arrive as upload ids (`bots.items.files.*`): the backend never opens a path the
agent names. A write that names files moves them, inside the transaction, to
`bot-items/files/<item uid>/e<first event>-<i>-<name>`; the id of the first event is read from
`sqlite_sequence` (the table is AUTOINCREMENT and the transaction holds the write lock), and checked
against the event the write really made. A write that fails deletes what it moved.
"""

import asyncio
import sqlite3
from collections.abc import Callable
from contextlib import closing
from typing import Any

from claudio_maestro import db
from claudio_maestro.bots import chats, items, items_files, store, texts, work
from claudio_maestro.bots import items_store as istore
from claudio_maestro.bots import items_texts as T
from claudio_maestro.bots import items_views as views
from claudio_maestro.bots.errors import BotError
from claudio_maestro.bots.rpc import (
    Handler,
    _optional_flag,
    _optional_text,
    _service,
    _session_id,
    guard,
)
from claudio_maestro.bots.store import Bot
from claudio_maestro.orchestration.delivery import queue_cards

METHODS: dict[str, Handler] = {}


def method(name: str) -> Callable[[Handler], Handler]:
    """Register the method; a `BotError` it raises leaves as an `RpcError`."""

    def register(handler: Handler) -> Handler:
        wrapped = guard(handler)
        METHODS[name] = wrapped
        return wrapped

    return register


# --- Parameters ---------------------------------------------------------------------------------


def _text(params: dict[str, Any], name: str) -> str | None:
    """A text parameter as given (not trimmed: an empty one clears a field)."""
    value = params.get(name)
    if value is None:
        return None
    if not isinstance(value, str):
        raise BotError("invalid_argument", texts.CLI_FLAG_NOT_TEXT.format(name=name))
    return value


def _texts(params: dict[str, Any], name: str, *, required: bool = False) -> list[str] | None:
    value = params.get(name)
    if value is None and not required:
        return None
    if not isinstance(value, list) or not value or not all(isinstance(entry, str) for entry in value):
        raise BotError("invalid_argument", T.PARAM_NOT_LIST.format(name=name))
    return value


def _ref(params: dict[str, Any]) -> int | str:
    value = params.get("id")
    if isinstance(value, bool) or not isinstance(value, (int, str)) or not str(value).strip():
        raise BotError("invalid_argument", T.ITEM_ID_MISSING)
    return value


def _expected_version(params: dict[str, Any]) -> int | None:
    value = params.get("expectedVersion")
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise BotError("invalid_argument", T.EXPECTED_VERSION_FLAG)
    return value


def _statuses(params: dict[str, Any]) -> list[str] | None:
    words = _texts(params, "status")
    return None if words is None else [istore.parse_status(word) for word in words]


def _int_param(params: dict[str, Any], name: str, message: str) -> int | None:
    value = params.get(name)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise BotError("invalid_argument", message)
    return value


# --- Reading --------------------------------------------------------------------------------------


def _reader_bot(conn: sqlite3.Connection, session_id: str | None, ref: str | None) -> Bot:
    """The bot whose items are read: the one named, else the bot of the calling conversation."""
    if ref is not None:
        bot = store.find_bot(conn, ref)
        if bot is None:
            raise BotError("bot_not_found", texts.REQUEST_BOT_NOT_FOUND.format(ref=ref))
        return bot
    own = store.bot_of_session(conn, session_id) if session_id else None
    if own is None:
        raise BotError("invalid_argument", T.READ_NEEDS_BOT)
    return own


def _now_ms(service: Any) -> int:
    return int(service.clock() * 1000)


@method("bots.items.list")
async def items_list(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    """A bot's items, the latest change first: `{bot, items, nextCursor, short}`. Open ones unless
    `all` (closed too) or `status` (exact statuses, which wins over `all`); `chat` (`chat:<id>`) or
    `here` (the calling chat) narrow it, and so does `link`; `limit` and `cursor` page it."""
    service = _service(context)
    session_id = _session_id(context)
    ref = _optional_text(params, "bot")
    statuses = _statuses(params)
    chat = _text(params, "chat")
    here = _optional_flag(params, "here")
    link = _optional_text(params, "link")
    cursor = _optional_text(params, "cursor")
    limit = _int_param(params, "limit", T.LIMIT_FLAG)
    if chat and here:
        raise BotError("invalid_argument", T.CHAT_AND_HERE)
    if here and session_id is None:
        raise BotError("invalid_argument", T.HERE_NEEDS_CHAT)
    now = _now_ms(service)

    def read() -> dict[str, Any]:
        with closing(db.connect(service.db_path)) as conn:
            bot = _reader_bot(conn, session_id, ref)
            found = views.list_items(
                conn, bot=bot, chat_id=session_id if here else (chat or None), statuses=statuses,
                all=_optional_flag(params, "all"), link=link, limit=limit, cursor=cursor, now=now,
            )
            return {
                "bot": bot.name, "items": found["items"], "nextCursor": found["next_cursor"],
                "short": views.format_list(found, bot.name, now=now),
            }

    return await asyncio.to_thread(read)


@method("bots.items.show")
async def items_show(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    """One item and the events after `after` (all when none), 50 at most:
    `{item, events, moreAfter, short}`. An item of another bot may be read."""
    service = _service(context)
    session_id = _session_id(context)
    ref = _optional_text(params, "bot")
    item_ref = _ref(params)
    raw_after = params.get("after")
    after = None
    if raw_after is not None:
        after = istore.parse_event_id(raw_after)
        if after is None:
            raise BotError("invalid_argument", T.AFTER_FLAG)
    now = _now_ms(service)

    def read() -> dict[str, Any]:
        with closing(db.connect(service.db_path)) as conn:
            _reader_bot(conn, session_id, ref)
            found = views.show(conn, item_ref, after=after, now=now)
            return {
                "item": found["item"], "events": found["events"], "moreAfter": found["more_after"],
                "short": views.format_show(found, now=now),
            }

    return await asyncio.to_thread(read)


# --- The work the bot's chats started ----------------------------------------------------------------


@method("bots.work.list")
async def work_list(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    """The work the bot started, the newest first, each with its worker's state read now:
    `{bot, work, short}`. A bot reaches only its own (`bot` may name it); anyone else names the bot."""
    service = _service(context)
    session_id = _session_id(context)
    ref = _optional_text(params, "bot")
    now = _now_ms(service)

    def read() -> dict[str, Any]:
        with closing(db.connect(service.db_path)) as conn:
            bot = _reader_bot(conn, session_id, ref)
            own = store.bot_of_session(conn, session_id) if session_id else None
            if own is not None and own.id != bot.id:
                raise BotError("forbidden", T.WORK_ONLY_OWN)
            found = work.list_work(conn, bot.id, now=now)
            return {"bot": bot.name, "work": found, "short": work.format_list(found)}

    return await asyncio.to_thread(read)


@method("bots.work.forget")
async def work_forget(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    """Forget the work of the calling chat, so its next request starts from nothing: `{forgot, short}`.
    Only a chat of a bot's own, never a worker, the person or another conversation."""
    service = _service(context)
    session_id = _session_id(context)
    if session_id is None:
        raise BotError("forbidden", work.FORGET_NEEDS_CHAT)
    now = _now_ms(service)

    def write() -> bool:
        with closing(db.connect(service.db_path)) as conn, db.transaction(conn):
            if work.own_chat_bot(conn, session_id) is None:
                raise BotError("forbidden", work.FORGET_ONLY_OWN_CHAT)
            return work.forget(conn, session_id, now)

    forgot = await asyncio.to_thread(write)
    return {"forgot": forgot, "short": T.WORK_FORGOT if forgot else T.WORK_NOTHING}


# --- Writing ----------------------------------------------------------------------------------------


def _event_view(event: dict) -> dict[str, Any]:
    return {
        "id": istore.event_ref(event["id"]), "kind": event["kind"], "actor": event["actor"],
        "data": event["data"], "at": event["created_at"],
    }


def _answer(
    conn: sqlite3.Connection, bot: Bot, result: istore.WriteResult, now: int, *, say_for: bool
) -> dict[str, Any]:
    view = views.item_view(conn, result.item, now=now)
    owner = view["owner"]["name"] or view["owner"]["botId"]
    answer: dict[str, Any] = {
        "item": view,
        "events": [_event_view(event) for event in result.events],
        "unchanged": result.unchanged,
        "next": T.WRITE_NEXT.format(n=result.item["number"]),
        "short": views.format_write(result, owner, views.chat_label(view["chat"])),
    }
    if result.tip:
        answer["tip"] = result.tip
    if say_for and result.item["owner_bot_id"] != bot.id:
        answer["for"] = owner
    return answer


Operation = Callable[[sqlite3.Connection, Bot, str, int, list[dict]], istore.WriteResult]


async def _write(context: Any, operation: Operation, *, say_for: bool = False) -> dict[str, Any]:
    """Run one write as the bot of the calling chat, in one transaction; then the mail and the news."""
    service = _service(context)
    session_id = _session_id(context)
    if session_id is None:
        raise BotError("forbidden", T.WRITER_ONLY_CHAT)
    now = _now_ms(service)

    def work() -> tuple[istore.WriteResult, dict[str, Any], dict[str, tuple[str, str]]]:
        moved: list[dict] = []
        with closing(db.connect(service.db_path)) as conn:
            try:
                with db.transaction(conn):
                    bot, chat_id = items.writer(conn, session_id)
                    result = operation(conn, bot, chat_id, now, moved)
                    # The cards of the mail the write made are queued with it: a crash right after
                    # the commit leaves the message with its card.
                    cards = queue_cards(conn, result.sent) if result.sent else {}
            except BaseException:
                items_files.discard(moved)
                raise
            return result, _answer(conn, bot, result, now, say_for=say_for), cards

    result, answer, cards = await asyncio.to_thread(work)
    for message in result.sent:
        service.orchestration.notify_message(message, cards.get(message["id"]))
    if result.events:
        await service.items_written([result], actor_session=session_id)
    return answer


def _next_event_id(conn: sqlite3.Connection) -> int:
    """The id the next event row will get: the write lock is held, so nobody else takes it."""
    row = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'bot_item_events'").fetchone()
    return (row[0] if row else 0) + 1


def _staged(
    conn: sqlite3.Connection, service: Any, session_id: str, ref: int | str, uploads: list[str] | None,
    moved: list[dict],
) -> tuple[list[dict] | None, int]:
    """The files of a write, moved to their final names; with no uploads, `(None, 0)`."""
    if not uploads:
        return None, 0
    item = istore.resolve(conn, ref)
    if conn.execute("SELECT 1 FROM sessions WHERE session_id = ?", (item["chat_id"],)).fetchone() is None:
        raise BotError("invalid_argument", T.FILES_CHAT_GONE + T.NOTHING_POSTED)
    first = _next_event_id(conn)
    files = items_files.stage(
        service.data_dir, session_id, uploads, item_uid=item["uid"], first_event=first
    )
    moved.extend(files)
    return files, first


def _check_first_event(result: istore.WriteResult, first: int) -> None:
    if first and (not result.events or result.events[0]["id"] != first):
        raise BotError("internal_error", T.INTERNAL_EVENT)


async def _home_chat_for(service: Any, session_id: str | None, for_bot: str, title: str) -> None:
    """`--for` a bot with no Home Chat makes it, as `send --to bot:` does (the request needs a chat to
    land in). A request that will be refused makes none: the checks that need no chat come first, and
    so does one that lands no request (`--for me`, the bot's own name) or whose writer is refused
    (`items.writer`: a worker, past or present, or a conversation that is no chat of a bot)."""

    def look() -> Bot | None:
        with closing(db.connect(service.db_path)) as conn:
            if not session_id or not store.bots_enabled(conn):
                return None
            try:
                writer, _ = items.writer(conn, session_id)  # the rule of the write itself
            except BotError:
                return None  # refused below: it makes no chat
            ref = items.for_ref(for_bot, writer)
            found = store.find_bot(conn, ref) if ref is not None else None
            if found is None or found.paused or found.chat_session_id is not None:
                return None
            # Nothing lands in a chat for oneself: an ordinary item.
            return None if found.id == writer.id else found

    try:
        istore.check_length("title", title)
        found = await asyncio.to_thread(look)
        if found is not None and title.strip():
            await chats.ensure_home_chat(service, found)
    except BotError:
        pass  # the write below says why


@method("bots.items.add")
async def items_add(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    title = _text(params, "title")
    description = _text(params, "description")
    done_means = _text(params, "doneMeans")
    status = _text(params, "status")
    links = _texts(params, "links") or []
    for_bot = _text(params, "for")
    chat = _text(params, "chat")
    service = _service(context)
    if for_bot is not None and chat is None:
        await _home_chat_for(service, _session_id(context), for_bot, title or "")

    def operation(conn, bot, chat_id, now, moved):
        return items.add(
            conn, bot, chat_id, title=title or "", description=description, done_means=done_means,
            status=status, links=links, for_bot=for_bot, chat=chat, now=now, clock=service.clock,
        )

    return await _write(context, operation, say_for=True)


@method("bots.items.set")
async def items_set(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    """Fields, status and comment of the bot's own item in one write. `asks` are the questions of a
    Needs you move (`{prompt, options: [{label, detail?}], recommended?, multi?}`, `recommended`
    counting from 0), `comment` being their context; `files` are upload ids for the comment."""
    ref = _ref(params)
    expected = _expected_version(params)
    fields = {name: _text(params, name) for name in ("title", "description", "doneMeans", "status", "comment", "note", "reason")}
    asks = params.get("asks")
    if asks is not None and not isinstance(asks, list):
        raise BotError("invalid_argument", T.PARAM_NOT_LIST.format(name="asks"))
    uploads = _texts(params, "files")
    service = _service(context)
    session_id = _session_id(context)

    def operation(conn, bot, chat_id, now, moved):
        files, first = _staged(conn, service, session_id, ref, uploads, moved)
        result = items.set_item(
            conn, bot, chat_id, ref, expected_version=expected, title=fields["title"],
            description=fields["description"], done_means=fields["doneMeans"], status=fields["status"],
            comment=fields["comment"], files=files, asks=asks, note=fields["note"],
            reason=fields["reason"], now=now,
        )
        _check_first_event(result, first)
        return result

    return await _write(context, operation)


@method("bots.items.comment")
async def items_comment(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    ref = _ref(params)
    text = _text(params, "text")
    uploads = _texts(params, "files")
    service = _service(context)
    session_id = _session_id(context)

    def operation(conn, bot, chat_id, now, moved):
        files, first = _staged(conn, service, session_id, ref, uploads, moved)
        result = items.comment(
            conn, bot, chat_id, ref, text=text or "", files=files, now=now, clock=service.clock
        )
        _check_first_event(result, first)
        return result

    return await _write(context, operation)


@method("bots.items.done")
async def items_done(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    ref = _ref(params)
    note = _text(params, "note")
    return await _write(
        context, lambda conn, bot, chat_id, now, moved: items.done(conn, bot, chat_id, ref, note=note, now=now)
    )


@method("bots.items.cancel")
async def items_cancel(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    ref = _ref(params)
    reason = _text(params, "reason")
    return await _write(
        context,
        lambda conn, bot, chat_id, now, moved: items.cancel(
            conn, bot, chat_id, ref, reason=reason or "", now=now
        ),
    )


@method("bots.items.link")
async def items_link(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    ref = _ref(params)
    refs = _texts(params, "refs", required=True)
    assert refs is not None
    # `check`: the refusals of a link without the link (the create of an automation with `--item` asks first).
    check = _optional_flag(params, "check")
    return await _write(
        context,
        lambda conn, bot, chat_id, now, moved: items.link(conn, bot, chat_id, ref, refs, now=now, check=check),
        say_for=True,
    )


# --- The files of a comment -----------------------------------------------------------------------------


def _require_writer(service: Any, session_id: str | None) -> None:
    if session_id is None:
        raise BotError("forbidden", T.WRITER_ONLY_CHAT)
    with closing(db.connect(service.db_path)) as conn:
        items.writer(conn, session_id)


@method("bots.items.files.begin")
async def files_begin(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    """Begin the upload of one file: `{name, bytes, image}` gives `{upload}`. The name is only a
    suggestion: the backend picks the one the file keeps."""
    service = _service(context)
    session_id = _session_id(context)
    name = params.get("name")
    size = params.get("bytes")
    image = _optional_flag(params, "image")

    def work() -> dict[str, Any]:
        _require_writer(service, session_id)
        assert session_id is not None
        upload = items_files.begin(
            service.data_dir, session_id, name=name, size=size, image=image  # type: ignore[arg-type]
        )
        return {"upload": upload}

    return await asyncio.to_thread(work)


@method("bots.items.files.chunk")
async def files_chunk(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    """Append a piece (`data`, base64, up to 512 KiB) at `offset`, which must be where the upload is:
    `{upload, received}`. Only the session that began the upload may."""
    service = _service(context)
    session_id = _session_id(context)

    def work() -> dict[str, Any]:
        if session_id is None:
            raise BotError("forbidden", T.WRITER_ONLY_CHAT)
        received = items_files.chunk(
            service.data_dir, session_id, params.get("upload"), params.get("data"), params.get("offset")  # type: ignore[arg-type]
        )
        return {"upload": params["upload"], "received": received}

    return await asyncio.to_thread(work)


@method("bots.items.files.end")
async def files_end(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    """Close the upload, which must hold the declared bytes: `{upload, bytes}`."""
    service = _service(context)
    session_id = _session_id(context)

    def work() -> dict[str, Any]:
        if session_id is None:
            raise BotError("forbidden", T.WRITER_ONLY_CHAT)
        return items_files.end(service.data_dir, session_id, params.get("upload"))  # type: ignore[arg-type]

    return await asyncio.to_thread(work)
