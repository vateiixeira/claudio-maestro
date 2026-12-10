"""A worker started for an item (`worker-start --item`, RB C.5.1 and C.2.5.1): the Dispatch keeps
`bot-item:<uid>`, the item links it in the same transaction and, for the bot's own start, moves to
In progress; a follow-up or a retry stays on the first link; the report names the item (the hint
under its body)."""

import json
from contextlib import closing

import pytest
from git_helpers import git_home  # noqa: F401
from orchestration.test_bot_workers import BotWorkerEnv
from orchestration.test_workers import refused, settle

from claudio_maestro import db
from claudio_maestro.bots import items, store
from claudio_maestro.bots import items_store as istore
from claudio_maestro.bots import items_texts as T

pytestmark = pytest.mark.anyio

NOW = 5_000


class ItemEnv(BotWorkerEnv):
    """Two bots with a chat each, and a stand-in for the bot service that hears of the writes."""

    def __init__(self, tmp_path) -> None:
        super().__init__(tmp_path)
        self.written: list[tuple[list, str | None]] = []

        async def heard(results, *, actor_session):
            self.written.append((results, actor_session))

        self.service.on_item_written = heard

    def make_item(self, chat: str, status: str = "planned", title: str = "Corrigir o bug", **fields):
        """An item of the bot of `chat`, in `status`, written as the bot itself would."""
        with closing(self.conn()) as conn, db.transaction(conn):
            bot = store.bot_of_session(conn, chat)
            item = items.add(conn, bot, chat, title=title, now=NOW, **fields).item
            if status in ("working",):
                items.set_item(conn, bot, chat, item["number"], status="in-progress", now=NOW + 1)
            elif status == "waiting":
                items.set_item(conn, bot, chat, item["number"], status="waiting", note="o CI", now=NOW + 1)
            elif status == "needs_you":
                items.set_item(
                    conn, bot, chat, item["number"], status="needs-you", comment="Qual caminho?", now=NOW + 1
                )
            elif status == "needs_you_ask":
                items.set_item(
                    conn, bot, chat, item["number"], status="needs-you", now=NOW + 1,
                    asks=[{"prompt": "Qual caminho?", "options": [{"label": "A"}, {"label": "B"}]}],
                )
            elif status == "done":
                items.done(conn, bot, chat, item["number"], note=None, now=NOW + 1)
            elif status == "canceled":
                items.cancel(conn, bot, chat, item["number"], reason="não vale", now=NOW + 1)
            return istore.get_item(conn, item["uid"])

    def item(self, uid: str) -> dict:
        with closing(self.conn()) as conn:
            return istore.get_item(conn, uid)

    def links_of(self, uid: str) -> list[dict]:
        with closing(self.conn()) as conn:
            return istore.get_links(conn, uid)

    def events_of(self, uid: str) -> list[dict]:
        with closing(self.conn()) as conn:
            return istore.get_events(conn, uid)

    def origin_of(self, dispatch_id: str) -> str | None:
        return self.dispatch_row(dispatch_id)["origin_ref"]


@pytest.fixture
async def env(tmp_path, git_home):
    environment = ItemEnv(tmp_path)
    yield environment
    await environment.service.aclose()
    await environment.sessions.shutdown()


def statuses(events: list[dict]) -> list[str]:
    return [e["data"]["to"] for e in events if e["kind"] == "status"]


