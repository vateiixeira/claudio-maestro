"""When the Look around of a bot is due and when it comes next, on a fake clock in `America/Sao_Paulo`."""

import json
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from claudio_maestro.bots import look_schedule

SP = "America/Sao_Paulo"
HOUR_MS = 60 * 60 * 1000


def at(text: str, zone: str = SP) -> int:
    """`2026-12-14 08:00` on the wall clock of `zone`, in ms."""
    return int(datetime.fromisoformat(text).replace(tzinfo=ZoneInfo(zone)).timestamp()) * 1000


def bot(armed: str | None = "2026-12-07 09:00", **config):
    return SimpleNamespace(
        look_around=json.dumps(config) if config else None,
        look_armed_at=at(armed) if armed else None,
    )


def run(started: str) -> dict:
    return {"started_at": at(started), "ended_at": at(started) + 60_000}


# 2026-12-14 is a Monday; 2026-12-12 a Saturday.


def test_a_bot_with_no_conversation_is_never_due():
    quiet = bot(None)
    assert look_schedule.due_at(quiet, [], at("2026-12-14 12:00"), SP) is None
    assert look_schedule.next_at(quiet, [], at("2026-12-14 12:00"), SP) is None
    assert look_schedule.due_now(quiet, [], at("2026-12-14 12:00"), SP) is False


def test_the_first_slot_comes_one_interval_after_arming():
    armed = bot("2026-12-14 07:30")  # every-4h: the 8h slot is too early, the 12h one is the first
    assert look_schedule.due_at(armed, [], at("2026-12-14 08:00"), SP) is None
    assert look_schedule.due_at(armed, [], at("2026-12-14 11:59"), SP) is None
    assert look_schedule.due_at(armed, [], at("2026-12-14 12:00"), SP) == at("2026-12-14 12:00")
    assert look_schedule.due_now(armed, [], at("2026-12-14 12:00"), SP) is True


def test_the_interval_is_checked_against_the_slot_not_against_now():
    # Armed at 8h: the 8h slot is before 8h + 4h, so it is skipped, even though it is a slot.
    armed = bot("2026-12-14 08:00")
    assert look_schedule.due_at(armed, [], at("2026-12-14 09:00"), SP) is None
    assert look_schedule.due_at(armed, [], at("2026-12-14 12:30"), SP) == at("2026-12-14 12:00")


def test_a_slot_of_yesterday_is_never_caught_up():
    armed = bot("2026-12-08 09:00")
    # Tuesday 7h: the last slot was Monday 20h, another day.
    assert look_schedule.due_at(armed, [], at("2026-12-15 07:00"), SP) is None
    assert look_schedule.due_at(armed, [], at("2026-12-15 08:00"), SP) == at("2026-12-15 08:00")


def test_a_slept_through_slot_is_caught_up_until_the_next_slot_of_the_same_day():
    armed = bot("2026-12-08 09:00")
    # The 12h slot is owed; at 15h59 (before the 16h slot) it is still the one to run.
    assert look_schedule.due_at(armed, [], at("2026-12-14 15:59"), SP) == at("2026-12-14 12:00")
    # Once it ran, nothing is due until the next slot.
    runs = [run("2026-12-14 15:00")]
    assert look_schedule.due_at(armed, runs, at("2026-12-14 15:59"), SP) is None
    assert look_schedule.due_at(armed, runs, at("2026-12-14 16:00"), SP) == at("2026-12-14 16:00")


def test_a_look_started_just_before_a_slot_stands_for_it():
    armed = bot("2026-12-08 09:00")
    # "Olhar agora" at 11h30 serves the 12h slot; the 16h one is not affected.
    runs = [run("2026-12-14 11:30")]
    assert look_schedule.due_at(armed, runs, at("2026-12-14 12:00"), SP) is None
    assert look_schedule.due_at(armed, runs, at("2026-12-14 13:00"), SP) is None
    assert look_schedule.due_at(armed, runs, at("2026-12-14 16:00"), SP) == at("2026-12-14 16:00")
    # A look an hour or more before the slot does not.
    earlier = [run("2026-12-14 10:59")]
    assert look_schedule.due_at(armed, earlier, at("2026-12-14 12:00"), SP) == at("2026-12-14 12:00")


def test_a_run_started_since_the_slot_takes_it():
    armed = bot("2026-12-08 09:00")
    runs = [run("2026-12-14 12:10")]
    assert look_schedule.due_at(armed, runs, at("2026-12-14 14:00"), SP) is None


