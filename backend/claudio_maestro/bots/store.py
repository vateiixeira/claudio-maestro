"""The registry of the bots: one row per bot in `bots`, the hidden project it lives in, and the
person's settings for bots (`bots_settings` in `app_state`).

Functions take a connection and leave the transaction to the caller, except `update_bot`,
`insert_bot` and `save_bots_settings`, which are one statement or one savepoint-safe write.
"""

import json
import re
import secrets
import sqlite3
import time
import unicodedata
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from claudio_maestro import db, projects
from claudio_maestro.bots.errors import BotError

Clock = Callable[[], float]

DEFAULT_NOTIFICATIONS: dict[str, bool] = {
    "needsPermission": True,
    "taskComplete": True,
    "couldNotFinish": True,
    "muted": False,
}

# The Orca's mascots (ids never change). S2 is retired: kept for old bots, not offered.
MASCOTS = (
    "A1", "B1", "D1", "E1", "F1", "G1", "H1", "H2", "I1", "J1",
    "K2", "L2", "M1", "N1", "O1", "P3", "Q1", "R3", "S2", "T1",
)
PICKABLE_MASCOTS = tuple(mascot for mascot in MASCOTS if mascot != "S2")

# The tile colors, in the order the Orca lists them: Sky, White, Lavender, Pink, Peach, Butter,
# Sage, Mint, Slate, Graphite, Ink.
COLORS = (
    "#b3dbf4", "#ffffff", "#c9b8e8", "#f4c4cf", "#f8cfa8", "#f6e3a1",
    "#c5dfb5", "#b5e3d8", "#8fa3b8", "#3a3f4b", "#1f2126",
)
DEFAULT_COLOR = "#b3dbf4"

NAME_MAX_LENGTH = 64
NAME_TAKEN = "Já existe outro bot com esse nome."
NAME_EMPTY = "Dê um nome ao bot."
NAME_TOO_LONG = "O nome vai até 64 caracteres."
NAME_CONTROL = "O nome não pode ter caracteres de controle."
BOT_NOT_FOUND = "Bot não encontrado."
MASCOT_INVALID = "Escolha um dos mascotes da lista."
COLOR_INVALID = "A cor precisa ser um valor #rrggbb, em minúsculas."
NOTIFICATIONS_INVALID = (
    "As notificações precisam ter needsPermission, taskComplete, couldNotFinish e muted, "
    "cada uma verdadeira ou falsa."
)
FOLDER_TAKEN = "Esta pasta já pertence a outro bot."
PROJECT_MISSING = "Projeto inexistente."
LINKED_PROJECT_INVALID = "Escolha um projeto da lista."

_COLOR_RE = re.compile(r"#[0-9a-f]{6}")

_EDITABLE = {
    "name", "mascot", "color", "paused", "model", "effort", "permission_mode", "notifications",
    "sidebar_order", "chat_session_id", "first_run", "kickoff_retried", "items_stale",
    "items_seen", "memory_snapshot", "linked_project_id",
}
_BOOLEANS = {"paused", "first_run", "kickoff_retried"}

_SELECT = (
    "SELECT b.*, p.path AS project_path FROM bots b JOIN projects p ON p.id = b.project_id"
)


@dataclass(frozen=True)
class Bot:
    id: str
    name: str
    name_key: str
    folder: str
    project_id: int
    project_path: str
    mascot: str
    color: str
    paused: bool
    model: str | None
    effort: str | None
    permission_mode: str | None
    notifications: dict
    sidebar_order: int | None
    chat_session_id: str | None
    first_run: bool
    kickoff_retried: bool
    items_stale: str
    items_seen: int
    memory_snapshot: str | None
    created_at: int
    updated_at: int
    # The routines (milestone 51): the raw JSON of the configuration (`routines_store.look_config` and
    # `tidy_config` read it) and the state the schedules keep.
    look_around: str | None = None
    look_armed_at: int | None = None
    look_seen_at: int | None = None
    tidy_up: str | None = None
    tidy_through: int | None = None
    tidy_first_from: int | None = None
    tidy_checked_at: int | None = None
    tidy_last: str | None = None
    # The project of the person the bot works on; None for a generic bot.
    linked_project_id: int | None = None


