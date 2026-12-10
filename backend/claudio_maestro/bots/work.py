"""The work a bot's chats started (RB 4.6; SPEC 4.9): `bot_work` and what `maestro bot work` reads.

A row says: this chat of this bot asked for this worker. The newest worker of a conversation is the
`current` one (the follow-ups of that chat go to it); an older one that still lives stays open, no
longer current. A row closes only with proof (`close_reason`):

- `stopped`: its worker was stopped or abandoned (a worker that failed, or whose chat was released, goes
  on in the list: it still takes follow-ups);
- `task_gone`: the Dispatch is no longer in the orchestration (a reset or a deleted Run);
- `workspace_gone`: the folder the worker works in does not exist any more;
- `superseded`: a newer worker took over and this one is over;
- `owner_reset` (the person said to forget it, or a new Home Chat), `bot_gone` and `start_failed` (the
  start of the worker of that very Dispatch failed, a retry's included): the caller states the fact.

Nothing about the worker is kept in the row: its state is read live from `orch_dispatches` and
`orch_workers`, in a fixed number of queries whatever the number of rows (never a query per row), and
what could not be read is `unknown`, never a proof. Every read first closes what has proof
(`reconcile`), looking again inside the write transaction. The Dispatch a row names is the first of a
line: a follow-up makes a new Dispatch and the row follows it to the newest one; a retry is a start of
its own, with its own row.

The writers here take the transaction of their caller (the Dispatch of a start is made in the same one);
`reconcile` and the reads open their own when the connection has none.
"""

import json
import os
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from claudio_maestro import db
from claudio_maestro.bots import items, store, titles
from claudio_maestro.bots import items_texts as T
from claudio_maestro.bots.errors import BotError
from claudio_maestro.bots.items_views import (
    age_text,
    by_key,
    dispatch_chains,
    dispatch_state,
)
from claudio_maestro.bots.memory import clean_work_text
from claudio_maestro.bots.texts import inline_untrusted
from claudio_maestro.orchestration.store.dispatches import takes_follow_up

REASONS = (
    "stopped", "task_gone", "workspace_gone", "owner_reset", "superseded", "bot_gone", "start_failed",
)
# Closed because the caller says so (the person, the deletion, the failed start), not by what is read.
_STATED = ("owner_reset", "bot_gone", "start_failed")

PRS_SHOWN = 3
WORKSPACE_MAX = 300
UNKNOWN = "unknown"

# Texts the plan's "Textos" section does not give (decisão do Claude).
NO_WORKSPACE = "sem pasta"
FORGET_NEEDS_CHAT = "Rode isto da conversa cujo trabalho esquecer."
FORGET_ONLY_OWN_CHAT = "Só um chat do próprio bot esquece o trabalho dele."

_PR_REF = re.compile(r"^([\w.-]+/[\w.-]+)#(\d+)$", re.ASCII)
_STARTING = ("starting", "start_unknown")
_ALIVE = ("working", "idle", "out_of_contact", UNKNOWN)


def is_alive(state: str) -> bool:
    """Whether a worker in this `state` (as `list_work` says it) still lives: it works, rests, is out
    of contact, or could not be read."""
    return state in _ALIVE


# --- What the orchestration says now ------------------------------------------------------------------------


@dataclass
class Seen:
    """A row and what the orchestration says of its worker now."""

    row: dict[str, Any]
    state: str = UNKNOWN
    # The reasons the records prove (`stopped`, `task_gone`, `workspace_gone`); none when unreadable.
    proofs: tuple[str, ...] = ()
    latest: str | None = None
    session: str | None = None
    title: str | None = None
    agent: str = "claude"
    workspace: str | None = None
    progress: str | None = None
    chain: tuple[str, ...] = ()
    prs: list[dict[str, str]] = field(default_factory=list)
    chat_title: str | None = None
    # Whether a message to this worker is taken: it runs (it gets the mail), or it ended in a way the
    # orchestration lets a follow-up continue. A Dispatch stopped (a termination reason, a worker
    # stopped), circuit broken or not settled does not (`dispatch_inactive`).
    takes_messages: bool = True

    @property
    def alive(self) -> bool:
        return self.state in _ALIVE


