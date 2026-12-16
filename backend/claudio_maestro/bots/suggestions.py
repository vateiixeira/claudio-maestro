"""The Suggestions of a Look around: the next steps a look found for the owner (milestone 51; the Orca's
`bot-look-around-state.ts`, `bot-look-around-seen.ts` and the helpers of `bot-look-around.ts`, reference K 8).

A look makes a suggestion with `maestro bot suggest` (`suggest`); the list the person sees is the open ones of
the bot (`up_next`), at most 5 per look, none of them older than 3 days. What a look that finished leaves is
what the screen lists: the open suggestions of the older looks are replaced when a look ends well (`end_look`),
and a look that failed only adds. The person starts a suggestion (`start`: it gives back the message to put in
the Home Chat, nothing is sent) or dismisses it (`dismiss`: the same thing is not suggested again for 30 days).

Every function takes a connection and joins the transaction of the caller, or opens its own for the length of
one write (`routines_store._write`). `now` is passed in, in ms. The secrets in `title`, `why`, `ask` and the
link are found by `quiet.hide_secrets` (the detector the memory and the items already use): a text it would
change is a text that holds a secret.
"""

import re
import sqlite3
import uuid
from typing import Any
from urllib.parse import SplitResult, unquote_plus, urlsplit

from claudio_maestro.bots import look_schedule, look_texts, quiet, store
from claudio_maestro.bots import routines_store as routines
from claudio_maestro.bots.errors import BotError

DAY_MS = 24 * 60 * 60 * 1000
# An open suggestion this old is no longer listed; a dismissal and a resolved suggestion are kept this long.
OPEN_FOR_MS = 3 * DAY_MS
DISMISSED_FOR_MS = 30 * DAY_MS
# What the prompt of a look remembers of the suggestions the person started.
STARTED_RECALL_MS = 14 * DAY_MS
MAX_SUGGESTIONS = 200

TITLE_MAX, WHY_MAX, ASK_MAX, LINK_MAX = 80, 400, 2000, 2048
PER_RUN = 5

_HTTP = re.compile(r"https?://", re.IGNORECASE)
_NUMBER = re.compile(r"[0-9]+")
# A query or fragment parameter that names a credential. The Orca's list, plus `^key$`, `pwd` and `jwt` (a decision
# of the Maestro: Google keys come as `?key=`, and a JWT or a `pwd` is as much a credential as a token).
_CREDENTIAL_PARAM = re.compile(
    r"token|secret|passw|pwd|jwt|api[_-]?key|access[_-]?key|^key$|signature|^sig$|auth|credential|session",
    re.IGNORECASE,
)
_PARAM_SEPARATOR = re.compile(r"[&;]")


# --- The key and the link ------------------------------------------------------------------------------------


def _parse(link: str) -> SplitResult | None:
    """The link as an absolute http(s) URL with a host, or `None` for what the Orca's `new URL` would refuse."""
    try:
        parts = urlsplit(link)
        parts.port  # noqa: B018 -- a port that is no number raises
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname or re.search(r"\s", parts.netloc):
        return None
    return parts


def _normalized(link: str) -> str | None:
    """`host/path` in lower case, with no query or fragment and no tail past a GitHub PR or issue number (or a
    Linear issue key), so `…/pull/12/files#r1` and `…/pull/12` are one."""
    parts = _parse(link)
    if parts is None or parts.hostname is None:
        return None
    segments = [part for part in parts.path.lower().split("/") if part]
    github = next((at for at, part in enumerate(segments) if part in ("pull", "issues")), -1)
    linear = segments.index("issue") if "issue" in segments else -1
    if github != -1 and github + 1 < len(segments) and _NUMBER.fullmatch(segments[github + 1]):
        kept = segments[: github + 2]
    elif linear != -1 and linear + 1 < len(segments):
        kept = segments[: linear + 2]
    else:
        kept = segments
    host = parts.hostname.lower().removeprefix("www.")
    return f"{host}/{'/'.join(kept)}"


def key(title: str, link: str | None) -> str:
    """What makes two suggestions the same: the thing their link names, else their title, in lower case with the
    spaces folded."""
    normalized = _normalized(link) if link else None
    if normalized:
        return f"link:{normalized}"
    return "title:" + re.sub(r"\s+", " ", title.lower()).strip()


