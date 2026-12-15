"""What a process of a background conversation (a Look around, a tidy-up) is started with: the hook that asks
about every tool, the tools taken away, no MCP and no hooks of the settings. Real conversations on a scripted
fake agent; the options of the client the manager built are inspected, nothing reaches the SDK."""

import asyncio

import pytest

from bots.test_background import make_background
from bots.test_rpc import side_chat
from claudio_maestro.agent.base import AttachInfo
from claudio_maestro.bots import look_policy, tidy_texts
from claudio_maestro.sessions import ProcessAdmissionDenied

pytestmark = pytest.mark.anyio


async def opened(env, session_id: str):
    """The options of the process the conversation opens when it is sent a message."""
    await env.sessions.send(session_id, "olhe")
    await env.sent(session_id)
    return env.clients(session_id)[-1].options


async def test_a_look_starts_with_the_hook_and_without_the_writing_tools(bot_env):
    env = bot_env
    bot = await env.create(name="Ana", identity="Cuida da casa")
    session_id = make_background(env, bot, "look").session_id
    env.sessions.get(session_id).save(permission_mode="bypassPermissions")

    options = await opened(env, session_id)

    assert options.permission_mode == "bypassPermissions"
    assert options.pre_tool_use is not None
    assert set(look_policy.LOOK_DISALLOWED_TOOLS) <= set(options.disallowed_tools)
    assert "EnterPlanMode" in options.disallowed_tools  # the bot's own denial stays
    # The bot's preamble goes to the run.
    assert options.system_prompt_append and "Ana" in options.system_prompt_append
    # A look may keep its tools, its MCP servers and the hooks of the person's settings.
    assert (options.tools, options.strict_mcp, options.disable_setting_hooks) == (None, False, False)
    # The hook is the policy of the look: reads pass, writes get the text.
    assert await options.pre_tool_use("Read", {"file_path": "/x"}) is None
    assert await options.pre_tool_use("Write", {"file_path": "/x"}) == look_policy.tool_decision("Write", {})
    assert "Write" in await options.pre_tool_use("Write", {})
    assert await options.pre_tool_use("Bash", {"command": "git status"}) is None
    assert await options.pre_tool_use("Bash", {"command": "rm -rf /"}) is not None


