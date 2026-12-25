"""The automation lines of a chat (cards, result notes) and the origin of the messages of a run survive a reload
(marco 52, task 1): they are saved with the conversation, put back in place by their time, and the message a run
sent carries `origin.kind == "automation_run"` live and after the load. Real sessions on a fake agent and a fake
history."""

import asyncio
import hashlib
import sqlite3
import threading
from contextlib import closing, suppress
from pathlib import Path
from typing import Any

import pytest
from bots.conftest import bot_env  # noqa: F401
from bots.test_automation_send import new_run
from bots.test_pending_sends import ready_bot, wait_idle
from history_fakes import user_entry

from automations.test_bot_target import T0, deliver, make, run_of
from automations.test_project_runs import Env as ProjectEnv
from claudio_maestro import db
from claudio_maestro.agent.fake import FakeAgentFactory
from claudio_maestro.automations import chat_rows
from claudio_maestro.automations import store as automations
from claudio_maestro.automations.bot_runs import BotNotices, BotRunner
from claudio_maestro.bots import turns
from claudio_maestro.history import Transcript
from claudio_maestro.sessions import SendWithdrawnError, SessionManager

pytestmark = pytest.mark.anyio

SESSION = "chat-1"
CARD = {"presentation": "automation-run-not-started", "runName": "Revisão", "error": "o chat não aceitou"}


class HistoryEnv:
    """A manager over a database with one saved conversation (`SESSION`): three user messages, at 100, 200 and 300."""

    def __init__(self, tmp_path: Path, *, history_limit: int = 500) -> None:
        self.db_path = tmp_path / "data" / "maestro.db"
        db.init_db(self.db_path)
        folder = tmp_path / "home" / "app"
        folder.mkdir(parents=True)
        with closing(db.connect(self.db_path)) as conn:
            project_id = conn.execute(
                "INSERT INTO projects (name, path, color, position, created_at) VALUES ('app', ?, '#ff8800', 0, 0)",
                (str(folder),),
            ).lastrowid
            conn.execute(
                "INSERT INTO sessions (session_id, project_id, cwd, title, created_at, last_activity_at, last_seen_at,"
                " finished) VALUES (?, ?, ?, 'Antiga', 1, 2, 2, 0)",
                (SESSION, project_id, str(folder)),
            )
        self.entries = [user_entry(f"m{n}", SESSION, uuid=f"u{n}") for n in (1, 2, 3)]
        self.times = {"u1": 100, "u2": 200, "u3": 300}
        self.manager = self.new_manager(history_limit)

    def new_manager(self, history_limit: int = 500) -> SessionManager:
        return SessionManager(
            self.db_path, lambda event: None, agent_factory=FakeAgentFactory(script=None),
            history_exists=lambda sid, cwd: True,
            read_transcript=lambda sid, directory: Transcript(
                messages=list(self.entries), tool_results={}, entry_times=dict(self.times)
            ),
            history_limit=history_limit,
        )

    def save(self, item_id: str, at: int, text: str = "texto", payload: dict | None = None) -> None:
        presentation = "automation-result" if item_id.startswith("automation-result:") else "wait-ended"
        with closing(db.connect(self.db_path)) as conn, db.transaction(conn):
            chat_rows.save(conn, SESSION, item_id, presentation, text, payload or {"presentation": presentation}, at)

    async def items(self) -> list[dict[str, Any]]:
        return (await self.manager.open(SESSION))["items"]

    async def reloaded(self) -> list[dict[str, Any]]:
        """The conversation read again by a manager that never held it (a restart)."""
        await self.manager.shutdown()
        self.manager = self.new_manager()
        return await self.items()


@pytest.fixture
async def history(tmp_path: Path):
    env = HistoryEnv(tmp_path)
    yield env
    await env.manager.shutdown()


def ids(items: list[dict[str, Any]]) -> list[str]:
    return [item["id"] for item in items]


# --- The lines of the chat ---------------------------------------------------------------------------------


