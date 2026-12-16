import asyncio
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from claudio_maestro.automations import schedule, scheduler, store, texts

MIN = 60_000
HOUR = 60 * MIN
DAY = 24 * HOUR


def at(hour: int, minute: int = 0, second: int = 0, *, day: int = 9) -> int:
    return int(datetime(2026, 11, day, hour, minute, second, tzinfo=UTC).timestamp() * 1000)


def clock_label(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=UTC).strftime("%H:%M")


CREATED = at(0, day=1)


class FakeLauncher:
    def __init__(self) -> None:
        self.ids: list[str] = []
        self.error: Exception | None = None

    async def launch(self, run_id: str) -> None:
        self.ids.append(run_id)
        if self.error is not None:
            raise self.error


class FakeWaitEnds:
    def __init__(self) -> None:
        self.expired_calls: list[dict] = []
        self.finished_calls: list[tuple[dict, dict]] = []

    def expired(self, automation: dict) -> None:
        self.expired_calls.append(automation)

    def finished(self, automation: dict, run: dict) -> None:
        self.finished_calls.append((automation, run))


class FakeTime:
    """Both clocks, together; the loop never sleeps for real."""

    def __init__(self, wall: int) -> None:
        self.wall = float(wall)
        self.mono = 1000.0
        self.sleeps = 0
        self.before_sleep = None

    def advance(self, seconds: float) -> None:
        self.wall += seconds * 1000
        self.mono += seconds


@pytest.fixture
def db_path(conn, tmp_path: Path) -> Path:
    return tmp_path / "automations.db"


@pytest.fixture
def launcher() -> FakeLauncher:
    return FakeLauncher()


@pytest.fixture
def ends() -> FakeWaitEnds:
    return FakeWaitEnds()


@pytest.fixture
def time_() -> FakeTime:
    return FakeTime(at(8))


@pytest.fixture
def make_scheduler(db_path, launcher, ends, time_):
    def build(**extra) -> scheduler.Scheduler:
        return scheduler.Scheduler(
            db_path, launcher=launcher, wait_ends=ends, clock=lambda: time_.wall, monotonic=lambda: time_.mono,
            **extra,
        )

    return build


def make(conn, **extra) -> dict:
    row = {
        "id": "a1", "name": "Sweep", "prompt": "Sweep", "timezone": "UTC", "rrule": "* * * * *",
        "dtstart": CREATED, "created_at": CREATED, "next_run_at": at(8, 1),
    }
    row.update(extra)
    return store.insert_automation(conn, row, now=CREATED)


def make_wait(conn, **extra) -> dict:
    row = {
        "id": "w1", "name": "Reminder", "prompt": "Remind", "rrule": "", "dtstart": schedule.EVENT_ONLY[1],
        "once": {}, "bot_id": "b1",
    }
    row.update(extra)
    return make(conn, **row)


def runs_of(conn, automation_id: str = "a1") -> list[dict]:
    return sorted(store.runs_page(conn, automation_id=automation_id)[0], key=lambda r: (r["scheduled_for"] is not None, r["scheduled_for"] or 0))


def go(coroutine):
    return asyncio.run(coroutine)


async def settle() -> None:
    for _ in range(30):
        await asyncio.sleep(0)


async def pass_and_settle(s: scheduler.Scheduler, now: int, **kwargs) -> None:
    await s.pass_once(now, **kwargs)
    await settle()


# --- the pass: tick, overrun, grace ------------------------------------------------------------------


def test_pass_runs_the_due_occurrence_and_advances(conn, make_scheduler, launcher):
    make(conn)
    go(pass_and_settle(make_scheduler(), at(8, 1, 20)))
    [run] = runs_of(conn)
    assert (run["status"], run["trigger"], run["scheduled_for"]) == ("pending", "scheduled", at(8, 1))
    assert launcher.ids == [run["id"]]
    assert store.get_automation(conn, "a1")["next_run_at"] == at(8, 2)


def test_pass_skips_what_is_not_due_or_paused(conn, make_scheduler, launcher):
    make(conn, id="soon", name="A")
    make(conn, id="paused", name="B", enabled=False)
    make(conn, id="events", name="C", dtstart=schedule.EVENT_ONLY[1], rrule="")
    go(pass_and_settle(make_scheduler(), at(8, 0, 30)))
    assert launcher.ids == []
    go(pass_and_settle(make_scheduler(), at(8, 1, 30)))
    assert [run["automation_id"] for run in store.runs_page(conn)[0]] == ["soon"]
    assert store.get_automation(conn, "paused")["next_run_at"] == at(8, 1)


def test_overrun_coalesces(conn, make_scheduler, launcher, monkeypatch):
    """`* * * * *`, a pass held for 95 s while ticks come: every minute runs once, none twice."""
    make(conn)
    s = make_scheduler()
    original = s._evaluate
    gate = asyncio.Event()
    stalled = []

    async def stalling(conn_, automation_id, now, credit_ms):
        await original(conn_, automation_id, now, credit_ms)
        if not stalled:
            stalled.append(now)
            await gate.wait()  # the write of the first pass hangs

    monkeypatch.setattr(s, "_evaluate", stalling)

    async def scenario():
        first = asyncio.create_task(s.pass_once(at(8, 1, 30)))
        await settle()
        second = asyncio.create_task(s.pass_once(at(8, 2, 30)))  # arrives during the pass
        await settle()
        assert not first.done() and not second.done()
        gate.set()  # the stall ends: the kept pass runs
        await asyncio.gather(first, second)
        await s.pass_once(at(8, 3, 30))
        await settle()

    go(scenario())
    assert [clock_label(run["scheduled_for"]) for run in runs_of(conn)] == ["08:01", "08:02", "08:03"]
    assert len(launcher.ids) == 3 and len(set(launcher.ids)) == 3


