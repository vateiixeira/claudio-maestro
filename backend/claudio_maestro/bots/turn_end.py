"""What the end of a bot's turn does to its memory files (RB A.4.4, A.3.14): the new facts get their
origin mark, a line taken out any other way than `forget` comes back, and what the turn changed
becomes a card for the owner.

Only files here: the service decides when, takes the memory lock and writes the record.
"""

import logging
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from claudio_maestro.automations import texts as automation_texts
from claudio_maestro.bots import home as bot_home
from claudio_maestro.bots import memory

logger = logging.getLogger(__name__)

# The mark of a fact that arrived with mail of an agent (the person speaking leaves none).
OUTSIDE_LABEL = "outro agente"
# The mark of a fact a run of an automation wrote, when the automation (and so its name) is gone.
AUTOMATION_LABEL = "automação"
CARD_HEAD = "Memória atualizada"
OTHER_CHANGE = "MEMORY.md alterado"
# Times to read the file again when somebody wrote it while the turn's end was working on it.
ATTEMPTS = 3


def automation_label(conn: sqlite3.Connection, run_id: str) -> str:
    """The mark of the facts a turn wrote that answered the run `run_id`: "Automação <name>", from the
    automation the run belongs to (`AUTOMATION_LABEL` when it is gone)."""
    row = conn.execute(
        "SELECT a.name FROM automation_runs r JOIN automations a ON a.id = r.automation_id WHERE r.id = ?",
        (run_id,),
    ).fetchone()
    return automation_texts.MEMORY_SOURCE.format(name=row["name"]) if row is not None else AUTOMATION_LABEL


@dataclass
class Settled:
    """`before` is the memory the Maestro last knew, `final` what the file holds now (marks and
    restored lines included)."""

    before: str
    final: str


def settle_memory(home: Path, before: str, forgotten: set[str], label: str | None) -> Settled | None:
    """Mark the new facts of the bot's MEMORY.md with `label`, put back the facts that vanished
    without `forget`, and write the file when that changed it (atomically, never through a link).
    None when the file cannot be settled: it is a link, is gone or unreadable, or kept changing."""
    path = home / "MEMORY.md"
    if path.is_symlink() or not path.is_file():
        return None
    for _ in range(ATTEMPTS):
        after = bot_home.read_memory(home)
        if not after and path.stat().st_size:
            return None  # not text: leave it as it is
        final = memory.tag_new_facts(
            before, memory.restore_lost(before, after, forgotten=forgotten), label
        )
        if final == after:
            return Settled(before, final)
        # Another chat of the bot may be writing: only replace what was read.
        if bot_home.read_memory(home) != after:
            continue
        memory._write_atomic(path, final)
        return Settled(before, final)
    logger.warning("O MEMORY.md de %s mudou durante o fim do turno; fica para o próximo", home)
    return None


def topic_state(home: Path) -> dict[str, str]:
    """What the files of `memory/` hold now (see `memory.topic_changes`)."""
    try:
        return memory.topic_changes(home, {})[1]
    except OSError:
        logger.exception("Falha ao ler os tópicos de %s", home)
        return {}


def touched_topics(before: dict[str, str], after: dict[str, str]) -> dict[str, str | None]:
    """The topic files that are new, changed or gone between two states, name -> what it holds now
    (None for a deleted file)."""
    changes: dict[str, str | None] = {
        name: value for name, value in after.items() if before.get(name) != value
    }
    changes.update({name: None for name in before if name not in after})
    return dict(sorted(changes.items()))


def card_summary(added: int, removed: int, notes: int, other: bool) -> str:
    """"Memória atualizada · 2 adicionadas, 1 removida" (and the notes, or a change that is
    no fact)."""
    parts = []
    if added:
        parts.append(f"{added} {'adicionada' if added == 1 else 'adicionadas'}")
    if removed:
        parts.append(f"{removed} {'removida' if removed == 1 else 'removidas'}")
    if notes:
        parts.append(f"{notes} {'nota alterada' if notes == 1 else 'notas alteradas'}")
    if other:
        parts.append(OTHER_CHANGE)
    return f"{CARD_HEAD} · " + ", ".join(parts)
