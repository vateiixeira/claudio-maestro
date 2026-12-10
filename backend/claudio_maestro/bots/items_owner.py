"""The person's writes on the bots' items: status moves, comments (which answer a pending ask),
snoozes and the seen cursor of the Items tab.

Every event the person writes owes the item's chat a mail (`mail='owed'`), except a snooze and an
unsnooze, which mail nobody. A comment or a status move brings a snoozed item back. Like the rest of
the store, each function leaves the transaction to the caller (`db.transaction`).

Ported from the Orca's `bot-items-owner.ts` (reference C.2.4). Left out: the skills a comment can
carry (an Orca connector note). The images arrive already stored (`{path, name, bytes}`), so this
module only puts them in the event.
"""

import json
import sqlite3

from claudio_maestro.bots import items_store as store
from claudio_maestro.bots import items_texts as T
from claudio_maestro.bots.errors import BotError
from claudio_maestro.bots.items_store import WriteResult

STATUS_COUNT_MAX = 200
SNOOZE_MAX_MS = 366 * 86_400_000


def _owner() -> dict:
    return {"kind": "owner"}


def _wait_note(note: str | None) -> str:
    """What a Waiting item waits on: one line of up to 200 characters."""
    text = (note or "").strip()
    if not text:
        raise BotError("invalid_argument", T.WAIT_NOTE_NEEDED)
    if len(text) > store.WAIT_LIMIT or "\n" in text or "\r" in text:
        raise BotError("invalid_argument", T.WAIT_NOTE_LINE)
    return text


def _wait_text_of(conn: sqlite3.Connection, item: dict) -> str | None:
    """What a Waiting item waits on, as its `wait_event` says; None for any other item."""
    if item["status"] != "waiting" or item["wait_event"] is None:
        return None
    row = conn.execute("SELECT data FROM bot_item_events WHERE id = ?", (item["wait_event"],)).fetchone()
    if row is None:
        return None
    note = json.loads(row["data"]).get("note")
    return note if isinstance(note, str) else None


# --- Status ---------------------------------------------------------------------------------------


def owner_status(
    conn: sqlite3.Connection,
    numbers: list[int],
    to: str,
    *,
    note: str | None,
    reason: str | None,
    comment: str | None,
    now: int,
) -> list[WriteResult]:
    """Moves 1 to 200 items to `to`, from any status (a closed one is reopened), each with its own events.

    `note` is what a Waiting item waits on (required for Waiting); `reason` is the close note of Done and
    Canceled; `comment` is written first, as the person's comment (to Needs you, it is the question event).
    The same status writes only the comment, if there is one."""
    status = to if to in store.STATUSES else store.parse_status(to)
    unique = list(dict.fromkeys(numbers))
    if not 1 <= len(unique) <= STATUS_COUNT_MAX:
        raise BotError("invalid_argument", T.OWNER_STATUS_COUNT)
    store.check_length("note", reason)
    store.check_length("text", comment)
    wait = _wait_note(note) if status == "waiting" else None
    return [_status_one(conn, store.resolve(conn, number), status, wait, reason, comment, now) for number in unique]


def _status_one(
    conn: sqlite3.Connection, item: dict, to: str, wait: str | None, reason: str | None,
    comment: str | None, now: int,
) -> WriteResult:
    actor = _owner()
    events: list[dict] = []
    written = None
    if comment and comment.strip():
        written = store.append_event(
            conn, item, "commented", actor, {"text": comment}, action=None, mail=True, now=now
        )
        events.append(written)
    action = written["id"] if written else None
    if item["status"] == to and (wait is None or wait == _wait_text_of(conn, item)):
        if written:
            events += store.end_snooze(conn, item, actor, now, action=action)
        return WriteResult(item, events, unchanged=not events)
    ended = store.end_snooze(conn, item, actor, now, action=action)
    events += ended
    if action is None and ended:
        action = ended[0]["id"]
    closing = to in store.CLOSED_STATUSES
    close_note = reason if closing and reason and reason.strip() else None
    events += store.write_status(
        conn, item, to, actor=actor, note=wait if to == "waiting" else close_note, action=action,
        mail=True, now=now, question_event=written["id"] if written else None,
    )
    return WriteResult(item, events)


# --- Comments and answers -------------------------------------------------------------------------


