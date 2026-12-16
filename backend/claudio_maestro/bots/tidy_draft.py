"""The draft of a memory tidy-up: the blocks of the reply, the checks against the MEMORY.md the run read, and
what the draft does to the files (RA T 8, 9, 10 and 14).

A pure module: no disk, no database, no clock (the day comes in as `today`). The reply holds the whole new
MEMORY.md, the lines to file into `memory/<topic>.md` and the lines a newer one replaced. `check` either
refuses the draft, with the code and text of a failure (nothing is written), or makes the `Plan`:

- the new MEMORY.md (`Plan.index`), the lines of each topic and the summary, all on the MEMORY.md the run read
  (`Plan.made`);
- `Plan.index_for(file)` is the same plan on the MEMORY.md as it is when it is written (a chat's newer change
  wins): it gives a `Made`, the new text with what it really adds and removes. What the `archive.md` takes
  (`Plan.archive_lines(made, today)`) and the summary (`summary_of`) are of that `Made`, not of the file read.

A fact is known by its key, as the Orca has it: its words (case kept, spaces collapsed), without list marker,
date or the ` · from: ` mark, cut at the last exact separator. The diff between two texts is by key, so a change
of date or mark alone changes nothing. A fact the file states more
than once, which the draft keeps, is taken out and put back once, in the form of the draft, where its first
copy was (`writerChange` of the Orca). Lines without a date are never taken out. A line of the draft that looks
like a secret, and is new, is dropped.
"""

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date

from claudio_maestro.bots import memory, quiet, tidy_texts
from claudio_maestro.bots.tidy_prompt import MAX_FILED, TARGET_FACTS

MAX_NEW_FACTS = 6
ARCHIVE_TOPIC = "archive"
TOPIC_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
_BLOCK_TOPIC = re.compile(r"memory/(.+)\.md")
_POINTER = re.compile(r"memory/[a-z0-9-]+\.md")
_EOL = re.compile(r"\r?\n")

Summary = dict
"""`{learned: [str], replaced: [str], filed: [{topic, count}], moved: int, merged: int}`."""


@dataclass(frozen=True)
class Draft:
    index: str
    """The whole new MEMORY.md, ending in one newline."""
    topics: dict[str, list[str]]
    """The lines to add to `memory/<topic>.md`, by topic name."""
    replaced: list[str]
    """The old MEMORY.md lines a newer line replaced."""


@dataclass(frozen=True)
class TidyRefusal:
    """A draft that does not fit: its failure code (`TIDY_FAILURES`) and the text of it. Nothing is written."""

    code: str
    text: str


@dataclass(frozen=True)
class Placed:
    """A fact line, and the non-blank line it followed (None: the top of the file)."""

    line: str
    after: str | None


@dataclass(frozen=True)
class LineChange:
    added: list[Placed]
    removed: list[Placed]


@dataclass(frozen=True)
class Made:
    """What a plan makes of a MEMORY.md: the new text, what the plan asked of it (the repeated facts merged in)
    and what the text really gained and lost (by key)."""

    text: str
    asked: LineChange
    change: LineChange


@dataclass
class Plan:
    """What a checked draft does, on the MEMORY.md the run read."""

    change: LineChange
    """The facts it takes out and puts in, as the run read them."""
    kept: dict[str, str]
    """The draft's line of each fact it keeps, by key; a repeated fact is merged into it."""
    topics: dict[str, list[str]]
    """The lines each topic gets, copied from the MEMORY.md read (a first title line, as the draft wrote it)."""
    filed: set[str]
    """The keys of the lines filed into a topic, which the archive does not take."""
    replaced: set[str]
    """The keys of the lines a newer one replaced."""
    made: Made = field(default_factory=lambda: Made("", LineChange([], []), LineChange([], [])))
    """What the draft makes of the MEMORY.md the run read."""
    summary: Summary = field(default_factory=dict)

    @property
    def index(self) -> str:
        """The new MEMORY.md: the draft on the MEMORY.md the run read."""
        return self.made.text

    def make(self, file: str) -> Made:
        """The plan on `file`, with no check."""
        asked = _writer_change(self, file)
        text = _apply(file, asked)
        return Made(text, asked, _change(file, text))

    def index_for(self, file: str) -> Made | TidyRefusal:
        """The plan on `file`, the MEMORY.md as it is now: refused when a line the plan takes out is no longer
        there (a chat's newer correction wins) or the result is over the cap and longer."""
        live = {key for key in _keys(_split(file)) if key is not None}
        if any(_line_key(placed.line) not in live for placed in self.change.removed):
            return _refuse("tidyUpChanged")
        made = self.make(file)
        lines = _count_lines(made.text)
        if lines > memory.CAP and lines > _count_lines(file):
            return _refuse("tidyUpTooLong")
        return made

    def archive_lines(self, made: Made, today: date | str) -> list[str]:
        """The lines the `archive.md` takes, marked, for the lines `made` really takes out of MEMORY.md."""
        return archive_lines(self, [placed.line for placed in made.change.removed], today)