def carries_credential(link: str) -> bool:
    """A link with a secret in its text, a user or a password, or a query or fragment parameter that names a
    credential. A link that is no URL counts."""
    if quiet.hide_secrets(link) != link:
        return True
    parts = _parse(link)
    if parts is None:
        return True
    if parts.username or parts.password:
        return True
    # `;` separates parameters as well as `&`: a server that reads it would find the credential there.
    names = [
        unquote_plus(piece.partition("=")[0])
        for text in (parts.query, parts.fragment)
        for piece in _PARAM_SEPARATOR.split(text)
        if piece
    ]
    return any(_CREDENTIAL_PARAM.search(name) for name in names)


def source_of(link: str | None) -> str | None:
    """`github` when the host of the link is GitHub; the Maestro has no other source."""
    parts = _parse(link) if link else None
    host = parts.hostname if parts else None
    return "github" if host == "github.com" or (host or "").endswith(".github.com") else None


# --- Making a suggestion -------------------------------------------------------------------------------------


def _refusal(text: str) -> BotError:
    return BotError("invalid_argument", text)


def _text(value: Any, missing: str, field: str, limit: int) -> str:
    text = value.strip() if isinstance(value, str) else ""
    if not text:
        raise _refusal(missing)
    if len(text) > limit:
        raise _refusal(look_texts.SUGGEST_TOO_LONG.format(field=field, limit=limit))
    return text


def _checked(title: Any, why: Any, ask: Any, link: Any) -> tuple[str, str, str, str | None]:
    """The fields as `bot suggest` takes them: trimmed, the three texts present and not too long, the link (when
    there is one) an http(s) URL of up to 2048 characters. The first thing wrong is the refusal."""
    title = _text(title, look_texts.SUGGEST_TITLE_MISSING, "title", TITLE_MAX)
    why = _text(why, look_texts.SUGGEST_WHY_MISSING, "why", WHY_MAX)
    ask = _text(ask, look_texts.SUGGEST_ASK_MISSING, "ask", ASK_MAX)
    if link is None:
        return title, why, ask, None
    text = link.strip() if isinstance(link, str) else ""
    if len(text) > LINK_MAX:
        raise _refusal(look_texts.SUGGEST_TOO_LONG.format(field="link", limit=LINK_MAX))
    if not _HTTP.match(text):
        raise _refusal(look_texts.SUGGEST_LINK_NOT_HTTP)
    return title, why, ask, text


def suggest(
    conn: sqlite3.Connection, session_id: str, title: Any, why: Any, ask: Any, link: Any, now: int
) -> dict[str, Any]:
    """A look's next step for its owner: `{suggestion: {id, title}}`, or a refusal (`BotError`, code
    `invalid_argument`) in the order of the Orca: the fields; the conversation is no look that is going; the same
    key already in this run; five already in this run; the owner dismissed it in the last 30 days; a credential.
    The same key still open from another look is updated, keeping its `id` and its age."""
    title, why, ask, link = _checked(title, why, ask, link)
    with routines._write(conn):
        run = conn.execute(
            "SELECT bot_id FROM bot_background_runs WHERE session_id = ? AND kind = 'look' AND ended_at IS NULL",
            (session_id,),
        ).fetchone()
        if run is None:
            raise _refusal(look_texts.SUGGEST_NOT_A_LOOK)
        bot_id = run["bot_id"]
        wanted = key(title, link)
        made = [
            row["key"] for row in conn.execute(
                "SELECT key FROM bot_suggestions WHERE bot_id = ? AND run_session_id = ?", (bot_id, session_id)
            )
        ]
        if wanted in made:
            raise _refusal(look_texts.SUGGEST_REPEATED)
        if len(made) >= PER_RUN:
            raise _refusal(look_texts.SUGGEST_FULL.format(max=PER_RUN))
        dismissed = conn.execute(
            "SELECT at FROM bot_suggestion_dismissals WHERE bot_id = ? AND key = ?", (bot_id, wanted)
        ).fetchone()
        if dismissed is not None and now - dismissed["at"] <= DISMISSED_FOR_MS:
            raise _refusal(look_texts.SUGGEST_DISMISSED)
        text = f"{title}\n{why}\n{ask}"
        if quiet.hide_secrets(text) != text or (link is not None and carries_credential(link)):
            raise _refusal(look_texts.SUGGEST_SECRET)
        source = source_of(link)
        earlier = conn.execute(
            "SELECT id FROM bot_suggestions WHERE bot_id = ? AND status = 'open' AND key = ? ORDER BY rowid LIMIT 1",
            (bot_id, wanted),
        ).fetchone()
        if earlier is not None:
            suggestion_id = earlier["id"]
            conn.execute(
                "UPDATE bot_suggestions SET run_session_id = ?, title = ?, why = ?, ask = ?, link = ?, source = ?"
                " WHERE id = ?",
                (session_id, title, why, ask, link, source, suggestion_id),
            )
        else:
            suggestion_id = str(uuid.uuid4())
            conn.execute(
                "INSERT INTO bot_suggestions (id, bot_id, run_session_id, key, title, why, ask, link, source,"
                " status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?)",
                (suggestion_id, bot_id, session_id, wanted, title, why, ask, link, source, now),
            )
    return {"suggestion": {"id": suggestion_id, "title": title}}


