"""Session routes: create, list, snapshot, send, interrupt, stop subagents, answer prompts."""

import asyncio
import sqlite3
from typing import Annotated, Any, Literal

from fastapi import (
    APIRouter,
    Body,
    Depends,
    HTTPException,
    Query,
    Request,
    Response,
    status,
)
from fastapi import Path as PathParam
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from claudio_maestro import groups, history, labels, projects, providers, sessions
from claudio_maestro.api.bots import refusal as bots_refusal
from claudio_maestro.api.deps import DbDep
from claudio_maestro.bots.errors import BotError

router = APIRouter(prefix="/api")

# How often a route that may wait long looks at whether the client is still there.
DISCONNECT_POLL_SECONDS = 0.25

# Every route is async: sessions live on the event loop and must not be read
# or changed from the threadpool.


def get_session_manager(request: Request) -> sessions.SessionManager:
    return request.app.state.sessions


ManagerDep = Annotated[sessions.SessionManager, Depends(get_session_manager)]


class ImageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    media_type: str
    data: str  # base64


class MessageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = ""
    images: list[ImageIn] = []


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["allow_once", "allow_always", "deny", "answer", "approve", "reject"]
    # answer: {"<question text>": "<label>" or ["<label>", ...] for multiSelect}
    answers: dict[str, str | list[str]] | None = None
    # reject (plan): what the model should change
    message: Annotated[str, StringConstraints(max_length=20_000)] | None = None


class ContextOut(BaseModel):
    used_tokens: int
    max_tokens: int
    percent: float


class PendingPermissionOut(BaseModel):
    prompt_id: str
    tool_name: str
    summary: str
    can_allow_always: bool


class PlanCurrentOut(BaseModel):
    number: int
    title: str


class PlanOut(BaseModel):
    path: str
    title: str
    total: int
    done: int
    # First task not done; None when the plan is complete.
    current: PlanCurrentOut | None = None


class LongToolOut(BaseModel):
    label: str
    since: int


class BackgroundItemOut(BaseModel):
    kind: Literal["command", "monitor", "subagent"]
    label: str
    since: int


class CronOut(BaseModel):
    id: str
    schedule: str
    recurring: bool
    prompt: str


class SessionAutomationRunOut(BaseModel):
    """The run of an automation that opened a conversation."""

    automation_id: str
    run_id: str
    run_number: int


class SessionBotOut(BaseModel):
    id: str
    name: str
    mascot: str
    color: str
    home: bool
    # The bot is still in its first run (the setup the kickoff starts), and is paused.
    first_run: bool = False
    paused: bool = False
    # The three switches and the mute of the bot, so the screen filters its notifications.
    notifications: dict[str, bool] = {}
    # The chat takes no mail (a side chat finished or discarded, or an earlier Home Chat).
    closed: bool = False


class SessionActingBotOut(BaseModel):
    """The bot a worker of the orchestration acts for: the screen filters the notifications of the
    worker by the bot's switches. It is not a chat of the bot (`SessionOut.bot` stays None)."""

    id: str
    name: str
    mascot: str
    color: str
    notifications: dict[str, bool] = {}


class ModelSwitchOut(BaseModel):
    original_model: str
    fallback_model: str


