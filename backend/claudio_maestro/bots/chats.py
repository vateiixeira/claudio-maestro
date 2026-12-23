"""The chats of a bot: its Home Chat, the side chats, the new Home Chat, the list of chats and where
mail for a chat goes (RB D.1, SPEC 4.7 and 8.1).

A bot has one Home Chat (`bots.chat_session_id`), made when it is missing, and any number of side
chats. All of them are conversations in the bot's hidden project, born with the bot's model, effort
and permission mode (`create_session_in_transaction` applies the launch policy; never plan mode).
"Home Chat" is only what the screens call the conversation `chat_session_id` points to: the title is
never written to the session, so an earlier Home Chat simply stops having it.

A *closed* chat takes no mail (it goes to the Home Chat instead):

- a side chat the person finished (`sessions.finished`), or discarded (`mark = 'discarded'`); it is
  open again when the person reopens it;
- an earlier Home Chat, once a new one started: `bot_session_context.closed_at` says it, and it stays
  closed whatever the person does with the conversation afterwards.

The Home Chat is never closed: finishing it does not replace it (only a new Home Chat does); the next
message or mail resumes it.

Every change of the bot's chats is serialized per bot with the lock of the bot's settings.
"""

import asyncio
import itertools
import json
import logging
import sqlite3
import threading
from collections import OrderedDict
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from claudio_maestro import db, history, projects
from claudio_maestro.bots import store, texts, titles, work
from claudio_maestro.bots.errors import BotError
from claudio_maestro.bots.store import Bot
from claudio_maestro.orchestration.store.runs import retire_coordinated_by
from claudio_maestro.sessions import BACKGROUND_KINDS, SessionNotFoundError

if TYPE_CHECKING:
    from claudio_maestro.bots.service import BotService
    from claudio_maestro.sessions import SessionRecord

logger = logging.getLogger(__name__)

HOME_CHAT_TITLE = titles.HOME_CHAT_TITLE
CHAT_ID_PREFIX = "chat:"
# What `bot_requests.reason` says about a request that was not read when a new Home Chat started.
NEW_CHAT_REASON = "new-chat"
# Why a chat is closed (the only reason there is today: the person or a new Home Chat ended it).
REASON_ENDED = "ended"

RECENT_MAX = 10
RECENT_WINDOW_SECONDS = 48 * 3600
TITLE_MAX_LENGTH = 80
LAST_TEXT_MAX_LENGTH = 200
# How many lines of a transcript are read for the first words of the person (a Home Chat that lost its name).
EARNED_TITLE_MAX_LINES = 2000
# What the turn context shows of a recent chat (RB A.3.8): the reply and the title are cut.
RECENT_REPLY_MAX_LENGTH = 150

CHAT_NOT_FOUND = "{name} não tem o chat {chat_id}. `maestro bot chats --bot {name}` lista os chats."
NO_HOME_CHAT = "{name} não tem uma conversa principal agora."
BOT_PAUSED = "{name} está pausado. Retome o bot para abrir um chat novo."
FIRST_MESSAGE_FAILED = "O chat {chat_id} foi criado, mas a primeira mensagem não saiu: {reason}"
CLOSE_FAILED = "Não deu para encerrar a conversa principal atual: {reason}"

# What the reader of the last texts returns: (last asked, last said), either one may be missing.
LastTexts = Callable[[str, str], tuple[str | None, str | None]]


# --- Reading ------------------------------------------------------------------------------------


def chat_records(conn: sqlite3.Connection, bot: Bot, session_id: str | None = None) -> list[sqlite3.Row]:
    """The conversations of the bot's folder that are chats, with whether each was closed as an earlier
    Home Chat; newest activity first. The conversations of a Look around and of a tidy-up are no chats
    (`db.NOT_BACKGROUND`): they are in no list, no "other chats" note and take no mail."""
    query = (
        "SELECT s.session_id, s.title, s.created_at, s.last_activity_at, s.finished, s.mark,"
        " s.cwd, s.history_dir, c.closed_at"
        " FROM sessions s LEFT JOIN bot_session_context c ON c.session_id = s.session_id"
        f" WHERE s.project_id = ? AND s.{db.NOT_BACKGROUND}"
    )
    params: list[Any] = [bot.project_id]
    if session_id is not None:
        query += " AND s.session_id = ?"
        params.append(session_id)
    query += " ORDER BY s.last_activity_at DESC, s.created_at DESC"
    return conn.execute(query, params).fetchall()


