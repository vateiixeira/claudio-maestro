"""Conversion of SDK messages into conversation items and events."""

import json
from datetime import UTC, datetime
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    RateLimitEvent,
    RateLimitInfo,
    ResultMessage,
    ServerToolResultBlock,
    ServerToolUseBlock,
    StreamEvent,
    SystemMessage,
    TextBlock,
    ThinkingBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

from claudio_maestro.agent.fake import remote_user_message, text_turn, tool_turn
from claudio_maestro.conversation import (
    ConversationBuilder,
    Event,
    NoticeItem,
    TextItem,
    ThinkingItem,
    ToolItem,
    UserItem,
    slim_details,
)

SID = "5e1d9c3a-2b4f-4a6e-8c7d-9e0f1a2b3c4d"
MODEL = "claude-haiku-4-5"


# Builders for real SDK message instances -----------------------------------


def stream(event: dict[str, Any], parent: str | None = None) -> StreamEvent:
    return StreamEvent(uuid="u", session_id=SID, event=event, parent_tool_use_id=parent)


def message_start(message_id: str, parent: str | None = None) -> StreamEvent:
    return stream(
        {
            "type": "message_start",
            "message": {"id": message_id, "type": "message", "role": "assistant",
                        "model": MODEL, "content": []},
        },
        parent,
    )


def block_start(index: int, block: dict[str, Any], parent: str | None = None) -> StreamEvent:
    return stream(
        {"type": "content_block_start", "index": index, "content_block": block}, parent
    )


def delta(index: int, payload: dict[str, Any], parent: str | None = None) -> StreamEvent:
    return stream({"type": "content_block_delta", "index": index, "delta": payload}, parent)


def block_stop(index: int, parent: str | None = None) -> StreamEvent:
    return stream({"type": "content_block_stop", "index": index}, parent)


def assistant(
    message_id: str | None, *blocks: Any, parent: str | None = None, error: str | None = None
) -> AssistantMessage:
    return AssistantMessage(
        content=list(blocks),
        model=MODEL,
        parent_tool_use_id=parent,
        message_id=message_id,
        error=error,  # type: ignore[arg-type]
        session_id=SID,
    )


def init() -> SystemMessage:
    return SystemMessage(
        subtype="init",
        data={"type": "system", "subtype": "init", "session_id": SID,
              "model": MODEL, "permissionMode": "default"},
    )


def result(**overrides: Any) -> ResultMessage:
    values: dict[str, Any] = {
        "subtype": "success",
        "duration_ms": 1200,
        "duration_api_ms": 1000,
        "is_error": False,
        "num_turns": 1,
        "session_id": SID,
        "total_cost_usd": 0.0012,
        "usage": {"input_tokens": 10, "output_tokens": 5},
    }
    values.update(overrides)
    return ResultMessage(**values)


def feed(builder: ConversationBuilder, *messages: Any) -> list[Event]:
    events: list[Event] = []
    for message in messages:
        events.extend(builder.handle(message))
    return events


def compact(events: list[Event]) -> list[tuple]:
    """Summarize events so sequences can be compared exactly."""
    out = []
    for event in events:
        data = event.data
        if event.type == "item.upsert":
            out.append((event.type, data["id"], data["type"], data.get("streaming")))
        elif event.type == "item.append":
            out.append((event.type, data["item_id"], data["text"]))
        else:
            out.append((event.type,))
    return out


# Text turn with thinking -------------------------------------------------