# --- The end of a look and the expiry ------------------------------------------------------------------------


def _expire(conn: sqlite3.Connection, bot_id: str, now: int) -> None:
    """The open suggestions past their 3 days become replaced; the resolved ones and the dismissals past 30 days
    go; no more than the newest 200 stay."""
    conn.execute(
        "UPDATE bot_suggestions SET status = 'replaced', resolved_at = ?"
        " WHERE bot_id = ? AND status = 'open' AND ? - created_at > ?",
        (now, bot_id, now, OPEN_FOR_MS),
    )
    conn.execute(
        "DELETE FROM bot_suggestions WHERE bot_id = ? AND status != 'open'"
        " AND ? - COALESCE(resolved_at, created_at) > ?",
        (bot_id, now, DISMISSED_FOR_MS),
    )
    conn.execute(
        "DELETE FROM bot_suggestion_dismissals WHERE bot_id = ? AND ? - at > ?", (bot_id, now, DISMISSED_FOR_MS)
    )
    conn.execute(
        "DELETE FROM bot_suggestions WHERE bot_id = ? AND rowid NOT IN ("
        "SELECT rowid FROM bot_suggestions WHERE bot_id = ? ORDER BY rowid DESC LIMIT ?)",
        (bot_id, bot_id, MAX_SUGGESTIONS),
    )


def end_look(conn: sqlite3.Connection, bot_id: str, run_session_id: str, *, ok: bool, now: int) -> None:
    """A look ended. When it finished well, what other looks left open is replaced by what this one suggested; a
    look that failed only adds. Either way the old is expired."""
    with routines._write(conn):
        if ok:
            conn.execute(
                "UPDATE bot_suggestions SET status = 'replaced', resolved_at = ?"
                " WHERE bot_id = ? AND status = 'open' AND run_session_id != ?",
                (now, bot_id, run_session_id),
            )
        _expire(conn, bot_id, now)


# --- Start and Dismiss ---------------------------------------------------------------------------------------

_NOT_OPEN = {"started": "already_started", "dismissed": "already_dismissed", "replaced": "no_longer_listed"}


def _resolve(conn: sqlite3.Connection, bot_id: str, suggestion_id: str, to: str, now: int) -> str:
    """Move an open suggestion of the bot to `started` or `dismissed`, once. Gives its `ask`."""
    with routines._write(conn):
        row = conn.execute(
            "SELECT * FROM bot_suggestions WHERE id = ? AND bot_id = ?", (suggestion_id, bot_id)
        ).fetchone()
        code = "not_found" if row is None else _NOT_OPEN.get(row["status"])
        if code is not None:
            raise BotError(code, look_texts.SUGGESTION_REFUSALS[code])
        conn.execute(
            "UPDATE bot_suggestions SET status = ?, resolved_at = ? WHERE id = ?", (to, now, suggestion_id)
        )
        if to == "dismissed":
            conn.execute(
                "INSERT OR REPLACE INTO bot_suggestion_dismissals (bot_id, key, title, at) VALUES (?, ?, ?, ?)",
                (bot_id, row["key"], row["title"], now),
            )
        return row["ask"]


def start(conn: sqlite3.Connection, bot_id: str, suggestion_id: str, now: int) -> str:
    """The person starts a suggestion: it is no longer open, and its `ask` is the message for the Home Chat."""
    return _resolve(conn, bot_id, suggestion_id, "started", now)


def dismiss(conn: sqlite3.Connection, bot_id: str, suggestion_id: str, now: int) -> None:
    """The person dismisses a suggestion: the same key is not suggested again for 30 days."""
    _resolve(conn, bot_id, suggestion_id, "dismissed", now)


