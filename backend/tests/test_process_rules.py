"""The process rules of CLAUDE.md, checked on the code: every git goes through `run_git`
(`gitinfo.py`), and no process runs through a shell (the session terminal starts the shell
as an argument list, not with `shell=True`)."""

import ast
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "claudio_maestro"
GIT_HOME = "gitinfo.py"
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
    return isinstance(node, ast.Constant) and node.value == "git"


def violations(source: str, filename: str) -> list[str]:
    """`file:line: reason` for each break of the rules in `source`."""
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        owner, name = _name(node.func)
        where = f"{filename}:{node.lineno}"
        if any(k.arg == "shell" and isinstance(k.value, ast.Constant) and k.value.value is True
               for k in node.keywords):
            found.append(f"{where}: shell=True")
        if name == "create_subprocess_shell" or (owner, name) in SHELL_CALLS:
            found.append(f"{where}: {name} roda por shell")
        if Path(filename).name == GIT_HOME or name not in EXEC_CALLS or not node.args:
            continue
        first = node.args[0]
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


def test_git_outside_gitinfo_is_caught():
    for code in ("subprocess.run(['git', 'status'])", "subprocess.Popen(('git', 'log'))",
                 "asyncio.create_subprocess_exec('git', 'log')"):
        assert violations(code, "x.py") == ["x.py:1: git fora do run_git"], code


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
