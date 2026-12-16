"""The rules of a bot's MEMORY.md: what a fact is, where it came from, what is put back, what the
person can forget, add, edit and undo, the monthly journal and the topic-file notice.

A fact is one line, newest first: `- AAAA-MM-DD text`, optionally ending in ` · from: <label>`
(who the Maestro says it came from; only the Maestro writes that mark). Text functions take and
return the whole file; the history lives in `bot_memory_history`, outside the bot's home, so the
bot cannot rewrite its own history.
"""

import contextlib
import hashlib
import json
import os
import re
import sqlite3
import stat
import tempfile
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from claudio_maestro.bots import texts
from claudio_maestro.bots.errors import BotError

Clock = Callable[[], float]

CAP = 200
SOURCE_SEPARATOR = " · from: "
# The intro line of the seeded MEMORY.md (`home.py` seeds the same text); it is not a fact.
MEMORY_INTRO = "Um fato por linha, o mais novo primeiro. Notas mais longas vão em memory/<tópico>.md."

HISTORY_MAX_ROWS = 1000
HISTORY_MAX_AGE_SECONDS = 90 * 24 * 3600

TOPICS_MAX_FILES = 100
TOPIC_READ_MAX_BYTES = 20_000
TOPICS_MAX_CHARS = 3000
TOPIC_DIFF_MAX_LINES = 20

_SOURCE_MARK = re.compile(r"\s*·\s*from:.*$")
_HAND_WRITTEN_MARK = re.compile(r"\s*·\s*from:")
_LIST_MARKER = re.compile(r"^[-*]\s+")
_DATE_PREFIX = re.compile(r"^\d{4}-\d{2}-\d{2}(?:\s*[:–—-]\s*|\s+)")
_SEPARATOR = re.compile(r"^([-*_=])(\s*\1){2,}$")
FENCE = re.compile(r"^\s{0,3}(```|~~~)")
_HASHED = re.compile(r"sha256:[0-9a-f]{64}")

NO_MATCH = "Nenhuma linha do MEMORY.md casa com essas palavras."
SEVERAL_MATCH = "Mais de uma linha casa; use mais palavras: "
NO_FACT = "Escreva o que lembrar."
DUPLICATE = "Esse fato já está na memória."
UNDO_STALE = "Nada a desfazer: essas linhas mudaram desde então."
EDIT_STALE = "Essa memória mudou enquanto isso. Abra de novo para editar."
MEMORY_FULL = "A memória está cheia ({cap} linhas). Esqueça algo antes de lembrar mais."
HISTORY_NOT_FOUND = "Essa mudança não existe mais."
JOURNAL_LINK = "O diário não segue link simbólico: "


# The author of the History rows the memory tidy-up writes (`bots/tidy_apply.py`).
AUTHOR_TIDY_UP = {"kind": "tidy-up"}


@dataclass(frozen=True)
class Change:
    added: list[str]
    removed: list[str]


# --- Reading the lines --------------------------------------------------------------------------


def _is_fact_line(line: str) -> bool:
    text = line.strip()
    if not text or text == MEMORY_INTRO:
        return False
    if text.startswith(("#", "|", "<!--")) or _SEPARATOR.match(text) or FENCE.match(line):
        return False
    return True


def is_fact(line: str, *, in_fence: bool = False) -> bool:
    """Whether one line states a fact. `in_fence` is for a line inside a code block."""
    return not in_fence and _is_fact_line(line)


def fact_mask(lines: list[str]) -> tuple[list[bool], int | None]:
    """For each line whether it is a fact, and the index of a code block left open (or None).

    Lines inside ``` or ~~~ blocks and inside multi-line HTML comments are never facts.
    """
    mask: list[bool] = []
    fence: str | None = None
    fence_start = 0
    in_comment = False
    for index, line in enumerate(lines):
        opener = FENCE.match(line)
        if fence is not None:
            mask.append(False)
            if opener and opener.group(1) == fence:
                fence = None
            continue
        if opener:
            fence, fence_start = opener.group(1), index
            mask.append(False)
            continue
        if in_comment:
            mask.append(False)
            in_comment = "-->" not in line
            continue
        if line.strip().startswith("<!--"):
            in_comment = "-->" not in line
            mask.append(False)
            continue
        mask.append(_is_fact_line(line))
    return mask, (fence_start if fence is not None else None)


