"""PATH handling shared by the processes the app starts for the user's work."""

import os


def without_venv_bin(path: str, virtual_env: str | None) -> str:
    """`path` without the `bin` folder of the venv the Maestro itself runs in.

    That venv is not the one of the project the user works on: its `python` or `pip` must not
    come before the project's. Without a `virtual_env`, `path` is returned as it is.
    """
    if not virtual_env:
        return path
    venv_bin = os.path.normpath(os.path.join(virtual_env, "bin"))
    return os.pathsep.join(
        entry for entry in path.split(os.pathsep) if os.path.normpath(entry) != venv_bin
    )