def _state_of(dispatch: sqlite3.Row, worker: sqlite3.Row | None) -> str:
    """`working` (or `idle`, or `out_of_contact`, by what the worker's presence says), `finished`,
    `failed` or `stopped`."""
    outcome = dispatch_state(dispatch, worker)
    if outcome == "completed":
        return "finished"
    if worker is not None and worker["state"] in ("stopped", "abandoned"):
        return "stopped"
    if outcome != "working":
        return outcome
    presence = worker["presence"] if worker is not None else None
    if presence == "gone":
        return "out_of_contact"
    return "idle" if presence == "resting" else "working"


def _proofs(dispatch: sqlite3.Row, worker: sqlite3.Row | None, workspace: str | None) -> tuple[str, ...]:
    proofs: list[str] = []
    # Only a worker that was stopped or abandoned is proof: one that failed, or whose chat was
    # released, still takes follow-ups (RB `bot-work-workers-read`).
    if worker is not None and worker["state"] in ("stopped", "abandoned"):
        proofs.append("stopped")
    started = worker is None or worker["state"] not in _STARTING
    if started and workspace and not os.path.isdir(workspace):
        proofs.append("workspace_gone")
    return tuple(proofs)


def _takes_messages(dispatch: sqlite3.Row, worker: sqlite3.Row | None, state: str) -> bool:
    """The rule of a follow-up (`workers.prepare_follow_up`): the Dispatch completed or failed and its
    worker settled. A worker that is still alive takes its mail."""
    if state in _ALIVE:
        return True
    return takes_follow_up(dispatch["status"], worker["state"] if worker is not None else None)


def _agent_of(worker: sqlite3.Row | None, session: sqlite3.Row | None) -> str:
    if worker is not None and worker["start_options"]:
        try:
            agent = json.loads(worker["start_options"]).get("agent")
        except (ValueError, AttributeError):
            agent = None
        if isinstance(agent, str) and agent:
            return agent
    return (session["provider"] if session is not None and session["provider"] else None) or "claude"


def _observe(conn: sqlite3.Connection, rows: list[dict[str, Any]], *, detail: bool = False) -> list[Seen]:
    """What each row's worker is now, from the newest Dispatch of its line. A fixed number of queries
    (chains, workers, tasks, conversations and, for a list, the chats and the PRs of the items),
    each one `IN` over all the rows. An orchestration that cannot be read leaves every row `unknown`."""
    seen = [Seen(row) for row in rows]
    ids = list(dict.fromkeys(row["dispatch_id"] for row in rows if row["dispatch_id"]))
    if not ids:
        return seen
    try:
        chains = dispatch_chains(conn, ids, retries=False)
        latest = list({chain[-1]["id"] for chain in chains.values()})
        workers = {
            row["dispatch_id"]: row
            for row in by_key(conn, "SELECT * FROM orch_workers WHERE dispatch_id IN (%s)", latest)
        }
        tasks = {
            row["id"]: row
            for row in by_key(
                conn, "SELECT id, task_title, display_name FROM orch_tasks WHERE id IN (%s)",
                list({chain[-1]["task_id"] for chain in chains.values()}),
            )
        }
        assignees = [chain[-1]["assignee_session_id"] for chain in chains.values() if chain[-1]["assignee_session_id"]]
        chats = [row["external_id"] for row in rows] if detail else []
        sessions = {
            row["session_id"]: row
            for row in by_key(
                conn,
                "SELECT session_id, title, provider, cwd, worktree_path FROM sessions WHERE session_id IN (%s)",
                list({*assignees, *chats}),
            )
        }
        prs = _prs(conn, [entry["id"] for chain in chains.values() for entry in chain]) if detail else {}
    except sqlite3.Error:
        return seen
    for item in seen:
        chain = chains.get(item.row["dispatch_id"]) if item.row["dispatch_id"] else None
        if not chain or not any(entry["id"] == item.row["dispatch_id"] for entry in chain):
            item.proofs = ("task_gone",)  # the records of the Dispatch are not there any more
            continue
        newest = chain[-1]
        worker = workers.get(newest["id"])
        session = sessions.get(newest["assignee_session_id"]) if newest["assignee_session_id"] else None
        task = tasks.get(newest["task_id"])
        place = (
            (worker["worktree_path"] if worker is not None else None)
            or (session["worktree_path"] if session is not None else None)
            or (session["cwd"] if session is not None else None)
        )
        item.latest = newest["id"]
        item.session = newest["assignee_session_id"]
        item.chain = tuple(entry["id"] for entry in chain)
        item.title = (task["display_name"] or task["task_title"]) if task is not None else None
        item.agent = _agent_of(worker, session)
        item.workspace = place or None
        item.state = _state_of(newest, worker)
        item.takes_messages = _takes_messages(newest, worker, item.state)
        item.proofs = _proofs(newest, worker, item.workspace)
        item.progress = newest["progress_note"] if item.state in ("working", "idle") else None
        if detail:
            item.prs = _unique(ref for dispatch in item.chain for ref in prs.get(dispatch, ()))[-PRS_SHOWN:]
            chat = sessions.get(item.row["external_id"])
            item.chat_title = (
                titles.session_title(chat["title"], home=False) or None if chat is not None else None
            )
    return seen


