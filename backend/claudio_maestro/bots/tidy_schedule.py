"""When a tidy-up is owed (RA T 3): the night after 3 AM local, the offset of each bot, the recovery.

The tidy-up of a bot is due from the start of a "night" (3 AM local) to the next one, unless that night already
ran, or already found no new chat. A bot waits for its own offset inside the first hour, so the bots do not all
start at once. Until 8 AM the night is "tonight" and the offset holds; after that the night is a missed one and
is recovered at once (the machine was asleep), until the next 3 AM, but only for a night the tidy-up was on for.
Weekly, it is also due only when none was applied in the six nights before.

Every moment is a ms epoch. Nothing here reads the clock, sleeps, or knows of sleep and usage limits.
"""

import hashlib
from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from claudio_maestro.automations.schedule import local_zone
from claudio_maestro.bots import routines_store as routines

NIGHT_FROM_HOUR = 3
NIGHT_UNTIL_HOUR = 8
SPREAD_MS = 3_600_000
DAY_MS = 24 * 3_600_000
WEEK_QUIET_NIGHTS = 6


def offset_ms(bot_id: str) -> int:
    """Where in the first hour of the night this bot starts: fixed by its id, the same every night."""
    return int.from_bytes(hashlib.sha256(bot_id.encode()).digest()[:4], "big") % SPREAD_MS


def _zone(zone: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(zone or local_zone())
    except (ValueError, OSError, KeyError):
        return ZoneInfo("UTC")


def _local_ms(day: date, hour: int, zone: ZoneInfo) -> int:
    """The ms epoch of `hour`:00 local on `day`. A wall time the zone skips is read as the clock that came after."""
    moment = datetime(day.year, day.month, day.day, hour, tzinfo=zone)
    return int(moment.timestamp() * 1000)


def slot(now: int, zone: str | None = None) -> int:
    """The start of the last night at or before `now`: today's 3 AM local, or yesterday's before it."""
    tz = _zone(zone)
    today = datetime.fromtimestamp(now / 1000, tz).date()
    start = _local_ms(today, NIGHT_FROM_HOUR, tz)
    return start if start <= now else _local_ms(today - timedelta(days=1), NIGHT_FROM_HOUR, tz)


def _window_end(start: int, zone: ZoneInfo) -> int:
    """8 AM local of the day the night began."""
    return _local_ms(datetime.fromtimestamp(start / 1000, zone).date(), NIGHT_UNTIL_HOUR, zone)


def _field(state: Any, key: str) -> int | None:
    """`through` or `checked_at` of the state: a dict of those names, or the bot row (`tidy_<name>`)."""
    value = state.get(key) if isinstance(state, Mapping) else getattr(state, f"tidy_{key}", None)
    return value if isinstance(value, int) and type(value) is not bool else None


def due(
    state: Any, runs: Sequence[Mapping[str, Any]], now: int, zone: str | None, every: str, on_since: int,
    offset: int,
) -> bool:
    """`tidyUpDue`: whether the bot owes the night that began at `slot(now)`.

    `state` has `through` and `checked_at` (ms), as a dict or the bot row; `runs` are the tidy-up runs of the bot
    (`started_at` in ms); `on_since` is when the tidy-up was last turned on, and `offset` is `offset_ms` of the bot.
    Not due when it is still too early for this bot tonight, when a run began since the night's start, when it
    already looked and found nothing new, or when it was turned on after the night began and the window is over.
    Otherwise every night is due, and a weekly one when its last applied read is older than six nights."""
    tz = _zone(zone)
    start = slot(now, zone)
    tonight = now < _window_end(start, tz)
    if tonight and now < start + offset:
        return False
    if any(isinstance(run.get("started_at"), int) and run["started_at"] >= start for run in runs):
        return False
    if (_field(state, "checked_at") or 0) >= start:
        return False
    if not tonight and on_since > start:
        return False
    return every == "night" or (_field(state, "through") or 0) < start - WEEK_QUIET_NIGHTS * DAY_MS


def owed(bot: Any, state: Any, runs: Sequence[Mapping[str, Any]], now: int, zone: str | None) -> bool:
    """The bot has the tidy-up on and owes a night it was on for. `since` of the configuration, else the creation
    of the bot (`created_at` is in seconds, unlike the schedule)."""
    config = routines.tidy_config(bot)
    if not config["on"]:
        return False
    on_since = config.get("since", bot.created_at * 1000)
    return due(state, runs, now, zone, config["every"], on_since, offset_ms(bot.id))
