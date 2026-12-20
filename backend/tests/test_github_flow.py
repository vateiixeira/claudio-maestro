"""GitHub CLI boundary → restart → wait → bot turn → explicit signed reply, with no network."""

import json
import time
import uuid
from contextlib import closing
from datetime import UTC, datetime

import pytest
from automations.test_engine import engine  # noqa: F401
from bots.conftest import bot_env  # noqa: F401
from bots.test_pending_sends import Gate, ready_bot, set_script, wait_idle
from bots.test_rpc import context

from claudio_maestro.github import gh, signin
from claudio_maestro.github.service import Watcher
from claudio_maestro.maestro_cli.automations import watch_pr_params
from claudio_maestro.runtime_rpc import methods
from claudio_maestro.runtime_rpc.protocol import RpcError, SessionCaller


@pytest.mark.anyio
@pytest.mark.parametrize("trigger", ["comment", "ci_finished", "pr_conflicted", "pr_merged"])
async def test_watch_pr_across_restart_and_reply(bot_env, engine, monkeypatch, trigger):
    bot = await ready_bot(bot_env)
    gate = Gate(bot_env)
    set_script(bot_env, gate)
    now = int(time.time() * 1000)
    posted = []
    comments = []
    pr = {"state": "OPEN", "headRefOid": "a" * 40, "url": "https://github.com/o/r/pull/3"}
    check = {"id": 1, "name": "test", "status": "in_progress"}

    async def execute(args, stdin, *, before_spawn=None):
        if before_spawn is not None:
            before_spawn()
        if args == ["auth", "token"]:
            return gh.GhResult(0, "present")
        if args[:2] == ["api", "user"]:
            return gh.GhResult(0, "ana")
        if args[:3] == ["api", "--method", "POST"]:
            posted.append((args[3], json.loads(stdin)))
            return gh.GhResult(0, '{"id":44}')
        if args[:2] == ["pr", "view"]:
            data = pr
        elif args[1] == "rate_limit":
            data = {"resources": {k: {"remaining": 5000} for k in ("core", "graphql")}}
        elif args[1] == "repos/o/r/issues/3":
            data = {"pull_request": {}}
        elif "check-runs?" in args[1]:
            data = {"total_count": 1, "check_runs": [check]}
        elif "issues/3/comments?" in args[1]:
            data = comments
        else:
            assert args[1].startswith("repos/o/r/")
            data = []
        return gh.GhResult(0, json.dumps(data))

    monkeypatch.setattr(gh, "_run_once", execute)
    monkeypatch.setattr(gh, "_budget", None)
    monkeypatch.setattr(signin, "_status_cache", None)
    monkeypatch.setattr(signin, "_login_cache", None)
    ctx = context(bot_env, SessionCaller(bot.chat_session_id))
    ctx.app_state.automations = engine.service
    params = watch_pr_params(pr="o/r#3", bot=bot.name, asked="Review", name=None, deadline=now + 3600000)
    result = await methods.METHODS["automation.create"](ctx, params)
    assert result["automation"]["on"]
    await Watcher(bot_env.db_path, engine, clock=lambda: now).step()
    assert not bot_env.rows("SELECT * FROM automation_runs")
    stamp = datetime.now(UTC).isoformat()
    if trigger == "comment":
        comments.extend([
            {"id": 99, "user": {"login": "ana"}, "body": "own", "created_at": stamp},
            {"id": 100, "user": {"login": "dana"}, "body": "please review", "created_at": stamp},
        ])
    elif trigger == "pr_conflicted":
        pr.update(mergeable="CONFLICTING")
    elif trigger == "pr_merged":
        pr.update(state="MERGED", mergedAt=stamp)
    else:
        check.update(status="completed", conclusion="success", completed_at=stamp)
    now += 121000
    await Watcher(bot_env.db_path, engine, clock=lambda: now).step()
    await gate.reached(1)
    try:
        [run] = bot_env.rows("SELECT * FROM automation_runs")
        assert json.loads(run["event"])["event"] == trigger
        assert run["session_id"] == bot.chat_session_id
        assert not posted
        reply = {"replyId": str(uuid.uuid4()), "text": "Recebi"}
        first = await methods.METHODS["bots.reply"](ctx, reply)
        assert first == await methods.METHODS["bots.reply"](ctx, reply)
        assert posted == [("repos/o/r/issues/3/comments", {"body": "Recebi\n\n— Ada, via Cláudio Maestro"})]
        if trigger == "comment":
            await methods.METHODS["bots.reply"](ctx, {"replyId": str(uuid.uuid4()), "react": "👍"})
            assert posted[-1] == ("repos/o/r/issues/comments/100/reactions", {"content": "+1"})
    finally:
        gate.steps[0].release.set()
        await wait_idle(bot_env, bot.chat_session_id)
    with pytest.raises(RpcError, match="current turn"):
        await methods.METHODS["bots.reply"](ctx, reply)