def test_text_turn_with_thinking_exact_events_and_items():
    builder = ConversationBuilder()
    user_events = builder.add_user_message("oi")

    events = feed(
        builder,
        init(),
        SystemMessage(subtype="status", data={"subtype": "status"}),
        message_start("msg_1"),
        block_start(0, {"type": "thinking", "thinking": "", "signature": ""}),
        RateLimitEvent(
            rate_limit_info=RateLimitInfo(status="allowed", resets_at=1790000000,
                                          rate_limit_type="five_hour"),
            uuid="r", session_id=SID,
        ),
        SystemMessage(subtype="thinking_tokens", data={}),
        delta(0, {"type": "thinking_delta", "thinking": "Hmm, "}),
        delta(0, {"type": "thinking_delta", "thinking": "saudação."}),
        delta(0, {"type": "signature_delta", "signature": "sig"}),
        assistant("msg_1", ThinkingBlock(thinking="Hmm, saudação.", signature="sig")),
        block_stop(0),
        block_start(1, {"type": "text", "text": ""}),
        delta(1, {"type": "text_delta", "text": "Olá"}),
        delta(1, {"type": "text_delta", "text": "!"}),
        assistant("msg_1", TextBlock(text="Olá!")),
        block_stop(1),
        stream({"type": "message_delta", "delta": {"stop_reason": "end_turn"}}),
        stream({"type": "message_stop"}),
        result(),
    )

    user_id = user_events[0].data["id"]
    assert compact(user_events) == [("item.upsert", user_id, "user", None)]
    assert compact(events) == [
        ("session.init",),
        ("item.upsert", "msg_1:0", "thinking", True),
        ("rate_limit",),
        ("item.append", "msg_1:0", "Hmm, "),
        ("item.append", "msg_1:0", "saudação."),
        ("item.upsert", "msg_1:0", "thinking", False),
        ("item.upsert", "msg_1:1", "text", True),
        ("item.append", "msg_1:1", "Olá"),
        ("item.append", "msg_1:1", "!"),
        ("item.upsert", "msg_1:1", "text", False),
        ("turn.result",),
    ]
    assert builder.items == [
        UserItem(id=user_id, text="oi", images=[]),
        ThinkingItem(id="msg_1:0", text="Hmm, saudação.", streaming=False),
        TextItem(id="msg_1:1", text="Olá!", streaming=False),
    ]
    assert events[0].data == {"session_id": SID, "model": MODEL, "permission_mode": "default", "mcp_servers": []}
    assert builder.init is not None and builder.init.model == MODEL
    assert builder.init.permission_mode == "default"
    turn = events[-1].data
    assert turn == {
        "subtype": "success",
        "is_error": False,
        "duration_ms": 1200,
        "total_cost_usd": 0.0012,
        "usage": {"input_tokens": 10, "output_tokens": 5},
        "errors": None,
        "message_ids": [],
    }
    assert builder.last_result is not None and builder.last_result.subtype == "success"
    assert events[2].data == {"status": "allowed", "resets_at": 1790000000,
                              "rate_limit_type": "five_hour"}


def test_turn_result_carries_the_ids_of_the_messages_the_turn_answered():
    builder = ConversationBuilder()
    # Two messages the agent was given by id, one it was not, and one that did not reach it.
    builder.add_user_message("um", message_id="queued-1")
    builder.note_sent_message("uuid-1")
    builder.add_user_message("dois", message_id="uuid-2")
    builder.note_sent_message("uuid-2")
    builder.add_user_message("sem id")
    builder.add_user_message("nao chegou", message_id="uuid-9")
    builder.note_sent_message("uuid-9")
    builder.forget_sent_message("uuid-9")
    events = feed(builder, init(), result())
    assert events[-1].data["message_ids"] == ["uuid-1", "uuid-2"]
    # The next turn answers only what was sent after it.
    builder.note_sent_message("uuid-3")
    assert feed(builder, result())[-1].data["message_ids"] == ["uuid-3"]
    assert feed(builder, result())[-1].data["message_ids"] == []


def test_ids_of_a_turn_that_ended_with_no_result_do_not_go_to_the_next_turn():
    builder = ConversationBuilder()
    builder.note_sent_message("uuid-lost")
    builder.drop_sent_messages()  # the process failed or was closed with the turn open
    builder.note_sent_message("uuid-2")
    assert feed(builder, init(), result())[-1].data["message_ids"] == ["uuid-2"]


def test_a_recorded_message_that_is_not_sent_can_be_taken_back():
    builder = ConversationBuilder()
    events = builder.add_user_message("oi", message_id="m1")
    item_id = events[0].data["id"]
    assert builder.remove_user_message("m1") == [Event("item.remove", {"item_id": item_id})]
    assert builder.items == []
    assert builder.remove_user_message("m1") == []


def test_accumulated_text_is_visible_while_streaming():
    builder = ConversationBuilder()
    feed(
        builder,
        message_start("msg_1"),
        block_start(0, {"type": "text", "text": ""}),
        delta(0, {"type": "text_delta", "text": "Par"}),
        delta(0, {"type": "text_delta", "text": "cial"}),
    )

    assert builder.get("msg_1:0") == TextItem(id="msg_1:0", text="Parcial", streaming=True)


