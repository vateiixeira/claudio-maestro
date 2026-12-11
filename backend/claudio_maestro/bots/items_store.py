"""The store of the bots' items: rows, the append-only event log, links, limits and the ask.

An item is one row of state (`bot_items`) plus its events (`bot_item_events`). Items and events
are never deleted, so a number is never reused. Every function takes a connection and leaves the
transaction to the caller (`db.transaction`, `BEGIN IMMEDIATE`); the item dicts the writers take
are refreshed in place after each write, so the next step of the same write reads the new state.

Ported from the Orca's `bot-items-tables.ts`, `bot-items-edits.ts`, `bot-item-ask.ts` and
`bot-item-question-answers.ts` (reference C.1 and C.2.3). The event `data` keeps the Orca's
field names (`doneMeans`, `fields`, `askedInConversation`...), so what a reader sees is the same.
"""

import json
import re
import sqlite3
import uuid
from dataclasses import dataclass, field
from typing import Any

from claudio_maestro.bots import items_texts as T
from claudio_maestro.bots.errors import BotError

# {"kind": "bot", "botId", "chatId"}, {"kind": "owner"} (the person) or {"kind": "maestro", "why"}.
Actor = dict

STATUSES = ("planned", "working", "waiting", "needs_you", "done", "canceled")
OPEN_STATUSES = ("planned", "working", "waiting", "needs_you")
CLOSED_STATUSES = ("done", "canceled")

# `--status` words: the flag and its --json spelling (the stored `working` is never a word).
_STATUS_WORDS = {
    "planned": "planned",
    "in-progress": "working",
    "in_progress": "working",
    "waiting": "waiting",
    "needs-you": "needs_you",
    "needs_you": "needs_you",
    "done": "done",
    "canceled": "canceled",
}
_ADD_STATUSES = ("planned", "working")

LIMITS = {
    "title": 200,
    "description": 20_000,
    "doneMeans": 2_000,
    "note": 8_000,
    "text": 8_000,
    "context": 8_000,
    "prompt": 500,
    "label": 150,
    "detail": 500,
}
WAIT_LIMIT = 200
LINKS_MAX = 1_000
LIST_PAGE = 50
LIST_PAGE_MAX = 100
EVENTS_PAGE = 50
ASK_QUESTIONS_MAX = 5
ASK_OPTIONS_MAX = 8

_PR_REF = re.compile(r"^([\w.-]+/[\w.-]+)#(\d+)$", re.ASCII)
_PR_URL = re.compile(r"^https?://github\.com/([\w.-]+/[\w.-]+)/pull/(\d+)(?:[/?#].*)?$", re.ASCII | re.IGNORECASE)
_EVENT_ID = re.compile(r"^e?(\d+)$", re.ASCII)


@dataclass
class WriteResult:
    """What every write gives back: the item as it is now, the events it wrote, and whether it was a no-op."""

    item: dict
    events: list[dict]
    unchanged: bool = False
    tip: str | None = None
    # The messages the write made (the request of an item made for another bot, the comment of its
    # maker): the host queues their cards in the same transaction and wakes them after the commit.
    sent: list[dict] = field(default_factory=list)


# --- Rows -----------------------------------------------------------------------------------------


def _item_of(row: sqlite3.Row) -> dict:
    item = dict(row)
    item["source"] = json.loads(item["source"])
    item["made_by"] = json.loads(item["made_by"]) if item["made_by"] else None
    return item


def _event_of(row: sqlite3.Row) -> dict:
    event = dict(row)
    event["actor"] = json.loads(event["actor"])
    event["data"] = json.loads(event["data"])
    return event


def get_item(conn: sqlite3.Connection, uid: str) -> dict | None:
    row = conn.execute("SELECT * FROM bot_items WHERE uid = ?", (uid,)).fetchone()
    return _item_of(row) if row else None


SQLITE_MAX_INT = 2**63 - 1


def by_number(conn: sqlite3.Connection, number: int) -> dict | None:
    if not 1 <= number <= SQLITE_MAX_INT:
        return None  # no item has it, and SQLite cannot even be asked
    row = conn.execute("SELECT * FROM bot_items WHERE number = ?", (number,)).fetchone()
    return _item_of(row) if row else None