def round_run(conn: sqlite3.Connection, session_id: str) -> str | None:
    """The run that opened the conversation when it is a round (see `is_round`), else None."""
    row = conn.execute(
        "SELECT s.automation_run_id FROM sessions s JOIN bots b ON b.project_id = s.project_id"
        " WHERE s.session_id = ? AND s.automation_run_id IS NOT NULL",
        (session_id,),
    ).fetchone()
    return None if row is None else row[0]


def is_round(conn: sqlite3.Connection, session_id: str) -> bool:
    """Whether the conversation is a round: one a run of an automation of a bot opened. Its owner does
    not follow it, so it holds nothing for them (what matters goes to the Home Chat)."""
    return round_run(conn, session_id) is not None


def round_sessions(conn: sqlite3.Connection, bot: Bot) -> list[str]:
    """The rounds of the bot (see `is_round`), newest first."""
    rows = conn.execute(
        "SELECT session_id FROM sessions WHERE project_id = ? AND automation_run_id IS NOT NULL"
        " ORDER BY created_at DESC, rowid DESC",
        (bot.project_id,),
    ).fetchall()
    return [row["session_id"] for row in rows]


def is_closed(row: sqlite3.Row, bot: Bot) -> bool:
    if row["session_id"] == bot.chat_session_id:
        return False
    return bool(row["finished"]) or row["mark"] == "discarded" or row["closed_at"] is not None


def display_title(bot: Bot, session_id: str, raw_title: str | None) -> str | None:
    """What the screens call the chat `session_id` of the bot, whose stored title is `raw_title`:
    "Home Chat" for the current Home Chat, the stored title for any other chat, None for a chat that
    has none (yet): an earlier Home Chat that was not titled by its content has none either, its
    stored title being the kickoff. Every screen, notice and history entry that names a chat uses it
    (`titles.session_title`), never the stored title."""
    title = titles.session_title(raw_title, home=session_id == bot.chat_session_id)
    return None if not title or title == history.DEFAULT_APP_TITLE else title


def _title(row: sqlite3.Row, bot: Bot) -> str | None:
    return display_title(bot, row["session_id"], row["title"])


def _directory(row: sqlite3.Row) -> str:
    return row["history_dir"] or row["cwd"]


def one_line(text: str, limit: int = LAST_TEXT_MAX_LENGTH) -> str:
    collapsed = " ".join(text.split())
    return collapsed if len(collapsed) <= limit else collapsed[: limit - 1] + "…"


def _texts_of(content: Any) -> list[str]:
    if isinstance(content, str):
        return [content]
    if isinstance(content, list):
        return [
            block["text"]
            for block in content
            if isinstance(block, dict) and block.get("type") == "text"
            and isinstance(block.get("text"), str)
        ]
    return []


TAIL_BLOCK_BYTES = 64 * 1024
# How far back from the end of a transcript the last texts are looked for before giving up.
TAIL_LIMIT_BYTES = 8 * 1024 * 1024
LAST_TEXTS_CACHE_MAX = 512

# (session id, file, mtime in ns, size) -> (last asked, last said).
_last_texts_cache: "OrderedDict[tuple[str, str, int, int], tuple[str | None, str | None]]" = (
    OrderedDict()
)
_last_texts_lock = threading.Lock()


def clear_last_texts_cache() -> None:
    with _last_texts_lock:
        _last_texts_cache.clear()


def read_block(path: Path, offset: int, length: int) -> bytes:
    """`length` bytes of the file from `offset`."""
    with open(path, "rb") as file:
        file.seek(offset)
        return file.read(length)


