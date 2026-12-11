"""The mail of the items: what one write changed on a chat's items, when that chat did not make it.

Every change to an item that the item's own chat did not make (the person, another chat of the
bot, another agent) owes that chat one orchestration message from the reserved sender
`maestro:items`. The events carry the debt (`bot_item_events.mail = 'owed'`) from the moment they
are written, so a restart between the event and the message loses nothing: the next `send_owed`
writes the message under an id derived from the first event (`msg_item_e<n>`), once, and marks the
events `sent`. A message that exists already only marks them.

The mail goes to the chat that owns the item while that chat still takes mail, else to the bot's
Home Chat (`chats.mail_session`). When every change of a mail comes from another chat of the same
bot (the echo of its own sibling), nothing is written and nobody is woken: the events are only
marked, and the note on the chat is the job of the one who runs the write (`BotService`).

Ported from the Orca's `bot-items-mail-text.ts` and `bots-items-mail.ts` (reference C.2.6).
"""

import base64
import logging
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple

from claudio_maestro.bots import chats, store, texts
from claudio_maestro.bots import items_store as istore
from claudio_maestro.bots import items_texts as T
from claudio_maestro.bots.errors import BotError
from claudio_maestro.orchestration.addressing import ensure_unbound_run, session_address
from claudio_maestro.orchestration.delivery import queue_cards
from claudio_maestro.orchestration.store.messages import insert_message
from claudio_maestro.orchestration.store.savepoint import savepoint
from claudio_maestro.security import is_within

logger = logging.getLogger(__name__)

PAGE = 50                      # `action`s read at a time
MESSAGE_PREFIX = "msg_item_"   # + the id of the first event: `msg_item_e41`
NOTE_LIMIT = 400               # the note of a status change in the mail
PATH_LIMIT = 4096
FILES_DIR = ("bot-items", "files")  # under the data directory: where the comments' images live

CLOSED = istore.CLOSED_STATUSES


@dataclass
class Change:
    """One event and the item it changed (the item as it is now)."""

    event: dict
    item: dict


@dataclass
class Mail:
    """The changes of one `action` on the items of one chat: one message."""

    action: int
    chat_id: str
    owner_bot_id: str
    changes: list[Change] = field(default_factory=list)

    @property
    def first_event(self) -> int:
        return min(change.event["id"] for change in self.changes)

    @property
    def message_id(self) -> str:
        return f"{MESSAGE_PREFIX}{istore.event_ref(self.first_event)}"


def files_root(data_dir: Path) -> Path:
    """Where the comments' images are stored (the only place the mail reads image files from)."""
    return data_dir.joinpath(*FILES_DIR)


# --- What is owed ---------------------------------------------------------------------------------


def pending(conn: sqlite3.Connection, *, after: int = 0, limit: int = PAGE) -> list[Mail]:
    """The owed events grouped by (`action`, chat of the item), in order of `action`: the events of
    the first `limit` `action`s with something owed whose id is above `after` (a page; the next one
    starts at the last `action` of this one, `Mail.action`)."""
    actions = [
        row[0] for row in conn.execute(
            "SELECT DISTINCT action FROM bot_item_events WHERE mail = 'owed' AND action > ?"
            " ORDER BY action LIMIT ?",
            (after, limit),
        )
    ]
    if not actions:
        return []
    marks = ",".join("?" for _ in actions)
    rows = conn.execute(
        f"SELECT * FROM bot_item_events WHERE mail = 'owed' AND action IN ({marks}) ORDER BY id",
        actions,
    ).fetchall()
    items: dict[str, dict] = {}
    groups: dict[tuple[int, str], Mail] = {}
    for row in rows:
        event = istore._event_of(row)
        uid = event["item_uid"]
        if uid not in items:
            items[uid] = istore.get_item(conn, uid) or {}
        item = items[uid]
        if not item:
            continue
        key = (event["action"], item["chat_id"])
        mail = groups.get(key)
        if mail is None:
            mail = groups[key] = Mail(key[0], item["chat_id"], item["owner_bot_id"])
        mail.changes.append(Change(event, item))
    return sorted(groups.values(), key=lambda mail: (mail.action, mail.first_event))