def _unique(refs: Any) -> list[dict[str, str]]:
    found: dict[str, dict[str, str]] = {}
    for ref in refs:
        found.setdefault(ref, _pr_view(ref))
    return list(found.values())


def _pr_view(ref: str) -> dict[str, str]:
    match = _PR_REF.match(ref)
    return {"ref": ref, "url": f"https://github.com/{match.group(1)}/pull/{match.group(2)}"} if match else {"ref": ref}


def _prs(conn: sqlite3.Connection, dispatches: list[str]) -> dict[str, list[str]]:
    """The PRs of the items each Dispatch is linked to: the orchestration records no PR of a worker, so
    what an item links next to the worker is what there is."""
    found: dict[str, list[str]] = {}
    rows = by_key(
        conn,
        "SELECT d.ref AS dispatch, p.ref AS pr FROM bot_item_links d"
        " JOIN bot_item_links p ON p.item_uid = d.item_uid AND p.kind = 'pr'"
        " WHERE d.kind = 'dispatch' AND d.ref IN (%s) ORDER BY p.added_event",
        list(dict.fromkeys(dispatches)),
    )
    for row in rows:
        found.setdefault(row["dispatch"], []).append(row["pr"])
    return found


# --- Writing --------------------------------------------------------------------------------------------------


def _in_transaction(conn: sqlite3.Connection, write: Callable[[], Any]) -> Any:
    """Run `write` in the transaction the caller holds, or in one of its own."""
    if conn.in_transaction:
        return write()
    with db.transaction(conn):
        return write()


def _close_row(conn: sqlite3.Connection, row_id: int, reason: str, now: int) -> bool:
    cursor = conn.execute(
        "UPDATE bot_work SET closed_at = ?, close_reason = ?, current = 0 WHERE id = ? AND closed_at IS NULL",
        (now, reason, row_id),
    )
    return cursor.rowcount > 0


def own_chat_bot(conn: sqlite3.Connection, session_id: str | None) -> store.Bot | None:
    """The bot whose own chat `session_id` is: the one that writes its items. A worker (even one in the
    bot's folder), a conversation of any other project and the person are no bot's chat."""
    if not session_id:
        return None
    try:
        return items.writer(conn, session_id)[0]
    except BotError:
        return None


def started(
    conn: sqlite3.Connection, *, bot_id: str, chat_session: str, task_id: str, dispatch_id: str, now: int
) -> dict[str, Any]:
    """The chat of the bot asked for a worker: a new row, the current one. The row before it stays
    open and no longer current while its worker lives, and closes `superseded` when it is over. A
    retry is a start like any other: it has its row, and the row of the attempt it replaces (over, since
    it failed) closes."""
    address = (bot_id, "chat", chat_session)
    current = [
        dict(row) for row in conn.execute(
            "SELECT * FROM bot_work WHERE bot_id = ? AND source = ? AND external_id = ?"
            " AND current = 1 AND closed_at IS NULL", address,
        )
    ]
    conn.execute(
        "UPDATE bot_work SET current = 0 WHERE bot_id = ? AND source = ? AND external_id = ? AND current = 1",
        address,
    )
    for entry in _observe(conn, current):
        if not entry.alive:
            _close_row(conn, entry.row["id"], "superseded", now)
    generation = conn.execute(
        "SELECT COALESCE(MAX(generation), 0) + 1 FROM bot_work WHERE bot_id = ? AND source = ? AND external_id = ?",
        address,
    ).fetchone()[0]
    cursor = conn.execute(
        "INSERT INTO bot_work (bot_id, source, external_id, generation, task_id, dispatch_id, current, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, 1, ?)",
        (*address, generation, task_id, dispatch_id, now),
    )
    return dict(conn.execute("SELECT * FROM bot_work WHERE id = ?", (cursor.lastrowid,)).fetchone())


