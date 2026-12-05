import os
import shutil
import sys
from pathlib import Path
from typing import Callable

Which = Callable[[str], str | None]


class SystemOpenUnavailable(RuntimeError):
    pass


def opener_command(target: Path, *, platform: str | None = None, which: Which | None = None) -> list[str]:
    find = which or shutil.which
    name = "open" if (platform or sys.platform) == "darwin" else "xdg-open"
    executable = find(name)
    if executable is None:
        raise SystemOpenUnavailable(f"O comando {name} não foi encontrado.")
    return [os.path.abspath(executable), str(target)]


def terminal_command(folder: Path, *, platform: str | None = None, which: Which | None = None) -> list[str]:
    find = which or shutil.which
    if (platform or sys.platform) == "darwin":
        executable = find("open")
        if executable is None:
            raise SystemOpenUnavailable("O comando open não foi encontrado.")
        return [os.path.abspath(executable), "-a", "Terminal", str(folder)]

    terminals = (
        ("ptyxis", lambda executable: [executable, "--new-window", f"--working-directory={folder}"]),
        ("gnome-terminal", lambda executable: [executable, f"--working-directory={folder}"]),
        ("konsole", lambda executable: [executable, "--workdir", str(folder)]),
        ("xfce4-terminal", lambda executable: [executable, f"--working-directory={folder}"]),
        ("kitty", lambda executable: [executable, "--directory", str(folder)]),
        ("alacritty", lambda executable: [executable, "--working-directory", str(folder)]),
        ("wezterm", lambda executable: [executable, "start", "--cwd", str(folder)]),
        ("x-terminal-emulator", lambda executable: [executable, f"--working-directory={folder}"]),
    )
    for name, command in terminals:
        executable = find(name)
        if executable is not None:
            return command(os.path.abspath(executable))
    raise SystemOpenUnavailable("Nenhum terminal do sistema compatível foi encontrado.")
