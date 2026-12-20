"""`maestro automations <command>`: the automations as a person or an agent reads and writes them (RA C; SPEC 4.7).

The commands are the ones of the Orca's `orca automations`: `list`, `show`, `create`, `watch-pr`, `edit`,
`trigger-options`, `remove` (alias `delete`), `run`, `cancel-run` and `runs`. Each builds the parameters of the
`automation.*` methods of the runtime socket (`automations/rpc.py`), calls them and prints the answer as the short
text of the texts appendix (`--json`: the answer line; `--full`: all of it, indented). Who calls is the session the
command runs in, never a flag.

What the command line settles before it calls (a wrong one exits with 2, as the other commands of `maestro`):
- the schedule: a preset, `--time` and `--day` become the RRULE of `schedule.preset_rrule`, a cron or an RRULE is
  put in its stored form, `dtstart` is now, and `--trigger none` (edit) is the placeholder of an automation that
  only events or a wait start;
- `--by` is a date and time that names its zone (`2026-12-11T15:00:00-03:00`), in the future;
- `--once`, `--enabled`, `--disabled`, `--reuse-session` and `--fresh-session` take no value (they would read the
  next word as one, so the word is refused);
- the flags the Maestro has no use for (`--host`, `--project`, `--workspace-mode`, `--setup`, a provider that is not
  Claude, ...) are named and refused;
- `--timezone` is sent with `timezoneExplicit`; without it the service keeps the zone of the computer.

What takes more than one call: `edit` reads the automation first (the target of a bot and a project differ, and
`--model`, `--effort` and `--precheck-timeout` keep what is saved); `create --item` asks the item for the checks
of RA L 6.2 and tries the link before it creates, then links; `runs` without `--limit` and `--cursor` reads every
page; `show` and `create` look the project folder up for the `workspaceId` line.
"""

import argparse
import json
import os
import re
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from claudio_maestro.automations import events, schedule, texts
from claudio_maestro.automations.waits import WAIT_MAX_DEADLINE_MS
from claudio_maestro.bots import items_texts
from claudio_maestro.bots.items_store import CLOSED_STATUSES
from claudio_maestro.bots.items_views import local_time
from claudio_maestro.github.gh import validate_repo
from claudio_maestro.maestro_cli import client, output
from claudio_maestro.maestro_cli.orchestration import UsageError, _compact

AGENT = "claude"
PAGE_MAX = 100
DAILY_PRECHECK_MAX_SECONDS = 600
WATCH_PR_DEFAULT_MS = 2 * 60 * 60 * 1000
# The values `--runs-in` and `--results-to` take, and what a project folder is called when it is the project.
_BOT_WORD = "bot"

# The few texts of this command that the appendix of the texts does not have (decisão do Claude).
USAGE_ERROR = "maestro automations {command}: erro: {error}"
PROMPT_MISSING = "Falta --prompt."
MODEL_BOT_ALONE = "--model bot usa o modelo do próprio bot; tire --effort."  # 'drop --model and --effort' (--agent bot)
MODEL_BOT_PROJECT = "--model bot só vale para a automação de um bot."
EDIT_NOTHING = "Nada para mudar: passe ao menos uma flag de edição (veja a ajuda do edit)."

# The flags the Orca has and the Maestro does not, by what the refusal tells about them (texts 1.20).
_CUT_FLAGS = {
    "provider": texts.FLAG_HINT_AGENT, "agent": texts.FLAG_HINT_AGENT, "extra-agent-args": texts.FLAG_HINT_AGENT,
    "host": texts.FLAG_HINT_HOST, "project": texts.FLAG_HINT_HOST, "project-host-setup": texts.FLAG_HINT_HOST,
    "source-context": texts.FLAG_HINT_HOST, "environment": texts.FLAG_HINT_HOST,
    "pairing-code": texts.FLAG_HINT_HOST,
    "workspace-mode": texts.FLAG_HINT_WORKSPACE, "base-branch": texts.FLAG_HINT_WORKSPACE,
    "setup": texts.FLAG_HINT_WORKSPACE,
}
# Flags with no value in the Orca's parser: a word after one is read as its value, and refused.
_VALUELESS = ("once", "enabled", "disabled", "reuse_session", "fresh_session")
_MISSING = "\x00missing"  # `--precheck` with nothing after it


class _Fail(Exception):
    """The runtime refused (or is not there): the envelope to print and the exit code."""

    def __init__(self, envelope: dict[str, Any], exit_code: int = output.EXIT_RUNTIME_ERROR, text: str | None = None) -> None:
        super().__init__(text or output.error_text(envelope))
        self.envelope = envelope
        self.exit_code = exit_code
        self.text = text or output.error_text(envelope)

    @property
    def code(self) -> str:
        return str(self.envelope["error"]["code"])

    @property
    def message(self) -> str:
        return str(self.envelope["error"]["message"])


def _failure(code: str, message: str) -> _Fail:
    return _Fail(output.error_envelope(code, message))


class _Api:
    """The calls of one command; `envelope` is the answer of its `automation.*` call (what `--json` prints, with the
    result the command made of it), never one of the lookups around it."""

    def __init__(self, socket_path: Path, token: str | None) -> None:
        self._socket_path = socket_path
        self._token = token
        self.envelope: dict[str, Any] = {"ok": True}

    def call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        try:
            envelope = client.call(method, params, socket_path=self._socket_path, token=self._token)
        except client.RuntimeNotRunning as exc:
            raise _Fail(output.error_envelope("runtime_not_running", str(exc)), output.EXIT_NOT_RUNNING, str(exc)) from None
        except client.RuntimeCallError as exc:
            raise _Fail(output.error_envelope(exc.code, str(exc))) from None
        if not envelope["ok"]:
            raise _Fail(envelope)
        if method.startswith("automation."):
            self.envelope = envelope
        return envelope.get("result") or {}


