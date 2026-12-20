"""The preamble in the system prompt of every bot session (Orca `bot-preamble.ts`, RB A.1).

Sections, joined by a blank line: the opening, `## Tools`, `## SOUL.md` with the SOUL.md, the line
with the bot's name, `## MEMORY.md` with the quoted memory, `## Rules`. Tools come before SOUL.md and
MEMORY.md so that a remembered listing never outranks them; the name comes after SOUL.md so that the
current name outranks the one SOUL.md states.
"""

import hashlib

from claudio_maestro.bots import texts
from claudio_maestro.bots.memory import loaded_lines

_RULES_KEY_VERSION = "v4"

def _omitted_line(omitted: int) -> str:
    if omitted == 1:
        return "(1 linha a mais no MEMORY.md não carregada)"
    return f"({omitted} linhas a mais no MEMORY.md não carregadas)"


def quoted_memory(memory: str) -> str:
    """The label and the memory, fenced as notes to consult: up to 200 lines, then how many were left."""
    if not memory.strip():
        body = texts.EMPTY
    else:
        lines, omitted = loaded_lines(memory)
        body = "\n".join([*lines, _omitted_line(omitted)] if omitted else lines)
    return texts.MEMORY_LABEL + "\n" + texts.fence(body)


def _tools() -> str:
    return "## Tools\n\n" + "\n".join(texts.TOOLS)


def _rules() -> str:
    return "## Rules\n\n" + "\n".join(texts.RULES)


def name_line(name: str) -> str:
    return texts.NAME_LINE.format(name=name)


def build_preamble(*, name: str, soul: str, memory: str) -> str:
    return "\n\n".join(
        [
            texts.OPENING.format(name=name),
            _tools(),
            "## SOUL.md\n\n" + (soul.strip() or texts.EMPTY),
            name_line(name),
            "## MEMORY.md\n\n" + quoted_memory(memory),
            _rules(),
        ]
    )


def rules_block(name: str) -> str:
    """The name line, Tools and Rules: what a rules update sends to a chat that is already open."""
    return "\n\n".join([name_line(name), _tools(), _rules()])


def rules_key(name: str) -> str:
    """The fingerprint of `rules_block(name)`; it changes when the build, the rules or the name change."""
    return hashlib.sha256(f"{_RULES_KEY_VERSION}\n{rules_block(name)}".encode()).hexdigest()
