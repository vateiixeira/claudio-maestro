"""What the sidebar and the panel of the bots read (SPEC 4.13): per bot, whether a chat is unread, the
last activity, whether it is replying, how many items need the person, how many workers its chats
started are alive, and what waits for the person's approval or answer; and per chat, its state, whether
it is unread and the workers it started.

The records are read in a thread, in a fixed number of queries per bot whatever the number of chats,
workers and items (`read`); what lives only in memory (the unread mark of a conversation that is open,
its state, the prompt it waits on) is added on the event loop with no I/O (`summaries`, `pending_of`).
The rules are the ones the sessions already use: `unread` and `display_state` come from the very
summary the sidebar of conversations shows, and what waits for the person is the prompt of a session
(`pending_prompt`), the same one that makes it "Aguardando você".
"""

import asyncio
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from claudio_maestro import db, history
from claudio_maestro.bots import chats as bot_chats
from claudio_maestro.bots import items_views, store, work
from claudio_maestro.bots.store import Bot

if TYPE_CHECKING:
    from claudio_maestro.bots.service import BotService

@dataclass
class Read:
    """What the records say of some bots, read in a thread."""

    bots: list[Bot]
    rows: list[sqlite3.Row] = field(default_factory=list)
    # Conversations closed as an earlier Home Chat (`bot_session_context.closed_at`).
    closed: set[str] = field(default_factory=set)
    # The open work of each bot (`work.list_work`), the newest first.
    work: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    needs_you: dict[str, int] = field(default_factory=dict)
    finished_after: float = 0.0


def read(
    conn: sqlite3.Connection, service: "BotService", bots: list[Bot], *, now_ms: int, needs_you: bool = True
) -> Read:
    """The records of `bots`: their conversations (one query for all), the earlier Home Chats, the work
    (the same read as `maestro bot work list`, per bot, with nothing written) and the Needs you counts.
    Blocking."""
    found = Read(bots)
    if not bots:
        return found
    found.rows = service.sessions.read_rows(conn, [bot.project_id for bot in bots])
    marks = ",".join("?" * len(bots))
    found.closed = {
        row["session_id"]
        for row in conn.execute(
            f"SELECT session_id FROM bot_session_context WHERE closed_at IS NOT NULL AND bot_id IN ({marks})",
            [bot.id for bot in bots],
        )
    }
    for bot in bots:
        found.work[bot.id] = work.list_work(conn, bot.id, now=now_ms, close=False)
    if needs_you:
        found.needs_you = items_views.needs_you_counts(conn, now=now_ms)
    return found


def _read(service: "BotService", bots: list[Bot] | None, *, needs_you: bool) -> Read:
    with closing(db.connect(service.db_path)) as conn:
        chosen = service.bots() if bots is None else [store.get_bot(conn, bot.id) or bot for bot in bots]
        found = read(conn, service, chosen, now_ms=int(service.clock() * 1000), needs_you=needs_you)
    found.finished_after = service.sessions.finished_after()
    return found


def summaries(service: "BotService", found: Read) -> dict[str, list[dict[str, Any]]]:
    """The summaries of each bot's open conversations (the sidebar's own: `unread`, `display_state`),
    the Home Chat first and then the newest. Memory only."""
    by_project = {bot.project_id: bot for bot in found.bots}
    described = service.sessions.describe_rows(found.rows, finished_after=found.finished_after)
    result: dict[str, list[dict[str, Any]]] = {bot.id: [] for bot in found.bots}
    for summary in described:
        bot = by_project[summary["project_id"]]
        if _closed(summary, bot, found.closed):
            continue
        result[bot.id].append(summary)
    for bot in found.bots:
        result[bot.id].sort(key=lambda summary: summary["session_id"] != bot.chat_session_id)
    return result


def _closed(summary: dict[str, Any], bot: Bot, closed: set[str]) -> bool:
    """A closed chat takes no mail and is no longer the bot's to look at (`chats.is_closed`)."""
    if summary["session_id"] == bot.chat_session_id:
        return False
    return bool(summary["finished"]) or summary["mark"] == "discarded" or summary["session_id"] in closed