# --- Reading flags ----------------------------------------------------------------------------------------------


def _now_ms() -> int:
    return int(time.time() * 1000)


def _iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, UTC).strftime("%Y-%m-%dT%H:%M:%S.") + f"{int(ms) % 1000:03d}Z"


def _positive(value: str | None, flag: str) -> int | None:
    if value is None:
        return None
    text = value.strip()
    if not re.fullmatch(r"[0-9]+", text, re.ASCII) or int(text) <= 0:
        raise UsageError(texts.POSITIVE_INT.format(flag=flag))
    return int(text)


def _valueless(args: argparse.Namespace, name: str) -> bool | None:
    """True when the flag was given, None when not; a word after it is a usage error."""
    value = getattr(args, name, None)
    if value is None:
        return None
    if value is not True:
        raise UsageError(texts.FLAG_NO_VALUE.format(flag=name.replace("_", "-")))
    return True


def _refuse_cut_flags(args: argparse.Namespace) -> None:
    for flag, hint in _CUT_FLAGS.items():
        value = getattr(args, flag.replace("-", "_"), None)
        if value is None:
            continue
        # The agent is always Claude: naming it is harmless.
        if flag in ("provider", "agent") and value.strip().lower() == AGENT:
            continue
        raise UsageError(texts.FLAG_NOT_IN_MAESTRO.format(flag=flag) + hint)
    for name in _VALUELESS:
        _valueless(args, name)


def _id(args: argparse.Namespace) -> str:
    positional, flag = getattr(args, "id", None), getattr(args, "id_flag", None)
    if positional is not None and flag is not None:
        raise UsageError(texts.ID_TWICE)
    found = positional if positional is not None else flag
    if found is None or not found.strip():
        raise UsageError(texts.RPC_ID_MISSING)
    return found.strip()


def _name(args: argparse.Namespace) -> str:
    if args.name is None or not args.name.strip():
        raise UsageError(texts.NAME_MISSING)
    return args.name


def _prompt(value: str | None, *, required: bool) -> str | None:
    if value is None:
        if required:
            raise UsageError(PROMPT_MISSING)
        return None
    if not value.strip():
        raise UsageError(texts.PROMPT_BLANK)
    return value  # saved as typed, with no trim


def _enabled(args: argparse.Namespace) -> bool | None:
    enabled, disabled = _valueless(args, "enabled"), _valueless(args, "disabled")
    if enabled and disabled:
        raise UsageError(texts.ENABLED_AND_DISABLED)
    return True if enabled else False if disabled else None


def _reuse(args: argparse.Namespace) -> bool | None:
    reuse, fresh = _valueless(args, "reuse_session"), _valueless(args, "fresh_session")
    if reuse and fresh:
        raise UsageError(texts.REUSE_AND_FRESH)
    return True if reuse else False if fresh else None


def _timezone(args: argparse.Namespace) -> dict[str, Any]:
    if args.timezone is None:
        return {}
    zone = args.timezone.strip()
    try:
        schedule.validate_timezone(zone)
    except schedule.ScheduleError as error:
        raise UsageError(error.message) from None
    return {"timezone": zone, "timezoneExplicit": True}


def _day(value: str | None) -> int | None:
    if value is None:
        return None
    if not re.fullmatch(r"[0-9]+", value.strip(), re.ASCII) or int(value) > 6:
        raise UsageError(texts.DAY_RANGE)
    return int(value)


def _schedule(args: argparse.Namespace, *, edit: bool) -> dict[str, Any] | None:
    """`{rrule, dtstart}` of `--trigger`/`--schedule` with `--time` and `--day`, or None when none is given."""
    trigger, other = args.trigger, args.schedule
    if trigger is not None and other is not None:
        raise UsageError(texts.TRIGGER_AND_SCHEDULE)
    raw = trigger if trigger is not None else other
    if raw is None:
        for flag in ("time", "day"):
            if getattr(args, flag) is not None:
                raise UsageError(texts.TIME_DAY_NEED_TRIGGER.format(flag=flag))
        return None
    word = raw.strip().lower()
    if edit and word == "none":
        if args.time is not None or args.day is not None:
            raise UsageError(texts.TIME_DAY_NEED_SCHEDULE)
        return {"rrule": "", "dtstart": schedule.EVENT_ONLY_DTSTART}
    if word == "manual":
        raise UsageError(texts.TRIGGER_MANUAL)
    day = _day(args.day)
    try:
        if word in schedule.PRESETS or args.time is not None or day is not None:
            rrule = schedule.preset_rrule(word, time=args.time, day=day)
        else:
            rrule = schedule.canonical(raw, cli=True)
    except schedule.ScheduleError as error:
        raise UsageError(error.message) from None
    return {"rrule": rrule, "dtstart": _now_ms()}


def _by_ms(raw: str) -> int:
    """`--by`: a date and time that names its zone, in the future."""
    try:
        moment = datetime.fromisoformat(raw.strip())
    except ValueError:
        raise UsageError(texts.BY_FORMAT) from None
    if moment.tzinfo is None:
        raise UsageError(texts.BY_FORMAT)
    ms = int(moment.timestamp() * 1000)
    if ms <= _now_ms():
        raise UsageError(texts.BY_IN_FUTURE)
    return ms


def _once(args: argparse.Namespace) -> dict[str, Any] | None:
    once = _valueless(args, "once")
    if args.by is None:
        return {} if once else None
    if not once:
        raise UsageError(texts.BY_NEEDS_ONCE)
    return {"by": _by_ms(args.by)}


