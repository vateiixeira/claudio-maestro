"""Selective cleanup of a Claude session's scratchpad: on close and by the periodic sweep."""

import os
import pwd
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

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


def test_removes_pytest_temp_and_preserves_artifacts(monkeypatch, tmp_path):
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

    sessiontemp.clean_scratchpad(record(tmp_path))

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

    sessiontemp.clean_scratchpad(record(tmp_path))

    assert (temporary / "arquivo").read_text() == "não apagar"


def test_ignores_non_claude_sessions(monkeypatch, tmp_path):
    use_temp_root(monkeypatch, tmp_path)
    scratch = scratchpad(tmp_path)
    user = pwd.getpwuid(os.getuid()).pw_name
    temporary = scratch / f"pytest-of-{user}"
    temporary.mkdir()

    sessiontemp.clean_scratchpad(record(tmp_path, provider="codex"))

    assert temporary.exists()


def test_the_project_suite_uses_a_disposable_temp_root():
    root = Path(os.environ["PYTEST_DEBUG_TEMPROOT"])
    assert root.name.startswith("maestro-pytest-")
    assert root != Path(tempfile.gettempdir())


# Heavy rebuildable directories (on close) ---------------------------------


def test_removes_venvs_by_name_and_by_pyvenv_cfg(monkeypatch, tmp_path):
    use_temp_root(monkeypatch, tmp_path)
    scratch = scratchpad(tmp_path)
    for name in ("venv", ".venv"):
        (scratch / "build" / name / "lib").mkdir(parents=True)
        (scratch / "build" / name / "lib" / "pacote.py").write_text("x")
    renamed = scratch / "ambiente-de-teste"
    (renamed / "bin").mkdir(parents=True)
    (renamed / "pyvenv.cfg").write_text("home = /usr/bin")
    (renamed / "bin" / "python").write_text("x")
    not_a_venv = scratch / "relatorio"
    not_a_venv.mkdir()
    (not_a_venv / "pyvenv.cfg.md").write_text("só um texto")

    sessiontemp.clean_scratchpad(record(tmp_path))

    assert not (scratch / "build" / "venv").exists()
    assert not (scratch / "build" / ".venv").exists()
    assert not renamed.exists()
    assert (not_a_venv / "pyvenv.cfg.md").exists()
    assert (scratch / "build").is_dir()


def test_removes_nested_caches_but_keeps_artifacts(monkeypatch, tmp_path):
    use_temp_root(monkeypatch, tmp_path)
    scratch = scratchpad(tmp_path)
    nested = scratch / "app" / "frontend"
    heavy = [
        nested / "node_modules" / "vue" / "node_modules" / "x",
        scratch / "app" / "pkg" / "__pycache__",
        scratch / ".pytest_cache",
        scratch / "app" / ".mypy_cache",
        scratch / "app" / ".ruff_cache",
    ]
    for folder in heavy:
        folder.mkdir(parents=True)
        (folder / "arquivo").write_text("reconstruível")
    kept = [
        scratch / "resultado.txt",
        scratch / "dados" / "matriz.npy",
        scratch / "builds" / "dist" / "app.bin",
        nested / "src" / "main.ts",
        scratch / "imagens" / "tela.png",
    ]
    for file in kept:
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("preservar")

    sessiontemp.clean_scratchpad(record(tmp_path))

    for folder in heavy:
        assert not folder.exists(), folder
    assert not (nested / "node_modules").exists()
    for file in kept:
        assert file.read_text() == "preservar", file


def test_never_follows_symlinks_into_heavy_cleanup(monkeypatch, tmp_path):
    use_temp_root(monkeypatch, tmp_path)
    scratch = scratchpad(tmp_path)
    outside = tmp_path / "outside"
    (outside / "node_modules").mkdir(parents=True)
    (outside / "node_modules" / "arquivo").write_text("não apagar")
    (outside / "venv").mkdir()
    (outside / "venv" / "arquivo").write_text("não apagar")
    # A link named like a heavy folder, and a link to a folder that holds one.
    (scratch / "venv").symlink_to(outside / "venv", target_is_directory=True)
    (scratch / "externo").symlink_to(outside, target_is_directory=True)

    sessiontemp.clean_scratchpad(record(tmp_path))

    assert (outside / "node_modules" / "arquivo").read_text() == "não apagar"
    assert (outside / "venv" / "arquivo").read_text() == "não apagar"
    assert (scratch / "externo").is_symlink()


