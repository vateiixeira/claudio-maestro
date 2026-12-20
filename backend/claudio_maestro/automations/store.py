"""The automations and their runs in SQLite.

Ported from the Orca's `automation-definition-operations.ts`, `automation-run-operations.ts`,
`automation-run-retention.ts`, `automation-run-cursor.ts`, `automation-run-update-guard.ts` and
`automation-run-occurrence-folding.ts` (reference G 2, 13).

Every write joins the caller's transaction (`db.transaction`, `BEGIN IMMEDIATE`) and opens one itself
when there is none, so a function never leaves a half-written run. The JSON columns come back decoded
(`precheck`, `bot_target`, `on_rules`, `once`, `precheck_result`, `error_params`, `event`), the 0/1
columns as booleans (`enabled`, `reuse_session`, `timezone_explicit`, `sent_again`); `output_snapshot`
is plain text. Timestamps are ms epoch, as the callers' clocks give them.
"""

import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from claudio_maestro import db
from claudio_maestro.automations import events, texts

RUN_STATUSES = (
    "pending",
    "dispatching",
    "dispatched",
    "completed",
    "skipped_precheck",
    "skipped_missed",
    "skipped_unavailable",
    "skipped_needs_interactive_auth",
    "dispatch_failed",
)
FINAL_STATUSES = (
    "completed",
    "skipped_precheck",
    "skipped_missed",
    "skipped_unavailable",
    "skipped_needs_interactive_auth",
    "dispatch_failed",
)
MAX_RUNS_PER_AUTOMATION = 100
MAX_PAGE = 100

# The only skips that fold a repeat into the last row (reference G 13.4).
_FOLDING_STATUSES = ("skipped_unavailable", "skipped_missed")
_FOLDING_TRIGGERS = ("scheduled", "event")

_AUTOMATION_JSON = ("precheck", "bot_target", "on_rules", "once")
_AUTOMATION_BOOLS = ("reuse_session", "timezone_explicit", "enabled")
_AUTOMATION_COLUMNS = frozenset({
    "id", "creation_key", "name", "prompt", "precheck", "bot_id", "bot_target", "on_rules", "once",
    "project_id", "workspace_path", "reuse_session", "model", "effort", "timezone",
    "timezone_explicit", "rrule", "dtstart", "enabled", "next_run_at", "last_run_at",
    "missed_run_grace_minutes", "cancelled_wait_at", "created_at", "updated_at",
})
_RUN_JSON = ("precheck_result", "error_params", "event", "place")
_RUN_BOOLS = ("sent_again",)
# What `update_run` may write: the identity (`id`, `automation_id`, `run_number`, `created_at`) is fixed.
_RUN_UPDATABLE = frozenset({
    "title", "scheduled_for", "status", "session_id", "message_id", "output_snapshot",
    "precheck_result", "error", "error_code", "error_params", "event", "occurrence_count",
    "last_occurrence_at", "sent_again", "started_at", "dispatched_at", "turn_ended_at",
})


class AutomationNotFound(LookupError):
    pass


class RunNotFound(LookupError):
    pass


@contextmanager
def _write(conn: sqlite3.Connection) -> Iterator[None]:
    """Join the caller's transaction, or open `BEGIN IMMEDIATE` for the length of one write."""
    if conn.in_transaction:
        yield
    else:
        with db.transaction(conn):
            yield


def _encode(column: str, value: Any, json_columns: tuple[str, ...], bool_columns: tuple[str, ...]) -> Any:
    if column in json_columns:
        return None if value is None else json.dumps(value, separators=(",", ":"), ensure_ascii=False)
    if column in bool_columns:
        return int(bool(value))
    return value


def _decode(row: sqlite3.Row, json_columns: tuple[str, ...], bool_columns: tuple[str, ...]) -> dict:
    out = dict(row)
    for column in json_columns:
        if out[column] is not None:
            out[column] = json.loads(out[column])
    for column in bool_columns:
        out[column] = bool(out[column])
    return out


def _automation(row: sqlite3.Row | None) -> dict | None:
    return None if row is None else _decode(row, _AUTOMATION_JSON, _AUTOMATION_BOOLS)


def _run(row: sqlite3.Row | None) -> dict | None:
    return None if row is None else _decode(row, _RUN_JSON, _RUN_BOOLS)


def _check_columns(columns: Any, allowed: frozenset[str], what: str) -> None:
    unknown = set(columns) - allowed
    if unknown:
        raise ValueError(f"unknown {what} column: {', '.join(sorted(unknown))}")


