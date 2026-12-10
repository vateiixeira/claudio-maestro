"""The debts milestone 47 left for milestone 48 (task 4): the reopening of a finished Home Chat that
is checked again inside the message lock, the dispatch that does not make a worker, the turns the
agentd did not confirm dead, and the images of the person's comments on an item."""

import asyncio
import dataclasses
from collections import OrderedDict
from contextlib import closing
from types import SimpleNamespace

import pytest
from orchestration.helpers import (
    insert_dispatch,
    insert_run,
    insert_task,
    insert_worker,
)

from bots.test_items_bot_writes import _bot, _project, _session, refused
from bots.test_pending_sends import ready_bot
from bots.test_requests import two_bots, wait_for
from bots.test_requests_items import add_for, requests_of
from bots.test_rpc import side_chat
from claudio_maestro.bots import BotService, items, turns
from claudio_maestro.bots import items_texts as T
from claudio_maestro.bots import service as service_module

pytestmark = pytest.mark.anyio


async def test_a_new_home_chat_during_the_connect_does_not_reopen_the_old_one(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    session = env.sessions.get(home)
    await env.sessions.update(home, finished=True)
    real = session.ensure_history

    async def slow_history():
        await real()
        # While the mail connects, the person asked for a new Home Chat: the old one is no longer it.
        env.service._by_project[bot.project_id] = dataclasses.replace(
            env.service._by_project[bot.project_id], chat_session_id="chat-replacement"
        )

    session.ensure_history = slow_history
    # The manager decided to reopen it before the wait, as it would have.
    sent_before = len(await env.sent(home))
    done = OrderedDict()
    result = await session.send_mail(
        "cartão", None, "op_race", done,
        resume_finished=lambda: env.sessions._resumes_finished(session.record),
    )
    # Not reopened, and the card does not go to the old chat either: it waits for the one that takes it.
    assert session.record.finished
    assert result == "queued" and "op_race" not in done
    assert len(await env.sent(home)) == sent_before


async def test_the_current_home_chat_is_still_reopened_by_the_mail(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    session = env.sessions.get(home)
    await env.sessions.update(home, finished=True)
    await session.send_mail(
        "cartão", None, "op_ok", OrderedDict(),
        resume_finished=lambda: env.sessions._resumes_finished(session.record),
    )
    assert not session.record.finished


# --- m2: a Dispatch sent to a chat does not make it a worker -----------------------------------------


def _chat_dispatched_to(conn, session_id: str, creator: str | None, dispatch: str, *, worker: bool):
    insert_run(conn, f"run_{dispatch}")
    insert_task(conn, f"task_{dispatch}", f"run_{dispatch}")
    insert_dispatch(
        conn, dispatch, f"run_{dispatch}", f"task_{dispatch}", status="dispatched",
        assignee_session_id=session_id, creator_session_id=creator,
    )
    if worker:
        insert_worker(conn, dispatch)


def _bot_conn(conn):
    _project(conn, 10, "ada")
    _session(conn, "a-home", 10, "Home")
    _session(conn, "a-side", 10, "Lado")
    return _bot(conn, 10, "Ada", "a-home")


@pytest.mark.parametrize("status", ["dispatched", "completed", "failed"])
def test_a_chat_that_only_received_a_dispatch_still_writes_items(conn, status):
    ada = _bot_conn(conn)
    # `maestro orchestration dispatch --to session:<chat>`, from the bot's other chat or from nobody.
    _chat_dispatched_to(conn, "a-side", "a-home", "ctx_low", worker=False)
    conn.execute("UPDATE orch_dispatches SET status = ?", (status,))
    bot, chat = items.writer(conn, "a-side")
    assert (bot.id, chat) == (ada.id, "a-side")


def test_a_worker_that_worker_start_made_never_writes_items(conn):
    _bot_conn(conn)
    _chat_dispatched_to(conn, "a-side", "a-home", "ctx_w", worker=True)
    conn.execute("UPDATE orch_dispatches SET status = 'completed'")
    with refused(conn, "forbidden", T.WRITER_ONLY_CHAT):
        items.writer(conn, "a-side")


# --- m3: the turns the agentd did not confirm dead are looked at again --------------------------------------

class FakeAgentd:
    """What the manager asks of the agentd: `hung` is an agentd that runs and does not answer."""

    def __init__(self) -> None:
        self.hung = True
        self.children: list = []
        self.connect_listeners: list = []

    async def ensure_running(self, *, start: bool = True) -> None:
        return None

    async def live_children(self, *, expected_instance_id=None):
        return None if self.hung else list(self.children)

    def reconnected(self) -> None:
        for listener in self.connect_listeners:
            listener()


async def _restart_in_doubt(env, monkeypatch, *, delay: float, held=None):
    """A turn left open with no process attached, and a backend that starts without an answer from
    the agentd (`held=None`)."""
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    await env.sessions.close_silently(chat)
    await env.service.aclose()
    env.sessions._sessions.pop(chat, None)
    with closing(env.conn()) as conn, conn:
        turns.open_turn(conn, chat, turns.start_of(turns.OWNER, None, None), 1)
    monkeypatch.setattr(service_module, "TURN_RECHECK_SECONDS", delay)
    env.service = BotService(
        env.db_path, env.data_dir, env.sessions, env.orchestration, on_changed=env._changed
    )
    agentd = FakeAgentd()
    env.sessions._agentd = agentd
    env.service._unsubscribe_agentd = env.sessions.on_agentd_connect(env.service._agentd_connected)
    await env.service.start({chat} if held == "chat" else held)
    await env.service.settled()
    assert [row["state"] for row in env.rows("SELECT state FROM bot_turns")] == ["open"]
    return chat, agentd


def _turn_states(env) -> list[str]:
    return [row["state"] for row in env.rows("SELECT state FROM bot_turns")]


async def test_a_turn_left_in_doubt_closes_when_the_agentd_answers_at_the_next_look(bot_env, monkeypatch):
    env = bot_env
    chat, agentd = await _restart_in_doubt(env, monkeypatch, delay=0.05)
    await asyncio.sleep(0.2)
    assert _turn_states(env) == ["open"]  # the agentd still does not answer: nothing is closed
    agentd.hung = False  # it answers and holds nothing: its process is confirmed gone
    await wait_for(lambda: _turn_states(env) == [], "the turn to close")
    await env.service.aclose()


async def test_a_turn_left_in_doubt_closes_when_the_agentd_connects_again(bot_env, monkeypatch):
    env = bot_env
    chat, agentd = await _restart_in_doubt(env, monkeypatch, delay=3600)
    agentd.hung = False
    agentd.reconnected()
    await wait_for(lambda: _turn_states(env) == [], "the turn to close")
    await env.service.aclose()


async def test_a_turn_whose_process_the_agentd_still_holds_stays_open_and_is_looked_at_again(bot_env, monkeypatch):
    env = bot_env
    chat, agentd = await _restart_in_doubt(env, monkeypatch, delay=3600)
    agentd.hung = False
    agentd.children = [SimpleNamespace(session_id=chat, exit_code=None)]
    agentd.reconnected()
    await env.service.settled()
    await asyncio.sleep(0.1)
    assert _turn_states(env) == ["open"]
    # The backend never attached to that process: when the agentd says it is gone, the turn closes.
    assert len(env.service._doubtful_turns) == 1
    agentd.children = []
    agentd.reconnected()
    await wait_for(lambda: _turn_states(env) == [], "the turn to close")
    assert env.service._doubtful_turns == set()
    await env.service.aclose()


async def test_a_start_that_finds_the_process_held_looks_at_its_turn_again_too(bot_env, monkeypatch):
    env = bot_env
    chat, agentd = await _restart_in_doubt(env, monkeypatch, delay=3600, held="chat")
    assert len(env.service._doubtful_turns) == 1
    await env.service.aclose()


async def test_closing_the_service_takes_its_listener_off_the_agentd(bot_env, monkeypatch):
    env = bot_env
    chat, agentd = await _restart_in_doubt(env, monkeypatch, delay=3600)
    assert len(agentd.connect_listeners) == 1
    await env.service.aclose()
    assert agentd.connect_listeners == []


async def test_a_restart_that_asked_the_agentd_arms_no_second_look(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    await env.sessions.close_silently(bot.chat_session_id)
    await env.service.aclose()
    monkeypatch.setattr(service_module, "TURN_RECHECK_SECONDS", 0.05)
    env.service = BotService(
        env.db_path, env.data_dir, env.sessions, env.orchestration, on_changed=env._changed
    )
    await env.service.start(set())
    assert env.service._doubtful_turns == set() and env.service._recheck_handle is None
    await env.service.aclose()


# --- The images of the person's comment ---------------------------------------------------------------------


def test_a_message_keeps_its_own_image_limits():
    from claudio_maestro import sessions

    png = {"media_type": "image/png", "data": "AAAA"}
    assert len(sessions.validate_images([png] * 10)) == 10
    with pytest.raises(sessions.InvalidImageError, match="no máximo 10 imagens por mensagem"):
        sessions.validate_images([png] * 11)
    assert len(sessions.validate_images([png] * 11, max_count=20, what="comentário")) == 11
    with pytest.raises(sessions.InvalidImageError, match="maior que 5 MB"):
        sessions.validate_images([_image_mb(6)])
    assert sessions.validate_images([_image_mb(6)], max_bytes=50 * 1024 * 1024)[0]["size"] == 6 * 1024 * 1024


def _image_mb(megabytes: int) -> dict:
    import base64

    return {"media_type": "image/png", "data": base64.b64encode(bytes(megabytes * 1024 * 1024)).decode()}


async def test_a_chat_that_received_a_dispatch_asks_as_itself_not_as_a_worker_of_the_sender(bot_env):
    """`item add --for` from Ana's side chat, which Bia's Home Chat sent a low-level Dispatch: the
    request leaves from Ana, and the chat is no one's worker."""
    env = bot_env
    hold, (ana, bia, cris) = await two_bots(bot_env, "Ana", "Bia", "Cris")
    side = side_chat(env, ana, "Lateral")
    with closing(env.conn()) as conn, conn:
        _chat_dispatched_to(conn, side, bia.chat_session_id, "ctx_low", worker=False)
        from claudio_maestro.bots import requests

        assert requests.acting_sender(conn, side) == requests.Acting(side, ana.id)
    await add_for(env, side, "Para a Cris", **{"for": "bot:cris"})
    row = requests_of(env)[0]
    assert (row["from_bot_id"], row["from_session_id"], row["from_worker"]) == (ana.id, side, 0)
    assert row["to_bot_id"] == cris.id
    hold.release_all()


async def test_a_worker_start_worker_still_acts_for_the_bot_that_started_it(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    worker = side_chat(env, ana, "Worker")
    with closing(env.conn()) as conn, conn:
        from claudio_maestro.bots import requests

        _chat_dispatched_to(conn, worker, bia.chat_session_id, "ctx_w", worker=True)
        assert requests.acting_sender(conn, worker) == requests.Acting(bia.chat_session_id, bia.id, True)
    hold.release_all()


async def test_the_process_a_raced_mail_connected_is_closed_again(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    session = env.sessions.get(home)
    await env.sessions.update(home, finished=True)
    await session.close()  # the mail has to connect it
    assert session.client is None
    real = session._connect

    async def connect_then_replaced(*args, **kwargs):
        connected = await real(*args, **kwargs)
        env.service._by_project[bot.project_id] = dataclasses.replace(
            env.service._by_project[bot.project_id], chat_session_id="chat-replacement"
        )
        return connected

    session._connect = connect_then_replaced
    result = await session.send_mail(
        "cartão", None, "op_conn", OrderedDict(),
        resume_finished=lambda: env.sessions._resumes_finished(session.record),
    )
    assert result == "queued" and session.record.finished
    assert session.client is None  # no process left connected to the old, finished chat


async def test_a_mail_that_finds_the_chat_no_longer_the_home_chat_before_connecting_connects_nothing(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    session = env.sessions.get(home)
    await env.sessions.update(home, finished=True)
    await session.close()
    env.service._by_project[bot.project_id] = dataclasses.replace(
        env.service._by_project[bot.project_id], chat_session_id="chat-replacement"
    )
    connects = []
    real = session._connect

    async def counting(*args, **kwargs):
        connects.append(1)
        return await real(*args, **kwargs)

    session._connect = counting
    result = await session.send_mail(
        "cartão", None, "op_early", OrderedDict(),
        resume_finished=lambda: env.sessions._resumes_finished(session.record),
    )
    assert result == "queued" and connects == []


async def test_a_worker_a_dispatched_chat_started_acts_for_that_chats_bot(bot_env):
    """Ana's side chat holds a low-level Dispatch from Bia's Home Chat and runs `worker-start`: the
    worker is Ana's, whichever way the line is read."""
    from claudio_maestro.bots import items, requests
    from claudio_maestro.orchestration.workers import started_for_bot

    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    side = side_chat(env, ana, "Lateral")
    worker = side_chat(env, ana, "Worker")
    with closing(env.conn()) as conn, conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        _chat_dispatched_to(conn, side, bia.chat_session_id, "low", worker=False)
        insert_dispatch(
            conn, "wd", "run_low", "task_low", status="dispatched", assignee_session_id=worker,
            creator_session_id=side, creator_dispatch_id="low",
        )
        insert_worker(conn, "wd")
        assert requests.acting_sender(conn, side) == requests.Acting(side, ana.id)
        assert requests.acting_sender(conn, worker) == requests.Acting(side, ana.id, True)
        assert requests.sender_name(conn, requests.acting_sender(conn, worker)).endswith("Ana")
        assert items._starter_bot_id(conn, "wd") == ana.id
        assert started_for_bot(conn, worker).id == ana.id
        assert started_for_bot(conn, dict(conn.execute("SELECT * FROM orch_dispatches WHERE id = 'wd'").fetchone())).id == ana.id
        # What the chat itself starts next is started for its bot too, whichever Dispatch it holds.
        assert started_for_bot(conn, dict(conn.execute("SELECT * FROM orch_dispatches WHERE id = 'low'").fetchone())).id == ana.id
        assert started_for_bot(conn, side).id == ana.id
    hold.release_all()