def _on(values: list[str] | None) -> list[str] | None:
    """`--on` events as written; `none` (alone) is the empty list, which clears them."""
    if values is None:
        return None
    given = [value.strip() for value in values]
    if any(not value for value in given):
        raise UsageError(texts.ON_NEEDS_EVENT)
    if any(value.lower() == "none" for value in given):
        if len(given) > 1:
            raise UsageError(texts.ON_NONE_WITH_EVENTS)
        return []
    return given


def _precheck(args: argparse.Namespace, saved: dict[str, Any] | None) -> tuple[bool, dict[str, Any] | None]:
    """`(changed, precheck)`: without `--precheck` the saved command and timeout stay, a timeout alone retimes the
    saved command, a blank command removes the precheck, a command keeps the saved timeout unless one is given."""
    command = args.precheck
    if command == _MISSING:
        raise UsageError(texts.PRECHECK_NEEDS_COMMAND)
    timeout = _positive(args.precheck_timeout, "precheck-timeout")
    if timeout is not None and timeout > DAILY_PRECHECK_MAX_SECONDS:
        raise UsageError(texts.PRECHECK_TIMEOUT_MAX)
    if command is None:
        if timeout is None:
            return False, None
        if saved is None:
            raise UsageError(texts.PRECHECK_TIMEOUT_NEEDS_PRECHECK)
        return True, {"command": saved["command"], "timeoutSeconds": timeout}
    if not command.strip():
        return True, None
    kept = timeout if timeout is not None else (saved or {}).get("timeoutSeconds")
    return True, _compact({"command": command, "timeoutSeconds": kept})


def _runs_in(value: str | None) -> tuple[str | None, str | None]:
    """`(runsIn, chat id)` of `--runs-in new|chat|chat:<id>`."""
    if value is None:
        return None, None
    word = value.strip()
    if word in ("new", "chat"):
        return word, None
    if word.startswith("chat:") and word[5:].strip():
        return "chat", word[5:].strip()
    raise UsageError(texts.RUNS_IN_VALUES)


def _results_to(value: str | None) -> str | None:
    if value is None:
        return None
    if value.strip() not in ("chat", "none"):
        raise UsageError(texts.RESULTS_TO_VALUES)
    return value.strip()


def _model_choice(args: argparse.Namespace, *, bot: bool) -> tuple[str | None, str | None, bool]:
    """`(model, effort, back_to_the_bot)`: `--model bot` is the bot's own model and takes no `--effort`."""
    model, effort = args.model, args.effort
    if model is not None and model.strip().lower() == _BOT_WORD:
        if not bot:
            raise UsageError(MODEL_BOT_PROJECT)
        if effort is not None:
            raise UsageError(MODEL_BOT_ALONE)
        return None, None, True
    return model, effort, False


def _refuse_project_flags_with_bot(args: argparse.Namespace) -> None:
    for flag in ("repo", "workspace"):
        if getattr(args, flag) is not None:
            raise UsageError(texts.NOT_WITH_BOT.format(flag=flag))
    for flag in ("reuse_session", "fresh_session"):
        if getattr(args, flag) is not None:
            raise UsageError(texts.NOT_WITH_BOT.format(flag=flag.replace("_", "-")))


# --- create -----------------------------------------------------------------------------------------------------


def _bot_spec_for_create(args: argparse.Namespace, *, wait: bool) -> tuple[dict[str, Any], bool]:
    """`(bot, runsInDefault)`: the target of a new automation of a bot."""
    runs_in, chat = _runs_in(args.runs_in)
    spec: dict[str, Any] = {"botId": args.bot.strip()}
    if runs_in is not None:
        spec["runsIn"] = runs_in
    if chat is not None:
        spec["chat"] = {"sessionId": chat}
    results = _results_to(args.results_to)
    if results is not None:
        spec["resultsTo"] = results
    model, effort, _ = _model_choice(args, bot=True)
    setup = _compact({"model": model, "effort": effort})
    if setup:
        spec["agentSetup"] = setup
    # Where it runs was not said, or a wait said `chat` with no chat: the chat that asks may take it (the service).
    return spec, args.runs_in is None or (wait and runs_in == "chat" and chat is None)


def _project_fields(args: argparse.Namespace) -> tuple[dict[str, Any], str | None]:
    """The target of a project automation, and the folder it was taken from when no target was named."""
    if args.repo is not None and args.workspace is not None:
        raise UsageError(texts.REPO_AND_WORKSPACE)
    fields: dict[str, Any] = {}
    cwd = None
    if args.repo is not None:
        fields["repo"] = args.repo
    elif args.workspace is not None:
        fields["workspace"] = args.workspace
    else:
        cwd = os.getcwd()
        fields["workspace"] = cwd
    reuse = _reuse(args)
    if reuse is not None:
        fields["reuseSession"] = reuse
    model, effort, _ = _model_choice(args, bot=False)
    fields.update(_compact({"model": model, "effort": effort}))
    return fields, cwd


def _check_item(api: _Api, bot: str, item: int) -> None:
    """RA L 6.2 before the create: the item is one of the bot's own and open, and a link to an automation to come
    would be accepted (the service tries it and writes nothing)."""
    view = api.call("bots.items.show", {"id": item, "bot": bot})["item"]
    owner = view["owner"]
    if bot.strip().casefold() not in (str(owner["botId"]).casefold(), str(owner["name"]).casefold()):
        raise _failure("invalid_argument", items_texts.AUTOMATION_ITEM_OTHER_BOT.format(n=item))
    if view["status"] in CLOSED_STATUSES:
        raise _failure("invalid_argument", items_texts.AUTOMATION_ITEM_CLOSED.format(n=item))
    try:
        api.call("bots.items.link", {"id": item, "refs": ["automation:new"], "check": True})
    except _Fail as refused:
        raise _failure("invalid_argument", items_texts.AUTOMATION_ITEM_CHECK_FAILED.format(why=refused.message)) from None