def _mark_sent(conn: sqlite3.Connection, mail: Mail) -> None:
    marks = ",".join("?" for _ in mail.changes)
    conn.execute(
        f"UPDATE bot_item_events SET mail = 'sent' WHERE mail = 'owed' AND id IN ({marks})",
        [change.event["id"] for change in mail.changes],
    )


# --- The words ------------------------------------------------------------------------------------


def _status(name: Any) -> str:
    return name if name in T.STATUS_NAMES else "planned"


def _named(item: dict) -> str:
    return T.MAIL_NAMED_ONE.format(n=item["number"], title=texts.inline_untrusted(item["title"]))


def _is_answer(event: dict) -> bool:
    return event["kind"] == "commented" and isinstance(event["data"].get("answers"), str)


def _what(event: dict) -> str | None:
    """The words of one change, or None for an event that is not mailed (a snooze, the making)."""
    kind, data = event["kind"], event["data"]
    if kind == "commented":
        if _is_answer(event):
            question = istore.parse_event_id(data["answers"])
            return T.MAIL_WHAT["answered"].format(question=question if question is not None else data["answers"])
        return T.MAIL_WHAT["commented"]
    if kind == "status":
        before, after = _status(data.get("from")), _status(data.get("to"))
        if after == "done":
            words = T.MAIL_WHAT["done"]
        elif after == "canceled":
            words = T.MAIL_WHAT["canceled"]
        elif before in CLOSED:
            words = T.MAIL_WHAT["reopened"].format(Status=T.STATUS_NAMES[after])
        else:
            words = T.MAIL_WHAT["moved"].format(Status=T.STATUS_NAMES[after])
        note = data.get("note")
        if isinstance(note, str) and note:
            words += T.MAIL_WHAT_NOTE.format(note=texts.inline_untrusted(note, NOTE_LIMIT))
        return words
    if kind == "edited":
        return T.MAIL_WHAT["edited"]
    if kind == "linked":
        return T.MAIL_WHAT["linked"]
    if kind == "wait_ended":
        # Never owed a mail (the run, if there was one, went to the chat); worded as Activity words it.
        return istore.wait_ended_words(data)
    return None


def _lead(changes: list[Change]) -> Change:
    """The change whose author the mail names: the person, else another bot's chat, else any bot."""
    def person(c: Change) -> bool:
        return c.event["actor"].get("kind") == "owner"

    def other(c: Change) -> bool:
        actor = c.event["actor"]
        return actor.get("kind") == "bot" and actor.get("botId") != c.item["owner_bot_id"]

    def bot(c: Change) -> bool:
        return c.event["actor"].get("kind") == "bot"

    for test in (person, other, bot):
        found = next((c for c in changes if test(c)), None)
        if found is not None:
            return found
    return changes[0]


def _who(lead: Change) -> str | None:
    actor = lead.event["actor"]
    kind = actor.get("kind")
    if kind == "owner":
        return T.MAIL_WHO["owner"]
    if kind == "bot":
        return T.MAIL_WHO["other_chat" if actor.get("botId") == lead.item["owner_bot_id"] else "agent"]
    if kind == "maestro":
        return T.MAIL_WHO["maestro"]
    return None


def is_self_echo(mail: Mail) -> bool:
    """Every change comes from another chat of the bot that owns the item: it needs no mail."""
    return bool(mail.changes) and all(
        c.event["actor"].get("kind") == "bot" and c.event["actor"].get("botId") == mail.owner_bot_id
        for c in mail.changes
    )


def _skipped_note(skipped: Any) -> str:
    questions = [q for q in skipped if isinstance(q, str)] if isinstance(skipped, list) else []
    if not questions:
        return ""
    quoted = [texts.inline_untrusted(q).replace('"', '\\"') for q in questions]
    if len(quoted) == 1:
        return "\n  " + T.MAIL_SKIPPED_ONE.format(q=quoted[0])
    return "\n  " + T.MAIL_SKIPPED_MANY.format(list=", ".join(f'"{q}"' for q in quoted))


