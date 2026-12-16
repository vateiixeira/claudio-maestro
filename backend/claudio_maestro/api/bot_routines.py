"""The routines of the bots for the person: "Olhar agora" of the Look around (milestone 51).

The person has no session token: everything here acts as the person at the screen, behind the same Host, Origin
and `X-Maestro` rules as the rest of `/api/`. A refusal is `detail: {code, message}`, the message in Portuguese for
the screen.
"""

from fastapi import APIRouter, HTTPException, Request, status

from claudio_maestro.bots.errors import BotError

router = APIRouter(prefix="/api/bots")

# The status of each refusal of "Olhar agora": a bot that is not there is a 404, a bot that cannot look now (the
# bots or its Look around are off, it is paused, a look is already going) is a 409.
_NOT_FOUND = ("look_now_not_found", "bot_not_found")
_CONFLICT = ("look_now_off", "look_now_paused", "look_now_running", "look_now_closing", "bots_disabled", "bot_paused")


def refusal(error: BotError) -> HTTPException:
    if error.code in _NOT_FOUND:
        code = status.HTTP_404_NOT_FOUND
    elif error.code in _CONFLICT:
        code = status.HTTP_409_CONFLICT
    else:
        code = status.HTTP_400_BAD_REQUEST
    return HTTPException(status_code=code, detail={"code": error.code, "message": error.message})


@router.post("/{bot_id}/look-around/now")
async def look_around_now(bot_id: str, request: Request) -> dict:
    """"Olhar agora": a look that belongs to no slot, started in the background (the run goes on after the answer).
    It works with the scheduler off (`MAESTRO_AUTOMATIONS=0`): it is the person's explicit request."""
    try:
        await request.app.state.routines.look.look_now(bot_id)
    except BotError as error:
        raise refusal(error) from None
    return {"started": True}
