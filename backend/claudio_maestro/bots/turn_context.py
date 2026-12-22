"""The notes a bot's turn carries before the person's words, and what each conversation has been
given (RB A.3).

A bot's process keeps the preamble it was started with, so what changed since then (the rules, the
SOUL.md, the MEMORY.md, the topic files, the other chats) comes with the next message, in a block at
its start (`botnotes`). What a conversation has been given lives in `bot_session_context`:

- `given` (JSON): `rules` (the key of the rules and name), `soul` (a fingerprint), `memory`
  (`{fp, shape, known}`: the fingerprint, the fingerprint of the lines that are not facts, and the
  facts of the whole file the agent knows), `topics` (file name -> text or `sha256:`), `chats` (the key of the list),
  and `owner_turn_open` (the agent took a message of the person, whose turn has not ended).
- `forgotten`: the lines the agent took out of its MEMORY.md with `forget` in the turn that is open
  (the end of the turn consumes them: a line taken out any other way is put back).
- `pending`: what the last message carried. It moves to `given` when the agent has taken the message
  (`client.send` returned), so a message that did not get that far is carried again: "at least once".

A new process records, at its start, what its preamble carried (`record_spawn`). Every write touches
only the columns it changes: the row may already exist for the marks of other features.
"""

import hashlib
import json
import logging
import sqlite3
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from claudio_maestro.botnotes import NOTES_CLOSE, NOTES_OPEN, wrap
from claudio_maestro.bots import (
    automation_notes,
    chats,
    items_views,
    linked_project,
    memory,
    preamble,
    texts,
    work,
)
from claudio_maestro.bots import home as bot_home
from claudio_maestro.bots import items_texts as item_texts
from claudio_maestro.bots.store import Bot

__all__ = [
    "AUTOMATION_NOTES", "NOTES_CLOSE", "NOTES_MESSAGE", "NOTES_OPEN", "TURN_START", "Plan", "clear_forgotten",
    "drop_pending", "forgotten_lines", "hold", "mark_memory_known", "mark_memory_written", "mark_topics_known",
    "note_forgotten", "plan", "promote", "record_spawn", "turn_ended", "wrap",
]

logger = logging.getLogger(__name__)

# Reading the bot's files and chats for a turn may take this long (seconds); what is not read by
# then is left for the next turn, with no receipt.
PLAN_BUDGET_SECONDS = 1.5
# A note asks the bot to put its owner's unanswered questions on items every this many ended turns:
# when `(turns_ended + 1) % 5 == 0`.
UNANSWERED_EVERY_TURNS = 5
# Set in `given` when the agent takes a message the person wrote; the end of the next turn consumes it.
OWNER_TURN = "owner_turn_open"
# Set in `pending` by a turn that ended while the message it holds was not taken yet.
ENDED_BEFORE = "ended_before_acceptance"
# In `given`: the lines `forget` took out during the open turn.
FORGOTTEN = "forgotten"
# In `pending`: the runs whose result notes the message carries, and the message (its id) they are read with.
# The acceptance reads them (`automation_notes.mark_read`); they never reach `given`.
AUTOMATION_NOTES = "automation_notes"
NOTES_MESSAGE = "automation_notes_message"
# In `pending`: who opens the turn and the memory files when it begins (`turns.start_of`). It never
# reaches `given`: the acceptance makes it the turn's row (`turns.open_turn`).
TURN_START = "turn_start"

LastTexts = chats.LastTexts


@dataclass
class Plan:
    text: str
    # What `given` takes when the agent takes the message (merged key by key).
    receipt: dict[str, Any]
    kinds: list[str]


# --- The record ---------------------------------------------------------------------------------


def _loads(raw: str | None) -> dict:
    try:
        value = json.loads(raw) if raw else {}
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def load_given(conn: sqlite3.Connection, session_id: str) -> dict:
    row = conn.execute(
        "SELECT given FROM bot_session_context WHERE session_id = ?", (session_id,)
    ).fetchone()
    return _loads(row["given"]) if row is not None else {}