def test_stacked_ticks_keep_only_the_newest(conn, make_scheduler, monkeypatch):
    make(conn)
    s = make_scheduler()
    original = s._evaluate
    gate = asyncio.Event()
    nows = []

    async def stalling(conn_, automation_id, now, credit_ms):
        nows.append(now)
        if len(nows) == 1:
            await gate.wait()
        await original(conn_, automation_id, now, credit_ms)

    monkeypatch.setattr(s, "_evaluate", stalling)

    async def scenario():
        tasks = [asyncio.create_task(s.pass_once(at(8, 1, 30)))]
        await settle()
        tasks += [asyncio.create_task(s.pass_once(at(8, m, 30))) for m in (2, 3, 4)]
        await settle()
        gate.set()
        await asyncio.gather(*tasks)

    go(scenario())
    assert nows == [at(8, 1, 30), at(8, 4, 30)]  # the ones between were replaced by the newest
    assert [clock_label(run["scheduled_for"]) for run in runs_of(conn)] == ["08:01", "08:04"]


def test_two_passes_on_one_occurrence_make_one_row(conn, make_scheduler, launcher):
    make(conn)
    s = make_scheduler()
    go(pass_and_settle(s, at(8, 1, 10)))
    # The schedule did not advance (a crash between the write and the advance): the row is found, not doubled.
    store.update_automation(conn, "a1", {"next_run_at": at(8, 1)}, now=at(8, 1, 11))
    go(pass_and_settle(s, at(8, 1, 40)))
    assert len(runs_of(conn)) == 1
    assert len(launcher.ids) == 2 and launcher.ids[0] == launcher.ids[1]  # a `pending` row is reused, not a new one
    assert store.get_automation(conn, "a1")["next_run_at"] == at(8, 2)


def test_a_running_occurrence_is_not_touched_by_a_second_pass(conn, make_scheduler, launcher):
    make(conn)
    s = make_scheduler()
    go(pass_and_settle(s, at(8, 1, 10)))
    [row] = runs_of(conn)
    store.update_run(conn, row["id"], {"status": "dispatching"}, now=at(8, 1, 11))
    store.update_automation(conn, "a1", {"next_run_at": at(8, 1)}, now=at(8, 1, 12))
    # ... also when it would be skipped as missed or queued behind
    go(pass_and_settle(s, at(8, 1, 40)))
    [again] = runs_of(conn)
    assert again["status"] == "dispatching" and again["error"] is None
    assert len(launcher.ids) == 1
    assert store.get_automation(conn, "a1")["next_run_at"] == at(8, 2)


def test_a_live_occurrence_is_never_overwritten_by_a_skip(conn, make_scheduler, launcher):
    """The occurrence is due again while its row runs and another row waits: the skip must not end the live one."""
    make(conn, rrule="*/10 * * * *", next_run_at=at(8, 10))
    automation = store.get_automation(conn, "a1")
    live, _ = store.create_run(conn, automation, trigger="scheduled", scheduled_for=at(8, 10), now=at(8, 10))
    store.update_run(conn, live["id"], {"status": "dispatching"}, now=at(8, 10))
    store.create_run(conn, automation, trigger="scheduled", scheduled_for=at(8), now=at(8))  # a row behind it
    go(pass_and_settle(make_scheduler(), at(8, 11)))
    assert store.get_run(conn, live["id"])["status"] == "dispatching"
    assert store.get_run(conn, live["id"])["error"] is None
    assert store.get_automation(conn, "a1")["next_run_at"] == at(8, 20)  # the schedule still moves on
    assert launcher.ids == []


def test_unevaluable_never_ends_a_live_run(conn, make_scheduler):
    make(conn, rrule="garbage", next_run_at=at(8, 10))
    live, _ = store.create_run(conn, store.get_automation(conn, "a1"), trigger="scheduled", scheduled_for=at(8, 10), now=at(8, 10))
    store.update_run(conn, live["id"], {"status": "dispatched"}, now=at(8, 10))
    go(pass_and_settle(make_scheduler(), at(8, 11)))
    assert [r["status"] for r in runs_of(conn)] == ["dispatched"]


@pytest.mark.parametrize(("late_minutes", "expected"), [(1, "pending"), (2, "pending"), (3, "skipped_missed")])
def test_a_grace_of_zero_skips_what_is_missed(conn, make_scheduler, launcher, late_minutes, expected):
    """"Sem tolerância": only the 2 minutes of slack of a tick are left; an older occurrence is skipped."""
    make(conn, rrule="0 8 * * *", next_run_at=at(8), missed_run_grace_minutes=0)
    go(pass_and_settle(make_scheduler(), at(8) + late_minutes * MIN))
    [run] = runs_of(conn)
    assert run["status"] == expected
    assert (launcher.ids == []) == (expected == "skipped_missed")


@pytest.mark.parametrize(("late_minutes", "expected"), [(61, "pending"), (62, "pending"), (63, "skipped_missed")])
def test_missed_beyond_grace(conn, make_scheduler, launcher, late_minutes, expected):
    make(conn, rrule="0 8 * * *", next_run_at=at(8), missed_run_grace_minutes=60)
    go(pass_and_settle(make_scheduler(), at(8) + late_minutes * MIN))
    [run] = runs_of(conn)
    assert run["status"] == expected
    if expected == "skipped_missed":
        assert (run["error"], run["error_code"]) == (texts.MISSED_GRACE_WINDOW, "missedGraceWindow")
        assert launcher.ids == []
    else:
        assert launcher.ids == [run["id"]]
    assert store.get_automation(conn, "a1")["next_run_at"] == at(8, day=10)


def test_missed_scheduled_occurrences_are_one_row_each(conn, make_scheduler):
    make(conn, rrule="*/10 * * * *", next_run_at=at(8, 10), missed_run_grace_minutes=1)
    s = make_scheduler()
    go(pass_and_settle(s, at(9, 5)))  # 09:00 is 5 min late: past 1 + 2
    go(pass_and_settle(s, at(10, 5)))
    rows = runs_of(conn)
    assert [(clock_label(r["scheduled_for"]), r["status"], r["occurrence_count"]) for r in rows] == [
        ("09:00", "skipped_missed", 1), ("10:00", "skipped_missed", 1),
    ]