def _notifications(raw: str) -> dict:
    try:
        saved = json.loads(raw)
    except ValueError:
        saved = None
    saved = saved if isinstance(saved, dict) else {}
    return {
        key: saved[key] if type(saved.get(key)) is bool else default
        for key, default in DEFAULT_NOTIFICATIONS.items()
    }


def _from_row(row: sqlite3.Row) -> Bot:
    return Bot(
        id=row["id"],
        name=row["name"],
        name_key=row["name_key"],
        folder=row["folder"],
        project_id=row["project_id"],
        project_path=row["project_path"],
        mascot=row["mascot"],
        color=row["color"],
        paused=bool(row["paused"]),
        model=row["model"],
        effort=row["effort"],
        permission_mode=row["permission_mode"],
        notifications=_notifications(row["notifications"]),
        sidebar_order=row["sidebar_order"],
        chat_session_id=row["chat_session_id"],
        first_run=bool(row["first_run"]),
        kickoff_retried=bool(row["kickoff_retried"]),
        items_stale=row["items_stale"],
        items_seen=row["items_seen"],
        memory_snapshot=row["memory_snapshot"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        look_around=row["look_around"],
        look_armed_at=row["look_armed_at"],
        look_seen_at=row["look_seen_at"],
        tidy_up=row["tidy_up"],
        tidy_through=row["tidy_through"],
        tidy_first_from=row["tidy_first_from"],
        tidy_checked_at=row["tidy_checked_at"],
        tidy_last=row["tidy_last"],
        linked_project_id=row["linked_project_id"],
    )


def validate_name(name: str) -> str:
    """The name trimmed, or a `BotError("invalid_argument")` saying what is wrong with it."""
    trimmed = name.strip()
    if not trimmed:
        raise BotError("invalid_argument", NAME_EMPTY)
    if len(trimmed) > NAME_MAX_LENGTH:
        raise BotError("invalid_argument", NAME_TOO_LONG)
    if any(unicodedata.category(char).startswith("C") for char in trimmed):
        raise BotError("invalid_argument", NAME_CONTROL)
    return trimmed


def validate_mascot(mascot: Any, *, keeping: str | None = None) -> str:
    """`mascot` when a new bot may have it. The retired S2 is only for a bot that already has it
    (`keeping`)."""
    if mascot in PICKABLE_MASCOTS or (mascot in MASCOTS and mascot == keeping):
        return mascot
    raise BotError("invalid_argument", MASCOT_INVALID)


def validate_color(color: Any) -> str:
    """Any `#rrggbb` in lowercase (the Orca's rule); the palette only lists suggestions."""
    if not isinstance(color, str) or _COLOR_RE.fullmatch(color) is None:
        raise BotError("invalid_argument", COLOR_INVALID)
    return color


def validate_notifications(notifications: Any) -> dict:
    if (
        not isinstance(notifications, dict)
        or set(notifications) != set(DEFAULT_NOTIFICATIONS)
        or any(type(value) is not bool for value in notifications.values())
    ):
        raise BotError("invalid_argument", NOTIFICATIONS_INVALID)
    return notifications


def validate_linked_project(conn: sqlite3.Connection, project_id: Any) -> int | None:
    """None, or the id of an ordinary registered project: not "Sem projeto", not the folder of a
    bot. To be called in the transaction that writes it."""
    if project_id is None:
        return None
    # SQLite's integers are 64 bits: a larger one would fail to bind instead of matching nothing.
    if type(project_id) is int and 0 < project_id < 2**63:
        row = conn.execute("SELECT kind FROM projects WHERE id = ?", (project_id,)).fetchone()
        if row is not None and row["kind"] == projects.REGULAR_KIND:
            return project_id
    raise BotError("invalid_argument", LINKED_PROJECT_INVALID)


def name_key(name: str) -> str:
    return name.casefold()


def free_name(conn: sqlite3.Connection, base: str = "Novo bot") -> str:
    """`base`, or `base 2`, `base 3`... the first no bot has (case aside)."""
    taken = {row["name_key"] for row in conn.execute("SELECT name_key FROM bots")}
    candidate, number = base, 1
    while name_key(candidate) in taken:
        number += 1
        candidate = f"{base} {number}"
    return candidate


def _name_in_use(conn: sqlite3.Connection, key: str, *, except_id: str | None = None) -> bool:
    row = conn.execute(
        "SELECT id FROM bots WHERE name_key = ? AND id != ?", (key, except_id or "")
    ).fetchone()
    return row is not None


def _integrity_error(exc: sqlite3.IntegrityError) -> BotError:
    """What a constraint failed on, in words: a writer may take the name or the folder between
    the check and the write."""
    reason = str(exc)
    if "bots.name_key" in reason:
        return BotError("invalid_argument", NAME_TAKEN)
    if "bots.folder" in reason or "bots.project_id" in reason:
        return BotError("invalid_argument", FOLDER_TAKEN)
    if "FOREIGN KEY" in reason:
        return BotError("invalid_argument", PROJECT_MISSING)
    raise exc


def insert_bot(
    conn: sqlite3.Connection,
    *,
    name: str,
    folder: str,
    project_id: int,
    mascot: str,
    color: str,
    model: str | None,
    effort: str | None,
    permission_mode: str | None,
    linked_project_id: int | None = None,
    clock: Clock = time.time,
) -> Bot:
    name = validate_name(name)
    validate_mascot(mascot)
    validate_color(color)
    key = name_key(name)
    if _name_in_use(conn, key):
        raise BotError("invalid_argument", NAME_TAKEN)
    validate_linked_project(conn, linked_project_id)
    bot_id = f"bot_{secrets.token_hex(6)}"
    now = int(clock())
    try:
        conn.execute(
            "INSERT INTO bots (id, name, name_key, folder, project_id, mascot, color, model,"
            " effort, permission_mode, notifications, linked_project_id, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (bot_id, name, key, folder, project_id, mascot, color, model, effort,
             permission_mode, json.dumps(DEFAULT_NOTIFICATIONS), linked_project_id, now, now),
        )
    except sqlite3.IntegrityError as exc:
        raise _integrity_error(exc) from exc
    bot = get_bot(conn, bot_id)
    assert bot is not None
    return bot


