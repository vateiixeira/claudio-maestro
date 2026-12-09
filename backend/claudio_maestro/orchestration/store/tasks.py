"""Tasks: creation, promotion of dependents and the invariants of a status change."""

import json
import re
import sqlite3
import time
from collections.abc import Callable, Iterable

from claudio_maestro.orchestration.errors import OrchestrationError
from claudio_maestro.orchestration.ids import new_id
from claudio_maestro.orchestration.lifecycle import transition
from claudio_maestro.orchestration.store.questions import close_questions_for_dispatch
from claudio_maestro.orchestration.store.runs import get_run

TITLE_MAX = 80
DISPLAY_NAME_MAX = 160
BRIEF_SPEC_MAX = 160
# Bounds the markdown pass over one huge spec line.
_SPEC_LINE_SCAN_LIMIT = 4000

Clock = Callable[[], float]
# True when a supervised worker of the Task is still alive (the worker store answers this).
ActiveWorker = Callable[[str], bool]

_TERMINAL = ("completed", "failed")


def get_task(conn: sqlite3.Connection, task_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM orch_tasks WHERE id = ?", (task_id,)).fetchone()
    return _task(row) if row else None


def task_title(spec: str, title: str | None) -> str:
    """The Task title: `title` on one line, or the first non-empty line of `spec`, at most 80
    characters (cut with `...`)."""
    explicit = _single_line(title, TITLE_MAX)
    if explicit:
        return explicit
    for line in spec.splitlines():
        derived = _single_line(_plain_line(line[:_SPEC_LINE_SCAN_LIMIT]), TITLE_MAX)
        if derived:
            return derived
    return _single_line(spec, TITLE_MAX)


def create_task(
    conn: sqlite3.Connection,
    run_id: str,
    spec: str,
    *,
    title: str | None = None,
    display_name: str | None = None,
    deps: Iterable[str] = (),
    parent_id: str | None = None,
    created_by: str | None = None,
    clock: Clock = time.time,
) -> dict:
    """Write a Task: `ready` when every dependency is already `completed`, else `pending`.

    Dependencies and the parent must belong to the same Run, or `invalid_argument`.
    """
    if get_run(conn, run_id) is None:
        raise OrchestrationError(
            "run_not_found", f"O Run {run_id} não foi encontrado.", {"run_id": run_id}
        )
    dep_ids = list(deps)
    if parent_id is not None:
        parent = get_task(conn, parent_id)
        if parent is None or parent["run_id"] != run_id:
            raise _foreign("A Task-mãe", parent_id, run_id)
    waiting = False
    for dep_id in dep_ids:
        dependency = get_task(conn, dep_id)
        if dependency is None or dependency["run_id"] != run_id:
            raise _foreign("A dependência", dep_id, run_id)
        waiting = waiting or dependency["status"] != "completed"
    title_text = task_title(spec, title)
    display = _single_line(display_name, DISPLAY_NAME_MAX) or title_text
    task_id = new_id("task")
    conn.execute(
        "INSERT INTO orch_tasks (id, run_id, parent_id, created_by_session_id, task_title,"
        " display_name, spec, status, deps, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            task_id,
            run_id,
            parent_id,
            created_by,
            title_text,
            display or None,
            spec,
            "pending" if waiting else "ready",
            json.dumps(dep_ids),
            int(clock()),
        ),
    )
    return get_task(conn, task_id) or {}


def list_tasks(
    conn: sqlite3.Connection,
    run_id: str,
    *,
    status: str | None = None,
    ready: bool = False,
    brief: bool = False,
) -> list[dict]:
    """The Tasks of a Run in creation order; `ready` means status `ready` and wins over `status`.

    `brief` flattens each spec to one line of at most 160 characters (cut with `…`) and adds
    `spec_truncated`.
    """
    wanted = "ready" if ready else status
    sql = "SELECT * FROM orch_tasks WHERE run_id = ?"
    params: list = [run_id]
    if wanted is not None:
        sql += " AND status = ?"
        params.append(wanted)
    rows = conn.execute(sql + " ORDER BY created_at, rowid", params).fetchall()
    tasks = [_task(row) for row in rows]
    if not brief:
        return tasks
    for task in tasks:
        flat = " ".join(task["spec"].split())
        task["spec_truncated"] = len(flat) > BRIEF_SPEC_MAX
        task["spec"] = flat[: BRIEF_SPEC_MAX - 1].rstrip() + "…" if task["spec_truncated"] else flat
    return tasks


def update_task_status(
    conn: sqlite3.Connection,
    task_id: str,
    status: str,
    result: str | None = None,
    *,
    active_worker: ActiveWorker,
    clock: Clock = time.time,
) -> dict:
    """Move a Task to `status`, keeping the invariants between Task, Dispatch and worker.

    - `completed` and `failed` need no live worker, and close the active Dispatches (and their
      pending questions); `completed` also promotes the dependents.
    - Reopening to `dispatched` needs no live worker either, and `dispatched` needs an active
      Dispatch; every other state refuses to coexist with one (`task_not_startable`).
    - The same status without a new `result` changes nothing.
    """
    task = get_task(conn, task_id)
    if task is None:
        raise OrchestrationError(
            "task_not_found", f"A Task {task_id} não foi encontrada.", {"task_id": task_id}
        )
    terminal = status in _TERMINAL
    needs_dispatch = status == "dispatched"
    active = _active_dispatch(conn, task_id)
    reopens = needs_dispatch and task["status"] != "dispatched"
    if (terminal or reopens) and active_worker(task_id):
        raise _not_startable(
            task_id,
            f"A Task {task_id} não pode ir para {status} enquanto um worker supervisionado dela"
            " está ativo; pare ou encerre o worker antes.",
            active,
        )
    if needs_dispatch and active is None:
        raise _not_startable(
            task_id, f"A Task {task_id} não pode ir para dispatched sem um Dispatch ativo.", None
        )
    if active is not None and not (terminal or needs_dispatch):
        raise _not_startable(
            task_id,
            f"A Task {task_id} não pode ir para {status} enquanto o Dispatch {active} está ativo.",
            active,
        )
    if task["status"] == status and result is None:
        return task
    now = int(clock())
    transition(conn, "task", task_id, status)
    conn.execute(
        "UPDATE orch_tasks SET result = ?, completed_at = ? WHERE id = ?",
        (
            task["result"] if result is None else result,
            now if terminal else task["completed_at"],
            task_id,
        ),
    )
    if terminal:
        settle_active_dispatches(conn, task_id, status, result, clock=clock)
    if status == "completed":
        promote_dependents(conn, task_id)
    return get_task(conn, task_id) or {}


