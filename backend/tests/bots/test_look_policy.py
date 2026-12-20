"""The read-only policy of the Look around: a port of the table of `bot-look-around-policy.test.ts`.

Each row is a command and either ALLOW or a text the refusal must contain (the refusal is the
Portuguese literal of `look_texts.py`). No PowerShell, no Windows and no connector rows (decision D3)."""

import pytest

from claudio_maestro.bots import look_policy, look_texts
from claudio_maestro.runtime_rpc.methods import METHODS

ALLOW = "allow"

BASH: list[tuple[str, str]] = [
    ("gh pr view 12 --repo o/r", ALLOW),
    ("maestro bot list", ALLOW),
    ("maestro bot item show 3", ALLOW),
    ("maestro bot chats --bot ranger", ALLOW),
    ("maestro bot chats open chat:1 --bot ranger", "muda quais chats estão abertos"),
    ("maestro bot chats --bot ranger open chat:1", "muda quais chats estão abertos"),
    ("maestro bot chats --json open chat:1", "muda quais chats estão abertos"),
    ("maestro bot chats --bot open", ALLOW),
    ("git log -3", ALLOW),
    ("gh pr list --search 'is:open draft'", ALLOW),
    ("gh pr list --author @me --json number,title", ALLOW),
    ("gh pr checks 12 2>&1", ALLOW),
    ("gh pr checks 12 2>/dev/null", ALLOW),
    ("git status && git log -3", ALLOW),
    ("git log -3; git status", ALLOW),
    ("git log -3 ; git status ; git diff", ALLOW),
    ("git status&&git log -1", ALLOW),
    ("gh pr view 12 || gh pr list", ALLOW),
    ("gh pr checks 12 2>&1 && gh run list --limit 5 2>/dev/null", ALLOW),
    ("gh pr list --search 'a;b && c || d'", ALLOW),
    ("maestro bot list && maestro bot chats", ALLOW),
    ("/bin/zsh -lc 'git status && git log -3 2>&1'", ALLOW),
    ("/bin/sh -c 'git status'", ALLOW),
    ("/opt/homebrew/bin/bash -lc 'git log -3'", ALLOW),
    ("sh -c 'git status'", ALLOW),
    ("bash -lc 'gh pr list --repo o/r'", ALLOW),
    # A shell wrapper unwraps only after a bare shell name or a system shell path.
    ("{touch,/tmp/pwned};/bin/sh -c 'git status'", '"{touch,/tmp/pwned}"'),
    ("echo>pwned;/bin/sh -c 'git status'", 'um redirecionamento (">")'),
    ("rm${IFS}-rf${IFS}x;/bin/sh -c 'git status'", 'expansão ("$")'),
    ("$(id)/sh -c 'git status'", 'expansão ("$(")'),
    ("`id`/sh -c 'git status'", 'expansão ("`")'),
    ("./sh -c 'git status'", '"./sh" não é uma leitura'),
    ("/tmp/evil/bash -c 'git status'", '"/tmp/evil/bash" não é uma leitura'),
    ("sh\n-c 'git status'", "uma segunda linha"),
    ("/usr/bin/zsh -lc 'git status; rm x'", '"rm x" não é uma leitura'),
    # Codex joins argv with shlex: a script with a ' is double-quoted, or split into runs.
    (
        """/bin/zsh -lc "maestro bot suggest --title 'Follow up' --why 'Needs review' --ask 'Do it'""" + '"',
        ALLOW,
    ),
    (r"""/bin/zsh -lc 'maestro bot suggest --title '"'A b' --why 'c d'""" + '"', ALLOW),
    (r"""/bin/zsh -lc 'gh pr list --search '"'"'a b'"'"''""", ALLOW),
    (r"""/bin/zsh -lc 'gh pr list --search '\''a b'"'"' --json '"'"'c, d'\'""", ALLOW),
    (
        r"""/bin/zsh -lc "maestro bot suggest --title 'Ship it"'!'"' --why 'a\\b'""" + '"',
        ALLOW,
    ),
    ('/bin/zsh -lc "git log; rm x"', '"rm x" não é uma leitura'),
    (r"""/bin/zsh -lc 'gh pr list --search '"'"'a'"'"'; rm x'""", '"rm x" não é uma leitura'),
    (r"""/bin/zsh -lc 'gh pr list --search '"'"'a'"'"' $(id)'""", 'expansão ("$(")'),
    (r"""/bin/zsh -lc 'maestro bot suggest --title '"'"'a b'""", "\"'a\""),
    (r"""/bin/zsh -lc 'git status'"'""", "aspas duplas"),
    (r"""/bin/zsh -lc "gh pr list --search '$(id)'""" + '"', "aspas duplas"),
    (r"""/bin/zsh -lc "gh pr list --search \"x\"""" + '"', "aspas duplas"),
    (r"""/bin/zsh -lc "gh pr list --search '`id`'""" + '"', "aspas duplas"),
    (r"""/bin/zsh -lc "gh pr list --search 'a!b'""" + '"', "aspas duplas"),
    # zsh's RC_QUOTES reads '' inside single quotes as ', so adjacent single-quoted runs stay wrapped.
    (r"""/bin/zsh -lc 'gh pr list --search '"'"'a'';rm y;'"'"''""", "aspas duplas"),
    # Control and invisible characters, and newlines a trim would drop.
    ("gh pr view 'a\u0000b'", "um caractere de controle ou invisível"),
    ("﻿git status", "um caractere de controle ou invisível"),
    ("git status\n; git log", "uma segunda linha"),
    # Pipes, other redirects, expansion and subshells.
    ("gh pr checks 12 | head", 'um pipe ("|")'),
    ("gh pr list |tee out", 'um pipe ("|")'),
    ("gh pr checks 12 2>&1 | head", 'um pipe ("|")'),
    ("git log -3 |& cat", 'um pipe ("|")'),
    ("git log ||| rm x", 'um pipe ("|")'),
    ("gh pr view 'x;y' | head", 'um pipe ("|")'),
    ("gh pr list > out.txt", 'um redirecionamento (">")'),
    ("gh pr list >> log", 'um redirecionamento (">>")'),
    ("gh pr checks 12 2>file", 'um redirecionamento ("2>")'),
    ("gh pr checks 12 2>&1 >out", 'um redirecionamento ("2>&1")'),
    ("gh pr checks 2>&1 12", 'um redirecionamento ("2>&1")'),
    ("gh pr list 1>&2", 'um redirecionamento ("1>&2")'),
    ("gh pr list 2>/dev/nullx", 'um redirecionamento ("2>")'),
    ("gh pr list < in", 'um redirecionamento ("<")'),
    ("cat <<EOF", 'um redirecionamento ("<")'),
    ("gh pr view $(cat n)", 'expansão ("$(")'),
    ("ls $(pwd)", 'expansão ("$(")'),
    ("gh pr view `id`", 'expansão ("`")'),
    ("gh pr view ${X}", 'expansão ("$")'),
    ("(git log)", '"(git"'),
    ("{ git log; }", '"{"'),
    ("gh pr list &", 'rodar em segundo plano ("&")'),
    ("gh pr list & rm x", 'rodar em segundo plano ("&")'),
    ("git log &&& rm x", 'rodar em segundo plano ("&")'),
    ("git log -3\nrm x", "uma segunda linha"),
    ('gh pr list --search "is:open"', "aspas duplas"),
    ('echo "x"', "aspas duplas"),
    ("gh pr view 'a'\"; rm b; \"'c'", "aspas duplas"),
    ("gh pr view x\\; rm y", '"x\\"'),
    # A chain is refused whole when any part isn't a read, and names that part.
    ("git log -3; rm -rf x", "Parte recusada: rm -rf x"),
    ("git status && gh pr merge 12", '"gh pr merge" não é uma leitura'),
    ("git status || rm x", '"rm x" não é uma leitura'),
    ("gh pr view 'x' ; rm 'y'", '"rm y" não é uma leitura'),
    (
        "git log -3 && git log --output=x",
        '"--output=x" faz de "git log" mais do que uma leitura',
    ),
    ("git log;; rm x", "um comando vazio"),
    ("; rm x", "um comando vazio"),
    ("git status;", "um comando vazio"),
    ("git status;", "Parte recusada: (vazia)"),
    ("/bin/zsh -lc 'git log; rm x'", '"rm x" não é uma leitura'),
    # Lookalikes for `;` and curly quotes.
    ("gh pr view x；rm y", '"x；rm"'),
    ("gh pr view x;rm y", '"rm y" não é uma leitura'),
    ("gh pr view 'x’; rm f; ‘y'", 'uma aspa curva ou um travessão ("’"'),
    ("gh pr view 12 —web", 'uma aspa curva ou um travessão ("—"'),
    ("gh pr view 12 –web", 'uma aspa curva ou um travessão ("–"'),
    ("gh pr view “x”", 'uma aspa curva ou um travessão ("“"'),
    ("echo ”x”", 'uma aspa curva ou um travessão ("”"'),
    ("gh pr view 'x‚; rm f; ‛y'", 'uma aspa curva ou um travessão ("‚"'),
    # Single commands that aren't reads.
    ("gh pr merge 12", '"gh pr merge" não é uma leitura'),
    ("maestro bot item add --title x", '"maestro bot item add" não é uma leitura'),
    ("rm -rf x", '"rm" não é uma leitura'),
    ("FOO=1 gh pr list", '"FOO=1 gh pr list" não é uma leitura'),
    ("./gh pr list", '"./gh pr list" não é uma leitura'),
    ("/tmp/x/gh pr list", '"/tmp/x/gh pr list" não é uma leitura'),
    ("=gh pr list", '"=gh pr list"'),
    ("gh api repos/o/r -X POST", '"gh api" não é uma leitura'),
    ("gh api -XPOST x", '"gh api" não é uma leitura'),
    ("gh pr view 12 --web=true", '"gh pr view" só pode ler github.com'),
    ("gh pr view 1 --web", '"gh pr view" só pode ler github.com, sem --web'),
    ("git log --output=x", '"--output=x" faz de "git log" mais do que uma leitura'),
    ("git branch -D main", '"git branch" só pode listar branches'),
    ("git branch -D x", "só pode listar"),
    ("git -C /x log", '"git" não é uma leitura'),
    # What the Maestro adds or drops against the Orca list (decision D4).
    ("maestro worktree ps --since 7d", ALLOW),
    ("maestro worktree list", '"maestro worktree list" não é uma leitura'),
    ("maestro bot connectors", ALLOW),
    ("maestro bot connectors --json", ALLOW),
    ("maestro bot connectors --offer github", '"--offer" faz de "maestro bot connectors" mais do que uma leitura'),
    ("maestro bot connectors --offer=github", '"--offer=github" faz de "maestro bot connectors" mais do que uma leitura'),
    ("maestro bot reply --text oi", '"maestro bot reply" não é uma leitura'),
    ("maestro bot suggest --title 'a' --why 'b' --ask 'c'", ALLOW),
    ("maestro bot suggest --title 'Ship it!' --why 'x' --ask 'x'", ALLOW),
    ("maestro bot list 'x&echo.pwned>file'", ALLOW),
    ("maestro bot work list", ALLOW),
    ("maestro automations list", ALLOW),
    ("maestro automations show 3", ALLOW),
    ("maestro automations create --name x", '"maestro automations create" não é uma leitura'),
    ("maestro repo list", ALLOW),
    ("maestro bot list --join x", '"--join" faz de "maestro bot list" mais do que uma leitura'),
    # Arguments refused inside an otherwise-read command.
    ("gh pr view 12 --method POST", '"--method" faz de "gh pr view" mais do que uma leitura'),
    ("gh run list -if", '"-if" faz de "gh run list" mais do que uma leitura'),
    ("git log -c x", '"-c" faz de "git log" mais do que uma leitura'),
    ("git diff -o out", '"-o" faz de "git diff" mais do que uma leitura'),
    ("git diff --ext-diff", "mais do que uma leitura"),
    ("git show :/x", '":/x" faz de "git show" mais do que uma leitura'),
    ("gh pr list --repo evil.com/o/r", "só pode ler github.com"),
    ("gh pr list --repo=github.com/o/r", ALLOW),
    ("gh pr view https://evil.com/o/r/pull/1", "só pode ler github.com"),
    ("gh pr view https://github.com/o/r/pull/1", ALLOW),
    ("git branch -a", ALLOW),
    ("git branch", ALLOW),
    ("git branch --remotes", ALLOW),
]


