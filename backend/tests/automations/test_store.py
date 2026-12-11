import sqlite3

import pytest

from claudio_maestro import db
from claudio_maestro.automations import store, texts

T0 = 1_800_000_000_000


def make(conn, **extra) -> dict:
    row = {
        "id": "a1", "name": "Daily sweep", "prompt": "Sweep", "timezone": "UTC", "rrule": "daily",
        "dtstart": T0, "created_at": T0, "updated_at": T0,
    }
    row.update(extra)
    return store.insert_automation(conn, row, now=T0)


def run(conn, automation: dict, scheduled_for: int, *, trigger="scheduled", now=None) -> tuple[dict, bool]:
    return store.create_run(
        conn, automation, trigger=trigger, scheduled_for=scheduled_for,
        now=T0 + scheduled_for if now is None else now,
    )


def finish(conn, run_row: dict, status: str = "completed") -> dict:
    return store.update_run(conn, run_row["id"], {"status": status}, now=T0 + 99)


def count(conn, automation_id: str = "a1") -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM automation_runs WHERE automation_id = ?", (automation_id,)
    ).fetchone()[0]


# --- The automation rows --------------------------------------------------------------------------


def test_insert_get_update_list(conn):
    created = make(
        conn, precheck={"command": "true", "timeoutSeconds": 60}, enabled=True,
        bot_id="b1", bot_target={"runsIn": "new", "resultsTo": "chat"},
        on_rules=[{"id": "e1"}], once={"by": T0 + 1}, reuse_session=False,
    )
    assert created["precheck"] == {"command": "true", "timeoutSeconds": 60}
    assert created["bot_target"] == {"runsIn": "new", "resultsTo": "chat"}
    assert created["on_rules"] == [{"id": "e1"}] and created["once"] == {"by": T0 + 1}
    assert created["enabled"] is True and created["reuse_session"] is False
    assert created["timezone_explicit"] is False
    assert created["missed_run_grace_minutes"] == 720
    assert created["last_run_at"] is None and created["next_run_at"] is None
    assert store.get_automation(conn, "a1") == created
    assert store.get_automation(conn, "nope") is None

    changed = store.update_automation(
        conn, "a1", {"name": "Renamed", "precheck": None, "enabled": False, "next_run_at": T0 + 5,
                     "updated_at": T0 + 7}, now=T0 + 8,
    )
    assert changed["name"] == "Renamed" and changed["precheck"] is None
    assert changed["enabled"] is False and changed["next_run_at"] == T0 + 5
    assert changed["updated_at"] == T0 + 7 and changed["bot_id"] == "b1"
    assert store.update_automation(conn, "a1", {"prompt": "x"}, now=T0 + 9)["updated_at"] == T0 + 9

    make(conn, id="a2", name="alpha")
    make(conn, id="a3", name="Zulu")
    make(conn, id="a4", name="Beta")
    assert [a["name"] for a in store.list_automations(conn)] == ["alpha", "Beta", "Renamed", "Zulu"]


def test_automation_writes_refuse_unknown_columns_and_missing_rows(conn):
    make(conn)
    with pytest.raises(ValueError):
        store.update_automation(conn, "a1", {"name = 'x', prompt": "y"}, now=T0)
    with pytest.raises(ValueError):
        make(conn, id="a2", bogus=1)
    with pytest.raises(store.AutomationNotFound):
        store.update_automation(conn, "missing", {"name": "x"}, now=T0)


def test_creation_key_is_unique(conn):
    make(conn, creation_key="k")
    with pytest.raises(sqlite3.IntegrityError):
        make(conn, id="a2", creation_key="k")


def test_writes_join_a_caller_transaction_and_roll_back_with_it(conn):
    with pytest.raises(RuntimeError):
        with db.transaction(conn):
            automation = make(conn)
            run(conn, automation, 1)
            raise RuntimeError
    assert store.get_automation(conn, "a1") is None and count(conn) == 0


# --- Creating runs --------------------------------------------------------------------------------


