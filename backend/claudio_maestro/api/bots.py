"""The bots for the person: create, list, rename and configure, pause, delete, and the settings of
the section (Preferências → Bots).

The person has no session token: everything here acts as the person at the screen, behind the same
Host, Origin and `X-Maestro` rules as the rest of `/api/`. What changes records goes through
`BotService`, which announces `bots.changed` to the screens. A refusal is `detail: {code, message}`,
the message in Portuguese for the screen. The bodies are read as JSON objects and checked by the
service, so a wrong value is always that 400 and never a validation error of another shape.
"""

import asyncio
import json
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response, status

from claudio_maestro.api.deps import DbDep, SettingsDep
from claudio_maestro.bots import chats, overview, store
from claudio_maestro.bots.errors import BotError
from claudio_maestro.bots.service import BotService
from claudio_maestro.sessions import SessionNotFoundError

router = APIRouter(prefix="/api/bots")

MAX_BODY_BYTES = 64 * 1024
CREATE_FIELDS = ("name", "identity", "mascot", "color", "model", "effort", "linked_project_id")
CHAT_FIELDS = ("title", "first_message")
INCLUDE_CLOSED_INVALID = "include_closed precisa ser true ou false."
CHAT_FIELD_NOT_TEXT = "{name} precisa ser um texto."
BODY_INVALID = "O corpo precisa ser um objeto JSON."


def get_service(request: Request) -> BotService:
    return request.app.state.bots


def refusal(error: BotError) -> HTTPException:
    """The refusal of the bots as an HTTP error: 404 for a bot that does not exist, 409 for bots
    that are off or a bot that is paused, 400 for everything else."""
    if error.code == "bot_not_found":
        code = status.HTTP_404_NOT_FOUND
    elif error.code in ("bots_disabled", "bot_paused"):
        code = status.HTTP_409_CONFLICT
    else:
        code = status.HTTP_400_BAD_REQUEST
    return HTTPException(status_code=code, detail={"code": error.code, "message": error.message})


def bad_request(message: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail={"code": "invalid_argument", "message": message},
    )


async def json_object(request: Request, limit: int = MAX_BODY_BYTES) -> dict[str, Any]:
    body = await request.body()
    if len(body) > limit:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail="Conteúdo grande demais.")
    try:
        parsed = json.loads(body)
    except ValueError:
        raise bad_request("JSON inválido.") from None
    if not isinstance(parsed, dict):
        raise bad_request(BODY_INVALID)
    return parsed


async def optional_json_object(request: Request) -> dict[str, Any]:
    """Like `json_object`, but a request with no body is an empty object."""
    if not (await request.body()).strip():
        return {}
    return await json_object(request)


# --- Settings of the section (before `/{bot_id}`, which would take the word) ------------------------


@router.get("/settings")
async def get_bots_settings(settings: SettingsDep) -> dict:
    return store.load_bots_settings(settings.db_path).__dict__.copy()


@router.put("/settings")
async def put_bots_settings(request: Request, conn: DbDep) -> dict:
    """Change some of the settings (the ones not named stay as they are); both, as saved."""
    changes = await json_object(request)

    def save() -> dict:
        conn.execute("BEGIN IMMEDIATE")
        try:
            saved = store.save_bots_settings(conn, changes)
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")
        return saved.__dict__.copy()

    try:
        saved = await asyncio.to_thread(save)
    except ValueError as error:
        raise bad_request(str(error)) from None
    get_service(request).changed()
    return saved


# --- Summary of every bot (before `/{bot_id}`, which would take the word) -------------------------------


@router.get("/overview")
async def bots_overview(request: Request) -> list[dict]:
    """What the sidebar and the panel show of each bot, in the sidebar order: `{botId, unread,
    lastActivityAt, replying, needsYou, working, pending}`."""
    return await overview.overview(get_service(request))


# --- Bots ------------------------------------------------------------------------------------------


@router.get("")
async def list_bots(request: Request) -> list[dict]:
    service = get_service(request)

    def read() -> list[dict]:
        return [service.view(bot) for bot in service.bots()]

    return await asyncio.to_thread(read)


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_bot(request: Request) -> dict:
    body = await json_object(request)
    unknown = sorted(set(body) - set(CREATE_FIELDS))
    if unknown:
        raise bad_request(f"Campo que não existe: {', '.join(unknown)}.")
    service = get_service(request)
    try:
        bot = await service.create(**{field: body.get(field) for field in CREATE_FIELDS})
    except BotError as error:
        raise refusal(error) from None
    return await asyncio.to_thread(service.view, bot)


@router.get("/{bot_id}")
async def get_bot(bot_id: str, request: Request) -> dict:
    service = get_service(request)

    def read() -> dict:
        return service.view(service.get(bot_id))

    try:
        return await asyncio.to_thread(read)
    except BotError as error:
        raise refusal(error) from None


@router.patch("/{bot_id}")
async def update_bot(bot_id: str, request: Request) -> dict:
    """The name and the settings (mascot, color, model, effort, permission_mode, notifications,
    items_stale, sidebar_order, linked_project_id), all or none; a key set to null clears the
    choice."""
    changes = await json_object(request)
    service = get_service(request)
    try:
        bot = await service.update(bot_id, changes)
    except BotError as error:
        raise refusal(error) from None
    return await asyncio.to_thread(service.view, bot)