# --- The automations ------------------------------------------------------------------------------


def get_automation(conn: sqlite3.Connection, automation_id: str) -> dict | None:
    return _automation(conn.execute("SELECT * FROM automations WHERE id = ?", (automation_id,)).fetchone())


def list_automations(conn: sqlite3.Connection) -> list[dict]:
    """In the order of the tick: by name, ignoring case (reference G 2.5)."""
    rows = conn.execute("SELECT * FROM automations ORDER BY name COLLATE NOCASE, id").fetchall()
    return [_decode(row, _AUTOMATION_JSON, _AUTOMATION_BOOLS) for row in rows]


def insert_automation(conn: sqlite3.Connection, row: dict, *, now: int) -> dict:
    """`id` (a uuid), `created_at` and `updated_at` (`now`) default; the caller's clock gives `now`."""
    _check_columns(row, _AUTOMATION_COLUMNS, "automation")
    values = dict(row)
    values.setdefault("id", str(uuid.uuid4()))
    values.setdefault("created_at", now)
    values.setdefault("updated_at", values["created_at"])
    columns = list(values)
    with _write(conn):
        conn.execute(
            f"INSERT INTO automations ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
            [_encode(c, values[c], _AUTOMATION_JSON, _AUTOMATION_BOOLS) for c in columns],
        )
    return get_automation(conn, values["id"])  # type: ignore[return-value]


def update_automation(conn: sqlite3.Connection, automation_id: str, changes: dict, *, now: int) -> dict:
    """A shallow merge: a key set to None clears the column. `updated_at` is `changes`' or `now`."""
    _check_columns(changes, _AUTOMATION_COLUMNS - {"id", "created_at"}, "automation")
    values = dict(changes)
    values.setdefault("updated_at", now)
    columns = list(values)
    with _write(conn):
        cursor = conn.execute(
            f"UPDATE automations SET {', '.join(f'{c} = ?' for c in columns)} WHERE id = ?",
            [*[_encode(c, values[c], _AUTOMATION_JSON, _AUTOMATION_BOOLS) for c in columns], automation_id],
        )
        if cursor.rowcount == 0:
            raise AutomationNotFound(automation_id)
    return get_automation(conn, automation_id)  # type: ignore[return-value]


def advance_next_run(conn: sqlite3.Connection, automation_id: str, expected: int | None, following: int) -> bool:
    """The scheduler moves `next_run_at` on, only while it is still the `expected` one it read: an edit made
    meanwhile (a route, an RPC) is not overwritten. `updated_at` stays. Whether it moved."""
    with _write(conn):
        cursor = conn.execute(
            "UPDATE automations SET next_run_at = ? WHERE id = ? AND next_run_at IS ?",
            (following, automation_id, expected),
        )
    return cursor.rowcount == 1


def delete_automation(conn: sqlite3.Connection, automation_id: str) -> None:
    """Removes the automation and all its runs (reference G 2.4)."""
    with _write(conn):
        conn.execute("DELETE FROM automation_runs WHERE automation_id = ?", (automation_id,))
        conn.execute("DELETE FROM automations WHERE id = ?", (automation_id,))


# --- The runs -------------------------------------------------------------------------------------


def get_run(conn: sqlite3.Connection, run_id: str) -> dict | None:
    return _run(conn.execute("SELECT * FROM automation_runs WHERE id = ?", (run_id,)).fetchone())


def _touch(conn: sqlite3.Connection, automation_id: str, now: int) -> None:
    conn.execute(
        "UPDATE automations SET last_run_at = ?, updated_at = ? WHERE id = ?", (now, now, automation_id)
    )


def _prune(conn: sqlite3.Connection, automation_id: str) -> None:
    """Keep the newest 100 final runs of the automation; a run still going is never evicted."""
    marks = ", ".join("?" * len(FINAL_STATUSES))
    conn.execute(
        f"""
        DELETE FROM automation_runs WHERE id IN (
          SELECT id FROM automation_runs
          WHERE automation_id = ? AND status IN ({marks})
          ORDER BY created_at DESC, scheduled_for DESC, rowid DESC
          LIMIT -1 OFFSET ?
        )
        """,
        [automation_id, *FINAL_STATUSES, MAX_RUNS_PER_AUTOMATION],
    )


