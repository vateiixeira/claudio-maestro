"""Descendants the agent process leaves behind are ended with it, and only those."""

import contextlib
import os
import signal
import subprocess
import sys
import time

import pytest

from claudio_maestro.agentd import descendants
from claudio_maestro.agentd.descendants import (
    kill_survivors,
    parse_ps_line,
    parse_stat,
    snapshot,
    survivors,
)

linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="lê /proc")


def gone(pid: int) -> bool:
    try:
        with open(f"/proc/{pid}/stat", "rb") as file:
            return parse_stat(file.read())[0] == "Z"
    except OSError:
        return True


def wait_for(predicate, timeout=5.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def tree(tmp_path):
    """sh -> sleep (grandchild through a subshell): the pids of sh and the sleep."""
    pidfile = tmp_path / "pid"
    shell = subprocess.Popen(["sh", "-c", f"(sleep 60 & echo $! > {pidfile}; wait) ; sleep 60"])
    assert wait_for(lambda: pidfile.exists() and pidfile.read_text().strip())
    grandchild = int(pidfile.read_text())
    yield shell, grandchild
    for pid in (grandchild, shell.pid):
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)
    shell.wait()


def test_parse_stat_with_spaces_and_parentheses_in_the_name():
    # Fields 3 (state) to 22 (start time) of proc(5), after the name.
    fields = {3: "S", 4: "42", 22: "987654"}
    rest = " ".join(fields.get(n, "0") for n in range(3, 25))
    data = f"123 (a) b (c)) {rest}\n".encode()
    assert parse_stat(data) == ("S", 42, "987654")


def test_parse_stat_rejects_garbage():
    assert parse_stat(b"nada") is None
    assert parse_stat(b"1 (x) S") is None


@linux_only
def test_snapshot_finds_the_grandchild(tree):
    shell, grandchild = tree
    taken = snapshot(shell.pid)
    assert grandchild in taken
    assert shell.pid not in taken


def test_snapshot_of_a_missing_process_is_empty():
    assert snapshot(2**22 + 12345) == {}


@linux_only
def test_survivor_with_another_start_time_is_left_alone(tree, monkeypatch):
    shell, grandchild = tree
    taken = snapshot(shell.pid)
    assert grandchild in survivors(taken)
    reused = {grandchild: (taken[grandchild][0], "1")}
    assert survivors(reused) == []


def test_parse_ps_line_keeps_the_start_time():
    assert parse_ps_line("  4242     1 Thu Dec  5 10:00:00 2026") == (4242, 1, "Thu Dec 5 10:00:00 2026")
    assert parse_ps_line("  4242     1") == (4242, 1, "")
    assert parse_ps_line("lixo") is None
    assert parse_ps_line("12 x Thu") is None


def test_ps_table_gives_start_times():
    # The fallback where /proc does not exist (macOS): `ps` with `lstart`, so a reused
    # pid is told apart by its start time, as on Linux.
    table = descendants._ps_table()
    state, ppid, start = table[os.getpid()]
    assert ppid == os.getppid()
    assert start


def test_without_start_time_the_parent_decides(monkeypatch):
    # A `ps` without `lstart`: the original parent or pid 1 counts as the same process.
    monkeypatch.setattr(descendants, "process_table", lambda: {
        10: ("", 5, ""), 11: ("", 1, ""), 12: ("", 99, ""), 13: ("Z", 5, "")})
    taken = {10: (5, ""), 11: (5, ""), 12: (5, ""), 13: (5, ""), 14: (5, "")}
    assert sorted(survivors(taken)) == [10, 11]


@linux_only
@pytest.mark.anyio
async def test_kill_survivors_ends_the_grandchild(tree):
    shell, grandchild = tree
    taken = snapshot(shell.pid)
    await kill_survivors(taken, grace=1.0)
    assert wait_for(lambda: gone(grandchild))


@linux_only
@pytest.mark.anyio
async def test_kill_survivors_escalates_to_sigkill(tmp_path):
    pidfile = tmp_path / "pid"
    code = ("import os, signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
            f"open({str(pidfile)!r}, 'w').write(str(os.getpid())); time.sleep(60)")
    shell = subprocess.Popen(["sh", "-c", f"{sys.executable} -c \"{code}\" & wait"])
    try:
        assert wait_for(lambda: pidfile.exists() and pidfile.read_text())
        stubborn = int(pidfile.read_text())
        taken = snapshot(shell.pid)
        assert stubborn in taken
        started = time.monotonic()
        await kill_survivors(taken, grace=0.3)
        assert wait_for(lambda: gone(stubborn))
        assert time.monotonic() - started < 3
    finally:
        with contextlib.suppress(Exception):
            os.kill(int(pidfile.read_text()), signal.SIGKILL)
        shell.kill()
        shell.wait()