def test_many_missed_become_one(conn, make_scheduler, launcher):
    """Backend off for 3 h on `*/10`: one run, for the latest occurrence, and the schedule jumps past now."""
    make(conn, rrule="*/10 * * * *", next_run_at=at(8, 10))
    go(pass_and_settle(make_scheduler(), at(11, 5)))
    [run] = runs_of(conn)
    assert (run["status"], run["scheduled_for"]) == ("pending", at(11))
    assert launcher.ids == [run["id"]]
    assert store.get_automation(conn, "a1")["next_run_at"] == at(11, 10) > at(11, 5)


def test_one_queued_behind_starting(conn, make_scheduler, launcher):
    make(conn, rrule="*/10 * * * *", next_run_at=at(8, 10))
    stuck, _ = store.create_run(conn, store.get_automation(conn, "a1"), trigger="scheduled", scheduled_for=at(8), now=at(8))
    store.update_run(conn, stuck["id"], {"status": "dispatching"}, now=at(8))
    s = make_scheduler()
    for minute in (10, 20, 30):
        go(pass_and_settle(s, at(8, minute, 15)))
    rows = runs_of(conn)
    assert [(clock_label(r["scheduled_for"]), r["status"]) for r in rows] == [
        ("08:00", "dispatching"), ("08:10", "pending"), ("08:20", "skipped_unavailable"),
    ]
    skip = rows[2]
    assert (skip["error"], skip["error_code"], skip["occurrence_count"]) == (
        texts.EARLIER_RUN_QUEUED, "earlierRunQueued", 2,
    )
    assert launcher.ids == [rows[1]["id"]]
    assert store.get_automation(conn, "a1")["next_run_at"] == at(8, 40)


def test_a_launched_run_does_not_hold_the_next(conn, make_scheduler, launcher):
    make(conn)
    s = make_scheduler()
    go(pass_and_settle(s, at(8, 1, 10)))
    store.update_run(conn, runs_of(conn)[0]["id"], {"status": "dispatched"}, now=at(8, 1, 20))
    go(pass_and_settle(s, at(8, 2, 10)))
    assert [r["status"] for r in runs_of(conn)] == ["dispatched", "pending"] and len(launcher.ids) == 2


# --- an automation that cannot be evaluated ----------------------------------------------------------


@pytest.mark.parametrize("rrule", ["garbage", "0 9 30 2 *"])
def test_unevaluable_schedule_is_a_folded_skip_that_keeps_next_run_at(conn, make_scheduler, launcher, rrule):
    make(conn, id="bad", name="A bad", rrule=rrule, next_run_at=at(8, 1))
    make(conn, id="good", name="B good")
    s = make_scheduler()
    go(pass_and_settle(s, at(8, 1, 10)))
    go(pass_and_settle(s, at(8, 2, 10)))
    [skip] = runs_of(conn, "bad")
    assert (skip["status"], skip["error"], skip["error_code"]) == (
        "skipped_unavailable", texts.UNEVALUABLE_SCHEDULE, "unevaluableSchedule",
    )
    assert skip["occurrence_count"] == 1  # the same occurrence seen again counts once
    assert store.get_automation(conn, "bad")["next_run_at"] == at(8, 1)
    assert [clock_label(r["scheduled_for"]) for r in runs_of(conn, "good")] == ["08:01", "08:02"]
    assert len(launcher.ids) == 2


def test_a_database_error_is_tried_again_not_recorded_as_a_skipped_occurrence(
    conn, make_scheduler, launcher, monkeypatch, caplog
):
    """`database is locked` says nothing of the schedule: the occurrence is not given up, the next pass has it."""
    make(conn, id="a", name="A", next_run_at=at(8, 1))
    s = make_scheduler()
    original = s._recurring
    failures = [sqlite3.OperationalError("database is locked")]

    def locked_once(conn_, automation, now, credit_ms):
        if failures:
            raise failures.pop()
        return original(conn_, automation, now, credit_ms)

    monkeypatch.setattr(s, "_recurring", locked_once)
    go(pass_and_settle(s, at(8, 1, 10)))
    assert runs_of(conn, "a") == [] and launcher.ids == []
    assert "database is locked" in caplog.text
    assert store.get_automation(conn, "a")["next_run_at"] == at(8, 1)
    go(pass_and_settle(s, at(8, 2, 10)))
    [run] = runs_of(conn, "a")
    assert (clock_label(run["scheduled_for"]), run["status"]) == ("08:02", "pending") and launcher.ids == [run["id"]]


def test_an_edit_made_during_the_pass_is_not_overwritten_by_the_advance(conn, make_scheduler, launcher, monkeypatch):
    """The schedule moves on with a compare-and-swap on the `next_run_at` the pass read: a route or an RPC that edited
    it meanwhile wins, and nothing of this evaluation is written (the next pass reads the edit)."""
    make(conn, id="a", name="A", rrule="* * * * *", next_run_at=at(8, 1))
    s = make_scheduler()
    edits = [at(9)]
    following = s._following

    def edited_meanwhile(automation, now):
        if edits:  # after the pass read the row, before it writes
            store.update_automation(conn, "a", {"next_run_at": edits.pop()}, now=now)
        return following(automation, now)

    monkeypatch.setattr(s, "_following", staticmethod(edited_meanwhile))
    go(pass_and_settle(s, at(8, 1, 10)))
    assert store.get_automation(conn, "a")["next_run_at"] == at(9)
    assert runs_of(conn, "a") == [] and launcher.ids == []
    go(pass_and_settle(s, at(9, 0, 10)))  # the edited schedule is the one that runs
    [run] = runs_of(conn, "a")
    assert clock_label(run["scheduled_for"]) == "09:00" and launcher.ids == [run["id"]]