def _save_given(conn: sqlite3.Connection, bot_id: str, session_id: str, given: dict, now: float) -> None:
    """Write `given` (only that column and the time; the other marks of the row stay)."""
    conn.execute(
        "INSERT INTO bot_session_context (session_id, bot_id, given, updated_at)"
        " SELECT session_id, ?, ?, ? FROM sessions WHERE session_id = ?"
        " ON CONFLICT(session_id) DO UPDATE SET"
        " given = excluded.given, updated_at = excluded.updated_at",
        (bot_id, json.dumps(given, ensure_ascii=False), int(now), session_id),
    )


def record_spawn(
    conn: sqlite3.Connection, bot: Bot, session_id: str, *, soul: str, memory_text: str,
    home: Path, now: float, project: linked_project.LinkedProject | None,
) -> None:
    """A new process opened with a preamble that carried the rules (with `project`), `soul` and
    `memory_text`: that is what the conversation has been given now, and nothing is pending. The
    preamble does not list the topic files, so it gives none of them: a conversation that was told
    of some keeps what it was told (a file made, changed or deleted while its process was closed is
    told at its next turn), and one with no record yet takes the files that exist as the starting
    point of their notes."""
    earlier = load_given(conn, session_id)
    topics = earlier.get("topics")
    if not isinstance(topics, dict):
        try:
            topics = memory.topic_changes(home, {})[1]
        except OSError:
            logger.exception("Falha ao ler os tópicos do bot %s", bot.id)
            topics = {}
    given = {
        "rules": preamble.rules_key(bot.name, project),
        "soul": _fingerprint(soul),
        "memory": _memory_state(memory_text),
        "topics": topics,
    }
    # What the agent forgot in a turn that is still open is not part of what the process was told.
    forgotten = earlier.get(FORGOTTEN)
    if forgotten:
        given[FORGOTTEN] = forgotten
    conn.execute(
        "INSERT INTO bot_session_context (session_id, bot_id, given, pending, updated_at)"
        " SELECT session_id, ?, ?, NULL, ? FROM sessions WHERE session_id = ?"
        " ON CONFLICT(session_id) DO UPDATE SET"
        " given = excluded.given, pending = NULL, updated_at = excluded.updated_at",
        (bot.id, json.dumps(given, ensure_ascii=False), int(now), session_id),
    )


def hold(
    conn: sqlite3.Connection, bot_id: str, session_id: str, receipt: dict[str, Any], now: float
) -> None:
    """What the message about to go carries: it becomes `given` when the agent takes the message. An empty
    receipt clears what an earlier message left."""
    conn.execute(
        "INSERT INTO bot_session_context (session_id, bot_id, pending, updated_at)"
        " SELECT session_id, ?, ?, ? FROM sessions WHERE session_id = ?"
        " ON CONFLICT(session_id) DO UPDATE SET"
        " pending = excluded.pending, updated_at = excluded.updated_at",
        (bot_id, json.dumps(receipt, ensure_ascii=False) if receipt else None, int(now), session_id),
    )


def promote(
    conn: sqlite3.Connection, session_id: str, now: float
) -> tuple[dict | None, list[dict]]:
    """The agent took the message: what it carried is given now, and if the message was the person's,
    the turn it opens is theirs. Returns the start of that turn (`TURN_START`, None when there is none to
    open) and the result notes this message marked as read (the caller shows them as read)."""
    row = conn.execute(
        "SELECT bot_id, given, pending FROM bot_session_context WHERE session_id = ?", (session_id,)
    ).fetchone()
    if row is None:
        return None, []
    given = _loads(row["given"])
    pending = _loads(row["pending"])
    owner = bool(pending.pop(OWNER_TURN, False))
    start = pending.pop(TURN_START, None)
    read = pending.pop(AUTOMATION_NOTES, None)
    read_with = pending.pop(NOTES_MESSAGE, None)
    marked: list[dict] = []
    if isinstance(read, list) and read:
        # The results this message carried are read now, once: the next message does not tell them again.
        marked = automation_notes.mark_read(
            conn, session_id, [run for run in read if isinstance(run, str)],
            read_with if isinstance(read_with, str) else "message",
        )
    # A turn ended before this message was taken: the one that ends next may be that turn's, not
    # the message's, so the mark is not set (the first run then ends at a later turn of the person),
    # and no turn is opened (its end, with no row, counts as outside).
    if pending.pop(ENDED_BEFORE, False):
        owner = False
        start = None
        # Nobody recorded who opened that turn: it counts as from outside, not as the last one's.
        conn.execute(
            "UPDATE bot_session_context SET last_turn_source = NULL WHERE session_id = ?",
            (session_id,),
        )
    given.update(pending)
    # Only an acceptance sets the mark; the end of a turn consumes it. A message that is not the
    # person's leaves alone a mark that a turn still running holds.
    if owner:
        given[OWNER_TURN] = True
    conn.execute(
        "UPDATE bot_session_context SET given = ?, pending = NULL, updated_at = ? WHERE session_id = ?",
        (json.dumps(given, ensure_ascii=False), int(now), session_id),
    )
    return (start if isinstance(start, dict) else None), marked