def _link_item(api: _Api, automation_id: str, item: int) -> None:
    try:
        api.call("bots.items.link", {"id": item, "refs": [f"automation:{automation_id}"]})
    except _Fail as refused:
        raise _failure(
            "invalid_argument",
            items_texts.AUTOMATION_ITEM_LINK_FAILED.format(id=automation_id, n=item, why=refused.message),
        ) from None


def _create_params(args: argparse.Namespace) -> tuple[dict[str, Any], str | None, int | None]:
    """The parameters of `automation.create`, the folder a project was taken from (no target named) and the item."""
    _refuse_cut_flags(args)
    name = _name(args)
    prompt = _prompt(args.prompt, required=True)
    bot = args.bot is not None
    item = _positive(args.item, "item")
    if item is not None and not bot:
        raise UsageError(texts.ITEM_NEEDS_BOT)
    on_rules = _on(args.on)
    once = _once(args)
    if not bot and (args.runs_in is not None or args.results_to is not None or on_rules or once is not None):
        raise UsageError(texts.NEED_BOT)
    params: dict[str, Any] = {"name": name, "prompt": prompt}
    scheduled = _schedule(args, edit=False)
    starts_alone = bool(on_rules) or (once is not None and "by" in once)
    if scheduled is None and not starts_alone:
        raise UsageError(texts.TRIGGER_MISSING)
    if scheduled is not None and on_rules:
        raise UsageError(texts.ON_WITH_TRIGGER)
    if scheduled is not None:
        params.update(scheduled)
    if on_rules:
        params["on"] = on_rules
    if once is not None:
        params["once"] = once
    params.update(_timezone(args))
    changed, precheck = _precheck(args, None)
    if changed and precheck is not None:
        params["precheck"] = precheck
    enabled = _enabled(args)
    if enabled is not None:
        params["enabled"] = enabled
    grace = _positive(args.missed_run_grace_minutes, "missed-run-grace-minutes")
    if grace is not None:
        params["missedRunGraceMinutes"] = grace
    cwd = None
    if bot:
        _refuse_project_flags_with_bot(args)
        params["bot"], default = _bot_spec_for_create(args, wait=once is not None)
        if default:
            params["runsInDefault"] = True
    else:
        fields, cwd = _project_fields(args)
        params.update(fields)
    return params, cwd, item


def _create(args: argparse.Namespace, api: _Api) -> tuple[dict[str, Any], str]:
    params, cwd, item = _create_params(args)
    if item is not None:
        _check_item(api, args.bot, item)
    try:
        result = api.call("automation.create", params)
    except _Fail as refused:
        if cwd is not None and refused.message == items_texts.BOT_REPO_UNKNOWN.format(repo=cwd):
            raise _failure("invalid_argument", texts.NEEDS_REPO_OR_WORKSPACE) from None
        raise
    if item is not None:
        _link_item(api, result["automation"]["id"], item)
    return _json_automation(result), _lazy_show(api, result["automation"])


# --- watch-pr ---------------------------------------------------------------------------------------------------


_PR_SHORT = re.compile(r"^([\w.-]+)/([\w.-]+)#([1-9][0-9]{0,18})$")
_PR_LINK = re.compile(
    r"^https?://(?:www\.)?github\.com/([\w.-]+)/([\w.-]+)/pull/([1-9][0-9]{0,18})(?:/(?:files|checks|commits))?/?(?:[?#].*)?$",
    re.IGNORECASE,
)
_DURATION = re.compile(r"^(?:(\d+)h)?(?:(\d+)m)?$", re.IGNORECASE)


def _watched_pr(raw: str) -> str:
    match = _PR_SHORT.match(raw.strip()) or _PR_LINK.match(raw.strip())
    if match is None or int(match.group(3)) > (1 << 63) - 1:
        raise UsageError(texts.WATCH_PR_INVALID)
    repo = f"{match.group(1)}/{match.group(2)}"
    try:
        validate_repo(repo)
    except ValueError as error:
        raise UsageError(texts.WATCH_PR_INVALID) from error
    return f"{repo}#{match.group(3)}"


def _watch_length(raw: str) -> int:
    match = _DURATION.match(raw.strip())
    ms = (int(match.group(1) or 0) * 60 + int(match.group(2) or 0)) * 60_000 if match else 0
    if match is None or ms <= 0 or ms > WAIT_MAX_DEADLINE_MS:
        raise UsageError(texts.WATCH_PR_FOR_INVALID)
    return ms


def watch_pr_params(*, pr: str, bot: str, asked: str | None, name: str | None, deadline: int) -> dict[str, Any]:
    """The create of a watch: a wait with a deadline on every event that can need the next step of the pull request."""
    return {
        "name": name if name is not None and name.strip() else texts.WATCH_PR_NAME.format(pr=pr),
        # The default prompt already says to read it fresh: only a prompt of the caller gets the deadline line.
        "prompt": f"{asked}\n\n{texts.WATCH_PR_DEADLINE_LINE.format(pr=pr)}" if asked else texts.WATCH_PR_PROMPT.format(pr=pr),
        "once": {"by": deadline},
        "on": [f"{events.SOURCE}.{event} subject={pr}" for event in events.WATCH_PR_EVENTS],
        "bot": {"botId": bot},
    }


