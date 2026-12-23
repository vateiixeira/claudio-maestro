"""`maestro automations ...` and `maestro skills get automations` against a real runtime socket, with the
automation service and the bot service on a scripted fake agent: the flags and what they refuse, the parameters of
each call, what is printed, the exit codes, `--item` and its checks."""

import asyncio
import json
import os
import re
import shutil
import tempfile
import time
from collections.abc import AsyncIterator
from contextlib import closing
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from automations.test_service import Setup
from bots.conftest import bot_env  # noqa: F401
from bots.test_chats import side_chat
from bots.test_cited_commands import _doc_spans, check
from bots.test_pending_sends import ready_bot
from bots.test_rpc_items import add_item
from test_maestro_cli_bots import as_session, cli

from claudio_maestro import db
from claudio_maestro.automations import events, schedule, store
from claudio_maestro.automations import texts as T
from claudio_maestro.bots import items_texts, items_views
from claudio_maestro.bots import texts as bot_texts
from claudio_maestro.maestro_cli import __main__ as maestro_main
from claudio_maestro.maestro_cli import automations as automations_cli
from claudio_maestro.maestro_cli import client, skills
from claudio_maestro.runtime_rpc import ENV_RUNTIME_SOCKET, ENV_SESSION_TOKEN
from claudio_maestro.runtime_rpc.server import RuntimeServer

pytestmark = pytest.mark.anyio


@pytest.fixture
async def server(bot_env, monkeypatch) -> AsyncIterator[Setup]:  # noqa: F811
    env = bot_env
    setup = Setup(env)
    # The CLI reads the real clock (`--by` must be in the future, `dtstart` is now): so does the service here.
    setup.now = int(time.time() * 1000)
    folder = Path(tempfile.mkdtemp(dir="/tmp", prefix="mca"))
    state = SimpleNamespace(
        sessions=env.sessions, orchestration=env.orchestration, bots=env.service, automations=setup.service,
    )
    srv = RuntimeServer(folder / "runtime.sock", env.db_path, state)
    assert await srv.start() is True
    monkeypatch.setenv(ENV_RUNTIME_SOCKET, str(srv.socket_path))
    monkeypatch.delenv(ENV_SESSION_TOKEN, raising=False)
    yield setup
    await srv.stop()
    shutil.rmtree(folder, ignore_errors=True)


def future(minutes: int = 10) -> str:
    """An ISO time with an offset, as an agent writes `--by`."""
    moment = datetime.now(UTC) + timedelta(minutes=minutes)
    return moment.astimezone(timezone(timedelta(hours=-3))).isoformat(timespec="seconds")


def ms_of(iso: str) -> int:
    return int(datetime.fromisoformat(iso).timestamp() * 1000)


def stamp(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, UTC).strftime("%Y-%m-%dT%H:%M:%S.") + f"{ms % 1000:03d}Z"


def stored(setup: Setup) -> list[dict]:
    with closing(setup.env.conn()) as conn:
        return [store.get_automation(conn, row["id"]) for row in conn.execute("SELECT id FROM automations ORDER BY rowid")]


def line(text: str, name: str) -> str | None:
    for each in text.splitlines():
        if each.startswith(f"{name}: "):
            return each[len(name) + 2:]
    return None


async def made(capsys, *argv: str) -> dict:
    """Run the command with `--json`; the automation (or the whole result) of its answer."""
    assert await cli("--json", *argv) == 0
    envelope = json.loads(capsys.readouterr().out)
    assert envelope["ok"] is True
    return envelope["result"]


async def usage_refused(capsys, command: str, *argv: str) -> str:
    """The command is refused as a wrong command line (exit 2); the message."""
    assert await cli("automations", command, *argv) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.splitlines()[-1].startswith(f"maestro automations {command}: erro: ")
    return captured.err.splitlines()[-1].split("erro: ", 1)[1]


async def runtime_refused(capsys, *argv: str) -> tuple[str, str]:
    """The runtime refuses (exit 1): `(code, first line of the message)`."""
    assert await cli("automations", *argv) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    match = re.match(r"erro: (\w+): (.*)", captured.err.strip())
    assert match, captured.err
    return match.group(1), match.group(2)


# --- create ---------------------------------------------------------------------------------------------------


async def test_create_reminder_from_bot_chat(server, bot_env, monkeypatch, capsys):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    chat = side_chat(env, ana, title="Revisões")
    env.sessions.get(chat)  # the chat is open: the card has somewhere to go
    as_session(monkeypatch, env, chat)
    by = future()
    assert await cli(
        "automations", "create", "--bot", "Ana", "--name", "Lembrete", "--once", "--by", by,
        "--prompt", "Me lembre de alongar",
    ) == 0
    out = capsys.readouterr().out
    [row] = stored(server)
    assert row["once"] == {"by": ms_of(by)} and row["bot_id"] == ana.id and row["on_rules"] is None
    assert row["bot_target"]["runsIn"] == "chat" and row["bot_target"]["chat"]["sessionId"] == chat
    assert row["rrule"] == "" and row["dtstart"] == schedule.EVENT_ONLY_DTSTART
    assert out.rstrip("\n") == "\n".join([
        T.SHOW_ID.format(id=row["id"]), T.SHOW_NAME.format(name="Lembrete"), T.SHOW_PROVIDER.format(agent="claude"),
        T.SHOW_AGENT_CHAT, T.SHOW_ENABLED.format(enabled="true"), f"runs in: chat:{chat}",
        T.SHOW_ONCE.format(once=T.ONCE_AT.format(when=items_views.local_time(ms_of(by)))),
        T.SHOW_SCHEDULE_NONE, T.SHOW_PRECHECK_NONE, T.SHOW_WORKSPACE_MODE.format(mode="existing"),
        T.SHOW_WORKSPACE.format(workspace="null"), T.SHOW_REUSE.format(reuse="false"),
        T.SHOW_PROMPT.format(prompt="Me lembre de alongar"),
    ])
    # The chat that asked got the card.
    assert any(
        getattr(item, "presentation", None) == "automation-saved" for item in env.sessions.get(chat).builder.items
    )


async def test_create_reminder_from_the_home_chat_runs_in_it(server, bot_env, monkeypatch, capsys):  # noqa: F811
    ana = await ready_bot(bot_env, "Ana")
    as_session(monkeypatch, bot_env, ana.chat_session_id)
    result = await made(
        capsys, "automations", "create", "--bot", "Ana", "--name", "Lembrete", "--once", "--by", future(),
        "--prompt", "oi",
    )
    # Event-free JSON of a wait: no schedule at all.
    automation = result["automation"]
    assert (automation["rrule"], automation["dtstart"], automation["nextRunAt"]) == (None, None, None)
    assert automation["bot"]["runsIn"] == "chat" and "chat" not in automation["bot"]


