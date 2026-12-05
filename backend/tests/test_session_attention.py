"""Signs that need a look while a turn is open: a foreground command running for a long
time (`long_tool`) and a model that went quiet after its tools answered (`stalled_since`)."""

import time

import pytest
from claude_agent_sdk import ToolUseBlock
from test_controls import QUESTIONS
from test_sessions import by_session, env_cleanup, make_env, wait_until  # noqa: F401

from claudio_maestro.agent.fake import (
    PauseStep,
    PermissionStep,
    init_message,
    response_messages,
    status_message,
    task_started_message,
    tool_result_message,
)
from claudio_maestro.sessions import LONG_TOOL_SECONDS, STALLED_SECONDS


def bash(sid, tool_id="toolu_bash", command="pytest backend/tests", **extra):
    return response_messages(
        sid, [ToolUseBlock(id=tool_id, name="Bash", input={"command": command, **extra})],
        stop_reason="tool_use")


async def open_turn(make_env, env_cleanup, steps, *, provider=None, after=None):
    """A session whose first turn stops at a PauseStep after `steps(sid)` (and goes on
    with `after(sid)` once released)."""
    pause = PauseStep()
    script, ids = by_session(lambda sid: [
        init_message(sid), *steps(sid), pause, *(after(sid) if after else [])])
    env = make_env(script=script)
    env_cleanup.append(env.manager)
    session = env.new_session()
    if provider is not None:
        session.record.provider = provider
    ids.append(session.session_id)
    await session.send("vai")
    await wait_until(lambda: pause.reached.is_set() or session.state == "awaiting_decision")
    return env, session, pause


@pytest.mark.anyio
async def test_long_tool_after_ten_minutes(make_env, env_cleanup):
    env, session, pause = await open_turn(make_env, env_cleanup, lambda sid: bash(sid))
    started = time.time()
    assert session.long_tool(now=started + LONG_TOOL_SECONDS - 5) is None
    long_tool = session.long_tool(now=started + LONG_TOOL_SECONDS + 5)
    assert long_tool["label"] == "pytest backend/tests"
    assert abs(long_tool["since"] - started) <= 2
    pause.release.set()


@pytest.mark.anyio
async def test_long_tool_label_is_made_safe(make_env, env_cleanup):
    env, session, pause = await open_turn(
        make_env, env_cleanup, lambda sid: bash(sid, command="\x1b[31m" + "y" * 200))
    long_tool = session.long_tool(now=time.time() + LONG_TOOL_SECONDS + 5)
    assert "\x1b" not in long_tool["label"]
    assert len(long_tool["label"]) == 80
    pause.release.set()


@pytest.mark.anyio
async def test_long_tool_ignores_background_command_and_subagent(make_env, env_cleanup):
    def steps(sid):
        agent = response_messages(sid, [ToolUseBlock(id="toolu_agent", name="Agent", input={
            "description": "Explorar", "prompt": "x"})], stop_reason="tool_use")
        return [*bash(sid, run_in_background=True), *agent,
                task_started_message(sid, "t1", "toolu_agent", is_backgrounded=False)]

    env, session, pause = await open_turn(make_env, env_cleanup, steps)
    assert session.long_tool(now=time.time() + LONG_TOOL_SECONDS + 5) is None
    pause.release.set()


@pytest.mark.anyio
async def test_stalled_after_five_minutes_without_a_message(make_env, env_cleanup):
    env, session, pause = await open_turn(
        make_env, env_cleanup, lambda sid: [*bash(sid), tool_result_message("toolu_bash", "ok")])
    answered = time.time()
    assert session.stalled_since(now=answered + STALLED_SECONDS - 5) is None
    stalled = session.stalled_since(now=answered + STALLED_SECONDS + 5)
    assert stalled is not None and abs(stalled - answered) <= 2
    assert session.long_tool(now=answered + LONG_TOOL_SECONDS + 5) is None
    pause.release.set()


@pytest.mark.anyio
async def test_not_stalled_while_a_tool_still_runs(make_env, env_cleanup):
    env, session, pause = await open_turn(make_env, env_cleanup, lambda sid: bash(sid))
    assert session.stalled_since(now=time.time() + STALLED_SECONDS + 5) is None
    pause.release.set()


@pytest.mark.anyio
async def test_not_stalled_with_a_pending_question(make_env, env_cleanup):
    def steps(sid):
        return [*bash(sid), tool_result_message("toolu_bash", "ok"),
                PermissionStep("AskUserQuestion", QUESTIONS, "toolu_q")]

    env, session, pause = await open_turn(make_env, env_cleanup, steps)
    assert session.state == "awaiting_decision"
    assert session.stalled_since(now=time.time() + STALLED_SECONDS + 5) is None


@pytest.mark.anyio
async def test_not_stalled_with_a_subagent_running(make_env, env_cleanup):
    def steps(sid):
        agent = response_messages(sid, [ToolUseBlock(id="toolu_agent", name="Agent", input={
            "description": "Explorar", "prompt": "x", "run_in_background": True})],
            stop_reason="tool_use")
        return [*agent, task_started_message(sid, "t1", "toolu_agent"),
                tool_result_message("toolu_agent", "launched")]

    env, session, pause = await open_turn(make_env, env_cleanup, steps)
    assert session.subagents_running
    assert session.stalled_since(now=time.time() + STALLED_SECONDS + 5) is None
    pause.release.set()


@pytest.mark.anyio
async def test_not_stalled_for_other_providers(make_env, env_cleanup):
    env, session, pause = await open_turn(
        make_env, env_cleanup, lambda sid: [*bash(sid), tool_result_message("toolu_bash", "ok")],
        provider="codex")
    assert session.stalled_since(now=time.time() + STALLED_SECONDS + 5) is None
    pause.release.set()


@pytest.mark.anyio
async def test_any_message_clears_stalled(make_env, env_cleanup):
    second = PauseStep()
    env, session, pause = await open_turn(
        make_env, env_cleanup,
        lambda sid: [*bash(sid), tool_result_message("toolu_bash", "ok")],
        after=lambda sid: [status_message(sid), second])
    sid = session.session_id
    session._last_message_at -= STALLED_SECONDS + 5
    session.sync_attention()
    assert env.manager.summary(sid)["stalled_since"] is not None
    pause.release.set()
    await wait_until(lambda: second.reached.is_set())
    assert session.stalled_since() is None
    # The clients hear it went away without waiting for the sweep.
    assert env.recorder.of(sid, "session.updated")[-1]["data"]["stalled_since"] is None
    second.release.set()


@pytest.mark.anyio
async def test_summary_and_sync_attention(make_env, env_cleanup):
    env, session, pause = await open_turn(
        make_env, env_cleanup, lambda sid: [*bash(sid), tool_result_message("toolu_bash", "ok")])
    sid = session.session_id
    summary = env.manager.summary(sid)
    assert summary["long_tool"] is None
    assert summary["stalled_since"] is None

    before = len(env.recorder.of(sid, "session.updated"))
    session._last_message_at -= STALLED_SECONDS + 5
    session.sync_attention()
    session.sync_attention()
    updates = env.recorder.of(sid, "session.updated")[before:]
    assert len(updates) == 1
    assert updates[0]["data"]["stalled_since"] is not None
    await env.manager.close_idle()
    assert len(env.recorder.of(sid, "session.updated")) == before + 1
    pause.release.set()