async def test_card_is_saved_even_when_the_session_is_not_loaded(history):
    manager = history.manager
    assert manager.add_automation_card(SESSION, "not-started:r1", CARD, "A run não começou.") is False

    items = await history.reloaded()
    [card] = [item for item in items if item["type"] == "notice"]
    assert card["id"] == "automation-card:not-started:r1"
    assert (card["presentation"], card["automation_card"], card["text"]) == (
        "automation-run-not-started", CARD, "A run não começou.",
    )
    assert card["automation_result"] is None
    # The line sits after the messages the conversation had: it was saved after all of them.
    assert ids(items)[:3] == ["user-u1", "user-u2", "user-u3"] and ids(items)[-1] == card["id"]


async def test_a_note_comes_back_as_a_result(history):
    note = {"runId": "r9", "readWith": None}
    assert history.manager.add_automation_note(SESSION, note, "Resultado da run.") is False
    [item] = [i for i in await history.reloaded() if i["type"] == "notice"]
    assert item["id"] == "automation-result:r9"
    assert (item["presentation"], item["automation_result"], item["automation_card"]) == (
        "automation-result", note, None,
    )


async def test_rows_come_back_in_place_after_reload(history):
    history.save("automation-card:mid", 250)
    history.save("automation-card:first", 50)
    history.save("automation-card:last", 400)
    history.save("automation-card:tie", 200)

    items = await history.items()
    assert ids(items) == [
        "automation-card:first", "user-u1", "user-u2", "automation-card:tie", "automation-card:mid", "user-u3",
        "automation-card:last",
    ]
    # Read again, they are where they were.
    assert ids(await history.reloaded()) == ids(items)


async def test_rows_older_than_a_truncated_history_stay_out(tmp_path):
    env = HistoryEnv(tmp_path, history_limit=2)
    try:
        env.save("automation-card:old", 50)
        env.save("automation-card:inside", 250)
        assert ids(await env.items()) == ["user-u2", "automation-card:inside", "user-u3"]
    finally:
        await env.manager.shutdown()


async def test_rewriting_a_row_replaces_it_and_keeps_its_place(history):
    history.save("automation-result:r1", 250, "primeira", {"runId": "r1", "readWith": None})
    history.save("automation-result:r1", 900, "segunda", {"runId": "r1", "readWith": "msg-7"})

    items = await history.items()
    assert ids(items) == ["user-u1", "user-u2", "automation-result:r1", "user-u3"]
    note = items[2]
    assert (note["text"], note["automation_result"]) == ("segunda", {"runId": "r1", "readWith": "msg-7"})
    with closing(db.connect(history.db_path)) as conn:
        assert [row["at"] for row in conn.execute("SELECT at FROM automation_chat_rows")] == [250]


async def test_a_line_shown_live_is_not_doubled_by_the_load(history):
    # The conversation is in memory and loaded: the live line is saved and shown once.
    await history.items()
    assert history.manager.add_automation_card(SESSION, "k1", CARD, "texto") is True
    live = ids(await history.items())
    assert live.count("automation-card:k1") == 1
    assert ids(await history.reloaded()) == live


