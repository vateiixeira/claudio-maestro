"""What an agent process leaves running: its descendants, to end with it. Stdlib only.

A picture of the process tree is taken while the agent still runs. After it exits, only
the processes of that picture that are still the same process get a signal: on Linux the
start time in `/proc/<pid>/stat` must match (a reused pid has another one). Without
`/proc` (macOS) `ps` gives `lstart`, to the second. Should a `ps` give no start time, a
process counts as the same while its parent is still the original one or it was handed
to pid 1 when that parent died.

A process that had already left the tree when the picture was taken (`nohup … &` whose
shell exited) is not in it, on purpose: it was meant to outlive the session.
"""

import asyncio
import contextlib
import logging
import os
import signal
import subprocess
import sys
from collections import defaultdict

logger = logging.getLogger("claudio_maestro.agentd")

DESCENDANT_KILL_GRACE = 3.0
_POLL = 0.1
_PS_TIMEOUT = 2.0

# (parent pid, start time); the start time is "" where it cannot be read.
ProcId = tuple[int, str]


def parse_stat(data: bytes) -> tuple[str, int, str] | None:
    """(state, parent pid, start time) from the text of `/proc/<pid>/stat`. The name
    between parentheses may hold spaces and parentheses itself: fields are counted
    from the last `)`."""
    end = data.rfind(b")")
    if end < 0:
        return None
    fields = data[end + 1:].split()
    try:
        return fields[0].decode(), int(fields[1]), fields[19].decode()
    except (IndexError, ValueError, UnicodeDecodeError):
        return None


def _linux_table() -> dict[int, tuple[str, int, str]]:
    table: dict[int, tuple[str, int, str]] = {}
    with contextlib.suppress(OSError):
        names = os.listdir("/proc")
        for name in names:
            if not name.isdigit():
                continue
            try:
                with open(f"/proc/{name}/stat", "rb") as file:
                    info = parse_stat(file.read())
            except OSError:
                continue
            if info is not None:
                table[int(name)] = info
    return table


def parse_ps_line(line: str) -> tuple[int, int, str] | None:
    """(pid, parent pid, start time) from a line of `ps -o pid=,ppid=,lstart=`; the start
    time is "" when the line has none."""
    parts = line.split()
    if len(parts) < 2 or not parts[0].isdigit() or not parts[1].isdigit():
        return None
    return int(parts[0]), int(parts[1]), " ".join(parts[2:])


def _ps_table() -> dict[int, tuple[str, int, str]]:
    try:
        out = subprocess.run(
            ["ps", "-A", "-o", "pid=,ppid=,lstart="], capture_output=True, text=True,
            timeout=_PS_TIMEOUT, check=False, env={**os.environ, "LC_ALL": "C"},
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    table: dict[int, tuple[str, int, str]] = {}
    for line in out.splitlines():
        parsed = parse_ps_line(line)
        if parsed is not None:
            pid, ppid, start = parsed
            table[pid] = ("", ppid, start)
    return table


def process_table() -> dict[int, tuple[str, int, str]]:
    """pid -> (state, parent pid, start time) of every process this user can see."""
    if sys.platform.startswith("linux") and os.path.isdir("/proc"):
        return _linux_table()
    return _ps_table()


def snapshot(root: int) -> dict[int, ProcId]:
    """Every descendant of `root` (not `root` itself) with its parent and start time."""
    table = process_table()
    children: dict[int, list[int]] = defaultdict(list)
    for pid, (_state, ppid, _start) in table.items():
        children[ppid].append(pid)
    found: dict[int, ProcId] = {}
    stack = [root]
    while stack:
        for pid in children.get(stack.pop(), ()):
            if pid not in found and pid != root:
                _state, ppid, start = table[pid]
                found[pid] = (ppid, start)
                stack.append(pid)
    return found


def survivors(taken: dict[int, ProcId]) -> list[int]:
    """The pids of `taken` that still exist as the same process (not zombies)."""
    if not taken:
        return []
    table = process_table()
    alive = []
    for pid, (ppid, start) in taken.items():
        now = table.get(pid)
        if now is None or now[0] == "Z":
            continue
        _state, now_ppid, now_start = now
        if start:
            if now_start == start:
                alive.append(pid)
        elif now_ppid in (ppid, 1):
            alive.append(pid)
    return alive


def _signal_all(pids: list[int], sig: signal.Signals) -> None:
    for pid in pids:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(pid, sig)


async def kill_survivors(taken: dict[int, ProcId], grace: float = DESCENDANT_KILL_GRACE) -> None:
    """SIGTERM to what is left of `taken`, then SIGKILL to what outlives `grace`."""
    pids = await asyncio.to_thread(survivors, taken)
    if not pids:
        return
    logger.info("Encerrando %d processo(s) que sobraram do agente: %s", len(pids), pids)
    _signal_all(pids, signal.SIGTERM)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + grace
    while pids and loop.time() < deadline:
        await asyncio.sleep(_POLL)
        pids = await asyncio.to_thread(survivors, {pid: taken[pid] for pid in pids})
    if pids:
        _signal_all(pids, signal.SIGKILL)
