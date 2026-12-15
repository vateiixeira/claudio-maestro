"""When the Look around of a bot is due and when it comes next (milestone 51; the Orca's `lookAroundDueAt` and
`lookAroundNextAt`, without the usage limit).

The schedule is the cron of its preset (`look_config.cron`) read on the local clock, counted from the moment the
bot was armed (`look_armed_at`: its first conversation). A slot is the instant the cron names. Functions take
the bot, its runs of kind `look` (`routines_store.background_runs`, the newest first), `now` in ms and the zone
(`automations.schedule.local_zone()`), and never read the clock or the database.
"""

from datetime import datetime, time
from typing import Any
from zoneinfo import ZoneInfo

from claudio_maestro.automations import schedule
from claudio_maestro.bots import look_config
from claudio_maestro.bots.routines_store import look_config as config_of

# A look that started this soon before a slot (a "Olhar agora", for one) stands in for it.
RECENT_MS = look_config.HOUR_MS


def _start_of_day(now: int, zone: str) -> int:
    """The first instant of the local day of `now`."""
    tz = ZoneInfo(zone)
    day = datetime.fromtimestamp(now / 1000, tz).date()
    return int(datetime.combine(day, time(), tzinfo=tz).timestamp()) * 1000


def _starts(runs: list[dict[str, Any]]) -> list[int]:
    return [run["started_at"] for run in runs if run.get("started_at") is not None]


def due_at(bot: Any, runs: list[dict[str, Any]], now: int, zone: str) -> int | None:
    """The slot to look for now, or `None`: the bot is not armed, no slot came yet, the slot is before the
    first interval after arming, of another day, before the Look around was last turned on, within an hour
    after the last look, or already had a look started."""
    armed = bot.look_armed_at
    if armed is None:
        return None
    config = config_of(bot)
    slot = schedule.latest_at_or_before(look_config.cron(config["every"], config["weekdaysOnly"]), armed, zone, now)
    if slot is None:
        return None
    started = _starts(runs)
    if (
        slot < armed + look_config.interval_ms(config["every"])
        or slot < _start_of_day(now, zone)
        or slot < config.get("since", 0)
        or slot - max(started, default=0) < RECENT_MS
        or any(at >= slot for at in started)
    ):
        return None
    return slot


def due_now(bot: Any, runs: list[dict[str, Any]], now: int, zone: str) -> bool:
    """Whether a look is due at `now`."""
    return due_at(bot, runs, now, zone) is not None


def next_at(bot: Any, runs: list[dict[str, Any]], now: int, zone: str) -> int | None:
    """When the next look starts, for the Suggestions; `None` before the bot is armed."""
    armed = bot.look_armed_at
    if armed is None:
        return None
    config = config_of(bot)
    after = max(now, armed + look_config.interval_ms(config["every"]) - 1)
    return schedule.next_after(look_config.cron(config["every"], config["weekdaysOnly"]), armed, zone, after)
