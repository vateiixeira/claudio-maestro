"""The `maestro` command script in the data folder."""

import os
import shlex
import stat
from pathlib import Path

from claudio_maestro.runtime_rpc.launcher import write_launcher


def test_launcher_content_and_mode(tmp_path: Path):
    bin_dir = tmp_path / "data" / "bin"
    path = write_launcher(bin_dir, python="/opt/my python/bin/python3")
    assert path == bin_dir / "maestro"
    assert path.read_text() == (
        "#!/bin/sh\n"
        f"exec {shlex.quote('/opt/my python/bin/python3')} -I -m claudio_maestro.maestro_cli \"$@\"\n"
    )
    assert stat.S_IMODE(path.stat().st_mode) == 0o700
    assert stat.S_IMODE(bin_dir.stat().st_mode) == 0o700


def test_launcher_rewritten_only_when_content_changes(tmp_path: Path):
    bin_dir = tmp_path / "bin"
    path = write_launcher(bin_dir, python="/usr/bin/python3")
    os.utime(path, (1_000_000, 1_000_000))
    again = write_launcher(bin_dir, python="/usr/bin/python3")
    assert again == path
    assert path.stat().st_mtime == 1_000_000
    write_launcher(bin_dir, python="/usr/bin/python3.13")
    assert path.stat().st_mtime != 1_000_000
    assert "/usr/bin/python3.13" in path.read_text()


def test_launcher_mode_fixed_when_changed(tmp_path: Path):
    bin_dir = tmp_path / "bin"
    path = write_launcher(bin_dir, python="/usr/bin/python3")
    path.chmod(0o755)
    write_launcher(bin_dir, python="/usr/bin/python3")
    assert stat.S_IMODE(path.stat().st_mode) == 0o700
