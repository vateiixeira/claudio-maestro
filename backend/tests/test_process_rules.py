"""The process rules of CLAUDE.md, checked on the code: every git goes through `run_git`
(`gitinfo.py`), and no process runs through a shell. The session terminal starts the shell as an
argument list, not with `shell=True`. The one documented exception is the precheck of the
automations: `create_subprocess_shell` in `automations/precheck.py`, and nothing else there."""

import ast
import re
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "claudio_maestro"
GIT_HOME = "gitinfo.py"
# The only shell call allowed: (file relative to the package's parent, call name). The precheck
# runs a command written by the person or the bot (CLAUDE.md, "Segurança"). Any other file, and any
# other shell form in that file (`shell=True`, `os.system`), is still caught.
SHELL_EXCEPTION = ("claudio_maestro/automations/precheck.py", "create_subprocess_shell")
SHELL_CALLS = {
    ("os", "system"), ("os", "popen"),
    ("subprocess", "getoutput"), ("subprocess", "getstatusoutput"),
}
EXEC_CALLS = {"create_subprocess_exec", "run", "Popen", "check_output", "check_call", "call"}


def _name(func: ast.expr) -> tuple[str | None, str | None]:
    """(owner, name) of a call: `os.system` -> ("os", "system"), `run` -> (None, "run")."""
    if isinstance(func, ast.Attribute):
        owner = func.value.id if isinstance(func.value, ast.Name) else None
        return owner, func.attr
    if isinstance(func, ast.Name):
        return None, func.id
    return None, None


