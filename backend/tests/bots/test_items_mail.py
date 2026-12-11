"""The mail of the items (`bots/items_mail.py`): one message per `action` and chat from the reserved
sender `maestro:items`, its words, the fallback to the Home Chat, what a restart between the event and
the message leaves, the echo of the bot's own chats, the images, and the hooks of the bot service."""

import base64
import json
import os
import struct
import zlib
from contextlib import closing
from types import SimpleNamespace

import pytest
from orchestration.helpers import insert_message, insert_run
from orchestration.rpc_env import WORKER, RpcEnv

from bots.test_pending_sends import ready_bot, wait_idle
from claudio_maestro import db
from claudio_maestro.bots import items_mail as mail
from claudio_maestro.bots import items_owner as owner
from claudio_maestro.bots import items_store as istore
from claudio_maestro.bots import items_texts as T
from claudio_maestro.bots import store
from claudio_maestro.orchestration import addressing
from claudio_maestro.runtime_rpc.protocol import SessionCaller

NOW = 5_000
PERSON = {"kind": "owner"}
SOURCE = {"kind": "home", "title": None}


def bot_actor(chat: str = "a-home", bot: str = "ada") -> dict:
    return {"kind": "bot", "botId": bot, "chatId": chat}


# --- A bot with a home chat and a side chat -------------------------------------------------------------


@pytest.fixture
def w(conn):
    conn.execute(
        "INSERT INTO projects (id, name, path, color, position, created_at, kind)"
        " VALUES (10, 'ada', '/tmp/bots-mail/ada', '#fff', 0, 0, 'bot')"
    )
    for session_id in ("a-home", "a-side"):
        conn.execute(
            "INSERT INTO sessions (session_id, project_id, cwd, title, created_at, last_activity_at)"
            " VALUES (?, 10, '/tmp', 'Conversa', 0, 0)",
            (session_id,),
        )
    bot = store.insert_bot(
        conn, name="Ada", folder="/tmp/bots-mail/ada", project_id=10, mascot="A1",
        color="#b3dbf4", model=None, effort=None, permission_mode=None,
    )
    conn.execute("UPDATE bots SET chat_session_id = 'a-home' WHERE id = ?", (bot.id,))
    conn.execute("UPDATE bots SET id = 'ada' WHERE id = ?", (bot.id,))
    return SimpleNamespace(ada=store.get_bot(conn, "ada"))


def make(conn, title="Pagar conta", chat="a-side", status="planned"):
    with db.transaction(conn):
        item, _ = istore.new_item(
            conn, owner_bot_id="ada", chat_id=chat, source=SOURCE, title=title, status=status,
            actor=bot_actor(chat), now=NOW,
        )
    return item


def event(conn, item, kind="commented", actor=None, data=None, *, action=None, owed=True):
    with db.transaction(conn):
        return istore.append_event(
            conn, item, kind, actor or PERSON, data if data is not None else {"text": "oi"},
            action=action, mail=owed, now=NOW + 1,
        )


def owner_comment(conn, number, text="Use o cartão", **extra):
    with db.transaction(conn):
        return owner.owner_comment(
            conn, number, text=text, images=extra.pop("images", []), plain=extra.pop("plain", False),
            answers=extra.pop("answers", None), skipped=extra.pop("skipped", []), request_id=None,
            now=NOW + 1,
        )


def send(conn, **kw):
    with db.transaction(conn):
        return mail.send_owed(conn, now=NOW, clock=lambda: float(NOW), **kw)


def messages(conn) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM orch_messages ORDER BY rowid")]


def mail_states(conn) -> list[str | None]:
    return [r["mail"] for r in conn.execute("SELECT mail FROM bot_item_events ORDER BY id")]


# --- One message per action and chat -------------------------------------------------------------------