def get_bot(conn: sqlite3.Connection, bot_id: str) -> Bot | None:
    row = conn.execute(f"{_SELECT} WHERE b.id = ?", (bot_id,)).fetchone()
    return _from_row(row) if row else None


def find_bot(conn: sqlite3.Connection, ref: str) -> Bot | None:
    """The bot whose id is `ref`, or else the one named `ref` (case aside)."""
    return get_bot(conn, ref) or _one(conn, "b.name_key = ?", name_key(ref.strip()))


def _one(conn: sqlite3.Connection, where: str, *params: Any) -> Bot | None:
    row = conn.execute(f"{_SELECT} WHERE {where}", params).fetchone()
    return _from_row(row) if row else None


def bot_of_project(conn: sqlite3.Connection, project_id: int) -> Bot | None:
    return _one(conn, "b.project_id = ?", project_id)


def bot_of_session(conn: sqlite3.Connection, session_id: str) -> Bot | None:
    """The bot whose folder the conversation lives in; `None` for any other conversation."""
    return _one(
        conn,
        "b.project_id = (SELECT project_id FROM sessions WHERE session_id = ?)",
        session_id,
    )


def list_bots(conn: sqlite3.Connection) -> list[Bot]:
    """The sidebar order: bots the person placed first (`sidebar_order`), then the newest."""
    rows = conn.execute(
        f"{_SELECT} ORDER BY b.sidebar_order IS NULL, b.sidebar_order, b.created_at DESC, b.id"
    ).fetchall()
    return [_from_row(row) for row in rows]