def test_events_are_json_serializable_snapshots():
    builder = ConversationBuilder()
    events = feed(
        builder,
        message_start("msg_1"),
        block_start(0, {"type": "text", "text": ""}),
        delta(0, {"type": "text_delta", "text": "a"}),
    )

    json.dumps([e.to_dict() for e in events])
    json.dumps(builder.snapshot())
    # The upsert payload is a copy: later appends do not change it.
    assert events[0].data["text"] == ""
    assert events[0].to_dict() == {"type": "item.upsert", "data": events[0].data}


# Tool turn ---------------------------------------------------------------


WRITE_RESULT = {
    "type": "create",
    "filePath": "/p/a.txt",
    "content": "x",
    "structuredPatch": [],
    "originalFile": None,
    "userModified": False,
}


def tool_messages() -> list[Any]:
    return [
        init(),
        message_start("msg_1"),
        block_start(0, {"type": "tool_use", "id": "toolu_1", "name": "Write", "input": {}}),
        delta(0, {"type": "input_json_delta", "partial_json": '{"file_path": "/p/a.txt"'}),
        delta(0, {"type": "input_json_delta", "partial_json": ', "content": "x"}'}),
        assistant("msg_1", ToolUseBlock(id="toolu_1", name="Write",
                                        input={"file_path": "/p/a.txt", "content": "x"})),
        block_stop(0),
        stream({"type": "message_delta", "delta": {"stop_reason": "tool_use"}}),
        stream({"type": "message_stop"}),
        UserMessage(
            content=[ToolResultBlock(tool_use_id="toolu_1", content="File created",
                                     is_error=False)],
            tool_use_result=WRITE_RESULT,
        ),
        message_start("msg_2"),
        block_start(0, {"type": "text", "text": ""}),
        delta(0, {"type": "text_delta", "text": "Pronto."}),
        assistant("msg_2", TextBlock(text="Pronto.")),
        block_stop(0),
        stream({"type": "message_stop"}),
        result(),
    ]


def test_tool_turn_creates_tool_item_with_input_and_result():
    builder = ConversationBuilder()

    events = feed(builder, *tool_messages())

    assert compact(events) == [
        ("session.init",),
        ("item.upsert", "msg_1:0", "tool", True),
        ("item.upsert", "msg_1:0", "tool", False),
        ("item.upsert", "msg_1:0", "tool", False),
        ("item.upsert", "msg_2:0", "text", True),
        ("item.append", "msg_2:0", "Pronto."),
        ("item.upsert", "msg_2:0", "text", False),
        ("turn.result",),
    ]
    assert events[1].data["input"] == {}
    assert events[2].data["input"] == {"file_path": "/p/a.txt", "content": "x"}
    assert events[2].data["result"] is None
    tool = builder.get("msg_1:0")
    assert tool == ToolItem(
        id="msg_1:0",
        tool_use_id="toolu_1",
        name="Write",
        input={"file_path": "/p/a.txt", "content": "x"},
        result={"content": "File created", "is_error": False, "details": slim_details("Write", WRITE_RESULT)},
        streaming=False,
    )
    assert events[3].data["result"]["details"]["filePath"] == "/p/a.txt"


def test_two_responses_in_same_turn_have_distinct_ids():
    builder = ConversationBuilder()

    feed(builder, *tool_messages())

    assert [item.id for item in builder.items] == ["msg_1:0", "msg_2:0"]
    assert [item.type for item in builder.items] == ["tool", "text"]


def test_tool_result_without_matching_tool_becomes_warning():
    builder = ConversationBuilder()

    events = builder.handle(
        UserMessage(content=[ToolResultBlock(tool_use_id="toolu_x", content="?")])
    )

    assert len(events) == 1
    notice = builder.items[0]
    assert isinstance(notice, NoticeItem)
    assert notice.level == "warning"
    assert events[0].type == "item.upsert"
    assert events[0].data["type"] == "notice"


def test_plain_user_echo_is_ignored():
    builder = ConversationBuilder()

    assert builder.handle(UserMessage(content="oi")) == []
    assert builder.handle(UserMessage(content=[TextBlock(text="oi")])) == []
    assert builder.items == []