def _next_run_number(conn: sqlite3.Connection, automation_id: str) -> int:
    """`max(numbers of the retained runs, their count) + 1`: unique even after pruning."""
    top, total = conn.execute(
        "SELECT COALESCE(MAX(run_number), 0), COUNT(*) FROM automation_runs WHERE automation_id = ?",
        (automation_id,),
    ).fetchone()
    return max(top, total) + 1


def _insert_run(
    conn: sqlite3.Connection, automation: dict, *, trigger: str, scheduled_for: int | None,
    event: dict | None, now: int, extra: dict | None = None,
) -> dict:
    number = _next_run_number(conn, automation["id"])
    values = {
        "id": str(uuid.uuid4()),
        "automation_id": automation["id"],
        "run_number": number,
        "title": texts.RUN_TITLE.format(name=automation["name"], number=number),
        "scheduled_for": scheduled_for,
        "trigger": trigger,
        "event": event,
        "created_at": now,
        **(extra or {}),
    }
    columns = list(values)
    conn.execute(
        f"INSERT INTO automation_runs ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
        [_encode(c, values[c], _RUN_JSON, _RUN_BOOLS) for c in columns],
    )
    _touch(conn, automation["id"], now)
    _prune(conn, automation["id"])
    return get_run(conn, values["id"])  # type: ignore[return-value]


def _existing_occurrence(conn: sqlite3.Connection, automation_id: str, scheduled_for: int) -> dict | None:
    return _run(conn.execute(
        "SELECT * FROM automation_runs WHERE automation_id = ? AND trigger = 'scheduled'"
        " AND scheduled_for = ?", (automation_id, scheduled_for),
    ).fetchone())


def create_run(
    conn: sqlite3.Connection, automation: dict, *, trigger: str, scheduled_for: int,
    event: dict | None = None, place: dict | None = None, now: int,
) -> tuple[dict, bool]:
    """A pending run, and True. When the occurrence already has a scheduled run: that row and False.

    The dedupe is what makes the tick idempotent (reference G 13.3): only `scheduled` runs are keyed
    by `scheduled_for`; a manual or event run always makes a row.
    """
    with _write(conn):
        if trigger == "scheduled":
            existing = _existing_occurrence(conn, automation["id"], scheduled_for)
            if existing is not None:
                return existing, False
        return _insert_run(
            conn, automation, trigger=trigger, scheduled_for=scheduled_for, event=event, now=now,
            extra={"place": place} if place is not None else None,
        ), True


def event_active_runs(conn: sqlite3.Connection, automation_id: str) -> dict[str, dict]:
    rows = conn.execute(
        "SELECT * FROM automation_runs WHERE automation_id = ? AND trigger = 'event'"
        " AND status IN ('pending', 'dispatching', 'dispatched') ORDER BY run_number", (automation_id,),
    )
    active = {}
    for row in rows:
        run = _decode(row, _RUN_JSON, _RUN_BOOLS)
        subject = (run["event"] or {}).get("subject")
        if subject:
            active[events.grouping_key(run["event"])] = run
    return active


def wait_claimed(conn: sqlite3.Connection, automation_id: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM automation_runs WHERE automation_id = ? AND trigger != 'manual'"
        " AND status NOT GLOB 'skipped_*' LIMIT 1", (automation_id,),
    ).fetchone() is not None


def requeue_event(conn: sqlite3.Connection, run: dict) -> None:
    """Restore a wake refused because the bot paused. Keep the receipt so the
    next read of the same event cannot enqueue a second copy."""
    event = run.get("event") or {}
    for item in event.get("batch") or [event]:
        if item.get("source") == "github" and item.get("triggerId") and item.get("deliveryId"):
            conn.execute(
                "INSERT OR IGNORE INTO github_pending(automation_id,rule_id,delivery_id,event,occurred_at)"
                " VALUES(?,?,?,?,?)",
                (run["automation_id"], item["triggerId"], item["deliveryId"], json.dumps(item), item["occurredAt"]),
            )


def fold_event(conn: sqlite3.Connection, run: dict, event: dict, rule_id: str, *, now: int) -> dict:
    """Fold a state change into its subject's active run, keeping the original destination."""
    current = run["event"]
    latest = max(current["occurredAt"], event["occurredAt"])
    incoming = {**event, "key": event["deliveryId"], "triggerId": rule_id}
    # Keep conversation messages verbatim. Only state transitions supersede
    # each other, and only the newest state needs to appear in the prompt.
    items = current.get("batch") or [current]
    conversation = [item for item in items if item["event"] in events.CONVERSATION_EVENTS]
    states = [item for item in items if item["event"] not in events.CONVERSATION_EVENTS]
    state = max([*states, incoming], key=lambda item: item["occurredAt"])
    batch = sorted([*conversation, state], key=lambda item: item["occurredAt"])
    snapshot = {**batch[-1], "key": batch[-1]["deliveryId"]}
    if len(batch) > 1:
        snapshot["batch"] = batch
    return update_run(conn, run["id"], {
        "event": snapshot, "occurrence_count": run["occurrence_count"] + 1, "last_occurrence_at": latest,
    }, now=now)


