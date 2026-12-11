"""The methods the runtime socket offers: `status`, the `orchestration.*` ones, the ones of the
bots (`bots.*`, `bots.items.*`, `repo.list`, `worktree.ps`) and the `automation.*` ones."""

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from claudio_maestro import db
from claudio_maestro.automations import rpc as automations_rpc
from claudio_maestro.bots import rpc as bots_rpc
from claudio_maestro.bots import rpc_items as bots_items_rpc
from claudio_maestro.orchestration import rpc as orchestration_rpc
from claudio_maestro.runtime_rpc.protocol import Caller, PersonCaller, SessionCaller
from claudio_maestro.sessions import SessionNotFoundError
from claudio_maestro.updates import current_version


@dataclass(frozen=True)
class MethodContext:
    caller: Caller
    app_state: Any
    runtime_id: str
    db_path: Path
    # Set by the server when the client closes the connection while a method runs. Methods that
    # wait use it to stop and to leave unread what arrives after the client went away.
    closed: asyncio.Event | None = None


def _project_name(db_path: Path, project_id: int) -> str | None:
    with closing(db.connect(db_path)) as conn:
        row = conn.execute("SELECT name FROM projects WHERE id = ?", (project_id,)).fetchone()
    return row["name"] if row else None


async def _caller_info(context: MethodContext) -> dict[str, Any]:
    caller = context.caller
    if isinstance(caller, PersonCaller):
        return {"kind": "person"}
    assert isinstance(caller, SessionCaller)
    info: dict[str, Any] = {
        "kind": "session",
        "sessionId": caller.session_id,
        "title": None,
        "projectId": None,
        "projectName": None,
    }
    sessions = context.app_state.sessions
    # The sessions in memory belong to the event loop; only the database read goes to a thread.
    record = sessions.loaded_record(caller.session_id)
    if record is None:
        try:
            record = await asyncio.to_thread(sessions.read_record, caller.session_id)
        except SessionNotFoundError:
            return info
    info["title"] = record.title
    info["projectId"] = record.project_id
    info["projectName"] = await asyncio.to_thread(
        _project_name, context.db_path, record.project_id
    )
    return info


async def status(context: MethodContext, params: dict[str, Any]) -> dict[str, Any]:
    """Whether the runtime answers, which backend it is, and who is calling."""
    return {
        "runtimeId": context.runtime_id,
        "version": current_version(),
        "caller": await _caller_info(context),
    }


METHODS: dict[str, Callable[[MethodContext, dict[str, Any]], Awaitable[Any]]] = {
    "status": status,
    **orchestration_rpc.METHODS,
    **bots_rpc.METHODS,
    **bots_items_rpc.METHODS,
    **automations_rpc.METHODS,
}