def test_last_assistant_text_is_what_the_main_agent_said_since_the_last_message_it_got():
    builder = ConversationBuilder()
    assert builder.last_assistant_text() is None

    builder.add_user_message("leia o arquivo")
    assert builder.last_assistant_text() is None  # nothing said since

    for message in text_turn(SID, "Terminei a leitura."):
        builder.handle(message)
    assert builder.last_assistant_text() == "Terminei a leitura."

    builder.add_user_message("e agora?")
    assert builder.last_assistant_text() is None  # an old answer is not the answer to this


def test_codex_image_only_replay_becomes_a_local_user_item():
    builder = ConversationBuilder()
    marker = {"type": "image", "media_type": "image/png", "size": 10}
    builder.handle(UserMessage(
        content="", uuid="from-codex",
        origin={"kind": "codex_replay", "images": [marker]},
    ))
    [item] = builder.snapshot()
    assert item["id"] == "user-from-codex"
    assert item["images"] == [marker]
    assert not item["remote"]


def test_load_messages_stamps_items_with_the_saved_times():
    builder = ConversationBuilder()
    marker = {"type": "image", "media_type": "image/png", "size": 10}
    builder.load_messages([
        (UserMessage(content="oi", uuid="u1", origin={"kind": "codex_replay", "images": [marker]}), 1000),
        (AssistantMessage(content=[TextBlock(text="olá")], model="codex", message_id="a1", uuid="a1"), 1005),
        (AssistantMessage(
            content=[ToolUseBlock(id="t1", name="Bash", input={"command": "ls"})],
            model="codex", message_id="t1", uuid="t1",
        ), None),
        (UserMessage(content=[ToolResultBlock(tool_use_id="t1", content="ok", is_error=False)]), 1010),
    ])

    user, text, tool = builder.snapshot()
    assert (user["id"], user["at"]) == ("user-u1", 1000)
    assert (text["text"], text["at"], text["streaming"]) == ("olá", 1005, False)
    assert tool["result"]["content"] == "ok"
    # What comes after is live again: the clock, not the saved time.
    builder._wall_clock = lambda: 2000.0
    builder.add_user_message("depois")
    assert builder.snapshot()[-1]["at"] == 2000


def test_remote_user_message_becomes_user_item():
    builder = ConversationBuilder()

    events = builder.handle(remote_user_message("oi"))

    assert len(events) == 1
    assert events[0].type == "item.upsert"
    assert events[0].data["type"] == "user"
    assert events[0].data["text"] == "oi"
    assert events[0].data["remote"] is True
    item = builder.items[0]
    assert isinstance(item, UserItem)
    assert item.remote is True


def test_remote_user_message_strips_system_reminder():
    builder = ConversationBuilder()
    text = "<system-reminder>contexto</system-reminder>\nola do celular"

    events = builder.handle(remote_user_message(text))

    assert events[0].data["text"] == "ola do celular"


def test_remote_user_message_with_only_reminder_is_dropped():
    builder = ConversationBuilder()

    assert builder.handle(remote_user_message("<system-reminder>x</system-reminder>")) == []
    assert builder.items == []


def test_remote_user_message_list_keeps_only_text_blocks():
    builder = ConversationBuilder()
    message = UserMessage(
        content=[
            TextBlock(text="veja isto"),
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"}},
        ],
        parent_tool_use_id=None,
        origin={"kind": "human"},
    )

    events = builder.handle(message)

    assert events[0].data["text"] == "veja isto"
    assert events[0].data["images"] == []
    assert events[0].data["remote"] is True


def test_user_item_is_not_remote_by_default():
    builder = ConversationBuilder()

    event = builder.add_user_message("oi")[0]

    assert event.data["remote"] is False


def test_replayed_own_messages_do_not_duplicate():
    # With --replay-user-messages the CLI echoes what the app itself sent (origin=None).
    builder = ConversationBuilder()
    image = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"}}

    assert builder.handle(UserMessage(content="oi", uuid="u1")) == []
    assert builder.handle(UserMessage(content=[{"type": "text", "text": "oi"}, image], uuid="u2")) == []
    assert (
        builder.handle(
            UserMessage(content="<command-name>/compact</command-name>", uuid="u3")
        )
        == []
    )
    assert builder.items == []


def test_subagent_user_message_with_human_origin_is_not_remote():
    builder = ConversationBuilder()
    message = UserMessage(content="oi", parent_tool_use_id="toolu_1", origin={"kind": "human"})

    assert builder.handle(message) == []
    assert builder.items == []