def _entry_texts(raw: bytes) -> tuple[str, str] | None:
    """`("user", text)` or `("assistant", text)` for a line of the main chain that has text a person
    would read; None for anything else (tool results, subagents, notes of the CLI, a half line)."""
    from claudio_maestro.conversation import classify_user_text

    if not raw.strip() or b'"type":"tool_result"' in raw:
        return None
    try:
        entry = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if not isinstance(entry, dict) or entry.get("type") not in ("user", "assistant"):
        return None
    if entry.get("isSidechain") or entry.get("isMeta") or entry.get("isCompactSummary"):
        return None
    message = entry.get("message")
    texts = _texts_of(message.get("content") if isinstance(message, dict) else None)
    if entry["type"] == "assistant":
        joined = "\n".join(text for text in texts if text.strip())
        return ("assistant", joined) if joined.strip() else None
    for text in reversed(texts):
        kept, _notice = classify_user_text(text)
        if kept.strip():
            return "user", kept
    return None


def tail_last_texts(
    path: Path,
    size: int,
    *,
    read: Callable[[Path, int, int], bytes] = read_block,
    block: int = TAIL_BLOCK_BYTES,
    limit: int = TAIL_LIMIT_BYTES,
) -> tuple[str | None, str | None]:
    """What the person last asked and what the conversation last said (one line each), from the
    transcript at `path`, whose size is `size`. It reads the file backwards in blocks of `block`
    bytes, only as far as needed to find both (at most `limit` bytes), through `read(path, offset,
    length)`: the subagents' files and the rest of the transcript are never read."""
    asked = said = None
    end, spent = size, 0
    carried = b""  # the start of a line whose beginning lies before what was read
    while end > 0 and spent < limit and (asked is None or said is None):
        length = min(block, end, limit - spent)
        start = end - length
        pieces = read(path, start, length).split(b"\n")
        spent += length
        end = start
        pieces[-1] += carried
        carried = pieces[0] if start > 0 else b""
        for raw in reversed(pieces[1:] if start > 0 else pieces):
            found = _entry_texts(raw)
            if found is None:
                continue
            kind, text = found
            if kind == "assistant" and said is None:
                said = one_line(text)
            elif kind == "user" and asked is None:
                asked = one_line(text)
            if asked is not None and said is not None:
                break
    return asked, said


def read_last_texts(session_id: str, directory: str) -> tuple[str | None, str | None]:
    """What the person (or the mail) last asked in a conversation and what it last said, each in
    one line, from the end of its transcript in `~/.claude/projects` (`tail_last_texts`), cached by
    conversation, file, modification time and size. Blocking: run it in a thread. A transcript that
    cannot be found or read gives nothing."""
    try:
        path = history.sdk_session_file(session_id, directory)
        if path is None:
            return None, None
        stat = path.stat()
        key = (session_id, str(path), stat.st_mtime_ns, stat.st_size)
        with _last_texts_lock:
            cached = _last_texts_cache.get(key)
            if cached is not None:
                _last_texts_cache.move_to_end(key)
                return cached
        found = tail_last_texts(path, stat.st_size)
    except OSError:
        return None, None
    except Exception:
        logger.exception("Falha ao ler o histórico da sessão %s", session_id)
        return None, None
    with _last_texts_lock:
        _last_texts_cache[key] = found
        while len(_last_texts_cache) > LAST_TEXTS_CACHE_MAX:
            _last_texts_cache.popitem(last=False)
    return found


def _last(last_texts: LastTexts | None, row: sqlite3.Row) -> tuple[str | None, str | None]:
    if last_texts is None:
        return None, None
    try:
        return last_texts(row["session_id"], _directory(row))
    except Exception:
        logger.exception("Falha ao ler o último texto do chat %s", row["session_id"])
        return None, None


