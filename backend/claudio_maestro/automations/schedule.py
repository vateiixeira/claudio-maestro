"""Schedules of the automations: cron, restricted RRULE, presets, occurrences and labels. No state.

Ported from the Orca's `src/shared/automations/scheduling/` (reference G 3 to 5): `automation-schedule-parsing`,
`automation-cron-field-parsing`, `automation-cron-occurrence`, `automation-schedule-occurrences`,
`automation-schedule-calendar`, `automation-schedule-canonical-form`, `automation-schedule-refusal` and
`automation-schedules`. The cron and the RRULE are our own, with no dependency; time zones come from `zoneinfo`.

Two readings of a stored schedule exist, as in the Orca. New input (`canonical`) is strict: an oversized step,
a non-decimal number or an RRULE part the scheduler would drop is refused. A schedule already saved is read
loosely (`strict=False`), so a row written before a refusal existed keeps running at its old cadence.

Instants are ms since the epoch, as everywhere in the automations. A wall time is turned into an instant as the
Orca's calendar does: a time a spring-forward skips fires the gap's length later (the same offset the day
before gives), a time a fall-back repeats fires once, on its first pass. A cron with a `*` in the minute or the
hour is not a wall time: it walks absolute minutes, so it keeps both passes of the repeated hour.
"""

import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, tzinfo
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from claudio_maestro.automations import texts

CRON_EXPRESSION_MAX_BYTES = 2 * 1024
MINUTE_MS = 60_000
DAY_MS = 24 * 60 * MINUTE_MS
# Valid expressions such as Feb 29 can have an 8-year gap across non-leap centuries.
SCAN_DAYS = 9 * 366
LOCALTIME_PATH = Path("/etc/localtime")

# `Date.UTC(9999, 0, 1)`: the dtstart of an automation that only runs on events (reference G 3.1, item 5).
EVENT_ONLY_DTSTART = 253_370_764_800_000
EVENT_ONLY = ("FREQ=DAILY;BYHOUR=0;BYMINUTE=0", EVENT_ONLY_DTSTART)

PRESETS = ("hourly", "daily", "weekdays", "weekly")
DEFAULT_HOUR = 9
DEFAULT_MINUTE = 0
DEFAULT_WEEKLY_DAY = 1

DAY_CODES = ("SU", "MO", "TU", "WE", "TH", "FR", "SA")  # index = the cron weekday, 0 = Sunday
WEEKDAY_CODES = ("MO", "TU", "WE", "TH", "FR")
_RRULE_PARTS_BY_FREQ = {
    "HOURLY": ("FREQ", "BYMINUTE"),
    "DAILY": ("FREQ", "BYHOUR", "BYMINUTE"),
    "WEEKLY": ("FREQ", "BYDAY", "BYHOUR", "BYMINUTE"),
}
# Parts that match what the scheduler already does, so dropping them changes nothing.
_NO_OP_RRULE_PARTS = frozenset({"INTERVAL=1", "BYSECOND=0", *(f"WKST={code}" for code in DAY_CODES)})

_MONTH_NAMES = {
    name: number
    for number, name in enumerate(
        ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"), start=1
    )
}
_DAY_NAMES = {
    **{code: number for number, code in enumerate(DAY_CODES)},
    **{name: number for number, name in enumerate(("SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"))},
}

# The whitespace of a cron expression is the one of JavaScript's `String.prototype.trim`.
_WHITESPACE = "\t\n\v\f\r              " + (
    "    　﻿"
)
_FIELD = re.compile(f"[^{_WHITESPACE}]+")
_DECIMAL_NUMBER = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_RADIX_NUMBER = re.compile(r"0[xX][0-9a-fA-F]+|0[bB][01]+|0[oO][0-7]+")
_TIME_FLAG = re.compile(r"([0-9]{1,2}):([0-9]{2})")
_RRULE_PREFIX = re.compile(r"(^|\n)\s*RRULE:", re.IGNORECASE)
_NO_START_END = re.compile(r"\b(DTSTART|UNTIL|COUNT)\b", re.IGNORECASE)