def _images_of(event: dict) -> list[dict]:
    images = event["data"].get("images")
    if not isinstance(images, list):
        return []
    return [i for i in images if isinstance(i, dict) and isinstance(i.get("path"), str) and i["path"]]


def _entries(paths: list[str], *, numbered_from: int | None = None) -> str:
    if numbered_from is None:
        return ", ".join(f'"{texts.inline_untrusted(path, PATH_LIMIT)}"' for path in paths)
    return ", ".join(
        T.MAIL_IMAGE_ENTRY.format(i=numbered_from + index, path=texts.inline_untrusted(path, PATH_LIMIT))
        for index, path in enumerate(paths)
    )


def _images_note(sorted_images: "Sorted", first_number: int) -> str:
    """The notes of one comment's images: the ones that go with the message, numbered from
    `first_number`; the ones that exist but go by their path only; and that some are gone."""
    notes = []
    if sorted_images.inline:
        paths = [image["path"] for image in sorted_images.inline]
        template = T.MAIL_IMAGES_ONE if len(paths) == 1 else T.MAIL_IMAGES_MANY
        notes.append(template.format(k=len(paths), list=_entries(paths, numbered_from=first_number)))
    if sorted_images.by_path:
        paths = [image["path"] for image in sorted_images.by_path]
        template = T.MAIL_IMAGES_PATH_ONE if len(paths) == 1 else T.MAIL_IMAGES_PATH_MANY
        notes.append(template.format(k=len(paths), list=_entries(paths)))
    if sorted_images.missing:
        notes.append(T.MAIL_IMAGES_MISSING)
    return "".join(f"\n  {note}" for note in notes)


def _said(event: dict, sorted_images: "Sorted", first_number: int) -> str:
    """The comment fenced, then the notes of what it skipped and of its images."""
    if event["kind"] != "commented":
        return ""
    text = event["data"].get("text")
    said = f":\n{texts.fence(text)}" if isinstance(text, str) and text.strip() else ""
    return said + _skipped_note(event["data"].get("skipped")) + _images_note(sorted_images, first_number)


def _next_phrases(lines: list[tuple[Change, str]]) -> list[str]:
    """The next steps that apply to what changed, in this order."""
    def comments(answers: bool) -> set[str]:
        return {
            c.item["uid"] for c, _ in lines
            if c.event["kind"] == "commented" and _is_answer(c.event) == answers
        }

    replied_on, answered_on = comments(False), comments(True)

    def moved_with(on: set[str], c: Change) -> bool:
        data = c.event["data"]
        return (
            c.event["actor"].get("kind") == "owner" and c.item["uid"] in on
            and c.event["kind"] == "status"
            and data.get("from") == "needs_you" and data.get("to") == "working"
        )

    replied = any(moved_with(replied_on, c) for c, _ in lines)
    tos = [
        _status(c.event["data"].get("to")) for c, _ in lines
        if c.event["kind"] == "status" and not (moved_with(replied_on, c) or moved_with(answered_on, c))
    ]
    answered = any(_is_answer(c.event) for c, _ in lines)
    phrases = [
        T.MAIL_NEXT_ANSWERED if answered else None,
        T.MAIL_NEXT_REPLIED if replied else None,
        T.MAIL_NEXT_CLOSED if any(to in CLOSED for to in tos) else None,
        T.MAIL_NEXT_WAITING if "waiting" in tos else None,
        T.MAIL_NEXT_MOVED if any(to not in CLOSED and to != "waiting" for to in tos) else None,
    ]
    return [phrase for phrase in phrases if phrase]