@pytest.mark.parametrize(("command", "named"), BASH)
def test_bash_commands(command: str, named: str) -> None:
    answer = look_policy.tool_decision("Bash", {"command": command})
    if named == ALLOW:
        assert answer is None
    else:
        assert answer is not None
        assert named in answer
        assert answer == look_policy.bash_decision(command)


def test_empty_and_missing_commands() -> None:
    empty = look_policy.bash_decision("")
    assert empty == look_texts.LOOK_NOT_A_READ.format(what=look_texts.LOOK_WHAT_EMPTY)
    assert "comando vazio" in empty
    assert look_policy.bash_decision("   ") == empty
    missing = look_texts.LOOK_NOT_A_READ.format(what=look_texts.LOOK_WHAT_MISSING)
    assert look_policy.tool_decision("Bash", {}) == missing
    assert look_policy.tool_decision("Bash", {"command": None}) == missing
    assert look_policy.tool_decision("Bash", {"command": 3}) == missing


def test_the_refusals_are_the_literals_of_the_texts() -> None:
    assert look_policy.bash_decision("gh pr checks 12 | head") == (
        look_texts.LOOK_SYNTAX_REFUSAL.format(what=look_texts.LOOK_SYNTAX_PIPE.format(text="|"))
    )
    assert look_policy.bash_decision("rm -rf x") == look_texts.LOOK_NOT_A_READ.format(
        what=look_texts.LOOK_WHAT_NOT_READ.format(command="rm")
    )
    assert look_policy.bash_decision("git log -3; rm -rf x") == look_texts.LOOK_REFUSED_PART.format(
        refusal=look_texts.LOOK_NOT_A_READ.format(
            what=look_texts.LOOK_WHAT_NOT_READ.format(command="rm")
        ),
        part="rm -rf x",
    )
    assert look_policy.bash_decision("maestro bot chats open 3") == (
        look_texts.LOOK_NOT_A_READ.format(what=look_texts.LOOK_WHAT_CHATS_OPEN)
    )
    assert look_policy.bash_decision("git branch -D x") == look_texts.LOOK_NOT_A_READ.format(
        what=look_texts.LOOK_WHAT_GIT_BRANCH
    )
    assert look_policy.bash_decision("gh pr view 1 --web") == look_texts.LOOK_NOT_A_READ.format(
        what=look_texts.LOOK_WHAT_GITHUB_ONLY.format(command="gh pr view")
    )
    assert look_policy.bash_decision("git status;") == look_texts.LOOK_REFUSED_PART.format(
        refusal=look_texts.LOOK_NOT_A_READ.format(what=look_texts.LOOK_WHAT_EMPTY),
        part=look_texts.LOOK_EMPTY_PART,
    )