def update_bot(
    conn: sqlite3.Connection, bot_id: str, *, clock: Clock = time.time, **fields: Any
) -> Bot:
    """Change the editable columns of a bot. `name` also moves `name_key`."""
    unknown = set(fields) - _EDITABLE
    if unknown:
        raise ValueError(f"Campo que não pode ser alterado: {', '.join(sorted(unknown))}.")
    current = get_bot(conn, bot_id)
    if current is None:
        raise BotError("bot_not_found", BOT_NOT_FOUND)
    values: dict[str, Any] = {}
    for column, value in fields.items():
        if column == "mascot":
            validate_mascot(value, keeping=current.mascot)
        elif column == "color":
            validate_color(value)
        elif column == "linked_project_id":
            value = validate_linked_project(conn, value)
        elif column == "name":
            value = validate_name(value)
            if _name_in_use(conn, name_key(value), except_id=bot_id):
                raise BotError("invalid_argument", NAME_TAKEN)
            values["name_key"] = name_key(value)
        elif column in _BOOLEANS:
            value = int(bool(value))
        elif column == "notifications":
            value = json.dumps(validate_notifications(value))
        values[column] = value
    values["updated_at"] = int(clock())
    assignments = ", ".join(f"{column} = ?" for column in values)
    try:
        conn.execute(f"UPDATE bots SET {assignments} WHERE id = ?", (*values.values(), bot_id))
    except sqlite3.IntegrityError as exc:
        raise _integrity_error(exc) from exc
    bot = get_bot(conn, bot_id)
    assert bot is not None
    return bot


def delete_bot_row(conn: sqlite3.Connection, bot_id: str) -> None:
    """Forget the bot. Its hidden project row and its folder stay (the caller removes them)."""
    conn.execute("DELETE FROM bots WHERE id = ?", (bot_id,))


BOTS_SETTINGS_KEY = "bots_settings"
OPTION_INVALID = "A opção precisa ser verdadeiro ou falso."
SETTINGS_UNKNOWN = "Configuração desconhecida: {name}."


@dataclass(frozen=True)
class BotsSettings:
    """What the person tunes in the preferences: whether bots are on, the new-Home-Chat prompt and the
    confirmation before an automation is deleted."""

    enabled: bool = True
    confirm_new_home: bool = True
    confirm_delete_automation: bool = True


def _settings_from(saved: dict) -> BotsSettings:
    defaults = BotsSettings().__dict__
    return BotsSettings(**{
        name: saved[name] if type(saved.get(name)) is bool else default
        for name, default in defaults.items()
    })


def _saved(conn: sqlite3.Connection) -> dict:
    row = conn.execute("SELECT value FROM app_state WHERE key = ?", (BOTS_SETTINGS_KEY,)).fetchone()
    try:
        saved = json.loads(row["value"]) if row else {}
    except ValueError:
        saved = {}
    return saved if isinstance(saved, dict) else {}


def bots_enabled(conn: sqlite3.Connection) -> bool:
    """Whether bots are on, read on the caller's connection (inside its transaction)."""
    return _settings_from(_saved(conn)).enabled


def load_bots_settings(db_path: Path) -> BotsSettings:
    """The settings saved under `bots_settings` in `app_state`; anything missing or of the wrong
    type keeps its default."""
    try:
        with closing(db.connect(db_path)) as conn:
            return _settings_from(_saved(conn))
    except (sqlite3.Error, OSError, TypeError):
        return BotsSettings()


def save_bots_settings(conn: sqlite3.Connection, changes: dict[str, Any]) -> BotsSettings:
    """Save `changes` over the settings in force (the caller commits) and return the result.

    Only the booleans of `BotsSettings` exist; another name, or a non-boolean value, is a `ValueError`
    whose message is for the person."""
    for name, value in changes.items():
        if name not in BotsSettings.__dataclass_fields__:
            raise ValueError(SETTINGS_UNKNOWN.format(name=name))
        if type(value) is not bool:
            raise ValueError(OPTION_INVALID)
    current = _settings_from(_saved(conn))
    merged = BotsSettings(**{**current.__dict__, **changes})
    conn.execute(
        "INSERT INTO app_state (key, value) VALUES (?, ?)"
        " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (BOTS_SETTINGS_KEY, json.dumps(merged.__dict__)),
    )
    return merged