def test_a_permanent_database_error_is_still_an_unevaluable_skip(conn, make_scheduler, monkeypatch):
    """Only `OperationalError` (a lock, a full disk) is tried again; an integrity error will not go away."""
    make(conn, id="a", name="A", next_run_at=at(8, 1))
    s = make_scheduler()

    def broken(*args):
        raise sqlite3.IntegrityError("UNIQUE constraint failed")

    monkeypatch.setattr(s, "_recurring", broken)
    go(pass_and_settle(s, at(8, 1, 10)))
    [skip] = runs_of(conn, "a")
    assert (skip["status"], skip["error_code"]) == ("skipped_unavailable", "unevaluableSchedule")


def test_a_failing_automation_does_not_stop_the_others(conn, make_scheduler, launcher, monkeypatch):
    make(conn, id="a", name="A")
    make(conn, id="b", name="B")
    s = make_scheduler()
    original = s._recurring

    def broken(conn_, automation, now, credit_ms):
        if automation["id"] == "a":
            raise RuntimeError("boom")
        original(conn_, automation, now, credit_ms)

    monkeypatch.setattr(s, "_recurring", broken)
    go(pass_and_settle(s, at(8, 1, 10)))
    assert [r["status"] for r in runs_of(conn, "a")] == ["skipped_unavailable"]
    assert [r["status"] for r in runs_of(conn, "b")] == ["pending"] and len(launcher.ids) == 1


def test_a_launch_that_raises_fails_the_run_it_never_started(conn, make_scheduler, launcher):
    make(conn)
    launcher.error = RuntimeError("lane broke")
    go(pass_and_settle(make_scheduler(), at(8, 1, 10)))
    [run] = runs_of(conn)
    assert (run["status"], run["error"]) == ("dispatch_failed", "lane broke")


def test_a_launch_that_raises_after_starting_leaves_the_run(conn, make_scheduler, launcher):
    make(conn)
    s = make_scheduler()

    class Late:
        async def launch(self, run_id: str) -> None:
            store.update_run(conn, run_id, {"status": "dispatched"}, now=at(8, 1, 12))
            raise RuntimeError("late")

    s._launcher = Late()
    go(pass_and_settle(s, at(8, 1, 10)))
    assert runs_of(conn)[0]["status"] == "dispatched"


# --- the wake gate ------------------------------------------------------------------------------------


def test_wake_gate(make_scheduler):
    s = make_scheduler()
    wall, mono = float(at(8)), 5000.0
    assert s.awake_gate(wall, mono) == (True, 0)
    for _ in range(3):  # the normal heartbeat admits
        wall, mono = wall + 20_000, mono + 20
        assert s.awake_gate(wall, mono) == (True, 0)
    # The machine slept for 10 min: the wall clock jumped, the monotonic one ran 20 s.
    wall, mono = wall + 600_000, mono + 20
    assert s.awake_gate(wall, mono) == (False, 0)
    held_since = wall
    for _ in range(5):  # 100 s later it is still held
        wall, mono = wall + 20_000, mono + 20
        assert s.awake_gate(wall, mono) == (False, 0)
    wall, mono = wall + 20_000, mono + 20  # 120 s after the wake: settled
    admitted, credit = s.awake_gate(wall, mono)
    assert admitted is True and credit == int(wall - held_since) == 120_000
    wall, mono = wall + 20_000, mono + 20  # and the credit is spent once
    assert s.awake_gate(wall, mono) == (True, 0)


def test_wake_gate_credit_is_capped_at_three_minutes(make_scheduler):
    s = make_scheduler()
    assert s.awake_gate(float(at(8)), 100.0) == (True, 0)
    assert s.awake_gate(at(9) + 0.0, 120.0)[0] is False
    # Passes held for 5 min on the wall clock only (the monotonic one jumped too: another sleep restarts the wait).
    assert s.awake_gate(at(9) + 400_000.0, 520.0) == (True, 180_000)


def test_a_short_gap_is_not_a_sleep(make_scheduler):
    s = make_scheduler()
    s.awake_gate(float(at(8)), 100.0)
    assert s.awake_gate(at(8) + 80_000.0, 160.0) == (True, 0)  # 20 s of drift
    assert s.awake_gate(at(8) + 80_000.0 + 59_000, 160.0 + 1) == (True, 0)  # under 60 s of gap


def test_the_wake_credit_keeps_a_run_inside_the_grace(conn, make_scheduler, launcher):
    """09:00 daily, grace 60: held until 10:03 after a wake at 10:01. Without the credit the run is missed."""
    make(conn, rrule="0 9 * * *", next_run_at=at(9), missed_run_grace_minutes=60)
    s = make_scheduler()
    s.awake_gate(float(at(8, 30)), 1000.0)
    assert s.awake_gate(float(at(10, 1)), 1020.0) == (False, 0)
    assert s.awake_gate(float(at(10, 2)), 1080.0) == (False, 0)
    admitted, credit = s.awake_gate(float(at(10, 3, 1)), 1141.0)
    assert admitted and credit == 121_000
    go(pass_and_settle(s, at(10, 3, 1), credit_ms=credit))
    assert [r["status"] for r in runs_of(conn)] == ["pending"] and len(launcher.ids) == 1
    # Without the credit the same pass finds the run 63 min late.
    store.delete_automation(conn, "a1")
    make(conn, rrule="0 9 * * *", next_run_at=at(9), missed_run_grace_minutes=60)
    go(pass_and_settle(make_scheduler(), at(10, 3, 1)))
    assert [r["status"] for r in runs_of(conn)] == ["skipped_missed"]


# --- the loop with a fake time -----------------------------------------------------------------------


def run_loop(s: scheduler.Scheduler, time_: FakeTime, sleeps: int):
    async def fake_sleep(seconds: float) -> None:
        await settle()
        time_.sleeps += 1
        if time_.sleeps > sleeps:
            s.stop()
            return
        if time_.before_sleep is not None:
            time_.before_sleep(time_.sleeps)
        time_.advance(seconds)

    s._sleep = fake_sleep
    go(s.run())


