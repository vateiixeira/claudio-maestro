"""The methods of the runtime socket about automations (`automation.list`, `.show`, `.create`, `.update`, `.delete`,
`.runNow`, `.cancelRun`, `.runs`, `.triggerOptions`): what `maestro automations` calls (reference C, G 2, 12, E 7).

Who calls is never a parameter. A session's bot is the one whose folder the conversation lives in
(`bots.store.bot_of_session`): its chats act for that bot (it creates and changes only its own automations); any
other conversation, and the person, act for everyone. A look-around or tidy-up conversation is told by the mark it was born with (`sessions.background`).

The wire. Requests are camelCase: `create` takes the fields of an automation (`name`, `prompt`, `bot` as
`{botId, runsIn, chat: {sessionId}, resultsTo, letBotReact, agentSetup: {model, effort}}` or `repo`/`workspace`,
`reuseSession`, `model`, `effort` for a project, `rrule`, `dtstart`, `timezone`, `timezoneExplicit`, `once: {by}`,
`on`, `precheck: {command, timeoutSeconds}`, `enabled`, `missedRunGraceMinutes`, `creationKey`, `runsInDefault`);
`update` takes `{id, updates}` with the same names, partial; `show`, `delete` and `runNow` take `{id}`; `cancelRun`
takes `{automationId, runId}`; `runs` takes `{automationId?, limit?, cursor?, runId?}`; `triggerOptions` takes
`{bot?, source?}`. Answers: `list` `{automations, firedWaits}`; `show`, `create` and `update` `{automation}`;
`delete` `{removed, id}`; `runNow` and `cancelRun` `{run}`; `runs` `{runs, nextCursor}` or `{run}`;
`triggerOptions` `{events, guide}`. The shapes of `automation` and `run` are in `views.py`.
"""

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import closing
from typing import Any

from claudio_maestro import db
from claudio_maestro.automations import events, texts
from claudio_maestro.automations.service import Caller
from claudio_maestro.automations.views import automation_view, run_view
from claudio_maestro.bots import background
from claudio_maestro.bots import rpc as bots_rpc
from claudio_maestro.bots import store as bot_store
from claudio_maestro.bots import texts as bot_texts
from claudio_maestro.bots.errors import BotError
from claudio_maestro.github import signin
from claudio_maestro.runtime_rpc.protocol import SessionCaller

Handler = Callable[[Any, dict[str, Any]], Awaitable[Any]]
METHODS: dict[str, Handler] = {}


def method(name: str) -> Callable[[Handler], Handler]:
    """Register the method; a `BotError` it raises leaves as an `RpcError` (`bots.rpc.guard`)."""

    def register(handler: Handler) -> Handler:
        wrapped = bots_rpc.guard(handler)
        METHODS[name] = wrapped
        return wrapped

    return register


def _service(context: Any) -> Any:
    service = getattr(context.app_state, "automations", None)
    if service is None:
        raise BotError("automations_unavailable", texts.AUTOMATIONS_UNAVAILABLE)
    return service


async def _caller(context: Any) -> Caller:
    caller = context.caller
    if not isinstance(caller, SessionCaller):
        return Caller()

    def read() -> tuple[str | None, str | None]:
        with closing(db.connect(context.db_path)) as conn:
            bot = bot_store.bot_of_session(conn, caller.session_id)
            return (bot.id if bot is not None else None), background.is_background(conn, caller.session_id)

    bot_id, kind = await asyncio.to_thread(read)
    return Caller(session_id=caller.session_id, bot_id=bot_id, look=kind == "look", tidy=kind == "tidy")


def _id(params: dict[str, Any], name: str = "id") -> str:
    value = params.get(name)
    if not isinstance(value, str) or not value.strip():
        raise BotError("invalid_argument", texts.RPC_ID_MISSING)
    return value.strip()


@method("automation.list")
async def automation_list(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    found = await _service(context).list(caller=await _caller(context))
    return {"automations": [automation_view(row) for row in found["automations"]], "firedWaits": found["firedWaits"]}


@method("automation.show")
async def automation_show(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    service = _service(context)
    row = await service.get(_id(params), caller=await _caller(context))
    return {"automation": automation_view(row)}


@method("automation.create")
async def automation_create(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    service = _service(context)
    row = await service.create(dict(params), caller=await _caller(context))
    return {"automation": automation_view(row)}


@method("automation.update")
async def automation_update(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    service = _service(context)
    automation_id = _id(params)
    updates = params.get("updates")
    if not isinstance(updates, dict):
        raise BotError("invalid_argument", texts.RPC_UPDATES_MISSING)
    row = await service.update(automation_id, updates, caller=await _caller(context))
    return {"automation": automation_view(row)}


@method("automation.delete")
async def automation_delete(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    service = _service(context)
    automation_id = _id(params)
    await service.delete(automation_id, caller=await _caller(context))
    return {"removed": True, "id": automation_id}


@method("automation.runNow")
async def automation_run_now(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    service = _service(context)
    run = await service.run_now(_id(params), caller=await _caller(context))
    return {"run": run_view(run)}


@method("automation.cancelRun")
async def automation_cancel_run(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    service = _service(context)
    automation_id = _id(params, "automationId")
    run_id = params.get("runId")
    if not isinstance(run_id, str) or not run_id.strip():
        raise BotError("run_not_found", texts.RUN_NOT_FOUND)
    run = await service.cancel_run(automation_id, run_id.strip(), caller=await _caller(context))
    return {"run": run_view(run)}


@method("automation.runs")
async def automation_runs(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    service = _service(context)
    automation_id = params.get("automationId")
    run_id = params.get("runId")
    cursor = params.get("cursor")
    found = await service.runs(
        automation_id=automation_id if isinstance(automation_id, str) and automation_id else None,
        limit=params.get("limit"), cursor=cursor if isinstance(cursor, str) and cursor else None,
        run_id=run_id if isinstance(run_id, str) and run_id else None, caller=await _caller(context),
    )
    if "run" in found:
        return {"run": run_view(found["run"])}
    return {"runs": [run_view(row) for row in found["runs"]], "nextCursor": found["nextCursor"]}


@method("automation.triggerOptions")
async def automation_trigger_options(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    """The events a trigger can name and what the bot hears of them. `bot` is a bot's id or name."""
    _service(context)
    ref = params.get("bot")
    name = None
    if ref is not None:
        if not isinstance(ref, str) or not ref.strip():
            raise BotError("bot_not_found", bot_texts.REQUEST_BOT_NOT_FOUND.format(ref=ref))

        def read() -> str | None:
            with closing(db.connect(context.db_path)) as conn:
                bot = bot_store.find_bot(conn, ref.strip())
            return bot.name if bot is not None else None

        name = await asyncio.to_thread(read)
        if name is None:
            raise BotError("bot_not_found", bot_texts.REQUEST_BOT_NOT_FOUND.format(ref=ref.strip()))
    return events.trigger_options(name, params.get("source"), status=await signin.status())
