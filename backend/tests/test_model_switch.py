"""The CLI swaps the model by itself (safety filter, unavailability): notice, retraction of the
withdrawn items, the model in use and the way back. Only the scripted fake agent is used."""

import asyncio
import json
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from claude_agent_sdk import AssistantMessage, TextBlock, ToolUseBlock
from history_fakes import assistant_entry, user_entry
from test_conversation import assistant, block_start, delta, stream
from test_finishing_sessions import history_env  # noqa: F401
from test_item_times import entry
from test_sessions import by_session, env_cleanup, make_env, wait_until  # noqa: F401

from claudio_maestro import db
from claudio_maestro import sessions as sessions_module
from claudio_maestro.agent import AgentError
from claudio_maestro.agent.fake import (
    PauseStep,
    bash_task_started_message,
    init_message,
    model_fallback_message,
    model_refusal_fallback_message,
    model_refusal_no_fallback_message,
    model_switch_turn,
    response_messages,
    result_message,
    task_started_message,
    text_turn,
    tool_result_message,
)
from claudio_maestro.api.sessions import SessionOut
from claudio_maestro.conversation import (
    ConversationBuilder,
    format_model_name,
    model_is_choice,
    same_model,
)
from claudio_maestro.history import Transcript, read_transcript_file

SID = "5e1d9c3a-2b4f-4a6e-8c7d-9e0f1a2b3c4d"
OPUS = "claude-opus-5-6"
FALLBACK = "claude-opus-4-8"
SONNET = "claude-sonnet-5-5"
SWITCH_TEXT = (
    "O filtro de segurança do Opus 5.6 barrou esta mensagem (cibersegurança). "
    "A conversa continua no Opus 4.8."
)


def refusal(**kwargs: Any):
    kwargs.setdefault("original_model", OPUS)
    kwargs.setdefault("fallback_model", FALLBACK)
    return model_refusal_fallback_message(SID, **kwargs)


def feed(builder: ConversationBuilder, messages: list[Any]) -> list[Any]:
    return [event for message in messages for event in builder.handle(message)]


def of_type(builder: ConversationBuilder, kind: str) -> list[Any]:
    return [item for item in builder.items if item.type == kind]


def notices(builder: ConversationBuilder) -> list[tuple[str, str]]:
    return [(item.level, item.text) for item in of_type(builder, "notice")]


def removed(events: list[Any]) -> list[str]:
    return [e.data["item_id"] for e in events if e.type == "item.remove"]


def response(message_id: str, blocks: list[Any], **kwargs: Any) -> list[Any]:
    kwargs.setdefault("model", OPUS)
    return response_messages(SID, blocks, message_id=message_id, **kwargs)


def uuids(messages: list[Any]) -> list[str]:
    return [m.uuid for m in messages if isinstance(m, AssistantMessage)]


def started(message_id: str, *, model: str = OPUS, parent: str | None = None):
    return stream(
        {"type": "message_start", "message": {"id": message_id, "model": model, "content": []}},
        parent,
    )


def streaming_text(message_id: str, text: str, **kwargs: Any) -> list[Any]:
    """A response still being written: no AssistantMessage yet."""
    parent = kwargs.get("parent")
    return [
        started(message_id, **kwargs),
        block_start(0, {"type": "text", "text": ""}, parent),
        delta(0, {"type": "text_delta", "text": text}, parent),
    ]


# Names ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("model", "name"),
    [
        ("claude-opus-5-6", "Opus 5.6"),
        ("claude-haiku-4-5-20251001", "Haiku 4.5"),
        ("claude-opus-4-7[1m]", "Opus 4.7 (1M)"),
        ("claude-3-5-sonnet-20241022", "Sonnet 3.5"),
        ("opus", "Opus"),
        ("claude-foo", "claude-foo"),
        ("gpt-5", "gpt-5"),
    ],
)
def test_model_names_read_as_people_say_them(model: str, name: str):
    assert format_model_name(model) == name


def test_same_model_ignores_context_suffix_and_date():
    assert same_model("claude-opus-5-6[1m]", "claude-opus-5-6")
    assert same_model("claude-haiku-4-5-20251001", "claude-haiku-4-5")
    assert not same_model("claude-opus-5-6", "claude-opus-4-8")
    assert not same_model(None, "claude-opus-4-8")


# Notices -------------------------------------------------------------------


def test_refusal_fallback_becomes_a_warning_with_readable_names():
    builder = ConversationBuilder()

    events = builder.handle(refusal())

    assert [e.type for e in events] == ["item.upsert"]
    assert notices(builder) == [("warning", SWITCH_TEXT)]


@pytest.mark.parametrize(
    ("category", "shown"),
    [("cyber", " (cibersegurança)"), ("bio", " (biologia)"),
     ("frontier_llm", " (desenvolvimento de modelos de IA)"), ("brand_new", ""), (None, "")],
)
def test_category_is_translated_or_left_out(category: str | None, shown: str):
    builder = ConversationBuilder()

    builder.handle(refusal(category=category))

    text = notices(builder)[0][1]
    assert text == (
        f"O filtro de segurança do Opus 5.6 barrou esta mensagem{shown}. "
        "A conversa continua no Opus 4.8."
    )
    assert "brand_new" not in text


def test_local_scope_says_only_that_request_changed():
    builder = ConversationBuilder()

    builder.handle(refusal(scope="local"))

    assert notices(builder) == [(
        "warning",
        "O filtro de segurança do Opus 5.6 barrou um pedido de um ajudante ou de uma pergunta "
        "lateral (cibersegurança). Só esse pedido foi para o Opus 4.8; o modelo da conversa não mudou.",
    )]
    assert builder.take_model_switch() is None


def test_refusal_without_fallback_is_an_error():
    builder = ConversationBuilder()

    builder.handle(model_refusal_no_fallback_message(SID, original_model=OPUS, category=None))

    assert notices(builder) == [(
        "error",
        "O filtro de segurança do Opus 5.6 barrou esta mensagem. "
        "Nenhum outro modelo respondeu no lugar.",
    )]
    assert builder.take_model_switch() is None


