"""Keep glibc's malloc from holding memory the backend no longer uses.

By default glibc gives each thread an arena of its own (up to 8 per core) and an arena keeps up
to 64 MB of free memory at its end. The backend reads long conversations in dozens of worker
threads, so what each one freed stayed in the process: over 1 GB in a day of use.

The limit is set from inside the process, not by an environment variable, which the `claude`
processes would inherit. On other systems (macOS, musl) nothing here does anything.
"""

import asyncio
import ctypes
import logging
import os
import platform
from functools import cache
from typing import Any

logger = logging.getLogger(__name__)

M_ARENA_MAX = -8  # malloc.h
# The interpreter lock already makes the threads take turns: with more arenas, reading many
# conversations at once was not faster.
ARENAS = 2
TRIM_INTERVAL = 120.0  # seconds


@cache
def _glibc() -> Any | None:
    if platform.libc_ver()[0] != "glibc":
        return None
    try:
        libc = ctypes.CDLL(None)
        libc.mallopt.argtypes = (ctypes.c_int, ctypes.c_int)
        libc.malloc_trim.argtypes = (ctypes.c_size_t,)
    except (OSError, AttributeError):
        logger.warning("Ajuste do malloc indisponível nesta máquina", exc_info=True)
        return None
    return libc


def limit_arenas() -> None:
    """Make the threads share a few arenas. Call it before they start: an arena that exists
    stays. A limit set in the environment wins."""
    if os.environ.get("MALLOC_ARENA_MAX") or "malloc.arena_max" in os.environ.get("GLIBC_TUNABLES", ""):
        return
    libc = _glibc()
    if libc is not None:
        libc.mallopt(M_ARENA_MAX, ARENAS)


def trim() -> None:
    """Give the free memory back to the system."""
    libc = _glibc()
    if libc is not None:
        libc.malloc_trim(0)


async def run_periodic(interval: float = TRIM_INTERVAL) -> None:
    """`trim` every `interval` seconds, in a thread. Returns at once where there is no glibc."""
    if _glibc() is None:
        return
    while True:
        await asyncio.sleep(interval)
        await asyncio.to_thread(trim)
