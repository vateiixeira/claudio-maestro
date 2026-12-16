"""What the owner hears when a run does not go well, the card "Não começou" with its "Enviar de novo", the ends of a
wait (expired, deadline, cancelled) and the error a failed turn leaves on the run (reference L 5.2 to 5.4, 6.1, 6.3).
Real bot service on a fake agent."""

import asyncio
import json
from contextlib import closing

import pytest
from bots.conftest import bot_env  # noqa: F401
from bots.test_pending_sends import hold_a_turn, pending_rows, ready_bot, wait_idle

from automations.test_bot_results import dispatched_run, own_ids, run_row
from automations.test_bot_target import make, run_of
from claudio_maestro import db
from claudio_maestro.automations import (
    bot_runs,
    chat_rows,
    schedule,
    scheduler,
    store,
    texts,
)
from claudio_maestro.automations.bot_runs import (
    BotNotices,
    BotRunner,
    BotWaitEnds,
    SendAgainError,
    prompt_text,
)
from claudio_maestro.automations.dispatch import Refusal
from claudio_maestro.bots import items_store, turns
from claudio_maestro.bots import store as bot_store

pytestmark = pytest.mark.anyio

T0 = 1_800_000_000_000
DAY = 24 * 60 * 60 * 1000
NEW_CHAT = {"runsIn": "new", "resultsTo": "chat"}


@pytest.fixture(autouse=True)
def no_wait_for_dispatched(monkeypatch):
    monkeypatch.setattr(bot_runs, "DISPATCHED_WAIT_S", 0)


class Heard:
    """The events the screens are told (`announce`)."""

    def __init__(self, env) -> None:
        self.events: list[tuple[str, dict]] = []
        env.service.on_event = lambda type_, data: self.events.append((type_, data))

    def notices(self) -> list[dict]:
        return [data for type_, data in self.events if type_ == bot_runs.NOTICE_EVENT]


def failed_run(env, automation: dict, *, error: str = "o chat não aceitou", **extra) -> dict:
    """A run that never started: `dispatch_failed`, no chat."""
    run = run_of(env, automation)
    with closing(env.conn()) as conn, db.transaction(conn):
        return store.update_run(conn, run["id"], {"status": "dispatch_failed", "error": error, **extra}, now=T0 + 3_000)


def cards(env, chat: str, presentation: str) -> list:
    return [
        item for item in env.sessions.get(chat).builder.items
        if getattr(item, "presentation", None) == presentation
    ]


def fresh(env, bot):
    with closing(env.conn()) as conn:
        return bot_store.get_bot(conn, bot.id)


async def set_switches(env, bot, **changes) -> None:
    await env.service.update_settings(bot.id, {"notifications": {**fresh(env, bot).notifications, **changes}})


# --- The notices of the owner ---------------------------------------------------------------------------