def test_create_run_dedupes_scheduled_for(conn):
    automation = make(conn)
    first, created = run(conn, automation, 10)
    assert created is True and first["status"] == "pending" and first["trigger"] == "scheduled"
    assert first["run_number"] == 1 and first["title"] == "Daily sweep run 1"
    assert first["occurrence_count"] == 1 and first["scheduled_for"] == 10
    second, created = run(conn, automation, 10, now=T0 + 500)
    assert created is False and second == first and count(conn) == 1
    third, created = run(conn, automation, 11)
    assert created is True and third["run_number"] == 2

    manual_one, created_one = run(conn, automation, 10, trigger="manual")
    manual_two, created_two = run(conn, automation, 10, trigger="manual")
    assert created_one and created_two and manual_one["id"] != manual_two["id"]
    assert count(conn) == 4


def test_create_run_stores_the_event_and_touches_the_automation(conn):
    automation = make(conn)
    event = {"source": "github", "event": "ci_failed", "key": "k1"}
    created, _ = store.create_run(
        conn, automation, trigger="event", scheduled_for=T0 + 3, event=event, now=T0 + 40,
    )
    assert created["trigger"] == "event" and created["event"] == event
    touched = store.get_automation(conn, "a1")
    assert touched["last_run_at"] == T0 + 40 and touched["updated_at"] == T0 + 40


def test_run_numbers_survive_pruning(conn):
    automation = make(conn)
    for index in range(105):
        created, _ = run(conn, automation, index)
        finish(conn, created)
    # The history is trimmed when a run is created, so the last one, finished after, is still there.
    assert count(conn) == 101
    numbers = [row["run_number"] for row in conn.execute("SELECT run_number FROM automation_runs")]
    assert min(numbers) == 5 and max(numbers) == 105
    after, _ = run(conn, automation, 105)
    assert after["run_number"] == 106 and after["title"] == "Daily sweep run 106"
    finals = [row["run_number"] for row in conn.execute(
        "SELECT run_number FROM automation_runs WHERE status = 'completed'")]
    assert len(finals) == 100 and min(finals) == 6


def test_pending_runs_are_never_pruned(conn):
    automation = make(conn)
    for index in range(100):
        created, _ = run(conn, automation, index)
        finish(conn, created)
    pending = [run(conn, automation, 1000 + index)[0] for index in range(3)]
    assert count(conn) == 103
    rows = {row["id"] for row in conn.execute("SELECT id FROM automation_runs WHERE status = 'pending'")}
    assert rows == {row["id"] for row in pending}
    # One more final run pushes the oldest final out at the next creation, never a pending one.
    extra, _ = run(conn, automation, 2000)
    finish(conn, extra)
    run(conn, automation, 2001)
    assert conn.execute("SELECT COUNT(*) FROM automation_runs WHERE status = 'completed'").fetchone()[0] == 100
    assert conn.execute("SELECT COUNT(*) FROM automation_runs WHERE status = 'pending'").fetchone()[0] == 4


def test_finishing_an_old_run_is_not_pruned_and_returns_the_new_status(conn):
    automation = make(conn)
    old, _ = run(conn, automation, 0, now=T0)
    store.update_run(conn, old["id"], {"status": "dispatched"}, now=T0)
    for index in range(1, 101):
        created, _ = run(conn, automation, index, now=T0 + index)
        finish(conn, created)
    assert store.get_run(conn, old["id"])["status"] == "dispatched"
    done = store.update_run(conn, old["id"], {"status": "completed", "output_snapshot": "ok"}, now=T0 + 500)
    assert done["status"] == "completed" and done["output_snapshot"] == "ok"
    assert store.get_run(conn, old["id"]) == done
    assert count(conn) == 101


def test_pruning_is_per_automation(conn):
    first, second = make(conn), make(conn, id="a2", name="Other")
    for index in range(100):
        created, _ = run(conn, first, index)
        finish(conn, created)
    created, _ = run(conn, second, 0)
    finish(conn, created)
    assert count(conn, "a1") == 100 and count(conn, "a2") == 1