def test_heavy_cleanup_stays_inside_the_scratchpad(monkeypatch, tmp_path):
    use_temp_root(monkeypatch, tmp_path)
    scratch = scratchpad(tmp_path)
    sibling = scratch.parent / "tasks"
    (sibling / "node_modules").mkdir(parents=True)
    (sibling / "node_modules" / "arquivo").write_text("fora do scratchpad")
    (scratch / "node_modules").mkdir()

    sessiontemp.clean_scratchpad(record(tmp_path))

    assert not (scratch / "node_modules").exists()
    assert (sibling / "node_modules" / "arquivo").exists()


def test_heavy_cleanup_ignores_other_providers_and_untrusted_scratchpads(monkeypatch, tmp_path):
    use_temp_root(monkeypatch, tmp_path)
    scratch = scratchpad(tmp_path)
    (scratch / "venv").mkdir()

    sessiontemp.clean_scratchpad(record(tmp_path, provider="codex"))
    assert (scratch / "venv").exists()

    scratch.parent.chmod(0o777)
    sessiontemp.clean_scratchpad(record(tmp_path))
    assert (scratch / "venv").exists()


# Sweep of whole session folders ---------------------------------------------

RETENTION = 24 * 3600


def later(days: float = 3) -> float:
    """A `now` far enough ahead that everything just created is old (ctime cannot be set)."""
    return time.time() + days * 86_400


def session_folder(tmp_path: Path) -> Path:
    scratch = scratchpad(tmp_path)
    (scratch / "resultado.txt").write_text("x")
    tasks = scratch.parent / "tasks"
    tasks.mkdir(mode=0o700)
    (tasks / "saida.log").write_text("x")
    return scratch.parent


def test_lists_and_deletes_an_old_session_folder(monkeypatch, tmp_path):
    use_temp_root(monkeypatch, tmp_path)
    folder = session_folder(tmp_path)

    found = sessiontemp.stale_session_folders(RETENTION, later())

    assert [(item.session_id, item.slug, item.path) for item in found] == [
        (SESSION_ID, history_folder_name(str(tmp_path / "project")), folder)
    ]
    assert sessiontemp.delete_session_folder(found[0], RETENTION, later()) is True
    assert not folder.exists()
    assert folder.parent.is_dir()  # only the session folder goes, not the project slug


def test_a_recent_session_folder_is_not_listed_nor_deleted(monkeypatch, tmp_path):
    use_temp_root(monkeypatch, tmp_path)
    folder = session_folder(tmp_path)
    found = sessiontemp.stale_session_folders(RETENTION, later())

    assert sessiontemp.stale_session_folders(RETENTION, time.time()) == []
    assert sessiontemp.delete_session_folder(found[0], RETENTION, time.time()) is False
    assert folder.exists()


def test_one_recent_entry_deep_in_the_tree_keeps_the_folder(monkeypatch, tmp_path):
    use_temp_root(monkeypatch, tmp_path)
    folder = session_folder(tmp_path)
    deep = folder / "scratchpad" / "a" / "b"
    deep.mkdir(parents=True)
    recent = deep / "novo.txt"
    recent.write_text("x")
    now = later(3)
    assert sessiontemp.stale_session_folders(RETENTION, now)

    # Only the modification time of that one file says it was touched an hour before `now`.
    os.utime(recent, (now - 3600, now - 3600))

    assert sessiontemp.stale_session_folders(RETENTION, now) == []