def _pending(
    service: "BotService", session_id: str, title: str, source: str, chat_id: str
) -> dict[str, Any] | None:
    """What `session_id` waits on, as the screen words it: `tool` is the tool of an approval (None for
    a question and for a plan, which sets `plan`), `title` the session that asks (the chat or the
    worker), `chat_id` the session of the bot's chat it belongs to."""
    waiting = service.sessions.pending_prompt(session_id)
    if waiting is None:
        return None
    kind, tool = waiting
    return {
        "sessionId": session_id,
        "kind": "question" if kind == "question" else "permission",
        "tool": tool if kind == "tool" else None,
        "plan": kind == "plan",
        "title": title,
        "source": source,
        "chatId": chat_id,
    }


def _entry(
    service: "BotService", bot: Bot, found: Read, by_bot: dict[str, list[dict[str, Any]]]
) -> dict[str, Any]:
    open_chats = by_bot[bot.id]
    pending = []
    for summary in open_chats:
        line = _pending(
            service, summary["session_id"], summary["title"], "chat", summary["session_id"]
        )
        if line is not None:
            pending.append(line)
    workers = found.work.get(bot.id, [])
    for view in workers:
        # A worker's prompt belongs to the chat that started it.
        if view["session"]:
            line = _pending(
                service, view["session"], view["title"], "worker", view["chat"]["id"]
            )
            if line is not None:
                pending.append(line)
    return {
        "botId": bot.id,
        "unread": any(summary["unread"] for summary in open_chats),
        "lastActivityAt": max((summary["last_activity_at"] for summary in open_chats), default=None),
        "replying": any(summary["display_state"] == "running" for summary in open_chats),
        "needsYou": found.needs_you.get(bot.id, 0),
        "working": sum(1 for view in workers if work.is_alive(view["state"])),
        "pending": pending,
    }


async def overview(service: "BotService") -> list[dict[str, Any]]:
    """The summary of every bot, in the sidebar order."""
    found = await asyncio.to_thread(_read, service, None, needs_you=True)
    by_bot = summaries(service, found)
    return [_entry(service, bot, found, by_bot) for bot in found.bots]


async def round_prompts(service: "BotService", bot: Bot) -> list[dict[str, Any]]:
    """`GET /api/bots/<id>/round-prompts`: the permission requests the rounds of the bot wait on
    (`{sessionId, title, prompts}`, the newest round first), for the Home Chat to show. Only the
    conversations held in memory have any; no other is opened for this. A question or a plan is not
    listed."""

    def read_rounds() -> list[str]:
        with closing(db.connect(service.db_path)) as conn:
            return bot_chats.round_sessions(conn, bot)

    result = []
    for session_id in await asyncio.to_thread(read_rounds):
        prompts = [each for each in service.sessions.loaded_prompts(session_id) if each["kind"] == "tool"]
        record = service.sessions.loaded_record(session_id) if prompts else None
        if record is None:
            continue
        title = bot_chats.display_title(bot, session_id, record.title) or history.DEFAULT_APP_TITLE
        result.append({"sessionId": session_id, "title": title, "prompts": prompts})
    return result


async def chats_with_state(
    service: "BotService", bot: Bot, rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The rows of `chats.list_chats` with what the screen shows of each: `state` (the display state of
    its conversation), `unread`, `workers` (the open work it started) and `automation_run` (the run of an
    automation that opened the conversation, None for any other)."""
    found = await asyncio.to_thread(_read, service, [bot], needs_you=False)
    # A closed chat is listed too (with `include_closed`): its summary is read from the same rows.
    by_session = {
        summary["session_id"]: summary
        for summary in service.sessions.describe_rows(found.rows, finished_after=found.finished_after)
    }
    workers: dict[str, list[dict[str, Any]]] = {}
    for view in found.work.get(bot.id, []):
        workers.setdefault(view["chat"]["id"], []).append({
            "dispatchId": view["dispatch"], "sessionId": view["session"],
            "title": view["title"], "state": view["state"],
        })
    result = []
    for row in rows:
        session_id = row["id"][len(bot_chats.CHAT_ID_PREFIX):]
        summary = by_session.get(session_id)
        result.append({
            **row,
            "sessionId": session_id,
            "state": summary["display_state"] if summary is not None else None,
            "unread": bool(summary and summary["unread"]),
            "automation_run": summary.get("automation_run") if summary is not None else None,
            "workers": workers.get(session_id, []),
        })
    return result


async def chats(
    service: "BotService", bot: Bot, *, include_closed: bool
) -> list[dict[str, Any]]:
    """`GET /api/bots/<id>/chats`: the chats (as `bot_chats.chat_rows` lists them) with their state."""
    rows = await bot_chats.chat_rows(service, bot, include_closed=include_closed)
    return await chats_with_state(service, bot, rows)
