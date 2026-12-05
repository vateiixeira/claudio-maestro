"""Remove test temporaries from a closed session without deleting its artifacts."""

import logging
import os
import pwd
import re
import shutil
import stat
from collections.abc import Iterator
from pathlib import Path
from tempfile import gettempdir
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from claudio_maestro.sessions import SessionRecord

logger = logging.getLogger(__name__)
SESSION_ID = re.compile(r"[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}")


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


def _scratchpads(record: "SessionRecord", base: Path, uid: int) -> Iterator[Path]:
    # cliwatch imports sessions, so the import cannot be at the top.
    from claudio_maestro.cliwatch import history_folder_name

    slugs = {history_folder_name(path) for path in (record.cwd, record.history_directory)}
    for slug in slugs:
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


def delete_pytest_temp(record: "SessionRecord") -> None:
    """Delete only this user's pytest roots found in the session's scratchpad."""
    if record.provider != "claude" or not SESSION_ID.fullmatch(record.session_id):
        return
    uid = os.getuid()
    name = f"pytest-of-{pwd.getpwuid(uid).pw_name}"
    temp = Path(gettempdir())
    for base in dict.fromkeys((temp, temp.resolve())):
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
