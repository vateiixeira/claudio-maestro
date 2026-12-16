"""What the bots' items look like when read: the view of an item, its groups, lists, one item with
its activity, and the short CLI lines (reference C.1.8 and C.3.3).

Everything here only reads. The orchestration records (`orch_dispatches`, `orch_workers`,
`orch_messages`) are joined to an item's `dispatch` links without ever being written, and an
orchestration that cannot be read makes every dispatch link `unknown`: never proof of success or
failure.

Ported from the Orca's `bot-items.ts` (stale and snooze rules), `bot-item-groups.ts` (the groups
and their order), `bot-item-views.ts` and `bot-items-link-join.ts` (the view and its links) and
`bot-items-format.ts` (the CLI text). Times are ms epoch, as in the item store; the orchestration
keeps seconds, which the link view converts.

Wire spelling (what the person's screen and `--json` read): the stored `working` is `in_progress`,
event ids are `e41`, and the item view is camelCase. The functions that take an item as a *row*
(`is_stale`) take the store's dicts (snake_case).
"""

import hashlib
import json
import re
import sqlite3
import time
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

from claudio_maestro.bots import items_store as store
from claudio_maestro.bots import items_texts as T
from claudio_maestro.bots import store as bots_store
from claudio_maestro.bots import texts, titles
from claudio_maestro.bots.errors import BotError
from claudio_maestro.bots.memory import clean_work_text

DAY_MS = 86_400_000
DEFAULT_STALE_DAYS = 5
PLANNED_STALE_FACTOR = 3
GROUP_IDS = ("needs_you", "working", "waiting", "planned", "snoozed", "stale", "closed")
# What a list row, and `show`, print of links before cutting (the newest ones stay).
ROW_PRS = 5
SHOWN_LINKS = 50

# The live work a turn carries (RB 6.1): rows, bytes of UTF-8 of the whole block, a title's characters
# and the PRs of a row.
LIVE_WORK_ROWS = 12
LIVE_WORK_BYTES = 1_500
LIVE_WORK_TITLE = 60
LIVE_WORK_PRS = 3
# The key of the block that says nothing is live: said only to a chat that heard of live work.
NOTHING_LIVE_KEY = "[]"

_WIRE_STATUS = {"working": "in_progress"}
_STORED_STATUS = {"in_progress": "working"}
_CURSOR = re.compile(r"^(\d+):(\d+)$")
_DISPATCH_STATE_LIVE = ("working", "unknown")


# --- Stale, snoozed and the owner's period ------------------------------------------------------------


def stale_days(period: str | int | None) -> int | None:
    """A bot's `items_stale` as days: 3, 5, 7 or 14; `never` (or none) is None. A setting that
    cannot be read falls back to the default of 5."""
    if period is None or period == "never":
        return None
    try:
        days = int(period)
    except (TypeError, ValueError):
        return DEFAULT_STALE_DAYS
    return days if days > 0 else DEFAULT_STALE_DAYS


def is_snoozed(item: dict, now: int) -> bool:
    """Snoozed is derived, never a status: an open item whose wake time has not come."""
    until = item.get("snoozed_until")
    return item["status"] in store.OPEN_STATUSES and until is not None and until > now


def activity_at(item: dict, now: int) -> int:
    """What the row's age, its order and the stale clock count from: the last activity, or the
    time it came back from a snooze when that is later."""
    until = item.get("snoozed_until")
    if until is not None and until <= now:
        return max(item["last_activity_at"], until)
    return item["last_activity_at"]


def is_stale(item: dict, period: str | int | None, *, now: int, live_worker: bool) -> bool:
    """Stale is derived, never a status: Needs you, or In progress or Waiting without a live
    worker, untouched for the bot's days; Planned for three times that. A snoozed item is never
    stale, and neither is any item when the period is `never`."""
    days = stale_days(period)
    if days is None or is_snoozed(item, now):
        return False
    idle = now - activity_at(item, now)
    status = item["status"]
    if status == "needs_you":
        return idle >= days * DAY_MS
    if status in ("working", "waiting"):
        return idle >= days * DAY_MS and not live_worker
    if status == "planned":
        return idle >= days * PLANNED_STALE_FACTOR * DAY_MS
    return False


def local_time(at: int) -> str:
    """A ms epoch as the local time the CLI prints."""
    return datetime.fromtimestamp(at / 1000).astimezone().strftime("%Y-%m-%d %H:%M")


# --- Dispatch links, read from the orchestration --------------------------------------------------------


def _chunks(values: list, size: int = 500):
    for start in range(0, len(values), size):
        yield values[start:start + size]


def dispatch_chains(
    conn: sqlite3.Connection, refs: list[str], *, retries: bool = True
) -> dict[str, list[sqlite3.Row]]:
    """Each ref's chain: the Dispatch and everything that continued it (follow-ups and, unless `retries`
    is false, retries), oldest first, in one recursive query per chunk of refs. A ref with no record is
    absent."""
    retry_step = (
        " UNION SELECT chain.root, d.id FROM chain JOIN orch_dispatches d ON d.retry_of_dispatch_id = chain.id"
        if retries else ""
    )
    chains: dict[str, dict[str, sqlite3.Row]] = {}
    for part in _chunks(refs):
        marks = ",".join("?" * len(part))
        sql = (
            "WITH RECURSIVE chain(root, id) AS ("
            " SELECT id, id FROM orch_dispatches WHERE id IN (%s)"
            " UNION SELECT chain.root, d.id FROM chain JOIN orch_dispatches d ON d.follow_up_of_dispatch_id = chain.id"
            + retry_step
            + ") SELECT chain.root AS root, d.rowid AS rid, d.* FROM chain JOIN orch_dispatches d ON d.id = chain.id"
        )
        rows = conn.execute(sql % marks, part)
        for row in rows:
            chains.setdefault(row["root"], {})[row["id"]] = row
    return {
        root: sorted(found.values(), key=lambda row: (row["created_at"], row["rid"]))
        for root, found in chains.items()
    }


