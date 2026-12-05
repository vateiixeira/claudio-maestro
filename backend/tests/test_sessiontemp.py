"""Selective cleanup of test temporaries after a Claude session closes."""

import os
import pwd
import tempfile
from pathlib import Path
from types import SimpleNamespace

from claudio_maestro import sessiontemp
from claudio_maestro.cliwatch import history_folder_name

SESSION_ID = "b3fe7911-4613-4839-9571-36879f2ca1cc"


def record(tmp_path: Path, provider: str = "claude"):
    project = tmp_path / "project"
    return SimpleNamespace(
        provider=provider,
        session_id=SESSION_ID,
        cwd=str(project),
        history_directory=str(project),
    )


def scratchpad(tmp_path: Path) -> Path:
    root = tmp_path / f"claude-{os.getuid()}"
    folder = root
    for part in (
        history_folder_name(str(tmp_path / "project")),
        SESSION_ID,
        "scratchpad",
    ):
        folder.mkdir(mode=0o700, exist_ok=True)
        folder.chmod(0o700)
        folder = folder / part
    folder.mkdir(mode=0o700)
    return folder


def use_temp_root(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(sessiontemp, "gettempdir", lambda: str(tmp_path))


def test_removes_only_pytest_temp_and_preserves_artifacts(monkeypatch, tmp_path):
    use_temp_root(monkeypatch, tmp_path)
    scratch = scratchpad(tmp_path)
    user = pwd.getpwuid(os.getuid()).pw_name
    direct = scratch / f"pytest-of-{user}" / "pytest-1"
    nested = scratch / "realtmp" / f"pytest-of-{user}" / "pytest-2"
    other = scratch / "realtmp" / "pytest-of-outro" / "pytest-3"
    for folder in (direct, nested, other):
        folder.mkdir(parents=True)
        (folder / "arquivo").write_text("temporário")
    for folder in (direct.parent, nested.parent, scratch / "realtmp"):
        folder.chmod(0o700)
    artifact = scratch / "resultado.txt"
    artifact.write_text("preservar")
    realtmp_artifact = scratch / "realtmp" / "resultado.txt"
    realtmp_artifact.write_text("preservar também")

    sessiontemp.delete_pytest_temp(record(tmp_path))

    assert not direct.exists()
    assert not nested.exists()
    assert (other / "arquivo").read_text() == "temporário"
    assert artifact.read_text() == "preservar"
    assert realtmp_artifact.read_text() == "preservar também"


def test_does_not_follow_a_symlinked_realtmp(monkeypatch, tmp_path):
    use_temp_root(monkeypatch, tmp_path)
    scratch = scratchpad(tmp_path)
    outside = tmp_path / "outside"
    user = pwd.getpwuid(os.getuid()).pw_name
    temporary = outside / f"pytest-of-{user}"
    temporary.mkdir(parents=True)
    (temporary / "arquivo").write_text("não apagar")
    (scratch / "realtmp").symlink_to(outside, target_is_directory=True)

    sessiontemp.delete_pytest_temp(record(tmp_path))

    assert (temporary / "arquivo").read_text() == "não apagar"


def test_ignores_non_claude_sessions(monkeypatch, tmp_path):
    use_temp_root(monkeypatch, tmp_path)
    scratch = scratchpad(tmp_path)
    user = pwd.getpwuid(os.getuid()).pw_name
    temporary = scratch / f"pytest-of-{user}"
    temporary.mkdir()

    sessiontemp.delete_pytest_temp(record(tmp_path, provider="codex"))

    assert temporary.exists()


def test_the_project_suite_uses_a_disposable_temp_root():
    root = Path(os.environ["PYTEST_DEBUG_TEMPROOT"])
    assert root.name.startswith("maestro-pytest-")
    assert root != Path(tempfile.gettempdir())
