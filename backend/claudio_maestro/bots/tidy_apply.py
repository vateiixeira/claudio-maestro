"""What a tidy-up writes (RA T 10 and 14): the checked plan on the files of the bot's folder.

Everything happens under the memory lock of the bot (`BotService.memory_lock`), so no other write of its memory
files crosses it. The MEMORY.md is read again and the plan is made on it as it is now (`Plan.index_for`: a line a
chat took out since wins, and the plan is refused as `tidyUpChanged`). Then:

1. The topic files and `memory/archive.md` are written first, so a line MEMORY.md loses is always kept somewhere:
   only lines added at the end, each once (a line the file has, by `strip`, is not written again, so a retry after
   a failure writes nothing twice); a new file begins with its title (`ARCHIVE_TITLE`, or the title of the draft, or
   `TOPIC_TITLE`), the title of the draft is ignored for a file that exists.
2. The MEMORY.md goes by the way of the person's edits (`BotService.write_tidied_memory`): the snapshot of what the
   Maestro last saw of it, the lines taken out noted as forgotten in the open turns, and one row of the History by
   the tidy-up, with the files it touched, all in the transaction of the write.

The folder is opened without following a link, and every file relative to it: a link or a file with another hard
link is refused, never read or written. Every file is read and checked before any is written; a file that
changed between its read and its write (compare and swap) is not written. A failure of any of this is
`tidyUpNotApplied`, with what was written first left where it is. The lines of the new MEMORY.md carry no
` · from: ` mark: that is for the end of a chat's turn.
"""

import contextlib
import logging
import os
import secrets
import stat
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from claudio_maestro.automations.schedule import local_zone
from claudio_maestro.bots import home_edit, tidy_texts
from claudio_maestro.bots.errors import MEMORY_CHANGED, BotError
from claudio_maestro.bots.tidy_draft import (
    ARCHIVE_TOPIC,
    TOPIC_NAME,
    Plan,
    Summary,
    TidyRefusal,
    summary_of,
)

logger = logging.getLogger(__name__)

# The limit the runner gives the whole of it (the thread cannot be stopped, so the runner stops waiting).
APPLY_LIMIT_S = 60.0

TOPICS_FOLDER = "memory"
MAX_FILE_BYTES = 4 * 1024 * 1024


@dataclass(frozen=True)
class Applied:
    row_id: int | None
    """The row of the History (None when only topic files changed, or no fact of MEMORY.md did)."""
    summary: Summary
    """What the tidy-up really did (`tidy_draft.summary_of` on what was written)."""
    files: list[str]
    """The files it touched, `MEMORY.md` first, then the topics and the archive."""


class _Unsafe(Exception):
    """A file the tidy-up must not touch (a link, a pipe, a file with another name) or one that moved."""


# --- The files of memory/ ----------------------------------------------------------------------------


def _open_folder(name: str, dir_fd: int | None = None) -> int:
    return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)


def _read(folder_fd: int, name: str) -> str | None:
    """The text of the file `name`, None when it is not there. Never through a link; only a regular file with a
    single name, not too big."""
    try:
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder_fd)
    except FileNotFoundError:
        return None
    except OSError as error:
        raise _Unsafe(name) from error
    with os.fdopen(descriptor, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_FILE_BYTES:
            raise _Unsafe(name)
        return handle.read(MAX_FILE_BYTES + 1).decode("utf-8")


def _write_new(folder_fd: int, name: str, text: str) -> None:
    descriptor = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=folder_fd)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(text)


def _append(folder_fd: int, name: str, before: str | None, text: str) -> None:
    """Write `text` as the file `name`, which has `before` now (None: it is not there). A new file is made
    exclusively; one that exists is replaced by a temp file of its own, after it is read again and found the same."""
    if before is None:
        try:
            _write_new(folder_fd, name, text)
        except FileExistsError as error:
            raise _Unsafe(name) from error
        return
    if _read(folder_fd, name) != before:
        raise _Unsafe(name)
    mode = stat.S_IMODE(os.stat(name, dir_fd=folder_fd, follow_symlinks=False).st_mode)
    temp = f".{name}.{secrets.token_hex(4)}.tmp"
    try:
        _write_new(folder_fd, temp, text)
        os.chmod(temp, mode, dir_fd=folder_fd)
        os.rename(temp, name, src_dir_fd=folder_fd, dst_dir_fd=folder_fd)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(temp, dir_fd=folder_fd)