def resolve(conn: sqlite3.Connection, ref: int | str) -> dict:
    """The item a number or a uid names; `not_found` with the text of each case."""
    text = str(ref).strip()
    if text.isascii() and text.isdigit():
        item = by_number(conn, int(text))
        if item is None:
            raise BotError("not_found", T.ITEM_NOT_FOUND.format(n=int(text)))
        return item
    item = get_item(conn, text)
    if item is None:
        raise BotError("not_found", T.ITEM_NEVER_MADE.format(uid=text))
    return item


def get_links(conn: sqlite3.Connection, uid: str) -> list[dict]:
    rows = conn.execute(
        "SELECT kind, ref, added_event FROM bot_item_links WHERE item_uid = ? ORDER BY added_event, ref",
        (uid,),
    )
    return [dict(row) for row in rows]


def get_events(conn: sqlite3.Connection, uid: str, after: int = 0, limit: int | None = None) -> list[dict]:
    """The item's events after `after`, oldest first."""
    sql = "SELECT * FROM bot_item_events WHERE item_uid = ? AND id > ? ORDER BY id"
    params: list[Any] = [uid, after]
    if limit is not None:
        sql += " LIMIT ?"
        params.append(limit)
    return [_event_of(row) for row in conn.execute(sql, params)]


def _reload(conn: sqlite3.Connection, item: dict) -> None:
    row = conn.execute("SELECT * FROM bot_items WHERE uid = ?", (item["uid"],)).fetchone()
    item.clear()
    item.update(_item_of(row))


# --- Words, limits and links ----------------------------------------------------------------------


def event_ref(event_id: int) -> str:
    """`e41`: how an event is named to people and agents."""
    return f"e{event_id}"


def parse_event_id(value: Any) -> int | None:
    """`e41` or `41`; None for anything else."""
    match = _EVENT_ID.match(value.strip()) if isinstance(value, str) else None
    return int(match.group(1)) if match else None


def check_length(field: str, value: str | None) -> None:
    """Longer text is refused, never cut: the details belong in a file the item links."""
    limit = LIMITS[field]
    if value is not None and len(value) > limit:
        raise BotError(
            "invalid_argument", T.FIELD_TOO_LONG.format(field=field, n=len(value), limit=limit)
        )


def parse_status(value: str, *, add: bool = False) -> str:
    """The stored status for a `--status` word (`in-progress` and `in_progress` both mean `working`)."""
    status = _STATUS_WORDS.get(value.strip())
    if status is None:
        raise BotError("invalid_argument", T.STATUS_FLAG)
    if add and status not in _ADD_STATUSES:
        raise BotError("invalid_argument", T.ADD_STATUS_FLAG)
    return status


def canonical_link(value: str) -> tuple[str, str]:
    """`(kind, ref)` in the one form of each thing: `dispatch:<id>`, `automation:<id>`,
    `pr:<owner/repo#n>` (a GitHub PR URL is that PR), a URL, or a file (the `file:` prefix is accepted)."""
    text = value.strip()
    scheme, _, body = text.partition(":")
    if scheme == "dispatch" and body:
        return ("dispatch", body)
    if scheme == "automation" and body:
        return ("automation", body)
    if scheme == "pr":
        if not _PR_REF.match(body.strip()):
            raise BotError("invalid_argument", T.LINK_PR_INVALID.format(value=text))
        return ("pr", body.strip())
    if re.match(r"^https?://", text, re.IGNORECASE):
        pr = _PR_URL.match(text)
        return ("pr", f"{pr.group(1)}#{pr.group(2)}") if pr else ("url", text)
    if not text:
        raise BotError("invalid_argument", T.LINK_EMPTY)
    return ("file", body if scheme == "file" and body else text)


def link_words(link: tuple[str, str]) -> str:
    return f"{link[0]}:{link[1]}"


def _unique_links(links) -> list[tuple[str, str]]:
    seen: dict[str, tuple[str, str]] = {}
    for kind, ref in links:
        seen.setdefault(f"{kind}:{ref}", (kind, ref))
    return list(seen.values())


