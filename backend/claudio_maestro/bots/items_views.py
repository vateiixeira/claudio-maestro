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

import re
import sqlite3
import time
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from claudio_maestro.bots import items_store as store
from claudio_maestro.bots import items_texts as T
from claudio_maestro.bots import store as bots_store
from claudio_maestro.bots.errors import BotError

DAY_MS = 86_400_000
DEFAULT_STALE_DAYS = 5
PLANNED_STALE_FACTOR = 3
GROUP_IDS = ("needs_you", "working", "waiting", "planned", "snoozed", "stale", "closed")
# What a list row, and `show`, print of links before cutting (the newest ones stay).
ROW_PRS = 5
SHOWN_LINKS = 50

# Texts the plan's "Textos" section does not give (decisão do Claude): the words of the events and
# links in `show`, the count past the PR cap in a list row, and a refused cursor.
CURSOR_INVALID = "--cursor é o `<atividade>:<número>` que a lista imprimiu; passe-o como está."
FOR_PART = "para {bot} · "   # CLI_WRITE_LINE's `for_part`
LIST_PR_MORE = " · +{k} PRs"
LINK_NOW = " (agora {latest})"
LINK_WORKER = "worker"
LINK_REPORT = "    relato: {subject}"
EVENT_MADE = 'criou "{title}"'
EVENT_EDITED = "editou {fields}"
EVENT_EDITED_NOTE = " ({note})"
EVENT_STATUS = "{from_} → {to}"
EVENT_STATUS_NOTE = ": {note}"
EVENT_IMAGES = "\n    imagens: {paths}"
EVENT_LINKED = "ligou {links}"
EVENT_SNOOZED = "adiou até {when}"
EVENT_SNOOZED_NO_TIME = "adiou"
EVENT_UNSNOOZED_EARLY = "voltou do adiamento antes da hora"
EVENT_UNSNOOZED = "voltou do adiamento"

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
            "startedAt": None, "settledAt": None, "report": None, "reason": None,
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
        "startedAt": None, "settledAt": None, "report": None, "reason": None,
    }


def _link_views(links: list[dict], reads: dict[str, dict] | None) -> list[dict]:
    """The item's links as the view shows them: one per chain of follow-ups (the first one wins)."""
    chains: set[str] = set()
    views: list[dict] = []
    for link in links:
        kind, ref = link["kind"], link["ref"]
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
            self.chat_titles[row["session_id"]] = row["title"]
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

    def name_of(self, bot_id: str) -> str | None:
        return self.bot_names.get(bot_id)

    def chat(self, item: dict) -> dict:
        source = item["source"]
        kind = "home" if source.get("kind") == "home" else "chat"
        live = self.chat_titles.get(item["chat_id"])
        # A Home Chat has no title of its own: the screens call it "Home Chat".
        title = None if kind == "home" else (live if live is not None else source.get("title"))
        chat = {"id": item["chat_id"], "kind": kind, "title": title}
        if live is None:
            chat["gone"] = True
        return chat

    def link_views(self, item: dict) -> list[dict]:
        return _link_views(self.links[item["uid"]], self.reads)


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


def item_view(conn: sqlite3.Connection, item: dict, *, now: int) -> dict:
    """The `BotItem` of RB C.1.8, camelCase, the status in wire spelling (`in_progress`)."""
    return _view(_Context(conn, [item]), item, now=now, summary=False)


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


def needs_you_inbox(conn: sqlite3.Connection, *, now: int) -> list[dict]:
    """The Needs you items of every bot that are neither stale nor snoozed, the oldest first."""
    periods = {row["id"]: row["items_stale"] for row in conn.execute("SELECT id, items_stale FROM bots")}
    items = [
        item
        for item in _items_of(conn, "status = 'needs_you'", [])
        if not is_snoozed(item, now)
        and not is_stale(item, periods.get(item["owner_bot_id"], str(DEFAULT_STALE_DAYS)), now=now, live_worker=False)
    ]
    items.sort(key=lambda item: (activity_at(item, now), item["number"]))
    return _views(conn, items, now=now, summary=True)


# --- Lists and show -----------------------------------------------------------------------------------


def _parse_cursor(cursor: str | None) -> tuple[int, int] | None:
    if cursor is None:
        return None
    match = _CURSOR.match(cursor.strip())
    if match is None:
        raise BotError("invalid_argument", CURSOR_INVALID)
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
    return {
        "id": _event_ref(event["id"]), "kind": event["kind"], "actor": event["actor"],
        "data": event["data"], "at": event["created_at"],
    }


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
    for_part = FOR_PART.format(bot=bot_name) if made_by and made_by["botId"] != item["owner_bot_id"] else ""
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
        + (LIST_PR_MORE.format(k=len(prs) - len(shown)) if len(prs) > len(shown) else "")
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
    if link["kind"] != "dispatch":
        return [f"  {link['kind']}:{link['ref']}"]
    now_part = LINK_NOW.format(latest=link["latest"]) if link["latest"] else ""
    lines = [f"  dispatch:{link['ref']}{now_part} · {link['title'] or LINK_WORKER} · {link['state']}"]
    if link["report"]:
        lines.append(LINK_REPORT.format(subject=link["report"]["subject"]))
    return lines


def _event_words(event: dict) -> str | None:
    data, kind = event["data"], event["kind"]
    if kind == "made":
        return EVENT_MADE.format(title=data.get("title", ""))
    if kind == "edited":
        fields = data.get("fields")
        words = EVENT_EDITED.format(fields=", ".join(fields) if isinstance(fields, dict) else "")
        return words + (EVENT_EDITED_NOTE.format(note=data["note"]) if data.get("note") else "")
    if kind == "status":
        words = EVENT_STATUS.format(from_=_status_name(data.get("from")), to=_status_name(data.get("to")))
        return words + (EVENT_STATUS_NOTE.format(note=data["note"]) if data.get("note") else "")
    if kind == "commented":
        text = data.get("text") if isinstance(data.get("text"), str) else ""
        images = [image["path"] for image in data.get("images", []) if isinstance(image, dict) and "path" in image]
        return text + (EVENT_IMAGES.format(paths=", ".join(images)) if images else "")
    if kind == "linked":
        links = data.get("links")
        return EVENT_LINKED.format(links=", ".join(links) if isinstance(links, list) else "")
    if kind == "snoozed":
        until = data.get("until")
        return EVENT_SNOOZED.format(when=local_time(until)) if isinstance(until, int) else EVENT_SNOOZED_NO_TIME
    if kind == "unsnoozed":
        return EVENT_UNSNOOZED_EARLY if data.get("early") else EVENT_UNSNOOZED
    return None


_WHO = {"bot": "", "owner": "Dono: ", "maestro": "Maestro: "}


def _event_line(event: dict) -> str | None:
    words = _event_words(event)
    if words is None:
        return None
    who = _WHO.get(event["actor"].get("kind"), "")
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
