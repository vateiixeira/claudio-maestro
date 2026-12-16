"""The failures of the background runs in a row (milestone 51): how long a Look around, or a tidy-up, has been
failing, who is told, and when the routine turns itself off.

Ported from the Orca's `bot-look-around-failures.ts` (`failureStreak`, `lookFailureIsQuiet`,
`LOOK_FAILURES_TO_TURN_OFF`; reference K 7.2). Functions take the runs of one bot and kind as
`routines_store.background_runs` gives them (the newest first) and read neither the clock nor the database.
"""

from collections.abc import Iterable
from typing import Any

# The tenth failure in a row turns the routine off.
TURN_OFF_AFTER = 10


def failure_streak(runs: Iterable[dict[str, Any]]) -> int:
    """How many runs failed in a row, counting from the newest one back to the last success. A run with no end
    yet is still going: it is neither one nor the other, and the streak goes on past it."""
    streak = 0
    for run in runs:
        if run.get("ended_at") is None:
            continue
        if run.get("error") is None:
            break
        streak += 1
    return streak


def should_alert(streak: int) -> bool:
    """The owner hears of the first failure of a streak and of the one that turns the routine off, and of none
    in between. (The routine adds that only a turn that failed tells, and that the first one of those tells even
    if it is not the first failure: a timeout before it told nobody.)"""
    return streak in (1, TURN_OFF_AFTER)


def streak_alerted(runs: Iterable[dict[str, Any]]) -> bool:
    """Whether a failure of the streak (the runs newest first, as in `failure_streak`) told the owner already."""
    for run in runs:
        if run.get("ended_at") is None:
            continue
        if run.get("error") is None:
            return False
        if run.get("alerted"):
            return True
    return False