def test_a_non_read_chain_refuses_all_even_after_allowed_parts() -> None:
    assert look_policy.bash_decision("git status && git log -3") is None
    assert look_policy.bash_decision("git status && git log -3 && rm x") is not None


@pytest.mark.parametrize("tool", ["Read", "Grep", "Glob", "LS", "TodoWrite", "ToolSearch"])
def test_the_read_tools_are_always_allowed(tool: str) -> None:
    assert look_policy.tool_decision(tool, {}) is None


def test_read_has_no_path_restriction() -> None:
    assert look_policy.tool_decision("Read", {"file_path": "/etc/passwd"}) is None


@pytest.mark.parametrize(
    "tool",
    ["Write", "Edit", "MultiEdit", "NotebookEdit", "WebFetch", "WebSearch", "Task", "Agent",
     "mcp__x__y", "Skill", "SomethingNew"],
)
def test_every_other_tool_is_refused_with_its_name(tool: str) -> None:
    answer = look_policy.tool_decision(tool, {})
    assert answer == look_texts.LOOK_TOOL_REFUSAL.format(tool=tool)
    assert f"a ferramenta {tool} não é permitida" in answer


def test_bash_goes_through_the_command_policy() -> None:
    assert look_policy.tool_decision("Bash", {"command": "git status"}) is None
    assert look_policy.tool_decision("Bash", {"command": "rm x"}) is not None


