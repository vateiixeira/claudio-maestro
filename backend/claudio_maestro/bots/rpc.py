"""The methods of the runtime socket about bots (`bots.list`, `bots.chats`, `bots.chats.open`,
`bots.chat.reset`, `bots.memory.forget`) and the two that tell a bot what the person works on
(`repo.list`, `worktree.ps`): what `maestro bot`, `maestro repo list` and `maestro worktree ps`
call (RB B.4, B.5, D.1.5; SPEC 4.14).

Who calls is never a parameter. A session's bot is the one whose folder the conversation lives in
(`store.bot_of_session`): a bot's own chats act for their bot, any other conversation (a worker, a
chat of the person's project) acts for nobody. `bot` only names a bot to *read* (`list`, `chats`,
`chats open`); the person, who has no session, also names the bot to change, since nothing else says
which. A bot's chat naming another bot to change it is refused.

Reading is blocking (the database, the transcripts): it runs in a thread. A refusal is a `BotError`
leaving as an `RpcError` with the same code, message and data.
"""

import asyncio
import functools
import json
import re
import sqlite3
import time
import uuid
from collections.abc import Awaitable, Callable
from contextlib import closing
from pathlib import Path
from typing import Any

from claudio_maestro import db, history, projects
from claudio_maestro.automations import chat_rows
from claudio_maestro.bots import (
    background,
    chats,
    items_texts,
    look_config,
    look_texts,
    memory,
    store,
    suggestions,
    texts,
    turns,
)
from claudio_maestro.bots import home as bot_home
from claudio_maestro.bots.errors import BotError
from claudio_maestro.bots.store import Bot
from claudio_maestro.github import reply, signin
from claudio_maestro.orchestration.store.dispatches import (
    creator_line,
    latest_worker_dispatch,
)
from claudio_maestro.orchestration.worktrees import repo_roots
from claudio_maestro.runtime_rpc.protocol import RpcError, SessionCaller

Handler = Callable[[Any, dict[str, Any]], Awaitable[Any]]
METHODS: dict[str, Handler] = {}

# What a bot's list shows of what each bot is for: its description, cut at a word (RB
# `BOT_SPECIALTY_MAX_LENGTH`).
SPECIALTY_MAX_LENGTH = 120
# What `worktree ps` shows of a conversation: its title and what was last asked and said.
PS_TEXT_MAX_LENGTH = 150
# The most conversations `worktree ps` lists (the newest of each project first); the rest is counted.
WORKTREE_PS_MAX_ROWS = 200

_SINCE = re.compile(r"(\d+)([mhd])")
_SINCE_UNITS = {"m": 60, "h": 3600, "d": 86400}
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def guard(handler: Handler) -> Handler:
    """A `BotError` the handler raises leaves as an `RpcError` with the same code, message and data."""

    @functools.wraps(handler)
    async def wrapped(context: Any, params: dict[str, Any]) -> Any:
        try:
            return await handler(context, params)
        except BotError as error:
            raise RpcError(error.code, error.message, error.data or None) from error

    return wrapped


def method(name: str) -> Callable[[Handler], Handler]:
    """Register the method; a `BotError` it raises leaves as an `RpcError`."""

    def register(handler: Handler) -> Handler:
        wrapped = guard(handler)
        METHODS[name] = wrapped
        return wrapped

    return register


# --- Who calls, what they name ------------------------------------------------------------------


def _service(context: Any) -> Any:
    bots = getattr(context.app_state, "bots", None)
    if bots is None:
        raise BotError("bots_disabled", texts.REQUEST_BOTS_DISABLED)
    bots.require_enabled()
    return bots


def _session_id(context: Any) -> str | None:
    caller = context.caller
    return caller.session_id if isinstance(caller, SessionCaller) else None


def _optional_text(params: dict[str, Any], name: str) -> str | None:
    value = params.get(name)
    if value is None:
        return None
    if not isinstance(value, str):
        raise BotError("invalid_argument", texts.CLI_FLAG_NOT_TEXT.format(name=name))
    return value.strip() or None