def test_model_fallback_warns_about_availability():
    builder = ConversationBuilder()

    builder.handle(model_fallback_message(SID, original_model=OPUS, fallback_model=FALLBACK))

    assert notices(builder) == [
        ("warning", "O Opus 5.6 não está disponível agora. O Opus 4.8 responde no lugar.")
    ]
    assert builder.take_model_switch() is None


def test_session_scope_is_taken_once_and_missing_scope_means_session():
    builder = ConversationBuilder()
    message = refusal()
    del message.data["scope"]

    builder.handle(message)

    assert builder.take_model_switch() == (OPUS, FALLBACK)
    assert builder.take_model_switch() is None


def test_the_same_event_twice_is_one_notice():
    builder = ConversationBuilder()
    message = refusal()

    builder.handle(message)
    builder.take_model_switch()
    again = builder.handle(message)

    assert again == []
    assert len(notices(builder)) == 1
    assert builder.take_model_switch() is None


# Retraction ----------------------------------------------------------------


def test_retracted_messages_and_tool_results_leave_the_conversation():
    builder = ConversationBuilder()
    builder.add_user_message("varra a rede", message_id="u1")
    reply = response("m1", [TextBlock(text="Vou varrer."), ToolUseBlock("t1", "Bash", {})],
                     output_tokens=40)
    result = tool_result_message("t1", "porta aberta")
    feed(builder, [*reply, result])

    events = builder.handle(refusal(retracted=[*uuids(reply), result.uuid, "desconhecido"]))

    assert removed(events) == ["m1:0", "m1:1"]
    assert [item.type for item in builder.items] == ["user", "notice"]
    assert builder.get("m1:0") is None
    assert builder.get("user-u1") is not None
    assert builder.turn_output_tokens == 0
    assert any(e.type == "turn.tokens" and e.data == {"output_tokens": 0} for e in events)
    assert builder.oldest_foreground_tool() is None


def test_positions_stay_right_for_the_reply_of_the_other_model():
    builder = ConversationBuilder()
    builder.add_user_message("oi", message_id="u1")
    first = response("m1", [TextBlock(text="recusado")])
    feed(builder, first)
    builder.handle(refusal(retracted=uuids(first)))

    feed(builder, response("m2", [TextBlock(text="resposta nova")], model=FALLBACK))

    assert [item.type for item in builder.items] == ["user", "notice", "text"]
    assert builder.get("m2:0").text == "resposta nova"
    assert builder.last_assistant_text() == "resposta nova"


def test_the_streaming_partial_is_removed_and_later_deltas_are_ignored():
    builder = ConversationBuilder()
    feed(builder, streaming_text("m1", "trecho recusado"))

    events = builder.handle(refusal(retracted=[]))
    later = builder.handle(delta(0, {"type": "text_delta", "text": " e mais"}))

    assert removed(events) == ["m1:0"]
    assert later == []
    assert of_type(builder, "text") == []


def test_a_response_that_ended_in_refusal_is_removed_without_the_uuid_list():
    builder = ConversationBuilder()
    feed(builder, response("m1", [TextBlock(text="trecho")], stop_reason="refusal"))
    message = refusal()
    del message.data["retracted_message_uuids"]

    events = builder.handle(message)

    assert removed(events) == ["m1:0"]


def test_an_earlier_complete_response_is_kept():
    builder = ConversationBuilder()
    feed(builder, response("m0", [TextBlock(text="resposta boa")]))

    events = builder.handle(refusal(retracted=[]))

    assert removed(events) == []
    assert builder.get("m0:0").text == "resposta boa"


def test_the_response_of_the_fallback_model_already_in_progress_is_kept():
    builder = ConversationBuilder()
    feed(builder, streaming_text("m2", "já no outro modelo", model=FALLBACK))

    events = builder.handle(refusal(retracted=[]))

    assert removed(events) == []


def test_a_local_refusal_leaves_the_main_response_alone():
    builder = ConversationBuilder()
    feed(builder, streaming_text("m1", "resposta principal"))

    events = builder.handle(refusal(scope="local", retracted=[]))

    assert removed(events) == []


def test_model_fallback_drops_only_what_would_never_finish():
    builder = ConversationBuilder()
    reply = response("m1", [TextBlock(text="inteiro")])
    feed(builder, reply[:-2])  # no message_delta nor message_stop: still the response in progress
    feed(builder, [block_start(1, {"type": "text", "text": ""})])

    events = builder.handle(
        model_fallback_message(SID, original_model=OPUS, fallback_model=FALLBACK)
    )

    assert removed(events) == ["m1:1"]
    assert builder.get("m1:0").text == "inteiro"


def test_a_retracted_tool_result_alone_leaves_the_tool_waiting():
    builder = ConversationBuilder()
    reply = response("m1", [ToolUseBlock("t1", "Read", {})], stop_reason="tool_use")
    result = tool_result_message("t1", "conteúdo")
    feed(builder, [*reply, result])

    builder.handle(refusal(retracted=[result.uuid]))

    assert builder.get("m1:0").result is None


def test_late_messages_of_a_retracted_response_do_not_come_back():
    builder = ConversationBuilder()
    reply = response("m1", [ToolUseBlock("t1", "Read", {})], stop_reason="tool_use")
    result = tool_result_message("t1", "conteúdo")
    feed(builder, reply)
    builder.handle(refusal(retracted=[*uuids(reply), result.uuid]))

    assert feed(builder, [*[m for m in reply if isinstance(m, AssistantMessage)], result]) == []
    assert [item.type for item in builder.items] == ["notice"]


def test_the_result_of_a_removed_tool_raises_no_warning():
    builder = ConversationBuilder()
    feed(builder, [started("m1"), block_start(0, {"type": "tool_use", "id": "t1", "name": "Read"})])
    builder.handle(refusal(retracted=[]))

    assert builder.handle(tool_result_message("t1", "tarde demais")) == []


