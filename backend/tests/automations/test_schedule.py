"""The schedules of the automations (`automations/schedule.py`), against the cases of the Orca.

Ports `automation-schedules.test.ts` and `automation-cron-input-validation.test.ts` (reference G 3 to 5);
the expected texts are the literals of the texts appendix of part 4A (section 1), spelled out here.
"""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from claudio_maestro.automations import schedule, texts
from claudio_maestro.automations.schedule import ScheduleError

MINUTE = 60_000
DAY = 24 * 60 * MINUTE
NEW_YORK = "America/New_York"
SAO_PAULO = "America/Sao_Paulo"
DTSTART = int(datetime(2026, 1, 1, tzinfo=UTC).timestamp()) * 1000


def ms(iso: str) -> int:
    return int(datetime.fromisoformat(iso).timestamp()) * 1000


def iso(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp / 1000, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def runs_between(rule: str, start: str, end: str, tz: str = "UTC") -> list[str]:
    runs: list[str] = []
    after = ms(start)
    while True:
        found = schedule.next_after(rule, DTSTART, tz, after)
        assert found is not None
        if found > ms(end):
            return runs
        runs.append(iso(found))
        after = found


# --- presets -------------------------------------------------------------------------------------


def test_presets() -> None:
    assert schedule.preset_rrule("hourly", time=None, day=None) == "FREQ=HOURLY;BYMINUTE=0"
    with pytest.raises(ScheduleError) as hourly:
        schedule.preset_rrule("hourly", time="08:30", day=None)
    assert hourly.value.message == texts.TIME_NOT_HOURLY
    assert schedule.preset_rrule("daily", time="08:30", day=None) == "FREQ=DAILY;BYHOUR=8;BYMINUTE=30"
    assert schedule.preset_rrule("daily", time=None, day=None) == "FREQ=DAILY;BYHOUR=9;BYMINUTE=0"
    assert (
        schedule.preset_rrule("weekdays", time="7:05", day=None)
        == "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;BYHOUR=7;BYMINUTE=5"
    )
    assert (
        schedule.preset_rrule("weekly", time=None, day=None)
        == "FREQ=WEEKLY;BYDAY=MO;BYHOUR=9;BYMINUTE=0"
    )
    assert (
        schedule.preset_rrule("weekly", time="18:00", day=0) == "FREQ=WEEKLY;BYDAY=SU;BYHOUR=18;BYMINUTE=0"
    )
    assert (
        schedule.preset_rrule("weekly", time=None, day=6) == "FREQ=WEEKLY;BYDAY=SA;BYHOUR=9;BYMINUTE=0"
    )


@pytest.mark.parametrize(
    ("preset", "time", "day", "message"),
    [
        ("weekly", None, 7, texts.DAY_RANGE),
        ("weekly", None, -1, texts.DAY_RANGE),
        ("daily", "25:00", None, texts.TIME_VALID),
        ("daily", "12:60", None, texts.TIME_VALID),
        ("daily", "9am", None, texts.TIME_FORMAT),
        ("daily", "", None, texts.TIME_FORMAT),
        ("daily", "9:5", None, texts.TIME_FORMAT),
        ("daily", "09:00\n", None, texts.TIME_FORMAT),
        ("daily", None, 1, texts.DAY_ONLY_WEEKLY),
        ("weekdays", None, 1, texts.DAY_ONLY_WEEKLY),
        ("hourly", None, 1, texts.DAY_ONLY_WEEKLY),
        ("cron", "09:00", None, texts.TIME_ONLY_PRESETS),
        ("cron", None, 1, texts.DAY_ONLY_WEEKLY),
    ],
)
def test_preset_refusals(preset: str, time: str | None, day: int | None, message: str) -> None:
    with pytest.raises(ScheduleError) as refused:
        schedule.preset_rrule(preset, time=time, day=day)
    assert refused.value.message == message
    assert str(refused.value) == message
    assert isinstance(refused.value, ValueError)


def test_preset_rrules_are_accepted_as_input() -> None:
    for preset, time, day in (
        ("hourly", None, None),
        ("daily", "08:30", None),
        ("weekdays", "09:00", None),
        ("weekly", "09:00", 3),
    ):
        rule = schedule.preset_rrule(preset, time=time, day=day)
        assert schedule.canonical(rule) == rule


# --- cron ----------------------------------------------------------------------------------------


def test_cron_parsing() -> None:
    rule = schedule.parse_schedule("*/10 * * * *", strict=True)
    assert isinstance(rule, schedule.ParsedCron)
    assert sorted(rule.minutes) == [0, 10, 20, 30, 40, 50]
    assert rule.hours == set(range(24))

    rule = schedule.parse_schedule("0,30 8-10 1-15/2 JAN-mar MON-fri", strict=True)
    assert isinstance(rule, schedule.ParsedCron)
    assert sorted(rule.minutes) == [0, 30]
    assert sorted(rule.hours) == [8, 9, 10]
    assert sorted(rule.days_of_month) == [1, 3, 5, 7, 9, 11, 13, 15]
    assert sorted(rule.months) == [1, 2, 3]
    assert sorted(rule.days_of_week) == [1, 2, 3, 4, 5]

    # Sunday is 0 or 7; `N/step` is `N-max/step`, a bare `N` is only itself.
    rule = schedule.parse_schedule("5/20 7 * * 7", strict=True)
    assert isinstance(rule, schedule.ParsedCron)
    assert sorted(rule.minutes) == [5, 25, 45]
    assert rule.days_of_week == {0}
    rule = schedule.parse_schedule("5 7 * * SUN,sat", strict=True)
    assert isinstance(rule, schedule.ParsedCron)
    assert rule.days_of_week == {0, 6}


def test_cron_day_fields_restricted_lexically() -> None:
    both = schedule.parse_schedule("0 9 1 * 1", strict=True)
    star_step = schedule.parse_schedule("0 9 */2 * 1", strict=True)
    assert isinstance(both, schedule.ParsedCron)
    assert isinstance(star_step, schedule.ParsedCron)
    assert both.day_of_month_restricted and both.day_of_week_restricted
    assert not star_step.day_of_month_restricted and star_step.day_of_week_restricted
    assert both.fixed_time
    assert not schedule.parse_schedule("*/5 9 * * *", strict=True).fixed_time  # type: ignore[union-attr]


def test_cron_day_of_month_or_day_of_week() -> None:
    # Both restricted: either matches (the 15th or a Monday); one starred: both must match.
    either = runs_between("0 9 15 * 1", "2026-05-01T00:00:00+00:00", "2026-05-20T00:00:00+00:00")
    assert either == [
        "2026-05-04T09:00:00Z",
        "2026-05-11T09:00:00Z",
        "2026-05-15T09:00:00Z",
        "2026-05-18T09:00:00Z",
    ]
    star_step = schedule.next_after(
        "0 9 */1 * MON", ms("2026-05-01T00:00:00+00:00"), "UTC", ms("2026-05-15T12:00:00+00:00")
    )
    assert star_step == ms("2026-05-18T09:00:00+00:00")


@pytest.mark.parametrize(
    "rule",
    [
        "* * * * * *",  # six fields: seconds are not accepted
        "@daily",
        "@hourly",
        "0 9 * *",
        "",
        "   ",
        "60 * * * *",
        "* 24 * * *",
        "* * 0 * *",
        "* * 32 * *",
        "* * * 13 *",
        "* * * * 8",
        "5-1 * * * *",
        "1,,2 * * * *",
        "*/0 * * * *",
        "1-2-3 * * * *",
        "1/2/3 * * * *",
        "0 9 31 2 *",  # no occurrence in nine years
        "0 9 * * foo",
        "*/90 * * * *",  # oversized step is refused as new input
        "0 9 * * */8",  # weekday 0-7 holds seven days
        "0x10 * * * *",
        "1e1 * * * *",
        "*/0b10 * * * *",
        "+5 * * * *",
        "5.0 * * * *",
        "٥ * * * *",  # non-ASCII digit
        "0 " + ",".join(["9"] * 1030) + " * * *",  # more than 2 KiB
    ],
)
def test_cron_refusals(rule: str) -> None:
    with pytest.raises(ScheduleError) as refused:
        schedule.canonical(rule)
    assert refused.value.message.startswith(texts.SCHEDULE_REFUSAL_RPC)
    assert refused.value.message.endswith(texts.SCHEDULE_USE.format(forms=texts.SCHEDULE_FORMS))


def test_cron_size_limit() -> None:
    fits = "0 " + ",".join(["9"] * 1020) + " * * *"
    assert len(fits.encode()) <= 2048
    assert schedule.canonical(fits).startswith("0 9,9,9")
    too_big = "0 " + ",".join(["9"] * 1030) + " * * *"
    assert len(too_big.encode()) > 2048
    with pytest.raises(ScheduleError):
        schedule.canonical(too_big)


def test_cron_accepted_forms_are_normalized() -> None:
    assert schedule.canonical("*/10 * * * *") == "*/10 * * * *"
    assert schedule.canonical("  0   9\t* * mon\n") == "0 9 * * mon"
    assert schedule.canonical("05 9 1-15/2 JAN-mar MON-fri") == "05 9 1-15/2 JAN-mar MON-fri"
    assert schedule.canonical("0 9 * * 0-7") == "0 9 * * 0-7"
    assert schedule.canonical("0 0 29 2 *") == "0 0 29 2 *"
    # Only the cron expression itself is left alone: a name keeps its case.
    assert schedule.canonical("0 9 * * Mon") == "0 9 * * Mon"


def test_stored_cron_keeps_its_legacy_reading() -> None:
    # An oversized step runs as its single value; a hexadecimal minute at its old value.
    rule = schedule.parse_schedule("*/90 * * * *", strict=False)
    assert isinstance(rule, schedule.ParsedCron)
    assert rule.minutes == {0}
    assert schedule.next_after(
        "*/90 * * * *", ms("2026-05-01T00:00:00+00:00"), "UTC", ms("2026-05-15T09:05:00+00:00")
    ) == ms("2026-05-15T10:00:00+00:00")
    rule = schedule.parse_schedule("0x10 * * * *", strict=False)
    assert isinstance(rule, schedule.ParsedCron)
    assert rule.minutes == {16}


# --- RRULE ---------------------------------------------------------------------------------------


def test_rrule_restricted() -> None:
    for rule in (
        "FREQ=DAILY;BYHOUR=9;UNTIL=20271231T000000Z",
        "FREQ=DAILY;BYHOUR=9;COUNT=3",
        "FREQ=MONTHLY;BYHOUR=9;BYMINUTE=0",
        "FREQ=YEARLY",
        "FREQ=DAILY;BYHOUR=24",
        "FREQ=DAILY;BYMINUTE=60",
        "FREQ=WEEKLY;BYHOUR=9",  # no BYDAY
        "FREQ=WEEKLY;BYDAY=XX;BYHOUR=9",
        "BYHOUR=9",
        "RRULE:FREQ=DAILY",
        "DTSTART:20261121T090000Z\nRRULE:FREQ=DAILY",
    ):
        with pytest.raises(ScheduleError):
            schedule.canonical(rule)
    assert schedule.canonical("freq=daily;byhour=7") == "FREQ=DAILY;BYHOUR=7;BYMINUTE=0"


def test_rrule_canonical_form() -> None:
    assert schedule.canonical("FREQ=DAILY") == "FREQ=DAILY;BYHOUR=9;BYMINUTE=0"
    assert schedule.canonical("FREQ=HOURLY") == "FREQ=HOURLY;BYMINUTE=0"
    assert schedule.canonical("freq=hourly;byminute=15") == "FREQ=HOURLY;BYMINUTE=15"
    assert (
        schedule.canonical("freq=WeEkLy;byday=mo,Fr;BYHOUR=9;BYMINUTE=15;wkst=su")
        == "FREQ=WEEKLY;BYDAY=MO,FR;BYHOUR=9;BYMINUTE=15"
    )
    # Neutral parts and a trailing `;` are dropped, the order is fixed.
    assert (
        schedule.canonical("FREQ=WEEKLY;INTERVAL=1;WKST=MO;BYDAY=MO;BYHOUR=9;BYMINUTE=0;BYSECOND=0")
        == "FREQ=WEEKLY;BYDAY=MO;BYHOUR=9;BYMINUTE=0"
    )
    assert (
        schedule.canonical("FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;BYHOUR=9;BYMINUTE=0;")
        == "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;BYHOUR=9;BYMINUTE=0"
    )
    assert schedule.canonical("  FREQ=DAILY;BYMINUTE=30 ") == "FREQ=DAILY;BYHOUR=9;BYMINUTE=30"
    assert schedule.canonical(schedule.canonical("freq=daily;byhour=7")) == "FREQ=DAILY;BYHOUR=7;BYMINUTE=0"


@pytest.mark.parametrize(
    ("rule", "part"),
    [
        ("FREQ=WEEKLY;INTERVAL=2;BYDAY=WE;BYHOUR=11;BYMINUTE=0", "INTERVAL=2"),
        ("FREQ=DAILY;BYDAY=MO;BYHOUR=9;BYMINUTE=0", "BYDAY=MO"),
        ("FREQ=HOURLY;BYHOUR=9;BYMINUTE=0", "BYHOUR=9"),
        ("FREQ=WEEKLY;BYDAY=MO;BYDAY=WE;BYHOUR=9", "BYDAY=MO"),
        ("FREQ=DAILY;BYMINUTE=", "BYMINUTE="),
        ("FREQ=DAILY;BYHOUR=9=10", "BYHOUR=9=10"),
        ("FREQ=DAILY;BYHOUR=9;COUNT=3", "COUNT=3"),
    ],
)
def test_rrule_dropped_parts_are_refused_by_name(rule: str, part: str) -> None:
    with pytest.raises(ScheduleError) as refused:
        schedule.canonical(rule)
    assert texts.SCHEDULE_PART_UNSUPPORTED.format(part=part) in refused.value.message


def test_non_ascii_keywords_are_refused() -> None:
    # Only ASCII folds: older parsers refuse look-alikes such as the dotless i.
    with pytest.raises(ScheduleError):
        schedule.canonical("FREQ=DAıLY;BYHOUR=9;BYMINUTE=0")


def test_stored_rrule_runs_without_the_dropped_parts() -> None:
    stored = "FREQ=WEEKLY;INTERVAL=2;BYDAY=WE;BYHOUR=11;BYMINUTE=0"
    rebuilt = "FREQ=WEEKLY;BYDAY=WE;BYHOUR=11;BYMINUTE=0"
    dtstart = ms("2026-05-15T00:00:00+00:00")
    stored_run = rebuilt_run = dtstart
    for _ in range(5):
        stored_run = schedule.next_after(stored, dtstart, "UTC", stored_run)  # type: ignore[assignment]
        rebuilt_run = schedule.next_after(rebuilt, dtstart, "UTC", rebuilt_run)  # type: ignore[assignment]
        assert rebuilt_run == stored_run
    with pytest.raises(ScheduleError):
        schedule.canonical(stored)


# --- refusal text --------------------------------------------------------------------------------

LIMITS = texts.SCHEDULE_NO_START_END
FORMS = texts.SCHEDULE_USE.format(forms=texts.SCHEDULE_FORMS)
CLI_FORMS = texts.SCHEDULE_USE.format(forms=f"{texts.SCHEDULE_PRESET_FORMS}, {texts.SCHEDULE_FORMS}")


@pytest.mark.parametrize(
    ("rule", "cli", "expected"),
    [
        ("*/90 * * * *", False, f"{texts.SCHEDULE_REFUSAL_RPC} {FORMS}"),
        (
            "*/90 * * * *",
            True,
            f"Gatilho de automação inválido: */90 * * * *. {CLI_FORMS}",
        ),
        (
            "FREQ=DAILY;INTERVAL=2;BYHOUR=9;BYMINUTE=0",
            True,
            "Gatilho de automação inválido: FREQ=DAILY;INTERVAL=2;BYHOUR=9;BYMINUTE=0. "
            f'A parte "INTERVAL=2" da RRULE não é aceita. {CLI_FORMS}',
        ),
        (
            "FREQ=DAILY;BYHOUR=9;COUNT=3",
            True,
            "Gatilho de automação inválido: FREQ=DAILY;BYHOUR=9;COUNT=3. "
            f'A parte "COUNT=3" da RRULE não é aceita. {LIMITS} {texts.SCHEDULE_ONE_TIME_HINT} {CLI_FORMS}',
        ),
        (
            "FREQ=DAILY;BYHOUR=9;COUNT=3",
            False,
            f'{texts.SCHEDULE_REFUSAL_RPC} A parte "COUNT=3" da RRULE não é aceita. {LIMITS} {FORMS}',
        ),
        (
            "RRULE:FREQ=DAILY;INTERVAL=2",
            False,
            f'{texts.SCHEDULE_REFUSAL_RPC} Tire o prefixo "RRULE:". {FORMS}',
        ),
        (
            "DTSTART:20261121T090000Z\nRRULE:FREQ=DAILY",
            True,
            "Gatilho de automação inválido: DTSTART:20261121T090000Z\nRRULE:FREQ=DAILY. "
            f'Tire o prefixo "RRULE:". {LIMITS} {texts.SCHEDULE_ONE_TIME_HINT} {CLI_FORMS}',
        ),
        ("not a rule", False, f"{texts.SCHEDULE_REFUSAL_RPC} {FORMS}"),
    ],
)
def test_refusal_text(rule: str, cli: bool, expected: str) -> None:
    with pytest.raises(ScheduleError) as refused:
        schedule.canonical(rule, cli=cli)
    assert refused.value.message == expected


# --- occurrences ---------------------------------------------------------------------------------


def test_mixed_case_rrule_runs_on_the_requested_weekday() -> None:
    rule = "freq=WeEkLy;byday=mo,Fr;BYHOUR=9;BYMINUTE=15;wkst=su"
    start = ms("2026-12-02T00:00:00+00:00")
    assert schedule.next_after(rule, start, "UTC", start) == ms("2026-12-04T09:15:00+00:00")


def test_custom_cron_in_a_named_zone() -> None:
    dtstart = ms("2026-05-01T00:00:00-03:00")
    now = ms("2026-05-15T12:00:00-03:00")
    assert schedule.next_after("15 10 * * 1-5", dtstart, SAO_PAULO, now) == ms("2026-05-18T10:15:00-03:00")
    assert schedule.latest_at_or_before("15 10 * * 1-5", dtstart, SAO_PAULO, now) == ms(
        "2026-05-15T10:15:00-03:00"
    )


def test_leap_day_cron_is_found() -> None:
    assert schedule.next_after(
        "0 0 29 2 *", ms("2026-05-01T00:00:00+00:00"), "UTC", ms("2026-05-15T12:00:00+00:00")
    ) == ms("2028-02-29T00:00:00+00:00")
    # The non-fixed form walks minutes but still finds it, skipping the days that cannot match.
    assert schedule.next_after(
        "* 3 29 2 *", ms("2026-05-01T00:00:00+00:00"), "UTC", ms("2026-05-15T12:00:00+00:00")
    ) == ms("2028-02-29T03:00:00+00:00")
    assert schedule.latest_at_or_before(
        "* 3 29 2 *", ms("2026-05-01T00:00:00+00:00"), "UTC", ms("2028-03-05T12:00:00+00:00")
    ) == ms("2028-02-29T03:59:00+00:00")


def test_next_is_strictly_after_and_not_before_dtstart() -> None:
    dtstart = ms("2026-06-10T00:00:00+00:00")
    rule = "FREQ=DAILY;BYHOUR=9;BYMINUTE=0"
    at_nine = ms("2026-06-11T09:00:00+00:00")
    assert schedule.next_after(rule, dtstart, "UTC", at_nine) == ms("2026-06-12T09:00:00+00:00")
    assert schedule.next_after(rule, dtstart, "UTC", at_nine - 1) == at_nine
    # Before dtstart: the first run is the first occurrence from dtstart.
    assert schedule.next_after(rule, dtstart, "UTC", ms("2026-01-01T00:00:00+00:00")) == ms(
        "2026-06-10T09:00:00+00:00"
    )
    # The start itself is an occurrence when it matches (the Orca's rule: strictly after `max(dtstart - 1, after)`).
    assert schedule.next_after("*/10 * * * *", dtstart, "UTC", 0) == dtstart
    assert schedule.next_after("*/10 * * * *", dtstart, "UTC", dtstart) == dtstart + 10 * MINUTE
    assert schedule.latest_at_or_before(rule, dtstart, "UTC", dtstart - 1) is None
    assert schedule.latest_at_or_before(rule, dtstart, "UTC", ms("2026-06-10T08:59:00+00:00")) is None
    assert schedule.latest_at_or_before(rule, dtstart, "UTC", at_nine) == at_nine
    assert schedule.latest_at_or_before(rule, dtstart, "UTC", at_nine + DAY - 1) == at_nine


def test_occurrences_across_dst() -> None:
    # The daily 09:00 stays at 09:00 local on both sides of 2026-03-08 in New York.
    daily = runs_between(
        "FREQ=DAILY;BYHOUR=9;BYMINUTE=0", "2026-03-06T00:00:00+00:00", "2026-03-10T23:59:00+00:00", NEW_YORK
    )
    assert daily == [
        "2026-03-06T14:00:00Z",
        "2026-03-07T14:00:00Z",
        "2026-03-08T13:00:00Z",
        "2026-03-09T13:00:00Z",
        "2026-03-10T13:00:00Z",
    ]
    for stamp in daily:
        local = datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(ZoneInfo(NEW_YORK))
        assert (local.hour, local.minute) == (9, 0)

    # The same in cron form, and the weekly one over the autumn change.
    assert runs_between("0 9 * * *", "2026-03-06T00:00:00+00:00", "2026-03-10T23:59:00+00:00", NEW_YORK) == daily
    assert runs_between(
        "FREQ=WEEKLY;BYDAY=SU;BYHOUR=9;BYMINUTE=0", "2026-10-26T00:00:00+00:00", "2026-11-09T00:00:00+00:00", NEW_YORK
    ) == ["2026-11-01T14:00:00Z", "2026-11-08T14:00:00Z"]


def test_fixed_time_skipped_by_spring_forward_fires_the_gap_length_later() -> None:
    # Orca rule (reference G 5): `0 2 * * *` and 02:30 on the day that loses 02:00-03:00 run once,
    # at the instant the same offset as the day before gives, which is 03:00 and 03:30 local.
    assert runs_between("30 2 * * *", "2027-03-13T12:00:00-05:00", "2027-03-15T12:00:00-04:00", NEW_YORK) == [
        "2027-03-14T07:30:00Z",
        "2027-03-15T06:30:00Z",
    ]
    assert runs_between("0 2 * * *", "2026-03-07T00:00:00+00:00", "2026-03-09T12:00:00+00:00", NEW_YORK) == [
        "2026-03-07T07:00:00Z",
        "2026-03-08T07:00:00Z",
        "2026-03-09T06:00:00Z",
    ]
    assert runs_between(
        "FREQ=DAILY;BYHOUR=2;BYMINUTE=30", "2027-03-13T12:00:00-05:00", "2027-03-15T12:00:00-04:00", NEW_YORK
    ) == ["2027-03-14T07:30:00Z", "2027-03-15T06:30:00Z"]
    # Looking back: at 08:00Z the skipped run of that day already happened.
    assert schedule.latest_at_or_before(
        "0 2 * * *", DTSTART - 400 * DAY, NEW_YORK, ms("2026-03-08T12:00:00+00:00")
    ) == ms("2026-03-08T07:00:00+00:00")


def test_fixed_time_repeated_by_fall_back_fires_once_on_the_first_pass() -> None:
    assert runs_between("30 1 * * *", "2027-11-06T12:00:00-04:00", "2027-11-08T12:00:00-05:00", NEW_YORK) == [
        "2027-11-07T05:30:00Z",
        "2027-11-08T06:30:00Z",
    ]
    assert runs_between(
        "FREQ=DAILY;BYHOUR=1;BYMINUTE=30", "2027-11-06T12:00:00-04:00", "2027-11-08T12:00:00-05:00", NEW_YORK
    ) == ["2027-11-07T05:30:00Z", "2027-11-08T06:30:00Z"]
    second_pass = ms("2027-11-07T01:45:00-05:00")
    assert schedule.latest_at_or_before("30 1 * * *", DTSTART, NEW_YORK, second_pass) == ms(
        "2027-11-07T01:30:00-04:00"
    )


def test_hourly_goes_through_both_passes_of_the_fall_back_hour() -> None:
    dtstart = ms("2026-01-01T00:00:00+00:00")
    first_pass = ms("2026-11-01T01:30:00-04:00")
    second_pass = ms("2026-11-01T01:30:00-05:00")
    hourly = "FREQ=HOURLY;BYMINUTE=30"
    assert schedule.next_after(hourly, dtstart, NEW_YORK, first_pass) == second_pass
    assert schedule.next_after(hourly, dtstart, NEW_YORK, second_pass) == second_pass + 60 * MINUTE
    assert schedule.latest_at_or_before(hourly, dtstart, NEW_YORK, second_pass + 5_000) == second_pass
    # An hour wildcard counts elapsed hours, so cron's hourly keeps both passes too.
    assert schedule.next_after("30 * * * *", dtstart, NEW_YORK, first_pass) == second_pass


def test_half_hour_zone_offsets() -> None:
    rule = "FREQ=DAILY;BYHOUR=9;BYMINUTE=0"
    found = schedule.next_after(rule, 0, "Asia/Kolkata", ms("2026-06-01T00:00:00+00:00"))
    assert found == ms("2026-06-01T09:00:00+05:30")
    assert schedule.next_after("*/15 * * * *", 0, "Asia/Kolkata", ms("2026-06-01T00:07:00+00:00")) == ms(
        "2026-06-01T00:15:00+00:00"
    )


def test_unknown_zone_falls_back_to_the_system_zone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TZ", SAO_PAULO)
    rule = "FREQ=DAILY;BYHOUR=9;BYMINUTE=0"
    after = ms("2026-06-01T00:00:00+00:00")
    expected = ms("2026-06-01T09:00:00-03:00")
    assert schedule.next_after(rule, 0, "Not/AZone", after) == expected
    assert schedule.next_after(rule, 0, "", after) == expected


def test_timezone_validation() -> None:
    schedule.validate_timezone("America/Sao_Paulo")
    schedule.validate_timezone("UTC")
    for bad in ("Not/AZone", "", "../etc/passwd", "America/Sao Paulo"):
        with pytest.raises(ScheduleError) as refused:
            schedule.validate_timezone(bad)
        assert refused.value.message == texts.TIMEZONE_UNKNOWN.format(tz=bad)


def test_latest_collapses_missed() -> None:
    dtstart = ms("2026-06-10T00:00:00+00:00")
    last_run = ms("2026-06-10T10:00:00+00:00")
    now = last_run + 10 * MINUTE + 30_000
    # Ten minutes without a tick: only the current minute is the occurrence, not ten of them.
    assert schedule.latest_at_or_before("* * * * *", dtstart, "UTC", now) == last_run + 10 * MINUTE
    assert schedule.latest_at_or_before("*/5 * * * *", dtstart, "UTC", now) == last_run + 10 * MINUTE
    assert schedule.latest_at_or_before("FREQ=HOURLY;BYMINUTE=0", dtstart, "UTC", now) == last_run
    assert schedule.latest_at_or_before("FREQ=HOURLY;BYMINUTE=5", dtstart, "UTC", now) == last_run + 5 * MINUTE


def test_search_is_bounded_to_nine_years() -> None:
    # Feb 30 never happens: a stored schedule like this has no occurrence, and the search says so.
    stored = "0 9 30 2 *"
    assert schedule.next_after(stored, 0, "UTC", ms("2026-05-01T00:00:00+00:00")) is None
    assert schedule.latest_at_or_before(stored, 0, "UTC", ms("2026-05-01T00:00:00+00:00")) is None
    assert schedule.next_after("* * 30 2 *", 0, "UTC", ms("2026-05-01T00:00:00+00:00")) is None
    assert schedule.latest_at_or_before("* * 30 2 *", 0, "UTC", ms("2026-05-01T00:00:00+00:00")) is None


def test_unreadable_stored_schedule_raises() -> None:
    for broken in ("garbage", "FREQ=MONTHLY", "0 9 * *"):
        with pytest.raises(ScheduleError):
            schedule.next_after(broken, 0, "UTC", 0)
        with pytest.raises(ScheduleError):
            schedule.latest_at_or_before(broken, 0, "UTC", DTSTART)


# --- event only ----------------------------------------------------------------------------------


def test_event_only_has_no_schedule() -> None:
    rrule, dtstart = schedule.EVENT_ONLY
    assert rrule == "FREQ=DAILY;BYHOUR=0;BYMINUTE=0"
    assert dtstart == ms("9999-01-01T00:00:00+00:00")
    assert schedule.canonical(rrule) == rrule
    assert not schedule.has_schedule(dtstart)
    assert schedule.has_schedule(dtstart - 1)
    assert schedule.has_schedule(ms("2026-12-11T00:00:00+00:00"))
    # Never due: nothing at or before any real "now".
    assert schedule.latest_at_or_before(rrule, dtstart, "UTC", ms("2030-01-01T00:00:00+00:00")) is None


# --- labels --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("rule", "label"),
    [
        ("30 * * * *", "De hora em hora, aos :30"),
        ("5 * * * *", "De hora em hora, aos :05"),
        ("0 9 * * *", "Todo dia às 09:00"),
        ("30 2 * * *", "Todo dia às 02:30"),
        ("0 9 * * 0-7", "Todo dia às 09:00"),
        ("0 9 * * 1-5", "Dias úteis às 09:00"),
        ("0 9 * * 1", "Segundas às 09:00"),
        ("0 18 * * 0", "Domingos às 18:00"),
        ("0 18 * * 7", "Domingos às 18:00"),
        ("15 7 * * 3", "Quartas às 07:15"),
        ("0 9 * * 6", "Sábados às 09:00"),
        ("*/10 * * * *", "Agenda personalizada"),
        ("0 9 1 * *", "Agenda personalizada"),
        ("0 9 * 6 *", "Agenda personalizada"),
        ("0,30 9 * * *", "Agenda personalizada"),
        ("0 9 1 * 1", "Agenda personalizada"),  # both day fields: OR, so no preset sentence is true
        ("0 9 * * 1,3", "Agenda personalizada"),
        ("FREQ=HOURLY;BYMINUTE=15", "De hora em hora, aos :15"),
        ("FREQ=DAILY;BYHOUR=8;BYMINUTE=30", "Todo dia às 08:30"),
        ("FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;BYHOUR=9;BYMINUTE=0", "Dias úteis às 09:00"),
        ("FREQ=WEEKLY;BYDAY=FR;BYHOUR=17;BYMINUTE=45", "Sextas às 17:45"),
        ("FREQ=WEEKLY;BYDAY=SU;BYHOUR=17;BYMINUTE=45", "Domingos às 17:45"),
        ("FREQ=WEEKLY;BYDAY=MO,WE;BYHOUR=9;BYMINUTE=0", "FREQ=WEEKLY;BYDAY=MO,WE;BYHOUR=9;BYMINUTE=0"),
        ("garbage", "Agenda inválida"),
        ("0 9 31 2 *", "Agenda inválida"),
        ("FREQ=MONTHLY", "Agenda inválida"),
        ("", "Agenda inválida"),
    ],
)
def test_describe_labels(rule: str, label: str) -> None:
    assert schedule.describe(rule, "UTC", explicit=False) == label
    assert schedule.describe(rule, SAO_PAULO, explicit=True) == label