@pytest.mark.parametrize("status", ["planned", "waiting", "needs_you"])
async def test_item_origin_links_and_moves(env, status):
    item = env.make_item(env.chat, status)
    receipt = await env.bot_start(item=str(item["number"]))

    assert receipt["state"] == "ready"
    assert receipt["linkedItem"] == {"number": item["number"], "title": "Corrigir o bug", "chat": "Chat"}
    assert env.origin_of(receipt["dispatchId"]) == f"bot-item:{item['uid']}"
    assert [(link["kind"], link["ref"]) for link in env.links_of(item["uid"])] == [
        ("dispatch", receipt["dispatchId"])
    ]
    after = env.item(item["uid"])
    assert after["status"] == "working" and after["question_event"] is None
    events = env.events_of(item["uid"])
    assert events[-2]["kind"] == "linked" and events[-1]["kind"] == "status"
    assert events[-1]["data"]["to"] == "working"
    assert events[-2]["actor"] == {"kind": "bot", "botId": after["owner_bot_id"], "chatId": env.chat}
    assert events[-2]["action"] == events[-1]["action"] == events[-2]["id"]
    # Its own chat started it: no mail for the chat that already knows.
    assert [e["mail"] for e in events[-2:]] == [None, None]
    # The bot service hears of it once, after the commit, as the chat that started it.
    [(results, actor)] = env.written
    assert actor == env.chat and results[0].item["uid"] == item["uid"]
    assert [e["kind"] for e in results[0].events] == ["linked", "status"]


async def test_working_item_stays_working(env):
    item = env.make_item(env.chat, "working")
    before = len(env.events_of(item["uid"]))
    receipt = await env.bot_start(item=str(item["number"]))
    assert statuses(env.events_of(item["uid"])).count("working") == 1
    assert len(env.events_of(item["uid"])) == before + 1  # the link only
    assert receipt["linkedItem"]["number"] == item["number"]


async def test_item_origin_keeps_needs_you_with_ask(env):
    item = env.make_item(env.chat, "needs_you_ask")
    receipt = await env.bot_start(item=str(item["number"]))
    after = env.item(item["uid"])
    # The question still waits for its owner: the worker is linked, the item stays where it is.
    assert after["status"] == "needs_you" and after["question_event"] == item["question_event"]
    assert [link["ref"] for link in env.links_of(item["uid"])] == [receipt["dispatchId"]]
    assert env.events_of(item["uid"])[-1]["kind"] == "linked"


async def test_item_by_uid_is_found_too(env):
    item = env.make_item(env.chat)
    receipt = await env.bot_start(item=item["uid"])
    assert receipt["linkedItem"]["number"] == item["number"]


async def test_other_bot_worker_never_moves(env):
    item = env.make_item(env.chat, "planned")
    receipt = await env.bot_start(chat=env.rival_chat, item=str(item["number"]))

    after = env.item(item["uid"])
    assert after["status"] == "planned"
    assert [link["ref"] for link in env.links_of(item["uid"])] == [receipt["dispatchId"]]
    [linked] = [e for e in env.events_of(item["uid"]) if e["kind"] == "linked"]
    assert linked["actor"]["chatId"] == env.rival_chat and linked["mail"] == "owed"
    assert env.origin_of(receipt["dispatchId"]) == f"bot-item:{item['uid']}"


async def test_closed_item_refused(env):
    done = env.make_item(env.chat, "done", title="Já feito")
    gone = env.make_item(env.chat, "canceled", title="Cancelado")
    before = env.everything()
    for item, chat, text in (
        (done, env.chat, T.ITEM_ORIGIN_CLOSED_OWN.format(n=done["number"], status="done")),
        (gone, env.chat, T.ITEM_ORIGIN_CLOSED_OWN.format(n=gone["number"], status="canceled")),
        (done, env.rival_chat, T.ITEM_ORIGIN_CLOSED_OTHER.format(n=done["number"], status="done")),
    ):
        error = await refused(env.bot_start(chat=chat, item=str(item["number"])))
        assert error.code == "item_closed" and error.message == text
        assert env.everything() == before
    assert env.written == []
    assert [e["kind"] for e in env.events_of(done["uid"])][-1] == "status"


async def test_item_origin_refusals_leave_nothing(env):
    item = env.make_item(env.chat)
    await env.start_run()
    before = env.everything()
    # A plain coordinator is no bot's chat.
    error = await refused(env.start(item=str(item["number"])))
    assert error.code == "invalid_argument" and error.message == T.ITEM_ORIGIN_ONLY_BOT
    # An item that does not exist, by number and by uid.
    error = await refused(env.bot_start(item="999"))
    assert (error.code, error.message) == ("not_found", T.ITEM_NOT_FOUND.format(n=999))
    error = await refused(env.bot_start(item="nunca-existiu"))
    assert error.code == "not_found" and error.message == T.ITEM_NEVER_MADE.format(uid="nunca-existiu")
    assert env.everything() == before
    assert env.written == []
    assert env.links_of(item["uid"]) == []


