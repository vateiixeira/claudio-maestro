"""The chat cache must not grow for the lifetime of a session."""

import json
from types import SimpleNamespace

import pytest
from claude_agent_sdk import TextBlock, ToolResultBlock, ToolUseBlock, UserMessage
from history_fakes import user_entry
from test_conversation import assistant, block_start, delta, message_start, result
from test_finishing_sessions import history_env  # noqa: F401
from test_sessions import env_cleanup, make_env  # noqa: F401

from claudio_maestro import conversation, history
from claudio_maestro.conversation import ConversationBuilder, cap_items


def fill(builder, n=50, size=500):
    for i in range(n):
        message = assistant(f"m{i}", TextBlock(f"{i} " + "a" * size))
        message.uuid = f"u{i}"
        builder.handle(message)


def test_live_window_bounds_old_items_and_indexes(monkeypatch):
    monkeypatch.setattr(conversation, "WINDOW_BYTES", 6000)
    b = ConversationBuilder()
    fill(b)
    assert b.truncated
    assert len(json.dumps(b.snapshot())) <= 6000
    assert b.items[-1].id == "m49:0"
    assert b.get("m0:0") is None
    assert set(b._positions) == b._whole_blocks == {item.id for item in b.items}
    b.handle(result())
    assert len(b._next_index) == len(b.items)
    assert b.last_turn_text.startswith("49 ")
    assert b._turn_floor == len(b.items)
    assert len(b._uuid_items) == len(b.items) and not b._evicted_turn


def test_small_items_have_a_count_limit_and_turn_boundaries_survive(monkeypatch):
    monkeypatch.setattr(conversation, "WINDOW_ITEMS", 12)
    b = ConversationBuilder()
    fill(b, size=1)
    b.handle(result())
    b.add_user_message("nova pergunta")
    b.handle(result())
    assert len(b.items) <= 12 and b.truncated
    assert b.last_turn_text is None
    assert b.last_assistant_text() is None
    assert b.final_text() is None


def test_pending_messages_streams_and_pending_tool_still_work(monkeypatch):
    monkeypatch.setattr(conversation, "WINDOW_BYTES", 6000)
    b = ConversationBuilder()
    b.add_user_message("na fila", pending=True, message_id="q")
    b.handle(
        assistant("call", ToolUseBlock(id="t", name="Bash", input={"command": "test"}))
    )
    b.handle(message_start("stream", "parent"))
    b.handle(block_start(0, {"type": "text", "text": "abc"}, "parent"))
    fill(b)
    assert b.truncated
    assert b.get("user-q").pending
    assert b.get("call:0") and b.oldest_foreground_tool()[0] == "test"
    b.handle(delta(0, {"type": "text_delta", "text": "xyz"}, "parent"))
    assert b.get("stream:0").text == "abcxyz"
    events = b.handle(
        UserMessage(content=[ToolResultBlock(tool_use_id="t", content="ok")])
    )
    assert events[0].data["result"]["content"] == "ok"
    assert b.remove_pending_message("q")[0].data["item_id"] == "user-q"


def test_snapshot_stops_before_old_items(monkeypatch):
    b = ConversationBuilder()
    fill(b)
    expected = cap_items(b.snapshot(), 3000)
    seen = []
    original = conversation.asdict

    def count(item):
        seen.append(item.id)
        return original(item)

    monkeypatch.setattr(conversation, "asdict", count)
    assert b.snapshot_window(3000) == expected
    assert len(seen) <= len(expected[0]) + 1


@pytest.mark.anyio
async def test_session_uses_bounded_reader_and_preserves_plan_and_truncation(
    history_env, monkeypatch
):
    calls = []
    ref = "/fake/docs/superpowers/plans/a.md"

    def read(sid, directory, *, limit):
        calls.append(limit)
        return history.Transcript(
            messages=[user_entry("fim")],
            tool_results={},
            truncated=True,
            last_plan_ref=ref,
        )

    monkeypatch.setattr(history, "sdk_read_transcript", read)
    env = history_env(
        history_limit=7, get_session_messages=None, read_tool_results=None
    )
    sid = env.add_old_session()
    session = env.manager.get(sid)
    linked = []
    session._link_plan = lambda sid, path: linked.append(path)
    snap = await env.manager.open(sid)
    assert calls == [7] and linked == [ref]
    assert snap["history_truncated"] and snap["items"][-1]["text"] == "fim"