class SessionOut(BaseModel):
    session_id: str
    project_id: int
    cwd: str
    title: str
    # Agent provider: "claude", "kimi" or "codex".
    provider: str = "claude"
    codex_thread_id: str | None = None
    created_at: int
    last_activity_at: int
    last_seen_at: int | None
    finished: bool
    state: str
    error: str | None
    seq: int
    display_state: Literal["running", "background", "waiting", "finished"]
    unread: bool
    awaiting_decision: bool
    summary: str | None = None
    first_prompt: str | None = None
    model: str | None = None
    effort: str | None = None
    permission_mode: str | None = None
    effort_pending: bool = False
    model_resolved: str | None = None
    # The CLI swapped the model of the session by itself (safety filter); None otherwise.
    model_switch: ModelSwitchOut | None = None
    # Context window usage; None when unknown.
    context: ContextOut | None = None
    # Oldest pending tool permission (answered by POST /sessions/{id}/prompts/{prompt_id}).
    pending_permission: PendingPermissionOut | None = None
    # When the user finished the session; None when open or finished by inactivity.
    finished_at: int | None = None
    # Last tool of the main conversation ("Edit sessions.py"); None after a restart.
    last_action: str | None = None
    # Kind of the oldest pending prompt.
    pending_kind: Literal["tool", "question", "plan"] | None = None
    # Progress of the plan the conversation executes, from the memory cache; None
    # without a plan, with an unreadable one or before its first reading.
    plan: PlanOut | None = None
    # True only for a session without a client (`closed`) whose CLI is in the middle of
    # a turn (last main-chain entry left it open and something was written in the last
    # 20 minutes). Always False for sessions the app is connected to.
    cli_running: bool = False
    # True for a session with a client whose subagent or background Bash has not
    # finished after the main turn ended; it then shows as running.
    subagents_running: bool = False
    # Group of related sessions in the project; None when loose.
    group_id: int | None = None
    # "look" or "tidy": the conversation of a routine of a bot, hidden from the lists (the screens that
    # follow `session.updated` leave it out too); None for any other.
    background: Literal["look", "tidy"] | None = None
    # The run of an automation that opened the conversation; None for any other.
    automation_run: SessionAutomationRunOut | None = None
    # Linked worktree the session works in (None outside worktrees) and the newest
    # branch of its transcript.
    worktree_name: str | None = None
    worktree_path: str | None = None
    git_branch: str | None = None
    # Short sentence of the digest agent's summary; None before the first reading.
    digest_short: str | None = None
    # The digest agent marked the linked plan as completed.
    plan_done: bool = False
    # Closure check of the digest agent; None when unchecked, stale or finished.
    closure_verdict: Literal["can_close", "user_action", "incomplete", "in_progress"] | None = None
    # A turn was running when the app stopped and the session has no client now.
    interrupted: bool = False
    # What the user plans to do with the session; None when unmarked.
    mark: Literal["on_hold", "blocked", "review", "discarded"] | None = None
    mark_note: str | None = None
    # When a session on hold wakes up (seconds); None without a date.
    mark_until: int | None = None
    priority: bool = False
    # Remote Control: what the user asked for, and what is true now ("off", "connecting",
    # "on", "failed" or "elsewhere"), the claude.ai/code link of the session while it
    # has one and why it failed.
    remote_control: bool = False
    remote_control_state: Literal["off", "connecting", "on", "failed", "elsewhere"] = "off"
    remote_control_url: str | None = None
    remote_control_error: str | None = None
    # Labels applied (ids of `GET /api/labels`), ordered by id.
    label_ids: list[int] = []
    # Crons of the session (CronCreate, ScheduleWakeup, /loop) from the CLI's last Stop
    # hook; None when not known. `cron_hint`: one was created after that hook.
    crons: list[CronOut] | None = None
    cron_hint: bool = False
    # The last turn ended with an error or an interruption.
    last_turn_failed: bool = False
    # What still runs after the main turn (with `subagents_running`), oldest first, up to 5.
    background_items: list[BackgroundItemOut] = []
    # A foreground tool without a result for 10 min or more in the open turn.
    long_tool: LongToolOut | None = None
    # Epoch seconds of the last message, when the model has been quiet for 5 min after its
    # tools answered (Claude only).
    stalled_since: int | None = None
    # What the conversation is in the orchestration; None when it takes no part in it.
    orchestration_role: Literal["worker", "coordinator"] | None = None
    # The bot whose folder the conversation lives in; None for any other conversation. `home`:
    # it is the bot's Home Chat.
    bot: SessionBotOut | None = None
    # The bot a worker acts for (a worker `worker-start` made for a bot's chat, anywhere up its chain);
    # None for any other conversation.
    acting_for_bot: SessionActingBotOut | None = None


class MatchPartOut(BaseModel):
    text: str
    hit: bool


class MatchOut(BaseModel):
    parts: list[MatchPartOut]
    at: int | None = None