# --- Folding repeated skips -----------------------------------------------------------------------


def skip(conn, automation, scheduled_for, *, error="no bot", status="skipped_missed", trigger="scheduled"):
    return store.fold_or_create_skip(
        conn, automation, trigger=trigger, status=status, error=error, error_code="botMissing",
        scheduled_for=scheduled_for, now=T0 + scheduled_for,
    )


def test_fold_same_error_only(conn):
    automation = make(conn)
    first = skip(conn, automation, 10)
    assert first["status"] == "skipped_missed" and first["error"] == "no bot"
    assert first["error_code"] == "botMissing" and first["occurrence_count"] == 1
    second = skip(conn, automation, 20)
    assert second["id"] == first["id"] and second["occurrence_count"] == 2
    assert second["last_occurrence_at"] == 20 and second["scheduled_for"] == 10  # never moved
    assert count(conn) == 1
    third = skip(conn, automation, 15)  # late: counted, never moves the latest occurrence back
    assert third["occurrence_count"] == 3 and third["last_occurrence_at"] == 20

    other = skip(conn, automation, 30, error="no bot!")
    assert other["id"] != first["id"] and other["occurrence_count"] == 1
    assert count(conn) == 2
    # either skip status folds into the other when the error is the same; another trigger never does
    unavailable = skip(conn, automation, 40, error="no bot!", status="skipped_unavailable")
    assert unavailable["id"] == other["id"] and unavailable["occurrence_count"] == 2
    manual = skip(conn, automation, 41, error="no bot!", status="skipped_unavailable", trigger="manual")
    assert manual["id"] != other["id"] and manual["trigger"] == "manual"
    assert count(conn) == 3
    event = skip(conn, automation, 42, error="no bot!", status="skipped_unavailable", trigger="event")
    assert event["trigger"] == "event" and event["id"] not in {other["id"], manual["id"]}
    assert count(conn) == 4


def test_manual_skips_never_fold(conn):
    automation = make(conn)
    first = skip(conn, automation, 10, trigger="manual")
    second = skip(conn, automation, 20, trigger="manual")
    assert first["id"] != second["id"] and first["occurrence_count"] == second["occurrence_count"] == 1
    assert count(conn) == 2


def test_event_skips_fold_into_an_event_row(conn):
    automation = make(conn)
    first = skip(conn, automation, 10, trigger="event")
    second = skip(conn, automation, 20, trigger="event")
    assert second["id"] == first["id"] and second["occurrence_count"] == 2


def test_skip_is_written_onto_a_pending_row_of_the_occurrence(conn):
    automation = make(conn)
    pending, _ = run(conn, automation, 10)
    marked = skip(conn, automation, 10, error="late", status="skipped_missed")
    assert marked["id"] == pending["id"] and marked["status"] == "skipped_missed"
    assert marked["error"] == "late" and marked["error_code"] == "botMissing"
    assert count(conn) == 1
    assert store.get_automation(conn, "a1")["last_run_at"] == T0 + 10


def test_skip_never_reopens_a_final_row_of_the_occurrence(conn):
    automation = make(conn)
    created, _ = run(conn, automation, 10)
    done = finish(conn, created)
    again = skip(conn, automation, 10, error="late", status="skipped_missed")
    assert again["id"] == done["id"] and again["status"] == "completed" and again["error"] is None


def test_fold_is_broken_by_a_run_in_between(conn):
    automation = make(conn)
    first = skip(conn, automation, 10)
    between, _ = run(conn, automation, 15)
    finish(conn, between)
    again = skip(conn, automation, 20)
    assert again["id"] != first["id"] and again["occurrence_count"] == 1
    assert count(conn) == 3


def test_fold_ignores_a_repeat_of_the_same_occurrence(conn):
    automation = make(conn)
    first = skip(conn, automation, 10)
    again = skip(conn, automation, 10)
    assert again["id"] == first["id"] and again["occurrence_count"] == 1