def close(conn: sqlite3.Connection, row_id: int, reason: str, now: int) -> bool:
    """Close an open row, if the records prove `reason` (or, for `owner_reset`, `bot_gone` and
    `start_failed`, because the caller says so). False when nothing proves it or the row is closed."""
    if reason not in REASONS:
        raise ValueError(f"Motivo de fechamento desconhecido: {reason}")
    row = conn.execute("SELECT * FROM bot_work WHERE id = ? AND closed_at IS NULL", (row_id,)).fetchone()
    if row is None:
        return False
    if reason not in _STATED:
        [entry] = _observe(conn, [dict(row)])
        if reason == "superseded":
            proven = not entry.alive and _has_newer(conn, row)
        else:
            proven = reason in entry.proofs
        if not proven:
            return False
    return _in_transaction(conn, lambda: _close_row(conn, row_id, reason, now))


def _has_newer(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    return conn.execute(
        "SELECT 1 FROM bot_work WHERE bot_id = ? AND source = ? AND external_id = ? AND id > ? LIMIT 1",
        (row["bot_id"], row["source"], row["external_id"], row["id"]),
    ).fetchone() is not None


def start_failed(conn: sqlite3.Connection, dispatch_id: str, now: int) -> int:
    """The start of the worker failed: the rows that name its Dispatch close."""
    return conn.execute(
        "UPDATE bot_work SET closed_at = ?, close_reason = 'start_failed', current = 0"
        " WHERE dispatch_id = ? AND closed_at IS NULL", (now, dispatch_id),
    ).rowcount


def forget(conn: sqlite3.Connection, session_id: str, now: int) -> bool:
    """The person (or the bot, for its owner) forgot the work of a conversation: its rows close
    `owner_reset`, and its next request starts a worker from nothing. Whether there was any."""
    return conn.execute(
        "UPDATE bot_work SET closed_at = ?, close_reason = 'owner_reset', current = 0"
        " WHERE source = 'chat' AND external_id = ? AND closed_at IS NULL", (now, session_id),
    ).rowcount > 0


def forget_bot(conn: sqlite3.Connection, bot_id: str, now: int) -> int:
    """The bot was deleted: all its open rows close `bot_gone`."""
    return conn.execute(
        "UPDATE bot_work SET closed_at = ?, close_reason = 'bot_gone', current = 0"
        " WHERE bot_id = ? AND closed_at IS NULL", (now, bot_id),
    ).rowcount


# --- Reading --------------------------------------------------------------------------------------------------


def _sweep(
    conn: sqlite3.Connection, bot_id: str, now: int, *, chat: str | None = None, detail: bool = False,
    close: bool = True,
) -> list[Seen]:
    """The open rows of the bot (of one chat, if asked), newest first, after closing the ones the
    records prove over. The rows left are the ones returned. With `close` false nothing is written (no
    wait for the write lock): the rows the records prove over are only left out of what is returned."""
    rows = [
        dict(row) for row in conn.execute(
            "SELECT * FROM bot_work WHERE bot_id = ? AND closed_at IS NULL"
            + (" AND external_id = ?" if chat is not None else "") + " ORDER BY id DESC",
            (bot_id, chat) if chat is not None else (bot_id,),
        )
    ]
    if not rows:
        return []
    seen = _observe(conn, rows, detail=detail)
    closes = _verdicts(seen)
    if not closes:
        return seen
    if not close:
        over = {row_id for row_id, _ in closes}
        return [entry for entry in seen if entry.row["id"] not in over]
    wanted = {row_id for row_id, _ in closes}

    def apply() -> set[int]:
        # Look again, now that the write lock is ours: the line may have moved on since the read (a
        # follow-up the chat just sent). Only what is still proven closes.
        fresh = [
            dict(row) for row in by_key(
                conn, "SELECT * FROM bot_work WHERE closed_at IS NULL AND id IN (%s)", list(wanted)
            )
        ]
        done = set()
        for row_id, reason in _verdicts(_observe(conn, fresh)):
            if _close_row(conn, row_id, reason, now):
                done.add(row_id)
        return done

    closed = _in_transaction(conn, apply)
    if closed != wanted:  # a candidate stayed open: what was read of it is stale
        return _observe(
            conn, [entry.row for entry in seen if entry.row["id"] not in closed], detail=detail
        )
    return [entry for entry in seen if entry.row["id"] not in closed]


def _verdicts(seen: list[Seen]) -> list[tuple[int, str]]:
    """The rows the records prove over, with why: task gone, stopped, folder gone, or (a row that is no
    longer current) replaced by a worker that is over."""
    closes: list[tuple[int, str]] = []
    for entry in seen:
        reason = next((r for r in ("task_gone", "stopped", "workspace_gone") if r in entry.proofs), None)
        if reason is None and not entry.row["current"] and not entry.alive:
            reason = "superseded"
        if reason is not None:
            closes.append((entry.row["id"], reason))
    return closes


def reconcile(conn: sqlite3.Connection, bot_id: str, now: int, *, chat: str | None = None) -> None:
    """Close the open rows of the bot the records prove over. The reads do it first."""
    _sweep(conn, bot_id, now, chat=chat)


def list_work(
    conn: sqlite3.Connection, bot_id: str, *, now: int, chains: bool = False, close: bool = True
) -> list[dict[str, Any]]:
    """The open work of the bot, the newest first, each with its state read now. With `chains`, each
    view also has `dispatches`: every Dispatch of its line (the first, its follow-ups). With `close`
    false the read only reads (the turn's notes never wait for a write)."""
    bot = store.get_bot(conn, bot_id)
    home = bot.chat_session_id if bot is not None else None
    views = []
    for entry in _sweep(conn, bot_id, now, detail=True, close=close):
        row = entry.row
        is_home = row["external_id"] == home
        views.append({
            "id": row["id"],
            "title": entry.title or "",
            "agent": entry.agent,
            "state": entry.state,
            "progress": entry.progress or None,
            "workspace": entry.workspace,
            "age": age_text(row["created_at"], now),
            "createdAt": row["created_at"],
            "chat": {
                "id": row["external_id"],
                "title": T.CLI_HOME_CHAT if is_home else entry.chat_title,
                "home": is_home,
            },
            "dispatch": row["dispatch_id"],
            "session": entry.session,
            "current": bool(row["current"]),
            "prs": entry.prs,
            **({"dispatches": list(entry.chain)} if chains else {}),
        })
    return views


def conversation_worker(
    conn: sqlite3.Connection, session_id: str, *, now: int | None = None, close: bool = True
) -> dict[str, Any] | None:
    """The current worker of a conversation of a bot, if its row is open (what the note at the head of a
    turn says): `{row, dispatch, title, agent, workspace, state, readable, takes_messages}`. `readable` is
    false when the orchestration could not be read (the state is then `unknown`); `takes_messages` is
    false for a worker that no longer accepts a message."""
    bot = store.bot_of_session(conn, session_id)
    if bot is None:
        return None
    stamp = int(time.time() * 1000) if now is None else now
    for entry in _sweep(conn, bot.id, stamp, chat=session_id, close=close):
        if entry.row["current"]:
            return {
                "row": entry.row["id"], "dispatch": entry.row["dispatch_id"], "title": entry.title or "",
                "agent": entry.agent, "workspace": entry.workspace, "state": entry.state,
                "readable": entry.state != UNKNOWN, "takes_messages": entry.takes_messages,
            }
    return None


# --- What is printed ------------------------------------------------------------------------------------------


def format_line(view: dict[str, Any]) -> str:
    """One line of `maestro bot work list` (`WORK_LINE`). What a person or a chat wrote (the titles,
    the progress note, the path) is a line of plain words: no brackets, quotes or line breaks."""
    chat = view["chat"]
    prs = [
        f"PR #{pr['ref'].rpartition('#')[2]} {pr['url']}" if "url" in pr else f"PR {pr['ref']}"
        for pr in view["prs"]
    ]
    return T.WORK_LINE.format(
        row=view["id"],
        title=clean_work_text(view["title"]) or view["dispatch"],
        agent=view["agent"],
        state=T.WORK_STATES.get(view["state"], T.WORK_STATES[UNKNOWN]),
        progress=f" · {clean_work_text(view['progress'])}" if view["progress"] else "",
        workspace=inline_untrusted(view["workspace"], WORKSPACE_MAX) if view["workspace"] else NO_WORKSPACE,
        pr=f" · {', '.join(prs)}" if prs else "",
        age=view["age"],
        chat=clean_work_text(chat["title"] or "") or chat["id"],
        dispatch=view["dispatch"],
    )


def format_list(views: list[dict[str, Any]]) -> str:
    return "\n".join(format_line(view) for view in views) if views else T.WORK_EMPTY