@pytest.mark.parametrize(("backgrounded", "still_running"), [(True, ["task-1"]), (False, [])])
def test_a_retracted_subagent_call_takes_its_items_with_it(backgrounded, still_running):
    """One launched in the background is a task the CLI may still be running: it keeps counting."""
    builder = ConversationBuilder()
    reply = response("m1", [ToolUseBlock("t1", "Agent", {"description": "Olhar"})],
                     stop_reason="tool_use")
    inner = response_messages(SID, [TextBlock(text="do subagente")], message_id="s1",
                              parent_tool_use_id="t1")
    feed(builder, [*reply, task_started_message(SID, "task-1", "t1",
                                                is_backgrounded=backgrounded), *inner])

    builder.handle(refusal(retracted=uuids(reply)))

    assert [item.type for item in builder.items] == ["notice"]
    assert builder.running_task_ids() == still_running
    assert builder.subagents_running is bool(still_running)


def test_a_background_command_of_a_retracted_call_still_counts_as_running():
    builder = ConversationBuilder()
    reply = response(
        "m1", [ToolUseBlock("t1", "Bash", {"command": "sleep 9", "run_in_background": True})],
        stop_reason="tool_use",
    )
    feed(builder, [*reply, bash_task_started_message(SID, "task-1", "t1")])

    builder.handle(refusal(retracted=uuids(reply)))

    assert of_type(builder, "tool") == []
    assert builder.subagents_running
    assert builder.running_task_ids() == ["task-1"]


# Error text ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "detail", "expected"),
    [
        ("invalid_request", "API Error: the request was refused.",
         "A requisição foi recusada pela API.\nAPI Error: the request was refused."),
        ("authentication_failed", "Invalid API key · Please run /login",
         "Falha de autenticação. Rode `claude` no terminal e faça /login."),
        ("authentication_failed", "Your organization does not have access.",
         "Falha de autenticação. Rode `claude` no terminal e faça /login.\n"
         "Your organization does not have access."),
        ("server_error", "   ", "A API está com problemas. Tente de novo em instantes."),
    ],
)
def test_the_text_of_an_error_is_shown_with_the_sentence(error: str, detail: str, expected: str):
    builder = ConversationBuilder()

    builder.handle(assistant("m1", TextBlock(text=detail), error=error))

    assert notices(builder) == [("error", expected)]


def test_a_retracted_error_notice_leaves_too():
    builder = ConversationBuilder()
    failed = assistant("m1", TextBlock(text="API Error"), error="invalid_request")
    failed.uuid = "err-1"
    builder.handle(failed)

    builder.handle(refusal(retracted=["err-1"]))

    assert notices(builder) == [("warning", SWITCH_TEXT)]


def test_after_a_retracted_error_the_result_reports_its_own():
    builder = ConversationBuilder()
    failed = assistant("m1", TextBlock(text="API Error"), error="invalid_request")
    failed.uuid = "err-1"
    builder.handle(failed)
    builder.handle(refusal(retracted=["err-1"]))

    builder.handle(result_message(SID, subtype="error_during_execution", is_error=True))

    assert [level for level, _ in notices(builder)] == ["warning", "error"]


@pytest.mark.parametrize(
    ("content", "shown"),
    [
        ("simular troca de modelo", ["notice", "text"]),
        ("simular troca de modelo no subagente", ["tool", "notice", "text", "text"]),
        ("simular recusa sem substituto", ["notice"]),
        ("simular modelo indisponível", ["notice", "text"]),
    ],
)
def test_what_each_scripted_swap_leaves_on_the_screen(content: str, shown: list[str]):
    builder = ConversationBuilder()

    feed(builder, model_switch_turn(SID, content))

    assert sorted(item.type for item in builder.items) == sorted(shown)
    assert "retira" not in json.dumps(builder.snapshot())
    assert all(item.subagent["status"] == "completed" for item in of_type(builder, "tool"))


# Saved conversation --------------------------------------------------------


def camel_switch(uuid: str, parent: str | None, ts: float = 1_005, **fields: Any) -> str:
    fields = {"subtype": "model_refusal_fallback", "originalModel": OPUS, "fallbackModel": FALLBACK,
              "apiRefusalCategory": "cyber", "scope": "session", "retractedMessageUuids": ["gone"],
              **fields}
    return entry("system", uuid, parent, ts, **fields)


def said(uuid: str, parent: str | None, ts: float, text: str, model: str = FALLBACK) -> str:
    return entry("assistant", uuid, parent, ts, message={
        "id": f"msg-{uuid}", "role": "assistant", "model": model,
        "content": [{"type": "text", "text": text}]})


def asked(uuid: str, parent: str | None, ts: float, text: str = "oi") -> str:
    return entry("user", uuid, parent, ts, message={"role": "user", "content": text})


def test_the_transcript_reads_model_switches_of_the_main_chain(tmp_path: Path):
    path = tmp_path / "s.jsonl"
    path.write_text(
        asked("u1", None, 1_000)
        + camel_switch("sw1", "u1")
        + said("a1", "sw1", 1_010, "resposta")
        + camel_switch("side", "u1", isSidechain=True, scope="local")
        + asked("u2", "a1", 1_020)
        + entry("system", "nf", "u2", 1_030, subtype="model_refusal_no_fallback",
                originalModel=OPUS, apiRefusalCategory=None)
    )

    switches = read_transcript_file(path).model_switches

    assert [(s["after"], s["at"], s["data"]["uuid"]) for s in switches] == [
        ("u1", 1_005, "sw1"), ("u2", 1_030, "nf"),
    ]
    assert switches[0]["subtype"] == "model_refusal_fallback"
    assert switches[0]["data"]["original_model"] == OPUS
    assert switches[0]["data"]["fallback_model"] == FALLBACK
    assert switches[0]["data"]["api_refusal_category"] == "cyber"
    assert switches[0]["data"]["retracted_message_uuids"] == ["gone"]


def test_a_switch_of_an_abandoned_branch_is_left_out(tmp_path: Path):
    path = tmp_path / "s.jsonl"
    path.write_text(
        asked("u1", None, 1_000)
        + said("old", "u1", 1_001, "ramo abandonado")
        + camel_switch("sw-old", "old")
        + said("new", "u1", 1_010, "ramo atual")
    )

    assert read_transcript_file(path).model_switches == []


def saved_switch(after: str, uuid: str = "sw1", **data: Any) -> dict[str, Any]:
    return {
        "after": after, "at": 1_005, "subtype": "model_refusal_fallback",
        "data": {"uuid": uuid, "original_model": OPUS, "fallback_model": FALLBACK,
                 "api_refusal_category": "cyber", "scope": "session", **data},
    }


