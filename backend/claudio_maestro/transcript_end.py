"""Whether a Claude transcript shows its last turn over.

Used before calling a session interrupted: the turn was open when its process went away,
but the CLI may have finished it and written the end before that. Only what the file
proves counts; anything unclear keeps the session as it was (None).
"""

import json
from pathlib import Path
from typing import Any

TRANSCRIPT_TAIL_BYTES = 256 * 1024

# User entries that are not a turn: slash commands and their output, shell escapes.
_COMMAND_PREFIXES = (
    "<command-name>", "<command-message>", "<local-command-",
    "<bash-input>", "<bash-stdout>", "<bash-stderr>",
)
_END_STOP_REASONS = ("end_turn", "stop_sequence")


def _first_text(message: Any) -> str:
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                return str(block.get("text", ""))
    return ""


def _api_error(entry: dict[str, Any], message: dict[str, Any]) -> bool:
    return (
        entry.get("isApiErrorMessage") is True
        or entry.get("apiErrorStatus") is not None
        or bool(entry.get("error"))
        or message.get("model") == "<synthetic>"
    )


def _final_reply(entry: dict[str, Any], message: dict[str, Any]) -> bool:
    content = message.get("content")
    blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
    return (
        message.get("stop_reason") in _END_STOP_REASONS
        and not _api_error(entry, message)
        and any(b.get("type") == "text" for b in blocks)
        and not any(b.get("type") == "tool_use" for b in blocks)
    )


def _decision(entry: Any) -> bool | None:
    """True: this entry ends the turn; False: the turn goes on after it; None: skip."""
    if not isinstance(entry, dict) or entry.get("isSidechain") is True:
        return None
    kind = entry.get("type")
    message = entry.get("message")
    if kind == "system":
        return True if entry.get("subtype") == "turn_duration" else None
    if kind == "assistant" and isinstance(message, dict):
        return _final_reply(entry, message)
    if kind == "user" and isinstance(message, dict) and entry.get("isMeta") is not True:
        if entry.get("isCompactSummary") is True:
            return False
        if _first_text(message).startswith(_COMMAND_PREFIXES):
            return None
        return False
    return None


def transcript_turn_ended(path: Path, *, tail_bytes: int = TRANSCRIPT_TAIL_BYTES) -> bool | None:
    """True when the last decisive main-chain entry in the last `tail_bytes` of the file
    ends a turn: a final text reply (`end_turn` or `stop_sequence`, no tool call, not an
    API error) or a turn-duration entry. False when it shows the turn going on (a prompt,
    a queued message, a tool result, a tool call, an API error). None when the file is missing, unreadable
    or has nothing decisive."""
    try:
        with open(path, "rb") as file:
            size = file.seek(0, 2)
            start = max(0, size - tail_bytes)
            file.seek(start)
            data = file.read()
    except OSError:
        return None
    lines = data.split(b"\n")
    if start > 0:
        lines = lines[1:]  # cut in the middle
    removed = 0  # queued messages taken back (seen before their `enqueue`, going back)
    for raw in reversed(lines):
        if not raw.strip():
            continue
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get("type") == "queue-operation":
            # The CLI writes `enqueue` as soon as a message arrives and `dequeue` when a
            # turn takes it, both before the user entry: either one last means a message
            # nothing answered. A `remove` cancels the `enqueue` before it.
            operation = entry.get("operation")
            if operation == "remove":
                removed += 1
            elif operation == "enqueue" and removed:
                removed -= 1
            elif operation in ("enqueue", "dequeue"):
                return False
            continue
        decision = _decision(entry)
        if decision is not None:
            return decision
    return None


def transcript_prompts(
    path: Path, *, tail_bytes: int = TRANSCRIPT_TAIL_BYTES
) -> list[tuple[str | None, str]] | None:
    """The prompts a transcript holds in its last `tail_bytes`, oldest first, as `(uuid, text)`: the user entries of
    the main chain that are words someone sent (no tool results, slash commands, shell escapes or meta entries). None
    when the file is missing or unreadable. What an automation looks for to know that its prompt got to the CLI."""
    try:
        with open(path, "rb") as file:
            size = file.seek(0, 2)
            start = max(0, size - tail_bytes)
            file.seek(start)
            data = file.read()
    except OSError:
        return None
    lines = data.split(b"\n")
    if start > 0:
        lines = lines[1:]  # cut in the middle
    prompts: list[tuple[str | None, str]] = []
    for raw in lines:
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        if (
            not isinstance(entry, dict) or entry.get("type") != "user" or entry.get("isSidechain") is True
            or entry.get("isMeta") is True or entry.get("isCompactSummary") is True
            or not isinstance(entry.get("message"), dict)
        ):
            continue
        text = _first_text(entry["message"])
        if not text or text.startswith(_COMMAND_PREFIXES):
            continue
        uuid = entry.get("uuid")
        prompts.append((uuid if isinstance(uuid, str) else None, text))
    return prompts
