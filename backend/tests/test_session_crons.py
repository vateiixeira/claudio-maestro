"""Session crons (CronCreate, ScheduleWakeup, /loop): the Stop hook's inventory wins,
a live call is a hint until then, and either keeps an idle session open."""

import json

import pytest
from claude_agent_sdk import TextBlock, ToolUseBlock
from history_fakes import assistant_entry, user_entry
from test_controls import connected
from test_finishing_sessions import history_env  # noqa: F401
from test_sessions import (  # noqa: F401
    Recorder,
    env_cleanup,
    make_env,
    session_row,
    wait_until,
)

from claudio_maestro.agent.fake import (
    init_message,
    response_messages,
    result_message,
    tool_result_message,
)
from claudio_maestro.history import Transcript
from claudio_maestro.sessions import SessionManager

CRON = {"id": "e4f7538e", "schedule": "7 * * * *", "recurring": True, "prompt": "diga oi"}


def cron_turn(name: str):
    def turn(sid: str) -> list:
        tool_id = f"toolu_{name}"
        return [
            init_message(sid),
            *response_messages(sid, [ToolUseBlock(id=tool_id, name=name, input={
                "cron": "7 * * * *", "prompt": "diga oi", "recurring": True})],
                stop_reason="tool_use"),
            tool_result_message(tool_id, "Scheduled"),
            *response_messages(sid, [TextBlock(text="ok")]),
            result_message(sid),
        ]

    return turn


def restarted(env, env_cleanup) -> SessionManager:
    """A second manager on the same database, as after a backend restart."""
    manager = SessionManager(env.db_path, Recorder(), agent_factory=env.factory,
                             history_exists=lambda *args: True)
    env_cleanup.append(manager)
    return manager


async def fire_stop(env, data: dict) -> None:
    await env.factory.clients[-1].fire_stop({"hook_event_name": "Stop", **data})


@pytest.mark.anyio
async def test_new_session_has_no_crons(make_env, env_cleanup):
    env, session = await connected(make_env, env_cleanup)
    summary = env.manager.summary(session.session_id)
    assert summary["crons"] is None
    assert summary["cron_hint"] is False
    assert not session.has_crons


@pytest.mark.anyio
async def test_stop_hook_replaces_crons_and_clears_hint(make_env, env_cleanup):
    env, session = await connected(make_env, env_cleanup, cron_turn("CronCreate"))
    await session.send("agende")
    await wait_until(lambda: session.cron_hint)
    long_prompt = "x" * 300

    await fire_stop(env, {"session_crons": [{**CRON, "prompt": long_prompt}]})

    summary = env.manager.summary(session.session_id)
    assert summary["cron_hint"] is False
    [cron] = summary["crons"]
    assert cron["id"] == CRON["id"]
    assert cron["schedule"] == "7 * * * *"
    assert cron["recurring"] is True
    assert len(cron["prompt"]) == 200
    saved = json.loads(session_row(env.db_path, session.session_id)["crons"])
    assert saved[0]["id"] == CRON["id"]
    updates = env.recorder.of(session.session_id, "session.updated")
    assert updates[-1]["data"]["crons"][0]["id"] == CRON["id"]


@pytest.mark.anyio
async def test_stop_without_session_crons_keeps_previous(make_env, env_cleanup):
    env, session = await connected(make_env, env_cleanup)
    await fire_stop(env, {"session_crons": [CRON]})
    await fire_stop(env, {"background_tasks": []})
    assert [c["id"] for c in session.crons] == [CRON["id"]]


@pytest.mark.anyio
async def test_stop_ignores_malformed_crons(make_env, env_cleanup):
    env, session = await connected(make_env, env_cleanup)
    await fire_stop(env, {"session_crons": [CRON, "lixo", {"schedule": 3}]})
    assert [c["id"] for c in session.crons] == [CRON["id"]]


@pytest.mark.anyio
@pytest.mark.parametrize("name", ["CronCreate", "ScheduleWakeup"])
async def test_live_cron_call_sets_hint(make_env, env_cleanup, name):
    env, session = await connected(make_env, env_cleanup, cron_turn(name))
    await session.send("agende")
    await wait_until(lambda: session.state == "idle" and session.cron_hint)
    assert session.has_crons
    assert env.manager.summary(session.session_id)["cron_hint"] is True


@pytest.mark.anyio
async def test_cron_prompt_is_made_safe(make_env, env_cleanup):
    env, session = await connected(make_env, env_cleanup)
    token = "ghp_" + "a" * 36
    await fire_stop(env, {"session_crons": [{**CRON, "prompt": f"\x1b[31mvermelho\x1b[0m {token}"}]})
    [cron] = session.crons
    assert "\x1b" not in cron["prompt"]
    assert token not in cron["prompt"]
    assert cron["prompt"].startswith("vermelho")


