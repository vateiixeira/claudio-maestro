"""Every `maestro <group> <command> [--flag]...` that the texts and the guides of the bots cite between
backticks is a command the parser of `maestro` accepts, with each flag it cites (ruling 189 of the
ledger): an agent that copies a command from a text must never find it unknown.

What is read: the texts an agent reads (`bots/texts.py`, `bots/items_texts.py`), where the commands are
whatever the module's strings spell out once put together, and the guide and the stub of the skill
(`skill_docs/bots/guide.md`, `SKILL.md`), in their backticks and in their fenced blocks."""

import argparse
import re
from pathlib import Path

import pytest

from claudio_maestro.bots import items_texts, texts
from claudio_maestro.maestro_cli import __main__ as maestro_main
from claudio_maestro.maestro_cli import skills

SPAN = re.compile(r"`([^`\n]+)`")
FLAG = re.compile(r"(?<![\w-])(--[a-z][a-z0-9-]*)")
NAME = re.compile(r"^[a-z][a-z0-9-]*$")
GLOBAL_FLAGS = {"--json", "--full", "--help"}

DOCS = Path(skills.__file__).parent / "skill_docs" / "bots"

# Command groups that the texts already cite and that a later task of the same milestone adds to the
# CLI (milestone 50, task 11: `maestro automations ...`, with `trigger-options`, `create` and `watch-pr`).
# While the parser has no such group the check lets its commands pass; once the group exists they are
# checked like any other, so this tolerance ends by itself when the CLI lands.
PENDING_GROUPS = frozenset({"automations"})
# The same for a command of an existing group (milestone 51: `RULES_L10` cites `maestro bot look-around set`
# before the CLI has it; the task that adds the command ends the tolerance by itself).
PENDING_COMMANDS = frozenset({("bot", "look-around")})


def _strings(value, seen: set[int] | None = None):
    """Every string a module-level value holds, in lists, tuples and dictionaries too."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, (list, tuple, set, frozenset)):
        for entry in value:
            yield from _strings(entry)
    elif isinstance(value, dict):
        for entry in value.values():
            yield from _strings(entry)


def _module_texts(module) -> list[tuple[str, str]]:
    found = []
    for name, value in vars(module).items():
        if name.startswith("_") or name.isupper() is False:
            continue
        found += [(f"{module.__name__}.{name}", text) for text in _strings(value)]
    return found


def _doc_spans(text: str) -> list[str]:
    """The backtick spans of a Markdown file, and the lines of its fenced blocks that start a command."""
    spans = [span.replace("\\|", "|") for span in SPAN.findall(text)]
    fenced = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
        elif fenced and line.strip().startswith("maestro "):
            spans.append(line.strip())
    return spans


def cited() -> list[tuple[str, str]]:
    """`(where, command)` for every command cited in the texts and the guides."""
    found: list[tuple[str, str]] = []
    for module in (texts, items_texts):
        for where, text in _module_texts(module):
            found += [(where, span) for span in SPAN.findall(text) if span.startswith("maestro ")]
    for name in ("guide.md", "SKILL.md"):
        text = (DOCS / name).read_text(encoding="utf-8")
        found += [(name, span) for span in _doc_spans(text) if span.startswith("maestro ")]
    return found


def _subcommands(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser] | None:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return dict(action.choices)
    return None


def _subcommand(parser: argparse.ArgumentParser, name: str) -> argparse.ArgumentParser:
    return (_subcommands(parser) or {}).get(name, argparse.ArgumentParser())


def _flags_of(parser: argparse.ArgumentParser) -> set[str]:
    return {option for action in parser._actions for option in action.option_strings}


def check(command: str, root: argparse.ArgumentParser) -> str | None:
    """Why the parser would not take the command as cited, or None when it would."""
    tokens = command.split()[1:]
    if tokens and tokens[0] in PENDING_GROUPS and tokens[0] not in (_subcommands(root) or {}):
        return None
    if tuple(tokens[:2]) in PENDING_COMMANDS and tokens[1] not in (_subcommands(_subcommand(root, tokens[0])) or {}):
        return None
    parser = root
    for token in tokens:
        choices = _subcommands(parser)
        if choices is None or not NAME.match(token):
            break  # the arguments of the command: a placeholder, a flag, a value
        if token not in choices:
            return f"`{token}` is no command of `{parser.prog}` (it has {', '.join(choices)})"
        parser = choices[token]
    known = _flags_of(parser) | GLOBAL_FLAGS
    unknown = [flag for flag in FLAG.findall(command) if flag not in known]
    if unknown:
        return f"`{parser.prog}` takes no {', '.join(unknown)}"
    return None


def test_cited_commands():
    root = maestro_main._parser()
    commands = cited()
    assert len(commands) > 40, "the texts and the guides should cite many commands"
    problems = []
    for where, command in commands:
        problem = check(command, root)
        if problem:
            problems.append(f"{where}: `{command}`: {problem}")
    assert problems == []


def test_the_check_finds_a_command_or_a_flag_the_parser_does_not_take():
    root = maestro_main._parser()
    assert check("maestro bot item add --title x --for bot:ana --chat chat:1", root) is None
    assert check("maestro bot item <cancel|comment|done|set> {n}", root) is None
    assert check("maestro skills get bots", root) is None
    assert check("maestro bot item fly --title x", root) is not None
    assert check("maestro bot item add --colour red", root) is not None
    assert check("maestro orchestration send --to bot:x --type status --item 3", root) is None
    assert check("maestro orchestration send --to bot:x --nope", root) is not None


def test_a_pending_group_is_let_through_only_while_the_parser_lacks_it():
    root = maestro_main._parser()
    if "automations" not in (_subcommands(root) or {}):
        assert check("maestro automations trigger-options --bot <seu nome>", root) is None
        assert check("maestro automations nope --nothing", root) is None
    # with the group in the parser, the same command is checked like any other
    group = argparse.ArgumentParser(prog="maestro")
    commands = group.add_subparsers()
    automations = commands.add_parser("automations")
    automations.add_subparsers().add_parser("list")
    assert check("maestro automations list", group) is None
    assert check("maestro automations trigger-options --bot x", group) is not None


@pytest.mark.parametrize("name", ["guide.md", "SKILL.md"])
def test_the_docs_cite_commands_in_backticks_or_fences(name):
    spans = [span for span in _doc_spans((DOCS / name).read_text(encoding="utf-8")) if span.startswith("maestro ")]
    assert spans, name