class ScheduleError(ValueError):
    """A schedule, a preset flag or a time zone that is refused; `.message` is the text for the person."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class ParsedRrule:
    freq: str
    by_day: tuple[str, ...]
    by_hour: int
    by_minute: int
    #: The first part the scheduler drops; a stored rule still runs without it.
    ignored_part: str | None


@dataclass(frozen=True)
class ParsedCron:
    minutes: frozenset[int]
    hours: frozenset[int]
    days_of_month: frozenset[int]
    months: frozenset[int]
    days_of_week: frozenset[int]
    day_of_month_restricted: bool
    day_of_week_restricted: bool
    #: No `*` term in the minute or the hour: each time names one wall-clock moment, DST must not skip or repeat it.
    fixed_time: bool


ParsedSchedule = ParsedRrule | ParsedCron


def _invalid() -> ScheduleError:
    return ScheduleError(texts.SCHEDULE_INVALID)


# --- numbers and cron fields ---------------------------------------------------------------------


def _number(text: str, strict: bool) -> int | None:
    """A cron or RRULE number: decimal digits as new input; stored rows keep JavaScript's wider `Number()`."""
    if strict:
        return int(text) if re.fullmatch(r"[0-9]+", text) else None
    stripped = text.strip(_WHITESPACE)
    if _RADIX_NUMBER.fullmatch(stripped):
        return int(stripped, 0)
    if _DECIMAL_NUMBER.fullmatch(stripped):
        try:
            value = float(stripped)
        except ValueError:
            return None
        return int(value) if value.is_integer() else None
    return None


def _named_number(text: str, names: dict[str, int] | None, strict: bool) -> int:
    upper = text.upper()
    if names is not None and upper in names:
        return names[upper]
    parsed = _number(upper, strict)
    if parsed is None:
        raise _invalid()
    return parsed


def _parse_cron_field(
    text: str,
    low: int,
    high: int,
    *,
    names: dict[str, int] | None = None,
    normalize: Callable[[int], int] | None = None,
    distinct_values: int | None = None,
    strict: bool,
) -> frozenset[int]:
    """Vixie/POSIX: `N/step` is `N-max/step`, a bare `N` is only itself, a step is bounded by the field's size."""
    result: set[int] = set()
    fold = normalize or (lambda value: value)
    for raw_part in text.split(","):
        part = raw_part.strip(_WHITESPACE)
        if not part:
            raise _invalid()
        step_parts = part.split("/")
        if len(step_parts) > 2:
            raise _invalid()
        range_part = step_parts[0]
        step_part = step_parts[1] if len(step_parts) == 2 else None
        if not range_part:
            raise _invalid()
        step = 1 if step_part is None else _number(step_part, strict)
        if step is None or step < 1:
            raise _invalid()
        if strict and step > (distinct_values or high - low + 1):
            raise _invalid()
        if range_part == "*":
            start, end = low, high
        elif "-" in range_part:
            bounds = range_part.split("-")
            if len(bounds) != 2 or not bounds[0] or not bounds[1]:
                raise _invalid()
            start = _named_number(bounds[0], names, strict)
            end = _named_number(bounds[1], names, strict)
        else:
            start = _named_number(range_part, names, strict)
            end = start if step_part is None else high
        if not (low <= start <= high and low <= end <= high and start <= end):
            raise _invalid()
        if not (low <= fold(start) <= high and low <= fold(end) <= high):
            raise _invalid()
        result.update(fold(value) for value in range(start, end + 1, step))
    if not result:
        raise _invalid()
    return frozenset(result)


def _is_restricted(field: str) -> bool:
    """A day field is restricted iff no term of it ranges over a star: `1-31` restricts, `*/2` does not."""
    return not any(term.split("/")[0].strip(_WHITESPACE) == "*" for term in field.split(","))


def _cron_fields(expression: str, max_fields: int = 6) -> list[str]:
    if len(expression.encode("utf-8", "surrogatepass")) > CRON_EXPRESSION_MAX_BYTES:
        return []
    return _FIELD.findall(expression)[:max_fields]