@pytest.mark.anyio
@pytest.mark.parametrize("pause_at", ["dispatch", "send", "disabled", "removed"])
async def test_pause_after_admission_preserves_the_wake(bot_env, engine, monkeypatch, pause_at):
    bot = await ready_bot(bot_env)
    monkeypatch.setattr(signin, "status", signed_in)
    now = int(time.time() * 1000)
    fields = watch_pr_params(pr="o/r#3", bot=bot.name, asked="Review", name=None, deadline=now + 3600000)
    automation = await engine.service.create(fields)
    rule = automation["on_rules"][0]
    event = {
        "source": "github", "event": "ci_finished", "deliveryId": "o/r#3:ci_finished:123",
        "subject": "o/r#3", "actor": "", "occurredAt": now, "result": "passed",
        "place": {"repo": "o/r", "kind": "pr", "number": 3, "url": "https://github.com/o/r/pull/3"},
    }
    launches = []
    monkeypatch.setattr(engine._event_runs, "_launch", launches.append)
    await engine.deliver_event(automation["id"], rule["id"], event)
    [run_id] = launches
    if pause_at == "dispatch":
        await bot_env.service.set_paused(bot.id, True)
    elif pause_at == "send":
        original = bot_env.service.run_send

        async def paused(*args, **kwargs):
            await bot_env.service.set_paused(bot.id, True)
            return await original(*args, **kwargs)

        monkeypatch.setattr(bot_env.service, "run_send", paused)
    else:
        with closing(bot_env.conn()) as conn:
            if pause_at == "disabled":
                conn.execute("UPDATE automations SET enabled=0")
            else:
                conn.execute("UPDATE automations SET on_rules=NULL")
    await engine.dispatcher.launch(run_id)
    if pause_at in {"disabled", "removed"}:
        assert bot_env.rows("SELECT status FROM automation_runs")[0]["status"] == "skipped_unavailable"
        return
    await engine.flush_events()
    assert len(launches) == 1
    await bot_env.service.set_paused(bot.id, False)
    await engine.flush_events()
    assert len(launches) == 2
    await engine.deliver_event(automation["id"], rule["id"], event)
    assert len(launches) == 2


async def signed_in():
    return "signed-in"


@pytest.mark.anyio
async def test_overlapping_rules_and_state_preserve_the_conversation(bot_env, engine, monkeypatch):
    from claudio_maestro.automations import store
    from claudio_maestro.automations.bot_runs import prompt_text

    bot = await ready_bot(bot_env)
    monkeypatch.setattr(signin, "status", signed_in)
    now = int(time.time() * 1000)
    fields = {"name": "Monitor", "prompt": "Review", "bot": {"botId": bot.id}, "on": [
        "github.comment subject=o/r#3", "github.comment subject=o/r#3 from=joe", "github.ci_finished subject=o/r#3",
    ]}
    automation = await engine.service.create(fields)
    first, second, ci = [rule["id"] for rule in automation["on_rules"]]
    event = {
        "source": "github", "event": "comment", "deliveryId": "o/r#3:comment:1",
        "subject": "o/r#3", "actor": "joe", "occurredAt": now, "text": "Check the readme",
        "place": {"repo": "o/r", "kind": "pr", "number": 3, "commentId": 1, "url": "https://github.com/o/r/pull/3"},
    }
    launches = []
    monkeypatch.setattr(engine._event_runs, "_launch", launches.append)
    await engine.deliver_event(automation["id"], first, event)
    await engine.deliver_event(automation["id"], second, event)
    await engine.deliver_event(automation["id"], ci, {
        **event, "event": "ci_finished", "deliveryId": "o/r#3:ci_finished:77",
        "occurredAt": now+1, "text": "CI failed", "place": {**event["place"], "commentId": None},
    })
    [run_id] = launches
    with closing(bot_env.conn()) as conn:
        run = store.get_run(conn, run_id)
        assert run["occurrence_count"] == 2
        text = prompt_text(automation, run)
        assert "Check the readme" in text and "CI failed" in text
        assert run["place"]["commentId"] == 1
    await bot_env.service.set_paused(bot.id, True)
    await engine.dispatcher.launch(run_id)
    assert len(bot_env.rows("SELECT * FROM github_pending")) == 2
    await bot_env.service.set_paused(bot.id, False)
    await engine.flush_events()
    assert len(launches) == 2
    with closing(bot_env.conn()) as conn:
        run = store.get_run(conn, launches[-1])
        assert run["occurrence_count"] == 2
        assert run["place"]["commentId"] == 1
        store.update_run(conn, run["id"], {"status": "completed"}, now=now+2)
    await engine.deliver_event(automation["id"], second, event)
    assert len(launches) == 2