def test_the_disallowed_tools_are_the_ones_of_the_orca() -> None:
    assert look_policy.LOOK_DISALLOWED_TOOLS == (
        "Write", "Edit", "MultiEdit", "NotebookEdit", "WebFetch", "WebSearch", "Task", "Agent",
    )


def test_the_read_commands_are_the_list_of_the_maestro() -> None:
    commands = look_policy.READ_COMMANDS
    assert set(commands) == {"maestro", "gh", "git"}
    assert set(commands["maestro"]) == {
        ("bot", "list"), ("bot", "chats"), ("bot", "connectors"), ("bot", "item", "list"), ("bot", "item", "show"),
        ("bot", "work", "list"), ("bot", "suggest"), ("automations", "list"),
        ("automations", "show"), ("repo", "list"), ("worktree", "ps"),
    }
    assert set(commands["gh"]) == {
        ("pr", "view"), ("pr", "list"), ("pr", "checks"), ("pr", "diff"),
        ("issue", "view"), ("issue", "list"), ("run", "view"), ("run", "list"),
    }
    assert set(commands["git"]) == {
        ("log",), ("show",), ("diff",), ("status",), ("branch",), ("rev-parse",), ("ls-files",),
    }


def test_the_rpc_methods_a_look_may_call() -> None:
    methods = look_policy.LOOK_READ_RPC_METHODS
    assert isinstance(methods, frozenset)
    assert "bots.suggest" in methods
    assert "bots.lookAround.set" not in methods
    # Everything listed exists in the runtime registry, except `bots.suggest`, which task 7 adds.
    assert methods - {"bots.suggest"} <= set(METHODS)
    # Nothing that writes, opens, starts or answers.
    writes = {
        "bots.chats.open", "bots.chat.reset", "bots.memory.forget", "bots.work.forget",
        "bots.connectors.offer", "bots.reply",
        "bots.items.add", "bots.items.set", "bots.items.done", "bots.items.cancel",
        "bots.items.comment", "bots.items.link", "bots.items.files.begin",
        "bots.items.files.chunk", "bots.items.files.end", "automation.create",
        "automation.update", "automation.delete", "automation.runNow", "automation.cancelRun",
        "orchestration.send", "orchestration.reply", "orchestration.ask", "orchestration.dispatch",
        "orchestration.runCreate", "orchestration.taskCreate", "orchestration.taskUpdate",
        "orchestration.workerStart", "orchestration.workerStop", "orchestration.gateCreate",
        "orchestration.gateResolve", "orchestration.approvalAnswer", "orchestration.reset",
    }
    assert not methods & writes
    for name in (
        "bots.list", "bots.chats", "bots.connectors", "bots.items.list", "bots.items.show", "bots.work.list",
        "repo.list", "worktree.ps", "automation.list", "automation.show",
        "orchestration.runList", "orchestration.runShow", "orchestration.runCurrent",
        "orchestration.taskList", "orchestration.workerList", "orchestration.workerShow",
        "orchestration.dispatchShow", "orchestration.gateList",
    ):
        assert name in methods, name