def turn_ended(
    conn: sqlite3.Connection, bot_id: str, session_id: str, *, good: bool, now: float,
    mark_held: bool = True,
) -> bool:
    """A turn of the conversation ended (`good`: it did not fail). Counts it and returns whether it
    was a good turn the person opened. `mark_held` false leaves alone a message held meanwhile: it is
    known not to be this turn's (a turn found open when the next message was taken)."""
    row = conn.execute(
        "SELECT given FROM bot_session_context WHERE session_id = ?", (session_id,)
    ).fetchone()
    given = _loads(row["given"]) if row is not None else {}
    owner = bool(given.pop(OWNER_TURN, False))
    pending_row = conn.execute(
        "SELECT pending FROM bot_session_context WHERE session_id = ?", (session_id,)
    ).fetchone()
    if mark_held and pending_row is not None and pending_row["pending"] is not None:
        # A message is held and not taken yet: this turn is not the one it opens.
        marked = {**_loads(pending_row["pending"]), ENDED_BEFORE: True}
        conn.execute(
            "UPDATE bot_session_context SET pending = ? WHERE session_id = ?",
            (json.dumps(marked, ensure_ascii=False), session_id),
        )
    conn.execute(
        "INSERT INTO bot_session_context (session_id, bot_id, given, turns_ended, updated_at)"
        " SELECT session_id, ?, ?, ?, ? FROM sessions WHERE session_id = ?"
        " ON CONFLICT(session_id) DO UPDATE SET"
        " turns_ended = turns_ended + ?, given = excluded.given, updated_at = excluded.updated_at",
        (bot_id, json.dumps(given, ensure_ascii=False), 1 if good else 0, int(now), session_id,
         1 if good else 0),
    )
    return owner and good


def drop_pending(conn: sqlite3.Connection, session_id: str, now: float) -> None:
    """The agent did not take the message that carried the pending notes: nothing is given, so they
    are owed again (`given` keeps what it had)."""
    conn.execute(
        "UPDATE bot_session_context SET pending = NULL, updated_at = ? WHERE session_id = ?",
        (int(now), session_id),
    )


def mark_memory_known(
    conn: sqlite3.Connection, bot_id: str, session_id: str, memory_text: str, now: float
) -> None:
    """The agent wrote `memory_text` itself: it is what it knows, so the next turn does not tell it
    back as a change made outside the chat."""
    given = load_given(conn, session_id)
    given["memory"] = _memory_state(memory_text)
    _save_given(conn, bot_id, session_id, given, now)


def mark_memory_written(
    conn: sqlite3.Connection, bot_id: str, session_id: str, start_text: str, final_text: str, now: float
) -> None:
    """A turn that began with the MEMORY.md at `start_text` ended with `final_text`. When the agent
    knew the whole `start_text`, `final_text` is what it knows now (its writes, the marks the Maestro
    added). When it did not (an outside change it was not told of: a turn of mail carries no notes),
    only its own writes are added to what it knows, so the outside change is still told next time."""
    given = load_given(conn, session_id)
    state = given.get("memory")
    if isinstance(state, dict) and state.get("fp") != _fingerprint(start_text):
        known = state.get("known")
        if not isinstance(known, list) or not all(isinstance(line, str) for line in known):
            return
        change = memory.diff(start_text, final_text)
        state = dict(state)
        state["known"] = [*_without(known, change.removed), *change.added]
        if memory.other_lines(start_text) != memory.other_lines(final_text):
            state["shape"] = _memory_state(final_text)["shape"]
        given["memory"] = state
        _save_given(conn, bot_id, session_id, given, now)
        return
    given["memory"] = _memory_state(final_text)
    _save_given(conn, bot_id, session_id, given, now)