def _watch_pr(args: argparse.Namespace, api: _Api) -> tuple[dict[str, Any], str]:
    _refuse_cut_flags(args)
    if args.bot is None or not args.bot.strip():
        raise UsageError(texts.WATCH_PR_NEEDS_BOT)
    pr = _watched_pr(args.pr)
    if args.by is not None and args.for_ is not None:
        raise UsageError(texts.WATCH_PR_BY_AND_FOR)
    if args.by is not None:
        deadline = _by_ms(args.by)
    else:
        deadline = _now_ms() + (_watch_length(args.for_) if args.for_ is not None else WATCH_PR_DEFAULT_MS)
    asked = _prompt(args.prompt, required=False)
    params = watch_pr_params(pr=pr, bot=args.bot.strip(), asked=asked, name=args.name, deadline=deadline)
    spec, default = _bot_spec_for_create(args, wait=True)
    params["bot"] = spec
    if default:
        params["runsInDefault"] = True
    result = api.call("automation.create", params)
    return _json_automation(result), _lazy_show(api, result["automation"])


# --- edit -------------------------------------------------------------------------------------------------------


def _edit(args: argparse.Namespace, api: _Api) -> tuple[dict[str, Any], str]:
    _refuse_cut_flags(args)
    automation_id = _id(args)
    updates: dict[str, Any] = {}
    if args.name is not None:
        updates["name"] = args.name
    prompt = _prompt(args.prompt, required=False)
    if prompt is not None:
        updates["prompt"] = prompt
    scheduled = _schedule(args, edit=True)
    if scheduled is not None:
        updates.update(scheduled)
    on_rules = _on(args.on)
    if on_rules is not None:
        updates["on"] = on_rules
    once = _once(args)
    if once is not None:
        updates["once"] = once
    updates.update(_timezone(args))
    enabled = _enabled(args)
    if enabled is not None:
        updates["enabled"] = enabled
    grace = _positive(args.missed_run_grace_minutes, "missed-run-grace-minutes")
    if grace is not None:
        updates["missedRunGraceMinutes"] = grace
    runs_in, chat = _runs_in(args.runs_in)
    results = _results_to(args.results_to)
    reuse = _reuse(args)
    # The kind of automation decides what the rest may be, and what `--model` and the precheck keep.
    current = api.call("automation.show", {"id": automation_id})["automation"]
    changed, precheck = _precheck(args, current["precheck"])
    if changed:
        updates["precheck"] = precheck
    if current["bot"] is not None:
        _refuse_project_flags_with_bot(args)
        spec = _edited_bot_spec(args, current["bot"], runs_in, chat, results)
        if spec:
            updates["bot"] = spec
    else:
        if runs_in is not None or results is not None:
            raise UsageError(texts.BOT_ONLY_FLAGS)
        updates.update(_edited_project_fields(args, reuse))
    if not updates:
        raise UsageError(EDIT_NOTHING)
    result = api.call("automation.update", {"id": automation_id, "updates": updates})
    return _json_automation(result), _lazy_show(api, result["automation"])


def _edited_bot_spec(
    args: argparse.Namespace, saved: dict[str, Any], runs_in: str | None, chat: str | None, results: str | None,
) -> dict[str, Any]:
    spec: dict[str, Any] = {}
    if runs_in is not None:
        spec["runsIn"] = runs_in
    if chat is not None:
        spec["chat"] = {"sessionId": chat}
    if results is not None:
        spec["resultsTo"] = results
    model, effort, back = _model_choice(args, bot=True)
    if back:
        spec["agentSetup"] = None
    elif model is not None or effort is not None:
        # One of the two alone keeps the other.
        spec["agentSetup"] = {**(saved.get("agentSetup") or {}), **_compact({"model": model, "effort": effort})}
    return spec


def _edited_project_fields(args: argparse.Namespace, reuse: bool | None) -> dict[str, Any]:
    if args.repo is not None and args.workspace is not None:
        raise UsageError(texts.REPO_AND_WORKSPACE)
    fields: dict[str, Any] = {}
    if args.repo is not None:
        fields["repo"] = args.repo
    if args.workspace is not None:
        fields["workspace"] = args.workspace
    if reuse is not None:
        fields["reuseSession"] = reuse
    model, effort, _ = _model_choice(args, bot=False)
    fields.update(_compact({"model": model, "effort": effort}))
    return fields


# --- the other commands -------------------------------------------------------------------------------------------


def _list(args: argparse.Namespace, api: _Api) -> tuple[dict[str, Any], str]:
    result = api.call("automation.list", {})
    return _json_list(result), format_list(result)


def _show(args: argparse.Namespace, api: _Api) -> tuple[dict[str, Any], str]:
    result = api.call("automation.show", {"id": _id(args)})
    return _json_automation(result), _lazy_show(api, result["automation"])


def _remove(args: argparse.Namespace, api: _Api) -> tuple[dict[str, Any], str]:
    result = api.call("automation.delete", {"id": _id(args)})
    text = (texts.REMOVED if result["removed"] else texts.NOT_REMOVED).format(id=result["id"])
    return result, text


def _run(args: argparse.Namespace, api: _Api) -> tuple[dict[str, Any], str]:
    result = api.call("automation.runNow", {"id": _id(args)})
    run = result["run"]
    return {**result, "runId": run["id"]}, format_run(run) + "\n" + texts.RUN_FOLLOW_UP.format(id=run["automationId"])


def _cancel_run(args: argparse.Namespace, api: _Api) -> tuple[dict[str, Any], str]:
    result = api.call("automation.cancelRun", {"automationId": _id(args), "runId": args.run})
    return result, format_runs([result["run"]], None)


