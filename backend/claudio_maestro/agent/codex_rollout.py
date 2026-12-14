"""Read a Codex conversation from its rollout file on disk.

The Codex CLI saves each thread as `rollout-<date>-<thread id>.jsonl` under
`$CODEX_HOME/sessions`. Its app server rebuilds the history of a thread from the
`item_completed` events of that file. Reading them here shows a closed conversation
at once, without starting a Codex process just to replay it.

The events carry the items in the core's own shape (PascalCase types, snake_case
fields). `convert_item` turns them into the app server's v2 shape, the one the live
and replayed items have, so that `CodexMessages` renders both the same way.
"""

import json
import logging
import os
import re
import stat
import sys
from collections import deque
from collections.abc import Mapping
from contextlib import nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from claude_agent_sdk import Message

from claudio_maestro.agent.codex_messages import (
    CodexMessages,
    object_of,
    objects_of,
    rollout_token_usage,
    string_of,
)

if sys.version_info >= (3, 14):
    from compression import zstd
else:
    from backports import zstd

logger = logging.getLogger(__name__)

THREAD_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
META_LINE_LIMIT = 4 * 1024 * 1024  # the first line carries the base instructions
_SAFE_ARGUMENT = re.compile(r"^[A-Za-z0-9_@%+=:,./-]+$")
_SPECIAL_IN_DOUBLE = "!^$`"
# Codex's own names for the web search and image generation extensions.
_EXTENSIONS = {"web.search": "webSearch", "image_gen.generation": "imageGeneration"}


@dataclass
class RolloutHistory:
    """The completed items of a rollout, in order, ready for `CodexMessages`."""

    # (item in the app server's v2 shape, epoch seconds it finished at)
    items: list[tuple[dict[str, Any], int | None]] = field(default_factory=list)
    total: int = 0  # items found, before the display limit
    skipped: int = 0  # lines of the file that were not valid JSON
    usage: dict[str, Any] = field(default_factory=dict)  # last token usage, for the context


def codex_home(env: Mapping[str, str] | None = None, base: Path | None = None) -> Path:
    """`$CODEX_HOME`, or `~/.codex`, as the CLI resolves it.

    A relative `$CODEX_HOME` is taken from `base` (the session's folder), as the
    Codex client does when it starts the process there."""
    configured = (env or {}).get("CODEX_HOME") or os.environ.get("CODEX_HOME")
    if configured:
        path = Path(configured).expanduser()
        return base / path if base is not None else path
    return Path.home() / ".codex"


def find_rollout(thread_id: str, home: Path) -> Path | None:
    """The rollout file of a thread, only when it is safe to read.

    Looks under `sessions` and `archived_sessions`.
    The thread id comes from the app's database but still goes into a glob: it must be
    a plain identifier. The resolved file has to end with `-<thread id>.jsonl[.zst]`, sit
    inside one of the two folders and be a regular file (no symlink out of them).
    """
    if not THREAD_ID.fullmatch(thread_id):
        return None
    candidates: list[Path] = []
    for name in ("sessions", "archived_sessions"):
        root = home / name
        try:
            candidates.extend(root.glob(f"**/rollout-*-{thread_id}.jsonl*"))
        except OSError:
            continue
    # The newest file name (the date is in it) wins when a thread has more than one.
    for path in sorted(candidates, key=lambda candidate: (candidate.name.removesuffix(".zst"), candidate.suffix != ".zst"), reverse=True):
        source = _resolve(path, home, thread_id)
        if source is not None:
            return source
    return None


def _resolve(path: Path, home: Path, thread_id: str) -> Path | None:
    try:
        source = path.resolve(strict=True)
        roots = (home / "sessions", home / "archived_sessions")
        if (
            not source.name.endswith((f"-{thread_id}.jsonl", f"-{thread_id}.jsonl.zst"))
            or not any(source.is_relative_to(root.resolve()) for root in roots)
        ):
            return None
    except (OSError, RuntimeError, ValueError):
        return None
    return source


