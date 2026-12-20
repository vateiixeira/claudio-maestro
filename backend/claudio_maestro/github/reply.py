"""Post only to the GitHub place stored for the caller's current turn."""

import asyncio
import json
import re
import sqlite3
import time
import uuid
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from claudio_maestro import db
from claudio_maestro.bots import chats, store, turns
from claudio_maestro.github import gh
from claudio_maestro.runtime_rpc.protocol import RpcError

MAX_TEXT = 60_000
MAX_NOTES = 30
REACTIONS = {
    "+1": "👍", "-1": "👎", "laugh": "😄", "confused": "😕", "heart": "❤️",
    "hooray": "🎉", "rocket": "🚀", "eyes": "👀",
}
REACTION_ALIASES = {"thumbsup": "+1", "thumbsdown": "-1", "+1": "+1", "-1": "-1"}
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_UNCONFIRMED = (
    "GitHub did not confirm this reply. Check the conversation before sending it again."
)


def reaction(value: str) -> str:
    if value in ("❤", "♥", "♥️"):
        return "heart"
    for name, emoji in REACTIONS.items():
        if value == emoji:
            return name
    value = value[1:-1] if value.startswith(":") and value.endswith(":") else value
    value = REACTION_ALIASES.get(value, value)
    if value not in REACTIONS:
        raise ValueError("Use a GitHub reaction: +1, -1, laugh, confused, heart, hooray, rocket or eyes.")
    return value


def note(path: Any, line: Any, body: Any) -> dict[str, Any]:
    if not isinstance(path, str) or not path.strip() or len(path) > 256 or _CONTROL.search(path):
        raise ValueError("Review note paths must be between 1 and 256 characters on one line.")
    if type(line) is not int or not 0 < line <= 2_147_483_647:
        raise ValueError("Review note line numbers must be positive integers.")
    if not isinstance(body, str) or not body.strip() or len(body) > 1000 or "\x00" in body:
        raise ValueError("Review note text must be between 1 and 1000 characters.")
    return {"path": path, "line": line, "body": body}


def body_of(params: dict[str, Any]) -> tuple[str, list[dict[str, Any]], str | None]:
    text = params.get("text", "")
    notes = params.get("notes", [])
    react = params.get("react")
    if not isinstance(text, str) or len(text) > MAX_TEXT or "\x00" in text:
        raise ValueError(f"Reply text must have at most {MAX_TEXT} characters and no NUL.")
    if not isinstance(notes, list) or len(notes) > MAX_NOTES:
        raise ValueError(f"Use at most {MAX_NOTES} review notes.")
    checked_notes = []
    for entry in notes:
        if not isinstance(entry, dict) or set(entry) != {"path", "line", "body"}:
            raise ValueError("Use review notes with a path, line and body.")
        checked_notes.append(note(entry["path"], entry["line"], entry["body"]))
    text = text.rstrip()
    if react is not None:
        if not isinstance(react, str) or text or checked_notes:
            raise ValueError("Use --react by itself.")
        return "", [], reaction(react)
    if not text.strip() and not checked_notes:
        raise ValueError("Give --text, --text-file, --note or --react.")
    return text, checked_notes, None


@dataclass(frozen=True)
class Place:
    repo: str
    number: int
    kind: str
    comment_id: int | None
    comment_kind: str | None

    @property
    def url(self) -> str:
        category = "pull" if self.kind == "pr" else "issues"
        return f"https://github.com/{self.repo}/{category}/{self.number}"


def _place(conn: sqlite3.Connection, run_id: str | None, session_id: str) -> Place | None:
    if run_id is None:
        return None
    row = conn.execute(
        "SELECT place FROM automation_runs WHERE id = ? AND trigger = 'event'"
        " AND status IN ('dispatching', 'dispatched') AND (session_id IS NULL OR session_id = ?)",
        (run_id, session_id),
    ).fetchone()
    try:
        raw = json.loads(row["place"]) if row and row["place"] else None
        if not isinstance(raw, dict) or raw.get("kind") not in ("pr", "issue"):
            return None
        repo, number = raw["repo"], raw["number"]
        if not isinstance(repo, str):
            return None
        gh.validate_repo(repo)
        gh.validate_number(number)
        comment_id, comment_kind = raw.get("commentId"), raw.get("commentKind")
        if comment_id is not None:
            gh.validate_number(comment_id)
            if comment_kind not in (None, "comment", "review_comment"):
                return None
        return Place(repo, number, raw["kind"], comment_id, comment_kind)
    except (ValueError, TypeError, KeyError):
        return None