def _check_link_room(held: int, adding: int) -> None:
    if held + adding > LINKS_MAX:
        raise BotError("invalid_argument", T.LINKS_LIMIT)


def add_links(conn: sqlite3.Connection, item: dict, refs, event_id: int) -> list[str]:
    """Adds the links the item does not hold yet, each once, within the 1000 bound.
    Gives back the `kind:ref` of the ones that were new."""
    held = {link_words((link["kind"], link["ref"])) for link in get_links(conn, item["uid"])}
    fresh = [link for link in _unique_links(refs) if link_words(link) not in held]
    _check_link_room(len(held), len(fresh))
    for kind, ref in fresh:
        conn.execute(
            "INSERT INTO bot_item_links (item_uid, kind, ref, added_event) VALUES (?, ?, ?, ?)",
            (item["uid"], kind, ref, event_id),
        )
    return [link_words(link) for link in fresh]


# --- Automations an item links ---------------------------------------------------------------------
# Only `name`, `enabled` and `on_rules` are read, straight from the table: the items do not depend on
# the package of the automations.


def automation_facts(automation_id: str, name: str | None, on_rules: Any = None) -> dict:
    """What an event keeps of an automation, to say it after the automation is gone:
    `{id, name}` and `on` when `--on` starts it."""
    facts: dict = {"id": automation_id, "name": name}
    if on_rules:
        facts["on"] = on_rules
    return facts


def _stored_rules(raw: str | None) -> Any:
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


def _linked_facts(conn: sqlite3.Connection, refs: list[str]) -> list[dict]:
    facts = []
    for ref in refs:
        row = conn.execute("SELECT name, on_rules FROM automations WHERE id = ?", (ref,)).fetchone()
        facts.append(
            automation_facts(ref, row["name"], _stored_rules(row["on_rules"])) if row
            else automation_facts(ref, None)
        )
    return facts


def automations_read(conn: sqlite3.Connection, refs: list[str]) -> dict[str, dict]:
    """`{id: {"name", "enabled"}}` of the automations that still exist, in one query."""
    found: dict[str, dict] = {}
    for start in range(0, len(refs), 500):
        batch = refs[start:start + 500]
        rows = conn.execute(
            f"SELECT id, name, enabled FROM automations WHERE id IN ({','.join('?' * len(batch))})", batch
        ).fetchall()
        found.update({row["id"]: {"name": row["name"], "enabled": bool(row["enabled"])} for row in rows})
    return found


_ENDING_KINDS = {"event", "deadline", "expired", "cancelled"}


def wait_ended_words(data: dict) -> str | None:
    """How Activity words the end of a wait (`wait_ended` data), or None when the event keeps no
    readable ending. The name is the one the event kept."""
    ending = data.get("ending")
    if not isinstance(ending, dict) or ending.get("kind") not in _ENDING_KINDS:
        return None
    name = data.get("name") if isinstance(data.get("name"), str) and data["name"] else T.LINK_AUTOMATION_UNNAMED
    kind = ending["kind"]
    if kind == "event":
        trigger = ending.get("event")
        if isinstance(trigger, dict) and trigger.get("source") and trigger.get("event"):
            words = T.WAIT_WOKE_ON.format(name=name, event=f"{trigger['source']}.{trigger['event']}")
        else:
            words = T.WAIT_WOKE.format(name=name)
    else:
        words = {
            "deadline": T.WAIT_WOKE_AT_DEADLINE, "expired": T.WAIT_EXPIRED, "cancelled": T.WAIT_CANCELLED,
        }[kind].format(name=name)
    chat_id = data.get("chatId")
    return words + (T.WAIT_ENDED_CHAT.format(chat_id=chat_id) if isinstance(chat_id, str) and chat_id else "")


