"""The orchestration's mail in the conversation history: a card the delivery handed over is marked
with its origin, so the screen can show it as agent mail (live and when the history is reloaded)."""

import hashlib
from contextlib import closing

import pytest
from history_fakes import user_entry

from claudio_maestro import db
from claudio_maestro.conversation import ConversationBuilder
from claudio_maestro.orchestration import origin as origin_module
from claudio_maestro.orchestration import texts
from claudio_maestro.orchestration.origin import OriginResolver, card_sha
from claudio_maestro.orchestration.store.messages import mark_chat_send
from orchestration.rpc_env import COORD, OTHER, WORKER
from orchestration.test_delivery import MailEnv, quiet, wait_until

pytestmark = pytest.mark.anyio


@pytest.fixture
async def env(tmp_path):
    environment = MailEnv(tmp_path)
    environment.scenario()
    resolver = OriginResolver(environment.db_path)
    environment.sessions.set_origin_provider(resolver.resolve, resolver.snapshot)
    environment.resolver = resolver
    yield environment
    await environment.service.aclose()
    await environment.sessions.shutdown()


def live_users(env: MailEnv, session_id: str = COORD) -> list[dict]:
    session = env.sessions.get(session_id)
    return [item for item in session.builder.snapshot() if item["type"] == "user"]


def reload(env: MailEnv, text: str, session_id: str = COORD) -> dict:
    """What the conversation shows for `text` when it is read back from the history."""
    builder = ConversationBuilder(origin_snapshot=lambda: env.resolver.snapshot(session_id))
    builder.load_history([user_entry(text)])
    [item] = builder.snapshot()
    return item


def test_card_sha_is_the_sha256_of_the_exact_text():
    text = "Olá ─ cartão\n"
    assert card_sha(text) == hashlib.sha256(text.encode("utf-8")).hexdigest()


async def test_delivered_card_has_origin(env):
    message = await env.post(
        "run:run_a", "Parsing done", type="worker_done", body="\n\ntudo certo\nmais", priority="high",
    )
    await wait_until(lambda: env.send_states() == ["delivered"])
    [card] = env.sent()

    [live] = live_users(env)
    assert live["origin"] == {
        "kind": "orchestration",
        "pointer": False,
        "messages": [{
            "id": message["id"], "from": "dispatch:ctx_w", "type": "worker_done",
            "priority": "high", "subject": "Parsing done", "first_line": "tudo certo", "bot_request": None,
        }],
    }
    reloaded = reload(env, card)
    assert reloaded["origin"] == live["origin"]
    assert reloaded["origin"]["messages"][0]["from"] == "dispatch:ctx_w"


async def test_first_line_is_cut_at_200_characters(env):
    await env.post("run:run_a", "longa", type="worker_done", body="a" * 500)
    await wait_until(lambda: env.send_states() == ["delivered"])

    [live] = live_users(env)
    assert live["origin"]["messages"][0]["first_line"] == "a" * 200


async def test_batch_origin_lists_all_messages(env):
    first = env.post_quietly("run:run_a", "um")
    second = env.post_quietly("run:run_a", "dois")
    third = env.post_quietly("run:run_a", "tres")

    await env.service.delivery.deliver(COORD)
    await wait_until(lambda: env.send_states() == ["delivered"] * 3)
    [card] = env.sent()

    for origin in (live_users(env)[0]["origin"], reload(env, card)["origin"]):
        assert origin["pointer"] is False
        assert [m["id"] for m in origin["messages"]] == [first["id"], second["id"], third["id"]]
        assert [m["subject"] for m in origin["messages"]] == ["um", "dois", "tres"]


async def test_pointer_origin(env):
    message = await env.post("run:run_a", "enorme", body="x" * (300 * 1024))
    await wait_until(lambda: env.send_states() == ["delivered"])
    [card] = env.sent()
    assert card == texts.POINTER.format(message_id=message["id"], run_flag=" --run run_a")

    for origin in (live_users(env)[0]["origin"], reload(env, card)["origin"]):
        assert origin["pointer"] is True
        assert [m["id"] for m in origin["messages"]] == [message["id"]]


async def test_person_text_equal_to_banner_has_no_origin(env):
    """The person writes to C the very text of a card delivered to D: C's item has no origin."""
    await env.post("dispatch:ctx_w", "Mude", from_address="run:run_a", type="handoff")
    await wait_until(lambda: env.send_states(WORKER) == ["delivered"])
    [card] = env.sent(WORKER)
    assert live_users(env, WORKER)[0]["origin"]["kind"] == "orchestration"

    assert reload(env, card, session_id=OTHER)["origin"] is None
    assert reload(env, card, session_id=COORD)["origin"] is None