async def test_create_recurring_preset(server, bot_env, capsys):  # noqa: F811
    ana = await ready_bot(bot_env, "Ana")
    server.project("alfa")
    result = await made(
        capsys, "automations", "create", "--name", "Revisão", "--trigger", "weekly", "--time", "08:30", "--day", "3",
        "--prompt", "revise", "--repo", "alfa", "--disabled", "--reuse-session", "--model", "sonnet",
        "--effort", "high",
    )
    project = result["automation"]
    assert project["rrule"] == "FREQ=WEEKLY;BYDAY=WE;BYHOUR=8;BYMINUTE=30" and project["enabled"] is False
    assert (project["reuseSession"], project["model"], project["effort"]) == (True, "sonnet", "high")
    assert abs(project["dtstart"] - time.time() * 1000) < 60_000
    expected = {
        "hourly": "FREQ=HOURLY;BYMINUTE=0", "daily": "FREQ=DAILY;BYHOUR=9;BYMINUTE=0",
        "weekdays": "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;BYHOUR=9;BYMINUTE=0",
    }
    for preset, rrule in expected.items():
        mine = (await made(
            capsys, "automations", "create", "--bot", "Ana", "--name", preset, "--trigger", preset, "--prompt", "x",
        ))["automation"]
        assert mine["rrule"] == rrule
        assert mine["bot"] == {"botId": ana.id, "runsIn": "new", "resultsTo": "chat", "letBotReact": True}
    again = await made(
        capsys, "automations", "create", "--name", "Outra", "--schedule", "daily", "--time", "07:15",
        "--prompt", "x", "--repo", "name:alfa", "--fresh-session",
    )
    assert again["automation"]["rrule"] == "FREQ=DAILY;BYHOUR=7;BYMINUTE=15"
    assert again["automation"]["reuseSession"] is False


async def test_create_in_the_project_of_the_current_folder(server, monkeypatch, capsys):
    server.project("alfa")
    folder = server.env.data_dir / "p-alfa"
    monkeypatch.chdir(folder)
    result = await made(capsys, "automations", "create", "--name", "Aqui", "--trigger", "daily", "--prompt", "x")
    assert result["automation"]["projectId"] is not None
    monkeypatch.chdir(server.env.data_dir)
    assert await runtime_refused(
        capsys, "create", "--name", "Lá", "--trigger", "daily", "--prompt", "x",
    ) == ("invalid_argument", T.NEEDS_REPO_OR_WORKSPACE)


async def test_cron_and_timezone(server, bot_env, capsys):  # noqa: F811
    server.project("alfa")
    local = (await made(
        capsys, "automations", "create", "--name", "Cron", "--trigger", "*/10 * * * *", "--prompt", "x", "--repo", "alfa",
    ))["automation"]
    assert local["rrule"] == "*/10 * * * *"
    assert (local["timezone"], local["timezoneExplicit"]) == (schedule.local_zone(), False)
    named = (await made(
        capsys, "automations", "create", "--name", "Fuso", "--trigger", "0 9 * * 1-5", "--timezone", "America/Sao_Paulo",
        "--prompt", "x", "--repo", "alfa", "--missed-run-grace-minutes", "30",
        "--precheck", "test -f /tmp/x", "--precheck-timeout", "5",
    ))["automation"]
    assert (named["timezone"], named["timezoneExplicit"]) == ("America/Sao_Paulo", True)
    assert named["missedRunGraceMinutes"] == 30
    assert named["precheck"] == {"command": "test -f /tmp/x", "timeoutSeconds": 5}
    assert "Custom" not in named["schedule"]  # the sentence of the cron comes from the service
    message = await usage_refused(
        capsys, "create", "--name", "x", "--trigger", "daily", "--timezone", "Marte/Olimpo", "--prompt", "x",
        "--repo", "alfa",
    )
    assert message == T.TIMEZONE_UNKNOWN.format(tz="Marte/Olimpo")
    assert len(stored(server)) == 2


async def test_schedule_flags_are_checked_before_the_call(server, capsys):
    server.project("alfa")
    base = ("--name", "x", "--prompt", "x", "--repo", "alfa")
    cases = [
        (("--trigger", "daily", "--schedule", "daily"), T.TRIGGER_AND_SCHEDULE),
        (("--time", "09:00"), T.TIME_DAY_NEED_TRIGGER.format(flag="time")),
        (("--day", "2"), T.TIME_DAY_NEED_TRIGGER.format(flag="day")),
        (("--trigger", "manual"), T.TRIGGER_MANUAL),
        (("--trigger", "weekly", "--day", "monday"), T.DAY_RANGE),
        (("--trigger", "weekly", "--day", "7"), T.DAY_RANGE),
        (("--trigger", "daily", "--day", "2"), T.DAY_ONLY_WEEKLY),
        (("--trigger", "hourly", "--time", "10:00"), T.TIME_NOT_HOURLY),
        (("--trigger", "daily", "--time", "25:00"), T.TIME_VALID),
        (("--trigger", "daily", "--time", "9h"), T.TIME_FORMAT),
        (("--trigger", "*/10 * * * *", "--time", "09:00"), T.TIME_ONLY_PRESETS),
        ((), T.TRIGGER_MISSING),
        (("--trigger", "FREQ=DAILY;COUNT=2"), None),
        (("--trigger", "none"), None),
        (("--trigger", "daily", "--enabled", "--disabled"), T.ENABLED_AND_DISABLED),
        (("--trigger", "daily", "--reuse-session", "--fresh-session"), T.REUSE_AND_FRESH),
        (("--trigger", "daily", "--missed-run-grace-minutes", "0"), T.POSITIVE_INT.format(flag="missed-run-grace-minutes")),
        (("--trigger", "daily", "--precheck", "true", "--precheck-timeout", "601"), T.PRECHECK_TIMEOUT_MAX),
        (("--trigger", "daily", "--precheck", "true", "--precheck-timeout", "x"), T.POSITIVE_INT.format(flag="precheck-timeout")),
        (("--trigger", "daily", "--precheck-timeout", "5"), T.PRECHECK_TIMEOUT_NEEDS_PRECHECK),
        (("--trigger", "daily", "--precheck"), T.PRECHECK_NEEDS_COMMAND),
    ]
    for flags, expected in cases:
        message = await usage_refused(capsys, "create", *base, *flags)
        if expected is None:  # the text of a refused schedule is the one of the schedule module
            assert message.startswith(T.SCHEDULE_REFUSAL_CLI.format(raw=flags[1])), message
        else:
            assert message == expected, flags
    assert stored(server) == []
    assert await usage_refused(capsys, "create", "--name", "", "--prompt", "x", "--trigger", "daily", "--repo", "alfa") == T.NAME_MISSING
    assert await usage_refused(capsys, "create", "--prompt", "x", "--trigger", "daily", "--repo", "alfa") == T.NAME_MISSING
    assert await usage_refused(capsys, "create", "--name", "x", "--prompt", "  ", "--trigger", "daily", "--repo", "alfa") == T.PROMPT_BLANK


async def test_bot_and_project_flags_do_not_mix(server, bot_env, capsys):  # noqa: F811
    await ready_bot(bot_env, "Ana")
    server.project("alfa")
    bot = ("--name", "x", "--prompt", "x", "--trigger", "daily", "--bot", "Ana")
    for flag in ("--repo", "--workspace"):
        assert await usage_refused(capsys, "create", *bot, flag, "alfa") == T.NOT_WITH_BOT.format(flag=flag[2:])
    for flag in ("--reuse-session", "--fresh-session"):
        assert await usage_refused(capsys, "create", *bot, flag) == T.NOT_WITH_BOT.format(flag=flag[2:])
    project = ("--name", "x", "--prompt", "x", "--trigger", "daily", "--repo", "alfa")
    assert await usage_refused(capsys, "create", *project, "--runs-in", "new") == T.NEED_BOT
    assert await usage_refused(capsys, "create", *project, "--results-to", "none") == T.NEED_BOT
    assert await usage_refused(capsys, "create", *project, "--once") == T.NEED_BOT
    assert await usage_refused(capsys, "create", *project, "--on", "github.ci_failed") == T.NEED_BOT
    assert await usage_refused(capsys, "create", *project, "--item", "1") == T.ITEM_NEEDS_BOT
    assert await usage_refused(capsys, "create", *project, "--workspace", "/x") == T.REPO_AND_WORKSPACE
    assert await usage_refused(capsys, "create", *bot, "--runs-in", "outro") == T.RUNS_IN_VALUES
    assert await usage_refused(capsys, "create", *bot, "--runs-in", "chat:") == T.RUNS_IN_VALUES
    assert await usage_refused(capsys, "create", *bot, "--results-to", "thread") == T.RESULTS_TO_VALUES
    assert await usage_refused(capsys, "create", *bot, "--model", "bot", "--effort", "low") == automations_cli.MODEL_BOT_ALONE
    assert await usage_refused(capsys, "create", *project, "--model", "bot") == automations_cli.MODEL_BOT_PROJECT
    assert stored(server) == []