def mark_topics_known(
    conn: sqlite3.Connection, bot_id: str, session_id: str, changes: dict[str, str | None], now: float
) -> None:
    """The agent wrote these topic files itself (name -> what it wrote, None for a file it deleted):
    that is what it knows, so the next turn does not tell them back as changes made outside."""
    if not changes:
        return
    given = load_given(conn, session_id)
    topics = given.get("topics")
    topics = dict(topics) if isinstance(topics, dict) else {}
    for name, value in changes.items():
        if value is None:
            topics.pop(name, None)
        else:
            topics[name] = value
    given["topics"] = topics
    _save_given(conn, bot_id, session_id, given, now)


def note_forgotten(
    conn: sqlite3.Connection, bot_id: str, session_id: str, line: str, now: float
) -> None:
    """The agent took `line` out of its MEMORY.md with `forget`: the end of the open turn does not
    put it back. In the record, not in memory: a restart of the Maestro in the middle of the turn
    must not bring the line back."""
    given = load_given(conn, session_id)
    lines = given.get(FORGOTTEN)
    lines = [item for item in lines if isinstance(item, str)] if isinstance(lines, list) else []
    given[FORGOTTEN] = [*lines, line]
    _save_given(conn, bot_id, session_id, given, now)


def forgotten_lines(conn: sqlite3.Connection, session_id: str) -> list[str]:
    lines = load_given(conn, session_id).get(FORGOTTEN)
    return [item for item in lines if isinstance(item, str)] if isinstance(lines, list) else []


def clear_forgotten(conn: sqlite3.Connection, bot_id: str, session_id: str, now: float) -> None:
    given = load_given(conn, session_id)
    if FORGOTTEN in given:
        del given[FORGOTTEN]
        _save_given(conn, bot_id, session_id, given, now)


# --- The notes ----------------------------------------------------------------------------------


def _fingerprint(text: str) -> str:
    return hashlib.sha256(text.strip().encode("utf-8", "replace")).hexdigest()


def _memory_state(text: str) -> dict:
    # The facts of the whole file, as `memory.diff` compares them: the agent loads 200 lines, but
    # the lines past them are not news when another line changes.
    return {
        "fp": _fingerprint(text),
        "shape": _fingerprint("\n".join(memory.other_lines(text))),
        "known": memory.fact_lines(text),
    }


def _soul_note(soul: str) -> str:
    return texts.SOUL_UPDATE_HEAD + "\n\n" + (soul.strip() or texts.EMPTY)


def _without(known: list[str], gone: list[str]) -> list[str]:
    left = Counter(gone)
    kept = []
    for fact in known:
        if left[fact] > 0:
            left[fact] -= 1
        else:
            kept.append(fact)
    return kept


def _memory_note(text: str, state: Any) -> tuple[str, dict] | None:
    """The note for a MEMORY.md that is not what the agent knows, and the state that follows it:
    the lines that came and went when that fits (as many as the lines the agent loads, only facts
    changed), else the whole file. None when no fact changed."""
    new = _memory_state(text)
    state = state if isinstance(state, dict) else {}
    if state.get("fp") == new["fp"]:
        return None
    known = state.get("known")
    if state.get("shape") == new["shape"] and isinstance(known, list) and all(
        isinstance(line, str) for line in known
    ):
        change = memory.fact_changes(known, memory.fact_lines(text))
        if not change.added and not change.removed:
            return None
        loaded, _omitted = memory.loaded_lines(text)
        if len(change.added) + len(change.removed) <= len(loaded):
            parts = [texts.MEMORY_DIFF_HEAD]
            if change.added:
                parts += [texts.MEMORY_ADDED_LABEL, texts.fence("\n".join(change.added))]
            if change.removed:
                parts += [texts.MEMORY_REMOVED_LABEL, texts.fence("\n".join(change.removed))]
            new["known"] = [*_without(known, change.removed), *change.added]
            return "\n".join(parts), new
    return texts.MEMORY_WHOLE_HEAD + "\n\n" + preamble.quoted_memory(text), new


def _local_time(at: float) -> str:
    """The time of a result as the person's machine tells it ("14:30")."""
    return datetime.fromtimestamp(at / 1000).astimezone().strftime("%H:%M")