def test_loop_passes_once_a_minute(conn, make_scheduler, launcher, time_):
    time_.wall = float(at(8, 0, 30))
    make(conn)
    s = make_scheduler()
    run_loop(s, time_, sleeps=9)  # 3 ticks of 3 beats
    assert [clock_label(r["scheduled_for"]) for r in runs_of(conn)] == ["08:01", "08:02", "08:03"]
    assert len(launcher.ids) == 3


def test_loop_holds_the_passes_after_a_sleep(conn, make_scheduler, launcher, time_):
    """A 10 min jump of the wall clock with 20 s of monotonic time: no pass for 2 min, then one run."""
    time_.wall = float(at(8, 0, 30))
    make(conn)
    seen: dict[int, int] = {}

    def hook(count: int) -> None:
        seen[count] = len(runs_of(conn))
        if count == 4:  # the machine slept: only the wall clock moved
            time_.wall += 10 * MIN

    time_.before_sleep = hook
    run_loop(make_scheduler(), time_, sleeps=13)
    assert seen[4] == 1  # 08:01, at the first tick
    assert [seen[count] for count in range(5, 13)] == [1] * 8  # the ticks at 40, 100 and 160 s are held
    assert seen[13] == 2  # the one after 2 min of being awake: a run for the latest occurrence only
    latest = runs_of(conn)[-1]["scheduled_for"]
    assert time_.wall - 2 * MIN - 60_000 < latest <= time_.wall


# --- waits -------------------------------------------------------------------------------------------


def test_wait_by_runs_without_grace(conn, make_scheduler, launcher, ends):
    """`by` 2 days ago with the backend off: it runs, once."""
    now = at(9)
    make_wait(conn, once={"by": now - 2 * DAY}, created_at=now - 10 * DAY)
    s = make_scheduler()
    go(pass_and_settle(s, now))
    [run] = runs_of(conn, "w1")
    assert (run["trigger"], run["status"], run["scheduled_for"]) == ("scheduled", "pending", now - 2 * DAY)
    assert launcher.ids == [run["id"]] and ends.expired_calls == []
    go(pass_and_settle(s, now + MIN))  # claimed: nothing else starts
    assert len(runs_of(conn, "w1")) == 1 and len(launcher.ids) == 1
    assert store.get_automation(conn, "w1") is not None


def test_wait_not_due_yet_waits(conn, make_scheduler, launcher):
    now = at(9)
    make_wait(conn, once={"by": now + HOUR}, created_at=now - DAY)
    go(pass_and_settle(make_scheduler(), now))
    assert launcher.ids == [] and runs_of(conn, "w1") == []


def test_wait_expires_after_30_days(conn, make_scheduler, launcher, ends):
    created = at(9, day=1)
    make_wait(conn, once={}, created_at=created)
    s = make_scheduler()
    go(pass_and_settle(s, created + 30 * DAY - MIN))
    assert ends.expired_calls == [] and store.get_automation(conn, "w1") is not None
    go(pass_and_settle(s, created + 30 * DAY))
    assert [a["id"] for a in ends.expired_calls] == ["w1"]
    assert store.get_automation(conn, "w1") is None and launcher.ids == []
    go(pass_and_settle(s, created + 31 * DAY))
    assert len(ends.expired_calls) == 1


def test_run_now_does_not_claim_wait(conn, make_scheduler, launcher):
    now = at(9)
    wait = make_wait(conn, once={"by": now - HOUR}, created_at=now - DAY)
    manual, _ = store.create_run(conn, wait, trigger="manual", scheduled_for=now - 2 * HOUR, now=now - 2 * HOUR)
    store.update_run(conn, manual["id"], {"status": "completed"}, now=now - HOUR)
    go(pass_and_settle(make_scheduler(), now))
    scheduled = [r for r in runs_of(conn, "w1") if r["trigger"] == "scheduled"]
    assert [r["scheduled_for"] for r in scheduled] == [now - HOUR] and launcher.ids == [scheduled[0]["id"]]


class RefusingLauncher(FakeLauncher):
    """What the launcher of task 5 does with a run its refusal turns down: writes the skip, frees a wait's occurrence."""

    def __init__(self, conn, code: str, message: str) -> None:
        super().__init__()
        self.conn, self.code, self.message = conn, code, message
        self.refuses = True

    async def launch(self, run_id: str) -> None:
        await super().launch(run_id)
        if not self.refuses:
            return
        run_row = store.get_run(self.conn, run_id)
        automation = store.get_automation(self.conn, run_row["automation_id"])
        if automation["once"] is not None:
            store.skip_run_freeing_occurrence(
                self.conn, run_id, automation, status="skipped_unavailable", error=self.message,
                error_code=self.code, now=int(run_row["created_at"]),
            )
        else:
            store.fold_or_create_skip(
                self.conn, automation, trigger="scheduled", status="skipped_unavailable", error=self.message,
                error_code=self.code, scheduled_for=run_row["scheduled_for"], now=int(run_row["created_at"]),
            )


def test_a_refused_wait_launches_once_then_folds_and_stays_unclaimed(conn, make_scheduler, ends, db_path, time_):
    """The first refusal makes the run and goes to the launcher (which tells the owner); the repeats fold."""
    now = at(9)
    by = now - HOUR
    make_wait(conn, once={"by": by}, created_at=now - DAY)
    refusing = RefusingLauncher(conn, "botPaused", "bot paused")
    paused = [("botPaused", "bot paused")]
    s = scheduler.Scheduler(
        db_path, launcher=refusing, wait_ends=ends, clock=lambda: time_.wall, monotonic=lambda: time_.mono,
        refusal=lambda automation: paused[0] if paused else None,
    )
    for tick in range(4):
        go(pass_and_settle(s, now + tick * MIN))
    [skip] = runs_of(conn, "w1")
    assert (skip["status"], skip["error"], skip["error_code"]) == ("skipped_unavailable", "bot paused", "botPaused")
    assert (skip["occurrence_count"], skip["scheduled_for"]) == (1, None)
    assert skip["last_occurrence_at"] == now + 3 * MIN  # the last tick that looked
    assert len(refusing.ids) == 1  # only the first refusal reached the launcher
    assert store.get_automation(conn, "w1") is not None
    # The bot is back: the next tick makes the run of the deadline, for `by`.
    paused.clear()
    refusing.refuses = False
    go(pass_and_settle(s, now + 4 * MIN))
    deadline = next(r for r in runs_of(conn, "w1") if r["scheduled_for"] == by)
    assert (deadline["trigger"], deadline["scheduled_for"]) == ("scheduled", by)
    assert deadline["status"] == "pending" and refusing.ids[-1] == deadline["id"] and len(refusing.ids) == 2