def test_fold_touches_the_automation(conn):
    automation = make(conn)
    skip(conn, automation, 10)
    skip(conn, automation, 20)
    touched = store.get_automation(conn, "a1")
    assert touched["last_run_at"] == T0 + 20 and touched["updated_at"] == T0 + 20


# --- Updating runs --------------------------------------------------------------------------------


def test_update_run_writes_fields(conn):
    automation = make(conn)
    created, _ = run(conn, automation, 1)
    updated = store.update_run(
        conn, created["id"],
        {"status": "dispatched", "session_id": "s1", "message_id": "m1", "started_at": 5,
         "dispatched_at": 6, "precheck_result": {"outcome": "ok"}, "sent_again": True}, now=T0 + 50,
    )
    assert updated["status"] == "dispatched" and updated["session_id"] == "s1"
    assert updated["precheck_result"] == {"outcome": "ok"} and updated["sent_again"] is True
    assert updated["started_at"] == 5 and updated["dispatched_at"] == 6
    assert store.get_automation(conn, "a1")["last_run_at"] == T0 + 50
    with pytest.raises(ValueError):
        store.update_run(conn, created["id"], {"status": "nope"}, now=T0)
    with pytest.raises(ValueError):
        store.update_run(conn, created["id"], {"automation_id": "x"}, now=T0)
    with pytest.raises(store.RunNotFound):
        store.update_run(conn, "missing", {"status": "completed"}, now=T0)


def test_error_code_follows_the_error(conn):
    automation = make(conn)
    created, _ = run(conn, automation, 1)
    failed = store.update_run(
        conn, created["id"],
        {"status": "dispatch_failed", "error": "boom", "error_code": "x", "error_params": {"a": 1}},
        now=T0,
    )
    assert failed["error_code"] == "x" and failed["error_params"] == {"a": 1}
    same = store.update_run(conn, created["id"], {"error": "boom", "output_snapshot": "text"}, now=T0)
    assert same["error_code"] == "x" and same["error_params"] == {"a": 1}
    assert same["output_snapshot"] == "text"
    different = store.update_run(conn, created["id"], {"error": "other"}, now=T0)
    assert different["error"] == "other" and different["error_code"] is None
    assert different["error_params"] is None


def test_final_run_never_reopens(conn):
    automation = make(conn)
    created, _ = run(conn, automation, 1)
    done = finish(conn, created)
    for status in ("pending", "dispatching", "dispatched"):
        kept = store.update_run(conn, created["id"], {"status": status, "session_id": "late"}, now=T0)
        assert kept["status"] == "completed" and kept["session_id"] is None
    assert done["status"] == "completed"
    # a write that keeps the status final goes through
    again = store.update_run(conn, created["id"], {"output_snapshot": "late text"}, now=T0)
    assert again["status"] == "completed" and again["output_snapshot"] == "late text"


def test_cancelled_keeps_error(conn):
    automation = make(conn)
    created, _ = run(conn, automation, 1)
    store.update_run(conn, created["id"], {"status": "dispatched"}, now=T0)
    cancelled = store.update_run(
        conn, created["id"],
        {"status": "dispatch_failed", "error": texts.RUN_CANCELLED, "error_code": "runCancelled"},
        now=T0,
    )
    assert cancelled["error"] == texts.RUN_CANCELLED
    # a late completion changes nothing ...
    late = store.update_run(conn, created["id"], {"status": "completed", "output_snapshot": "done"}, now=T0)
    assert late["status"] == "dispatch_failed" and late["output_snapshot"] is None
    # ... and a late failure keeps the cancel's error and code
    failure = store.update_run(
        conn, created["id"], {"status": "dispatch_failed", "error": "agent died", "error_code": "other"},
        now=T0,
    )
    assert failure["error"] == texts.RUN_CANCELLED and failure["error_code"] == "runCancelled"


# --- Listing --------------------------------------------------------------------------------------


