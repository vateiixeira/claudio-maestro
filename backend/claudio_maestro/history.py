"""History index: keeps the `sessions` table in sync with the SDK's saved conversations.

For each project, `list_sessions(directory=...)` is called for the project folder
and for every git repository found inside it (up to 3 levels). Each session is
attached to the registered project whose folder most specifically contains its
`cwd`. The history folders of each repository's git worktrees are listed too: the CLI
moves a transcript there when the session enters a worktree. For each session the table
records where its file lives (`history_dir`), its current worktree and its newest git
branch. Besides those, it only adds what the history lacks (project, finished, last
seen); the conversations themselves stay in `~/.claude/projects`.
"""

import asyncio
import base64
import binascii
import json
import logging
import os
import re
import sqlite3
import stat
import time
from collections.abc import Awaitable, Callable, Iterable
from contextlib import closing
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO

from claudio_maestro import botnotes, db
from claudio_maestro.conversation import (
    _TOOL_BLOCKS,
    TOOL_INPUT_STRING_LIMIT,
    _cut_strings,
    _media_marker,
    cap_content,
    omit_images,
    same_model,
    slim_details,
)
from claudio_maestro.plans import _plan_tool_paths
from claudio_maestro.projects import REGULAR_KIND, SCRATCH_KIND
from claudio_maestro.worktree import Worktree, current_worktree, parse_worktree_list

logger = logging.getLogger(__name__)

# list_sessions(directory) -> list of SDKSessionInfo-like objects.
ListSessions = Callable[[str], list[Any]]
# get_session_messages(session_id, directory) -> list of SessionMessage-like objects.
GetSessionMessages = Callable[[str, str], list[Any]]
# read_tool_results(session_id, directory) -> {tool_use_id: {content, is_error, details}}.
ReadToolResults = Callable[[str, str], dict[str, dict[str, Any]]]
OnChange = Callable[[set[str]], None]
# Called after a sync with the ids of projects whose sessions were added, changed or removed.
OnProjectsChanged = Callable[[set[int]], None]
# True when the app is using the session (it must not leave the index).
IsInUse = Callable[[str], bool]
# folder_signature(directory): changes when the directory's history folder changes; None: unknown.
FolderSignature = Callable[[str], Any]


@dataclass
class Transcript:
    """A session's saved conversation and metadata."""

    # SessionMessage-like entries of the main chain, as `get_session_messages` returns.
    messages: list[Any]
    # Results by tool_use_id, including results from other branches. In a window, only
    # visible calls have full results, plus launch metadata from older Bash/Monitor calls.
    tool_results: dict[str, dict[str, Any]]
    # Lines that could not be parsed (a partial last line being written does not count).
    skipped_lines: int = 0
    # uuids of `isCompactSummary` entries (the summary written when compacting).
    compact_uuids: set[str] = field(default_factory=set)
    # {tool_use_id: {started_at, ended_at}} in epoch seconds, from the entry timestamps, for
    # Agent/Task and Bash/Monitor calls. A moment the transcript does not say is left out.
    tool_times: dict[str, dict[str, int]] = field(default_factory=dict)
    # {uuid: epoch seconds} of the user and assistant entries that have a timestamp.
    entry_times: dict[str, int] = field(default_factory=dict)
    # {tool_use_id (or task_id if absent): {status, at, task_id, summary}} from
    # `<task-notification>` texts: how each background subagent or command ended,
    # the latest notification of the call winning.
    # `status` is the CLI's word (completed, failed, killed...), `at` epoch seconds or None.
    task_endings: dict[str, dict[str, Any]] = field(default_factory=dict)
    # {task_id: epoch seconds} of the latest SendMessage that resumed that subagent.
    task_resumes: dict[str, int] = field(default_factory=dict)
    # {tool_use_id: model} of the subagents, from the files next to the session file
    # (`<session>/subagents/agent-*.jsonl` and `.meta.json`).
    subagent_models: dict[str, str] = field(default_factory=dict)
    # {tool_use_id: name} of Bash background / Monitor launches across the entire file.
    # Separate from the visible chain: compaction must not erase a still-running command.
    # No command input, message text or old tool card is retained here.
    background_launches: dict[str, str] = field(default_factory=dict)
    # The model swaps the CLI made by itself, in file order: {after (uuid of the message they
    # follow), at, subtype, data (the fields under the names the live stream gives them)}.
    model_switches: list[dict[str, Any]] = field(default_factory=list)
    # The models the last swap of the whole session went through, from the one it left to the one
    # it fell to ([] when never swapped). Read from the entire file: neither compaction nor the
    # display limit hides it.
    model_chain: list[str] = field(default_factory=list)
    truncated: bool = False
    # The last plan link on the SDK chain, including messages before the window.
    last_plan_ref: str | None = None


# read_transcript(session_id, directory) -> Transcript, or None when there is no file.
ReadTranscript = Callable[[str, str], Transcript | None]
# read_edits(session_id, directory) -> [{tool_use_id, name, file_path, added, removed}].
ReadEdits = Callable[[str, str], list[dict[str, Any]]]

EDIT_TOOLS = frozenset({"Edit", "MultiEdit", "Write", "NotebookEdit"})
_TRANSCRIPT_TYPES = frozenset({"user", "assistant", "progress", "system", "attachment"})
_MODEL_SWITCH_SUBTYPES = frozenset(
    {"model_refusal_fallback", "model_refusal_no_fallback", "model_fallback"}
)
# Field of a model swap in the file -> in the live stream.
_MODEL_SWITCH_FIELDS = {
    "uuid": "uuid",
    "scope": "scope",
    "originalModel": "original_model",
    "fallbackModel": "fallback_model",
    "apiRefusalCategory": "api_refusal_category",
    "retractedMessageUuids": "retracted_message_uuids",
}

TITLE_MAX_LENGTH = 80
TEXT_MAX_LENGTH = 500
UNTITLED = "Sessão sem título"
# Title of a session created in the app before its first message (sessions.DEFAULT_TITLE).
DEFAULT_APP_TITLE = "Nova sessão"
REPO_MAX_DEPTH = 3
REPO_MAX_COUNT = 50
IGNORED_DIRS = frozenset({"node_modules", ".venv", "venv", "vendor", "dist", "build", "target"})
DEFAULT_SYNC_INTERVAL = 60.0


def sdk_list_sessions(directory: str) -> list[Any]:
    import claude_agent_sdk

    # Worktrees are listed by the index itself (through run_git), folder by folder.
    return claude_agent_sdk.list_sessions(directory=directory, include_worktrees=False)


def worktree_probe(directory: str) -> tuple[bool, int | None]:
    """(ask git, cache key) for a directory's worktree list. Blocking: two `stat`s.

    No `.git`, or a `.git` folder without `worktrees/`: there is none, git is not
    asked. A `.git` folder with `worktrees/`: git adds and removes entries there
    when worktrees are added, removed or pruned, so its mtime is the cache key. A
    `.git` file (the directory is itself a linked worktree): asked every time.
    """
    git = Path(directory) / ".git"
    try:
        if git.is_dir():
            return True, (git / "worktrees").stat().st_mtime_ns
        return git.exists(), None
    except FileNotFoundError:
        return False, None
    except OSError:
        return True, None


async def git_worktrees(repo: Path) -> list[str] | None:
    """Linked worktrees of `repo`, its own folder left out. None on any git failure
    (an empty list means git answered and there are none)."""
    from claudio_maestro import gitinfo  # gitinfo imports this module

    try:
        code, out, _ = await gitinfo.run_git(repo, "worktree", "list", "--porcelain")
    except gitinfo.GitError:
        logger.warning("Não foi possível listar as worktrees de %s", repo)
        return None
    if code != 0:
        return None
    own = os.path.realpath(repo)
    return [path for path in parse_worktree_list(out) if os.path.realpath(path) != own]


def sdk_get_session_messages(session_id: str, directory: str) -> list[Any]:
    import claude_agent_sdk

    return claude_agent_sdk.get_session_messages(session_id, directory=directory)


def _session_file(session_id: str, directory: str) -> Path | None:
    try:
        from claude_agent_sdk._internal.sessions import _resolve_session_file_path
    except ImportError:
        logger.warning("SDK sem _resolve_session_file_path")
        return None
    return _resolve_session_file_path(session_id, directory)


