"""When a tidy-up is owed: the night, the offset of each bot, the recovery and the weekly rhythm (RA T 3).

Every moment is a ms epoch built from a local date in the zone of the test; nothing reads the clock.
"""

import hashlib
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from bots.test_store import make_bot
from claudio_maestro.bots import routines_store as routines
from claudio_maestro.bots import store
from claudio_maestro.bots import tidy_schedule as schedule

ZONE = "America/Sao_Paulo"
HOUR = 3_600_000
DAY = 24 * HOUR


def at(day: str, clock: str = "00:00", zone: str = ZONE) -> int:
    """The ms epoch of a local date and time (`2026-12-10`, `03:00:30`) in `zone`."""
    stamp = datetime.fromisoformat(f"{day}T{clock}").replace(tzinfo=ZoneInfo(zone))
    return int(stamp.timestamp() * 1000)


def due(now, *, state=None, runs=(), every="night", on_since=0, offset=0, zone=ZONE) -> bool:
    return schedule.due(state or {}, list(runs), now, zone, every, on_since, offset)


# --- The offset of each bot --------------------------------------------------------------------


def test_offset_is_the_first_four_bytes_of_the_sha256_of_the_id_modulo_an_hour():
    digest = hashlib.sha256(b"bot_1").digest()
    expected = int.from_bytes(digest[:4], "big") % 3_600_000
    assert schedule.offset_ms("bot_1") == expected
    assert 0 <= schedule.offset_ms("bot_1") < HOUR
    # Fixed by hand, so a change of the function shows: the first four bytes of sha256("bot_1").
    assert schedule.offset_ms("bot_1") == int(digest[:4].hex(), 16) % 3_600_000
    assert schedule.offset_ms("bot_1") == schedule.offset_ms("bot_1")
    assert schedule.offset_ms("bot_1") != schedule.offset_ms("bot_2")


# --- The slot ----------------------------------------------------------------------------------


def test_slot_is_three_local_today_or_yesterday_before_three():
    assert schedule.slot(at("2026-12-10", "03:00"), ZONE) == at("2026-12-10", "03:00")
    assert schedule.slot(at("2026-12-10", "14:30"), ZONE) == at("2026-12-10", "03:00")
    assert schedule.slot(at("2026-12-10", "02:59:59"), ZONE) == at("2026-12-09", "03:00")
    assert schedule.slot(at("2026-12-10", "00:00"), ZONE) == at("2026-12-09", "03:00")


def test_slot_follows_the_local_hour_across_a_daylight_saving_change():
    zone = "America/New_York"
    # 2026-03-08: the clocks go forward at 02:00; that night is 23 hours long.
    now = at("2026-03-08", "10:00", zone)
    assert schedule.slot(now, zone) == at("2026-03-08", "03:00", zone)
    after = at("2026-03-09", "05:00", zone)
    assert schedule.slot(after, zone) == at("2026-03-09", "03:00", zone)
    assert schedule.slot(at("2026-03-08", "01:59", zone), zone) == at("2026-03-07", "03:00", zone)
    assert at("2026-03-08", "03:00", zone) - at("2026-03-07", "03:00", zone) == DAY - HOUR
    # 2026-11-01: the clocks go back; the day is 25 hours long and the slot is still 03:00 local.
    fall = at("2026-11-01", "12:00", zone)
    assert schedule.slot(fall, zone) == at("2026-11-01", "03:00", zone)
    before = at("2026-11-01", "02:30", zone)  # the first 02:30 (still daylight time): not yet three
    assert schedule.slot(before, zone) == at("2026-10-31", "03:00", zone)
    assert at("2026-11-01", "03:00", zone) - at("2026-10-31", "03:00", zone) == DAY + HOUR


# --- `due` -------------------------------------------------------------------------------------


def test_not_due_before_the_offset_of_the_bot_and_due_at_three_plus_the_offset():
    offset = 20 * 60_000
    start = at("2026-12-10", "03:00")
    assert not due(start + offset - 1, offset=offset, on_since=at("2026-12-01"))
    assert due(start + offset, offset=offset, on_since=at("2026-12-01"))