def record_wait_ended(
    conn: sqlite3.Connection,
    automation: dict,
    *,
    ending: dict,
    chat_id: str | None,
    run_id: str | None,
    now: int,
) -> list[int]:
    """The wait of `automation` is over (`ending` is `{kind: event|deadline|expired|cancelled, at}`): one
    `wait_ended` event, by the Maestro, in each item, open or closed, that links it. It owes no mail (the
    run, if there was one, went to the chat) and leaves the status alone. An item that already says this
    wait ended is left as it is: it ends once. Gives back the ids of the events written."""
    ref = automation["id"]
    rows = conn.execute(
        "SELECT i.uid FROM bot_items i WHERE EXISTS ("
        " SELECT 1 FROM bot_item_links l WHERE l.item_uid = i.uid AND l.kind = 'automation' AND l.ref = ?)"
        " AND NOT EXISTS ("
        " SELECT 1 FROM bot_item_events e WHERE e.item_uid = i.uid AND e.kind = 'wait_ended'"
        " AND json_extract(e.data, '$.id') = ?)"
        " ORDER BY i.number",
        (ref, ref),
    ).fetchall()
    data = {**automation_facts(ref, automation.get("name"), automation.get("on_rules")), "ending": ending}
    if chat_id:
        data["chatId"] = chat_id
    if run_id:
        data["runId"] = run_id
    ids = []
    for row in rows:
        item = get_item(conn, row["uid"])
        assert item is not None
        event = append_event(
            conn, item, "wait_ended", {"kind": "maestro", "why": "wait"}, dict(data),
            action=None, mail=False, now=now,
        )
        ids.append(event["id"])
    return ids


# --- Events ---------------------------------------------------------------------------------------


def append_event(
    conn: sqlite3.Connection,
    item: dict,
    kind: str,
    actor: Actor,
    data: dict,
    *,
    action: int | None,
    mail: bool,
    now: int,
) -> dict:
    """Writes one event and counts it on the item: `version` + 1, `last_event_id`, `last_activity_at`,
    `updated_at`, and `others_last_event_id` unless the person wrote it.

    `action` is the id of the first event of the same write (None: this one opens a write, and is
    its own action). `mail` owes the item's chat a mail until the host has stored it.

    A `linked` event that links automations also keeps their facts (`automations: [{id, name, on?}]`)."""
    if kind == "linked" and isinstance(data.get("links"), list) and "automations" not in data:
        refs = [link[len("automation:"):] for link in data["links"] if link.startswith("automation:")]
        if refs:
            data = {**data, "automations": _linked_facts(conn, refs)}
    cursor = conn.execute(
        "INSERT INTO bot_item_events (item_uid, kind, actor, data, mail, action, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            item["uid"], kind, json.dumps(actor, ensure_ascii=False),
            json.dumps(data, ensure_ascii=False), "owed" if mail else None, action or 0, now,
        ),
    )
    event_id = cursor.lastrowid
    if action is None:
        action = event_id
        conn.execute("UPDATE bot_item_events SET action = ? WHERE id = ?", (event_id, event_id))
    conn.execute(
        "UPDATE bot_items SET version = version + 1, last_event_id = ?, last_activity_at = ?,"
        " updated_at = ?, others_last_event_id = CASE WHEN ? THEN ? ELSE others_last_event_id END"
        " WHERE uid = ?",
        (event_id, now, now, int(actor.get("kind") != "owner"), event_id, item["uid"]),
    )
    _reload(conn, item)
    return {
        "id": event_id, "item_uid": item["uid"], "kind": kind, "actor": actor, "data": data,
        "mail": "owed" if mail else None, "action": action, "created_at": now,
    }


def end_snooze(
    conn: sqlite3.Connection, item: dict, actor: Actor, now: int, *, action: int | None = None
) -> list[dict]:
    """Brings the item back from the owner's snooze. One still running says in Activity that it
    ended early (`unsnoozed{early: true}`); one already over leaves no event."""
    until = item["snoozed_until"]
    if until is None:
        return []
    conn.execute("UPDATE bot_items SET snoozed_until = NULL WHERE uid = ?", (item["uid"],))
    item["snoozed_until"] = None
    if until <= now:
        return []
    return [append_event(conn, item, "unsnoozed", actor, {"early": True}, action=action, mail=False, now=now)]


