"""The minors of milestone 47 that have no file of their own: the one climb up the line of workers
that started workers, which `started_for_bot`, `acting_sender` and the `worktree ps` bot share."""

from contextlib import closing

import pytest
from orchestration.helpers import (
    insert_dispatch,
    insert_run,
    insert_task,
    insert_worker,
)

from bots.test_m46_minors import hold_lock
from bots.test_turn_end import fresh, ready_bot
from claudio_maestro import db
from claudio_maestro.bots import requests, store
from claudio_maestro.orchestration.store.dispatches import CREATOR_HOPS, creator_line


@pytest.fixture(autouse=True)
def loose_keys(conn):
    """The conversations the Dispatches name need not exist here."""
    conn.execute("PRAGMA foreign_keys = OFF")


def chain(conn, size: int, *, root_session: str | None = "chat-root") -> None:
    """`chain_0` was started by a conversation; `chain_n` by the Dispatch `chain_{n-1}`."""
    insert_run(conn, "run_c")
    insert_task(conn, "task_c", "run_c")
    for number in range(size):
        insert_dispatch(
            conn, f"chain_{number}", "run_c", "task_c",
            creator_dispatch_id=f"chain_{number - 1}" if number else None,
            creator_session_id=root_session if number == 0 else None,
            assignee_session_id=f"worker-{number}",
        )
        insert_worker(conn, f"chain_{number}")


def row(conn, dispatch_id: str) -> dict:
    return dict(conn.execute("SELECT * FROM orch_dispatches WHERE id = ?", (dispatch_id,)).fetchone())


def test_the_limit_is_one_hundred_levels():
    assert CREATOR_HOPS == 100


def test_the_climb_ends_at_the_conversation_that_started_the_first_worker(conn):
    with db.transaction(conn):
        chain(conn, 3)
    line = creator_line(conn, row(conn, "chain_2"))
    assert [d["id"] for d in line.dispatches] == ["chain_2", "chain_1", "chain_0"]
    assert line.end == "root" and line.again is None
    assert line.dispatches[-1]["creator_session_id"] == "chat-root"


def test_the_climb_gives_up_past_one_hundred_dispatches(conn):
    with db.transaction(conn):
        chain(conn, 102)
    at_edge = creator_line(conn, row(conn, "chain_99"))
    assert len(at_edge.dispatches) == 100 and at_edge.end == "root"
    past = creator_line(conn, row(conn, "chain_100"))
    assert len(past.dispatches) == 100 and past.end == "limit"
    assert past.dispatches[-1]["id"] == "chain_1"


def test_the_climb_stops_where_the_creator_is_gone_or_loops(conn):
    with db.transaction(conn):
        chain(conn, 3)
        conn.execute("UPDATE orch_dispatches SET creator_dispatch_id = 'nobody' WHERE id = 'chain_1'")
    gone = creator_line(conn, row(conn, "chain_2"))
    assert [d["id"] for d in gone.dispatches] == ["chain_2", "chain_1"] and gone.end == "gone"
    with db.transaction(conn):
        conn.execute("UPDATE orch_dispatches SET creator_dispatch_id = 'chain_0' WHERE id = 'chain_1'")
        conn.execute("UPDATE orch_dispatches SET creator_dispatch_id = 'chain_2' WHERE id = 'chain_0'")
    loop = creator_line(conn, row(conn, "chain_2"))
    assert [d["id"] for d in loop.dispatches] == ["chain_2", "chain_1", "chain_0"]
    assert loop.end == "loop" and loop.again["id"] == "chain_2"


@pytest.mark.parametrize("live,held", [(0, True), (50, True), (99, True), (100, False)])
def test_the_workers_a_chat_started_hold_through_their_helpers_down_to_one_hundred_levels(conn, live, held):
    with db.transaction(conn):
        chain(conn, 101)
        conn.execute("UPDATE orch_dispatches SET status = 'completed' WHERE id != ?", (f"chain_{live}",))
    assert requests._live_workers(conn, "chat-root") is held
    assert requests._live_workers(conn, "somebody-else") is False