async def test_a_worker_never_starts_for_an_item(env):
    item = env.make_item(env.chat)
    first = await env.bot_start()
    before = env.everything()
    error = await refused(env.bot_start(chat=first["sessionId"], item=str(item["number"])))
    assert error.message == T.ITEM_ORIGIN_ONLY_BOT
    assert env.everything() == before


async def test_a_full_item_refuses_before_anything_starts(env):
    item = env.make_item(env.chat)
    with closing(env.conn()) as conn, db.transaction(conn):
        for number in range(istore.LINKS_MAX):
            conn.execute(
                "INSERT INTO bot_item_links (item_uid, kind, ref, added_event) VALUES (?, 'url', ?, 1)",
                (item["uid"], f"https://exemplo.test/{number}"),
            )
    before = env.everything()
    error = await refused(env.bot_start(item=str(item["number"])))
    assert error.code == "invalid_argument" and error.message == T.LINKS_LIMIT
    assert env.everything() == before


async def test_origin_without_item_is_empty(env):
    receipt = await env.bot_start()
    assert env.origin_of(receipt["dispatchId"]) is None and "linkedItem" not in receipt
    assert env.written == []


async def finish(env, receipt: dict) -> None:
    await env.report(receipt)


async def test_follow_up_keeps_origin_single_link(env):
    item = env.make_item(env.chat)
    other = env.make_item(env.chat, title="Outro")
    receipt = await env.bot_start(item=str(item["number"]))
    await finish(env, receipt)

    plain = await env.call(
        "send", env.session(env.chat), to=f"dispatch:{receipt['dispatchId']}", subject="Mais",
        body="Ajuste o teste.",
    )
    assert plain["delivery"] == "follow_up" and "linkedItem" not in plain
    assert env.origin_of(plain["dispatchId"]) == f"bot-item:{item['uid']}"
    assert [link["ref"] for link in env.links_of(item["uid"])] == [receipt["dispatchId"]]
    assert len(env.written) == 1

    # `--item` of the same item names it again: still one link, and nothing is written.
    await finish(env, plain)
    again = await env.call(
        "send", env.session(env.chat), to=f"dispatch:{receipt['dispatchId']}", subject="De novo",
        body="Mais.", item=str(item["number"]),
    )
    assert again["linkedItem"]["number"] == item["number"]
    assert env.origin_of(again["dispatchId"]) == f"bot-item:{item['uid']}"
    assert len(env.links_of(item["uid"])) == 1 and len(env.written) == 1

    # Another item takes the follow-up as a worker of its own.
    await finish(env, again)
    moved = await env.call(
        "send", env.session(env.chat), to=f"dispatch:{receipt['dispatchId']}", subject="Outra",
        body="Agora outra.", item=str(other["number"]),
    )
    assert env.origin_of(moved["dispatchId"]) == f"bot-item:{other['uid']}"
    assert [link["ref"] for link in env.links_of(other["uid"])] == [moved["dispatchId"]]
    assert env.item(other["uid"])["status"] == "working"
    assert len(env.links_of(item["uid"])) == 1


async def test_follow_up_item_needs_a_bot_chat_and_an_open_item(env):
    item = env.make_item(env.chat)
    done = env.make_item(env.chat, "done", title="Fechado")
    receipt = await env.bot_start(item=str(item["number"]))
    await finish(env, receipt)
    before = env.everything()
    error = await refused(env.call(
        "send", env.session(env.chat), to=f"dispatch:{receipt['dispatchId']}", subject="x",
        body="y", item=str(done["number"]),
    ))
    assert error.code == "item_closed"
    assert env.everything() == before


