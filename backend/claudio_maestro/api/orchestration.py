"""The orchestration for the person: the dock of a coordinator, the strip of a worker, stopping and
clearing, answering a permission request, keeping a worker open, the settings and the skill.

The person has no session token: everything here acts as the person at the screen, behind the same
Host, Origin and `X-Maestro` rules as the rest of `/api/`. What changes records goes through
`OrchestrationService`, which announces `orchestration.changed` to the screens.
"""

import asyncio
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, StrictBool

from claudio_maestro.api.deps import DbDep, SettingsDep
from claudio_maestro.config import claude_config_dir
from claudio_maestro.maestro_cli.skills import load_stub
from claudio_maestro.orchestration import (
    OrchestrationService,
    dock,
    load_settings,
    save_settings,
    settings_to_dict,
    validate_settings,
)
from claudio_maestro.orchestration.errors import OrchestrationError

router = APIRouter(prefix="/api/orchestration")

SKILL_NAME = "orchestration"
SKILL_FOLDER = "maestro-orchestration"
MAX_SETTINGS_BYTES = 4096


def get_service(request: Request) -> OrchestrationService:
    return request.app.state.orchestration


def refusal(error: OrchestrationError) -> HTTPException:
    """The refusal of the orchestration as an HTTP error: `detail` is `{code, message}`, the message
    in Portuguese for the screen."""
    if error.code.endswith("_not_found"):
        code = status.HTTP_404_NOT_FOUND
    elif error.code == "invalid_argument":
        code = status.HTTP_400_BAD_REQUEST
    elif error.code == "forbidden":
        code = status.HTTP_403_FORBIDDEN
    else:
        code = status.HTTP_409_CONFLICT
    return HTTPException(status_code=code, detail={"code": error.code, "message": error.message})


def require_session(conn: Any, session_id: str) -> None:
    if conn.execute("SELECT 1 FROM sessions WHERE session_id = ?", (session_id,)).fetchone() is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sessão não encontrada.")


# --- Reading ------------------------------------------------------------------------------------------


@router.get("/sessions/{session_id}/coordinator")
async def coordinator(session_id: str, request: Request, conn: DbDep) -> dict:
    """`{rows, approvals, timeline}` of the Runs the conversation coordinates (all empty when it
    coordinates none)."""
    require_session(conn, session_id)
    return await get_service(request).read(lambda unit: dock.coordinator_view(unit, session_id))


@router.get("/sessions/{session_id}/worker")
async def worker(session_id: str, request: Request, conn: DbDep) -> dict | None:
    """The strip of a worker conversation, or null when the conversation is no worker."""
    require_session(conn, session_id)
    return await get_service(request).read(lambda unit: dock.worker_view(unit, session_id))


# --- Stopping, clearing and keeping open -----------------------------------------------------------------


@router.post("/dispatches/{dispatch_id}/stop")
async def stop(dispatch_id: str, request: Request) -> dict:
    """The person's Stop: the receipt of `worker-stop`. What the person kept open is stopped too
    (only the coordinator is refused that)."""
    try:
        return await get_service(request).workers.stop(
            None, {"dispatch": dispatch_id}, person=True, override_kept=True
        )
    except OrchestrationError as error:
        raise refusal(error) from None


@router.post("/dispatches/{dispatch_id}/clear")
async def clear(dispatch_id: str, request: Request) -> dict:
    """Take a failure off the dock."""
    try:
        return await get_service(request).run(lambda unit: dock.clear_failure(unit, dispatch_id))
    except OrchestrationError as error:
        raise refusal(error) from None


@router.post("/sessions/{session_id}/clear-failed")
async def clear_failed(session_id: str, request: Request, conn: DbDep) -> dict:
    """Take every failure off the dock of a coordinator."""
    require_session(conn, session_id)
    return await get_service(request).run(lambda unit: dock.clear_failures(unit, session_id))


class KeepOpenIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    keep: StrictBool


@router.put("/dispatches/{dispatch_id}/keep-open")
async def keep_open(dispatch_id: str, body: KeepOpenIn, request: Request) -> dict:
    """"Manter aberta" (`keep`) or "Permitir fechar sozinha"; the new state."""
    try:
        return await get_service(request).autorelease.keep_open_by_person(dispatch_id, body.keep)
    except OrchestrationError as error:
        raise refusal(error) from None


# --- Permission requests ----------------------------------------------------------------------------------


class ApprovalAnswerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["allow", "deny"]


@router.post("/approvals/{approval_id}")
async def answer_approval(approval_id: str, body: ApprovalAnswerIn, request: Request) -> dict:
    """The person answers a worker's permission request; the first answer wins, and a request
    answered elsewhere is a 409 `approval_not_open`."""
    service = get_service(request)
    try:
        dispatch_id = await service.read(lambda unit: dock.dispatch_of_approval(unit.conn, approval_id))
        if dispatch_id is None:
            raise dock.approval_not_open(approval_id)
        return await service.approvals.answer(
            approval_id=approval_id, dispatch_id=dispatch_id, decision=body.decision, reason=None,
            by="person", caller_session_id=None,
        )
    except OrchestrationError as error:
        raise refusal(error) from None


# --- Settings ----------------------------------------------------------------------------------------------


@router.get("/settings")
async def get_orchestration_settings(settings: SettingsDep) -> dict:
    return settings_to_dict(await asyncio.to_thread(load_settings, settings.db_path))


@router.put("/settings")
async def put_orchestration_settings(request: Request) -> dict:
    """Change some of the settings (the ones not named stay as they are); the three, as saved."""
    body = await request.body()
    if len(body) > MAX_SETTINGS_BYTES:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail="Conteúdo grande demais.")
    try:
        changes = json.loads(body)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="JSON inválido.") from None
    if not isinstance(changes, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="O corpo precisa ser um objeto JSON."
        )
    try:
        validate_settings(changes)
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error)) from None
    saved = await get_service(request).run(lambda unit: save_settings(unit.conn, changes))
    return settings_to_dict(saved)


# --- The skill -----------------------------------------------------------------------------------------------


def skill_path(settings: SettingsDep) -> Path:
    config = settings.default_claude_config_dir or claude_config_dir().expanduser().resolve()
    return config / "skills" / SKILL_FOLDER / "SKILL.md"


def skill_state(path: Path) -> dict:
    try:
        installed = path.is_file()
        current = installed and path.read_text(encoding="utf-8") == load_stub(SKILL_NAME)
    except (OSError, ValueError):
        installed, current = path.exists(), False
    return {"installed": installed, "path": str(path), "current": bool(current)}


def write_skill(path: Path) -> None:
    """Write the stub next to the file and rename it over: a link left at `path` is replaced, never
    written through."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".SKILL.md.")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(load_stub(SKILL_NAME))
        os.chmod(temporary, 0o644)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


@router.get("/skill")
async def get_skill(settings: SettingsDep) -> dict:
    return await asyncio.to_thread(skill_state, skill_path(settings))


@router.post("/skill")
async def install_skill(settings: SettingsDep) -> dict:
    """Install (or reinstall) the stub that teaches the Claude to use `maestro orchestration`."""
    path = skill_path(settings)
    try:
        await asyncio.to_thread(write_skill, path)
    except OSError as error:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Não foi possível gravar a skill em {path}: {error.strerror or error}.",
        ) from None
    return await asyncio.to_thread(skill_state, path)