def list_chats(
    conn: sqlite3.Connection,
    bot: Bot,
    *,
    include_closed: bool,
    caller_session_id: str | None,
    last_texts: LastTexts | None = None,
) -> list[dict[str, Any]]:
    """The bot's chats as `{id, title, lastActivityAt, lastAsked, lastSaid, home, self, closed,
    reason}` (RB D.1.5): the Home Chat first, then the others, newest activity first. Closed chats
    only with `include_closed`. `title` is None for a chat that has none yet, `lastActivityAt` is in
    seconds, `self` marks the chat that is asking, `reason` is `ended` for a closed chat.

    `last_texts(session_id, directory)` supplies `lastAsked` and `lastSaid` (see
    `read_last_texts`); without it they are None."""
    result = []
    for row in chat_records(conn, bot):
        closed = is_closed(row, bot)
        if closed and not include_closed:
            continue
        asked, said = _last(last_texts, row)
        result.append({
            "id": f"{CHAT_ID_PREFIX}{row['session_id']}",
            "title": _title(row, bot),
            "lastActivityAt": row["last_activity_at"],
            "lastAsked": asked,
            "lastSaid": said,
            "home": row["session_id"] == bot.chat_session_id,
            "self": row["session_id"] == caller_session_id,
            "closed": closed,
            "reason": REASON_ENDED if closed else None,
        })
    result.sort(key=lambda chat: not chat["home"])  # stable: the others keep newest first
    return result


async def chat_rows(
    service: "BotService", bot: Bot, *, include_closed: bool, caller_session_id: str | None = None
) -> list[dict[str, Any]]:
    """`list_chats` for the routes: in a thread, reading the transcripts for the last texts."""

    def read() -> list[dict[str, Any]]:
        with closing(db.connect(service.db_path)) as conn:
            return list_chats(
                conn, store.get_bot(conn, bot.id) or bot, include_closed=include_closed,
                caller_session_id=caller_session_id, last_texts=read_last_texts,
            )

    return await asyncio.to_thread(read)


def chat_session(conn: sqlite3.Connection, bot: Bot, chat_id: str) -> str:
    """The conversation of a chat id (`chat:<id>`, or the bare id), whether the chat is open or
    closed: the mail goes through `mail_session`. `bot_chat_not_found` when the bot has no such
    chat (it is another bot's, no bot's, or gone)."""
    session_id = chat_id[len(CHAT_ID_PREFIX):] if chat_id.startswith(CHAT_ID_PREFIX) else chat_id
    if session_id and chat_records(conn, bot, session_id):
        return session_id
    raise BotError(
        "bot_chat_not_found", CHAT_NOT_FOUND.format(name=bot.name, chat_id=chat_id),
        {"chat": chat_id},
    )


def mail_session(conn: sqlite3.Connection, bot: Bot, session_id: str) -> str:
    """The conversation that takes mail meant for `session_id`: the same one when it is an open chat
    of the bot, the Home Chat when it is closed, gone or not the bot's (RB D.1.4). `bot_chat_not_found`
    when there is no Home Chat to fall back to (`ensure_home_chat` makes one)."""
    rows = chat_records(conn, bot, session_id)
    if rows and not is_closed(rows[0], bot):
        return session_id
    home = bot.chat_session_id
    if home and chat_records(conn, bot, home):
        return home
    raise BotError("bot_chat_not_found", NO_HOME_CHAT.format(name=bot.name), {"bot": bot.id})


def recent_chats(
    conn: sqlite3.Connection,
    bot: Bot,
    *,
    exclude: str,
    now: float,
    last_texts: LastTexts | None = None,
) -> list[dict[str, Any]]:
    """The bot's other open chats with activity in the last 48 hours, newest first, at most 10:
    `{id, title, lastActivityAt, lastSaid, home}`, the title cut to 80 characters and the reply to
    150. `exclude` is the chat that asks. The turn context (Task 7) formats them."""
    result = []
    for row in chat_records(conn, bot):
        if row["session_id"] == exclude or is_closed(row, bot):
            continue
        if now - row["last_activity_at"] > RECENT_WINDOW_SECONDS:
            continue
        _asked, said = _last(last_texts, row)
        title = _title(row, bot)
        result.append({
            "id": f"{CHAT_ID_PREFIX}{row['session_id']}",
            "title": None if title is None else one_line(title, TITLE_MAX_LENGTH),
            "lastActivityAt": row["last_activity_at"],
            "lastSaid": None if said is None else one_line(said, RECENT_REPLY_MAX_LENGTH),
            "home": row["session_id"] == bot.chat_session_id,
        })
        if len(result) == RECENT_MAX:
            break
    return result


