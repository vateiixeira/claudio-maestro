"""The routines of the bots for the person: the Suggestions of the Look around, "Olhar agora", and the memory
tidy-up with its "Arrumar agora" and its undo (milestone 51).

The person has no session token: everything here acts as the person at the screen, behind the same Host, Origin
and `X-Maestro` rules as the rest of `/api/`. A refusal is `detail: {code, message}`, the message in Portuguese for
the screen.
"""

import asyncio
from collections.abc import Callable
from contextlib import closing
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, StrictInt

from claudio_maestro import db
from claudio_maestro.automations import schedule
from claudio_maestro.bots import store, suggestions
from claudio_maestro.bots.errors import BotError
from claudio_maestro.bots.service import BotService

router = APIRouter(prefix="/api/bots")

# The status of each refusal: a bot or a suggestion that is not there is a 404; a bot that cannot look now (the bots
# or its Look around are off, it is paused, a look is already going) is a 409; the rest (a suggestion that was
# started, dismissed or replaced already) is a 400.
# The same goes for "Arrumar agora" (paused, running or a chat busy is a 409) and for the undo of a tidy-up that a newer
# one replaced (`tidy_up_stale`) or whose lines changed since (`bot_memory_undo_stale`).
_NOT_FOUND = ("look_now_not_found", "tidy_now_not_found", "bot_not_found", "not_found")
_CONFLICT = (
    "look_now_off", "look_now_paused", "look_now_running", "look_now_closing", "bots_disabled", "bot_paused",
    "tidy_now_paused", "tidy_now_running", "tidy_now_busy", "tidy_now_closing", "tidy_up_stale",
    "bot_memory_undo_stale",
)


def refusal(error: BotError) -> HTTPException:
    if error.code in _NOT_FOUND:
        code = status.HTTP_404_NOT_FOUND
    elif error.code in _CONFLICT:
        code = status.HTTP_409_CONFLICT
    else:
        code = status.HTTP_400_BAD_REQUEST
    return HTTPException(status_code=code, detail={"code": error.code, "message": error.message})


# --- The Suggestions ------------------------------------------------------------------------------------------


def _service(request: Request) -> BotService:
    return request.app.state.bots


def _now(service: BotService) -> int:
    return int(service.clock() * 1000)


async def _run(service: BotService, work: Callable[[Any, int], Any]) -> Any:
    """`work(conn, now)` in a thread, on a connection of its own; a refusal leaves as its HTTP error."""

    def blocking() -> Any:
        with closing(db.connect(service.db_path)) as conn:
            return work(conn, _now(service))

    try:
        return await asyncio.to_thread(blocking)
    except BotError as error:
        raise refusal(error) from None


def _bot(conn: Any, bot_id: str) -> store.Bot:
    bot = store.get_bot(conn, bot_id)
    if bot is None:
        raise BotError("bot_not_found", store.BOT_NOT_FOUND)
    return bot


@router.get("/up-next/unseen")
async def unseen(request: Request) -> dict:
    """How many new suggestions each bot has: `{unseen: {<bot id>: n}}`, only the bots with a Look around on and n > 0.
    Before `/{bot_id}` routes, so that `up-next` is never read as a bot."""
    return {"unseen": await _run(_service(request), lambda conn, now: suggestions.unseen(conn, now))}


@router.post("/{bot_id}/look-around/now")
async def look_around_now(bot_id: str, request: Request) -> dict:
    """"Olhar agora": a look that belongs to no slot, started in the background (the run goes on after the answer).
    It works with the scheduler off (`MAESTRO_AUTOMATIONS=0`): it is the person's explicit request."""
    try:
        await request.app.state.routines.look.look_now(bot_id)
    except BotError as error:
        raise refusal(error) from None
    return {"started": True}


@router.get("/{bot_id}/up-next")
async def up_next(bot_id: str, request: Request) -> dict | None:
    """The Suggestions of the bot, `{state, items}`; `null` while its Look around is off."""
    zone = schedule.local_zone()
    return await _run(
        _service(request), lambda conn, now: suggestions.up_next(conn, _bot(conn, bot_id), now, zone)
    )


@router.post("/{bot_id}/suggestions/{suggestion_id}/start")
async def start_suggestion(bot_id: str, suggestion_id: str, request: Request) -> dict:
    """Start a suggestion: `{ask}`, the message the screen puts in the Home Chat of the bot as a draft. Nothing is
    sent from here."""
    service = _service(request)

    def work(conn: Any, now: int) -> str:
        _bot(conn, bot_id)
        return suggestions.start(conn, bot_id, suggestion_id, now)

    ask = await _run(service, work)
    service.changed()
    return {"ask": ask}


@router.post("/{bot_id}/suggestions/{suggestion_id}/dismiss")
async def dismiss_suggestion(bot_id: str, suggestion_id: str, request: Request) -> dict:
    """Dismiss a suggestion: the bot is not told the same thing again for 30 days."""
    service = _service(request)

    def work(conn: Any, now: int) -> None:
        _bot(conn, bot_id)
        suggestions.dismiss(conn, bot_id, suggestion_id, now)

    await _run(service, work)
    service.changed()
    return {"dismissed": True}


@router.post("/{bot_id}/up-next/seen")
async def up_next_seen(bot_id: str, request: Request) -> dict:
    """The person opened the Suggestions: what is listed stops counting as new."""
    service = _service(request)
    changed = await _run(service, lambda conn, now: suggestions.mark_seen(conn, bot_id, now))
    if changed:
        service.changed()
    return {"seen": True}


# --- The memory tidy-up ---------------------------------------------------------------------------------------


class TidyUndoBody(BaseModel):
    rowId: StrictInt


@router.get("/{bot_id}/tidy-up")
async def tidy_up(bot_id: str, request: Request) -> dict:
    """The tidy-up of a bot as the screen reads it: `{tidyUp: {setting, last, running, turnedOff, error, ...}}`."""
    try:
        return {"tidyUp": await request.app.state.routines.tidy.view(bot_id)}
    except BotError as error:
        raise refusal(error) from None


@router.post("/{bot_id}/tidy-up/now")
async def tidy_up_now(bot_id: str, request: Request) -> dict:
    """"Arrumar agora": a run that belongs to no night, started in the background (it goes on after the answer). It
    works with the scheduler off (`MAESTRO_AUTOMATIONS=0`): it is the person's explicit request."""
    try:
        await request.app.state.routines.tidy.tidy_now(bot_id)
    except BotError as error:
        raise refusal(error) from None
    return {"started": True}


@router.post("/{bot_id}/tidy-up/undo")
async def tidy_up_undo(bot_id: str, body: TidyUndoBody, request: Request) -> dict:
    """Undo the last tidy-up (`rowId` is the row of the History the screen shows it with): all of its MEMORY.md
    changes or none; the copies in the topic files and the archive stay."""
    try:
        return await request.app.state.routines.tidy.undo(bot_id, body.rowId)
    except BotError as error:
        raise refusal(error) from None