def loaded_lines(text: str) -> tuple[list[str], int]:
    """The lines a session loads (the first `CAP`) and how many were left out.

    Blank space at the end of the text does not count (the Orca trims it before splitting).
    """
    lines = text.rstrip().splitlines()
    return lines[:CAP], max(0, len(lines) - CAP)


def facts(text: str) -> list[str]:
    """The fact lines of a MEMORY.md, as written (stripped), in file order."""
    lines = text.splitlines()
    mask, _ = fact_mask(lines)
    return [line.strip() for line, is_one in zip(lines, mask, strict=True) if is_one]


def _unmarked(line: str) -> str:
    """A fact line without its ` · from:` mark."""
    return _SOURCE_MARK.sub("", line.strip())


def _fact_text(line: str) -> str:
    """The words of a fact, to compare: no mark, list marker or date, one space, no case."""
    text = _LIST_MARKER.sub("", _unmarked(line))
    text = _DATE_PREFIX.sub("", text)
    return " ".join(text.split()).casefold()


def _one_line(text: str) -> str:
    return " ".join(text.split())


def display_text(line: str) -> str:
    """A fact line as the person reads it: no ` · from:` mark and no list marker (the date stays)."""
    return _LIST_MARKER.sub("", _unmarked(line))


def source_of(line: str) -> str | None:
    """What a fact line says about where it came from (the text after ` · from:`), or None."""
    found = re.search(r"\s*·\s*from:(.*)$", line.strip())
    return (found.group(1).strip() or None) if found else None


WORK_TEXT_LIMIT = 120
_WORK_TEXT_NOISE = re.compile(r"[\[\]`\"\s]+")


def clean_work_text(text: str) -> str:
    """One line of at most 120 characters, with nothing in it that reads as the Maestro's own
    brackets, quotes or code: a title of an item or a name, as the journal and the notes show it."""
    return _WORK_TEXT_NOISE.sub(" ", text).strip()[:WORK_TEXT_LIMIT]


def _has_words(text: str) -> bool:
    return re.search(r"\w", text) is not None


def _join(lines: list[str], *, trailing_newline: bool) -> str:
    return "\n".join(lines) + ("\n" if trailing_newline and lines else "")


def _wants_trailing_newline(text: str) -> bool:
    return not text or text.endswith("\n")


def _top_index(lines: list[str]) -> int:
    """Where a new fact goes: above the first fact, else at the end (never inside a code block)."""
    mask, open_fence = fact_mask(lines)
    for index, is_one in enumerate(mask):
        if is_one:
            return index
    return open_fence if open_fence is not None else len(lines)


# --- Diff, origin marks and put-back ------------------------------------------------------------


def _multiset_diff(old: list[str], new: list[str]) -> tuple[list[str], list[str]]:
    """The entries of `new` not in `old` and of `old` not in `new`, counting repeats, in order."""
    in_old, in_new = Counter(old), Counter(new)
    added: list[str] = []
    removed: list[str] = []
    seen: Counter[str] = Counter()
    for entry in new:
        seen[entry] += 1
        if seen[entry] > in_old[entry]:
            added.append(entry)
    seen = Counter()
    for entry in old:
        seen[entry] += 1
        if seen[entry] > in_new[entry]:
            removed.append(entry)
    return added, removed


def diff(before: str, after: str) -> Change:
    """The facts that came and went between two texts, one entry per fact, without the mark."""
    added, removed = _multiset_diff(
        [_unmarked(line) for line in facts(before)], [_unmarked(line) for line in facts(after)]
    )
    return Change(added=added, removed=removed)


def fact_lines(text: str) -> list[str]:
    """The facts of a text, one entry per fact, without the mark, in file order."""
    return [_unmarked(line) for line in facts(text)]


def other_lines(text: str) -> list[str]:
    """The lines of a text that are not facts (headings, tables, comments, code blocks), stripped,
    blank ones left out, in file order."""
    lines = text.splitlines()
    mask, _ = fact_mask(lines)
    return [line.strip() for line, is_fact_line in zip(lines, mask, strict=True)
            if not is_fact_line and line.strip()]


def fact_changes(known: list[str], current: list[str]) -> Change:
    """The facts of `current` that `known` lacks and the other way round, counting repeats."""
    added, removed = _multiset_diff(known, current)
    return Change(added=added, removed=removed)


