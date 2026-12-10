"""What a session says of the bot it belongs to or acts for: `acting_for_bot` (a worker that
`worker-start` made for a bot's chat, anywhere up its chain of creators) and `closed` (a chat of the
bot that takes no mail). Both are read from memory by every summary; the sessions are announced
(`session.updated`) when the value changes."""

import asyncio
from contextlib import closing

import pytest
from git_helpers import git_home  # noqa: F401
from orchestration.helpers import (
    insert_dispatch,
    insert_run,
    insert_task,
    insert_worker,
)

from bots.conftest import bot_env  # noqa: F401
from bots.test_rpc import conversation, ready_bot, side_chat
from bots.test_work import project_folder
from claudio_maestro import db
from claudio_maestro.bots import chats, store

pytestmark = pytest.mark.anyio

_counter = iter(range(1, 10_000))


def summary_of(env, session_id: str) -> dict:
    return {s["session_id"]: s for s in env.sessions.list_sessions()}[session_id]


def last_event(env, session_id: str, since: int = 0) -> dict | None:
    found = [
        e for e in env.events[since:]
        if e["type"] == "session.updated" and e["session_id"] == session_id
    ]
    return found[-1]["data"] if found else None


async def add_worker(
    env, *, creator_session: str | None = None, creator_dispatch: str | None = None,
    worker_row: bool = True,
) -> dict:
    """A conversation in the ordinary project that is the assignee of a Dispatch, as `worker-start`
    leaves it (a worker row), written through the orchestration (so its roles are announced)."""
    n = next(_counter)
    folder = project_folder(env)
    session = conversation(env, folder["id"], f"Worker {n}", cwd=str(folder["path"]))
    run, task, dispatch = f"run_{n}", f"task_{n}", f"d_{n}"

    def write(unit):
        insert_run(unit.conn, run)
        insert_task(unit.conn, task, run, task_title="Corrigir")
        insert_dispatch(
            unit.conn, dispatch, run, task, status="dispatched", assignee_session_id=session,
            creator_session_id=creator_session, creator_dispatch_id=creator_dispatch,
        )
        if worker_row:
            insert_worker(unit.conn, dispatch, "ready")

    await env.orchestration.run(write)
    return {"session": session, "dispatch": dispatch}


async def test_a_worker_a_bot_started_acts_for_it(bot_env, git_home):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    before = len(env.events)
    worker = await add_worker(env, creator_session=ana.chat_session_id)

    summary = summary_of(env, worker["session"])
    assert summary["acting_for_bot"] == {
        "id": ana.id, "name": "Ana", "mascot": ana.mascot, "color": ana.color,
        "notifications": store.DEFAULT_NOTIFICATIONS,
    }
    # `bot` stays what marks a chat of a bot: the screen treats the worker as an ordinary session.
    assert summary["bot"] is None
    # The new worker is announced once it is known to act for the bot.
    event = last_event(env, worker["session"], before)
    assert event is not None and event["acting_for_bot"]["id"] == ana.id and event["bot"] is None
    # The chats of the bot do not act for anyone; others have nothing.
    assert summary_of(env, ana.chat_session_id)["acting_for_bot"] is None
    assert summary_of(env, ana.chat_session_id)["bot"]["id"] == ana.id
    assert summary_of(env, env.regular_session())["acting_for_bot"] is None


async def test_the_whole_chain_of_workers_acts_for_the_bot(bot_env, git_home):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    first = await add_worker(env, creator_session=ana.chat_session_id)
    second = await add_worker(
        env, creator_session=first["session"], creator_dispatch=first["dispatch"]
    )
    assert summary_of(env, second["session"])["acting_for_bot"]["id"] == ana.id


async def test_a_worker_of_an_ordinary_chat_acts_for_nobody(bot_env, git_home):  # noqa: F811
    env = bot_env
    await ready_bot(env, "Ana")
    worker = await add_worker(env, creator_session=env.regular_session())
    assert summary_of(env, worker["session"])["acting_for_bot"] is None
    # Nor one nobody created.
    assert summary_of(env, (await add_worker(env))["session"])["acting_for_bot"] is None


