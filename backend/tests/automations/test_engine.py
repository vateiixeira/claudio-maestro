"""The engine: the pieces of the package put together the way the app puts them (one notices, one runner of each
kind, one recovery), a run going from the service to its end, and what the app does with it. Real bot service and
real sessions on a fake agent."""

import asyncio
from contextlib import closing

import pytest
from bots.conftest import bot_env  # noqa: F401
from bots.test_pending_sends import ready_bot
from bots.test_rpc import project

from automations.test_service import DAILY, PERSON, T0, refused
from claudio_maestro import db
from claudio_maestro.automations import store, texts
from claudio_maestro.automations.bot_runs import prompt_text
from claudio_maestro.automations.engine import AutomationEngine
from claudio_maestro.bots.errors import BotError

pytestmark = pytest.mark.anyio

WAIT = 5.0


@pytest.fixture
async def engine(bot_env):
    env = bot_env
    built = AutomationEngine(env.db_path, bots=env.service, sessions=env.sessions, on_changed=lambda: None)
    # The app forwards the events of the sessions to the engine where it forwards them to the bots.
    forward = env.service.on_session_event

    def both(event: dict) -> None:
        forward(event)
        built.on_session_event(event)

    env.service.on_session_event = both
    yield built
    await built.aclose()


async def until(predicate) -> None:
    async with asyncio.timeout(WAIT):
        while not predicate():
            await asyncio.sleep(0.01)


def run_row(env, run_id: str) -> dict:
    with closing(env.conn()) as conn:
        return store.get_run(conn, run_id)


def project_fields(**extra) -> dict:
    return {"name": "Revisão", "prompt": "revise", "rrule": DAILY, "dtstart": T0, "repo": "name:alfa", **extra}


async def test_run_now_of_a_project_goes_from_the_service_to_its_end(bot_env, engine):
    env = bot_env
    project(env, "alfa")
    automation = await engine.service.create(project_fields(), caller=PERSON)
    run = await engine.service.run_now(automation["id"], caller=PERSON)
    await until(lambda: run_row(env, run["id"])["status"] == "completed")
    final = run_row(env, run["id"])
    assert final["session_id"] and final["trigger"] == "manual"
    assert any(client.sent for client in env.factory.clients)


async def test_run_now_of_a_bot_reaches_its_chat(bot_env, engine):
    env = bot_env
    bot = await ready_bot(env)
    automation = await engine.service.create(
        {"name": "Lembrete", "prompt": "diga oi", "rrule": DAILY, "dtstart": T0, "bot": {"botId": bot.id}}, caller=PERSON,
    )
    run = await engine.service.run_now(automation["id"], caller=PERSON)
    await until(lambda: run_row(env, run["id"])["status"] in ("dispatched", "completed"))
    chat = run_row(env, run["id"])["session_id"]
    assert chat and chat != bot.chat_session_id  # runsIn new: its own conversation
    sent = await env.sent(chat)
    assert sent[0].endswith("diga oi") or "diga oi" in sent[0]


