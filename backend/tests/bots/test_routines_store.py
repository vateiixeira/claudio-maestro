"""The store of the Look around and of the tidy-up: the configuration, the state and the background runs."""

import json
import sqlite3

import pytest

from bots.test_store import make_bot
from claudio_maestro import db
from claudio_maestro.bots import routines_store as routines
from claudio_maestro.bots import store
from claudio_maestro.bots.errors import BotError

NOW = 1_000_000


def reload(conn, bot) -> store.Bot:
    fresh = store.get_bot(conn, bot.id)
    assert fresh is not None
    return fresh


# --- The Look around ---------------------------------------------------------------------------


def test_look_defaults_when_null(conn):
    bot = make_bot(conn)
    assert bot.look_around is None
    assert routines.look_config(bot) == {"on": True, "every": "every-4h", "weekdaysOnly": True, "focus": ""}
    assert (bot.look_armed_at, bot.look_seen_at) == (None, None)


def test_patch_look_only_sent_fields(conn):
    bot = make_bot(conn)
    config = routines.patch_look(conn, bot.id, {"focus": "PRs esperando por mim"}, NOW)
    assert config == {"on": True, "every": "every-4h", "weekdaysOnly": True, "focus": "PRs esperando por mim"}
    # Only what was sent is stored: the rest keeps reading as the default.
    assert json.loads(reload(conn, bot).look_around) == {"focus": "PRs esperando por mim"}
    config = routines.patch_look(conn, bot.id, {"every": "mornings", "weekdaysOnly": False}, NOW + 1)
    assert config == {"on": True, "every": "mornings", "weekdaysOnly": False, "focus": "PRs esperando por mim"}
    assert routines.look_config(reload(conn, bot)) == config
    # An unknown key is not stored, and clearing the focus is an empty one.
    routines.patch_look(conn, bot.id, {"nope": 1, "focus": ""}, NOW + 2)
    assert json.loads(reload(conn, bot).look_around) == {"every": "mornings", "weekdaysOnly": False, "focus": ""}


def test_turning_look_on_stamps_since(conn):
    bot = make_bot(conn)
    # On by default: sending `on` again changes nothing.
    assert "since" not in routines.patch_look(conn, bot.id, {"on": True}, NOW)
    off = routines.patch_look(conn, bot.id, {"on": False}, NOW + 1)
    assert off["on"] is False and "since" not in off
    on = routines.patch_look(conn, bot.id, {"on": True}, NOW + 2)
    assert on["on"] is True and on["since"] == NOW + 2
    # Staying on keeps the first `since`; turning off and on again takes a new one.
    assert routines.patch_look(conn, bot.id, {"on": True, "focus": "x"}, NOW + 3)["since"] == NOW + 2
    routines.patch_look(conn, bot.id, {"on": False}, NOW + 4)
    assert routines.patch_look(conn, bot.id, {"on": True}, NOW + 5)["since"] == NOW + 5


def test_unknown_every_reads_default(conn):
    bot = make_bot(conn)
    routines.patch_look(conn, bot.id, {"every": "every-3h"}, NOW)
    assert routines.look_config(reload(conn, bot))["every"] == "every-4h"
    for preset in ("every-4h", "every-2h", "twice-daily", "mornings"):
        assert routines.patch_look(conn, bot.id, {"every": preset}, NOW)["every"] == preset


def test_look_config_tolerates_a_broken_column(conn):
    bot = make_bot(conn)
    conn.execute("UPDATE bots SET look_around = 'not json' WHERE id = ?", (bot.id,))
    assert routines.look_config(reload(conn, bot))["on"] is True
    conn.execute("UPDATE bots SET look_around = '[1]' WHERE id = ?", (bot.id,))
    assert routines.look_config(reload(conn, bot))["every"] == "every-4h"


def test_arm_and_seen_stamps(conn):
    bot = make_bot(conn)
    routines.arm_look(conn, bot.id, NOW)
    routines.arm_look(conn, bot.id, NOW + 10)  # armed once: the second call keeps the first moment
    assert reload(conn, bot).look_armed_at == NOW
    routines.mark_look_seen(conn, bot.id, NOW + 20)
    routines.mark_look_seen(conn, bot.id, NOW + 30)
    assert reload(conn, bot).look_seen_at == NOW + 30


def test_patching_a_missing_bot_is_not_found(conn):
    with pytest.raises(BotError) as error:
        routines.patch_look(conn, "bot_zzz", {"on": False}, NOW)
    assert error.value.code == "not_found"
    with pytest.raises(BotError):
        routines.patch_tidy(conn, "bot_zzz", {"on": False}, NOW)


# --- The tidy-up -------------------------------------------------------------------------------


def test_tidy_defaults_when_null(conn):
    bot = make_bot(conn)
    assert bot.tidy_up is None
    assert routines.tidy_config(bot) == {"on": True, "every": "night"}
    assert (bot.tidy_through, bot.tidy_first_from, bot.tidy_checked_at, bot.tidy_last) == (None,) * 4


