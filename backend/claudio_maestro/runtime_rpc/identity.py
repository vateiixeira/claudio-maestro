"""Token of a session process: issued when the process starts, kept only as a hash.

The environment of the process carries the token. The runtime socket (a later task) reads it
from the caller and asks `session_for_token` which session it is. A new process of the same
session gets a new token and the old one stops working; a process the agentd kept alive and
the backend reattaches to keeps the environment (and the token) it was started with.
"""

import hashlib
import os
import secrets
import time
from contextlib import closing
from pathlib import Path

from claudio_maestro import db
from claudio_maestro.envpath import without_venv_bin
from claudio_maestro.runtime_rpc import (
    BIN_DIRNAME,
    ENV_RUNTIME_SOCKET,
    ENV_SESSION_ID,
    ENV_SESSION_TOKEN,
    SOCKET_FILENAME,
)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_token(db_path: Path, session_id: str) -> str:
    """A new token for the session, replacing the previous one. Only its hash is saved."""
    token = secrets.token_urlsafe(32)
    with closing(db.connect(db_path)) as conn, db.transaction(conn):
        conn.execute(
            "INSERT INTO session_tokens (session_id, token_hash, created_at) VALUES (?, ?, ?)"
            " ON CONFLICT(session_id) DO UPDATE SET"
            " token_hash = excluded.token_hash, created_at = excluded.created_at",
            (session_id, _hash(token), int(time.time())),
        )
    return token


def session_for_token(db_path: Path, token: str) -> str | None:
    """The session the token was issued to, or None."""
    if not token:
        return None
    with closing(db.connect(db_path)) as conn:
        row = conn.execute(
            "SELECT session_id FROM session_tokens WHERE token_hash = ?", (_hash(token),)
        ).fetchone()
    return row["session_id"] if row else None


def session_env(db_path: Path, data_dir: Path, session_id: str, base_path: str) -> dict[str, str]:
    """The identity variables for a new process of the session, with a fresh token.

    `PATH` starts with the data folder's `bin` (where the `maestro` command lives) and keeps
    the rest of `base_path` in order, minus the `bin` of the venv the Maestro runs in
    (`VIRTUAL_ENV`, set by `uv run`): its `python` must not shadow the project's.
    """
    base_path = without_venv_bin(base_path, os.environ.get("VIRTUAL_ENV"))
    bin_dir = str(data_dir / BIN_DIRNAME)
    return {
        ENV_SESSION_ID: session_id,
        ENV_SESSION_TOKEN: issue_token(db_path, session_id),
        ENV_RUNTIME_SOCKET: str(data_dir / SOCKET_FILENAME),
        "PATH": f"{bin_dir}{os.pathsep}{base_path}" if base_path else bin_dir,
    }