def test_not_due_just_after_three_with_a_big_offset_but_due_by_the_end_of_the_hour():
    offset = HOUR - 1
    start = at("2026-12-10", "03:00")
    assert not due(start + 1, offset=offset, on_since=0)
    assert due(start + offset, offset=offset, on_since=0)


def test_recovers_at_nine_a_night_that_never_ran():
    on_since = at("2026-12-01")
    now = at("2026-12-10", "09:00")  # past the window (8h): no offset any more
    assert due(now, offset=50 * 60_000, on_since=on_since)


def test_still_recovers_yesterday_night_at_two_fifty_nine_of_the_next_day():
    on_since = at("2026-12-01")
    assert due(at("2026-12-11", "02:59"), offset=10 * 60_000, on_since=on_since)
    # At three the slot is the new one, and the new night waits for its offset.
    assert not due(at("2026-12-11", "03:00"), offset=10 * 60_000, on_since=on_since)


def test_a_run_started_since_the_slot_takes_the_night():
    on_since = at("2026-12-01")
    slot = at("2026-12-10", "03:00")
    now = at("2026-12-10", "09:00")
    assert due(now, on_since=on_since, runs=[{"started_at": slot - 1}])
    assert not due(now, on_since=on_since, runs=[{"started_at": slot}])
    assert not due(now, on_since=on_since, runs=[{"started_at": now - 1000, "error": "x"}, {"started_at": 0}])


def test_checked_at_since_the_slot_takes_the_night():
    on_since = at("2026-12-01")
    slot = at("2026-12-10", "03:00")
    now = at("2026-12-10", "09:00")
    assert not due(now, on_since=on_since, state={"checked_at": slot})
    assert not due(now, on_since=on_since, state={"checked_at": now})
    assert due(now, on_since=on_since, state={"checked_at": slot - 1})


def test_turned_on_at_ten_does_not_recover_tonight_but_does_tomorrow_night():
    turned_on = at("2026-12-10", "10:00")
    assert not due(at("2026-12-10", "10:01"), on_since=turned_on)
    assert not due(at("2026-12-11", "02:59"), on_since=turned_on)  # the night of the 10th began before it
    assert due(at("2026-12-11", "03:00"), on_since=turned_on)
    # Turned on during the window, before the offset: the night still counts.
    during = at("2026-12-10", "03:10")
    assert due(at("2026-12-10", "04:30"), on_since=during, offset=0)


def test_turned_on_after_the_slot_but_inside_the_window_still_runs_tonight():
    # `onSince > slot` only blocks outside the window (`!tonight`).
    turned_on = at("2026-12-10", "05:00")
    assert due(at("2026-12-10", "06:00"), on_since=turned_on)
    assert not due(at("2026-12-10", "09:00"), on_since=turned_on)


def test_week_waits_for_six_nights_since_the_last_applied_read():
    on_since = at("2026-12-01")
    now = at("2026-12-10", "09:00")
    slot = at("2026-12-10", "03:00")
    assert not due(now, every="week", on_since=on_since, state={"through": slot - 3 * DAY})
    assert not due(now, every="week", on_since=on_since, state={"through": slot - 6 * DAY})
    assert due(now, every="week", on_since=on_since, state={"through": slot - 7 * DAY})
    assert due(now, every="week", on_since=on_since, state={})  # never applied: due
    assert due(now, every="night", on_since=on_since, state={"through": slot - 3 * DAY})


# --- `owed` ------------------------------------------------------------------------------------


def test_owed_needs_the_bot_on(conn):
    bot = make_bot(conn)
    now = at("2026-12-10", "09:00")
    assert schedule.owed(bot, {}, [], now, ZONE)
    routines.patch_tidy(conn, bot.id, {"on": False}, now)
    assert not schedule.owed(store.get_bot(conn, bot.id), {}, [], now, ZONE)