def test_one_mail_per_action_and_chat(conn, w):
    item = make(conn)
    other = make(conn, "Outra", chat="a-home")
    owner_comment(conn, item["number"], "um")
    owner_comment(conn, item["number"], "dois")
    # One write that touches the items of two chats: one mail for each chat.
    first = event(conn, item, data={"text": "três"})
    second = event(conn, other, data={"text": "quatro"}, action=first["id"])

    sent = send(conn)

    rows = messages(conn)
    assert len(rows) == 4
    assert len({r["id"] for r in rows}) == 4
    assert all(r["from_address"] == "maestro:items" and r["type"] == "status" for r in rows)
    assert [r["to_address"] for r in rows[-2:]] == [
        addressing.session_address("a-side"), addressing.session_address("a-home"),
    ]
    assert rows[-2]["id"] == f"msg_item_e{first['id']}" and rows[-1]["id"] == f"msg_item_e{second['id']}"
    assert [m["id"] for m, _ in sent] == [r["id"] for r in rows]
    assert all(card is not None and card[1] for _, card in sent)  # queued in the same transaction
    assert set(mail_states(conn)) <= {"sent", None}
    assert send(conn) == []
    assert len(messages(conn)) == 4


def test_pages_of_fifty_actions(conn, w):
    item = make(conn)
    for index in range(120):
        event(conn, item, data={"text": f"c{index}"})
    first_page = mail.pending(conn)
    assert len(first_page) == 50
    assert sum(len(m.changes) for m in first_page) == 50  # only the events of those actions are read
    assert len(mail.pending(conn, after=first_page[-1].action)) == 50
    send(conn)
    assert len(messages(conn)) == 120
    assert mail.pending(conn) == []


def test_the_page_cursor_survives_mail_settled_between_two_pages(conn, w):
    """The cursor is the last `action` read, not a position: an event marked `sent` between two pages
    (the last one of the first page, the first one of the second, one far ahead) makes the next
    page neither skip a mail still owed nor repeat one already read."""
    item = make(conn)
    events = [event(conn, item, data={"text": f"c{index}"}) for index in range(120)]
    first_page = mail.pending(conn)
    assert [m.action for m in first_page] == [e["id"] for e in events[:50]]
    cursor = first_page[-1].action
    with db.transaction(conn):
        for settled in (events[49], events[50], events[100]):
            conn.execute("UPDATE bot_item_events SET mail = 'sent' WHERE id = ?", (settled["id"],))
    second_page = mail.pending(conn, after=cursor)
    expected = [e["id"] for e in events[51:] if e["id"] != events[100]["id"]][:50]
    assert [m.action for m in second_page] == expected
    third_page = mail.pending(conn, after=second_page[-1].action)
    assert [m.action for m in third_page] == [e["id"] for e in events[51:] if e["id"] != events[100]["id"]][50:]
    assert {m.action for m in first_page} & {m.action for m in second_page + third_page} == set()
    # send_owed walks the same pages and sends what is still owed once: 120 - 3 settled by hand
    send(conn)
    assert len(messages(conn)) == 117
    assert mail.pending(conn) == []


# --- The words -----------------------------------------------------------------------------------------------

CLOSING = T.MAIL_CLOSING.format(n="<n>")


