"""The one place where a Task, a Dispatch or a Worker changes state.

Every change goes through `transition`, which knows the legal edges of each kind and
refuses the rest with `lifecycle_conflict`. Side effects of a change (closing dispatches,
promoting dependents) belong to the stores that call it, inside their own transaction.
"""

import sqlite3
from typing import Literal

from claudio_maestro.orchestration import texts
from claudio_maestro.orchestration.errors import OrchestrationError

Kind = Literal["task", "dispatch", "worker"]

TASK_STATES = ("pending", "ready", "dispatched", "completed", "failed", "blocked")

# A Task may go from any state to any other; the invariants live with the Task store.
_TASK_EDGES = {state: frozenset(TASK_STATES) for state in TASK_STATES}

_DISPATCH_EDGES = {
    "pending": frozenset({"pending", "dispatched", "completed", "failed", "circuit_broken"}),
    "dispatched": frozenset({"dispatched", "completed", "failed", "circuit_broken"}),
    "completed": frozenset(),
    "failed": frozenset(),
    "circuit_broken": frozenset(),
}

_WORKER_EDGES = {
    "starting": frozenset(
        {"starting", "ready", "start_unknown", "failed", "stopping", "stopped", "abandoned"}
    ),
    "start_unknown": frozenset(
        {"start_unknown", "ready", "failed", "stopping", "stopped", "abandoned"}
    ),
    "ready": frozenset({"ready", "succeeded", "failed", "stopping", "abandoned"}),
    "stopping": frozenset({"stopping", "stopped", "stop_unknown", "ready", "failed", "abandoned"}),
    "stop_unknown": frozenset({"stop_unknown", "ready", "failed", "stopped", "abandoned"}),
    "succeeded": frozenset(),
    "failed": frozenset(),
    "stopped": frozenset(),
    "abandoned": frozenset(),
}

# kind -> (table, key column, state column, legal edges)
_KINDS = {
    "task": ("orch_tasks", "id", "status", _TASK_EDGES),
    "dispatch": ("orch_dispatches", "id", "status", _DISPATCH_EDGES),
    "worker": ("orch_workers", "dispatch_id", "state", _WORKER_EDGES),
}


def transition(conn: sqlite3.Connection, kind: Kind, id: str, to: str) -> str:
    """Move a Task, Dispatch or Worker to state `to` and return the state it was in.

    Raises `lifecycle_not_found` when the row does not exist (also when it vanishes between
    the read and the update) and `lifecycle_conflict` when the edge is not legal (or `to` is no
    state of that kind). The update only applies if the row still has the state that was read,
    so a concurrent change is a conflict too.
    """
    if kind not in _KINDS:
        raise ValueError(f"Unknown lifecycle kind: {kind!r}")
    table, key, column, edges = _KINDS[kind]
    row = conn.execute(f"SELECT {column} FROM {table} WHERE {key} = ?", (id,)).fetchone()
    if row is None:
        raise _not_found(kind, id)
    previous = row[0]
    if to not in edges[previous]:
        raise _conflict(kind, id, previous, to)
    updated = conn.execute(
        f"UPDATE {table} SET {column} = ? WHERE {key} = ? AND {column} = ?", (to, id, previous)
    )
    if updated.rowcount != 1:
        current = conn.execute(f"SELECT {column} FROM {table} WHERE {key} = ?", (id,)).fetchone()
        if current is None:
            raise _not_found(kind, id)
        raise _conflict(kind, id, current[0], to)
    return previous


def _not_found(kind: str, id: str) -> OrchestrationError:
    return OrchestrationError(
        "lifecycle_not_found",
        texts.LIFECYCLE_NOT_FOUND.format(kind=kind, id=id),
        {"kind": kind, "id": id},
    )


def _conflict(kind: str, id: str, previous: str, to: str) -> OrchestrationError:
    return OrchestrationError(
        "lifecycle_conflict",
        texts.LIFECYCLE_CONFLICT.format(kind=kind, id=id, previous=previous, to=to),
        {"kind": kind, "id": id, "from": previous, "to": to},
    )