def test_a_reloaded_conversation_shows_the_notice_in_its_place():
    builder = ConversationBuilder()
    entries = [
        user_entry("pergunta", uuid="u1"),
        assistant_entry({"type": "text", "text": "resposta"}, "m1"),
    ]

    builder.load_history(entries, model_switches=[saved_switch("u1")])

    assert [item.type for item in builder.items] == ["user", "notice", "text"]
    assert notices(builder) == [("warning", SWITCH_TEXT)]
    assert builder.items[1].at == 1_005
    assert builder.take_model_switch() is None


def test_replaying_a_switch_already_in_the_history_still_retracts():
    """A restart: the agentd brings again the withdrawn messages and then the event."""
    builder = ConversationBuilder()
    builder.load_history(
        [user_entry("pergunta", uuid="u1")], model_switches=[saved_switch("u1")], live=True
    )
    reply = response("m1", [TextBlock(text="recusado")])
    feed(builder, reply)

    events = builder.handle(refusal(message_uuid="sw1", retracted=uuids(reply)))

    assert removed(events) == ["m1:0"]
    assert len(notices(builder)) == 1
    # Already in the file: what the process is on now is asked to the process.
    assert builder.take_model_switch() is None


def test_a_withdrawn_notice_does_not_come_back_with_a_replay():
    builder = ConversationBuilder()
    builder.load_history(
        [user_entry("pergunta", uuid="u1")], live=True,
        model_switches=[
            saved_switch("u1", "prov"),
            saved_switch("u1", "final", retracted_message_uuids=["prov"]),
        ],
    )

    events = builder.handle(refusal(message_uuid="prov"))

    assert events == []
    assert builder.take_model_switch() is None


# Active sessions ------------------------------------------------------------


async def switched(make_env, env_cleanup, *turns, scope: str = "session", **kwargs):
    """A session on `opus` whose first turn was swapped to the fallback model."""
    script, ids = by_session(
        lambda sid: [
            init_message(sid, OPUS),
            model_refusal_fallback_message(
                sid, original_model=OPUS, fallback_model=FALLBACK, scope=scope
            ),
            *response_messages(sid, [TextBlock(text="pelo outro")], model=FALLBACK),
            result_message(sid),
        ],
        *turns,
    )
    env = make_env(script=script, **kwargs)
    env_cleanup.append(env.manager)
    session = env.new_session()
    ids.append(session.session_id)
    await session.set_options(model="opus")
    await session.send("olá")
    await wait_until(lambda: session.state == "idle")
    return env, session


def options(env, session) -> list[dict[str, Any]]:
    return [e["data"] for e in env.recorder.of(session.session_id, "session.options")]


SWITCH = {"original_model": OPUS, "fallback_model": FALLBACK}


@pytest.mark.anyio
async def test_a_session_switch_is_published_without_touching_the_choice(make_env, env_cleanup):
    env, session = await switched(make_env, env_cleanup)

    assert session.record.model == "opus"
    assert session.options()["model_switch"] == SWITCH
    assert session.options()["model_resolved"] == FALLBACK
    assert options(env, session)[-1]["model_switch"] == SWITCH
    assert session.snapshot()["model_switch"] == SWITCH
    assert SessionOut(**session.summary()).model_switch.fallback_model == FALLBACK


@pytest.mark.anyio
@pytest.mark.parametrize("init_model", [OPUS, FALLBACK])
async def test_the_init_of_the_next_turn_does_not_end_the_switch(
    make_env, env_cleanup, init_model
):
    env, session = await switched(
        make_env, env_cleanup,
        lambda sid: [
            init_message(sid, init_model),
            *response_messages(sid, [TextBlock(text="ainda no outro")], model=FALLBACK),
            result_message(sid),
        ],
    )

    await session.send("e agora?")
    await wait_until(lambda: session.state == "idle" and len(session.builder.items) >= 5)

    assert session.options()["model_switch"] == SWITCH
    assert session.options()["model_resolved"] == FALLBACK


@pytest.mark.anyio
async def test_a_later_turn_answered_by_the_original_model_ends_the_switch(make_env, env_cleanup):
    env, session = await switched(
        make_env, env_cleanup, lambda sid: text_turn(sid, "de volta", model=OPUS)
    )

    await session.send("e agora?")
    await wait_until(lambda: session.options()["model_switch"] is None)

    assert session.options()["model_resolved"] == OPUS


@pytest.mark.anyio
async def test_an_init_naming_a_third_model_ends_the_switch(make_env, env_cleanup):
    env, session = await switched(
        make_env, env_cleanup, lambda sid: text_turn(sid, "outro", model="claude-sonnet-5-5")
    )

    await session.send("e agora?")
    await wait_until(lambda: session.options()["model_switch"] is None)

    assert session.options()["model_resolved"] == "claude-sonnet-5-5"


@pytest.mark.anyio
async def test_a_local_switch_keeps_the_session_model(make_env, env_cleanup):
    env, session = await switched(make_env, env_cleanup, scope="local")

    assert session.options()["model_switch"] is None
    assert session.options()["model_resolved"] == OPUS


@pytest.mark.anyio
async def test_choosing_the_same_model_again_goes_back(make_env, env_cleanup):
    env, session = await switched(make_env, env_cleanup)
    client = env.factory.clients[-1]
    calls = len(client.model_calls)

    assert await session.set_options(model="opus")

    assert client.model_calls[calls:] == ["opus"]
    assert session.record.model == "opus"
    assert session.options()["model_switch"] is None
    assert session.options()["model_resolved"] == OPUS
    assert options(env, session)[-1]["model_switch"] is None
    # With the switch over, the same value is no change again.
    assert not await session.set_options(model="opus")


@pytest.mark.anyio
async def test_choosing_another_model_ends_the_switch(make_env, env_cleanup):
    env, session = await switched(make_env, env_cleanup)

    await session.set_options(model="haiku")

    assert env.factory.clients[-1].model_calls[-1] == "haiku"
    assert session.options()["model_switch"] is None
    assert session.options()["model_resolved"] is None