def read_rollout(path: Path, limit: int, *, thread_id: str = "", cwd: Path | None = None) -> RolloutHistory | None:
    """Parse the `item_completed` events of a rollout; None when it cannot be read.

    Items are grouped by turn, in the order the turns started, as the Codex app server
    lists them (an item that finishes after the next turn began still belongs to its
    own turn). Keeps only the last `limit` items (`total` has the count before that).
    A line that is not JSON is counted in `skipped`, except a last line the CLI is
    still writing.
    """
    limit = max(limit, 1)
    turns: dict[str, deque[tuple[dict[str, Any], int | None]]] = {}
    dropped: set[str] = set()  # turns cut by the limit: a late item of theirs is not shown
    kept = 0
    history = RolloutHistory()
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                return None
            stream = zstd.ZstdFile(handle) if path.suffix == ".zst" else nullcontext(handle)
            with stream as reader:
                if cwd is not None and not _same_folder(reader.readline(META_LINE_LIMIT), thread_id, cwd):
                    return None
                for line in reader:
                    completed = b'"item_completed"' in line
                    if not completed and b'"task_started"' not in line and b'"token_count"' not in line:
                        continue
                    try:
                        event = object_of(json.loads(line))
                    except (ValueError, UnicodeError):
                        if line.endswith(b"\n"):
                            history.skipped += 1
                        continue
                    payload = object_of(event.get("payload"))
                    if event.get("type") != "event_msg":
                        continue
                    if payload.get("type") == "token_count":
                        usage = rollout_token_usage(payload)
                        if usage:
                            history.usage = usage
                        continue
                    turn_id = string_of(payload.get("turn_id"))
                    if payload.get("type") == "task_started":
                        if turn_id not in dropped:
                            turns.setdefault(turn_id, deque())
                        continue
                    if payload.get("type") != "item_completed":
                        continue
                    item = convert_item(object_of(payload.get("item")))
                    if item is None:
                        continue
                    history.total += 1
                    if turn_id in dropped:
                        continue
                    at = _seconds(payload.get("completed_at_ms")) or _seconds(
                        payload.get("started_at_ms")
                    )
                    turns.setdefault(turn_id, deque()).append((item, at))
                    kept += 1
                    while kept > limit:
                        oldest = next(iter(turns))
                        if turns[oldest]:
                            turns[oldest].popleft()
                            kept -= 1
                        if not turns[oldest]:
                            del turns[oldest]
                            dropped.add(oldest)
    except (OSError, EOFError, ValueError, zstd.ZstdError):
        return None
    history.items = [entry for bucket in turns.values() for entry in bucket]
    return history


def read_codex_history(
    thread_id: str, limit: int, cwd: Path, home: Path | None = None
) -> tuple[RolloutHistory, Path] | None:
    """The saved history of a Codex thread and its file; None when there is none to use.

    `cwd` is the session's folder: a thread that belongs to another one is not shown
    (the Codex client refuses it on connect, and the replay still tells the user).
    None also covers a file with no item the app recognizes (the CLI may have changed
    its format): the caller then lets the Codex process replay the conversation."""
    home = home or codex_home(base=cwd)
    path = find_rollout(thread_id, home)
    if path is None:
        return None
    history = read_rollout(path, limit, thread_id=thread_id, cwd=cwd)
    if history is None or not history.items:
        return None
    return history, path


def _same_folder(first: bytes, thread_id: str, cwd: Path) -> bool:
    """The `session_meta` on the file's first line names this thread and this folder
    (the rule `CodexAgentClient` applies to `thread/read`)."""
    try:
        event = object_of(json.loads(first))
        payload = object_of(event.get("payload"))
        if event.get("type") != "session_meta" or payload.get("id", thread_id) != thread_id:
            return False
        recorded = Path(string_of(payload.get("cwd")))
        return recorded.is_absolute() and recorded.resolve(strict=True) == cwd.resolve(strict=True)
    except (OSError, RuntimeError, ValueError):  # includes bad JSON and encodings
        return False


