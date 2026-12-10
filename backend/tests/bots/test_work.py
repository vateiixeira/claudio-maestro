"""The work a bot's chats started (`bots/work.py`, RB 4.6): the newest worker of a conversation is the
current one, a row closes only with proof, the state is read live from the orchestration (in a fixed
number of queries), `maestro bot work list|forget` and the hooks that open and close rows (the start of
a worker, a failed start, a deleted bot, a new Home Chat)."""

import sqlite3
from contextlib import closing

import pytest
from git_helpers import git_home  # noqa: F401
from orchestration.helpers import (
    insert_dispatch,
    insert_run,
    insert_task,
    insert_worker,
)
from orchestration.test_bot_workers import BotWorkerEnv
from orchestration.test_workers import refused as refused_start

from bots.conftest import bot_env  # noqa: F401
from bots.test_rpc import call, conversation, project, ready_bot, refused, side_chat
from claudio_maestro import db
from claudio_maestro.bots import chats, items, store, work
from claudio_maestro.bots import items_texts as T
from claudio_maestro.runtime_rpc.protocol import PersonCaller, SessionCaller

pytestmark = pytest.mark.anyio

NOW = 10_000_000
MINUTE = 60_000


def as_session(session_id: str) -> SessionCaller:
    return SessionCaller(session_id)


# --- Records of the orchestration ------------------------------------------------------------------


def make_worker(
    env, name: str, *, state: str = "ready", status: str = "dispatched", title: str = "Corrigir o bug",
    cwd=None, presence: str | None = None, release_state: str | None = None, progress: str | None = None,
    termination: str | None = None, agent: str = "claude", **dispatch_columns,
) -> dict:
    """A Dispatch with its worker and its conversation, as the orchestration would leave them."""
    folder = project_folder(env)
    session = conversation(env, folder["id"], f"Worker {name}", cwd=str(cwd or folder["path"]))
    run, task, dispatch = f"run_{name}", f"task_{name}", f"d_{name}"
    with closing(env.conn()) as conn, db.transaction(conn):
        insert_run(conn, run)
        insert_task(conn, task, run, task_title=title)
        insert_dispatch(
            conn, dispatch, run, task, status=status, assignee_session_id=session,
            progress_note=progress, termination_reason=termination, **dispatch_columns,
        )
        insert_worker(conn, dispatch, state)
        conn.execute(
            "UPDATE orch_workers SET presence = ?, release_state = ?, start_options = ? WHERE dispatch_id = ?",
            (presence, release_state, f'{{"agent": "{agent}"}}', dispatch),
        )
    return {"run": run, "task": task, "dispatch": dispatch, "session": session}


def project_folder(env) -> dict:
    """The ordinary project the workers' conversations live in (made once)."""
    for _ in range(2):
        with closing(env.conn()) as conn:
            row = conn.execute("SELECT id, path FROM projects WHERE name = 'repo'").fetchone()
        if row is not None:
            return {"id": row["id"], "path": row["path"]}
        project(env, "repo")
    raise AssertionError("the project was not made")


def start_row(env, bot, worker: dict, *, chat: str | None = None, now: int = NOW) -> dict:
    with closing(env.conn()) as conn, db.transaction(conn):
        return work.started(
            conn, bot_id=bot.id, chat_session=chat or bot.chat_session_id, task_id=worker["task"],
            dispatch_id=worker["dispatch"], now=now,
        )


def work_rows(env, where: str = "1") -> list[dict]:
    return env.rows(f"SELECT * FROM bot_work WHERE {where} ORDER BY id")


def listed(env, bot, *, now: int = NOW + 5 * MINUTE) -> list[dict]:
    with closing(env.conn()) as conn:
        return work.list_work(conn, bot.id, now=now)


def stop_worker(env, worker: dict) -> None:
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("UPDATE orch_workers SET state = 'stopped' WHERE dispatch_id = ?", (worker["dispatch"],))
        conn.execute(
            "UPDATE orch_dispatches SET status = 'failed', last_failure = 'stopped' WHERE id = ?",
            (worker["dispatch"],),
        )


# --- The newest worker is the current one ---------------------------------------------------------------