def _is_git(node: ast.expr | None) -> bool:
    """`"git"`, a path ending in `/git`, or the `GIT_BINARY` constant of gitinfo."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value == "git" or node.value.endswith("/git")
    return _name(node)[1] == "GIT_BINARY" if isinstance(node, (ast.Name, ast.Attribute)) else False


def _runs_a_program(owner: str | None, name: str | None) -> bool:
    """os.exec*/os.spawn*/os.posix_spawn* and pty.spawn start a program outside the rules."""
    if owner == "os" and name is not None:
        return name.startswith(("exec", "spawn", "posix_spawn"))
    return owner == "pty" and name == "spawn"


def violations(source: str, filename: str) -> list[str]:
    """`file:line: reason` for each break of the rules in `source`."""
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        owner, name = _name(node.func)
        where = f"{filename}:{node.lineno}"
        for k in node.keywords:
            constant = isinstance(k.value, ast.Constant)
            # A `shell` that is not a literal False counts only on calls that start processes
            # (`Terminal(shell=exe)` names the shell program).
            if k.arg == "shell" and ((constant and k.value.value is True)
                                     or (not constant and name in EXEC_CALLS)):
                found.append(f"{where}: shell=True")
        allowed = (Path(filename).as_posix(), name) == SHELL_EXCEPTION
        if (name == "create_subprocess_shell" and not allowed) or (owner, name) in SHELL_CALLS:
            found.append(f"{where}: {name} roda por shell")
        if _runs_a_program(owner, name):
            found.append(f"{where}: {owner}.{name} fora das regras de processo")
        if Path(filename).name == GIT_HOME or name not in EXEC_CALLS:
            continue
        given = [k.value for k in node.keywords if k.arg == "args"]
        first = node.args[0] if node.args else (given[0] if given else None)
        if first is None:
            continue
        argv0 = first.elts[0] if isinstance(first, (ast.List, ast.Tuple)) and first.elts else first
        if _is_git(argv0):
            found.append(f"{where}: git fora do run_git")
    return found


def test_shell_true_is_caught():
    assert violations("subprocess.run(['ls'], shell=True)", "x.py") == ["x.py:1: shell=True"]


def test_shell_calls_are_caught():
    for code in ("asyncio.create_subprocess_shell('ls')", "os.system('ls')",
                 "os.popen('ls')", "subprocess.getoutput('ls')"):
        assert len(violations(code, "x.py")) == 1, code


def test_shell_exception_is_only_the_precheck_call():
    precheck = SHELL_EXCEPTION[0]
    call = "asyncio.create_subprocess_shell('ls')"
    assert violations(call, precheck) == []
    # The same call in any other file, even one with a similar path, is still a break.
    for other in ("x.py", "claudio_maestro/automations/other.py", "automations/precheck.py",
                  "claudio_maestro/automations/sub/precheck.py", "precheck.py",
                  "claudio_maestro/precheck.py"):
        assert violations(call, other) == [f"{other}:1: create_subprocess_shell roda por shell"]


def test_shell_exception_does_not_cover_other_shell_forms_in_the_precheck():
    precheck = SHELL_EXCEPTION[0]
    assert violations("subprocess.run(['ls'], shell=True)", precheck) == [
        f"{precheck}:1: shell=True"
    ]
    assert violations("asyncio.create_subprocess_exec('ls', shell=True)", precheck) == [
        f"{precheck}:1: shell=True"
    ]
    for code in ("os.system('ls')", "os.popen('ls')", "subprocess.getoutput('ls')"):
        assert len(violations(code, precheck)) == 1, code
    assert violations("os.execv('/bin/ls', ['ls'])", precheck) == [
        f"{precheck}:1: os.execv fora das regras de processo"
    ]
    assert violations("subprocess.run(['git', 'status'])", precheck) == [
        f"{precheck}:1: git fora do run_git"
    ]


def test_precheck_shell_exception_is_still_there():
    """The exception is a real call, not a stale entry: drop it from the rule if the call goes."""
    source = (PACKAGE.parent / SHELL_EXCEPTION[0]).read_text(encoding="utf-8")
    calls = [
        node
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call) and _name(node.func)[1] == SHELL_EXCEPTION[1]
    ]
    assert len(calls) == 1


def test_git_outside_gitinfo_is_caught():
    for code in ("subprocess.run(['git', 'status'])", "subprocess.Popen(('git', 'log'))",
                 "asyncio.create_subprocess_exec('git', 'log')"):
        assert violations(code, "x.py") == ["x.py:1: git fora do run_git"], code


def test_other_spellings_of_git_are_caught():
    for code in ("subprocess.run([gitinfo.GIT_BINARY, 'status'])",
                 "subprocess.run(['/usr/bin/git', 'status'])",
                 "subprocess.run(args=['git', 'status'])"):
        assert violations(code, "x.py") == ["x.py:1: git fora do run_git"], code


def test_programs_started_without_subprocess_are_caught():
    for code in ("os.execv('/bin/ls', ['ls'])", "os.spawnlp(os.P_WAIT, 'ls', 'ls')",
                 "os.posix_spawn('/bin/ls', ['ls'], {})", "pty.spawn(['bash'])",
                 "subprocess.run(['ls'], shell=flag)"):
        assert len(violations(code, "x.py")) == 1, code


def test_shell_false_and_a_shell_program_are_allowed():
    assert violations("subprocess.run(['ls'], shell=False)", "x.py") == []
    assert violations("Terminal('s1', cwd, shell=exe)", "x.py") == []


def test_git_in_gitinfo_is_allowed():
    assert violations("subprocess.run(['git', 'status'])", "backend/x/gitinfo.py") == []


def test_other_uses_of_the_word_git_are_allowed():
    assert violations("code = 'git'\nprint('git')\nsubprocess.run(['gh', 'git'])", "x.py") == []


def test_package_follows_the_process_rules():
    found = [
        problem
        for file in sorted(PACKAGE.rglob("*.py"))
        for problem in violations(file.read_text(encoding="utf-8"),
                                  str(file.relative_to(PACKAGE.parent)))
    ]
    assert found == []


BIDI = re.compile("[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")


def test_source_has_no_bidi_characters():
    """A bidi mark written literally in code can show one thing and run another (Trojan
    Source); write it as an escape."""
    root = PACKAGE.parents[1]
    files = [*PACKAGE.parent.rglob("*.py"), *(root / "frontend" / "src").rglob("*.ts"),
             *(root / "frontend" / "src").rglob("*.vue"), *(root / "scripts").rglob("*.py")]
    found = [
        f"{file.relative_to(root)}:{number}"
        for file in files
        for number, line in enumerate(file.read_text(encoding="utf-8").splitlines(), 1)
        if BIDI.search(line)
    ]
    assert found == []