def messages_of(
    history: RolloutHistory, session_id: str, model: str | None
) -> list[tuple[Message, int | None]]:
    """The conversation messages of the items, each with the time of its item."""
    produced: list[Message] = []
    renderer = CodexMessages(session_id, produced.append)
    renderer.model = model
    result: list[tuple[Message, int | None]] = []
    for item, at in history.items:
        renderer.item(item, completed=True, replay=True)
        result.extend((message, at) for message in produced)
        produced.clear()
    return result


# Conversion ----------------------------------------------------------------


def convert_item(raw: dict[str, Any]) -> dict[str, Any] | None:
    """An item of a rollout event in the app server's v2 shape; None when it is
    unknown or shows nothing (the replay shows nothing for them either)."""
    kind, item_id = string_of(raw.get("type")), string_of(raw.get("id"))
    if not item_id:
        return None
    base = {"id": item_id}
    if kind == "UserMessage":
        return {
            **base, "type": "userMessage", "clientId": raw.get("client_id"),
            "content": [_user_block(block) for block in objects_of(raw.get("content"))],
        }
    if kind == "AgentMessage":
        text = "".join(
            string_of(block.get("text")) for block in objects_of(raw.get("content"))
            if string_of(block.get("type")).lower() == "text"
        )
        return {**base, "type": "agentMessage", "text": text, "phase": raw.get("phase")}
    if kind == "Plan":
        return {**base, "type": "plan", "text": string_of(raw.get("text"))}
    if kind == "Reasoning":
        summary = [part for part in raw.get("summary_text") or [] if isinstance(part, str)]
        content = [part for part in raw.get("raw_content") or [] if isinstance(part, str)]
        if not summary and not content:
            return None
        return {**base, "type": "reasoning", "summary": summary, "content": content}
    if kind == "CommandExecution":
        return _command(base, raw)
    if kind == "FileChange":
        return {
            **base, "type": "fileChange", "changes": _file_changes(raw.get("changes")),
            "status": raw.get("status"),
        }
    if kind == "McpToolCall":
        return {
            **base, "type": "mcpToolCall", "server": raw.get("server"), "tool": raw.get("tool"),
            "arguments": raw.get("arguments"), "status": raw.get("status"),
            "result": raw.get("result"), "error": raw.get("error"),
            "durationMs": _duration_ms(raw.get("duration")),
        }
    if kind == "DynamicToolCall":
        return {
            **base, "type": "dynamicToolCall", "namespace": raw.get("namespace"),
            "tool": raw.get("tool"), "arguments": raw.get("arguments"),
            "status": raw.get("status"), "success": raw.get("success"),
            "contentItems": raw.get("content_items"),
            "durationMs": _duration_ms(raw.get("duration")),
        }
    if kind == "CollabAgentToolCall":
        return {
            **base, "type": "collabAgentToolCall", "tool": raw.get("tool"),
            "status": raw.get("status"), "senderThreadId": raw.get("sender_thread_id"),
            "receiverThreadIds": raw.get("receiver_thread_ids") or [],
            "agentsStates": raw.get("agents_states") or {},
            "model": raw.get("model"), "prompt": raw.get("prompt"),
            "reasoningEffort": raw.get("reasoning_effort"),
        }
    if kind == "ImageView":
        return {**base, "type": "imageView", "path": _local_path(raw.get("path"))}
    if kind == "ContextCompaction":
        return {**base, "type": "contextCompaction"}
    if kind == "Extension":
        name = _EXTENSIONS.get(string_of(raw.get("kind")))
        if name is None:
            return None  # clock.sleep and others: no card in the conversation
        extra = {key: value for key, value in raw.items() if key not in {"type", "kind", "id"}}
        return {**base, "type": name, **extra}
    # SubAgentActivity (the replay shows nothing for it) and whatever comes next.
    return None