def compose(mail: Mail, *, root: Path | None = None) -> dict | None:
    """The message of a mail: `{subject, body, payload}`, or None when nothing in it is worth one.

    `payload` is `{botItems: [{uid, number, eventId, kind}], images?: [{media_type, data}]}`. The
    images are the ones of the comments that `root` (the folder of the comments' files) holds and
    that pass `sessions.validate_images`; every image, inline or not, is named with its path in the
    body."""
    if not mail.changes:
        return None
    who = _who(_lead(mail.changes))
    lines = [(change, what) for change in mail.changes if (what := _what(change.event)) is not None]
    if who is None or not lines:
        return None
    first = lines[0]
    uids = dict.fromkeys(change.item["uid"] for change, _ in lines)
    named = _named(first[0].item) if len(uids) == 1 else T.MAIL_NAMED_MANY.format(k=len(uids))
    if len(lines) == 1:
        what = first[1]
    else:
        what = T.MAIL_SUBJECT_UPDATED if len(uids) == 1 else T.MAIL_SUBJECT_CHANGED
    body = [T.MAIL_HEAD.format(who=who, named=named)]
    room = _Room(root)
    inline: list[dict] = []
    for change, words in lines:
        sorted_images = room.sort(_images_of(change.event)) if change.event["kind"] == "commented" else Sorted()
        said = _said(change.event, sorted_images, len(inline) + 1)
        inline += [image["data"] for image in sorted_images.inline]
        body.append(
            T.MAIL_LINE.format(
                n=change.item["number"], title=texts.inline_untrusted(change.item["title"]),
                what=words, event=change.event["id"],
            ) + said
        )
    next_phrases = _next_phrases(lines)
    body += ["", *([" ".join(next_phrases), ""] if next_phrases else []), T.MAIL_CLOSING.format(n="<n>")]
    payload: dict[str, Any] = {
        "botItems": [
            {
                "uid": change.item["uid"], "number": change.item["number"],
                "eventId": istore.event_ref(change.event["id"]), "kind": change.event["kind"],
            }
            for change in mail.changes
        ],
    }
    if inline:
        payload["images"] = inline
    return {
        "subject": T.MAIL_SUBJECT.format(who=who, what=what, named=named),
        "body": "\n".join(body),
        "payload": payload,
    }


def request_mail(item: dict) -> dict:
    """The handoff that carries an item made `--for` another bot: `{subject, body}`. The bot reads
    the item itself with `maestro bot item show <uid>`."""
    title = texts.inline_untrusted(item["title"], istore.LIMITS["title"])
    lines = [T.REQUEST_MAIL_BODY.format(title=title)]
    if item.get("done_means"):
        lines.append(T.REQUEST_MAIL_DONE_MEANS.format(
            done_means=texts.inline_untrusted(item["done_means"], istore.LIMITS["doneMeans"])
        ))
    lines.append(T.REQUEST_MAIL_NEXT.format(uid=item["uid"]))
    return {"subject": T.REQUEST_MAIL_SUBJECT.format(title=title), "body": "\n".join(lines)}


def maker_mail(maker: str, item: dict, data: dict) -> dict:
    """The status that carries a comment of the bot that made an item `--for` another bot: what it
    said (fenced), the paths of its images, and where to read the item. `{subject, body}`."""
    title = texts.inline_untrusted(item["title"])
    text = data.get("text")
    lines = [T.MAKER_MAIL_HEAD.format(maker=maker, n=item["number"], title=title)]
    said = texts.fence(text) if isinstance(text, str) and text.strip() else ""
    images = _images_of({"data": data})
    note = _images_note(Sorted(by_path=images), 1) if images else ""
    if said or note:
        lines.append(said + note)
    lines += ["", T.MAKER_MAIL_NEXT.format(n=item["number"])]
    return {
        "subject": T.MAKER_MAIL_SUBJECT.format(maker=maker, n=item["number"], title=title),
        "body": "\n".join(lines),
    }


# --- Images ---------------------------------------------------------------------------------------

_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)


def _media_type(head: bytes) -> str | None:
    for signature, media_type in _SIGNATURES:
        if head.startswith(signature):
            return media_type
    return "image/webp" if head[:4] == b"RIFF" and head[8:12] == b"WEBP" else None