def test_runs_page_cursor(conn):
    first, second = make(conn), make(conn, id="a2", name="Other")
    ids = [run(conn, first, index, now=T0 + 10 * index)[0]["id"] for index in range(7)]
    other_ids = [run(conn, second, index, now=T0 + 10 * index + 5)[0]["id"] for index in range(4)]

    page, cursor = store.runs_page(conn, automation_id="a1", limit=3)
    assert [r["id"] for r in page] == ids[::-1][:3] and cursor is not None
    assert cursor == f"{page[-1]['created_at']}:{page[-1]['id']}"
    page2, cursor2 = store.runs_page(conn, automation_id="a1", limit=3, cursor=cursor)
    assert [r["id"] for r in page2] == ids[::-1][3:6] and cursor2 is not None
    page3, cursor3 = store.runs_page(conn, automation_id="a1", limit=3, cursor=cursor2)
    assert [r["id"] for r in page3] == ids[::-1][6:] and cursor3 is None

    # another automation's pages never mix with these
    other_page, other_cursor = store.runs_page(conn, automation_id="a2", limit=3)
    assert [r["id"] for r in other_page] == other_ids[::-1][:3]
    rest, end = store.runs_page(conn, automation_id="a2", limit=3, cursor=other_cursor)
    assert [r["id"] for r in rest] == other_ids[::-1][3:] and end is None

    everything, end = store.runs_page(conn)
    assert len(everything) == 11 and end is None
    assert [r["created_at"] for r in everything] == sorted((r["created_at"] for r in everything), reverse=True)
    only_first, end = store.runs_page(conn, automation_id="a1")
    assert len(only_first) == 7 and end is None


def test_runs_page_ties_and_limits(conn):
    automation = make(conn)
    for index in range(5):
        run(conn, automation, index, now=T0)  # the same created_at
    page, cursor = store.runs_page(conn, automation_id="a1", limit=2)
    assert [r["id"] for r in page] == sorted((r["id"] for r in page))
    seen = [r["id"] for r in page]
    while cursor:
        page, cursor = store.runs_page(conn, automation_id="a1", limit=2, cursor=cursor)
        seen += [r["id"] for r in page]
    assert len(seen) == 5 and len(set(seen)) == 5 and seen == sorted(seen)
    assert len(store.runs_page(conn, automation_id="a1", limit=0)[0]) == 1  # clamped to 1
    assert len(store.runs_page(conn, automation_id="a1", limit=1000)[0]) == 5
    # a cursor that makes no sense starts from the top
    assert len(store.runs_page(conn, automation_id="a1", cursor="junk")[0]) == 5


def test_delete_removes_runs(conn):
    automation = make(conn)
    other = make(conn, id="a2", name="Other")
    run(conn, automation, 1)
    run(conn, automation, 2)
    run(conn, other, 1)
    store.delete_automation(conn, "a1")
    assert store.get_automation(conn, "a1") is None
    assert count(conn, "a1") == 0 and count(conn, "a2") == 1
    store.delete_automation(conn, "a1")  # already gone: nothing happens


def test_constants():
    assert store.MAX_RUNS_PER_AUTOMATION == 100 and store.MAX_PAGE == 100
    assert set(store.FINAL_STATUSES) < set(store.RUN_STATUSES)
    assert set(store.RUN_STATUSES) - set(store.FINAL_STATUSES) == {"pending", "dispatching", "dispatched"}


# --- A refusal that frees its occurrence ----------------------------------------------------------


def refuse(conn, run_id, error="bot paused", now=None, **extra):
    return store.skip_run_freeing_occurrence(
        conn, run_id, store.get_automation(conn, "a1"), status="skipped_unavailable", error=error,
        error_code="botPaused", now=T0 + 1 if now is None else now, **extra,
    )