def test_patch_tidy_only_sent_fields_and_unknown_every(conn):
    bot = make_bot(conn)
    assert routines.patch_tidy(conn, bot.id, {"every": "week"}, NOW) == {"on": True, "every": "week"}
    assert json.loads(reload(conn, bot).tidy_up) == {"every": "week"}
    routines.patch_tidy(conn, bot.id, {"every": "hourly"}, NOW)
    assert routines.tidy_config(reload(conn, bot))["every"] == "night"


def test_turning_tidy_on_stamps_since(conn):
    bot = make_bot(conn)
    assert "since" not in routines.patch_tidy(conn, bot.id, {"on": True}, NOW)
    routines.patch_tidy(conn, bot.id, {"on": False}, NOW + 1)
    on = routines.patch_tidy(conn, bot.id, {"on": True}, NOW + 2)
    assert on == {"on": True, "every": "night", "since": NOW + 2}
    assert routines.patch_tidy(conn, bot.id, {"every": "week"}, NOW + 3)["since"] == NOW + 2


def test_set_tidy_state(conn):
    bot = make_bot(conn)
    summary = {"changes": 3, "rowId": 7}
    routines.set_tidy_state(
        conn, bot.id, tidy_through=NOW, tidy_first_from=NOW - 5, tidy_checked_at=NOW + 1, tidy_last=summary
    )
    fresh = reload(conn, bot)
    assert (fresh.tidy_through, fresh.tidy_first_from, fresh.tidy_checked_at) == (NOW, NOW - 5, NOW + 1)
    assert json.loads(fresh.tidy_last) == summary
    routines.set_tidy_state(conn, bot.id, tidy_checked_at=NOW + 9)  # only what was sent
    fresh = reload(conn, bot)
    assert fresh.tidy_through == NOW and fresh.tidy_checked_at == NOW + 9
    routines.set_tidy_state(conn, bot.id, tidy_last=None)
    assert reload(conn, bot).tidy_last is None
    with pytest.raises(ValueError):
        routines.set_tidy_state(conn, bot.id, name="x")


# --- The background runs -----------------------------------------------------------------------


def test_begin_and_end_a_run(conn):
    bot = make_bot(conn)
    run_id = routines.begin_background_run(conn, bot.id, "look", "s-1", scheduled=True, now=NOW)
    [run] = routines.background_runs(conn, bot.id, "look")
    assert run["id"] == run_id and run["session_id"] == "s-1" and run["kind"] == "look"
    assert run["scheduled"] is True and run["started_at"] == NOW and run["ended_at"] is None
    assert run["alerted"] is False and run["error"] is None and run["chats"] is None
    routines.end_background_run(
        conn, run_id, now=NOW + 5, error="O último Look around não terminou.", error_code="lookUnfinished",
        alerted=True, chats=4,
    )
    [run] = routines.background_runs(conn, bot.id, "look")
    assert (run["ended_at"], run["error"], run["error_code"], run["alerted"], run["chats"]) == (
        NOW + 5, "O último Look around não terminou.", "lookUnfinished", True, 4,
    )
    with pytest.raises(ValueError):
        routines.end_background_run(conn, run_id, now=NOW, nope=1)


def test_runs_come_newest_first_and_per_kind(conn):
    bot = make_bot(conn)
    other = make_bot(conn, "Outro")
    for number in range(3):
        routines.begin_background_run(conn, bot.id, "look", f"l-{number}", scheduled=False, now=NOW + number)
    routines.begin_background_run(conn, bot.id, "tidy", "t-0", scheduled=True, now=NOW)
    routines.begin_background_run(conn, other.id, "look", "o-0", scheduled=True, now=NOW)
    assert [run["session_id"] for run in routines.background_runs(conn, bot.id, "look")] == ["l-2", "l-1", "l-0"]
    assert [run["session_id"] for run in routines.background_runs(conn, bot.id, "tidy")] == ["t-0"]
    assert [run["scheduled"] for run in routines.background_runs(conn, bot.id, "look")] == [False] * 3


def test_begin_prunes_to_50_looks_and_30_tidies(conn):
    bot = make_bot(conn)
    other = make_bot(conn, "Outro")
    routines.begin_background_run(conn, other.id, "look", "other-look", scheduled=True, now=NOW)
    for number in range(55):
        routines.begin_background_run(conn, bot.id, "look", f"l-{number}", scheduled=True, now=NOW + number)
    for number in range(35):
        routines.begin_background_run(conn, bot.id, "tidy", f"t-{number}", scheduled=True, now=NOW + number)
    looks = routines.background_runs(conn, bot.id, "look")
    tidies = routines.background_runs(conn, bot.id, "tidy")
    assert len(looks) == routines.KEEP_BACKGROUND_RUNS["look"] == 50
    assert len(tidies) == routines.KEEP_BACKGROUND_RUNS["tidy"] == 30
    assert looks[0]["session_id"] == "l-54" and looks[-1]["session_id"] == "l-5"
    assert tidies[0]["session_id"] == "t-34" and tidies[-1]["session_id"] == "t-5"
    assert len(routines.background_runs(conn, other.id, "look")) == 1  # another bot's runs stay
    routines.prune_background_runs(conn, bot.id, "look", 10)
    assert len(routines.background_runs(conn, bot.id, "look")) == 10


