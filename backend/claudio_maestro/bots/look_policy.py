"""What a Look around run may do: read.

A port of `bot-look-around-policy.ts` and `bot-look-around-shell-syntax.ts` of the Orca, without PowerShell,
Windows or connectors (decision D3 of the texts appendix). Pure and standard library only: the caller (the
`PreToolUse` hook of the run and the runtime socket) asks `tool_decision` for a tool call and gets `None` to
allow it or the refusal text to give back to the model. Anything not listed is refused.

The parser is deliberately narrow. A command is a chain of parts split at `;`, `&&` and `||` outside single
quotes; each part is plain words or `'single quoted text'` and may end in ` 2>&1` or ` 2>/dev/null`; nothing
else (pipes, other redirects, expansion, globs, double quotes) is read. It is not `shlex`: it refuses what the
Orca refuses.
"""

import re
from collections.abc import Callable
from typing import Any

from claudio_maestro.bots import look_texts as texts

LOOK_AROUND_REFUSAL = texts.LOOK_AROUND_REFUSAL

# --- What a look may run -----------------------------------------------------------------------------------

# Read-only commands, by program then subcommand words; the subcommand must come first (so
# `git -C x log` is not `git log`).
READ_COMMANDS: dict[str, tuple[tuple[str, ...], ...]] = {
    "maestro": (
        ("bot", "list"),
        ("bot", "chats"),
        ("bot", "connectors"),
        ("bot", "item", "list"),
        ("bot", "item", "show"),
        ("bot", "work", "list"),
        ("bot", "suggest"),
        ("automations", "list"),
        ("automations", "show"),
        ("repo", "list"),
        ("worktree", "ps"),
    ),
    "gh": (
        ("pr", "view"),
        ("pr", "list"),
        ("pr", "checks"),
        ("pr", "diff"),
        ("issue", "view"),
        ("issue", "list"),
        ("run", "view"),
        ("run", "list"),
    ),
    "git": (
        ("log",),
        ("show",),
        ("diff",),
        ("status",),
        ("branch",),
        ("rev-parse",),
        ("ls-files",),
    ),
}

# Claude tools that only read, or only look up other tools.
READ_TOOLS = frozenset({"Read", "Grep", "Glob", "LS", "TodoWrite", "ToolSearch"})

# A second guard for the run: tools the CLI never offers it.
LOOK_DISALLOWED_TOOLS = (
    "Write",
    "Edit",
    "MultiEdit",
    "NotebookEdit",
    "WebFetch",
    "WebSearch",
    "Task",
    "Agent",
)

# The methods of the runtime socket a look may call: the ones that only read. The Orca's
# `READ_ORCHESTRATION_METHODS` mapped to the names this runtime has, plus the reads of the bots, items and
# automations. Anything else, from a look, is refused with `LOOK_AROUND_REFUSAL` by the socket.
LOOK_READ_RPC_METHODS = frozenset({
    # The probe of the socket: who answers and who calls (the Orca's `callerShow`).
    "status",
    # Orchestration: what `runList|runShow|runCurrent|taskList|workerList|workerShow|dispatchShow|gateList`
    # and `check` of the Orca read. `check` only reads the look's own mailbox.
    "orchestration.runList",
    "orchestration.runShow",
    "orchestration.runCurrent",
    "orchestration.taskList",
    "orchestration.workerList",
    "orchestration.workerShow",
    "orchestration.dispatchShow",
    "orchestration.gateList",
    "orchestration.check",
    # Bots: `maestro bot list|chats|work list` (not `chats.open`, which changes the open chats).
    "bots.list",
    "bots.connectors",
    "bots.chats",
    "bots.work.list",
    # Items: `maestro bot item list|show` (every other `bots.items.*` writes).
    "bots.items.list",
    "bots.items.show",
    # The one write a look has: a suggestion for the owner's list (created by task 7).
    "bots.suggest",
    # Workspace: `maestro repo list` and `maestro worktree ps`.
    "repo.list",
    "worktree.ps",
    # Automations: `maestro automations list|show`, and the two reads behind `runs` and the trigger guide.
    "automation.list",
    "automation.show",
    "automation.runs",
    "automation.triggerOptions",
})

# --- Arguments that make a read command write, run something or send something -----------------------------