def test_the_newest_run_is_the_first_of_the_list_but_any_run_counts():
    armed = bot("2026-12-08 09:00")
    runs = [run("2026-12-14 12:05"), run("2026-12-13 20:00")]  # newest first, as `background_runs` gives them
    assert look_schedule.due_at(armed, runs, at("2026-12-14 14:00"), SP) is None
    # A run without a start (never began) is not a start.
    assert look_schedule.due_at(armed, [{"started_at": None}], at("2026-12-14 12:00"), SP) == at("2026-12-14 12:00")


def test_saturday_is_skipped_with_weekdays_only_and_runs_every_day():
    weekdays = bot("2026-12-08 09:00")
    every_day = bot("2026-12-08 09:00", weekdaysOnly=False)
    saturday = at("2026-12-12 12:30")
    assert look_schedule.due_at(weekdays, [], saturday, SP) is None
    assert look_schedule.due_at(every_day, [], saturday, SP) == at("2026-12-12 12:00")


def test_since_after_the_slot_does_not_catch_it_up():
    turned_on = at("2026-12-14 12:30")
    armed = bot("2026-12-08 09:00", since=turned_on)
    assert look_schedule.due_at(armed, [], at("2026-12-14 15:00"), SP) is None
    assert look_schedule.due_at(armed, [], at("2026-12-14 16:00"), SP) == at("2026-12-14 16:00")
    # Turned on exactly at the slot: it counts.
    exact = bot("2026-12-08 09:00", since=at("2026-12-14 12:00"))
    assert look_schedule.due_at(exact, [], at("2026-12-14 13:00"), SP) == at("2026-12-14 12:00")


def test_mornings_is_24_hours():
    armed = bot("2026-12-14 09:00", every="mornings")
    # The first morning slot after arming is the 8h of the next day, which is a whole interval too early.
    assert look_schedule.due_at(armed, [], at("2026-12-15 08:00"), SP) is None
    assert look_schedule.due_at(armed, [], at("2026-12-16 08:00"), SP) == at("2026-12-16 08:00")
    assert look_schedule.next_at(armed, [], at("2026-12-14 10:00"), SP) == at("2026-12-16 08:00")


def test_next_at_waits_for_the_first_allowed_slot():
    armed = bot("2026-12-14 07:30")
    assert look_schedule.next_at(armed, [], at("2026-12-14 07:31"), SP) == at("2026-12-14 12:00")
    assert look_schedule.next_at(armed, [], at("2026-12-14 12:00"), SP) == at("2026-12-14 16:00")
    assert look_schedule.next_at(armed, [], at("2026-12-14 20:00"), SP) == at("2026-12-15 08:00")


def test_next_at_skips_the_weekend():
    armed = bot("2026-12-08 09:00")
    assert look_schedule.next_at(armed, [], at("2026-12-11 20:00"), SP) == at("2026-12-14 08:00")


def test_next_at_across_a_change_of_daylight_saving_time():
    zone = "America/New_York"  # clocks go forward on 2026-03-08 at 2h
    armed = SimpleNamespace(
        look_around='{"weekdaysOnly": false}', look_armed_at=at("2026-03-07 09:00", zone)
    )
    after = look_schedule.next_at(armed, [], at("2026-03-07 20:00", zone), zone)
    assert after == at("2026-03-08 08:00", zone)
    # 8h on the 8th is in daylight saving time: 12:00 UTC, an hour earlier than the day before.
    assert datetime.fromtimestamp(after / 1000, ZoneInfo("UTC")).hour == 12
    before = look_schedule.next_at(armed, [], at("2026-03-06 20:00", zone), zone)
    assert before == at("2026-03-07 16:00", zone)  # armed at 9h: the first slot at least 4 h later is 16h
    assert datetime.fromtimestamp(before / 1000, ZoneInfo("UTC")).hour == 21  # still standard time


def test_the_zone_decides_the_day_of_a_slot():
    armed = bot("2026-12-08 09:00")
    now = at("2026-12-14 12:00", "UTC")  # 9h in Sao Paulo: its slot is the 8h, not the 12h
    assert look_schedule.due_at(armed, [], now, SP) == at("2026-12-14 08:00")
    assert look_schedule.due_at(armed, [], now, "UTC") == now


def test_a_look_that_is_off_is_still_scheduled_by_the_caller():
    # `due_at` knows the schedule only; whether the bot looks is the caller's question (`on`, paused).
    off = bot("2026-12-08 09:00", on=False)
    assert look_schedule.due_at(off, [], at("2026-12-14 12:00"), SP) == at("2026-12-14 12:00")


@pytest.mark.parametrize("config", [{"every": "never"}, {"every": 5}])
def test_an_unknown_preset_reads_as_every_4h(config):
    armed = bot("2026-12-08 09:00", **config)
    assert look_schedule.due_at(armed, [], at("2026-12-14 12:00"), SP) == at("2026-12-14 12:00")