def sdk_session_file(session_id: str, directory: str) -> Path | None:
    """Path of the session's `.jsonl`, resolved as the SDK reads it (None if unknown)."""
    return _session_file(session_id, directory)


def sdk_session_file_mtime(session_id: str, directory: str) -> float | None:
    """Modification time of the session's `.jsonl`, resolved as the SDK reads it."""
    path = _session_file(session_id, directory)
    if path is None:
        return None
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def sdk_session_file_exists(session_id: str, directory: str) -> bool | None:
    """Whether the session's `.jsonl` exists; None when the SDK cannot tell."""
    try:
        from claude_agent_sdk._internal.sessions import _resolve_session_file_path
    except ImportError:
        return None
    try:
        path = _resolve_session_file_path(session_id, directory)
        return path is not None and path.is_file()
    except Exception:
        logger.exception("Falha ao procurar o arquivo da sessão %s", session_id)
        return None


def sdk_read_tool_results(session_id: str, directory: str) -> dict[str, dict[str, Any]]:
    """Every tool result in the session's transcript, read-only.

    `get_session_messages` follows a single `parentUuid` chain and drops the
    results of parallel tool calls, and it does not expose `toolUseResult`. The
    file path comes from the SDK's own resolution (private helper; if it goes
    away, nothing is completed).
    """
    path = _session_file(session_id, directory)
    return {} if path is None else read_tool_results_file(path)


def read_tool_results_file(path: Path) -> dict[str, dict[str, Any]]:
    """Tool results of every branch of a `.jsonl` transcript, by `tool_use_id`."""
    results: dict[str, dict[str, Any]] = {}
    with path.open(encoding="utf-8", errors="replace") as file:
        for line in file:
            if '"tool_result"' not in line:
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            _collect_tool_results(entry, results)
    return results


def _tool_result_blocks(entry: Any) -> tuple[list[dict[str, Any]], Any]:
    """(tool_result blocks, toolUseResult) of a user entry."""
    if not isinstance(entry, dict) or entry.get("type") != "user":
        return [], None
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return [], None
    blocks = [
        b for b in content
        if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("tool_use_id")
    ]
    return blocks, entry.get("toolUseResult")


def _collect_tool_results(entry: Any, results: dict[str, dict[str, Any]]) -> None:
    blocks, details = _tool_result_blocks(entry)
    for block in blocks:
        results[block["tool_use_id"]] = {
            "content": cap_content(omit_images(block.get("content"))),
            "is_error": block.get("is_error"),
            # One entry per result in practice; with several, details are ambiguous.
            "details": details if isinstance(details, dict) and len(blocks) == 1 else None,
        }


_TIMED_TOOLS = frozenset({"Agent", "Task", "Bash", "Monitor"})


def _epoch_seconds(value: Any) -> int | None:
    """An entry's ISO `timestamp` as epoch seconds; None when missing or unreadable."""
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return int(moment.timestamp())


ACTIVITY_TAIL_BYTES = 256 * 1024


def last_entry_at(path: Path, tail_bytes: int = ACTIVITY_TAIL_BYTES) -> int | None:
    """Time (epoch seconds) of the newest dated entry in the last `tail_bytes` of a transcript.

    When its process exits, the CLI appends undated lines (`last-prompt`, `cost-state`) and the
    file's mtime moves, although nothing happened in the conversation: the app closes an idle
    client 30 minutes after the turn. None when the file is unreadable or the tail has no date.
    """
    try:
        with open(path, "rb") as file:
            file.seek(0, os.SEEK_END)
            start = max(0, file.tell() - tail_bytes)
            file.seek(start)
            data = file.read()
    except OSError:
        return None
    lines = data.split(b"\n")
    if start > 0:
        lines = lines[1:]  # cut by the tail
    for raw in reversed(lines):
        if not raw.strip():
            continue
        try:
            entry = json.loads(raw)
        except (ValueError, RecursionError):  # a line too nested is not read either
            continue
        if isinstance(entry, dict):
            moment = _epoch_seconds(entry.get("timestamp"))
            if moment is not None:
                return moment
    return None


def _activity(mtime: int, entry_at: int | None) -> int:
    """The conversation's last activity: its newest dated entry, never after the file's mtime."""
    return mtime if entry_at is None else min(mtime, entry_at)


def _collect_background_launches(entry: dict[str, Any], launches: dict[str, str]) -> None:
    if entry.get("type") != "assistant":
        return
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return
    for block in content:
        if not isinstance(block, dict) or block.get("type") != "tool_use":
            continue
        tool_id, name, input_ = block.get("id"), block.get("name"), block.get("input")
        if not isinstance(tool_id, str) or not isinstance(input_, dict):
            continue
        if name == "Monitor" or (name == "Bash" and input_.get("run_in_background") is True):
            launches[tool_id] = name


def _collect_tool_times(entry: dict[str, Any], times: dict[str, dict[str, int]]) -> None:
    """Note when a subagent or command call was made and when its result came back."""
    stamp = _epoch_seconds(entry.get("timestamp"))
    if stamp is None:
        return
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return
    for block in content:
        if not isinstance(block, dict):
            continue
        if (
            entry.get("type") == "assistant"
            and block.get("type") == "tool_use"
            and block.get("name") in _TIMED_TOOLS
            and isinstance(block.get("id"), str)
        ):
            times.setdefault(block["id"], {})["started_at"] = stamp
        elif entry.get("type") == "user" and block.get("type") == "tool_result":
            tool_use_id = block.get("tool_use_id")
            if tool_use_id in times:
                times[tool_use_id]["ended_at"] = stamp


_NOTIFICATION = re.compile(r"<task-notification>(.*?)(?:</task-notification>|\Z)", re.DOTALL)


def _notification_tag(text: str, tag: str) -> str | None:
    match = re.search(rf"<{tag}>(.*?)</{tag}>", text, re.DOTALL)
    return match.group(1).strip() if match else None


def _notification_texts(entry: dict[str, Any]) -> list[str]:
    """Texts of an entry that carry a `<task-notification>`: the queued command, the user
    message the CLI writes for it, or the queued attachment. A user message that only
    quotes one in the middle of other text does not count."""
    kind = entry.get("type")
    if kind == "queue-operation":
        # `remove` repeats an `enqueue` already seen.
        content = entry.get("content")
        return [content] if entry.get("operation") == "enqueue" and isinstance(content, str) else []
    if kind == "attachment":
        attachment = entry.get("attachment")
        prompt = attachment.get("prompt") if isinstance(attachment, dict) else None
        return [prompt] if isinstance(prompt, str) else []
    if kind == "user":
        message = entry.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, str):
            return [content]
        if isinstance(content, list):
            return [
                block["text"] for block in content
                if isinstance(block, dict) and block.get("type") == "text"
                and isinstance(block.get("text"), str)
            ]
    return []


def _collect_task_endings(entry: dict[str, Any], endings: dict[str, dict[str, Any]]) -> None:
    """Note how a background task ended, from the `<task-notification>` the CLI writes."""
    stamp = _epoch_seconds(entry.get("timestamp"))
    for text in _notification_texts(entry):
        if not text.lstrip().startswith("<task-notification>"):
            continue
        for match in _NOTIFICATION.finditer(text):
            # The result of the task may hold anything, tags included.
            head = match.group(1).split("<result>", 1)[0]
            tool_use_id = _notification_tag(head, "tool-use-id")
            status = _notification_tag(head, "status")
            task_id = _notification_tag(head, "task-id")
            key = tool_use_id or task_id
            if not key or not status:
                continue
            before = endings.get(key)
            if before is not None and None not in (before["at"], stamp) and stamp < before["at"]:
                continue
            endings[key] = {
                "status": status,
                "at": stamp,
                "task_id": task_id,
                "summary": _notification_tag(head, "summary"),
            }


def _collect_stop_calls(entry: dict[str, Any], stop_calls: set[str]) -> None:
    """Note the ids of the model's TaskStop calls (their results come later in the file)."""
    if entry.get("type") != "assistant":
        return
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return
    for block in content:
        if (isinstance(block, dict) and block.get("type") == "tool_use"
                and block.get("name") == "TaskStop" and isinstance(block.get("id"), str)):
            stop_calls.add(block["id"])


