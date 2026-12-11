"""The automations for the person: list, show, create, change, remove, run now, cancel a run, the history of the runs
and "Enviar de novo" of a run that did not start.

A thin layer over `AutomationService` (`app.state.automations`) and the views (`automations/views.py`): the rules,
the checks of the project folder (`--repo` and `--workspace` go through `sessions._session_folder` inside the
service) and the refusals are the service's; nothing is repeated here. The person has no session token, so the
caller is `Caller()` (no chat, no bot, no look around, no tidy-up): she may do everything. Host, Origin and the
`X-Maestro` header are checked by the middleware of the app for every `/api/` route.

A refusal is `detail: {code, message}`, the message in Portuguese for the screen: 404 for what does not exist
(`automation_not_found`, `run_not_found`, `bot_not_found`), 400 for the rest. The bodies are read as JSON objects
and the fields are the camelCase ones of the runtime RPC (`automations/rpc.py`).
"""

import asyncio
from contextlib import closing
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status

from claudio_maestro import db
from claudio_maestro.api.bots import json_object
from claudio_maestro.automations import store, texts
from claudio_maestro.automations.bot_runs import SendAgainError
from claudio_maestro.automations.dispatch import Refusal
from claudio_maestro.automations.service import AutomationService, Caller
from claudio_maestro.automations.views import automation_view, run_view
from claudio_maestro.bots.errors import BotError

router = APIRouter(prefix="/api/automations")

NOT_FOUND_CODES = frozenset({"automation_not_found", "run_not_found", "bot_not_found"})
PERSON = Caller()


def get_service(request: Request) -> AutomationService:
    return request.app.state.automations


def refusal(error: BotError | Refusal | SendAgainError) -> HTTPException:
    code = status.HTTP_404_NOT_FOUND if error.code in NOT_FOUND_CODES else status.HTTP_400_BAD_REQUEST
    return HTTPException(status_code=code, detail={"code": error.code, "message": error.message})


_REFUSALS = (BotError, Refusal, SendAgainError)


def _last_runs(db_path: Any, rows: list[dict]) -> dict[str, dict | None]:
    with closing(db.connect(db_path)) as conn:
        last: dict[str, dict | None] = {}
        for row in rows:
            page, _ = store.runs_page(conn, automation_id=row["id"], limit=1)
            last[row["id"]] = page[0] if page else None
    return last


# --- The automations -------------------------------------------------------------------------------------


@router.get("")
async def list_automations(request: Request, bot: str | None = None) -> dict:
    """`{automations, firedWaits}`: each automation with its next run (`nextRunAt`) and `lastRun`, its latest run
    (None before the first). `?bot=<id>` keeps only that bot's automations."""
    try:
        found = await get_service(request).list(caller=PERSON)
    except _REFUSALS as error:
        raise refusal(error) from None
    rows = [row for row in found["automations"] if bot is None or row["bot_id"] == bot]
    last = await asyncio.to_thread(_last_runs, request.app.state.settings.db_path, rows)
    automations = [
        {**automation_view(row), "lastRun": None if last[row["id"]] is None else run_view(last[row["id"]])}
        for row in rows
    ]
    kept = {row["id"] for row in rows}
    return {"automations": automations, "firedWaits": [i for i in found["firedWaits"] if i in kept]}


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_automation(request: Request) -> dict:
    body = await json_object(request)
    try:
        row = await get_service(request).create(body, caller=PERSON)
    except _REFUSALS as error:
        raise refusal(error) from None
    return {"automation": automation_view(row)}


# `/runs/...` before `/{automation_id}...`: the word is a route, not an id.


@router.get("/runs/{run_id}")
async def get_run(run_id: str, request: Request) -> dict:
    def read() -> dict | None:
        with closing(db.connect(request.app.state.settings.db_path)) as conn:
            return store.get_run(conn, run_id)

    run = await asyncio.to_thread(read)
    if run is None:
        raise refusal(BotError("run_not_found", texts.RUN_NOT_FOUND))
    try:
        found = await get_service(request).runs(automation_id=run["automation_id"], run_id=run_id, caller=PERSON)
    except _REFUSALS as error:
        raise refusal(error) from None
    return {"run": run_view(found["run"])}


@router.post("/runs/{run_id}/send-again")
async def send_again(run_id: str, request: Request) -> dict:
    """Send the text of the card "Não começou" once more, once per card. `{run_id, session_id, message_id, queued}`."""
    try:
        return await request.app.state.automation_engine.bot_runner.send_again(run_id)
    except _REFUSALS as error:
        raise refusal(error) from None


@router.get("/{automation_id}")
async def get_automation(automation_id: str, request: Request) -> dict:
    try:
        row = await get_service(request).get(automation_id, caller=PERSON)
    except _REFUSALS as error:
        raise refusal(error) from None
    return {"automation": automation_view(row)}


@router.patch("/{automation_id}")
async def update_automation(automation_id: str, request: Request) -> dict:
    """Change some fields (the ones not named stay); the body is the changes, with the names of the creation."""
    changes = await json_object(request)
    try:
        row = await get_service(request).update(automation_id, changes, caller=PERSON)
    except _REFUSALS as error:
        raise refusal(error) from None
    return {"automation": automation_view(row)}


@router.delete("/{automation_id}")
async def delete_automation(automation_id: str, request: Request) -> dict:
    try:
        await get_service(request).delete(automation_id, caller=PERSON)
    except _REFUSALS as error:
        raise refusal(error) from None
    return {"removed": True, "id": automation_id}


@router.post("/{automation_id}/run")
async def run_now(automation_id: str, request: Request) -> dict:
    try:
        run = await get_service(request).run_now(automation_id, caller=PERSON)
    except _REFUSALS as error:
        raise refusal(error) from None
    return {"run": run_view(run)}


@router.post("/{automation_id}/runs/{run_id}/cancel")
async def cancel_run(automation_id: str, run_id: str, request: Request) -> dict:
    try:
        run = await get_service(request).cancel_run(automation_id, run_id, caller=PERSON)
    except _REFUSALS as error:
        raise refusal(error) from None
    return {"run": run_view(run)}


@router.get("/{automation_id}/runs")
async def list_runs(
    automation_id: str, request: Request, limit: str | None = None, cursor: str | None = None
) -> dict:
    """The runs of an automation, newest first, a page at a time: `{runs, nextCursor}`."""
    size: Any = limit
    if limit is not None:
        try:
            size = int(limit)
        except ValueError:
            size = limit  # the service refuses it with its own text
    service = get_service(request)
    try:
        await service.get(automation_id, caller=PERSON)
        found = await service.runs(automation_id=automation_id, limit=size, cursor=cursor or None, caller=PERSON)
    except _REFUSALS as error:
        raise refusal(error) from None
    return {"runs": [run_view(row) for row in found["runs"]], "nextCursor": found["nextCursor"]}