def _runs(args: argparse.Namespace, api: _Api) -> tuple[dict[str, Any], str]:
    limit = _positive(args.limit, "limit")
    cursor = args.cursor if args.cursor else None
    base = _compact({"automationId": args.id_flag})
    if limit is not None or cursor is not None:
        page = api.call("automation.runs", {**base, **_compact({"limit": limit, "cursor": cursor})})
        return {"runs": page["runs"], "nextCursor": page["nextCursor"]}, format_runs(page["runs"], page["nextCursor"])
    # No page asked for: the whole history, a page at a time (a repeated cursor ends it).
    runs: list[dict[str, Any]] = []
    seen: set[str] = set()
    while True:
        page = api.call("automation.runs", {**base, "limit": PAGE_MAX, **_compact({"cursor": cursor})})
        runs += page["runs"]
        cursor = page["nextCursor"]
        if not cursor or cursor in seen:
            break
        seen.add(cursor)
    return {"runs": runs}, format_runs(runs, None)


def _trigger_options(args: argparse.Namespace, api: _Api) -> tuple[dict[str, Any], str]:
    result = api.call("automation.triggerOptions", _compact({"bot": args.bot, "source": args.source}))
    return result, result["guide"]


# --- What is printed ----------------------------------------------------------------------------------------------


def _json_automation(result: dict[str, Any]) -> dict[str, Any]:
    """An automation that only events or a wait start keeps a placeholder schedule: the JSON shows none."""
    automation = result["automation"]
    if automation["rrule"] and schedule.has_schedule(automation["dtstart"]):
        return result
    return {**result, "automation": {**automation, "rrule": None, "dtstart": None, "nextRunAt": None}}


def _json_list(result: dict[str, Any]) -> dict[str, Any]:
    return {**result, "automations": [_json_automation({"automation": row})["automation"] for row in result["automations"]]}


def _has_schedule(automation: dict[str, Any]) -> bool:
    return bool(automation["rrule"]) and schedule.has_schedule(automation["dtstart"])


def _event_names(automation: dict[str, Any]) -> list[str]:
    return [f"{rule['source']}.{rule['event']}" for rule in automation["on"] or []]


def _once_text(automation: dict[str, Any]) -> str:
    by = automation["once"].get("by")
    names = _event_names(automation)
    if by is None:
        text = texts.ONCE_EVENT_ONLY
    elif not names:
        text = texts.ONCE_AT.format(when=local_time(by))
    else:
        text = texts.ONCE_EVENT_OR_BY.format(by=_iso(by))
    return text + (texts.ONCE_EVENTS_TAIL.format(events="; ".join(names)) if names else "")


def _when(automation: dict[str, Any]) -> str:
    names = _event_names(automation)
    if automation["once"] is not None:
        return _once_text(automation)
    if not _has_schedule(automation):
        return texts.WHEN_EVENTS.format(events="; ".join(names)) if names else texts.WHEN_NEVER
    text = texts.WHEN_SCHEDULE.format(
        schedule=automation["schedule"] or automation["rrule"], next=_iso(automation["nextRunAt"]),
    )
    if not names:
        return text
    return text + (texts.WHEN_ALSO_EVENTS_ONE if len(names) == 1 else texts.WHEN_ALSO_EVENTS_MANY.format(count=len(names)))


def _runs_in_chat(automation: dict[str, Any]) -> str | None:
    chat = (automation["bot"] or {}).get("chat")
    if not chat:
        return None
    line = texts.RUNS_IN_CHAT.format(id=chat["sessionId"])
    return line + (f"  {json.dumps(chat['title'], ensure_ascii=False)}" if chat.get("title") else "")


def format_list(result: dict[str, Any]) -> str:
    if not result["automations"]:
        return texts.LIST_EMPTY
    fired = set(result.get("firedWaits") or [])
    blocks = []
    for automation in result["automations"]:
        state = (
            texts.LIST_FIRED if automation["id"] in fired else "enabled" if automation["enabled"] else "disabled"
        )
        lines = [
            texts.LIST_HEAD.format(id=automation["id"], name=automation["name"], agent=AGENT, state=state),
            _when(automation),
        ]
        chat = _runs_in_chat(automation)
        if chat:
            lines.append(chat)
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def _bot_agent(bot: dict[str, Any]) -> str:
    if bot["runsIn"] != "new":
        return texts.SHOW_AGENT_CHAT
    setup = bot.get("agentSetup")
    if not setup:
        return texts.SHOW_AGENT_BOT
    choices = [setup["model"]] if setup.get("model") else []
    if setup.get("effort"):
        choices.append(f"effort {setup['effort']}")
    return texts.SHOW_AGENT_OWN.format(agent=AGENT, choices=" · ".join(choices))


def _project_folder(api: _Api, automation: dict[str, Any]) -> str | None:
    if automation["workspacePath"]:
        return str(automation["workspacePath"])
    if automation["projectId"] is None:
        return None
    try:
        repos = api.call("repo.list", {})["repos"]
    except _Fail:
        return None  # only the name of a line: the answer of the command does not depend on it
    found = next((repo["path"] for repo in repos if repo["id"] == automation["projectId"]), None)
    return str(found) if found else None


def _lazy_show(api: _Api, automation: dict[str, Any]) -> Any:
    """The show text, made only when it is printed: `--json` and `--full` do not look the folder up."""
    return lambda: _show_text(api, automation)


