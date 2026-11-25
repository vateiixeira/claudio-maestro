from claude_agent_sdk import (
    AssistantMessage,
    TaskNotificationMessage,
    TaskProgressMessage,
    TaskStartedMessage,
)

from claudio_maestro.agent.codex_messages import CodexMessages
from claudio_maestro.conversation import ConversationBuilder, ToolItem


def test_subagent_activity_becomes_a_tracked_codex_subagent():
    emitted = []
    messages = CodexMessages("session", emitted.append)
    thread_id = "agent-thread-123"

    messages.item({
        "id": "activity-started",
        "type": "SubAgentActivity",
        "kind": "started",
        "agent_thread_id": thread_id,
        "agent_path": "/private/project/.codex/agents/reviewer.toml",
        "model": "gpt-6.2-sol",
        "reasoning_effort": "high",
    }, completed=True)

    assistant = next(message for message in emitted if isinstance(message, AssistantMessage))
    tool = assistant.content[0]
    assert tool.name == "Codex: subagente"
    assert tool.input == {
        "subagent_type": "reviewer",
        "description": "Subagente reviewer",
        "model": "gpt-6.2-sol",
        "reasoning_effort": "high",
    }
    assert not any("/private/project" in repr(message) for message in emitted)
    started = next(message for message in emitted if isinstance(message, TaskStartedMessage))
    assert started.task_id == thread_id
    assert started.tool_use_id == f"codex-subagent-{thread_id}"

    messages.item({
        "id": "activity-interacted",
        "type": "SubAgentActivity",
        "kind": "interacted",
        "agent_thread_id": thread_id,
    }, completed=True)
    assert any(isinstance(message, TaskProgressMessage) for message in emitted)

    messages.item({
        "id": "activity-completed",
        "type": "SubAgentActivity",
        "kind": "completed",
        "agent_thread_id": thread_id,
    }, completed=True)
    completed = next(message for message in emitted if isinstance(message, TaskNotificationMessage))
    assert completed.status == "completed"
    assert completed.tool_use_id == f"codex-subagent-{thread_id}"

    builder = ConversationBuilder()
    for message in emitted:
        builder.handle(message)
    card = next(item for item in builder.items if isinstance(item, ToolItem))
    assert card.name == "Codex: subagente"
    assert card.subagent["status"] == "completed"
    assert builder.subagents_running is False


def test_subagent_completion_without_seen_start_still_creates_a_closed_card():
    emitted = []
    messages = CodexMessages("session", emitted.append)

    messages.item({
        "id": "activity-completed",
        "type": "SubAgentActivity",
        "kind": "completed",
        "agent_thread_id": "agent-thread-456",
    }, completed=True, replay=True)

    assert any(isinstance(message, AssistantMessage) for message in emitted)
    completed = next(message for message in emitted if isinstance(message, TaskNotificationMessage))
    assert completed.status == "completed"


def test_codex_wait_call_is_not_mistaken_for_a_subagent():
    emitted = []
    messages = CodexMessages("session", emitted.append)

    messages.item({
        "id": "wait-1",
        "type": "CollabAgentToolCall",
        "tool": "wait",
        "status": "completed",
        "receiver_thread_ids": [],
        "agents_states": [],
    }, completed=True)

    assert emitted == []

    messages.item({
        "id": "wait-failed",
        "type": "CollabAgentToolCall",
        "tool": "wait",
        "status": "failed",
        "error": "Não foi possível esperar o agente",
    }, completed=True)
    assert any(isinstance(message, AssistantMessage) for message in emitted)