async def test_send_item_only_starts_a_follow_up(env):
    from claudio_maestro.bots import texts

    item = env.make_item(env.chat)
    receipt = await env.bot_start()
    before = env.rows("SELECT COUNT(*) AS n FROM orch_messages")[0]["n"]
    # The worker still works: the message would be plain mail, which `--item` cannot start anything from.
    error = await refused(env.call(
        "send", env.session(env.chat), to=f"dispatch:{receipt['dispatchId']}", subject="x", body="y",
        item=str(item["number"]),
    ))
    assert (error.code, error.message) == ("invalid_argument", texts.REQUEST_ITEM_FOLLOW_UP_ONLY)
    assert env.rows("SELECT COUNT(*) AS n FROM orch_messages")[0]["n"] == before
    # A message that gives no more work is no follow-up either.
    error = await refused(env.call(
        "send", env.session(env.chat), to=f"dispatch:{receipt['dispatchId']}", subject="x", body="y",
        type="question", item=str(item["number"]),
    ))
    assert error.message == texts.REQUEST_ITEM_FOLLOW_UP_ONLY
    # And a Run or a conversation has no item to start for.
    error = await refused(env.call(
        "send", env.session(env.chat), to="run:run_x", subject="x", body="y", item=str(item["number"])
    ))
    assert error.message == texts.REQUEST_ITEM_NEEDS_BOT
    assert env.links_of(item["uid"]) == [] and env.written == []


async def test_send_item_keeps_the_cause_the_send_would_give_without_it(env):
    """A `--item` that cannot start a follow-up still says what the same send says without it
    (the Dispatch gone, a worker that ended taking only follow-up types): the generic refusal of
    `--item` is for a send that would otherwise have gone through."""
    from claudio_maestro.orchestration import texts as orchestration_texts

    item = env.make_item(env.chat)
    receipt = await env.bot_start(item=str(item["number"]))
    await finish(env, receipt)
    before = env.everything()
    target = f"dispatch:{receipt['dispatchId']}"
    plain = await refused(env.call(
        "send", env.session(env.chat), to=target, subject="x", body="y", type="question",
    ))
    assert (plain.code, plain.message) == ("dispatch_inactive", orchestration_texts.FOLLOW_UP_ONLY_PLAIN)
    error = await refused(env.call(
        "send", env.session(env.chat), to=target, subject="x", body="y", type="question",
        item=str(item["number"]),
    ))
    assert (error.code, error.message) == (plain.code, plain.message)
    gone = await refused(env.call(
        "send", env.session(env.chat), to="dispatch:ctx_nope", subject="x", body="y", type="question",
        item=str(item["number"]),
    ))
    assert gone.code == "dispatch_not_found"
    assert env.everything() == before


async def test_retry_keeps_the_origin_without_a_new_link(env):
    item = env.make_item(env.chat)
    first = await env.bot_start(item=str(item["number"]))
    await env.call("workerStop", env.session(env.chat), dispatch=first["dispatchId"])
    retried = await env.call(
        "workerStart", env.session(env.chat), task=first["taskId"], retry_of=first["dispatchId"]
    )
    assert retried["dispatchId"] != first["dispatchId"] and "linkedItem" not in retried
    assert env.origin_of(retried["dispatchId"]) == f"bot-item:{item['uid']}"
    # The retry is the same worker: the item still links the first Dispatch only.
    assert [link["ref"] for link in env.links_of(item["uid"])] == [first["dispatchId"]]
    assert len(env.written) == 1


# --- The hint under the report ----------------------------------------------------------------


def report_card(env, chat: str, after: int = 0) -> str:
    cards = [text for text in env.sent(chat) if "(worker_done)" in text]
    return cards[after]


