"""The rules of a wait (`--once`, `--by`): when it is due, what claims its one run, how it ends.

Ported from the Orca's `automation-once.ts` (reference G 8). A wait is a bot's automation that runs at most
once, on its deadline (`--by`) or, in a later part, on its first event, and is deleted after that run. The
saved `once` is `{"by": <ms>}` or `{}` when it has no deadline.
"""

from collections.abc import Iterable, Mapping
from typing import Any

from claudio_maestro.automations import texts
from claudio_maestro.automations.store import FINAL_STATUSES

WAIT_EXPIRY_MS = 30 * 24 * 60 * 60 * 1000
# The furthest a deadline may be from when the wait was made: 360 days ("--by must be within a year").
WAIT_MAX_DEADLINE_MS = WAIT_EXPIRY_MS * 12


class OnceError(ValueError):
    """The refusal of a `once` the caller wrote; the message is the text for the person or the agent."""


def due_at(automation: Mapping[str, Any]) -> int | None:
    """When the tick takes the wait: its deadline, or its expiry (30 days after it was made) without one.

    `None` for an automation that is not a wait.
    """
    once = automation.get("once")
    if once is None:
        return None
    by = once.get("by")
    return int(by) if by is not None else int(automation["created_at"]) + WAIT_EXPIRY_MS


def _claims(run: Mapping[str, Any]) -> bool:
    """A run that started the agent: not a Run now, and not a skip (a refused or missed run spends nothing)."""
    return run["trigger"] != "manual" and not run["status"].startswith("skipped_")


def claimed(runs: Iterable[Mapping[str, Any]]) -> bool:
    """The wait's one run has started; nothing else may start another."""
    return any(_claims(run) for run in runs)


def run_finished(runs: Iterable[Mapping[str, Any]]) -> bool:
    """Its one run started and has since ended, however it ended: the wait can go."""
    mine = [run for run in runs if _claims(run)]
    return bool(mine) and all(run["status"] in FINAL_STATUSES for run in mine)


def check_once(once: Mapping[str, Any] | None, *, created_at: int) -> None:
    """Refuse a deadline that is not after the wait's creation or is more than 360 days past it."""
    by = (once or {}).get("by")
    if by is None:
        return
    if isinstance(by, bool) or not isinstance(by, int | float) or by != by or by <= created_at:
        raise OnceError(texts.ONCE_BY_AFTER_MADE)
    if by > created_at + WAIT_MAX_DEADLINE_MS:
        raise OnceError(texts.ONCE_BY_WITHIN_YEAR)
