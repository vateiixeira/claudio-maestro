"""PATH handling shared by the processes the app starts for the user's work."""

import os
import sys
from collections.abc import Mapping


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


# The venv the Maestro runs in, kept after `release_maestro_venv` took it out of `os.environ`.
_released_venv: str | None = None


def release_maestro_venv() -> None:
    """Take `VIRTUAL_ENV` out of `os.environ`, remembering it for `maestro_venv`.

    `uv run` exports it; every process the app starts copies `os.environ`, and `uv pip`,
    poetry or pyright in a session would aim at the Maestro's venv instead of the project's.
    """
    global _released_venv
    venv = os.environ.pop("VIRTUAL_ENV", None)
    if venv:
        _released_venv = venv


def maestro_venv() -> str | None:
    """The venv the Maestro itself runs in, or None when it runs outside one."""
    if venv := os.environ.get("VIRTUAL_ENV") or _released_venv:
        return venv
    return sys.prefix if sys.prefix != sys.base_prefix else None


def work_env(
    extra: Mapping[str, str] | None = None, overrides: Mapping[str, str] | None = None
) -> dict[str, str]:
    """The environment of a process that works in the user's folder (terminal, precheck).

    A copy of `os.environ` without what belongs to the Maestro: `CLAUDE*`, `MAESTRO_*`,
    `INVOCATION_ID`, `JOURNAL_STREAM` and the venv it runs in (`VIRTUAL_ENV` and its `bin` in
    `PATH`). `extra` and then `overrides` are applied on top of the copy, and the venv is dropped
    once more after them, so an override cannot bring it back.
    """
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("CLAUDE", "MAESTRO_"))
        and key not in ("INVOCATION_ID", "JOURNAL_STREAM")
    }
    if extra:
        env.update(extra)
    if overrides:
        env.update(overrides)
    env.pop("VIRTUAL_ENV", None)
    venv = maestro_venv()
    if venv:
        env["PATH"] = without_venv_bin(env.get("PATH", ""), venv)
    return env
