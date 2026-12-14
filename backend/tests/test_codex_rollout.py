"""Reading a Codex conversation from its rollout file."""

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest
from claude_agent_sdk import (
    AssistantMessage,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

from claudio_maestro.agent.codex_rollout import (
    codex_home,
    convert_item,
    find_rollout,
    messages_of,
    read_codex_history,
    read_rollout,
    shell_join,
)

if sys.version_info >= (3, 14):
    from compression import zstd
else:
    from backports import zstd

THREAD = "01a22080-31a2-7f60-839c-d6a1f4805c93"
TURN = "turn-1"


def completed(item: dict[str, Any], turn: str = TURN, ms: int = 1_795_841_603_000) -> dict[str, Any]:
    return {
        "timestamp": "2026-11-28T00:00:00Z", "type": "event_msg",
        "payload": {"type": "item_completed", "thread_id": THREAD, "turn_id": turn, "item": item,
                    "started_at_ms": ms - 500, "completed_at_ms": ms},
    }


def started(turn: str) -> dict[str, Any]:
    return {"type": "event_msg", "payload": {"type": "task_started", "turn_id": turn}}


def user(text: str, item_id: str = "u1", **extra: Any) -> dict[str, Any]:
    return {"type": "UserMessage", "id": item_id, "client_id": "c-" + item_id,
            "content": [{"type": "text", "text": text, "text_elements": []}], **extra}


def agent(text: str, item_id: str = "a1") -> dict[str, Any]:
    return {"type": "AgentMessage", "id": item_id, "phase": "final_answer",
            "content": [{"type": "Text", "text": text}]}


def session_meta(cwd: str | None, thread: str = THREAD) -> dict[str, Any]:
    payload: dict[str, Any] = {"id": thread, "session_id": thread}
    if cwd is not None:
        payload["cwd"] = cwd
    return {"type": "session_meta", "payload": payload}


def write_rollout(
    home: Path, events: list[Any], thread: str = THREAD, day: str = "2026/11/28",
    cwd: str | None = None,
) -> Path:
    """A rollout file; with `cwd`, its first line is the `session_meta` of that folder."""
    if cwd is not None:
        events = [session_meta(cwd, thread), *events]
    folder = home / "sessions" / day
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"rollout-2026-11-28T01-53-21-{thread}.jsonl"
    path.write_text("".join(
        (event if isinstance(event, str) else json.dumps(event)) + "\n" for event in events
    ))
    return path


# Conversion ------------------------------------------------------------------


def test_user_message_keeps_the_client_id_and_turns_images_into_v2_blocks():
    item = convert_item(user("oi", content=None) | {"content": [
        {"type": "text", "text": "olhe", "text_elements": []},
        {"type": "image", "image_url": "data:image/png;base64,AAAA"},
        {"type": "local_image", "path": "/tmp/a.png"},
    ]})

    assert item == {
        "id": "u1", "type": "userMessage", "clientId": "c-u1",
        "content": [
            {"type": "text", "text": "olhe", "text_elements": []},
            {"type": "image", "url": "data:image/png;base64,AAAA", "detail": None},
            {"type": "localImage", "path": "/tmp/a.png"},
        ],
    }


def test_agent_message_joins_its_text_blocks_and_keeps_the_phase():
    raw = agent("um")
    raw["content"].append({"type": "Text", "text": " dois"})

    assert convert_item(raw) == {"id": "a1", "type": "agentMessage", "text": "um dois", "phase": "final_answer"}


def test_reasoning_without_text_shows_nothing():
    empty = {"type": "Reasoning", "id": "r0", "summary_text": [], "raw_content": []}
    full = {"type": "Reasoning", "id": "r1", "summary_text": ["**Plano**"], "raw_content": []}

    assert convert_item(empty) is None
    assert convert_item(full) == {"id": "r1", "type": "reasoning", "summary": ["**Plano**"], "content": []}


def test_command_becomes_a_shell_line_with_a_plain_cwd_and_milliseconds():
    item = convert_item({
        "type": "CommandExecution", "id": "exec-1", "process_id": "7",
        "command": ["/bin/bash", "-lc", "ls -la"], "cwd": "file:///home/vi/dev/app%20x",
        "source": "unified_exec_startup", "status": "completed", "aggregated_output": "",
        "exit_code": 0, "duration": {"secs": 2, "nanos": 14_000_000},
    })

    assert item == {
        "id": "exec-1", "type": "commandExecution", "command": "/bin/bash -lc 'ls -la'",
        "cwd": "/home/vi/dev/app x", "processId": "7", "source": "unifiedExecStartup",
        "status": "completed", "aggregatedOutput": None, "exitCode": 0, "durationMs": 2014,
    }


def test_file_changes_become_a_list_sorted_by_path():
    item = convert_item({"type": "FileChange", "id": "fc", "status": "completed", "changes": {
        "/b.txt": {"type": "update", "unified_diff": "@@ -1 +1 @@", "move_path": None},
        "/a.txt": {"type": "add", "content": "novo"},
        "/c.txt": {"type": "delete", "content": "velho"},
    }})

    assert item is not None
    assert item["status"] == "completed"
    assert item["changes"] == [
        {"path": "/a.txt", "kind": {"type": "add"}, "diff": "novo"},
        {"path": "/b.txt", "kind": {"type": "update", "move_path": None}, "diff": "@@ -1 +1 @@"},
        {"path": "/c.txt", "kind": {"type": "delete"}, "diff": "velho"},
    ]


def test_tool_items_use_the_app_server_names():
    mcp = convert_item({
        "type": "McpToolCall", "id": "m", "server": "docs", "tool": "search", "arguments": {"q": 1},
        "status": "completed", "result": {"content": []}, "duration": {"secs": 0, "nanos": 5_000_000},
    })
    dynamic = convert_item({
        "type": "DynamicToolCall", "id": "d", "namespace": "ns", "tool": "send", "arguments": {},
        "status": "failed", "success": False, "content_items": [{"type": "inputText", "text": "x"}],
    })
    collab = convert_item({
        "type": "CollabAgentToolCall", "id": "c", "tool": "wait", "status": "completed",
        "sender_thread_id": "t0", "receiver_thread_ids": [], "agents_states": {},
    })

    assert mcp is not None and (mcp["type"], mcp["server"], mcp["durationMs"]) == ("mcpToolCall", "docs", 5)
    assert dynamic is not None and (dynamic["type"], dynamic["contentItems"], dynamic["success"]) == (
        "dynamicToolCall", [{"type": "inputText", "text": "x"}], False)
    assert collab is not None and (collab["type"], collab["agentsStates"]) == ("collabAgentToolCall", {})


def test_extensions_image_views_and_compactions():
    search = convert_item({"type": "Extension", "kind": "web.search", "id": "w", "query": "q",
                           "action": {"type": "search"}, "results": []})
    view = convert_item({"type": "ImageView", "id": "i", "path": "file:///tmp/a.png"})
    compaction = convert_item({"type": "ContextCompaction", "id": "k"})

    assert search == {"id": "w", "type": "webSearch", "query": "q", "action": {"type": "search"}, "results": []}
    assert view == {"id": "i", "type": "imageView", "path": "/tmp/a.png"}
    assert compaction == {"id": "k", "type": "contextCompaction"}


def test_unknown_and_silent_items_are_dropped():
    assert convert_item({"type": "Extension", "kind": "clock.sleep", "id": "s", "durationMs": 5}) is None
    assert convert_item({"type": "SubAgentActivity", "id": "x", "kind": "started"}) is None
    assert convert_item({"type": "FuturePiece", "id": "x"}) is None
    assert convert_item({"type": "AgentMessage", "content": []}) is None  # no id


def test_shell_join_quotes_like_codex_does():
    assert shell_join(["ls", "-la", "/tmp/a_b"]) == "ls -la /tmp/a_b"
    assert shell_join(["echo", ""]) == "echo ''"
    assert shell_join(["/bin/bash", "-lc", "ls -la"]) == "/bin/bash -lc 'ls -la'"
    # With single quotes inside, double quotes are shorter...
    assert shell_join(["bash", "-c", "echo 'a b'"]) == "bash -c \"echo 'a b'\""
    # ... and a `!` inside them leaves the double quotes for a moment.
    assert shell_join(["bash", "-lc", "rg -g '!.git' x"]) == "bash -lc \"rg -g '\"'!.git'\"' x\""
    # With double quotes inside, single quotes are.
    assert shell_join(["bash", "-lc", 'echo "$HOME"']) == "bash -lc 'echo \"$HOME\"'"


# Reading ---------------------------------------------------------------------


def test_rollout_groups_items_by_turn_as_the_app_server_does(tmp_path: Path):
    path = write_rollout(tmp_path, [
        started("t1"), completed(user("um", "u1"), "t1"),
        completed(agent("resposta", "a1"), "t1"),
        started("t2"), completed(user("dois", "u2"), "t2"),
        # A command that finished after the second turn began, but belongs to the first.
        completed({"type": "CommandExecution", "id": "late", "command": ["ls"], "status": "completed"}, "t1"),
        completed(agent("outra", "a2"), "t2"),
    ])

    history = read_rollout(path, 100)

    assert history is not None
    assert [item["id"] for item, _ in history.items] == ["u1", "a1", "late", "u2", "a2"]
    assert history.total == 5


def test_rollout_keeps_the_last_items_and_counts_all(tmp_path: Path):
    events: list[Any] = []
    for number in range(1, 6):
        turn = f"t{number}"
        events += [started(turn), completed(user(f"p{number}", f"u{number}"), turn),
                   completed(agent(f"r{number}", f"a{number}"), turn)]
    path = write_rollout(tmp_path, events)

    history = read_rollout(path, 3)

    assert history is not None
    assert [item["id"] for item, _ in history.items] == ["a4", "u5", "a5"]
    assert history.total == 10


def test_a_late_item_of_a_cut_turn_is_not_shown(tmp_path: Path):
    path = write_rollout(tmp_path, [
        started("t1"), completed(user("um", "u1"), "t1"),
        started("t2"), completed(user("dois", "u2"), "t2"), completed(agent("r", "a2"), "t2"),
        completed(agent("tarde", "late"), "t1"),
    ])

    history = read_rollout(path, 2)

    assert history is not None
    assert [item["id"] for item, _ in history.items] == ["u2", "a2"]


def test_items_carry_their_completion_time_in_seconds(tmp_path: Path):
    path = write_rollout(tmp_path, [completed(user("oi"), ms=1_795_841_603_999)])

    history = read_rollout(path, 10)

    assert history is not None
    assert [at for _, at in history.items] == [1_795_841_603]


def test_corrupted_lines_are_skipped_and_counted_but_a_partial_last_line_is_not(tmp_path: Path):
    path = write_rollout(tmp_path, [
        completed(user("oi", "u1")),
        '{"payload": {"type": "item_completed", "item": {BROKEN',
        completed(agent("olá", "a1")),
    ])
    with path.open("a") as handle:
        handle.write('{"payload": {"type": "item_completed", "item": {"type": "AgentMes')

    history = read_rollout(path, 10)

    assert history is not None
    assert [item["id"] for item, _ in history.items] == ["u1", "a1"]
    assert history.skipped == 1


def test_a_directory_or_missing_file_reads_as_nothing(tmp_path: Path):
    assert read_rollout(tmp_path, 10) is None
    assert read_rollout(tmp_path / "nope.jsonl", 10) is None


# Finding ---------------------------------------------------------------------


def test_find_rollout_looks_under_sessions_by_thread_id(tmp_path: Path):
    path = write_rollout(tmp_path, [completed(user("oi"))])
    write_rollout(tmp_path, [completed(user("outra"))], thread="01aaaaaa-0000-0000-0000-000000000000")

    assert find_rollout(THREAD, tmp_path) == path.resolve()
    assert find_rollout("01bbbbbb-0000-0000-0000-000000000000", tmp_path) is None


def test_find_rollout_never_uses_an_id_that_is_not_plain(tmp_path: Path):
    write_rollout(tmp_path, [completed(user("oi"))])

    for thread_id in ("*", "../" + THREAD, "a/b", "a b", "", "x" * 200, "[a-z]*"):
        assert find_rollout(thread_id, tmp_path) is None


def test_find_rollout_refuses_a_symlink_that_leaves_the_codex_folders(tmp_path: Path):
    home = tmp_path / "codex"
    outside = tmp_path / "outside" / f"rollout-2026-11-28T01-53-21-{THREAD}.jsonl"
    outside.parent.mkdir()
    outside.write_text(json.dumps(completed(user("segredo"))) + "\n")
    link = home / "sessions" / "2026" / "11" / "28" / outside.name
    link.parent.mkdir(parents=True)
    os.symlink(outside, link)

    assert find_rollout(THREAD, home) is None


def test_compressed_history_checks_folder_and_rejects_truncated_frames(tmp_path: Path):
    path = write_rollout(tmp_path, [completed(user("oi"))], cwd=str(tmp_path))
    archived = tmp_path / "archived_sessions"
    archived.mkdir()
    packed = archived / (path.name + ".zst")
    data = zstd.compress(path.read_bytes())
    packed.write_bytes(data)
    path.unlink()
    assert read_codex_history(THREAD, 10, archived, tmp_path) is None
    assert read_codex_history(THREAD, 10, tmp_path, tmp_path) is not None
    packed.write_bytes(data[:-1])
    assert read_codex_history(THREAD, 10, tmp_path, tmp_path) is None


def test_find_rollout_refuses_a_file_whose_name_does_not_end_with_the_thread(tmp_path: Path):
    folder = tmp_path / "sessions"
    folder.mkdir()
    (folder / f"rollout-2026-11-28T01-53-21-{THREAD}.jsonl.bak").write_text("")
    (folder / f"rollout-{THREAD}-extra.jsonl").write_text("")

    assert find_rollout(THREAD, tmp_path) is None


def test_codex_home_follows_the_environment(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "custom"))
    assert codex_home() == tmp_path / "custom"
    assert codex_home({"CODEX_HOME": str(tmp_path / "agent")}) == tmp_path / "agent"
    monkeypatch.delenv("CODEX_HOME")
    assert codex_home() == Path.home() / ".codex"