def test_owed_counts_since_from_the_config_or_the_creation_of_the_bot(conn):
    bot = make_bot(conn)  # created_at is in seconds (100), the schedule in ms
    assert bot.created_at == 100
    assert schedule.owed(bot, {}, [], at("2026-12-10", "09:00"), ZONE)
    # Turned off and on again at ten: the `since` of the config wins over the creation.
    routines.patch_tidy(conn, bot.id, {"on": False}, at("2026-12-10", "09:30"))
    routines.patch_tidy(conn, bot.id, {"on": True}, at("2026-12-10", "10:00"))
    again = store.get_bot(conn, bot.id)
    assert not schedule.owed(again, {}, [], at("2026-12-10", "10:30"), ZONE)
    assert not schedule.owed(again, {}, [], at("2026-12-11", "02:59"), ZONE)
    after = at("2026-12-11", "03:00") + schedule.offset_ms(bot.id)
    assert schedule.owed(again, {}, [], after, ZONE)


def test_owed_waits_for_the_offset_of_the_bot_and_follows_the_week(conn):
    bot = make_bot(conn)
    routines.patch_tidy(conn, bot.id, {"every": "week"}, 0)
    bot = store.get_bot(conn, bot.id)
    slot = at("2026-12-10", "03:00")
    now = at("2026-12-10", "09:00")
    assert not schedule.owed(bot, {"through": slot - 2 * DAY}, [], now, ZONE)
    assert schedule.owed(bot, {"through": slot - 8 * DAY}, [], now, ZONE)
    early = slot + schedule.offset_ms(bot.id) - 1  # the night is on, but this bot's turn has not come
    assert not schedule.owed(bot, {"through": slot - 8 * DAY}, [], early, ZONE)
    assert schedule.owed(bot, {"through": slot - 8 * DAY}, [], early + 1, ZONE)


def test_state_may_be_the_bot_row(conn):
    bot = make_bot(conn)
    now = at("2026-12-10", "09:00")
    assert schedule.owed(bot, bot, [], now, ZONE)
    conn.execute("UPDATE bots SET tidy_checked_at = ? WHERE id = ?", (now, bot.id))
    checked = store.get_bot(conn, bot.id)
    assert not schedule.owed(checked, checked, [], now, ZONE)
    assert not due(now, state=checked)


@pytest.mark.parametrize("zone", ["UTC", "Asia/Kolkata", "Pacific/Auckland"])
def test_slot_is_three_local_in_any_zone(zone):
    now = at("2026-12-10", "12:00", zone)
    assert schedule.slot(now, zone) == at("2026-12-10", "03:00", zone)


@pytest.mark.parametrize(
    ("zone", "day"),
    [
        ("America/New_York", "2026-03-08"),  # spring: the day has 23 hours
        ("America/New_York", "2026-11-01"),  # autumn: 25 hours
        ("Europe/Athens", "2026-10-25"),  # the clocks go back at 04:00: 03:00 happens twice, the night is 6 h
        ("Europe/Athens", "2026-03-29"),  # 03:00 does not exist
    ],
)
def test_the_window_ends_at_eight_local_on_the_night_of_a_clock_change(zone, day):
    start = schedule.slot(at(day, "12:00", zone), zone)
    turned_on = start + 1  # on after the night began: only the window lets it run
    last_minute = at(day, "07:59", zone)
    assert due(last_minute, on_since=turned_on, zone=zone)  # still tonight: no recovery needed
    assert not due(at(day, "08:00", zone), on_since=turned_on, zone=zone)  # the window is over
    # The offset holds only until 08:00: a bot whose offset is almost an hour starts by 04:00 local at the latest.
    assert not due(start + HOUR - 2, offset=HOUR - 1, on_since=0, zone=zone)
    assert due(start + HOUR - 1, offset=HOUR - 1, on_since=0, zone=zone)
    assert schedule.slot(last_minute, zone) == start
