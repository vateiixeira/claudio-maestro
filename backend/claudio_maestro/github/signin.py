"""Cached local gh sign-in status and account identity."""

import asyncio
import re
from time import monotonic

from .gh import run_gh

_status_cache: tuple[float, str] | None = None
_login_cache: tuple[float, str | None] | None = None
_lock = asyncio.Lock()
_SIGNED_OUT = re.compile(r"no oauth token|not logged in", re.IGNORECASE)
_LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,99})")


async def _status(*, refresh: bool = False) -> str:
    global _status_cache, _login_cache
    if not refresh and _status_cache and monotonic() < _status_cache[0]:
        return _status_cache[1]
    result = await run_gh(["auth", "token"], idempotent=True)
    if result.missing:
        value = "missing"
    elif result.ok:
        value = "signed-in" if result.stdout.strip() else "signed-out"
    elif _SIGNED_OUT.search(result.stderr):
        value = "signed-out"
    else:
        value = "unread"
    if refresh or _status_cache is None or _status_cache[1] != value:
        _login_cache = None
    _status_cache = (monotonic() + 15, value)
    return value


async def status(*, refresh: bool = False) -> str:
    async with _lock:
        return await _status(refresh=refresh)


async def login() -> str | None:
    global _login_cache
    async with _lock:
        if await _status() != "signed-in":
            return None
        if _login_cache and monotonic() < _login_cache[0]:
            return _login_cache[1]
        result = await run_gh(["api", "user", "--jq", ".login"], idempotent=True)
        value = result.stdout.strip()
        owner = value if result.ok and _LOGIN.fullmatch(value) else None
        _login_cache = (monotonic() + (600 if owner else 15), owner)
        return owner