def _parse_cron(expression: str, strict: bool) -> ParsedCron:
    fields = _cron_fields(expression)
    if len(fields) != 5:
        raise _invalid()
    minute, hour, day_of_month, month, day_of_week = fields
    return ParsedCron(
        minutes=_parse_cron_field(minute, 0, 59, strict=strict),
        hours=_parse_cron_field(hour, 0, 23, strict=strict),
        days_of_month=_parse_cron_field(day_of_month, 1, 31, strict=strict),
        months=_parse_cron_field(month, 1, 12, names=_MONTH_NAMES, strict=strict),
        days_of_week=_parse_cron_field(
            day_of_week,
            0,
            7,
            names=_DAY_NAMES,
            normalize=lambda value: 0 if value == 7 else value,
            distinct_values=7,
            strict=strict,
        ),
        day_of_month_restricted=_is_restricted(day_of_month),
        day_of_week_restricted=_is_restricted(day_of_week),
        fixed_time=_is_restricted(minute) and _is_restricted(hour),
    )


# --- RRULE ---------------------------------------------------------------------------------------


def _upper_ascii(text: str) -> str:
    """RRULE keywords are case-insensitive ASCII (RFC 5545); only ASCII folds, older parsers refuse look-alikes."""
    return re.sub(r"[a-z]+", lambda match: match.group().upper(), text)


def _parse_rrule(rule: str) -> ParsedRrule:
    entries: dict[str, str] = {}
    ignored: str | None = None
    for part in _upper_ascii(rule).split(";"):
        if not part:
            continue
        pieces = part.split("=")
        key = pieces[0].upper()
        value = pieces[1] if len(pieces) > 1 else ""
        if not key or not value or len(pieces) > 2:
            ignored = ignored or part
        if key and value:
            # A repeated key overwrites the earlier one, so the earlier part is the one dropped.
            if key in entries:
                ignored = ignored or f"{key}={entries[key]}"
            entries[key] = value
    freq = entries.get("FREQ")
    if freq not in _RRULE_PARTS_BY_FREQ:
        raise _invalid()
    if ignored is None:
        for key, value in entries.items():
            if key not in _RRULE_PARTS_BY_FREQ[freq] and f"{key}={value}" not in _NO_OP_RRULE_PARTS:
                ignored = f"{key}={value}"
                break
    by_hour = _number(entries.get("BYHOUR", str(DEFAULT_HOUR)), False)
    by_minute = _number(entries.get("BYMINUTE", str(DEFAULT_MINUTE)), False)
    if by_hour is None or not 0 <= by_hour <= 23 or by_minute is None or not 0 <= by_minute <= 59:
        raise _invalid()
    by_day = tuple(day for day in entries.get("BYDAY", "").split(",") if day)
    if freq == "WEEKLY" and (not by_day or any(day not in DAY_CODES for day in by_day)):
        raise _invalid()
    return ParsedRrule(freq, by_day, by_hour, by_minute, ignored)


def parse_schedule(schedule: str, *, strict: bool = False) -> ParsedSchedule:
    """The schedule as the scheduler reads it: `=` anywhere means an RRULE, otherwise a 5-field cron.

    Raises `ScheduleError` (`SCHEDULE_INVALID`) when it cannot be read at all.
    """
    trimmed = schedule.strip(_WHITESPACE)
    return _parse_rrule(trimmed) if "=" in trimmed else _parse_cron(trimmed, strict)


def _cron_date_matches(rule: ParsedCron, month: int, day: int, weekday: int) -> bool:
    if month not in rule.months:
        return False
    day_of_month = day in rule.days_of_month
    day_of_week = weekday in rule.days_of_week
    # Dialect rule; the flags are lexical (`_is_restricted`), not set sizes.
    if rule.day_of_month_restricted and rule.day_of_week_restricted:
        return day_of_month or day_of_week
    return day_of_month and day_of_week


def _weekday(day: date) -> int:
    return day.isoweekday() % 7  # Sunday is 0


def _has_possible_occurrence(rule: ParsedCron, zone: tzinfo) -> bool:
    day = datetime.now(zone).date()
    for _ in range(SCAN_DAYS):
        if _cron_date_matches(rule, day.month, day.day, _weekday(day)):
            return True
        day += timedelta(days=1)
    return False


# --- presets and input ---------------------------------------------------------------------------