async def test_newest_is_current(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    other_chat = side_chat(env, ana, "Outro chat")
    first, second, third = (make_worker(env, name) for name in ("a", "b", "c"))

    one = start_row(env, ana, first)
    assert (one["current"], one["generation"], one["closed_at"]) == (1, 1, None)
    assert (one["bot_id"], one["source"], one["external_id"]) == (ana.id, "chat", ana.chat_session_id)
    assert (one["task_id"], one["dispatch_id"], one["created_at"]) == ("task_a", "d_a", NOW)

    # A worker that still lives is no longer the current one, but it stays open and listed.
    two = start_row(env, ana, second, now=NOW + 1)
    rows = work_rows(env)
    assert [(row["id"], row["current"], row["closed_at"], row["close_reason"]) for row in rows] == [
        (one["id"], 0, None, None), (two["id"], 1, None, None),
    ]
    assert two["generation"] == 2

    # Another chat has its own current row.
    elsewhere = start_row(env, ana, make_worker(env, "d"), chat=other_chat)
    assert elsewhere["current"] == 1 and work_rows(env, f"id = {two['id']}")[0]["current"] == 1

    # One that is over closes as superseded when the next one starts.
    stop_worker(env, second)
    three = start_row(env, ana, third, now=NOW + 2)
    by_id = {row["id"]: row for row in work_rows(env)}
    assert by_id[two["id"]]["close_reason"] == "superseded" and by_id[two["id"]]["closed_at"] == NOW + 2
    assert by_id[two["id"]]["current"] == 0
    assert by_id[one["id"]]["closed_at"] is None  # still lives (its worker was never stopped)
    assert by_id[three["id"]]["current"] == 1
    assert [row["id"] for row in work_rows(env, "current = 1 AND closed_at IS NULL")] == [
        elsewhere["id"], three["id"]
    ]


async def test_a_retry_makes_a_row_of_its_own(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    first = start_row(env, ana, make_worker(env, "a", state="failed", status="failed"))
    retry = start_row(env, ana, make_worker(env, "r", retry_of_dispatch_id="d_a"), now=NOW + 1)
    assert retry["id"] != first["id"] and retry["current"] == 1
    # The worker it replaces is over (it failed), and the row of the line keeps its own Dispatch.
    by_id = {row["id"]: row for row in work_rows(env)}
    assert (by_id[first["id"]]["close_reason"], by_id[first["id"]]["dispatch_id"]) == ("superseded", "d_a")
    assert by_id[retry["id"]]["dispatch_id"] == "d_r"
    assert [view["dispatch"] for view in listed(env, ana)] == ["d_r"]  # not shown twice


async def test_a_retry_that_fails_to_start_closes_its_own_row(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    other = start_row(env, ana, make_worker(env, "o"), chat=side_chat(env, ana, "Lado"))
    start_row(env, ana, make_worker(env, "a", state="failed", status="failed"))
    retry = start_row(env, ana, make_worker(env, "r", retry_of_dispatch_id="d_a"), now=NOW + 1)
    with closing(env.conn()) as conn, db.transaction(conn):
        assert work.start_failed(conn, "d_r", NOW + 2) == 1
    by_id = {row["id"]: row for row in work_rows(env)}
    assert by_id[retry["id"]]["close_reason"] == "start_failed"
    assert by_id[other["id"]]["closed_at"] is None


# --- A row closes only with proof -------------------------------------------------------------------------


def close(env, row_id: int, reason: str, now: int = NOW + 9) -> bool:
    with closing(env.conn()) as conn, db.transaction(conn):
        return work.close(conn, row_id, reason, now)


@pytest.mark.parametrize(
    "reason", ["stopped", "task_gone", "workspace_gone", "owner_reset", "superseded", "bot_gone", "start_failed"]
)
async def test_close_only_with_proof(bot_env, tmp_path, reason):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    place = tmp_path / "ws"
    place.mkdir()
    worker = make_worker(env, "a", cwd=place)
    row = start_row(env, ana, worker)

    def state() -> tuple:
        [current] = work_rows(env, f"id = {row['id']}")
        return current["closed_at"], current["close_reason"]

    if reason in ("owner_reset", "bot_gone", "start_failed"):
        # The fact is the caller's own (the person said so, the bot is gone, the start failed).
        assert close(env, row["id"], reason) is True
        assert state() == (NOW + 9, reason)
        assert close(env, row["id"], "stopped") is False  # closed once, closed for good
        assert state() == (NOW + 9, reason)
        return

    # Nothing proves it yet: a worker that lives, a task that is there, a folder that exists.
    assert close(env, row["id"], reason) is False and state() == (None, None)
    if reason == "stopped":
        stop_worker(env, worker)
    elif reason == "task_gone":
        with closing(env.conn()) as conn, db.transaction(conn):
            conn.execute("DELETE FROM orch_tasks WHERE id = ?", (worker["task"],))
    elif reason == "workspace_gone":
        place.rmdir()
    else:
        # `superseded`: a newer row of the conversation, and this worker over.
        newer = make_worker(env, "n")
        start_row(env, ana, newer, now=NOW + 1)
        assert state() == (None, None) and work_rows(env, f"id = {row['id']}")[0]["current"] == 0
        assert close(env, row["id"], reason) is False  # the newer one is there, this worker still lives
        stop_worker(env, worker)
    assert close(env, row["id"], reason) is True
    assert state() == (NOW + 9, reason)


async def test_close_refuses_a_reason_it_does_not_know(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    row = start_row(env, ana, make_worker(env, "a"))
    with pytest.raises(ValueError):
        close(env, row["id"], "thread_gone")
    assert work_rows(env)[0]["closed_at"] is None


@pytest.mark.parametrize(
    "columns",
    [{"status": "dispatched", "state": "stopped"}, {"status": "failed", "state": "abandoned"}],
)
async def test_what_proves_a_stopped_worker(bot_env, columns):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    row = start_row(env, ana, make_worker(env, "a", **columns))
    assert close(env, row["id"], "stopped") is True


@pytest.mark.parametrize(
    "columns",
    [
        {"status": "dispatched", "state": "ready"},
        {"status": "pending", "state": "starting"},
        {"status": "completed", "state": "succeeded"},  # finished, and may be asked for more
        {"status": "completed", "state": "succeeded", "release_state": "released"},  # closing its chat is no stop
        {"status": "failed", "state": "failed"},  # a failure goes on in the list
        {"status": "circuit_broken", "state": "failed"},
        {"status": "failed", "state": "ready", "termination": "operator_close"},
        {"status": "dispatched", "state": "ready", "presence": "gone"},
    ],
)
async def test_what_does_not_prove_it(bot_env, columns):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    row = start_row(env, ana, make_worker(env, "a", **columns))
    assert close(env, row["id"], "stopped") is False
    assert len(listed(env, ana)) == 1 and work_rows(env)[0]["closed_at"] is None


async def test_a_failed_worker_stays_listed_as_failed(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    start_row(env, ana, make_worker(env, "a", state="failed", status="circuit_broken"))
    [view] = listed(env, ana)
    assert view["state"] == "failed" and "falhou" in work.format_list([view])
    with closing(env.conn()) as conn:
        found = work.conversation_worker(conn, ana.chat_session_id, now=NOW + 1)
    assert found is not None and found["state"] == "failed" and found["dispatch"] == "d_a"


async def test_a_released_worker_that_finished_is_still_the_current_one(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    start_row(env, ana, make_worker(env, "a", state="succeeded", status="completed", release_state="released"))
    assert [view["state"] for view in listed(env, ana)] == ["finished"]
    with closing(env.conn()) as conn:
        found = work.conversation_worker(conn, ana.chat_session_id, now=NOW + 1)
    assert found is not None and (found["dispatch"], found["state"]) == ("d_a", "finished")
    assert work_rows(env)[0]["closed_at"] is None


async def test_the_read_looks_again_before_it_closes(bot_env, monkeypatch):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    worker = make_worker(env, "a", state="stopped", status="failed")
    start_row(env, ana, worker)
    real = work.dispatch_chains
    calls: list[int] = []

    def racing(conn, refs, **kwargs):
        found = real(conn, refs, **kwargs)
        calls.append(1)
        if len(calls) == 1:
            # After the first look, a follow-up joins the line (the chat sent it just now).
            other = sqlite3.connect(env.db_path, isolation_level=None)
            other.execute("PRAGMA foreign_keys = ON")
            other.execute(
                "INSERT INTO orch_dispatches (id, run_id, task_id, status, depth, created_at,"
                " follow_up_of_dispatch_id, assignee_session_id) VALUES ('d_f', ?, ?, 'dispatched', 1, 99, 'd_a', ?)",
                (worker["run"], worker["task"], worker["session"]),
            )
            other.execute("INSERT INTO orch_workers (dispatch_id, state) VALUES ('d_f', 'ready')")
            other.close()
        return found

    monkeypatch.setattr(work, "dispatch_chains", racing)
    [view] = listed(env, ana)
    assert len(calls) == 3  # read, looked again inside the transaction, read what stayed
    assert view["state"] == "working" and work_rows(env)[0]["closed_at"] is None


async def test_the_queries_use_an_index(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    side = side_chat(env, ana, "Lado")
    with closing(env.conn()) as conn:
        statements: list[str] = []
        conn.set_trace_callback(statements.append)
        with db.transaction(conn):
            work.started(conn, bot_id=ana.id, chat_session=side, task_id="t", dispatch_id="d", now=NOW)
            work.start_failed(conn, "d", NOW)
            work.forget(conn, side, NOW)
            work.forget_bot(conn, "nobody", NOW)
        work.list_work(conn, ana.id, now=NOW)
        work.conversation_worker(conn, side, now=NOW)
        conn.set_trace_callback(None)
        touched = [s for s in statements if "bot_work" in s and not s.lstrip().upper().startswith("INSERT")]
        assert len(touched) >= 6
        for statement in touched:
            plan = " | ".join(row["detail"] for row in conn.execute("EXPLAIN QUERY PLAN " + statement))
            assert "SCAN bot_work" not in plan, (statement, plan)


async def test_reads_close_what_has_proof(bot_env, tmp_path):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    place = tmp_path / "ws"
    place.mkdir()
    chats_ = [ana.chat_session_id, side_chat(env, ana, "B"), side_chat(env, ana, "C"), side_chat(env, ana, "D")]
    alive = make_worker(env, "a")
    dead = make_worker(env, "b", state="stopped", status="failed")
    moved = make_worker(env, "c", cwd=place)
    gone = make_worker(env, "d")
    rows = [start_row(env, ana, worker, chat=chat) for worker, chat in zip((alive, dead, moved, gone), chats_)]
    place.rmdir()
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("DELETE FROM orch_tasks WHERE id = ?", (gone["task"],))

    assert [view["dispatch"] for view in listed(env, ana)] == ["d_a"]
    assert {row["id"]: row["close_reason"] for row in work_rows(env)} == {
        rows[0]["id"]: None, rows[1]["id"]: "stopped", rows[2]["id"]: "workspace_gone",
        rows[3]["id"]: "task_gone",
    }


async def test_reconcile_alone_closes_without_listing(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    dead = make_worker(env, "a", state="stopped", status="failed")
    start_row(env, ana, dead)
    with closing(env.conn()) as conn:
        work.reconcile(conn, ana.id, NOW + 1)
    assert work_rows(env)[0]["close_reason"] == "stopped"


# --- Forget ---------------------------------------------------------------------------------------------


async def test_forget_closes_owner_reset(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    side = side_chat(env, ana, "Lado")
    here = start_row(env, ana, make_worker(env, "a"))
    older = start_row(env, ana, make_worker(env, "b"), now=NOW + 1)
    there = start_row(env, ana, make_worker(env, "c"), chat=side)

    with closing(env.conn()) as conn, db.transaction(conn):
        assert work.forget(conn, ana.chat_session_id, NOW + 5) is True
        assert work.forget(conn, ana.chat_session_id, NOW + 6) is False  # nothing left to forget
        assert work.forget(conn, "no-such-chat", NOW + 6) is False
    by_id = {row["id"]: row for row in work_rows(env)}
    for row in (here, older):
        assert (by_id[row["id"]]["closed_at"], by_id[row["id"]]["close_reason"]) == (NOW + 5, "owner_reset")
    assert by_id[there["id"]]["closed_at"] is None  # another chat's work is not this one's
    # The next request starts fresh: a new row, a new generation.
    again = start_row(env, ana, make_worker(env, "d"), now=NOW + 7)
    assert again["current"] == 1 and again["generation"] == 3


async def test_delete_bot_closes_bot_gone(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    bea = await ready_bot(env, "Bea")
    mine = start_row(env, ana, make_worker(env, "a"))
    hers = start_row(env, bea, make_worker(env, "b"))
    await env.service.delete(ana.id)
    by_id = {row["id"]: row for row in work_rows(env)}
    assert by_id[mine["id"]]["close_reason"] == "bot_gone" and by_id[mine["id"]]["closed_at"] is not None
    assert by_id[hers["id"]]["closed_at"] is None


async def test_a_new_home_chat_closes_the_old_ones_work(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    old = ana.chat_session_id
    side = side_chat(env, ana, "Lado")
    in_home = start_row(env, ana, make_worker(env, "a"))
    in_side = start_row(env, ana, make_worker(env, "b"), chat=side)
    fresh = await chats.new_home_chat(env.service, ana)
    assert fresh != old
    by_id = {row["id"]: row for row in work_rows(env)}
    assert by_id[in_home["id"]]["close_reason"] == "owner_reset"
    assert by_id[in_side["id"]]["closed_at"] is None


# --- What a read shows -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "columns,expected",
    [
        ({"state": "ready", "status": "dispatched"}, "working"),
        ({"state": "ready", "status": "dispatched", "presence": "working"}, "working"),
        ({"state": "ready", "status": "dispatched", "presence": "prompt"}, "working"),
        ({"state": "ready", "status": "dispatched", "presence": "resting"}, "idle"),
        ({"state": "ready", "status": "dispatched", "presence": "gone"}, "out_of_contact"),
        ({"state": "starting", "status": "pending"}, "working"),
        ({"state": "succeeded", "status": "completed"}, "finished"),
    ],
)
async def test_state_is_read_live(bot_env, columns, expected):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    start_row(env, ana, make_worker(env, "a", **columns))
    [view] = listed(env, ana)
    assert view["state"] == expected
    # And it moves with the orchestration: nothing of it is kept in the row.
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("UPDATE orch_workers SET presence = 'resting', state = 'ready'")
        conn.execute("UPDATE orch_dispatches SET status = 'dispatched', completed_at = NULL")
    assert listed(env, ana)[0]["state"] == "idle"


async def test_list_format(bot_env, tmp_path):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    side = side_chat(env, ana, "Revisar o\n \"PR\" [3]")
    place = tmp_path / "ws"
    place.mkdir()
    worker = make_worker(env, "a", cwd=place, progress="rodando os testes", title="Corrigir o bug", agent="codex")
    first = start_row(env, ana, worker)
    plain = make_worker(env, "b", title="Outro", presence="resting")
    second = start_row(env, ana, plain, chat=side, now=NOW + MINUTE)
    with closing(env.conn()) as conn, db.transaction(conn):
        bot = store.get_bot(conn, ana.id)
        item = items.add(
            conn, bot, ana.chat_session_id, title="Item", links=["dispatch:d_a", "pr:org/repo#7"], now=NOW
        ).item
    assert item["number"]

    now = NOW + 5 * MINUTE
    views = listed(env, ana, now=now)
    assert [view["id"] for view in views] == [second["id"], first["id"]]  # the newest first
    one, two = views[1], views[0]
    assert one == {
        "id": first["id"], "title": "Corrigir o bug", "agent": "codex", "state": "working",
        "progress": "rodando os testes", "workspace": str(place), "age": "5m", "createdAt": NOW,
        "chat": {"id": ana.chat_session_id, "title": "Home Chat", "home": True},
        "dispatch": "d_a", "session": worker["session"], "current": True,
        "prs": [{"ref": "org/repo#7", "url": "https://github.com/org/repo/pull/7"}],
    }
    assert two["state"] == "idle" and two["prs"] == [] and two["progress"] is None
    assert two["chat"] == {"id": side, "title": "Revisar o\n \"PR\" [3]", "home": False}

    short = work.format_list(views)
    lines = short.splitlines()
    assert lines[1] == (
        f'{first["id"]} Corrigir o bug (codex) · trabalhando · rodando os testes · {place}'
        f" · PR #7 https://github.com/org/repo/pull/7 · 5m"
        f' · de "Home Chat" · dispatch:d_a'
    )
    # The text a person or a chat wrote is a line of plain words: no brackets, quotes or line breaks.
    assert lines[0] == (
        f'{second["id"]} Outro (claude) · ocioso · {project_folder(env)["path"]} · 4m'
        f' · de "Revisar o PR 3" · dispatch:d_b'
    )
    assert len(lines) == 2


async def test_an_empty_list_and_a_missing_workspace(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    assert work.format_list(listed(env, ana)) == T.WORK_EMPTY
    worker = make_worker(env, "a")
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("UPDATE sessions SET cwd = '' WHERE session_id = ?", (worker["session"],))
    start_row(env, ana, worker)
    [view] = listed(env, ana)
    assert view["workspace"] is None
    assert work.NO_WORKSPACE in work.format_list([view])


async def test_a_dispatch_the_orchestration_cannot_read_shows_unknown(bot_env, monkeypatch):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    start_row(env, ana, make_worker(env, "a"))

    def broken(*args, **kwargs):
        raise sqlite3.OperationalError("no such table: orch_dispatches")

    monkeypatch.setattr(work, "dispatch_chains", broken)
    [view] = listed(env, ana)
    assert view["state"] == "unknown"
    assert "estado desconhecido" in work.format_list([view])
    assert work_rows(env)[0]["closed_at"] is None  # no proof: it stays


async def test_a_read_costs_the_same_queries_whatever_the_number_of_rows(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")

    def count_queries() -> int:
        with closing(env.conn()) as conn:
            seen: list[str] = []
            conn.set_trace_callback(seen.append)
            work.list_work(conn, ana.id, now=NOW + MINUTE)
            return len(seen)

    start_row(env, ana, make_worker(env, "a"), chat=side_chat(env, ana, "1"))
    one = count_queries()
    for index in range(12):
        start_row(env, ana, make_worker(env, f"w{index}"), chat=side_chat(env, ana, f"c{index}"))
    assert len(listed(env, ana)) == 13
    assert count_queries() == one


async def test_conversation_worker(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    chat = ana.chat_session_id
    with closing(env.conn()) as conn:
        assert work.conversation_worker(conn, chat) is None  # no work yet
    old = make_worker(env, "a")
    start_row(env, ana, old)
    new = make_worker(env, "b", title="Novo", presence="resting")
    start_row(env, ana, new, now=NOW + 1)
    with closing(env.conn()) as conn:
        found = work.conversation_worker(conn, chat, now=NOW + 2)
        assert found is not None
        assert (found["dispatch"], found["title"], found["agent"], found["state"]) == (
            "d_b", "Novo", "claude", "idle"
        )
        assert found["workspace"] == project_folder(env)["path"]
        assert work.conversation_worker(conn, "not-a-chat") is None
    # Only a live row counts: once the worker is over, the conversation has none.
    stop_worker(env, new)
    with closing(env.conn()) as conn:
        assert work.conversation_worker(conn, chat, now=NOW + 3) is None
        row = conn.execute("SELECT close_reason FROM bot_work WHERE dispatch_id = 'd_b'").fetchone()
    assert row["close_reason"] == "stopped"


# --- The RPC ------------------------------------------------------------------------------------------------


async def test_rpc_only_own(bot_env, tmp_path):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    bea = await ready_bot(env, "Bea")
    mine = start_row(env, ana, make_worker(env, "a"))
    start_row(env, bea, make_worker(env, "b"))
    plain = env.regular_session()

    # A bot reads its own work, by its chat or by its own name.
    for params in ({}, {"bot": "Ana"}, {"bot": ana.id}):
        answer = await call(env, as_session(ana.chat_session_id), "bots.work.list", **params)
        assert answer["bot"] == "Ana" and [view["id"] for view in answer["work"]] == [mine["id"]]
        assert answer["short"] == work.format_list(answer["work"])
    # Never another bot's.
    error = await refused(env, as_session(ana.chat_session_id), "bots.work.list", bot="Bea")
    assert (error.code, error.message) == ("forbidden", T.WORK_ONLY_OWN)
    # Nor without a bot to read: a conversation that is no bot's, or the person with no name.
    for caller in (as_session(plain), PersonCaller()):
        error = await refused(env, caller, "bots.work.list")
        assert (error.code, error.message) == ("invalid_argument", T.READ_NEEDS_BOT)
        answer = await call(env, caller, "bots.work.list", bot="Bea")  # naming one is reading it
        assert answer["bot"] == "Bea" and len(answer["work"]) == 1
    error = await refused(env, as_session(plain), "bots.work.list", bot="Nobody")
    assert error.code == "bot_not_found"

    # `forget` is the chat's own, and only a chat of the bot's own.
    for caller in (as_session(plain), PersonCaller()):
        error = await refused(env, caller, "bots.work.forget")
        assert error.code == "forbidden", caller
    worker_conversation = side_chat(env, ana, "Worker")
    with closing(env.conn()) as conn, conn:
        conn.execute(
            "INSERT INTO orch_runs (id, objective, created_at, updated_at) VALUES ('r', 'o', 1, 1)"
        )
        insert_task(conn, "t", "r")
        insert_dispatch(
            conn, "d", "r", "t", status="dispatched", assignee_session_id=worker_conversation,
            creator_session_id=ana.chat_session_id,
        )
        insert_worker(conn, "d")
    error = await refused(env, as_session(worker_conversation), "bots.work.forget")
    assert error.code == "forbidden"
    assert work_rows(env, "closed_at IS NOT NULL") == []

    answer = await call(env, as_session(ana.chat_session_id), "bots.work.forget")
    assert answer == {"forgot": True, "short": T.WORK_FORGOT}
    assert work_rows(env, f"id = {mine['id']}")[0]["close_reason"] == "owner_reset"
    answer = await call(env, as_session(ana.chat_session_id), "bots.work.forget")
    assert answer == {"forgot": False, "short": T.WORK_NOTHING}
    assert (await call(env, as_session(ana.chat_session_id), "bots.work.list"))["short"] == T.WORK_EMPTY


# --- The hooks of the start of a worker ---------------------------------------------------------------------


@pytest.fixture
async def started_env(tmp_path, git_home):  # noqa: F811
    environment = BotWorkerEnv(tmp_path)
    yield environment
    await environment.service.aclose()
    await environment.sessions.shutdown()


async def test_a_bot_chat_that_starts_a_worker_gets_a_row(started_env):
    env = started_env
    receipt = await env.bot_start(worktree="new-top-level", repo="outro", name="a")
    assert receipt["state"] == "ready"
    [row] = env.rows("SELECT * FROM bot_work")
    bot_id = env.rows("SELECT id FROM bots WHERE name = 'Vigia'")[0]["id"]
    assert (row["bot_id"], row["source"], row["external_id"]) == (bot_id, "chat", env.chat)
    assert (row["task_id"], row["dispatch_id"]) == (receipt["taskId"], receipt["dispatchId"])
    assert (row["current"], row["closed_at"], row["close_reason"], row["generation"]) == (1, None, None, 1)
    # It is written with the Dispatch: the same commit.
    assert env.rows("SELECT id FROM orch_dispatches WHERE id = ?", receipt["dispatchId"])

    # The second request of the chat takes over as the current one; the first still lives.
    second = await env.bot_start(worktree="new-top-level", repo="outro", name="b")
    rows = env.rows("SELECT * FROM bot_work ORDER BY id")
    assert [(r["dispatch_id"], r["current"], r["closed_at"]) for r in rows] == [
        (receipt["dispatchId"], 0, None), (second["dispatchId"], 1, None)
    ]


async def test_workers_and_other_callers_get_no_row(started_env):
    env = started_env
    receipt = await env.bot_start(worktree="new-top-level", repo="outro", name="a")
    before = env.rows("SELECT * FROM bot_work")
    # A worker of the bot starts a helper: the line is the bot's, but only its own chat is recorded.
    await env.call(
        "workerStart", SessionCaller(receipt["sessionId"]), agent="claude", spec="Ajuda", worktree="current"
    )
    assert env.rows("SELECT * FROM bot_work") == before
    # A conversation that is no bot's.
    await env.start_run()
    await env.start()
    assert env.rows("SELECT * FROM bot_work") == before


async def test_a_failed_start_closes_the_row(started_env):
    env = started_env
    receipt = await env.bot_start(worktree="new-top-level", repo="outro", name="x", base_branch="nao-existe")
    assert receipt["state"] == "failed"
    [row] = env.rows("SELECT * FROM bot_work")
    assert row["dispatch_id"] == receipt["dispatchId"]
    assert (row["close_reason"], row["current"]) == ("start_failed", 0) and row["closed_at"] is not None


async def test_start_failed_closes_only_the_rows_of_that_dispatch(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    kept = start_row(env, ana, make_worker(env, "a"))
    failed = start_row(env, ana, make_worker(env, "b"), now=NOW + 1)
    with closing(env.conn()) as conn, db.transaction(conn):
        work.start_failed(conn, "d_b", NOW + 2)
        work.start_failed(conn, "d_missing", NOW + 2)
    by_id = {row["id"]: row for row in work_rows(env)}
    assert by_id[failed["id"]]["close_reason"] == "start_failed" and by_id[kept["id"]]["closed_at"] is None


async def test_a_refused_start_leaves_no_row(started_env):
    env = started_env
    error = await refused_start(env.bot_start(worktree="new-top-level", repo="inexistente"))
    assert error.code == "invalid_argument"
    assert env.rows("SELECT * FROM bot_work") == []