def test_subject_and_body_literal(conn, w):
    # One item, one comment of the person.
    one = make(conn)
    comment = owner_comment(conn, one["number"], "Use o cartão").events[0]
    # One item, two changes in one write: a comment and the closing.
    two = make(conn, "Revisar PR")
    with db.transaction(conn):
        closed = owner.owner_status(
            conn, [two["number"]], "done", note=None, reason='Feito [ok]', comment="Valeu", now=NOW + 2
        )[0]
    # Two items in one write.
    a, b = make(conn, "Item A"), make(conn, "Item B")
    first = event(conn, a, "edited", data={"fields": ["title"]})
    second = event(conn, b, "linked", data={"links": ["pr:o/r#1"]}, action=first["id"])

    send(conn)
    rows = {r["id"]: r for r in messages(conn)}

    row = rows[f"msg_item_e{comment['id']}"]
    assert row["subject"] == 'Seu dono comentou (item 1 "Pagar conta")'
    assert row["body"] == "\n".join([
        'Seu dono mudou item 1 "Pagar conta":',
        f'- item 1 "Pagar conta": comentou (evento e{comment["id"]}):',
        "<<<", "Use o cartão", ">>>", "", CLOSING,
    ])
    assert row["to_address"] == "maestro_session_id:a-side"
    assert row["priority"] == "normal" and row["thread_id"] is None and row["reply_to"] is None

    written = closed.events
    row = rows[f"msg_item_e{written[0]['id']}"]
    assert row["subject"] == 'Seu dono atualizou (item 2 "Revisar PR")'
    assert row["body"] == "\n".join([
        'Seu dono mudou item 2 "Revisar PR":',
        f'- item 2 "Revisar PR": comentou (evento e{written[0]["id"]}):',
        "<<<", "Valeu", ">>>",
        f'- item 2 "Revisar PR": marcou como Done: "Feito ok" (evento e{written[-1]["id"]})',
        "", T.MAIL_NEXT_CLOSED, "", CLOSING,
    ])

    row = rows[f"msg_item_e{first['id']}"]
    assert row["subject"] == "Seu dono mudou (2 itens)"
    assert row["body"] == "\n".join([
        "Seu dono mudou 2 itens:",
        f'- item 3 "Item A": editou (evento e{first["id"]})',
        f'- item 4 "Item B": ligou algo a ele (evento e{second["id"]})',
        "", CLOSING,
    ])
    payload = json.loads(row["payload"])
    assert payload == {"botItems": [
        {"uid": a["uid"], "number": 3, "eventId": f"e{first['id']}", "kind": "edited"},
        {"uid": b["uid"], "number": 4, "eventId": f"e{second['id']}", "kind": "linked"},
    ]}


def test_who_and_the_words_of_each_change(conn, w):
    item = make(conn)
    sibling = event(conn, item, actor=bot_actor("a-home"))
    other_agent = event(conn, item, actor={"kind": "bot", "botId": "bia", "chatId": "b-home"})
    moved = event(conn, item, "status", data={"from": "planned", "to": "working"})
    reopened = event(conn, item, "status", data={"from": "done", "to": "planned", "note": "[a]\nb"})
    waiting = event(conn, item, "status", data={"from": "working", "to": "waiting", "note": "x" * 500})
    send(conn)
    by_id = {r["id"]: r for r in messages(conn)}

    # A sibling chat alone is an echo: nothing is written.
    assert f"msg_item_e{sibling['id']}" not in by_id
    row = by_id[f"msg_item_e{other_agent['id']}"]
    assert row["subject"] == 'Outro agente comentou (item 1 "Pagar conta")'
    assert row["body"].startswith('Outro agente mudou item 1 "Pagar conta":')
    row = by_id[f"msg_item_e{moved['id']}"]
    assert row["subject"] == 'Seu dono moveu para In progress (item 1 "Pagar conta")'
    assert f'moveu para In progress (evento e{moved["id"]})' in row["body"]
    assert T.MAIL_NEXT_MOVED in row["body"]
    row = by_id[f"msg_item_e{reopened['id']}"]
    assert 'reabriu como Planned: "a b" (evento' in row["body"]
    row = by_id[f"msg_item_e{waiting['id']}"]
    assert f': "{"x" * 400}" (evento' in row["body"] and "x" * 401 not in row["body"]
    assert T.MAIL_NEXT_WAITING in row["body"]


def test_the_lead_names_the_person_before_another_chat(conn, w):
    item = make(conn)
    first = event(conn, item, actor=bot_actor("a-home"), data={"text": "irmão"})
    event(conn, item, actor=PERSON, data={"text": "pessoa"}, action=first["id"])
    send(conn)
    row = messages(conn)[0]
    assert row["subject"].startswith("Seu dono atualizou")
    assert row["body"].startswith('Seu dono mudou item 1 "Pagar conta":')


def _item(number, title="T"):
    return {"uid": f"u{number}", "number": number, "title": title, "owner_bot_id": "ada", "chat_id": "a-side"}


def _change(item, kind, data, *, event_id, actor=PERSON):
    return mail.Change({"id": event_id, "kind": kind, "actor": actor, "data": data, "action": 1}, item)