async def test_notices_respect_switches(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    heard = Heard(env)
    notices = BotNotices(env.service)
    automation = make(env, bot, name="Revisão diária")

    notices.could_not_finish(bot.id, automation, "chat-9")
    [notice] = heard.notices()
    assert notice == {
        "id": f"bot-could-not-finish:{bot.id}:Revisão diária", "kind": "couldNotFinish", "botId": bot.id,
        "title": texts.NOTICE_TITLE.format(bot=bot.name), "body": texts.NOTICE_TURN_ENDED.format(automation="Revisão diária"),
        "sessionId": "chat-9",
    }
    # Without a chat to open, the Home Chat.
    notices.could_not_finish(bot.id, automation, "")
    assert heard.notices()[-1]["sessionId"] == bot.chat_session_id

    # Every one of the switches silences every one of the notices.
    for silence in ({"muted": True}, {"couldNotFinish": False}):
        heard.events.clear()
        await set_switches(env, bot, **silence)
        notices.could_not_finish(bot.id, automation, "chat-9")
        notices.not_launched(automation)
        notices.refused(automation, Refusal("botFolderMissing", texts.BOT_FOLDER_MISSING))
        assert heard.notices() == [], silence
        await set_switches(env, bot, muted=False, couldNotFinish=True)
    heard.events.clear()
    await env.service.set_paused(bot.id, True)
    notices.could_not_finish(bot.id, automation, "chat-9")
    notices.not_launched(automation)
    assert heard.notices() == []
    await env.service.set_paused(bot.id, False)
    with closing(env.conn()) as conn, db.transaction(conn):
        bot_store.save_bots_settings(conn, {"enabled": False})
    notices.could_not_finish(bot.id, automation, "chat-9")
    assert heard.notices() == []


async def test_a_refusal_is_told_only_for_the_folder_of_the_bot(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    heard = Heard(env)
    notices = BotNotices(env.service)
    automation = make(env, bot, name="Revisão diária")
    for code in ("botPaused", "botsOff", "botMissing", "automationChanged", "botChatGone"):
        notices.refused(automation, Refusal(code, "x"))
    assert heard.notices() == []
    notices.refused(automation, Refusal("botFolderMissing", texts.BOT_FOLDER_MISSING))
    [notice] = heard.notices()
    assert notice["body"] == texts.NOTICE_FOLDER_MISSING.format(automation="Revisão diária")
    assert notice["title"] == texts.NOTICE_TITLE.format(bot=bot.name)
    # Not told for an automation of a project.
    heard.events.clear()
    project = make(env, None, name="Projeto", bot_id=None)
    notices.refused(project, Refusal("botFolderMissing", texts.BOT_FOLDER_MISSING))
    notices.not_launched(project)
    notices.could_not_finish("gone", project, "chat")
    assert heard.notices() == []


async def test_not_launched_is_told_once_per_automation(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    heard = Heard(env)
    notices = BotNotices(env.service)
    first, second = make(env, bot, name="Um"), make(env, bot, name="Dois")
    notices.not_launched(first)
    notices.not_launched(first)
    notices.not_launched(second)
    assert [n["body"] for n in heard.notices()] == [
        texts.NOTICE_NOT_STARTED.format(automation="Um"), texts.NOTICE_NOT_STARTED.format(automation="Dois"),
    ]
    # Silenced by a switch, it is not spent: it is told when the switch is back.
    third = make(env, bot, name="Três")
    await set_switches(env, bot, muted=True)
    notices.not_launched(third)
    assert len(heard.notices()) == 2
    await set_switches(env, bot, muted=False)
    notices.not_launched(third)
    assert len(heard.notices()) == 3


async def test_notices_do_not_raise_while_the_maestro_closes(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    notices = BotNotices(env.service)
    automation = make(env, bot)
    run = failed_run(env, automation)
    env.service.on_event = lambda *_: (_ for _ in ()).throw(RuntimeError("closed"))
    await env.service.aclose()
    notices.not_launched(automation, run)
    notices.could_not_finish(bot.id, automation, "chat")
    notices.refused(automation, Refusal("botFolderMissing", "x"))
    notices.not_launched({**automation, "bot_id": "gone"}, run)


async def test_the_runner_tells_the_owner_through_the_same_notices(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    heard = Heard(env)
    runner = BotRunner(env.service, BotNotices(env.service))
    _, run = dispatched_run(env, bot, name="Revisão diária")
    await runner.deliver(run["id"], "failure", None, message_ids=own_ids(run))
    [notice] = heard.notices()
    assert notice["body"] == texts.NOTICE_TURN_ENDED.format(automation="Revisão diária")
    assert notice["sessionId"] == "run-chat"


# --- The error of a failed turn ---------------------------------------------------------------------------


async def test_the_error_of_a_failed_turn_is_the_error_of_the_run(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    runner = BotRunner(env.service)
    _, run = dispatched_run(env, bot)
    await runner.deliver(run["id"], "failure", None, message_ids=own_ids(run), error="Limite de uso atingido.")
    final = run_row(env, run["id"])
    assert (final["status"], final["error"], final["error_code"]) == (
        "dispatch_failed", "Limite de uso atingido.", "turnEndedUnfinished",
    )
    assert final["error_params"] == {"outcome": "failure"}
    # Without a reason the standard words.
    _, other = dispatched_run(env, bot)
    await runner.deliver(other["id"], "interrupted", None, message_ids=own_ids(other), error="  ")
    assert run_row(env, other["id"])["error"] == texts.TURN_ENDED_UNFINISHED.format(outcome="interrupted")


# --- The card "Não começou" and "Enviar de novo" ----------------------------------------------------------


async def test_not_started_card_and_send_again_once(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    heard = Heard(env)
    notices = BotNotices(env.service)
    runner = BotRunner(env.service, notices)
    automation = make(env, bot, name="Revisão diária", target=NEW_CHAT, prompt="revise os PRs")
    run = failed_run(env, automation, error="x" * 3_000)

    notices.not_launched(automation, run)

    [card] = cards(env, home, "automation-run-not-started")
    assert card.text == texts.NOTICE_NOT_STARTED.format(automation="Revisão diária")
    fields = card.automation_card
    assert fields["presentation"] == "automation-run-not-started"
    assert fields["error"] == "x" * 2_000
    assert fields["text"] == prompt_text(automation, run) == "revise os PRs"
    assert fields["run"]["runId"] == run["id"] and fields["run"]["automation"]["name"] == "Revisão diária"
    assert isinstance(fields["at"], int)
    assert [n["body"] for n in heard.notices()] == [texts.NOTICE_NOT_STARTED.format(automation="Revisão diária")]

    again = await runner.send_again(run["id"])

    # It went to the chat of the card, with an id of its own, and the run is what it was: failed, with its try spent.
    sent = await env.sent(home, 2)
    assert sent[-1].endswith("revise os PRs")
    new_id = again["message_id"]
    assert new_id and new_id != turns.run_message_id(run["id"])
    assert (again["run_id"], again["session_id"], again["queued"]) == (run["id"], home, False)
    await wait_idle(env, home)
    result = [e["data"] for e in env.events if e["type"] == "turn.result" and e["session_id"] == home][-1]
    assert result["message_ids"] == [new_id]
    await env.service.settled()
    final = run_row(env, run["id"])
    assert (final["status"], final["sent_again"], final["error"]) == ("dispatch_failed", True, "x" * 3_000)
    assert env.rows("SELECT * FROM bot_automation_notes") == []
    assert env.rows("SELECT sent_again FROM automation_not_started") == [{"sent_again": 1}]

    # Once in the life of the run.
    with pytest.raises(SendAgainError) as refused:
        await runner.send_again(run["id"])
    assert (refused.value.code, str(refused.value)) == ("already_sent", texts.RUN_ALREADY_SENT)
    assert len(await env.sent(home, 2)) == 2


async def test_send_again_to_a_busy_chat_waits_in_the_queue_with_its_own_id(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    runner = BotRunner(env.service, BotNotices(env.service))
    automation = make(env, bot, target=NEW_CHAT)
    run = failed_run(env, automation)
    BotNotices(env.service).not_launched(automation, run)
    gate = await hold_a_turn(env, bot)

    again = await runner.send_again(run["id"])

    # Taken by the queue; the row remembers the run and the id the agent will be given.
    new_id = again["message_id"]
    assert again["queued"] is True
    [row] = pending_rows(env, home)
    assert row["automation_run_id"] == f"again:{new_id}:{run['id']}"
    gate.steps[0].release.set()
    await gate.reached(2)
    gate.steps[1].release.set()
    await wait_idle(env, home)
    result = [e["data"] for e in env.events if e["type"] == "turn.result" and e["session_id"] == home][-1]
    assert result["message_ids"] == [new_id]
    await env.service.settled()
    assert run_row(env, run["id"])["status"] == "dispatch_failed"


def test_the_refs_of_the_queue_name_the_run_and_the_id_of_the_message():
    from claudio_maestro.bots.service import run_ref_parts

    assert run_ref_parts("run-1") == ("run-1", turns.run_message_id("run-1"), "prompt")
    assert run_ref_parts("result:run-1") == ("run-1", turns.result_message_id("run-1"), "result")
    assert run_ref_parts("again:abc-123:run-1") == ("run-1", "abc-123", "again")


async def test_send_again_goes_to_the_chat_of_the_run_while_it_is_open(bot_env):
    from bots.test_chats import side_chat

    env = bot_env
    bot = await ready_bot(env)
    chat = side_chat(env, bot)
    env.sessions.get(chat)  # a card is shown only in a conversation that is in memory
    runner = BotRunner(env.service, BotNotices(env.service))
    automation = make(env, bot, target={"runsIn": "chat", "chat": {"sessionId": chat}, "resultsTo": "chat"})
    run = failed_run(env, automation)
    BotNotices(env.service).not_launched(automation, run)
    assert cards(env, chat, "automation-run-not-started") and not cards(env, bot.chat_session_id, "automation-run-not-started")
    again = await runner.send_again(run["id"])
    assert again["session_id"] == chat
    assert (await env.sent(chat))[-1].endswith("revise os PRs")


async def test_send_again_refusals_spend_nothing(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    runner = BotRunner(env.service)
    automation = make(env, bot, target=NEW_CHAT)
    run = failed_run(env, automation)
    BotNotices(env.service).not_launched(automation, run)

    with pytest.raises(SendAgainError) as refused:
        await runner.send_again("missing")
    assert (refused.value.code, str(refused.value)) == ("run_not_found", texts.SEND_AGAIN_NOT_FOUND)
    # A run with no card (it did start, or it was stranded by a restart) has nothing to send again.
    _, started = dispatched_run(env, bot)
    with pytest.raises(SendAgainError) as refused:
        await runner.send_again(started["id"])
    assert refused.value.code == "run_not_found"
    # A bot that is paused takes nothing, and the try is still there for later.
    await env.service.set_paused(bot.id, True)
    with pytest.raises(SendAgainError) as refused:
        await runner.send_again(run["id"])
    assert refused.value.code == "botPaused"
    assert run_row(env, run["id"])["sent_again"] is False
    assert env.rows("SELECT sent_again FROM automation_not_started") == [{"sent_again": 0}]
    await env.service.set_paused(bot.id, False)
    await runner.send_again(run["id"])
    assert (await env.sent(home, 2))[-1].endswith("revise os PRs")


async def test_a_send_again_that_fails_leaves_the_run_failed_and_the_try_spent(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    runner = BotRunner(env.service)
    automation = make(env, bot, target=NEW_CHAT)
    run = failed_run(env, automation)
    BotNotices(env.service).not_launched(automation, run)

    async def refuse(*args, **kwargs):
        raise RuntimeError("o chat caiu")

    monkeypatch.setattr(env.service, "run_send", refuse)
    with pytest.raises(SendAgainError) as failed:
        await runner.send_again(run["id"])
    assert str(failed.value) == "o chat caiu"
    final = run_row(env, run["id"])
    assert (final["status"], final["sent_again"]) == ("dispatch_failed", True)
    with pytest.raises(SendAgainError) as again:
        await runner.send_again(run["id"])
    assert again.value.code == "already_sent"


async def test_two_send_agains_at_once_send_once(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    runner = BotRunner(env.service)
    automation = make(env, bot, target=NEW_CHAT)
    run = failed_run(env, automation)
    BotNotices(env.service).not_launched(automation, run)
    results = await asyncio.gather(runner.send_again(run["id"]), runner.send_again(run["id"]), return_exceptions=True)
    assert sum(isinstance(r, dict) for r in results) == 1
    assert sum(isinstance(r, SendAgainError) and r.code == "already_sent" for r in results) == 1
    await wait_idle(env, home)
    assert len(await env.sent(home, 2)) == 2
    assert runner._again_locks == {}  # nobody uses it any more: it is dropped


async def test_the_lock_of_a_run_is_not_made_again_while_someone_waits_for_it(bot_env, monkeypatch):
    env = bot_env
    runner = BotRunner(env.service)
    active, peak = 0, 0

    async def hold(run_id: str) -> dict:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.05)
        active -= 1
        return {}

    monkeypatch.setattr(runner, "_send_again", hold)
    first = asyncio.create_task(runner.send_again("r1"))
    await asyncio.sleep(0.01)
    second = asyncio.create_task(runner.send_again("r1"))  # waits for the lock the first holds
    await first
    # The first is out and the second holds the lock now: a third must wait for it, not make a lock of its own.
    third = asyncio.create_task(runner.send_again("r1"))
    await asyncio.gather(second, third)
    assert peak == 1 and runner._again_locks == {}


async def test_send_again_works_for_a_wait_whose_run_was_deleted_on_the_next_tick(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    notices = BotNotices(env.service)
    runner = BotRunner(env.service, notices)
    wait = wait_of(env, bot, prompt="avise do prazo", once={"by": T0 + DAY}, bot_target=NEW_CHAT)
    run = failed_run(env, wait)
    text = prompt_text(wait, run)
    assert "avise do prazo" in text and text != "avise do prazo"  # the line that says why it came
    notices.not_launched(wait, run)
    # The scheduler deletes the wait, and its runs with it, on the tick after the run failed.
    with closing(env.conn()) as conn, db.transaction(conn):
        store.delete_automation(conn, wait["id"])
    assert run_row(env, run["id"]) is None

    again = await runner.send_again(run["id"])

    assert (await env.sent(home, 2))[-1] == text
    assert again["session_id"] == home
    with pytest.raises(SendAgainError) as twice:
        await runner.send_again(run["id"])
    assert twice.value.code == "already_sent"


async def test_the_card_goes_to_the_home_chat_when_the_chosen_chat_is_gone(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    notices = BotNotices(env.service)
    automation = make(env, bot, target={"runsIn": "chat", "chat": {"sessionId": "gone-chat"}, "resultsTo": "chat"})
    notices.not_launched(automation, failed_run(env, automation))
    assert len(cards(env, bot.chat_session_id, "automation-run-not-started")) == 1


async def test_the_card_is_written_even_when_the_notice_is_silenced(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    heard = Heard(env)
    await set_switches(env, bot, muted=True)
    notices = BotNotices(env.service)
    automation = make(env, bot, target=NEW_CHAT)
    notices.not_launched(automation, failed_run(env, automation))
    assert heard.notices() == []
    assert len(cards(env, bot.chat_session_id, "automation-run-not-started")) == 1


# --- The ends of a wait ------------------------------------------------------------------------------------


class Launcher:
    def __init__(self) -> None:
        self.ids: list[str] = []

    async def launch(self, run_id: str) -> None:
        self.ids.append(run_id)


def link_item(env, bot, automation: dict, title: str = "Item") -> dict:
    with closing(env.conn()) as conn, db.transaction(conn):
        item, _ = items_store.new_item(
            conn, owner_bot_id=bot.id, chat_id=bot.chat_session_id, source={"kind": "home", "title": None},
            title=title, status="planned", description=None, done_means=None,
            links=[("automation", automation["id"])], made_by=None,
            actor={"kind": "bot", "botId": bot.id, "chatId": bot.chat_session_id}, now=T0,
        )
    return item


def wait_events(env) -> list[dict]:
    rows = env.rows("SELECT * FROM bot_item_events WHERE kind = 'wait_ended' ORDER BY id")
    return [{**row, "data": json.loads(row["data"]), "actor": json.loads(row["actor"])} for row in rows]


def wait_of(env, bot, **extra) -> dict:
    row = {
        "name": "Lembrete", "target": {"runsIn": "chat", "resultsTo": "chat"}, "rrule": "",
        "dtstart": schedule.EVENT_ONLY[1], "once": {}, "next_run_at": None, "created_at": T0, **extra,
    }
    return make(env, bot, **row)


def scheduler_of(env, launcher: Launcher, now: int) -> scheduler.Scheduler:
    return scheduler.Scheduler(
        env.db_path, launcher=launcher, wait_ends=BotWaitEnds(env.service, lambda: now),
        clock=lambda: now, monotonic=lambda: 1_000.0,
    )


async def test_wait_expired_card_and_items(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    heard = Heard(env)
    wait = wait_of(env, bot)
    item = link_item(env, bot, wait)
    unlinked = link_item(env, bot, {"id": "other"}, "outro")
    now = T0 + 31 * DAY

    await scheduler_of(env, Launcher(), now).pass_once(now)

    # The card is in the Home Chat and the automation is gone.
    [card] = cards(env, bot.chat_session_id, "wait-ended")
    assert card.automation_card["ending"] == {"kind": "expired", "at": now}
    assert card.automation_card["automation"]["id"] == wait["id"] and card.text == "A wait Lembrete expirou sem acordar"
    with closing(env.conn()) as conn:
        assert store.get_automation(conn, wait["id"]) is None
    # Each linked item says it expired, by the Maestro, with nothing owed.
    [event] = wait_events(env)
    assert event["item_uid"] == item["uid"] and event["actor"] == {"kind": "maestro", "why": "wait"}
    assert event["data"]["ending"] == {"kind": "expired", "at": now} and event["mail"] is None
    assert ("bots.items_changed", {"botId": bot.id}) in heard.events
    with closing(env.conn()) as conn:
        assert items_store.get_item(conn, unlinked["uid"])["version"] == unlinked["version"]


async def test_the_card_of_an_expired_wait_goes_to_the_chat_it_was_to_wake(bot_env):
    from bots.test_chats import side_chat

    env = bot_env
    bot = await ready_bot(env)
    chat = side_chat(env, bot)
    env.sessions.get(chat)
    wait = make(
        env, bot, name="Lembrete", target={"runsIn": "chat", "chat": {"sessionId": chat}}, rrule="",
        dtstart=schedule.EVENT_ONLY[1], once={}, next_run_at=None, created_at=T0,
    )
    BotWaitEnds(env.service, lambda: T0).expired(wait)
    assert len(cards(env, chat, "wait-ended")) == 1 and cards(env, bot.chat_session_id, "wait-ended") == []


async def test_a_wait_that_ends_with_its_run_writes_deadline_in_the_items(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    by = T0 + DAY
    wait = wait_of(env, bot, once={"by": by})
    item = link_item(env, bot, wait)
    with closing(env.conn()) as conn, db.transaction(conn):
        run, _ = store.create_run(conn, wait, trigger="scheduled", scheduled_for=by, now=by)
        store.update_run(conn, run["id"], {
            "status": "completed", "session_id": "chat-3", "dispatched_at": by + 5_000,
        }, now=by + 6_000)
    now = by + 60_000

    await scheduler_of(env, Launcher(), now).pass_once(now)

    [event] = wait_events(env)
    assert event["item_uid"] == item["uid"]
    assert event["data"]["ending"] == {"kind": "deadline", "at": by}
    assert event["data"]["chatId"] == "chat-3" and event["data"]["runId"] == run["id"]
    with closing(env.conn()) as conn:
        assert store.get_automation(conn, wait["id"]) is None


async def test_a_wait_whose_run_never_opened_a_chat_leaves_nothing_in_the_items(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    by = T0 + DAY
    wait = wait_of(env, bot, once={"by": by})
    link_item(env, bot, wait)
    with closing(env.conn()) as conn, db.transaction(conn):
        run, _ = store.create_run(conn, wait, trigger="scheduled", scheduled_for=by, now=by)
        store.update_run(conn, run["id"], {"status": "dispatch_failed", "error": "x"}, now=by + 6_000)
    now = by + 60_000
    await scheduler_of(env, Launcher(), now).pass_once(now)
    assert wait_events(env) == []
    with closing(env.conn()) as conn:
        assert store.get_automation(conn, wait["id"]) is None  # it ends all the same


async def test_wait_cancelled_on_delete(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    wait = wait_of(env, bot, once={"by": T0 + DAY})
    item = link_item(env, bot, wait)
    ends = BotWaitEnds(env.service, lambda: T0 + 1_000)

    assert ends.cancelled(wait) is True

    with closing(env.conn()) as conn:
        assert store.get_automation(conn, wait["id"])["cancelled_wait_at"] == T0 + 1_000
    [event] = wait_events(env)
    assert event["item_uid"] == item["uid"] and event["data"]["ending"] == {"kind": "cancelled", "at": T0 + 1_000}
    # Once only: the item already says it ended.
    assert ends.cancelled(wait) is True
    assert len(wait_events(env)) == 1

    # A wait whose run started is not cancelled by being deleted, nor is an automation that is no wait.
    started = wait_of(env, bot, once={"by": T0 + DAY}, id="started-wait")
    link_item(env, bot, started, "outro")
    with closing(env.conn()) as conn, db.transaction(conn):
        store.create_run(conn, started, trigger="scheduled", scheduled_for=T0 + DAY, now=T0 + DAY)
    assert ends.cancelled(started) is False
    assert ends.cancelled(make(env, bot)) is False
    assert len(wait_events(env)) == 1


async def test_a_cancelled_wait_leaves_its_card_in_the_chat_so_it_comes_back_on_a_reload(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    wait = wait_of(env, bot, once={"by": T0 + DAY})
    ends = BotWaitEnds(env.service, lambda: T0 + 1_000)

    assert ends.cancelled(wait) is True

    [card] = cards(env, bot.chat_session_id, "wait-ended")
    assert card.id == f"automation-card:wait-ended:{wait['id']}"
    assert card.automation_card["ending"] == {"kind": "cancelled", "at": T0 + 1_000}
    assert card.automation_card["automation"]["id"] == wait["id"] and card.text == "A wait Lembrete foi cancelada"
    # Kept with the chat's lines, so a reload brings it back.
    with closing(env.conn()) as conn:
        [row] = [r for r in chat_rows.for_session(conn, bot.chat_session_id) if r["presentation"] == "wait-ended"]
    assert row["payload"]["ending"]["kind"] == "cancelled"


async def test_a_wait_deleted_after_its_run_started_is_not_a_cancelled_card(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    by = T0 + DAY
    wait = wait_of(env, bot, once={"by": by})
    with closing(env.conn()) as conn, db.transaction(conn):
        store.create_run(conn, wait, trigger="scheduled", scheduled_for=by, now=by)
    assert BotWaitEnds(env.service, lambda: by + 1).cancelled(wait) is False
    assert cards(env, bot.chat_session_id, "wait-ended") == []


async def test_a_wait_deleted_after_its_run_started_records_how_the_run_ended(bot_env):
    """Deleting the wait drops its runs: the items keep how the wait ended (reference L 6.1), not `cancelled`."""
    env = bot_env
    bot = await ready_bot(env)
    by = T0 + DAY
    wait = wait_of(env, bot, once={"by": by})
    item = link_item(env, bot, wait)
    with closing(env.conn()) as conn, db.transaction(conn):
        run, _ = store.create_run(conn, wait, trigger="scheduled", scheduled_for=by, now=by)
        store.update_run(conn, run["id"], {
            "status": "dispatched", "session_id": "chat-3", "dispatched_at": by + 5_000,
        }, now=by + 5_000)
    ends = BotWaitEnds(env.service, lambda: by + 60_000)

    assert ends.cancelled(wait) is False  # it was not cancelled: its run had started

    [event] = wait_events(env)
    assert event["item_uid"] == item["uid"] and event["data"]["ending"] == {"kind": "deadline", "at": by}
    assert event["data"]["chatId"] == "chat-3" and event["data"]["runId"] == run["id"]
    with closing(env.conn()) as conn:
        assert store.get_automation(conn, wait["id"])["cancelled_wait_at"] is None


async def test_a_failing_end_of_wait_does_not_stop_the_scheduler_from_ending_it(bot_env, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    wait = wait_of(env, bot)
    link_item(env, bot, wait)
    monkeypatch.setattr(items_store, "record_wait_ended", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    monkeypatch.setattr(env.sessions, "add_automation_card", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("y")))
    now = T0 + 31 * DAY
    await scheduler_of(env, Launcher(), now).pass_once(now)
    with closing(env.conn()) as conn:
        assert store.get_automation(conn, wait["id"]) is None