# --- Making chats -------------------------------------------------------------------------------


def create_chat_session(
    service: "BotService", conn: sqlite3.Connection, bot: Bot, *, automation_run_id: str | None = None
) -> "SessionRecord":
    """A new conversation in the bot's folder, born with the bot's model, effort and mode (never
    plan). `automation_run_id` is the run of an automation the conversation is made for, written with
    the row. Inside the caller's transaction."""
    project = projects.get_project(conn, bot.project_id)
    return service.sessions.create_session_in_transaction(
        conn, project, None, model=bot.model, effort=bot.effort, automation_run_id=automation_run_id
    )


def create_background_session(
    service: "BotService",
    conn: sqlite3.Connection,
    bot: Bot,
    kind: Literal["look", "tidy"],
    title: str,
) -> "SessionRecord":
    """The conversation of a Look around (`look`) or a tidy-up (`tidy`) of the bot: in its folder, with the
    bot's model, effort and mode, `title` for good (`title_custom`) and `background = kind` written with the
    row, so it is hidden from every list from the moment it exists. Inside the caller's transaction."""
    if kind not in BACKGROUND_KINDS:
        raise ValueError(f"tipo de sessão de fundo desconhecido: {kind!r}")
    project = projects.get_project(conn, bot.project_id)
    return service.sessions.create_session_in_transaction(
        conn, project, None, model=bot.model, effort=bot.effort, background=kind, title=title
    )


def _lock(service: "BotService", bot_id: str) -> asyncio.Lock:
    # Not reentrant: while this lock is held (ensure/new Home Chat, a change of the bot's settings),
    # nothing it awaits may wait for the same bot's lock again. In particular the end-of-turn hooks
    # must never wait for `ensure_home_chat` of their own bot while they hold it.
    return service._locks.setdefault(bot_id, asyncio.Lock())


def _current(conn: sqlite3.Connection, service: "BotService", bot_id: str) -> Bot:
    bot = store.get_bot(conn, bot_id)
    if bot is None or bot_id in service._deleting:
        raise BotError("bot_not_found", store.BOT_NOT_FOUND)
    return bot


def _session_exists(conn: sqlite3.Connection, bot: Bot, session_id: str | None) -> bool:
    return session_id is not None and bool(chat_records(conn, bot, session_id))


async def _announce(service: "BotService", *session_ids: str) -> None:
    announce = getattr(service.sessions, "announce_session", None)
    if announce is None:
        return
    for session_id in session_ids:
        try:
            await announce(session_id)
        except Exception:
            logger.exception("Falha ao anunciar a sessão %s do bot", session_id)


async def ensure_home_chat(service: "BotService", bot: Bot) -> str:
    """The bot's Home Chat, made first when it has none or its conversation is gone. One at a time
    per bot, so concurrent callers share the one that is made."""
    async with _lock(service, bot.id):
        session_id, changed = await asyncio.to_thread(_ensure_blocking, service, bot.id)
    if changed is not None:
        service._remember(changed)
        service.changed()
        await _announce(service, session_id)
    return session_id


def _ensure_blocking(service: "BotService", bot_id: str) -> tuple[str, Bot | None]:
    with closing(db.connect(service.db_path)) as conn, db.transaction(conn):
        bot = _current(conn, service, bot_id)
        if _session_exists(conn, bot, bot.chat_session_id):
            assert bot.chat_session_id is not None
            return bot.chat_session_id, None
        record = create_chat_session(service, conn, bot)
        updated = store.update_bot(
            conn, bot.id, clock=service.clock, chat_session_id=record.session_id
        )
        return record.session_id, updated


def _require_open(service: "BotService", bot: Bot | None = None) -> None:
    service.require_enabled()
    if bot is not None and bot.paused:
        raise BotError("bot_paused", BOT_PAUSED.format(name=bot.name), {"bot": bot.id})