def _show_text(api: _Api, automation: dict[str, Any]) -> str:
    bot = automation["bot"]
    precheck = automation["precheck"]
    scheduled = _has_schedule(automation)
    lines = [
        texts.SHOW_ID.format(id=automation["id"]), texts.SHOW_NAME.format(name=automation["name"]),
        texts.SHOW_PROVIDER.format(agent=AGENT),
    ]
    if bot:
        lines.append(_bot_agent(bot))
    lines.append(texts.SHOW_ENABLED.format(enabled="true" if automation["enabled"] else "false"))
    if bot:
        lines.append(_runs_in_chat(automation) or texts.SHOW_RUNS_IN.format(runs_in=bot["runsIn"]))
    if automation["once"] is not None:
        lines.append(texts.SHOW_ONCE.format(once=_once_text(automation)))
    if scheduled:
        lines += [
            texts.SHOW_SCHEDULE.format(schedule=automation["schedule"] or automation["rrule"]),
            texts.SHOW_RRULE.format(rrule=automation["rrule"]),
        ]
    else:
        lines.append(texts.SHOW_SCHEDULE_NONE_EVENTS if automation["on"] else texts.SHOW_SCHEDULE_NONE)
    lines.append(
        texts.SHOW_PRECHECK.format(command=precheck["command"], seconds=precheck["timeoutSeconds"])
        if precheck else texts.SHOW_PRECHECK_NONE
    )
    if scheduled:
        lines.append(texts.SHOW_NEXT_RUN.format(next=_iso(automation["nextRunAt"])))
    folder = None if bot else _project_folder(api, automation)
    lines += [
        texts.SHOW_WORKSPACE_MODE.format(mode="existing"),
        texts.SHOW_WORKSPACE.format(workspace=folder if folder is not None else "null"),
        texts.SHOW_REUSE.format(reuse="true" if automation["reuseSession"] else "false"),
        texts.SHOW_PROMPT.format(prompt=automation["prompt"]),
    ]
    return "\n".join(lines)


def run_ack(run: dict[str, Any]) -> str:
    """The first line of a run: what the status says (every `skipped_*` shares one)."""
    status = run["status"]
    if status.startswith("skipped_"):
        return texts.RUN_ACK["skipped"].format(id=run["id"], status=status)
    template = texts.RUN_ACK.get(status)
    if status in ("skipped", "other") or template is None:
        return texts.RUN_ACK["other"].format(id=run["id"], status=status)
    return template.format(id=run["id"], status=status)


def _precheck_outcome(result: dict[str, Any]) -> str:
    if result["timedOut"]:
        outcome = texts.PRECHECK_OUTCOME_TIMED_OUT
    elif result["error"]:
        outcome = texts.PRECHECK_OUTCOME_ERROR
    else:
        code = result["exitCode"]
        outcome = texts.PRECHECK_OUTCOME_EXIT.format(code=texts.PRECHECK_EXIT_UNKNOWN if code is None else code)
    shown = (result["stderr"] or "").strip() or (result["stdout"] or "").strip()
    return texts.PRECHECK_OUTCOME_OUTPUT.format(outcome=outcome, output=shown) if shown else outcome


def format_run(run: dict[str, Any]) -> str:
    lines = [
        run_ack(run), texts.RUN_LINE_ID.format(id=run["id"]), texts.RUN_LINE_AUTOMATION.format(id=run["automationId"]),
        texts.RUN_LINE_TITLE.format(title=run["title"]), texts.RUN_LINE_STATUS.format(status=run["status"]),
        texts.RUN_LINE_TRIGGER.format(trigger=run["trigger"]),
        texts.RUN_LINE_SCHEDULED.format(at=_iso(run["scheduledFor"])),
    ]
    if run["precheckResult"]:
        lines.append(texts.RUN_LINE_PRECHECK.format(precheck=_precheck_outcome(run["precheckResult"])))
    if run["error"]:
        lines.append(texts.RUN_LINE_ERROR.format(error=run["error"]))
    return "\n".join(lines)


def format_runs(runs: list[dict[str, Any]], next_cursor: str | None) -> str:
    if not runs:
        return texts.RUNS_EMPTY
    blocks = []
    for run in runs:
        lines = [
            texts.RUNS_HEAD.format(
                id=run["id"], automation_id=run["automationId"], status=run["status"], trigger=run["trigger"],
                scheduled_for=_iso(run["scheduledFor"]),
            ),
            run["title"],
        ]
        if run["precheckResult"]:
            lines.append(texts.RUN_LINE_PRECHECK.format(precheck=_precheck_outcome(run["precheckResult"])))
        if run["error"]:
            lines.append(texts.RUN_LINE_ERROR.format(error=run["error"]))
        blocks.append("\n".join(lines))
    text = "\n\n".join(blocks)
    return text + texts.RUNS_NEXT_PAGE.format(cursor=next_cursor) if next_cursor else text


# --- The parser -----------------------------------------------------------------------------------------------------


class _Spec:
    def __init__(self, name: str, handler: Any, flags: Any, *, alias: str | None = None) -> None:
        self.name = name
        self.handler = handler
        self.flags = flags
        self.alias = alias


def _help(key: str) -> str:
    return texts.FLAG_HELP[key].replace("%", "%%")


def _opt(parser: argparse.ArgumentParser, name: str, key: str | None = None, **kwargs: Any) -> None:
    kwargs.setdefault("dest", name.replace("-", "_"))
    parser.add_argument(f"--{name}", help=_help(key or name), **kwargs)


def _switch(parser: argparse.ArgumentParser, name: str, key: str | None = None) -> None:
    """A flag with no value, read as one that may take a word (the Orca's parser): the word is refused later."""
    parser.add_argument(
        f"--{name}", dest=name.replace("-", "_"), nargs="?", const=True, default=None, help=_help(key or name),
    )


def _cut(parser: argparse.ArgumentParser) -> None:
    """The flags of the Orca that the Maestro names and refuses: no help line, no abbreviation."""
    for flag in _CUT_FLAGS:
        parser.add_argument(f"--{flag}", dest=flag.replace("-", "_"), nargs="?", const="", default=None, help=argparse.SUPPRESS)