def _optional_flag(params: dict[str, Any], name: str) -> bool:
    value = params.get(name)
    if value is None:
        return False
    if not isinstance(value, bool):
        raise BotError("invalid_argument", texts.CLI_FLAG_NOT_BOOLEAN.format(name=name))
    return value


def _named_or_own(conn: sqlite3.Connection, session_id: str | None, ref: str | None) -> Bot:
    """The bot `ref` names (its name or id, case aside), else the bot of the calling chat."""
    if ref is not None:
        bot = store.find_bot(conn, ref)
        if bot is None:
            raise BotError("bot_not_found", texts.REQUEST_BOT_NOT_FOUND.format(ref=ref))
        return bot
    own = store.bot_of_session(conn, session_id) if session_id else None
    if own is None:
        raise BotError("invalid_argument", texts.CLI_NAME_THE_BOT)
    return own


def _acting_bot(
    conn: sqlite3.Connection, session_id: str | None, ref: str | None, refusal: str
) -> Bot:
    """The bot a change is for. The person names it; a bot's chat acts for its own bot, and anyone
    else (another bot's chat, a worker, a conversation of a project) is refused with `refusal`."""
    if session_id is None:
        return _named_or_own(conn, None, ref)
    own = store.bot_of_session(conn, session_id)
    named = store.find_bot(conn, ref) if ref is not None else own
    if own is None or named is None or named.id != own.id:
        raise BotError("forbidden", refusal)
    return own


def _specialty(description: str | None) -> str | None:
    """What a bot is for, from its description: one line, cut at a word near the cap."""
    if not description:
        return None
    text = _CONTROL.sub(" ", description)
    if len(text) <= SPECIALTY_MAX_LENGTH:
        return text
    cut = text[: SPECIALTY_MAX_LENGTH - 1]
    space = cut.rfind(" ")
    return (cut[:space] if space > SPECIALTY_MAX_LENGTH / 2 else cut).rstrip() + "…"


# --- bots.list ----------------------------------------------------------------------------------