async def start_side_chat(
    service: "BotService", bot: Bot, *, title: str | None, first_message: str | None,
    automation_run_id: str | None = None,
) -> str:
    """A new chat besides the Home Chat, with the title if there is one and the first message sent
    to it (the send is awaited, not the turn). Not for a paused bot. `automation_run_id` is the run
    of an automation the chat is made for (it is written with the row of the conversation)."""
    title = title.strip()[:TITLE_MAX_LENGTH].strip() if isinstance(title, str) else None

    def make() -> str:
        with closing(db.connect(service.db_path)) as conn, db.transaction(conn):
            current = _current(conn, service, bot.id)
            _require_open(service, current)
            return create_chat_session(service, conn, current, automation_run_id=automation_run_id).session_id

    service.require_enabled()
    session_id = await asyncio.to_thread(make)
    if title:
        await service.sessions.update(session_id, title=title)
    service.changed()
    await _announce(service, session_id)
    if first_message and first_message.strip():
        try:
            await service.sessions.send(session_id, first_message)
        except Exception as error:
            # The chat exists (and is listed); the caller learns which one and why nothing was sent.
            chat_id = f"{CHAT_ID_PREFIX}{session_id}"
            logger.warning("A primeira mensagem do chat %s não saiu: %s", chat_id, error)
            raise BotError(
                "bot_chat_first_message_failed",
                FIRST_MESSAGE_FAILED.format(chat_id=chat_id, reason=error),
                {"session_id": session_id, "chat": chat_id},
            ) from error
    return session_id


async def new_home_chat(service: "BotService", bot: Bot) -> str:
    """Start a new Home Chat (RB D.1.4), in this order: close the old conversation; make the new
    one; make it the Home Chat; move what the person queued to it; drop the requests nobody read
    (and tell their senders); the old one becomes a closed chat; retire the Runs it coordinated.
    The old conversation stays in the history. One at a time per bot; if the old one cannot be
    closed nothing changes (`bot_chat_close_failed`)."""
    service.require_enabled()
    async with _lock(service, bot.id):
        old = await asyncio.to_thread(_read_home, service, bot.id)
        # Closing the old chat ends its turn: its queue must not go out then, it goes to the new one.
        try:
            if old is not None:
                await service.hold_queue(old)
                try:
                    await service.sessions.close_silently(old, interrupt=True)
                except SessionNotFoundError:
                    pass
                except Exception as error:
                    raise BotError(
                        "bot_chat_close_failed", CLOSE_FAILED.format(reason=error), {"bot": bot.id}
                    ) from error
            new, dropped, updated, earned = await asyncio.to_thread(
                _replace_blocking, service, bot.id, old
            )
        finally:
            if old is not None:
                service.release_queue(old)
    service._remember(updated)
    service.changed()
    if old is not None:
        loaded = service.sessions.loaded_record(old)
        if loaded is not None and not loaded.title_custom:
            loaded.title = earned or history.DEFAULT_APP_TITLE
    if old is not None:
        service._closed_chats.add(old)  # for good: its summary says it is closed
    # What the person queued for the old chat is the new one's now (the rows moved above).
    await service.requeue(new, old)
    await _announce(service, *(session_id for session_id in (old, new) if session_id))
    if old is not None:
        await _retire_runs(service, old)
    if dropped:
        await _tell_senders(service, dropped)
    return new


def _read_home(service: "BotService", bot_id: str) -> str | None:
    with closing(db.connect(service.db_path)) as conn:
        bot = _current(conn, service, bot_id)
        return bot.chat_session_id if _session_exists(conn, bot, bot.chat_session_id) else None


