"""The failures of the background runs in a row: the streak, who is told and when the routine turns off."""

from claudio_maestro.bots import background_runs


def run(failed: bool, *, ended: bool = True) -> dict:
    return {"ended_at": 1 if ended else None, "error": "falhou" if failed else None}


def test_the_streak_counts_failures_from_the_newest_to_the_last_success():
    assert background_runs.failure_streak([]) == 0
    assert background_runs.failure_streak([run(False), run(True)]) == 0
    assert background_runs.failure_streak([run(True), run(True), run(False), run(True)]) == 2
    assert background_runs.failure_streak([run(True)] * 4) == 4


def test_a_run_still_going_is_neither_a_failure_nor_a_success():
    assert background_runs.failure_streak([run(False, ended=False), run(True), run(True)]) == 2
    assert background_runs.failure_streak([run(True), run(False, ended=False), run(True)]) == 2
    assert background_runs.failure_streak([run(False, ended=False)]) == 0


def test_the_owner_is_told_of_the_first_and_of_the_tenth_only():
    assert background_runs.TURN_OFF_AFTER == 10
    told = [streak for streak in range(0, 14) if background_runs.should_alert(streak)]
    assert told == [1, 10]


def test_a_failure_that_told_is_found_in_the_streak_only():
    told = {"ended_at": 1, "error": "x", "alerted": True}
    assert background_runs.streak_alerted([run(True), told, run(True)])
    assert not background_runs.streak_alerted([run(True), run(True)])
    assert not background_runs.streak_alerted([run(True), run(False), told])
    assert not background_runs.streak_alerted([])
