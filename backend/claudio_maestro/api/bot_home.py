"""The soul, the memory and the skills of a bot, for the person: read and write the bot's SOUL.md
(with a version, so a save never covers what the bot wrote meanwhile), list, add, edit and forget the
facts of its MEMORY.md, read and undo the history of those changes, and list the bot's own skills.

The person has no session token: everything here acts as the person at the screen, behind the same
Host, Origin and `X-Maestro` rules as the rest of `/api/`. These are the person's own reads and writes
of the bot's folder, so they work for a paused bot and with the bots turned off. A refusal is
`detail: {code, message}`; the conflict of a soul also carries `disk`, what the file holds now.
"""

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status

from claudio_maestro.api.bots import bad_request, get_service, json_object
from claudio_maestro.bots.errors import BotError

router = APIRouter(prefix="/api/bots/{bot_id}")

SOUL_MAX_BYTES = 512 * 1024
NOT_FOUND = ("bot_not_found", "bot_memory_history_not_found")
CONFLICT = (
    "soul_conflict", "memory_fact_gone", "bot_memory_undo_stale", "bots_disabled", "bot_paused",
)
FIELD_NOT_TEXT = "{name} precisa ser um texto."
FIELD_MISSING = "Falta {name}."
FIELD_UNKNOWN = "Campo que não existe: {names}."
HISTORY_GONE = "Essa mudança não existe mais."


def refusal(error: BotError) -> HTTPException:
    """404 for a bot or a history entry that does not exist, 409 for a soul, a fact or an undo that
    changed under the person's hands, 400 for everything else."""
    if error.code in NOT_FOUND:
        code = status.HTTP_404_NOT_FOUND
    elif error.code in CONFLICT:
        code = status.HTTP_409_CONFLICT
    else:
        code = status.HTTP_400_BAD_REQUEST
    detail: dict[str, Any] = {"code": error.code, "message": error.message}
    if "disk" in error.data:
        detail["disk"] = error.data["disk"]
    return HTTPException(status_code=code, detail=detail)


async def text_fields(request: Request, names: tuple[str, ...], limit: int | None = None) -> dict[str, str]:
    """The body as an object with exactly the text fields `names`."""
    body = await (json_object(request) if limit is None else json_object(request, limit))
    unknown = sorted(set(body) - set(names))
    if unknown:
        raise bad_request(FIELD_UNKNOWN.format(names=", ".join(unknown)))
    for name in names:
        if name not in body:
            raise bad_request(FIELD_MISSING.format(name=name))
        if not isinstance(body[name], str):
            raise bad_request(FIELD_NOT_TEXT.format(name=name))
    return body


async def run(request: Request, bot_id: str, method: str, *args: Any) -> Any:
    """`BotService.<method>(bot_id, *args)` in a thread, its refusals as HTTP errors."""
    service = get_service(request)
    try:
        return await asyncio.to_thread(getattr(service, method), bot_id, *args)
    except BotError as error:
        raise refusal(error) from None


# --- Soul ---------------------------------------------------------------------------------------------


@router.get("/soul")
async def get_soul(bot_id: str, request: Request) -> dict:
    """`{text, version}`: the SOUL.md and the version to send back when saving."""
    return await run(request, bot_id, "soul_view")


@router.put("/soul")
async def put_soul(bot_id: str, request: Request) -> dict:
    """Save `text` if the file still has `base_version`; else 409 `soul_conflict` with `disk`."""
    body = await text_fields(request, ("text", "base_version"), SOUL_MAX_BYTES)
    saved = await run(request, bot_id, "save_soul", body["text"], body["base_version"])
    # Announced here, in the loop: the save ran in a thread and the hub is not thread-safe.
    get_service(request).changed()
    return saved


# --- Memory -------------------------------------------------------------------------------------------


@router.get("/memory")
async def get_memory(bot_id: str, request: Request) -> dict:
    return await run(request, bot_id, "memory_view")


@router.post("/memory/facts")
async def remember_fact(bot_id: str, request: Request) -> dict:
    """Add a fact, dated today; the memory as it is now."""
    body = await text_fields(request, ("text",))
    return await run(request, bot_id, "person_remember", body["text"])


@router.patch("/memory/facts")
async def edit_fact(bot_id: str, request: Request) -> dict:
    """Rewrite the fact `line` as `text`; 409 `memory_fact_gone` when the line is not there any more."""
    body = await text_fields(request, ("line", "text"))
    return await run(request, bot_id, "person_edit_fact", body["line"], body["text"])


@router.post("/memory/forget")
async def forget_fact(bot_id: str, request: Request) -> dict:
    """Take the fact `line` out; 409 `memory_fact_gone` when the line is not there any more."""
    body = await text_fields(request, ("line",))
    return await run(request, bot_id, "person_forget", body["line"])


@router.get("/memory/history")
async def memory_history(bot_id: str, request: Request) -> list[dict]:
    """The last 100 changes of the memory, newest first, each with its `author` and `at` (ms)."""
    return await run(request, bot_id, "memory_history", 100)


@router.post("/memory/history/{entry_id}/undo")
async def undo_memory(bot_id: str, entry_id: str, request: Request) -> dict:
    """Undo one change; 409 `bot_memory_undo_stale` when its lines changed since."""
    try:
        number = int(entry_id)
        if not 0 < number < 2**63:  # what sqlite3 takes as an integer
            raise ValueError(entry_id)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "bot_memory_history_not_found", "message": HISTORY_GONE},
        ) from None
    return await run(request, bot_id, "person_undo", number)


# --- Skills -------------------------------------------------------------------------------------------


@router.get("/skills")
async def list_skills(bot_id: str, request: Request) -> list[dict]:
    """The bot's own skills, by name: `[{name, description, path}]`."""
    return await run(request, bot_id, "own_skills")