def _maestro_refused(word: str) -> bool:
    # Joining a channel, saving a downloaded file, writing an output file, an offer.
    return re.match(r"--(join|download|out|offer)", word) is not None


def _gh_refused(word: str) -> bool:
    # Bundled short flags (`-iXPOST`, `-if`) count: any single-dash word naming X, f or F.
    return (
        re.match(r"--(method|input|field|raw-field)", word) is not None
        or re.match(r"-[^-]*[XfF]", word) is not None
    )


def _git_refused(word: str) -> bool:
    # Output files, external programs, and pathspec magic.
    return (
        word.startswith("-c")
        or re.match(r"-[^-]*o", word) is not None
        or re.match(r"--(output|exec|ext-diff|textconv|upload-pack|receive-pack)", word) is not None
        or word.startswith(":")
    )


REFUSED_ARGUMENTS: dict[str, Callable[[str], bool]] = {
    "maestro": _maestro_refused,
    "gh": _gh_refused,
    "git": _git_refused,
}

# The only repo values gh may take: `owner/repo`, or `github.com/owner/repo`.
_GITHUB_REPO = re.compile(r"(?:github\.com/)?[A-Za-z0-9._-]+/[A-Za-z0-9._-]+\Z")
# The only URLs gh may take.
_GITHUB_URL = re.compile(r"https://github\.com/")

# `git branch` only lists: with these, or none.
_GIT_BRANCH_LISTING = frozenset({"-a", "-r", "--all", "--remotes"})

# Flags of `maestro` that take the next word as their value; every other `--flag` is read as a switch, so
# a word after it still counts as a command word (it can only refuse more, never less).
_CLI_VALUE_FLAGS = frozenset({"bot"})


def _gh_stays_on_github(args: list[str]) -> bool:
    """gh reads only github.com, by allow-list: any other repo or URL is a host gh would contact."""
    for index, word in enumerate(args):
        previous = args[index - 1] if index > 0 else None
        if previous in ("-R", "--repo"):
            if not _GITHUB_REPO.match(word):
                return False
            continue
        if word.startswith("--repo="):
            if not _GITHUB_REPO.match(word[len("--repo="):]):
                return False
            continue
        # `--web`/`--web=<bool>` opens a browser; `-Rhost/o/r` or a bundle hides a value.
        if (
            word == "--web"
            or word.startswith("--web=")
            or (re.match(r"-[^-]*[Rw]", word) is not None and word != "-R")
        ):
            return False
        if "://" in word and not _GITHUB_URL.match(word):
            return False
    return True


def _cli_positional_words(args: list[str]) -> list[str]:
    """The words the CLI reads as the command path: a value flag takes the next word as its value, so
    `--bot open` names a bot while `--json open` is still `open`."""
    positional: list[str] = []
    index = 0
    while index < len(args):
        word = args[index]
        if not word.startswith("--"):
            positional.append(word)
        elif (
            "=" not in word
            and word[2:] in _CLI_VALUE_FLAGS
            and index + 1 < len(args)
            and not args[index + 1].startswith("--")
        ):
            index += 1
        index += 1
    return positional


# --- Characters, words and chains --------------------------------------------------------------------------

# A shell can read nothing else into these: no globs, braces, tildes, history or expansion.
_PLAIN_WORD = re.compile(r"[A-Za-z0-9._/:=@,+-]+\Z")
# Curly quotes and these dashes could close a quoted value early in some shells and programs.
_CURLY_QUOTE_OR_DASH = re.compile(r"[\u2013-\u201e]")
# Control and invisible characters a shell or a program may read differently from this check.
_INVISIBLE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\x85\u2028\u2029\ufeff]")
_WORD = re.compile(r"(?:(?<=[ \t])|^)(?:'([^'\n\r]*)'|([^\s']+))(?=[ \t]|\Z)")
_TRAILING_REDIRECT = re.compile(r"[ \t]+2>(?:&1|/dev/null)\Z")