def _time_flag(value: str | None) -> tuple[int, int]:
    if value is None:
        return DEFAULT_HOUR, DEFAULT_MINUTE
    match = _TIME_FLAG.fullmatch(value)
    if match is None:
        raise ScheduleError(texts.TIME_FORMAT)
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 23 or minute > 59:
        raise ScheduleError(texts.TIME_VALID)
    return hour, minute


def preset_rrule(preset: str, *, time: str | None, day: int | None) -> str:
    """The RRULE of `hourly`, `daily`, `weekdays` or `weekly` (`--time HH:MM`, default 09:00; `--day 0..6`, default 1).

    The checks run in the Orca's order: whether `--time` and `--day` apply, then the time, then the day.
    """
    if preset not in PRESETS:
        if time is not None:
            raise ScheduleError(texts.TIME_ONLY_PRESETS)
        if day is not None:
            raise ScheduleError(texts.DAY_ONLY_WEEKLY)
        raise ScheduleError(texts.SCHEDULE_REFUSAL_RPC)
    if preset == "hourly" and time is not None:
        raise ScheduleError(texts.TIME_NOT_HOURLY)
    if preset != "weekly" and day is not None:
        raise ScheduleError(texts.DAY_ONLY_WEEKLY)
    hour, minute = (0, 0) if preset == "hourly" else _time_flag(time)
    weekly_day = DEFAULT_WEEKLY_DAY
    if preset == "weekly" and day is not None:
        if isinstance(day, bool) or not 0 <= day <= 6:
            raise ScheduleError(texts.DAY_RANGE)
        weekly_day = day
    if preset == "hourly":
        return f"FREQ=HOURLY;BYMINUTE={minute}"
    if preset == "weekdays":
        return f"FREQ=WEEKLY;BYDAY={','.join(WEEKDAY_CODES)};BYHOUR={hour};BYMINUTE={minute}"
    if preset == "weekly":
        return f"FREQ=WEEKLY;BYDAY={DAY_CODES[weekly_day]};BYHOUR={hour};BYMINUTE={minute}"
    return f"FREQ=DAILY;BYHOUR={hour};BYMINUTE={minute}"


def _refusal(schedule: str, ignored_part: str | None, cli: bool) -> str:
    """What was wrong, then every accepted form, in the Orca's order; the CLI also names the presets."""
    sentences = [texts.SCHEDULE_REFUSAL_CLI.format(raw=schedule) if cli else texts.SCHEDULE_REFUSAL_RPC]
    if _RRULE_PREFIX.search(schedule):
        sentences.append(texts.SCHEDULE_DROP_PREFIX)
    if ignored_part is not None:
        sentences.append(texts.SCHEDULE_PART_UNSUPPORTED.format(part=json.dumps(ignored_part, ensure_ascii=False)[1:-1]))
    if _NO_START_END.search(schedule):
        sentences.append(
            f"{texts.SCHEDULE_NO_START_END} {texts.SCHEDULE_ONE_TIME_HINT}" if cli else texts.SCHEDULE_NO_START_END
        )
    forms = f"{texts.SCHEDULE_PRESET_FORMS}, {texts.SCHEDULE_FORMS}" if cli else texts.SCHEDULE_FORMS
    sentences.append(texts.SCHEDULE_USE.format(forms=forms))
    return " ".join(sentences)


def canonical(schedule: str, *, cli: bool = False) -> str:
    """The form that is stored, for a schedule a person gave (a preset goes through `preset_rrule` first).

    An RRULE comes back upper-cased, rebuilt from what runs (neutral parts dropped, `BYHOUR` 9 and `BYMINUTE` 0 by
    default); a cron comes back with single spaces between its 5 fields. Anything else raises `ScheduleError`
    with the refusal text; `cli=True` writes the label of the CLI and names the presets and the one-time run.
    """
    ignored: str | None = None
    try:
        rule = parse_schedule(schedule, strict=True)
        if isinstance(rule, ParsedCron):
            if _has_possible_occurrence(rule, _zone("")):
                return " ".join(_cron_fields(schedule.strip(_WHITESPACE), 5))
        elif rule.ignored_part is None:
            return _rebuild_rrule(rule)
        else:
            ignored = rule.ignored_part
    except ScheduleError:
        pass
    raise ScheduleError(_refusal(schedule, ignored, cli))