async def test_only_dispatches_worker_start_made_count(bot_env, git_home):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    # A Dispatch sent to an existing conversation (no worker row) makes it no worker of the bot.
    sent = await add_worker(env, creator_session=ana.chat_session_id, worker_row=False)
    assert summary_of(env, sent["session"])["acting_for_bot"] is None
    # A worker whose creator Dispatch is such a one: the chain stops there, and what the chat that
    # holds it did by itself is that chat's own (an ordinary one here), not the bot's.
    below = await add_worker(
        env, creator_session=sent["session"], creator_dispatch=sent["dispatch"]
    )
    assert summary_of(env, below["session"])["acting_for_bot"] is None


async def test_a_change_of_the_bot_announces_its_workers(bot_env, git_home):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    other = await ready_bot(env, "Bia")
    mine = await add_worker(env, creator_session=ana.chat_session_id)
    theirs = await add_worker(env, creator_session=other.chat_session_id)
    before = len(env.events)

    await env.service.update(ana.id, {"notifications": {**store.DEFAULT_NOTIFICATIONS, "muted": True}})
    event = last_event(env, mine["session"], before)
    assert event["acting_for_bot"]["notifications"]["muted"] is True
    assert last_event(env, theirs["session"], before) is None

    before = len(env.events)
    await env.service.rename(ana.id, "Ana Maria")
    assert last_event(env, mine["session"], before)["acting_for_bot"]["name"] == "Ana Maria"
    assert summary_of(env, mine["session"])["acting_for_bot"]["name"] == "Ana Maria"


async def test_deleting_the_bot_announces_its_workers_with_nobody(bot_env, git_home):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    worker = await add_worker(env, creator_session=ana.chat_session_id)
    assert summary_of(env, worker["session"])["acting_for_bot"] is not None
    before = len(env.events)

    await env.service.delete(ana.id)

    assert last_event(env, worker["session"], before)["acting_for_bot"] is None
    assert summary_of(env, worker["session"])["acting_for_bot"] is None


async def test_a_new_dispatch_of_the_same_conversation_is_read_again(bot_env, git_home):  # noqa: F811
    """The newest worker Dispatch of the conversation decides (`latest_worker_dispatch`)."""
    env = bot_env
    ana = await ready_bot(env, "Ana")
    worker = await add_worker(env)
    assert summary_of(env, worker["session"])["acting_for_bot"] is None
    before = len(env.events)

    def again(unit):
        insert_run(unit.conn, "run_again")
        insert_task(unit.conn, "task_again", "run_again", task_title="Outra")
        insert_dispatch(
            unit.conn, "d_again", "run_again", "task_again", status="dispatched",
            assignee_session_id=worker["session"], creator_session_id=ana.chat_session_id,
        )
        insert_worker(unit.conn, "d_again", "ready")

    await env.orchestration.run(again)
    # No role changed (it was a worker already): the timer of the commits reads it again and announces.
    async with asyncio.timeout(5):
        while last_event(env, worker["session"], before) is None:
            await asyncio.sleep(0.02)
    assert last_event(env, worker["session"], before)["acting_for_bot"]["id"] == ana.id


async def test_a_summary_reads_nothing_from_the_database(bot_env, git_home, monkeypatch):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    worker = await add_worker(env, creator_session=ana.chat_session_id)
    rows = [row for row in env.sessions.read_rows(env.conn(), [project_folder(env)["id"], ana.project_id])]

    def refuse(*args, **kwargs):
        raise AssertionError("a summary went to the database")

    monkeypatch.setattr(db, "connect", refuse)
    described = {s["session_id"]: s for s in env.sessions.describe_rows(rows, finished_after=10**9)}
    assert described[worker["session"]]["acting_for_bot"]["id"] == ana.id
    assert described[ana.chat_session_id]["bot"]["closed"] is False


# --- closed ----------------------------------------------------------------------------------------


