"""The turns of a bot's chats as the end of a turn needs them (RB A.4.4): who opened each one, the
memory and topic files as they were when it began and, once it ended, how it ended and which
requests it read, until its end is settled.

A row of `bot_turns` is born `open` when the agent takes the message that opens the turn (the
promotion of the notes' receipt), turns `ended` when the turn ends (its result, or the end of its
process, the usage limit, the close of its chat) and goes away when its end is settled (memory and
requests). It lives in the database, not in memory: a restart of the backend in the middle of a turn
(the process goes on in the agentd) or between its end and its settling finds it there.

While a row exists its turn may still write the bot's MEMORY.md, so the end of any turn of the same
bot marks what it takes as another agent's when one of those rows came from outside (RB A.4.4: "their
outside turns may have written it"). No function here commits; the caller owns the transaction.
"""

import json
import sqlite3
import uuid
from dataclasses import dataclass
from typing import Any

# Who opened a turn: the person's words, the Maestro's kickoff of a new bot, mail of an agent or the
# prompt of a run of an automation (the row then says which run). A turn nobody recorded (NULL)
# counts as outside: no label beats crediting the owner.
OWNER = "owner"
KICKOFF = "kickoff"
AGENT = "agent"
AUTOMATION = "automation"
INSIDE = (OWNER, KICKOFF)
# What a row of `bot_turns` may say it was opened by (`source` NULL: nobody recorded it).
RECORDED = (OWNER, KICKOFF, AGENT, AUTOMATION)

# The namespace of the ids the agent is given for the prompts of the runs.
_RUN_MESSAGE_NAMESPACE = uuid.UUID("6f1c2b0e-5a43-4d0b-9a57-3c1d8e7f2a10")


def run_message_id(run_id: str) -> str:
    """The id (a `uuid`, as the agent wants it) of the message that is the prompt of the run: the same
    every time for the same run, so the turn that answered it can be found again after a restart."""
    return str(uuid.uuid5(_RUN_MESSAGE_NAMESPACE, run_id))


def result_message_id(run_id: str) -> str:
    """The id of the message that tells a bot the result of a run (`letBotReact`), apart from the id of the
    run's own prompt: the turn that answers it is the bot's reaction, not the end of the run."""
    return str(uuid.uuid5(_RUN_MESSAGE_NAMESPACE, f"result:{run_id}"))


def followup_message_id(turn_id: str) -> str:
    """The id of the message that tells the Home Chat what a later turn of a round said (not the prompt of the
    run): the same every time for the same turn, so a turn is never told twice."""
    return str(uuid.uuid5(_RUN_MESSAGE_NAMESPACE, f"followup:{turn_id}"))


OPEN = "open"
ENDED = "ended"


@dataclass(frozen=True)
class Turn:
    id: str
    session_id: str
    bot_id: str
    source: str | None
    memory_start: str | None
    topics_start: dict[str, str] | None
    state: str
    failed: bool
    reason: str | None
    requests: list[str]
    # The run of an automation the turn answers (its prompt opened it), if any.
    automation_run_id: str | None = None
    # Not NULL on a row that is no turn any more (`park`): read it with `parked_words`.
    parked: str | None = None

    @property
    def outside(self) -> bool:
        return self.source not in INSIDE


def _topics(raw: str | None) -> dict[str, str] | None:
    try:
        value = json.loads(raw) if raw else None
    except ValueError:
        return None
    if not isinstance(value, dict):
        return None
    return {str(key): item for key, item in value.items() if isinstance(item, str)}


def _requests(raw: str | None) -> list[str]:
    try:
        value = json.loads(raw) if raw else []
    except ValueError:
        return []
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _turn(row: sqlite3.Row) -> Turn:
    return Turn(
        id=row["id"],
        session_id=row["session_id"],
        bot_id=row["bot_id"],
        source=row["source"],
        memory_start=row["memory_start"],
        topics_start=_topics(row["topics_start"]),
        state=row["state"],
        failed=bool(row["failed"]),
        reason=row["reason"],
        requests=_requests(row["requests"]),
        automation_run_id=row["automation_run_id"],
        parked=row["parked"],
    )


def start_of(
    source: str, memory_text: str | None, topics: dict[str, str] | None, run_id: str | None = None
) -> dict[str, Any]:
    """What the receipt of a message carries about the turn it opens (see `open_turn`); `run_id` is the
    run of an automation whose prompt it is."""
    return {"source": source, "memory": memory_text, "topics": topics, "run": run_id}


def open_turn(
    conn: sqlite3.Connection, session_id: str, start: dict[str, Any], now: float
) -> Turn | None:
    """The agent took the message that opens a turn of the conversation: its row, `open`, with what
    `start` (from `start_of`) says. None when the conversation has no record of a bot."""
    source = start.get("source")
    memory_text = start.get("memory")
    topics = start.get("topics")
    turn_id = f"turn_{uuid.uuid4().hex}"
    run_id = start.get("run")
    if source in (OWNER, KICKOFF, AGENT, AUTOMATION):
        # Kept apart from the row, which goes when the turn is settled: a turn the CLI opens by
        # itself later takes it (`end`). The prompt of a run leaves none: what a turn it started
        # goes on to do is nobody's recorded work.
        conn.execute(
            "UPDATE bot_session_context SET last_turn_source = ? WHERE session_id = ?",
            (source if source != AUTOMATION else None, session_id),
        )
    conn.execute(
        "INSERT INTO bot_turns (id, session_id, bot_id, source, memory_start, topics_start, state,"
        " automation_run_id, created_at)"
        " SELECT ?, session_id, bot_id, ?, ?, ?, 'open', ?, ? FROM bot_session_context"
        " WHERE session_id = ?",
        (
            turn_id,
            source if source in RECORDED else None,
            memory_text if isinstance(memory_text, str) else None,
            json.dumps(topics, ensure_ascii=False) if isinstance(topics, dict) else None,
            run_id if source == AUTOMATION and isinstance(run_id, str) else None,
            int(now),
            session_id,
        ),
    )
    return get(conn, turn_id)