def repeat_skip(
    conn: sqlite3.Connection, automation: dict, *, trigger: str, error: str, scheduled_for: int | None, now: int,
    exclude_run_id: str | None = None,
) -> dict | None:
    """Fold a refusal into the last row when it repeats that row, else `None` and nothing is written.

    The last row of the automation takes the repeat when it is a `skipped_unavailable` or `skipped_missed` of the
    same trigger with the same `error`, byte for byte (reference G 13.4). Only `scheduled` and `event` skips fold.
    With an occurrence, `occurrence_count` goes up when it is a new one (the same occurrence seen twice counts
    once) and `last_occurrence_at` never moves back; the row keeps its `scheduled_for`. With `scheduled_for` None,
    the occurrence of a wait's deadline, which is always the same one, only `last_occurrence_at` moves to `now`.
    `exclude_run_id` leaves one row out when choosing the last one: the row a launch is about to turn into the skip.
    """
    with _write(conn):
        latest = _run(conn.execute(
            "SELECT * FROM automation_runs WHERE automation_id = ? AND id IS NOT ?"
            " ORDER BY created_at DESC, rowid DESC LIMIT 1", (automation["id"], exclude_run_id),
        ).fetchone())
        if not (
            latest is not None
            and trigger in _FOLDING_TRIGGERS
            and latest["status"] in _FOLDING_STATUSES
            and latest["trigger"] == trigger
            and latest["error"] == error
        ):
            return None
        seen = latest["last_occurrence_at"]
        seen = latest["scheduled_for"] if seen is None else seen
        if scheduled_for is None:
            conn.execute(
                "UPDATE automation_runs SET last_occurrence_at = ? WHERE id = ?", (max(seen or 0, now), latest["id"]),
            )
        else:
            if seen == scheduled_for:
                return latest
            conn.execute(
                "UPDATE automation_runs SET occurrence_count = occurrence_count + 1,"
                " last_occurrence_at = ? WHERE id = ?", (max(seen, scheduled_for), latest["id"]),
            )
        _touch(conn, automation["id"], now)
        return get_run(conn, latest["id"])  # type: ignore[return-value]


def fold_or_create_skip(
    conn: sqlite3.Connection, automation: dict, *, trigger: str, status: str, error: str,
    error_code: str | None, scheduled_for: int, now: int,
) -> dict:
    """Record a skipped occurrence, folding a repeat into the last row (`repeat_skip`, reference G 13.4).

    A manual run always makes its own row. An occurrence that already has a scheduled row (a `pending` one the
    start-up found) gets the skip written onto it, unless that row is already final: a final row never reopens
    or changes.
    """
    with _write(conn):
        repeated = repeat_skip(
            conn, automation, trigger=trigger, error=error, scheduled_for=scheduled_for, now=now,
        )
        if repeated is not None:
            return repeated
        if trigger == "scheduled":
            existing = _existing_occurrence(conn, automation["id"], scheduled_for)
            if existing is not None:
                if existing["status"] in FINAL_STATUSES:
                    return existing
                return update_run(
                    conn, existing["id"],
                    {"status": status, "error": error, "error_code": error_code, "error_params": None},
                    now=now,
                )
        return _insert_run(
            conn, automation, trigger=trigger, scheduled_for=scheduled_for, event=None, now=now,
            extra={"status": status, "error": error, "error_code": error_code},
        )