def tag_new_facts(before: str, after: str, label: str | None) -> str:
    """`after` with ` · from: <label>` on each new fact (none when `label` is None).

    A fact `before` already had keeps the mark it had (or none), whatever `after` says; a
    ` · from:` the bot wrote by hand becomes ` - from:`, so it cannot pass for the Maestro's.
    """
    marks: dict[str, list[str]] = {}
    for line in facts(before):
        marks.setdefault(_unmarked(line), []).append(line)
    suffix = SOURCE_SEPARATOR + _one_line(label) if label and _one_line(label) else ""
    lines = after.splitlines()
    mask, _ = fact_mask(lines)
    out: list[str] = []
    for line, is_one in zip(lines, mask, strict=True):
        if not is_one:
            out.append(line)
            continue
        key = _unmarked(line)
        if marks.get(key):
            out.append(marks[key].pop(0))
            continue
        out.append(_HAND_WRITTEN_MARK.sub(" - from:", line.rstrip()) + suffix)
    return _join(out, trailing_newline=after.endswith("\n"))


def restore_lost(before: str, after: str, *, forgotten: set[str]) -> str:
    """`after` with back the facts of `before` that vanished and were not forgotten on purpose.

    Each goes below the fact that preceded it, or to the top of the list. `forgotten` holds the
    lines `forget` returned; a lost fact counts as forgotten when it says the same as one of them
    (date, list marker, ` · from:` mark and case aside).
    """
    forgotten_texts = {_fact_text(item) for item in forgotten}
    before_facts = facts(before)
    lines = after.splitlines()
    mask, _ = fact_mask(lines)
    # Each entry: [line, index of the `before` fact it is, or None].
    entries: list[list] = [[line, None] for line in lines]
    available: dict[str, list[int]] = {}
    for position, (line, is_one) in enumerate(zip(lines, mask, strict=True)):
        if is_one:
            available.setdefault(_unmarked(line), []).append(position)
    matched: dict[int, int] = {}
    for number, line in enumerate(before_facts):
        slots = available.get(_unmarked(line))
        if slots:
            matched[number] = slots.pop(0)
            entries[matched[number]][1] = number
    changed = False
    for number, line in enumerate(before_facts):
        if number in matched or _fact_text(line) in forgotten_texts:
            continue
        at = _top_index([entry[0] for entry in entries])
        for earlier in range(number - 1, -1, -1):
            slot = next((i for i, entry in enumerate(entries) if entry[1] == earlier), None)
            if slot is not None:
                at = slot + 1
                break
        entries.insert(at, [line, number])
        changed = True
    if not changed:
        return after
    return _join([entry[0] for entry in entries], trailing_newline=_wants_trailing_newline(after))


# --- forget, add, edit --------------------------------------------------------------------------


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text)


def forget(text: str, fact_words: str) -> tuple[str, str]:
    """`text` without the fact `fact_words` names, and the line taken out.

    Every word given must be a whole word of the fact (case, date and origin mark do not count).
    Lines stating the same fact all go (the line returned is the first of them); nothing
    matching, or several different facts, is refused.
    """
    wanted = _fact_text(fact_words)
    wanted_words = set(_words(wanted))
    lines = text.splitlines()
    mask, _ = fact_mask(lines)
    found = [
        index
        for index, (line, is_one) in enumerate(zip(lines, mask, strict=True))
        if is_one and wanted_words and wanted_words <= set(_words(_fact_text(line)))
    ]
    if len({_fact_text(lines[index]) for index in found}) > 1:
        exact = [index for index in found if _fact_text(lines[index]) == wanted]
        if exact:
            found = exact
    if not found:
        raise BotError("invalid_argument", NO_MATCH)
    if len({_fact_text(lines[index]) for index in found}) > 1:
        shown = "; ".join(lines[index].strip() for index in found)
        raise BotError("invalid_argument", SEVERAL_MATCH + shown)
    removed = lines[found[0]].strip()
    gone = set(found)
    kept = [line for index, line in enumerate(lines) if index not in gone]
    return _join(kept, trailing_newline=text.endswith("\n")), removed


def add_fact(text: str, fact: str, today: date) -> str:
    """`text` with `- AAAA-MM-DD <fact>` at the top of the list."""
    body = _LIST_MARKER.sub("", _one_line(fact))
    if not _has_words(body):
        raise BotError("bot_memory_no_fact", NO_FACT)
    wanted = _fact_text(body)
    if any(_fact_text(line) == wanted for line in facts(text)):
        raise BotError("bot_memory_duplicate", DUPLICATE)
    lines = text.splitlines()
    if len(text.rstrip().splitlines()) >= CAP:
        raise BotError("bot_memory_full", MEMORY_FULL.format(cap=CAP))
    at = _top_index(lines)
    lines.insert(at, f"- {today.isoformat()} {body}")
    return _join(lines, trailing_newline=True)