def _rebuild_rrule(rule: ParsedRrule) -> str:
    parts = [f"FREQ={rule.freq}"]
    if rule.freq == "WEEKLY":
        parts.append(f"BYDAY={','.join(rule.by_day)}")
    if rule.freq != "HOURLY":
        parts.append(f"BYHOUR={rule.by_hour}")
    parts.append(f"BYMINUTE={rule.by_minute}")
    return ";".join(parts)


def has_schedule(dtstart: int) -> bool:
    """False for the placeholder schedule of an automation that only runs on events."""
    return dtstart < EVENT_ONLY_DTSTART


# --- zones ---------------------------------------------------------------------------------------


@lru_cache(maxsize=128)
def _load_zone(name: str) -> ZoneInfo | None:
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except (KeyError, ValueError, OSError):  # `ZoneInfoNotFoundError` is a `KeyError`
        return None


def _zone_from_localtime() -> str | None:
    try:
        targets = [os.readlink(LOCALTIME_PATH)]
    except OSError:
        return None
    try:
        targets.append(os.path.realpath(LOCALTIME_PATH))
    except OSError:
        pass
    for target in targets:
        _, marker, name = target.partition("zoneinfo/")
        if not marker:
            continue
        name = name.removeprefix("posix/")
        if _load_zone(name) is not None:
            return name
    return None


def local_zone() -> str:
    """The IANA name of the system zone: `TZ`, else where `/etc/localtime` points; `UTC` when it cannot be told."""
    value = os.environ.get("TZ", "")
    name = value[1:] if value.startswith(":") else value
    if name and _load_zone(name) is not None:
        return name
    return _zone_from_localtime() or "UTC"


def validate_timezone(tz: str) -> None:
    """Refuses a name `zoneinfo` does not know (`TIMEZONE_UNKNOWN`); only a named zone is judged."""
    if _load_zone(tz) is None:
        raise ScheduleError(texts.TIMEZONE_UNKNOWN.format(tz=tz))


def _zone(tz: str) -> tzinfo:
    """The zone a schedule is read in; an absent or unknown one (a hand-edited row) runs on the system clock."""
    return _load_zone(tz) or _load_zone(local_zone()) or UTC