def new_item(
    conn: sqlite3.Connection,
    *,
    owner_bot_id: str,
    chat_id: str,
    source: dict,
    title: str,
    status: str,
    description: str | None = None,
    done_means: str | None = None,
    links=(),
    made_by: dict | None = None,
    actor: Actor,
    now: int,
    uid: str | None = None,
) -> tuple[dict, list[dict]]:
    """Makes an item: the next number (`MAX + 1`, never reused) and its `made` event."""
    if status not in _ADD_STATUSES:
        raise BotError("invalid_argument", T.ADD_STATUS_FLAG)
    check_length("title", title)
    check_length("description", description)
    check_length("doneMeans", done_means)
    unique = _unique_links(links)
    _check_link_room(0, len(unique))
    uid = uid or str(uuid.uuid4())
    number = conn.execute("SELECT COALESCE(MAX(number), 0) + 1 FROM bot_items").fetchone()[0]
    conn.execute(
        "INSERT INTO bot_items (uid, number, owner_bot_id, chat_id, source, made_by, title, description,"
        " done_means, status, version, last_event_id, last_activity_at, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?, ?)",
        (
            uid, number, owner_bot_id, chat_id, json.dumps(source, ensure_ascii=False),
            json.dumps(made_by, ensure_ascii=False) if made_by else None, title, description, done_means, status,
            now, now, now,
        ),
    )
    item = get_item(conn, uid)
    assert item is not None
    data: dict = {"title": title, "status": status}
    if description is not None:
        data["description"] = description
    if done_means is not None:
        data["doneMeans"] = done_means
    if unique:
        data["links"] = [link_words(link) for link in unique]
    event = append_event(conn, item, "made", actor, data, action=None, mail=False, now=now)
    add_links(conn, item, unique, event["id"])
    return item, [event]


def write_status(
    conn: sqlite3.Connection,
    item: dict,
    to: str,
    *,
    actor: Actor,
    note: str | None,
    action: int | None,
    mail: bool,
    now: int,
    cause: str | None = None,
    question_event: int | None = None,
) -> list[dict]:
    """Moves the item to `to` and writes the `status` event, with the column effects of RB C.2.3:

    - `question_event` is kept only while the item is Needs you, `close_note` and `closed_at` only
      while it is closed (the note is the close note), and `wait_event` goes with every move (a move
      to Waiting names its own event again);
    - a new question or a close brings a snoozed item back now: a snooze still running gets an
      `unsnoozed{early: true}` first. A move to In progress, Planned or Waiting keeps the snooze.

    Gives back the events in the order they were written."""
    events: list[dict] = []
    closed = to in CLOSED_STATUSES
    if closed or to == "needs_you":
        events = end_snooze(conn, item, actor, now, action=action)
        if events and action is None:
            action = events[0]["id"]
    data: dict = {"from": item["status"], "to": to}
    if note:
        data["note"] = note
    if cause:
        data["cause"] = cause
    conn.execute(
        "UPDATE bot_items SET status = ?, question_event = ?, close_note = ?, closed_at = ?,"
        " wait_event = NULL WHERE uid = ?",
        (
            to,
            question_event if to == "needs_you" else None,
            (note or None) if closed else None,
            now if closed else None,
            item["uid"],
        ),
    )
    event = append_event(conn, item, "status", actor, data, action=action, mail=mail, now=now)
    if to == "waiting":
        conn.execute("UPDATE bot_items SET wait_event = ? WHERE uid = ?", (event["id"], item["uid"]))
        _reload(conn, item)
    return [*events, event]


# --- The ask ---------------------------------------------------------------------------------------


def _bad(message: str) -> BotError:
    return BotError("invalid_argument", message)


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def parse_ask(raw: Any) -> dict:
    """An ask as a Needs you comment carries it (RB C.1.7): `{context?, questions: 1..5 of
    {prompt, options: 0..8 of {label, detail?}, recommended?, multi?}}`, trimmed and checked."""
    if not isinstance(raw, dict) or not isinstance(raw.get("questions"), list):
        raise _bad(T.ASK_DECISION_PROMPT)
    context = _text(raw.get("context"))
    check_length("context", context)
    questions = []
    for item in raw["questions"]:
        questions.append(_parse_question(item if isinstance(item, dict) else {}))
    if not questions:
        raise _bad(T.ASK_DECISION_PROMPT)
    if len(questions) > ASK_QUESTIONS_MAX:
        raise _bad(T.ASK_TOO_MANY)
    if len({question["prompt"] for question in questions}) != len(questions):
        raise _bad(T.ASK_EACH_PROMPT)
    return {"context": context, "questions": questions} if context else {"questions": questions}


