"""The role of a conversation in the orchestration: worker, coordinator, or neither.

A worker is a conversation that was ever the assignee of a Dispatch; a coordinator is the
conversation of a Run that is not retired. A conversation that is both counts as a worker. The roles
are read from the database once and kept: whoever changes the orchestration tables calls
`invalidate()` afterwards, which says which conversations changed role.
"""

import logging
import sqlite3
import threading
from contextlib import closing
from pathlib import Path
from typing import Literal

from claudio_maestro import db

logger = logging.getLogger(__name__)

Role = Literal["worker", "coordinator"]


class Roles:
    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._roles: dict[str, Role] | None = None
        self._lock = threading.Lock()

    def role_of(self, session_id: str) -> Role | None:
        roles = self._roles
        if roles is None:
            self.ensure_loaded()
            roles = self._roles or {}
        return roles.get(session_id)

    def ensure_loaded(self) -> None:
        """Read the roles if they were never read (so the first `invalidate()` after that reports
        only what changed since)."""
        with self._lock:
            if self._roles is None:
                self._roles = self._read(default={})

    def invalidate(self) -> set[str]:
        """Read the roles again; the conversations whose role is not the one they had."""
        with self._lock:
            before = self._roles or {}
            after = self._read(default=before)
            self._roles = after
        return {sid for sid in before.keys() | after.keys() if before.get(sid) != after.get(sid)}

    def _read(self, default: dict[str, Role]) -> dict[str, Role]:
        try:
            with closing(db.connect(self._db_path)) as conn:
                coordinators = conn.execute(
                    "SELECT DISTINCT coordinator_session_id AS sid FROM orch_runs"
                    " WHERE retired_at IS NULL AND coordinator_session_id IS NOT NULL"
                ).fetchall()
                workers = conn.execute(
                    "SELECT DISTINCT assignee_session_id AS sid FROM orch_dispatches"
                    " WHERE assignee_session_id IS NOT NULL"
                ).fetchall()
        except sqlite3.Error:
            logger.exception("Falha ao ler o papel das conversas da orquestração")
            return default
        roles: dict[str, Role] = {row["sid"]: "coordinator" for row in coordinators}
        roles.update({row["sid"]: "worker" for row in workers})
        return roles