async def test_text_the_person_wrote_has_no_origin_live_or_reloaded(env):
    await env.sessions.send(COORD, "uma pergunta qualquer")
    await quiet(env)

    [live] = live_users(env)
    assert live["origin"] is None
    assert reload(env, "uma pergunta qualquer")["origin"] is None


async def test_same_card_text_twice(env):
    """The same text handed over twice to one conversation: both have the origin."""
    await env.post("run:run_a", "Parsing done", type="worker_done")
    await wait_until(lambda: env.send_states() == ["delivered"])
    await quiet(env)
    [card] = env.sent()

    builder = ConversationBuilder(origin_snapshot=lambda: env.resolver.snapshot(COORD))
    builder.load_history([user_entry(card), user_entry("outra coisa"), user_entry(card)])
    users = builder.snapshot()
    assert users[0]["origin"] is not None
    assert users[0]["origin"] == users[2]["origin"]
    assert users[1]["origin"] is None


async def test_a_card_not_yet_taken_has_no_origin(env):
    """Only a send that reached the chat (or is in doubt) marks the text: not a queued one."""
    message = env.post_quietly("run:run_a", "ainda na fila")
    with closing(env.conn()) as conn:
        [row] = conn.execute("SELECT operation_id FROM orch_chat_sends").fetchall()
        conn.execute("UPDATE orch_chat_sends SET card_sha256 = ?", (card_sha("texto"),))
        conn.commit()
        assert env.resolver.resolve(COORD, "texto") is None
        with db.transaction(conn):
            mark_chat_send(conn, row["operation_id"], "offered")
        assert env.resolver.resolve(COORD, "texto")["messages"][0]["id"] == message["id"]
        with db.transaction(conn):
            mark_chat_send(conn, row["operation_id"], "retracted")
        assert env.resolver.resolve(COORD, "texto") is None


async def test_the_card_hash_is_saved_when_the_card_is_offered(env):
    await env.post("run:run_a", "Parsing done", type="worker_done")
    await wait_until(lambda: env.send_states() == ["delivered"])
    [card] = env.sent()

    [row] = env.rows("SELECT card_sha256 FROM orch_chat_sends")
    assert row["card_sha256"] == card_sha(card)


async def test_loading_a_history_reads_the_database_once(env, monkeypatch):
    await env.post("run:run_a", "Parsing done", type="worker_done")
    await wait_until(lambda: env.send_states() == ["delivered"])
    await quiet(env)
    [card] = env.sent()

    connects = []
    real_connect = origin_module.db.connect
    monkeypatch.setattr(
        origin_module.db, "connect", lambda *args, **kwargs: connects.append(1) or real_connect(*args, **kwargs)
    )
    entries = [user_entry(card)] + [user_entry(f"mensagem {n}") for n in range(60)]
    builder = ConversationBuilder(origin_snapshot=lambda: env.resolver.snapshot(COORD))
    builder.load_history(entries)

    users = builder.snapshot()
    assert len(users) == 61 and users[0]["origin"] is not None
    assert all(item["origin"] is None for item in users[1:])
    assert len(connects) == 1


async def test_loading_a_session_that_never_got_a_card_still_reads_once(env, monkeypatch):
    connects = []
    real_connect = origin_module.db.connect
    monkeypatch.setattr(
        origin_module.db, "connect", lambda *args, **kwargs: connects.append(1) or real_connect(*args, **kwargs)
    )
    builder = ConversationBuilder(origin_snapshot=lambda: env.resolver.snapshot(OTHER))
    builder.load_history([user_entry(f"mensagem {n}") for n in range(40)])

    assert len(connects) == 1
    assert all(item["origin"] is None for item in builder.snapshot())


async def test_a_session_read_through_the_manager_marks_the_card(env):
    """The real path: the session loads its history from the SDK's messages."""
    await env.post("run:run_a", "Parsing done", type="worker_done")
    await wait_until(lambda: env.send_states() == ["delivered"])
    await quiet(env)
    [card] = env.sent()

    # A conversation the manager has not loaded: it reads its history through the SDK fake.
    env.sessions._sessions.pop(COORD)
    env.sessions._get_session_messages = lambda sid, directory=None, **kw: [
        user_entry(card), user_entry("texto comum"),
    ]
    env.sessions._read_transcript = None
    fresh = env.sessions.get(COORD)
    await fresh.ensure_history()

    users = [item for item in fresh.builder.snapshot() if item["type"] == "user"]
    assert users[0]["origin"]["messages"][0]["type"] == "worker_done"
    assert users[1]["origin"] is None