def test_a_relative_codex_home_is_resolved_against_the_session_folder(tmp_path: Path, monkeypatch):
    # As the Codex client does with `options.cwd`.
    monkeypatch.setenv("CODEX_HOME", "config/codex")
    assert codex_home(base=tmp_path / "app") == tmp_path / "app" / "config" / "codex"
    assert codex_home({"CODEX_HOME": "../x"}, base=tmp_path / "app") == tmp_path / "app" / ".." / "x"
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "abs"))
    assert codex_home(base=tmp_path / "app") == tmp_path / "abs"


@pytest.mark.parametrize("compressed", [False, True])
def test_read_codex_history_finds_reads_and_attaches_the_usage(tmp_path: Path, compressed: bool):
    app = tmp_path / "app"
    app.mkdir()
    source = write_rollout(tmp_path, [
        started(TURN), completed(user("oi")), completed(agent("olá")),
        {"type": "event_msg", "payload": {"type": "token_count", "info": {
            "model_context_window": 1000,
            "last_token_usage": {"total_tokens": 250, "input_tokens": 200, "output_tokens": 50}}}},
    ], cwd=str(app))

    if compressed:
        source.with_suffix(".jsonl.zst").write_bytes(zstd.compress(source.read_bytes()))
        source.unlink()

    found = read_codex_history(THREAD, 10, app, tmp_path)

    assert found is not None
    history, path = found
    assert path == (source.with_suffix(".jsonl.zst") if compressed else source)
    assert len(history.items) == 2
    assert history.usage["last"]["totalTokens"] == 250