@method("bots.list")
async def bots_list(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    """Every bot, for the others to know who to ask: `{bots: [{id, name, address, idAddress, agent,
    description, specialty, paused, self, chats: {count, home, current}}]}`. `self` marks the bot of
    the calling chat, `chats.current` the chat of that bot the call comes from (`{home, title}`)."""
    service = _service(context)
    session_id = _session_id(context)

    def read() -> list[dict[str, Any]]:
        with closing(db.connect(service.db_path)) as conn:
            own = store.bot_of_session(conn, session_id) if session_id else None
            entries = []
            for bot in store.list_bots(conn):
                try:
                    description = service.view(bot)["description"]
                except BotError:
                    description = None  # a folder the Maestro does not read
                rows = chats.list_chats(
                    conn, bot, include_closed=False, caller_session_id=session_id
                )
                here = next((row for row in rows if row["self"]), None)
                entries.append({
                    "id": bot.id,
                    "name": bot.name,
                    "address": texts.bot_address(bot.name),
                    "idAddress": f"bot:{bot.id}",
                    "agent": "claude",
                    "description": description,
                    "specialty": _specialty(description),
                    "paused": bot.paused,
                    "self": own is not None and own.id == bot.id,
                    "chats": {
                        "count": len(rows),
                        "home": any(row["home"] for row in rows),
                        "current": None if here is None else {
                            "home": here["home"], "title": None if here["home"] else here["title"],
                        },
                    },
                })
            return entries

    return {"bots": await asyncio.to_thread(read)}


# --- bots.chats, bots.chats.open ----------------------------------------------------------------


def _resolve_read(service: Any, session_id: str | None, ref: str | None) -> Bot:
    with closing(db.connect(service.db_path)) as conn:
        return _named_or_own(conn, session_id, ref)


@method("bots.chats")
async def bots_chats(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    """The chats of a bot (`bot`, else the one of the calling chat), the Home Chat first:
    `{bot, address, chats: [{id, title, lastActivityAt, lastAsked, lastSaid, home, self, closed,
    reason}]}`. The chats a new Home Chat closed only with `all`."""
    service = _service(context)
    session_id = _session_id(context)
    ref = _optional_text(params, "bot")
    include_closed = _optional_flag(params, "all")
    bot = await asyncio.to_thread(_resolve_read, service, session_id, ref)
    rows = await chats.chat_rows(
        service, bot, include_closed=include_closed, caller_session_id=session_id
    )
    return {"bot": bot.name, "address": texts.bot_address(bot.name), "chats": rows}


@method("bots.chats.open")
async def bots_chats_open(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    """Check that the bot has the open chat `id` (`chat:<id>` or the bare id) and answer its line.
    Showing it on the screen is not done yet (`opened` is false); a closed or unknown chat is
    `bot_chat_not_found`."""
    service = _service(context)
    session_id = _session_id(context)
    ref = _optional_text(params, "bot")
    chat_id = _optional_text(params, "id")
    if chat_id is None:
        raise BotError("invalid_argument", texts.CLI_CHAT_ID_MISSING)
    wanted = chat_id if chat_id.startswith(chats.CHAT_ID_PREFIX) else chats.CHAT_ID_PREFIX + chat_id

    def read() -> dict[str, Any]:
        with closing(db.connect(service.db_path)) as conn:
            bot = _named_or_own(conn, session_id, ref)
            rows = chats.list_chats(
                conn, bot, include_closed=True, caller_session_id=session_id,
                last_texts=chats.read_last_texts,
            )
        row = next((row for row in rows if row["id"] == wanted), None)
        if row is None or row["closed"]:
            raise BotError(
                "bot_chat_not_found", texts.CLI_CHAT_NOT_OPEN.format(
                    name=bot.name, bot_arg=json.dumps(bot.name, ensure_ascii=False), chat_id=chat_id
                ),
                {"chat": chat_id},
            )
        return {
            "bot": bot.name, "address": texts.bot_address(bot.name), "chat": row, "opened": False,
        }

    return await asyncio.to_thread(read)


# --- bots.chat.reset ----------------------------------------------------------------------------


@method("bots.chat.reset")
async def bots_chat_reset(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    """Start a new Home Chat: the old one stops and goes to the history, the queue and the memory
    stay (`chats.new_home_chat`). At once, whoever asks and whenever, the Home Chat in the middle
    of its own turn included (Orca's `bots.chat.reset`). Only the Home Chat of the bot itself may
    ask, or the person naming the bot; a chat of a bot that is not its Home Chat is an
    `invalid_argument`, and so is a conversation that names no bot. `{bot, sessionId, chat}`."""
    service = _service(context)
    session_id = _session_id(context)
    ref = _optional_text(params, "bot")

    def resolve() -> Bot:
        with closing(db.connect(service.db_path)) as conn:
            bot = _named_or_own(conn, session_id, ref)
        if session_id is not None and bot.chat_session_id != session_id:
            raise BotError("invalid_argument", texts.CLI_RESET_FORBIDDEN)
        return bot

    bot = await asyncio.to_thread(resolve)
    started = await chats.new_home_chat(service, bot)
    return {"bot": bot.name, "sessionId": started, "chat": f"{chats.CHAT_ID_PREFIX}{started}"}


# --- bots.memory.forget -------------------------------------------------------------------------


@method("bots.memory.forget")
async def bots_memory_forget(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    """Take a fact out of the bot's MEMORY.md: every line stating it goes (`memory.forget`). Only
    a chat of the bot itself may ask (the spec: the bot forgets, the person edits the file); the
    person, and a conversation that is no bot's, are told to run it from a chat of the bot. `bot`
    only matters to refuse a chat that names another bot. `{bot, forgot, line}`.

    The line leaves the file and the record of what the Maestro last saw of it (`memory_snapshot`)
    together, under the memory lock, and the history entry is written at once, by the bot's chat
    (RB B.4.6): the end of the turn of another chat of the same bot finds no difference, so it
    cannot put the line back, and the end of this turn finds nothing left to record. A bot with no
    snapshot yet gets one now. `note_forgotten` stays as the second guard."""
    service = _service(context)
    session_id = _session_id(context)
    ref = _optional_text(params, "bot")
    fact = params.get("fact")
    if session_id is None:
        raise BotError("invalid_argument", texts.CLI_FORGET_FROM_BOT_CHAT)
    if not isinstance(fact, str) or not fact.strip():
        raise BotError("invalid_argument", texts.CLI_FORGET_NO_FACT)

    def work() -> dict[str, Any]:
        with closing(db.connect(service.db_path)) as conn:
            if store.bot_of_session(conn, session_id) is None:
                raise BotError("invalid_argument", texts.CLI_FORGET_FROM_BOT_CHAT)
            bot = _acting_bot(conn, session_id, ref, texts.CLI_FORGET_FORBIDDEN)
        home = service.home_of(bot)
        path = home / "MEMORY.md"
        with service.memory_lock(bot.id):
            if path.is_symlink() or (path.exists() and not path.is_file()):
                raise BotError("invalid_argument", texts.CLI_FORGET_NO_FILE)
            text = bot_home.read_memory(home)
            try:
                new_text, line = memory.forget(text, fact)
            except BotError as error:
                if error.message == memory.NO_MATCH:
                    raise BotError("invalid_argument", texts.CLI_FORGET_NO_MATCH) from error
                raise
            # Noted before the write: if the write fails nothing was forgotten, and a line that
            # is still there is not put back by anyone.
            service.note_forgotten(session_id, line)
            memory._write_atomic(path, new_text)
            _record_forget(service, bot, line, session_id, text)
        return {"bot": bot.name, "forgot": True, "line": line}

    return await asyncio.to_thread(work)


def _record_forget(service: Any, bot: Bot, line: str, session_id: str, text: str) -> None:
    """A chat of the bot forgot `line` (`text` is the file as it was before): what the Maestro last
    saw of the file (`bots.memory_snapshot`) loses the line too, and the history says the bot's chat
    did it, in one transaction. What is not in the snapshot (a fact of this very turn, not yet
    settled) has no entry: the end of the turn sees it neither added nor removed.

    A bot with no snapshot yet (its first turns) gets one now, without the line: the file as it was
    when its oldest turn still running began, or as it was before this `forget` when none is. Left
    without, the end of another chat's turn would take the line from the file it began with and put
    it back."""
    with closing(db.connect(service.db_path)) as conn, db.transaction(conn):
        current = store.get_bot(conn, bot.id)
        if current is None:
            return
        base = current.memory_snapshot
        if base is None:
            base = turns.memory_floor(conn, bot.id)
        if base is None:
            base = text
        try:
            snapshot, _ = memory.forget(base, line)
        except BotError:
            # The base never had the line: it already agrees with the file.
            if current.memory_snapshot is None:
                conn.execute("UPDATE bots SET memory_snapshot = ? WHERE id = ?", (base, bot.id))
            return
        conn.execute("UPDATE bots SET memory_snapshot = ? WHERE id = ?", (snapshot, bot.id))
        memory.record_history(
            conn, bot_id=bot.id, session_id=session_id,
            author={"kind": "bot", "sessionId": session_id},
            change=memory.diff(base, snapshot), files=["MEMORY.md"],
            clock=service.clock,
        )


# --- bots.lookAround.set ------------------------------------------------------------------------


@method("bots.lookAround.set")
async def bots_look_around_set(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    """Change the Look around of a bot: `on`, `every`, `weekdaysOnly` and `focus`, only the ones sent (an
    empty `focus` clears it). A bot's chat changes its own bot and the line of what changed goes to that chat;
    the person names the bot with `bot` and has no chat to write in. Another bot's chat, a worker and any
    conversation that is no bot's are refused (a Look around is refused before it gets here, by the guard of the
    socket). `{bot, change}`."""
    service = _service(context)
    session_id = _session_id(context)
    ref = _optional_text(params, "bot")
    # Only what was sent; an empty `focus` is sent on purpose (it clears the focus).
    patch = {name: params[name] for name in ("on", "every", "weekdaysOnly", "focus") if params.get(name) is not None}
    look_config.check_look_patch(patch)

    def resolve() -> Bot:
        with closing(db.connect(service.db_path)) as conn:
            if ref is None and (session_id is None or store.bot_of_session(conn, session_id) is None):
                raise BotError("invalid_argument", items_texts.READ_NEEDS_BOT)
            if session_id is None:
                return _named_or_own(conn, None, ref)
            return _acting_bot(conn, session_id, ref, look_config.SET_FORBIDDEN)

    bot = await asyncio.to_thread(resolve)
    saved, before, after = await service.set_look_around(bot.id, patch)
    change = look_config.change_text(before, after)
    if session_id is not None:
        service.note_in_chat(session_id, change)
    return {"bot": saved.name, "change": change}


# --- bots.suggest -------------------------------------------------------------------------------


@method("bots.suggest")
async def bots_suggest(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    """A Look around adds a next step to its owner's Suggestions (`maestro bot suggest`): `{suggestion: {id,
    title}}`. The bot is the one the look belongs to, never a parameter, and only a look that is still going may
    suggest (a conversation of any other kind is refused by `suggestions.suggest`). The socket lets a look reach
    this method and no other that writes."""
    service = _service(context)
    session_id = _session_id(context)
    if session_id is None:
        raise BotError("invalid_argument", look_texts.SUGGEST_RUN_FROM_LOOK)

    def write() -> dict[str, Any]:
        with closing(db.connect(service.db_path)) as conn:
            return suggestions.suggest(
                conn, session_id, params.get("title"), params.get("why"), params.get("ask"), params.get("link"),
                int(service.clock() * 1000),
            )

    result = await asyncio.to_thread(write)
    service.changed()
    return result


# --- repo.list ----------------------------------------------------------------------------------


def _subfolder_repos(path: str) -> list[str]:
    root = Path(path)
    return [str(found) for found in repo_roots(root) if found != root]


@method("repo.list")
async def repo_list(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    """The projects of the person, in the order of the sidebar: `{repos: [{id, name, path,
    available, repositories}]}`, `repositories` being the ones in the subfolders of a project whose
    folder is not itself a repository. The hidden folders of the bots and the folder of the
    conversations without a project are not projects."""

    def read() -> list[dict[str, Any]]:
        with closing(db.connect(context.db_path)) as conn:
            return [
                {"id": project.id, "name": project.name, "path": project.path,
                 "available": project.available,
                 "repositories": _subfolder_repos(project.path)}
                for project in projects.list_projects(conn)
                if project.kind == projects.REGULAR_KIND
            ]

    return {"repos": await asyncio.to_thread(read)}


# --- worktree.ps --------------------------------------------------------------------------------


def _parse_since(value: Any) -> int | None:
    """`7d`, `24h` or `30m` as seconds; None when there is no cut."""
    if value is None:
        return None
    match = _SINCE.fullmatch(value) if isinstance(value, str) else None
    seconds = int(match[1]) * _SINCE_UNITS[match[2]] if match else 0
    if seconds <= 0:
        raise BotError("invalid_argument", texts.CLI_SINCE_INVALID)
    return seconds


def _starting_bot(conn: sqlite3.Connection, session_id: str) -> Bot | None:
    """The bot whose chat started the work of the conversation (it is, or was, a worker), following
    the workers that started workers: the same line `bots.requests.acting_sender` follows."""
    dispatch = latest_worker_dispatch(conn, session_id)
    if dispatch is None:
        return None
    line = creator_line(conn, dispatch, workers_only=True)
    started = {"root": line.dispatches[-1], "loop": line.again}.get(line.end)
    creator_session = started["creator_session_id"] if started else None
    return store.bot_of_session(conn, creator_session) if creator_session else None


def _one_line(text: str | None) -> str | None:
    cleaned = texts.inline_untrusted(text or "", PS_TEXT_MAX_LENGTH)
    return cleaned or None


def _conversations(
    conn: sqlite3.Connection, since: int | None, now: float
) -> list[sqlite3.Row]:
    """The conversations `worktree ps` lists, project by project, the newest first: every one that
    is open, and of a worktree with no open conversation its newest one (finished)."""
    rows = conn.execute(
        "SELECT s.session_id, s.title, s.cwd, s.history_dir, s.last_activity_at, s.finished,"
        " s.worktree_name, s.worktree_path, p.id AS project_id, p.name AS project_name"
        " FROM sessions s JOIN projects p ON p.id = s.project_id"
        " WHERE p.kind = ? AND (s.mark IS NULL OR s.mark != 'discarded')"
        " ORDER BY p.position, p.id, s.last_activity_at DESC, s.created_at DESC",
        (projects.REGULAR_KIND,),
    ).fetchall()
    with_open = {
        (row["project_id"], row["worktree_path"])
        for row in rows if row["worktree_path"] and not row["finished"]
    }
    listed_finished: set[tuple[int, str]] = set()
    kept = []
    for row in rows:
        if not row["finished"]:
            kept.append(row)
            continue
        key = (row["project_id"], row["worktree_path"])
        if row["worktree_path"] and key not in with_open and key not in listed_finished:
            listed_finished.add(key)
            kept.append(row)
    if since is not None:
        kept = [row for row in kept if row["last_activity_at"] >= now - since]
    return kept


@method("worktree.ps")
async def worktree_ps(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    """What the person has going, project by project: the open conversations and the worktrees that
    have one, with what each was last asked and said and, for a worker, the bot whose chat started
    it. `since` (`7d`, `24h`, `30m`) leaves out what had no activity in that time.

    `{rows: [{project, projectId, folder, title, state, lastAsked, lastSaid, worker, selector,
    sessionId, lastActivityAt}], truncated, omitted}`. The text of the conversations is cut to one
    line (`texts.inline_untrusted`): it is content, never an instruction. `worker` is `bot:<name>`;
    `selector` is what `--worktree` takes."""
    since = _parse_since(params.get("since"))
    sessions = getattr(context.app_state, "sessions", None)
    states = sessions.session_states() if sessions is not None else {}

    def read() -> dict[str, Any]:
        with closing(db.connect(context.db_path)) as conn:
            kept = _conversations(conn, since, time.time())
            shown = kept[:WORKTREE_PS_MAX_ROWS]
            rows = []
            for row in shown:
                session_id = row["session_id"]
                directory = row["history_dir"] or row["cwd"]
                asked, said = chats.read_last_texts(session_id, directory)
                bot = _starting_bot(conn, session_id)
                title = (row["title"] or "").strip()
                rows.append({
                    "project": _one_line(row["project_name"]),
                    "projectId": row["project_id"],
                    "folder": _one_line(row["worktree_name"] or Path(row["cwd"]).name or row["cwd"]),
                    "title": None if not title or title == history.DEFAULT_APP_TITLE
                    else _one_line(title),
                    "state": "finished" if row["finished"] else states.get(session_id, "closed"),
                    "lastAsked": _one_line(asked),
                    "lastSaid": _one_line(said),
                    "worker": None if bot is None else texts.bot_address(_one_line(bot.name) or bot.name),
                    "selector": f"id:{session_id}",
                    "sessionId": session_id,
                    "lastActivityAt": row["last_activity_at"],
                })
            return {
                "rows": rows, "truncated": len(kept) > len(shown), "omitted": len(kept) - len(shown),
            }

    return await asyncio.to_thread(read)


_CONNECTOR_GAPS = {
    "signed-in": "Signed in.",
    "signed-out": "gh is signed out on this computer. Ask your owner to run `gh auth login` here.",
    "missing": "Not signed in. Install the GitHub CLI (gh) on this computer, then run `gh auth login`.",
    "unread": "Maestro couldn't read gh's sign-in on this computer; `gh auth status` shows it.",
}


def _require_connector_bot(conn: sqlite3.Connection, session_id: str | None, *, writable: bool) -> Bot:
    bot = store.bot_of_session(conn, session_id) if session_id else None
    if bot is None:
        raise RpcError("forbidden", "Run this from a bot's chat.")
    if writable:
        if bot.paused or not store.bots_enabled(conn):
            raise RpcError("forbidden", "The bot is paused or disabled.")
        kind = background.is_background(conn, session_id)
        if kind == "look":
            raise RpcError("look_around_reads_only", look_texts.LOOK_AROUND_REFUSAL)
        records = chats.chat_records(conn, bot, session_id)
        if not records or records[0]["finished"] or records[0]["mark"] == "discarded" or records[0]["closed_at"] is not None:
            raise RpcError("forbidden", "Run this from a bot's chat.")
    return bot


def _connector_bot(db_path: Path, session_id: str | None, *, writable: bool) -> Bot:
    with closing(db.connect(db_path)) as conn:
        return _require_connector_bot(conn, session_id, writable=writable)


def _save_connector_offer(
    db_path: Path, session_id: str, bot_id: str, card_id: str, card: dict[str, Any], text: str,
) -> None:
    with closing(db.connect(db_path)) as conn, db.transaction(conn):
        current = _require_connector_bot(conn, session_id, writable=True)
        if current.id != bot_id:
            raise RpcError("forbidden", "This chat changed. Run the same command again.")
        chat_rows.save_card(conn, session_id, card_id, card, text, int(time.time()))


@method("bots.connectors")
async def bots_connectors(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    from claudio_maestro.github import watch

    _service(context)
    if params:
        raise RpcError("invalid_argument", "bot connectors takes no options except --offer github.")
    bot = await asyncio.to_thread(_connector_bot, context.db_path, _session_id(context), writable=False)
    status = await signin.status()
    repos = await asyncio.to_thread(watch.repositories, context.db_path, bot.id)
    wake = (
        f"  Connected: Maestro wakes {bot.name} on watched pull requests, issues and workflow runs here."
        if status == "signed-in"
        else "  Not connected for wakes: `maestro bot connectors --offer github` to watch."
    )
    short = "\n".join([
        f"GitHub: `gh`, as your owner. {_CONNECTOR_GAPS[status]}",
        wake,
        "",
        f"Where {bot.name} is (refs for automations):",
        *(repos or ["Nowhere yet."]),
    ])
    return {"github": {"status": status, "repositories": repos}, "short": short}


@method("bots.connectors.offer")
async def bots_connectors_offer(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    service = _service(context)
    session_id = _session_id(context)
    if params != {"offer": "github"}:
        raise RpcError("invalid_argument", "Use --offer github. --workspace does not exist in Maestro.")
    bot = await asyncio.to_thread(_connector_bot, context.db_path, session_id, writable=True)
    assert session_id is not None
    status = await signin.status()
    card_id = f"connector-offer:{uuid.uuid4()}"
    card = {"presentation": "connector-offer", "connectedAtOffer": status == "signed-in"}
    text = f"{bot.name} pediu para conectar o GitHub neste computador."
    await asyncio.to_thread(_save_connector_offer, context.db_path, session_id, bot.id, card_id, card, text)
    service.sessions.add_automation_card(session_id, card_id, card, text, saved=True)
    short = (
        "GitHub is already connected through gh on this computer. Your owner now sees a card "
        "showing GitHub is connected in this chat. Before using it, check with `maestro bot connectors`."
        if status == "signed-in"
        else "Your owner now sees a card for GitHub in this chat; it turns to Connected once gh is "
        "signed in on this computer. Don't tell them where to click. Before using it, check with "
        "`maestro bot connectors`."
    )
    return {"id": card_id, "offered": True, "short": short}


@method("bots.reply")
async def bots_reply(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    service = _service(context)
    session_id = _session_id(context)
    bot = await asyncio.to_thread(_connector_bot, context.db_path, session_id, writable=True)
    assert session_id is not None
    await service._wait_settled(session_id)
    return await reply.post(context.db_path, session_id, bot.id, bot.name, params)