def _id_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("id", nargs="?", help=_help("id"))
    _opt(parser, "id", "id", dest="id_flag")


def _schedule_flags(parser: argparse.ArgumentParser) -> None:
    for name in ("trigger", "schedule", "time", "day", "timezone"):
        _opt(parser, name)


def _precheck_flags(parser: argparse.ArgumentParser) -> None:
    _opt(parser, "precheck", nargs="?", const=_MISSING)
    _opt(parser, "precheck-timeout")


def _state_flags(parser: argparse.ArgumentParser) -> None:
    _switch(parser, "enabled")
    _switch(parser, "disabled")
    _opt(parser, "missed-run-grace-minutes")
    _switch(parser, "reuse-session")
    _switch(parser, "fresh-session")


def _target_flags(parser: argparse.ArgumentParser) -> None:
    for name in ("repo", "workspace", "model", "effort"):
        _opt(parser, name)


def _bot_flags(parser: argparse.ArgumentParser, *, creating: bool) -> None:
    if creating:
        _opt(parser, "bot")
    _opt(parser, "runs-in")
    _opt(parser, "results-to")
    parser.add_argument("--on", dest="on", action="append", nargs="?", const="", help=_help("on"))
    _switch(parser, "once")
    _opt(parser, "by")
    if creating:
        _opt(parser, "item")


def _create_flags(parser: argparse.ArgumentParser) -> None:
    _opt(parser, "name")
    _opt(parser, "prompt")
    _schedule_flags(parser)
    _precheck_flags(parser)
    _state_flags(parser)
    _target_flags(parser)
    _bot_flags(parser, creating=True)
    _cut(parser)


def _edit_flags(parser: argparse.ArgumentParser) -> None:
    _id_args(parser)
    _opt(parser, "name")
    _opt(parser, "prompt")
    _schedule_flags(parser)
    _precheck_flags(parser)
    _state_flags(parser)
    _target_flags(parser)
    _bot_flags(parser, creating=False)
    _cut(parser)


def _watch_pr_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("pr", help=_help("pr"))
    _opt(parser, "bot")
    _opt(parser, "by")
    parser.add_argument("--for", dest="for_", help=_help("for"))
    _opt(parser, "prompt")
    _opt(parser, "name")
    for name in ("model", "effort", "runs-in", "results-to"):
        _opt(parser, name)
    _cut(parser)


def _none(parser: argparse.ArgumentParser) -> None:
    return None


def _runs_flags(parser: argparse.ArgumentParser) -> None:
    _opt(parser, "id", "id", dest="id_flag")
    _opt(parser, "limit")
    _opt(parser, "cursor")


def _cancel_flags(parser: argparse.ArgumentParser) -> None:
    _id_args(parser)
    parser.add_argument("--run", required=True, help=_help("run"))


def _options_flags(parser: argparse.ArgumentParser) -> None:
    _opt(parser, "bot")
    _opt(parser, "source")


SPECS = (
    _Spec("list", _list, _none),
    _Spec("show", _show, _id_args),
    _Spec("create", _create, _create_flags),
    _Spec("watch-pr", _watch_pr, _watch_pr_flags),
    _Spec("edit", _edit, _edit_flags),
    _Spec("trigger-options", _trigger_options, _options_flags),
    _Spec("remove", _remove, _id_args, alias="delete"),
    _Spec("run", _run, _id_args),
    _Spec("cancel-run", _cancel_run, _cancel_flags),
    _Spec("runs", _runs, _runs_flags),
)


def _epilog(name: str) -> str | None:
    parts = []
    if texts.NOTES.get(name):
        parts.append("Notas:\n" + "\n".join(f"  - {note}" for note in texts.NOTES[name]))
    if texts.EXAMPLES.get(name):
        parts.append("Exemplos:\n" + "\n".join(f"  {example}" for example in texts.EXAMPLES[name]))
    return "\n\n".join(parts) or None


def register(commands: Any, flags: argparse.ArgumentParser) -> None:
    """Add `automations <command>` to the parser of `maestro`."""
    group = commands.add_parser("automations", parents=[flags], help=texts.HELP_GROUP)
    sub = group.add_subparsers(dest="automations_command", required=True, metavar="comando")
    for spec in SPECS:
        extra = {"aliases": [spec.alias]} if spec.alias else {}
        parser = sub.add_parser(
            spec.name, parents=[flags], help=texts.HELP[spec.name], description=texts.HELP[spec.name],
            usage=texts.USAGE[spec.name].replace("%", "%%"), epilog=_epilog(spec.name),
            formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False, **extra,
        )
        spec.flags(parser)
        parser.set_defaults(command_spec=spec)


# --- Running --------------------------------------------------------------------------------------------------------


def run(args: argparse.Namespace, *, socket_path: Path, token: str | None) -> int:
    """Run the command the parser chose and print its answer; the exit code of the process."""
    spec: _Spec = args.command_spec
    as_json = getattr(args, "json", False)
    full = getattr(args, "full", False)
    api = _Api(socket_path, token)
    try:
        result, short = spec.handler(args, api)
    except UsageError as error:
        print(USAGE_ERROR.format(command=spec.name, error=error), file=sys.stderr)
        return output.EXIT_USAGE
    except _Fail as failure:
        return output.print_failure(failure.text, failure.exit_code, as_json, failure.envelope)
    envelope = {**api.envelope, "result": result}
    if as_json and full:
        print(output.full_text(envelope))
    elif as_json:
        print(output.envelope_line(envelope))
    elif full:
        print(output.full_text(result))
    else:
        print(short() if callable(short) else short)
    return output.EXIT_OK