# A shell wrapper: a bare shell name or a system shell path, and nothing else before it, or the prefix could
# itself run something. The command is one word of literal runs: 'single quotes', "double quotes" with no `$`,
# backtick or `!` and only the `\"` and `\\` escapes, and `\'`. Single-quoted runs never touch, since zsh's
# RC_QUOTES reads `''` as `'`.
_SHELL_WRAPPER = re.compile(
    r"""^(?:(?:/usr|/usr/local|/opt/homebrew)?/bin/)?(?:ba|z)?sh[ \t]+-l?c[ \t]+"""
    r"""((?:'[^']*'(?!')|"(?:[^"\\$`!]|\\["\\])*"|\\')+)\Z"""
)
_LITERAL_RUN = re.compile(r"""'([^']*)'|"((?:[^"\\]|\\.)*)"|\\(')""")

# Shell syntax a look command may not use, named for the refusal, in the order the Orca tests it: the
# pattern, the text of the refusal, and whether the matched text is shown.
_SHELL_SYNTAX: tuple[tuple[re.Pattern[str], str, bool], ...] = (
    (re.compile(r"\n|\r"), texts.LOOK_SYNTAX_SECOND_LINE, False),
    (re.compile('"'), texts.LOOK_SYNTAX_DOUBLE_QUOTES, False),
    (re.compile(r"\|"), texts.LOOK_SYNTAX_PIPE, True),
    (re.compile(r"[0-9]*(?:>>?|<)(?:&[0-9]*-?)?"), texts.LOOK_SYNTAX_REDIRECT, True),
    (re.compile(r"&"), texts.LOOK_SYNTAX_BACKGROUND, True),
    (re.compile(r"\$\(?|`"), texts.LOOK_SYNTAX_EXPANSION, True),
)

_SUBCOMMAND_WORD = re.compile(r"[a-z][a-z-]*\Z")


def _syntax_refusal(what: str) -> str:
    return texts.LOOK_SYNTAX_REFUSAL.format(what=what)


def _not_a_read(what: str) -> str:
    return texts.LOOK_NOT_A_READ.format(what=what)


def _trim_blanks(text: str) -> str:
    """Strips spaces and tabs only: `strip()` would also take newlines and a BOM the shell still reads."""
    return re.sub(r"^[ \t]+|[ \t]+\Z", "", text)


def _character_refusal(command: str) -> str | None:
    """Why a command's characters can't be checked as written: control or invisible characters, or curly
    quotes and dashes. None when they can."""
    if _INVISIBLE.search(command):
        return _syntax_refusal(texts.LOOK_SYNTAX_CONTROL)
    curly = _CURLY_QUOTE_OR_DASH.search(command)
    if curly:
        return _syntax_refusal(texts.LOOK_SYNTAX_CURLY.format(char=curly.group(0)))
    return None


def _unwrap_shell(command: str) -> str:
    """The command a shell wrapper runs, checked whole; anything else, trimmed."""
    trimmed = _trim_blanks(command)
    wrapped = _SHELL_WRAPPER.match(trimmed)
    if wrapped is None:
        return trimmed

    def literal(run: re.Match[str]) -> str:
        single, double, quote = run.groups()
        if single is not None:
            return single
        if double is not None:
            return re.sub(r"\\(.)", r"\1", double)
        return quote

    return _LITERAL_RUN.sub(literal, wrapped.group(1))


def _words(command: str) -> list[str] | None:
    """Splits a command into words: plain words, or single-quoted text with no quote inside. None for
    anything else, so no shell syntax (piping, redirection, expansion, globs) reaches the checks."""
    out: list[str] = []
    consumed = ""
    for match in _WORD.finditer(command):
        quoted, plain = match.group(1), match.group(2)
        if plain is not None and (not _PLAIN_WORD.match(plain) or plain.startswith("=")):
            return None
        out.append(quoted if quoted is not None else plain)
        consumed += match.group(0)
    # Anything a word didn't take (a stray quote, a newline) is syntax this check can't read.
    if re.sub(r"[ \t]", "", consumed) != re.sub(r"[ \t]", "", command):
        return None
    return out


def _chain_parts(command: str) -> list[str]:
    """Splits a command at `;`, `&&` and `||` outside single quotes. Where this misreads the shell's
    quoting, a part keeps a stray quote and `_words` refuses it."""
    parts: list[str] = []
    start = 0
    quoted = False
    index = 0
    while index < len(command):
        char = command[index]
        if char == "'":
            quoted = not quoted
        elif not quoted and (
            char == ";" or (char in "&|" and command[index + 1 : index + 2] == char)
        ):
            parts.append(_trim_blanks(command[start:index]))
            if char != ";":
                index += 1
            start = index + 1
        index += 1
    parts.append(_trim_blanks(command[start:]))
    return parts


