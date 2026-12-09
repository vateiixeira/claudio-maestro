"""A bot's home folder: soul, memory, generated instructions and the skill links.

Only files live here: no database, no project. The folder is the bot's own (`cwd` of its sessions),
so every path that is written or linked is checked to stay inside it and symbolic links are never
followed on write.
"""

import contextlib
import json
import os
import re
import secrets
import tempfile
import unicodedata
from pathlib import Path

from claudio_maestro.bots.errors import BotError
from claudio_maestro.security import is_within

BOTS_DIRNAME = "bots"
SKILLS_DIRNAME = "skills"
AGENT_SKILLS_DIR = Path(".claude") / "skills"
MAX_SKILL_FILE_BYTES = 256 * 1024
MAX_FOLDER_SLUG = 40

# `{name}` is filled with the bot's name by `str.format`.
AGENTS_MD = (
    "# {name}\n"
    "\n"
    "Você é {name}, um bot que roda no Maestro. Esta pasta é a sua casa.\n"
    "\n"
    "- SOUL.md diz quem você é e como trabalha. Mude-o só quando quem manda pedir.\n"
    "- MEMORY.md é a sua memória: uma linha por fato, detalhes em memory/<tópico>.md.\n"
    "- Mantenha-a em dia: date as linhas novas e nunca guarde segredos. Remova ou troque uma linha com"
    ' `maestro bot memory forget --fact "<as palavras dela>"`; a linha tirada de outro jeito volta'
    " ao lugar.\n"
    "\n"
    "O Maestro escreve este arquivo, o CLAUDE.md e o bot.json; mudanças neles são substituídas.\n"
)
CLAUDE_MD = "@AGENTS.md\n"
STARTER_SOUL = "# {name}\n\nDescreva {name} aqui: para que serve, como fala e o que nunca deve fazer.\n"
MEMORY_SEED = (
    "# Memória\n\nUm fato por linha, o mais novo primeiro. Notas mais longas vão em memory/<tópico>.md.\n"
)

_TEMPLATE_LINE = re.compile(r"^Descreva .+ aqui: para que serve, como fala e o que nunca deve fazer\.$")
_SAFE_SKILL_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")


def bots_root(data_dir: Path) -> Path:
    """The folder that holds every bot's home."""
    return data_dir / BOTS_DIRNAME


def folder_name(name: str) -> str:
    """A safe, unique folder name for a bot: `[a-z0-9-]` slug (up to 40) plus 4 random hex digits."""
    folded = unicodedata.normalize("NFKD", name)
    ascii_name = "".join(ch for ch in folded if not unicodedata.combining(ch)).lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name).strip("-")[:MAX_FOLDER_SLUG].strip("-")
    return f"{slug or 'bot'}-{secrets.token_hex(2)}"


def create_home(root: Path, folder: str, *, name: str, soul: str | None) -> Path:
    """Create `root/folder` (mode 0o700, never reusing an existing one) and seed its soul and memory."""
    if not folder or folder in {".", ".."} or "/" in folder or "\\" in folder or "\0" in folder:
        raise BotError("invalid_argument", "O nome da pasta do bot é inválido.", {"folder": folder})
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    home = root / folder
    if not is_within(home, root) or home.resolve().parent != root.resolve():
        raise BotError("invalid_argument", "O nome da pasta do bot é inválido.", {"folder": folder})
    try:
        home.mkdir(mode=0o700, exist_ok=False)
    except FileExistsError:
        raise BotError(
            "bot_folder_exists", "Já existe uma pasta com esse nome.", {"folder": folder}
        ) from None
    home.chmod(0o700)
    content = STARTER_SOUL.format(name=name) if soul is None else f"# {name}\n\n{soul.strip()}\n"
    _seed(home / "SOUL.md", content)
    _seed(home / "MEMORY.md", MEMORY_SEED)
    return home