def by_key(conn: sqlite3.Connection, sql: str, keys: list[str]) -> list[sqlite3.Row]:
    """`sql` (one `%s` for the `IN` marks) over `keys`, a chunk at a time."""
    rows: list[sqlite3.Row] = []
    for part in _chunks(keys):
        rows.extend(conn.execute(sql % ",".join("?" * len(part)), part))
    return rows


def dispatch_state(dispatch: sqlite3.Row, worker: sqlite3.Row | None) -> str:
    """`working` while it runs, `completed` on success, `stopped` when it was stopped (a reason of
    termination, or a worker that ended `stopped`), `failed` otherwise."""
    if dispatch["status"] == "completed":
        return "completed"
    if dispatch["termination_reason"] or (worker is not None and worker["state"] == "stopped"):
        return "stopped"
    if dispatch["status"] in ("failed", "circuit_broken"):
        return "failed"
    return "working"


def _dispatch_view(
    ref: str, chain: list[sqlite3.Row] | None, workers: dict, tasks: dict, reports: dict
) -> dict:
    """The view of one linked Dispatch, by its lineage's newest one. `missing`: no record."""
    if not chain or not any(row["id"] == ref for row in chain):
        return {
            "kind": "dispatch", "ref": ref, "latest": None, "title": None, "state": "missing",
            "sessionId": None, "startedAt": None, "settledAt": None, "report": None, "reason": None,
        }
    latest = chain[-1]
    task = tasks.get(latest["task_id"])
    message = reports.get(f"dispatch:{latest['id']}")
    state = dispatch_state(latest, workers.get(latest["id"]))
    settled = latest["completed_at"] if state != "working" else None
    started = latest["dispatched_at"] if latest["dispatched_at"] is not None else latest["created_at"]
    return {
        "kind": "dispatch",
        "ref": ref,
        "latest": latest["id"] if latest["id"] != ref else None,
        "title": (task["display_name"] or task["task_title"]) if task else None,
        "state": state,
        "sessionId": latest["assignee_session_id"],
        "startedAt": started * 1000 if started is not None else None,
        "settledAt": settled * 1000 if settled is not None else None,
        "report": {"subject": message["subject"], "body": message["body"] or None} if message else None,
        "reason": (latest["termination_reason"] or latest["last_failure"]) if state != "working" else None,
    }


def _read_dispatches(conn: sqlite3.Connection, refs: Iterable[str]) -> dict[str, dict] | None:
    """Each ref's dispatch view, read in a fixed number of queries whatever the number of links
    (chains, workers, tasks and reports, each in one `IN`). None when the orchestration cannot be
    read: every link then reads `unknown`."""
    refs = list(dict.fromkeys(refs))
    if not refs:
        return {}
    try:
        chains = dispatch_chains(conn, refs)
        latest = list({chain[-1]["id"] for chain in chains.values()})
        task_ids = list({chain[-1]["task_id"] for chain in chains.values()})
        workers = {
            row["dispatch_id"]: row
            for row in by_key(conn, "SELECT * FROM orch_workers WHERE dispatch_id IN (%s)", latest)
        }
        tasks = {
            row["id"]: row
            for row in by_key(conn, "SELECT id, task_title, display_name FROM orch_tasks WHERE id IN (%s)", task_ids)
        }
        reports = {
            row["from_address"]: row
            for row in by_key(
                conn,
                "SELECT from_address, subject, body FROM orch_messages WHERE type = 'worker_done'"
                " AND from_address IN (%s) ORDER BY sequence",
                [f"dispatch:{dispatch_id}" for dispatch_id in latest],
            )
        }  # the last one of each address wins
        return {ref: _dispatch_view(ref, chains.get(ref), workers, tasks, reports) for ref in refs}
    except sqlite3.Error:
        return None


def _unknown_dispatch(ref: str) -> dict:
    return {
        "kind": "dispatch", "ref": ref, "latest": None, "title": None, "state": "unknown",
        "sessionId": None, "startedAt": None, "settledAt": None, "report": None, "reason": None,
    }


def _link_views(
    links: list[dict], reads: dict[str, dict] | None, automations: dict[str, dict] | None = None
) -> list[dict]:
    """The item's links as the view shows them: one per chain of follow-ups (the first one wins).
    An automation shows its name and whether it is on; one that is gone has no name and wakes nobody."""
    chains: set[str] = set()
    views: list[dict] = []
    for link in links:
        kind, ref = link["kind"], link["ref"]
        if kind == "automation":
            found = (automations or {}).get(ref)
            views.append({
                "kind": kind, "ref": ref,
                "name": found["name"] if found else None, "active": bool(found and found["enabled"]),
            })
            continue
        if kind != "dispatch":
            views.append({"kind": kind, "ref": ref})
            continue
        read = reads.get(ref) if reads is not None else None
        view = dict(read) if read is not None else _unknown_dispatch(ref)
        chain = view["latest"] or ref
        if chain in chains:
            continue
        chains.add(chain)
        views.append(view)
    return views


def _live_automation(link_views: list[dict]) -> bool:
    """A linked automation that is on will wake the bot for the item: something is running for it."""
    return any(link["kind"] == "automation" and link["active"] for link in link_views)


def _live_worker(link_views: list[dict]) -> bool:
    return any(link["kind"] == "dispatch" and link["state"] in _DISPATCH_STATE_LIVE for link in link_views)