def test_refusal_without_a_row_folds_and_keeps_the_occurrence_free(conn):
    make(conn)
    first, folded = refuse(conn, None, now=T0 + 10)
    assert folded is False and first["scheduled_for"] is None and first["status"] == "skipped_unavailable"
    assert (first["trigger"], first["error"], first["error_code"], first["occurrence_count"]) == (
        "scheduled", "bot paused", "botPaused", 1,
    )
    for tick in (20, 30):
        again, folded = refuse(conn, None, now=T0 + tick)
        assert folded is True and again["id"] == first["id"]
    assert count(conn) == 1
    final = store.get_run(conn, first["id"])
    # The occurrence is always the deadline: the ticks do not count, the last look does.
    assert final["occurrence_count"] == 1 and final["last_occurrence_at"] == T0 + 30
    # The deadline occurrence was never taken: its run is a new row.
    created, was_created = run(conn, store.get_automation(conn, "a1"), T0 + 5)
    assert was_created is True and created["status"] == "pending" and count(conn) == 2


def test_refusal_with_another_error_makes_its_own_row(conn):
    make(conn)
    refuse(conn, None, error="bot paused", now=T0 + 10)
    other, folded = refuse(conn, None, error="bot gone", now=T0 + 20)
    assert folded is False and other["error"] == "bot gone" and count(conn) == 2


def test_refusal_of_a_pending_row_turns_it_into_the_skip_then_folds_the_next(conn):
    automation = make(conn)
    pending, _ = run(conn, automation, T0 + 5, now=T0 + 6)
    skip, folded = refuse(conn, pending["id"], now=T0 + 10)
    assert folded is False and skip["id"] == pending["id"]
    assert (skip["status"], skip["scheduled_for"], skip["error"]) == ("skipped_unavailable", None, "bot paused")
    # The occurrence is free: the retry makes a new pending row, which the next refusal folds and deletes.
    retry, created = run(conn, automation, T0 + 5, now=T0 + 20)
    assert created is True and retry["id"] != pending["id"]
    folded_into, folded = refuse(conn, retry["id"], now=T0 + 21)
    assert folded is True and folded_into["id"] == pending["id"] and folded_into["occurrence_count"] == 1
    assert folded_into["last_occurrence_at"] == T0 + 21
    assert store.get_run(conn, retry["id"]) is None and count(conn) == 1


def test_refusal_leaves_a_final_row_alone(conn):
    automation = make(conn)
    done = finish(conn, run(conn, automation, T0 + 5)[0])
    same, folded = refuse(conn, done["id"])
    assert folded is False and same == done and same["status"] == "completed"


def test_refusal_of_a_missing_row_raises(conn):
    make(conn)
    with pytest.raises(store.RunNotFound):
        refuse(conn, "nope")


def test_refusal_of_a_manual_row_keeps_its_scheduled_for_and_never_folds(conn):
    automation = make(conn)
    refuse(conn, None, now=T0 + 5)  # a scheduled skip with the same error is right before it
    manual, _ = run(conn, automation, T0 + 7, trigger="manual", now=T0 + 8)
    skip, folded = refuse(conn, manual["id"], now=T0 + 9)
    assert folded is False and skip["id"] == manual["id"]
    assert (skip["status"], skip["scheduled_for"], skip["trigger"]) == ("skipped_unavailable", T0 + 7, "manual")
    assert count(conn) == 2


def repeat(conn, scheduled_for, error="bot paused", now=T0 + 50, trigger="scheduled"):
    return store.repeat_skip(
        conn, store.get_automation(conn, "a1"), trigger=trigger, error=error, scheduled_for=scheduled_for, now=now,
    )


def test_repeat_skip_folds_only_a_repeat_of_the_last_row(conn):
    automation = make(conn)
    assert repeat(conn, T0 + 10) is None  # nothing before it
    assert count(conn) == 0
    first = store.fold_or_create_skip(
        conn, automation, trigger="scheduled", status="skipped_unavailable", error="bot paused",
        error_code="botPaused", scheduled_for=T0 + 10, now=T0 + 10,
    )
    assert repeat(conn, T0 + 10)["occurrence_count"] == 1  # the same occurrence counts once
    folded = repeat(conn, T0 + 20)
    assert folded["id"] == first["id"] and folded["occurrence_count"] == 2 and folded["last_occurrence_at"] == T0 + 20
    assert repeat(conn, T0 + 30, error="another") is None
    assert repeat(conn, T0 + 30, trigger="event") is None
    assert repeat(conn, T0 + 30, trigger="manual") is None
    assert count(conn) == 1