def ensure_home(home: Path, *, bot_id: str, name: str, mascot: str, color: str) -> None:
    """Make the folder complete: `memory/`, the seeds if missing, the generated files if different."""
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    memory = home / "memory"
    try:
        memory.mkdir(exist_ok=True, mode=0o700)
    except FileExistsError:
        pass  # a file or a broken link in the way: rejected just below
    if memory.is_symlink() or not memory.is_dir() or not is_within(memory, home):
        raise BotError("invalid_argument", "A pasta memory/ do bot aponta para fora da casa dele.")
    _seed(home / "SOUL.md", STARTER_SOUL.format(name=name))
    _seed(home / "MEMORY.md", MEMORY_SEED)
    info = {"id": bot_id, "name": name, "mascot": mascot, "color": color}
    _write_generated(home / "AGENTS.md", AGENTS_MD.format(name=name))
    _write_generated(home / "CLAUDE.md", CLAUDE_MD)
    _write_generated(home / "bot.json", json.dumps(info, indent=2, ensure_ascii=False) + "\n")


def link_skills(home: Path) -> list[str]:
    """Link each valid `skills/<name>` into `.claude/skills/<name>`; only creates, never removes.

    Returns the names linked now. A skill is a real folder directly under `skills/` (never a link)
    whose `SKILL.md` (a real file) declares a non-empty `name` and `description`. Anything already at
    the destination, even a broken link, stays as it is.
    """
    skills = home / SKILLS_DIRNAME
    if skills.is_symlink() or not skills.is_dir() or not is_within(skills, home):
        return []
    linked: list[str] = []
    destination_dir: Path | None = None
    for entry in sorted(skills.iterdir(), key=lambda p: p.name):
        if not _admitted_skill(entry, home):
            continue
        if destination_dir is None:
            destination_dir = _agent_skills_dir(home)
            if destination_dir is None:
                return []
        destination = destination_dir / entry.name
        if os.path.lexists(destination) or not is_within(destination, home):
            continue
        target = os.path.join("..", "..", SKILLS_DIRNAME, entry.name)
        try:
            os.symlink(target, destination)
        except OSError:
            continue
        linked.append(entry.name)
    return linked


def read_soul(home: Path) -> str:
    return _read_text(home / "SOUL.md", home)


def read_memory(home: Path) -> str:
    return _read_text(home / "MEMORY.md", home)


def soul_description(soul: str) -> str | None:
    """The first paragraph that is not a heading, line breaks turned into spaces; None for the template."""
    for paragraph in re.split(r"\n\s*\n", soul.replace("\r\n", "\n")):
        text = paragraph.strip()
        if not text or text.startswith("#"):
            continue
        text = " ".join(text.split())
        return None if _TEMPLATE_LINE.match(text) else text
    return None


def _seed(path: Path, content: str) -> None:
    """Write `content` only if `path` does not exist (exclusive create: never follows a link)."""
    try:
        with open(path, "x", encoding="utf-8") as handle:
            handle.write(content)
    except FileExistsError:
        pass


def _write_generated(path: Path, content: str) -> None:
    """Rewrite `path` when its content differs, replacing the file itself, never what a link points to."""
    if not path.is_symlink():
        try:
            if path.read_text(encoding="utf-8") == content:
                return
        except (OSError, UnicodeDecodeError):
            pass
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def _read_text(path: Path, home: Path) -> str:
    if not is_within(path, home):
        return ""
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def _agent_skills_dir(home: Path) -> Path | None:
    """`.claude/skills` inside the home, created if missing; None if any part is a link or leaves it."""
    current = home
    for part in AGENT_SKILLS_DIR.parts:
        current = current / part
        try:
            current.mkdir(exist_ok=True, mode=0o700)
        except OSError:
            return None
        if current.is_symlink() or not current.is_dir() or not is_within(current, home):
            return None
    return current


def _admitted_skill(entry: Path, home: Path) -> bool:
    if entry.is_symlink() or not entry.is_dir() or not _SAFE_SKILL_NAME.match(entry.name):
        return False
    if not is_within(entry, home):
        return False
    skill_file = entry / "SKILL.md"
    if skill_file.is_symlink() or not skill_file.is_file():
        return False
    # The link is named after the folder (checked above), so the declared name only has to exist.
    fields = _frontmatter(skill_file)
    return bool(fields.get("name")) and bool(fields.get("description"))


def _frontmatter(path: Path) -> dict[str, str]:
    try:
        with open(path, "rb") as handle:
            raw = handle.read(MAX_SKILL_FILE_BYTES)
    except OSError:
        return {}
    lines = raw.decode("utf-8", errors="replace").splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    fields: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            return fields
        key, sep, value = line.partition(":")
        if sep and key.strip() in {"name", "description"}:
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1].strip()
            fields[key.strip()] = value
    return {}