async def test_a_send_that_fails_before_the_chat_takes_it_is_told_with_the_card(bot_env, engine, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    automation = await engine.service.create(
        {
            "name": "Revisão diária", "prompt": "revise os PRs", "rrule": DAILY, "dtstart": T0,
            "bot": {"botId": bot.id, "runsIn": "chat"},
        },
        caller=PERSON,
    )
    heard: list[tuple[str, dict]] = []
    env.service.on_event = lambda type_, data: heard.append((type_, data))

    async def refuse(*args, **kwargs):
        raise BotError("bot_chat_refused", "o chat não aceitou")

    monkeypatch.setattr(env.service, "run_send", refuse)
    run = await engine.service.run_now(automation["id"], caller=PERSON)
    await until(lambda: run_row(env, run["id"])["status"] == "dispatch_failed")
    failed = run_row(env, run["id"])
    assert failed["error"] == texts.HOME_CHAT_REFUSED
    [saved] = env.rows("SELECT * FROM automation_not_started")
    assert saved["run_id"] == run["id"] and saved["automation_id"] == automation["id"]
    assert saved["text"] == prompt_text(automation, failed) and saved["error"] == texts.HOME_CHAT_REFUSED
    assert saved["bot_id"] == bot.id
    notices = [data for type_, data in heard if type_ == "bots.automation_notice"]
    assert [n["body"] for n in notices] == [texts.NOTICE_NOT_STARTED.format(automation="Revisão diária")]


async def test_an_unexpected_error_in_the_target_tells_the_owner_without_a_card(bot_env, engine, monkeypatch):
    env = bot_env
    bot = await ready_bot(env)
    automation = await engine.service.create(
        {"name": "Revisão", "prompt": "p", "rrule": DAILY, "dtstart": T0, "bot": {"botId": bot.id}}, caller=PERSON,
    )
    heard: list[tuple[str, dict]] = []
    env.service.on_event = lambda type_, data: heard.append((type_, data))

    def broken(self_automation):
        raise RuntimeError("disco pegando fogo")

    monkeypatch.setattr(engine.bot_runner, "resolve", broken)
    run = await engine.service.run_now(automation["id"], caller=PERSON)
    await until(lambda: run_row(env, run["id"])["status"] == "dispatch_failed")
    assert run_row(env, run["id"])["error"] == "disco pegando fogo"
    assert env.rows("SELECT * FROM automation_not_started") == []
    assert [n["body"] for t, n in heard if t == "bots.automation_notice"] == [
        texts.NOTICE_NOT_STARTED.format(automation="Revisão")
    ]


async def test_cancel_goes_through_the_dispatcher(bot_env, engine):
    env = bot_env
    project(env, "alfa")
    automation = await engine.service.create(project_fields(), caller=PERSON)
    run = await engine.service.run_now(automation["id"], caller=PERSON)
    await until(lambda: run_row(env, run["id"])["status"] == "completed")
    same = await engine.service.cancel_run(automation["id"], run["id"], caller=PERSON)
    assert same["status"] == "completed"  # a final run comes back as it is
    missing = await refused(engine.service.cancel_run, automation["id"], "nao-existe", caller=PERSON)
    assert missing.code == "run_not_found"


async def test_deleting_a_bot_takes_its_automations_and_cancels_what_flies(bot_env, engine, monkeypatch):
    env = bot_env
    bot = await ready_bot(env, "Ana")
    other = await ready_bot(env, "Bia")
    mine = await engine.service.create(
        {"name": "A", "prompt": "p", "rrule": DAILY, "dtstart": T0, "bot": {"botId": bot.id}}, caller=PERSON,
    )
    theirs = await engine.service.create(
        {"name": "B", "prompt": "p", "rrule": DAILY, "dtstart": T0, "bot": {"botId": other.id}}, caller=PERSON,
    )
    with closing(env.conn()) as conn, db.transaction(conn):
        run, _ = store.create_run(conn, mine, trigger="manual", scheduled_for=T0, now=T0)
        store.update_run(conn, run["id"], {"status": "dispatched"}, now=T0)
    assert env.service.before_delete is not None
    cancelled: list[tuple[str, str]] = []
    real_cancel = engine.dispatcher.cancel

    async def spy(automation_id: str, run_id: str) -> dict:
        cancelled.append((automation_id, run_id))
        return await real_cancel(automation_id, run_id)

    monkeypatch.setattr(engine.dispatcher, "cancel", spy)
    await env.service.delete(bot.id)
    assert cancelled == [(mine["id"], run["id"])]  # only the run in flight, and the other bot's is left alone
    with closing(env.conn()) as conn:
        assert store.get_automation(conn, mine["id"]) is None and store.get_run(conn, run["id"]) is None
        assert store.get_automation(conn, theirs["id"]) is not None


async def test_a_bot_that_cannot_be_cleaned_still_gets_deleted(bot_env, engine, monkeypatch):
    env = bot_env
    bot = await ready_bot(env, "Ana")

    async def broken(bot_id: str) -> None:
        raise RuntimeError("falhou")

    env.service.before_delete = broken
    await env.service.delete(bot.id)
    assert env.rows("SELECT id FROM bots WHERE id = ?", bot.id) == []


async def test_the_scheduler_asks_the_engine_whether_an_automation_can_start(bot_env, engine):
    env = bot_env
    bot = await ready_bot(env, "Ana")
    project(env, "alfa")
    on_bot = await engine.service.create(
        {"name": "A", "prompt": "p", "rrule": DAILY, "dtstart": T0, "bot": {"botId": bot.id}}, caller=PERSON,
    )
    on_project = await engine.service.create(project_fields(), caller=PERSON)
    assert engine.refusal(on_bot) is None and engine.refusal(on_project) is None
    await env.service.set_paused(bot.id, True)
    code, message = engine.refusal(on_bot)
    assert (code, message) == ("botPaused", texts.BOT_PAUSED.format(bot="Ana"))
    with closing(env.conn()) as conn, conn:
        conn.execute("DELETE FROM projects WHERE id = ?", (on_project["project_id"],))
    code, message = engine.refusal({**on_project, "project_id": 9999})
    assert message == texts.PROJECT_GONE


async def test_the_sweep_closes_the_runs_of_both_runners(bot_env, engine, monkeypatch):
    calls: list[tuple[str, int]] = []

    async def bots_sweep(now):
        calls.append(("bots", now))

    async def projects_sweep(now):
        calls.append(("projects", now))
        raise RuntimeError("one failing sweep does not stop the other")

    monkeypatch.setattr(engine.recovery, "sweep", bots_sweep)
    monkeypatch.setattr(engine.project_runner, "sweep", projects_sweep)
    await engine.sweep(123)
    assert calls == [("bots", 123), ("projects", 123)]


async def test_closing_stops_the_launches(bot_env, engine):
    env = bot_env
    project(env, "alfa")
    automation = await engine.service.create(project_fields(), caller=PERSON)
    await engine.aclose()
    run = await engine.service.run_now(automation["id"], caller=PERSON)
    # A stopped scheduler spawns no launch: there is no task and no run in flight to wait for.
    assert engine.scheduler._tasks == set() and engine.scheduler._launching == set()
    assert run_row(env, run["id"])["status"] == "pending"  # nothing starts once the engine is closed
    await engine.aclose()  # twice is harmless


async def test_the_engine_shares_one_notices_and_one_recovery(bot_env, engine):
    assert engine.dispatcher._notices is engine.notices and engine.bot_runner._notices is engine.notices
    assert engine.recovery._runner is engine.bot_runner and engine.recovery._notices is engine.notices
    assert engine.scheduler._recovery == engine.recovery.reconcile
    assert bot_env.service.on_run_turn_end == engine.bot_runner.on_run_turn_end


async def test_the_sweep_gives_the_routines_their_minute(bot_env, engine, monkeypatch):
    ticks: list[int] = []

    async def tick(now: int) -> None:
        ticks.append(now)

    monkeypatch.setattr(engine.routines, "tick", tick)
    await engine.sweep(1_800_000_000_000)
    assert ticks == [1_800_000_000_000]


async def test_a_routine_that_breaks_never_stops_the_sweep(bot_env, engine, monkeypatch):
    swept: list[str] = []

    async def bot_sweep(now: int) -> None:
        swept.append("bots")

    async def project_sweep(now: int) -> None:
        swept.append("projects")

    async def tick(now: int) -> None:
        raise RuntimeError("quebrou")

    monkeypatch.setattr(engine.recovery, "sweep", bot_sweep)
    monkeypatch.setattr(engine.project_runner, "sweep", project_sweep)
    monkeypatch.setattr(engine.routines, "tick", tick)
    await engine.sweep(1)
    assert swept == ["bots", "projects"]


async def test_the_engine_closes_the_routines(bot_env, engine, monkeypatch):
    closed: list[str] = []

    async def aclose() -> None:
        closed.append("routines")

    monkeypatch.setattr(engine.routines, "aclose", aclose)
    await engine.aclose()
    assert closed == ["routines"]


async def test_deliver_github_event_opens_the_bot_chat_once(bot_env, engine):
    from claudio_maestro.automations import chat_rows, events, views

    bot = await ready_bot(bot_env)
    now = int(engine.service._clock())
    rule = events.parse_rule("github.comment subject=org/repo#5 from=@Dana contains=review")
    with closing(bot_env.conn()) as conn, db.transaction(conn):
        automation = store.insert_automation(conn, {
            "name": "Review", "prompt": "Read the comment", "rrule": "", "dtstart": 0,
            "timezone": "UTC", "bot_id": bot.id, "on_rules": [rule], "bot_target": {"runsIn": "new"},
        }, now=now)
    place = {"kind": "pr", "repo": "org/repo", "number": 5, "url": "https://github.com/org/repo/pull/5",
             "commentId": 11, "commentKind": "comment"}
    event = {"source": "github", "event": "comment", "deliveryId": "comment:11", "subject": "org/repo#5",
             "occurredAt": now, "actor": "dana", "text": "Please REVIEW this >>>", "url": place["url"], "place": place}
    await engine.deliver_event(automation["id"], rule["id"], {**event, "actor": "somebody"})
    await engine.deliver_event(automation["id"], rule["id"], event)
    await engine.deliver_event(automation["id"], rule["id"], event)
    with closing(bot_env.conn()) as conn:
        [run] = store.runs_page(conn, automation_id=automation["id"])[0]
    await until(lambda: run_row(bot_env, run["id"])["status"] in ("dispatched", "completed"))
    run = run_row(bot_env, run["id"])
    assert views.run_view(run)["place"] == place
    [prompt] = await bot_env.sent(run["session_id"])
    assert "[Maestro event: GitHub · comment" in prompt
    assert ">>>>" in prompt
    await until(lambda: bool(bot_env.rows("SELECT place FROM automation_run_messages WHERE run_id = ?", run["id"])))
    with closing(bot_env.conn()) as conn:
        assert chat_rows.run_origins(conn, run["session_id"])(prompt, run["message_id"])["place"] == place
        store.delete_automation(conn, automation["id"])
        assert chat_rows.run_origins(conn, run["session_id"])(prompt, run["message_id"])["place"] == place


async def test_github_comments_wait_persist_and_batch_after_the_active_run(bot_env, engine, monkeypatch):
    from claudio_maestro.automations import events

    bot = await ready_bot(bot_env)
    rule = events.parse_rule("github.comment subject=org/repo#5")
    now = int(engine.service._clock())
    with closing(bot_env.conn()) as conn, db.transaction(conn):
        automation = store.insert_automation(conn, {
            "name": "Review", "prompt": "Read comments", "rrule": "", "dtstart": 0,
            "timezone": "UTC", "bot_id": bot.id, "on_rules": [rule],
        }, now=now)
    launched = []
    monkeypatch.setattr(engine._event_runs, "_launch", launched.append)
    place = {"kind": "pr", "repo": "org/repo", "number": 5, "url": "https://github.com/org/repo/pull/5"}

    async def deliver(number):
        await engine.deliver_event(automation["id"], rule["id"], {
            "source": "github", "event": "comment", "deliveryId": f"comment:{number}", "subject": "org/repo#5",
            "occurredAt": now + number, "actor": "dana", "text": f"comment {number}",
            "place": {**place, "commentId": number, "commentKind": "comment"},
        })

    await deliver(1)
    [first] = launched
    await deliver(3)
    await deliver(2)
    await deliver(3)
    assert launched == [first]
    assert len(bot_env.rows("SELECT * FROM github_pending")) == 2
    with closing(bot_env.conn()) as conn, db.transaction(conn):
        store.update_run(conn, first, {"status": "completed"}, now=now)
    await engine.flush_events()
    assert len(launched) == 2
    second = run_row(bot_env, launched[-1])
    assert second["place"]["commentId"] == 3
    assert second["occurrence_count"] == 2
    assert [event["deliveryId"] for event in second["event"]["batch"]] == ["comment:2", "comment:3"]
    assert bot_env.rows("SELECT * FROM github_pending") == []


async def test_paused_bot_keeps_wait_until_first_accepted_event(bot_env, engine, monkeypatch):
    from claudio_maestro.automations import events, waits

    bot = await ready_bot(bot_env)
    await bot_env.service.set_paused(bot.id, True)
    rule = events.parse_rule("github.ci_passed subject=org/repo#5")
    now = int(engine.service._clock())
    with closing(bot_env.conn()) as conn, db.transaction(conn):
        automation = store.insert_automation(conn, {
            "name": "Review", "prompt": "Read CI", "rrule": "", "dtstart": 0,
            "timezone": "UTC", "bot_id": bot.id, "on_rules": [rule], "once": {},
        }, now=now)
    launched = []
    monkeypatch.setattr(engine._event_runs, "_launch", launched.append)
    event = {"source": "github", "event": "ci_passed", "deliveryId": "ci:1", "subject": "org/repo#5",
             "occurredAt": now, "actor": None}
    await engine.deliver_event(automation["id"], rule["id"], event)
    assert launched == []
    assert len(bot_env.rows("SELECT * FROM github_pending")) == 1
    await bot_env.service.set_paused(bot.id, False)
    await engine.flush_events()
    [run_id] = launched
    assert waits.claims(run_row(bot_env, run_id))
    await engine.deliver_event(automation["id"], rule["id"], {**event, "deliveryId": "ci:2"})
    assert launched == [run_id]
    assert bot_env.rows("SELECT * FROM github_pending") == []



async def test_github_events_respect_grace_and_the_workflow_rule_save_time(bot_env, engine, monkeypatch):
    from claudio_maestro.automations import events

    bot = await ready_bot(bot_env)
    now = int(engine.service._clock())
    rule = events.parse_rule('github.workflow_finished in=org/repo run=11 contains="[conclusion=FAILURE]"')
    rule["savedAt"] = now - 60_000
    ci = events.parse_rule("github.ci_passed subject=org/repo#5")
    with closing(bot_env.conn()) as conn, db.transaction(conn):
        automation = store.insert_automation(conn, {
            "name": "Review", "prompt": "Read CI", "rrule": "", "dtstart": 0,
            "timezone": "UTC", "bot_id": bot.id, "on_rules": [rule, ci], "missed_run_grace_minutes": 0,
        }, now=now - 240_000)
    launched = []
    monkeypatch.setattr(engine._event_runs, "_launch", launched.append)
    event = {"source": "github", "event": "workflow_finished", "deliveryId": "run:11", "subject": "org/repo",
             "runId": "11", "occurredAt": now, "result": "failure"}
    await engine.deliver_event(automation["id"], rule["id"], {**event, "occurredAt": now - 90_000})
    await engine.deliver_event(automation["id"], rule["id"], {**event, "result": "success"})
    assert launched == []
    stale = {"source": "github", "event": "ci_passed", "deliveryId": "ci:1", "subject": "org/repo#5",
             "occurredAt": now - 180_000}
    await engine.deliver_event(automation["id"], ci["id"], stale)
    with closing(bot_env.conn()) as conn:
        [row] = store.runs_page(conn, automation_id=automation["id"])[0]
    assert row["status"] == "skipped_missed"
    assert launched == []
    await engine.deliver_event(automation["id"], rule["id"], event)
    [run_id] = launched
    assert run_row(bot_env, run_id)["event"]["result"] == "failure"