# --- The view of an item ------------------------------------------------------------------------------


def _event_ref(event_id: int | None) -> str:
    return store.event_ref(event_id or 0)


def _first_line(text: str) -> str:
    return next((line.strip() for line in text.split("\n") if line.strip()), "")


def _question_view(event: dict | None) -> dict | None:
    if event is None:
        return None
    data = event["data"]
    text = data.get("text") if isinstance(data.get("text"), str) else ""
    view: dict = {"eventId": _event_ref(event["id"]), "text": text, "gist": _first_line(text)}
    if isinstance(data.get("ask"), dict):
        try:
            view["decisions"] = store.parse_ask(data["ask"])["questions"]
        except BotError:
            pass
    return view


class _Context:
    """What the views of a set of items share, read once: the owners' names, the chats, the events
    the views quote and the links with their dispatches."""

    def __init__(self, conn: sqlite3.Connection, items: list[dict]) -> None:
        self.bot_names = {
            row["id"]: row["name"] for row in conn.execute("SELECT id, name FROM bots")
        }
        chat_ids = list({item["chat_id"] for item in items})
        self.chat_titles: dict[str, str] = {}
        for row in by_key(conn, "SELECT session_id, title FROM sessions WHERE session_id IN (%s)", chat_ids):
            self.chat_titles[row["session_id"]] = titles.session_title(row["title"], home=False)
        quoted = list({
            event_id
            for item in items
            for event_id in (item["question_event"], item["wait_event"])
            if event_id
        })
        self.events: dict[int, dict] = {
            row["id"]: store._event_of(row)
            for row in by_key(conn, "SELECT * FROM bot_item_events WHERE id IN (%s)", quoted)
        }
        self.links: dict[str, list[dict]] = {item["uid"]: [] for item in items}
        rows = by_key(
            conn,
            "SELECT item_uid, kind, ref, added_event FROM bot_item_links WHERE item_uid IN (%s)",
            list(self.links),
        )
        for row in sorted(rows, key=lambda row: (row["added_event"], row["ref"])):
            self.links[row["item_uid"]].append(
                {"kind": row["kind"], "ref": row["ref"], "added_event": row["added_event"]}
            )
        refs = [link["ref"] for links in self.links.values() for link in links if link["kind"] == "dispatch"]
        self.reads = _read_dispatches(conn, refs)
        wanted = list({
            link["ref"] for links in self.links.values() for link in links if link["kind"] == "automation"
        })
        self.automations = store.automations_read(conn, wanted) if wanted else {}

    def name_of(self, bot_id: str) -> str | None:
        return self.bot_names.get(bot_id)

    def chat(self, item: dict) -> dict:
        source = item["source"]
        kind = "home" if source.get("kind") == "home" else "chat"
        live = self.chat_titles.get(item["chat_id"])
        # A Home Chat has no title of its own: the screens call it "Home Chat".
        title = None if kind == "home" else ((live or None) if live is not None else source.get("title"))
        chat = {"id": item["chat_id"], "kind": kind, "title": title}
        if live is None:
            chat["gone"] = True
        return chat

    def link_views(self, item: dict) -> list[dict]:
        return _link_views(self.links[item["uid"]], self.reads, self.automations)


def _view(ctx: _Context, item: dict, *, now: int, summary: bool) -> dict:
    wait_event = ctx.events.get(item["wait_event"]) if item["wait_event"] else None
    note = wait_event["data"].get("note") if wait_event else None
    made_by = item["made_by"]
    return {
        "uid": item["uid"],
        "number": item["number"],
        "owner": {"botId": item["owner_bot_id"], "name": ctx.name_of(item["owner_bot_id"])},
        "title": item["title"],
        "description": None if summary else item["description"],
        "doneMeans": None if summary else item["done_means"],
        "status": _WIRE_STATUS.get(item["status"], item["status"]),
        "chat": ctx.chat(item),
        "madeBy": (
            {"botId": made_by["botId"], "name": ctx.name_of(made_by["botId"]), "chatId": made_by["chatId"]}
            if made_by else None
        ),
        "question": (
            _question_view(ctx.events.get(item["question_event"]))
            if item["status"] == "needs_you" and item["question_event"] else None
        ),
        "closeNote": None if summary else item["close_note"],
        "wait": (
            {"text": note, "at": wait_event["created_at"]}
            if wait_event is not None and isinstance(note, str) else None
        ),
        "links": ctx.link_views(item),
        "version": item["version"],
        "lastEventId": _event_ref(item["last_event_id"]),
        "othersLastEventId": _event_ref(item["others_last_event_id"]),
        "snoozedUntil": item["snoozed_until"],
        "snoozed": is_snoozed(item, now),
        "lastActivityAt": item["last_activity_at"],
        "createdAt": item["created_at"],
        "updatedAt": item["updated_at"],
        "closedAt": item["closed_at"],
    }


def _open_decisions(conn: sqlite3.Connection, item: dict, question: dict) -> list[int]:
    """The decisions of the question the person has not answered yet (indices into `decisions`),
    worked out over all the item's events, as `owner_comment` does (the headers of earlier asks keep
    a line that names them from counting by order). A question with no ask has none."""
    # `open` holds for the ask of the `question_event`. A new ask always moves the item to Needs
    # you and replaces the `question_event` (items.py), so the `[]` of a mismatch never hides an
    # open question.
    event_id = item["question_event"]
    if "decisions" not in question or not event_id:
        return []
    asked = store.open_ask(store.get_events(conn, item["uid"]))
    return asked["open"] if asked is not None and asked["event_id"] == event_id else []


