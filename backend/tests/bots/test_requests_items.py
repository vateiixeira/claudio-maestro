"""Mail between bots tied to the items (marco 47, Tarefa 12): `--item` on a send, the status that is
recorded on the sender's item instead of delivered, `item add --for/--chat` (the request and the item
made in one transaction), the comment of the maker as mail, and the reconciler of questions that no
one answered. Real conversations on a scripted fake agent; the methods are called as the runtime socket
calls them."""

import asyncio
import json
from contextlib import closing

import pytest
from orchestration.helpers import (
    insert_dispatch,
    insert_run,
    insert_task,
    insert_worker,
)
from orchestration.helpers import insert_message as insert_orch_message

from bots.test_requests import (
    add_worker,
    end_turn,
    notices_of,
    settle,
    two_bots,
    wait_for,
    wait_idle,
)
from bots.test_requests import call as orch_call
from bots.test_requests import refused as orch_refused
from bots.test_rpc import as_session, side_chat
from bots.test_rpc import call as rpc_call
from bots.test_rpc import refused as rpc_refused
from claudio_maestro import db
from claudio_maestro.bots import chats, requests, store, texts
from claudio_maestro.bots import items_texts as T
from claudio_maestro.orchestration import addressing
from claudio_maestro.orchestration.store.messages import queue_chat_send

pytestmark = pytest.mark.anyio


# --- Helpers -----------------------------------------------------------------------------------------


async def make_item(env, session_id: str, title: str = "Pagar a conta", **params) -> dict:
    return await rpc_call(env, as_session(session_id), "bots.items.add", title=title, **params)


async def add_for(env, session_id: str, title: str = "Revisar", **params) -> dict:
    return await make_item(env, session_id, title, **params)


async def refuse_add(env, session_id: str, title: str = "Revisar", **params):
    return await rpc_refused(env, as_session(session_id), "bots.items.add", title=title, **params)


def requests_of(env) -> list[dict]:
    """The requests in the order they were written (two in one second share a `created_at`)."""
    return env.rows("SELECT * FROM bot_requests ORDER BY rowid")


def events_of(env, number: int) -> list[dict]:
    return env.rows(
        "SELECT e.* FROM bot_item_events e JOIN bot_items i ON i.uid = e.item_uid"
        " WHERE i.number = ? ORDER BY e.id",
        number,
    )


def count(env, table: str) -> int:
    return env.rows(f"SELECT COUNT(*) AS n FROM {table}")[0]["n"]


def snapshot(env) -> tuple[int, int, int]:
    """What a refusal must leave as it was: the items, the requests and the messages."""
    return count(env, "bot_items"), count(env, "bot_requests"), count(env, "orch_messages")


def item_row(env, number: int) -> dict:
    return env.rows("SELECT * FROM bot_items WHERE number = ?", number)[0]


# --- --item on a send --------------------------------------------------------------------------------