def test_describe_labels_use_the_texts() -> None:
    assert schedule.describe("30 * * * *", "UTC", explicit=False) == texts.SCHEDULE_HOURLY.format(minute=30)
    assert schedule.describe("0 9 * * *", "UTC", explicit=False) == texts.SCHEDULE_DAILY.format(time="09:00")
    assert schedule.describe("0 9 * * 1-5", "UTC", explicit=False) == texts.SCHEDULE_WEEKDAYS.format(
        time="09:00"
    )
    assert schedule.describe("0 9 * * 2", "UTC", explicit=False) == texts.SCHEDULE_WEEKLY.format(
        days=texts.WEEKDAY_PLURAL[2], time="09:00"
    )
    assert schedule.describe("*/10 * * * *", "UTC", explicit=False) == texts.SCHEDULE_CUSTOM
    assert schedule.describe("garbage", "UTC", explicit=False) == texts.SCHEDULE_INVALID


def test_describe_keeps_a_skipped_time_label_and_escapes_controls() -> None:
    # 02:30 is skipped on a spring-forward day but its label stays 02:30.
    assert schedule.describe("30 2 * * *", NEW_YORK, explicit=True) == "Todo dia às 02:30"
    prefix = "FREQ=WEEKLY;BYDAY=TU,TH;BYHOUR=8;BYMINUTE=0;X="
    for control, escaped in (
        ("\x1b[2J", "\\x1b[2J"),
        ("\x1b]52;c;ZXZpbA==\x07", "\\x1b]52;c;ZXZpbA==\\x07"),
        ("\x9b2J", "\\x9b2J"),
        ("\t\r\n", "\\x09\\x0d\\x0a"),
    ):
        stored = f"{prefix}{control};Y=keep"
        # A stored rule with a part the scheduler drops still runs, and its label is printable.
        assert schedule.describe(stored, "UTC", explicit=False) == f"{prefix}{escaped};Y=keep"
        assert schedule.next_after(stored, 0, "UTC", ms("2026-12-02T00:00:00+00:00")) is not None