def skip_run_freeing_occurrence(
    conn: sqlite3.Connection, run_id: str | None, automation: dict, *, status: str, error: str,
    error_code: str, now: int,
) -> tuple[dict, bool]:
    """Record a refusal that spends nothing, and leave its occurrence free for a later run. Returns `(row, folded)`.

    A wait's deadline run is keyed by `scheduled_for = by` (one row per occurrence), so a refusal (the bot is
    paused or gone) must not keep that key: the skip is written with `scheduled_for` NULL and the next try,
    once the bot is back, creates the run of the deadline.

    - `run_id` None (the tick refused before making a row): fold into the automation's last row when it is a
      `skipped_unavailable` or `skipped_missed` scheduled skip with the same `error`; else make that row.
    - `run_id` of a scheduled row that is not final (the launch refused it): fold into the last *other* row the
      same way and delete this one, or turn this one into the skip. A final row comes back unchanged.
    - `run_id` of a manual or event row: it only becomes the skip and keeps its `scheduled_for`; it never folds.

    The occurrence is always the wait's one deadline, so a fold does not add to `occurrence_count` (as the
    Orca's `repeatSkip` with a fixed `dueAt`); it only moves `last_occurrence_at` to `now`.
    """
    with _write(conn):
        row = None
        if run_id is not None:
            row = get_run(conn, run_id)
            if row is None:
                raise RunNotFound(run_id)
            if row["status"] in FINAL_STATUSES:
                return row, False
            if row["trigger"] != "scheduled":
                fields = {"status": status, "error": error, "error_code": error_code, "error_params": None}
                return update_run(conn, row["id"], fields, now=now), False
        latest = _run(conn.execute(
            "SELECT * FROM automation_runs WHERE automation_id = ? AND id IS NOT ?"
            " ORDER BY created_at DESC, rowid DESC LIMIT 1", (automation["id"], run_id),
        ).fetchone())
        if (
            latest is not None
            and latest["status"] in _FOLDING_STATUSES
            and latest["trigger"] == "scheduled"
            and latest["error"] == error
        ):
            seen = latest["last_occurrence_at"]
            seen = latest["scheduled_for"] if seen is None else seen
            conn.execute(
                "UPDATE automation_runs SET last_occurrence_at = ? WHERE id = ?", (max(seen or 0, now), latest["id"]),
            )
            if row is not None:
                conn.execute("DELETE FROM automation_runs WHERE id = ?", (row["id"],))
            _touch(conn, automation["id"], now)
            return get_run(conn, latest["id"]), True  # type: ignore[return-value]
        fields = {
            "status": status, "error": error, "error_code": error_code, "error_params": None,
            "scheduled_for": None, "last_occurrence_at": now,
        }
        if row is not None:
            return update_run(conn, row["id"], fields, now=now), False
        return _insert_run(
            conn, automation, trigger="scheduled", scheduled_for=None, event=None, now=now,
            extra={k: v for k, v in fields.items() if k != "scheduled_for"},
        ), False


def skip_run_folding_repeat(
    conn: sqlite3.Connection, run_id: str, automation: dict, *, status: str, error: str, error_code: str | None,
    now: int,
) -> tuple[dict, bool]:
    """Turn a run that never started into a skip of its own occurrence. Returns `(row, folded)`.

    A refusal of the launch of a recurring run (the bot is paused, the definition changed): the row keeps its
    `scheduled_for`. When it repeats the last *other* row (`repeat_skip`, reference G 13.4: a scheduled or event
    `skipped_unavailable`/`skipped_missed` with the same `error`) it is counted there and this row is deleted, as
    the tick would have done had it known. A manual row only becomes the skip. A final row comes back unchanged.
    """
    with _write(conn):
        row = get_run(conn, run_id)
        if row is None:
            raise RunNotFound(run_id)
        if row["status"] in FINAL_STATUSES:
            return row, False
        if status in _FOLDING_STATUSES and row["scheduled_for"] is not None:
            repeated = repeat_skip(
                conn, automation, trigger=row["trigger"], error=error, scheduled_for=row["scheduled_for"], now=now,
                exclude_run_id=run_id,
            )
            if repeated is not None:
                conn.execute("DELETE FROM automation_runs WHERE id = ?", (run_id,))
                return repeated, True
        fields = {"status": status, "error": error, "error_code": error_code, "error_params": None}
        return update_run(conn, run_id, fields, now=now), False