def _refuse(code: str) -> TidyRefusal:
    limit = MAX_FILED if code == "tidyUpTooManyFiled" else memory.CAP
    return TidyRefusal(code, tidy_texts.TIDY_FAILURES[code].format(max=limit))


# --- Reading the reply (RA T 8) -----------------------------------------------------------------


def parse(reply: str) -> Draft | None:
    """The blocks of a reply; None without a MEMORY.md block. Text outside the blocks is ignored, a block that
    comes twice counts once (the last) and a block that is not closed is dropped."""
    blocks: dict[str, list[str]] = {}
    opened: str | None = None
    lines: list[str] = []
    begin = tidy_texts.TIDY_BEGIN.format(name="")
    for line in _EOL.split(reply):
        trimmed = line.strip()
        if opened is not None and trimmed == tidy_texts.TIDY_END.format(name=opened):
            blocks[opened] = lines
            opened = None
        elif opened is not None:
            lines.append(line)
        elif trimmed.startswith(begin):
            opened, lines = trimmed[len(begin) :].strip(), []
    index = blocks.get(tidy_texts.TIDY_BLOCK_INDEX)
    if index is None:
        return None

    def non_blank(block: list[str]) -> list[str]:
        return [line.rstrip() for line in block if line.strip()]

    topics: dict[str, list[str]] = {}
    for name, block in blocks.items():
        found = _BLOCK_TOPIC.fullmatch(name)
        if found:
            topics[found.group(1)] = non_blank(block)
    return Draft(
        index="\n".join(index).rstrip() + "\n",
        topics=topics,
        replaced=non_blank(blocks.get(tidy_texts.TIDY_BLOCK_REPLACED, [])),
    )


# --- Facts, keys and changes ---------------------------------------------------------------------


def _split(text: str) -> list[str]:
    return _EOL.split(text)


def _count_lines(text: str) -> int:
    """The lines a session loads: the text without the blank space at its end, split on newlines."""
    body = text.rstrip()
    return len(_split(body)) if body else 0


@dataclass(frozen=True)
class _Fact:
    date: str | None
    text: str
    """The words of the line: no list marker, date or mark of origin."""

    @property
    def key(self) -> str:
        return " ".join(self.text.split())


_LISTED = re.compile(r"\s*[-*]\s+(.*)")
_DATED = re.compile(r"(\d{4}-\d{2}-\d{2})(?:\s*[:\u2013\u2014-]\s*|\s+)(.*)")


def _parse(line: str) -> _Fact | None:
    """A line taken as a fact: the Orca's parse (list marker, date, then the text up to the last ` · from: `)."""
    listed = _LISTED.fullmatch(line)
    body = (listed.group(1) if listed else line).strip()
    if not body:
        return None
    dated = _DATED.fullmatch(body)
    text = dated.group(2).strip() if dated else body
    at = text.rfind(memory.SOURCE_SEPARATOR)
    return _Fact(dated.group(1) if dated else None, text[:at].strip() if at > 0 else text)


def _facts(lines: list[str]) -> list[_Fact | None]:
    """The fact of each line of a text, None for a line that states none (code blocks and comments read)."""
    mask, _ = memory.fact_mask(lines)
    return [_parse(line) if is_one else None for line, is_one in zip(lines, mask, strict=True)]


def _line_key(line: str) -> str | None:
    """The key of a line taken alone (a code block it may be in is not seen), None when it states no fact."""
    fact = _parse(line) if memory.is_fact(line) else None
    return fact.key if fact and fact.key else None


def _keys(lines: list[str]) -> list[str | None]:
    """The key of each line of a text, None for a line that states no fact."""
    return [fact.key if fact and fact.key else None for fact in _facts(lines)]


def _keys_of(lines: list[str]) -> set[str]:
    return {key for key in map(_line_key, lines) if key is not None}


def _looks_secret(line: str) -> bool:
    return quiet.hide_secrets(line) != line


def _only(source: str, other: str) -> list[Placed]:
    """The fact lines of `source` whose key `other` lacks, each with the non-blank line it followed."""
    other_keys = set(_keys(_split(other)))
    rows = _split(source)
    found: list[Placed] = []
    previous: str | None = None
    for raw, key in zip(rows, _keys(rows), strict=True):
        if key is not None and key not in other_keys:
            found.append(Placed(raw, previous))
        if raw.strip():
            previous = raw
    return found