def edit_fact(text: str, old: str, new: str) -> str:
    """`text` with the fact line `old` (as the person saw it) replaced by `new`."""
    lines = text.splitlines()
    mask, _ = fact_mask(lines)
    target = next(
        (
            index
            for index, (line, is_one) in enumerate(zip(lines, mask, strict=True))
            if is_one and line.strip() == old.strip()
        ),
        None,
    )
    if target is None:
        raise BotError("bot_memory_changed", EDIT_STALE)
    line = _one_line(new)
    if not _has_words(_LIST_MARKER.sub("", line)):
        raise BotError("bot_memory_no_fact", NO_FACT)
    if _LIST_MARKER.match(lines[target].strip()) and not _LIST_MARKER.match(line):
        line = "- " + line
    if not _is_fact_line(line):  # a heading, a table row, a comment: no longer a fact
        raise BotError("bot_memory_no_fact", NO_FACT)
    wanted = _fact_text(line)
    for index, (other, is_one) in enumerate(zip(lines, mask, strict=True)):
        if is_one and index != target and _fact_text(other) == wanted:
            raise BotError("bot_memory_duplicate", DUPLICATE)
    lines[target] = line
    return _join(lines, trailing_newline=text.endswith("\n"))


def apply_change(text: str, change: Change) -> str:
    """`text` with a change made to another text done to it: the facts `change` removed go (one line
    each, when `text` has them) and the ones it added come in at the top (unless `text` has them).

    For the record of what the Maestro last saw of the file, when the person changes the file.
    """
    lines = text.splitlines()
    mask, _ = fact_mask(lines)
    to_drop = Counter(change.removed)
    kept: list[str] = []
    for line, is_one in zip(lines, mask, strict=True):
        key = _unmarked(line)
        if is_one and to_drop[key] > 0:
            to_drop[key] -= 1
            continue
        kept.append(line)
    kept_mask, _ = fact_mask(kept)
    present = Counter(_unmarked(line) for line, is_one in zip(kept, kept_mask, strict=True) if is_one)
    new: list[str] = []
    for entry in change.added:
        if present[entry] > 0:
            present[entry] -= 1
        else:
            new.append(entry)
    at = _top_index(kept)
    kept[at:at] = new
    return _join(kept, trailing_newline=_wants_trailing_newline(text))


# --- History and undo ---------------------------------------------------------------------------


def record_history(
    conn: sqlite3.Connection,
    *,
    bot_id: str,
    session_id: str | None,
    author: dict,
    change: Change,
    files: list[str],
    clock: Clock,
) -> int | None:
    """Write one history row; None when nothing changed. Old rows (age, count) are dropped."""
    if not change.added and not change.removed:
        return None
    now = int(clock())
    cursor = conn.execute(
        "INSERT INTO bot_memory_history"
        " (bot_id, session_id, author, added, removed, files, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            bot_id,
            session_id,
            json.dumps(author, ensure_ascii=False),
            json.dumps(change.added, ensure_ascii=False),
            json.dumps(change.removed, ensure_ascii=False),
            json.dumps(files, ensure_ascii=False),
            now,
        ),
    )
    conn.execute(
        "DELETE FROM bot_memory_history WHERE bot_id = ? AND created_at < ?",
        (bot_id, now - HISTORY_MAX_AGE_SECONDS),
    )
    conn.execute(
        "DELETE FROM bot_memory_history WHERE bot_id = ? AND id NOT IN"
        " (SELECT id FROM bot_memory_history WHERE bot_id = ? ORDER BY id DESC LIMIT ?)",
        (bot_id, bot_id, HISTORY_MAX_ROWS),
    )
    return cursor.lastrowid


def _history_row(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "bot_id": row["bot_id"],
        "session_id": row["session_id"],
        "author": json.loads(row["author"]),
        "added": json.loads(row["added"]),
        "removed": json.loads(row["removed"]),
        "files": json.loads(row["files"]),
        "undone_at": row["undone_at"],
        "created_at": row["created_at"],
    }


def list_history(conn: sqlite3.Connection, bot_id: str, limit: int = 100) -> list[dict]:
    """The bot's memory changes, newest first."""
    rows = conn.execute(
        "SELECT * FROM bot_memory_history WHERE bot_id = ? ORDER BY id DESC LIMIT ?",
        (bot_id, limit),
    ).fetchall()
    return [_history_row(row) for row in rows]