def get(conn: sqlite3.Connection, turn_id: str) -> Turn | None:
    row = conn.execute("SELECT * FROM bot_turns WHERE id = ?", (turn_id,)).fetchone()
    return _turn(row) if row is not None else None


def open_of(conn: sqlite3.Connection, session_id: str) -> Turn | None:
    """The turn of the conversation that is open, if any (the newest, should there be more)."""
    row = conn.execute(
        "SELECT * FROM bot_turns WHERE session_id = ? AND state = 'open'"
        " ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (session_id,),
    ).fetchone()
    return _turn(row) if row is not None else None


def end(
    conn: sqlite3.Connection,
    turn: Turn | None,
    *,
    bot_id: str,
    session_id: str,
    failed: bool,
    reason: str | None,
    requests: list[str],
    now: float,
) -> Turn:
    """The turn ended (`failed`, with `reason` as the chat words it, or well) having read `requests`
    (the message ids of the requests between bots its end settles). A turn with no row (a turn the
    CLI opened by itself, as the end of a Bash or subagent in the background wakes it; a message
    whose acceptance was not recorded) gets one now, from whoever opened the last turn of the chat:
    the work goes on for the same one. From outside when the chat has no such record."""
    values = (int(bool(failed)), reason, json.dumps(requests), int(now))
    if turn is not None:
        conn.execute(
            "UPDATE bot_turns SET state = 'ended', failed = ?, reason = ?, requests = ?, ended_at = ?"
            " WHERE id = ?",
            (*values, turn.id),
        )
        found = get(conn, turn.id)
        if found is not None:
            return found
    turn_id = f"turn_{uuid.uuid4().hex}"
    conn.execute(
        "INSERT INTO bot_turns (id, session_id, bot_id, source, state, failed, reason, requests,"
        " ended_at, created_at) VALUES (?, ?, ?, ?, 'ended', ?, ?, ?, ?, ?)",
        (turn_id, session_id, bot_id, last_source(conn, session_id), *values, int(now)),
    )
    found = get(conn, turn_id)
    assert found is not None
    return found


def last_source(conn: sqlite3.Connection, session_id: str) -> str | None:
    """Who opened the last turn of the conversation the agent took (None: none recorded)."""
    row = conn.execute(
        "SELECT last_turn_source FROM bot_session_context WHERE session_id = ?", (session_id,)
    ).fetchone()
    source = row["last_turn_source"] if row is not None else None
    return source if source in (OWNER, KICKOFF, AGENT) else None


def memory_floor(conn: sqlite3.Connection, bot_id: str) -> str | None:
    """The MEMORY.md as it was when the oldest turn of the bot still unsettled began (None when no
    turn has one): the oldest text something of what is in the file now may be new to."""
    row = conn.execute(
        "SELECT memory_start FROM bot_turns WHERE bot_id = ? AND memory_start IS NOT NULL"
        " ORDER BY created_at, rowid LIMIT 1",
        (bot_id,),
    ).fetchone()
    return row["memory_start"] if row is not None else None


def outside_beside(conn: sqlite3.Connection, bot_id: str, turn_id: str | None) -> bool:
    """Whether a turn of the bot other than `turn_id` (open, or ended and not settled yet) came from
    outside: it may have written the facts the end of `turn_id` takes."""
    marks = ",".join("?" for _ in INSIDE)
    return conn.execute(
        "SELECT 1 FROM bot_turns WHERE bot_id = ? AND id IS NOT ? AND parked IS NULL"
        f" AND (source IS NULL OR source NOT IN ({marks})) LIMIT 1",
        (bot_id, turn_id, *INSIDE),
    ).fetchone() is not None


def park(conn: sqlite3.Connection, turn_id: str, words: str, starts: int) -> None:
    """Keep the row of a settled turn with what it said (`words`), to be told at a start of the backend; `starts`
    counts the starts that tried. It is no turn any more: it says nothing of who wrote a fact and holds no memory
    nor requests to settle. Who opened it, whether it failed, and why, stay. Read back with `parked_words`."""
    conn.execute(
        "UPDATE bot_turns SET state = 'ended', parked = ?, memory_start = NULL, topics_start = NULL,"
        " requests = '[]' WHERE id = ?",
        (json.dumps({"words": words, "starts": starts}, ensure_ascii=False), turn_id),
    )


def parked_words(turn: Turn) -> tuple[str, int] | None:
    """`(words, starts)` of a parked row, None when what it holds cannot be read."""
    try:
        kept = json.loads(turn.parked or "")
        words, starts = kept["words"], int(kept["starts"])
    except (KeyError, TypeError, ValueError):
        return None
    return (words, starts) if isinstance(words, str) else None


def delete(conn: sqlite3.Connection, turn_id: str) -> None:
    conn.execute("DELETE FROM bot_turns WHERE id = ?", (turn_id,))


def every(conn: sqlite3.Connection, state: str) -> list[Turn]:
    """Every turn in `state`, oldest first (what a start of the backend finds)."""
    rows = conn.execute(
        "SELECT * FROM bot_turns WHERE state = ? ORDER BY COALESCE(ended_at, created_at), rowid",
        (state,),
    ).fetchall()
    return [_turn(row) for row in rows]