def owner_comment(
    conn: sqlite3.Connection,
    number: int,
    *,
    text: str,
    images: list[dict],
    plain: bool,
    answers: str | None,
    skipped: list[str],
    request_id: str | None,
    now: int,
) -> WriteResult:
    """A comment of the person, on an item in any status.

    - empty text is refused unless there are images; the text is never cut;
    - the same `request_id` again gives back the comment it already made;
    - while the bot asks (Needs you on its question, or an ask with lines still open), a comment not
      sent as `plain` is the answer: it names the question it answers and moves a Needs you item to
      In progress with `cause: "answer"`. `plain` is a comment of its own that answers nothing;
    - `answers` is the question event the person saw (`e41`): refused (nothing written) when the item
      closed, nothing asks any more, or the bot asked something newer;
    - `skipped` (question lines) closes the lines the answer leaves open, and counts only on an answer
      that names its ask;
    - in any other status it only writes the comment."""
    if answers is not None and not isinstance(answers, str):
        raise BotError("invalid_argument", T.OWNER_ANSWERS_NOT_TEXT)
    store.check_length("text", text)
    if not text.strip() and not images:
        raise BotError("invalid_argument", T.OWNER_COMMENT_EMPTY)
    item = store.resolve(conn, number)
    events = store.get_events(conn, item["uid"])
    if request_id is not None:
        made = next(
            (e for e in events if e["kind"] == "commented" and e["data"].get("requestId") == request_id), None
        )
        if made is not None:
            return WriteResult(item, [made], unchanged=True)
    by_id = {event["id"]: event for event in events}
    is_open = item["status"] in store.OPEN_STATUSES
    # The bot's question: the owner's own Needs you note is no question to answer.
    question = by_id.get(item["question_event"]) if item["status"] == "needs_you" else None
    if question is not None and question["actor"].get("kind") != "bot":
        question = None
    waiting = store.open_ask(events) if is_open else None
    waiting_id = waiting["event_id"] if waiting else None
    question_id = question["id"] if question else None
    asking = question_id is not None or waiting_id is not None
    named = store.parse_event_id(answers) if answers is not None else None
    if answers is not None:
        if not is_open:
            raise BotError("item_closed", T.OWNER_ITEM_CLOSED.format(n=item["number"]))
        if not asking:
            raise BotError("item_changed", T.OWNER_NO_LONGER_WAITING.format(n=item["number"]))
        if named is None or named not in (question_id, waiting_id):
            raise BotError("item_changed", T.OWNER_NEW_QUESTION.format(n=item["number"]))
    answering_id = None
    if asking and not plain:
        answering_id = named if named is not None else (waiting_id if waiting_id is not None else question_id)
    answering = by_id.get(answering_id) if answering_id is not None else None
    ref = store.event_ref(answering_id) if answering_id is not None else None
    data: dict = {"text": text}
    if images:
        data["images"] = images
    if request_id is not None:
        data["requestId"] = request_id
    if ref is not None:
        data["answers"] = ref
    if plain:
        data["plain"] = True
    asked_in = answering["data"].get("askedInConversation") if answering else None
    if isinstance(asked_in, str):
        data["askedInConversation"] = asked_in
    if answering is not None and named is not None and skipped:
        closed_lines = _skipped_lines(events, data, answering_id, skipped)
        if closed_lines:
            data["skipped"] = closed_lines

    actor = _owner()
    was_needs_you = item["status"] == "needs_you"
    comment = store.append_event(conn, item, "commented", actor, data, action=None, mail=True, now=now)
    written = [comment]
    written += store.end_snooze(conn, item, actor, now, action=comment["id"])
    # A reply hands the item back to the bot, unless it is a plain note under the bot's own question.
    if was_needs_you and not (question is not None and plain):
        written += store.write_status(
            conn, item, "working", actor=actor, note=None, action=comment["id"], mail=True, now=now,
            cause="answer" if ref is not None else None,
        )
    return WriteResult(item, written)


def _skipped_lines(events: list[dict], data: dict, ask_id: int, skipped: list[str]) -> list[str]:
    """The question lines of `skipped` the answer leaves open, once it lands: a line any comment
    answered (this one included) is never skipped, and a delayed answer never closes a newer ask."""
    candidate = {
        "id": max((event["id"] for event in events), default=0) + 1,
        "kind": "commented",
        "actor": _owner(),
        "data": {key: value for key, value in data.items() if key != "skipped"},
    }
    still = store.open_ask([*events, candidate])
    if still is None or still["event_id"] != ask_id:
        return []
    open_lines = {
        store.question_line(still["ask"]["questions"][index]["prompt"]) for index in still["open"]
    }
    return [line for line in dict.fromkeys(skipped) if line in open_lines]


# --- Snooze ---------------------------------------------------------------------------------------


def owner_snooze(
    conn: sqlite3.Connection, number: int, *, until: int | None, seen_event: int, now: int
) -> WriteResult:
    """Snoozes an open item until `until` (ms epoch, within the next 366 days), or brings it back
    (`until=None`). The bot reads it; nobody is mailed.

    Refused when someone but the person moved the item (a `status` event) after `seen_event`, the
    newest event the person's view showed, so a new question is never hidden unseen."""
    if until is not None and (until <= now or until > now + SNOOZE_MAX_MS):
        raise BotError("invalid_argument", T.OWNER_SNOOZE_RANGE)
    item = store.resolve(conn, number)
    if item["status"] not in store.OPEN_STATUSES:
        raise BotError("item_closed", T.OWNER_ITEM_CLOSED.format(n=item["number"]))
    if until is not None and _moved_by_someone_else(conn, item["uid"], seen_event):
        raise BotError("item_changed", T.OWNER_SNOOZE_CHANGED.format(n=item["number"]))
    if until is None and (item["snoozed_until"] is None or item["snoozed_until"] <= now):
        return WriteResult(item, [], unchanged=True)
    conn.execute("UPDATE bot_items SET snoozed_until = ? WHERE uid = ?", (until, item["uid"]))
    if until is None:
        event = store.append_event(conn, item, "unsnoozed", _owner(), {}, action=None, mail=False, now=now)
    else:
        event = store.append_event(conn, item, "snoozed", _owner(), {"until": until}, action=None, mail=False, now=now)
    return WriteResult(item, [event])


def _moved_by_someone_else(conn: sqlite3.Connection, uid: str, after_event: int) -> bool:
    """A status change by anyone but the person after the event their view showed: a new question,
    a close or a move. Comments, edits and links neither wake a snooze nor refuse one."""
    row = conn.execute(
        "SELECT 1 FROM bot_item_events WHERE item_uid = ? AND id > ? AND kind = 'status'"
        " AND json_extract(actor, '$.kind') != 'owner' LIMIT 1",
        (uid, after_event),
    ).fetchone()
    return row is not None


# --- The seen cursor ------------------------------------------------------------------------------


def owner_opened(conn: sqlite3.Connection, bot_id: str, cursor: int) -> None:
    """The Items tab of a bot opened: what the person has seen advances to `cursor`, never back."""
    conn.execute("UPDATE bots SET items_seen = MAX(items_seen, ?) WHERE id = ?", (cursor, bot_id))