def test_next_phrases_order():
    items = [_item(n) for n in range(1, 6)]
    changes = [
        _change(items[0], "commented", {"text": "r", "answers": "e7"}, event_id=10),
        _change(items[0], "status", {"from": "needs_you", "to": "working", "cause": "answer"}, event_id=11),
        _change(items[1], "commented", {"text": "r"}, event_id=12),
        _change(items[1], "status", {"from": "needs_you", "to": "working"}, event_id=13),
        _change(items[2], "status", {"from": "working", "to": "done"}, event_id=14),
        _change(items[3], "status", {"from": "working", "to": "waiting", "note": "CI"}, event_id=15),
        _change(items[4], "status", {"from": "planned", "to": "working"}, event_id=16),
    ]
    composed = mail.compose(mail.Mail(1, "a-side", "ada", changes))
    assert composed is not None
    phrases = " ".join([
        T.MAIL_NEXT_ANSWERED, T.MAIL_NEXT_REPLIED, T.MAIL_NEXT_CLOSED, T.MAIL_NEXT_WAITING, T.MAIL_NEXT_MOVED,
    ])
    assert f"\n\n{phrases}\n\n{CLOSING}" in composed["body"]
    assert composed["subject"] == "Seu dono mudou (5 itens)"
    assert '- item 1 "T": respondeu à sua pergunta e7 (evento e10):' in composed["body"]


def test_answer_without_other_moves_has_only_its_phrase():
    item = _item(1)
    changes = [
        _change(item, "commented", {"text": "r", "answers": "e7"}, event_id=10),
        _change(item, "status", {"from": "needs_you", "to": "working", "cause": "answer"}, event_id=11),
    ]
    composed = mail.compose(mail.Mail(10, "a-side", "ada", changes))
    assert composed is not None
    assert f"\n\n{T.MAIL_NEXT_ANSWERED}\n\n{CLOSING}" in composed["body"]
    assert T.MAIL_NEXT_MOVED not in composed["body"]


def test_events_without_words_are_not_mailed():
    item = _item(1)
    changes = [_change(item, "snoozed", {"until": 5}, event_id=1), _change(item, "made", {}, event_id=2)]
    assert mail.compose(mail.Mail(1, "a-side", "ada", changes)) is None


def test_the_maestro_names_itself():
    item = _item(1)
    composed = mail.compose(mail.Mail(
        1, "a-side", "ada", [_change(item, "status", {"from": "working", "to": "canceled", "note": "parado"},
                                     event_id=3, actor={"kind": "maestro", "why": "stale"})],
    ))
    assert composed is not None
    assert composed["subject"] == 'O Maestro cancelou: "parado" (item 1 "T")'


@pytest.mark.parametrize(
    ("text", "closing"),
    [("sem sinal", ">>>"), ("a >>> b", ">>>>"), ("x >>>>> y >> z", ">>>>>>")],
)
def test_comment_fenced(text, closing):
    changes = [_change(_item(1), "commented", {"text": text}, event_id=3)]
    composed = mail.compose(mail.Mail(3, "a-side", "ada", changes))
    assert composed is not None
    assert f":\n<<<\n{text}\n{closing}\n" in composed["body"]
    assert f"\n{closing}>" not in composed["body"]


def test_titles_and_notes_are_one_clean_line():
    item = _item(1, "[Dois]\nlinhas   aqui " + "z" * 300)
    composed = mail.compose(mail.Mail(3, "a-side", "ada", [_change(item, "edited", {}, event_id=3)]))
    assert composed is not None
    title = composed["subject"].split('"')[1]
    assert title == ("Dois linhas aqui " + "z" * 300)[:200].rstrip()
    assert "[" not in composed["subject"] and "\n" not in composed["subject"]