def test_repeat_skip_of_a_wait_deadline_moves_only_the_last_look(conn):
    make(conn)
    first, _ = refuse(conn, None, now=T0 + 10)
    folded = repeat(conn, None, now=T0 + 20)
    assert folded["id"] == first["id"] and folded["occurrence_count"] == 1 and folded["last_occurrence_at"] == T0 + 20
    assert repeat(conn, None, now=T0 + 15)["last_occurrence_at"] == T0 + 20  # never back


def test_repeat_skip_ignores_a_last_row_that_is_not_a_skip(conn):
    automation = make(conn)
    refuse(conn, None, now=T0 + 10)
    run(conn, automation, T0 + 20)  # a pending row is now the last one
    assert repeat(conn, T0 + 30) is None


# --- A refusal at the launch of a recurring run ---------------------------------------------------


def refuse_launch(conn, run_id, error="bot paused", now=T0 + 90, status="skipped_unavailable"):
    return store.skip_run_folding_repeat(
        conn, run_id, store.get_automation(conn, "a1"), status=status, error=error, error_code="botPaused", now=now,
    )


def test_launch_refusal_turns_the_pending_row_into_the_skip_and_keeps_its_occurrence(conn):
    automation = make(conn)
    pending, _ = run(conn, automation, T0 + 5, now=T0 + 6)
    skip, folded = refuse_launch(conn, pending["id"])
    assert folded is False and skip["id"] == pending["id"]
    assert (skip["status"], skip["scheduled_for"], skip["error"], skip["error_code"]) == (
        "skipped_unavailable", T0 + 5, "bot paused", "botPaused",
    )


def test_launch_refusal_that_repeats_the_last_other_row_folds_and_deletes_its_own(conn):
    automation = make(conn)
    first, _ = run(conn, automation, T0 + 5, now=T0 + 6)
    refuse_launch(conn, first["id"])
    second, _ = run(conn, automation, T0 + 20, now=T0 + 21)
    folded_into, folded = refuse_launch(conn, second["id"], now=T0 + 95)
    assert folded is True and folded_into["id"] == first["id"]
    assert (folded_into["occurrence_count"], folded_into["last_occurrence_at"]) == (2, T0 + 20)
    assert store.get_run(conn, second["id"]) is None and count(conn) == 1


def test_launch_refusal_with_another_error_or_status_does_not_fold(conn):
    automation = make(conn)
    first, _ = run(conn, automation, T0 + 5, now=T0 + 6)
    refuse_launch(conn, first["id"], error="bot paused")
    other, _ = run(conn, automation, T0 + 20, now=T0 + 21)
    kept, folded = refuse_launch(conn, other["id"], error="bot gone")
    assert folded is False and kept["id"] == other["id"] and count(conn) == 2
    third, _ = run(conn, automation, T0 + 30, now=T0 + 31)
    precheck, folded = refuse_launch(conn, third["id"], error="bot gone", status="skipped_precheck")
    assert folded is False and precheck["id"] == third["id"] and count(conn) == 3


def test_launch_refusal_of_a_manual_row_never_folds_and_a_final_row_stays(conn):
    automation = make(conn)
    first, _ = run(conn, automation, T0 + 5, now=T0 + 6)
    refuse_launch(conn, first["id"])
    manual, _ = run(conn, automation, T0 + 7, trigger="manual", now=T0 + 8)
    skip, folded = refuse_launch(conn, manual["id"])
    assert folded is False and skip["id"] == manual["id"] and skip["scheduled_for"] == T0 + 7
    done = finish(conn, run(conn, automation, T0 + 40)[0])
    same, folded = refuse_launch(conn, done["id"])
    assert folded is False and same == done
    with pytest.raises(store.RunNotFound):
        refuse_launch(conn, "nope")