def test_background_of(conn):
    bot = make_bot(conn)
    routines.begin_background_run(conn, bot.id, "look", "s-look", scheduled=True, now=NOW)
    routines.begin_background_run(conn, bot.id, "tidy", "s-tidy", scheduled=False, now=NOW)
    assert routines.background_of(conn, "s-look") == (bot.id, "look")
    assert routines.background_of(conn, "s-tidy") == (bot.id, "tidy")
    assert routines.background_of(conn, "s-chat") is None


def test_background_of_falls_back_to_the_session_after_the_run_was_pruned(conn):
    bot = make_bot(conn)
    for session_id, background in (("old-look", "look"), ("old-tidy", "tidy"), ("chat", None)):
        conn.execute(
            "INSERT INTO sessions (session_id, project_id, cwd, title, created_at, last_activity_at, background)"
            " VALUES (?, ?, '/p', 't', 0, 0, ?)", (session_id, bot.project_id, background),
        )
    # No row in `bot_background_runs` (the pruning dropped it): the session still says what it was.
    assert routines.background_of(conn, "old-look") == (bot.id, "look")
    assert routines.background_of(conn, "old-tidy") == (bot.id, "tidy")
    assert routines.background_of(conn, "chat") is None
    assert routines.background_of(conn, "unknown") is None
    # A session outside any bot's folder has no bot to name.
    conn.execute("INSERT INTO projects (id, name, path, color, position, created_at) VALUES (900, 'p', '/p9', '#fff', 0, 0)")
    conn.execute(
        "INSERT INTO sessions (session_id, project_id, cwd, title, created_at, last_activity_at, background)"
        " VALUES ('orphan', 900, '/p9', 't', 0, 0, 'look')"
    )
    assert routines.background_of(conn, "orphan") is None


# --- Transactions ------------------------------------------------------------------------------


def test_writes_outside_a_transaction_open_their_own_and_commit(conn):
    bot = make_bot(conn)
    assert not conn.in_transaction
    routines.patch_look(conn, bot.id, {"on": False}, NOW)
    routines.begin_background_run(conn, bot.id, "look", "s-tx", scheduled=True, now=NOW)
    routines.arm_look(conn, bot.id, NOW)
    assert not conn.in_transaction  # each write closed the one it opened
    other = db.connect(conn.execute("PRAGMA database_list").fetchone()["file"])
    try:  # committed: another connection sees it
        assert other.execute("SELECT COUNT(*) FROM bot_background_runs").fetchone()[0] == 1
        assert json.loads(other.execute("SELECT look_around FROM bots").fetchone()[0]) == {"on": False}
    finally:
        other.close()


def test_a_failed_write_outside_a_transaction_leaves_nothing_behind(conn):
    bot = make_bot(conn)
    routines.begin_background_run(conn, bot.id, "look", "dup", scheduled=True, now=NOW)
    with pytest.raises(sqlite3.IntegrityError):
        routines.begin_background_run(conn, bot.id, "look", "dup", scheduled=True, now=NOW + 1)
    assert not conn.in_transaction
    assert len(routines.background_runs(conn, bot.id, "look")) == 1


def test_writes_join_the_transaction_of_the_caller(conn):
    bot = make_bot(conn)
    with db.transaction(conn):
        routines.patch_look(conn, bot.id, {"on": False}, NOW)  # would raise "within a transaction" if it opened one
        routines.begin_background_run(conn, bot.id, "look", "s-in", scheduled=True, now=NOW)
        assert conn.in_transaction
        conn.execute("ROLLBACK")  # the caller owns the transaction: its rollback takes both writes
        conn.execute("BEGIN IMMEDIATE")  # so `transaction` finds one to commit
    assert reload(conn, bot).look_around is None
    assert routines.background_runs(conn, bot.id, "look") == []


# --- The suggestions and the dismissals (the rules are task 7's) ----------------------------------


def test_suggestions_and_dismissals_are_listed_newest_first(conn):
    bot = make_bot(conn)
    for number, status in enumerate(("open", "open", "dismissed")):
        conn.execute(
            "INSERT INTO bot_suggestions (id, bot_id, run_session_id, key, title, why, ask, link, source, status,"
            " created_at) VALUES (?, ?, 's', ?, ?, 'w', 'a', NULL, 'github', ?, ?)",
            (f"g{number}", bot.id, f"k{number}", f"T{number}", status, NOW + number),
        )
    conn.execute(
        "INSERT INTO bot_suggestion_dismissals (bot_id, key, title, at) VALUES (?, 'k2', 'T2', ?)", (bot.id, NOW)
    )
    assert [row["id"] for row in routines.suggestions(conn, bot.id)] == ["g2", "g1", "g0"]
    assert [row["id"] for row in routines.suggestions(conn, bot.id, status="open")] == ["g1", "g0"]
    assert routines.suggestions(conn, bot.id, status="started") == []
    assert routines.suggestions(conn, "bot_zzz") == []
    [dismissal] = routines.dismissals(conn, bot.id)
    assert (dismissal["key"], dismissal["title"], dismissal["at"]) == ("k2", "T2", NOW)