@pytest.mark.anyio
async def test_close_idle_keeps_session_with_crons(make_env, env_cleanup):
    env, session = await connected(make_env, env_cleanup)
    await fire_stop(env, {"session_crons": [CRON]})
    env.manager._idle_timeout = 0
    await env.manager.close_idle()
    assert session.client is not None


@pytest.mark.anyio
async def test_close_idle_keeps_session_with_cron_hint(make_env, env_cleanup):
    env, session = await connected(make_env, env_cleanup, cron_turn("ScheduleWakeup"))
    await session.send("agende")
    await wait_until(lambda: session.state == "idle" and session.cron_hint)
    env.manager._idle_timeout = 0
    await env.manager.close_idle()
    assert session.client is not None


@pytest.mark.anyio
async def test_close_idle_closes_after_stop_with_no_crons(make_env, env_cleanup):
    env, session = await connected(make_env, env_cleanup, cron_turn("CronCreate"))
    await session.send("agende")
    await wait_until(lambda: session.state == "idle" and session.cron_hint)
    await fire_stop(env, {"session_crons": []})
    env.manager._idle_timeout = 0
    await env.manager.close_idle()
    assert session.client is None


@pytest.mark.anyio
async def test_crons_survive_a_restart_while_the_agentd_holds_the_process(make_env, env_cleanup):
    env, session = await connected(make_env, env_cleanup)
    await fire_stop(env, {"session_crons": [CRON]})
    sid = session.session_id

    again = restarted(env, env_cleanup)
    await again.forget_dead_crons({sid})
    restored = again.get(sid)
    assert restored.has_crons
    assert again.summary(sid)["crons"][0]["id"] == CRON["id"]


@pytest.mark.anyio
async def test_restart_forgets_crons_of_a_process_nobody_holds(make_env, env_cleanup):
    env, session = await connected(make_env, env_cleanup)
    await fire_stop(env, {"session_crons": [CRON]})
    sid = session.session_id

    again = restarted(env, env_cleanup)
    await again.forget_dead_crons(set())
    assert session_row(env.db_path, sid)["crons"] is None
    assert again.summary(sid)["crons"] is None
    assert not again.get(sid).has_crons


@pytest.mark.anyio
async def test_restart_keeps_crons_when_the_agentd_was_not_asked(make_env, env_cleanup):
    env, session = await connected(make_env, env_cleanup)
    await fire_stop(env, {"session_crons": [CRON]})
    again = restarted(env, env_cleanup)
    await again.forget_dead_crons(None)
    assert session_row(env.db_path, session.session_id)["crons"] is not None


@pytest.mark.anyio
async def test_closing_the_process_forgets_crons_and_hint(make_env, env_cleanup):
    env, session = await connected(make_env, env_cleanup, cron_turn("CronCreate"))
    await fire_stop(env, {"session_crons": [CRON]})
    await session.send("agende")
    await wait_until(lambda: session.state == "idle" and session.cron_hint)
    sid = session.session_id

    await session.close()

    assert not session.has_crons
    assert session.cron_hint is False
    assert session_row(env.db_path, sid)["crons"] is None
    summary = env.manager.summary(sid)
    assert summary["crons"] is None and summary["cron_hint"] is False
    assert env.recorder.of(sid, "session.updated")[-1]["data"]["crons"] is None


@pytest.mark.anyio
async def test_failed_process_forgets_crons(make_env, env_cleanup):
    env, session = await connected(make_env, env_cleanup)
    await fire_stop(env, {"session_crons": [CRON]})
    await session._fail("o processo caiu")
    assert not session.has_crons
    assert session_row(env.db_path, session.session_id)["crons"] is None


@pytest.mark.anyio
async def test_unreadable_saved_crons_count_as_unknown(make_env, env_cleanup):
    env, session = await connected(make_env, env_cleanup)
    session.save(crons="{nao é json")
    restored = restarted(env, env_cleanup).get(session.session_id)
    assert restored.crons is None
    assert not restored.has_crons


@pytest.mark.anyio
async def test_cron_call_in_history_is_no_hint(history_env):
    saved = Transcript(
        messages=[user_entry("agende"), assistant_entry({
            "type": "tool_use", "id": "toolu_old", "name": "CronCreate",
            "input": {"cron": "7 * * * *", "prompt": "diga oi"}}, "m1")],
        tool_results={"toolu_old": {"content": "Scheduled", "is_error": False}},
    )
    env = history_env(read_transcript=lambda *args: saved)
    session = env.manager.get(env.add_old_session())
    await session.ensure_history(live=True)
    assert not session.cron_hint
    assert not session.has_crons