@pytest.mark.anyio
async def test_a_refused_return_keeps_the_switch(make_env, env_cleanup):
    env, session = await switched(make_env, env_cleanup)
    env.factory.clients[-1].set_model_error = AgentError("não pode", refused=True)

    await session.set_options(model="opus")

    assert session.record.model == "opus"
    assert session.options()["model_switch"] == SWITCH


@pytest.mark.anyio
async def test_closing_the_process_ends_the_switch(make_env, env_cleanup):
    env, session = await switched(make_env, env_cleanup)

    await session.close()

    assert session.options()["model_switch"] is None
    assert options(env, session)[-1]["model_switch"] is None


@pytest.mark.anyio
async def test_a_switch_during_the_turn_removes_the_items_on_the_screen(make_env, env_cleanup):
    gate = PauseStep()
    ids: list[str] = []

    def script(content):
        steps = model_switch_turn(ids[0], "simular troca de modelo")
        assert steps is not None
        at = next(i for i, s in enumerate(steps) if getattr(s, "subtype", None)
                  == "model_refusal_fallback")
        return [*steps[:at], gate, *steps[at:]]

    env = make_env(script=script)
    env_cleanup.append(env.manager)
    session = env.new_session()
    ids.append(session.session_id)
    await session.send("simular troca de modelo")
    await wait_until(lambda: gate.reached.is_set())
    await wait_until(lambda: any(i["type"] == "tool" for i in session.snapshot()["items"]))
    before = {i["id"] for i in session.snapshot()["items"] if i["type"] != "user"}

    gate.release.set()
    await wait_until(lambda: session.state == "idle")

    gone = {e["data"]["item_id"] for e in env.recorder.of(session.session_id, "item.remove")}
    assert gone == before
    assert [i["type"] for i in session.snapshot()["items"]] == ["user", "notice", "text"]
    seqs = [e["seq"] for e in env.recorder.of(session.session_id)]
    assert seqs == sorted(seqs)


def test_the_fake_has_no_switch_turn_for_an_ordinary_message():
    assert model_switch_turn(SID, "oi") is None


@pytest.mark.parametrize(
    ("content", "subtype"),
    [
        ("simular troca de modelo", "model_refusal_fallback"),
        ("simular troca de modelo no subagente", "model_refusal_fallback"),
        ("simular recusa sem substituto", "model_refusal_no_fallback"),
        ("simular modelo indisponível", "model_fallback"),
    ],
)
def test_the_fake_scripts_each_kind_of_switch(content: str, subtype: str):
    steps = model_switch_turn(SID, content)

    assert [s.subtype for s in steps if getattr(s, "subtype", "").startswith("model_")] == [subtype]
    json.dumps([getattr(s, "data", None) for s in steps])


# Saved conversation of a session ---------------------------------------------


def saved_transcript() -> Transcript:
    return Transcript(
        messages=[user_entry("pergunta", uuid="u1"),
                  assistant_entry({"type": "text", "text": "resposta"}, "m1")],
        tool_results={}, model_switches=[saved_switch("u1")],
    )


@pytest.mark.anyio
async def test_an_old_session_reloads_with_the_notice_and_no_switch(history_env):
    env = history_env(read_transcript=lambda *args: saved_transcript())
    session = env.manager.get(env.add_old_session())

    await session.ensure_history()

    kinds = [i["type"] for i in session.snapshot()["items"]]
    assert kinds == ["user", "notice", "text"]
    assert session.options()["model_switch"] is None


# Retraction: only what the CLI listed --------------------------------------


@pytest.mark.parametrize("listed", [["outro-uuid"], []])
def test_a_complete_block_the_event_does_not_list_is_kept(listed: list[str]):
    builder = ConversationBuilder()
    feed(builder, response("m1", [TextBlock(text="fica")], stop_reason="refusal"))

    events = builder.handle(refusal(retracted=listed))

    assert removed(events) == []
    assert builder.get("m1:0").text == "fica"


def test_with_a_list_only_the_half_written_block_of_the_response_goes_too():
    builder = ConversationBuilder()
    reply = response("m1", [TextBlock(text="fica")])
    feed(builder, reply[:-2])  # no message_delta nor message_stop: still being written
    feed(builder, [block_start(1, {"type": "text", "text": ""}),
                   delta(1, {"type": "text_delta", "text": "pela metade"})])

    events = builder.handle(refusal(retracted=[]))

    assert removed(events) == ["m1:1"]
    assert builder.get("m1:0").text == "fica"


def test_the_provisional_notice_of_a_chain_leaves_with_the_final_one():
    builder = ConversationBuilder()
    builder.handle(refusal(message_uuid="prov"))

    builder.handle(refusal(original_model=FALLBACK, fallback_model=SONNET, message_uuid="final",
                           retracted=["prov"]))

    assert [text for _, text in notices(builder)] == [
        "O filtro de segurança do Opus 4.8 barrou esta mensagem (cibersegurança). "
        "A conversa continua no Sonnet 5.5."
    ]


def test_a_reloaded_chain_shows_only_the_final_notice():
    builder = ConversationBuilder()
    switches = [
        saved_switch("u1", "prov"),
        saved_switch("u1", "final", original_model=FALLBACK, fallback_model=SONNET,
                     retracted_message_uuids=["prov"]),
    ]

    builder.load_history([user_entry("pergunta", uuid="u1")], model_switches=switches)

    assert [item.id for item in of_type(builder, "notice")] == ["notice-model-final"]


STEM = "aaaaaaaa-bbbb-cccc-dddd-"  # the 24 characters the derived uuids of a message share


def test_a_reload_matches_retracted_uuids_by_their_first_24_characters():
    builder = ConversationBuilder()
    entries = [
        user_entry("pergunta", uuid="u1"),
        assistant_entry({"type": "text", "text": "recusado"}, "m1"),
    ]
    entries[1].uuid = STEM + "000000000001"

    builder.load_history(entries, model_switches=[
        saved_switch(STEM + "000000000001", retracted_message_uuids=[STEM + "000000000000"])
    ])

    assert [item.type for item in builder.items] == ["user", "notice"]