async def test_runs_in_and_results_to(server, bot_env, capsys):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    other = side_chat(env, ana, title="Revisões")
    base = ("automations", "create", "--bot", "Ana", "--trigger", "daily", "--prompt", "x")
    mine = (await made(capsys, *base, "--name", "a", "--runs-in", "chat", "--results-to", "none"))["automation"]
    assert mine["bot"] == {"botId": ana.id, "runsIn": "chat", "resultsTo": "none"}
    there = (await made(capsys, *base, "--name", "b", "--runs-in", f"chat:{other}"))["automation"]
    assert there["bot"]["runsIn"] == "chat" and there["bot"]["chat"]["sessionId"] == other
    assert await cli("automations", "show", there["id"]) == 0
    assert f'runs in: chat:{other}  "Revisões"' in capsys.readouterr().out
    gone = await runtime_refused(capsys, "create", "--bot", "Ana", "--trigger", "daily", "--prompt", "x", "--name", "c",
                                 "--runs-in", "chat:inexistente")
    assert gone[0] == "bot_chat_gone"
    # A model needs a conversation of its own.
    refused = await runtime_refused(
        capsys, "create", "--bot", "Ana", "--trigger", "daily", "--prompt", "x", "--name", "d", "--runs-in", "chat",
        "--model", "sonnet",
    )
    assert refused == ("invalid_argument", T.MODEL_NEEDS_NEW)
    nobody = await runtime_refused(
        capsys, "create", "--bot", "Zé", "--trigger", "daily", "--prompt", "x", "--name", "e",
    )
    assert nobody == ("bot_not_found", bot_texts.REQUEST_BOT_NOT_FOUND.format(ref="Zé"))


async def test_a_bot_creates_only_for_itself(server, bot_env, monkeypatch, capsys):  # noqa: F811
    ana = await ready_bot(bot_env, "Ana")
    await ready_bot(bot_env, "Bia")
    as_session(monkeypatch, bot_env, ana.chat_session_id)
    assert await runtime_refused(
        capsys, "create", "--bot", "Bia", "--trigger", "daily", "--prompt", "x", "--name", "x",
    ) == ("forbidden", T.BOT_OWN_AUTOMATIONS_ONLY)
    server.project("alfa")
    assert (await runtime_refused(
        capsys, "create", "--repo", "alfa", "--trigger", "daily", "--prompt", "x", "--name", "x",
    ))[1] == T.BOT_OWN_AUTOMATIONS_ONLY


# --- the flags that are not in the Maestro, the flags that take no value ----------------------------------------------


@pytest.mark.parametrize(
    ("flags", "flag", "hint"),
    [
        (("--host", "x"), "host", T.FLAG_HINT_HOST),
        (("--project", "x"), "project", T.FLAG_HINT_HOST),
        (("--project-host-setup", "x"), "project-host-setup", T.FLAG_HINT_HOST),
        (("--source-context", "null"), "source-context", T.FLAG_HINT_HOST),
        (("--environment", "x"), "environment", T.FLAG_HINT_HOST),
        (("--pairing-code", "x"), "pairing-code", T.FLAG_HINT_HOST),
        (("--workspace-mode", "existing"), "workspace-mode", T.FLAG_HINT_WORKSPACE),
        (("--base-branch", "main"), "base-branch", T.FLAG_HINT_WORKSPACE),
        (("--setup", "run"), "setup", T.FLAG_HINT_WORKSPACE),
        (("--extra-agent-args=--model x",), "extra-agent-args", T.FLAG_HINT_AGENT),
        (("--extra-agent-args=",), "extra-agent-args", T.FLAG_HINT_AGENT),
        (("--provider", "codex"), "provider", T.FLAG_HINT_AGENT),
        (("--agent", "codex"), "agent", T.FLAG_HINT_AGENT),
    ],
)
async def test_cut_flags_refused(server, capsys, flags, flag, hint):
    server.project("alfa")
    message = await usage_refused(
        capsys, "create", "--name", "x", "--prompt", "x", "--trigger", "daily", "--repo", "alfa", *flags,
    )
    assert message == T.FLAG_NOT_IN_MAESTRO.format(flag=flag) + hint
    assert stored(server) == []
    # Edit and watch-pr refuse them too.
    assert await usage_refused(capsys, "edit", "x", *flags) == T.FLAG_NOT_IN_MAESTRO.format(flag=flag) + hint
    assert await usage_refused(capsys, "watch-pr", "o/r#1", "--bot", "Ana", *flags) == message


async def test_provider_claude_is_the_only_one(server, capsys):
    server.project("alfa")
    assert await cli(
        "automations", "create", "--name", "x", "--prompt", "x", "--trigger", "daily", "--repo", "alfa",
        "--provider", "claude",
    ) == 0
    assert len(stored(server)) == 1


@pytest.mark.parametrize("flag", ["once", "enabled", "disabled", "reuse-session", "fresh-session"])
async def test_bool_flag_with_value_refused(server, capsys, flag):
    server.project("alfa")
    for argv in (
        (f"--{flag}", "agora"), (f"--{flag}=sim",),
    ):
        message = await usage_refused(
            capsys, "create", "--name", "x", "--prompt", "x", "--trigger", "daily", "--repo", "alfa", *argv,
        )
        assert message == T.FLAG_NO_VALUE.format(flag=flag), argv
    assert stored(server) == []


# --- --by, --once, --on ----------------------------------------------------------------------------------------------------