# Without stream ----------------------------------------------------------


def test_assistant_message_without_open_stream_creates_sequential_items():
    builder = ConversationBuilder()

    events = feed(
        builder,
        assistant("msg_9", ThinkingBlock(thinking="pensei", signature="s"),
                  TextBlock(text="resposta")),
        assistant("msg_9", ToolUseBlock(id="toolu_2", name="Bash", input={"command": "ls"})),
    )

    assert compact(events) == [
        ("item.upsert", "msg_9:0", "thinking", False),
        ("item.upsert", "msg_9:1", "text", False),
        ("item.upsert", "msg_9:2", "tool", False),
    ]
    assert builder.get("msg_9:2").input == {"command": "ls"}


def test_tool_result_attaches_to_tool_created_without_stream():
    builder = ConversationBuilder()
    feed(builder, assistant("msg_9", ToolUseBlock(id="toolu_2", name="Bash", input={})))

    builder.handle(
        UserMessage(content=[ToolResultBlock(tool_use_id="toolu_2", content="ok",
                                             is_error=True)])
    )

    assert builder.get("msg_9:0").result == {"content": "ok", "is_error": True,
                                             "details": None}


def test_live_tool_result_images_leave_no_base64_on_the_stream():
    builder = ConversationBuilder()
    feed(builder, assistant("msg_9", ToolUseBlock(id="toolu_img", name="Read", input={})))
    picture = {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                           "data": "QUJD" * 100}}

    events = builder.handle(
        UserMessage(content=[ToolResultBlock(
            tool_use_id="toolu_img",
            content=[{"type": "text", "text": "ok"}, picture, picture],
            is_error=False,
        )])
    )

    assert builder.get("msg_9:0").result["content"] == [
        {"type": "text", "text": "ok"},
        {"type": "image", "omitted": True, "media_type": "image/png", "index": 0, "size": 300},
        {"type": "image", "omitted": True, "media_type": "image/png", "index": 1, "size": 300},
    ]
    assert "QUJD" not in json.dumps([e.data for e in events], default=str)


# Subagents ---------------------------------------------------------------


def test_subagent_messages_keep_parent_tool_use_id():
    builder = ConversationBuilder()
    parent = "toolu_task"

    events = feed(
        builder,
        message_start("msg_1"),
        block_start(0, {"type": "tool_use", "id": parent, "name": "Task", "input": {}}),
        assistant("msg_1", ToolUseBlock(id=parent, name="Task", input={"prompt": "p"})),
        block_stop(0),
        message_start("msg_sub", parent=parent),
        block_start(0, {"type": "text", "text": ""}, parent=parent),
        delta(0, {"type": "text_delta", "text": "sub"}, parent=parent),
        assistant("msg_sub", TextBlock(text="sub"), parent=parent),
        block_stop(0, parent=parent),
        assistant("msg_sub2", ToolUseBlock(id="toolu_s", name="Read", input={}), parent=parent),
    )

    assert builder.get("msg_1:0").parent_tool_use_id is None
    assert builder.get("msg_sub:0").parent_tool_use_id == parent
    assert builder.get("msg_sub2:0").parent_tool_use_id == parent
    assert events[-1].data["parent_tool_use_id"] == parent
    streaming_upsert = next(
        e for e in events if e.type == "item.upsert" and e.data["id"] == "msg_sub:0"
    )
    assert streaming_upsert.data["parent_tool_use_id"] == parent


# Errors ------------------------------------------------------------------


def test_authentication_error_becomes_error_notice():
    builder = ConversationBuilder()

    events = builder.handle(
        assistant("msg_e", TextBlock(text="Invalid API key · Please run /login"),
                  error="authentication_failed")
    )

    assert compact(events) == [("item.upsert", builder.items[0].id, "notice", None)]
    notice = builder.items[0]
    assert notice.level == "error"
    assert notice.text == "Falha de autenticação. Rode `claude` no terminal e faça /login."


def test_result_with_error_emits_notice_and_turn_result():
    builder = ConversationBuilder()

    events = builder.handle(
        result(subtype="error_max_turns", is_error=True, errors=["max turns reached"])
    )

    assert [e.type for e in events] == ["item.upsert", "turn.result"]
    notice = builder.items[0]
    assert notice.level == "error"
    assert "max turns reached" in notice.text
    assert events[1].data["is_error"] is True
    assert events[1].data["errors"] == ["max turns reached"]