def test_a_wait_refusal_that_passes_runs_at_the_deadline(conn, make_scheduler, launcher):
    now = at(9)
    by = now - HOUR
    make_wait(conn, once={"by": by}, created_at=now - DAY)
    s = make_scheduler(refusal=lambda automation: None)
    go(pass_and_settle(s, now))
    [run] = runs_of(conn, "w1")
    assert run["scheduled_for"] == by and launcher.ids == [run["id"]]


def test_a_refused_recurring_run_launches_once_then_folds_and_still_advances(conn, db_path, ends, time_):
    make(conn)
    refusing = RefusingLauncher(conn, "botGone", "bot gone")
    s = scheduler.Scheduler(
        db_path, launcher=refusing, wait_ends=ends, clock=lambda: time_.wall, monotonic=lambda: time_.mono,
        refusal=lambda automation: ("botGone", "bot gone"),
    )
    for minute in (1, 2, 3):
        go(pass_and_settle(s, at(8, minute, 10)))
    [skip] = runs_of(conn)
    assert (skip["status"], skip["error"], skip["occurrence_count"]) == ("skipped_unavailable", "bot gone", 3)
    assert len(refusing.ids) == 1  # the first went to the launcher; the other two folded
    assert store.get_automation(conn, "a1")["next_run_at"] == at(8, 4)


def test_paused_wait_never_fires(conn, make_scheduler, launcher, ends):
    now = at(9)
    make_wait(conn, id="by", name="A", once={"by": now - HOUR}, created_at=now - DAY, enabled=False)
    make_wait(conn, id="open", name="B", once={}, created_at=now - 40 * DAY, enabled=False)
    go(pass_and_settle(make_scheduler(), now))
    assert launcher.ids == [] and ends.expired_calls == []
    assert store.get_automation(conn, "by") is not None and store.get_automation(conn, "open") is not None
    assert store.runs_page(conn)[0] == []


def test_a_wait_goes_after_its_run_ended(conn, make_scheduler, launcher, ends):
    now = at(9)
    wait = make_wait(conn, once={"by": now - HOUR}, created_at=now - DAY)
    s = make_scheduler()
    go(pass_and_settle(s, now))
    [run] = runs_of(conn, "w1")
    store.update_run(conn, run["id"], {"status": "dispatched"}, now=now)
    go(pass_and_settle(s, now + MIN))
    assert ends.finished_calls == [] and store.get_automation(conn, "w1") is not None
    store.update_run(conn, run["id"], {"status": "completed"}, now=now + MIN)
    go(pass_and_settle(s, now + 2 * MIN))
    [(automation, ended)] = ends.finished_calls
    assert automation["id"] == wait["id"] and ended["id"] == run["id"] and ended["status"] == "completed"
    assert store.get_automation(conn, "w1") is None
    assert store.runs_page(conn, automation_id="w1")[0] == []  # its history goes with it
    go(pass_and_settle(s, now + 3 * MIN))
    assert len(ends.finished_calls) == 1


def test_a_failed_wait_end_is_tried_again(conn, make_scheduler, ends):
    now = at(9)
    make_wait(conn, once={}, created_at=now - 31 * DAY)

    def broken(automation):
        raise RuntimeError("no chat")

    ends.expired = broken  # type: ignore[method-assign]
    go(pass_and_settle(make_scheduler(), now))
    assert store.get_automation(conn, "w1") is not None  # not deleted: the card was never posted
    assert [r["status"] for r in runs_of(conn, "w1")] == ["skipped_unavailable"]


# --- the start-up ------------------------------------------------------------------------------------


def pending_run(conn, scheduled_for: int, automation_id: str = "a1", trigger: str = "scheduled") -> dict:
    automation = store.get_automation(conn, automation_id)
    run, _ = store.create_run(conn, automation, trigger=trigger, scheduled_for=scheduled_for, now=scheduled_for)
    return run


def test_startup_relaunches_a_pending_run_within_the_grace(conn, make_scheduler, launcher):
    make(conn, rrule="0 * * * *", next_run_at=at(9), missed_run_grace_minutes=60)
    run = pending_run(conn, at(8))
    s = make_scheduler()
    go(s.start())
    go(settle())
    assert launcher.ids == [run["id"]] and store.get_run(conn, run["id"])["status"] == "pending"
    go(s.start())  # once only
    assert launcher.ids == [run["id"]]


def test_startup_strands_a_pending_run_past_the_grace(conn, make_scheduler, launcher):
    make(conn, rrule="0 * * * *", next_run_at=at(9), missed_run_grace_minutes=10)
    run = pending_run(conn, at(7))  # 08:00 is the clock: 60 min late, grace 10 + 2
    go(make_scheduler().start())
    failed = store.get_run(conn, run["id"])
    assert (failed["status"], failed["error"]) == ("dispatch_failed", texts.STRANDED_BEFORE_LAUNCH)
    assert launcher.ids == []