@pytest.mark.parametrize("size,expected", [(100, 100), (101, 100)])
def test_a_workers_line_in_requests_is_the_same_climb(conn, size, expected):
    with db.transaction(conn):
        chain(conn, size)
    top = f"worker-{size - 1}"
    assert len(requests.dispatch_chain(conn, top)) == expected
    assert requests.dispatch_chain(conn, "nobody") == []


# --- The end of the first turn of a Home Chat: what it said is read when it ended -----------------------


def _first_turn_ends_with_the_write_in_line(env, bot, monkeypatch, *, said_then, said_later):
    """The first turn of the Home Chat ends while another writer holds the database, so its record
    waits in the line of the conversation's writes; what the conversation said last changes before
    the write runs."""
    chat = bot.chat_session_id
    with closing(env.conn()) as conn, conn:
        store.update_bot(conn, bot.id, first_run=True, kickoff_retried=False)
        conn.execute("DELETE FROM bot_session_context WHERE session_id = ?", (chat,))
    said = [said_then]
    monkeypatch.setattr(
        env.sessions, "worker_facts", lambda session_id: {"last_output": said[0]}
    )
    thread = hold_lock(env.db_path, 0.4)
    env.service.on_session_event({"session_id": chat, "type": "turn.result", "data": {}})
    said[0] = said_later  # a reply arrives (or goes) before the line gets to write
    thread.join()


@pytest.mark.anyio
@pytest.mark.parametrize(
    "said_then,said_later,retried",
    [
        (None, "chegou uma resposta no meio", True),  # the turn said nothing: its kickoff goes again
        ("disse algo", None, False),  # the turn spoke: nothing to retry, whatever came after
    ],
)
async def test_a_kickoff_is_judged_by_what_the_turn_said_when_it_ended(
    bot_env, monkeypatch, said_then, said_later, retried
):
    env = bot_env
    bot = await ready_bot(env)
    _first_turn_ends_with_the_write_in_line(
        env, bot, monkeypatch, said_then=said_then, said_later=said_later
    )
    await env.service._wait_settled(bot.chat_session_id)
    await env.service.settled()
    assert fresh(env, bot).kickoff_retried is retried


@pytest.mark.anyio
async def test_what_a_turn_said_is_read_only_when_a_kickoff_could_be_retried(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)  # the first run is over
    chat = bot.chat_session_id
    env.service._remember(bot)  # `ready_bot` ended the first run in the database only
    asked: list[str] = []
    real = env.sessions.worker_facts

    def spy(session_id):
        asked.append(session_id)
        return real(session_id)

    monkeypatch.setattr(env.sessions, "worker_facts", spy)
    env.service.on_session_event({"session_id": chat, "type": "turn.result", "data": {}})
    await env.service._wait_settled(chat)
    await env.service.settled()
    assert asked == []
    # In the first run, in the Home Chat, and only for a turn that ended well.
    with closing(env.conn()) as conn, conn:
        store.update_bot(conn, bot.id, first_run=True, kickoff_retried=False)
    env.service._remember(fresh(env, bot))
    env.service.on_session_event({"session_id": chat, "type": "turn.result", "data": {"is_error": True}})
    assert asked == []
    env.service.on_session_event({"session_id": chat, "type": "turn.result", "data": {}})
    assert asked == [chat]


def test_the_reads_of_the_workers_a_chat_started_use_an_index(conn):
    with db.transaction(conn):
        chain(conn, 3)
        conn.execute("UPDATE orch_dispatches SET status = 'completed'")  # nothing live: it goes down
    statements: list[str] = []
    conn.set_trace_callback(statements.append)
    requests._live_workers(conn, "chat-root")
    conn.set_trace_callback(None)
    touched = [text for text in statements if "orch_dispatches" in text]
    assert len(touched) >= 3  # the chat's own, then a batch of helpers per level
    for statement in touched:
        plan = " | ".join(row["detail"] for row in conn.execute("EXPLAIN QUERY PLAN " + statement))
        assert "SCAN orch_dispatches" not in plan, (statement, plan)
