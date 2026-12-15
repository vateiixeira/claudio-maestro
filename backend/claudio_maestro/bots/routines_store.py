"""The store of the routines of a bot: the Look around and the tidy-up (milestone 51).

Three things live here: the configuration of each routine (a JSON column of `bots`, `NULL` meaning the
defaults), the state their schedules keep (columns of `bots`) and the rows of `bot_background_runs`, one per
session of a Look around or a tidy-up. The rules of the Suggestions (the dedup, the expiry, the dismissals) are
in `bots/suggestions.py`; this module only reads them.

Functions take a connection. A write joins the transaction of the caller or, outside one, opens
`BEGIN IMMEDIATE` for its own length (`_write`), so a read-modify-write is atomic either way. `now` is always
passed in, in the unit of the schedules (ms epoch).
"""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from claudio_maestro import db
from claudio_maestro.bots import store
from claudio_maestro.bots.errors import BotError

BOT_NOT_FOUND = "Bot não encontrado."

# --- The Look around: `{on, every, weekdaysOnly, focus, since?}` ---------------------------------

LOOK_EVERY = ("every-4h", "every-2h", "twice-daily", "mornings")
DEFAULT_LOOK_EVERY = "every-4h"
LOOK_DEFAULTS: dict[str, Any] = {"on": True, "every": DEFAULT_LOOK_EVERY, "weekdaysOnly": True, "focus": ""}

# --- The tidy-up: `{on, every, since?}` ---------------------------------------------------------

TIDY_EVERY = ("night", "week")
DEFAULT_TIDY_EVERY = "night"
TIDY_DEFAULTS: dict[str, Any] = {"on": True, "every": DEFAULT_TIDY_EVERY}

# The state the tidy-up keeps in `bots`, by the name of the column.
_TIDY_STATE = ("tidy_through", "tidy_first_from", "tidy_checked_at", "tidy_last")

# How many runs of each kind a bot keeps (the newest ones).
KEEP_BACKGROUND_RUNS = {"look": 50, "tidy": 30}

_RUN_EXTRA = ("chats", "read_at")


@contextmanager
def _write(conn: sqlite3.Connection) -> Iterator[None]:
    """Join the caller's transaction, or open `BEGIN IMMEDIATE` for the length of one write."""
    if conn.in_transaction:
        yield
    else:
        with db.transaction(conn):
            yield


def _stored(raw: str | None, keys: tuple[str, ...]) -> dict[str, Any]:
    """The JSON column as a dict of the known keys; anything else (NULL, a broken text) is empty."""
    if not raw:
        return {}
    try:
        saved = json.loads(raw)
    except ValueError:
        return {}
    if not isinstance(saved, dict):
        return {}
    return {key: saved[key] for key in keys if key in saved}


def _config(raw: str | None, defaults: dict[str, Any], every: tuple[str, ...], default_every: str) -> dict:
    keys = (*defaults, "since")
    saved = _stored(raw, keys)
    config = {key: saved.get(key, default) for key, default in defaults.items()}
    config["on"] = saved["on"] if type(saved.get("on")) is bool else defaults["on"]
    if "weekdaysOnly" in defaults:
        config["weekdaysOnly"] = (
            saved["weekdaysOnly"] if type(saved.get("weekdaysOnly")) is bool else defaults["weekdaysOnly"]
        )
    if "focus" in defaults:
        config["focus"] = saved["focus"] if isinstance(saved.get("focus"), str) else defaults["focus"]
    config["every"] = saved["every"] if saved.get("every") in every else default_every
    if isinstance(saved.get("since"), int) and type(saved["since"]) is not bool:
        config["since"] = saved["since"]
    return config


def look_config(bot: Any) -> dict:
    """The Look around of a bot: its saved fields over the defaults. An unknown `every` reads as `every-4h`."""
    return _config(bot.look_around, LOOK_DEFAULTS, LOOK_EVERY, DEFAULT_LOOK_EVERY)