def item_view(conn: sqlite3.Connection, item: dict, *, now: int) -> dict:
    """The `BotItem` of RB C.1.8, camelCase, the status in wire spelling (`in_progress`). Its
    question also says which `open` decisions still wait for an answer (the summaries do not)."""
    view = _view(_Context(conn, [item]), item, now=now, summary=False)
    if view["question"] is not None:
        view["question"]["open"] = _open_decisions(conn, item, view["question"])
    return view


def _views(conn: sqlite3.Connection, items: list[dict], *, now: int, summary: bool) -> list[dict]:
    ctx = _Context(conn, items)
    return [_view(ctx, item, now=now, summary=summary) for item in items]


def _now() -> int:
    return int(time.time() * 1000)


# --- Groups -------------------------------------------------------------------------------------------


def _bot_of(conn: sqlite3.Connection, bot: Any):
    if isinstance(bot, str):
        found = bots_store.get_bot(conn, bot)
        if found is None:
            raise BotError("bot_not_found", bots_store.BOT_NOT_FOUND)
        return found
    return bot


def _items_of(conn: sqlite3.Connection, where: str, params: list, tail: str = "") -> list[dict]:
    rows = conn.execute(f"SELECT * FROM bot_items WHERE {where} {tail}", params)
    return [store._item_of(row) for row in rows]


def _group_of(item: dict, period: str | int | None, live_worker: bool, now: int) -> str:
    if item["status"] in store.CLOSED_STATUSES:
        return "closed"
    if is_snoozed(item, now):
        return "snoozed"
    return "stale" if is_stale(item, period, now=now, live_worker=live_worker) else item["status"]


def groups(conn: sqlite3.Connection, bot: Any, *, now: int, closed_limit: int | None = store.LIST_PAGE) -> dict:
    """The bot's items in the Items tab's groups, in order (`needs_you, working, waiting, planned,
    snoozed, stale, closed`), each `{items, count}`.

    Rows changed by anyone but the owner since the owner last opened the tab (`others_last_event_id`
    after `items_seen`) come first, then the latest activity, then the highest number. Needs you
    goes from the oldest to the newest instead, Snoozed by the nearest wake time. Closed shows its
    newest `closed_limit` items (all, with None) and counts all of them."""
    bot = _bot_of(conn, bot)
    seen = bot.items_seen
    open_items = _items_of(conn, "owner_bot_id = ? AND status IN ('planned', 'working', 'waiting', 'needs_you')", [bot.id])
    closed_where = "owner_bot_id = ? AND status IN ('done', 'canceled')"
    closed_count = conn.execute(f"SELECT COUNT(*) FROM bot_items WHERE {closed_where}", (bot.id,)).fetchone()[0]
    closed_tail = "ORDER BY (others_last_event_id > ?) DESC, last_activity_at DESC, number DESC"
    closed_params: list = [bot.id, seen]
    if closed_limit is not None:
        closed_tail += " LIMIT ?"
        closed_params.append(closed_limit)
    closed_items = _items_of(conn, closed_where, closed_params, closed_tail)
    # One read for every item shown, closed ones too: their links carry the workers' states.
    ctx = _Context(conn, open_items + closed_items)
    buckets: dict[str, list[tuple[dict, dict]]] = {gid: [] for gid in GROUP_IDS}
    for item in open_items:
        view = _view(ctx, item, now=now, summary=True)
        live = _live_worker(view["links"])
        buckets[_group_of(item, bot.items_stale, live, now)].append((item, view))

    def unseen(item: dict) -> int:
        return int(item["others_last_event_id"] > seen)

    result: dict[str, dict] = {}
    for gid in GROUP_IDS:
        rows = buckets[gid]
        if gid == "snoozed":
            rows.sort(key=lambda pair: (pair[0]["snoozed_until"] or 0, -pair[0]["number"]))
        elif gid == "needs_you":
            rows.sort(key=lambda pair: (-unseen(pair[0]), activity_at(pair[0], now), pair[0]["number"]))
        elif gid != "closed":
            rows.sort(key=lambda pair: (-unseen(pair[0]), -activity_at(pair[0], now), -pair[0]["number"]))
        result[gid] = {"items": [view for _, view in rows], "count": len(rows)}
    result["closed"] = {
        "items": [_view(ctx, item, now=now, summary=True) for item in closed_items],
        "count": closed_count,
    }
    return result


def _needs_you_items(conn: sqlite3.Connection, *, now: int) -> list[dict]:
    """The Needs you items of every bot that are neither stale nor snoozed (unsorted). The items of a
    bot that was deleted are left out: nobody is left to answer them (as in the Orca)."""
    periods = {row["id"]: row["items_stale"] for row in conn.execute("SELECT id, items_stale FROM bots")}
    return [
        item
        for item in _items_of(conn, "status = 'needs_you'", [])
        if item["owner_bot_id"] in periods
        and not is_snoozed(item, now)
        and not is_stale(item, periods[item["owner_bot_id"]], now=now, live_worker=False)
    ]


def needs_you_inbox(conn: sqlite3.Connection, *, now: int) -> list[dict]:
    """The Needs you items of every bot that are neither stale nor snoozed, the oldest first."""
    items = _needs_you_items(conn, now=now)
    items.sort(key=lambda item: (activity_at(item, now), item["number"]))
    return _views(conn, items, now=now, summary=True)


def needs_you_counts(conn: sqlite3.Connection, *, now: int) -> dict[str, int]:
    """How many of the inbox's items each bot owns, in two queries whatever the number of items."""
    counts: dict[str, int] = {}
    for item in _needs_you_items(conn, now=now):
        counts[item["owner_bot_id"]] = counts.get(item["owner_bot_id"], 0) + 1
    return counts


# --- Lists and show -----------------------------------------------------------------------------------


