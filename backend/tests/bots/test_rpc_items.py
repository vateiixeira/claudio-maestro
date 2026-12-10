"""The methods of the runtime socket for the bots' items (`bots.items.*`, `bots.items.files.*`): who may
write, who may read, the mail a write owes, and the upload of the files of a comment (in pieces, bound
to the session that began it, moved to a name the backend chooses). Real conversations on a scripted
fake agent; the methods are called as the server does."""

import base64
import os
import time
from contextlib import closing

import pytest
from orchestration.helpers import (
    insert_dispatch,
    insert_run,
    insert_task,
    insert_worker,
)

from bots.conftest import bot_env  # noqa: F401
from bots.test_rpc import call, conversation, project, ready_bot, refused, side_chat
from claudio_maestro import db
from claudio_maestro.bots import items_files
from claudio_maestro.bots import items_store as istore
from claudio_maestro.bots import items_texts as T
from claudio_maestro.runtime_rpc.protocol import PersonCaller, SessionCaller

pytestmark = pytest.mark.anyio

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def as_session(session_id: str) -> SessionCaller:
    return SessionCaller(session_id)


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def count(env, table: str, where: str = "1") -> int:
    return env.rows(f"SELECT COUNT(*) AS n FROM {table} WHERE {where}")[0]["n"]


async def add_item(env, session_id: str, title: str = "Pagar conta", **params) -> dict:
    return await call(env, as_session(session_id), "bots.items.add", title=title, **params)


async def upload(env, session_id: str, name: str, data: bytes, *, image: bool = False, piece: int = 4) -> str:
    """The whole upload of a file, `piece` bytes at a time."""
    caller = as_session(session_id)
    begun = await call(
        env, caller, "bots.items.files.begin", name=name, bytes=len(data), image=image
    )
    identifier = begun["upload"]
    at = 0
    while at < len(data):
        await call(
            env, caller, "bots.items.files.chunk",
            upload=identifier, data=b64(data[at:at + piece]), offset=at,
        )
        at += piece
    await call(env, caller, "bots.items.files.end", upload=identifier)
    return identifier


def worker_of(env, bot, creator: str) -> str:
    """A conversation in the bot's own folder that is the assignee of a Dispatch (`--worktree current`)."""
    session = side_chat(env, bot, "Worker")
    with closing(env.conn()) as conn, conn:
        insert_run(conn, "run_w")
        insert_task(conn, "task_w", "run_w")
        insert_dispatch(
            conn, "ctx_w", "run_w", "task_w", status="dispatched",
            assignee_session_id=session, creator_session_id=creator,
        )
        insert_worker(conn, "ctx_w")
    return session


# --- Who writes ------------------------------------------------------------------------------------