def test_the_stream_matches_retracted_uuids_exactly():
    builder = ConversationBuilder()
    reply = response("m1", [TextBlock(text="fica")])
    next(m for m in reply if isinstance(m, AssistantMessage)).uuid = STEM + "000000000001"
    feed(builder, reply)

    events = builder.handle(refusal(retracted=[STEM + "000000000000"]))

    assert removed(events) == []


# Orphans of a retracted call -------------------------------------------------


def test_a_retracted_background_agent_does_not_leak_into_the_conversation():
    builder = ConversationBuilder()
    reply = response(
        "m1", [ToolUseBlock("t1", "Agent", {"description": "Olhar", "run_in_background": True})],
        stop_reason="tool_use",
    )
    feed(builder, [*reply, task_started_message(SID, "task-1", "t1", is_backgrounded=True)])
    builder.handle(refusal(retracted=uuids(reply)))

    events = feed(builder, [
        *response("s1", [TextBlock(text="do órfão"), ToolUseBlock("t2", "Agent", {})],
                  parent_tool_use_id="t1", model=FALLBACK),
        tool_result_message("t9", "resultado", parent_tool_use_id="t1"),
        *streaming_text("s2", "neto", parent="t2"),
        *response("s3", [TextBlock(text="neto inteiro")], parent_tool_use_id="t2"),
        *streaming_text("s4", "órfão ainda", parent="t1"),
    ])

    assert events == []
    assert [item.type for item in builder.items] == ["notice"]
    assert builder.running_task_ids() == ["task-1"]
    assert builder.subagents_running


# The saved conversation: the models a session was swapped through -----------


def test_the_transcript_keeps_the_models_of_the_last_swap_of_the_session(tmp_path: Path):
    path = tmp_path / "s.jsonl"
    path.write_text(
        asked("u1", None, 1_000)
        + camel_switch("sw1", "u1")
        + said("a1", "sw1", 1_010, "resposta")
        + camel_switch("side", "a1", isSidechain=True, originalModel="x", fallbackModel="y")
        + camel_switch("local", "a1", scope="local", originalModel="x", fallbackModel="y")
        + entry("system", "nf", "a1", 1_030, subtype="model_refusal_no_fallback",
                originalModel=FALLBACK)
    )

    assert read_transcript_file(path).model_chain == [OPUS, FALLBACK]


def test_the_models_of_the_swap_survive_a_compaction(tmp_path: Path):
    path = tmp_path / "s.jsonl"
    path.write_text(
        asked("u1", None, 1_000)
        + camel_switch("sw1", "u1")
        + said("a1", "sw1", 1_010, "resposta")
        + entry("system", "cb", None, 1_020, subtype="compact_boundary",
                logicalParentUuid="a1")
        + entry("user", "sum", "cb", 1_021, isCompactSummary=True,
                message={"role": "user", "content": "resumo"})
        + said("a2", "sum", 1_030, "depois")
    )

    transcript = read_transcript_file(path)

    assert transcript.model_switches == []
    assert transcript.model_chain == [OPUS, FALLBACK]


@pytest.mark.parametrize(
    ("second", "chain"),
    [
        # The same request refused again: the final event withdraws the provisional one.
        ({"originalModel": OPUS, "fallbackModel": "claude-sonnet-5-5",
          "retractedMessageUuids": ["sw1"]}, [OPUS, FALLBACK, "claude-sonnet-5-5"]),
        # A later swap of the model the session had fallen to.
        ({"originalModel": FALLBACK, "fallbackModel": "claude-sonnet-5-5"},
         [OPUS, FALLBACK, "claude-sonnet-5-5"]),
        # Unrelated to the first one: only the last counts.
        ({"originalModel": "claude-fable-5", "fallbackModel": "claude-sonnet-5-5"},
         ["claude-fable-5", "claude-sonnet-5-5"]),
    ],
)
def test_chained_swaps_keep_the_models_they_went_through(
    tmp_path: Path, second: dict[str, Any], chain: list[str]
):
    path = tmp_path / "s.jsonl"
    path.write_text(
        asked("u1", None, 1_000) + camel_switch("sw1", "u1") + camel_switch("sw2", "sw1", **second)
    )

    assert read_transcript_file(path).model_chain == chain


@pytest.mark.parametrize(
    ("choice", "model", "swapped_from", "expected"),
    [
        (None, FALLBACK, OPUS, False),
        ("default", FALLBACK, OPUS, False),
        (FALLBACK, FALLBACK, OPUS, True),
        ("claude-opus-4-8[1m]", FALLBACK, OPUS, True),
        (OPUS, FALLBACK, OPUS, False),
        ("opus", FALLBACK, OPUS, False),  # the alias asked for the one that refused
        ("opus[1m]", FALLBACK, OPUS, False),
        ("sonnet", FALLBACK, OPUS, False),
        ("opus", FALLBACK, "claude-fable-5", True),
    ],
)
def test_whether_the_model_in_use_is_the_one_the_person_chose(
    choice: str | None, model: str, swapped_from: str, expected: bool
):
    assert model_is_choice(choice, model, swapped_from) is expected


# Chain, live ----------------------------------------------------------------


@pytest.mark.anyio
async def test_a_chain_of_swaps_keeps_the_way_back_and_the_models_between(make_env, env_cleanup):
    script, ids = by_session(
        lambda sid: [
            init_message(sid, OPUS),
            model_refusal_fallback_message(
                sid, original_model=OPUS, fallback_model=FALLBACK, message_uuid="prov"),
            model_refusal_fallback_message(
                sid, original_model=FALLBACK, fallback_model=SONNET, message_uuid="final",
                retracted=["prov"]),
            *response_messages(sid, [TextBlock(text="pelo terceiro")], model=SONNET),
            result_message(sid),
        ],
        lambda sid: [
            init_message(sid, FALLBACK),
            *response_messages(sid, [TextBlock(text="ainda")], model=SONNET),
            result_message(sid),
        ],
    )
    env = make_env(script=script)
    env_cleanup.append(env.manager)
    session = env.new_session()
    ids.append(session.session_id)
    await session.send("olá")
    await wait_until(lambda: session.state == "idle")

    assert session.options()["model_switch"] == {"original_model": OPUS, "fallback_model": SONNET}

    await session.send("e agora?")
    await wait_until(lambda: session.state == "idle" and len(session.builder.items) >= 5)

    assert session.options()["model_switch"] == {"original_model": OPUS, "fallback_model": SONNET}
    assert session.options()["model_resolved"] == SONNET
    assert len([i for i in session.snapshot()["items"] if i["type"] == "notice"]) == 1