def _write_atomic(path: Path, text: str) -> None:
    """Replace `path` with `text` through a temp file of its own in the same folder."""
    descriptor, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    temp = Path(name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
        if path.exists():
            temp.chmod(stat.S_IMODE(path.stat().st_mode))
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def undo(
    conn: sqlite3.Connection, home: Path, bot_id: str, entry_id: int, clock: Clock
) -> str:
    """Undo one history entry of bot `bot_id` on its MEMORY.md; returns the new text.

    The facts it added go; the facts it removed come back at the top. Refused when those lines
    changed since: an added fact already gone, or a removed one already back. An entry of another
    bot is refused as if it did not exist.
    """
    row = conn.execute(
        "SELECT * FROM bot_memory_history WHERE id = ? AND bot_id = ?", (entry_id, bot_id)
    ).fetchone()
    if row is None:
        raise BotError("bot_memory_history_not_found", HISTORY_NOT_FOUND)
    entry = _history_row(row)
    if entry["undone_at"] is not None:
        raise BotError("bot_memory_undo_stale", UNDO_STALE)
    path = home / "MEMORY.md"
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    present = Counter(_unmarked(line) for line in facts(text))
    for key in entry["added"]:
        if present[key] <= 0:
            raise BotError("bot_memory_undo_stale", UNDO_STALE)
        present[key] -= 1
    if any(present[key] > 0 for key in entry["removed"]):
        raise BotError("bot_memory_undo_stale", UNDO_STALE)
    lines = text.splitlines()
    mask, _ = fact_mask(lines)
    to_drop = Counter(entry["added"])
    kept: list[str] = []
    for line, is_one in zip(lines, mask, strict=True):
        key = _unmarked(line)
        if is_one and to_drop[key] > 0:
            to_drop[key] -= 1
            continue
        kept.append(line)
    at = _top_index(kept)
    kept[at:at] = entry["removed"]
    result = _join(kept, trailing_newline=_wants_trailing_newline(text))
    _write_atomic(path, result)
    conn.execute(
        "UPDATE bot_memory_history SET undone_at = ? WHERE id = ? AND undone_at IS NULL",
        (int(clock()), entry_id),
    )
    return result


# --- Journal ------------------------------------------------------------------------------------


def _open_dir_below(parent: int, name: str) -> int:
    """Open (creating it) the folder `name` under the open folder `parent`, never through a link."""
    with contextlib.suppress(FileExistsError):
        os.mkdir(name, 0o700, dir_fd=parent)
    try:
        return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    except OSError as exc:
        raise BotError("bot_memory_unsafe_path", JOURNAL_LINK + name) from exc


def append_journal(
    home: Path, *, day: date, number: int, status: str, title: str, prs: list[str]
) -> None:
    """Add the closing of item `number` to `memory/journal/AAAA-MM.md`: one line, or one per PR linked.

    Each closing enters once (the key is the day and the item). `memory/`, `memory/journal/` and
    the month's file must not be symbolic links: nothing is written through one.
    """
    month = day.strftime("%Y-%m")
    file_name = f"{month}.md"
    clean_status = _one_line(status).replace("|", "/")
    clean_title = _one_line(title).replace("|", "/")
    head = f"- {day.isoformat()} | item #{number} | "
    new_lines = [
        f"{head}{clean_status} | PR {_one_line(pr).replace('|', '/')} | {clean_title}" for pr in prs
    ] or [f"{head}{clean_status} | {clean_title}"]
    home_fd = os.open(home, os.O_RDONLY | os.O_DIRECTORY)
    opened: list[int] = [home_fd]
    try:
        memory_fd = _open_dir_below(home_fd, "memory")
        opened.append(memory_fd)
        journal_fd = _open_dir_below(memory_fd, "journal")
        opened.append(journal_fd)
        try:
            # Without waiting: a pipe left in place of the file is refused below, never opened for a reader.
            file_fd = os.open(
                file_name, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=journal_fd
            )
        except OSError as exc:
            raise BotError("bot_memory_unsafe_path", JOURNAL_LINK + file_name) from exc
        if not stat.S_ISREG(os.fstat(file_fd).st_mode):  # a pipe, a device: never read or written
            os.close(file_fd)
            raise BotError("bot_memory_unsafe_path", JOURNAL_LINK + file_name)
        with os.fdopen(file_fd, "r+", encoding="utf-8") as handle:
            existing = handle.read()
            if any(line.startswith(head) for line in existing.splitlines()):
                return
            if not existing:
                handle.write(f"# Journal {month}\n")
            elif not existing.endswith("\n"):
                handle.write("\n")
            handle.write("\n".join(new_lines) + "\n")
    finally:
        for descriptor in opened:
            os.close(descriptor)


# --- Topic files --------------------------------------------------------------------------------


def _topic_value(path: Path) -> str:
    """The text of a topic file up to 20 000 bytes; for a bigger one, `sha256:<hex>` of it.

    Opened without following a link, and only if it is a regular file (else `OSError`).
    """
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise OSError(f"{path} is not a regular file")
        head = handle.read(TOPIC_READ_MAX_BYTES + 1)
        if len(head) <= TOPIC_READ_MAX_BYTES:
            return head.decode("utf-8", errors="replace")
        digest = hashlib.sha256(head)
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
        return "sha256:" + digest.hexdigest()


def _topic_lines(value: str) -> list[str]:
    return [line.strip() for line in value.splitlines() if line.strip()]


def _topic_diff(name: str, old: str, new: str) -> str | None:
    """`Alterado: memory/<name>` with the lines added and removed, when both texts are known and
    the difference is at most 20 lines; else None (the agent is told by name only)."""
    if _HASHED.fullmatch(old) or _HASHED.fullmatch(new):
        return None
    added, removed = _multiset_diff(_topic_lines(old), _topic_lines(new))
    if not added and not removed or len(added) + len(removed) > TOPIC_DIFF_MAX_LINES:
        return None
    parts = [texts.TOPIC_CHANGED_LINE.format(name=name)]
    if added:
        parts += [texts.MEMORY_ADDED_LABEL, texts.fence("\n".join(added))]
    if removed:
        parts += [texts.MEMORY_REMOVED_LABEL, texts.fence("\n".join(removed))]
    return "\n".join(parts)


def topic_changes(home: Path, known: dict[str, str]) -> tuple[str | None, dict[str, str]]:
    """The notice for `memory/*.md` files new, changed or deleted since `known`.

    `known` maps a file name to what the last notice saw: its text (up to 20 000 bytes) or
    `sha256:<hex>`. Returns the notice (None when nothing changed) and the new map. Only the
    root of `memory/` counts (not `journal/`), up to 100 files in alphabetical order, none
    through a link. A new file, a big one, or a change of more than 20 lines is told by name
    (the agent reads the file if it matters); a smaller change shows the lines added and
    removed. The text is cut at 3 000 characters. A file that could not be read, or lies past
    the 100th, keeps its old entry: it is not taken for deleted.
    """
    folder = home / "memory"
    names: list[str] = []
    if folder.is_dir() and not folder.is_symlink():
        with os.scandir(folder) as entries:
            for entry in entries:
                if not entry.name.endswith(".md") or not entry.name.isprintable():
                    continue
                if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                    continue
                names.append(entry.name)
    names.sort()
    current: dict[str, str] = {}
    entries_text: list[str] = []
    used = 0
    for name in names[:TOPICS_MAX_FILES]:
        try:
            value = _topic_value(folder / name)
        except OSError:
            if name in known:
                current[name] = known[name]
            continue
        current[name] = value
        if name in known and known[name] == value:
            continue
        by_name = (texts.TOPIC_NEW_LINE if name not in known else texts.TOPIC_CHANGED_READ_LINE)
        entry_text = by_name.format(name=name)
        if name in known:
            block = _topic_diff(name, known[name], value)
            if block is not None and used + len(block) + 1 <= TOPICS_MAX_CHARS - 100:
                entry_text = block
        entries_text.append(entry_text)
        used += len(entry_text) + 1
    for name in names[TOPICS_MAX_FILES:]:
        if name in known:
            current[name] = known[name]
    entries_text += [
        texts.TOPIC_DELETED_LINE.format(name=name) for name in sorted(set(known) - set(names))
    ]
    if not entries_text:
        return None, current
    return _fit_notice(entries_text), current


def _fit_notice(entries: list[str]) -> str:
    """The entries as one text of at most `TOPICS_MAX_CHARS`, with a count of those left out."""
    text = ""
    for shown in range(len(entries), -1, -1):
        left = len(entries) - shown
        parts = entries[:shown]
        if left:
            parts = [*parts, texts.TOPICS_MORE_LINE.format(count=left)]
        text = "\n".join(parts)
        if len(text) <= TOPICS_MAX_CHARS:
            break
    return text