def _change(before: str, after: str) -> LineChange:
    """The facts `after` has that `before` lacks, and the other way round, by key."""
    return LineChange(added=_only(after, before), removed=_only(before, after))


def _unique(placed: list[Placed]) -> list[Placed]:
    seen: set[str | None] = set()
    out: list[Placed] = []
    for item in placed:
        key = _line_key(item.line)
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out


def _places(lines: list[str]) -> list[int]:
    """For each place between lines (0 to len(lines)) the index of the opener of the code block the place is in,
    or -1 when it is in none."""
    places = [-1]
    fence: str | None = None
    start = 0
    for index, line in enumerate(lines):
        found = memory.FENCE.match(line)
        if fence is None:
            if found:
                fence, start = found.group(1), index
        elif found and found.group(1) == fence:
            fence = None
        places.append(start if fence is not None else -1)
    return places


def _put_back(lines: list[str], line: str, after: str | None) -> None:
    """Puts `line` after the last copy of `after` that is not in a code block (the top for None, else the end of
    the text), and above a code block the place is in."""
    places = _places(lines)
    wanted = 0
    if after is not None:
        found = next(
            (index + 1 for index in range(len(lines) - 1, -1, -1) if lines[index] == after and places[index + 1] == -1),
            None,
        )
        wanted = found if found is not None else max((i for i, row in enumerate(lines) if row.strip()), default=-1) + 1
    lines.insert(wanted if places[wanted] == -1 else places[wanted], line)


def _apply(text: str, change: LineChange) -> str:
    """`text` with `change` made: the facts it removes gone (every copy) and the ones it adds, unless the text
    has them, after the line they followed. `text` itself when nothing changes."""
    if not change.added and not change.removed:
        return text
    gone = {_line_key(placed.line) for placed in change.removed}
    rows = _split(text)
    kept = [row for row, key in zip(rows, _keys(rows), strict=True) if key is None or key not in gone]
    changed = len(kept) != len(rows)
    present = set(_keys(kept)) if change.added else set()
    for placed in change.added:
        key = _line_key(placed.line)
        if key is None or key in present:
            continue
        present.add(key)
        _put_back(kept, placed.line, placed.after)
        changed = True
    return ("\r\n" if "\r\n" in text else "\n").join(kept) if changed else text


def _writer_change(plan: Plan, file: str) -> LineChange:
    """The plan's change on `file`: a fact the file states more than once that the draft keeps is taken out and
    put back once, in the draft's line, where its first copy was."""
    removing = {_line_key(placed.line) for placed in plan.change.removed}
    rows = _split(file)
    seen: Counter[str] = Counter()
    anchors: dict[str, str | None] = {}
    previous: str | None = None
    for raw, key in zip(rows, _keys(rows), strict=True):
        if key is not None:
            seen[key] += 1
            anchors.setdefault(key, previous)
        if raw.strip():
            previous = raw
    repeated = [
        Placed(plan.kept[key], anchors[key])
        for key, count in seen.items()
        if count > 1 and key in plan.kept and key not in removing
    ]
    return LineChange(
        added=_unique([*plan.change.added, *repeated]),
        removed=_unique([*plan.change.removed, *repeated]),
    )


# --- The checks (RA T 9) --------------------------------------------------------------------------


