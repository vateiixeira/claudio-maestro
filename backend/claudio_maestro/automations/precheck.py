"""The precheck of a scheduled automation: a shell command that gates the run.

This is, with the session terminal, the one place in the app that runs a shell. The command is
written by the person or by the bot, runs only in the validated folder of the project or the bot, in
a process group of its own and under a deadline. At the deadline the whole group gets SIGTERM and,
2 s later, SIGKILL, so no child (`sleep 999 &`) outlives the run.

`run` never raises for a command that fails; it returns the `AutomationPrecheckResult` of the
reference (RA G 9). The step around it (task 5) bounds it by `timeoutSeconds + EXIT_MARGIN_S`.
"""

import asyncio
import contextlib
import math
import os
import signal
from collections.abc import Callable
from pathlib import Path
from typing import Any

from claudio_maestro.envpath import work_env

from . import texts

DEFAULT_TIMEOUT_S = 60
MAX_TIMEOUT_S = 600
MAX_OUTPUT_CHARS = 4000
EXIT_MARGIN_S = 15

# Four bytes per character keeps enough raw output to fill the character cap once decoded.
_MAX_OUTPUT_BYTES = MAX_OUTPUT_CHARS * 4
_KILL_DELAY_S = 2.0
# After SIGKILL, how long run() still waits for the pipes to close before it gives up on them.
_AFTER_KILL_S = 3.0
_POLL_S = 0.05


class PrecheckTimeoutTooLarge(ValueError):
    """The timeout is above `MAX_TIMEOUT_S`. The CLI and the RPC word the refusal differently."""

    cli_message = texts.PRECHECK_TIMEOUT_MAX
    rpc_message = texts.RPC_PRECHECK_TIMEOUT_LARGE

    def __init__(self) -> None:
        super().__init__(self.rpc_message)


class PrecheckTimeoutInvalid(ValueError):
    """The timeout is not a number."""

    def __init__(self) -> None:
        super().__init__(texts.POSITIVE_INT.format(flag="precheck-timeout"))


def normalize(command: str | None, timeout: int | float | None) -> dict | None:
    """`{command, timeoutSeconds}`, or None for an empty command.

    A missing timeout is 60; below 1 it becomes 1; above 600 (infinity included) it is refused,
    and so is anything that is not a number.
    """
    text = command.strip() if isinstance(command, str) else ""
    if not text:
        return None
    if timeout is None:
        seconds = DEFAULT_TIMEOUT_S
    elif (
        isinstance(timeout, bool)
        or not isinstance(timeout, int | float)
        or math.isnan(timeout)
    ):
        raise PrecheckTimeoutInvalid
    elif timeout > MAX_TIMEOUT_S:
        raise PrecheckTimeoutTooLarge
    else:
        seconds = max(1, math.floor(timeout))
    return {"command": text, "timeoutSeconds": seconds}


def passed(result: dict | None) -> bool:
    return bool(
        result
        and not result["timedOut"]
        and not result["error"]
        and result["exitCode"] == 0
    )


def failure_text(result: dict) -> str:
    if result["timedOut"]:
        seconds = max(1, math.floor(result["durationMs"] / 1000 + 0.5))
        return texts.PRECHECK_TIMED_OUT.format(seconds=seconds)
    if result["error"]:
        return texts.PRECHECK_FAILED.format(error=result["error"])
    code = result["exitCode"]
    return texts.PRECHECK_EXIT.format(
        code=texts.PRECHECK_EXIT_UNKNOWN if code is None else code
    )


class _Tail:
    """The last `_MAX_OUTPUT_BYTES` bytes of a stream; the stream is always read to its end."""

    def __init__(self) -> None:
        self.data = bytearray()
        self.truncated = False

    def add(self, chunk: bytes) -> None:
        self.data += chunk
        extra = len(self.data) - _MAX_OUTPUT_BYTES
        if extra > 0:
            del self.data[:extra]
            self.truncated = True

    def text(self) -> tuple[str, bool]:
        data = bytes(self.data)
        truncated = self.truncated
        start = 0
        # Drop what is left of a UTF-8 character the cut split.
        while (
            truncated
            and start < 3
            and start < len(data)
            and (data[start] & 0xC0) == 0x80
        ):
            start += 1
        content = data[start:].decode("utf-8", errors="replace")
        if len(content) > MAX_OUTPUT_CHARS:
            content = content[-MAX_OUTPUT_CHARS:]
            truncated = True
        return content, truncated


