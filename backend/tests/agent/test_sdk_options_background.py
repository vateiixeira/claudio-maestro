"""What `build_sdk_options` does with the options that hold a background run (a Look around, a tidy-up):
the `PreToolUse` hook, the base set of tools, strict MCP and the hooks of the settings. The options object is
inspected; the hook callback is called directly. The SDK is never started."""

import json
import logging
from pathlib import Path
from typing import Any

import pytest
from claude_agent_sdk import PermissionResultAllow

from claudio_maestro.agent.base import AgentOptions, AttachInfo
from claudio_maestro.agent.sdk_client import build_sdk_options

SESSION_ID = "8f2c1a4e-3b7d-4e61-9a0f-5c2d8e7b1a93"
CONTEXT = {"signal": None}

pytestmark = pytest.mark.anyio


async def allow_all(name, tool_input, context):
    return PermissionResultAllow()


def make_options(tmp_path: Path, **overrides: Any) -> AgentOptions:
    values: dict[str, Any] = {
        "cwd": tmp_path, "session_id": SESSION_ID, "resume": False, "can_use_tool": allow_all,
    }
    values.update(overrides)
    return AgentOptions(**values)


def decision(answer: dict[str, Any]) -> tuple[str, str | None]:
    output = answer["hookSpecificOutput"]
    assert output["hookEventName"] == "PreToolUse"
    return output["permissionDecision"], output.get("permissionDecisionReason")


async def test_pre_tool_use_denies_with_the_reason(tmp_path):
    seen = []

    async def pre_tool_use(tool, tool_input):
        seen.append((tool, tool_input))
        return None if tool == "Read" else f"não: {tool}"

    sdk = build_sdk_options(make_options(tmp_path, pre_tool_use=pre_tool_use))
    assert list(sdk.hooks) == ["PreToolUse"]
    [matcher] = sdk.hooks["PreToolUse"]
    [callback] = matcher.hooks

    data = {"hook_event_name": "PreToolUse", "tool_name": "Write", "tool_input": {}}
    assert decision(await callback(data, "t1", CONTEXT)) == ("deny", "não: Write")
    data = {"hook_event_name": "PreToolUse", "tool_name": "Read", "tool_input": {"file_path": "/x"}}
    assert decision(await callback(data, "t2", CONTEXT)) == ("allow", None)
    assert seen == [("Write", {}), ("Read", {"file_path": "/x"})]


async def test_pre_tool_use_that_fails_denies(tmp_path, caplog):
    async def pre_tool_use(tool, tool_input):
        raise RuntimeError("boom")

    sdk = build_sdk_options(make_options(tmp_path, pre_tool_use=pre_tool_use))
    [callback] = sdk.hooks["PreToolUse"][0].hooks
    data = {"hook_event_name": "PreToolUse", "tool_name": "Read", "tool_input": {}}
    with caplog.at_level(logging.ERROR):
        verdict, reason = decision(await callback(data, None, CONTEXT))
    assert verdict == "deny" and reason
    assert "boom" in caplog.text


async def test_pre_tool_use_reads_a_data_without_input(tmp_path):
    seen = []

    async def pre_tool_use(tool, tool_input):
        seen.append((tool, tool_input))

    sdk = build_sdk_options(make_options(tmp_path, pre_tool_use=pre_tool_use))
    [callback] = sdk.hooks["PreToolUse"][0].hooks
    assert decision(await callback({"tool_name": "Read"}, None, CONTEXT))[0] == "allow"
    assert decision(await callback({"tool_name": "Read", "tool_input": "x"}, None, CONTEXT))[0] == "allow"
    assert seen == [("Read", {}), ("Read", {})]


async def test_the_stop_hook_stays_beside_pre_tool_use(tmp_path):
    async def on_stop(data):
        return None

    async def pre_tool_use(tool, tool_input):
        return None

    sdk = build_sdk_options(make_options(tmp_path, on_stop=on_stop, pre_tool_use=pre_tool_use))
    # The CLI keeps the id of each callback by its order: Stop first, as it always was.
    assert list(sdk.hooks) == ["Stop", "PreToolUse"]
    assert len(sdk.hooks["Stop"][0].hooks) == 1