def test_startup_catch_up(conn, make_scheduler, launcher, time_):
    """Within the grace it is relaunched; a newer due occurrence strands the old one, which the pass then runs."""
    make(conn, rrule="*/10 * * * *", next_run_at=at(8, 10), missed_run_grace_minutes=720)
    old = pending_run(conn, at(7, 50))
    time_.wall = float(at(8, 12))  # the occurrence 08:10 is due: newer than the held 07:50
    s = make_scheduler()
    go(s.start())
    stranded = store.get_run(conn, old["id"])
    assert (stranded["status"], stranded["error"]) == ("dispatch_failed", texts.STRANDED_BEFORE_LAUNCH)
    assert launcher.ids == []
    go(pass_and_settle(s, at(8, 12)))
    rows = runs_of(conn)
    assert [(clock_label(r["scheduled_for"]), r["status"]) for r in rows] == [("07:50", "dispatch_failed"), ("08:10", "pending")]
    assert launcher.ids == [rows[1]["id"]]


def test_startup_leaves_the_same_due_occurrence_to_the_pass(conn, make_scheduler, launcher, time_):
    make(conn, rrule="*/10 * * * *", next_run_at=at(8, 10))
    held = pending_run(conn, at(8, 10))  # the write made it, the advance did not
    time_.wall = float(at(8, 11))
    s = make_scheduler()
    go(s.start())
    go(settle())
    assert launcher.ids == []  # not launched twice: the pass reuses the row
    go(pass_and_settle(s, at(8, 11)))
    assert launcher.ids == [held["id"]] and len(runs_of(conn)) == 1
    assert store.get_automation(conn, "a1")["next_run_at"] == at(8, 20)


def test_startup_fails_every_other_pending_row(conn, make_scheduler, launcher):
    make(conn, id="a1", name="A", rrule="0 * * * *", next_run_at=at(9))
    make(conn, id="off", name="B", rrule="0 * * * *", next_run_at=at(9), enabled=False)
    older = pending_run(conn, at(6))
    newest = pending_run(conn, at(7))
    manual = pending_run(conn, at(7, 30), trigger="manual")
    disabled = pending_run(conn, at(7), automation_id="off")
    wait = make_wait(conn, once={"by": at(7)}, created_at=CREATED)
    waiting = pending_run(conn, at(7), automation_id=wait["id"])
    dispatching = pending_run(conn, at(7, 40), trigger="manual")
    store.update_run(conn, dispatching["id"], {"status": "dispatching"}, now=at(7, 41))  # the Recovery's, not ours
    waiting_manual = pending_run(conn, at(7, 10), automation_id=wait["id"], trigger="manual")
    go(make_scheduler().start())
    go(settle())
    status = {name: store.get_run(conn, row["id"])["status"] for name, row in [
        ("older", older), ("newest", newest), ("manual", manual), ("disabled", disabled), ("wait", waiting),
        ("wait_manual", waiting_manual), ("dispatching", dispatching),
    ]}
    assert status == {
        "older": "dispatch_failed", "newest": "pending", "manual": "dispatch_failed",
        "disabled": "dispatch_failed", "wait": "pending", "wait_manual": "dispatch_failed",
        "dispatching": "dispatching",
    }
    # The newest of the recurring one and the deadline run of the wait are relaunched, however late.
    assert sorted(launcher.ids) == sorted([newest["id"], waiting["id"]])


def test_startup_relaunches_the_deadline_run_of_a_wait(conn, make_scheduler, launcher):
    wait = make_wait(conn, once={"by": at(8) - 3 * DAY}, created_at=CREATED)
    run = pending_run(conn, at(8) - 3 * DAY, automation_id=wait["id"])
    go(make_scheduler().start())
    go(settle())
    assert launcher.ids == [run["id"]] and store.get_run(conn, run["id"])["status"] == "pending"


def test_startup_ignores_the_queued_skips_when_choosing_the_row(conn, make_scheduler, launcher):
    make(conn, rrule="*/10 * * * *", next_run_at=at(9))
    held = pending_run(conn, at(7, 50))
    skip, _ = store.create_run(conn, store.get_automation(conn, "a1"), trigger="scheduled", scheduled_for=at(8), now=at(8))
    store.update_run(
        conn, skip["id"],
        {"status": "skipped_unavailable", "error": texts.EARLIER_RUN_QUEUED, "error_code": "earlierRunQueued"}, now=at(8),
    )
    go(make_scheduler().start())
    go(settle())
    assert launcher.ids == [held["id"]]


def test_startup_calls_the_recovery_before_the_catch_up(conn, make_scheduler, launcher):
    make(conn, rrule="0 * * * *", next_run_at=at(9))
    run = pending_run(conn, at(8))
    seen = []

    async def recovery() -> None:
        seen.append(launcher.ids[:])
        seen.append(store.get_run(conn, run["id"])["status"])

    go(make_scheduler(recovery=recovery).start())
    go(settle())
    assert seen == [[], "pending"] and launcher.ids == [run["id"]]


def test_startup_leaves_alone_a_run_this_process_is_launching(conn, db_path, time_):
    """A Run now clicked while the recovery waits for its deliveries is not a run the last process left."""
    make(conn, rrule="0 * * * *", next_run_at=at(9))
    old = pending_run(conn, at(7, 30), trigger="manual")  # the last process's: stranded

    async def scenario() -> tuple[dict, list[str]]:
        release = asyncio.Event()
        launched: list[str] = []

        class Blocking:
            async def launch(self, run_id: str) -> None:
                launched.append(run_id)
                await release.wait()

        s = scheduler.Scheduler(
            db_path, launcher=Blocking(), wait_ends=FakeWaitEnds(), clock=lambda: time_.wall,
            monotonic=lambda: time_.mono, recovery=lambda: clicked(s),
        )
        made: list[dict] = []

        async def clicked(s) -> None:
            run, _ = store.create_run(
                conn, store.get_automation(conn, "a1"), trigger="manual", scheduled_for=None, now=at(8),
            )
            made.append(run)
            s.launch_detached(run["id"])
            await settle()  # the recovery goes on waiting; the launch is in flight

        await s.start()
        release.set()
        await settle()
        return made[0], launched

    clicked_run, launched = go(scenario())
    assert store.get_run(conn, clicked_run["id"])["status"] == "pending" and launched == [clicked_run["id"]]
    assert store.get_run(conn, old["id"])["error"] == texts.STRANDED_BEFORE_LAUNCH