def _parse_cursor(cursor: str | None) -> tuple[int, int] | None:
    if cursor is None:
        return None
    match = _CURSOR.match(cursor.strip())
    if match is None:
        raise BotError("invalid_argument", T.CURSOR_INVALID)
    return int(match.group(1)), int(match.group(2))


def _stored_statuses(statuses: Iterable[str]) -> list[str]:
    return [status if status in store.STATUSES else store.parse_status(status) for status in statuses]


def list_items(
    conn: sqlite3.Connection,
    *,
    bot: Any,
    chat_id: str | None,
    statuses: Iterable[str] | None,
    all: bool,
    link: str | None,
    limit: int | None,
    cursor: str | None,
    now: int | None = None,
) -> dict:
    """A bot's items, the latest change first: `{items, next_cursor}` (summary views).

    Open items by default; `all` adds the closed; `statuses` picks exact ones and wins over `all`.
    `chat_id` (with or without `chat:`) and `link` (a PR, a PR URL, a URL, a file or `dispatch:<id>`)
    narrow it. A page is `limit` items (50 by default, 100 at most); the cursor is the last row's
    `<last_activity_at>:<number>`."""
    now = _now() if now is None else now
    where, params = ["owner_bot_id = ?"], [_bot_of(conn, bot).id]
    picked = _stored_statuses(statuses) if statuses else None
    if picked is not None:
        where.append(f"status IN ({','.join('?' * len(picked))})")
        params.extend(picked)
    elif not all:
        where.append("status IN ('planned', 'working', 'waiting', 'needs_you')")
    if chat_id:
        where.append("chat_id = ?")
        params.append(chat_id[len("chat:"):] if chat_id.startswith("chat:") else chat_id)
    if link:
        kind, ref = store.canonical_link(link)
        where.append("EXISTS (SELECT 1 FROM bot_item_links l WHERE l.item_uid = bot_items.uid AND l.kind = ? AND l.ref = ?)")
        params.extend([kind, ref])
    after = _parse_cursor(cursor)
    if after is not None:
        where.append("(last_activity_at < ? OR (last_activity_at = ? AND number < ?))")
        params.extend([after[0], after[0], after[1]])
    size = store.LIST_PAGE if limit is None else max(1, min(limit, store.LIST_PAGE_MAX))
    items = _items_of(
        conn, " AND ".join(where), [*params, size + 1], "ORDER BY last_activity_at DESC, number DESC LIMIT ?"
    )
    more = len(items) > size
    items = items[:size]
    next_cursor = f"{items[-1]['last_activity_at']}:{items[-1]['number']}" if more else None
    return {"items": _views(conn, items, now=now, summary=True), "next_cursor": next_cursor}


def _event_view(event: dict) -> dict:
    view = {
        "id": _event_ref(event["id"]), "kind": event["kind"], "actor": event["actor"],
        "data": event["data"], "at": event["created_at"],
    }
    if event["kind"] == "wait_ended":
        # The words of the Activity, so the screen says it as the CLI does ("" when the ending is not readable).
        view["words"] = store.wait_ended_words(event["data"]) or ""
    return view


def show(conn: sqlite3.Connection, ref: int | str, *, after: int | None, now: int | None = None) -> dict:
    """One item (the full view) and its events after `after` (all when None), at most 50 of them;
    `more_after` is the last event shown (`e41`) when more follow, else None."""
    now = _now() if now is None else now
    item = store.resolve(conn, ref)
    events = store.get_events(conn, item["uid"], after or 0, store.EVENTS_PAGE + 1)
    more = len(events) > store.EVENTS_PAGE
    shown = [_event_view(event) for event in events[: store.EVENTS_PAGE]]
    return {
        "item": item_view(conn, item, now=now),
        "events": shown,
        "more_after": shown[-1]["id"] if more else None,
    }


# --- The CLI text ---------------------------------------------------------------------------------------


