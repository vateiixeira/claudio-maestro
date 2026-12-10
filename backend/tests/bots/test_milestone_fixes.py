"""The fixes of the final review of milestone 47: the reads of the item links use an index, the
write that settles a turn leaves the event loop free, the mail of the items reads its attachments
outside the write lock."""

import asyncio
import json
import re
import sqlite3
import time

import pytest

from bots.test_items_views import NOW, link, make, make_bot, move
from bots.test_m46_minors import hold_lock
from claudio_maestro import db
from claudio_maestro.bots import items_mail, items_owner, turns, work
from claudio_maestro.bots import items_views as views

# --- m5: an index on the links by what they point at ---------------------------------------------------


def test_the_reverse_reads_of_the_links_do_not_scan_the_table(conn):
    bot = make_bot(conn, "Ada").id
    item = make(conn, bot=bot, status="working")
    link(conn, item, ("dispatch", "d1"), ("pr", "o/r#1"))
    closed = make(conn, bot=bot, title="Feito", status="working")
    link(conn, closed, ("dispatch", "d2"))
    move(conn, closed, "done", at=NOW)
    statements: list[str] = []
    conn.set_trace_callback(statements.append)
    work._prs(conn, ["d1", "d2"])
    views.TurnItems(conn, bot, now=NOW)._closed_linked([{"dispatches": ["d1", "d2"]}])
    views.list_items(
        conn, bot=views_bot(conn, bot), chat_id=None, statuses=None, all=True, link="pr:o/r#1",
        limit=None, cursor=None,
    )
    conn.set_trace_callback(None)
    touched = [text for text in statements if "bot_item_links" in text and not text.lstrip().upper().startswith(("INSERT", "EXPLAIN"))]
    assert len(touched) >= 3
    for statement in touched:
        plan = " | ".join(row["detail"] for row in conn.execute("EXPLAIN QUERY PLAN " + statement))
        assert not re.search(r"SCAN (bot_item_links|l|d|p)\b", plan), (statement, plan)


def views_bot(conn, bot_id):
    from claudio_maestro.bots import store  # noqa: PLC0415

    return store.get_bot(conn, bot_id)


# --- m1: the write that settles a turn leaves the event loop free -------------------------------------


@pytest.mark.anyio
async def test_settling_the_requests_of_a_turn_does_not_hold_the_event_loop(bot_env):
    from bots.test_pending_sends import ready_bot  # noqa: PLC0415

    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    with env.conn() as conn, conn:
        turn = turns.open_turn(conn, chat, turns.start_of("owner", None, None), 5.0)
    assert turn is not None
    gaps: list[float] = []

    async def heartbeat() -> None:
        last = time.monotonic()
        while True:
            await asyncio.sleep(0.01)
            now = time.monotonic()
            gaps.append(now - last)
            last = now

    beat = asyncio.create_task(heartbeat())
    await asyncio.sleep(0.05)
    thread = hold_lock(env.db_path, 0.6)
    try:
        await env.service._finish_turn_in_loop(chat, turn.id, None)
        await asyncio.sleep(0.05)  # the beat that follows a stalled loop records it
    finally:
        thread.join()
        beat.cancel()
    assert max(gaps) < 0.2, f"the loop stood still for {max(gaps):.2f}s"
    with env.conn() as conn:
        assert turns.get(conn, turn.id) is None  # the turn is over all the same


# --- m6: the mail of the items reads its attachments outside the write lock -----------------------------


def _write_lock_is_free(db_path) -> bool:
    """Free within a second: a short write of the app itself may hold it a moment; the send under
    test held it for the whole read."""
    other = sqlite3.connect(db_path, timeout=1)
    try:
        other.execute("BEGIN IMMEDIATE")
        other.execute("ROLLBACK")
        return True
    except sqlite3.OperationalError:
        return False
    finally:
        other.close()


@pytest.mark.anyio
async def test_the_mail_with_images_reads_the_files_outside_the_write_lock(bot_env, monkeypatch):
    from bots.test_items_mail import image, png_bytes, put_item  # noqa: PLC0415
    from bots.test_pending_sends import ready_bot  # noqa: PLC0415

    env = bot_env
    ana = await ready_bot(env, "Ana")
    chat = ana.chat_session_id
    folder = items_mail.files_root(env.data_dir) / "u1"
    folder.mkdir(parents=True)
    pics = []
    for name in ("a.png", "b.png"):
        (folder / name).write_bytes(png_bytes())
        pics.append(image(folder / name))
    item = put_item(env, chat)
    with env.conn() as conn, db.transaction(conn):
        items_owner.owner_comment(
            conn, item["number"], text="olhe", images=pics, plain=False, answers=None, skipped=[],
            request_id=None, now=5_000,
        )
    held_during_reads: list[bool] = []
    real = items_mail._Room._read

    def spy(self, raw_path):
        held_during_reads.append(not _write_lock_is_free(env.db_path))
        return real(self, raw_path)

    monkeypatch.setattr(items_mail._Room, "_read", spy)

    await env.service.flush_item_mail()

    assert held_during_reads == [False, False]  # one read per image, none with the lock taken
    rows = env.rows("SELECT * FROM orch_messages WHERE from_address = 'maestro:items'")
    assert len(rows) == 1 and len(json.loads(rows[0]["payload"])["images"]) == 2
    assert {row["mail"] for row in env.rows("SELECT mail FROM bot_item_events WHERE mail IS NOT NULL")} == {"sent"}


@pytest.mark.anyio
async def test_a_mail_sent_meanwhile_is_not_sent_again_nor_lost(bot_env, monkeypatch):
    """Between the read and the write another path settles one of the mails (here a hand mark, as a
    restart's start would): that one is not written twice, and the one still owed goes out."""
    from bots.test_items_mail import person_comments, put_item  # noqa: PLC0415
    from bots.test_pending_sends import ready_bot  # noqa: PLC0415

    env = bot_env
    ana = await ready_bot(env, "Ana")
    chat = ana.chat_session_id
    item = put_item(env, chat)
    person_comments(env, item["number"], "um")
    person_comments(env, item["number"], "dois")
    real = items_mail.prepare_page

    def settle_the_first_after_reading(conn, **kwargs):
        prepared, last = real(conn, **kwargs)
        if prepared:
            with sqlite3.connect(env.db_path) as other:  # the write lock is free here
                other.execute(
                    "UPDATE bot_item_events SET mail = 'sent' WHERE id = ?", (prepared[0].mail.first_event,)
                )
        return prepared, last

    monkeypatch.setattr(items_mail, "prepare_page", settle_the_first_after_reading)

    await env.service.flush_item_mail()

    rows = env.rows("SELECT * FROM orch_messages WHERE from_address = 'maestro:items'")
    assert len(rows) == 1 and "dois" in rows[0]["body"]  # the settled one was not written
    assert {row["mail"] for row in env.rows("SELECT mail FROM bot_item_events WHERE mail IS NOT NULL")} == {"sent"}