def test_result_error_after_assistant_error_does_not_repeat_notice():
    builder = ConversationBuilder()

    feed(
        builder,
        assistant("msg_e", TextBlock(text="x"), error="authentication_failed"),
        result(is_error=True, result="Invalid API key"),
    )

    assert [i.type for i in builder.items] == ["notice"]


def test_interrupted_result_is_info_notice():
    builder = ConversationBuilder()

    builder.handle(
        result(subtype="error_during_execution", is_error=True,
               terminal_reason="aborted_streaming")
    )

    assert builder.items[0].level == "info"
    assert builder.items[0].text == "Interrompido."


def test_rate_limit_rejected_emits_error_notice_with_reset_time():
    builder = ConversationBuilder()
    resets_at = 1790000000

    events = builder.handle(
        RateLimitEvent(
            rate_limit_info=RateLimitInfo(status="rejected", resets_at=resets_at,
                                          rate_limit_type="five_hour"),
            uuid="r", session_id=SID,
        )
    )

    assert [e.type for e in events] == ["rate_limit", "item.upsert"]
    assert events[0].data == {"status": "rejected", "resets_at": resets_at,
                              "rate_limit_type": "five_hour"}
    notice = builder.items[0]
    assert notice.level == "error"
    assert datetime.fromtimestamp(resets_at, UTC).astimezone().strftime("%H:%M") in notice.text


def test_rate_limit_allowed_creates_no_item():
    builder = ConversationBuilder()

    events = builder.handle(
        RateLimitEvent(rate_limit_info=RateLimitInfo(status="allowed_warning"),
                       uuid="r", session_id=SID)
    )

    assert [e.type for e in events] == ["rate_limit"]
    assert builder.items == []


# Closing and unknown ------------------------------------------------------


def test_result_closes_items_left_open():
    builder = ConversationBuilder()
    feed(
        builder,
        message_start("msg_1"),
        block_start(0, {"type": "thinking", "thinking": ""}),
        delta(0, {"type": "thinking_delta", "thinking": "meio"}),
    )

    events = builder.handle(result())

    assert compact(events) == [
        ("item.upsert", "msg_1:0", "thinking", False),
        ("turn.result",),
    ]
    assert builder.get("msg_1:0") == ThinkingItem(id="msg_1:0", text="meio", streaming=False)


def test_unknown_message_is_ignored():
    builder = ConversationBuilder()

    assert builder.handle(object()) == []
    assert builder.handle(SystemMessage(subtype="task_progress", data={})) == []
    assert builder.handle(stream({"type": "ping"})) == []
    assert builder.handle(delta(5, {"type": "text_delta", "text": "órfão"})) == []
    assert builder.items == []


# Server tools ------------------------------------------------------------


def test_server_tool_blocks_become_tool_items():
    builder = ConversationBuilder()

    feed(
        builder,
        message_start("msg_1"),
        block_start(0, {"type": "server_tool_use", "id": "srvtoolu_1",
                        "name": "web_search", "input": {}}),
        assistant("msg_1", ServerToolUseBlock(id="srvtoolu_1", name="web_search",
                                              input={"query": "vue"})),
        block_stop(0),
        block_start(1, {"type": "advisor_tool_result", "tool_use_id": "srvtoolu_1"}),
        assistant("msg_1", ServerToolResultBlock(tool_use_id="srvtoolu_1",
                                                 content={"type": "advisor_result"})),
        block_stop(1),
        block_start(2, {"type": "text", "text": ""}),
        assistant("msg_1", TextBlock(text="achei")),
        block_stop(2),
    )

    assert [i.id for i in builder.items] == ["msg_1:0", "msg_1:2"]
    tool = builder.get("msg_1:0")
    assert tool.name == "web_search"
    assert tool.input == {"query": "vue"}
    assert tool.result == {"content": {"type": "advisor_result"}, "is_error": False,
                           "details": None}


def test_server_tool_result_without_use_becomes_tool_item():
    builder = ConversationBuilder()

    builder.handle(
        assistant("msg_1", ServerToolResultBlock(tool_use_id="srvtoolu_9",
                                                 content={"type": "web_search_tool_result"}))
    )

    tool = builder.items[0]
    assert isinstance(tool, ToolItem)
    assert tool.name == "web_search_tool_result"