def test_read_codex_history_is_none_when_nothing_is_recognized(tmp_path: Path):
    write_rollout(tmp_path, [completed({"type": "FuturePiece", "id": "x"}), '{"nothing": 1}'],
                  cwd=str(tmp_path))

    assert read_codex_history(THREAD, 10, tmp_path, tmp_path) is None
    assert read_codex_history("01cccccc-0000-0000-0000-000000000000", 10, tmp_path, tmp_path) is None


def test_read_codex_history_refuses_a_conversation_of_another_folder(tmp_path: Path):
    app, other = tmp_path / "app", tmp_path / "other"
    app.mkdir()
    other.mkdir()
    write_rollout(tmp_path, [completed(user("oi")), completed(agent("olá"))], cwd=str(other))

    assert read_codex_history(THREAD, 10, app, tmp_path) is None
    assert read_codex_history(THREAD, 10, other, tmp_path) is not None


def test_read_codex_history_accepts_the_same_folder_by_another_path(tmp_path: Path):
    app = tmp_path / "app"
    app.mkdir()
    link = tmp_path / "link"
    link.symlink_to(app)
    write_rollout(tmp_path, [completed(user("oi"))], cwd=str(link))

    assert read_codex_history(THREAD, 10, app, tmp_path) is not None


@pytest.mark.parametrize("first_line", [
    None,  # no session_meta at all
    session_meta(None),  # no cwd
    session_meta("relativa/pasta"),  # not absolute
    session_meta("/não/existe/mais"),  # gone
    session_meta("/tmp", thread="01dddddd-0000-0000-0000-000000000000"),  # another thread's
    "{BROKEN",
])
def test_read_codex_history_needs_a_session_meta_with_the_folder(tmp_path: Path, first_line):
    app = tmp_path / "app"
    app.mkdir()
    events: list[Any] = [completed(user("oi")), completed(agent("olá"))]
    if first_line is not None:
        events.insert(0, first_line)

    write_rollout(tmp_path, events)

    assert read_codex_history(THREAD, 10, app, tmp_path) is None


