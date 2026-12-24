"""The transcript as the digest agent uses it: the words and the names of the tools.

`history.read_transcript_file` keeps the whole conversation (tool outputs, file contents, images),
over 100 MB for a long one. Here each line is reduced as it is read, and the result works in
`condense`, `entries_after` and the others exactly like the whole transcript.
"""

import json
from pathlib import Path
from typing import Any

from claudio_maestro.digest.condense import TOOL_LINE_FIELDS
from claudio_maestro.history import (
    _TRANSCRIPT_TYPES,
    Transcript,
    _lines,
    _tool_result_blocks,
)

# What the SDK looks at to put the conversation in order and to choose the visible messages.
_CHAIN_FIELDS = (
    "type", "uuid", "parentUuid", "sessionId", "timestamp", "isSidechain", "teamName", "isMeta",
    "agentId", "sourceToolAssistantUUID", "isCompactSummary",
)


def _light_block(block: Any) -> dict[str, Any] | None:
    if not isinstance(block, dict):
        return None
    kind = block.get("type")
    if kind == "text":
        return {"type": kind, "text": block.get("text")}
    if kind == "tool_result":
        return {"type": kind, "tool_use_id": block.get("tool_use_id")}
    if kind == "tool_use":
        data = block.get("input")
        kept = {k: data[k] for k in TOOL_LINE_FIELDS if k in data} if isinstance(data, dict) else {}
        return {"type": kind, "id": block.get("id"), "name": block.get("name"), "input": kept}
    return None


def _light_entry(entry: dict[str, Any]) -> dict[str, Any]:
    light = {key: entry[key] for key in _CHAIN_FIELDS if key in entry}
    message = entry.get("message")
    if isinstance(message, dict):
        content = message.get("content")
        if isinstance(content, list):
            content = [kept for block in content if (kept := _light_block(block)) is not None]
        light["message"] = {"id": message.get("id"), "content": content}
    return light


def read_text_transcript(path: Path | None) -> Transcript | None:
    """The messages (texts and tool calls), which calls failed and the compactions of a `.jsonl`.
    Blocking. None without a file."""
    from claude_agent_sdk._internal.sessions import (
        _build_conversation_chain,
        _is_visible_message,
        _to_session_message,
    )

    if path is None:
        return None
    entries: list[dict[str, Any]] = []
    results: dict[str, dict[str, Any]] = {}
    try:
        for line, _complete in _lines(path):
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict):
                continue
            for block in _tool_result_blocks(entry)[0]:
                results[block["tool_use_id"]] = {"is_error": block.get("is_error")}
            if entry.get("type") in _TRANSCRIPT_TYPES and isinstance(entry.get("uuid"), str):
                entries.append(_light_entry(entry))
    except FileNotFoundError:
        return None
    chain = [e for e in _build_conversation_chain(entries) if _is_visible_message(e)]
    return Transcript(
        messages=[_to_session_message(e) for e in chain],
        tool_results=results,
        compact_uuids={e["uuid"] for e in chain if e.get("isCompactSummary")},
    )