def _age(chat: dict, now: float) -> str:
    minutes = max(0, int((now - chat["lastActivityAt"]) // 60))
    if minutes < 60:
        return texts.RECENT_CHAT_MINUTES.format(count=minutes)
    return texts.RECENT_CHAT_HOURS.format(count=minutes // 60)


def _chat_line(chat: dict, now: float) -> str:
    title = texts.inline_untrusted(chat["title"], chats.TITLE_MAX_LENGTH) if chat["title"] else ""
    fields = [
        chat["id"],
        f'"{title}"' if title else texts.RECENT_CHAT_UNTITLED,
        _age(chat, now),
    ]
    if chat["lastSaid"]:
        said = texts.inline_untrusted(chat["lastSaid"], chats.RECENT_REPLY_MAX_LENGTH)
        if said:
            fields.append(texts.RECENT_CHAT_LAST_REPLY.format(text=said))
    return "  ".join(fields)


def _chats_key(found: list[dict]) -> str:
    """The list without its times: only who is there, under what title and with what last reply."""
    rows = [[chat["id"], chat["title"], chat["lastSaid"]] for chat in found]
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()


def _safely(read, *args):
    """What a note reads, or None when it cannot be read now: the turn goes without that note (and
    without its receipt), never fails."""
    try:
        return read(*args)
    except Exception:
        logger.exception("Falha ao ler o trabalho do bot para as notas do turno")
        return None


def _worker_note(conn: sqlite3.Connection, session_id: str, now_ms: int) -> tuple[str, str] | None:
    """The note of the worker the conversation handed its code work to, and its key (the Dispatch and
    its state), or None when the conversation has none. A worker that takes no message (circuit
    broken, stopped) is not asked for follow-ups: the note says to start another."""
    found = work.conversation_worker(conn, session_id, now=now_ms, close=False)
    if found is None:
        return None
    dispatch = found["dispatch"]
    if not found["readable"]:
        return item_texts.WORKER_NOTE_UNREADABLE.format(id=dispatch), f"{dispatch}:unknown"
    takes = found["takes_messages"]
    folder = memory.clean_work_text(Path(found["workspace"]).name) if found["workspace"] else ""
    text = (item_texts.WORKER_NOTE if takes else item_texts.WORKER_NOTE_CLOSED).format(
        title=memory.clean_work_text(found["title"]) or dispatch,
        agent=memory.clean_work_text(found["agent"]),
        where=item_texts.WORKER_NOTE_WHERE.format(workspace=folder) if folder else "",
        state=item_texts.WORKER_NOTE_STATES[found["state"]],
        id=dispatch,
    )
    return text, f"{dispatch}:{found['state']}:{'send' if takes else 'closed'}"


def _read_items(
    conn: sqlite3.Connection, bot: Bot, now_ms: int
) -> tuple[items_views.TurnItems, str, str]:
    """The bot's open items and its work, read once: with the live work block and its key."""
    workers = work.list_work(conn, bot.id, now=now_ms, chains=True, close=False)
    read = items_views.TurnItems(conn, bot.id, now=now_ms)
    text, key = read.live_work(workers)
    return read, text, key


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode()).hexdigest()


def _unanswered_due(conn: sqlite3.Connection, session_id: str) -> bool:
    row = conn.execute(
        "SELECT turns_ended FROM bot_session_context WHERE session_id = ?", (session_id,)
    ).fetchone()
    return row is not None and (row["turns_ended"] + 1) % UNANSWERED_EVERY_TURNS == 0


def _needs_you_note(found: list[items_views.NeedsYou]) -> str:
    lines = "\n".join(entry.line for entry in found)
    return item_texts.NEEDS_YOU_HEAD + "\n" + texts.fence(lines) + "\n" + item_texts.NEEDS_YOU_TAIL


def plan(
    conn: sqlite3.Connection,
    bot: Bot,
    session_id: str,
    *,
    carried: bool,
    home: Path,
    now: float,
    deadline: float | None = None,
    last_texts: LastTexts | None = None,
) -> Plan | None:
    """The notes for the message about to go to the conversation `session_id` of `bot`, in the order
    of RB A.3.1: the rules (with the bot's project), the first run, the SOUL.md, the MEMORY.md, the
    topic files, the other chats, the worker of the conversation, the live work and the items
    nothing runs for, the unanswered questions (every fifth turn) and the Needs you items of the
    chat. `carried` is whether the message carries the person's words; one that does not (mail, the
    first message of a new bot) takes only the rules, the first run and the unanswered questions.
    None when there is nothing.

    `deadline` (a `time.monotonic()` value) is when to stop reading: what is not read by then is not
    in the plan nor in its receipt, so the next turn brings it."""
    given = load_given(conn, session_id)
    parts: list[str] = []
    kinds: list[str] = []
    receipt: dict[str, Any] = {}

    def add(kind: str, text: str, **given_values: Any) -> None:
        parts.append(text)
        kinds.append(kind)
        receipt.update(given_values)

    def late() -> bool:
        return deadline is not None and time.monotonic() > deadline

    now_ms = int(now * 1000)
    read: tuple[items_views.TurnItems, str, str] | None = None

    project = linked_project.load(conn, bot)
    rules = preamble.rules_key(bot.name, project)
    if given.get("rules") != rules:
        add(
            "rules", texts.RULES_UPDATE_HEAD + "\n\n" + preamble.rules_block(bot.name, project),
            rules=rules,
        )
    if bot.first_run and bot.chat_session_id == session_id:
        add("first_run", texts.FIRST_RUN_RULES)
    if carried:
        if not late():
            soul = bot_home.read_soul(home)
            fingerprint = _fingerprint(soul)
            if given.get("soul") != fingerprint:
                add("soul", _soul_note(soul), soul=fingerprint)
        if not late():
            found = _memory_note(bot_home.read_memory(home), given.get("memory"))
            if found is not None:
                add("memory", found[0], memory=found[1])
        if not late():
            known = given.get("topics")
            notice, topics = memory.topic_changes(home, known if isinstance(known, dict) else {})
            if notice is not None:
                add("topics", texts.TOPICS_HEAD + "\n" + notice, topics=topics)
        if not late():
            listed = chats.recent_chats(
                conn, bot, exclude=session_id, now=now,
                last_texts=last_texts or chats.read_last_texts,
            )
            key = _chats_key(listed)
            if listed and given.get("chats") != key:
                lines = "\n".join(_chat_line(chat, now) for chat in listed)
                add("chats", texts.RECENT_CHATS_HEAD + "\n" + texts.fence(lines), chats=key)
        if not late():
            note = _safely(_worker_note, conn, session_id, now_ms)
            # Read too late: the next turn reads it again, and nothing of it is owed.
            if note is not None and not late() and given.get("worker") != note[1]:
                add("worker", note[0], worker=note[1])
        if not late():
            read = _safely(_read_items, conn, bot, now_ms)
        if read is not None and late():
            read = None  # it took too long: the next turn reads it again, and nothing of it is owed
        if read is not None:
            _, text, key = read
            heard = given.get("work")
            # Nothing live is said only to a chat that heard of some.
            if key != heard and not (key == items_views.NOTHING_LIVE_KEY and heard is None):
                add("work", text, work=key)
            idle = read[0].idle(session_id)
            said = given.get("idle") if isinstance(given.get("idle"), dict) else {}
            fresh = [number for number, event in idle if said.get(str(number)) != event]
            if fresh:
                numbers = ", ".join(str(number) for number in fresh)
                note = (
                    item_texts.IDLE_ITEM_ONE.format(n=fresh[0]) if len(fresh) == 1
                    else item_texts.IDLE_ITEM_MANY.format(list=numbers)
                )
                add("idle", note, idle={str(number): event for number, event in idle})
        if not late():
            found_notes = _safely(automation_notes.unread, conn, session_id)
            if found_notes:
                add(
                    "automation_results", automation_notes.results_block(found_notes, _local_time),
                    **{AUTOMATION_NOTES: [note["runId"] for note in found_notes]},
                )
    if not late() and _safely(_unanswered_due, conn, session_id):
        add("unanswered", item_texts.UNANSWERED_NOTE)
    if read is not None and not late():
        mine = _safely(read[0].needs_you, session_id) or []
        key = _digest([[entry.number, entry.event] for entry in mine])
        if mine and not late() and given.get("needs_you") != key:
            add("needs_you", _needs_you_note(mine), needs_you=key)
    if not parts:
        return None
    return Plan(text="\n\n".join(parts), receipt=receipt, kinds=kinds)

