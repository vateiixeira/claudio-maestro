"""Line counts for Codex file changes, including edits pruned from the conversation."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from claudio_maestro.conversation import ToolItem

CODEX_EDIT = "Codex: alterações em arquivos"
type FileCounts = dict[Path, list[int] | None]
type PatchOrder = tuple[tuple[Path, bool], ...]


def _codex_patch_entries(changes: Any) -> Iterable[tuple[Any, dict[str, Any]]]:
    if isinstance(changes, list):
        for change in changes:
            if isinstance(change, dict):
                yield change.get("path"), change
    elif isinstance(changes, dict):
        for path, change in changes.items():
            if isinstance(change, dict):
                yield path, change


def _codex_counts(kind: Any, diff: Any) -> tuple[int, int] | None:
    if not isinstance(diff, str) or "…[cortado " in diff:
        return None
    lines = diff.splitlines()
    if kind == "add":
        return len(lines), 0
    if kind == "delete":
        return 0, len(lines)
    if kind == "update":
        start = next((i for i, line in enumerate(lines) if line.startswith("@@ ")), None)
        if start is not None:
            return (
                sum(line.startswith("+") for line in lines[start:]),
                sum(line.startswith("-") for line in lines[start:]),
            )
    return None


def _completed_patches(
    data: dict[str, Any],
    result: Any,
    streaming: bool,
    path_of: Callable[[str], Path],
) -> dict[Path, tuple[int, int] | None]:
    if streaming or not isinstance(result, dict) or result.get("is_error") is not False:
        return {}
    # Completion can repeat the input patch, supply a fuller patch, or just return text.
    patches: dict[Path, tuple[int, int] | None] = {}
    for changes in (data.get("changes"), result.get("content")):
        for raw, change in _codex_patch_entries(changes):
            kind = change.get("kind")
            move = kind.get("move_path") if isinstance(kind, dict) else change.get("move_path")
            raw = move or raw
            if not isinstance(raw, str) or not raw or "\x00" in raw:
                continue
            path = path_of(raw)
            action = kind.get("type") if isinstance(kind, dict) else kind or change.get("type")
            diff = change.get("diff", change.get("unified_diff", change.get("content")))
            counts = _codex_counts(action, diff)
            if counts is not None or path not in patches:
                # The latest known patch must win even if an alias resolves to this path later.
                patches.pop(path, None)
                patches[path] = counts
    return patches


def _add_counts(files: FileCounts, path: Path, counts: Sequence[int] | None) -> None:
    if counts is None:
        files[path] = None
    elif path not in files:
        files[path] = list(counts)
    elif (current := files[path]) is not None:
        current[0] += counts[0]
        current[1] += counts[1]


class CodexEdits:
    """Remember only paths and line counts after the original tool cards are discarded."""

    def __init__(self) -> None:
        self._files: FileCounts = {}
        self._multi_file: dict[PatchOrder, FileCounts] = {}

    def remember(self, item: ToolItem) -> None:
        if item.name != CODEX_EDIT:
            return
        # Keep relative paths relative and defer filesystem lookups until /changes.
        patches = _completed_patches(item.input, item.result, item.streaming, Path)
        files = self._files
        if len(patches) > 1:
            # Group calls that will select the same winner for any given set of aliases.
            order = tuple((path, counts is not None) for path, counts in patches.items())
            files = self._multi_file.setdefault(order, {})
        for path, counts in patches.items():
            _add_counts(files, path, counts)

    def counts(self, cwd: Path) -> FileCounts:
        resolved: dict[Path, Path] = {}

        def resolve(path: Path) -> Path:
            if path not in resolved:
                resolved[path] = Path(os.path.realpath(cwd / path))
            return resolved[path]

        files: FileCounts = {}
        for path, counts in self._files.items():
            _add_counts(files, resolve(path), counts)
        for group in self._multi_file.values():
            patches: FileCounts = {}
            for raw, counts in group.items():
                path = resolve(raw)
                if counts is not None or path not in patches:
                    patches[path] = counts
            for path, counts in patches.items():
                _add_counts(files, path, counts)
        return files


def include_codex_edits(files: FileCounts, items: Iterable[dict[str, Any]], cwd: Path) -> None:
    def resolve(raw: str) -> Path:
        return Path(os.path.realpath(cwd / raw))

    for item in items:
        if item.get("type") != "tool" or item.get("name") != CODEX_EDIT:
            continue
        patches = _completed_patches(
            item.get("input") or {}, item.get("result"), bool(item.get("streaming")), resolve,
        )
        for path, counts in patches.items():
            _add_counts(files, path, counts)