def _collect_task_stops(
    entry: dict[str, Any], stop_calls: set[str], endings: dict[str, dict[str, Any]],
) -> None:
    """Note a task the model stopped: the CLI writes no `<task-notification>` for it, so
    the successful TaskStop result (`toolUseResult.task_id`) is the only record of the end."""
    blocks, details = _tool_result_blocks(entry)
    task_id = details.get("task_id") if isinstance(details, dict) else None
    if len(blocks) != 1 or not isinstance(task_id, str) or not task_id:
        return
    [block] = blocks
    if block["tool_use_id"] not in stop_calls or block.get("is_error"):
        return
    stamp = _epoch_seconds(entry.get("timestamp"))
    before = endings.get(task_id)
    if before is not None and None not in (before["at"], stamp) and stamp < before["at"]:
        return
    endings[task_id] = {"status": "stopped", "at": stamp, "task_id": task_id, "summary": None}


def _collect_task_resumes(entry: dict[str, Any], resumes: dict[str, int]) -> None:
    """Note when a SendMessage woke a subagent (`toolUseResult.resumedAgentId`)."""
    details = entry.get("toolUseResult")
    agent_id = details.get("resumedAgentId") if isinstance(details, dict) else None
    stamp = _epoch_seconds(entry.get("timestamp"))
    if isinstance(agent_id, str) and agent_id and stamp is not None:
        resumes[agent_id] = max(stamp, resumes.get(agent_id, stamp))


def _lines(path: Path):
    """(line, complete) for each non-blank line; `complete` is False for a last
    line without newline (possibly still being written)."""
    with path.open(encoding="utf-8", errors="replace") as file:
        for line in file:
            complete = line.endswith("\n")
            line = line.strip()
            if line:
                yield line, complete


SUBAGENT_MODEL_SCAN_LINES = 200
# Limits for reading the files of a subagent folder, which the CLI writes but anything can change.
SUBAGENT_FILES_MAX = 500
SUBAGENT_META_MAX_BYTES = 64 * 1024
SUBAGENT_TRANSCRIPT_BUDGET = 1024 * 1024
SUBAGENT_LINE_MAX_BYTES = 64 * 1024