def _current_turn(conn: sqlite3.Connection, session_id: str, bot_id: str) -> turns.Turn:
    turn = turns.open_of(conn, session_id)
    if turn is None or turn.bot_id != bot_id:
        raise RpcError("no_current_turn", "There is no current turn in this chat.")
    return turn


def _reserve(
    path: Path, session_id: str, bot_id: str, reply_id: str,
) -> tuple[Place, str, str | None, str | None]:
    with closing(db.connect(path)) as conn, db.transaction(conn):
        turn = _current_turn(conn, session_id, bot_id)
        place = _place(conn, turn.automation_run_id, session_id) if turn.source == turns.AUTOMATION else None
        if place is None:
            raise RpcError(
                "not_a_cloud_conversation", "No GitHub pull request or issue woke this turn."
            )
        previous = conn.execute(
            "SELECT url, bot_id, turn_id, summary FROM github_replies WHERE reply_id = ?", (reply_id,)
        ).fetchone()
        if previous:
            if previous["bot_id"] != bot_id or previous["turn_id"] != turn.id:
                raise RpcError("invalid_argument", "This replyId belongs to another turn.")
            if not previous["url"]:
                raise RpcError(
                    "github_reply_unconfirmed",
                    "The same replyId is already in flight or its result is unconfirmed. Check GitHub.",
                )
            return place, turn.id, previous["url"], previous["summary"]
        # Reserve before the side effect. A crash, cancellation, or uncertain response leaves a
        # reservation so another invocation with this ID cannot post a duplicate.
        conn.execute(
            "INSERT INTO github_replies (reply_id, url, posted_at, bot_id, turn_id)"
            " VALUES (?, '', 0, ?, ?)", (reply_id, bot_id, turn.id),
        )
        return place, turn.id, None, None


def _recheck(
    path: Path, session_id: str, bot_id: str, expected_turn: str, expected_place: Place,
) -> None:
    # A short, consistent SQLite read on the spawn task leaves no async gap between
    # validation and process launch. If SQLite cannot answer promptly, refuse to post.
    try:
        with closing(db.connect(path)) as conn:
            conn.execute("PRAGMA busy_timeout = 25")
            conn.execute("BEGIN")
            bot = store.bot_of_session(conn, session_id)
            if bot is None or bot.id != bot_id or bot.paused or not store.bots_enabled(conn):
                raise RpcError("forbidden", "The bot can no longer reply from this chat.")
            records = chats.chat_records(conn, bot, session_id)
            if not records or records[0]["finished"] or records[0]["mark"] == "discarded" or records[0]["closed_at"] is not None:
                raise RpcError("forbidden", "This chat is closed.")
            turn = _current_turn(conn, session_id, bot_id)
            if turn.id != expected_turn:
                raise RpcError("no_current_turn", "The turn changed while waiting to post.")
            if turn.source != turns.AUTOMATION or _place(conn, turn.automation_run_id, session_id) != expected_place:
                raise RpcError("not_a_cloud_conversation", "The GitHub place of this turn changed.")
    except sqlite3.Error as exc:
        raise RpcError("github_reply_unavailable", "The current turn could not be verified before posting.") from exc


def _release_unposted(path: Path, reply_id: str) -> None:
    with closing(db.connect(path)) as conn, db.transaction(conn):
        conn.execute("DELETE FROM github_replies WHERE reply_id = ? AND url = ''", (reply_id,))


def _record(path: Path, reply_id: str, url: str, summary: str) -> None:
    with closing(db.connect(path)) as conn, db.transaction(conn):
        conn.execute(
            "UPDATE github_replies SET url = ?, posted_at = ?, summary = ? WHERE reply_id = ?",
            (url, int(time.time() * 1000), summary, reply_id),
        )