async def test_bot_carries_whether_the_chat_is_closed(bot_env, git_home):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    side = side_chat(env, ana, "Lateral")
    home = ana.chat_session_id
    assert summary_of(env, side)["bot"]["closed"] is False

    # Finished: closed, and open again when it is reopened (the same rule as `GET /api/bots/<id>/chats`).
    before = len(env.events)
    await env.sessions.update(side, finished=True)
    assert summary_of(env, side)["bot"]["closed"] is True
    assert last_event(env, side, before)["bot"]["closed"] is True
    before = len(env.events)
    await env.sessions.update(side, finished=False)
    assert summary_of(env, side)["bot"]["closed"] is False
    assert last_event(env, side, before)["bot"]["closed"] is False

    # Discarded.
    await env.sessions.update(side, mark="discarded")
    assert summary_of(env, side)["bot"]["closed"] is True
    await env.sessions.update(side, mark=None)
    assert summary_of(env, side)["bot"]["closed"] is False

    # The Home Chat is never closed, finished or not.
    await env.sessions.update(home, finished=True)
    assert summary_of(env, home)["bot"]["closed"] is False
    await env.sessions.update(home, finished=False)

    # The rule is the list's: every chat of `GET /chats` has the `closed` its summary says.
    with closing(env.conn()) as conn:
        rows = chats.list_chats(conn, store.get_bot(conn, ana.id), include_closed=True, caller_session_id=None)
    for row in rows:
        assert summary_of(env, row["id"].removeprefix("chat:"))["bot"]["closed"] is row["closed"]


async def test_the_earlier_home_chat_is_closed_for_good(bot_env, git_home):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    old = ana.chat_session_id
    before = len(env.events)

    new = await chats.new_home_chat(env.service, ana)

    assert last_event(env, old, before)["bot"]["closed"] is True
    assert summary_of(env, old)["bot"]["closed"] is True
    assert summary_of(env, new)["bot"]["closed"] is False
    # Whatever is done with the conversation afterwards, it stays closed.
    await env.sessions.update(old, finished=False)
    assert summary_of(env, old)["bot"]["closed"] is True


# --- the cost of keeping it ------------------------------------------------------------------------


async def test_an_ordinary_transaction_calls_no_role_listener(bot_env, git_home):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    calls: list[set[str]] = []

    async def listener(session_ids):
        calls.append(set(session_ids))

    env.orchestration.role_listeners.append(listener)
    reads = []
    real = env.service._read_acting
    env.service._read_acting = lambda *args: reads.append(1) or real(*args)

    # A transaction that changes no role (a run with no worker or coordinator) waits for nobody.
    await env.orchestration.run(lambda unit: insert_run(unit.conn, "run_plain"))
    assert calls == [] and reads == []

    # One that makes a worker calls them, with the conversation whose role changed.
    worker = await add_worker(env, creator_session=ana.chat_session_id)
    assert calls == [{worker["session"]}] and reads


async def test_a_pass_gives_the_thread_copies_and_forgets_a_bot_deleted_meanwhile(bot_env, git_home):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    worker = await add_worker(env, creator_session=ana.chat_session_id)
    assert env.service.acting_for_bot(worker["session"]) is not None
    service, real = env.service, env.service._read_acting
    seen = []

    def during_the_pass(at, acting):
        seen.append((at is service._acting_at, acting is service._acting))
        found = real(at, acting)
        # The bot is deleted while the thread reads (the loop removes it from the maps).
        service._by_project.pop(ana.project_id)
        service._project_of.pop(ana.id)
        service._acting.pop(worker["session"])
        return found

    service._read_acting = during_the_pass
    await service.refresh_acting()

    assert seen == [(False, False)]
    # What the pass read for the deleted bot does not come back to the map.
    assert service._acting == {} and service._workers_of(ana.id) == []


async def test_the_bot_of_a_worker_is_found_by_id(bot_env, git_home):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    bia = await ready_bot(env, "Bia")
    assert env.service._project_of == {ana.id: ana.project_id, bia.id: bia.project_id}
    worker = await add_worker(env, creator_session=bia.chat_session_id)
    # The index is the only thing looked at: the bots are not walked for each summary.
    env.service._by_project = _NoWalk(env.service._by_project)
    assert env.service.acting_for_bot(worker["session"])["id"] == bia.id
    await env.service.delete(bia.id)
    assert bia.id not in env.service._project_of


class _NoWalk(dict):
    def values(self):
        raise AssertionError("the bots were walked")