# Fake helpers produce what the builder expects ---------------------------


def test_fake_text_turn_converts_to_final_items():
    builder = ConversationBuilder()

    feed(builder, *text_turn(SID, "olá", thinking="pensando"))

    assert [(i.type, i.text, i.streaming) for i in builder.items] == [
        ("thinking", "pensando", False),
        ("text", "olá", False),
    ]


def test_fake_tool_turn_converts_to_tool_and_text():
    builder = ConversationBuilder()
    steps = tool_turn(SID, tool_name="Edit", tool_input={"file_path": "/p/b.py"},
                      tool_use_id="toolu_7", tool_use_result=WRITE_RESULT,
                      final_text="Editado.")

    feed(builder, *steps)

    tool, text = builder.items
    assert tool.type == "tool" and tool.name == "Edit"
    assert tool.input == {"file_path": "/p/b.py"}
    assert tool.result["details"] == slim_details("Write", WRITE_RESULT)
    assert text.text == "Editado."
    assert tool.id.split(":")[0] != text.id.split(":")[0]


def test_add_notice_appends_notice_item():
    builder = ConversationBuilder()

    [event] = builder.add_notice("error", "O agente caiu.")

    [item] = builder.items
    assert isinstance(item, NoticeItem)
    assert (item.level, item.text) == ("error", "O agente caiu.")
    assert event.type == "item.upsert"
    assert event.data["id"] == item.id


# Messages that come from the session terminal ------------------------------


def test_user_message_from_terminal_run_fills_terminal_run():
    from claudio_maestro.termformat import format_run_message

    builder = ConversationBuilder()
    event = builder.add_user_message(format_run_message("ls", "a\r\nb\r\n", 0, 1897, "done"))[0]

    assert event.data["text"] == ""
    assert event.data["terminal_run"] == {
        "command": "ls",
        "output": "a\nb",
        "exit_code": 0,
        "duration_ms": 1897,
        "notes": [],
    }
    assert event.data["terminal_snippets"] == []


def test_ordinary_user_message_has_no_terminal_data():
    item = ConversationBuilder().add_user_message("oi")[0].data
    assert item["terminal_run"] is None
    assert item["terminal_snippets"] == []


def _history_entry(text: Any, uuid: str = "u1") -> Any:
    from types import SimpleNamespace

    return SimpleNamespace(type="user", message={"content": text}, uuid=uuid)


def test_history_user_message_with_snippets():
    builder = ConversationBuilder()
    builder.load_history([_history_entry(
        "<!-- attach: Terminal -->\n> a\n> \n> b\n\n"
        "<!-- attach: Terminal -->\n> c\n\npor quê?"
    )])

    [item] = builder.items
    assert isinstance(item, UserItem)
    assert item.terminal_snippets == ["a\n\nb", "c"]
    assert item.text == "por quê?"
    assert item.terminal_run is None


def test_history_user_message_with_only_snippets_is_kept():
    builder = ConversationBuilder()
    builder.load_history([_history_entry("<!-- attach: Terminal -->\n> a")])

    [item] = builder.items
    assert isinstance(item, UserItem)
    assert item.terminal_snippets == ["a"]
    assert item.text == ""


def test_cli_bang_message_renders_as_terminal_run():
    builder = ConversationBuilder()
    builder.load_history([_history_entry(
        "<bash-input>netbird up</bash-input>"
        "<bash-stdout>Already connected</bash-stdout><bash-stderr></bash-stderr>"
    )])

    [item] = builder.items
    assert isinstance(item, UserItem)
    assert item.terminal_run is not None
    assert item.terminal_run["command"] == "netbird up"
    assert item.terminal_run["output"] == "Already connected"
    assert item.text == ""


def test_history_terminal_run_with_reserved_tags_keeps_card():
    from claudio_maestro.termformat import format_run_message

    output = (
        "<system-reminder>x</system-reminder>\n"
        "<task-notification>y</task-notification>\n"
        "<local-command-stdout>z</local-command-stdout>"
    )
    builder = ConversationBuilder()
    builder.load_history([_history_entry(format_run_message("grep -r x .", output, 0, 9, "done"))])

    [item] = builder.items
    assert isinstance(item, UserItem)
    assert item.terminal_run is not None
    assert "<system-reminder>x</system-reminder>" in item.terminal_run["output"]
    assert "<task-notification>y</task-notification>" in item.terminal_run["output"]
    assert "<local-command-stdout>z</local-command-stdout>" in item.terminal_run["output"]
    assert item.text == ""


