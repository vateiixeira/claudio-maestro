"""The service of the automations: what a person, a bot or the CLI may create, change, run and remove, and what is
checked on the way.

Ported from the Orca's `automation-service.ts` (the RPC half), `automation-definition-operations.ts` and the create
and edit handlers of `automation-rpc-methods.ts` (reference G 2.1 to 2.4, 8.5, 12; E 2.3). The scheduler decides
*when* (`scheduler.py`) and dispatch starts the run (`dispatch.py`); this module only writes the definitions.

Where it works. The database work runs in a thread (`asyncio.to_thread`, one connection per call, as the rest of
the package). What touches the live app stays on the event loop: the card of the chat that saved, the end of a
deleted wait, the launch of a Run now, the cancel of a run in flight.

What it takes and gives. Parameters are the camelCase fields of the runtime RPC (`rpc.py`); what it returns are
the rows of `store.py` (snake_case), and `views.py` turns them for the wire. A refusal is a `BotError` with a stable
`code` and a message in Portuguese.

Who calls (`Caller`). A bot only creates and changes its own automations (`BOT_OWN_AUTOMATIONS_ONLY`); a look
around only reads and a tidy-up only replies (the two are always off in this milestone; the checks are here for the
day they are on). The caller is never an argument of the wire: the RPC reads it from the socket.

The target of an automation is fixed when it is made: a bot's is `{runsIn, resultsTo, chat?, letBotReact?,
agentSetup?}` and a project's are the columns `project_id`, `workspace_path`, `reuse_session`, `model`, `effort`.
Neither turns into the other (`NO_MOVE_BOT_PROJECT`).
"""

import asyncio
import builtins
import logging
import os
import uuid
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from claudio_maestro import db, projects
from claudio_maestro.automations import events, precheck, schedule, store, texts, waits
from claudio_maestro.automations.bot_runs import (
    automation_facts,
    target_in_caller_chat,
    tells_home,
)
from claudio_maestro.automations.dispatch import RunStillStarting
from claudio_maestro.bots import chats
from claudio_maestro.bots import store as bot_store
from claudio_maestro.bots import texts as bot_texts
from claudio_maestro.bots.errors import BotError
from claudio_maestro.bots.items_texts import BOT_REPO_UNKNOWN
from claudio_maestro.bots.service import EFFORT_INVALID, MODEL_INVALID
from claudio_maestro.github import signin
from claudio_maestro.sessions import EFFORTS, MODEL_PATTERN
from claudio_maestro.sessions import _session_folder as session_folder

logger = logging.getLogger(__name__)

CARD_SAVED = "automation-saved"
DEFAULT_GRACE_MINUTES = 720
# How many times deleting a bot cancels the runs in flight and looks again before it deletes anyway.
MAX_DELETE_PASSES = 5
_BOT_SPEC_KEYS = ("botId", "runsIn", "chat", "resultsTo", "letBotReact", "agentSetup")
_PROJECT_ONLY_FIELDS = ("repo", "workspace", "reuseSession", "model", "effort")


@dataclass(frozen=True)
class Caller:
    """Who asks. `bot_id` is the bot whose chat the call comes from (None for a person or an ordinary chat);
    `session_id` is the chat it comes from (the card goes there). `look` and `tidy` mark a look around and a
    tidy-up of a bot."""

    session_id: str | None = None
    bot_id: str | None = None
    look: bool = False
    tidy: bool = False


class Canceller(Protocol):
    async def cancel(self, automation_id: str, run_id: str) -> dict: ...


class WaitCancel(Protocol):
    def cancelled(self, automation: dict) -> bool: ...


def _project_setup_given(fields: dict) -> bool:
    """Whether a request for a bot's automation carries what only a project's has. A `reuseSession` of false or None is
    as good as none (the CLI may send it); only true asks for a session to be reused."""
    if fields.get("reuseSession") is True:
        return True
    return any(fields.get(field) is not None for field in _PROJECT_ONLY_FIELDS if field != "reuseSession")


def _invalid(message: str) -> BotError:
    return BotError("invalid_argument", message)


def _not_found() -> BotError:
    return BotError("automation_not_found", texts.AUTOMATION_NOT_FOUND)


def _run_not_found() -> BotError:
    return BotError("run_not_found", texts.RUN_NOT_FOUND)


def _forbidden(message: str) -> BotError:
    return BotError("forbidden", message)