@pytest.mark.anyio
async def test_history_window_limits_materialized_items_and_marks_snapshot(
    history_env, monkeypatch
):
    monkeypatch.setattr(conversation, "WINDOW_BYTES", 6000)
    env = history_env()
    sid = env.add_old_session()
    env.fake.messages[sid] = [user_entry(f"{i} " + "x" * 500, sid) for i in range(100)]
    snap = await env.manager.open(sid)
    assert snap["history_truncated"]
    assert len(snap["items"]) < 15 and snap["items"][-1]["text"].startswith("99 ")


def test_slim_image_marker_keeps_media_size():
    b = ConversationBuilder()
    marker = {"type": "image", "omitted": True, "media_type": "image/png", "size": 234}
    b.load_history(
        [SimpleNamespace(type="user", uuid="x", message={"content": [marker]})]
    )
    assert b.items[0].images == [
        {"type": "image", "media_type": "image/png", "size": 234}
    ]


def test_resume_pruned_subagent_and_end_it(monkeypatch):
    from test_subagent_times import SID, agent_call, feed

    from claudio_maestro.agent.fake import (
        task_started_message,
        task_updated_message,
        tool_result_message,
    )

    monkeypatch.setattr(conversation, "WINDOW_BYTES", 6000)
    b = ConversationBuilder()
    feed(b, agent_call())
    feed(
        b,
        [
            task_started_message(SID, "task-1", "toolu_agent"),
            tool_result_message(
                "toolu_agent", "ok", tool_use_result={"agentId": "task-1"}
            ),
            task_updated_message(SID, "task-1", "completed"),
            result(),
        ],
    )
    fill(b)
    assert "toolu_agent" not in b._tools and not b.subagents_running
    b.handle(assistant("send", ToolUseBlock("s", "SendMessage", {"to": "task-1"})))
    b.handle(
        tool_result_message("s", "ok", tool_use_result={"resumedAgentId": "task-1"})
    )
    assert b.running_task_ids() == ["task-1"] and b.subagents_running
    b.handle(task_started_message(SID, "task-1", "s"))
    b.handle(result())
    assert b.background_items()[0]["kind"] == "subagent"
    b.handle(task_updated_message(SID, "task-1", "completed"))
    assert not b.subagents_running and not b.running_task_ids()


def test_retract_pruned_response_in_current_turn(monkeypatch):
    from test_model_switch import feed, refusal, removed, response, uuids

    from claudio_maestro.agent.fake import tool_result_message

    monkeypatch.setattr(conversation, "WINDOW_BYTES", 6000)
    b = ConversationBuilder()
    reply = response(
        "original",
        [TextBlock("texto"), ToolUseBlock("t", "Bash", {})],
        output_tokens=40,
    )
    tool_result = tool_result_message("t", "ok")
    feed(b, [*reply, tool_result])
    fill(b)
    assert b.get("original:0") is None
    feed(b, response("new", [TextBlock("ficou")], output_tokens=7))
    events = b.handle(refusal(retracted=[*uuids(reply), tool_result.uuid]))
    assert sorted(removed(events)) == ["original:0", "original:1"]
    assert b.turn_output_tokens == 7
    assert any(e.type == "turn.tokens" and e.data["output_tokens"] == 7 for e in events)
    assert b.get("new:0").text == "ficou"
    b.handle(result())
    assert len(b._uuid_items) <= len(b.items)