def update_run(conn: sqlite3.Connection, run_id: str, changes: dict, *, now: int) -> dict:
    """Write fields of a run. A final run never reopens; a cancelled one stays cancelled.

    An update the guard refuses returns the run unchanged (reference G 13.2, 14.5); one it applies
    returns the run as written. A rewrite of the same `error` keeps its code and params; a different
    `error` without a code drops the old ones. Writing never prunes: the history is trimmed only when
    a run is created (reference G 13.5), so a run that just finished is never the one evicted.
    """
    _check_columns(changes, _RUN_UPDATABLE, "run")
    status = changes.get("status")
    if status is not None and status not in RUN_STATUSES:
        raise ValueError(f"unknown run status: {status}")
    with _write(conn):
        previous = get_run(conn, run_id)
        if previous is None:
            raise RunNotFound(run_id)
        values = dict(changes)
        if previous["status"] in FINAL_STATUSES:
            if status is not None and status not in FINAL_STATUSES:
                return previous
            if previous["error"] == texts.RUN_CANCELLED:
                if status is not None and status != previous["status"]:
                    return previous
                for kept in ("error", "error_code", "error_params"):
                    values.pop(kept, None)
        if "error" in values and "error_code" not in values:
            if values["error"] == previous["error"]:
                values.pop("error")
            else:
                values["error_code"] = None
                values.setdefault("error_params", None)
        if not values:
            return previous
        columns = list(values)
        conn.execute(
            f"UPDATE automation_runs SET {', '.join(f'{c} = ?' for c in columns)} WHERE id = ?",
            [*[_encode(c, values[c], _RUN_JSON, _RUN_BOOLS) for c in columns], run_id],
        )
        _touch(conn, previous["automation_id"], now)
    return get_run(conn, run_id)  # type: ignore[return-value]


# --- The card "Não começou" (reference L 5.4) ----------------------------------------------------------


def save_not_started(
    conn: sqlite3.Connection, *, run_id: str, automation_id: str, automation_name: str, bot_id: str,
    session_id: str | None, text: str, error: str, at: int,
) -> None:
    """Keep the card of a run that did not start, with the exact text that was to be sent. It lives on its own,
    outside the run and the automation, because a wait is deleted with its runs and the card still has to be
    found. One per run: a second one for the same run is kept as the first (the try it holds is not given back)."""
    with _write(conn):
        conn.execute(
            "INSERT OR IGNORE INTO automation_not_started"
            " (run_id, automation_id, automation_name, bot_id, session_id, text, error, at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (run_id, automation_id, automation_name, bot_id, session_id, text, error, at),
        )


def get_not_started(conn: sqlite3.Connection, run_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM automation_not_started WHERE run_id = ?", (run_id,)).fetchone()
    if row is None:
        return None
    card = dict(row)
    card["sent_again"] = bool(card["sent_again"])
    return card


def spend_not_started(conn: sqlite3.Connection, run_id: str, *, now: int) -> bool:
    """Spend the one try of the card (and mark the run too, while it still exists). False when it was spent already
    or there is no card."""
    with _write(conn):
        spent = conn.execute(
            "UPDATE automation_not_started SET sent_again = 1 WHERE run_id = ? AND sent_again = 0", (run_id,)
        ).rowcount
        if not spent:
            return False
        if get_run(conn, run_id) is not None:
            update_run(conn, run_id, {"sent_again": True}, now=now)
    return True


def _decode_cursor(cursor: str | None) -> tuple[int, str] | None:
    if not cursor or ":" not in cursor:
        return None
    created_at, _, run_id = cursor.partition(":")
    try:
        return int(created_at), run_id
    except ValueError:
        return None


def runs_page(
    conn: sqlite3.Connection, *, automation_id: str | None = None, limit: int | None = None,
    cursor: str | None = None,
) -> tuple[list[dict], str | None]:
    """Newest first (`created_at` desc, ties by `id`). Without `limit` and `cursor`: everything.

    The cursor is `"<created_at>:<id>"` of the last run of the page; `next` is None on the last page.
    A cursor that does not parse starts from the top.
    """
    where, params = [], []
    if automation_id is not None:
        where.append("automation_id = ?")
        params.append(automation_id)
    after = _decode_cursor(cursor)
    if after is not None:
        where.append("(created_at < ? OR (created_at = ? AND id > ?))")
        params += [after[0], after[0], after[1]]
    sql = "SELECT * FROM automation_runs"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY created_at DESC, id ASC"
    if limit is None and cursor is None:
        return [_decode(row, _RUN_JSON, _RUN_BOOLS) for row in conn.execute(sql, params)], None
    size = min(max(1, limit if limit is not None else MAX_PAGE), MAX_PAGE)
    rows = conn.execute(sql + " LIMIT ?", [*params, size + 1]).fetchall()
    page = [_decode(row, _RUN_JSON, _RUN_BOOLS) for row in rows[:size]]
    more = len(rows) > size
    return page, (f"{page[-1]['created_at']}:{page[-1]['id']}" if more and page else None)