class _Calendar:
    """Wall time in one zone: local fields of an instant, and the instant of a wall time on a local date."""

    def __init__(self, zone: tzinfo) -> None:
        self.zone = zone

    def at(self, timestamp: int) -> datetime:
        return datetime.fromtimestamp(timestamp // 1000, self.zone)

    def local_date(self, timestamp: int) -> date:
        return self.at(timestamp).date()

    def instant(self, day: date, hour: int, minute: int) -> int:
        # `fold=0`: a skipped time takes the offset before the gap (so it lands the gap's length later) and a
        # repeated one takes its first pass, as the Orca's local date arithmetic does.
        wall = datetime(day.year, day.month, day.day, hour, minute, tzinfo=self.zone)
        return int(wall.timestamp()) * 1000


def _floor_minute(timestamp: int) -> int:
    return timestamp // MINUTE_MS * MINUTE_MS


def _times_on_day(rule: ParsedSchedule, calendar: _Calendar) -> Callable[[date], list[int]]:
    if isinstance(rule, ParsedCron):

        def cron_times(day: date) -> list[int]:
            if not _cron_date_matches(rule, day.month, day.day, _weekday(day)):
                return []
            return [calendar.instant(day, hour, minute) for hour in sorted(rule.hours) for minute in sorted(rule.minutes)]

        return cron_times

    def rrule_times(day: date) -> list[int]:
        if rule.freq == "WEEKLY" and DAY_CODES[_weekday(day)] not in rule.by_day:
            return []
        return [calendar.instant(day, rule.by_hour, rule.by_minute)]

    return rrule_times


def _scan_days(
    calendar: _Calendar, anchor: int, direction: int, days: int, times_on: Callable[[date], list[int]]
) -> int | None:
    """The nearest time after `anchor` (direction 1) or at or before it (-1) that `times_on` names."""
    day = calendar.local_date(anchor)
    for _ in range(days):
        best: int | None = None
        for candidate in times_on(day):
            if direction == 1 and candidate > anchor and (best is None or candidate < best):
                best = candidate
            elif direction == -1 and candidate <= anchor and (best is None or candidate > best):
                best = candidate
        if best is not None:
            return best
        day += timedelta(days=direction)
    return None


def _minute_matcher(rule: ParsedSchedule) -> tuple[Callable[[datetime], bool], Callable[[datetime], bool] | None]:
    """For the rules that walk absolute minutes: whether a minute matches, and whether its date can at all."""
    if isinstance(rule, ParsedCron):
        return (
            lambda wall: wall.hour in rule.hours and wall.minute in rule.minutes,
            lambda wall: _cron_date_matches(rule, wall.month, wall.day, _weekday(wall.date())),
        )
    return lambda wall: wall.minute == rule.by_minute, None


def _walks_minutes(rule: ParsedSchedule) -> bool:
    if isinstance(rule, ParsedCron):
        return not rule.fixed_time
    return rule.freq == "HOURLY"


def _next_matching_minute(calendar: _Calendar, rule: ParsedSchedule, dtstart: int, after: int) -> int | None:
    """Walks absolute minutes: recomposing local fields cannot address the second pass of a fall-back hour."""
    matches, date_fits = _minute_matcher(rule)
    candidate = _floor_minute(max(dtstart, after))
    if candidate <= after or candidate < dtstart:
        candidate += MINUTE_MS
    limit = candidate + SCAN_DAYS * DAY_MS
    while candidate <= limit:
        wall = calendar.at(candidate)
        if date_fits is not None and not date_fits(wall):
            midnight = _floor_minute(calendar.instant(wall.date() + timedelta(days=1), 0, 0))
            candidate = max(candidate + MINUTE_MS, midnight)
            continue
        if matches(wall):
            return candidate
        candidate += MINUTE_MS
    return None


def _latest_matching_minute(calendar: _Calendar, rule: ParsedSchedule, dtstart: int, now: int) -> int | None:
    matches, date_fits = _minute_matcher(rule)
    candidate = _floor_minute(now)
    lowest = max(dtstart, now - SCAN_DAYS * DAY_MS)
    while candidate >= lowest:
        wall = calendar.at(candidate)
        if date_fits is not None and not date_fits(wall):
            midnight = _floor_minute(calendar.instant(wall.date(), 0, 0))
            candidate = min(candidate, midnight) - MINUTE_MS
            continue
        if matches(wall):
            return candidate
        candidate -= MINUTE_MS
    return None


def _stored(rrule: str) -> ParsedSchedule:
    return parse_schedule(rrule, strict=False)


def next_after(rrule: str, dtstart: int, tz: str, after_ms: int) -> int | None:
    """The first occurrence strictly after `max(dtstart - 1, after_ms)`, read on the wall clock of `tz`.

    `None` when nothing falls in the next 9 x 366 days (a stored `0 9 30 2 *`); `ScheduleError` when the stored
    schedule cannot be read. An unknown `tz` runs on the system zone.
    """
    rule = _stored(rrule)
    calendar = _Calendar(_zone(tz))
    try:
        if _walks_minutes(rule):
            return _next_matching_minute(calendar, rule, dtstart, after_ms)
        return _scan_days(calendar, max(dtstart - 1, after_ms), 1, SCAN_DAYS, _times_on_day(rule, calendar))
    except (OverflowError, ValueError, OSError):  # the scan ran past the years a datetime can hold
        return None


def latest_at_or_before(rrule: str, dtstart: int, tz: str, now_ms: int) -> int | None:
    """The last occurrence at or before `now_ms` and not before `dtstart`, or `None`.

    Missed ones collapse into this one: a `* * * * *` that has not run for ten minutes gives the current minute.
    """
    if now_ms < dtstart:
        return None
    rule = _stored(rrule)
    calendar = _Calendar(_zone(tz))
    try:
        if _walks_minutes(rule):
            return _latest_matching_minute(calendar, rule, dtstart, now_ms)
        # Back to dtstart and no further; the two spare days cover partial ends and short DST days.
        days = min(SCAN_DAYS, -(-(now_ms - dtstart) // DAY_MS) + 2)
        found = _scan_days(calendar, now_ms, -1, days, _times_on_day(rule, calendar))
        return found if found is not None and found >= dtstart else None
    except (OverflowError, ValueError, OSError):
        return None


# --- labels --------------------------------------------------------------------------------------


def _time(hour: int, minute: int) -> str:
    return f"{hour:02d}:{minute:02d}"


def _single(values: frozenset[int]) -> int | None:
    return next(iter(values)) if len(values) == 1 else None


def _contains_range(values: frozenset[int], low: int, high: int) -> bool:
    return len(values) == high - low + 1 and all(value in values for value in range(low, high + 1))


def _cron_label(rule: ParsedCron, zone: tzinfo) -> str:
    if not _has_possible_occurrence(rule, zone):
        return texts.SCHEDULE_INVALID
    minute = _single(rule.minutes)
    hour = _single(rule.hours)
    unrestricted_month = _contains_range(rule.months, 1, 12)
    every_day_of_month = _contains_range(rule.days_of_month, 1, 31)
    every_day_of_week = _contains_range(rule.days_of_week, 0, 6)
    # Describe the days that match, not the lexical flags that pick AND or OR.
    either_day_field = rule.day_of_month_restricted and rule.day_of_week_restricted
    every_day = (every_day_of_month or every_day_of_week) if either_day_field else (every_day_of_month and every_day_of_week)
    if minute is not None and _contains_range(rule.hours, 0, 23) and unrestricted_month and every_day:
        return texts.SCHEDULE_HOURLY.format(minute=minute)
    if minute is not None and hour is not None and unrestricted_month and every_day:
        return texts.SCHEDULE_DAILY.format(time=_time(hour, minute))
    # Weekday and weekly names only read true under AND; under OR the day-of-month half fires too.
    if minute is not None and hour is not None and every_day_of_month and unrestricted_month and not either_day_field:
        if rule.days_of_week == {1, 2, 3, 4, 5}:
            return texts.SCHEDULE_WEEKDAYS.format(time=_time(hour, minute))
        day_of_week = _single(rule.days_of_week)
        if day_of_week is not None:
            return texts.SCHEDULE_WEEKLY.format(days=texts.WEEKDAY_PLURAL[day_of_week], time=_time(hour, minute))
    return texts.SCHEDULE_CUSTOM


def _rrule_label(rule: ParsedRrule) -> str | None:
    """The preset sentence of an RRULE, or `None` when no preset names it (several weekdays that are not Mon-Fri)."""
    if rule.freq == "HOURLY":
        return texts.SCHEDULE_HOURLY.format(minute=rule.by_minute)
    time = _time(rule.by_hour, rule.by_minute)
    if rule.freq == "DAILY":
        return texts.SCHEDULE_DAILY.format(time=time)
    if rule.by_day == WEEKDAY_CODES:
        return texts.SCHEDULE_WEEKDAYS.format(time=time)
    if len(rule.by_day) != 1:
        return None
    return texts.SCHEDULE_WEEKLY.format(days=texts.WEEKDAY_PLURAL[DAY_CODES.index(rule.by_day[0])], time=time)


def _escape_controls(text: str) -> str:
    """Control characters (and line breaks) as `\\xNN`, so a stored schedule prints on one line."""
    return "".join(
        char if 0x20 <= ord(char) < 0x7F or ord(char) > 0x9F else f"\\x{ord(char):02x}" for char in text
    )


def describe(rrule: str, tz: str, *, explicit: bool) -> str:
    """The label of a stored schedule (reference G 3.3): a preset sentence, `SCHEDULE_CUSTOM` for a cron no preset
    names, the RRULE itself (printable) for an accepted one no preset names, `SCHEDULE_INVALID` otherwise.

    `tz` is the zone the cron's "has an occurrence" check reads dates in. `explicit` (whether the person named the
    zone) is accepted for the callers that pass the pair, and does not change the label: the Orca's does not show it.
    """
    trimmed = rrule.strip(_WHITESPACE)
    try:
        rule = parse_schedule(trimmed)
    except ScheduleError:
        return texts.SCHEDULE_INVALID
    if isinstance(rule, ParsedCron):
        return _cron_label(rule, _zone(tz))
    return _rrule_label(rule) or _escape_controls(trimmed)
