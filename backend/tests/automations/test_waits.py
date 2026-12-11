import pytest

from claudio_maestro.automations import texts, waits

T0 = 1_800_000_000_000
DAY = 24 * 60 * 60 * 1000


def run(status="pending", trigger="scheduled") -> dict:
    return {"status": status, "trigger": trigger}


def test_limits():
    assert waits.WAIT_EXPIRY_MS == 30 * DAY
    assert waits.WAIT_MAX_DEADLINE_MS == 360 * DAY


def test_due_at_is_the_deadline_or_thirty_days_after_creation():
    assert waits.due_at({"once": {"by": T0 + 5}, "created_at": T0}) == T0 + 5
    assert waits.due_at({"once": {}, "created_at": T0}) == T0 + 30 * DAY
    assert waits.due_at({"once": None, "created_at": T0}) is None


def test_claimed_ignores_run_now_and_skips():
    assert waits.claimed([]) is False
    assert waits.claimed([run("completed", "manual")]) is False
    for skipped in ("skipped_precheck", "skipped_missed", "skipped_unavailable", "skipped_needs_interactive_auth"):
        assert waits.claimed([run(skipped)]) is False
    for status in ("pending", "dispatching", "dispatched", "completed", "dispatch_failed"):
        assert waits.claimed([run(status)]) is True
    assert waits.claimed([run("pending", "event")]) is True


def test_run_finished_needs_a_claimed_run_and_all_of_them_final():
    assert waits.run_finished([]) is False
    assert waits.run_finished([run("completed", "manual")]) is False
    assert waits.run_finished([run("skipped_missed")]) is False
    assert waits.run_finished([run("pending")]) is False
    assert waits.run_finished([run("dispatched")]) is False
    assert waits.run_finished([run("completed")]) is True
    assert waits.run_finished([run("dispatch_failed")]) is True
    assert waits.run_finished([run("completed"), run("dispatching", "event")]) is False
    assert waits.run_finished([run("completed"), run("skipped_unavailable"), run("dispatching", "manual")]) is True


def test_check_once_accepts_no_deadline_and_a_deadline_in_range():
    waits.check_once(None, created_at=T0)
    waits.check_once({}, created_at=T0)
    waits.check_once({"by": T0 + 1}, created_at=T0)
    waits.check_once({"by": T0 + 360 * DAY}, created_at=T0)


@pytest.mark.parametrize("by", [T0, T0 - 1, "soon", True, float("nan")])
def test_check_once_refuses_a_deadline_not_after_the_creation(by):
    with pytest.raises(waits.OnceError) as raised:
        waits.check_once({"by": by}, created_at=T0)
    assert str(raised.value) == texts.ONCE_BY_AFTER_MADE


def test_check_once_refuses_a_deadline_past_360_days():
    with pytest.raises(waits.OnceError) as raised:
        waits.check_once({"by": T0 + 361 * DAY}, created_at=T0)
    assert str(raised.value) == texts.ONCE_BY_WITHIN_YEAR
    with pytest.raises(waits.OnceError):
        waits.check_once({"by": T0 + 360 * DAY + 1}, created_at=T0)