def _command(base: dict[str, Any], raw: dict[str, Any]) -> dict[str, Any]:
    command = raw.get("command")
    return {
        **base, "type": "commandExecution",
        "command": shell_join(command) if isinstance(command, list) else string_of(command),
        "cwd": _local_path(raw.get("cwd")), "processId": raw.get("process_id"),
        "source": _camel(string_of(raw.get("source"))), "status": raw.get("status"),
        "aggregatedOutput": raw.get("aggregated_output") or None, "exitCode": raw.get("exit_code"),
        "durationMs": _duration_ms(raw.get("duration")),
    }


def _user_block(block: dict[str, Any]) -> dict[str, Any]:
    kind = string_of(block.get("type"))
    if kind == "image":
        return {"type": "image", "url": block.get("image_url"), "detail": block.get("detail")}
    if kind == "local_image":
        return {"type": "localImage", "path": block.get("path")}
    return block


def _file_changes(raw: Any) -> list[dict[str, Any]]:
    """`{path: {type, content | unified_diff, move_path}}` as the app server's list."""
    changes: list[dict[str, Any]] = []
    for path, change in object_of(raw).items():
        change = object_of(change)
        kind = string_of(change.get("type"))
        entry: dict[str, Any] = {"type": kind}
        if kind == "update":
            entry["move_path"] = change.get("move_path")
        diff = change.get("unified_diff") if kind == "update" else change.get("content")
        changes.append({"path": path, "kind": entry, "diff": string_of(diff)})
    # The core keeps them in a map (any order); the app server lists them by path.
    return sorted(changes, key=lambda change: change["path"])


def _duration_ms(value: Any) -> int | None:
    duration = object_of(value)
    secs, nanos = duration.get("secs"), duration.get("nanos")
    if type(secs) is not int or type(nanos) is not int:
        return None
    return secs * 1000 + nanos // 1_000_000


def _seconds(value: Any) -> int | None:
    return value // 1000 if type(value) is int and value > 0 else None


def _camel(name: str) -> str | None:
    head, *rest = name.split("_")
    return head + "".join(part.capitalize() for part in rest) if head else None


def _local_path(value: Any) -> str | None:
    """A path the rollout may write as a `file://` URL."""
    text = string_of(value)
    if text.startswith("file://"):
        return unquote(urlparse(text).path)
    return text or None


def shell_join(arguments: list[Any]) -> str:
    """The command line as Codex shows it: shell-quoted arguments joined by spaces."""
    return " ".join(_quote(argument) for argument in map(str, arguments))


def _quote(argument: str) -> str:
    """Shell quoting the way the Codex CLI writes it (checked against its replay):
    single quotes by default, double quotes when that is shorter."""
    if not argument:
        return "''"
    if _SAFE_ARGUMENT.fullmatch(argument):
        return argument
    single, double = _quote_from(argument, single=True), _quote_from(argument, single=False)
    return single if len(single) <= len(double) else double


def _quote_from(argument: str, *, single: bool) -> str:
    """Quote `argument` starting in single or double quotes, switching when a
    character cannot be written in the current kind. A run of single quotes opened
    from inside double quotes (for `!`, `^`, `$` or a backtick) is split again at
    each `^`."""
    out = ["'" if single else '"']
    opened_inside = False
    for char in argument:
        if single:
            if char == "'":
                out.append("'\"'")
                single = False
            elif char == "\\":
                out.append("'\"\\\\")
                single = False
            elif opened_inside and char == "^":
                out.append("''" + char)
            else:
                out.append(char)
        elif char in _SPECIAL_IN_DOUBLE:
            out.append("\"'" + char)
            single = opened_inside = True
        elif char in '"\\':
            out.append("\\" + char)
        else:
            out.append(char)
    out.append("'" if single else '"')
    return "".join(out)