async def test_a_tidy_starts_with_no_tools_no_mcp_and_no_hooks_of_the_settings(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    session_id = make_background(env, bot, "tidy").session_id
    env.sessions.get(session_id).save(permission_mode="bypassPermissions")

    options = await opened(env, session_id)

    assert options.tools == []
    assert options.strict_mcp is True and options.disable_setting_hooks is True
    assert set(look_policy.LOOK_DISALLOWED_TOOLS) <= set(options.disallowed_tools)
    assert options.system_prompt_append and "Ana" in options.system_prompt_append
    # Anything it still tried is refused with the text of the tidy-up, reads included.
    for tool, tool_input in (("Read", {"file_path": "/x"}), ("Bash", {"command": "ls"}), ("Write", {})):
        assert await options.pre_tool_use(tool, tool_input) == tidy_texts.TIDY_UP_REFUSAL


async def test_any_other_conversation_starts_as_before(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    for session_id in (side_chat(env, bot, "Comum"), env.regular_session()):
        options = await opened(env, session_id)
        assert options.pre_tool_use is None
        assert (options.tools, options.strict_mcp, options.disable_setting_hooks) == (None, False, False)
        assert not set(look_policy.LOOK_DISALLOWED_TOOLS) & set(options.disallowed_tools)


@pytest.mark.parametrize("kind", ["look", "tidy"])
async def test_the_policy_holds_when_the_conversation_is_resumed(bot_env, kind):
    env = bot_env
    bot = await env.create(name="Ana")
    session_id = make_background(env, bot, kind).session_id
    first = await opened(env, session_id)
    assert first.resume is False

    await env.sessions.close_silently(session_id)
    await env.sessions.send(session_id, "de novo")
    async with asyncio.timeout(5):
        while len(env.clients(session_id)) < 2:
            await asyncio.sleep(0.02)
    second = env.clients(session_id)[-1].options

    assert second.resume is True
    assert second.pre_tool_use is not None
    assert set(look_policy.LOOK_DISALLOWED_TOOLS) <= set(second.disallowed_tools)
    assert (second.tools == []) is (kind == "tidy")
    assert second.strict_mcp is (kind == "tidy") and second.disable_setting_hooks is (kind == "tidy")


@pytest.mark.parametrize("kind", ["look", "tidy"])
async def test_the_hook_is_registered_again_when_the_agentd_reattaches(bot_env, kind):
    env = bot_env
    bot = await env.create(name="Ana")
    session_id = make_background(env, bot, kind).session_id
    await opened(env, session_id)

    attach = AttachInfo(agentd_id="c1", from_pos=0, init_response={"commands": []})
    client = env.sessions.get(session_id)._new_client(True, attach)

    # The CLI that survived keeps the hook ids it was given: this backend must answer them.
    assert client.options.pre_tool_use is not None
    assert client.options.attach is attach


async def test_a_change_of_the_bots_options_leaves_the_policy_of_a_background_run(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    look = make_background(env, bot, "look").session_id
    tidy = make_background(env, bot, "tidy").session_id
    # Neither has a process: the options are rewritten in the record and in the database now.
    await env.sessions.apply_project_options(
        bot.project_id, {"permission_mode": "bypassPermissions", "effort": "low"}, bot.id
    )
    assert env.sessions.get(look).record.permission_mode == "bypassPermissions"

    look_options = await opened(env, look)
    tidy_options = await opened(env, tidy)
    assert look_options.pre_tool_use is not None
    assert set(look_policy.LOOK_DISALLOWED_TOOLS) <= set(look_options.disallowed_tools)
    assert tidy_options.tools == [] and tidy_options.strict_mcp and tidy_options.disable_setting_hooks

    # With a process, the change waits for the next one: and that one still carries the policy.
    await env.sessions.apply_project_options(bot.project_id, {"permission_mode": "default"}, bot.id)
    await env.sessions.close_silently(look)
    again = await opened(env, look)
    assert again.permission_mode == "default"
    assert again.pre_tool_use is not None
    assert set(look_policy.LOOK_DISALLOWED_TOOLS) <= set(again.disallowed_tools)


async def test_the_policy_is_the_one_the_manager_was_given(bot_env):
    env = bot_env
    plain = env.regular_session()
    asked = []

    def policy(session_id):
        asked.append(session_id)
        return "look"

    env.sessions.set_session_policy(policy)
    options = await opened(env, plain)
    assert asked and set(asked) == {plain}
    assert options.pre_tool_use is not None
    assert set(look_policy.LOOK_DISALLOWED_TOOLS) <= set(options.disallowed_tools)

    env.sessions.set_session_policy(lambda session_id: "tidy")
    await env.sessions.close_silently(plain)
    await env.sessions.send(plain, "outra")
    await env.sent(plain, 2)
    assert env.clients(plain)[-1].options.tools == []


async def test_the_service_decides_by_the_mark_of_the_conversation(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    look = make_background(env, bot, "look").session_id
    common = side_chat(env, bot, "Comum")
    assert env.service.session_policy(look) == "look"
    assert env.service.session_policy(common) is None
    assert env.service.session_policy("nao-existe") is None
    # Not loaded in memory (after a restart): the mark in the database answers.
    await env.sessions.close_silently(look)
    env.sessions._sessions.pop(look, None)
    assert env.service.session_policy(look) == "look"


async def test_a_policy_that_fails_falls_back_to_the_mark_of_the_record(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    look = make_background(env, bot, "look").session_id
    common = side_chat(env, bot, "Comum")

    def broken(session_id):
        raise RuntimeError("boom")

    env.sessions.set_session_policy(broken)
    assert (await opened(env, look)).pre_tool_use is not None
    assert (await opened(env, common)).pre_tool_use is None


async def test_a_policy_that_says_no_does_not_free_a_marked_conversation(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    look = make_background(env, bot, "look").session_id
    # The record of a run says it is one: a policy that answers None (or is wrong) does not lift that.
    env.sessions.set_session_policy(lambda session_id: None)
    options = await opened(env, look)
    assert options.pre_tool_use is not None
    assert set(look_policy.LOOK_DISALLOWED_TOOLS) <= set(options.disallowed_tools)


@pytest.mark.parametrize("kind", ["look", "tidy"])
async def test_a_background_run_of_another_provider_does_not_start(bot_env, kind):
    env = bot_env
    bot = await env.create(name="Ana")
    session_id = make_background(env, bot, kind).session_id
    session = env.sessions.get(session_id)
    session.save(provider="codex")

    # The other agents ignore the hook, the tools and the denials: nothing may open for them.
    with pytest.raises(ProcessAdmissionDenied) as caught:
        session._new_client(False)
    assert "Claude" in str(caught.value)
    assert env.clients(session_id) == []

    # Sent a message, the session does not start a process either.
    await env.sessions.send(session_id, "olhe")
    await asyncio.sleep(0.2)
    assert env.clients(session_id) == []
