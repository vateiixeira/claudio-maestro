import asyncio
import os
import time
from pathlib import Path

import pytest

from claudio_maestro.automations import precheck, texts


def _clock() -> float:
    return time.time() * 1000


def _pre(command: str, timeout: int = 60) -> dict:
    return {"command": command, "timeoutSeconds": timeout}


def _run(command: str, cwd: Path, timeout: int = 60) -> dict:
    return asyncio.run(precheck.run(_pre(command, timeout), cwd=cwd, clock=_clock))


def _alive(pid: int) -> bool:
    """True when the process exists and is not a zombie waiting to be reaped."""
    try:
        with open(f"/proc/{pid}/stat") as handle:
            state = handle.read().rsplit(")", 1)[1].split()[0]
    except (FileNotFoundError, ProcessLookupError):
        return False
    return state != "Z"


def _wait_dead(pids: list[int], seconds: float = 3.0) -> list[int]:
    deadline = time.monotonic() + seconds
    alive = [p for p in pids if _alive(p)]
    while alive and time.monotonic() < deadline:
        time.sleep(0.05)
        alive = [p for p in alive if _alive(p)]
    return alive


def _read_pids(path: Path) -> list[int]:
    return [int(line) for line in path.read_text().split()]


@pytest.fixture
def pidfile(tmp_path: Path):
    path = tmp_path / "pids"
    yield path
    # Never leave a stray sleep behind, even when an assertion failed.
    if path.exists():
        for pid in _read_pids(path):
            try:
                os.kill(pid, 9)
            except ProcessLookupError:
                pass


def test_constants():
    assert precheck.DEFAULT_TIMEOUT_S == 60
    assert precheck.MAX_TIMEOUT_S == 600
    assert precheck.MAX_OUTPUT_CHARS == 4000
    assert precheck.EXIT_MARGIN_S == 15


def test_exit_zero_passes(tmp_path: Path):
    result = _run("true", tmp_path)
    assert result["exitCode"] == 0
    assert result["timedOut"] is False
    assert result["error"] is None
    assert precheck.passed(result)
    assert result["command"] == "true"
    assert result["completedAt"] >= result["startedAt"]
    assert result["durationMs"] >= 0


def test_nonzero_fails_with_code(tmp_path: Path):
    result = _run("exit 3", tmp_path)
    assert result["exitCode"] == 3
    assert not precheck.passed(result)
    assert precheck.failure_text(result) == texts.PRECHECK_EXIT.format(code=3)


def test_pipes_and_and_work(tmp_path: Path):
    result = _run("echo a | grep a && echo ok", tmp_path)
    assert precheck.passed(result)
    assert result["stdout"].rstrip().endswith("ok")


def test_stderr_is_captured(tmp_path: Path):
    result = _run("echo oops >&2; exit 1", tmp_path)
    assert result["stderr"].strip() == "oops"
    assert result["stdout"] == ""


def test_runs_in_cwd(tmp_path: Path):
    folder = tmp_path / "alvo"
    folder.mkdir()
    result = _run("pwd", folder)
    assert result["stdout"].strip() == str(folder.resolve())


def test_missing_cwd_is_an_error_result(tmp_path: Path):
    result = _run("true", tmp_path / "nao-existe")
    assert result["exitCode"] is None
    assert result["error"]
    assert not precheck.passed(result)
    assert precheck.failure_text(result) == texts.PRECHECK_FAILED.format(
        error=result["error"]
    )


def test_signal_death_has_no_code(tmp_path: Path):
    result = _run("kill -9 $$", tmp_path)
    assert result["exitCode"] is None
    assert result["timedOut"] is False
    assert not precheck.passed(result)
    assert precheck.failure_text(result) == texts.PRECHECK_EXIT.format(
        code=texts.PRECHECK_EXIT_UNKNOWN
    )


def test_output_tail(tmp_path: Path):
    result = _run("python3 -c \"print('a' * 19999 + 'Z')\"", tmp_path)
    assert result["stdoutTruncated"] is True
    assert len(result["stdout"]) == precheck.MAX_OUTPUT_CHARS
    assert result["stdout"].endswith("Z\n")
    assert result["stderrTruncated"] is False