def tidy_config(bot: Any) -> dict:
    """The tidy-up of a bot: its saved fields over the defaults. An unknown `every` reads as `night`."""
    return _config(bot.tidy_up, TIDY_DEFAULTS, TIDY_EVERY, DEFAULT_TIDY_EVERY)


def _patch(
    conn: sqlite3.Connection,
    bot_id: str,
    column: str,
    patch: dict,
    now: int,
    defaults: dict[str, Any],
    every: tuple[str, ...],
    default_every: str,
) -> dict:
    with _write(conn):
        row = conn.execute(f"SELECT {column} FROM bots WHERE id = ?", (bot_id,)).fetchone()
        if row is None:
            raise BotError("not_found", BOT_NOT_FOUND)
        keys = (*defaults, "since")
        stored = _stored(row[column], keys)
        before = _config(row[column], defaults, every, default_every)
        for key in defaults:
            if key in patch:
                value = patch[key]
                stored[key] = "" if key == "focus" and value is None else value
        after = _config(json.dumps(stored), defaults, every, default_every)
        if after["on"] and not before["on"]:
            stored["since"] = now
        conn.execute(f"UPDATE bots SET {column} = ? WHERE id = ?", (json.dumps(stored), bot_id))
        return _config(json.dumps(stored), defaults, every, default_every)


def patch_look(conn: sqlite3.Connection, bot_id: str, patch: dict, now: int) -> dict:
    """Save only the fields of `patch` (`on`, `every`, `weekdaysOnly`, `focus`) and return the new
    configuration. Turning it from off to on stamps `since = now`."""
    return _patch(conn, bot_id, "look_around", patch, now, LOOK_DEFAULTS, LOOK_EVERY, DEFAULT_LOOK_EVERY)


def patch_tidy(conn: sqlite3.Connection, bot_id: str, patch: dict, now: int) -> dict:
    """The same for the tidy-up (`on`, `every`)."""
    return _patch(conn, bot_id, "tidy_up", patch, now, TIDY_DEFAULTS, TIDY_EVERY, DEFAULT_TIDY_EVERY)


def arm_look(conn: sqlite3.Connection, bot_id: str, now: int) -> None:
    """Start the schedule of a bot: the first call stamps `look_armed_at`, the later ones keep it."""
    with _write(conn):
        conn.execute("UPDATE bots SET look_armed_at = COALESCE(look_armed_at, ?) WHERE id = ?", (now, bot_id))


def mark_look_seen(conn: sqlite3.Connection, bot_id: str, now: int) -> None:
    """The person opened the Suggestions: what was made until now is no longer new."""
    with _write(conn):
        conn.execute("UPDATE bots SET look_seen_at = ? WHERE id = ?", (now, bot_id))


def set_tidy_state(conn: sqlite3.Connection, bot_id: str, **fields: Any) -> None:
    """Save only the state fields sent (`tidy_through`, `tidy_first_from`, `tidy_checked_at`, `tidy_last`).
    `tidy_last` is a dict (saved as JSON) or `None`."""
    unknown = set(fields) - set(_TIDY_STATE)
    if unknown:
        raise ValueError(f"campo de estado desconhecido: {', '.join(sorted(unknown))}")
    if not fields:
        return
    values = {
        name: json.dumps(value) if name == "tidy_last" and value is not None else value
        for name, value in fields.items()
    }
    sets = ", ".join(f"{name} = ?" for name in values)
    with _write(conn):
        conn.execute(f"UPDATE bots SET {sets} WHERE id = ?", (*values.values(), bot_id))


# --- The background runs -----------------------------------------------------------------------


def _run(row: sqlite3.Row) -> dict:
    run = dict(row)
    run["scheduled"] = bool(run["scheduled"])
    run["alerted"] = bool(run["alerted"])
    return run