def test_a_recovery_that_fails_does_not_stop_the_catch_up(conn, make_scheduler, launcher):
    make(conn, rrule="0 * * * *", next_run_at=at(9))
    run = pending_run(conn, at(8))

    async def recovery() -> None:
        raise RuntimeError("agentd is gone")

    go(make_scheduler(recovery=recovery).start())
    go(settle())
    assert launcher.ids == [run["id"]]


def test_the_loop_starts_up_first(conn, make_scheduler, launcher, time_):
    make(conn, rrule="0 * * * *", next_run_at=at(9))
    run = pending_run(conn, at(8))
    run_loop(make_scheduler(), time_, sleeps=0)
    assert launcher.ids == [run["id"]]


def test_a_pass_leaves_no_transaction_open(conn, db_path, make_scheduler):
    make(conn)
    go(pass_and_settle(make_scheduler(), at(8, 1, 10)))
    other = sqlite3.connect(db_path, timeout=0, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")  # would fail with "database is locked" if a pass left its write open
    other.execute("ROLLBACK")
    other.close()


# --- zones, absolute instants, edges -------------------------------------------------------------------


def utc_ms(year, month, day, hour, minute=0, second=0) -> int:
    return int(datetime(year, month, day, hour, minute, second, tzinfo=UTC).timestamp() * 1000)


def test_a_daily_run_stays_at_nine_local_across_the_clock_change(conn, make_scheduler, launcher):
    """New York changes to summer time on 2026-03-08: 09:00 local is 14:00Z before and 13:00Z after."""
    dtstart = utc_ms(2026, 1, 5, 0)
    before_change = utc_ms(2026, 3, 7, 14)  # 09:00 EST
    make(
        conn, rrule="0 9 * * *", timezone="America/New_York", dtstart=dtstart, next_run_at=before_change,
        created_at=dtstart,
    )
    s = make_scheduler()
    go(pass_and_settle(s, before_change + 30_000))
    assert runs_of(conn)[-1]["scheduled_for"] == before_change
    assert store.get_automation(conn, "a1")["next_run_at"] == utc_ms(2026, 3, 8, 13)  # 09:00 EDT
    go(pass_and_settle(s, utc_ms(2026, 3, 8, 12, 59)))  # one minute early: nothing
    assert len(runs_of(conn)) == 1
    go(pass_and_settle(s, utc_ms(2026, 3, 8, 13, 0, 30)))
    assert [r["scheduled_for"] for r in runs_of(conn)] == [before_change, utc_ms(2026, 3, 8, 13)]
    assert store.get_automation(conn, "a1")["next_run_at"] == utc_ms(2026, 3, 9, 13)
    assert len(launcher.ids) == 2


def test_a_wait_deadline_is_an_absolute_instant(conn, make_scheduler, launcher):
    by = int(datetime.fromisoformat("2026-11-06T17:00:00-05:00").timestamp() * 1000)
    assert by == utc_ms(2026, 11, 6, 22)
    make_wait(conn, once={"by": by}, created_at=by - DAY)
    s = make_scheduler()
    go(pass_and_settle(s, by - 1))
    assert runs_of(conn, "w1") == []
    go(pass_and_settle(s, by))
    [run] = runs_of(conn, "w1")
    assert run["scheduled_for"] == by and launcher.ids == [run["id"]]


def test_no_next_occurrence_with_next_run_at_unset_is_an_unevaluable_skip(conn, make_scheduler, launcher):
    make(conn, rrule="0 9 30 2 *", next_run_at=None)
    go(pass_and_settle(make_scheduler(), at(8, 1)))
    [skip] = runs_of(conn)
    assert (skip["status"], skip["error"]) == ("skipped_unavailable", texts.UNEVALUABLE_SCHEDULE)
    assert store.get_automation(conn, "a1")["next_run_at"] is None and launcher.ids == []


def test_next_run_at_unset_is_computed_without_running(conn, make_scheduler, launcher):
    make(conn, next_run_at=None)
    go(pass_and_settle(make_scheduler(), at(8, 0, 30)))
    assert store.get_automation(conn, "a1")["next_run_at"] == at(8, 1) and runs_of(conn) == []


def test_no_occurrence_yet_only_advances(conn, make_scheduler, launcher):
    """Due by `next_run_at` but nothing at or before now (the start is in the future): advance, no skip."""
    make(conn, dtstart=at(9), next_run_at=at(8, 1))
    go(pass_and_settle(make_scheduler(), at(8, 5)))
    assert runs_of(conn) == [] and launcher.ids == []
    assert store.get_automation(conn, "a1")["next_run_at"] == at(9)


def test_a_wait_unevaluable_skip_leaves_its_deadline_free(conn, make_scheduler, launcher, ends):
    now = at(9)
    by = now - HOUR
    make_wait(conn, once={"by": by}, created_at=now - DAY)
    s = make_scheduler(refusal=lambda automation: (_ for _ in ()).throw(RuntimeError("boom")))
    go(pass_and_settle(s, now))
    [skip] = runs_of(conn, "w1")
    assert (skip["status"], skip["scheduled_for"]) == ("skipped_unavailable", None)
    s2 = make_scheduler()
    go(pass_and_settle(s2, now + MIN))
    assert [r["scheduled_for"] for r in runs_of(conn, "w1") if r["status"] == "pending"] == [by]


def test_aclose_stops_and_waits_for_the_tasks(conn, make_scheduler, launcher):
    make(conn)
    s = make_scheduler()

    async def scenario():
        gate = asyncio.Event()

        async def hang(run_id: str) -> None:
            await gate.wait()

        s._launcher.launch = hang  # type: ignore[method-assign]
        await s.pass_once(at(8, 1, 10))
        await settle()
        assert s._tasks
        await s.aclose()
        assert not s._tasks and s._stopped

    go(scenario())