async def test_the_hooks_are_registered_again_when_reattaching(tmp_path):
    async def on_stop(data):
        return None

    async def pre_tool_use(tool, tool_input):
        return None

    attach = AttachInfo(agentd_id="c1", from_pos=0, init_response={"commands": []})
    sdk = build_sdk_options(
        make_options(tmp_path, on_stop=on_stop, pre_tool_use=pre_tool_use, attach=attach)
    )
    assert list(sdk.hooks) == ["Stop", "PreToolUse"]


def test_no_pre_tool_use_without_the_option(tmp_path):
    sdk = build_sdk_options(make_options(tmp_path))
    assert not sdk.hooks
    assert sdk.tools is None
    assert sdk.strict_mcp_config is False
    assert sdk.settings is None


def test_an_empty_tools_list_means_no_tools(tmp_path):
    sdk = build_sdk_options(make_options(tmp_path, tools=[]))
    # The SDK turns `[]` into `--tools ""`: the process starts with no tool at all.
    assert sdk.tools == []
    sdk = build_sdk_options(make_options(tmp_path, tools=["Read"]))
    assert sdk.tools == ["Read"]


def test_strict_mcp_ignores_the_servers_of_the_settings(tmp_path):
    sdk = build_sdk_options(make_options(tmp_path, strict_mcp=True))
    assert sdk.strict_mcp_config is True
    assert not sdk.mcp_servers


def test_the_hooks_of_the_settings_are_turned_off(tmp_path):
    sdk = build_sdk_options(make_options(tmp_path, disable_setting_hooks=True))
    assert json.loads(sdk.settings) == {"disableAllHooks": True}


def test_turning_the_hooks_off_keeps_the_other_settings(tmp_path):
    settings = json.dumps({"permissions": {"deny": ["Bash"]}})
    sdk = build_sdk_options(make_options(tmp_path, settings=settings, disable_setting_hooks=True))
    assert json.loads(sdk.settings) == {"permissions": {"deny": ["Bash"]}, "disableAllHooks": True}


def test_turning_the_hooks_off_needs_inline_settings(tmp_path):
    with pytest.raises(ValueError):
        build_sdk_options(make_options(tmp_path, settings="/tmp/x.json", disable_setting_hooks=True))


async def test_the_pre_tool_use_hook_blocks_the_call_when_it_fails(tmp_path):
    async def pre_tool_use(tool, tool_input):
        return None

    sdk = build_sdk_options(make_options(tmp_path, pre_tool_use=pre_tool_use))
    # Without it the CLI reads a timeout or a lost callback as "no decision", and in `bypassPermissions`
    # the call would run without the check.
    [matcher] = sdk.hooks["PreToolUse"]
    assert matcher.on_failure == "block"


async def test_the_stop_hook_keeps_the_default_on_failure(tmp_path):
    async def on_stop(data):
        return None

    sdk = build_sdk_options(make_options(tmp_path, on_stop=on_stop))
    assert sdk.hooks["Stop"][0].on_failure is None


def test_turning_the_hooks_off_survives_the_authentication_overlay(monkeypatch, tmp_path):
    from claudio_maestro import claudeprofile

    folder = tmp_path / "api"
    folder.mkdir()
    (folder / "settings.json").write_text(json.dumps({"env": {"ANTHROPIC_API_KEY": "fake-selected-key"}}))
    monkeypatch.setattr(claudeprofile, "active_auth_folder", lambda: folder)

    sdk = build_sdk_options(make_options(tmp_path, disable_setting_hooks=True))

    settings = json.loads(sdk.settings)
    assert settings["disableAllHooks"] is True
    assert str(folder) in settings["apiKeyHelper"]  # the overlay is there too