# Messages --------------------------------------------------------------------


def test_messages_match_what_the_replay_of_the_same_items_produces(tmp_path: Path):
    path = write_rollout(tmp_path, [
        started(TURN), completed(user("liste", "u1"), ms=1_000_000),
        completed({"type": "CommandExecution", "id": "exec-1", "command": ["ls"], "cwd": "file:///tmp",
                   "status": "completed", "aggregated_output": "a\nb\n", "exit_code": 0}, ms=2_000_000),
        completed(agent("pronto", "a1"), ms=3_000_000),
    ])
    history = read_rollout(path, 10)
    assert history is not None

    messages = messages_of(history, "sid", "gpt-6")

    user_message, tool_use, tool_result, answer = messages
    assert isinstance(user_message[0], UserMessage) and user_message[0].uuid == "c-u1"
    assert user_message[0].content == "liste"
    block = tool_use[0].content[0] if isinstance(tool_use[0], AssistantMessage) else None
    assert isinstance(block, ToolUseBlock) and block.name == "Bash"
    assert block.input == {"command": "ls", "cwd": "/tmp"}
    result = tool_result[0].content[0] if isinstance(tool_result[0], UserMessage) else None
    assert isinstance(result, ToolResultBlock) and result.content == "a\nb\n" and not result.is_error
    assert isinstance(answer[0], AssistantMessage) and answer[0].model == "gpt-6"
    assert [at for _, at in messages] == [1000, 2000, 2000, 3000]