@dataclass
class Sorted:
    """What became of the images of one comment: `inline` (each `{path, data: {media_type, data}}`),
    `by_path` (they exist, but the message cannot carry them) and `missing` (gone, or not in the
    folder of the comments' files)."""

    inline: list[dict] = field(default_factory=list)
    by_path: list[dict] = field(default_factory=list)
    missing: list[dict] = field(default_factory=list)


class _Room:
    """What a message takes of images: the count and the total size, over all its comments."""

    def __init__(self, root: Path | None) -> None:
        self.root = root
        self.count = 0
        self.total = 0

    def sort(self, images: list[dict]) -> Sorted:
        result = Sorted()
        for image in images:
            data = self._read(image["path"])
            if data is _MISSING:
                result.missing.append(image)
            elif data is None:
                result.by_path.append(image)
            else:
                result.inline.append({"path": image["path"], "data": data})
        return result

    def _read(self, raw_path: str) -> dict | None | object:
        # Imported here: the `maestro` command loads this package and must not pull in the sessions.
        from claudio_maestro.sessions import (
            MAX_IMAGE_BYTES,
            MAX_IMAGES,
            MAX_IMAGES_TOTAL_BYTES,
            SessionError,
            validate_images,
        )

        if self.root is None:
            return None  # nowhere to read from: the path is all the chat gets
        path = Path(raw_path)
        try:
            if not (path.is_absolute() and is_within(path, self.root)) or not path.is_file():
                return _MISSING
            if path.stat().st_size > MAX_IMAGE_BYTES:
                return None
            raw = path.read_bytes()
        except OSError:
            return _MISSING
        media_type = _media_type(raw[:16])
        if media_type is None:
            return None
        candidate = {"media_type": media_type, "data": base64.b64encode(raw).decode("ascii")}
        try:
            size = validate_images([candidate])[0]["size"]
        except SessionError:
            return None
        if self.count >= MAX_IMAGES or self.total + size > MAX_IMAGES_TOTAL_BYTES:
            return None
        self.count += 1
        self.total += size
        return candidate


_MISSING = object()


def inline_images(images: list[dict], root: Path | None) -> list[dict]:
    """The images that go with the message as images of the chat: those whose file is inside `root`
    (never a path from anywhere else) and that `sessions.validate_images` accepts, up to the
    count and total size a message takes."""
    return [image["data"] for image in _Room(root).sort(images).inline]


# --- Sending --------------------------------------------------------------------------------------


class Sent(NamedTuple):
    """A message written and the card queued for it: what the orchestration is told after the commit
    (`notify_message(message, card)`)."""

    message: dict
    card: tuple[str, str] | None


class Prepared(NamedTuple):
    """A mail read and composed, not yet written: `message` is None when nothing is to be written
    for it (an echo, a mail with nothing to say, a bot that is gone, a message that was there)."""

    mail: Mail
    message: dict | None


def prepare(conn: sqlite3.Connection, mail: Mail, *, root: Path | None = None) -> Prepared:
    """Reads and composes the message of one mail: the files of its images are read here, so the
    caller does it with no write lock taken (`write_one` writes, in a short transaction)."""
    bot = store.get_bot(conn, mail.owner_bot_id)
    exists = conn.execute("SELECT 1 FROM orch_messages WHERE id = ?", (mail.message_id,)).fetchone()
    message = None if bot is None or exists is not None or is_self_echo(mail) else compose(mail, root=root)
    return Prepared(mail, message)


def prepare_page(
    conn: sqlite3.Connection, *, after: int = 0, root: Path | None = None
) -> tuple[list[Prepared], int | None]:
    """The next page of owed mail (`pending`), composed, and the `action` to go on from (None: there
    was no page). Mail that cannot be composed is logged and stays owed. Reads only."""
    page = pending(conn, after=after)
    if not page:
        return [], None
    prepared: list[Prepared] = []
    for mail in page:
        try:
            prepared.append(prepare(conn, mail, root=root))
        except Exception:
            logger.exception("Falha ao compor o correio %s dos itens", mail.message_id)
    return prepared, page[-1].action