@pytest.mark.anyio
async def test_rule_change_during_admission_rechecks_each_item(bot_env, engine, monkeypatch):
    from claudio_maestro.automations import store

    bot = await ready_bot(bot_env)
    monkeypatch.setattr(signin, "status", signed_in)
    now = int(time.time() * 1000)
    fields = {"name": "Updates", "prompt": "Review", "bot": {"botId": bot.id}, "on": [
        "github.comment subject=o/r#3", "github.ci_finished subject=o/r#3",
    ]}
    automation = await engine.service.create(fields)
    launches = []
    monkeypatch.setattr(engine._event_runs, "_launch", launches.append)
    for rule in automation["on_rules"]:
        await engine.deliver_event(automation["id"], rule["id"], {
            "source": "github", "event": rule["event"], "subject": "o/r#3", "actor": "dan",
            "deliveryId": rule["event"], "occurredAt": now, "text": rule["event"],
        })
    [pending] = launches
    await engine.service.update(automation["id"], {"on": fields["on"][:1]})
    await engine.dispatcher.launch(pending)
    await engine.flush_events()
    assert len(launches) == 2
    with closing(bot_env.conn()) as conn:
        run = store.get_run(conn, launches[-1])
        assert run["event"]["event"] == "comment"
        assert run["occurrence_count"] == 1


@pytest.mark.anyio
async def test_actions_runs_in_same_repo_have_different_destinations(bot_env, engine, monkeypatch):
    bot = await ready_bot(bot_env)
    monkeypatch.setattr(signin, "status", signed_in)
    fields = {"name": "Actions", "prompt": "Review", "bot": {"botId": bot.id}, "on": [
        f"github.workflow_finished in=o/r run={run_id}" for run_id in (10, 11)
    ]}
    automation = await engine.service.create(fields)
    launches = []
    monkeypatch.setattr(engine._event_runs, "_launch", launches.append)
    for rule in automation["on_rules"]:
        number = rule["run"]
        await engine.deliver_event(automation["id"], rule["id"], {
            "source": "github", "event": "workflow_finished", "subject": "o/r", "runId": number,
            "deliveryId": f"run:{number}", "occurredAt": rule["savedAt"] + 1, "result": "success",
            "place": {"kind": "run", "repo": "o/r", "number": int(number)},
        })
    assert len(launches) == 2
    rows = bot_env.rows("SELECT place FROM automation_runs ORDER BY run_number")
    assert [json.loads(row["place"])["number"] for row in rows] == [10, 11]


@pytest.mark.anyio
async def test_queued_comment_survives_removal_of_only_one_matching_rule(bot_env, engine, monkeypatch):
    from claudio_maestro.automations import store

    bot = await ready_bot(bot_env)
    monkeypatch.setattr(signin, "status", signed_in)
    fields = {"name": "Comment", "prompt": "Review", "bot": {"botId": bot.id}, "on": [
        "github.comment subject=o/r#3", "github.comment subject=o/r#3 from=joe",
    ]}
    automation = await engine.service.create(fields)
    launches = []
    monkeypatch.setattr(engine._event_runs, "_launch", launches.append)
    now = int(time.time() * 1000)
    for number in [1, 2]:
        for rule in automation["on_rules"]:
            await engine.deliver_event(automation["id"], rule["id"], {
                "source": "github", "event": "comment", "subject": "o/r#3", "actor": "joe",
                "deliveryId": f"comment:{number}", "occurredAt": now + number, "text": str(number),
            })
    [active] = launches
    await engine.service.update(automation["id"], {"on": fields["on"][1:]})
    with closing(bot_env.conn()) as conn:
        store.update_run(conn, active, {"status": "completed"}, now=now+3)
    await engine.flush_events()
    assert len(launches) == 2
    with closing(bot_env.conn()) as conn:
        run = store.get_run(conn, launches[-1])
        assert run["event"]["triggerId"] == automation["on_rules"][1]["id"]
        assert run["event"]["text"] == "2"
        assert run["occurrence_count"] == 1


@pytest.mark.parametrize("result", ["passed", "pending", "failed"])
def test_ci_result_visible_in_bot_prompt(result):
    from claudio_maestro.automations.bot_runs import prompt_text

    prompt = prompt_text({"prompt": "Review"}, {"event": {
        "source": "github", "event": "ci_finished", "subject": "o/r#3",
        "occurredAt": 1000, "result": result, "actor": "",
    }})
    assert result in prompt
