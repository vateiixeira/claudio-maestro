"""Process and quota control for the local GitHub CLI."""

import asyncio
import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from time import monotonic as _monotonic
from time import time as _wall_time

_slots = asyncio.Semaphore(4)
_budget_lock = asyncio.Lock()
_REPO_PART = re.compile(r"[A-Za-z0-9_.-]{1,100}", re.ASCII)
_RESPONSE = re.compile(r"^HTTP/\S+ (\d{3})[^\n]*\n(.*?)\n\n", re.DOTALL)
_RETRYABLE = re.compile(r"\b(?:econnreset|etimedout|socket hang up)\b", re.IGNORECASE)


@dataclass(frozen=True)
class GhResult:
    returncode: int | None = None
    stdout: str = field(default="", repr=False)
    stderr: str = field(default="", repr=False)
    missing: bool = False
    timed_out: bool = False
    status_code: int | None = None
    retry_after: str | None = None

    @property
    def ok(self) -> bool:
        return self.returncode == 0


def validate_repo(repo: str) -> None:
    parts = repo.split("/")
    if (len(parts) != 2 or repo.startswith("-")
            or any(not _REPO_PART.fullmatch(part) or part in {".", ".."} for part in parts)):
        raise ValueError("Expected a GitHub owner/repository")


def validate_number(number: int) -> None:
    if type(number) is not int or number <= 0:
        raise ValueError("Expected a positive GitHub number")


def _result(args: list[str], code: int, stdout: bytes, stderr: bytes) -> GhResult:
    if args == ["auth", "token"]:
        return GhResult(code, "present" if stdout.strip() else "", stderr.decode(errors="replace"))
    body = stdout.decode(errors="replace")
    error = stderr.decode(errors="replace")
    code_match = re.search(r"\bHTTP (\d{3})\b", error)
    retry_match = re.search(r"^\s*Retry-After:\s*([^\r\n]+)", error, re.MULTILINE | re.IGNORECASE)
    status = int(code_match[1]) if code_match else None
    retry_after = retry_match[1].strip() if retry_match else None
    while match := _RESPONSE.match(body.replace("\r\n", "\n")):
        normalized = body.replace("\r\n", "\n")
        status = int(match[1])
        retry_match = re.search(r"^Retry-After:\s*(.+)$", match[2], re.MULTILINE | re.IGNORECASE)
        retry_after = retry_match[1].strip() if retry_match else None
        body = normalized[match.end():]
    return GhResult(code, body, error, status_code=status, retry_after=retry_after)


async def _stop(proc: asyncio.subprocess.Process) -> None:
    try:
        proc.kill()
    except ProcessLookupError:
        pass
    # Drain the pipes before wait returns, even when communicate was cancelled.
    await proc.communicate()


async def _run_once(
    args: list[str], stdin: bytes | None, *, before_spawn: Callable[[], None] | None = None,
) -> GhResult:
    auth = args == ["auth", "token"]
    command = [*args, "--include"] if args[0] == "api" else args
    # Targets are always on github.com. A backend launched from a shell configured
    # for an Enterprise instance must not post the same owner/repo path there.
    env = {**os.environ, "GH_HOST": "github.com", "GH_PROMPT_DISABLED": "1", "GH_TELEMETRY": "false", "NO_COLOR": "1"}
    env.pop("GH_REPO", None)
    async def spawn() -> asyncio.subprocess.Process:
        # The request may have waited for a slot while its turn was closed or replaced.
        if before_spawn is not None:
            before_spawn()
        return await asyncio.create_subprocess_exec(
            "gh", *command, stdin=asyncio.subprocess.DEVNULL if stdin is None else asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env,
        )

    async with _slots:
        start = asyncio.create_task(spawn())
        proc = None
        try:
            async with asyncio.timeout(5 if auth else 30):
                proc = await asyncio.shield(start)
                stdout, stderr = await proc.communicate(stdin)
        except FileNotFoundError:
            return GhResult(missing=True)
        except (TimeoutError, asyncio.CancelledError) as exc:
            try:
                if proc is None:
                    proc = await start
                await _stop(proc)
            except OSError:
                pass
            if isinstance(exc, asyncio.CancelledError):
                raise
            return GhResult(timed_out=True)
        except OSError:
            return GhResult()
        return _result(args, proc.returncode, stdout, stderr)


def _retry_delay(result: GhResult, delay: float) -> float | None:
    if result.status_code not in {429, 500, 502, 503, 504} and not _RETRYABLE.search(result.stderr):
        return None
    if result.retry_after is None:
        return delay
    try:
        raw = result.retry_after
        seconds = int(raw) if raw.isdecimal() else parsedate_to_datetime(raw).timestamp() - _wall_time()
    except (ValueError, TypeError, OverflowError):
        return None
    return max(0, seconds) if seconds <= 30 else None


async def run_gh(
    args: list[str], *, idempotent: bool, stdin: bytes | None = None,
    before_spawn: Callable[[], None] | None = None,
) -> GhResult:
    """Run internally constructed arguments. Callers validate dynamic path components."""
    result = await _run_once(args, stdin, before_spawn=before_spawn)
    if idempotent and args != ["auth", "token"]:
        for delay in (0.25, 1):
            retry = None if result.ok else _retry_delay(result, delay)
            if retry is None:
                break
            await asyncio.sleep(retry)
            result = await _run_once(args, stdin, before_spawn=before_spawn)
    return result


@dataclass
class _Budget:
    expires: float
    blocked_until: float


_budget: _Budget | None = None


async def budget_available() -> bool:
    """Read the primary quotas for the background watcher, with one shared probe."""
    global _budget
    async with _budget_lock:
        now = _wall_time()
        if _budget and now < _budget.blocked_until:
            return False
        if _budget and _monotonic() < _budget.expires:
            return True
        result = await run_gh(["api", "rate_limit"], idempotent=True)
        blocked_until = 0
        if result.ok:
            try:
                resources = json.loads(result.stdout)["resources"]
                blocked_until = max(
                    (resources[key]["reset"] for key in ("core", "graphql")
                     if resources[key]["remaining"] < 50),
                    default=0,
                )
            except (KeyError, TypeError, ValueError):
                pass
        _budget = _Budget(_monotonic() + 30, blocked_until)
        return now >= blocked_until
