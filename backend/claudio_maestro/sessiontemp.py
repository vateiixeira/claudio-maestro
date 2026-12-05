"""Clean the CLI's per-session temporary folders (`/tmp/claude-<uid>/<slug>/<session>`).

The CLI never deletes them and `/tmp` may be RAM. Two cleanups, both conservative (owner,
permissions and links are checked at every level, links are never followed):

- on close: pytest temporaries and rebuildable heavy folders (venvs, caches) go from the
  session's scratchpad, while its artifacts stay;
- periodic sweep: the whole folder of a session that is old and no longer running.
"""

import logging
import os
import pwd
import re
import shutil
import stat
import subprocess
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from tempfile import gettempdir
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from claudio_maestro.sessions import SessionRecord

logger = logging.getLogger(__name__)
SESSION_ID = re.compile(r"[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}")
PS_TIMEOUT_SECONDS = 10


def _private_directory(path: Path, uid: int) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return False
    return (
        stat.S_ISDIR(info.st_mode)
        and info.st_uid == uid
        and not info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
    )


# Directories that can always be rebuilt: dropped from the scratchpad on close, at any depth.
HEAVY_DIRECTORIES = frozenset(
    {"venv", ".venv", "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
)


def session_slugs(record: "SessionRecord") -> set[str]:
    """Folder names the CLI may have used for this session under `claude-<uid>`."""
    # cliwatch imports sessions, so the import cannot be at the top.
    from claudio_maestro.cliwatch import history_folder_name

    return {history_folder_name(path) for path in (record.cwd, record.history_directory)}


def _bases() -> tuple[Path, ...]:
    temp = Path(gettempdir())
    return tuple(dict.fromkeys((temp, temp.resolve())))


def _scratchpads(record: "SessionRecord", base: Path, uid: int) -> Iterator[Path]:
    for slug in session_slugs(record):
        root = base / f"claude-{uid}"
        session = root / slug / record.session_id
        scratch = session / "scratchpad"
        if all(_private_directory(path, uid) for path in (root, root / slug, session, scratch)):
            yield scratch


def _remove_temp(path: Path, uid: int) -> None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISLNK(info.st_mode):
        path.unlink()
    elif _private_directory(path, uid):
        shutil.rmtree(path)


def _is_venv(path: Path) -> bool:
    try:
        return stat.S_ISREG((path / "pyvenv.cfg").lstat().st_mode)
    except OSError:
        return False


def _remove_heavy_directories(scratch: Path, uid: int, session_id: str) -> None:
    """Delete venvs, dependency folders and caches at any depth below `scratch`.

    Links are never entered or removed, a folder of another user or on another device is
    left alone, and what is not rebuildable (images, reports, `.npy`, builds) stays."""
    try:
        device = scratch.lstat().st_dev
    except OSError:
        return
    pending = [scratch]
    while pending:
        folder = pending.pop()
        try:
            with os.scandir(folder) as entries:
                children = list(entries)
        except OSError:
            continue
        for entry in children:
            try:
                if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                    continue
                info = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if info.st_uid != uid or info.st_dev != device:
                continue
            path = Path(entry.path)
            if entry.name not in HEAVY_DIRECTORIES and not _is_venv(path):
                pending.append(path)
                continue
            try:
                shutil.rmtree(path)
            except OSError:
                logger.warning(
                    "Não foi possível apagar %s do scratchpad da sessão %s",
                    entry.name, session_id, exc_info=True,
                )


def clean_scratchpad(record: "SessionRecord") -> None:
    """Closing a session: delete this user's pytest roots and the rebuildable heavy folders
    found in its scratchpad. Everything else in the scratchpad is preserved."""
    if record.provider != "claude" or not SESSION_ID.fullmatch(record.session_id):
        return
    uid = os.getuid()
    name = f"pytest-of-{pwd.getpwuid(uid).pw_name}"
    for base in _bases():
        for scratch in _scratchpads(record, base, uid):
            for parent in (scratch, scratch / "realtmp"):
                if parent != scratch and not _private_directory(parent, uid):
                    continue
                try:
                    _remove_temp(parent / name, uid)
                except OSError:
                    logger.warning(
                        "Não foi possível apagar os temporários de teste da sessão %s",
                        record.session_id,
                        exc_info=True,
                    )
            _remove_heavy_directories(scratch, uid, record.session_id)


# Periodic sweep ---------------------------------------------------------------


@dataclass(frozen=True)
class SessionFolder:
    """`<temp>/claude-<uid>/<slug>/<session_id>`, as found on disk."""

    slug: str
    session_id: str
    path: Path


def _last_change(info: os.stat_result) -> float:
    # ctime too: tools that restore old mtimes (tar, cp -p) still bump it.
    return max(info.st_mtime, info.st_ctime)


def _tree_is_older_than(root: Path, cutoff: float) -> bool:
    """True when nothing in the tree (the root included, links not followed) changed at or
    after `cutoff`. Stops at the first recent entry; any doubt counts as recent."""
    pending = [root]
    try:
        while pending:
            folder = pending.pop()
            if _last_change(folder.lstat()) >= cutoff:
                return False
            with os.scandir(folder) as entries:
                for entry in entries:
                    info = entry.stat(follow_symlinks=False)
                    if _last_change(info) >= cutoff:
                        return False
                    if stat.S_ISDIR(info.st_mode):
                        pending.append(Path(entry.path))
    except OSError:
        return False
    return True


def _children(folder: Path) -> list[os.DirEntry[str]]:
    try:
        with os.scandir(folder) as entries:
            return list(entries)
    except OSError:
        return []


def list_session_folders() -> list[SessionFolder]:
    """Every session folder under the temp root, without looking inside them (cheap).
    Blocking: run it in a thread. Only levels that are real directories of this user, not
    writable by group or others, are listed; links are never followed."""
    uid = os.getuid()
    found: dict[tuple[str, str], SessionFolder] = {}
    for base in _bases():
        root = base / f"claude-{uid}"
        if not _private_directory(root, uid):
            continue
        for slug_entry in _children(root):
            slug = Path(slug_entry.path)
            if not _private_directory(slug, uid):
                continue
            for entry in _children(slug):
                session = Path(entry.path)
                key = (slug_entry.name, entry.name)
                if (
                    key not in found
                    and SESSION_ID.fullmatch(entry.name)
                    and _private_directory(session, uid)
                ):
                    found[key] = SessionFolder(slug_entry.name, entry.name, session)
    return list(found.values())


def only_stale(
    folders: list[SessionFolder], retention_seconds: float, now: float | None = None
) -> list[SessionFolder]:
    """The folders whose whole tree is older than the retention. Walks each tree (until
    the first recent entry), so hand it only folders that may be deleted. Blocking."""
    cutoff = (time.time() if now is None else now) - retention_seconds
    return [folder for folder in folders if _tree_is_older_than(folder.path, cutoff)]


def stale_session_folders(retention_seconds: float, now: float | None = None) -> list[SessionFolder]:
    """`list_session_folders` followed by `only_stale`. Blocking."""
    return only_stale(list_session_folders(), retention_seconds, now)


def session_ids_in_processes() -> set[str]:
    """Session ids that appear in the command line of any live process (`claude --resume
    <id>` opened by hand, a terminal, the agentd's children). Raises `OSError` or
    `subprocess.SubprocessError` when `ps` cannot be read: the caller must then delete
    nothing. Blocking: run it in a thread."""
    out = subprocess.run(  # noqa: S603 - argument list, no shell
        ["ps", "-A", "-ww", "-o", "args="],
        capture_output=True,
        text=True,
        timeout=PS_TIMEOUT_SECONDS,
        stdin=subprocess.DEVNULL,
        env={"PATH": os.defpath, "LC_ALL": "C"},
        check=True,
    ).stdout
    return set(SESSION_ID.findall(out.lower()))


def delete_session_folder(
    folder: SessionFolder, retention_seconds: float, now: float | None = None
) -> bool:
    """Delete the folder found by `stale_session_folders`, after checking again that every
    level is still a private directory of this user (not a link) and that nothing in it
    changed meanwhile. True when it was deleted. Blocking: run it in a thread."""
    uid = os.getuid()
    if not SESSION_ID.fullmatch(folder.session_id):
        return False
    session = folder.path
    slug = session.parent
    if (
        session.name != folder.session_id
        or slug.name != folder.slug
        or not all(_private_directory(path, uid) for path in (slug.parent, slug, session))
        or not slug.parent.name == f"claude-{uid}"
    ):
        return False
    cutoff = (time.time() if now is None else now) - retention_seconds
    if not _tree_is_older_than(session, cutoff):
        return False
    shutil.rmtree(session)  # refuses a link; does not follow links inside
    return True