def promote_dependents(conn: sqlite3.Connection, task_id: str) -> list[str]:
    """Make `ready` every `pending` Task of the same Run that waited for `task_id` and whose
    dependencies are now all `completed`. A `failed` dependency releases nobody."""
    task = get_task(conn, task_id)
    if task is None:
        return []
    waiting = conn.execute(
        "SELECT id, deps FROM orch_tasks WHERE run_id = ? AND status = 'pending'"
        " ORDER BY created_at, rowid",
        (task["run_id"],),
    ).fetchall()
    promoted = []
    for row in waiting:
        deps = json.loads(row["deps"])
        if task_id in deps and all(_status(conn, dep) == "completed" for dep in deps):
            transition(conn, "task", row["id"], "ready")
            promoted.append(row["id"])
    return promoted


def settle_active_dispatches(
    conn: sqlite3.Connection,
    task_id: str,
    status: str,
    failure: str | None = None,
    *,
    clock: Clock = time.time,
) -> list[str]:
    """Close every active Dispatch of the Task as `completed` or `failed`: revoke its
    capability, close its pending questions, and note the failure. Returns the Dispatch ids."""
    now = int(clock())
    rows = conn.execute(
        "SELECT id, completed_at, last_failure, capability_revoked_at FROM orch_dispatches"
        " WHERE task_id = ? AND status IN ('pending', 'dispatched') ORDER BY rowid",
        (task_id,),
    ).fetchall()
    for row in rows:
        transition(conn, "dispatch", row["id"], status)
        last_failure = row["last_failure"]
        if status == "failed":
            last_failure = failure or last_failure or "Task marked failed"
        conn.execute(
            "UPDATE orch_dispatches SET completed_at = ?, last_failure = ?,"
            " capability_revoked_at = ? WHERE id = ?",
            (
                row["completed_at"] if row["completed_at"] is not None else now,
                last_failure,
                row["capability_revoked_at"] if row["capability_revoked_at"] is not None else now,
                row["id"],
            ),
        )
        close_questions_for_dispatch(conn, row["id"], clock=clock)
    return [row["id"] for row in rows]


def _active_dispatch(conn: sqlite3.Connection, task_id: str) -> str | None:
    row = conn.execute(
        "SELECT id FROM orch_dispatches WHERE task_id = ? AND status IN ('pending', 'dispatched')"
        " ORDER BY rowid DESC LIMIT 1",
        (task_id,),
    ).fetchone()
    return row["id"] if row else None


def _status(conn: sqlite3.Connection, task_id: str) -> str | None:
    row = conn.execute("SELECT status FROM orch_tasks WHERE id = ?", (task_id,)).fetchone()
    return row["status"] if row else None


def _task(row: sqlite3.Row) -> dict:
    task = dict(row)
    task["deps"] = json.loads(task["deps"])
    return task


def _foreign(what: str, task_id: str, run_id: str) -> OrchestrationError:
    return OrchestrationError(
        "invalid_argument",
        f"{what} {task_id} precisa existir e pertencer ao Run {run_id}.",
        {"task_id": task_id, "run_id": run_id},
    )


def _not_startable(task_id: str, message: str, dispatch_id: str | None) -> OrchestrationError:
    data = {"task_id": task_id}
    if dispatch_id is not None:
        data["dispatch_id"] = dispatch_id
    return OrchestrationError("task_not_startable", message, data)


def _single_line(value: str | None, limit: int) -> str:
    """`value` on one line, cut to `limit` characters with `...` at the end."""
    if not value:
        return ""
    flat = " ".join(value.split())
    if len(flat) <= limit:
        return flat
    return flat[: limit - 3].rstrip() + "..."


def _plain_line(line: str) -> str:
    """One line of markdown as plain words: no `#`, list marks, emphasis, code ticks or links."""
    spans: list[str] = []

    def stash(match: re.Match) -> str:
        spans.append(match.group(1))
        return f"\x01{len(spans) - 1}\x02"

    text = re.sub(r"[\x01\x02]", "", line)
    text = re.sub(r"`([^`]*)`", stash, text).strip()
    text = re.sub(r"^(#{1,6}|>|[-*+]|\d+[.)])(?:\s+|$)", "", text)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"(\*\*|__)(.+?)\1", r"\2", text)
    text = re.sub(r"(^|[^\w*])[*_]([^*_\s][^*_]*?)[*_](?=[^\w*]|$)", r"\1\2", text)
    text = re.sub(r"\x01(\d+)\x02", lambda m: spans[int(m.group(1))], text)
    return text.strip()