def write_one(conn: sqlite3.Connection, prepared: Prepared, *, now: int, clock: Any) -> Sent | None:
    """Writes the message of one mail (once) and marks its events `sent`. Gives back the message and
    its card, or None when nothing was written (an echo, a mail with nothing to say, a bot that is
    gone, a message that was there already, a mail that was settled since it was read).

    A bot with no chat to take the mail raises `BotError`: the caller leaves the events owed."""
    mail = prepared.mail
    marks = ",".join("?" for _ in mail.changes)
    owed = conn.execute(
        f"SELECT COUNT(*) FROM bot_item_events WHERE mail = 'owed' AND id IN ({marks})",
        [change.event["id"] for change in mail.changes],
    ).fetchone()[0]
    if owed != len(mail.changes):
        return None  # settled by someone else since it was read: nothing to send twice
    bot = store.get_bot(conn, mail.owner_bot_id)
    exists = conn.execute("SELECT 1 FROM orch_messages WHERE id = ?", (mail.message_id,)).fetchone()
    message = prepared.message
    if message is None or bot is None or exists is not None:
        _mark_sent(conn, mail)
        return None
    session_id = chats.mail_session(conn, bot, mail.chat_id)
    written = insert_message(
        conn, run_id=ensure_unbound_run(conn, now), from_address=T.MAIL_SENDER,
        to_address=session_address(session_id), subject=message["subject"], body=message["body"],
        type="status", payload=message["payload"], message_id=mail.message_id, clock=clock,
    )
    # The card is queued in the same transaction: a crash right after the commit leaves the
    # message with its card, which the delivery hands over when it starts.
    card = queue_cards(conn, [written]).get(written["id"])
    _mark_sent(conn, mail)
    return Sent(written, card)


def send_one(
    conn: sqlite3.Connection, mail: Mail, *, now: int, clock: Any, root: Path | None = None
) -> Sent | None:
    """`prepare` and `write_one` together, in the transaction the caller holds."""
    return write_one(conn, prepare(conn, mail, root=root), now=now, clock=clock)


def write_prepared(
    conn: sqlite3.Connection, prepared: list[Prepared], *, now: int, clock: Any
) -> list[Sent]:
    """Writes the mail of `prepared`, in the transaction the caller opened. Each mail has a savepoint
    of its own: one that fails (no chat to take it, anything else) is logged, stays owed, and does
    not stop the rest. Gives back the messages written and their cards, in order; the caller tells
    the orchestration after the commit."""
    sent: list[Sent] = []
    for item in prepared:
        try:
            with savepoint(conn):
                written = write_one(conn, item, now=now, clock=clock)
        except BotError:
            logger.warning("Sem chat para receber o correio dos itens do bot %s", item.mail.owner_bot_id)
            continue
        except Exception:
            logger.exception("Falha ao entregar o correio %s dos itens", item.mail.message_id)
            continue
        if written is not None:
            sent.append(written)
    return sent


def send_owed(
    conn: sqlite3.Connection, *, now: int, clock: Any, root: Path | None = None
) -> list[Sent]:
    """Sends every owed mail, a page of `PAGE` actions at a time, inside the transaction the caller
    opened. Each mail has a savepoint of its own: one that fails (no chat to take it, anything
    else) is logged, stays owed, and does not stop the rest. Gives back the messages written and
    their cards, in order; the caller tells the orchestration after the commit."""
    sent: list[Sent] = []
    after = 0
    while True:
        page = pending(conn, after=after)
        if not page:
            return sent
        for mail in page:
            try:
                with savepoint(conn):
                    written = send_one(conn, mail, now=now, clock=clock, root=root)
            except BotError:
                logger.warning("Sem chat para receber o correio dos itens do bot %s", mail.owner_bot_id)
                continue
            except Exception:
                logger.exception("Falha ao entregar o correio %s dos itens", mail.message_id)
                continue
            if written is not None:
                sent.append(written)
        after = page[-1].action