@router.post("/{bot_id}/pause")
async def pause_bot(bot_id: str, request: Request) -> dict:
    return await _pause(bot_id, True, request)


@router.post("/{bot_id}/resume")
async def resume_bot(bot_id: str, request: Request) -> dict:
    return await _pause(bot_id, False, request)


async def _pause(bot_id: str, paused: bool, request: Request) -> dict:
    service = get_service(request)
    try:
        bot = await service.set_paused(bot_id, paused)
    except BotError as error:
        raise refusal(error) from None
    return await asyncio.to_thread(service.view, bot)


@router.delete("/{bot_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_bot(bot_id: str, request: Request) -> Response:
    """Forget the bot and its conversations in the Maestro; the folder stays."""
    try:
        await get_service(request).delete(bot_id)
    except BotError as error:
        raise refusal(error) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Chats -----------------------------------------------------------------------------------------


@router.get("/{bot_id}/chats")
async def list_bot_chats(
    bot_id: str, request: Request, include_closed: str | None = None
) -> list[dict]:
    """The bot's chats, the Home Chat first and then the newest; the closed ones (side chats the
    person finished, earlier Home Chats) only with `include_closed` (true, false, 1 or 0). Each has
    its `state`, whether it is `unread` and the `workers` it started."""
    if include_closed is None:
        closed = False
    elif include_closed.lower() in ("true", "1"):
        closed = True
    elif include_closed.lower() in ("false", "0"):
        closed = False
    else:
        raise bad_request(INCLUDE_CLOSED_INVALID)
    service = get_service(request)
    try:
        bot = await asyncio.to_thread(service.get, bot_id)
        return await overview.chats(service, bot, include_closed=closed)
    except BotError as error:
        raise refusal(error) from None


@router.post("/{bot_id}/chats", status_code=status.HTTP_201_CREATED)
async def start_bot_chat(bot_id: str, request: Request) -> dict:
    """A new side chat, with a `title` and a `first_message` if given (both optional)."""
    body = await optional_json_object(request)
    unknown = sorted(set(body) - set(CHAT_FIELDS))
    if unknown:
        raise bad_request(f"Campo que não existe: {', '.join(unknown)}.")
    for name in CHAT_FIELDS:
        if body.get(name) is not None and not isinstance(body[name], str):
            raise bad_request(CHAT_FIELD_NOT_TEXT.format(name=name))
    service = get_service(request)
    try:
        bot = await asyncio.to_thread(service.get, bot_id)
        session_id = await chats.start_side_chat(
            service, bot, title=body.get("title"), first_message=body.get("first_message")
        )
    except BotError as error:
        raise refusal(error) from None
    return {"id": f"{chats.CHAT_ID_PREFIX}{session_id}", "session_id": session_id}


@router.get("/{bot_id}/round-prompts")
async def bot_round_prompts(bot_id: str, request: Request) -> list[dict]:
    """The permission requests the rounds of the bot wait on: `[{sessionId, title, prompts}]`, only the
    rounds that have one. Each prompt is answered in its own conversation."""
    service = get_service(request)
    try:
        bot = await asyncio.to_thread(service.get, bot_id)
    except BotError as error:
        raise refusal(error) from None
    return await overview.round_prompts(service, bot)


@router.post("/{bot_id}/unread")
async def mark_bot_unread(bot_id: str, request: Request) -> dict:
    """"Marcar como não lido": the Home Chat reads as unread again (the sidebar of conversations
    shows it, and `session.updated` tells the screens)."""
    service = get_service(request)
    try:
        bot = await asyncio.to_thread(service.get, bot_id)
        if not bot.chat_session_id:
            raise BotError("bot_chat_not_found", chats.NO_HOME_CHAT.format(name=bot.name), {"bot": bot.id})
        try:
            summary = await service.sessions.mark_unread(bot.chat_session_id)
        except SessionNotFoundError:
            raise BotError(
                "bot_chat_not_found", chats.NO_HOME_CHAT.format(name=bot.name), {"bot": bot.id}
            ) from None
    except BotError as error:
        raise refusal(error) from None
    return {
        "id": f"{chats.CHAT_ID_PREFIX}{bot.chat_session_id}",
        "session_id": bot.chat_session_id,
        "unread": summary["unread"],
    }


@router.post("/{bot_id}/home-chat", status_code=status.HTTP_201_CREATED)
async def new_bot_home_chat(bot_id: str, request: Request) -> dict:
    """"Novo Home Chat": the bot forgets this conversation (it stays in the history, as a closed
    chat) and keeps its soul and memory."""
    service = get_service(request)
    try:
        bot = await asyncio.to_thread(service.get, bot_id)
        session_id = await chats.new_home_chat(service, bot)
    except BotError as error:
        raise refusal(error) from None
    return {"id": f"{chats.CHAT_ID_PREFIX}{session_id}", "session_id": session_id}


@router.get("/{bot_id}/github")
async def github_state(bot_id: str, request: Request, refresh: bool = False) -> dict:
    """Connection belongs to this machine. Only counts are scoped to a bot."""
    from claudio_maestro.github import signin, watch

    try:
        await asyncio.to_thread(get_service(request).get, bot_id)
    except BotError as error:
        raise refusal(error) from None
    state = await signin.status(refresh=refresh)
    return {
        "status": state,
        "login": await signin.login() if state == "signed-in" else None,
        "watching": await asyncio.to_thread(watch.counts, request.app.state.settings.db_path, bot_id),
    }