# --- What the screens and the prompt read --------------------------------------------------------------------


def history(conn: sqlite3.Connection, bot_id: str, now: int) -> dict[str, list[str]]:
    """What the prompt of a look remembers, the newest first: the titles still listed (made in the last 3 days),
    the ones the person started in the last 14 and the ones they dismissed in the last 30."""
    return {
        "open": [
            s["title"] for s in routines.suggestions(conn, bot_id, status="open")
            if s["created_at"] >= now - OPEN_FOR_MS
        ],
        "started": [
            s["title"] for s in routines.suggestions(conn, bot_id, status="started")
            if (s["resolved_at"] or s["created_at"]) >= now - STARTED_RECALL_MS
        ],
        "dismissed": [
            d["title"] for d in routines.dismissals(conn, bot_id) if d["at"] >= now - DISMISSED_FOR_MS
        ],
    }


def _item(row: sqlite3.Row) -> dict[str, Any]:
    item = {"id": row["id"], "title": row["title"], "why": row["why"], "ask": row["ask"]}
    if row["link"]:
        item["link"] = row["link"]
    if row["source"]:
        item["source"] = row["source"]
    item["createdAt"] = row["created_at"]
    return item


def _state(bot: store.Bot, runs: list[dict[str, Any]], now: int, zone: str) -> dict[str, Any]:
    current = next((run for run in runs if run["ended_at"] is None), None)
    last = next((run for run in runs if run["ended_at"] is not None), None)
    state: dict[str, Any] = {"running": current is not None}
    if current is not None:
        state["runSessionId"] = current["session_id"]
    state["seenAt"] = bot.look_seen_at or 0
    if last is not None:
        state["lastLookedAt"] = last["ended_at"]
        state["tookMs"] = last["ended_at"] - (last["started_at"] or last["ended_at"])
        state["lastSessionId"] = last["session_id"]
        if last["error"]:
            state["error"] = last["error"]
            if last["error_code"]:
                state["failure"] = {"code": last["error_code"]}
    next_at = look_schedule.next_at(bot, runs, now, zone)
    if next_at is not None:
        state["nextAt"] = next_at
    state["dueNow"] = current is None and look_schedule.due_now(bot, runs, now, zone)
    return state


def up_next(conn: sqlite3.Connection, bot: store.Bot, now: int, zone: str) -> dict[str, Any] | None:
    """The Suggestions of a bot as the screen draws them: `{state, items}`, the items being the open suggestions
    made in the last 3 days, the oldest first. `None` while the bot's Look around is off."""
    if not routines.look_config(bot)["on"]:
        return None
    rows = conn.execute(
        "SELECT * FROM bot_suggestions WHERE bot_id = ? AND status = 'open' AND created_at >= ? ORDER BY rowid",
        (bot.id, now - OPEN_FOR_MS),
    ).fetchall()
    runs = routines.background_runs(conn, bot.id, "look")
    return {"state": _state(bot, runs, now, zone), "items": [_item(row) for row in rows]}


def _unseen(conn: sqlite3.Connection, bot: store.Bot, now: int) -> int:
    """The open suggestions listed that were made after the person last looked."""
    return conn.execute(
        "SELECT COUNT(*) FROM bot_suggestions WHERE bot_id = ? AND status = 'open' AND created_at >= ?"
        " AND created_at > ?",
        (bot.id, now - OPEN_FOR_MS, bot.look_seen_at or 0),
    ).fetchone()[0]


def unseen(conn: sqlite3.Connection, now: int) -> dict[str, int]:
    """How many new suggestions each bot has, for the bots whose Look around is on and that have any."""
    counts: dict[str, int] = {}
    for bot in store.list_bots(conn):
        if routines.look_config(bot)["on"] and (count := _unseen(conn, bot, now)):
            counts[bot.id] = count
    return counts


def mark_seen(conn: sqlite3.Connection, bot_id: str, now: int) -> bool:
    """The person opened the Suggestions: what exists is no longer new. Writes only when something was new."""
    with routines._write(conn):
        bot = store.get_bot(conn, bot_id)
        if bot is None:
            raise BotError("bot_not_found", store.BOT_NOT_FOUND)
        if not _unseen(conn, bot, now):
            return False
        routines.mark_look_seen(conn, bot_id, now)
        return True