# Restart and reattach: the process says which model it is on -----------------


CHILD = SimpleNamespace(id="c1", pid=0, ack=0, init=None, wire="claude")
OLD = "old-1"


def saved_file(path: Path, *extra: str, later: int = 0) -> None:
    """The file of a conversation whose first turn was swapped, plus `later` replies."""
    lines = [asked("u1", None, 1_000), camel_switch("sw1", "u1"),
             said("a1", "sw1", 1_010, "pelo outro")]
    parent = "a1"
    for n in range(later):
        lines.append(said(f"b{n}", parent, 1_020 + n, "mais"))
        parent = f"b{n}"
    path.write_text("".join([*lines, *extra]))


def backend(history_env, path: Path, **kwargs: Any):
    """One run of the backend: a manager over the same database and the same file."""
    return history_env(
        read_transcript=lambda *args: read_transcript_file(path) if path.exists() else None,
        **kwargs,
    )


async def swapped_then(history_env, path: Path, after=None):
    """A first backend where the session was swapped; `after(session)` runs before it stops."""
    env = backend(history_env, path, script=lambda content: [
        init_message(OLD, OPUS),
        model_refusal_fallback_message(
            OLD, original_model=OPUS, fallback_model=FALLBACK, message_uuid="sw1"),
        *response_messages(OLD, [TextBlock(text="pelo outro")], model=FALLBACK),
        result_message(OLD),
    ])
    env.add_old_session(OLD)
    env.fake.messages[OLD] = []
    session = env.manager.get(OLD)
    await session.set_options(model="opus")
    await session.send("oi")
    await wait_until(lambda: session.state == "idle")
    assert session.options()["model_switch"] == SWITCH
    if after is not None:
        await after(session)
    await env.manager.shutdown()
    saved_file(path)
    return env


async def answered(session) -> None:
    await wait_until(lambda: session._model_query is not None and session._model_query.done())


async def restarted(history_env, path: Path, applied: str | None, choice: str | None = None):
    env = backend(history_env, path)
    env.add_old_session(OLD)
    env.factory.applied_model = applied
    session = env.manager.get(OLD)
    if choice is not None:
        await session.set_options(model=choice)
    assert await session.reattach(CHILD)
    return env, session


@pytest.mark.anyio
async def test_a_restart_keeps_a_switch_the_process_is_still_on(history_env, tmp_path):
    path = tmp_path / "s.jsonl"
    await swapped_then(history_env, path)

    env, session = await restarted(history_env, path, FALLBACK)
    await answered(session)

    assert env.factory.clients[-1].applied_model_calls == 1
    assert session.options()["model_switch"] == SWITCH
    assert session.options()["model_resolved"] == FALLBACK
    published = [e["data"] for e in env.events if e["type"] == "session.options"]
    assert published[-1]["model_switch"] == SWITCH


@pytest.mark.anyio
async def test_a_restart_after_a_new_process_on_another_model_shows_no_switch(
    history_env, tmp_path
):
    path = tmp_path / "s.jsonl"

    async def reopen_on_sonnet(session):
        await session.close()
        await session.set_options(model="sonnet")

    await swapped_then(history_env, path, reopen_on_sonnet)

    env, session = await restarted(history_env, path, SONNET)
    await answered(session)

    assert session.options()["model_switch"] is None
    assert session.options()["model_resolved"] == SONNET


@pytest.mark.anyio
async def test_a_restart_right_after_going_back_does_not_bring_the_switch(history_env, tmp_path):
    path = tmp_path / "s.jsonl"

    async def go_back(session):
        await session.set_options(model="opus")
        assert session.options()["model_switch"] is None

    await swapped_then(history_env, path, go_back)

    env, session = await restarted(history_env, path, OPUS)
    await answered(session)

    assert session.options()["model_switch"] is None
    assert session.options()["model_resolved"] == OPUS


@pytest.mark.anyio
@pytest.mark.parametrize("later", [600, 0])
async def test_a_restart_finds_a_swap_far_back_or_before_a_compaction(
    history_env, tmp_path, later: int
):
    path = tmp_path / "s.jsonl"
    saved_file(path, later=later)
    if not later:
        with path.open("a") as file:
            file.write(entry("system", "cb", None, 1_020, subtype="compact_boundary",
                             logicalParentUuid="a1"))
            file.write(entry("user", "sum", "cb", 1_021, isCompactSummary=True,
                             message={"role": "user", "content": "resumo"}))

    env, session = await restarted(history_env, path, FALLBACK)
    await answered(session)

    assert all(i.get("id") != "notice-model-sw1" for i in session.snapshot()["items"])
    assert session.options()["model_switch"] == SWITCH


@pytest.mark.anyio
@pytest.mark.parametrize("choice", [FALLBACK, FALLBACK + "[1m]"])
async def test_no_switch_when_the_person_chose_the_model_in_use(history_env, tmp_path, choice):
    path = tmp_path / "s.jsonl"
    saved_file(path)

    env, session = await restarted(history_env, path, FALLBACK, choice=choice)
    await answered(session)

    assert session.options()["model_switch"] is None
    assert session.options()["model_resolved"] == FALLBACK


@pytest.mark.anyio
async def test_a_restart_restores_a_chain_with_the_models_between(history_env, tmp_path):
    path = tmp_path / "s.jsonl"
    saved_file(path, camel_switch(
        "final", "a1", originalModel=FALLBACK, fallbackModel=SONNET,
        retractedMessageUuids=["sw1"],
    ))

    env, session = await restarted(history_env, path, SONNET, choice="opus")
    await answered(session)
    chain = {"original_model": OPUS, "fallback_model": SONNET}

    assert session.options()["model_switch"] == chain
    assert [i["id"] for i in session.snapshot()["items"] if i["type"] == "notice"] == [
        "notice-model-final"
    ]

    env.factory.clients[-1].push([init_message(OLD, FALLBACK), result_message(OLD)])
    await wait_until(lambda: session.builder.init is not None and session.state == "idle")

    assert session.options()["model_switch"] == chain
    assert session.options()["model_resolved"] == SONNET


