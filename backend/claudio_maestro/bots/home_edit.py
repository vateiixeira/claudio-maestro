"""What the person reads and writes in a bot's home: the soul (with a version, so a save never covers
what the bot wrote meanwhile), the memory as a list of facts, and the bot's own skills.

Only files here: `BotService` takes the memory lock, and keeps the records (the snapshot, the history,
the lines forgotten in the turns still open) that the memory edits need. Nothing here follows a link:
a file that is one is read as empty and never written.
"""

import hashlib
import os
import stat
from pathlib import Path

from claudio_maestro.bots import home as bot_home
from claudio_maestro.bots import memory, texts
from claudio_maestro.bots.errors import BotError
from claudio_maestro.security import is_within

SOUL_FILE = "SOUL.md"
MEMORY_FILE = "MEMORY.md"
MAX_TOPICS = 100


def version_of(data: bytes) -> str:
    """The version of a file: the first 16 hex digits of the sha256 of its bytes."""
    return hashlib.sha256(data).hexdigest()[:16]


def _read_regular(path: Path, home: Path) -> bytes:
    """The bytes of a regular file inside the home, never through a link; empty when there is none."""
    if path.is_symlink() or not is_within(path, home):
        return b""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return b""
    with os.fdopen(descriptor, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            return b""
        return handle.read()


def _unsafe(path: Path, home: Path) -> bool:
    """Whether writing `path` is refused: a link, a folder or a device in its place."""
    return path.is_symlink() or not is_within(path, home) or (path.exists() and not path.is_file())


# --- The soul ---------------------------------------------------------------------------------------


def read_soul(home: Path) -> tuple[str, str]:
    """The text of SOUL.md and its version (that of no bytes when the file is not there)."""
    data = _read_regular(home / SOUL_FILE, home)
    return data.decode("utf-8", errors="replace"), version_of(data)


def write_soul(home: Path, text: str, base_version: str) -> tuple[str, str]:
    """Save `text` as SOUL.md when the file still is what the person was shown (`base_version`),
    else refuse with `soul_conflict`, carrying what the disk holds now. The text and version saved."""
    path = home / SOUL_FILE
    if _unsafe(path, home):
        raise BotError("invalid_argument", texts.HOME_FILE_UNSAFE.format(file=SOUL_FILE))
    disk_text, disk_version = read_soul(home)
    if disk_version != base_version:
        raise BotError(
            "soul_conflict", texts.SOUL_CHANGED_ON_DISK,
            {"disk": {"text": disk_text, "version": disk_version}},
        )
    memory._write_atomic(path, text)
    return text, version_of(text.encode("utf-8"))


# --- The memory -------------------------------------------------------------------------------------


def read_memory_for_edit(home: Path) -> str:
    """The MEMORY.md to change: its text, the seed when the file is not there. A link, a folder or a
    file that is not text is refused."""
    path = home / MEMORY_FILE
    if _unsafe(path, home):
        raise BotError("invalid_argument", texts.HOME_FILE_UNSAFE.format(file=MEMORY_FILE))
    if not path.exists():
        return bot_home.MEMORY_SEED
    text = bot_home.read_memory(home)
    if not text and path.stat().st_size:
        raise BotError("invalid_argument", texts.HOME_FILE_UNSAFE.format(file=MEMORY_FILE))
    return text


def memory_view(home: Path) -> dict:
    """The memory as the screen shows it: `facts` (`line` as written, which names it; `text` as the
    person reads it; `source` where it came from), the lines the sessions load against the cap, the
    topic files of `memory/` and the path of MEMORY.md."""
    try:
        text = _read_regular(home / MEMORY_FILE, home).decode("utf-8")
    except UnicodeDecodeError:
        text = ""
    loaded, _omitted = memory.loaded_lines(text)
    return {
        "facts": [
            {"line": line, "text": memory.display_text(line), "source": memory.source_of(line)}
            for line in memory.facts(text)
        ],
        "lines": len(loaded),
        "cap": memory.CAP,
        "topics": _topics(home),
        "path": str(home / MEMORY_FILE),
    }


def _topics(home: Path) -> list[dict]:
    """The `memory/*.md` files at the root of `memory/` (no links, no folders), by name."""
    folder = home / "memory"
    if folder.is_symlink() or not folder.is_dir() or not is_within(folder, home):
        return []
    found = []
    with os.scandir(folder) as entries:
        for entry in entries:
            if not entry.name.endswith(".md") or not entry.name.isprintable():
                continue
            if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                continue
            found.append(entry.name)
    return [{"name": name, "path": str(folder / name)} for name in sorted(found)[:MAX_TOPICS]]


# --- The bot's own skills -----------------------------------------------------------------------------


def own_skills(home: Path) -> list[dict]:
    """The skills in the bot's own `skills/` folder that the bot loads (the ones `link_skills` links),
    by name: `{name, description, path}`."""
    skills = home / bot_home.SKILLS_DIRNAME
    if skills.is_symlink() or not skills.is_dir() or not is_within(skills, home):
        return []
    try:
        entries = list(skills.iterdir())
    except OSError:
        return []
    found = []
    for entry in entries:
        if not bot_home._admitted_skill(entry, home):
            continue
        fields = bot_home._frontmatter(entry / "SKILL.md")
        found.append(
            {"name": fields["name"], "description": fields["description"], "path": str(entry)}
        )
    return sorted(found, key=lambda skill: (skill["name"].casefold(), skill["path"]))