async def test_item_addressing(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    side = side_chat(env, ana, "Lateral")
    await make_item(env, ana.chat_session_id, "Da casa")  # 1: Ana's Home Chat
    await make_item(env, side, "Do lateral")  # 2: Ana's side chat
    await make_item(env, bia.chat_session_id, "Da Bia")  # 3: Bia's

    # `--item n` lands in the chat that owns the item (the Home Chat for item 1, the side chat for 2).
    await orch_call(env, "send", bia.chat_session_id, to="bot:ana", item="2", type="question", subject="Sobre o lateral")
    assert requests_of(env)[-1]["to_session_id"] == side
    await orch_call(env, "send", bia.chat_session_id, to="bot:ana", item="1", type="handoff", subject="Sobre a casa")
    assert requests_of(env)[-1]["to_session_id"] == ana.chat_session_id

    # An item of another bot, and one that does not exist.
    error = await orch_refused(env, bia.chat_session_id, to="bot:ana", item="3", type="question", subject="s")
    assert (error.code, error.message) == ("invalid_argument", T.REQUEST_ITEM_OTHER_BOT.format(n=3, bot="Ana"))
    error = await orch_refused(env, bia.chat_session_id, to="bot:ana", item="99", type="question", subject="s")
    assert (error.code, error.message) == ("not_found", T.ITEM_NOT_FOUND.format(n=99))
    # Not both an item and a chat.
    error = await orch_refused(
        env, bia.chat_session_id, to="bot:ana", item="1", chat=f"chat:{side}", type="question", subject="s"
    )
    assert (error.code, error.message) == ("invalid_argument", texts.REQUEST_CHAT_AND_ITEM)
    assert len(requests_of(env)) == 2

    # A chat that was closed: the request goes to the Home Chat, as the item's own mail does.
    await env.sessions.update(side, finished=True)
    await orch_call(env, "send", bia.chat_session_id, to="bot:ana", item="2", type="question", subject="De novo")
    assert requests_of(env)[-1]["to_session_id"] == ana.chat_session_id
    hold.release_all()


# --- The status that is recorded ---------------------------------------------------------------------


async def test_status_recorded_on_sender_item(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    me = bia.chat_session_id

    async def status(session=me, **params):
        return await orch_call(env, "send", session, to="bot:ana", type="status", subject="Parei no deploy", **params)

    async def refused(session=me, to="bot:ana", **params):
        error = await orch_refused(env, session, to=to, type="status", subject="s", **params)
        return error.code, error.message

    # Rule 3 with no item at all: nothing is sent, and the refusal says why.
    before = snapshot(env)
    assert await refused() == ("invalid_argument", T.STATUS_NONE)
    assert snapshot(env) == before

    # Rule 3: the one open item of the chat takes it.
    await make_item(env, me, "Subir o deploy")  # 1
    receipt = await status(body="Falta aprovar")
    assert receipt == {
        "recorded": {"item": 1, "bot": "Bia"}, "messages": [], "recipients": 0,
        "next": T.STATUS_RECORDED.format(n=1, reader="Ana"),
    }
    [comment] = [e for e in events_of(env, 1) if e["kind"] == "commented"]
    assert json.loads(comment["actor"]) == {"kind": "maestro", "why": "bot-status"}
    assert json.loads(comment["data"]) == {
        "text": T.STATUS_COMMENT.format(sender="Bia", target="Ana", subject="Parei no deploy") + "\n\nFalta aprovar"
    }
    assert comment["mail"] is None  # it wakes nobody
    assert item_row(env, 1)["version"] == 2  # made + commented
    assert (requests_of(env), snapshot(env)[2]) == ([], before[2])
    # Without a body there is no blank line after the subject.
    await status()
    last = [e for e in events_of(env, 1) if e["kind"] == "commented"][-1]
    assert json.loads(last["data"])["text"] == T.STATUS_COMMENT.format(sender="Bia", target="Ana", subject="Parei no deploy")

    # Rule 3 with several: a refusal that lists them, and nothing is recorded.
    await make_item(env, me, "Rever o PR")  # 2
    events = len(events_of(env, 1)) + len(events_of(env, 2))
    assert await refused() == (
        "invalid_argument",
        T.STATUS_SEVERAL.format(list="1 (Subir o deploy), 2 (Rever o PR)"),
    )
    assert len(events_of(env, 1)) + len(events_of(env, 2)) == events

    # Rule 1: `--item` picks one of them.
    receipt = await status(item="2")
    assert receipt["recorded"] == {"item": 2, "bot": "Bia"}
    assert [e["kind"] for e in events_of(env, 2)] == ["made", "commented"]
    # ... and its refusals, as the plan words them.
    assert await refused(item="99") == ("not_found", T.STATUS_ITEM_NOT_FOUND.format(n=99))
    assert await refused(item="abc") == ("not_found", T.STATUS_ITEM_NOT_FOUND.format(n="abc"))
    await rpc_call(env, as_session(me), "bots.items.done", id=1)
    assert await refused(item="1") == (
        "item_closed",
        T.STATUS_ITEM_CLOSED.format(n=1, others=T.STATUS_OPEN_HERE.format(list="2 (Rever o PR)")),
    )
    await rpc_call(env, as_session(me), "bots.items.done", id=2)
    assert await refused(item="2") == ("item_closed", T.STATUS_ITEM_CLOSED.format(n=2, others=""))
    # An item of another bot is no item of the sender's to write on.
    await make_item(env, ana.chat_session_id, "Da Ana")  # 3
    assert await refused(item="3") == ("invalid_argument", T.REQUEST_ITEM_OTHER_BOT.format(n=3, bot="Bia"))
    assert [e["kind"] for e in events_of(env, 3)] == ["made"]
    hold.release_all()


async def test_status_goes_to_the_item_of_the_worker_first(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    me = bia.chat_session_id
    worker = add_worker(env, me)
    await make_item(env, me, "Um")  # 1
    await make_item(env, me, "Dois")  # 2
    await make_item(env, me, "Três")  # 3
    await rpc_call(env, as_session(me), "bots.items.link", id=2, refs=["dispatch:ctx_w"])

    # Rule 2: the open item the worker is linked to, though the chat has three.
    receipt = await orch_call(env, "send", worker, to="bot:ana", type="status", subject="Worker pronto")
    assert receipt["recorded"] == {"item": 2, "bot": "Bia"}
    assert [e["kind"] for e in events_of(env, 2)] == ["made", "linked", "commented"]
    assert [e["kind"] for e in events_of(env, 1)] == ["made"]
    # Two linked: it does not guess.
    await rpc_call(env, as_session(me), "bots.items.link", id=3, refs=["dispatch:ctx_w"])
    error = await orch_refused(env, worker, to="bot:ana", type="status", subject="s")
    assert (error.code, error.message) == ("invalid_argument", T.STATUS_SEVERAL.format(list="2 (Dois), 3 (Três)"))
    # `--item` still wins.
    receipt = await orch_call(env, "send", worker, to="bot:ana", type="status", subject="s", item="1")
    assert receipt["recorded"]["item"] == 1
    # A linked item that closed is no longer one: the chat's open items decide.
    await rpc_call(env, as_session(me), "bots.items.done", id=2)
    await rpc_call(env, as_session(me), "bots.items.done", id=3)
    receipt = await orch_call(env, "send", worker, to="bot:ana", type="status", subject="s")
    assert receipt["recorded"]["item"] == 1
    hold.release_all()


async def test_status_shows_only_six_candidates(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    me = bia.chat_session_id
    for number in range(1, 9):
        await make_item(env, me, f"Item {number}")
    error = await orch_refused(env, me, to="bot:ana", type="status", subject="s")
    entries = ", ".join(T.STATUS_LIST_ENTRY.format(n=n, title=f"Item {n}") for n in range(1, 7))
    assert error.message == T.STATUS_SEVERAL.format(list=entries + T.STATUS_LIST_SHOWN.format(shown=6, total=8))
    # The closed-item refusal lists the same way.
    await rpc_call(env, as_session(me), "bots.items.done", id=1)
    error = await orch_refused(env, me, to="bot:ana", type="status", subject="s", item="1")
    assert error.message.endswith(
        T.STATUS_OPEN_HERE.format(
            list=", ".join(T.STATUS_LIST_ENTRY.format(n=n, title=f"Item {n}") for n in range(2, 8))
            + T.STATUS_LIST_SHOWN.format(shown=6, total=7)
        )
    )
    hold.release_all()


async def test_status_to_the_bots_own_other_chat_names_it(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    me = bia.chat_session_id
    side = side_chat(env, bia, "Lateral")
    await make_item(env, me, "Da casa")
    receipt = await orch_call(
        env, "send", me, to="bot:bia", chat=f"chat:{side}", type="status", subject="Aviso"
    )
    assert receipt["recorded"] == {"item": 1, "bot": "Bia"}
    assert receipt["next"] == T.STATUS_RECORDED.format(n=1, reader=T.STATUS_READER_SELF)
    # The chat it sends from is still refused, and the rest of the request's checks still apply.
    error = await orch_refused(env, me, to="bot:bia", type="status", subject="s")
    assert (error.code, error.message) == ("bot_self", texts.REQUEST_SELF)
    await env.service.set_paused(ana.id, True)
    error = await orch_refused(env, me, to="bot:ana", type="status", subject="s")
    assert error.code == "bot_paused"
    error = await orch_refused(env, me, to="bot:fantasma", type="status", subject="s")
    assert error.code == "bot_not_found"
    assert requests_of(env) == []
    hold.release_all()


async def test_status_from_someone_who_is_no_bot_is_delivered(bot_env):
    env = bot_env
    hold, (ana,) = await two_bots(bot_env, "Ana")
    plain = env.regular_session()
    receipt = await orch_call(env, "send", plain, to="bot:ana", type="status", subject="Para sua informação")
    assert receipt["next"] == texts.REQUEST_SENT["status"].format(bot="Ana")
    [row] = requests_of(env)
    assert (row["type"], row["from_bot_id"], row["to_session_id"]) == ("status", None, ana.chat_session_id)
    sent = (await env.sent(ana.chat_session_id, 2))[1]
    assert "(status)" in sent and "Para sua informação" in sent
    assert count(env, "bot_items") == 0
    hold.release_all()


async def test_a_refused_status_makes_no_home_chat(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    with closing(env.conn()) as conn, conn:
        conn.execute("UPDATE bots SET chat_session_id = NULL WHERE id = ?", (ana.id,))
    sessions_before = count(env, "sessions")
    error = await orch_refused(env, bia.chat_session_id, to="bot:ana", type="status", subject="s")
    assert (error.code, error.message) == ("invalid_argument", T.STATUS_NONE)
    # A status recorded needs no chat of the bot it is about: none is made for it either.
    await make_item(env, bia.chat_session_id, "Da Bia")
    receipt = await orch_call(env, "send", bia.chat_session_id, to="bot:ana", type="status", subject="s")
    assert receipt["recorded"]["item"] == 1
    assert count(env, "sessions") == sessions_before
    assert env.rows("SELECT chat_session_id FROM bots WHERE id = ?", ana.id)[0]["chat_session_id"] is None
    hold.release_all()


# --- item add --for / --chat ---------------------------------------------------------------------------


async def test_add_for_creates_request_and_item(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    made = await add_for(
        env, ana.chat_session_id, "Revisar o PR", doneMeans="PR revisado", **{"for": "bot:bia"}
    )
    assert made["item"]["number"] == 1 and made["item"]["owner"]["name"] == "Bia"
    assert made["for"] == "Bia"
    assert made["short"].startswith("item 1 · Planned · para Bia · Revisar o PR · Home Chat")
    row = item_row(env, 1)
    assert (row["owner_bot_id"], row["chat_id"]) == (bia.id, bia.chat_session_id)
    assert json.loads(row["made_by"]) == {"botId": ana.id, "chatId": ana.chat_session_id}
    [made_event] = events_of(env, 1)
    assert json.loads(made_event["actor"]) == {"kind": "bot", "botId": ana.id, "chatId": ana.chat_session_id}

    # The request is a handoff from the creator's chat, under the id the uid makes.
    [request] = requests_of(env)
    assert request["message_id"] == "msg_item_" + row["uid"].replace("-", "")
    assert (request["type"], request["from_bot_id"], request["from_worker"], request["to_bot_id"]) == (
        "handoff", ana.id, 0, bia.id,
    )
    assert request["to_session_id"] == bia.chat_session_id
    assert request["subject"] == T.REQUEST_MAIL_SUBJECT.format(title="Revisar o PR")
    [message] = env.rows("SELECT * FROM orch_messages WHERE id = ?", request["message_id"])
    assert message["to_address"] == addressing.session_address(bia.chat_session_id)
    assert message["from_address"] == addressing.session_address(ana.chat_session_id)
    assert message["body"] == "\n".join([
        T.REQUEST_MAIL_BODY.format(title="Revisar o PR"),
        T.REQUEST_MAIL_DONE_MEANS.format(done_means="PR revisado"),
        T.REQUEST_MAIL_NEXT.format(uid=row["uid"]),
    ])
    sent = (await env.sent(bia.chat_session_id, 2))[1]
    assert "Item novo: Revisar o PR" in sent and f"maestro bot item show {row['uid']}" in sent
    assert "(handoff)" in sent
    # The receiving bot reads it by the uid, and it is what the uid names.
    shown = await rpc_call(env, as_session(bia.chat_session_id), "bots.items.show", id=row["uid"])
    assert shown["item"]["number"] == 1
    # The request stands as any handoff: the sender is told when the bot ends the turn without a reply.
    await wait_for(lambda: requests_of(env)[0]["state"] == "unanswered", "the request to end")
    hold.release_all()


async def test_add_for_with_a_chat_and_chat_alone(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    bia_side = side_chat(env, bia, "Lateral da Bia")
    ana_side = side_chat(env, ana, "Lateral da Ana")
    # For another bot, in a chat of its own.
    await add_for(env, ana.chat_session_id, "Para a lateral", **{"for": "bot:bia", "chat": f"chat:{bia_side}"})
    assert item_row(env, 1)["chat_id"] == bia_side
    assert requests_of(env)[-1]["to_session_id"] == bia_side
    # `--chat` alone: another chat of the same bot, and the line does not say `para`.
    made = await add_for(env, ana.chat_session_id, "Para a outra", chat=f"chat:{ana_side}")
    assert made["short"].startswith("item 2 · Planned · Para a outra · chat:")
    row = item_row(env, 2)
    assert (row["owner_bot_id"], row["chat_id"]) == (ana.id, ana_side)
    assert json.loads(row["made_by"]) == {"botId": ana.id, "chatId": ana.chat_session_id}
    request = requests_of(env)[-1]
    assert (request["from_bot_id"], request["to_bot_id"], request["to_session_id"]) == (ana.id, ana.id, ana_side)
    # The bare id names a chat too, and a chat that was closed lands in the Home Chat, as mail does.
    other_side = side_chat(env, ana, "Outra")
    await env.sessions.update(ana_side, finished=True)
    await add_for(env, other_side, "Fechada", chat=ana_side)
    assert item_row(env, 3)["chat_id"] == ana.chat_session_id
    assert requests_of(env)[-1]["to_session_id"] == ana.chat_session_id
    hold.release_all()


async def test_refused_for_makes_no_item(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    me = ana.chat_session_id
    before = snapshot(env)

    async def refusal(**params) -> tuple[str, str]:
        error = await refuse_add(env, me, **params)
        assert snapshot(env) == before, params
        return error.code, error.message

    assert (await refusal(**{"for": "bot:fantasma"}))[0] == "bot_not_found"
    assert await refusal(**{"for": "bot:"}) == ("invalid_argument", T.ITEM_FOR_FLAG)
    assert (await refusal(**{"for": "fantasma"}))[0] == "bot_not_found"
    assert await refusal(chat="new") == ("invalid_argument", T.ITEM_CHAT_NEW)
    assert await refusal(**{"for": "bot:bia", "chat": "new"}) == ("invalid_argument", T.ITEM_CHAT_NEW)
    assert (await refusal(**{"for": "bot:bia", "chat": "chat:nao-existe"}))[0] == "bot_chat_not_found"
    # A chat of the other bot is no chat of the bot named.
    assert (await refusal(**{"for": "bot:bia", "chat": f"chat:{me}"}))[0] == "bot_chat_not_found"
    # The chat it writes from.
    assert await refusal(chat=f"chat:{me}") == ("bot_self", texts.REQUEST_SELF)
    await env.service.set_paused(bia.id, True)
    assert (await refusal(**{"for": "bot:bia"}))[0] == "bot_paused"
    await env.service.set_paused(bia.id, False)
    with closing(env.conn()) as conn, conn:
        store.save_bots_settings(conn, {"enabled": False})
    assert (await refusal(**{"for": "bot:bia"}))[0] == "bots_disabled"
    with closing(env.conn()) as conn, conn:
        store.save_bots_settings(conn, {"enabled": True})
    # A title that is too long is refused before the request is written.
    assert (await refusal(title="x" * 201, **{"for": "bot:bia"}))[0] == "invalid_argument"
    # The number was not spent: the next item is the first.
    made = await add_for(env, me, "Agora vai", **{"for": "bot:bia"})
    assert made["item"]["number"] == 1
    hold.release_all()


async def test_for_needs_a_bots_own_chat(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    plain = env.regular_session()
    error = await refuse_add(env, plain, **{"for": "bot:bia"})
    assert (error.code, error.message) == ("forbidden", T.WRITER_ONLY_CHAT)
    worker = add_worker(env, ana.chat_session_id)
    error = await refuse_add(env, worker, **{"for": "bot:bia"})
    assert (error.code, error.message) == ("forbidden", T.WRITER_ONLY_CHAT)
    assert snapshot(env)[:2] == (0, 0)
    hold.release_all()


# --- The comment of the maker --------------------------------------------------------------------------


async def test_maker_comment_mail(bot_env):
    env = bot_env
    hold, (ana, bia, cris) = await two_bots(bot_env, "Ana", "Bia", "Cris")
    await add_for(env, ana.chat_session_id, "Revisar o PR", **{"for": "bot:bia"})
    uid = item_row(env, 1)["uid"]
    await wait_for(lambda: requests_of(env)[0]["state"] == "unanswered", "the first request to end")
    await settle(env)
    owed_before = count(env, "bot_item_events")

    answer = await rpc_call(
        env, as_session(ana.chat_session_id), "bots.items.comment", id=1, text="O escopo mudou"
    )
    assert answer["short"].startswith("item 1 ·")
    [comment] = [e for e in events_of(env, 1) if e["kind"] == "commented"]
    assert json.loads(comment["actor"]) == {"kind": "bot", "botId": ana.id, "chatId": ana.chat_session_id}
    assert comment["mail"] is None and count(env, "bot_item_events") == owed_before + 1
    # It travels as a status request to the chat of the item, carrying what the maker said.
    request = requests_of(env)[-1]
    assert (request["type"], request["from_bot_id"], request["to_bot_id"], request["to_session_id"]) == (
        "status", ana.id, bia.id, bia.chat_session_id,
    )
    assert request["subject"] == T.MAKER_MAIL_SUBJECT.format(maker="Ana", n=1, title="Revisar o PR")
    [message] = env.rows("SELECT * FROM orch_messages WHERE id = ?", request["message_id"])
    assert message["type"] == "status"
    assert message["body"] == "\n".join([
        T.MAKER_MAIL_HEAD.format(maker="Ana", n=1, title="Revisar o PR"),
        texts.fence("O escopo mudou"),
        "",
        T.MAKER_MAIL_NEXT.format(n=1),
    ])
    sent = (await env.sent(bia.chat_session_id, 3))[2]
    assert "O escopo mudou" in sent and "maestro bot item show 1" in sent and "(status)" in sent
    assert uid  # the item is the one the first request named

    # The owner commenting on its own item owes nobody; a bot that is not the maker may not.
    await rpc_call(env, as_session(bia.chat_session_id), "bots.items.comment", id=1, text="Feito aqui")
    error = await rpc_refused(env, as_session(cris.chat_session_id), "bots.items.comment", id=1, text="oi")
    assert (error.code, error.message) == ("not_owner", T.OTHER_COMMENT.format(n=1))
    assert len([r for r in requests_of(env) if r["type"] == "status"]) == 1

    # A bot that is paused takes no mail, so the comment is refused as a request is, and not posted.
    await env.service.set_paused(bia.id, True)
    kinds = len(events_of(env, 1))
    error = await rpc_refused(env, as_session(ana.chat_session_id), "bots.items.comment", id=1, text="de novo")
    assert error.code == "bot_paused"
    assert len(events_of(env, 1)) == kinds
    hold.release_all()


async def test_maker_comment_with_images_names_their_paths(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    await add_for(env, ana.chat_session_id, "Com imagem", **{"for": "bot:bia"})
    from bots.test_rpc_items import PNG, upload  # noqa: PLC0415

    uploaded = await upload(env, ana.chat_session_id, "tela.png", PNG, image=True)
    await rpc_call(
        env, as_session(ana.chat_session_id), "bots.items.comment", id=1, text="Veja", files=[uploaded]
    )
    [comment] = [e for e in events_of(env, 1) if e["kind"] == "commented"]
    path = json.loads(comment["data"])["images"][0]["path"]
    request = requests_of(env)[-1]
    [message] = env.rows("SELECT body FROM orch_messages WHERE id = ?", request["message_id"])
    assert T.MAIL_IMAGES_PATH_ONE.format(list=f'"{path}"') in message["body"]
    hold.release_all()


# --- The reconciler of questions -----------------------------------------------------------------------


async def test_question_unanswered_when_idle(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    receipt = await orch_call(env, "send", bia.chat_session_id, to="bot:ana", type="question", subject="Pergunta leve")
    # The turn that read it ends without a reply and nothing else would wake Ana: it is unanswered.
    await wait_for(lambda: requests_of(env)[0]["state"] == "unanswered", "the question to end")
    await settle(env)
    row = requests_of(env)[0]
    assert (row["reason"], row["settled_at"] is not None) == ("ended", True)
    [notice] = notices_of(env)
    assert notice["to_address"] == addressing.session_address(bia.chat_session_id)
    assert notice["body"] == texts.REQUEST_QUESTION_UNANSWERED.format(
        bot="Ana", to_your="à sua pergunta", who=texts.ASKER_OWNER
    )
    assert notice["reply_to"] == receipt["messageId"] and notice["type"] == "status"
    # Told once, however many turns end afterwards.
    await end_turn(env, ana.chat_session_id)
    await end_turn(env, ana.chat_session_id)
    assert len(notices_of(env)) == 1
    # A late reply still lands: the question becomes answered.
    await orch_call(env, "reply", ana.chat_session_id, id=receipt["messageId"], body="é o 42")
    assert requests_of(env)[0]["state"] == "answered"
    hold.release_all()


async def test_question_open_while_worker_runs(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    add_worker(env, ana.chat_session_id, "ctx_ana")
    await orch_call(env, "send", bia.chat_session_id, to="bot:ana", type="question", subject="Pergunta segura")
    await hold.reached()
    hold.release_all()
    await wait_idle(env, ana.chat_session_id)
    await settle(env)
    # Ana's worker still runs: its report wakes her, so the question stays read and nobody is told.
    assert requests_of(env)[0]["state"] == "read" and notices_of(env) == []
    await end_turn(env, ana.chat_session_id)
    assert requests_of(env)[0]["state"] == "read" and notices_of(env) == []
    # Once it is done, the next idle edge decides it.
    with closing(env.conn()) as conn, conn:
        conn.execute("UPDATE orch_dispatches SET status = 'completed'")
    await end_turn(env, ana.chat_session_id)
    assert requests_of(env)[0]["state"] == "unanswered"
    assert len(notices_of(env)) == 1


async def test_question_open_while_a_turn_runs_or_the_person_waits(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    add_worker(env, ana.chat_session_id, "ctx_ana")
    await orch_call(env, "send", bia.chat_session_id, to="bot:ana", type="question", subject="Pergunta segura")
    await hold.reached()
    hold.release_all()
    await wait_idle(env, ana.chat_session_id)
    await settle(env)
    with closing(env.conn()) as conn, conn:
        conn.execute("UPDATE orch_dispatches SET status = 'completed'")
    chat = ana.chat_session_id
    # The person's message holds the chat back.
    env.service._owed.add(chat)
    await env.service.reconcile_questions()
    assert requests_of(env)[0]["state"] == "read" and notices_of(env) == []
    env.service._owed.discard(chat)
    env.service._reserved[chat] = 1
    await env.service.reconcile_questions()
    assert requests_of(env)[0]["state"] == "read"
    env.service._reserved.pop(chat)
    # A turn in progress holds it too.
    await env.sessions.send(chat, "de novo segura")
    await hold.reached(2)
    await env.service.reconcile_questions()
    assert requests_of(env)[0]["state"] == "read" and notices_of(env) == []
    hold.release_all()
    await wait_idle(env, chat)
    await settle(env)
    assert requests_of(env)[0]["state"] == "unanswered"
    assert len(notices_of(env)) == 1


async def test_question_open_while_a_card_waits_for_the_chat(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    chat = ana.chat_session_id
    with closing(env.conn()) as conn, conn:
        conn.execute(
            "INSERT INTO bot_requests (message_id, run_id, from_address, from_session_id, from_bot_id,"
            " from_worker, to_bot_id, to_bot_name, to_session_id, type, subject, state, created_at)"
            " VALUES ('msg_q', NULL, ?, ?, ?, 0, ?, 'Ana', ?, 'question', 'Pergunta', 'read', 1)",
            (addressing.session_address(bia.chat_session_id), bia.chat_session_id, bia.id, ana.id, chat),
        )
        insert_run(conn, "run_x")
        insert_orch_message(conn, "msg_other", "run_x", to_address=addressing.session_address(chat))
        card = queue_chat_send(conn, addressing.session_address(chat), "msg_other", chat)

    def reconcile() -> list[dict]:
        with closing(env.conn()) as conn, db.transaction(conn):
            return requests.reconcile_questions(conn, [chat], now=10, clock=lambda: 10.0)

    # A card queued for the chat will wake it.
    assert reconcile() == [] and requests_of(env)[0]["state"] == "read"
    with closing(env.conn()) as conn, conn:
        conn.execute("UPDATE orch_chat_sends SET state = 'offered' WHERE operation_id = ?", (card,))
    assert reconcile() == [] and requests_of(env)[0]["state"] == "read"
    # A card whose message was read another way is stale: it wakes nobody.
    with closing(env.conn()) as conn, conn:
        conn.execute("UPDATE orch_messages SET read = 1 WHERE id = 'msg_other'")
    [notice] = reconcile()
    assert notice["body"] == texts.REQUEST_QUESTION_UNANSWERED.format(
        bot="Ana", to_your="à sua pergunta", who=texts.ASKER_OWNER
    )
    assert requests_of(env)[0]["state"] == "unanswered"
    assert reconcile() == []  # decided once
    hold.release_all()


async def test_reconciler_leaves_other_requests_and_other_chats_alone(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    plain = env.regular_session()
    await orch_call(env, "send", plain, to="bot:ana", type="status", subject="Só informo")
    await wait_for(lambda: requests_of(env)[0]["state"] == "read", "the status to be read")
    await wait_idle(env, ana.chat_session_id)
    await settle(env)
    await env.service.reconcile_questions()
    assert [r["state"] for r in requests_of(env)] == ["read"] and notices_of(env) == []
    # A question the chat has not read yet is no one's to decide.
    chat = ana.chat_session_id
    with closing(env.conn()) as conn, conn:
        conn.execute(
            "INSERT INTO bot_requests (message_id, run_id, from_address, from_session_id, from_bot_id,"
            " from_worker, to_bot_id, to_bot_name, to_session_id, type, subject, state, created_at)"
            " VALUES ('msg_open', NULL, 'x', ?, ?, 0, ?, 'Ana', ?, 'question', 'Aberta', 'open', 1)",
            (bia.chat_session_id, bia.id, ana.id, chat),
        )
    await env.service.reconcile_questions()
    assert env.rows("SELECT state FROM bot_requests WHERE message_id = 'msg_open'")[0]["state"] == "open"
    hold.release_all()


async def test_restart_decides_the_questions_left_read(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    add_worker(env, ana.chat_session_id, "ctx_ana")
    await orch_call(env, "send", bia.chat_session_id, to="bot:ana", type="question", subject="Pergunta segura")
    await hold.reached()
    hold.release_all()
    await wait_idle(env, ana.chat_session_id)
    await settle(env)
    assert requests_of(env)[0]["state"] == "read"
    with closing(env.conn()) as conn, conn:
        conn.execute("UPDATE orch_dispatches SET status = 'completed'")
    # The Maestro starts again: what stayed read while the worker ran is decided at once.
    await env.service.start()
    await settle(env)
    assert requests_of(env)[0]["state"] == "unanswered"
    assert len(notices_of(env)) == 1


async def test_reconciler_names_no_bot_chat_that_is_gone(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    assert chats.CHAT_ID_PREFIX == "chat:"
    # No question, no work: nothing reads or writes.
    await env.service.reconcile_questions(ana.chat_session_id)
    await env.service.reconcile_questions("sessao-que-nao-existe")
    assert notices_of(env) == []
    hold.release_all()


# --- Correction round 1 ------------------------------------------------------------------------------------


async def test_a_status_with_item_and_chat_is_refused(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    side = side_chat(env, ana, "Lateral")
    await make_item(env, bia.chat_session_id, "Da Bia")
    events = len(events_of(env, 1))
    error = await orch_refused(
        env, bia.chat_session_id, to="bot:ana", chat=f"chat:{side}", item="1", type="status", subject="s"
    )
    assert (error.code, error.message) == ("invalid_argument", texts.REQUEST_CHAT_AND_ITEM)
    assert len(events_of(env, 1)) == events
    hold.release_all()


def _read_question(env, ana, bia, chat: str | None = None, message_id: str = "msg_q") -> str:
    """A question Bia asked Ana's chat that the chat read and did not answer."""
    chat = chat or ana.chat_session_id
    with closing(env.conn()) as conn, conn:
        conn.execute(
            "INSERT INTO bot_requests (message_id, run_id, from_address, from_session_id, from_bot_id,"
            " from_worker, to_bot_id, to_bot_name, to_session_id, type, subject, state, created_at)"
            " VALUES (?, NULL, ?, ?, ?, 0, ?, 'Ana', ?, 'question', 'Pergunta', 'read', 1)",
            (message_id, addressing.session_address(bia.chat_session_id), bia.chat_session_id, bia.id, ana.id, chat),
        )
    return chat


async def test_the_reconciler_checks_again_inside_the_write(bot_env, monkeypatch):
    from claudio_maestro.bots import turn_context, turns  # noqa: PLC0415

    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    chat = _read_question(env, ana, bia)

    def reconcile() -> list[dict]:
        with closing(env.conn()) as conn, db.transaction(conn):
            return requests.reconcile_questions(conn, [chat], now=10, clock=lambda: 10.0)

    # A turn opened since the chat was seen idle: it may answer the question.
    with closing(env.conn()) as conn, conn:
        turn = turns.open_turn(conn, chat, turns.start_of("owner", None, None), 5.0)
    assert turn is not None
    assert reconcile() == [] and requests_of(env)[0]["state"] == "read"
    with closing(env.conn()) as conn, conn:
        turns.delete(conn, turn.id)
        # A message held for the chat, about to go.
        turn_context.hold(conn, ana.id, chat, {"x": 1}, 5.0)
    assert reconcile() == [] and requests_of(env)[0]["state"] == "read"
    with closing(env.conn()) as conn, conn:
        turn_context.hold(conn, ana.id, chat, {}, 5.0)
    assert len(reconcile()) == 1 and requests_of(env)[0]["state"] == "unanswered"

    # The same through the service: a turn starts between the look at the loop and the write.
    chat2 = _read_question(env, ana, bia, ana.chat_session_id, "msg_q2")
    real = env.sessions.mail_state

    async def racing(session_id, **kwargs):
        state = await real(session_id, **kwargs)
        with closing(env.conn()) as conn, conn:
            turns.open_turn(conn, session_id, turns.start_of("owner", None, None), 6.0)
        return state

    monkeypatch.setattr(env.sessions, "mail_state", racing)
    await env.service.reconcile_questions(chat2)
    assert env.rows("SELECT state FROM bot_requests WHERE message_id = 'msg_q2'")[0]["state"] == "read"
    hold.release_all()


async def test_maker_comment_on_an_item_of_a_closed_chat_is_refused(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    bia_side = side_chat(env, bia, "Lateral da Bia")
    await add_for(env, ana.chat_session_id, "Para a lateral", **{"for": "bot:bia", "chat": f"chat:{bia_side}"})
    await wait_for(lambda: requests_of(env)[0]["state"] == "unanswered", "the first request to end")
    await settle(env)
    await env.sessions.update(bia_side, finished=True)
    kinds, requests_before = len(events_of(env, 1)), len(requests_of(env))
    error = await rpc_refused(env, as_session(ana.chat_session_id), "bots.items.comment", id=1, text="oi")
    assert (error.code, error.message) == ("item_closed", T.MAKER_CHAT_CLOSED.format(n=1, bot="Bia"))
    # Nothing was posted and nothing went to the Home Chat.
    assert len(events_of(env, 1)) == kinds and len(requests_of(env)) == requests_before
    hold.release_all()


async def test_a_status_over_the_text_limit_is_refused_not_cut(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    me = bia.chat_session_id
    await make_item(env, me, "Subir o deploy")
    body = "x" * 9000
    comment = T.STATUS_COMMENT.format(sender="Bia", target="Ana", subject="Parei") + "\n\n" + body
    error = await orch_refused(env, me, to="bot:ana", type="status", subject="Parei", body=body)
    assert (error.code, error.message) == (
        "invalid_argument", T.FIELD_TOO_LONG.format(field="text", n=len(comment), limit=8000)
    )
    assert [e["kind"] for e in events_of(env, 1)] == ["made"]
    hold.release_all()


async def test_add_for_makes_the_home_chat_the_bot_lacks(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    with closing(env.conn()) as conn, conn:
        conn.execute("UPDATE bots SET chat_session_id = NULL WHERE id = ?", (bia.id,))
    # A refusal makes no chat.
    error = await refuse_add(env, ana.chat_session_id, "x" * 201, **{"for": "bot:bia"})
    assert error.code == "invalid_argument"
    assert env.rows("SELECT chat_session_id FROM bots WHERE id = ?", bia.id)[0]["chat_session_id"] is None
    made = await add_for(env, ana.chat_session_id, "Para a Bia", **{"for": "bot:bia"})
    home = env.rows("SELECT chat_session_id FROM bots WHERE id = ?", bia.id)[0]["chat_session_id"]
    assert home and item_row(env, 1)["chat_id"] == home
    assert made["item"]["owner"]["name"] == "Bia"
    hold.release_all()


async def test_add_for_makes_no_home_chat_it_will_not_need(bot_env, monkeypatch):
    """`--for me` or the bot's own name makes an ordinary item, and a worker in the folder of a bot is
    refused: neither lands a request, so neither makes the Home Chat of the bot it names."""
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    side = side_chat(env, ana, "Lateral")
    with closing(env.conn()) as conn, conn:
        conn.execute("UPDATE bots SET chat_session_id = NULL WHERE id IN (?, ?)", (ana.id, bia.id))
    made_for: list[str] = []
    real = chats.ensure_home_chat

    async def watching(service, bot):
        made_for.append(bot.name)
        return await real(service, bot)

    monkeypatch.setattr(chats, "ensure_home_chat", watching)
    for target in ("me", "bot:ana", "Ana", "bot:me"):
        await add_for(env, side, f"Meu {target}", **{"for": target})
    assert made_for == []
    assert env.rows("SELECT chat_session_id FROM bots WHERE id = ?", ana.id)[0]["chat_session_id"] is None
    assert [item_row(env, n)["chat_id"] for n in (1, 2, 3, 4)] == [side] * 4
    # A worker of the bot (a conversation in its folder, started by one of its chats) writes nothing.
    with closing(env.conn()) as conn, conn:
        insert_run(conn, "run_w")
        insert_task(conn, "task_w", "run_w")
        insert_dispatch(
            conn, "ctx_w", "run_w", "task_w", status="dispatched", assignee_session_id=side,
            creator_session_id=ana.chat_session_id,
        )
        insert_worker(conn, "ctx_w")
    error = await refuse_add(env, side, "Para a Bia", **{"for": "bot:bia"})
    assert error.code == "forbidden"
    assert made_for == []
    assert env.rows("SELECT chat_session_id FROM bots WHERE id = ?", bia.id)[0]["chat_session_id"] is None
    # The same refusal as the write's own (`items.writer`): a conversation that was the assignee of a
    # Dispatch long over, and a worker that a conversation of nobody's bot started.
    over, stray = side_chat(env, ana, "Ex-worker"), side_chat(env, ana, "De um coordenador")
    with closing(env.conn()) as conn, conn:
        insert_run(conn, "run_o")
        insert_task(conn, "task_o", "run_o")
        insert_dispatch(
            conn, "ctx_over", "run_o", "task_o", status="completed", assignee_session_id=over,
            creator_session_id=ana.chat_session_id,
        )
        insert_dispatch(
            conn, "ctx_stray", "run_o", "task_o", status="dispatched", assignee_session_id=stray,
            creator_session_id=env.regular_session(),
        )
        insert_worker(conn, "ctx_over")
        insert_worker(conn, "ctx_stray")
    for chat in (over, stray):
        error = await refuse_add(env, chat, "Para a Bia", **{"for": "bot:bia"})
        assert error.code == "forbidden", chat
    assert made_for == []
    assert env.rows("SELECT chat_session_id FROM bots WHERE id = ?", bia.id)[0]["chat_session_id"] is None
    # What a chat of a bot writes for another bot still makes the Home Chat that bot lacks.
    await add_for(env, side_chat(env, ana, "Outra lateral"), "Para a Bia", **{"for": "bot:bia"})
    assert made_for == ["Bia"]
    hold.release_all()


async def test_for_oneself_is_an_ordinary_item(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    side = side_chat(env, ana, "Lateral")
    # In the chat it is made from, whichever it is: no request, no `para`.
    made = await add_for(env, side, "Meu", **{"for": "bot:ana"})
    assert made["short"].startswith("item 1 · Planned · Meu · chat:")
    assert item_row(env, 1)["chat_id"] == side and item_row(env, 1)["made_by"] is None
    await add_for(env, ana.chat_session_id, "Meu também", **{"for": "me"})
    assert item_row(env, 2)["chat_id"] == ana.chat_session_id
    assert requests_of(env) == []
    # The name alone, with no `bot:`, names a bot too, and `me` with a chat sends to that chat.
    await add_for(env, ana.chat_session_id, "Da Bia", **{"for": "Bia"})
    assert item_row(env, 3)["owner_bot_id"] == bia.id
    await add_for(env, ana.chat_session_id, "Na lateral", **{"for": "me", "chat": f"chat:{side}"})
    assert item_row(env, 4)["chat_id"] == side and requests_of(env)[-1]["to_session_id"] == side
    hold.release_all()


async def test_status_rule_two_looks_at_every_open_item_of_the_bot(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    side = side_chat(env, bia, "Lateral")
    worker = add_worker(env, side)
    await make_item(env, bia.chat_session_id, "Do Home")  # 1, linked to the worker
    await make_item(env, side, "Da lateral")  # 2, the one open item of the chat that started it
    await rpc_call(env, as_session(bia.chat_session_id), "bots.items.link", id=1, refs=["dispatch:ctx_w"])
    receipt = await orch_call(env, "send", worker, to="bot:ana", type="status", subject="Worker pronto")
    assert receipt["recorded"]["item"] == 1
    hold.release_all()


async def test_status_goes_to_the_item_that_woke_the_turn(bot_env):
    env = bot_env
    hold, (ana, bia, cris) = await two_bots(bot_env, "Ana", "Bia", "Cris")
    me = bia.chat_session_id
    await make_item(env, me, "Um")
    await make_item(env, me, "Dois")
    # Ana makes item 3 for Bia; Bia's turn on it is held.
    await add_for(env, ana.chat_session_id, "Revisar segura", **{"for": "bot:bia"})
    await hold.reached()
    # Two other open items and this one: the item that woke the turn is the one the status is about.
    receipt = await orch_call(env, "send", me, to="bot:cris", type="status", subject="Andamento")
    assert receipt["recorded"]["item"] == 3
    # It is no guess once the item is closed: the chat's open items decide again.
    await rpc_call(env, as_session(me), "bots.items.done", id=3)
    error = await orch_refused(env, me, to="bot:cris", type="status", subject="s")
    assert error.message == T.STATUS_SEVERAL.format(list="1 (Um), 2 (Dois)")
    hold.release_all()


def _ask(env, who_asks, who_asked, *, kind="question", message_id="msg_ask", created_at=None, state="read",
         to_session=None, from_session=None) -> None:
    now = int(__import__("time").time()) if created_at is None else created_at
    with closing(env.conn()) as conn, conn:
        conn.execute(
            "INSERT INTO bot_requests (message_id, run_id, from_address, from_session_id, from_bot_id,"
            " from_worker, to_bot_id, to_bot_name, to_session_id, type, subject, state, created_at)"
            " VALUES (?, NULL, 'x', ?, ?, 0, ?, ?, ?, ?, 'Pergunta', ?, ?)",
            (message_id, from_session or who_asks.chat_session_id, who_asks.id, who_asked.id, who_asked.name,
             to_session or who_asked.chat_session_id, kind, state, now),
        )


async def test_a_status_to_a_bot_that_waits_for_an_answer_is_refused(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    me = ana.chat_session_id
    await make_item(env, me, "Do Ana")
    _ask(env, bia, ana, message_id="msg_ask1")
    error = await orch_refused(env, me, to="bot:bia", type="status", subject="s")
    assert (error.code, error.message) == (
        "bot_ask_waiting", T.ASK_WAITING.format(asker="Bia", purpose="question", id="msg_ask1")
    )
    assert [e["kind"] for e in events_of(env, 1)] == ["made"]
    # `--item` of Ana's own item is no other item than the ask's (the ask names none): still refused.
    error = await orch_refused(env, me, to="bot:bia", type="status", subject="s", item="1")
    assert error.code == "bot_ask_waiting"
    # An ask older than a day waits no more; one that was dropped or failed neither.
    with closing(env.conn()) as conn, conn:
        conn.execute("UPDATE bot_requests SET created_at = created_at - 90000")
    assert (await orch_call(env, "send", me, to="bot:bia", type="status", subject="s"))["recorded"]["item"] == 1
    with closing(env.conn()) as conn, conn:
        conn.execute("UPDATE bot_requests SET created_at = created_at + 90000, state = 'dropped'")
    assert (await orch_call(env, "send", me, to="bot:bia", type="status", subject="s"))["recorded"]["item"] == 1
    # A request to another chat of Ana's is not one of this chat.
    with closing(env.conn()) as conn, conn:
        conn.execute("UPDATE bot_requests SET state = 'read', to_session_id = 'outra'")
    assert (await orch_call(env, "send", me, to="bot:bia", type="status", subject="s"))["recorded"]["item"] == 1
    hold.release_all()


async def test_a_waiting_ask_about_an_item_waits_while_the_item_is_open(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    await make_item(env, bia.chat_session_id, "Do Bia")  # 1
    await add_for(env, ana.chat_session_id, "Revisar o PR", **{"for": "bot:bia"})  # 2
    await wait_for(lambda: requests_of(env)[0]["state"] == "unanswered", "the request to end")
    await settle(env)
    me = bia.chat_session_id
    # Bia's status to Ana about the item of the ask answers nothing: refused.
    request = requests_of(env)[0]["message_id"]
    error = await orch_refused(env, me, to="bot:ana", type="status", subject="s", item="2")
    assert (error.code, error.message) == (
        "bot_ask_waiting", T.ASK_WAITING.format(asker="Ana", purpose="handoff", id=request)
    )
    # A status about another item does not answer it.
    assert (await orch_call(env, "send", me, to="bot:ana", type="status", subject="s", item="1"))["recorded"]["item"] == 1
    # Once the item of the ask is closed, the ask waits no more.
    await rpc_call(env, as_session(me), "bots.items.done", id=2)
    assert (await orch_call(env, "send", me, to="bot:ana", type="status", subject="s", item="1"))["recorded"]["item"] == 1
    hold.release_all()


async def test_a_status_to_the_bots_other_chat_that_waits_is_refused(bot_env):
    env = bot_env
    hold, (ana,) = await two_bots(bot_env, "Ana")
    side = side_chat(env, ana, "Lateral")
    await make_item(env, side, "Da lateral")
    # The Home Chat asked the side chat; the side chat may not answer with a status.
    _ask(env, ana, ana, message_id="msg_sib", to_session=side)
    error = await orch_refused(env, side, to="bot:ana", chat=f"chat:{ana.chat_session_id}", type="status", subject="s")
    assert (error.code, error.message) == (
        "bot_ask_waiting", T.ASK_WAITING.format(asker="Ana", purpose="question", id="msg_sib")
    )
    hold.release_all()


async def test_closing_the_chat_that_read_a_question_decides_it(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    side = side_chat(env, ana, "Lateral")
    _read_question(env, ana, bia, side)
    await env.sessions.update(side, finished=True)
    await wait_for(lambda: requests_of(env)[0]["state"] == "unanswered", "the question to end")
    [notice] = notices_of(env)
    assert notice["to_address"] == addressing.session_address(bia.chat_session_id)
    hold.release_all()


async def test_a_closed_chat_still_holds_the_question_while_a_worker_it_started_runs(bot_env):
    """As in the Orca (`linkedWorking`): closing the chat that read the question does not end it
    while the workers the chat started still work; it ends when they finish without an answer."""
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    side = side_chat(env, ana, "Lateral")
    _read_question(env, ana, bia, side)
    add_worker(env, side, "ctx_side")  # still runs: its report would wake a chat nobody reads
    await env.sessions.update(side, finished=True)
    await env.service.reconcile_questions()
    await settle(env)
    assert requests_of(env)[0]["state"] == "read" and notices_of(env) == []
    # The worker ends with no mail: the commit of the orchestration decides it again.
    with closing(env.conn()) as conn, conn:
        conn.execute("UPDATE orch_dispatches SET status = 'completed'")
    await env.orchestration.run(lambda unit: None)
    await wait_for(lambda: requests_of(env)[0]["state"] == "unanswered", "the question to end")
    [notice] = notices_of(env)
    assert notice["to_address"] == addressing.session_address(bia.chat_session_id)
    hold.release_all()


async def test_a_helper_of_a_finished_worker_still_holds_the_question(bot_env):
    """As the Orca's `linkedDispatches`: W1 (started by the closed chat) is over, but the helper W2 it
    started still runs, so the question stays open until W2 is done too."""
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    side = side_chat(env, ana, "Lateral")
    _read_question(env, ana, bia, side)
    w1 = add_worker(env, side, "ctx_w1")
    with closing(env.conn()) as conn, conn:
        insert_dispatch(
            conn, "ctx_w2", "run_ctx_w1", "task_ctx_w1", status="dispatched",
            assignee_session_id=env.regular_session(), creator_session_id=w1, creator_dispatch_id="ctx_w1",
        )
        conn.execute("UPDATE orch_dispatches SET status = 'completed' WHERE id = 'ctx_w1'")
    await env.sessions.update(side, finished=True)
    await env.service.reconcile_questions()
    await settle(env)
    assert requests_of(env)[0]["state"] == "read" and notices_of(env) == []
    with closing(env.conn()) as conn, conn:
        conn.execute("UPDATE orch_dispatches SET status = 'completed' WHERE id = 'ctx_w2'")
    await env.orchestration.run(lambda unit: None)
    await wait_for(lambda: requests_of(env)[0]["state"] == "unanswered", "the question to end")
    hold.release_all()


async def test_the_reconciler_opens_no_write_for_a_question_a_live_worker_holds(bot_env, monkeypatch):
    """Every batch of commits of the orchestration wakes the reconciler. While a worker keeps the
    question the look without the write lock sees it, so no `BEGIN IMMEDIATE` is taken to find out
    again inside the write (which stays, as the guarantee)."""
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    chat = _read_question(env, ana, bia)
    add_worker(env, chat, "ctx_ana")
    await wait_idle(env, chat)
    await settle(env)
    statements: list[str] = []
    real_connect = db.connect

    def traced(path):
        conn = real_connect(path)
        conn.set_trace_callback(statements.append)
        return conn

    monkeypatch.setattr(db, "connect", traced)
    for _ in range(10):
        await env.service.reconcile_questions()
    await env.service.settled()
    assert [text for text in statements if text.startswith("BEGIN")] == []
    assert requests_of(env)[0]["state"] == "read" and notices_of(env) == []
    # Once the worker is gone the same look lets the write through.
    with closing(env.conn()) as conn, conn:
        conn.execute("UPDATE orch_dispatches SET status = 'completed'")
    await env.service.reconcile_questions()
    assert [text for text in statements if text.startswith("BEGIN")] == ["BEGIN IMMEDIATE"]
    assert requests_of(env)[0]["state"] == "unanswered"
    hold.release_all()


async def test_a_worker_that_ends_decides_the_question(bot_env):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    add_worker(env, ana.chat_session_id, "ctx_ana")
    await orch_call(env, "send", bia.chat_session_id, to="bot:ana", type="question", subject="Pergunta segura")
    await hold.reached()
    hold.release_all()
    await wait_idle(env, ana.chat_session_id)
    await settle(env)
    assert requests_of(env)[0]["state"] == "read"
    # The worker ends with no mail: only the orchestration commit says so.
    with closing(env.conn()) as conn, conn:
        conn.execute("UPDATE orch_dispatches SET status = 'completed'")
    await env.orchestration.run(lambda unit: None)
    await wait_for(lambda: requests_of(env)[0]["state"] == "unanswered", "the question to end")
    assert len(notices_of(env)) == 1


# --- Correction round 2: the reconciler never races a close that drops the requests --------------------------


async def test_a_new_home_chat_drops_the_questions_before_the_reconciler_can_end_them(bot_env, monkeypatch):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    old = ana.chat_session_id
    _read_question(env, ana, bia, message_id="msg_read")
    real = env.sessions.close_silently

    async def close_then_reconcile(session_id, **kwargs):
        # The worst moment: the old chat is closed, the new one is not made yet.
        result = await real(session_id, **kwargs)
        await env.service.reconcile_questions(session_id)
        await env.service.reconcile_questions()
        return result

    monkeypatch.setattr(env.sessions, "close_silently", close_then_reconcile)
    await chats.new_home_chat(env.service, ana)
    await settle(env)
    row = env.rows("SELECT state, reason FROM bot_requests WHERE message_id = 'msg_read'")[0]
    assert (row["state"], row["reason"]) == ("dropped", "new-chat")
    # The sender is told the new-chat way, and only that way.
    [notice] = notices_of(env)
    assert notice["body"] == texts.REQUEST_DROPPED["new-chat"].format(
        bot="Ana", your=texts.REQUEST_YOUR["question"], who=texts.ASKER_OWNER
    )
    assert notice["to_address"] == addressing.session_address(bia.chat_session_id)
    assert old != fresh_home(env, ana)
    hold.release_all()


def fresh_home(env, bot) -> str:
    return env.rows("SELECT chat_session_id FROM bots WHERE id = ?", bot.id)[0]["chat_session_id"]


async def test_deleting_a_bot_drops_the_questions_before_the_reconciler_can_end_them(bot_env, monkeypatch):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    _read_question(env, ana, bia, message_id="msg_read")
    real = env.sessions.close_project

    async def close_then_reconcile(project_id, *args, **kwargs):
        result = await real(project_id, *args, **kwargs)
        await env.service.reconcile_questions(ana.chat_session_id)
        await env.service.reconcile_questions()
        return result

    monkeypatch.setattr(env.sessions, "close_project", close_then_reconcile)
    await env.service.delete(ana.id)
    await settle(env)
    [notice] = notices_of(env)
    assert notice["body"] == texts.REQUEST_DROPPED["deleted"].format(
        bot="Ana", your=texts.REQUEST_YOUR["question"], who=texts.ASKER_OWNER
    )
    hold.release_all()


async def test_closing_a_side_chat_is_the_reconcilers_to_decide(bot_env):
    # No close that drops anything is involved: closing a side chat ends its read questions as
    # `unanswered` (covered by `test_closing_the_chat_that_read_a_question_decides_it`); a pause that
    # drops only the unread ones leaves the read ones to the reconciler.
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    side = side_chat(env, ana, "Lateral")
    _read_question(env, ana, bia, side, "msg_side")
    await env.sessions.update(side, finished=True)
    await wait_for(lambda: requests_of(env)[0]["state"] == "unanswered", "the question to end")
    assert requests_of(env)[0]["reason"] == "ended"
    hold.release_all()


# --- Correction round 3: the check is made in the write, not before it ---------------------------------------


def _gate_first_mail_state(env, monkeypatch):
    """The first `mail_state` of a reconciler waits at the gate: its candidates are read, its decision not."""
    real = env.sessions.mail_state
    reached, gate = asyncio.Event(), asyncio.Event()
    armed = [True]

    async def gated(session_id, **kwargs):
        if armed:
            armed.clear()
            reached.set()
            await gate.wait()
        return await real(session_id, **kwargs)

    monkeypatch.setattr(env.sessions, "mail_state", gated)
    return reached, gate


async def test_a_reconciler_that_read_its_candidates_before_the_delete_does_not_end_the_questions(
    bot_env, monkeypatch
):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    _read_question(env, ana, bia, message_id="msg_read")
    reached, gate = _gate_first_mail_state(env, monkeypatch)
    reconciler = asyncio.create_task(env.service.reconcile_questions())
    await asyncio.wait_for(reached.wait(), 5)  # the candidates are read; the delete has not begun
    real = env.sessions.close_project

    async def close_then_decide(project_id, *args, **kwargs):
        result = await real(project_id, *args, **kwargs)
        gate.set()  # the reconciler decides now: the delete is at `close_project`, nothing dropped yet
        await reconciler
        return result

    monkeypatch.setattr(env.sessions, "close_project", close_then_decide)
    await env.service.delete(ana.id)
    await settle(env)
    [notice] = notices_of(env)
    assert notice["body"] == texts.REQUEST_DROPPED["deleted"].format(
        bot="Ana", your=texts.REQUEST_YOUR["question"], who=texts.ASKER_OWNER
    )
    hold.release_all()


async def test_a_reconciler_that_read_its_candidates_before_the_new_chat_does_not_end_the_questions(
    bot_env, monkeypatch
):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    _read_question(env, ana, bia, message_id="msg_read")
    reached, gate = _gate_first_mail_state(env, monkeypatch)
    reconciler = asyncio.create_task(env.service.reconcile_questions())
    await asyncio.wait_for(reached.wait(), 5)  # the candidates are read; `hold_queue` has not run
    real = env.sessions.close_silently

    async def close_then_decide(session_id, **kwargs):
        result = await real(session_id, **kwargs)
        gate.set()
        await reconciler
        return result

    monkeypatch.setattr(env.sessions, "close_silently", close_then_decide)
    await chats.new_home_chat(env.service, ana)
    await settle(env)
    row = env.rows("SELECT state, reason FROM bot_requests WHERE message_id = 'msg_read'")[0]
    assert (row["state"], row["reason"]) == ("dropped", "new-chat")
    [notice] = notices_of(env)
    assert notice["body"] == texts.REQUEST_DROPPED["new-chat"].format(
        bot="Ana", your=texts.REQUEST_YOUR["question"], who=texts.ASKER_OWNER
    )
    hold.release_all()


async def test_the_write_leaves_a_chat_that_a_new_home_chat_took_after_the_look(bot_env, monkeypatch):
    # Between the last look of the loop and the transaction (the write runs in a thread), the chat
    # is taken by a new Home Chat: the write itself leaves it alone.
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    _read_question(env, ana, bia, message_id="msg_read")
    real = env.service._reconcile_questions

    def taken_then_write(*args, **kwargs):
        env.service._no_flush.add(ana.chat_session_id)
        try:
            return real(*args, **kwargs)
        finally:
            env.service._no_flush.discard(ana.chat_session_id)

    monkeypatch.setattr(env.service, "_reconcile_questions", taken_then_write)
    await env.service.reconcile_questions()
    assert requests_of(env)[0]["state"] == "read"
    hold.release_all()


async def test_the_write_leaves_a_bot_that_began_to_be_deleted_after_the_look(bot_env, monkeypatch):
    env = bot_env
    hold, (ana, bia) = await two_bots(bot_env, "Ana", "Bia")
    _read_question(env, ana, bia, message_id="msg_read")
    real = env.service._reconcile_questions

    def deleting_then_write(*args, **kwargs):
        env.service._deleting.add(ana.id)
        try:
            return real(*args, **kwargs)
        finally:
            env.service._deleting.discard(ana.id)

    monkeypatch.setattr(env.service, "_reconcile_questions", deleting_then_write)
    await env.service.reconcile_questions()
    assert requests_of(env)[0]["state"] == "read"
    hold.release_all()