def begin_background_run(
    conn: sqlite3.Connection, bot_id: str, kind: str, session_id: str, *, scheduled: bool, now: int
) -> int:
    """Record a run that starts now and drop the oldest ones of that bot and kind past the limit."""
    with _write(conn):
        cursor = conn.execute(
            "INSERT INTO bot_background_runs (bot_id, kind, session_id, scheduled, started_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (bot_id, kind, session_id, int(scheduled), now),
        )
        run_id = cursor.lastrowid
        assert run_id is not None
        prune_background_runs(conn, bot_id, kind, KEEP_BACKGROUND_RUNS[kind])
    return run_id


def end_background_run(
    conn: sqlite3.Connection,
    run_id: int,
    *,
    now: int,
    error: str | None = None,
    error_code: str | None = None,
    alerted: bool = False,
    **extra: Any,
) -> None:
    """Close a run, with the text and the code of its failure when it failed. `extra` may carry `chats` (what
    a tidy-up read) and `read_at`."""
    unknown = set(extra) - set(_RUN_EXTRA)
    if unknown:
        raise ValueError(f"campo de run desconhecido: {', '.join(sorted(unknown))}")
    values: dict[str, Any] = {
        "ended_at": now, "error": error, "error_code": error_code, "alerted": int(alerted), **extra,
    }
    sets = ", ".join(f"{name} = ?" for name in values)
    with _write(conn):
        conn.execute(f"UPDATE bot_background_runs SET {sets} WHERE id = ?", (*values.values(), run_id))


def background_runs(conn: sqlite3.Connection, bot_id: str, kind: str) -> list[dict]:
    """The runs of a bot of one kind, the newest first."""
    rows = conn.execute(
        "SELECT * FROM bot_background_runs WHERE bot_id = ? AND kind = ? ORDER BY id DESC", (bot_id, kind)
    ).fetchall()
    return [_run(row) for row in rows]


def prune_background_runs(conn: sqlite3.Connection, bot_id: str, kind: str, keep: int) -> None:
    """Keep the `keep` newest runs of a bot and kind."""
    with _write(conn):
        conn.execute(
            "DELETE FROM bot_background_runs WHERE bot_id = ? AND kind = ? AND id NOT IN ("
            "SELECT id FROM bot_background_runs WHERE bot_id = ? AND kind = ? ORDER BY id DESC LIMIT ?)",
            (bot_id, kind, bot_id, kind, keep),
        )


def background_of(conn: sqlite3.Connection, session_id: str) -> tuple[str, str] | None:
    """`(bot_id, kind)` when the session is a Look around or a tidy-up, else `None`. A run the pruning dropped
    is still found by `sessions.background` and the bot whose folder the session lives in."""
    row = conn.execute(
        "SELECT bot_id, kind FROM bot_background_runs WHERE session_id = ?", (session_id,)
    ).fetchone()
    if row:
        return row["bot_id"], row["kind"]
    session = conn.execute("SELECT background FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
    if session is None or session["background"] is None:
        return None
    bot = store.bot_of_session(conn, session_id)
    return (bot.id, session["background"]) if bot else None


# --- The Suggestions (read only; the rules are in `bots/suggestions.py`) --------------------------


def suggestions(conn: sqlite3.Connection, bot_id: str, *, status: str | None = None) -> list[dict]:
    """The suggestions of a bot, the newest first, optionally of one status."""
    sql = "SELECT * FROM bot_suggestions WHERE bot_id = ?"
    params: list[Any] = [bot_id]
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    rows = conn.execute(sql + " ORDER BY created_at DESC, rowid DESC", params).fetchall()
    return [dict(row) for row in rows]


def dismissals(conn: sqlite3.Connection, bot_id: str) -> list[dict]:
    """What the person dismissed, the newest first."""
    rows = conn.execute(
        "SELECT * FROM bot_suggestion_dismissals WHERE bot_id = ? ORDER BY at DESC, key", (bot_id,)
    ).fetchall()
    return [dict(row) for row in rows]