def test_lapsed_subagent_recovers_after_eviction(monkeypatch):
    from test_subagent_lapse import age, child_tool_call, feed, running_builder

    monkeypatch.setattr(conversation, "WINDOW_BYTES", 6000)
    b = running_builder()
    b.handle(result())
    age(b)
    b.expire_lost_subagents()
    fill(b)
    assert not b.subagents_running
    feed(b, child_tool_call())
    assert b.running_task_ids() == ["task-1"]


@pytest.mark.anyio
async def test_idle_sweep_preserves_client_of_resumed_evicted_agent(
    make_env, env_cleanup, monkeypatch
):
    from test_controls_review import with_background_agent

    from claudio_maestro.agent.fake import task_updated_message, tool_result_message

    monkeypatch.setattr(conversation, "WINDOW_BYTES", 6000)
    env, session = await with_background_agent(make_env, env_cleanup)
    env.manager._idle_timeout = 0
    b = session.builder
    b.handle(task_updated_message(session.session_id, "task-1", "completed"))
    fill(b)
    assert "toolu_agent" not in b._tools
    b.handle(assistant("send", ToolUseBlock("s", "SendMessage", {"to": "task-1"})))
    b.handle(
        tool_result_message("s", "ok", tool_use_result={"resumedAgentId": "task-1"})
    )
    await env.manager.close_idle()
    assert session.client is not None and not env.factory.clients[0].closed


def test_older_block_of_same_response_does_not_reuse_its_id(monkeypatch):
    monkeypatch.setattr(conversation, "WINDOW_BYTES", 6000)
    b = ConversationBuilder()
    b.handle(assistant("first", TextBlock("a")))
    fill(b)
    assert b.get("first:0") is None
    b.handle(assistant("first", TextBlock("b")))
    assert b.get("first:1").text == "b"


def test_codex_changes_survive_real_eviction(monkeypatch, tmp_path):
    from claudio_maestro.agent.fake import tool_result_message
    from claudio_maestro.codex_edits import CODEX_EDIT

    monkeypatch.setattr(conversation, "WINDOW_BYTES", 6000)
    b = ConversationBuilder()
    changes = {"a.py": {"type": "add", "content": "a\nb\n"}}
    b.handle(assistant("edit", ToolUseBlock("patch", CODEX_EDIT, {"changes": changes})))
    b.handle(tool_result_message("patch", "ok", is_error=False))
    fill(b)
    assert b.get("edit:0") is None
    assert b.codex_edits.counts(tmp_path) == {tmp_path / "a.py": [2, 0]}


@pytest.mark.parametrize("name", ["Read", "Agent"])
def test_retract_only_result_after_eviction(monkeypatch, name):
    from test_model_switch import feed, refusal, response

    from claudio_maestro.agent.fake import task_updated_message, tool_result_message

    monkeypatch.setattr(conversation, "WINDOW_BYTES", 6000)
    b = ConversationBuilder()
    reply = response("call", [ToolUseBlock("t", name, {})], stop_reason="tool_use")
    old = tool_result_message("t", "antes", tool_use_result={"agentId": "task-1"})
    feed(b, [*reply, old])
    if name == "Agent":
        b.handle(task_updated_message("s", "task-1", "completed"))
    fill(b)
    assert b.get("call:0") is None
    events = b.handle(refusal(retracted=[old.uuid]))
    assert any(
        e.type == "item.upsert"
        and e.data["id"] == "call:0"
        and e.data["result"] is None
        for e in events
    )
    b.handle(tool_result_message("t", "depois"))
    assert b.get("call:0").result["content"] == "depois"


def test_final_error_after_retracting_evicted_error(monkeypatch):
    from test_model_switch import notices, refusal

    from claudio_maestro.agent.fake import result_message

    monkeypatch.setattr(conversation, "WINDOW_BYTES", 6000)
    b = ConversationBuilder()
    failed = assistant("error", TextBlock(text="API Error"), error="invalid_request")
    failed.uuid = "err-1"
    b.handle(failed)
    fill(b)
    b.handle(refusal(retracted=["err-1"]))
    b.handle(result_message("s", subtype="error_during_execution", is_error=True))
    assert [level for level, _ in notices(b)] == ["warning", "error"]
