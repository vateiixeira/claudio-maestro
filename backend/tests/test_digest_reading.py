"""The light reading of a transcript gives the digest the same text as the whole one."""

import json
from pathlib import Path

from claudio_maestro.digest.closure import tail_messages
from claudio_maestro.digest.condense import condense, entries_after
from claudio_maestro.digest.reading import read_text_transcript
from claudio_maestro.digest.title_suggest import split_conversation
from claudio_maestro.history import read_transcript_file

CWD = "/p"
HEAVY = "PESADO" * 1000


class Lines:
    """Writes the lines of a transcript, each one a child of the line before."""

    def __init__(self) -> None:
        self.entries: list[dict] = []

    def add(self, kind: str, content, *, parent: str | None = None, message_id: str | None = None, **extra) -> str:
        uuid = f"e{len(self.entries)}"
        message = {"role": kind, "content": content}
        if message_id:
            message["id"] = message_id
        self.entries.append({
            "type": kind, "uuid": uuid, "sessionId": "s1", "message": message,
            "parentUuid": parent or (self.entries[-1]["uuid"] if self.entries else None),
            "timestamp": f"2026-12-24T10:00:{len(self.entries):02d}.000Z", **extra,
        })
        return uuid

    def write(self, path: Path) -> Path:
        path.write_text("\n".join(json.dumps(e) for e in self.entries) + "\n", encoding="utf-8")
        return path


def use(tool_id: str, name: str, **data) -> dict:
    return {"type": "tool_use", "id": tool_id, "name": name, "input": data}


def result(tool_id: str, *, error: bool = False) -> list[dict]:
    return [{"type": "tool_result", "tool_use_id": tool_id, "content": HEAVY, "is_error": error}]


def conversation(tmp_path: Path) -> Path:
    lines = Lines()
    lines.add("user", "Primeiro pedido")
    lines.add("assistant", [
        {"type": "thinking", "thinking": HEAVY},
        {"type": "text", "text": "Vou começar."},
        use("t1", "Edit", file_path="/p/a.py", old_string=HEAVY, new_string=HEAVY),
        use("t2", "Write", file_path="/p/b.py", content=HEAVY),
        use("t3", "NotebookEdit", notebook_path="/p/c.ipynb", new_source=HEAVY),
        use("t4", "Bash", command="uv run  pytest\n-q", description="Testar"),
        use("t5", "Task", subagent_type="reviewer", description="Revisar", prompt=HEAVY),
        use("t6", "Skill", skill="run", args=HEAVY),
        use("t7", "Grep", pattern="def x", path="/p"),
        use("t8", "mcp__x__y", body=HEAVY),
    ])
    lines.add("user", result("t4", error=True), toolUseResult={"stdout": HEAVY})
    # Two calls of one response, answered in parallel: the file forks.
    first = lines.add("assistant", [use("p1", "Read", file_path="/p/d.py")], message_id="m1")
    second = lines.add("assistant", [use("p2", "Read", file_path="/p/e.py")], message_id="m1")
    lines.add("user", result("p1", error=True), parent=first)
    lines.add("user", result("p2"), parent=second)
    lines.add("user", "Nota interna", isMeta=True)
    lines.add("user", "This session is being continued from a previous conversation.", isCompactSummary=True)
    lines.add("user", [
        {"type": "text", "text": "Segundo pedido"},
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": HEAVY}},
    ])
    lines.add("assistant", [{"type": "text", "text": "Pronto."}])
    return lines.write(tmp_path / "s1.jsonl")


def test_the_digest_reads_the_same_conversation(tmp_path: Path) -> None:
    path = conversation(tmp_path)
    whole, light = read_transcript_file(path), read_text_transcript(path)
    assert light is not None
    assert [(m.type, m.uuid, m.session_id) for m in light.messages] == [
        (m.type, m.uuid, m.session_id) for m in whole.messages
    ]
    assert light.compact_uuids == whole.compact_uuids != set()
    expected = condense(whole.messages, whole.tool_results, CWD)
    assert "[Bash] uv run pytest -q (falhou)" in expected.text and "[Read] d.py (falhou)" in expected.text
    assert condense(light.messages, light.tool_results, CWD) == expected
    assert split_conversation(light.messages, CWD) == split_conversation(whole.messages, CWD)
    assert [m.uuid for m in tail_messages(light)] == [m.uuid for m in tail_messages(whole)]
    lost = entries_after(light, "sumiu"), entries_after(whole, "sumiu")
    assert [m.uuid for m in lost[0].messages] == [m.uuid for m in lost[1].messages]


def test_what_the_digest_does_not_use_is_not_kept(tmp_path: Path) -> None:
    light = read_text_transcript(conversation(tmp_path))
    assert light is not None
    kept = json.dumps([m.message for m in light.messages]) + json.dumps(light.tool_results)
    assert "PESADO" not in kept


def test_odd_lines_are_left_out(tmp_path: Path) -> None:
    path = tmp_path / "s1.jsonl"
    path.write_text(
        '\n[1]\n{"type": "user"}\nnão é json\n'
        '{"type": "user", "uuid": "a", "message": "texto"}\n'
        '{"type": "user", "uuid": "b", "parentUuid": "a", "message": {"content": [1, {"type": "text", "text": 5}]}}\n'
        '{"type": "assistant", "uuid": "c", "parentUuid": "b", "message": {"content": ['
        '{"type": "tool_use", "id": "t", "name": "Bash", "input": "x"}]}}\n'
        '{"type": "user", "uuid": "d", "parentUuid": "c", "mess',
        encoding="utf-8",
    )
    whole, light = read_transcript_file(path), read_text_transcript(path)
    assert light is not None and [m.uuid for m in light.messages] == ["a", "b", "c"]
    assert condense(light.messages, light.tool_results, CWD) == condense(whole.messages, whole.tool_results, CWD)


def test_a_missing_file_has_no_transcript(tmp_path: Path) -> None:
    assert read_text_transcript(None) is None
    assert read_text_transcript(tmp_path / "nao.jsonl") is None