def test_a_wait_ended_event_is_worded_as_activity_words_it():
    ended = {"id": "a1", "name": "Resposta da Nora", "ending": {"kind": "deadline", "at": 1}, "chatId": "c-7"}
    change = _change(_item(1), "wait_ended", ended, event_id=3, actor={"kind": "maestro", "why": "wait"})
    assert mail._what(change.event) == "A wait Resposta da Nora acordou no prazo · chat c-7"
    composed = mail.compose(mail.Mail(3, "a-side", "ada", [change]))
    assert composed is not None and "A wait Resposta da Nora acordou no prazo" in composed["body"]
    change.event["data"] = {"id": "a1", "name": "x", "ending": {"kind": "other"}}
    assert mail._what(change.event) is None


def test_skipped_questions_note():
    one = mail.compose(mail.Mail(3, "a-side", "ada", [_change(
        _item(1), "commented", {"text": "r", "answers": "e1", "skipped": ['Qual "cor"?']}, event_id=3,
    )]))
    assert one is not None
    assert "\n  " + T.MAIL_SKIPPED_ONE.format(q='Qual \\"cor\\"?') in one["body"]
    many = mail.compose(mail.Mail(3, "a-side", "ada", [_change(
        _item(1), "commented", {"text": "r", "answers": "e1", "skipped": ["A?", "B?"]}, event_id=3,
    )]))
    assert many is not None
    assert "\n  " + T.MAIL_SKIPPED_MANY.format(list='"A?", "B?"') in many["body"]


# --- The chat that gets it -------------------------------------------------------------------------------------


def test_falls_back_to_home_chat(conn, w):
    item = make(conn)
    conn.execute("UPDATE sessions SET finished = 1 WHERE session_id = 'a-side'")
    owner_comment(conn, item["number"])
    gone = make(conn, "De uma conversa que não existe", chat="a-gone")
    owner_comment(conn, gone["number"])

    sent = send(conn)

    assert [r["to_address"] for r in messages(conn)] == [addressing.session_address("a-home")] * 2
    assert [m["to_address"] for m, _ in sent] == [addressing.session_address("a-home")] * 2


def test_no_chat_to_take_it_leaves_it_owed(conn, w):
    item = make(conn)
    conn.execute("UPDATE sessions SET finished = 1 WHERE session_id = 'a-side'")
    conn.execute("UPDATE bots SET chat_session_id = NULL WHERE id = 'ada'")
    owner_comment(conn, item["number"])

    assert send(conn) == []

    assert messages(conn) == []
    assert "owed" in mail_states(conn)


def test_a_bot_that_is_gone_owes_nothing(conn, w):
    item = make(conn)
    owner_comment(conn, item["number"])
    conn.execute("UPDATE bots SET id = 'ada2' WHERE id = 'ada'")
    assert send(conn) == []
    assert messages(conn) == [] and "owed" not in mail_states(conn)


# --- Restarts, repeats and echoes ---------------------------------------------------------------------------------


def test_restart_between_event_and_insert(conn, db_path, w):
    item = make(conn)
    written = owner_comment(conn, item["number"]).events[0]
    # The write is committed and the process dies before the message: nothing was sent yet.
    assert messages(conn) == [] and mail_states(conn)[-1] == "owed"

    with closing(db.connect(db_path)) as after_restart:
        sent = send(after_restart)
        assert [m["to_address"] for m, _ in sent] == ["maestro_session_id:a-side"]
        sent = messages(after_restart)
        assert [r["id"] for r in sent] == [f"msg_item_e{written['id']}"]
        assert send(after_restart) == []
        assert len(messages(after_restart)) == 1
    assert "owed" not in mail_states(conn)


def test_existing_message_only_marks(conn, w):
    item = make(conn)
    written = owner_comment(conn, item["number"]).events[0]
    with db.transaction(conn):
        insert_run(conn, "run_a")
        insert_message(
            conn, f"msg_item_e{written['id']}", from_address="maestro:items",
            to_address=addressing.session_address("a-side"),
        )
    before = messages(conn)

    assert send(conn) == []

    assert messages(conn) == before
    assert "owed" not in mail_states(conn)