def _parse_question(raw: dict) -> dict:
    prompt = _text(raw.get("prompt"))
    if not prompt:
        raise _bad(T.ASK_DECISION_PROMPT)
    check_length("prompt", prompt)
    raw_options = raw.get("options") if isinstance(raw.get("options"), list) else []
    options = []
    for option in raw_options:
        option = option if isinstance(option, dict) else {}
        label = _text(option.get("label"))
        if not label:
            raise _bad(T.ASK_OPTION_LABEL)
        check_length("label", label)
        detail = _text(option.get("detail"))
        check_length("detail", detail)
        options.append({"label": label, **({"detail": detail} if detail else {})})
    if len(options) > ASK_OPTIONS_MAX:
        raise _bad(T.ASK_TOO_MANY_OPTIONS)
    question: dict = {"prompt": prompt, "options": options}
    recommended = raw.get("recommended")
    if recommended is not None:
        if not isinstance(recommended, int) or isinstance(recommended, bool) or not 0 <= recommended < len(options):
            raise _bad(T.ASK_RECOMMENDED)
        question["recommended"] = recommended
    if len({option["label"] for option in options}) != len(options):
        raise _bad(T.ASK_EACH_OPTION_LABEL)
    if raw.get("multi") is True:
        question["multi"] = True
    return question


def ask_text(ask: dict) -> str:
    """The ask as plain words, the `text` of its comment: the context, then each decision (numbered
    only when there are several) with its options, `(recomendada)` on the recommended one."""
    questions = ask["questions"]
    blocks = []
    for index, question in enumerate(questions):
        head = f"{index + 1}. {question['prompt']}" if len(questions) > 1 else question["prompt"]
        lines = [head]
        for at, option in enumerate(question["options"]):
            mark = T.ASK_RECOMMENDED_MARK if question.get("recommended") == at else ""
            detail = f": {option['detail']}" if option.get("detail") else ""
            lines.append(f"   - {option['label']}{mark}{detail}")
        blocks.append("\n".join(lines))
    context = (ask.get("context") or "").strip()
    return "\n\n".join(part for part in [context, *blocks] if part)


def _ask_of(data: dict) -> dict | None:
    if not isinstance(data.get("ask"), dict):
        return None
    try:
        return parse_ask(data["ask"])
    except BotError:
        return None


def question_line(prompt: str) -> str:
    """A question's first line with words, as plain words: how an answer line names it."""
    for line in prompt.split("\n"):
        plain = re.sub(r"^(#{1,6}|>|[-*+]|\d+[.)])\s+", "", line.strip())
        plain = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", plain)
        plain = re.sub(r"(\*\*|__)(.+?)\1", r"\2", plain)
        plain = re.sub(r"`([^`]*)`", r"\1", plain).strip()
        if plain:
            return plain
    return ""


def _is_close(event: dict) -> bool:
    return event["kind"] == "status" and event["data"].get("to") in CLOSED_STATUSES


def _ends_asks(event: dict) -> bool:
    """A move no answer made, to anything but Needs you (a close, or the person's or the agent's
    own move), ends the wait; an answer's move does not, so the ask keeps its other open lines."""
    return _is_close(event) or (
        event["kind"] == "status"
        and event["data"].get("to") != "needs_you"
        and event["data"].get("cause") != "answer"
    )


def _named_answers(ask: dict, text: str) -> list[str | None]:
    """Per decision, the words of the line of `text` that starts with "<question> →" (None: none)."""
    heads = [f"{question_line(question['prompt'])} →" for question in ask["questions"]]
    named: list[str | None] = [None] * len(heads)
    taken = [False] * len(heads)
    for raw in text.split("\n"):
        line = raw.strip()
        best = -1
        for index, head in enumerate(heads):
            if line.startswith(head) and (best == -1 or len(head) > len(heads[best])):
                best = index
        if best != -1 and not taken[best]:
            taken[best] = True
            named[best] = line[len(heads[best]):].strip() or None
    return named


