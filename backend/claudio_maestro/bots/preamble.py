"""The preamble in the system prompt of every bot session (Orca `bot-preamble.ts`, RB A.1).

Sections, joined by a blank line: the opening, `## Tools`, `## SOUL.md` with the SOUL.md, the line
with the bot's name, `## Projeto`, `## MEMORY.md` with the quoted memory, `## Rules`. Tools come before
SOUL.md and MEMORY.md so that a remembered listing never outranks them; the name and the project come
after SOUL.md so that the current ones outrank what SOUL.md states.
"""

import hashlib

from claudio_maestro.bots import texts
from claudio_maestro.bots.linked_project import LinkedProject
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


def project_section(project: LinkedProject | None) -> str:
    """`## Projeto`: where the bot works when its owner says nothing else, and how a new worker
    reaches the repositories there."""
    if project is None:
        return "## Projeto\n\n" + texts.PROJECT_NONE
    lines = [texts.PROJECT_LINE.format(name=project.name, path=project.path)]
    if not project.available:
        lines.append(texts.PROJECT_UNAVAILABLE)
    elif project.repos == (project.path,):
        lines.append(texts.PROJECT_IS_REPO.format(path=project.path))
    elif project.repos:
        lines.append(texts.PROJECT_SUBFOLDER_REPOS.format(paths=", ".join(project.repos)))
    else:
        lines.append(texts.PROJECT_NO_REPO.format(path=project.path))
    return "## Projeto\n\n" + "\n".join(lines)


def build_preamble(
    *, name: str, soul: str, memory: str, project: LinkedProject | None = None
) -> str:
    return "\n\n".join(
        [
            texts.OPENING.format(name=name),
            _tools(),
            "## SOUL.md\n\n" + (soul.strip() or texts.EMPTY),
            name_line(name),
            project_section(project),
            "## MEMORY.md\n\n" + quoted_memory(memory),
            _rules(),
        ]
    )


def rules_block(name: str, project: LinkedProject | None = None) -> str:
    """The name line, the project, Tools and Rules: what a rules update sends to a chat that is
    already open."""
    return "\n\n".join([name_line(name), project_section(project), _tools(), _rules()])


def rules_key(name: str, project: LinkedProject | None = None) -> str:
    """The fingerprint of `rules_block`; it changes when the build, the rules, the name or the
    project change."""
    block = rules_block(name, project)
    return hashlib.sha256(f"{_RULES_KEY_VERSION}\n{block}".encode()).hexdigest()