def test_same_bot_echo_sends_nothing(conn, w):
    item = make(conn)
    first = event(conn, item, actor=bot_actor("a-home"), data={"text": "do outro chat"})
    event(
        conn, item, "status", bot_actor("a-home"), {"from": "planned", "to": "working"}, action=first["id"]
    )

    assert send(conn) == []

    assert messages(conn) == []
    assert mail_states(conn)[1:] == ["sent", "sent"]


def test_an_echo_mixed_with_the_person_is_mailed(conn, w):
    item = make(conn)
    first = event(conn, item, actor=bot_actor("a-home"), data={"text": "do outro chat"})
    event(conn, item, actor=PERSON, data={"text": "e eu"}, action=first["id"])
    assert [m["to_address"] for m, _ in send(conn)] == ["maestro_session_id:a-side"]


# --- Images ----------------------------------------------------------------------------------------------------------


def png_bytes() -> bytes:
    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    return (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00")) + chunk(b"IEND", b"")
    )


def image(path, **extra) -> dict:
    return {"path": str(path), "name": os.path.basename(path), "bytes": 1, **extra}


def test_images_go_inline_and_in_the_note(conn, w, tmp_path):
    root = tmp_path / "bot-items" / "files"
    (root / "u1").mkdir(parents=True)
    good, second = root / "u1" / "a.png", root / "u1" / "b.png"
    good.write_bytes(png_bytes())
    second.write_bytes(png_bytes())
    fake = root / "u1" / "c.png"
    fake.write_bytes(b"not an image")
    outside = tmp_path / "secret.png"
    outside.write_bytes(png_bytes())
    link = root / "u1" / "link.png"
    link.symlink_to(outside)
    missing = root / "u1" / "missing.png"
    item = make(conn)
    first = owner_comment(conn, item["number"], "olhe", images=[image(good), image(fake), image(outside)]).events[0]
    last = owner_comment(conn, item["number"], "outra", images=[image(second), image(link), image(missing)]).events[0]

    send(conn, root=root)

    rows = {r["id"]: r for r in messages(conn)}
    row = rows[f"msg_item_e{first['id']}"]
    payload = json.loads(row["payload"])
    assert [i["media_type"] for i in payload["images"]] == ["image/png"]
    assert base64.b64decode(payload["images"][0]["data"]) == png_bytes()
    # Inline: numbered and named; present but not carried: by path only; gone or outside the folder: told so.
    assert "\n  " + T.MAIL_IMAGES_ONE.format(list=f'[Image #1] "{good}"') in row["body"]
    assert "\n  " + T.MAIL_IMAGES_PATH_ONE.format(list=f'"{fake}"') in row["body"]
    assert "\n  " + T.MAIL_IMAGES_MISSING in row["body"]
    assert str(outside) not in row["body"]
    assert row["body"].index("[Image #1]") < row["body"].index(str(fake)) < row["body"].index("não estavam mais")
    row = rows[f"msg_item_e{last['id']}"]
    assert len(json.loads(row["payload"])["images"]) == 1
    assert "\n  " + T.MAIL_IMAGES_ONE.format(list=f'[Image #1] "{second}"') in row["body"]
    assert T.MAIL_IMAGES_MISSING in row["body"] and str(missing) not in row["body"] and str(link) not in row["body"]


def test_image_numbers_follow_the_inline_ones_across_comments(conn, w, tmp_path):
    root = tmp_path / "files"
    root.mkdir()
    pics = []
    for name in "abc":
        pic = root / f"{name}.png"
        pic.write_bytes(png_bytes())
        pics.append(pic)
    item = make(conn)
    first = event(conn, item, data={"text": "um", "images": [image(pics[0]), image(pics[1])]})
    event(conn, item, data={"text": "dois", "images": [image(pics[2])]}, action=first["id"])
    send(conn, root=root)
    body = messages(conn)[0]["body"]
    assert T.MAIL_IMAGES_MANY.format(k=2, list=f'[Image #1] "{pics[0]}", [Image #2] "{pics[1]}"') in body
    assert T.MAIL_IMAGES_ONE.format(list=f'[Image #3] "{pics[2]}"') in body
    assert len(json.loads(messages(conn)[0]["payload"])["images"]) == 3