async def test_report_hint_in_banner(env):
    item = env.make_item(env.chat, done_means="Os testes passam")
    receipt = await env.bot_start(item=str(item["number"]))
    await env.report(receipt)
    await settle(lambda: any("(worker_done)" in text for text in env.sent(env.chat)))

    card = report_card(env, env.chat)
    hint = (
        f'Este worker foi iniciado para o item {item["number"]}, "Corrigir o bug" (In progress). '
        "Done means: Os testes passam. Se este resultado muda o item, atualize-o com "
        f'maestro bot item <cancel|comment|done|set> {item["number"]}.'
    )
    assert T.REPORT_HINT.format(
        n=item["number"], title="Corrigir o bug", Status="In progress",
        done_means=T.REPORT_HINT_DONE_MEANS.format(text="Os testes passam."),
    ) == hint
    # After the body, before the payload and the follow-up line.
    lines = card.splitlines()
    body = lines.index("Fez, achou, falta nada.")
    assert lines[body + 1] == hint
    assert lines[body + 2].startswith("[Payload:")


async def test_report_hint_follows_the_item_as_it_is_now(env):
    item = env.make_item(env.chat, done_means="Pronto!")
    receipt = await env.bot_start(item=str(item["number"]))
    with closing(env.conn()) as conn, db.transaction(conn):
        bot = store.bot_of_session(conn, env.chat)
        items.done(conn, bot, env.chat, item["number"], note="feito", now=NOW + 5)
    await env.report(receipt)
    await settle(lambda: any("(worker_done)" in text for text in env.sent(env.chat)))
    card = report_card(env, env.chat)
    # A closed item gets it too, with its status now; a text that ends in a mark gets no period.
    assert (
        f'Este worker foi iniciado para o item {item["number"]}, "Corrigir o bug" (Done). Done means: Pronto! '
        "Se este resultado muda o item"
    ) in card


async def test_report_without_an_item_has_no_hint(env):
    receipt = await env.bot_start()
    await env.report(receipt)
    await settle(lambda: any("(worker_done)" in text for text in env.sent(env.chat)))
    assert "Este worker foi iniciado" not in report_card(env, env.chat)


async def test_report_hint_without_done_means_and_on_a_follow_up(env):
    item = env.make_item(env.chat)
    receipt = await env.bot_start(item=str(item["number"]))
    await env.report(receipt)
    await settle(lambda: any("(worker_done)" in text for text in env.sent(env.chat)))
    assert (
        f'Este worker foi iniciado para o item {item["number"]}, "Corrigir o bug" (In progress). '
        "Se este resultado muda o item"
    ) in report_card(env, env.chat)
    follow = await env.call(
        "send", env.session(env.chat), to=f"dispatch:{receipt['dispatchId']}", subject="Mais", body="x"
    )
    await env.report(follow)
    await settle(lambda: len([t for t in env.sent(env.chat) if "(worker_done)" in t]) == 2)
    assert "Este worker foi iniciado para o item" in report_card(env, env.chat, 1)


async def test_check_full_gives_the_hint_of_a_report_too_big_for_a_card(env):
    """A report over 256 KiB reaches the chat as a pointer to `check`; `check --full` builds the
    banner, which carries the hint under the body as the card of a small report does."""
    item = env.make_item(env.chat, done_means="Os testes passam")
    receipt = await env.bot_start(item=str(item["number"]))
    await env.call(
        "send", env.session(receipt["sessionId"]), type="worker_done", subject="done",
        body="Começo. " + "x" * (300 * 1024) + " Fim.",
        payload=json.dumps({
            "taskId": receipt["taskId"], "dispatchId": receipt["dispatchId"], "outcome": "succeeded",
        }),
    )
    await settle(lambda: any("maestro orchestration check" in text for text in env.sent(env.chat)))
    assert not any("Este worker foi iniciado" in text for text in env.sent(env.chat))  # a pointer: no body

    checked = await env.call("check", env.session(env.chat), all=True)
    banner = checked["formatted"]
    hint = (
        f'Este worker foi iniciado para o item {item["number"]}, "Corrigir o bug" (In progress). '
        "Done means: Os testes passam. Se este resultado muda o item, atualize-o com "
        f'maestro bot item <cancel|comment|done|set> {item["number"]}.'
    )
    lines = banner.splitlines()
    body = next(i for i, line in enumerate(lines) if line.endswith(" Fim."))
    assert lines[body + 1] == hint
    assert lines[body + 2].startswith("[Payload:")