@pytest.mark.anyio
async def test_after_a_restart_a_turn_by_the_original_model_ends_the_switch(history_env, tmp_path):
    path = tmp_path / "s.jsonl"
    saved_file(path)
    env, session = await restarted(history_env, path, FALLBACK)
    await answered(session)

    env.factory.clients[-1].push(text_turn(OLD, "de volta", model=OPUS))
    await wait_until(lambda: session.options()["model_switch"] is None)

    assert session.options()["model_resolved"] == OPUS


@pytest.mark.anyio
async def test_restored_in_the_middle_of_a_turn_that_turn_does_not_end_it(history_env, tmp_path):
    path = tmp_path / "s.jsonl"
    saved_file(path)
    env = backend(history_env, path)
    env.add_old_session(OLD)
    with closing(db.connect(env.db_path)) as conn:
        conn.execute("UPDATE sessions SET turn_open = 1 WHERE session_id = ?", (OLD,))
        conn.commit()
    env.factory.applied_model = FALLBACK
    session = env.manager.get(OLD)
    assert await session.reattach(CHILD)
    await answered(session)

    # The withdrawn part of the open turn, delivered again by the agentd.
    env.factory.clients[-1].push([*response("velho", [TextBlock(text="antes")]),
                                  result_message(OLD)])
    await wait_until(lambda: session.state == "idle")

    assert session.options()["model_switch"] == SWITCH


@pytest.mark.anyio
async def test_closing_after_a_restart_ends_the_restored_switch(history_env, tmp_path):
    path = tmp_path / "s.jsonl"
    saved_file(path)
    env, session = await restarted(history_env, path, FALLBACK)
    await answered(session)

    await session.close()

    assert session.options()["model_switch"] is None


@pytest.mark.anyio
async def test_a_replayed_event_of_the_file_does_not_beat_the_process(history_env, tmp_path):
    path = tmp_path / "s.jsonl"
    saved_file(path)
    env, session = await restarted(history_env, path, OPUS)
    await answered(session)

    env.factory.clients[-1].push([model_refusal_fallback_message(
        OLD, original_model=OPUS, fallback_model=FALLBACK, message_uuid="sw1")])
    env.factory.clients[-1].push([init_message(OLD, OPUS), result_message(OLD)])
    await wait_until(lambda: session.builder.init is not None and session.state == "idle")

    assert session.options()["model_switch"] is None


@pytest.mark.anyio
@pytest.mark.parametrize("failure", [AgentError("sem resposta"), RuntimeError("quebrou"), None])
async def test_a_question_without_an_answer_leaves_the_reattach_as_it_was(
    history_env, tmp_path, failure
):
    """A failure, or a CLI too old to say which model is applied."""
    path = tmp_path / "s.jsonl"
    saved_file(path)
    env = backend(history_env, path)
    env.add_old_session(OLD)
    env.factory.applied_model_error = failure
    session = env.manager.get(OLD)

    assert await session.reattach(CHILD)
    await answered(session)

    assert session.state == "idle"
    assert session.options()["model_switch"] is None
    assert session.options()["model_resolved"] is None


@pytest.mark.anyio
async def test_the_reattach_does_not_wait_for_the_answer(history_env, tmp_path):
    path = tmp_path / "s.jsonl"
    saved_file(path)
    env = backend(history_env, path)
    env.add_old_session(OLD)
    env.factory.applied_model = FALLBACK
    env.factory.applied_model_pause = pause = PauseStep()
    session = env.manager.get(OLD)

    assert await asyncio.wait_for(session.reattach(CHILD), 2)
    await wait_until(pause.reached.is_set)
    assert session.options()["model_switch"] is None

    pause.release.set()
    await answered(session)

    assert session.options()["model_switch"] == SWITCH


@pytest.mark.anyio
async def test_an_answer_past_the_deadline_is_ignored(history_env, tmp_path, monkeypatch):
    monkeypatch.setattr(sessions_module, "APPLIED_MODEL_LIMIT", 0.05)
    path = tmp_path / "s.jsonl"
    saved_file(path)
    env = backend(history_env, path)
    env.add_old_session(OLD)
    env.factory.applied_model = FALLBACK
    env.factory.applied_model_pause = pause = PauseStep()
    session = env.manager.get(OLD)

    assert await session.reattach(CHILD)
    await answered(session)
    pause.release.set()
    await wait_until(lambda: not session._context_calls)

    assert session.options()["model_switch"] is None
    assert session.options()["model_resolved"] is None


@pytest.mark.anyio
async def test_what_the_person_chooses_meanwhile_wins(history_env, tmp_path):
    path = tmp_path / "s.jsonl"
    saved_file(path)
    env = backend(history_env, path)
    env.add_old_session(OLD)
    env.factory.applied_model = FALLBACK
    env.factory.applied_model_pause = pause = PauseStep()
    session = env.manager.get(OLD)
    assert await session.reattach(CHILD)
    await wait_until(pause.reached.is_set)

    await session.set_options(model="haiku")
    pause.release.set()
    await answered(session)

    assert env.factory.clients[-1].model_calls == ["haiku"]
    assert session.options()["model_switch"] is None
    assert session.options()["model_resolved"] is None


@pytest.mark.anyio
async def test_a_swap_that_happens_meanwhile_wins(history_env, tmp_path):
    path = tmp_path / "s.jsonl"
    saved_file(path)
    env = backend(history_env, path)
    env.add_old_session(OLD)
    env.factory.applied_model = OPUS
    env.factory.applied_model_pause = pause = PauseStep()
    session = env.manager.get(OLD)
    assert await session.reattach(CHILD)
    await wait_until(pause.reached.is_set)

    env.factory.clients[-1].push([model_refusal_fallback_message(
        OLD, original_model=OPUS, fallback_model=SONNET, message_uuid="novo")])
    await wait_until(lambda: session.options()["model_switch"] is not None)
    pause.release.set()
    await answered(session)

    assert session.options()["model_switch"] == {"original_model": OPUS, "fallback_model": SONNET}
    assert session.options()["model_resolved"] == SONNET