def check(draft: Draft, memory_read: str) -> Plan | TidyRefusal:
    """The plan of a draft against the MEMORY.md the run read, or why nothing is written. The checks, in order:
    topic name, topic lines copied from the MEMORY.md read, lines filed, lines taken out (undated ones stay),
    lines added, and the length of the result. A new line that looks like a secret is left out, silently."""
    before = memory_read
    # 1. A topic is a lowercase name of the pattern, and never the archive (only the Maestro writes that).
    if any(name == ARCHIVE_TOPIC or not TOPIC_NAME.fullmatch(name) for name in draft.topics):
        return _refuse("tidyUpBadTopic")
    # 2. New lines that look like a secret are dropped before the diff, so no other line is placed after one.
    secret = {placed.line for placed in _change(before, draft.index).added if _looks_secret(placed.line)}
    index = "\n".join(line for line in draft.index.split("\n") if line not in secret)
    # 3. Filing only copies lines out of MEMORY.md, word for word as it has them; a title is the first line only.
    line_of: dict[str, str] = {}
    for line in _split(before):
        key = _line_key(line)
        if key is not None:
            line_of[key] = line.rstrip()
    topics: dict[str, list[str]] = {}
    for name, lines in draft.topics.items():
        copied: list[str] = []
        for at, line in enumerate(lines):
            if at == 0 and line.startswith("# "):
                copied.append(line)
                continue
            found = line_of.get(_line_key(line) or "")
            if found is None:
                return _refuse("tidyUpNotCopied")
            copied.append(found)
        topics[name] = copied
    # 4. Filed lines in all.
    filed_lines = [line for lines in topics.values() for line in lines]
    if len(filed_lines) > MAX_FILED:
        return _refuse("tidyUpTooManyFiled")
    # 5. The diff of the new index and the old; a line without a date is never taken out.
    diff = _change(before, index)
    facts = [fact for fact in _facts(_split(before)) if fact is not None and fact.key]
    undated = {fact.key for fact in facts if fact.date is None}
    change = LineChange(
        added=diff.added, removed=[placed for placed in diff.removed if _line_key(placed.line) not in undated]
    )
    # 6. What goes out and is not filed (the replaced and merged ones count) is a fifth of the facts at most.
    filed = _keys_of(filed_lines)
    archived = [placed for placed in change.removed if _line_key(placed.line) not in filed]
    if len(archived) > max(math.ceil(len(facts) / 5), len(facts) - TARGET_FACTS):
        return _refuse("tidyUpTooManyRemoved")
    # 7. What comes in, a pointer too, is at most what goes out and six.
    if len(change.added) > len(change.removed) + MAX_NEW_FACTS:
        return _refuse("tidyUpTooManyAdded")
    kept = {key: line for line in index.split("\n") if (key := _line_key(line)) is not None}
    plan = Plan(change=change, kept=kept, topics=topics, filed=filed, replaced=_keys_of(draft.replaced))
    # 8. Over the cap, any shrink helps (the next night goes on); measured as the writer makes the file, which
    # keeps the undated lines and merges the repeated facts.
    plan.made = plan.make(before)
    lines = _count_lines(plan.index)
    if lines > memory.CAP and lines >= _count_lines(before):
        return _refuse("tidyUpTooLong")
    written = {name: sum(1 for line in copied if not line.startswith("# ")) for name, copied in topics.items()}
    plan.summary = summary_of(plan, written=written, made=plan.made)
    return plan


# --- What it writes, and the summary (RA T 10.3, 10.5, 14) ----------------------------------------


def _today(today: date | str) -> str:
    return today.isoformat() if isinstance(today, date) else today


def archive_lines(plan: Plan, removed: list[str], today: date | str) -> list[str]:
    """The lines the `archive.md` takes, marked, for the lines MEMORY.md really loses: one that went to a topic
    (exactly as the topic has it) is not archived; a replaced one has no mark of origin and its words in `~~`;
    any other keeps its line (date and mark of origin) and is marked as moved."""
    day = _today(today)
    in_topics = {line.rstrip() for lines in plan.topics.values() for line in lines}
    out: list[str] = []
    for line in removed:
        key = _line_key(line)
        if key is None or (key in plan.filed and line.rstrip() in in_topics):
            continue
        if key not in plan.replaced:
            out.append(tidy_texts.ARCHIVE_MOVED.format(line=line.rstrip(), today=day))
            continue
        fact = _parse(line)
        out.append(
            tidy_texts.ARCHIVE_REPLACED.format(
                date=f"{fact.date} " if fact and fact.date else "",
                text=_fact_words(line),
                today=day,
            )
        )
    return out


def _fact_words(line: str) -> str:
    """The words of a fact line as written: no list marker, date or mark of origin."""
    fact = _parse(line)
    return fact.text if fact else line.strip()


def summary_of(plan: Plan, *, written: dict[str, int], made: Made) -> Summary:
    """What a tidy-up changed: `made` is what the plan made of the MEMORY.md and `written` the lines each topic
    file really took (titles aside)."""
    asked, change = made.asked, made.change
    removed = [(key, placed.line) for placed in change.removed if (key := _line_key(placed.line)) is not None]
    removed_keys = {key for key, _ in removed}
    asked_removed = _keys_of([placed.line for placed in asked.removed])
    filed = []
    for topic, lines in plan.topics.items():
        gone = len(_keys_of(lines) & removed_keys)
        count = max(written.get(topic, 0), gone)
        if count > 0:
            filed.append({"topic": topic, "count": count})
    return {
        "learned": [_fact_words(placed.line) for placed in change.added if not _POINTER.search(placed.line)],
        "replaced": [_fact_words(line) for key, line in removed if key in plan.replaced],
        "filed": filed,
        "moved": sum(1 for key, _ in removed if key not in plan.filed and key not in plan.replaced),
        "merged": sum(1 for placed in asked.added if _line_key(placed.line) in asked_removed),
    }


def change_count(summary: Summary) -> int:
    """The "N changes" of a summary: what it learned, replaced, filed, moved and merged."""
    return (
        len(summary["learned"])
        + len(summary["replaced"])
        + sum(entry["count"] for entry in summary["filed"])
        + summary["moved"]
        + summary["merged"]
    )