def _one_line(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _stored(view: dict) -> str:
    return _STORED_STATUS.get(view["status"], view["status"])


def _status_name(value: Any) -> str:
    return T.STATUS_NAMES.get(value, str(value if value is not None else ""))


def _reference_words(title: str, number: int) -> str:
    """The words of `[title](item:N)`: brackets become parentheses, a backslash is doubled (it would
    escape the closing bracket), whitespace is one space, and an empty title is `#N`."""
    words = title.replace("[", "(").replace("]", ")").replace("\\", "\\\\")
    return _one_line(words) or f"#{number}"


def chat_label(chat: dict) -> str:
    """How a chat reads in a line: `Home Chat`, `chat:<id> "<title>"`, or `chat:<id>` without a title."""
    if chat["kind"] == "home":
        return T.CLI_HOME_CHAT
    if chat.get("title"):
        return T.CLI_CHAT.format(id=chat["id"], title=chat["title"])
    return f"chat:{chat['id']}"


def format_write(result: store.WriteResult, bot_name: str, chat_label: str) -> str:
    """The line a write prints: `item N · Status · [para <bot> · ]title · chat[ · nada mudou]`, and
    the tip of a Needs you ask on the next line."""
    item = result.item
    made_by = item["made_by"]
    for_part = T.FOR_PART.format(bot=bot_name) if made_by and made_by["botId"] != item["owner_bot_id"] else ""
    line = T.CLI_WRITE_LINE.format(
        n=item["number"], Status=_status_name(item["status"]), for_part=for_part,
        title=_one_line(item["title"]), chat=chat_label,
        unchanged=T.CLI_UNCHANGED if result.unchanged else "",
    )
    if result.tip:
        return f"{line}\n{T.CLI_TIP.format(tip=T.CLI_TIPS.get(result.tip, result.tip))}"
    return line


def age_text(at: int, now: int) -> str:
    minutes = max(0, round((now - at) / 60_000))
    if minutes < 60:
        return f"{minutes}m"
    hours = round(minutes / 60)
    return f"{hours}h" if hours < 48 else f"{round(hours / 24)}d"


def _row_extra(links: list[dict]) -> str:
    workers = sum(1 for link in links if link["kind"] == "dispatch")
    prs: list[str] = []
    for link in links:
        if link["kind"] == "pr":
            number = link["ref"].rpartition("#")[2]
            if number and number not in prs:
                prs.append(number)
    shown = prs[-ROW_PRS:]
    return (
        (T.CLI_LIST_WORKERS.format(k=workers) if workers else "")
        + "".join(T.CLI_LIST_PR.format(pr=number) for number in shown)
        + (T.LIST_PR_MORE.format(k=len(prs) - len(shown)) if len(prs) > len(shown) else "")
    )


def format_row(view: dict, now: int) -> str:
    """One list line: `N  Status  title · k workers · #pr  chat  age[ adiado até ..][ pergunta: ..][ espera: ..]`."""
    until = view["snoozedUntil"]
    snoozed = (
        T.CLI_LIST_SNOOZED.format(when=local_time(until))
        if until is not None and until > now and _stored(view) in store.OPEN_STATUSES else ""
    )
    question = view["question"]
    wait = view["wait"]
    return T.CLI_LIST_LINE.format(
        n=view["number"], Status=_status_name(_stored(view)), title=_one_line(view["title"]),
        extra=_row_extra(view["links"]), chat=chat_label(view["chat"]), age=age_text(view["updatedAt"], now),
        snoozed=snoozed,
        asks=T.CLI_LIST_ASKS.format(q=_first_line(question["text"])) if question else "",
        waits=T.CLI_LIST_WAITS.format(note=wait["text"]) if wait else "",
    )


def format_list(result: dict, bot_name: str, *, now: int) -> str:
    rows = (
        [T.CLI_LIST_EMPTY.format(bot=bot_name)]
        if not result["items"] else [format_row(view, now) for view in result["items"]]
    )
    if result.get("next_cursor"):
        rows.append(T.CLI_MORE_CURSOR.format(c=result["next_cursor"]))
    return "\n".join(rows)


def _link_lines(link: dict) -> list[str]:
    if link["kind"] == "automation":
        state = T.LINK_AUTOMATION_ACTIVE if link["active"] else T.LINK_AUTOMATION_INACTIVE
        name = link["name"] or T.LINK_AUTOMATION_UNNAMED
        return ["  " + T.LINK_AUTOMATION.format(ref=link["ref"], name=name, state=state)]
    if link["kind"] != "dispatch":
        return [f"  {link['kind']}:{link['ref']}"]
    now_part = T.LINK_NOW.format(latest=link["latest"]) if link["latest"] else ""
    lines = [f"  dispatch:{link['ref']}{now_part} · {link['title'] or T.LINK_WORKER} · {link['state']}"]
    if link["report"]:
        lines.append(T.LINK_REPORT.format(subject=link["report"]["subject"]))
    return lines


def _event_words(event: dict) -> str | None:
    data, kind = event["data"], event["kind"]
    if kind == "made":
        return T.EVENT_MADE.format(title=data.get("title", ""))
    if kind == "edited":
        fields = data.get("fields")
        words = T.EVENT_EDITED.format(fields=", ".join(fields) if isinstance(fields, dict) else "")
        return words + (T.EVENT_EDITED_NOTE.format(note=data["note"]) if data.get("note") else "")
    if kind == "status":
        words = T.EVENT_STATUS.format(from_=_status_name(data.get("from")), to=_status_name(data.get("to")))
        return words + (T.EVENT_STATUS_NOTE.format(note=data["note"]) if data.get("note") else "")
    if kind == "commented":
        text = data.get("text") if isinstance(data.get("text"), str) else ""
        images = [image["path"] for image in data.get("images", []) if isinstance(image, dict) and "path" in image]
        return text + (T.EVENT_IMAGES.format(paths=", ".join(images)) if images else "")
    if kind == "linked":
        links = data.get("links")
        words = T.EVENT_LINKED.format(links=", ".join(links) if isinstance(links, list) else "")
        facts = data.get("automations") if isinstance(data.get("automations"), list) else []
        return words + "".join(
            T.EVENT_LINKED_AUTOMATION.format(name=entry["name"])
            for entry in facts if isinstance(entry, dict) and entry.get("name")
        )
    if kind == "wait_ended":
        return store.wait_ended_words(data)
    if kind == "snoozed":
        until = data.get("until")
        return T.EVENT_SNOOZED.format(when=local_time(until)) if isinstance(until, int) else T.EVENT_SNOOZED_NO_TIME
    if kind == "unsnoozed":
        return T.EVENT_UNSNOOZED_EARLY if data.get("early") else T.EVENT_UNSNOOZED
    return None


def _event_line(event: dict) -> str | None:
    words = _event_words(event)
    if words is None:
        return None
    who = T.EVENT_WHO.get(event["actor"].get("kind"), "")
    return T.CLI_SHOW_EVENT.format(id=event["id"][1:], who=who, words=words)


def format_show(result: dict, *, now: int) -> str:
    """One item as the agent reads it: header, version, how to link it, the fields that apply, the
    newest 50 links, then the events (`eN  [Dono: |Maestro: ]words`) and `Mais: --after eN`."""
    item = result["item"]
    status = _status_name(_stored(item))
    lines = [
        T.CLI_SHOW_HEAD.format(
            n=item["number"], Status=status, title=_one_line(item["title"]),
            chat=chat_label(item["chat"]), bot=item["owner"]["name"] or item["owner"]["botId"],
        ),
        T.CLI_SHOW_VERSION.format(v=item["version"]),
        T.CLI_SHOW_LINK_AS.format(title=_reference_words(item["title"], item["number"]), n=item["number"]),
    ]
    until = item["snoozedUntil"]
    if until is not None and until > now and _stored(item) in store.OPEN_STATUSES:
        lines.append(T.CLI_SHOW_SNOOZED.format(when=local_time(until)))
    if item["description"]:
        lines.append(item["description"])
    if item["doneMeans"]:
        lines.append(T.CLI_SHOW_DONE_MEANS.format(text=item["doneMeans"]))
    if item["question"]:
        lines.append(T.CLI_SHOW_ASKS.format(text=item["question"]["text"]))
    if item["wait"]:
        lines.append(T.CLI_SHOW_WAITS.format(text=item["wait"]["text"]))
    if item["closeNote"]:
        lines.append(T.CLI_SHOW_CLOSED.format(text=item["closeNote"]))
    links = item["links"]
    if len(links) > SHOWN_LINKS:
        lines.append(T.CLI_SHOW_EARLIER_LINKS.format(k=len(links) - SHOWN_LINKS))
    for link in links[-SHOWN_LINKS:]:
        lines.extend(_link_lines(link))
    lines.append("")
    for event in result["events"]:
        line = _event_line(event)
        if line is not None:
            lines.append(line)
    if result.get("more_after"):
        lines.append(T.CLI_MORE_AFTER.format(id=result["more_after"][1:]))
    return "\n".join(lines)


# --- What a turn's notes read of the bot's work (RB 6.1, 6.2) ---------------------------------------------


@dataclass(frozen=True)
class LiveRow:
    """A line of the live work: `id` and `state` make its key (no times), `line` is what is said."""

    id: str
    state: str
    line: str


@dataclass(frozen=True)
class NeedsYou:
    number: int
    event: int
    line: str


_PR_NUMBER = re.compile(r"#(\d+)$")
_LIVE_WORKER_STATES = ("working", "idle", "unknown", "out_of_contact")


def _live_text(text: str) -> str:
    """A title, a wait or a question in a row: one clean line of at most 60 characters, as the
    inside of a JSON string (nothing in it reads as the Maestro's own brackets, quotes or code)."""
    return json.dumps(clean_work_text(text)[:LIVE_WORK_TITLE], ensure_ascii=False)[1:-1]


def _prs_text(refs: Iterable[str]) -> str:
    """` · PR #1, PR #2, PR #3 +k`: the PRs of a row by number, the first three."""
    numbers = list(dict.fromkeys(
        match.group(1) for ref in refs if (match := _PR_NUMBER.search(ref)) is not None
    ))
    if not numbers:
        return ""
    shown = ", ".join(T.LIVE_ROW_PR.format(number=number) for number in numbers[:LIVE_WORK_PRS])
    more = len(numbers) - LIVE_WORK_PRS
    return T.LIVE_ROW_PRS.format(prs=shown + (T.LIVE_ROW_PRS_MORE.format(k=more) if more > 0 else ""))


def render_live(rows: list[LiveRow], hidden: int) -> str:
    """The head and the fenced block of the live work, with the count of what is left out."""
    lines = [row.line for row in rows]
    if hidden > 0:
        lines.append(T.LIVE_WORK_MORE.format(k=hidden))
    return T.LIVE_WORK_HEAD + "\n" + texts.fence("\n".join(lines))


def _fits(text: str) -> bool:
    return len(text.encode("utf-8")) <= LIVE_WORK_BYTES


def _admitted(rows: list[LiveRow]) -> tuple[list[LiveRow], int]:
    """The rows that go in, in order, while the whole block (fence and "more" included) fits in the
    bytes; the first row always goes in, cut to fit. And how many are left out."""
    shown: list[LiveRow] = []
    for row in rows[:LIVE_WORK_ROWS]:
        if _fits(render_live([*shown, row], len(rows) - len(shown) - 1)):
            shown.append(row)
        elif not shown:
            line = row.line
            while line and not _fits(render_live([replace(row, line=line)], len(rows) - 1)):
                line = line[:-1]
            shown.append(replace(row, line=line))
        else:
            break
    return shown, len(rows) - len(shown)


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode("utf-8")).hexdigest()