def test_small_output_is_not_truncated(tmp_path: Path):
    result = _run("echo hi", tmp_path)
    assert result["stdout"] == "hi\n"
    assert result["stdoutTruncated"] is False


def test_huge_output_does_not_block(tmp_path: Path):
    # 2 MB on both streams: the reader keeps draining, so the child never stalls on a full pipe.
    result = _run(
        "python3 -c \"import sys; sys.stdout.write('x' * 2000000); "
        "sys.stderr.write('y' * 2000000)\"",
        tmp_path,
        timeout=20,
    )
    assert precheck.passed(result)
    assert result["stdoutTruncated"] and result["stderrTruncated"]
    assert result["stdout"] == "x" * precheck.MAX_OUTPUT_CHARS


def test_invalid_utf8_is_replaced(tmp_path: Path):
    result = _run("printf 'a\\377b'", tmp_path)
    assert precheck.passed(result)
    assert result["stdout"] == "a�b"


def test_timeout_kills_group(tmp_path: Path, pidfile: Path):
    command = f"sleep 997 & echo $! >> {pidfile}; echo $$ >> {pidfile}; sleep 998"
    started = time.monotonic()
    result = _run(command, tmp_path, timeout=1)
    elapsed = time.monotonic() - started
    assert result["timedOut"] is True
    assert result["exitCode"] is None
    assert not precheck.passed(result)
    assert result["durationMs"] < 4000
    assert elapsed < 4
    assert result["error"] == texts.PRECHECK_TIMED_OUT.format(seconds=1)
    assert precheck.failure_text(result) == texts.PRECHECK_TIMED_OUT.format(seconds=1)
    pids = _read_pids(pidfile)
    assert len(pids) == 2
    assert _wait_dead(pids) == []


def test_timeout_escalates_to_sigkill(tmp_path: Path, pidfile: Path):
    # A shell that ignores SIGTERM (and passes that on to its children) only dies at the SIGKILL.
    command = f"trap '' TERM; sleep 995 & echo $! >> {pidfile}; echo $$ >> {pidfile}; sleep 996"
    started = time.monotonic()
    result = _run(command, tmp_path, timeout=1)
    elapsed = time.monotonic() - started
    assert result["timedOut"] is True
    assert 2.5 < elapsed < 6
    pids = _read_pids(pidfile)
    assert len(pids) == 2
    assert _wait_dead(pids) == []


def test_timeout_with_background_child_holding_the_pipe(tmp_path: Path, pidfile: Path):
    # The shell exits at once, but the child keeps the pipes open: the deadline still ends it.
    result = _run(f"sleep 994 & echo $! >> {pidfile}", tmp_path, timeout=1)
    assert result["timedOut"] is True
    assert _wait_dead(_read_pids(pidfile)) == []


def test_cancel_kills_group(tmp_path: Path, pidfile: Path):
    async def scenario() -> None:
        task = asyncio.create_task(
            precheck.run(
                _pre(f"sleep 993 & echo $! >> {pidfile}; sleep 992"),
                cwd=tmp_path,
                clock=_clock,
            )
        )
        for _ in range(100):
            await asyncio.sleep(0.05)
            if pidfile.exists() and pidfile.read_text().strip():
                break
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    assert _wait_dead(_read_pids(pidfile)) == []


def test_failure_text_variants():
    base = {
        "command": "x",
        "exitCode": None,
        "timedOut": False,
        "durationMs": 0,
        "stdout": "",
        "stderr": "",
        "stdoutTruncated": False,
        "stderrTruncated": False,
        "error": None,
        "startedAt": 0,
        "completedAt": 0,
    }
    timed = {**base, "timedOut": True, "durationMs": 1499}
    assert precheck.failure_text(timed) == texts.PRECHECK_TIMED_OUT.format(seconds=1)
    assert precheck.failure_text(
        {**timed, "durationMs": 1500}
    ) == texts.PRECHECK_TIMED_OUT.format(seconds=2)
    assert precheck.failure_text(
        {**timed, "durationMs": 10}
    ) == texts.PRECHECK_TIMED_OUT.format(seconds=1)
    assert precheck.failure_text(
        {**base, "error": "boom"}
    ) == texts.PRECHECK_FAILED.format(error="boom")
    assert precheck.failure_text({**base, "exitCode": 7}) == texts.PRECHECK_EXIT.format(
        code=7
    )
    assert precheck.passed({**base, "exitCode": 0})
    assert not precheck.passed({**base, "exitCode": 0, "error": "x"})
    assert not precheck.passed({**base, "exitCode": 0, "timedOut": True})