def test_history_snippet_with_reserved_tags_keeps_snippet():
    builder = ConversationBuilder()
    builder.load_history([_history_entry(
        "<!-- attach: Terminal -->\n> <system-reminder>x</system-reminder>\n"
        "> <task-notification>y</task-notification>\n\nexplica isso"
    )])

    [item] = builder.items
    assert isinstance(item, UserItem)
    assert item.terminal_snippets == [
        "<system-reminder>x</system-reminder>\n<task-notification>y</task-notification>"
    ]
    assert item.text == "explica isso"
    assert not [i for i in builder.items if not isinstance(i, UserItem)]


def test_user_item_origin_is_none_unless_given_and_is_serialized():
    builder = ConversationBuilder()
    mail = {"kind": "orchestration", "pointer": False, "messages": []}

    builder.add_user_message("da pessoa")
    builder.add_user_message("do correio", origin=mail)

    first, second = builder.snapshot()
    assert first["origin"] is None
    assert second["origin"] == mail


def test_history_origin_comes_from_the_text_of_a_plain_message_only():
    asked: list[str] = []

    def origin_of(text: str):
        asked.append(text)
        return {"kind": "orchestration", "pointer": False, "messages": []}

    builder = ConversationBuilder(origin_of=origin_of)
    builder.load_history([
        _history_entry("um cartão", "u1"),
        _history_entry([{"type": "text", "text": "outro cartão"}], "u2"),
        _history_entry([{"type": "text", "text": "a"}, {"type": "text", "text": "b"}], "u3"),
        _history_entry("<!-- attach: Terminal -->\n> saída\n\nexplica", "u4"),
    ])

    origins = [item["origin"] for item in builder.snapshot()]
    assert [o is not None for o in origins] == [True, True, False, False]
    assert asked == ["um cartão", "outro cartão"]


# The notes block a bot's turn starts with (RB A.3) ---------------------------------------------------


def _notes_message(notes: str, words: str) -> str:
    from claudio_maestro import botnotes

    return botnotes.wrap(notes, words)


def test_history_hides_the_bot_notes_block_and_names_its_kinds():
    from claudio_maestro.bots import texts

    notes = texts.SOUL_UPDATE_HEAD + "\n\n# Ada\n\nNova alma.\n\n" + texts.MEMORY_DIFF_HEAD + "\nAdicionadas:\n<<<\n- x\n>>>"
    builder = ConversationBuilder()
    builder.load_history([_history_entry(_notes_message(notes, "Bom dia"))])

    [item] = builder.items
    assert isinstance(item, UserItem)
    assert item.text == "Bom dia"
    assert item.bot_notes == ["soul", "memory"]


def test_history_notes_block_alone_leaves_no_item_and_other_notes_name_no_kind():
    from claudio_maestro.bots import texts

    builder = ConversationBuilder()
    builder.load_history([
        _history_entry(_notes_message(texts.FIRST_RUN_RULES, "Maestro: você acabou de ser criado."), "u1"),
        _history_entry(_notes_message(texts.FIRST_RUN_RULES, ""), "u2"),
    ])
    [item] = builder.items
    assert item.text == "Maestro: você acabou de ser criado." and item.bot_notes == []


def test_history_keeps_the_origin_lookup_on_the_words_without_the_block():
    asked: list[str] = []

    def lookup(text: str):
        asked.append(text)
        return {"kind": "orchestration"}

    builder = ConversationBuilder(origin_of=lookup)
    builder.load_history([_history_entry(_notes_message("[nota]", "cartão do correio"))])
    assert asked == ["cartão do correio"]
    assert builder.items[0].origin == {"kind": "orchestration"}


def test_a_user_text_that_only_looks_like_a_block_is_left_alone():
    builder = ConversationBuilder()
    text = "<maestro-notas>\nsem fechar"
    builder.load_history([_history_entry(text)])
    assert builder.items[0].text == text and builder.items[0].bot_notes == []


def test_classified_user_text_never_carries_the_block():
    from claudio_maestro.conversation import classify_user_text

    assert classify_user_text(_notes_message("[nota]", "oi"))[0] == "oi"
    assert classify_user_text(_notes_message("[nota]", ""))[0] == ""