def test_sweep_ignores_unrelated_entries_of_the_claude_temp_root(monkeypatch, tmp_path):
    use_temp_root(monkeypatch, tmp_path)
    session_folder(tmp_path)
    slug = tmp_path / f"claude-{os.getuid()}" / history_folder_name(str(tmp_path / "project"))
    (slug / "nao-e-uuid").mkdir(mode=0o700)
    (slug / "arquivo-solto").write_text("x")
    (tmp_path / f"claude-{os.getuid()}" / "solto").write_text("x")

    found = sessiontemp.stale_session_folders(RETENTION, later())

    assert [item.session_id for item in found] == [SESSION_ID]


def test_sweep_refuses_untrusted_levels_and_links(monkeypatch, tmp_path):
    use_temp_root(monkeypatch, tmp_path)
    folder = session_folder(tmp_path)
    root = folder.parent.parent

    folder.chmod(0o777)  # session folder others can write
    assert sessiontemp.stale_session_folders(RETENTION, later()) == []
    folder.chmod(0o700)
    folder.parent.chmod(0o770)  # slug folder the group can write
    assert sessiontemp.stale_session_folders(RETENTION, later()) == []
    folder.parent.chmod(0o700)
    root.chmod(0o777)
    assert sessiontemp.stale_session_folders(RETENTION, later()) == []
    root.chmod(0o700)
    assert sessiontemp.stale_session_folders(RETENTION, later())
    assert folder.exists()


def test_sweep_does_not_follow_a_symlinked_session_folder(monkeypatch, tmp_path):
    use_temp_root(monkeypatch, tmp_path)
    outside = tmp_path / "outside"
    (outside / "scratchpad").mkdir(parents=True)
    (outside / "scratchpad" / "arquivo").write_text("não apagar")
    slug = tmp_path / f"claude-{os.getuid()}" / history_folder_name(str(tmp_path / "project"))
    slug.mkdir(parents=True, mode=0o700)
    slug.parent.chmod(0o700)
    (slug / SESSION_ID).symlink_to(outside, target_is_directory=True)

    assert sessiontemp.stale_session_folders(RETENTION, later()) == []
    assert (outside / "scratchpad" / "arquivo").read_text() == "não apagar"


def test_delete_does_not_follow_links_inside_the_tree(monkeypatch, tmp_path):
    use_temp_root(monkeypatch, tmp_path)
    folder = session_folder(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "arquivo").write_text("não apagar")
    (folder / "scratchpad" / "externo").symlink_to(outside, target_is_directory=True)
    found = sessiontemp.stale_session_folders(RETENTION, later())

    assert sessiontemp.delete_session_folder(found[0], RETENTION, later()) is True

    assert not folder.exists()
    assert (outside / "arquivo").read_text() == "não apagar"


def test_delete_revalidates_the_path_after_listing(monkeypatch, tmp_path):
    use_temp_root(monkeypatch, tmp_path)
    folder = session_folder(tmp_path)
    found = sessiontemp.stale_session_folders(RETENTION, later())
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "arquivo").write_text("não apagar")
    # Between listing and deleting the folder is swapped for a link.
    for child in sorted(folder.rglob("*"), reverse=True):
        child.unlink() if not child.is_dir() else child.rmdir()
    folder.rmdir()
    folder.symlink_to(outside, target_is_directory=True)

    assert sessiontemp.delete_session_folder(found[0], RETENTION, later()) is False
    assert (outside / "arquivo").read_text() == "não apagar"


def test_lists_session_ids_found_in_running_command_lines():
    sid = "0a1b2c3d-1111-4222-8333-444455556666"
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)", "--resume", sid],
        stdin=subprocess.DEVNULL,
    )
    try:
        assert sid in sessiontemp.session_ids_in_processes()
    finally:
        child.kill()
        child.wait()
    assert sid not in sessiontemp.session_ids_in_processes()


def test_the_process_list_failing_raises(monkeypatch):
    def broken(*args, **kwargs):
        raise subprocess.CalledProcessError(1, "ps")

    monkeypatch.setattr(sessiontemp.subprocess, "run", broken)

    with pytest.raises(subprocess.SubprocessError):
        sessiontemp.session_ids_in_processes()
