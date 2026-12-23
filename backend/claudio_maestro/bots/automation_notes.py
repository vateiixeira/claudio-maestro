"""The result notes of the automations in a bot's Home Chat (reference L 2.5, 2.6).

A run whose result goes to the Home Chat as a note leaves one here, apart from the conversation (the
conversation is the CLI's file, which the Maestro does not write): it is shown in the chat, and the agent
is told of it with the person's next message. `read_with` says which message it was read with; a `/clear`
of the chat leaves what had not been read behind (`cleared_at`), never to go. One note per run: writing
it again replaces the words and keeps what was read. No function here commits; the caller owns the
transaction.
"""

import json
import sqlite3
from collections.abc import Callable
from typing import Any

from claudio_maestro.automations import texts

# Only the last words of a run are kept; a longer one ends with "…" (`AUTOMATION_RESULT_NOTE_MAX_CHARS`).
MAX_RESULT_CHARS = 8_000
# What the agent reads ahead of the person's words (`AUTOMATION_RESULT_PREAMBLE_LIMITS`).
PER_RESULT = 400
RESULTS = 10
TOTAL = 4_000


def clip(text: str, limit: int) -> str:
    """`text` as it is when it fits, else cut so that it, with its "…", is `limit` characters long."""
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def old_client_text(note: dict[str, Any]) -> str:
    """The line a client that does not know the note paints: "Varredura diária terminou: primeira linha"."""
    verb = texts.RESULT_VERB[note["outcome"]]
    first = next((line.strip() for line in str(note.get("result") or "").splitlines() if line.strip()), "")
    if not first:
        return texts.RESULT_NOTE_TEXT_BARE.format(name=note["automationName"], verb=verb)
    return texts.RESULT_NOTE_TEXT.format(name=note["automationName"], verb=verb, line=first)


def _note(row: sqlite3.Row) -> dict[str, Any]:
    note = json.loads(row["note"])
    if row["read_with"] is not None:
        note["readWith"] = row["read_with"]
    if row["cleared_at"] is not None:
        note["cleared"] = True
    return note


def save(conn: sqlite3.Connection, session_id: str, note: dict[str, Any], *, now: float) -> dict[str, Any]:
    """The note of a run (one per run). Returns it as it is held: the result cut, `readWith` kept."""
    kept = {key: value for key, value in note.items() if key not in ("readWith", "cleared")}
    kept["result"] = clip(str(kept.get("result") or ""), MAX_RESULT_CHARS)
    conn.execute(
        "INSERT INTO bot_automation_notes (run_id, session_id, note, created_at) VALUES (?, ?, ?, ?)"
        " ON CONFLICT(run_id) DO UPDATE SET note = excluded.note",
        (kept["runId"], session_id, json.dumps(kept, ensure_ascii=False), int(now)),
    )
    found = get(conn, kept["runId"])
    assert found is not None
    return found


def only_followups(note: dict[str, Any]) -> bool:
    """Whether the note holds only what later turns of the round of the run said, or how they broke: nothing
    of the run's own prompt, so it is no sign that the run ended or that its result arrived."""
    return note.get("followupsOnly") is True


def renew(conn: sqlite3.Connection, run_id: str, session_id: str) -> None:
    """The note of the run is news again (words were added to it): not read, not left behind, and of the chat
    that is told now."""
    conn.execute(
        "UPDATE bot_automation_notes SET session_id = ?, read_with = NULL, cleared_at = NULL WHERE run_id = ?",
        (session_id, run_id),
    )


def get(conn: sqlite3.Connection, run_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM bot_automation_notes WHERE run_id = ?", (run_id,)).fetchone()
    return _note(row) if row is not None else None


def unread(conn: sqlite3.Connection, session_id: str) -> list[dict[str, Any]]:
    """What the agent of the chat has not been told and still may be, oldest first: not read, and not
    left behind by a `/clear`."""
    rows = conn.execute(
        "SELECT * FROM bot_automation_notes WHERE session_id = ? AND read_with IS NULL AND cleared_at IS NULL"
        " ORDER BY created_at, rowid",
        (session_id,),
    ).fetchall()
    return sorted((_note(row) for row in rows), key=lambda note: note["at"])


def mark_read(
    conn: sqlite3.Connection, session_id: str, run_ids: list[str], message_id: str
) -> list[dict[str, Any]]:
    """The agent took the message `message_id` with these notes: they are read, once (a note already read
    stays read with the message it was read with). The notes this call marked, as they are now (with `readWith`),
    so the chat can show them as read."""
    marked: list[dict[str, Any]] = []
    for run_id in run_ids:
        changed = conn.execute(
            "UPDATE bot_automation_notes SET read_with = ? WHERE run_id = ? AND session_id = ? AND read_with IS NULL",
            (message_id, run_id, session_id),
        ).rowcount
        found = get(conn, run_id) if changed else None
        if found is not None:
            marked.append(found)
    return marked


def clear_unread(conn: sqlite3.Connection, session_id: str, now: float) -> list[dict[str, Any]]:
    """The chat was cleared: the notes it had not read stay as they are, never to go. Those notes, with `cleared`
    (so the chat can show that they arrived before the clear), oldest first."""
    rows = conn.execute(
        "SELECT run_id FROM bot_automation_notes WHERE session_id = ? AND read_with IS NULL AND cleared_at IS NULL",
        (session_id,),
    ).fetchall()
    conn.execute(
        "UPDATE bot_automation_notes SET cleared_at = ?"
        " WHERE session_id = ? AND read_with IS NULL AND cleared_at IS NULL",
        (int(now), session_id),
    )
    notes = [found for row in rows if (found := get(conn, row["run_id"])) is not None]
    return sorted(notes, key=lambda note: note["at"])


def results_block(notes: list[dict[str, Any]], format_time: Callable[[float], str]) -> str:
    """What the agent reads ahead of the person's words (reference L 2.6): the head, `+N` for the oldest that
    are only counted, one line per result (at most `RESULTS` of them, `PER_RESULT` characters each, the whole
    under `TOTAL`), and the closing bracket."""
    ordered = sorted(notes, key=lambda note: note["at"])
    head = (
        texts.RESULTS_HEAD_ONE if len(ordered) == 1
        else texts.RESULTS_HEAD_MANY.format(count=len(ordered))
    )
    lines = [
        texts.RESULTS_LINE.format(
            time=format_time(note["at"]), name=note["automationName"],
            verb=texts.RESULT_VERB[note["outcome"]],
            result=clip(" ".join(str(note.get("result") or "").split()), PER_RESULT),
        )
        for note in ordered[-RESULTS:]
    ]

    def compose() -> str:
        earlier = len(ordered) - len(lines)
        extra = [texts.RESULTS_EARLIER.format(count=earlier)] if earlier > 0 else []
        return "\n".join([head, *extra, *lines])

    # Past the total, the oldest shown results are only counted, so no line is cut twice.
    while len(compose()) + 1 > TOTAL and len(lines) > 1:
        lines.pop(0)
    return clip(compose(), TOTAL - 1) + texts.RESULTS_CLOSE