def _request(
    place: Place, bot_name: str, text: str, notes: list[dict[str, Any]], react: str | None,
) -> tuple[str, dict[str, Any]]:
    root = f"repos/{place.repo}"
    issue = f"{root}/issues/{place.number}"
    if react:
        if place.comment_id is None:
            target = issue
        elif place.comment_kind == "review_comment":
            target = f"{root}/pulls/comments/{place.comment_id}"
        else:
            target = f"{root}/issues/comments/{place.comment_id}"
        return f"{target}/reactions", {"content": react}

    signature = f"— {bot_name}, via Cláudio Maestro"
    if place.kind == "pr" and notes:
        body = f"{text}\n\n{signature}" if text else signature
        return f"{root}/pulls/{place.number}/reviews", {"event": "COMMENT", "body": body, "comments": notes}
    if notes:
        lines = "\n".join(f"{each['path']}:{each['line']}: {each['body']}" for each in notes)
        text = f"{text}\n\n{lines}" if text else lines
    return f"{issue}/comments", {"body": f"{text}\n\n{signature}"}


def _result_url(stdout: str, place: Place, *, react: bool, review: bool) -> str:
    try:
        record = json.loads(stdout)
    except ValueError:
        record = {}
    posted_url = record.get("html_url") if isinstance(record, dict) else None
    # Only accept canonical links into the known conversation. The API ID can also reconstruct
    # the link when html_url is absent; for reactions, GitHub provides no reaction permalink.
    if isinstance(posted_url, str) and posted_url.startswith(place.url + "#"):
        fragment = "pullrequestreview" if review else "issuecomment"
        if re.fullmatch(rf"{fragment}-[1-9][0-9]*", posted_url.removeprefix(place.url + "#")):
            return posted_url
    if react:
        return place.url
    posted_id = record.get("id") if isinstance(record, dict) else None
    if type(posted_id) is int and posted_id > 0:
        fragment = "pullrequestreview" if review else "issuecomment"
        return f"{place.url}#{fragment}-{posted_id}"
    return place.url


async def post(
    path: Path, session_id: str, bot_id: str, bot_name: str, params: dict[str, Any],
) -> dict[str, Any]:
    try:
        if set(params) - {"replyId", "text", "notes", "react"}:
            raise ValueError("Reply takes only text, review notes or a reaction.")
        raw_id = params.get("replyId")
        if not isinstance(raw_id, str) or len(raw_id) != 36:
            raise ValueError("replyId must be a UUID.")
        reply_id = str(uuid.UUID(raw_id))
        text, notes, react = body_of(params)
    except ValueError as exc:
        raise RpcError("invalid_argument", str(exc)) from exc
    place, turn_id, url, summary = await asyncio.to_thread(_reserve, path, session_id, bot_id, reply_id)
    if url is None:
        endpoint, body = _request(place, bot_name, text, notes, react)

        def before_spawn() -> None:
            _recheck(path, session_id, bot_id, turn_id, place)

        try:
            result = await gh.run_gh(
                ["api", "--method", "POST", endpoint, "--input", "-"],
                idempotent=False, stdin=json.dumps(body).encode(), before_spawn=before_spawn,
            )
        except RpcError:
            # The spawn check failed before gh started, so this reservation has no remote side effect.
            await asyncio.to_thread(_release_unposted, path, reply_id)
            raise
        if not result.ok:
            raise RpcError("github_reply_unconfirmed", _UNCONFIRMED)
        url = _result_url(result.stdout, place, react=bool(react), review=place.kind == "pr" and bool(notes))
        summary = f"Reacted {REACTIONS[react]}." if react else f"Posted to {place.repo}#{place.number} on GitHub."
        await asyncio.to_thread(_record, path, reply_id, url, summary)
    short = summary or f"Posted to {place.repo}#{place.number} on GitHub."
    return {"status": "posted", "replyId": reply_id, "url": url, "short": short}