class SearchResultOut(SessionOut):
    # The snippet of the last message with the term; None when the session matched by title,
    # summary, first prompt, group or label only.
    match: MatchOut | None = None


Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class SessionPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    finished: bool | None = None
    title: Title | None = None
    model: Annotated[
        str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9._/\[\]-]{1,100}$")
    ] | None = None
    effort: Literal["default", "none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"] | None = None
    permission_mode: Literal[
        "default", "acceptEdits", "plan", "bypassPermissions", "auto", "dontAsk"
    ] | None = None
    confirm_bypass: bool = False
    group_id: int | None = None
    # Plain strings: `resolve_mark` validates both and answers in Portuguese.
    mark: str | None = None
    mark_note: Annotated[str, StringConstraints(strip_whitespace=True)] | None = None
    mark_until: int | None = None
    priority: bool | None = None
    remote_control: bool | None = None


class SessionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    group_id: int | None = None
    provider: Literal["claude", "kimi", "codex"] = "claude"


class SeenManyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_ids: Annotated[
        list[Annotated[str, StringConstraints(min_length=1, max_length=100)]],
        Field(max_length=500),
    ]


_STATUS = {
    sessions.ProcessAdmissionDenied: status.HTTP_409_CONFLICT,
    sessions.SessionNotFoundError: status.HTTP_404_NOT_FOUND,
    sessions.ProjectUnavailableError: status.HTTP_409_CONFLICT,
    sessions.EmptyMessageError: status.HTTP_400_BAD_REQUEST,
    sessions.PromptNotFoundError: status.HTTP_409_CONFLICT,
    sessions.AlwaysNotAvailableError: status.HTTP_400_BAD_REQUEST,
    sessions.InvalidDecisionError: status.HTTP_400_BAD_REQUEST,
    sessions.BypassNotConfirmedError: status.HTTP_400_BAD_REQUEST,
    sessions.InvalidAnswerError: status.HTTP_400_BAD_REQUEST,
    sessions.RejectMessageRequiredError: status.HTTP_400_BAD_REQUEST,
    sessions.InvalidImageError: status.HTTP_400_BAD_REQUEST,
    sessions.InvalidMarkError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    sessions.ContinuedElsewhereError: status.HTTP_409_CONFLICT,
    sessions.RemoteControlUnavailable: status.HTTP_409_CONFLICT,
    sessions.ProviderUnavailableError: status.HTTP_409_CONFLICT,
    sessions.SessionClosedError: status.HTTP_503_SERVICE_UNAVAILABLE,
}


def _http_error(exc: sessions.SessionError) -> HTTPException:
    return HTTPException(status_code=_STATUS[type(exc)], detail=str(exc))


_GROUP_STATUS = {
    groups.GroupNotFoundError: status.HTTP_404_NOT_FOUND,
    groups.InvalidGroupNameError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    groups.DuplicateGroupNameError: status.HTTP_409_CONFLICT,
}


def group_http_error(exc: groups.GroupError) -> HTTPException:
    return HTTPException(status_code=_GROUP_STATUS[type(exc)], detail=str(exc))


_LABEL_STATUS = {
    labels.LabelNotFoundError: status.HTTP_404_NOT_FOUND,
    labels.InvalidLabelError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    labels.DuplicateLabelError: status.HTTP_409_CONFLICT,
}


def label_http_error(exc: labels.LabelError) -> HTTPException:
    return HTTPException(status_code=_LABEL_STATUS[type(exc)], detail=str(exc))


def _get_session(manager: sessions.SessionManager, session_id: str) -> sessions.ActiveSession:
    try:
        return manager.get(session_id)
    except sessions.SessionError as exc:
        raise _http_error(exc) from exc