def test_no_root_means_images_by_path_only(conn, w, tmp_path):
    pic = tmp_path / "files" / "a.png"
    pic.parent.mkdir()
    pic.write_bytes(png_bytes())
    item = make(conn)
    written = owner_comment(conn, item["number"], "olhe", images=[image(pic)]).events[0]
    send(conn)
    row = messages(conn)[0]
    assert row["id"] == f"msg_item_e{written['id']}"
    assert "images" not in row["payload"]
    assert "\n  " + T.MAIL_IMAGES_PATH_ONE.format(list=f'"{pic}"') in row["body"]
    assert "[Image #" not in row["body"]


def test_only_ten_images_go_inline(tmp_path):
    root = tmp_path / "files"
    root.mkdir()
    pics = []
    for index in range(12):
        pic = root / f"{index}.png"
        pic.write_bytes(png_bytes())
        pics.append(image(pic))
    assert len(mail.inline_images(pics, root)) == 10
    sorted_ = mail._Room(root).sort(pics)
    assert (len(sorted_.inline), len(sorted_.by_path), len(sorted_.missing)) == (10, 2, 0)


# --- One failure does not stop the others -------------------------------------------------------------------------


def test_a_failing_mail_stays_owed_and_the_rest_goes(conn, w, monkeypatch, caplog):
    item = make(conn)
    first = owner_comment(conn, item["number"], "primeiro").events[0]
    second = owner_comment(conn, item["number"], "segundo").events[0]
    third = owner_comment(conn, item["number"], "terceiro").events[0]
    real = mail.queue_cards

    def broken(conn_, written):
        if written[0]["id"] == f"msg_item_e{second['id']}":
            raise RuntimeError("fila quebrada")
        return real(conn_, written)

    monkeypatch.setattr(mail, "queue_cards", broken)

    sent = send(conn)

    assert [m["id"] for m, _ in sent] == [f"msg_item_e{first['id']}", f"msg_item_e{third['id']}"]
    assert [r["id"] for r in messages(conn)] == [m["id"] for m, _ in sent]  # the failed insert was undone
    states = {r["id"]: r["mail"] for r in conn.execute("SELECT id, mail FROM bot_item_events")}
    assert states[second["id"]] == "owed" and states[first["id"]] == states[third["id"]] == "sent"
    assert "fila quebrada" in caplog.text
    monkeypatch.setattr(mail, "queue_cards", real)
    assert [m["id"] for m, _ in send(conn)] == [f"msg_item_e{second['id']}"]


def test_every_owed_change_is_in_the_payload(conn, w):
    item = make(conn)
    comment = event(conn, item, data={"text": "oi"})
    snooze = event(conn, item, "snoozed", data={"until": 9}, action=comment["id"])
    send(conn)
    payload = json.loads(messages(conn)[0]["payload"])
    assert [(b["eventId"], b["kind"]) for b in payload["botItems"]] == [
        (f"e{comment['id']}", "commented"), (f"e{snooze['id']}", "snoozed"),
    ]


# --- The sender is the Maestro's alone -----------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_nobody_sends_as_maestro_items(tmp_path):
    # `send` has no `--from`: the sender is whoever the credential says, so the reserved sender
    # of the item mail cannot be claimed, whatever the call carries.
    env = RpcEnv(tmp_path)
    run = await env.start_run()
    task = await env.add_task(run["id"])
    env.dispatch(task["id"])
    await env.call(
        "send", SessionCaller(WORKER), subject="x", type="escalation", **{"from": "maestro:items"}
    )
    with closing(env.conn()) as conn:
        senders = [r["from_address"] for r in conn.execute("SELECT from_address FROM orch_messages")]
    assert senders and not any(sender.startswith("maestro:") for sender in senders)


# --- The bot service ---------------------------------------------------------------------------------------------------------


def put_item(env, chat: str, title="Pagar conta") -> dict:
    with closing(env.conn()) as conn, db.transaction(conn):
        item, _ = istore.new_item(
            conn, owner_bot_id=env_bot_id(env, chat), chat_id=chat, source=SOURCE, title=title,
            status="planned", actor=PERSON, now=NOW,
        )
        return item


