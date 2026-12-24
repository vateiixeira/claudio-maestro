"""The opening window is selected from the SDK chain of a temporary JSONL file."""

import json
import tracemalloc

import pytest

from claudio_maestro import history
from claudio_maestro.history import read_transcript_file, sdk_read_transcript


def message(kind, uid, parent, content, *, message_id=None, **extra):
    return {
        "type": kind, "uuid": uid, "parentUuid": parent, "sessionId": "s",
        "timestamp": "2026-11-30T12:00:00Z",
        "message": {"role": kind, "id": message_id, "content": content},
        **extra,
    }


def call(tool_id, name="Read", **inputs):
    return {"type": "tool_use", "id": tool_id, "name": name, "input": inputs}


def result(tool_id, content):
    return [{"type": "tool_result", "tool_use_id": tool_id, "content": content}]


def write_lines(path, entries):
    with path.open("w", encoding="utf-8") as file:
        for entry in entries:
            file.write(json.dumps(entry, ensure_ascii=False) + "\n")


def test_window_is_the_tail_of_the_sdk_chain(tmp_path, monkeypatch):
    path = tmp_path / "s.jsonl"
    plan = "/project/docs/plans/a.md"
    write_lines(path, [
        message("user", "prompt", None, "Olá"),
        message("assistant", "plan", "prompt", [call("plan", file_path=plan)]),
        message("user", "compact", "plan", "Resumo", isCompactSummary=True),
        {
            "type": "system", "uuid": "switch", "parentUuid": "compact",
            "subtype": "model_refusal_fallback", "originalModel": "opus",
            "fallbackModel": "sonnet",
        },
        message("assistant", "a1", "switch", [call("t1")], message_id="response"),
        message("assistant", "a2", "a1", [call("t2")], message_id="response"),
        message("user", "r2", "a2", result("t2", "segundo"), toolUseResult={"line": 2}),
        message("user", "r1", "a1", result("t1", "primeiro"), toolUseResult={"line": 1}),
        message("assistant", "end", "r1", [{"type": "text", "text": "fim"}]),
        message("assistant", "other", "r1", [call("other", file_path="/p/docs/plans/b.md")],
                isSidechain=True),
    ])
    with path.open("a") as file:
        file.write("\u00a0\ncorrupt line\n" + '{"type":')
    monkeypatch.setattr(history, "_session_file", lambda *_: path)

    full = read_transcript_file(path)
    window = sdk_read_transcript("s", str(tmp_path), limit=5)

    assert window is not None
    assert [m.uuid for m in full.messages] == ["prompt", "plan", "compact", "a1", "a2", "r2", "r1", "end"]
    assert window.messages == full.messages[-5:]
    assert window.truncated is True
    assert window.last_plan_ref == plan
    assert window.skipped_lines == full.skipped_lines == 1
    assert window.model_switches == full.model_switches
    assert window.model_chain == full.model_chain == ["opus", "sonnet"]
    assert set(window.entry_times) >= {m.uuid for m in window.messages}
    assert window.tool_results == full.tool_results
    assert read_transcript_file(path, limit=100).truncated is False


@pytest.mark.parametrize(("name", "task_key"), [("Bash", "backgroundTaskId"), ("Monitor", "taskId")])
def test_window_keeps_only_metadata_for_old_background_launches(tmp_path, name, task_key):
    path = tmp_path / "s.jsonl"
    write_lines(path, [
        message("assistant", "a", None, [call("bg", name, run_in_background=True)]),
        message("user", "r", "a", result("bg", "old output"),
                toolUseResult={task_key: "task", "stdout": "old duplicate output"}),
        message("user", "new", "r", "new"),
    ])

    window = history.read_transcript_at(path, limit=1)

    assert window is not None
    assert [m.uuid for m in window.messages] == ["new"]
    assert window.background_launches == {"bg": name}
    assert window.tool_times == read_transcript_file(path).tool_times
    assert window.tool_results["bg"] == {
        "content": None, "is_error": None, "details": {task_key: "task"},
    }


def test_window_preserves_off_chain_result_for_visible_call(tmp_path):
    path = tmp_path / "s.jsonl"
    write_lines(path, [
        message("assistant", "a", None, [call("t")]),
        message("user", "r", "a", result("t", "off chain"), toolUseResult={"line": 1}),
        message("assistant", "end", "a", [{"type": "text", "text": "fim"}]),
    ])

    window = read_transcript_file(path, limit=2)

    assert [m.uuid for m in window.messages] == ["a", "end"]
    assert window.tool_results["t"]["content"] == "off chain"


def test_window_retains_current_media_markers_and_releases_old_payloads(tmp_path):
    path = tmp_path / "s.jsonl"
    payload = "A" * (512 * 1024)
    image = {"type": "image", "source": {
        "type": "base64", "media_type": "image/png", "data": payload,
    }}
    with path.open("w", encoding="utf-8") as file:
        parent = None
        for i in range(60):
            aid, uid = f"a{i}", f"u{i}"
            file.write(json.dumps(message("assistant", aid, parent, [call(aid)])) + "\n")
            file.write(json.dumps(message(
                "user", uid, aid, result(aid, [image]),
                toolUseResult={"file": {"base64": payload, "filePath": "/p/a.png"}},
            )) + "\n")
            parent = uid
        file.write(json.dumps(message("user", "latest", parent, [image])) + "\n")

    tracemalloc.start()
    try:
        window = read_transcript_file(path, limit=3)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert peak < 8 * 1024 * 1024
    assert [m.uuid for m in window.messages] == ["a59", "u59", "latest"]
    assert set(window.tool_results) == {"a59"}
    expected = {"type": "image", "media_type": "image/png", "size": len(payload) * 3 // 4}
    assert window.messages[-1].message["content"] == [dict(expected, omitted=True)]
    assert window.messages[-2].message["content"][0]["content"] == [
        dict(expected, omitted=True, index=0),
    ]
    assert window.tool_results["a59"]["content"] == [dict(expected, omitted=True, index=0)]
    assert "base64" not in window.tool_results["a59"]["details"]["file"]


def test_window_rejects_rewritten_payload_at_the_same_offset(tmp_path, monkeypatch):
    path = tmp_path / "s.jsonl"
    write_lines(path, [message("user", "prompt", None, "first")])
    real_read_window = history._read_window

    def read_after_rewrite(*args):
        write_lines(path, [message("user", "prompt", None, "other")])
        return real_read_window(*args)

    monkeypatch.setattr(history, "_read_window", read_after_rewrite)
    with pytest.raises(ValueError, match="Histórico alterado"):
        read_transcript_file(path, limit=1)


def test_limited_sdk_reader_avoids_the_unbounded_fallback(tmp_path, monkeypatch):
    def unavailable(*args):
        raise RuntimeError("SDK incompatível")

    def public_sdk(*args):
        pytest.fail("the public SDK materializes the entire transcript")

    monkeypatch.setattr(history, "sdk_get_session_messages", public_sdk)
    monkeypatch.setattr(history, "_session_file", lambda *_: None)
    assert sdk_read_transcript("s", str(tmp_path), limit=1) is None
    monkeypatch.setattr(history, "_session_file", unavailable)
    with pytest.raises(RuntimeError, match="SDK incompatível"):
        sdk_read_transcript("s", str(tmp_path), limit=1)