class TurnItems:
    """What the notes of one turn read of a bot's open items, once: the Needs you, In progress and
    Waiting items its owner did not snooze, with the states of their workers (a fixed number of
    queries whatever the number of items). From it come the live work of the whole bot and, for one
    chat, its idle items and its Needs you items."""

    def __init__(self, conn: sqlite3.Connection, bot_id: str, *, now: int) -> None:
        self.conn = conn
        found = _items_of(
            conn, "owner_bot_id = ? AND status IN ('needs_you', 'working', 'waiting')", [bot_id]
        )
        self.items = [item for item in found if not is_snoozed(item, now)]
        ctx = _Context(conn, self.items)
        self.views = {item["uid"]: _view(ctx, item, now=now, summary=True) for item in self.items}

    # --- The live work ---

    def _pr_refs(self, item: dict) -> list[str]:
        return [link["ref"] for link in self.views[item["uid"]]["links"] if link["kind"] == "pr"]

    def _item_row(self, item: dict, label: str) -> LiveRow:
        prs = _prs_text(self._pr_refs(item))
        return LiveRow(
            f"#{item['number']}", item["status"] + prs,
            T.LIVE_ROW_ITEM.format(n=item["number"], label=label, title=_live_text(item["title"]), prs=prs),
        )

    @staticmethod
    def _worker_row(view: dict, label: str) -> LiveRow:
        prs = _prs_text(pr["ref"] for pr in view["prs"])
        title = _live_text(view["title"] or view["dispatch"])
        return LiveRow(
            f"dispatch:{view['dispatch']}", label + prs,
            T.LIVE_ROW_WORKER.format(id=view["dispatch"], label=label, title=title, prs=prs),
        )

    def _linked_dispatches(self) -> set[str]:
        return {
            ref
            for view in self.views.values() for link in view["links"] if link["kind"] == "dispatch"
            for ref in (link["ref"], link["latest"] or link["ref"])
        }

    def _closed_linked(self, workers: list[dict]) -> set[str]:
        """The Dispatches of these workers that a closed item links: what it did is done."""
        refs = [ref for worker in workers for ref in worker["dispatches"]]
        rows = by_key(
            self.conn,
            "SELECT l.ref FROM bot_item_links l JOIN bot_items i ON i.uid = l.item_uid"
            " WHERE l.kind = 'dispatch' AND i.status IN ('done', 'canceled') AND l.ref IN (%s)",
            refs,
        )
        return {row["ref"] for row in rows}

    def live_work(self, workers: list[dict]) -> tuple[str, str]:
        """The block of the live work (text and key) from `workers`, the bot's open work (`list_work`
        with `chains`), in the order of RB 6.1: Needs you (the oldest first), the workers that live,
        In progress (the newest first), Waiting (the oldest first) and the finished workers with a PR.
        A worker an item links is on the item's row. The key is the rows and their states, with no
        times; with nothing live the text says so and the key is `NOTHING_LIVE_KEY`."""
        linked = self._linked_dispatches()
        own = [w for w in workers if not linked.intersection(w["dispatches"])]
        by_status: dict[str, list[dict]] = {status: [] for status in T.LIVE_LABEL}
        for item in self.items:
            by_status[item["status"]].append(item)
        finished = [w for w in own if w["state"] == "finished" and w["prs"]]
        closed = self._closed_linked(finished) if finished else set()
        rows = [
            *(self._item_row(item, T.LIVE_LABEL["needs_you"]) for item in sorted(
                by_status["needs_you"], key=lambda item: (item["last_activity_at"], item["number"]))),
            *(self._worker_row(w, T.WORKER_LABEL[w["state"]]) for w in own if w["state"] in _LIVE_WORKER_STATES),
            *(self._item_row(item, T.LIVE_LABEL["working"]) for item in sorted(
                by_status["working"], key=lambda item: (-item["last_activity_at"], -item["number"]))),
            *(self._item_row(item, self._waiting_label(item)) for item in sorted(
                by_status["waiting"], key=lambda item: (item["last_activity_at"], item["number"]))),
            *(self._worker_row(w, T.WORKER_LABEL["finished"]) for w in finished
              if not closed.intersection(w["dispatches"])),
        ]
        if not rows:
            return T.LIVE_WORK_NONE, NOTHING_LIVE_KEY
        shown, hidden = _admitted(rows)
        key = _digest([sorted([row.id, row.state, row.line] for row in shown), hidden])
        return render_live(shown, hidden), key

    def _waiting_label(self, item: dict) -> str:
        wait = self.views[item["uid"]]["wait"]
        return T.LIVE_ROW_WAITING_ON.format(note=_live_text(wait["text"])) if wait else T.LIVE_LABEL["waiting"]

    # --- What one chat is told ---

    def idle(self, chat_id: str) -> list[tuple[int, int]]:
        """`(number, last event)` of the In progress items of the chat with no live worker linked,
        by number: nothing will move them on."""
        return sorted(
            (item["number"], item["last_event_id"]) for item in self.items
            if item["status"] == "working" and item["chat_id"] == chat_id
            and not _live_worker(self.views[item["uid"]]["links"])
            and not _live_automation(self.views[item["uid"]]["links"])
        )

    def idle_items(self) -> list[dict]:
        """The In progress items of the bot, in every chat, with no live worker linked and no live automation:
        nothing will move them on. By number. (`idle` is the same for one chat, as the notes of its turn tell it.)"""
        return sorted(
            (
                item for item in self.items
                if item["status"] == "working"
                and not _live_worker(self.views[item["uid"]]["links"])
                and not _live_automation(self.views[item["uid"]]["links"])
            ),
            key=lambda item: item["number"],
        )

    def needs_you(self, chat_id: str) -> list[NeedsYou]:
        """The Needs you items of the chat, by number, each with its question: the first decision of
        its ask still open, else its first, else the first line of its comment."""
        mine = sorted(
            (item for item in self.items if item["status"] == "needs_you" and item["chat_id"] == chat_id),
            key=lambda item: item["number"],
        )
        if not mine:
            return []
        events: dict[str, list[dict]] = {item["uid"]: [] for item in mine}
        for row in by_key(
            self.conn, "SELECT * FROM bot_item_events WHERE item_uid IN (%s) ORDER BY id", list(events)
        ):
            events[row["item_uid"]].append(store._event_of(row))
        found = []
        for item in mine:
            asked = store.open_ask(events[item["uid"]])
            question = ""
            if asked is not None:
                question = asked["ask"]["questions"][asked["open"][0]]["prompt"]
            elif (view := self.views[item["uid"]]["question"]) is not None:
                decisions = view.get("decisions")
                question = decisions[0]["prompt"] if decisions else view["gist"]
            title = _live_text(item["title"])
            ask = _live_text(question)
            line = (
                T.NEEDS_YOU_LINE.format(n=item["number"], title=title, question=ask) if ask
                else T.NEEDS_YOU_LINE_BARE.format(n=item["number"], title=title)
            )
            found.append(NeedsYou(item["number"], item["last_event_id"], line))
        return found
