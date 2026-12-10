"""The note a chat shows of a change on a bot's items (RB C.2.5.8): the quiet line `Adicionou #12`,
`Você marcou #12 como feito`, `Outro chat comentou em #12`. Display only: the agent never reads it
(the mail of the items is what wakes the bot).

A note is `{actor, words, items: [{uid, number, title}]}`. `actor` says who made the change as the
chat that shows it sees it: `bot` (this chat's own write, in the chat that made it), `owner` (the
person), `other_chat` (another chat of the same bot) or `agent` (another bot). It shows in two
places: the chat that made the write (its own, `bot`), and the chat the mail of the change lands in
(`chats.mail_session`: the chat of the item, the Home Chat when that one is closed or gone) when
somebody else made it.

Ported from the Orca's `bot-item-chat-notes.ts`, `bot-item-note-acts.ts` and `bot-item-note.ts`.
"""

import json
import sqlite3
from typing import Any

from claudio_maestro.bots import chats, store
from claudio_maestro.bots import items_store as istore
from claudio_maestro.bots import items_texts as T
from claudio_maestro.bots.errors import BotError

CLOSED = istore.CLOSED_STATUSES

# A note is made of the events one write made on one item by one author: this is what each ended in.
Act = tuple[str, str | None]  # (key of `NOTE_WORDS`, the status its words name)


def compose(actor: str, key: str, items: list[dict], status: str | None = None) -> dict:
    """The note: `words` are the sentence of `NOTE_WORDS[key]` over the items, with no actor."""
    refs = ", ".join(f"#{item['number']}" for item in items)
    words = T.NOTE_WORDS[key].format(refs=refs, Status=T.STATUS_NAMES.get(status or "", ""))
    return {"actor": actor, "words": words, "items": items}


def line(note: dict) -> str:
    """The note as one line: the words, with the author in front when it is not the chat's own
    (`Você marcou #12 como feito`)."""
    words = note["words"]
    prefix = T.NOTE_ACTOR[note["actor"]]
    return prefix + (words[0].lower() + words[1:] if prefix else words)


def act_of(events: list[dict]) -> Act | None:
    """What a write ended at on its item, which picks the sentence (the Orca's `botAct`): the item
    made; a person's answer; the move it ended in (a round trip back to where it started is no
    move; done, canceled and a reopening have words of their own); else a comment, a link or an
    edit. Snoozes and the like have no note."""
    kinds = {event["kind"] for event in events}
    if "made" in kinds:
        return "made", None
    if any(
        event["kind"] == "commented" and event["actor"].get("kind") == "owner" and event["data"].get("answers")
        for event in events
    ):
        return "answered", None
    moves = [event["data"] for event in events if event["kind"] == "status"]
    if moves and moves[0].get("from") != moves[-1].get("to"):
        before, after = moves[0].get("from"), moves[-1].get("to")
        if after in CLOSED:
            return after, None
        return ("reopened" if before in CLOSED else "moved"), after
    for kind, key in (("commented", "commented"), ("linked", "linked"), ("edited", "edited")):
        if kind in kinds:
            return key, None
    return None


def _landing(conn: sqlite3.Connection, item: dict) -> str | None:
    """The chat the mail of a change on the item lands in; None when the bot has none to take it."""
    bot = store.get_bot(conn, item["owner_bot_id"])
    if bot is None:
        return None
    try:
        return chats.mail_session(conn, bot, item["chat_id"])
    except BotError:
        return None


def build(
    conn: sqlite3.Connection, results: list[Any], *, actor_session: str | None
) -> list[tuple[str, dict]]:
    """`(session id, note)` for what a committed write changed, in order. The bot's own write shows
    in the chat that made it (`actor_session`, else the chat its events name); a change that mails the
    item's chat (the person, another chat of the bot, another agent) shows where the mail lands, unless
    that is the chat that made it. Items one author changed the same way share one note."""
    notes: dict[tuple[str, str, str, str | None], dict] = {}

    def add(session_id: str, who: str, act: Act, item: dict) -> None:
        key, status = act
        entry = notes.setdefault((session_id, who, key, status), {"items": []})
        shown = {"uid": item["uid"], "number": item["number"], "title": item["title"]}
        if shown not in entry["items"]:
            entry["items"].append(shown)

    for result in results:
        item = istore.get_item(conn, result.item["uid"]) or result.item
        by_author: dict[str, list[dict]] = {}
        for event in result.events:
            by_author.setdefault(json.dumps(event["actor"], sort_keys=True), []).append(event)
        for events in by_author.values():
            actor, act = events[0]["actor"], act_of(events)
            if act is None:
                continue
            kind = actor.get("kind")
            writer = (actor_session or actor.get("chatId")) if kind == "bot" else None
            if writer:
                add(writer, "bot", act, item)
            if kind not in ("owner", "bot") or not any(event.get("mail") for event in events):
                continue
            landing = _landing(conn, item)
            if landing is None or landing == writer:
                continue
            who = "owner" if kind == "owner" else (
                "other_chat" if actor.get("botId") == item["owner_bot_id"] else "agent"
            )
            add(landing, who, act, item)
    return [
        (session_id, compose(who, key, entry["items"], status))
        for (session_id, who, key, status), entry in notes.items()
    ]