def _get_project(conn: sqlite3.Connection, project_id: int) -> projects.Project:
    try:
        return projects.get_project(conn, project_id)
    except projects.ProjectNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post(
    "/projects/{project_id}/sessions",
    response_model=SessionOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_session(
    project_id: int,
    conn: DbDep,
    manager: ManagerDep,
    body: Annotated[SessionCreate | None, Body()] = None,
) -> dict[str, Any]:
    project = _get_project(conn, project_id)
    try:
        record = manager.create_session(
            project, group_id=body.group_id if body else None,
            provider=body.provider if body else "claude",
        )
    except sessions.SessionError as exc:
        raise _http_error(exc) from exc
    except groups.GroupError as exc:
        raise group_http_error(exc) from exc
    return manager.describe_record(record)


@router.get("/projects/{project_id}/sessions", response_model=list[SessionOut])
async def list_sessions(project_id: int, conn: DbDep, manager: ManagerDep) -> list[dict[str, Any]]:
    _get_project(conn, project_id)
    return manager.list_sessions(project_id=project_id)


@router.get("/sessions", response_model=list[SessionOut])
async def list_all_sessions(
    manager: ManagerDep,
    project_id: int | None = None,
    state: Literal["running", "background", "waiting", "finished"] | None = None,
) -> list[dict[str, Any]]:
    return manager.list_sessions(project_id=project_id, display_state=state)


@router.get("/sessions/search", response_model=list[SearchResultOut])
async def search_sessions(
    manager: ManagerDep,
    q: Annotated[str, Query(max_length=200)] = "",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[dict[str, Any]]:
    return manager.search(q, limit)


@router.patch("/sessions/{session_id}", response_model=SessionOut)
async def update_session(
    session_id: str, body: SessionPatch, request: Request, manager: ManagerDep
) -> dict[str, Any]:
    try:
        updated = await manager.update(
            session_id,
            finished=body.finished,
            title=body.title,
            model=body.model,
            effort=body.effort,
            permission_mode=body.permission_mode,
            confirm_bypass=body.confirm_bypass,
            group_id=body.group_id if "group_id" in body.model_fields_set else ...,
            mark=body.mark if "mark" in body.model_fields_set else ...,
            mark_note=body.mark_note if "mark_note" in body.model_fields_set else ...,
            mark_until=body.mark_until if "mark_until" in body.model_fields_set else ...,
            priority=body.priority,
            remote_control=body.remote_control,
        )
    except sessions.SessionError as exc:
        raise _http_error(exc) from exc
    except groups.GroupError as exc:
        raise group_http_error(exc) from exc
    if body.finished is True:
        # Finishing by hand closes the terminal of the session, and what it was running is not
        # sent to the conversation. The automatic finish (idleness) does not come through here.
        # A discarded session loses it when the grace is over (see `close_discarded`).
        await request.app.state.terminals.kill(session_id, interrupted=True)
    return updated


@router.post("/sessions/seen")
async def mark_many_seen(body: SeenManyIn, manager: ManagerDep) -> dict[str, int]:
    return {"updated": await manager.mark_seen_many(body.session_ids)}


@router.post("/sessions/{session_id}/seen", response_model=SessionOut)
async def mark_seen(session_id: str, manager: ManagerDep) -> dict[str, Any]:
    try:
        return await manager.mark_seen(session_id)
    except sessions.SessionError as exc:
        raise _http_error(exc) from exc


@router.get("/models")
async def list_models(
    request: Request,
    manager: ManagerDep,
    provider: Literal["claude", "kimi", "codex"] = "claude",
) -> list[dict[str, Any]]:
    """Models of the provider (cached after the first connected session), or a fixed list."""
    if provider == "codex":
        cli = request.app.state.codex_cli
        await cli.refresh(check_latest=False)
        return cli.models()
    if provider == "kimi":
        await manager.refresh_kimi_models()
    return manager.list_models(provider)


@router.get("/providers")
async def list_providers(conn: DbDep) -> list[dict[str, Any]]:
    """The agent providers and whether each can be used (enabled in the Preferências
    and installed on this machine)."""
    return providers.provider_choices(providers.preferences_from(conn))


@router.get("/sessions/{session_id}")
async def get_session(session_id: str, manager: ManagerDep) -> dict[str, Any]:
    """Snapshot. An old session gets its saved conversation loaded, without a client."""
    _get_session(manager, session_id)
    return await manager.open(session_id)


TOOL_IMAGE_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'",
    "Cache-Control": "private, max-age=86400",
}


@router.get("/sessions/{session_id}/tool-results/{tool_use_id}/images/{index}")
async def get_tool_result_image(
    session_id: str,
    tool_use_id: Annotated[str, PathParam(pattern=r"^[A-Za-z0-9_-]{1,128}$")],
    index: Annotated[int, PathParam(ge=0, le=99)],
    manager: ManagerDep,
) -> Response:
    """A picture of a tool result, read from the session's saved conversation. The stream
    carries only a marker (`omit_images`); the screen asks for the bytes when it shows them.
    Neither `tool_use_id` nor `index` becomes a path: they only select a block inside the file."""
    session = _get_session(manager, session_id)
    path = await asyncio.to_thread(
        history.sdk_session_file, session_id, session.record.history_directory
    )
    if path is None:
        raise HTTPException(status_code=404, detail="Imagem não encontrada.")
    try:
        found = await asyncio.to_thread(history.read_tool_result_image, path, tool_use_id, index)
    except history.ToolImageTypeNotAllowed as exc:
        raise HTTPException(status_code=415, detail="Tipo de imagem não suportado.") from exc
    except history.ToolImageTooLarge as exc:
        raise HTTPException(status_code=413, detail="A imagem passa de 20 MB.") from exc
    if found is None:
        raise HTTPException(status_code=404, detail="Imagem não encontrada.")
    data, media_type = found
    return Response(content=data, media_type=media_type, headers=TOOL_IMAGE_HEADERS)


@router.get("/sessions/{session_id}/context")
async def get_context_details(
    session_id: str, request: Request, manager: ManagerDep
) -> dict[str, Any]:
    """Breakdown of the context window, read on demand. 200 whenever the session exists:
    `available: false` and a `reason` say why there is no breakdown."""
    # The server does not cancel a handler when the client hangs up, and a temporary
    # process waiting in line would then start for nobody: watch the connection and
    # cancel the work (a measurement already running is not cancelled, see `_probe_details`).
    work = asyncio.ensure_future(manager.context_details(session_id))
    watcher = asyncio.ensure_future(_wait_for_disconnect(request))
    try:
        await asyncio.wait([work, watcher], return_when=asyncio.FIRST_COMPLETED)
        if not work.done():
            work.cancel()
            await asyncio.wait([work])
            # Nobody is left to read it.
            return {"available": False, "reason": "no_process", "context": None}
        return work.result()
    except sessions.SessionError as exc:
        raise _http_error(exc) from exc
    finally:
        # The handler itself being cancelled (shutdown) takes the work down with it.
        for task in (work, watcher):
            if not task.done():
                task.cancel()


async def _wait_for_disconnect(request: Request) -> None:
    """Return when the HTTP client has gone away."""
    while not await request.is_disconnected():
        await asyncio.sleep(DISCONNECT_POLL_SECONDS)


@router.post("/sessions/{session_id}/messages", status_code=status.HTTP_202_ACCEPTED)
async def send_message(
    session_id: str, body: MessageIn, request: Request, manager: ManagerDep
) -> dict[str, Any]:
    images = [image.model_dump() for image in body.images]
    try:
        bots = getattr(request.app.state, "bots", None)
        if bots is not None:
            # In a bot's chat the message never joins a turn in progress: it waits its turn.
            try:
                handled = await bots.person_send(session_id, body.text, images)
            except BotError as exc:
                raise bots_refusal(exc) from exc
            if handled is not None:
                return handled
        return await manager.send(session_id, body.text, images)
    except sessions.SessionError as exc:
        raise _http_error(exc) from exc


@router.post("/sessions/{session_id}/interrupt", status_code=status.HTTP_202_ACCEPTED)
async def interrupt(session_id: str, manager: ManagerDep) -> dict[str, Any]:
    session = _get_session(manager, session_id)
    await session.interrupt()
    return {"state": session.state}


@router.post("/sessions/{session_id}/subagents/stop", status_code=status.HTTP_202_ACCEPTED)
async def stop_subagents(session_id: str, manager: ManagerDep) -> dict[str, Any]:
    """Stop the running subagents, during a turn or not, without interrupting the turn."""
    session = _get_session(manager, session_id)
    await session.stop_subagents()
    return {"state": session.state}


@router.post("/sessions/{session_id}/prompts/{prompt_id}")
async def answer_prompt(
    session_id: str, prompt_id: str, body: DecisionIn, manager: ManagerDep
) -> dict[str, Any]:
    session = _get_session(manager, session_id)
    try:
        session.resolve_prompt(
            prompt_id, body.decision, answers=body.answers, message=body.message
        )
    except sessions.SessionError as exc:
        raise _http_error(exc) from exc
    return {"prompt_id": prompt_id, "decision": body.decision}