def test_normalize():
    assert precheck.normalize("", 10) is None
    assert precheck.normalize("   ", 10) is None
    assert precheck.normalize(None, None) is None
    assert precheck.normalize("echo a", None) == {
        "command": "echo a",
        "timeoutSeconds": 60,
    }
    assert precheck.normalize("  echo a  ", 30) == {
        "command": "echo a",
        "timeoutSeconds": 30,
    }
    assert precheck.normalize("x", 0)["timeoutSeconds"] == 1
    assert precheck.normalize("x", -5)["timeoutSeconds"] == 1
    assert precheck.normalize("x", 2.9)["timeoutSeconds"] == 2
    assert precheck.normalize("x", 600)["timeoutSeconds"] == 600
    with pytest.raises(precheck.PrecheckTimeoutTooLarge) as caught:
        precheck.normalize("x", 601)
    assert caught.value.cli_message == texts.PRECHECK_TIMEOUT_MAX
    assert caught.value.rpc_message == texts.RPC_PRECHECK_TIMEOUT_LARGE


@pytest.mark.parametrize("value", [601, 600.5, float("inf")])
def test_normalize_refuses_above_the_maximum(value):
    with pytest.raises(precheck.PrecheckTimeoutTooLarge):
        precheck.normalize("x", value)


@pytest.mark.parametrize("value", ["30", True, float("nan"), [1], {}])
def test_normalize_refuses_what_is_not_a_number(value):
    with pytest.raises(precheck.PrecheckTimeoutInvalid) as caught:
        precheck.normalize("x", value)
    assert str(caught.value) == texts.POSITIVE_INT.format(flag="precheck-timeout")


def test_environment_is_the_terminal_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    venv = tmp_path / "venv"
    monkeypatch.setenv("VIRTUAL_ENV", str(venv))
    monkeypatch.setenv("PATH", f"{venv}/bin:{os.environ['PATH']}")
    monkeypatch.setenv("MAESTRO_X", "segredo")
    monkeypatch.setenv("CLAUDE_Y", "y")
    monkeypatch.setenv("INVOCATION_ID", "i")
    monkeypatch.setenv("JOURNAL_STREAM", "j")
    monkeypatch.setenv("MANTIDA", "sim")
    result = _run(
        'echo "[$MAESTRO_X][$CLAUDE_Y][$VIRTUAL_ENV][$INVOCATION_ID][$JOURNAL_STREAM][$MANTIDA]"; '
        'echo "$PATH"',
        tmp_path,
    )
    first, path = result["stdout"].split("\n")[:2]
    assert first == "[][][][][][sim]"
    assert str(venv) not in path
    assert "/usr/bin" in path


def test_environment_drops_the_released_venv_bin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from claudio_maestro import envpath

    venv = tmp_path / "venv"
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.setattr(envpath, "_released_venv", str(venv))
    monkeypatch.setenv("PATH", f"{venv}/bin:{os.environ['PATH']}")
    result = _run('echo "$PATH"', tmp_path)
    assert str(venv) not in result["stdout"]


def test_child_that_let_go_of_the_pipes_does_not_outlive_the_run(
    tmp_path: Path, pidfile: Path
):
    result = _run(f"sleep 990 >/dev/null 2>&1 & echo $! >> {pidfile}", tmp_path)
    assert precheck.passed(result)
    pids = _read_pids(pidfile)
    assert len(pids) == 1
    assert _wait_dead(pids) == []


def test_cancel_raised_while_waiting_is_not_swallowed(tmp_path: Path):
    async def scenario() -> None:
        task = asyncio.create_task(
            precheck.run(_pre("sleep 1", 5), cwd=tmp_path, clock=_clock)
        )
        await asyncio.sleep(0.1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert task.cancelled()

    asyncio.run(scenario())