def _is_quick_reply(ask: dict, index: int, text: str) -> bool:
    """Whether `text` is what a quick reply of decision `index` posts: its label, or with several
    decisions "<question> → <label>"."""
    question = ask["questions"][index]
    head = f"{question_line(question['prompt'])} → "
    for option in question["options"]:
        if text == (option["label"] if len(ask["questions"]) == 1 else head + option["label"]):
            return True
    return False


def open_ask(events: list[dict]) -> dict | None:
    """The latest ask that still waits on the person, worked out from the item's events (oldest first).

    - only the latest ask waits: a new one replaces the open lines of the one before;
    - a move that no answer made, to anything but Needs you, or a close, ends it;
    - a person's comment answers lines: a quick reply the line it names, "<question> → <words>" lines
      the lines they name, any other non-`plain` comment the first line still open; one that names
      another event (`answers`) answers none;
    - an answer with `skipped` closes the lines left open.

    Gives `{event_id, ask, answers, open}` (`answers`: per decision, the id of the comment that
    answered it or None; `open`: the decisions still without one), or None when nothing waits."""
    open_: dict | None = None
    asked: set[str] = set()
    for event in events:
        if _ends_asks(event):
            open_ = None
            continue
        if event["kind"] == "status" and event["data"].get("cause") == "answer":
            if open_ and None not in open_["answers"]:
                open_ = None
            continue
        if event["kind"] != "commented":
            continue
        if event["actor"].get("kind") != "owner":
            ask = _ask_of(event["data"])
            if ask:
                open_ = {
                    "event_id": event["id"], "ask": ask,
                    "answers": [None] * len(ask["questions"]), "by_order": [False] * len(ask["questions"]),
                }
                asked.update(f"{question_line(q['prompt'])} →" for q in ask["questions"])
            continue
        if open_ is None:
            continue
        lines, guessed = _answered_lines(open_, event, asked)
        for line in lines:
            taken = open_["answers"][line]
            if taken is not None and not open_["by_order"][line]:
                continue
            open_["answers"][line] = event["id"]
            open_["by_order"][line] = guessed
        skipped = event["data"].get("skipped")
        if parse_event_id(event["data"].get("answers")) == open_["event_id"] and isinstance(skipped, list) and skipped:
            open_ = None
    if open_ is None or None not in open_["answers"]:
        return None
    return {
        "event_id": open_["event_id"], "ask": open_["ask"], "answers": open_["answers"],
        "open": [index for index, answer in enumerate(open_["answers"]) if answer is None],
    }


def _answered_lines(open_: dict, reply: dict, asked: set[str]) -> tuple[list[int], bool]:
    """The open ask's lines a person's comment answers, and whether it took one only by order."""
    data = reply["data"]
    ask, answers, by_order = open_["ask"], open_["answers"], open_["by_order"]
    count = len(ask["questions"])
    if "answers" in data and parse_event_id(data["answers"]) != open_["event_id"]:
        return [], False
    recorded = data.get("decisions")
    if "answers" in data and isinstance(recorded, list):
        return [i for i in range(count) if i < len(recorded) and isinstance(recorded[i], dict)], False
    if data.get("plain") is True:
        return [], False
    text = data["text"].strip() if isinstance(data.get("text"), str) else ""

    def is_open(index: int) -> bool:
        return answers[index] is None or by_order[index]

    picked = next((i for i in range(count) if is_open(i) and _is_quick_reply(ask, i, text)), None)
    if picked is not None:
        return [picked], False
    named = _named_answers(ask, text)
    open_named = [i for i, words in enumerate(named) if words is not None and is_open(i)]
    if open_named:
        return open_named, False
    # Named lines answered meanwhile, or answers held for an earlier ask: never taken by order.
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    if any(words is not None for words in named) or (
        lines and all(any(line.startswith(head) for head in asked) for line in lines)
    ):
        return [], False
    nxt = next((i for i, answer in enumerate(answers) if answer is None), None)
    return ([nxt], True) if nxt is not None else ([], False)