async def _drain(stream: asyncio.StreamReader | None, tail: _Tail) -> None:
    if stream is None:
        return
    while chunk := await stream.read(65536):
        tail.add(chunk)


def _signal_group(pgid: int, sig: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pgid, sig)


def _kill_group_if_any(pgid: int) -> None:
    """SIGKILL for whatever is still in the group; nothing is sent when the group is gone."""
    if _group_exists(pgid):
        _signal_group(pgid, signal.SIGKILL)


def _group_exists(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _result(
    command: str,
    started_at: int,
    completed_at: int,
    *,
    exit_code: int | None,
    timed_out: bool,
    error: str | None,
    stdout: tuple[str, bool] = ("", False),
    stderr: tuple[str, bool] = ("", False),
) -> dict[str, Any]:
    return {
        "command": command,
        "exitCode": exit_code,
        "timedOut": timed_out,
        "durationMs": max(0, completed_at - started_at),
        "stdout": stdout[0],
        "stderr": stderr[0],
        "stdoutTruncated": stdout[1],
        "stderrTruncated": stderr[1],
        "error": error,
        "startedAt": started_at,
        "completedAt": completed_at,
    }


async def run(precheck: dict, *, cwd: Path, clock: Callable[[], float]) -> dict:
    """Runs `precheck["command"]` in `cwd` and returns the result record. Cancelling kills the group."""
    command = precheck["command"]
    timeout_s = precheck["timeoutSeconds"]
    started_at = int(clock())
    try:
        proc = await asyncio.create_subprocess_shell(
            command,
            cwd=str(cwd),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
            env=work_env(),
        )
    except (OSError, ValueError) as exc:
        return _result(
            command,
            started_at,
            int(clock()),
            exit_code=None,
            timed_out=False,
            error=str(exc) or type(exc).__name__,
        )
    pgid = proc.pid  # start_new_session makes the shell the leader of its own group
    out, err = _Tail(), _Tail()
    finished = asyncio.ensure_future(
        asyncio.gather(_drain(proc.stdout, out), _drain(proc.stderr, err), proc.wait())
    )
    timed_out = False
    try:
        done, _ = await asyncio.wait({finished}, timeout=timeout_s)
        if not done:
            timed_out = True
            _signal_group(pgid, signal.SIGTERM)
            deadline = asyncio.get_running_loop().time() + _KILL_DELAY_S
            while asyncio.get_running_loop().time() < deadline:
                if finished.done() and not _group_exists(pgid):
                    break
                await asyncio.sleep(_POLL_S)
            _kill_group_if_any(pgid)
            await asyncio.wait({finished}, timeout=_AFTER_KILL_S)
    except BaseException:
        # Cancelled (or anything else): nothing may be left running.
        _kill_group_if_any(pgid)
        finished.cancel()
        raise
    if not finished.done():
        finished.cancel()
        try:
            await finished
        except asyncio.CancelledError:
            task = asyncio.current_task()
            if task is not None and task.cancelling():
                raise  # our own caller cancelled us, not the `finished.cancel()` above
        except Exception:
            pass
    # A child that let go of the pipes outlives a precheck that ended by itself: none stays alive.
    _kill_group_if_any(pgid)
    code = proc.returncode
    exit_code = None if timed_out or code is None or code < 0 else code
    return _result(
        command,
        started_at,
        int(clock()),
        exit_code=exit_code,
        timed_out=timed_out,
        error=texts.PRECHECK_TIMED_OUT.format(seconds=timeout_s) if timed_out else None,
        stdout=out.text(),
        stderr=err.text(),
    )