def _text(value: Any) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _model(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not MODEL_PATTERN.match(value):
        raise _invalid(MODEL_INVALID)
    return value


def _effort(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or value not in EFFORTS:
        raise _invalid(EFFORT_INVALID)
    return value


def _non_negative(value: Any, flag: str) -> int:
    if not _is_int(value) or value < 0:
        raise _invalid(texts.NON_NEGATIVE_INT.format(flag=flag))
    return value


def _positive(value: Any, flag: str) -> int:
    if not _is_int(value) or value <= 0:
        raise _invalid(texts.POSITIVE_INT.format(flag=flag))
    return value


def _precheck(value: Any) -> dict | None:
    """`{command, timeoutSeconds}` from what the wire gave (a blank command is no precheck)."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise _invalid(texts.PRECHECK_NEEDS_COMMAND)
    try:
        return precheck.normalize(value.get("command"), value.get("timeoutSeconds"))
    except (precheck.PrecheckTimeoutTooLarge, precheck.PrecheckTimeoutInvalid) as error:
        raise _invalid(str(error)) from error


def _name(value: Any) -> str:
    if not isinstance(value, str):
        raise _invalid(texts.RPC_NAME_MISSING)
    return value.strip() or texts.UNTITLED


def _prompt(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise _invalid(texts.RPC_PROMPT_MISSING)
    return value


# --- the project a project automation runs in -------------------------------------------------------------


def _ordinary(conn: Any) -> list[projects.Project]:
    return [p for p in projects.list_projects(conn) if p.kind == projects.REGULAR_KIND]


def _project_by_selector(conn: Any, ref: Any) -> projects.Project:
    """The registered project `--repo` names: `id:<n>`, `name:<name>` or `path:<folder>`, or a bare id, name or
    folder. Only the person's own projects (not a bot's folder, not the conversations without a project)."""
    unknown = _invalid(BOT_REPO_UNKNOWN.format(repo=ref))
    if not isinstance(ref, str) or not ref.strip() or "\x00" in ref:
        raise unknown
    ref = ref.strip()
    ordinary = _ordinary(conn)
    kind, _, value = ref.partition(":")
    if kind in ("id", "name", "path") and value:
        wanted = (kind, value.strip())
    elif ref.isdigit():
        wanted = ("id", ref)
    elif os.path.isabs(ref):
        wanted = ("path", ref)
    else:
        wanted = ("name", ref)
    kind, value = wanted
    for project in ordinary:
        if kind == "id" and str(project.id) == value:
            return project
        if kind == "name" and project.name == value:
            return project
        if kind == "path" and os.path.isabs(value) and os.path.realpath(project.path) == os.path.realpath(value):
            return project
    if kind == "name":
        folded = [p for p in ordinary if p.name.casefold() == value.casefold()]
        if len(folded) == 1:
            return folded[0]
    raise unknown


def _project_by_workspace(conn: Any, path: Any) -> tuple[projects.Project, str | None]:
    """`(project, worktree)` of a workspace: the folder of a registered project (worktree None) or a linked worktree
    of a repository inside one (proved by the pointers both ways, `sessions._session_folder`)."""
    unknown = _invalid(BOT_REPO_UNKNOWN.format(repo=path))
    if not isinstance(path, str) or not path.strip() or "\x00" in path or not os.path.isabs(path):
        raise unknown
    for project in _ordinary(conn):
        try:
            folder, _, worktree = session_folder(project, path)
        except Exception:  # InvalidDecisionError: not this project's folder or worktree
            continue
        return project, (str(Path(folder).resolve()) if worktree else None)
    raise unknown


# --- the service -------------------------------------------------------------------------------------------


class AutomationService:
    """Create, change, run and remove automations. Built by `engine.py`; `launch` starts a run on the loop (the
    scheduler's `launch_detached`), `canceller` is the dispatcher's `cancel`, `wait_ends` writes the end of a deleted
    wait, `sessions` shows the card, `bots` is the bot service, `on_changed` tells the screens."""

    def __init__(
        self,
        db_path: Path,
        *,
        clock: Callable[[], float],
        bots: Any,
        sessions: Any,
        launch: Callable[[str], None],
        canceller: Canceller,
        wait_ends: WaitCancel,
        on_changed: Callable[[], None] | None = None,
        running: Callable[[], bool] = lambda: True,
    ) -> None:
        self._db_path = db_path
        # Whether this instance runs automations (`settings.automations`): a Run now is refused when it does not.
        self._running = running
        self._clock = clock
        self._bots = bots
        self._sessions = sessions
        self._launch = launch
        self._canceller = canceller
        self._wait_ends = wait_ends
        self._on_changed = on_changed

    # --- who may ---------------------------------------------------------------------------------------

    @staticmethod
    def _allow(caller: Caller, *, writes: bool) -> None:
        if caller.tidy:
            raise _forbidden(texts.TIDY_UP_REFUSAL)
        if writes and caller.look:
            raise _forbidden(texts.LOOK_AROUND_REFUSAL)

    @staticmethod
    def _own(caller: Caller, bot_id: str | None) -> None:
        """A bot touches only its own automations; whoever else calls touches any."""
        if caller.bot_id is not None and bot_id != caller.bot_id:
            raise _forbidden(texts.BOT_OWN_AUTOMATIONS_ONLY)

    def _changed(self) -> None:
        if self._on_changed is None:
            return
        try:
            self._on_changed()
        except Exception:
            logger.exception("Falha ao avisar que as automações mudaram")

    # --- reading ---------------------------------------------------------------------------------------

    async def get(self, automation_id: str, *, caller: Caller | None = None) -> dict:
        self._allow(caller or Caller(), writes=False)
        row = await asyncio.to_thread(self._read, automation_id)
        if row is None:
            raise _not_found()
        return row

    def _read(self, automation_id: str) -> dict | None:
        with closing(db.connect(self._db_path)) as conn:
            return store.get_automation(conn, automation_id)

    async def list(self, *, caller: Caller | None = None) -> dict:
        """`{automations, firedWaits}`: every automation by name, and the ids of the waits whose run has started
        (they go when it ends, so the list says they are on their way out)."""
        self._allow(caller or Caller(), writes=False)
        return await asyncio.to_thread(self._list)

    def _list(self) -> dict:
        with closing(db.connect(self._db_path)) as conn:
            rows = store.list_automations(conn)
            fired = [
                row["id"] for row in rows
                if row["once"] is not None and waits.claimed(store.runs_page(conn, automation_id=row["id"])[0])
            ]
        return {"automations": rows, "firedWaits": fired}

    async def runs(
        self, *, automation_id: str | None = None, limit: Any = None, cursor: str | None = None,
        run_id: str | None = None, caller: Caller | None = None,
    ) -> dict:
        """The runs of an automation or of all, newest first, a page at a time (`nextCursor` is None on the last);
        or `{run}` for one named by `run_id` (which needs its automation)."""
        self._allow(caller or Caller(), writes=False)
        if run_id is not None and not automation_id:
            raise _invalid(texts.RUN_ID_NEEDS_AUTOMATION)
        size = None if limit is None else _positive(limit, "limit")
        return await asyncio.to_thread(self._runs, automation_id, size, cursor, run_id)

    def _runs(self, automation_id: str | None, limit: int | None, cursor: str | None, run_id: str | None) -> dict:
        with closing(db.connect(self._db_path)) as conn:
            if run_id is not None:
                run = store.get_run(conn, run_id)
                if run is None or run["automation_id"] != automation_id:
                    raise _run_not_found()
                return {"run": run}
            page, following = store.runs_page(conn, automation_id=automation_id, limit=limit, cursor=cursor)
        return {"runs": page, "nextCursor": following}

    # --- create ----------------------------------------------------------------------------------------

    async def create(self, fields: dict, *, caller: Caller | None = None) -> dict:
        caller = caller or Caller()
        self._allow(caller, writes=True)
        status = await signin.status() if fields.get("on") and fields.get("bot") is not None else None
        row, created = await asyncio.to_thread(self._create, fields, caller, status)
        if created:
            self._saved_card(caller, "created", row)
            self._changed()
        return row

    def _create(self, fields: dict, caller: Caller, status: str | None) -> tuple[dict, bool]:
        now = int(self._clock())
        with closing(db.connect(self._db_path)) as conn, db.transaction(conn):
            key = _text(fields.get("creationKey"))
            if key is not None:
                found = conn.execute("SELECT id FROM automations WHERE creation_key = ?", (key,)).fetchone()
                if found is not None:
                    existing = store.get_automation(conn, found["id"])
                    self._own(caller, existing["bot_id"])  # type: ignore[index]
                    return existing, False  # type: ignore[return-value]
            built = self._build(conn, fields, caller, now, status)
            if built.get("bot_id") and self._bots.is_deleting(built["bot_id"]):
                # The delete of the bot started after the look in `_bot_of`: whatever this transaction writes would be
                # missed by the delete's own (it holds the lock after us), so nothing is written.
                raise BotError("bot_not_found", bot_texts.REQUEST_BOT_NOT_FOUND.format(ref=built["bot_id"]))
            if key is not None:
                built["creation_key"] = key
            return store.insert_automation(conn, built, now=now), True

    def _build(self, conn: Any, fields: dict, caller: Caller, now: int, status: str | None) -> dict:
        row: dict[str, Any] = {"name": _name(fields.get("name")), "prompt": _prompt(fields.get("prompt"))}
        spec = fields.get("bot")
        is_bot = spec is not None
        wait = fields.get("once") is not None
        bot = None
        if is_bot:
            if _project_setup_given(fields):
                raise _invalid(texts.BOT_OWN_SETUP)
            bot = self._bot_of(conn, spec)
            self._own(caller, bot.id)
            row["bot_id"] = bot.id
            row["bot_target"] = self._new_bot_target(conn, bot, spec, fields, caller, wait=wait)
        else:
            self._own(caller, None)
            row.update(self._project_columns(conn, fields))
        # --- when it starts
        row.update(self._new_trigger(fields, bot=bot, is_bot=is_bot, wait=wait, now=now, status=status))
        row["precheck"] = _precheck(fields.get("precheck"))
        grace = fields.get("missedRunGraceMinutes")
        row["missed_run_grace_minutes"] = DEFAULT_GRACE_MINUTES if grace is None else _non_negative(
            grace, "missed-run-grace-minutes"
        )
        row["enabled"] = True if fields.get("enabled") is None else bool(fields["enabled"])
        row["timezone"], row["timezone_explicit"] = self._named_zone(fields) or (schedule.local_zone(), False)
        row["next_run_at"] = (
            schedule.next_after(row["rrule"], row["dtstart"], row["timezone"], now) if row["rrule"] else None
        )
        return row

    @staticmethod
    def _named_zone(fields: dict) -> tuple[str, bool] | None:
        """`(zone, explicit)` when the request names a zone, else None. A zone that comes is always the one used
        (the Orca's `input.timezone ?? local zone`) and counts as named, unless `timezoneExplicit` says false."""
        value, flag = fields.get("timezone"), fields.get("timezoneExplicit")
        if value is None:
            if flag:
                raise _invalid(texts.TIMEZONE_UNKNOWN.format(tz=value))
            return None
        if not isinstance(value, str) or not value.strip():
            raise _invalid(texts.TIMEZONE_UNKNOWN.format(tz=value))
        try:
            schedule.validate_timezone(value.strip())
        except schedule.ScheduleError as error:
            raise _invalid(error.message) from error
        return value.strip(), flag is not False

    def _bot_of(self, conn: Any, spec: Any) -> bot_store.Bot:
        ref = spec if isinstance(spec, str) else (spec.get("botId") if isinstance(spec, dict) else None)
        if not isinstance(ref, str) or not ref.strip():
            raise _invalid(bot_texts.REQUEST_BOT_NOT_FOUND.format(ref=ref))
        self._bots.require_enabled()
        bot = bot_store.find_bot(conn, ref.strip())
        if bot is None or self._bots.is_deleting(bot.id):
            raise BotError("bot_not_found", bot_texts.REQUEST_BOT_NOT_FOUND.format(ref=ref.strip()))
        return bot

    # --- the target of a bot

    @staticmethod
    def _chat_of(conn: Any, bot: bot_store.Bot, chat: Any) -> dict:
        """`{sessionId, title?}` of an open chat of the bot, or `bot_chat_gone`. `homeIfGone` is the Maestro's, never
        the client's, so it is not read."""
        session_id = chat.get("sessionId") if isinstance(chat, dict) else chat
        if not isinstance(session_id, str) or not session_id.strip():
            raise _invalid(texts.RUNS_IN_VALUES)
        session_id = session_id.strip()
        rows = chats.chat_records(conn, bot, session_id)
        if not rows or chats.is_closed(rows[0], bot):
            raise BotError("bot_chat_gone", texts.BOT_CHAT_GONE.format(bot=bot.name, id=session_id))
        title = chats.display_title(bot, session_id, rows[0]["title"])
        return {"sessionId": session_id, **({"title": title} if title else {})}

    @staticmethod
    def _setup_of(value: Any) -> dict | None:
        if value is None:
            return None
        if not isinstance(value, dict):
            raise _invalid(EFFORT_INVALID)
        chosen = {"model": _model(value.get("model")), "effort": _effort(value.get("effort"))}
        chosen = {key: found for key, found in chosen.items() if found is not None}
        return chosen or None

    def _new_bot_target(
        self, conn: Any, bot: bot_store.Bot, spec: Any, fields: dict, caller: Caller, *, wait: bool,
    ) -> dict:
        spec = spec if isinstance(spec, dict) else {}
        runs_in = spec.get("runsIn")
        if runs_in not in (None, "new", "chat"):
            raise _invalid(texts.RUNS_IN_VALUES)
        results = spec.get("resultsTo")
        if results not in (None, "chat", "none"):
            raise _invalid(texts.RESULTS_TO_VALUES)
        target: dict[str, Any] = {}
        chat = spec.get("chat")
        if chat is not None:
            if runs_in == "new":
                raise _invalid(texts.RUNS_IN_VALUES)
            runs_in = "chat"
            target["chat"] = self._chat_of(conn, bot, chat)
        said_where = runs_in is not None
        target["runsIn"] = runs_in or ("chat" if wait else "new")
        target["resultsTo"] = results or "chat"
        # On by default: only an explicit `false` leaves the bot from reacting.
        if tells_home(target) and spec.get("letBotReact") is not False:
            target["letBotReact"] = True
        setup = self._setup_of(spec.get("agentSetup"))
        if setup is not None:
            if target["runsIn"] != "new":
                raise _invalid(texts.MODEL_NEEDS_NEW)
            target["agentSetup"] = setup
        default = bool(fields.get("runsInDefault")) or not said_where
        return target_in_caller_chat(
            conn, bot, target, caller.session_id if caller.bot_id == bot.id else None,
            wait=wait, runs_in_default=default,
        )

    # --- the target of a project

    def _project_columns(self, conn: Any, fields: dict) -> dict:
        repo, workspace = fields.get("repo"), fields.get("workspace")
        if repo is not None and workspace is not None:
            raise _invalid(texts.REPO_AND_WORKSPACE)
        if repo is None and workspace is None:
            raise _invalid(texts.NEEDS_REPO_OR_WORKSPACE)
        if repo is not None:
            project, worktree = _project_by_selector(conn, repo), None
        else:
            project, worktree = _project_by_workspace(conn, workspace)
        return {
            "project_id": project.id, "workspace_path": worktree, "reuse_session": bool(fields.get("reuseSession")),
            "model": _model(fields.get("model")), "effort": _effort(fields.get("effort")),
        }

    # --- the trigger: a schedule, events, or a wait

    def _new_trigger(
        self, fields: dict, *, bot: Any, is_bot: bool, wait: bool, now: int, status: str | None,
    ) -> dict:
        rules = self._rules(fields.get("on"), bot=bot, is_bot=is_bot, status=status, now=now)
        once: dict | None = None
        if wait:
            if not is_bot:
                raise _invalid(texts.ONCE_ONLY_BOTS)
            once = self._once(fields.get("once"), rules=rules, created_at=now)
        rrule, dtstart = fields.get("rrule"), fields.get("dtstart")
        placeholder = (rrule in (None, "", schedule.EVENT_ONLY[0])) and (
            dtstart is None or dtstart == schedule.EVENT_ONLY_DTSTART
        )
        if wait:
            if rrule not in (None, "") and dtstart is not None and dtstart != schedule.EVENT_ONLY_DTSTART:
                raise _invalid(texts.ONCE_NOT_SCHEDULE)
            return {"rrule": "", "dtstart": schedule.EVENT_ONLY_DTSTART, "once": once, "on_rules": rules or None}
        if rrule is None and dtstart is None:
            if not rules:
                raise _invalid(texts.RPC_TRIGGER_MISSING)
            placeholder = True
        if placeholder and dtstart == schedule.EVENT_ONLY_DTSTART and not rules:
            raise _invalid(texts.NEEDS_SCHEDULE_OR_EVENT)
        if placeholder and rules:
            return {"rrule": "", "dtstart": schedule.EVENT_ONLY_DTSTART, "once": None, "on_rules": rules}
        if not isinstance(rrule, str) or not rrule.strip():
            raise _invalid(texts.RPC_TRIGGER_MISSING)
        if not _is_int(dtstart) or dtstart < 0:
            raise _invalid(texts.RPC_START_MISSING)
        if dtstart >= schedule.EVENT_ONLY_DTSTART and not rules:
            raise _invalid(texts.NEEDS_SCHEDULE_OR_EVENT)
        return {
            "rrule": self._canonical(rrule), "dtstart": dtstart, "once": None, "on_rules": rules or None,
        }

    @staticmethod
    def _canonical(rrule: str) -> str:
        try:
            return schedule.canonical(rrule)
        except schedule.ScheduleError as error:
            raise _invalid(error.message) from error

    @staticmethod
    def _rules(value: Any, *, bot: Any, is_bot: bool, status: str | None, now: int) -> builtins.list[dict]:
        """The `--on` rules of the request, parsed, and refused for a project or for a bot that cannot hear them."""
        if value is None:
            return []
        rules = events.parse_rules(value)
        if not rules:
            return []
        if not is_bot:
            raise _invalid(texts.ON_ONLY_BOTS)
        events.check_rules(rules, bot=bot.name, status=status or "signed-out")
        for rule in rules:
            rule.pop("savedAt", None)
            if rule["event"] == "workflow_finished":
                rule["savedAt"] = now
        return rules

    @staticmethod
    def _once(value: Any, *, rules: builtins.list[dict], created_at: int) -> dict:
        if not isinstance(value, dict):
            raise _invalid(texts.ONCE_NEEDS_START)
        by = value.get("by")
        if by is None and not rules:
            raise _invalid(texts.ONCE_NEEDS_START)
        try:
            waits.check_once({"by": by} if by is not None else None, created_at=created_at)
        except waits.OnceError as error:
            raise _invalid(str(error)) from error
        return {"by": int(by)} if by is not None else {}

    # --- edit ------------------------------------------------------------------------------------------

    async def update(self, automation_id: str, changes: dict, *, caller: Caller | None = None) -> dict:
        """A partial change: what `changes` names is replaced (a key set to None clears what can be cleared)."""
        caller = caller or Caller()
        self._allow(caller, writes=True)
        status = await signin.status() if changes.get("on") else None
        row = await asyncio.to_thread(self._update, automation_id, changes, caller, status)
        self._saved_card(caller, "updated", row)
        self._changed()
        return row

    def _update(self, automation_id: str, changes: dict, caller: Caller, status: str | None) -> dict:
        now = int(self._clock())
        with closing(db.connect(self._db_path)) as conn, db.transaction(conn):
            current = store.get_automation(conn, automation_id)
            if current is None:
                raise _not_found()
            self._own(caller, current["bot_id"])
            values = self._changed_fields(conn, current, changes, caller, now, status)
            return store.update_automation(conn, automation_id, values, now=now)

    def _changed_fields(
        self, conn: Any, current: dict, changes: dict, caller: Caller, now: int, status: str | None,
    ) -> dict:
        is_bot = current["bot_id"] is not None
        values: dict[str, Any] = {}
        if "name" in changes:
            values["name"] = _name(changes["name"])
        if "prompt" in changes:
            values["prompt"] = _prompt(changes["prompt"])
        bot = None
        if is_bot:
            bot = bot_store.get_bot(conn, current["bot_id"])
            if bot is None:
                raise BotError("bot_not_found", texts.BOT_GONE_ON_EDIT)
            if _project_setup_given(changes):
                raise _invalid(texts.BOT_OWN_SETUP)
            if "bot" in changes and changes["bot"] is not None:
                values["bot_target"] = self._edited_bot_target(conn, bot, current, changes["bot"], caller)
        else:
            if changes.get("bot") is not None:
                raise _invalid(texts.NO_MOVE_BOT_PROJECT)
            values.update(self._edited_project(conn, current, changes))
        values.update(self._edited_trigger(current, changes, bot=bot, is_bot=is_bot, now=now, status=status))
        if "precheck" in changes:
            values["precheck"] = _precheck(changes["precheck"])
        if "missedRunGraceMinutes" in changes and changes["missedRunGraceMinutes"] is not None:
            values["missed_run_grace_minutes"] = _non_negative(changes["missedRunGraceMinutes"], "missed-run-grace-minutes")
        if "enabled" in changes and changes["enabled"] is not None:
            values["enabled"] = bool(changes["enabled"])
        self._edited_zone_and_next(current, changes, values, now)
        return values

    def _edited_project(self, conn: Any, current: dict, changes: dict) -> dict:
        values: dict[str, Any] = {}
        repo, workspace = changes.get("repo"), changes.get("workspace")
        if repo is not None or workspace is not None:
            values.update({
                key: found for key, found in self._project_columns(
                    conn, {"repo": repo, "workspace": workspace},
                ).items() if key in ("project_id", "workspace_path")
            })
        if "reuseSession" in changes and changes["reuseSession"] is not None:
            values["reuse_session"] = bool(changes["reuseSession"])
        if "model" in changes:
            values["model"] = _model(changes["model"])
        if "effort" in changes:
            values["effort"] = _effort(changes["effort"])
        return values

    def _edited_bot_target(
        self, conn: Any, bot: bot_store.Bot, current: dict, spec: Any, caller: Caller,
    ) -> dict:
        """The saved target with the parts `spec` names replaced. A new `runsIn` drops the chat chosen before, unless
        the spec chooses one. `letBotReact` is kept as saved unless the spec says it, comes on when the result
        starts to reach the Home Chat, and goes when it stops."""
        spec = spec if isinstance(spec, dict) else {"botId": spec}
        named = spec.get("botId")
        if named is not None:
            other = bot_store.find_bot(conn, named) if isinstance(named, str) else None
            if other is None or other.id != current["bot_id"]:
                if caller.bot_id is not None:
                    raise _forbidden(texts.BOT_OWN_AUTOMATIONS_ONLY)
                raise _invalid(texts.NO_MOVE_BETWEEN_BOTS)
        target = dict(current["bot_target"] or {})
        told_home = tells_home(target)
        if "runsIn" in spec and spec["runsIn"] is not None:
            if spec["runsIn"] not in ("new", "chat"):
                raise _invalid(texts.RUNS_IN_VALUES)
            target["runsIn"] = spec["runsIn"]
            target.pop("chat", None)
        if "chat" in spec:
            if spec["chat"] is None:
                target.pop("chat", None)
            else:
                if spec.get("runsIn") == "new":
                    raise _invalid(texts.RUNS_IN_VALUES)
                target["runsIn"] = "chat"
                target["chat"] = self._chat_of(conn, bot, spec["chat"])
        if "resultsTo" in spec and spec["resultsTo"] is not None:
            if spec["resultsTo"] not in ("chat", "none"):
                raise _invalid(texts.RESULTS_TO_VALUES)
            target["resultsTo"] = spec["resultsTo"]
        react = spec.get("letBotReact")
        if not tells_home(target) or (react is not None and not react):
            target.pop("letBotReact", None)
        elif react or not told_home:
            target["letBotReact"] = True
        if "agentSetup" in spec:
            setup = self._setup_of(spec["agentSetup"])
            if setup is None:
                target.pop("agentSetup", None)
            else:
                target["agentSetup"] = setup
        target.setdefault("runsIn", "new")
        target.setdefault("resultsTo", "chat")
        if target.get("agentSetup") and target["runsIn"] != "new":
            raise _invalid(texts.MODEL_NEEDS_NEW)
        return target

    def _edited_trigger(
        self, current: dict, changes: dict, *, bot: Any, is_bot: bool, now: int, status: str | None,
    ) -> dict:
        values: dict[str, Any] = {}
        rules = current["on_rules"] or []
        if "on" in changes:
            prior = {rule["id"]: rule.get("savedAt", current["created_at"]) for rule in rules}
            rules = self._rules(changes["on"], bot=bot, is_bot=is_bot, status=status, now=now)
            for rule in rules:
                if rule["event"] == "workflow_finished" and rule["id"] in prior:
                    rule["savedAt"] = prior[rule["id"]]
            values["on_rules"] = rules or None
        wait = current["once"] is not None
        if "once" in changes and changes["once"] is not None:
            if not wait:
                raise _invalid(texts.ONCE_NOT_SCHEDULE if is_bot else texts.ONCE_ONLY_BOTS)
            values["once"] = self._once(changes["once"], rules=rules, created_at=current["created_at"])
        if "rrule" in changes or "dtstart" in changes:
            rrule = changes["rrule"] if "rrule" in changes else current["rrule"]
            dtstart = changes["dtstart"] if "dtstart" in changes else current["dtstart"]
            if rrule and not rules and not (_is_int(dtstart) and dtstart < schedule.EVENT_ONLY_DTSTART):
                raise _invalid(texts.RPC_START_MISSING if not wait else texts.ONCE_NOT_SCHEDULE)
            if rrule and _is_int(dtstart) and dtstart < schedule.EVENT_ONLY_DTSTART:
                if wait:
                    raise _invalid(texts.ONCE_NOT_SCHEDULE)
                values["rrule"], values["dtstart"] = self._canonical(rrule), dtstart
            elif not wait:
                if not rules:
                    raise _invalid(texts.NEEDS_SCHEDULE_OR_EVENT)
                values["rrule"], values["dtstart"] = "", schedule.EVENT_ONLY_DTSTART
        if wait:
            if (values.get("once", current["once"]) or {}).get("by") is None and not rules:
                raise _invalid(texts.ONCE_NEEDS_START)
        elif not values.get("rrule", current["rrule"]) and not rules:
            raise _invalid(texts.NEEDS_SCHEDULE_OR_EVENT)
        return values

    def _edited_zone_and_next(self, current: dict, changes: dict, values: dict, now: int) -> None:
        """The zone, and `next_run_at` recomputed only when the schedule or the zone changed or the automation was
        resumed (reference G 2.3): any other save leaves the next run where it was. A zone the person named is kept by
        a save that names none; one that comes is used and counts as named (unless `timezoneExplicit` is false)."""
        explicit = current["timezone_explicit"]
        zone = current["timezone"]
        named = self._named_zone(changes)
        if named is not None:
            zone, explicit = named
        elif not explicit:
            zone = schedule.local_zone()
        values["timezone"], values["timezone_explicit"] = zone, explicit
        rrule = values.get("rrule", current["rrule"])
        dtstart = values.get("dtstart", current["dtstart"])
        enabled = values.get("enabled", current["enabled"])
        resumed = enabled and not current["enabled"] and current["once"] is None
        moved = (rrule, dtstart, zone) != (current["rrule"], current["dtstart"], current["timezone"])
        if rrule and (moved or resumed):
            values["next_run_at"] = schedule.next_after(rrule, dtstart, zone, now)
        elif not rrule:
            values["next_run_at"] = None

    # --- run now, cancel -------------------------------------------------------------------------------

    async def run_now(self, automation_id: str, *, caller: Caller | None = None) -> dict:
        """A run at once (reference G 12): whatever `enabled` says, with no precheck, without moving `next_run_at`
        and without spending a wait. An automation with event rules gets the last event it was started by again."""
        caller = caller or Caller()
        self._allow(caller, writes=True)
        if not self._running():
            raise BotError("automationsOff", texts.AUTOMATIONS_OFF)
        run = await asyncio.to_thread(self._make_manual_run, automation_id, caller)
        self._launch(run["id"])
        self._changed()
        return run

    def _make_manual_run(self, automation_id: str, caller: Caller) -> dict:
        now = int(self._clock())
        with closing(db.connect(self._db_path)) as conn, db.transaction(conn):
            automation = store.get_automation(conn, automation_id)
            if automation is None:
                raise _not_found()
            self._own(caller, automation["bot_id"])
            event = None
            if automation["on_rules"]:
                for earlier in store.runs_page(conn, automation_id=automation_id)[0]:
                    if earlier["event"] is not None:
                        event = earlier["event"]
                        break
            run, _ = store.create_run(
                conn, automation, trigger="manual", scheduled_for=now, event=event, now=now,
            )
            return run

    async def cancel_run(self, automation_id: str, run_id: str, *, caller: Caller | None = None) -> dict:
        caller = caller or Caller()
        self._allow(caller, writes=True)
        automation = await asyncio.to_thread(self._read, automation_id)
        if automation is None:
            raise _not_found()
        self._own(caller, automation["bot_id"])
        try:
            run = await self._canceller.cancel(automation_id, run_id)
        except store.RunNotFound as error:
            raise _run_not_found() from error
        except RunStillStarting as error:
            raise BotError("run_still_starting", texts.RUN_STILL_STARTING) from error
        self._changed()
        return run

    # --- delete ----------------------------------------------------------------------------------------

    async def delete(self, automation_id: str, *, caller: Caller | None = None) -> None:
        caller = caller or Caller()
        self._allow(caller, writes=True)
        automation = await asyncio.to_thread(self._read, automation_id)
        if automation is None:
            raise _not_found()
        self._own(caller, automation["bot_id"])
        if automation["once"] is not None:
            # A wait that still waited is recorded as cancelled before it goes (the stamp and the items' events).
            self._wait_ends.cancelled(automation)
        await asyncio.to_thread(self._remove, automation_id)
        self._changed()

    def _remove(self, automation_id: str) -> None:
        with closing(db.connect(self._db_path)) as conn, db.transaction(conn):
            store.delete_automation(conn, automation_id)

    async def delete_for_bot(self, bot_id: str) -> None:
        """The bot is being deleted (reference G 8.5): its runs in flight stop being watched and its automations go,
        with their runs. A run still starting needs no cancel: its automation is gone, and the dispatcher ends it.

        Reading and removing is one transaction: it finds the runs in flight and, when there are none, deletes every
        automation of the bot there is at that moment (an automation a `create` wrote meanwhile included). Runs in
        flight are cancelled between two such looks, so the loop ends when a look finds none."""
        for _ in range(MAX_DELETE_PASSES):
            flying = await asyncio.to_thread(self._take_bot, bot_id)
            if flying is None:
                self._changed()
                return
            for automation_id, run_id in flying:
                try:
                    await self._canceller.cancel(automation_id, run_id)
                except Exception:
                    logger.exception("Falha ao cancelar o run %s da automação %s", run_id, automation_id)
        await asyncio.to_thread(self._take_bot, bot_id, force=True)
        self._changed()

    def _take_bot(self, bot_id: str, *, force: bool = False) -> builtins.list[tuple[str, str]] | None:
        """The `(automation, run)` pairs in flight of the bot's automations, to cancel; None when there were none (or
        `force`) and everything of the bot was deleted, in the same transaction."""
        with closing(db.connect(self._db_path)) as conn, db.transaction(conn):
            ids = [row["id"] for row in conn.execute("SELECT id FROM automations WHERE bot_id = ?", (bot_id,))]
            flying = [
                (row["automation_id"], row["id"]) for row in conn.execute(
                    f"SELECT id, automation_id FROM automation_runs WHERE status = 'dispatched'"
                    f" AND automation_id IN ({', '.join('?' * len(ids))}) ORDER BY created_at, id", ids,
                )
            ] if ids else []
            if flying and not force:
                return flying
            for automation_id in ids:
                store.delete_automation(conn, automation_id)
            return None

    # --- the card of the chat that saved ---------------------------------------------------------------

    def _saved_card(self, caller: Caller, kind: str, automation: dict) -> None:
        """"Automação salva", in the chat the call came from, when that chat is open. Never fails the save."""
        if caller.session_id is None:
            return
        text = (texts.SAVED_CARD_CREATED if kind == "created" else texts.SAVED_CARD_UPDATED).format(
            name=automation["name"]
        )
        card = {
            "presentation": CARD_SAVED, "kind": kind,
            "automation": {
                **automation_facts(automation), "enabled": automation["enabled"],
                "nextRunAt": automation["next_run_at"], "timezone": automation["timezone"],
            },
        }
        try:
            self._sessions.add_automation_card(
                caller.session_id, f"{CARD_SAVED}:{automation['id']}:{uuid.uuid4().hex}", card, text,
            )
        except Exception:
            logger.exception("Falha ao mostrar o cartão da automação %s", automation["id"])