async def test_rows_go_with_the_session(history):
    history.save("automation-card:a", 250)
    with closing(db.connect(history.db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM automation_chat_rows").fetchone()[0] == 1
        with db.transaction(conn):
            chat_rows.note_run_message(
                conn, SESSION, "r1", "m1", "texto", 5,
                {"automation_id": "a", "name": "n", "trigger": "manual", "scheduled_for": None, "dispatched_at": None},
            )
            conn.execute("DELETE FROM sessions WHERE session_id = ?", (SESSION,))
        assert conn.execute("SELECT COUNT(*) FROM automation_chat_rows").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM automation_run_messages").fetchone()[0] == 0


async def test_saving_a_line_of_a_session_that_is_gone_does_not_raise(history):
    assert history.manager.add_automation_card("gone", "k", CARD, "texto") is False
    with closing(db.connect(history.db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM automation_chat_rows").fetchone()[0] == 0


def test_for_session_lists_by_time_then_by_arrival(tmp_path):
    path = tmp_path / "rows.db"
    db.init_db(path)
    with closing(db.connect(path)) as conn:
        conn.execute(
            "INSERT INTO projects (id, name, path, color, position, created_at) VALUES (1, 'p', '/p', '#fff', 0, 0)"
        )
        for session in ("s1", "s2"):
            conn.execute(
                "INSERT INTO sessions (session_id, project_id, cwd, title, created_at, last_activity_at)"
                " VALUES (?, 1, '/p', 't', 1, 1)", (session,),
            )
        with db.transaction(conn):
            chat_rows.save(conn, "s1", "b", "x", "B", {"n": 2}, 20)
            chat_rows.save(conn, "s1", "a", "x", "A", {"n": 1}, 20)
            chat_rows.save(conn, "s1", "c", "x", "C", {"n": 3}, 10)
            chat_rows.save(conn, "s2", "d", "x", "D", {"n": 4}, 5)
        rows = chat_rows.for_session(conn, "s1")
    assert [(row["id"], row["at"], row["payload"]) for row in rows] == [
        ("c", 10, {"n": 3}), ("b", 20, {"n": 2}), ("a", 20, {"n": 1}),
    ]
    assert {"id", "presentation", "text", "payload", "at"} <= set(rows[0])


async def test_the_result_note_of_a_run_is_kept_with_its_note_and_shown_once(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    automation = make(env, bot, name="Revisão diária", target={"runsIn": "new"})
    run = run_of(env, automation)

    await BotRunner(env.service)._add_note(bot, automation, run, "finished", "tudo certo")

    [row] = env.rows("SELECT id, session_id, presentation FROM automation_chat_rows")
    assert row == {"id": f"automation-result:{run['id']}", "session_id": home, "presentation": "automation-result"}
    shown = [i for i in env.sessions.get(home).builder.items if i.id == row["id"]]
    assert len(shown) == 1 and shown[0].automation_result["runId"] == run["id"]
    builder = env.sessions.get(home)._new_builder()
    builder.restore_automation_rows(chat_rows.for_session(env.conn(), home))
    assert [i.id for i in builder.items] == [row["id"]]


async def test_a_note_cleared_while_it_was_being_saved_is_shown_as_cleared(bot_env, monkeypatch):
    """A /clear that lands between the save of the note and its showing: what the chat gets says so."""
    from claudio_maestro.bots import automation_notes

    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    automation = make(env, bot, name="Revisão diária", target={"runsIn": "new"})
    run = run_of(env, automation)
    real = chat_rows.save_note

    def save_then_clear(conn, session_id, note, text, at):
        real(conn, session_id, note, text, at)
        automation_notes.clear_unread(conn, session_id, 1)

    monkeypatch.setattr(chat_rows, "save_note", save_then_clear)
    await BotRunner(env.service)._add_note(bot, automation, run, "finished", "tudo certo")

    [item] = [i for i in env.sessions.get(home).builder.items if i.id == f"automation-result:{run['id']}"]
    assert item.automation_result["cleared"] is True


async def test_a_note_is_shown_when_it_cannot_be_read_again_before_showing(bot_env, monkeypatch):
    """The second read is only for a /clear that came in meanwhile: if it fails, the note saved is shown all the same."""
    from claudio_maestro.bots import automation_notes

    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id
    automation = make(env, bot, name="Revisão diária", target={"runsIn": "new"})
    run = run_of(env, automation)
    real_get = automation_notes.get
    loop_thread = threading.get_ident()
    failed = []

    def get(conn, run_id):
        if threading.get_ident() == loop_thread:  # the writes run in a thread; this read is the one of the loop
            failed.append(run_id)
            raise sqlite3.OperationalError("database is locked")
        return real_get(conn, run_id)

    monkeypatch.setattr(automation_notes, "get", get)
    await BotRunner(env.service)._add_note(bot, automation, run, "finished", "tudo certo")

    assert failed == [run["id"]]
    [item] = [i for i in env.sessions.get(home).builder.items if i.id == f"automation-result:{run['id']}"]
    assert item.automation_result["result"] == "tudo certo"
    with closing(env.conn()) as conn:
        assert [row["id"] for row in chat_rows.for_session(conn, home)] == [item.id]


# --- The origin of the message of a run --------------------------------------------------------------------


def user_items(env, chat):
    return [i for i in env.sessions.get(chat).builder.items if i.type == "user"]


def reread(env, chat, *messages: tuple[str, str | None], limit: int | None = None) -> list:
    """The user items of the conversation read again from a file with these `(text, uuid)` messages."""
    builder = env.sessions.get(chat)._new_builder()
    entries = [user_entry(text, uuid=uuid) for text, uuid in messages]
    builder.load_history(entries[-limit:] if limit else entries)
    return [item for item in builder.items if item.type == "user"]


def prompt_of(run: dict) -> str:
    return turns.run_message_id(run["id"])


async def send_prompt(env, chat, run, text="revise os PRs", **extra):
    """A run's prompt through the bot service, and the end of its turn."""
    await env.service.run_send(chat, text, run_id=run["id"], **extra)
    await wait_idle(env, chat)
    # Where the message came from is saved in a thread the send does not wait for.
    if tasks := set(env.sessions.get(chat)._run_note_tasks):
        async with asyncio.timeout(5):
            await asyncio.wait(tasks)


async def test_run_message_carries_its_origin_live_and_after_reload(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    run = new_run(env, bot)

    await send_prompt(env, chat, run)

    expected = {
        "kind": "automation_run", "runId": run["id"], "automationId": run["automation_id"], "name": "Revisão diária",
        "trigger": "manual", "scheduledFor": run["scheduled_for"],
    }
    live = user_items(env, chat)[-1]
    assert (live.text, live.origin) == ("revise os PRs", {**expected, "dispatchedAt": live.origin["dispatchedAt"]})
    # The run is still being sent: the moment it went is the one kept with the message (ms), live and read back.
    assert isinstance(live.origin["dispatchedAt"], int) and live.origin["dispatchedAt"] > 10**12
    [again] = reread(env, chat, ("revise os PRs", prompt_of(run)))
    assert (again.text, again.origin) == ("revise os PRs", live.origin)
    # The message of the person that came before is no run's, and neither is one with the same words and another id.
    assert [i.origin for i in reread(env, chat, ("oi", "u-0"), ("revise os PRs", "u-1"))] == [None, None]


async def test_the_origin_of_the_orchestration_comes_first(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    run = new_run(env, bot)
    await send_prompt(env, chat, run, "um cartão")
    mail = {"kind": "orchestration", "pointer": True, "messages": []}
    env.sessions.set_origin_provider(lambda sid, text: None, lambda sid: lambda text: mail if text == "um cartão" else None)

    builder = env.sessions.get(chat)._new_builder()
    builder.load_history([user_entry("um cartão", uuid=prompt_of(run)), user_entry("outro")])
    assert [item.origin for item in builder.items] == [mail, None]


async def test_same_prompt_in_three_runs_maps_each_by_its_message_with_a_truncated_history(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    first, second, third = new_run(env, bot), new_run(env, bot), new_run(env, bot)
    # The second send is withdrawn before the agent takes it: no row is left for it, whatever the words.
    for run in (first, third):
        await send_prompt(env, chat, run)
    with pytest.raises(SendWithdrawnError):
        await env.service.run_send(chat, "revise os PRs", run_id=second["id"], still_wanted=lambda: False)
    assert [r["run_id"] for r in env.rows("SELECT run_id FROM automation_run_messages ORDER BY id")] == [
        first["id"], third["id"],
    ]

    # Only the last message was read (a long conversation): the third run still gets its own origin.
    items = reread(env, chat, ("revise os PRs", prompt_of(first)), ("revise os PRs", prompt_of(third)), limit=1)
    assert [i.origin["runId"] for i in items] == [third["id"]]
    # And a message of the person with the same words, with the file's own id, has none.
    items = reread(
        env, chat, ("revise os PRs", prompt_of(first)), ("revise os PRs", "digitada"), ("revise os PRs", prompt_of(third)),
    )
    assert [(i.origin or {}).get("runId") for i in items] == [first["id"], None, third["id"]]
    assert [i.origin["runId"] for i in user_items(env, chat)[-2:]] == [first["id"], third["id"]]


async def test_nothing_is_kept_when_the_chat_does_not_take_the_message(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    run = new_run(env, bot)
    env.clients(chat)[-1].failed = True

    with suppress(Exception):
        await env.service.run_send(chat, "revise os PRs", run_id=run["id"])
    await asyncio.sleep(0.2)

    assert env.rows("SELECT * FROM automation_run_messages") == []


async def test_a_message_without_a_run_has_no_origin_row(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    await env.sessions.send(chat, "oi")
    await env.sent(chat, 2)
    assert env.rows("SELECT * FROM automation_run_messages") == []
    assert user_items(env, chat)[-1].origin is None


@pytest.mark.parametrize("extra", [{"result": True}, {"followup": turns.followup_message_id("turn_1")}])
async def test_what_a_round_tells_is_a_result_live_and_after_reload(bot_env, extra):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    run = new_run(env, bot)
    message_id = extra.get("followup") or turns.result_message_id(run["id"])
    text = "Resultado de Revisão: tudo certo"

    await send_prompt(env, chat, run, text, **extra)

    live = user_items(env, chat)[-1].origin
    assert live == {
        "kind": "automation_result", "runId": run["id"], "automationId": run["automation_id"], "name": "Revisão diária",
        "trigger": "manual", "scheduledFor": run["scheduled_for"], "dispatchedAt": live["dispatchedAt"],
    }
    [again] = reread(env, chat, (text, message_id))
    assert again.origin == live
    # Only its own message: the same words with another id are the person's.
    assert [i.origin for i in reread(env, chat, (text, "u-1"))] == [None]
    assert [(r["message_id"], r["kind"]) for r in env.rows("SELECT message_id, kind FROM automation_run_messages")] == [
        (message_id, "followup" if "followup" in extra else "result")
    ]


async def test_the_prompt_of_a_run_stays_a_run_message(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    run = new_run(env, bot)

    # The prompt of the run, and its "Enviar de novo", are the run's: each message has its own row.
    await send_prompt(env, chat, run)
    assert user_items(env, chat)[-1].origin["kind"] == "automation_run"
    await send_prompt(env, chat, run, again_id="outro-id-0000")
    assert user_items(env, chat)[-1].origin["runId"] == run["id"]
    assert [row["kind"] for row in env.rows("SELECT kind FROM automation_run_messages")] == [None, None]
    items = reread(env, chat, ("revise os PRs", prompt_of(run)), ("revise os PRs", "outro-id-0000"))
    assert [(i.origin["kind"], i.origin["runId"]) for i in items] == [("automation_run", run["id"])] * 2


async def test_run_origin_survives_deleting_the_automation(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    run = new_run(env, bot)
    await send_prompt(env, chat, run)
    before = user_items(env, chat)[-1].origin

    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("DELETE FROM automations WHERE id = ?", (run["automation_id"],))
        assert conn.execute("SELECT COUNT(*) FROM automation_runs").fetchone()[0] == 0

    [after] = reread(env, chat, ("revise os PRs", prompt_of(run)))
    assert after.origin["kind"] == "automation_run"
    assert (after.origin["runId"], after.origin["automationId"], after.origin["name"]) == (
        run["id"], run["automation_id"], "Revisão diária",
    )
    assert after.origin == before


async def test_send_again_after_the_automation_is_gone_keeps_the_origin(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    notices = BotNotices(env.service)
    runner = BotRunner(env.service, notices)
    automation = make(env, bot, name="Esperar a build", target={"runsIn": "new", "resultsTo": "chat"}, prompt="revise os PRs")
    started = run_of(env, automation)
    with closing(env.conn()) as conn, db.transaction(conn):
        run = automations.update_run(conn, started["id"], {"status": "dispatch_failed", "error": "não abriu"}, now=T0 + 3_000)
    notices.not_launched(automation, run)
    # The wait is deleted with its runs; the card "Não começou" and its text stay.
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("DELETE FROM automations WHERE id = ?", (automation["id"],))
        assert conn.execute("SELECT COUNT(*) FROM automation_runs").fetchone()[0] == 0

    again = await runner.send_again(run["id"])
    await wait_idle(env, chat)

    live = user_items(env, chat)[-1]
    assert (live.text, live.origin["kind"], live.origin["runId"], live.origin["name"]) == (
        "revise os PRs", "automation_run", run["id"], "Esperar a build",
    )
    assert live.origin["automationId"] == automation["id"] and live.origin["trigger"] == run["trigger"]
    [after] = reread(env, chat, ("revise os PRs", again["message_id"]))
    assert after.origin == live.origin

    # Without the card of the chat only the card of the table is left: still the run's message, as a manual send.
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("DELETE FROM automation_chat_rows")
        conn.execute("DELETE FROM automation_run_messages")
    facts = chat_rows.run_facts(env.conn(), run["id"])
    assert (facts["automation_id"], facts["name"], facts["trigger"]) == (automation["id"], "Esperar a build", "manual")


def test_run_origins_keeps_the_ids_the_hash_and_the_facts_of_the_run(tmp_path):
    path = tmp_path / "origins.db"
    db.init_db(path)
    with closing(db.connect(path)) as conn:
        conn.execute(
            "INSERT INTO projects (id, name, path, color, position, created_at) VALUES (1, 'p', '/p', '#fff', 0, 0)"
        )
        conn.execute(
            "INSERT INTO sessions (session_id, project_id, cwd, title, created_at, last_activity_at)"
            " VALUES ('s1', 1, '/p', 't', 1, 1)"
        )
        with db.transaction(conn):
            automation = automations.insert_automation(conn, {
                "id": "auto-1", "name": "Faxina", "prompt": "p", "timezone": "UTC", "rrule": "* * * * *",
                "dtstart": 1, "created_at": 1, "next_run_at": 2, "bot_id": None,
            }, now=1)
            run, _ = automations.create_run(conn, automation, trigger="manual", scheduled_for=5, now=6)
            facts = chat_rows.run_facts(conn, run["id"])
            assert chat_rows.run_facts(conn, "fantasma") is None
            chat_rows.note_run_message(conn, "s1", run["id"], "m-1", "texto exato\n", 7, facts)
            chat_rows.note_run_message(conn, "s1", run["id"], "m-1", "texto novo", 9, facts)  # the same message
            chat_rows.note_run_message(conn, "s1", run["id"], None, "sem id", 10, facts)
            chat_rows.note_run_message(conn, "s1", run["id"], None, "sem id 2", 11, facts)  # replaces the one before
        rows = [dict(r) for r in conn.execute("SELECT * FROM automation_run_messages ORDER BY id")]
        assert [(r["message_id"], r["text_sha256"], r["at"]) for r in rows] == [
            ("m-1", hashlib.sha256(b"texto novo").hexdigest(), 9), (None, hashlib.sha256(b"sem id 2").hexdigest(), 11),
        ]
        assert (rows[0]["automation_id"], rows[0]["name"], rows[0]["trigger"], rows[0]["scheduled_for"]) == (
            "auto-1", "Faxina", "manual", 5,
        )
        assert rows[0]["dispatched_at"] == 9000
        lookup = chat_rows.run_origins(conn, "s1")
        assert lookup("qualquer", "m-1")["name"] == "Faxina"
        assert lookup("texto novo", "outro") is None
        # Without an id only the hash tells, once per row.
        assert lookup("sem id 2")["runId"] == run["id"] and lookup("sem id 2") is None


# --- The session the run opened -----------------------------------------------------------------------------


def opened_by(env, session_id: str) -> str | None:
    rows = env.rows("SELECT automation_run_id FROM sessions WHERE session_id = ?", session_id)
    return rows[0]["automation_run_id"]


async def test_session_records_the_run_that_opened_it(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    home = bot.chat_session_id

    new = make(env, bot, target={"runsIn": "new"})
    new_run_row = run_of(env, new)
    sent = await deliver(env, bot, new, new_run_row)
    assert opened_by(env, sent.session_id) == new_run_row["id"]

    # A run in a chat that exists writes nothing on it.
    in_chat = make(env, bot, target={"runsIn": "chat"})
    chat_run = run_of(env, in_chat)
    await deliver(env, bot, in_chat, chat_run)
    assert opened_by(env, home) is None


async def test_a_project_run_records_the_session_it_made(tmp_path):
    env = ProjectEnv(tmp_path)
    try:
        run, sent = await env.launch(env.automation())
        plain = env.sessions.create_session(env.project)
        with closing(env.conn()) as conn:
            opened = lambda session_id: conn.execute(  # noqa: E731
                "SELECT automation_run_id FROM sessions WHERE session_id = ?", (session_id,)
            ).fetchone()["automation_run_id"]
            assert opened(sent.session_id) == run["id"]
            # The session of an ordinary conversation is no run's.
            assert opened(plain.session_id) is None
    finally:
        await env.runner.aclose()
        await env.sessions.shutdown()
