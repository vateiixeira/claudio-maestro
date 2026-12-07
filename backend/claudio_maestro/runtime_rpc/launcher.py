"""The `maestro` command: a script in `<data>/bin` that runs the CLI module of this install."""

import os
import shlex
import sys
from pathlib import Path

from claudio_maestro.agentd.paths import private_dir


def _content(python: str) -> str:
    return f'#!/bin/sh\nexec {shlex.quote(python)} -I -m claudio_maestro.maestro_cli "$@"\n'


def write_launcher(bin_dir: Path, python: str = sys.executable) -> Path:
    """Write `bin_dir/maestro` (mode 700) when it is missing or differs, and return its path.

    `bin_dir` is made a private folder first; nothing else lives in it.
    """
    private_dir(bin_dir)
    path = bin_dir / "maestro"
    content = _content(python)
    try:
        current = path.read_text() if not path.is_symlink() else None
    except OSError:
        current = None
    if current != content:
        temp = bin_dir / f".maestro.{os.getpid()}.tmp"
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o700)
        try:
            with os.fdopen(fd, "w") as handle:
                handle.write(content)
            os.chmod(temp, 0o700)
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
    os.chmod(path, 0o700)
    return path