def _open_regular(path: Path) -> int | None:
    """File descriptor of a regular file, never following a symlink (nor waiting on a FIFO);
    None for anything else. Checked after opening, so the file cannot change in between."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            return None
    except OSError:
        os.close(fd)
        return None
    return fd


def _is_real_dir(path: Path) -> bool:
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except OSError:
        return False


def _scratch_subfolders(folder: Path) -> list[str]:
    """First-level real subfolders (no symlinks) of the "Sem projeto" folder, by name."""
    return [
        str(entry)
        for entry in sorted(folder.iterdir(), key=lambda e: e.name)
        if _is_real_dir(entry)
    ]


def _read_small_json(path: Path) -> Any:
    """The JSON of a regular file of at most SUBAGENT_META_MAX_BYTES; None otherwise."""
    fd = _open_regular(path)
    if fd is None:
        return None
    with os.fdopen(fd, "rb") as file:
        data = file.read(SUBAGENT_META_MAX_BYTES + 1)
    if len(data) > SUBAGENT_META_MAX_BYTES:
        return None
    return json.loads(data.decode("utf-8", errors="replace"))


def _first_assistant_model(path: Path) -> str | None:
    """Model of the first real assistant message of a subagent's transcript, or None.
    Reads at most SUBAGENT_MODEL_SCAN_LINES lines and SUBAGENT_TRANSCRIPT_BUDGET bytes; a line
    longer than SUBAGENT_LINE_MAX_BYTES is skipped."""
    fd = _open_regular(path)
    if fd is None:
        return None
    spent = 0
    lines = 0
    with os.fdopen(fd, "rb") as file:
        while lines < SUBAGENT_MODEL_SCAN_LINES and spent < SUBAGENT_TRANSCRIPT_BUDGET:
            chunk = file.readline(SUBAGENT_LINE_MAX_BYTES + 1)
            if not chunk:
                break
            spent += len(chunk)
            if not chunk.endswith(b"\n") and len(chunk) > SUBAGENT_LINE_MAX_BYTES:
                # Too long: drop the rest of this line.
                while spent < SUBAGENT_TRANSCRIPT_BUDGET:
                    rest = file.readline(SUBAGENT_LINE_MAX_BYTES)
                    spent += len(rest)
                    if not rest or rest.endswith(b"\n"):
                        break
                lines += 1
                continue
            lines += 1
            if b'"assistant"' not in chunk:
                continue
            try:
                entry = json.loads(chunk.decode("utf-8", errors="replace"))
            except ValueError:
                continue
            if not isinstance(entry, dict) or entry.get("type") != "assistant":
                continue
            message = entry.get("message")
            model = message.get("model") if isinstance(message, dict) else None
            if isinstance(model, str) and model and model != "<synthetic>":
                return model
    return None


def read_subagent_models(session_file: Path) -> dict[str, str]:
    """{tool_use_id: model} of the subagents of a session. The model of the first message the
    subagent wrote wins; the `model` of its `.meta.json` (often an alias like "sonnet") is the
    fallback. Symlinks, special files, oversized files and odd content are left out, and no
    failure here reaches the caller: the history loads without the models."""
    models: dict[str, str] = {}
    session_dir = session_file.parent / session_file.stem
    folder = session_dir / "subagents"
    if not _is_real_dir(session_dir) or not _is_real_dir(folder):
        return models
    try:
        with os.scandir(folder) as it:
            metas = sorted(
                entry.name for entry in it
                if entry.name.startswith("agent-") and entry.name.endswith(".meta.json")
            )[:SUBAGENT_FILES_MAX]
    except OSError:
        return models
    for name in metas:
        try:
            meta = _read_small_json(folder / name)
            tool_use_id = meta.get("toolUseId") if isinstance(meta, dict) else None
            if not isinstance(tool_use_id, str) or not tool_use_id:
                continue
            model = _first_assistant_model(folder / (name.removesuffix(".meta.json") + ".jsonl"))
            if model is None and isinstance(meta.get("model"), str) and meta["model"]:
                model = meta["model"]
            if model is not None:
                models[tool_use_id] = model
        except Exception:  # noqa: BLE001  (RecursionError, bad bytes...: never drop the history)
            logger.warning("Não foi possível ler o subagente %s", folder / name, exc_info=True)
    return models


# Pictures of tool results, read on demand (`read_tool_result_image`).
TOOL_IMAGE_TYPES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp"})
TOOL_IMAGE_MAX_BYTES = 20 * 1024 * 1024  # decoded
# The longest line a lookup parses; longer ones are skipped unread. The CLI writes the base64 of a
# picture twice in the same line (`message.content` and `toolUseResult`), so room for two copies of
# the largest picture plus a margin for the rest of the entry. Memory per request, at the worst: the
# line (~56 MB), its parsed copy (~56 MB), the base64 string it picks (~27 MB) and the decoded bytes
# (20 MB), around 160-250 MB for a moment. Two pictures that big in one line do not fit: they get 404.
TOOL_IMAGE_LINE_MARGIN_BYTES = 64 * 1024
# What one lookup may read from the subagent files, altogether.
TOOL_IMAGE_SUBAGENT_BUDGET = 256 * 1024 * 1024


class ToolImageError(Exception):
    """The picture exists but cannot be served."""


class ToolImageTypeNotAllowed(ToolImageError):
    """Its media type is not one of TOOL_IMAGE_TYPES (SVG, for one, can carry script)."""


class ToolImageTooLarge(ToolImageError):
    """It is over TOOL_IMAGE_MAX_BYTES once decoded."""


def _bounded_lines(file: Any, spent: list[int]) -> Iterable[bytes]:
    """Complete lines of a binary file; one over the limit described above is skipped.
    `spent[0]` accumulates the bytes read."""
    limit = 2 * (TOOL_IMAGE_MAX_BYTES * 4 // 3 + 4) + TOOL_IMAGE_LINE_MARGIN_BYTES
    while True:
        chunk = file.readline(limit + 1)
        if not chunk:
            return
        spent[0] += len(chunk)
        if len(chunk) > limit and not chunk.endswith(b"\n"):
            while True:  # drop the rest of the line
                rest = file.readline(limit)
                spent[0] += len(rest)
                if not rest or rest.endswith(b"\n"):
                    break
            continue
        yield chunk


def _image_of_line(line: bytes, tool_use_id: str, index: int) -> tuple[bytes, str] | None:
    """The `index`-th image block of the tool_result `tool_use_id` in this line, decoded."""
    if tool_use_id.encode() not in line:
        return None
    try:
        entry = json.loads(line.decode("utf-8", errors="replace"))
    except (ValueError, RecursionError):
        return None
    blocks, _ = _tool_result_blocks(entry)
    for block in blocks:
        if block["tool_use_id"] != tool_use_id or not isinstance(block.get("content"), list):
            continue
        images = [b for b in block["content"] if isinstance(b, dict) and b.get("type") == "image"]
        if index >= len(images):
            continue
        source = images[index].get("source")
        if not isinstance(source, dict) or source.get("type") != "base64":
            return None
        media_type, data = source.get("media_type"), source.get("data")
        if not isinstance(data, str):
            return None
        if media_type not in TOOL_IMAGE_TYPES:
            raise ToolImageTypeNotAllowed(str(media_type))
        if len(data) * 3 // 4 > TOOL_IMAGE_MAX_BYTES + 2:
            raise ToolImageTooLarge(media_type)
        try:
            raw = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError):
            return None
        if len(raw) > TOOL_IMAGE_MAX_BYTES:
            raise ToolImageTooLarge(media_type)
        return raw, media_type
    return None


def _image_in_file(
    fd: int, tool_use_id: str, index: int, spent: list[int], budget: int | None
) -> tuple[bytes, str] | None:
    with os.fdopen(fd, "rb") as file:
        for line in _bounded_lines(file, spent):
            found = _image_of_line(line, tool_use_id, index)
            if found is not None:
                return found
            if budget is not None and spent[0] > budget:
                return None
    return None


def read_tool_result_image(
    session_file: Path, tool_use_id: str, index: int
) -> tuple[bytes, str] | None:
    """(bytes, media type) of the `index`-th image of the tool result `tool_use_id`, read from
    the session's `.jsonl` or, failing that, from `<session>/subagents/agent-*.jsonl`. None when
    nothing is found or the data is not valid base64. Raises ToolImageTypeNotAllowed or
    ToolImageTooLarge for a picture that exists but must not be served. `tool_use_id` is only
    compared with what the files say; it never becomes a path. Every file is opened with
    `_open_regular` (no symlinks, regular files only); the subagent folder holds at most
    SUBAGENT_FILES_MAX of them."""
    spent = [0]
    fd = _open_regular(session_file)
    if fd is None:
        return None
    try:
        found = _image_in_file(fd, tool_use_id, index, spent, None)
    except OSError:
        return None
    if found is not None:
        return found
    session_dir = session_file.parent / session_file.stem
    folder = session_dir / "subagents"
    if not _is_real_dir(session_dir) or not _is_real_dir(folder):
        return None
    try:
        with os.scandir(folder) as it:
            names = sorted(
                entry.name for entry in it
                if entry.name.startswith("agent-") and entry.name.endswith(".jsonl")
            )[:SUBAGENT_FILES_MAX]
    except OSError:
        return None
    spent = [0]
    for name in names:
        fd = _open_regular(folder / name)
        if fd is None:
            continue
        found = _image_in_file(fd, tool_use_id, index, spent, TOOL_IMAGE_SUBAGENT_BUDGET)
        if found is not None:
            return found
        if spent[0] > TOOL_IMAGE_SUBAGENT_BUDGET:
            return None
    return None


# A window uses the same descriptor to index lines and reload the selected payloads.
_LineLocation = tuple[int, int, int]  # offset, length in bytes, checksum
_CHAIN_FIELDS = (
    "uuid", "parentUuid", "type", "isSidechain", "teamName", "isMeta", "agentId",
    "sourceToolAssistantUUID", "timestamp", "isCompactSummary",
)
_BACKGROUND_ID_FIELDS = ("backgroundTaskId", "taskId")


@dataclass(slots=True)
class _ResultLocation:
    line: _LineLocation
    is_error: bool | None
    launch_ids: dict[str, str] | None


def _indexed_lines(file: BinaryIO) -> Iterable[tuple[str, bool, _LineLocation]]:
    offset = 0
    for raw in file:
        length = len(raw)
        line = raw.decode("utf-8", errors="replace").strip()
        if line:
            location = (offset, length, binascii.crc32(raw))
            yield line, raw.endswith(b"\n"), location
        offset += length


def _entry_blocks(entry: dict[str, Any]) -> list[Any]:
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    return content if isinstance(content, list) else []


def _index_entry(entry: dict[str, Any], location: _LineLocation) -> dict[str, Any]:
    """Project the fields the SDK needs for ordering and recovering parallel tool calls."""
    index = {key: entry[key] for key in _CHAIN_FIELDS if key in entry}
    index["_location"] = location
    subtype = entry.get("subtype")
    if isinstance(subtype, str) and subtype in _MODEL_SWITCH_SUBTYPES:
        index.update({key: entry[key] for key in _MODEL_SWITCH_FIELDS if key in entry})
        index["subtype"] = subtype

    message = entry.get("message")
    if isinstance(message, dict):
        content = _entry_blocks(entry)
        blocks = [
            {key: block[key] for key in ("type", "id", "tool_use_id", "name")
             if isinstance(block.get(key), str)}
            for block in content
            if isinstance(block, dict) and isinstance(block.get("type"), str)
            and (block["type"] in _TOOL_BLOCKS or block["type"] == "tool_result")
        ]
        message_id = message.get("id")
        if entry["type"] != "assistant" or not isinstance(message_id, str):
            message_id = None
        if blocks or message_id:
            index["message"] = {"id": message_id, "content": blocks}
        for path in _plan_tool_paths(
            block for block in content
            if isinstance(block, dict) and isinstance(block.get("name"), str)
        ):
            index["_plan_ref"] = path
    return index


def _index_results(
    entry: dict[str, Any], location: _LineLocation, index: dict[str, _ResultLocation],
) -> None:
    blocks, details = _tool_result_blocks(entry)
    launch_ids = None
    if len(blocks) == 1 and isinstance(details, dict):
        launch_ids = {
            key: details[key] for key in _BACKGROUND_ID_FIELDS if isinstance(details.get(key), str)
        } or None
    for block in blocks:
        tool_id = block["tool_use_id"]
        if isinstance(tool_id, str):
            is_error = block.get("is_error")
            index[tool_id] = _ResultLocation(
                location, bool(is_error) if is_error is not None else None, launch_ids,
            )


def _window_message(entry: dict[str, Any]) -> None:
    """Keep image markers and cap visible result text before retaining the message."""
    content = _entry_blocks(entry)
    for index, block in enumerate(content):
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if kind in ("image", "document"):
            content[index] = dict(_media_marker(block), omitted=True)
        elif kind == "tool_result":
            block["content"] = cap_content(omit_images(block.get("content")))
        elif isinstance(kind, str) and kind in _TOOL_BLOCKS and "input" in block:
            block["input"] = _cut_strings(block["input"], TOOL_INPUT_STRING_LIMIT)


def _read_window(
    file: BinaryIO,
    window: list[dict[str, Any]],
    result_index: dict[str, _ResultLocation],
    launches: dict[str, str],
) -> tuple[list[Any], dict[str, dict[str, Any]]]:
    from claude_agent_sdk._internal.sessions import _to_session_message

    call_names = {
        block["id"]: block.get("name") or ""
        for entry in window for block in _entry_blocks(entry)
        if entry["type"] == "assistant" and block["type"] in _TOOL_BLOCKS
        and isinstance(block.get("id"), str)
    }
    result_offsets: dict[_LineLocation, set[str]] = {}
    for tool_id in call_names.keys() & result_index.keys():
        location = result_index[tool_id].line
        result_offsets.setdefault(location, set()).add(tool_id)
    results = {
        tool_id: {
            "content": None, "is_error": result_index[tool_id].is_error,
            "details": result_index[tool_id].launch_ids,
        }
        for tool_id in (launches.keys() & result_index.keys()) - call_names.keys()
    }

    message_offsets = {entry["_location"]: entry["uuid"] for entry in window}
    messages = {}
    for location in sorted(message_offsets.keys() | result_offsets.keys()):
        offset, length, checksum = location
        file.seek(offset)
        raw = file.read(length)
        if len(raw) != length or binascii.crc32(raw) != checksum:
            raise ValueError("Histórico alterado durante a leitura")
        entry = json.loads(raw.decode("utf-8", errors="replace").strip())
        if not isinstance(entry, dict):
            raise ValueError("Histórico alterado durante a leitura")
        if location in message_offsets:
            if entry.get("uuid") != message_offsets[location]:
                raise ValueError("Histórico alterado durante a leitura")
            _window_message(entry)
            messages[location] = _to_session_message(entry)
        needed = result_offsets.get(location)
        if needed:
            blocks, details = _tool_result_blocks(entry)
            found = set()
            for block in blocks:
                tool_id = block["tool_use_id"]
                if not isinstance(tool_id, str) or tool_id not in needed:
                    continue
                found.add(tool_id)
                results[tool_id] = {
                    "content": cap_content(omit_images(block.get("content"))),
                    "is_error": block.get("is_error"),
                    "details": slim_details(call_names[tool_id], details)
                    if len(blocks) == 1 and isinstance(details, dict) else None,
                }
            if found != needed:
                raise ValueError("Histórico alterado durante a leitura")
    return [messages[entry["_location"]] for entry in window], results


def read_transcript_file(
    path: Path, *, with_subagents: bool = False, limit: int | None = None,
) -> Transcript:
    """Read a transcript, optionally materializing only the last SDK-chain messages.

    Both modes use the SDK's own chain helpers. The window holds only chain metadata
    while scanning, then retrieves message and tool result payloads by offset.
    """
    if limit is not None and limit > 0:
        with path.open("rb") as file:
            return _read_transcript(path, with_subagents, file=file, limit=limit)
    return _read_transcript(path, with_subagents)


def _read_transcript(
    path: Path, with_subagents: bool, *, file: BinaryIO | None = None, limit: int = 0,
) -> Transcript:
    from claude_agent_sdk._internal.sessions import (
        _build_conversation_chain,
        _is_visible_message,
        _to_session_message,
    )

    entries: list[dict[str, Any]] = []
    results: dict[str, dict[str, Any]] = {}
    times: dict[str, dict[str, int]] = {}
    entry_times: dict[str, int] = {}
    endings: dict[str, dict[str, Any]] = {}
    resumes: dict[str, int] = {}
    background_launches: dict[str, str] = {}
    stop_calls: set[str] = set()
    skipped = 0
    result_index: dict[str, _ResultLocation] = {}
    lines = _indexed_lines(file) if file is not None else (
        (line, complete, None) for line, complete in _lines(path)
    )
    for line, complete, location in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            if complete:
                skipped += 1
            continue
        if not isinstance(entry, dict):
            continue
        if '"tool_result"' in line:
            if location is None:
                _collect_tool_results(entry, results)
            else:
                _index_results(entry, location, result_index)
        if '"tool_use"' in line or '"tool_result"' in line:
            _collect_tool_times(entry, times)
        if '"tool_use"' in line:
            _collect_background_launches(entry, background_launches)
        if '"TaskStop"' in line:
            _collect_stop_calls(entry, stop_calls)
        if stop_calls and '"tool_result"' in line:
            _collect_task_stops(entry, stop_calls, endings)
        if "<task-notification>" in line:
            _collect_task_endings(entry, endings)
        if "resumedAgentId" in line:
            _collect_task_resumes(entry, resumes)
        if entry.get("type") in _TRANSCRIPT_TYPES and isinstance(entry.get("uuid"), str):
            entries.append(entry if location is None else _index_entry(entry, location))
            stamp = _epoch_seconds(entry.get("timestamp"))
            if stamp is not None and entry["type"] in ("user", "assistant"):
                entry_times[entry["uuid"]] = stamp
    linked = _build_conversation_chain(entries)
    chain = [e for e in linked if _is_visible_message(e)]
    switches = _model_switches(entries, linked, chain)
    truncated = file is not None and len(chain) > limit
    if file is not None:
        plan = next((e["_plan_ref"] for e in reversed(chain) if "_plan_ref" in e), None)
        chain = chain[-limit:]
        messages, results = _read_window(file, chain, result_index, background_launches)
    else:
        messages = [_to_session_message(e) for e in chain]
        plan = None
    return Transcript(
        messages=messages,
        tool_results=results,
        skipped_lines=skipped,
        compact_uuids={e["uuid"] for e in chain if e.get("isCompactSummary")},
        tool_times=times,
        entry_times=entry_times,
        task_endings=endings,
        task_resumes=resumes,
        background_launches=background_launches,
        subagent_models=read_subagent_models(path) if with_subagents else {},
        model_switches=switches,
        model_chain=_model_chain(entries),
        truncated=truncated,
        last_plan_ref=plan,
    )


def _model_switches(
    entries: list[dict[str, Any]], linked: list[Any], shown: list[Any]
) -> list[dict[str, Any]]:
    """The model swaps of the main conversation (see `Transcript.model_switches`). One hanging
    from a message of an abandoned branch, or of a subagent, is left out."""
    known = {e["uuid"] for e in entries}
    on_chain = {e["uuid"] for e in linked}
    visible = {e["uuid"] for e in shown}
    after: str | None = None
    found: list[dict[str, Any]] = []
    for entry in entries:
        uid = entry["uuid"]
        if uid in visible:
            after = uid
            continue
        subtype = entry.get("subtype")
        if (
            entry.get("type") != "system"
            or not isinstance(subtype, str)
            or subtype not in _MODEL_SWITCH_SUBTYPES
            or entry.get("isSidechain")
            or entry.get("teamName")
            or after is None
        ):
            continue
        parent = entry.get("parentUuid")
        if uid not in on_chain and parent not in on_chain and parent in known:
            continue
        on_chain.add(uid)
        found.append({
            "after": after,
            "at": _epoch_seconds(entry.get("timestamp")),
            "subtype": subtype,
            "data": {new: entry[old] for old, new in _MODEL_SWITCH_FIELDS.items() if old in entry},
        })
    return found


def _model_chain(entries: list[dict[str, Any]]) -> list[str]:
    """See `Transcript.model_chain`. A swap goes on the chain of the one before when it withdraws
    it (the same request refused again) or leaves the model that one fell to."""
    chain: list[str] = []
    previous = ""  # uuid of the last swap, compared by its first 24 characters like the CLI
    for entry in entries:
        original, fallback = entry.get("originalModel"), entry.get("fallbackModel")
        if (
            entry.get("type") != "system"
            or entry.get("subtype") != "model_refusal_fallback"
            or entry.get("isSidechain")
            or entry.get("teamName")
            or entry.get("scope") == "local"
            or not isinstance(original, str)
            or not isinstance(fallback, str)
        ):
            continue
        retracted = entry.get("retractedMessageUuids")
        withdraws = isinstance(retracted, list) and any(
            isinstance(uid, str) and uid[:24] == previous[:24] for uid in retracted
        )
        if chain and (withdraws or same_model(original, chain[-1])):
            chain.append(fallback)
        else:
            chain = [original, fallback]
        previous = entry["uuid"]
    return chain


def read_transcript_at(
    path: Path | None, *, with_subagents: bool = False, limit: int | None = None,
) -> Transcript | None:
    if path is None:
        return None
    try:
        return read_transcript_file(path, with_subagents=with_subagents, limit=limit)
    except FileNotFoundError:
        return None


def sdk_read_transcript(
    session_id: str, directory: str, *, limit: int | None = None,
) -> Transcript | None:
    """Read the session with the SDK's path and chain helpers.

    The public fallback is only used for complete reads. Its SDK functions
    load the entire file before applying any limit.
    """
    limited = limit is not None and limit > 0
    try:
        from claude_agent_sdk._internal.sessions import (  # noqa: F401
            _build_conversation_chain,
            _is_visible_message,
            _resolve_session_file_path,
            _to_session_message,
        )

        path = _session_file(session_id, directory)
    except Exception:
        if limited:
            raise
        logger.exception("Leitura direta do histórico indisponível; usando o SDK público")
        path = None
    if path is None and not limited:
        return _public_transcript(session_id, directory)
    return read_transcript_at(path, with_subagents=True, limit=limit)


def _public_transcript(session_id: str, directory: str) -> Transcript:
    return Transcript(
        messages=sdk_get_session_messages(session_id, directory),
        tool_results=sdk_read_tool_results(session_id, directory),
    )


def _patch_counts(details: Any) -> tuple[int, int] | None:
    patch = details.get("structuredPatch") if isinstance(details, dict) else None
    if not isinstance(patch, list):
        return None
    added = removed = 0
    for hunk in patch:
        lines = hunk.get("lines") if isinstance(hunk, dict) else None
        for text in lines or []:
            if isinstance(text, str) and text.startswith("+"):
                added += 1
            elif isinstance(text, str) and text.startswith("-"):
                removed += 1
    return added, removed


def read_edits_file(path: Path) -> list[dict[str, Any]]:
    """Edit tool calls of the whole transcript: name, path and +/- line counts
    (None without a patch). Only lines that can hold them are parsed."""
    edits: dict[str, dict[str, Any]] = {}
    counts: dict[str, tuple[int, int]] = {}
    for line, _complete in _lines(path):
        has_use = '"tool_use"' in line
        has_patch = '"structuredPatch"' in line
        if not has_use and not has_patch:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        if has_patch:
            blocks, details = _tool_result_blocks(entry)
            found = _patch_counts(details)
            if found is not None and len(blocks) == 1:
                counts[blocks[0]["tool_use_id"]] = found
        message = entry.get("message") if entry.get("type") == "assistant" else None
        content = message.get("content") if isinstance(message, dict) else None
        for block in content if isinstance(content, list) else []:
            if (
                not isinstance(block, dict) or block.get("type") != "tool_use"
                or block.get("name") not in EDIT_TOOLS or not block.get("id")
            ):
                continue
            data = block.get("input") if isinstance(block.get("input"), dict) else {}
            file_path = data.get("file_path") or data.get("notebook_path")
            if isinstance(file_path, str) and file_path:
                edits[block["id"]] = {"tool_use_id": block["id"], "name": block["name"],
                                      "file_path": file_path}
    return [
        {**edit, "added": counts[tid][0] if tid in counts else None,
         "removed": counts[tid][1] if tid in counts else None}
        for tid, edit in edits.items()
    ]


def sdk_read_edits(session_id: str, directory: str) -> list[dict[str, Any]]:
    path = _session_file(session_id, directory)
    if path is None:
        return []
    try:
        return read_edits_file(path)
    except FileNotFoundError:
        return []


# The tail of a session file is read in growing steps until an assistant line with usage shows up.
CONTEXT_TAIL_START = 64 * 1024
CONTEXT_TAIL_MAX = 4 * 1024 * 1024
_USAGE_TOKEN_FIELDS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")


def _context_from_line(line: str) -> dict[str, Any] | None:
    """`{used_tokens, model}` from one transcript line, or None if it has no usable usage."""
    if '"assistant"' not in line:
        return None
    try:
        entry = json.loads(line)
    except ValueError:
        return None
    if not isinstance(entry, dict) or entry.get("type") != "assistant":
        return None
    if entry.get("isSidechain"):
        return None  # a subagent's context, not the session's
    message = entry.get("message")
    usage = message.get("usage") if isinstance(message, dict) else None
    if not isinstance(usage, dict):
        return None
    model = message.get("model")
    if model == "<synthetic>":
        return None  # messages written by the CLI itself, with zeroed usage
    total = 0
    for name in _USAGE_TOKEN_FIELDS:
        value = usage.get(name, 0)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return None
        total += value
    if total <= 0:
        return None
    return {"used_tokens": total, "model": model if isinstance(model, str) else None}


def read_context_file(path: Path) -> dict[str, Any] | None:
    """Context size at the last assistant message of a `.jsonl` transcript.

    `used_tokens` is input + cache creation + cache read tokens of that message
    (what the model received). Only the tail of the file is read. None when the
    file is missing or has no such message.
    """
    try:
        with path.open("rb") as file:
            size = file.seek(0, os.SEEK_END)
            window = CONTEXT_TAIL_START
            while True:
                start = max(0, size - window)
                file.seek(start)
                data = file.read(size - start)
                lines = data.decode("utf-8", errors="replace").split("\n")
                if start > 0:
                    lines = lines[1:]  # the first line is probably cut in the middle
                for line in reversed(lines):
                    found = _context_from_line(line.strip()) if line.strip() else None
                    if found is not None:
                        return found
                if start == 0 or window >= CONTEXT_TAIL_MAX:
                    return None
                window *= 4
    except OSError:
        return None


def sdk_read_context(session_id: str, directory: str) -> dict[str, Any] | None:
    path = _session_file(session_id, directory)
    return None if path is None else read_context_file(path)


def sdk_get_session_info(session_id: str, directory: str) -> Any | None:
    import claude_agent_sdk

    return claude_agent_sdk.get_session_info(session_id, directory=directory)


def _history_folder(directory: str) -> Path | None:
    """The CLI history folder of a directory, resolved like the SDK does."""
    try:
        from claude_agent_sdk._internal.sessions import (
            _canonicalize_path,
            _find_project_dir,
        )
    except ImportError:
        return None
    return _find_project_dir(_canonicalize_path(directory))


def sdk_folder_signature(directory: str) -> Any:
    """Changes whenever a session file of the directory is added, removed or
    written: (folder mtime, file count, newest file mtime). One `scandir` with
    `stat`s, no file read. None when the folder is unknown."""
    folder = _history_folder(directory)
    if folder is None:
        return None
    try:
        count = 0
        newest = 0
        with os.scandir(folder) as entries:
            for entry in entries:
                if entry.name.endswith(".jsonl"):
                    count += 1
                    newest = max(newest, entry.stat().st_mtime_ns)
        return (folder.stat().st_mtime_ns, count, newest)
    except OSError:
        return None


def truncate_title(text: str) -> str:
    return " ".join(text.split())[:TITLE_MAX_LENGTH].rstrip()


def truncate_text(value: str | None) -> str | None:
    return value[:TEXT_MAX_LENGTH] if value else None


def session_title(info: Any) -> str:
    """Custom title, then the first prompt, then the summary, cut at 80 characters.

    In SDK 0.2.161 `summary` may be the last prompt, so it comes last.
    """
    for value in (info.custom_title, info.first_prompt, info.summary):
        # What a bot's turn carried before the words is not what the conversation is about.
        value = botnotes.strip_prefix(value)
        if value and value.strip():
            return truncate_title(value)
    return UNTITLED


def find_repositories(
    root: Path, max_depth: int = REPO_MAX_DEPTH, max_count: int | None = None
) -> list[Path]:
    """Subfolders of `root` (not `root` itself) that contain `.git`, up to `max_depth`
    below and at most `max_count` of them."""
    return scan_repositories(root, max_depth, max_count)[0]


def scan_repositories(
    root: Path, max_depth: int = REPO_MAX_DEPTH, max_count: int | None = None
) -> tuple[list[Path], bool]:
    """Like `find_repositories`, plus whether the scan was complete (no limit
    reached, no unreadable folder)."""
    if max_count is None:
        max_count = REPO_MAX_COUNT
    found: list[Path] = []
    complete = True

    def walk(folder: Path, depth: int) -> None:
        nonlocal complete
        if len(found) >= max_count:
            return
        try:
            children = sorted(os.scandir(folder), key=lambda entry: entry.name)
        except OSError:
            complete = False
            return
        for entry in children:
            name = entry.name
            if name.startswith(".") or name in IGNORED_DIRS:
                continue
            try:
                if not entry.is_dir(follow_symlinks=False):
                    continue
            except OSError:
                continue
            child = Path(entry.path)
            if len(found) >= max_count:
                return
            if (child / ".git").exists():
                found.append(child)
            if depth < max_depth:
                walk(child, depth + 1)

    walk(root, 1)
    if len(found) >= max_count:
        complete = False
        logger.warning(
            "Limite de %d repositórios atingido em %s; os demais ficam fora do histórico",
            max_count, root,
        )
    return found, complete


def _is_within(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def owner_project(cwd: str, projects: list[tuple[int, str]]) -> int | None:
    """Project whose folder most specifically contains `cwd`."""
    best: tuple[int, int] | None = None  # (path length, id)
    for project_id, path in projects:
        if _is_within(cwd, path) and (best is None or len(path) > best[0]):
            best = (len(path), project_id)
    return None if best is None else best[1]


def _seconds(ms: int | None) -> int | None:
    return None if ms is None else int(ms) // 1000


class HistoryIndex:
    def __init__(
        self,
        db_path: Path,
        list_sessions: ListSessions,
        *,
        on_change: OnChange | None = None,
        on_projects_changed: OnProjectsChanged | None = None,
        is_in_use: IsInUse | None = None,
        file_exists: Callable[[str, str], bool | None] | None = None,
        folder_signature: FolderSignature | None = None,
        list_worktrees: Callable[[Path], Awaitable[list[str] | None]] | None = None,
        session_file: Callable[[str, str], Path | None] | None = None,
        detect_worktree: Callable[[Path], tuple[bool, Worktree | None]] | None = None,
        ignored_dirs: Iterable[Path] = (),
        is_throwaway: Callable[[str], bool] | None = None,
    ) -> None:
        self._db_path = db_path
        # Ids of temporary copies of conversations (see `SessionManager.is_throwaway`):
        # their files are never registered, wherever they show up.
        self._is_throwaway = is_throwaway or (lambda session_id: False)
        # Sessions whose cwd is inside one of these folders never enter the index.
        self._ignored = tuple(str(Path(d).resolve()) for d in ignored_dirs)
        # A directory whose history folder did not change is not listed again.
        self._folder_signature = folder_signature or (lambda d: sdk_folder_signature(d))
        self._listings: dict[str, tuple[Any, list[Any]]] = {}
        self._list_sessions = list_sessions
        self._on_change = on_change
        self._on_projects_changed = on_projects_changed
        self._is_in_use = is_in_use or (lambda session_id: False)
        # Only a session whose file is confirmed gone leaves the index.
        self._file_exists = file_exists or sdk_session_file_exists
        self._list_worktrees = list_worktrees or git_worktrees
        # directory -> (`.git/worktrees` mtime, its linked worktrees)
        self._worktree_lists: dict[str, tuple[int, list[str]]] = {}
        self._session_file = session_file or sdk_session_file
        self._detect_worktree = detect_worktree or current_worktree
        # session id -> (last_modified seen, worktree detection, last dated entry): a file
        # read once per change.
        self._file_cache: dict[str, tuple[Any, tuple[bool, Worktree | None], int | None]] = {}
        self._lock = asyncio.Lock()

    @property
    def db_path(self) -> Path:
        return self._db_path

    @property
    def list_sessions(self) -> ListSessions:
        return self._list_sessions

    def update_session(
        self, session_id: str, mtime: int, info: Any | None, path: Path | None = None
    ) -> bool:
        """Refresh one indexed session from its file's mtime and, when given, its
        listing entry (title, summary) and its file (current worktree). Blocking:
        run it in a thread. True if the row changed."""
        worktree = self._detect_worktree(path) if path is not None else (False, None)
        activity = _activity(mtime, last_entry_at(path) if path is not None else None)
        with closing(db.connect(self._db_path)) as conn, db.transaction(conn):
            row = conn.execute(
                "SELECT project_id, cwd, history_dir, last_activity_at, file_modified_at,"
                " worktree_name, worktree_path FROM sessions WHERE session_id = ?", (session_id,),
            ).fetchone()
            if row is None:
                return False
            if info is not None:
                info = replace(info, last_modified=mtime * 1000)
                return self._upsert(
                    conn, info, row["project_id"], row["cwd"], row["history_dir"], worktree,
                    activity,
                ) is not False
            changed = False
            decided, found = worktree
            if decided:
                name, wpath = (found.name, found.path) if found else (None, None)
                if (row["worktree_name"], row["worktree_path"]) != (name, wpath):
                    conn.execute(
                        "UPDATE sessions SET worktree_name = ?, worktree_path = ?"
                        " WHERE session_id = ?",
                        (name, wpath, session_id),
                    )
                    changed = True
            if row["file_modified_at"] == mtime and row["last_activity_at"] >= activity:
                return changed
            conn.execute(
                "UPDATE sessions SET file_modified_at = ?,"
                " last_activity_at = MAX(last_activity_at, ?) WHERE session_id = ?",
                (mtime, activity, session_id),
            )
            return True

    async def sync_all(self) -> set[str]:
        return await self._sync(None)

    async def sync_project(self, project_id: int) -> set[str]:
        return await self._sync(project_id)

    async def run_periodic(self, interval: float) -> None:
        """Sync now, then every `interval` seconds."""
        while True:
            try:
                await self.sync_all()
            except Exception:
                logger.exception("Falha na sincronização do histórico")
            await asyncio.sleep(interval)

    async def _sync(self, only: int | None) -> set[str]:
        async with self._lock:
            with closing(db.connect(self._db_path)) as conn:
                projects = [
                    (row["id"], row["path"], row["kind"])
                    for row in conn.execute("SELECT id, path, kind FROM projects")
                ]
            targets = [p for p in projects if only is None or p[0] == only]
            # session_id -> (info, directory, fallback project for a cwd outside every project)
            listed: dict[str, tuple[Any, str, int | None]] = {}
            complete: set[int] = set()  # projects listed without failures
            for project_id, path, kind in targets:
                entries, ok = await self._list_project(path, kind)
                if ok:
                    complete.add(project_id)
                for info, directory, from_worktree in entries:
                    listed.setdefault(
                        info.session_id, (info, directory, project_id if from_worktree else None)
                    )
            candidates = self._missing_candidates(listed, complete)
            gone = await asyncio.to_thread(self._confirm_gone, candidates) if candidates else []
            details = await asyncio.to_thread(self._file_details, listed, only is None)
            changed, projects_changed = self._store(listed, gone, details)
        if changed and self._on_change is not None:
            self._on_change(changed)
        if projects_changed and self._on_projects_changed is not None:
            self._on_projects_changed(projects_changed)
        return changed

    async def _list_project(
        self, path: str, kind: str = REGULAR_KIND
    ) -> tuple[list[tuple[Any, str, bool]], bool]:
        """Sessions listed for the project and whether every listing succeeded.

        The third item is True for sessions found in a worktree's history folder:
        when their cwd is outside every project, they belong to this one.

        The built-in "Sem projeto" project (`scratch`) has no repositories or
        worktrees: each of its conversations lives in a first-level subfolder.
        """
        folder = Path(path)
        if not folder.is_dir():
            return [], False
        worktrees: list[str] = []
        if kind == SCRATCH_KIND:
            ok = True
            try:
                subfolders = await asyncio.to_thread(_scratch_subfolders, folder)
            except OSError:
                logger.exception("Falha ao listar as pastas de %s", path)
                subfolders, ok = [], False
            directories = [str(folder), *subfolders]
        else:
            try:
                repos, ok = await asyncio.to_thread(scan_repositories, folder)
            except Exception:
                logger.exception("Falha ao procurar repositórios em %s", path)
                repos, ok = [], False
            directories = [str(folder), *(str(repo) for repo in repos)]
            for directory in directories:
                try:
                    found = await self._worktrees_of(directory)
                except Exception:
                    logger.exception("Falha ao listar as worktrees de %s", directory)
                    continue  # without worktrees; the project stays complete
                worktrees.extend(w for w in found if w not in directories and w not in worktrees)
        result: list[tuple[Any, str, bool]] = []
        for directory, from_worktree in [
            *((d, False) for d in directories), *((w, True) for w in worktrees)
        ]:
            try:
                infos = await asyncio.to_thread(self._list_cached, directory)
            except Exception:
                logger.exception("Falha ao listar o histórico de %s", directory)
                if not from_worktree:
                    ok = False
                continue
            result.extend((info, directory, from_worktree) for info in infos)
        return result, ok

    async def _worktrees_of(self, directory: str) -> list[str]:
        """Linked worktrees of a directory; git is asked only when it can have any and,
        while `.git/worktrees` is unchanged, the last answer is reused."""
        ask, key = await asyncio.to_thread(worktree_probe, directory)
        if not ask:
            self._worktree_lists.pop(directory, None)
            return []
        cached = self._worktree_lists.get(directory)
        if key is not None and cached is not None and cached[0] == key:
            return cached[1]
        listed = await self._list_worktrees(Path(directory))
        if listed is None:  # git failed: none this time, and asked again next time
            self._worktree_lists.pop(directory, None)
            return []
        found = list(listed)
        if key is None:
            self._worktree_lists.pop(directory, None)
        else:
            self._worktree_lists[directory] = (key, found)
        return found

    def _list_cached(self, directory: str) -> list[Any]:
        """`list_sessions(directory)`, reused while the folder signature is the same."""
        try:
            signature = self._folder_signature(directory)
        except Exception:
            logger.exception("Falha ao conferir a pasta do histórico de %s", directory)
            signature = None
        cached = self._listings.get(directory)
        if signature is not None and cached is not None and cached[0] == signature:
            return cached[1]
        infos = list(self._list_sessions(directory))
        if signature is None:
            self._listings.pop(directory, None)
        else:
            self._listings[directory] = (signature, infos)
        return infos

    def _missing_candidates(
        self, listed: dict[str, tuple[Any, str, int | None]], complete: set[int]
    ) -> list[tuple[str, int, str]]:
        """Indexed sessions of `complete` projects absent from the listing."""
        if not complete:
            return []
        with closing(db.connect(self._db_path)) as conn:
            rows = conn.execute(
                "SELECT session_id, project_id, COALESCE(history_dir, cwd) AS cwd FROM sessions"
                " WHERE file_modified_at IS NOT NULL"
            ).fetchall()
        return [
            (row["session_id"], row["project_id"], row["cwd"])
            for row in rows
            if row["project_id"] in complete
            and row["session_id"] not in listed
            and not self._is_in_use(row["session_id"])
        ]

    def _confirm_gone(self, candidates: list[tuple[str, int, str]]) -> list[tuple[str, int]]:
        """Candidates whose file is confirmed missing. Runs in a thread."""
        gone = []
        for session_id, project_id, cwd in candidates:
            try:
                exists = self._file_exists(session_id, cwd)
            except Exception:
                logger.exception("Falha ao conferir o arquivo da sessão %s", session_id)
                exists = None
            if exists is False:
                gone.append((session_id, project_id))
        return gone

    def _file_details(
        self, listed: dict[str, tuple[Any, str, int | None]], prune: bool = False
    ) -> dict[str, tuple[tuple[bool, Worktree | None], int | None]]:
        """Worktree and last dated entry of each listed session, reading a file only
        when it changed. Runs in a thread.

        `prune` (a sync of every project) forgets the sessions that are no longer
        listed. A single-project sync lists only part of them, so it leaves the rest.
        """
        out: dict[str, tuple[tuple[bool, Worktree | None], int | None]] = {}
        for session_id, (info, directory, _) in listed.items():
            cached = self._file_cache.get(session_id)
            if cached is not None and cached[0] == info.last_modified:
                out[session_id] = (cached[1], cached[2])
                continue
            path: Path | None = None
            try:
                path = self._session_file(session_id, directory)
                result = self._detect_worktree(path) if path is not None else (False, None)
            except Exception:
                logger.exception("Falha ao ler a worktree da sessão %s", session_id)
                result = (False, None)
            entry_at = last_entry_at(path) if path is not None else None
            self._file_cache[session_id] = (info.last_modified, result, entry_at)
            out[session_id] = (result, entry_at)
        if prune:
            for session_id in self._file_cache.keys() - listed.keys():
                del self._file_cache[session_id]
        return out

    def _store(
        self,
        listed: dict[str, tuple[Any, str, int | None]],
        gone: list[tuple[str, int]],
        details: dict[str, tuple[tuple[bool, Worktree | None], int | None]] | None = None,
    ) -> tuple[set[str], set[int]]:
        """Write the listing. Returns changed session ids and changed project ids.

        Projects are read again inside the transaction: one removed meanwhile is
        skipped instead of failing the whole round. `gone` sessions (file confirmed
        missing before the transaction) leave the index.
        """
        changed: set[str] = set()
        projects_changed: set[int] = set()
        with closing(db.connect(self._db_path)) as conn, db.transaction(conn):
            projects = [
                (row["id"], row["path"]) for row in conn.execute("SELECT id, path FROM projects")
            ]
            current = {project_id for project_id, _ in projects}
            for session_id, (info, directory, fallback) in listed.items():
                if self._is_throwaway(session_id):
                    continue  # the only door new sessions found on disk go through
                cwd = info.cwd or directory
                if any(_is_within(cwd, ignored) for ignored in self._ignored):
                    continue  # the digest agent's own throwaway sessions
                # The session's own cwd decides; a worktree outside every project
                # belongs to the project whose repository listed it.
                project_id = owner_project(cwd, projects)
                if project_id is None and fallback in current:
                    project_id = fallback
                if project_id is None:
                    continue
                history_dir = directory if directory != cwd else None
                worktree, entry_at = (details or {}).get(session_id, ((False, None), None))
                modified = _seconds(info.last_modified)
                activity = None if modified is None else _activity(modified, entry_at)
                previous = self._upsert(
                    conn, info, project_id, cwd, history_dir, worktree, activity
                )
                if previous is not False:
                    changed.add(session_id)
                    projects_changed.add(project_id)
                    if isinstance(previous, int) and previous != project_id:
                        projects_changed.add(previous)
            for session_id, project_id in gone:
                # It may have been opened while the files were checked.
                if project_id not in current or self._is_in_use(session_id):
                    continue
                cursor = conn.execute(
                    "DELETE FROM sessions WHERE session_id = ? AND project_id = ?",
                    (session_id, project_id),
                )
                if cursor.rowcount:
                    changed.add(session_id)
                    projects_changed.add(project_id)
        return changed, projects_changed

    @staticmethod
    def _upsert(
        conn: sqlite3.Connection,
        info: Any,
        project_id: int,
        cwd: str,
        history_dir: str | None = None,
        worktree: tuple[bool, Worktree | None] = (False, None),
        activity: int | None = None,
    ) -> bool | int | None:
        """False when nothing changed; otherwise the previous project id (None if new).

        `activity` is the conversation's last activity (see `_activity`); the file's
        mtime when not given.
        """
        modified = _seconds(info.last_modified) or int(time.time())
        activity = modified if activity is None else min(activity, modified)
        created = _seconds(info.created_at) or modified
        summary = truncate_text(botnotes.strip_prefix(info.summary))
        first_prompt = truncate_text(botnotes.strip_prefix(info.first_prompt))
        title = session_title(info)
        branch = getattr(info, "git_branch", None)
        decided, found = worktree
        row = conn.execute(
            "SELECT project_id, title, title_custom, summary, first_prompt,"
            " last_activity_at, file_modified_at, history_dir, git_branch, worktree_name,"
            " worktree_path FROM sessions WHERE session_id = ?",
            (info.session_id,),
        ).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO sessions (session_id, project_id, cwd, title, created_at,"
                " last_activity_at, last_seen_at, finished, summary, first_prompt,"
                " file_modified_at, history_dir, git_branch, worktree_name, worktree_path)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?)",
                (info.session_id, project_id, cwd, title, created, activity, modified,
                 summary, first_prompt, modified, history_dir, branch,
                 found.name if found else None, found.path if found else None),
            )
            return None
        changes: dict[str, Any] = {
            "project_id": project_id,
            "summary": summary,
            "first_prompt": first_prompt,
            "file_modified_at": modified,
            "last_activity_at": max(row["last_activity_at"], activity),
            "history_dir": history_dir,
        }
        if branch:
            changes["git_branch"] = branch
        if decided:
            changes["worktree_name"] = found.name if found else None
            changes["worktree_path"] = found.path if found else None
        # A title already set only changes for a new custom title from the CLI.
        if not row["title_custom"]:
            custom = info.custom_title and info.custom_title.strip()
            if custom:
                changes["title"] = truncate_title(custom)
            elif row["title"] in (UNTITLED, DEFAULT_APP_TITLE):
                changes["title"] = title
        changes = {key: value for key, value in changes.items() if row[key] != value}
        if not changes:
            return False
        assignments = ", ".join(f"{column} = ?" for column in changes)
        conn.execute(
            f"UPDATE sessions SET {assignments} WHERE session_id = ?",
            (*changes.values(), info.session_id),
        )
        return row["project_id"]