def _with_lines(name: str, before: str | None, lines: list[str], title: str | None) -> tuple[str, int] | None:
    """The text of a file once `lines` are added at its end, and how many were: none the file already has, none
    twice. A file that is not there (or has only blanks) begins with its title. None when nothing is to be added."""
    have = {line.strip() for line in (before or "").splitlines()}
    new: list[str] = []
    for line in lines:
        key = line.strip()
        if key and key not in have:
            have.add(key)
            new.append(line.rstrip())
    if not new:
        return None
    if before is None or not before.strip():
        return "\n".join([title or tidy_texts.TOPIC_TITLE.format(topic=Path(name).stem), *new]) + "\n", len(new)
    return before + ("" if before.endswith("\n") else "\n") + "\n".join(new) + "\n", len(new)


def _titled(lines: list[str]) -> tuple[str | None, list[str]]:
    """The title the draft gave a topic (its first line, when it is one), and the lines after it."""
    if lines and lines[0].startswith("# "):
        return lines[0], lines[1:]
    return None, lines


# --- The apply ---------------------------------------------------------------------------------------


def _refuse(code: str) -> TidyRefusal:
    return TidyRefusal(code, tidy_texts.TIDY_FAILURES[code])


def _today(now: int, zone: str | None) -> str:
    try:
        tz = ZoneInfo(zone or local_zone())
    except (ValueError, OSError, KeyError):
        tz = ZoneInfo("UTC")
    return datetime.fromtimestamp(now / 1000, tz).date().isoformat()


def apply(
    service: Any, bot: Any, plan: Plan, memory_read: str, now: int, *, zone: str | None = None
) -> Applied | TidyRefusal:
    """Write the plan of a tidy-up that read `memory_read` as the MEMORY.md of `bot`. `now` is in ms and `zone`
    the zone of the day the archive marks (the local one by default). Blocking, under the memory lock. The refusal
    is `tidyUpChanged` or `tidyUpTooLong` when the file is no longer what the plan was made for, and
    `tidyUpNotApplied` when anything could not be saved."""
    today = _today(now, zone)
    try:
        home = service.home_of(bot)
        with service.memory_lock(bot.id):
            return _apply_locked(service, bot, home, plan, memory_read, today)
    except Exception:
        logger.exception("Falha ao gravar a arrumação do bot %s", bot.id)
        return _refuse("tidyUpNotApplied")


def _apply_locked(
    service: Any, bot: Any, home: Path, plan: Plan, memory_read: str, today: str
) -> Applied | TidyRefusal:
    current = home_edit.read_memory_for_edit(home)
    made = plan.made if current == memory_read else plan.index_for(current)
    if isinstance(made, TidyRefusal):
        return made
    additions: list[tuple[str, list[str], str | None]] = []
    for topic, lines in plan.topics.items():
        title, body = _titled(lines)
        additions.append((topic, body, title))
    additions.append((ARCHIVE_TOPIC, plan.archive_lines(made, today), tidy_texts.ARCHIVE_TITLE))
    additions = [entry for entry in additions if entry[1]]

    written: dict[str, int] = {}
    files: list[str] = []
    if additions:
        for name, count in _write_topics(home, additions).items():
            written[name] = count
            files.append(f"{TOPICS_FOLDER}/{name}.md")
    summary = summary_of(plan, written={name: n for name, n in written.items() if name != ARCHIVE_TOPIC}, made=made)
    row_id = None
    if made.text != current:
        try:
            row_id = service.write_tidied_memory(bot, home, current, made.text, ["MEMORY.md", *files])
        except BotError as error:
            if error.code != MEMORY_CHANGED:
                raise
            return _refuse("tidyUpChanged")  # a chat wrote it since it was read: the topics already written stay
        files = ["MEMORY.md", *files]
    return Applied(row_id, summary, files)


def _write_topics(home: Path, additions: list[tuple[str, list[str], str | None]]) -> dict[str, int]:
    """Add the lines to the files of `memory/`, the topics first and the archive last: how many lines each file
    took (a file with nothing new is not in it). Every file is read before any is written."""
    home_fd = _open_folder(str(home))
    try:
        with contextlib.suppress(FileExistsError):
            os.mkdir(TOPICS_FOLDER, 0o700, dir_fd=home_fd)
        folder_fd = _open_folder(TOPICS_FOLDER, home_fd)
    finally:
        os.close(home_fd)
    try:
        plans: list[tuple[str, str | None, str, int]] = []
        for topic, lines, title in additions:
            if topic != ARCHIVE_TOPIC and not TOPIC_NAME.fullmatch(topic):
                raise _Unsafe(topic)  # the check of the draft refuses them; a name is never a path
            name = f"{topic}.md"
            before = _read(folder_fd, name)
            made = _with_lines(name, before, lines, title)
            if made is not None:
                plans.append((topic, before, made[0], made[1]))
        taken: dict[str, int] = {}
        for topic, before, text, count in plans:
            _append(folder_fd, f"{topic}.md", before, text)
            taken[topic] = count
        return taken
    finally:
        os.close(folder_fd)
