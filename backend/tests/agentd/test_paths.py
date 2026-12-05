"""`private_dir`: the data folder and the agentd socket folder are the user's alone."""

import os
import stat
from pathlib import Path

import pytest

from claudio_maestro.agentd.paths import private_dir, socket_dirs, socket_path


def mode(path) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


def test_private_dir_creates_missing_parents_as_0700(tmp_path):
    private_dir(tmp_path / "a" / "b")

    assert mode(tmp_path / "a") == 0o700
    assert mode(tmp_path / "a" / "b") == 0o700


def test_private_dir_tightens_an_existing_folder(tmp_path):
    folder = tmp_path / "dados"
    folder.mkdir(mode=0o755)

    private_dir(folder)

    assert mode(folder) == 0o700


def test_private_dir_leaves_existing_parents_alone(tmp_path):
    os.chmod(tmp_path, 0o755)

    private_dir(tmp_path / "dados")

    assert mode(tmp_path) == 0o755


def test_private_dir_refuses_a_folder_of_another_user(tmp_path, monkeypatch):
    folder = tmp_path / "dados"
    folder.mkdir()
    real = os.getuid()
    monkeypatch.setattr(os, "getuid", lambda: real + 1)

    with pytest.raises(PermissionError, match="dados"):
        private_dir(folder)


def test_private_dir_accepts_a_symlink_of_your_own(tmp_path):
    target = tmp_path / "outro-disco"
    target.mkdir()
    link = tmp_path / "dados"
    link.symlink_to(target)

    private_dir(link)

    assert mode(target) == 0o700


def test_private_dir_refuses_a_file(tmp_path):
    file = tmp_path / "dados"
    file.write_text("x")

    with pytest.raises(PermissionError, match="não é uma pasta"):
        private_dir(file)


def test_private_dir_refuses_a_symlink_to_a_file(tmp_path):
    file = tmp_path / "arquivo"
    file.write_text("x")
    link = tmp_path / "dados"
    link.symlink_to(file)

    with pytest.raises(PermissionError):
        private_dir(link)


def test_socket_dirs_is_the_data_dir_when_the_path_is_short():
    # Not tmp_path: on macOS it is long enough to take the /tmp fallback.
    short = Path("/home/ana/.local/share/claudio-maestro")

    assert socket_dirs(short) == [short]


def test_socket_dirs_include_the_app_folder_of_the_tmp_fallback(monkeypatch):
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    long = Path("/home") / ("x" * 120)

    folders = socket_dirs(long)

    base = Path(f"/tmp/claudio-maestro-{os.getuid()}")
    assert folders == [base, base / "claudio-maestro"]
    assert socket_path(long).parent == folders[-1]


def test_socket_dirs_of_the_runtime_fallback(monkeypatch):
    runtime = Path("/run/user/1000")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    long = Path("/home") / ("x" * 120)

    assert socket_dirs(long) == [runtime / "claudio-maestro"]