def _replace_blocking(
    service: "BotService", bot_id: str, old: str | None
) -> tuple[str, list[dict[str, Any]], Bot, str | None]:
    """Steps 2 to 6, in one transaction: either the new Home Chat is the bot's with everything that
    goes with it, or nothing changed."""
    now = int(service.clock())
    earned = _earned_title(service, old) if old is not None else None
    with closing(db.connect(service.db_path)) as conn, db.transaction(conn):
        bot = _current(conn, service, bot_id)
        record = create_chat_session(service, conn, bot)
        updated = store.update_bot(
            conn, bot.id, clock=service.clock, chat_session_id=record.session_id
        )
        dropped: list[dict[str, Any]] = []
        if old is not None:
            conn.execute(
                "UPDATE bot_pending_sends SET session_id = ? WHERE session_id = ?",
                (record.session_id, old),
            )
            dropped = _drop_unread_requests(conn, old, NEW_CHAT_REASON, now)
            # The old conversation is closed to the person: what it started is forgotten with it.
            work.forget(conn, old, int(service.clock() * 1000))
            # ...and it loses the name: it is titled by its content, as any chat is (or has none).
            conn.execute(
                "UPDATE sessions SET title = ? WHERE session_id = ? AND title_custom = 0",
                (earned or history.DEFAULT_APP_TITLE, old),
            )
            conn.execute(
                "INSERT INTO bot_session_context (session_id, bot_id, updated_at, closed_at)"
                " SELECT session_id, ?, ?, ? FROM sessions WHERE session_id = ?"
                " ON CONFLICT(session_id) DO UPDATE SET"
                " closed_at = excluded.closed_at, updated_at = excluded.updated_at",
                (bot.id, now, now, old),
            )
        return record.session_id, dropped, updated, earned


def _earned_title(service: "BotService", session_id: str) -> str | None:
    """The title the conversation earns from its content once it is not the Home Chat any more: what
    a chat that begins with its first message is called, here the first message of the person after
    the kickoff (RB D.1.4; the cards of agents' mail are not the person's). None when there is none,
    when the person named it, or when its transcript cannot be read. Blocking."""
    from claudio_maestro.orchestration.origin import OriginResolver
    from claudio_maestro.termformat import terminal_title_text

    try:
        with closing(db.connect(service.db_path)) as conn:
            row = conn.execute(
                "SELECT cwd, history_dir, title_custom FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        if row is None or row["title_custom"]:
            return None
        path = history.sdk_session_file(session_id, _directory(row))
        if path is None:
            return None
        card_of = OriginResolver(service.db_path).snapshot(session_id)
        with open(path, "rb") as file:
            for raw in itertools.islice(file, EARNED_TITLE_MAX_LINES):
                found = _entry_texts(raw)
                if found is None or found[0] != "user":
                    continue
                text = found[1]
                if text.strip() == texts.KICKOFF or card_of(text) is not None:
                    continue
                title = history.truncate_title(terminal_title_text(text))
                if title:
                    return title
    except Exception:
        logger.exception("Falha ao ler o início do chat %s", session_id)
    return None


def _drop_unread_requests(
    conn: sqlite3.Connection, session_id: str, reason: str, now: int
) -> list[dict[str, Any]]:
    """The requests to the conversation that were not answered yet (`open` or `read`) become
    `dropped` with `reason`; the rows as they were are returned, for the senders' notice."""
    rows = [
        dict(row)
        for row in conn.execute(
            "SELECT * FROM bot_requests WHERE to_session_id = ? AND state IN ('open', 'read')"
            " ORDER BY created_at, message_id",
            (session_id,),
        )
    ]
    for row in rows:
        conn.execute(
            "UPDATE bot_requests SET state = 'dropped', reason = ?, settled_at = ?"
            " WHERE message_id = ?",
            (reason, now, row["message_id"]),
        )
        row["reason"] = reason
        row["state"] = "dropped"
    return rows


async def _retire_runs(service: "BotService", session_id: str) -> None:
    try:
        await service.orchestration.run(
            lambda unit: retire_coordinated_by(unit.conn, [session_id], unit.clock())
        )
    except Exception:
        logger.exception("Falha ao aposentar os Runs do chat antigo %s", session_id)


async def _tell_senders(service: "BotService", rows: list[dict[str, Any]]) -> None:
    try:
        await service.notify_dropped_requests(rows)
    except Exception:
        logger.exception("Falha ao avisar quem mandou os pedidos descartados")