async def test_by_without_offset_refused(server, bot_env, capsys):  # noqa: F811
    await ready_bot(bot_env, "Ana")
    base = ("--bot", "Ana", "--name", "x", "--prompt", "x")
    for by in ("2999-12-01T10:00:00", "2999-12-01", "amanhã", "2999-02-31T10:00:00-03:00", "10:00"):
        assert await usage_refused(capsys, "create", *base, "--once", "--by", by) == T.BY_FORMAT, by
    assert await usage_refused(capsys, "create", *base, "--once", "--by", "2020-01-01T00:00:00Z") == T.BY_IN_FUTURE
    assert await usage_refused(capsys, "create", *base, "--by", future()) == T.BY_NEEDS_ONCE
    assert await usage_refused(capsys, "create", *base, "--once") == T.TRIGGER_MISSING
    far = (datetime.now(UTC) + timedelta(days=400)).isoformat(timespec="seconds")
    assert await runtime_refused(capsys, "create", *base, "--once", "--by", far) == ("invalid_argument", T.ONCE_BY_WITHIN_YEAR)
    assert stored(server) == []
    # `Z` and a numeric offset both name the zone.
    for by in ((datetime.now(UTC) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"), future(90)):
        assert await cli("automations", "create", *base, "--once", "--by", by) == 0
    capsys.readouterr()
    assert len(stored(server)) == 2


async def test_on_github_refused(server, bot_env, capsys):  # noqa: F811
    await ready_bot(bot_env, "Ana")
    code, message = await runtime_refused(
        capsys, "create", "--bot", "Ana", "--name", "x", "--prompt", "x", "--on", "github.ci_failed in=owner/repo",
    )
    assert code == "invalid_argument"
    assert message == T.ON_NEEDS_TARGET.format(events="github.ci_failed")
    # Several `--on` are named once each, and a wait refuses just the same.
    code, message = await runtime_refused(
        capsys, "create", "--bot", "Ana", "--name", "x", "--prompt", "x", "--once", "--by", future(),
        "--on", "github.pr_merged subject=o/r#1", "--on", "github.pr_closed subject=o/r#1",
    )
    assert code == "bot_no_source" and "github.pr_merged, github.pr_closed" in message
    base = ("--bot", "Ana", "--name", "x", "--prompt", "x")
    assert await usage_refused(capsys, "create", *base, "--on", "github.ci_failed", "--trigger", "daily") == T.ON_WITH_TRIGGER
    assert await usage_refused(capsys, "create", *base, "--on") == T.ON_NEEDS_EVENT
    assert await usage_refused(capsys, "create", *base, "--on", "none", "--on", "github.ci_failed") == T.ON_NONE_WITH_EVENTS
    refused = await runtime_refused(capsys, "create", *base, "--on", "slack.mentioned")
    assert refused[0] == "invalid_argument"
    assert stored(server) == []


async def test_watch_pr_refused(server, bot_env, capsys):  # noqa: F811
    await ready_bot(bot_env, "Ana")
    code, message = await runtime_refused(
        capsys, "watch-pr", "owner/repo#482", "--bot", "Ana", "--prompt", "Corrija o que falhar",
    )
    names = ", ".join(f"github.{event}" for event in events.WATCH_PR_EVENTS)
    refusal = T.NO_GITHUB_REFUSAL.format(bot="Ana", events=names) + " " + events.GH_STATUS_TEXT["missing"]
    assert (code, message) == ("bot_no_source", refusal)
    link = await runtime_refused(capsys, "watch-pr", "https://github.com/owner/repo/pull/482/files", "--bot", "Ana", "--for", "45m")
    assert link == ("bot_no_source", refusal)
    by = await runtime_refused(capsys, "watch-pr", "owner/repo#482", "--bot", "Ana", "--by", future(30))
    assert by[0] == "bot_no_source"
    assert await usage_refused(capsys, "watch-pr", "owner/repo#482", "--prompt", "x") == T.WATCH_PR_NEEDS_BOT
    for pr in ("owner/repo", "repo#3", "https://github.com/owner/repo/issues/3", "owner/repo#0"):
        assert await usage_refused(capsys, "watch-pr", pr, "--bot", "Ana") == T.WATCH_PR_INVALID, pr
    for length in ("5x", "0m", "", "9999h"):
        assert await usage_refused(capsys, "watch-pr", "o/r#1", "--bot", "Ana", "--for", length) == T.WATCH_PR_FOR_INVALID, length
    assert await usage_refused(
        capsys, "watch-pr", "o/r#1", "--bot", "Ana", "--for", "5m", "--by", future(),
    ) == T.WATCH_PR_BY_AND_FOR
    assert stored(server) == []


async def test_watch_pr_saves_when_gh_is_signed_in(server, bot_env, capsys, monkeypatch):  # noqa: F811
    from claudio_maestro.github import signin

    async def connected():
        return "signed-in"

    monkeypatch.setattr(signin, "status", connected)
    await ready_bot(bot_env, "Ana")
    result = await made(capsys, "automations", "watch-pr", "owner/repo#482", "--bot", "Ana")
    automation = result["automation"]
    assert automation["once"]["by"] > 0
    assert [rule["event"] for rule in automation["on"]] == list(events.WATCH_PR_EVENTS)
    assert {rule["subject"] for rule in automation["on"]} == {"owner/repo#482"}


def test_watch_pr_builds_the_wait_of_its_events():
    params = automations_cli.watch_pr_params(
        pr="o/r#7", bot="Ana", asked="Corrija", name=None, deadline=1_900_000_000_000,
    )
    assert params["name"] == T.WATCH_PR_NAME.format(pr="o/r#7")
    assert params["prompt"] == "Corrija\n\n" + T.WATCH_PR_DEADLINE_LINE.format(pr="o/r#7")
    assert params["once"] == {"by": 1_900_000_000_000}
    assert params["on"] == [f"github.{event} subject=o/r#7" for event in events.WATCH_PR_EVENTS]
    assert automations_cli.watch_pr_params(
        pr="o/r#7", bot="Ana", asked=None, name="Meu", deadline=1,
    )["prompt"] == T.WATCH_PR_PROMPT.format(pr="o/r#7")


async def test_trigger_options_output(server, bot_env, capsys):  # noqa: F811
    await ready_bot(bot_env, "Ana")
    assert await cli("automations", "trigger-options") == 0
    plain = capsys.readouterr().out
    assert plain.rstrip("\n") == events.trigger_options(None, None, status="missing")["guide"]
    assert events.GH_STATUS_TEXT["missing"] in plain
    assert await cli("automations", "trigger-options", "--bot", "Ana", "--source", "github") == 0
    assert capsys.readouterr().out.rstrip("\n") == events.trigger_options("Ana", "github", status="missing")["guide"]
    result = await made(capsys, "automations", "trigger-options", "--bot", "Ana")
    assert result["events"]["github"] == [] and result["unavailable"]["github"] == list(events.GITHUB_EVENTS)
    assert await runtime_refused(capsys, "trigger-options", "--source", "slack") == ("invalid_argument", T.SOURCE_VALUES)
    assert (await runtime_refused(capsys, "trigger-options", "--bot", "Zé"))[0] == "bot_not_found"


# --- --item --------------------------------------------------------------------------------------------------------------


async def test_item_link_checks(server, bot_env, monkeypatch, capsys):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    bia = await ready_bot(env, "Bia")
    as_session(monkeypatch, env, bia.chat_session_id)
    assert await cli("bot", "item", "add", "--title", "Do Bia") == 0
    as_session(monkeypatch, env, ana.chat_session_id)
    assert await cli("bot", "item", "add", "--title", "Fechado") == 0
    assert await cli("bot", "item", "done", "2") == 0
    assert await cli("bot", "item", "add", "--title", "Aberto") == 0
    capsys.readouterr()
    base = ("create", "--bot", "Ana", "--name", "Lembrete", "--once", "--by", future(), "--prompt", "x")
    other = await runtime_refused(capsys, *base, "--item", "1")
    assert other[0] == "invalid_argument" and other[1] == items_texts.AUTOMATION_ITEM_OTHER_BOT.format(n=1)
    closed = await runtime_refused(capsys, *base, "--item", "2")
    assert closed[1] == items_texts.AUTOMATION_ITEM_CLOSED.format(n=2)
    assert (await runtime_refused(capsys, *base, "--item", "99"))[0] == "not_found"
    assert stored(server) == []
    assert await usage_refused(capsys, "create", *base[1:], "--item", "x") == T.POSITIVE_INT.format(flag="item")
    # An item that is the bot's own and open: the automation is made, then linked.
    created = await made(capsys, "automations", *base, "--item", "3")
    automation_id = created["automation"]["id"]
    links = env.rows("SELECT kind, ref FROM bot_item_links")
    assert {"kind": "automation", "ref": automation_id} in links
    assert all(link["ref"] != "new" for link in links)


async def test_item_link_check_writes_nothing(server, bot_env, monkeypatch):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    as_session(monkeypatch, env, ana.chat_session_id)
    assert await cli("bot", "item", "add", "--title", "Aberto") == 0
    socket_path, token = client.default_socket_path(), os.environ[ENV_SESSION_TOKEN]

    def state():
        return env.rows("SELECT * FROM bot_item_links"), env.rows("SELECT id FROM bot_item_events")

    def ask(**extra):
        return client.call(
            "bots.items.link", {"id": 1, "refs": ["automation:new"], **extra}, socket_path=socket_path, token=token,
        )

    before = state()
    assert (await asyncio.to_thread(ask, check=True))["ok"] is True
    assert state() == before
    # Not a flag it can mistake: anything but a boolean is refused, and nothing is written.
    refused = await asyncio.to_thread(ask, check="yes")
    assert refused["ok"] is False and state() == before
    # The same ask without the check does link.
    assert (await asyncio.to_thread(ask))["ok"] is True
    assert len(state()[0]) == len(before[0]) + 1


async def test_item_check_refuses_a_person_before_creating(server, bot_env, capsys):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    # Items are written from a bot's chat: a person cannot link, so the check says so before anything is made.
    await add_item(env, ana.chat_session_id)
    code, message = await runtime_refused(
        capsys, "create", "--bot", "Ana", "--name", "x", "--once", "--by", future(), "--prompt", "x", "--item", "1",
    )
    assert code == "invalid_argument" and message.endswith("Ou deixe o --item de fora.")
    assert stored(server) == []


async def test_item_link_failing_after_the_create_says_so(server, bot_env, monkeypatch, capsys):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    as_session(monkeypatch, env, ana.chat_session_id)
    assert await cli("bot", "item", "add", "--title", "Aberto") == 0
    capsys.readouterr()
    real = automations_cli.client.call

    def failing(method, params, **kwargs):
        if method == "bots.items.link" and not params.get("check"):
            return {"id": "x", "ok": False, "error": {"code": "item_closed", "message": "o item fechou"}}
        return real(method, params, **kwargs)

    monkeypatch.setattr(automations_cli.client, "call", failing)
    code, message = await runtime_refused(
        capsys, "create", "--bot", "Ana", "--name", "x", "--once", "--by", future(), "--prompt", "x", "--item", "1",
    )
    [row] = stored(server)
    assert code == "invalid_argument"  # the Orca names every refusal of the link so (RA L 6.2)
    assert message == items_texts.AUTOMATION_ITEM_LINK_FAILED.format(id=row["id"], n=1, why="o item fechou")
    assert "maestro bot item link 1 automation:" in message


async def test_json_envelope_is_the_one_of_the_automation_call(server, bot_env, monkeypatch, capsys):  # noqa: F811
    """`id` and `_meta` of `--json` come from the `automation.*` call, not from a lookup or the item link around it."""
    env = bot_env
    ana = await ready_bot(env, "Ana")
    server.project("alfa")
    as_session(monkeypatch, env, ana.chat_session_id)
    assert await cli("bot", "item", "add", "--title", "Aberto") == 0
    capsys.readouterr()
    real = automations_cli.client.call
    seen: list[tuple[str, dict]] = []

    def spying(method, params, **kwargs):
        envelope = real(method, params, **kwargs)
        seen.append((method, envelope))
        return envelope

    monkeypatch.setattr(automations_cli.client, "call", spying)
    monkeypatch.delenv(ENV_SESSION_TOKEN)
    assert await cli(
        "--json", "automations", "create", "--name", "P", "--trigger", "daily", "--prompt", "x", "--repo", "alfa",
    ) == 0
    printed = json.loads(capsys.readouterr().out)
    [main] = [envelope for method, envelope in seen if method == "automation.create"]
    assert (printed["id"], printed["_meta"]) == (main["id"], main["_meta"])
    # `--json` does not look the project folder up for a line it does not print.
    assert [method for method, _ in seen] == ["automation.create"]
    seen.clear()
    as_session(monkeypatch, env, ana.chat_session_id)
    assert await cli(
        "--json", "automations", "create", "--bot", "Ana", "--name", "L", "--once", "--by", future(), "--prompt", "x",
        "--item", "1",
    ) == 0
    printed = json.loads(capsys.readouterr().out)
    methods = [method for method, _ in seen]
    assert methods[-1] == "bots.items.link" and "automation.create" in methods
    [main] = [envelope for method, envelope in seen if method == "automation.create"]
    assert (printed["id"], printed["_meta"]) == (main["id"], main["_meta"])
    assert printed["id"] != seen[-1][1]["id"]
    # `edit` and `show` of a project automation answer with their own call too.
    for argv in (("show", printed["result"]["automation"]["id"]),):
        seen.clear()
        assert await cli("--json", "automations", *argv) == 0
        shown = json.loads(capsys.readouterr().out)
        assert shown["id"] == seen[-1][1]["id"] and seen[-1][0] == "automation.show"


# --- list, show, runs --------------------------------------------------------------------------------------------------------


async def test_list_show_runs_output_and_json(server, bot_env, capsys):  # noqa: F811
    await ready_bot(bot_env, "Ana")
    server.project("alfa")
    assert await cli("automations", "list") == 0
    assert capsys.readouterr().out.strip() == T.LIST_EMPTY
    project = (await made(
        capsys, "automations", "create", "--name", "Revisão", "--trigger", "daily", "--prompt", "revise\nmais",
        "--repo", "alfa", "--disabled", "--precheck", "true", "--model", "sonnet",
    ))["automation"]
    by = future(30)
    wait = (await made(
        capsys, "automations", "create", "--bot", "Ana", "--name", "Lembrete", "--once", "--by", by, "--prompt", "oi",
        "--model", "opus", "--runs-in", "new",
    ))["automation"]
    assert await cli("automations", "list") == 0
    blocks = {block.split()[0]: block.splitlines() for block in capsys.readouterr().out.rstrip("\n").split("\n\n")}
    assert blocks[project["id"]] == [
        T.LIST_HEAD.format(id=project["id"], name="Revisão", agent="claude", state="disabled"),
        T.WHEN_SCHEDULE.format(schedule=project["schedule"], next=stamp(project["nextRunAt"])),
    ]
    assert blocks[wait["id"]] == [
        T.LIST_HEAD.format(id=wait["id"], name="Lembrete", agent="claude", state="enabled"),
        T.ONCE_AT.format(when=items_views.local_time(ms_of(by))),
    ]
    path = server.env.data_dir / "p-alfa"
    assert await cli("automations", "show", project["id"]) == 0
    shown = capsys.readouterr().out.rstrip("\n").splitlines()
    assert shown == [
        T.SHOW_ID.format(id=project["id"]), T.SHOW_NAME.format(name="Revisão"), T.SHOW_PROVIDER.format(agent="claude"),
        T.SHOW_ENABLED.format(enabled="false"), T.SHOW_SCHEDULE.format(schedule=project["schedule"]),
        T.SHOW_RRULE.format(rrule="FREQ=DAILY;BYHOUR=9;BYMINUTE=0"),
        T.SHOW_PRECHECK.format(command="true", seconds=60), T.SHOW_NEXT_RUN.format(next=stamp(project["nextRunAt"])),
        T.SHOW_WORKSPACE_MODE.format(mode="existing"), T.SHOW_WORKSPACE.format(workspace=path),
        T.SHOW_REUSE.format(reuse="false"), T.SHOW_PROMPT.format(prompt="revise"), "mais",
    ]
    assert await cli("automations", "show", "--id", wait["id"]) == 0
    assert T.SHOW_AGENT_OWN.format(agent="claude", choices="opus") in capsys.readouterr().out
    # JSON: the answer of the runtime, the placeholder schedule of an event-only automation out of it.
    listed_json = await made(capsys, "automations", "list")
    by_id = {a["id"]: a for a in listed_json["automations"]}
    assert set(by_id) == {project["id"], wait["id"]} and listed_json["firedWaits"] == []
    assert by_id[wait["id"]]["rrule"] is None and by_id[project["id"]]["rrule"]
    assert (await made(capsys, "automations", "show", wait["id"]))["automation"]["id"] == wait["id"]
    assert await cli("--full", "automations", "show", wait["id"]) == 0
    assert json.loads(capsys.readouterr().out)["automation"]["name"] == "Lembrete"
    # `list` marks a wait whose run has started.
    with closing(server.env.conn()) as conn, db.transaction(conn):
        run, _ = store.create_run(conn, store.get_automation(conn, wait["id"]), trigger="scheduled", scheduled_for=1, now=2)
        store.update_run(conn, run["id"], {"status": "dispatched"}, now=3)
    assert await cli("automations", "list") == 0
    assert T.LIST_HEAD.format(id=wait["id"], name="Lembrete", agent="claude", state=T.LIST_FIRED) in capsys.readouterr().out


async def test_runs_pages_and_output(server, bot_env, capsys):  # noqa: F811
    server.project("alfa")
    one = (await made(
        capsys, "automations", "create", "--name", "A", "--trigger", "daily", "--prompt", "x", "--repo", "alfa",
    ))["automation"]
    two = (await made(
        capsys, "automations", "create", "--name", "B", "--trigger", "daily", "--prompt", "x", "--repo", "alfa",
    ))["automation"]
    assert await cli("automations", "runs") == 0
    assert capsys.readouterr().out.strip() == T.RUNS_EMPTY
    result = {"exitCode": 3, "timedOut": False, "error": None, "stdout": "saiu\n", "stderr": " ruim \n"}
    with closing(server.env.conn()) as conn, db.transaction(conn):
        automation = store.get_automation(conn, one["id"])
        for number in range(1, 8):
            run, _ = store.create_run(conn, automation, trigger="scheduled", scheduled_for=number * 1000, now=number * 1000)
            if number == 7:
                store.update_run(conn, run["id"], {
                    "status": "skipped_precheck", "precheck_result": result, "error": "O comando de checagem saiu com o código 3.",
                }, now=9000)
        store.create_run(conn, store.get_automation(conn, two["id"]), trigger="manual", scheduled_for=500, now=500)
    everything = await made(capsys, "automations", "runs")
    assert len(everything["runs"]) == 8 and "nextCursor" not in everything
    mine = await made(capsys, "automations", "runs", "--id", one["id"])
    assert len(mine["runs"]) == 7 and {r["automationId"] for r in mine["runs"]} == {one["id"]}
    page = await made(capsys, "automations", "runs", "--id", one["id"], "--limit", "3")
    assert len(page["runs"]) == 3 and page["nextCursor"]
    rest = await made(capsys, "automations", "runs", "--id", one["id"], "--cursor", page["nextCursor"])
    assert len(rest["runs"]) == 4 and rest["nextCursor"] is None
    assert await cli("automations", "runs", "--id", one["id"], "--limit", "3") == 0
    text = capsys.readouterr().out
    first = page["runs"][0]
    assert text.startswith(T.RUNS_HEAD.format(
        id=first["id"], automation_id=one["id"], status="skipped_precheck", trigger="scheduled", scheduled_for=stamp(7000),
    ) + f"\n{first['title']}\n" + T.RUN_LINE_PRECHECK.format(precheck=T.PRECHECK_OUTCOME_OUTPUT.format(
        outcome=T.PRECHECK_OUTCOME_EXIT.format(code=3), output="ruim",
    )) + "\n" + T.RUN_LINE_ERROR.format(error="O comando de checagem saiu com o código 3."))
    assert text.endswith(T.RUNS_NEXT_PAGE.format(cursor=page["nextCursor"]) + "\n")
    assert await usage_refused(capsys, "runs", "--limit", "0") == T.POSITIVE_INT.format(flag="limit")
    assert await usage_refused(capsys, "runs", "--limit", "x") == T.POSITIVE_INT.format(flag="limit")
    big = await made(capsys, "automations", "runs", "--limit", "100")
    assert len(big["runs"]) == 8
    # An id nobody has is an empty history, not a refusal.
    assert (await made(capsys, "automations", "runs", "--id", "nao-existe"))["runs"] == []


# --- remove, run, cancel-run ----------------------------------------------------------------------------------------------------


async def test_remove_alias_delete(server, capsys):
    server.project("alfa")
    ids = []
    for name in ("a", "b", "c"):
        ids.append((await made(
            capsys, "automations", "create", "--name", name, "--trigger", "daily", "--prompt", "x", "--repo", "alfa",
        ))["automation"]["id"])
    assert await cli("automations", "remove", ids[0]) == 0
    assert capsys.readouterr().out.strip() == T.REMOVED.format(id=ids[0])
    assert await cli("automations", "delete", ids[1]) == 0
    assert capsys.readouterr().out.strip() == T.REMOVED.format(id=ids[1])
    assert await made(capsys, "automations", "remove", "--id", ids[2]) == {"removed": True, "id": ids[2]}
    assert stored(server) == []
    assert await runtime_refused(capsys, "remove", ids[0]) == ("automation_not_found", T.AUTOMATION_NOT_FOUND)
    assert await usage_refused(capsys, "remove", "x", "--id", "y") == T.ID_TWICE
    assert await usage_refused(capsys, "remove") == T.RPC_ID_MISSING


async def test_run_and_cancel_run(server, capsys):
    server.project("alfa")
    automation = (await made(
        capsys, "automations", "create", "--name", "Rodar", "--trigger", "daily", "--prompt", "x", "--repo", "alfa",
        "--disabled",
    ))["automation"]
    assert await cli("automations", "run", automation["id"]) == 0
    text = capsys.readouterr().out.splitlines()
    [run] = server.runs(automation["id"])
    assert server.launched == [run["id"]]
    assert text == [
        T.RUN_ACK["pending"].format(id=run["id"]), T.RUN_LINE_ID.format(id=run["id"]),
        T.RUN_LINE_AUTOMATION.format(id=automation["id"]), T.RUN_LINE_TITLE.format(title=run["title"]),
        T.RUN_LINE_STATUS.format(status="pending"), T.RUN_LINE_TRIGGER.format(trigger="manual"),
        T.RUN_LINE_SCHEDULED.format(at=stamp(run["scheduled_for"])), T.RUN_FOLLOW_UP.format(id=automation["id"]),
    ]
    again = await made(capsys, "automations", "run", automation["id"])
    assert again["runId"] == again["run"]["id"] and again["run"]["trigger"] == "manual"
    with closing(server.env.conn()) as conn, db.transaction(conn):
        store.update_run(conn, run["id"], {"status": "dispatched"}, now=1)
    assert await cli("automations", "cancel-run", automation["id"], "--run", run["id"]) == 0
    printed = capsys.readouterr().out
    assert printed.startswith(T.RUNS_HEAD.format(
        id=run["id"], automation_id=automation["id"], status="dispatch_failed", trigger="manual",
        scheduled_for=stamp(run["scheduled_for"]),
    ))
    assert T.RUN_LINE_ERROR.format(error=T.RUN_CANCELLED) in printed
    assert (await made(capsys, "automations", "cancel-run", automation["id"], "--run", run["id"]))["run"]["id"] == run["id"]
    assert await runtime_refused(capsys, "cancel-run", automation["id"], "--run", "nao-existe") == ("run_not_found", T.RUN_NOT_FOUND)
    assert await runtime_refused(capsys, "run", "nao-existe") == ("automation_not_found", T.AUTOMATION_NOT_FOUND)


async def test_run_status_lines(server):
    """`RUN_ACK` has a line for each status; every `skipped_*` shares one."""
    for status, key in (
        ("pending", "pending"), ("dispatching", "dispatching"), ("dispatched", "dispatched"), ("completed", "completed"),
        ("dispatch_failed", "dispatch_failed"), ("skipped_precheck", "skipped"), ("skipped_missed", "skipped"),
        ("skipped_unavailable", "skipped"), ("skipped_needs_interactive_auth", "skipped"), ("other", "other"),
    ):
        text = automations_cli.run_ack({"id": "r1", "status": status})
        assert text == T.RUN_ACK[key].format(id="r1", status=status)


# --- edit ---------------------------------------------------------------------------------------------------------------------


async def test_edit_project_automation(server, capsys):
    server.project("alfa")
    server.project("beta")
    automation = (await made(
        capsys, "automations", "create", "--name", "A", "--trigger", "daily", "--prompt", "x", "--repo", "alfa",
        "--precheck", "true", "--precheck-timeout", "20",
    ))["automation"]
    edit = ("automations", "edit", automation["id"])
    renamed = (await made(capsys, *edit, "--name", "Novo", "--prompt", "outro", "--disabled", "--repo", "beta",
                          "--reuse-session", "--model", "opus", "--effort", "low",
                          "--missed-run-grace-minutes", "15"))["automation"]
    assert (renamed["name"], renamed["prompt"], renamed["enabled"], renamed["reuseSession"]) == ("Novo", "outro", False, True)
    assert (renamed["model"], renamed["effort"], renamed["missedRunGraceMinutes"]) == ("opus", "low", 15)
    assert renamed["projectId"] != automation["projectId"] and renamed["precheck"] == automation["precheck"]
    scheduled = (await made(capsys, *edit, "--trigger", "weekdays", "--time", "10:00", "--enabled", "--fresh-session",
                            "--timezone", "America/Sao_Paulo"))["automation"]
    assert scheduled["rrule"] == "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;BYHOUR=10;BYMINUTE=0"
    assert (scheduled["enabled"], scheduled["reuseSession"], scheduled["timezone"]) == (True, False, "America/Sao_Paulo")
    # The precheck keeps what it has unless it is told otherwise.
    assert (await made(capsys, *edit, "--precheck-timeout", "40"))["automation"]["precheck"] == {"command": "true", "timeoutSeconds": 40}
    assert (await made(capsys, *edit, "--precheck", "false"))["automation"]["precheck"] == {"command": "false", "timeoutSeconds": 40}
    assert (await made(capsys, *edit, "--precheck", ""))["automation"]["precheck"] is None
    assert await usage_refused(capsys, "edit", automation["id"], "--precheck-timeout", "5") == T.PRECHECK_TIMEOUT_NEEDS_PRECHECK
    assert (await made(capsys, *edit, "--precheck", "true"))["automation"]["precheck"] == {"command": "true", "timeoutSeconds": 60}
    # The kind of automation does not change.
    assert await usage_refused(capsys, "edit", automation["id"], "--runs-in", "new") == T.BOT_ONLY_FLAGS
    assert await usage_refused(capsys, "edit", automation["id"], "--results-to", "none") == T.BOT_ONLY_FLAGS
    assert await usage_refused(capsys, "edit", automation["id"], "--trigger", "none", "--time", "9:00") == T.TIME_DAY_NEED_SCHEDULE
    assert await usage_refused(capsys, "edit", automation["id"]) == automations_cli.EDIT_NOTHING
    assert await usage_refused(capsys, "edit", "--id", automation["id"], "x", "--name", "y") == T.ID_TWICE
    assert await runtime_refused(capsys, "edit", "nao-existe", "--name", "y") == ("automation_not_found", T.AUTOMATION_NOT_FOUND)
    assert await cli("automations", "edit", automation["id"], "--name", "De novo") == 0
    assert capsys.readouterr().out.splitlines()[1] == T.SHOW_NAME.format(name="De novo")


async def test_edit_bot_automation(server, bot_env, capsys):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    other = side_chat(env, ana, title="Revisões")
    automation = (await made(
        capsys, "automations", "create", "--bot", "Ana", "--name", "A", "--trigger", "daily", "--prompt", "x",
    ))["automation"]
    edit = ("automations", "edit", automation["id"])
    moved = (await made(capsys, *edit, "--runs-in", f"chat:{other}", "--results-to", "none"))["automation"]
    assert moved["bot"]["chat"]["sessionId"] == other and moved["bot"]["resultsTo"] == "none"
    home = (await made(capsys, *edit, "--runs-in", "chat"))["automation"]
    assert home["bot"] == {"botId": ana.id, "runsIn": "chat", "resultsTo": "none"}
    fresh = (await made(capsys, *edit, "--runs-in", "new"))["automation"]
    assert fresh["bot"]["runsIn"] == "new"
    for flag in ("--repo", "--workspace"):
        assert await usage_refused(capsys, "edit", automation["id"], flag, "alfa") == T.NOT_WITH_BOT.format(flag=flag[2:])
    assert await usage_refused(capsys, "edit", automation["id"], "--reuse-session") == T.NOT_WITH_BOT.format(flag="reuse-session")
    assert await usage_refused(capsys, "edit", automation["id"], "--model", "bot", "--effort", "low") == automations_cli.MODEL_BOT_ALONE
    # `--bot` is not an edit flag: an automation does not move between bots.
    assert await cli("automations", "edit", automation["id"], "--bot", "Bia") == 2
    capsys.readouterr()
    # `--trigger none` leaves a wait or an automation with no event nothing to start it.
    refused = await runtime_refused(capsys, "edit", automation["id"], "--trigger", "none")
    assert refused == ("invalid_argument", T.NEEDS_SCHEDULE_OR_EVENT)
    assert (await runtime_refused(capsys, "edit", automation["id"], "--on", "github.ci_failed subject=o/r#1"))[0] == "bot_no_source"
    # `--on none` clears the events and leaves the schedule alone.
    cleared = (await made(capsys, *edit, "--on", "none"))["automation"]
    assert cleared["on"] is None and cleared["rrule"] == "FREQ=DAILY;BYHOUR=9;BYMINUTE=0"
    assert await usage_refused(capsys, "edit", automation["id"], "--on", "none", "--on", "x.y") == T.ON_NONE_WITH_EVENTS


async def test_edit_model_bot_clears_own_setup(server, bot_env, capsys):  # noqa: F811
    ana = await ready_bot(bot_env, "Ana")
    automation = (await made(
        capsys, "automations", "create", "--bot", "Ana", "--name", "A", "--trigger", "daily", "--prompt", "x",
        "--model", "sonnet", "--effort", "high",
    ))["automation"]
    assert automation["bot"]["agentSetup"] == {"model": "sonnet", "effort": "high"}
    edit = ("automations", "edit", automation["id"])
    # One of the two alone keeps the other.
    assert (await made(capsys, *edit, "--effort", "low"))["automation"]["bot"]["agentSetup"] == {"model": "sonnet", "effort": "low"}
    assert (await made(capsys, *edit, "--model", "opus"))["automation"]["bot"]["agentSetup"] == {"model": "opus", "effort": "low"}
    assert await cli(*edit, "--name", "A") == 0
    assert T.SHOW_AGENT_OWN.format(agent="claude", choices="opus · effort low") in capsys.readouterr().out
    # `--model bot` goes back to the model of the bot.
    back = (await made(capsys, *edit, "--model", "bot"))["automation"]
    assert back["bot"] == {"botId": ana.id, "runsIn": "new", "resultsTo": "chat", "letBotReact": True}
    [row] = stored(server)
    assert "agentSetup" not in row["bot_target"]
    assert await cli(*edit, "--name", "A") == 0
    assert T.SHOW_AGENT_BOT in capsys.readouterr().out
    # Alone, a model is a model of its own, and a chat keeps the agent of the chat.
    assert (await made(capsys, *edit, "--effort", "max"))["automation"]["bot"]["agentSetup"] == {"effort": "max"}
    assert (await runtime_refused(capsys, "edit", automation["id"], "--runs-in", "chat"))[1] == T.MODEL_NEEDS_NEW


async def test_edit_wait(server, bot_env, capsys):  # noqa: F811
    await ready_bot(bot_env, "Ana")
    wait = (await made(
        capsys, "automations", "create", "--bot", "Ana", "--name", "W", "--once", "--by", future(30), "--prompt", "x",
    ))["automation"]
    later = future(90)
    edited = (await made(capsys, "automations", "edit", wait["id"], "--once", "--by", later))["automation"]
    assert edited["once"] == {"by": ms_of(later)}
    assert await usage_refused(capsys, "edit", wait["id"], "--by", later) == T.BY_NEEDS_ONCE
    assert await usage_refused(capsys, "edit", wait["id"], "--once", "--by", "2999-01-01T00:00:00") == T.BY_FORMAT


# --- who calls, exit codes -------------------------------------------------------------------------------------------------------


async def test_exit_codes(server, bot_env, monkeypatch, tmp_path, capsys):  # noqa: F811
    await ready_bot(bot_env, "Ana")
    # 0: it worked; 1: the runtime refused; 2: the command line is wrong.
    assert await cli("automations", "list") == 0
    capsys.readouterr()
    assert await cli("automations", "show", "nao-existe") == 1
    assert capsys.readouterr().err.strip() == f"erro: automation_not_found: {T.AUTOMATION_NOT_FOUND}"
    assert await cli("--json", "automations", "show", "nao-existe") == 1
    envelope = json.loads(capsys.readouterr().out)
    assert envelope["ok"] is False and envelope["error"]["code"] == "automation_not_found"
    for argv in (("nope",), ("create", "--nada"), ("runs", "--limit"), ("cancel-run", "x"), ()):
        assert await cli("automations", *argv) == 2
        capsys.readouterr()
    assert await cli("automations", "create", "--on") == 2  # the usage error comes before the call
    capsys.readouterr()
    # 3: the Maestro is not running.
    monkeypatch.setenv(ENV_RUNTIME_SOCKET, str(tmp_path / "nada.sock"))
    assert await cli("automations", "list") == 3
    assert "O Maestro não está rodando" in capsys.readouterr().err
    assert await cli("--json", "automations", "list") == 3
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "runtime_not_running"


async def test_the_runtime_without_automations_says_so(bot_env, monkeypatch, capsys):  # noqa: F811
    env = bot_env
    folder = Path(tempfile.mkdtemp(dir="/tmp", prefix="mca"))
    state = SimpleNamespace(sessions=env.sessions, orchestration=env.orchestration, bots=env.service)
    srv = RuntimeServer(folder / "runtime.sock", env.db_path, state)
    assert await srv.start() is True
    monkeypatch.setenv(ENV_RUNTIME_SOCKET, str(srv.socket_path))
    try:
        assert await cli("automations", "list") == 1
        assert capsys.readouterr().err.strip() == f"erro: automations_unavailable: {T.AUTOMATIONS_UNAVAILABLE}"
    finally:
        await srv.stop()
        shutil.rmtree(folder, ignore_errors=True)


# --- the parser and the guide ---------------------------------------------------------------------------------------------------


def test_every_command_is_in_the_parser():
    root = maestro_main._parser()
    commands = {
        "list", "show", "create", "watch-pr", "edit", "trigger-options", "remove", "delete", "run", "cancel-run", "runs",
    }
    group = next(a for a in root._actions if isinstance(a, __import__("argparse")._SubParsersAction)).choices["automations"]
    names = set(next(a for a in group._actions if isinstance(a, __import__("argparse")._SubParsersAction)).choices)
    assert names == commands


def test_the_help_is_the_text_of_the_appendix(capsys):
    for name in ("create", "watch-pr", "edit", "trigger-options", "runs"):
        with pytest.raises(SystemExit) as stop:
            maestro_main.main(["automations", name, "--help"])
        assert stop.value.code == 0
        shown = " ".join(capsys.readouterr().out.split())
        assert " ".join(T.USAGE[name].split()) in shown
        assert T.HELP[name] in shown
        for note in T.NOTES.get(name, []):
            assert " ".join(note.split()) in shown, note[:40]
        for example in T.EXAMPLES.get(name, []):
            assert " ".join(example.split()) in shown, example[:40]


def test_skill_guide_exists():
    assert "automations" in skills.skill_names()
    guide = skills.load_skill("automations")
    assert guide.startswith("---\nname: automations\n")
    assert "maestro automations create" in guide and "trigger-options" in guide
    # The stub tells the agent to load the guide, as the other skills do.
    stub = skills.load_stub("automations")
    assert "maestro skills get automations" in stub and stub.startswith("---\nname: maestro-automations")
    # What the guide leaves out: other computers, connectors, terminals and the agents that are not Claude.
    lowered = guide.lower()
    for word in ("--host", "--provider", "--extra-agent-args", "--workspace-mode", "slack", "linear", "terminal"):
        assert word not in lowered, word
    # The GitHub sentence of the rule of the bot is in the rule of `watch-pr`.
    assert bot_texts.RULES_L32.split("Num repositório")[1].strip(" .") in guide.replace("\n", " ") or (
        "o GitHub ainda não está conectado ao Maestro" in guide
    )


def test_every_command_the_guide_cites_is_one_the_parser_takes():
    root = maestro_main._parser()
    docs = Path(skills.__file__).parent / "skill_docs" / "automations"
    problems = []
    for name in ("guide.md", "SKILL.md"):
        spans = [s for s in _doc_spans((docs / name).read_text(encoding="utf-8")) if s.startswith("maestro ")]
        assert spans, name
        for span in spans:
            problem = check(span, root)
            if problem:
                problems.append(f"{name}: `{span}`: {problem}")
    assert problems == []