def _shell_syntax_refusal(command: str) -> str:
    """Names the shell syntax that kept `command` from splitting into plain words."""
    unquoted = re.sub(r"'[^'\n\r]*'", "''", command)
    for pattern, name, show in _SHELL_SYNTAX:
        match = pattern.search(unquoted)
        if match:
            return _syntax_refusal(name.format(text=match.group(0)) if show else name)
    word = next((part for part in re.split(r"[ \t]+", unquoted) if part and not _PLAIN_WORD.match(part)), None)
    return _syntax_refusal(texts.LOOK_SYNTAX_WORD.format(word=word if word is not None else command))


# --- The decision ------------------------------------------------------------------------------------------


def _part_refusal(part: str) -> str | None:
    """Why one part of a chain is not a read the run may make, or None when it is."""
    read = _TRAILING_REDIRECT.sub("", part, count=1)
    parsed = _words(read)
    if parsed is None:
        return _shell_syntax_refusal(read)
    if not parsed:
        return _not_a_read(texts.LOOK_WHAT_EMPTY)
    program, rest = parsed[0], parsed[1:]
    # A bare name, so PATH picks the real program, not `./gh` or `node_modules/.bin/git`; an environment
    # assignment (`FOO=1 gh`) is no name at all.
    allowed = READ_COMMANDS.get(program, ())
    path = next((candidate for candidate in allowed if tuple(rest[: len(candidate)]) == candidate), None)
    if path is None:
        end = next((i for i, word in enumerate(rest) if not _SUBCOMMAND_WORD.match(word)), -1)
        subcommand = rest[: min(3, 3 if end == -1 else end)]
        return _not_a_read(texts.LOOK_WHAT_NOT_READ.format(command=" ".join([program, *subcommand])))
    name = " ".join([program, *path])
    args = rest[len(path) :]
    is_refused = REFUSED_ARGUMENTS[program]
    refused = next((word for word in args if is_refused(word)), None)
    if refused is not None:
        return _not_a_read(texts.LOOK_WHAT_MORE_THAN_READ.format(argument=refused, command=name))
    if name == "maestro bot connectors":
        invalid = next((word for word in args if word not in ("--json", "--full", "--help", "-h")), None)
        if invalid is not None:
            return _not_a_read(texts.LOOK_WHAT_MORE_THAN_READ.format(argument=invalid, command=name))
    if name == "maestro bot chats" and "open" in _cli_positional_words(args):
        return _not_a_read(texts.LOOK_WHAT_CHATS_OPEN)
    if program == "gh" and not _gh_stays_on_github(args):
        return _not_a_read(texts.LOOK_WHAT_GITHUB_ONLY.format(command=name))
    if path[0] == "branch" and not all(word in _GIT_BRANCH_LISTING for word in args):
        return _not_a_read(texts.LOOK_WHAT_GIT_BRANCH)
    return None


def bash_decision(command: str) -> str | None:
    """Why a shell command is not reads the run may make, or None when it is: each part of a chain is
    held to the same rules, and one refused part refuses the whole command."""
    unwrapped = _unwrap_shell(command)
    characters = _character_refusal(unwrapped)
    if characters is not None:
        return characters
    parts = _chain_parts(unwrapped)
    for part in parts:
        refusal = _part_refusal(part)
        if refusal is not None:
            if len(parts) > 1:
                return texts.LOOK_REFUSED_PART.format(
                    refusal=refusal, part=part or texts.LOOK_EMPTY_PART
                )
            return refusal
    return None


def tool_decision(tool: str, tool_input: dict[str, Any]) -> str | None:
    """None allows the tool call; a text refuses it (and says what to do instead)."""
    if tool in READ_TOOLS:
        return None
    if tool == "Bash":
        command = tool_input.get("command") if isinstance(tool_input, dict) else None
        if not isinstance(command, str):
            return _not_a_read(texts.LOOK_WHAT_MISSING)
        return bash_decision(command)
    # MCP tools, writes, web fetches, subagents and anything new.
    return texts.LOOK_TOOL_REFUSAL.format(tool=tool)