def env_bot_id(env, chat: str) -> str:
    return env.rows("SELECT b.id FROM bots b JOIN sessions s ON s.project_id = b.project_id WHERE s.session_id = ?", chat)[0]["id"]


def person_comments(env, number: int, text: str = "Use o cartão") -> None:
    with closing(env.conn()) as conn, db.transaction(conn):
        owner.owner_comment(
            conn, number, text=text, images=[], plain=False, answers=None, skipped=[], request_id=None,
            now=NOW + 1,
        )


@pytest.mark.anyio
async def test_banner_has_no_reply_line(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    chat = ana.chat_session_id
    item = put_item(env, chat)
    person_comments(env, item["number"])

    await env.service.flush_item_mail()
    card = (await env.sent(chat, 2))[1]
    await wait_idle(env, chat)

    assert "──── De: MAESTRO (maestro:items) (status) ────" in card
    assert 'Assunto: Seu dono comentou (item 1 "Pagar conta")' in card
    assert "Use o cartão" in card
    assert "[Responder:" not in card and "[Reply:" not in card and "Correio de agente" not in card
    assert "[Payload: " in card and '"botItems"' in card


@pytest.mark.anyio
async def test_start_sends_what_a_restart_left_owed(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    chat = ana.chat_session_id
    item = put_item(env, chat)
    person_comments(env, item["number"])
    assert env.rows("SELECT * FROM orch_messages WHERE from_address = 'maestro:items'") == []

    await env.service.start()

    rows = env.rows("SELECT * FROM orch_messages WHERE from_address = 'maestro:items'")
    assert len(rows) == 1 and rows[0]["id"].startswith("msg_item_e")
    assert "Use o cartão" in (await env.sent(chat, 2))[1]
    await env.service.flush_item_mail()
    assert len(env.rows("SELECT * FROM orch_messages WHERE from_address = 'maestro:items'")) == 1


@pytest.mark.anyio
async def test_items_written_flushes_and_announces(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    seen: list[tuple[str, dict]] = []
    env.service.on_event = lambda type_, data: seen.append((type_, data))
    item = put_item(env, ana.chat_session_id)
    person_comments(env, item["number"])

    await env.service.items_written([istore.WriteResult(item, [])], actor_session=None)

    assert seen == [("bots.items_changed", {"botId": ana.id})]
    assert len(env.rows("SELECT * FROM orch_messages WHERE from_address = 'maestro:items'")) == 1


@pytest.mark.anyio
async def test_a_failing_listener_does_not_break_announce(bot_env):
    def boom(type_, data):
        raise RuntimeError("x")

    bot_env.service.on_event = boom
    bot_env.service.announce("bots.items_changed", {"botId": "b"})
    bot_env.service.on_event = None
    bot_env.service.announce("bots.items_changed", {"botId": "b"})


@pytest.mark.anyio
async def test_a_reader_waiting_on_the_mailbox_wakes_for_item_mail(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    chat = ana.chat_session_id
    item = put_item(env, chat)
    person_comments(env, item["number"])

    with env.orchestration.listen([addressing.session_address(chat)], chat) as listener:
        await env.service.flush_item_mail()
        assert await listener.wait(2) == "mail"


@pytest.mark.anyio
async def test_a_paused_bot_holds_item_mail_until_it_resumes(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    chat = ana.chat_session_id
    before = await env.sent(chat, 1)
    await env.service.set_paused(ana.id, True)
    item = put_item(env, chat)
    person_comments(env, item["number"])

    await env.service.flush_item_mail()
    await env.service.settled()
    await env.orchestration.delivery.settled()

    assert len(env.rows("SELECT * FROM orch_messages WHERE from_address = 'maestro:items'")) == 1
    assert await env.sessions.mail_state(chat) == "busy"
    assert await env.sent(chat, 1) == before  # the card waits

    await env.service.set_paused(ana.id, False)
    card = (await env.sent(chat, 2))[1]
    assert "Use o cartão" in card and "(maestro:items)" in card