async def test_writer_refuses_worker(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    worker = worker_of(env, ana, ana.chat_session_id)
    plain = env.regular_session()
    for caller in (as_session(worker), as_session(plain), PersonCaller()):
        for method, params in (
            ("bots.items.add", {"title": "Item"}),
            ("bots.items.set", {"id": 1, "status": "done"}),
            ("bots.items.comment", {"id": 1, "text": "oi"}),
            ("bots.items.done", {"id": 1}),
            ("bots.items.cancel", {"id": 1, "reason": "x"}),
            ("bots.items.link", {"id": 1, "refs": ["https://example.com"]}),
            ("bots.items.files.begin", {"name": "a.txt", "bytes": 1, "image": False}),
        ):
            error = await refused(env, caller, method, **params)
            assert error.code == "forbidden" and error.message == T.WRITER_ONLY_CHAT
    assert count(env, "bot_items") == 0


async def test_a_chat_of_the_bot_writes_and_the_answer_has_the_views(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    made = await add_item(env, ana.chat_session_id, "Pagar conta", doneMeans="Boleto pago")
    assert made["item"]["number"] == 1 and made["item"]["status"] == "planned"
    assert made["item"]["owner"]["name"] == "Ana"
    assert made["unchanged"] is False and [e["kind"] for e in made["events"]] == ["made"]
    assert made["events"][0]["id"].startswith("e")
    assert made["short"] == "item 1 · Planned · Pagar conta · Home Chat"
    assert isinstance(made["next"], str) and "item show 1" in made["next"]
    moved = await call(
        env, as_session(ana.chat_session_id), "bots.items.set", id=1, status="in-progress",
        expectedVersion=made["item"]["version"],
    )
    assert moved["item"]["status"] == "in_progress"  # the wire spelling
    assert moved["short"].startswith("item 1 · In progress ·")
    again = await call(
        env, as_session(ana.chat_session_id), "bots.items.set", id=1, status="in_progress"
    )
    assert again["unchanged"] is True and again["events"] == []
    assert again["short"].endswith(" · nada mudou")


async def test_set_takes_the_questions_of_the_asks_as_a_list(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    await add_item(env, ana.chat_session_id)
    asked = await call(
        env, as_session(ana.chat_session_id), "bots.items.set", id=1, status="needs-you",
        comment="O revisor saiu.",
        asks=[{"prompt": "Mesclar sem a revisão?", "options": [{"label": "Mesclar"}, {"label": "Esperar", "detail": "até segunda"}], "recommended": 1}],
    )
    assert asked["item"]["status"] == "needs_you"
    ask = asked["item"]["question"]
    assert "Mesclar sem a revisão?" in ask["text"]
    commented = next(e for e in asked["events"] if e["kind"] == "commented")
    assert commented["data"]["ask"]["questions"][0]["recommended"] == 1
    assert commented["data"]["ask"]["context"] == "O revisor saiu."


async def test_status_words(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    await add_item(env, ana.chat_session_id)
    caller = as_session(ana.chat_session_id)
    error = await refused(env, caller, "bots.items.set", id=1, status="working")
    assert error.code == "invalid_argument" and error.message == T.STATUS_FLAG
    error = await refused(env, caller, "bots.items.add", title="x", status="waiting")
    assert error.message == T.ADD_STATUS_FLAG
    error = await refused(env, caller, "bots.items.set", id=1, expectedVersion=0)
    assert error.message == T.EXPECTED_VERSION_FLAG
    error = await refused(env, caller, "bots.items.set", id=1, expectedVersion="x")
    assert error.message == T.EXPECTED_VERSION_FLAG
    error = await refused(env, caller, "bots.items.set", id=1, expectedVersion=True)
    assert error.message == T.EXPECTED_VERSION_FLAG
    error = await refused(env, caller, "bots.items.set", id=1, expectedVersion=99, status="done")
    assert error.code == "item_changed"


async def test_link_on_another_bots_item_names_that_bot(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    bia = await ready_bot(env, "Bia")
    await add_item(env, bia.chat_session_id, "Do Bia")
    linked = await call(
        env, as_session(ana.chat_session_id), "bots.items.link", id=1, refs=["pr:org/repo#7"]
    )
    assert linked["for"] == "Bia" and linked["item"]["owner"]["name"] == "Bia"
    own = await call(
        env, as_session(bia.chat_session_id), "bots.items.link", id=1, refs=["https://example.com/x"]
    )
    assert "for" not in own


async def test_done_cancel_and_comment(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    caller = as_session(ana.chat_session_id)
    await add_item(env, ana.chat_session_id, "A")
    await add_item(env, ana.chat_session_id, "B")
    commented = await call(env, caller, "bots.items.comment", id=1, text="resultado")
    assert [e["kind"] for e in commented["events"]] == ["commented"]
    done = await call(env, caller, "bots.items.done", id=1, note="entregue")
    assert done["item"]["status"] == "done" and done["item"]["closeNote"] == "entregue"
    canceled = await call(env, caller, "bots.items.cancel", id=2, reason="não vale mais")
    assert canceled["item"]["status"] == "canceled"
    error = await refused(env, caller, "bots.items.cancel", id=2)
    assert error.code == "invalid_argument"
    error = await refused(env, caller, "bots.items.comment", id=1)
    assert error.message == T.COMMENT_EMPTY


async def test_wrong_params_are_invalid_argument(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    caller = as_session(ana.chat_session_id)
    for method, params in (
        ("bots.items.add", {"title": 5}),
        ("bots.items.add", {"title": "x", "links": "pr:a/b#1"}),
        ("bots.items.set", {"status": "done"}),
        ("bots.items.set", {"id": True, "status": "done"}),
        ("bots.items.comment", {"id": 1, "text": 3}),
        ("bots.items.link", {"id": 1, "refs": []}),
        ("bots.items.set", {"id": 1, "files": "up_0123456789abcdef"}),
    ):
        error = await refused(env, caller, method, **params)
        assert error.code == "invalid_argument", (method, params, error.message)


# --- Who reads --------------------------------------------------------------------------------------


async def test_read_other_bot_items(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    bia = await ready_bot(env, "Bia")
    await add_item(env, ana.chat_session_id, "Do Ana")
    # Another bot's chat reads it naming the bot, and shows it by number.
    listed = await call(env, as_session(bia.chat_session_id), "bots.items.list", bot="Ana")
    assert [row["title"] for row in listed["items"]] == ["Do Ana"]
    assert listed["bot"] == "Ana" and listed["nextCursor"] is None
    assert listed["short"].startswith("1  Planned  Do Ana")
    shown = await call(env, as_session(bia.chat_session_id), "bots.items.show", id=1, bot="Ana")
    assert shown["item"]["title"] == "Do Ana" and shown["events"][0]["kind"] == "made"
    assert shown["short"].startswith("item 1 · Planned · Do Ana · Home Chat · dono Ana")
    assert shown["moreAfter"] is None
    # Without a name a bot's chat reads its own; the person names the bot.
    own = await call(env, as_session(bia.chat_session_id), "bots.items.list")
    assert own["items"] == [] and own["short"] == T.CLI_LIST_EMPTY.format(bot="Bia")
    person = await call(env, PersonCaller(), "bots.items.list", bot="ana")
    assert len(person["items"]) == 1


async def test_a_worker_reads_and_a_stranger_must_name_the_bot(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    await add_item(env, ana.chat_session_id)
    worker = worker_of(env, ana, ana.chat_session_id)
    assert len((await call(env, as_session(worker), "bots.items.list"))["items"]) == 1
    plain = env.regular_session()
    for method, params in (("bots.items.list", {}), ("bots.items.show", {"id": 1})):
        for caller in (as_session(plain), PersonCaller()):
            error = await refused(env, caller, method, **params)
            assert error.code == "invalid_argument" and error.message == T.READ_NEEDS_BOT
    assert len((await call(env, as_session(plain), "bots.items.list", bot="Ana"))["items"]) == 1
    error = await refused(env, as_session(plain), "bots.items.list", bot="Zé")
    assert error.code == "bot_not_found"


async def test_list_filters_and_paging(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    side = side_chat(env, ana, "Lado")
    caller = as_session(ana.chat_session_id)
    for n in range(3):
        await add_item(env, ana.chat_session_id, f"Item {n}")
    await add_item(env, side, "No lado", status="in-progress")
    await call(env, caller, "bots.items.done", id=1)
    assert len((await call(env, caller, "bots.items.list"))["items"]) == 3
    assert len((await call(env, caller, "bots.items.list", all=True))["items"]) == 4
    done = await call(env, caller, "bots.items.list", status=["done"])
    assert [row["number"] for row in done["items"]] == [1]
    working = await call(env, caller, "bots.items.list", status=["in-progress", "in_progress"])
    assert [row["number"] for row in working["items"]] == [4]
    assert working["items"][0]["status"] == "in_progress"
    error = await refused(env, caller, "bots.items.list", status=["working"])
    assert error.message == T.STATUS_FLAG
    chat = await call(env, caller, "bots.items.list", chat=f"chat:{side}")
    assert [row["number"] for row in chat["items"]] == [4]
    here = await call(env, as_session(side), "bots.items.list", here=True)
    assert [row["number"] for row in here["items"]] == [4]
    page = await call(env, caller, "bots.items.list", all=True, limit=2)
    assert len(page["items"]) == 2 and page["nextCursor"]
    assert f"Mais: --cursor {page['nextCursor']}" in page["short"]
    rest = await call(env, caller, "bots.items.list", all=True, limit=2, cursor=page["nextCursor"])
    assert len(rest["items"]) == 2 and rest["nextCursor"] is None
    error = await refused(env, PersonCaller(), "bots.items.list", bot="Ana", here=True)
    assert error.code == "invalid_argument"


async def test_show_after_an_event(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    caller = as_session(ana.chat_session_id)
    made = await add_item(env, ana.chat_session_id)
    await call(env, caller, "bots.items.comment", id=1, text="um")
    await call(env, caller, "bots.items.comment", id=1, text="dois")
    shown = await call(env, caller, "bots.items.show", id=1, after=made["events"][0]["id"])
    assert [e["data"]["text"] for e in shown["events"]] == ["um", "dois"]


async def test_show_after_must_be_an_event_id(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    await add_item(env, ana.chat_session_id)
    error = await refused(env, as_session(ana.chat_session_id), "bots.items.show", id=1, after="nada")
    assert error.code == "invalid_argument"
    error = await refused(env, as_session(ana.chat_session_id), "bots.items.show", id=99)
    assert error.code == "not_found"


# --- The mail a write owes -----------------------------------------------------------------------------


async def test_write_flushes_mail(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    side = side_chat(env, ana, "Lado")
    seen = []
    env.service.on_event = lambda type_, data: seen.append((type_, data))
    made = await add_item(env, side, "Do lado")
    # The person left a change owed (the chat was busy, or the Maestro stopped before the message).
    with closing(env.conn()) as conn:
        item = istore.get_item(conn, made["item"]["uid"])
        with db.transaction(conn):
            owed = istore.append_event(
                conn, item, "commented", {"kind": "owner"}, {"text": "do dono"}, action=None,
                mail=True, now=6_000,
            )
    assert env.rows("SELECT id FROM orch_messages WHERE id LIKE 'msg_item_%'") == []
    # The Home Chat comments on an item of another chat of the bot: that is the bot's own echo, which
    # sends no mail; but the write flushes what is owed, and tells the screens.
    commented = await call(
        env, as_session(ana.chat_session_id), "bots.items.comment", id=1, text="olhe isto"
    )
    assert [row["id"] for row in env.rows("SELECT id FROM orch_messages WHERE id LIKE 'msg_item_%'")] == [
        f"msg_item_e{owed['id']}"
    ]
    assert count(env, "bot_item_events", "mail = 'owed'") == 0
    assert commented["events"][0]["kind"] == "commented"
    assert ("bots.items_changed", {"botId": ana.id}) in seen


# --- Files ----------------------------------------------------------------------------------------------


async def test_upload_chunks_and_move(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    caller = as_session(ana.chat_session_id)
    made = await add_item(env, ana.chat_session_id)
    uid = made["item"]["uid"]
    shot = await upload(env, ana.chat_session_id, "shot.png", PNG, image=True)
    log = await upload(env, ana.chat_session_id, "build.log", b"linha 1\nlinha 2\n")
    uploads = env.data_dir / "bot-items" / "uploads"
    assert (uploads / shot).exists() and (uploads / log).exists()
    assert (uploads / shot).stat().st_mode & 0o777 == 0o600
    written = await call(
        env, caller, "bots.items.comment", id=1, text="resultado", files=[shot, log]
    )
    event = written["events"][0]
    folder = env.data_dir / "bot-items" / "files" / uid
    image = folder / f"{event['id']}-0-shot.png"
    other = folder / f"{event['id']}-1-build.log"
    assert image.read_bytes() == PNG and other.read_bytes() == b"linha 1\nlinha 2\n"
    assert image.stat().st_mode & 0o777 == 0o600 and folder.stat().st_mode & 0o777 == 0o700
    assert event["data"]["images"] == [{"path": str(image), "name": "shot.png", "bytes": len(PNG)}]
    assert event["data"]["text"] == f"resultado\n\n@{other}"
    assert not (uploads / shot).exists() and not (uploads / log).exists()
    assert not list(uploads.glob("*"))  # the pieces of a used upload are gone too
    # A used upload is no more: it cannot post twice.
    error = await refused(env, caller, "bots.items.comment", id=1, text="de novo", files=[shot])
    assert error.code == "upload_not_found" and error.message == T.FILES_FAILED + T.NOTHING_POSTED


async def test_upload_name_is_backend_chosen(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    caller = as_session(ana.chat_session_id)
    made = await add_item(env, ana.chat_session_id)
    folder = env.data_dir / "bot-items" / "files" / made["item"]["uid"]
    names = ["../x", "..", ".", "a/b\\c d.txt", "x" * 200 + ".log", "çã é.txt"]
    ids = [await upload(env, ana.chat_session_id, name, b"d") for name in names]
    written = await call(env, caller, "bots.items.comment", id=1, text="t", files=ids)
    event = written["events"][0]["id"]
    final = sorted(path.name for path in folder.iterdir())
    assert all(name.startswith(f"{event}-") for name in final)
    by_index = {int(name.split("-", 2)[1]): name.split("-", 2)[2] for name in final}
    assert by_index[0] == "x"
    assert by_index[1] not in ("", ".", "..") and by_index[2] not in ("", ".", "..")
    assert by_index[3] == "c_d.txt"
    assert len(by_index[4]) <= 80 and by_index[4].endswith(".log")
    assert all(re_ok(name) for name in by_index.values())
    assert items_files.safe_name("../x") == "x"
    assert items_files.safe_name("..") not in ("", ".", "..")
    assert items_files.safe_name("") not in ("", ".", "..")
    # Nothing leaves the item's folder.
    assert {path.parent for path in folder.rglob("*")} == {folder}


def re_ok(name: str) -> bool:
    import re

    return re.fullmatch(r"[\w.-]+", name) is not None


async def test_upload_rules(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    bia = await ready_bot(env, "Bia")
    caller, other = as_session(ana.chat_session_id), as_session(bia.chat_session_id)
    failed = T.FILES_FAILED + T.NOTHING_POSTED
    begun = await call(env, caller, "bots.items.files.begin", name="a.txt", bytes=4, image=False)
    up = begun["upload"]
    assert up.startswith("up_") and len(up) == 3 + 16
    uploads = env.data_dir / "bot-items" / "uploads"
    assert (uploads / up).stat().st_mode & 0o777 == 0o600 and uploads.stat().st_mode & 0o777 == 0o700
    # Another session cannot touch it.
    for method, params in (
        ("bots.items.files.chunk", {"data": b64(b"ab"), "offset": 0}),
        ("bots.items.files.end", {}),
    ):
        error = await refused(env, other, method, upload=up, **params)
        assert error.code == "upload_not_found" and error.message == failed
    # Out of order, over the declared size, not base64, or too large a piece.
    for params in (
        {"data": b64(b"ab"), "offset": 2},
        {"data": b64(b"abcde"), "offset": 0},
        {"data": "***", "offset": 0},
        {"data": b64(b"a" * (512 * 1024 + 1)), "offset": 0},
        {"data": b64(b"ab"), "offset": -1},
        {"data": 5, "offset": 0},
    ):
        error = await refused(env, caller, "bots.items.files.chunk", upload=up, **params)
        assert error.code == "invalid_argument" and error.message == failed, params
    assert (uploads / up).read_bytes() == b""
    await call(env, caller, "bots.items.files.chunk", upload=up, data=b64(b"ab"), offset=0)
    error = await refused(env, caller, "bots.items.files.chunk", upload=up, data=b64(b"ab"), offset=0)
    assert error.code == "invalid_argument"  # a repeated piece is out of order
    error = await refused(env, caller, "bots.items.files.end", upload=up)  # 2 of 4 bytes
    assert error.code == "invalid_argument" and error.message == failed
    await call(env, caller, "bots.items.files.chunk", upload=up, data=b64(b"cd"), offset=2)
    ended = await call(env, caller, "bots.items.files.end", upload=up)
    assert ended == {"upload": up, "bytes": 4}
    error = await refused(env, caller, "bots.items.files.chunk", upload=up, data=b64(b"e"), offset=4)
    assert error.code == "invalid_argument"  # closed
    # The declared size is bounded.
    for size in (-1, 50 * 1024 * 1024 + 1, True, "3", None):
        error = await refused(
            env, caller, "bots.items.files.begin", name="big.bin", bytes=size, image=False
        )
        assert error.code == "invalid_argument", size
    error = await refused(env, caller, "bots.items.files.begin", name="", bytes=1, image=False)
    assert error.code == "invalid_argument"
    for bad in ("nope", "up_../../x", "up_0123456789ABCDEF", "../up_0123456789abcdef", ""):
        error = await refused(env, caller, "bots.items.files.end", upload=bad)
        assert error.code == "upload_not_found", bad


async def test_a_comment_names_only_uploads_of_its_own_session(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    side = side_chat(env, ana, "Lado")
    await add_item(env, ana.chat_session_id)
    mine = await upload(env, side, "a.txt", b"abc")
    caller = as_session(ana.chat_session_id)
    error = await refused(env, caller, "bots.items.comment", id=1, text="t", files=[mine])
    assert error.code == "upload_not_found"
    assert (env.data_dir / "bot-items" / "uploads" / mine).exists()
    # A path is never an upload: nothing the agent names is opened.
    secret = env.data_dir / "secret.txt"
    secret.write_text("segredo")
    for named in (str(secret), "../secret.txt", "up_" + "0" * 16, "up_0123456789abcdef/../x"):
        error = await refused(env, caller, "bots.items.comment", id=1, text="t", files=[named])
        assert error.code == "upload_not_found", named
    assert secret.read_text() == "segredo"
    error = await refused(env, caller, "bots.items.comment", id=1, text="t", files=[mine, mine])
    assert error.code == "invalid_argument"
    assert count(env, "bot_item_events", "kind = 'commented'") == 0


async def test_an_incomplete_upload_cannot_post(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    caller = as_session(ana.chat_session_id)
    await add_item(env, ana.chat_session_id)
    begun = await call(env, caller, "bots.items.files.begin", name="a.txt", bytes=4, image=False)
    await call(env, caller, "bots.items.files.chunk", upload=begun["upload"], data=b64(b"ab"), offset=0)
    error = await refused(
        env, caller, "bots.items.comment", id=1, text="t", files=[begun["upload"]]
    )
    assert error.code == "upload_not_found"


async def test_limits_of_files_per_comment(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    caller = as_session(ana.chat_session_id)
    await add_item(env, ana.chat_session_id)
    images = [await upload(env, ana.chat_session_id, f"i{n}.png", PNG, image=True, piece=64) for n in range(21)]
    error = await refused(env, caller, "bots.items.comment", id=1, text="t", files=images)
    assert error.message == T.FILES_IMAGES.format(max=20) + T.NOTHING_POSTED
    ok = await call(env, caller, "bots.items.comment", id=1, text="t", files=images[:20])
    assert len(ok["events"][0]["data"]["images"]) == 20
    others = [await upload(env, ana.chat_session_id, f"o{n}.txt", b"x", piece=64) for n in range(11)]
    error = await refused(env, caller, "bots.items.comment", id=1, text="t", files=others)
    assert error.message == T.FILES_OTHERS.format(max=10) + T.NOTHING_POSTED
    await call(env, caller, "bots.items.comment", id=1, text="t", files=others[:10])


async def test_a_session_has_at_most_thirty_open_uploads(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    side = side_chat(env, ana, "Lado")
    caller = as_session(ana.chat_session_id)
    await add_item(env, ana.chat_session_id)
    ids = []
    for n in range(30):
        begun = await call(env, caller, "bots.items.files.begin", name=f"f{n}", bytes=1, image=False)
        ids.append(begun["upload"])
    error = await refused(env, caller, "bots.items.files.begin", name="f30", bytes=1, image=False)
    assert error.code == "invalid_argument"
    assert error.message == T.FILES_TOO_MANY_OPEN + T.NOTHING_POSTED
    # The cap is per session, and what a comment uses up makes room again.
    await call(env, as_session(side), "bots.items.files.begin", name="x", bytes=1, image=False)
    for upload_id in ids[:10]:
        await call(env, caller, "bots.items.files.chunk", upload=upload_id, data=b64(b"a"), offset=0)
        await call(env, caller, "bots.items.files.end", upload=upload_id)
    await call(env, caller, "bots.items.comment", id=1, text="t", files=ids[:10])
    await call(env, caller, "bots.items.files.begin", name="f31", bytes=1, image=False)


async def test_a_refused_comment_leaves_no_file_and_no_event(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    bia = await ready_bot(env, "Bia")
    caller = as_session(ana.chat_session_id)
    made = await add_item(env, ana.chat_session_id)
    bias = await add_item(env, bia.chat_session_id, "Do Bia")
    files_root = env.data_dir / "bot-items" / "files"

    def leftovers() -> list:
        return [path for path in files_root.rglob("*") if path.is_file()] if files_root.exists() else []

    # Text too long with the files counted; another bot's item; files without text on an ask-less set.
    one = await upload(env, ana.chat_session_id, "a.txt", b"abc")
    error = await refused(env, caller, "bots.items.comment", id=1, text="x" * 8001, files=[one])
    assert error.code == "invalid_argument"
    assert leftovers() == []
    two = await upload(env, ana.chat_session_id, "b.txt", b"abc")
    error = await refused(
        env, caller, "bots.items.comment", id=bias["item"]["number"], text="t", files=[two]
    )
    assert error.code == "not_owner" and leftovers() == []
    three = await upload(env, ana.chat_session_id, "c.txt", b"abc")
    error = await refused(
        env, caller, "bots.items.set", id=1, status="in-progress", files=[three]
    )
    assert error.message == "--file vai com --comment." + T.NOTHING_POSTED and leftovers() == []
    assert count(env, "bot_item_events", f"item_uid = '{made['item']['uid']}'") == 1


async def test_set_with_a_reopen_names_the_files_after_the_first_event(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    caller = as_session(ana.chat_session_id)
    made = await add_item(env, ana.chat_session_id)
    await call(env, caller, "bots.items.done", id=1)
    shot = await upload(env, ana.chat_session_id, "shot.png", PNG, image=True)
    written = await call(
        env, caller, "bots.items.set", id=1, status="in-progress", comment="voltou", files=[shot]
    )
    kinds = [e["kind"] for e in written["events"]]
    assert kinds[0] == "status" and "commented" in kinds  # the reopen comes first
    first = written["events"][0]["id"]
    folder = env.data_dir / "bot-items" / "files" / made["item"]["uid"]
    assert (folder / f"{first}-0-shot.png").read_bytes() == PNG
    comment = next(e for e in written["events"] if e["kind"] == "commented")
    assert comment["data"]["images"][0]["path"] == str(folder / f"{first}-0-shot.png")


async def test_a_rolled_back_write_does_not_reuse_a_name_it_left(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    caller = as_session(ana.chat_session_id)
    made = await add_item(env, ana.chat_session_id)
    folder = env.data_dir / "bot-items" / "files" / made["item"]["uid"]
    bad = await upload(env, ana.chat_session_id, "a.txt", b"1")
    await refused(env, caller, "bots.items.comment", id=1, text="y" * 9000, files=[bad])
    good = await upload(env, ana.chat_session_id, "a.txt", b"2")
    written = await call(env, caller, "bots.items.comment", id=1, text="ok", files=[good])
    assert [path.read_bytes() for path in folder.iterdir()] == [b"2"]
    assert written["events"][0]["data"]["text"].endswith(str(next(folder.iterdir())))


async def test_a_chat_that_is_gone_takes_no_files(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    side = side_chat(env, ana, "Lado")
    await add_item(env, side, "Do lado")
    caller = as_session(ana.chat_session_id)
    one = await upload(env, ana.chat_session_id, "a.txt", b"abc")
    with closing(env.conn()) as conn, conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("DELETE FROM sessions WHERE session_id = ?", (side,))
    error = await refused(env, caller, "bots.items.comment", id=1, text="t", files=[one])
    assert error.code == "invalid_argument" and error.message == T.FILES_CHAT_GONE + T.NOTHING_POSTED


async def test_old_uploads_are_swept(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    caller = as_session(ana.chat_session_id)
    old = (await call(env, caller, "bots.items.files.begin", name="a", bytes=1, image=False))["upload"]
    young = (await call(env, caller, "bots.items.files.begin", name="b", bytes=1, image=False))["upload"]
    uploads = env.data_dir / "bot-items" / "uploads"
    stale = time.time() - 2 * 3600
    for path in uploads.glob(f"{old}*"):
        os.utime(path, (stale, stale))
    await call(env, caller, "bots.items.files.begin", name="c", bytes=1, image=False)
    assert not list(uploads.glob(f"{old}*")) and list(uploads.glob(f"{young}*"))
    error = await refused(env, caller, "bots.items.files.chunk", upload=old, data=b64(b"a"), offset=0)
    assert error.code == "upload_not_found"


async def test_a_plain_project_is_not_a_bot_project(bot_env):  # noqa: F811
    # `project` and `conversation` helpers: a regular conversation never writes, even with a bot's name.
    env = bot_env
    await ready_bot(env, "Ana")
    other = conversation(env, project(env, "outro"))
    error = await refused(env, as_session(other), "bots.items.add", title="x", bot="Ana")
    assert error.code == "forbidden"


async def test_a_name_that_is_not_the_event_made_is_an_internal_error(bot_env, monkeypatch):  # noqa: F811
    # The id read before the write must be the one the write makes; if not, nothing is kept.
    from claudio_maestro.bots import rpc_items

    env = bot_env
    ana = await ready_bot(env, "Ana")
    caller = as_session(ana.chat_session_id)
    made = await add_item(env, ana.chat_session_id)
    shot = await upload(env, ana.chat_session_id, "a.txt", b"abc")
    monkeypatch.setattr(rpc_items, "_next_event_id", lambda conn: 9_999)
    error = await refused(env, caller, "bots.items.comment", id=1, text="t", files=[shot])
    assert error.code == "internal_error"
    folder = env.data_dir / "bot-items" / "files" / made["item"]["uid"]
    assert not folder.exists() or not list(folder.iterdir())
    assert count(env, "bot_item_events", "kind = 'commented'") == 0


# --- Ids, races and the sweep ------------------------------------------------------------------------------------


def test_an_upload_id_is_matched_in_full():
    good = "up_0123456789abcdef"
    assert items_files.is_upload_id(good)
    for bad in (good + "\n", "\n" + good, good + " ", good[:-1], good + "0", "UP_0123456789abcdef", 5, None):
        assert not items_files.is_upload_id(bad), bad


async def test_an_id_with_a_trailing_newline_is_an_invalid_id(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    caller = as_session(ana.chat_session_id)
    await add_item(env, ana.chat_session_id)
    up = await upload(env, ana.chat_session_id, "a.txt", b"abc")
    for method, params in (
        ("bots.items.files.chunk", {"data": b64(b"x"), "offset": 0}),
        ("bots.items.files.end", {}),
        ("bots.items.comment", {"id": 1, "text": "t", "files": None}),
    ):
        named = up + "\n"
        if method == "bots.items.comment":
            params = {**params, "files": [named]}
        else:
            params = {**params, "upload": named}
        error = await refused(env, caller, method, **params)
        assert error.code == "upload_not_found" and error.message == T.FILES_FAILED + T.NOTHING_POSTED
    assert (env.data_dir / "bot-items" / "uploads" / up).exists()


async def test_an_upload_that_vanishes_is_not_found_never_internal(bot_env, monkeypatch):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    caller = as_session(ana.chat_session_id)
    made = await add_item(env, ana.chat_session_id)
    uploads = env.data_dir / "bot-items" / "uploads"
    # In `chunk`: the data file went away after the record was read.
    begun = await call(env, caller, "bots.items.files.begin", name="a", bytes=4, image=False)
    (uploads / begun["upload"]).unlink()
    error = await refused(
        env, caller, "bots.items.files.chunk", upload=begun["upload"], data=b64(b"ab"), offset=0
    )
    assert error.code == "upload_not_found"
    # In `end`: the folder is gone.
    other = await upload(env, ana.chat_session_id, "b", b"abcd")
    (uploads / f"{other}.json").unlink()
    error = await refused(env, caller, "bots.items.files.end", upload=other)
    assert error.code == "upload_not_found"
    # In `stage`: the second file vanishes after the first was moved; nothing stays.
    first = await upload(env, ana.chat_session_id, "c", b"1")
    second = await upload(env, ana.chat_session_id, "d", b"2")
    (uploads / second).unlink()
    error = await refused(env, caller, "bots.items.comment", id=1, text="t", files=[first, second])
    assert error.code == "upload_not_found" and error.message == T.FILES_FAILED + T.NOTHING_POSTED
    folder = env.data_dir / "bot-items" / "files" / made["item"]["uid"]
    assert not folder.exists() or not list(folder.iterdir())
    assert count(env, "bot_item_events", "kind = 'commented'") == 0


def test_the_sweep_waits_for_the_lock(tmp_path):
    import threading

    uploads = items_files.uploads_root(tmp_path)
    uploads.mkdir(parents=True)
    old = uploads / "up_0123456789abcdef"
    old.write_bytes(b"x")
    stale = time.time() - 2 * 3600
    os.utime(old, (stale, stale))
    done = threading.Event()
    with items_files._LOCK:
        thread = threading.Thread(target=lambda: (items_files.cleanup(tmp_path), done.set()))
        thread.start()
        assert not done.wait(0.3)  # a `stage` or `chunk` holding the lock is not swept under
        assert old.exists()
    thread.join(5)
    assert done.is_set() and not old.exists()