# --- the system zone -----------------------------------------------------------------------------


def test_local_zone_from_tz(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TZ", NEW_YORK)
    assert schedule.local_zone() == NEW_YORK
    monkeypatch.setenv("TZ", ":" + SAO_PAULO)
    assert schedule.local_zone() == SAO_PAULO


def test_local_zone_from_etc_localtime(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.delenv("TZ", raising=False)
    link = tmp_path / "localtime"
    link.symlink_to("/usr/share/zoneinfo/Europe/Lisbon")
    monkeypatch.setattr(schedule, "LOCALTIME_PATH", link)
    assert schedule.local_zone() == "Europe/Lisbon"


def test_local_zone_falls_back_to_utc(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setenv("TZ", "Not/AZone")
    monkeypatch.setattr(schedule, "LOCALTIME_PATH", tmp_path / "missing")
    assert schedule.local_zone() == "UTC"
    monkeypatch.delenv("TZ", raising=False)
    regular_file = tmp_path / "localtime-file"
    regular_file.write_text("not a link")
    monkeypatch.setattr(schedule, "LOCALTIME_PATH", regular_file)
    assert schedule.local_zone() == "UTC"
    outside = tmp_path / "outside"
    outside.symlink_to(tmp_path)  # a link that points nowhere near a zoneinfo folder
    monkeypatch.setattr(schedule, "LOCALTIME_PATH", outside)
    assert schedule.local_zone() == "UTC"
