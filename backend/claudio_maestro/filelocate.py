"""Where a path cited in a reply is, when it does not open as written.

A conversation of a folder with several repositories writes paths from the top of one of
them (`backend/api.py` for `web/backend/api.py`), and a path inside a worktree outlives the
worktree. The search never leaves the registered project the conversation started in, and
what it returns is only a name: opening it goes through the validation of the file routes.
"""

import asyncio
import logging
import os
import posixpath
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from claudio_maestro.filesearch import LIST_SECONDS, FileIndex, FileSearchError
from claudio_maestro.gitinfo import discover
from claudio_maestro.security import PathNotAllowedError, is_within, resolve_within

logger = logging.getLogger(__name__)

MAX_CANDIDATES = 50
MAX_ENTRIES = 1000
# Matches checked on disk before the answer is cut: a name like `__init__.py` is everywhere.
MAX_CHECKED = 2000

DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_WORKTREE = re.compile(r"^(?:.*/)?(?:\.claude/worktrees|\.worktrees)/[^/]+/(.+)$")

EntryType = Literal["file", "directory"]


@dataclass(frozen=True)
class Entry:
    path: str
    relative: str
    type: EntryType


@dataclass(frozen=True)
class Location:
    kind: Literal["file", "directory", "missing", "outside"]
    path: str | None = None
    entries: list[Entry] = field(default_factory=list)
    candidates: list[Entry] = field(default_factory=list)
    total: int = 0


def _wanted(raw: str) -> str | None:
    """The tail to look for: `raw` without `.`, `..` and the worktree it was in. None when
    there is nothing to look for (an absolute path is already the whole answer)."""
    path = posixpath.normpath(raw)
    if match := _WORKTREE.match(path):
        path = match[1]
    if path.startswith(("/", "../")) or path in (".", ".."):
        return None
    return path


def _encodable(name: str) -> bool:
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:  # a name that is not UTF-8 cannot travel in JSON
        return False
    return True


def _list_directory(folder: Path) -> Location:
    """`folder` is already resolved and validated; O_NOFOLLOW refuses a link swapped in later."""
    try:
        fd = os.open(folder, DIRECTORY_FLAGS)
    except OSError:
        return Location("missing")
    try:
        with os.scandir(fd) as found:
            names = [(not _is_dir(entry), entry.name) for entry in found if _encodable(entry.name)]
    except OSError:
        return Location("missing")
    finally:
        os.close(fd)
    names.sort(key=lambda item: (item[0], item[1].casefold(), item[1]))
    entries = [
        Entry(str(folder / name), name, "file" if is_file else "directory")
        for is_file, name in names[:MAX_ENTRIES]
    ]
    return Location("directory", str(folder), entries=entries, total=len(names))


def _is_dir(entry: os.DirEntry[str]) -> bool:
    try:
        return entry.is_dir()
    except OSError:
        return False


def _pick(root: Path, repos: list[Path], listing: list[str], wanted: str) -> Location:
    suffix = "/" + wanted
    # The top of each repository first: it also finds what git ignores, which is not in the listing.
    direct = [repo / wanted for repo in repos]
    listed = [path for path in listing if path == wanted or path.endswith(suffix)]
    listed.sort(key=lambda path: (path.count("/"), path))
    found: dict[Path, Entry] = {}
    for candidate in [*direct, *(root / path for path in listed[:MAX_CHECKED])]:
        try:
            target = resolve_within(candidate, [root])
            kind: EntryType = "directory" if target.is_dir() else "file"
            if target in found or not (kind == "directory" or target.is_file()):
                continue
        except (OSError, PathNotAllowedError):
            continue
        relative = target.relative_to(root).as_posix()
        if _encodable(relative):
            found[target] = Entry(str(target), relative, kind)
    candidates = sorted(found.values(), key=lambda entry: (entry.relative.count("/"), entry.relative))
    return Location("missing", candidates=candidates[:MAX_CANDIDATES], total=len(candidates))


async def locate(
    raw: str, target: Path, folder: Path, roots: list[Path], files: FileIndex,
) -> Location:
    """`raw` as cited, `target` its validated resolution, `folder` where the conversation started."""
    if await asyncio.to_thread(target.is_dir):
        return await asyncio.to_thread(_list_directory, target)
    if await asyncio.to_thread(target.is_file):
        return Location("file", str(target))
    wanted = _wanted(raw)
    if wanted is None:
        return Location("missing")

    def containing() -> list[Path]:
        # A project can be inside another one: the closest first.
        found = {root.resolve() for root in roots if is_within(folder, root)}
        return sorted(found, key=lambda root: len(root.parts), reverse=True)

    async def listing(root: Path, max_age: float) -> list[str]:
        try:
            return await files.paths(root, max_age=max_age)
        except FileSearchError:
            logger.warning("Arquivos de %s não listados; busca só no topo dos repositórios", root, exc_info=True)
            return []

    projects = await asyncio.to_thread(containing)
    # The file may have been written after the listing was cached: a miss is only final on a new one.
    for max_age in (LIST_SECONDS, 0):
        for root in projects:
            repos = await asyncio.to_thread(discover, root)
            location = await asyncio.to_thread(_pick, root, repos, await listing(root, max_age), wanted)
            if location.total:
                return location
    return Location("missing")
