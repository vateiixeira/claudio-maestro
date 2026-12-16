"""The conversations of the routines of a bot (a Look around, a tidy-up): born marked `sessions.background`,
hidden from every list the person reads, kept out of the search, the summaries, the notes of the other chats
and the bookkeeping of the chats of a bot; still readable by id; closed on the start when their run was
cut short (SPEC 4.13). Real conversations on a scripted fake agent."""

import asyncio
import itertools
import time
from contextlib import closing
from pathlib import Path

import pytest
from digest_fakes import NOW, claude, user  # noqa: F401
from fastapi.testclient import TestClient
from test_textindex import Env as IndexEnv

from bots.test_rpc import side_chat
from bots.test_turn_end import ready_bot, set_script, unread, wait_idle  # noqa: F401
from claudio_maestro import db, sessions
from claudio_maestro.agent.fake import FakeAgentFactory, text_turn
from claudio_maestro.app import create_app
from claudio_maestro.bots import (
    background,
    chats,
    look_texts,
    overview,
    store,
    tidy_texts,
    turn_context,
)
from claudio_maestro.bots import routines_store as routines
from claudio_maestro.bots.errors import BotError
from claudio_maestro.config import Settings
from claudio_maestro.digest.config import DigestConfig
from claudio_maestro.digest.service import pre_eligible
from claudio_maestro.sessions import QUESTION_TOOL, PendingPrompt

pytestmark = pytest.mark.anyio

BACKGROUND_TITLE = "Olhar ao redor"
APP_ORIGIN = "http://localhost:6600"
BACKEND_URL = "http://127.0.0.1:6660"


@pytest.fixture(autouse=True)
def ticking_clock(monkeypatch):
    ticks = itertools.count(int(time.time()) + 1000)
    monkeypatch.setattr(sessions, "_now", lambda: next(ticks))


def fresh_bot(env, bot):
    with closing(env.conn()) as conn:
        found = store.get_bot(conn, bot.id)
    assert found is not None
    return found


def make_background(env, bot, kind: str = "look", title: str = BACKGROUND_TITLE):
    with closing(env.conn()) as conn, db.transaction(conn):
        return chats.create_background_session(env.service, conn, fresh_bot(env, bot), kind, title)


def prompt(env, session_id: str, tool: str = QUESTION_TOOL) -> None:
    pending = PendingPrompt(
        prompt_id=f"p-{session_id[:6]}",
        future=asyncio.get_running_loop().create_future(),
        tool_name=tool, input={"questions": []},
        display_name=None, description=None, title=None, tool_use_id=None, suggestions=[],
    )
    env.sessions.get(session_id).prompts[pending.prompt_id] = pending


# --- Born marked --------------------------------------------------------------------------------


async def test_background_session_born_marked(bot_env):
    env = bot_env
    bot = await env.create(name="Ana", model="haiku", effort="low")
    for kind in ("look", "tidy"):
        record = make_background(env, bot, kind, f"{BACKGROUND_TITLE} {kind}")
        # Written with the row, before the conversation has been sent a word.
        [row] = env.rows("SELECT * FROM sessions WHERE session_id = ?", record.session_id)
        assert (row["background"], row["title"], row["title_custom"]) == (
            kind, f"{BACKGROUND_TITLE} {kind}", 1
        )
        assert (row["project_id"], row["model"], row["effort"]) == (bot.project_id, "haiku", "low")
        assert record.background == kind and record.title_custom is True
        assert env.clients(record.session_id) == []
        assert background.is_background(env.conn(), record.session_id) == kind
        assert routines.background_of(env.conn(), record.session_id) == (bot.id, kind)
    common = side_chat(env, bot, "Comum")
    assert background.is_background(env.conn(), common) is None
    assert background.is_background(env.conn(), "ninguem") is None


async def test_background_session_needs_a_known_kind(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    with pytest.raises(ValueError):
        make_background(env, bot, "nope")


# --- Hidden from the lists -----------------------------------------------------------------------


async def test_background_hidden_from_lists(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    hidden = make_background(env, bot).session_id
    shown = side_chat(env, bot, "Olhar a sala")

    everything = {item["session_id"] for item in env.sessions.list_sessions()}
    assert hidden not in everything and shown in everything
    of_project = {item["session_id"] for item in env.sessions.list_sessions(project_id=bot.project_id)}
    assert hidden not in of_project and shown in of_project
    assert hidden not in {s.record.session_id for s in env.sessions.list_for_project(bot.project_id)}
    assert hidden not in {item["session_id"] for item in env.sessions.list_sessions(display_state="waiting")}

    # "Conversas abertas" of the bots (the sidebar and the panel read these rows).
    with closing(env.conn()) as conn:
        rows = env.sessions.read_rows(conn, [bot.project_id])
    assert hidden not in {row["session_id"] for row in rows} and shown in {row["session_id"] for row in rows}

    # The search by the title: the common one is found, the background one is not.
    found = {item["session_id"] for item in env.sessions.search("Olhar")}
    assert found == {shown}


async def test_background_out_of_the_search_index(tmp_path: Path):
    env = IndexEnv(tmp_path)
    env.add("common", [{"type": "user", "message": {"content": "frase comum"}}])
    env.add("hidden", [{"type": "user", "message": {"content": "frase escondida"}}])
    with closing(db.connect(env.db_path)) as conn:
        conn.execute("UPDATE sessions SET background = 'look' WHERE session_id = 'hidden'")
    env.index.refresh()
    assert {session_id for session_id, _ in env.rows()} == {"common"}


async def test_background_not_a_bot_chat(bot_env):
    env = bot_env
    bot = fresh_bot(env, await env.create(name="Ana"))
    hidden = make_background(env, bot).session_id
    shown = side_chat(env, bot, "Comum")
    now = time.time()
    with closing(env.conn()) as conn:
        for include_closed in (False, True):
            ids = {
                row["id"] for row in chats.list_chats(
                    conn, bot, include_closed=include_closed, caller_session_id=None
                )
            }
            assert f"chat:{hidden}" not in ids and f"chat:{shown}" in ids
        assert hidden not in {row["session_id"] for row in chats.chat_records(conn, bot)}
        # The note "other chats" of the turn: the common one is there, the background one is not.
        recent = chats.recent_chats(conn, bot, exclude=bot.chat_session_id, now=now)
        assert [row["id"] for row in recent] == [f"chat:{shown}"]
        # It is no chat to talk to: no id, no mail.
        with pytest.raises(BotError) as error:
            chats.chat_session(conn, bot, f"chat:{hidden}")
        assert error.value.code == "bot_chat_not_found"
        assert chats.mail_session(conn, bot, hidden) == bot.chat_session_id
    rows = await overview.chats(env.service, bot, include_closed=True)
    assert hidden not in {row["sessionId"] for row in rows}
    with closing(env.conn()) as conn:
        text = turn_context.plan(
            conn, bot, bot.chat_session_id, carried=True, home=env.service.home_of(bot), now=now,
            deadline=time.monotonic() + 5,
        )
    assert text is None or hidden not in text.text


# --- The agent of the summaries -----------------------------------------------------------------


async def test_background_skipped_by_digest(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    hidden = make_background(env, bot).session_id
    # The digest takes its candidates from the listing...
    assert hidden not in {item["session_id"] for item in env.sessions.list_sessions()}
    # ...and the summary of a session says what it is, so a row that gets there anyway is not read.
    summary = {
        "display_state": "waiting", "last_activity_at": int(NOW - 60), "state": "closed",
        "cli_running": False, "created_at": int(NOW - 3600), "background": "look",
    }
    config = DigestConfig(enabled=True)
    assert pre_eligible({**summary, "background": None}, None, NOW - 5, config, NOW)
    assert not pre_eligible(summary, None, NOW - 5, config, NOW)
    assert env.sessions.describe_record(env.sessions.find_record(hidden))["background"] == "look"


# --- Never needs the person -----------------------------------------------------------------------


async def test_background_turn_never_needs_you(bot_env, monkeypatch):
    env = bot_env
    counted: list[str] = []
    real_end = env.service._end_turn

    def end_turn(session_id, **kwargs):
        counted.append(session_id)
        return real_end(session_id, **kwargs)

    monkeypatch.setattr(env.service, "_end_turn", end_turn)
    bot = await ready_bot(env)
    home = bot.chat_session_id
    hidden = make_background(env, bot).session_id
    # A question waiting in each: the one of the Home Chat is the person's, the other is nobody's.
    prompt(env, hidden)
    prompt(env, home)
    entry = next(row for row in await overview.overview(env.service) if row["botId"] == bot.id)
    assert [line["sessionId"] for line in entry["pending"]] == [home]
    env.sessions.get(hidden).prompts.clear()
    env.sessions.get(home).prompts.clear()

    # A turn of the background conversation leaves nothing unread and writes no turn of a chat.
    await env.sessions.mark_seen(hidden)
    await env.sessions.mark_seen(home)
    set_script(env, lambda content: text_turn("s", "resposta"))
    await env.sessions.send(hidden, "olhe")
    await env.sent(hidden)
    await wait_idle(env, hidden)
    assert unread(env, hidden) is False
    assert env.service.turn_unread(hidden, False, False) is False
    assert hidden not in counted
    assert env.rows("SELECT * FROM bot_turns WHERE session_id = ?", hidden) == []
    assert env.rows("SELECT * FROM bot_session_context WHERE session_id = ?", hidden) == []
    # Control: the same turn in the Home Chat does.
    await env.sessions.send(home, "oi")
    await wait_idle(env, home)
    assert unread(env, home) is True
    assert home in counted


# --- Closing what was cut short ----------------------------------------------------------------------


async def test_close_abandoned_on_boot(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    cut_look = make_background(env, bot, "look").session_id
    cut_tidy = make_background(env, bot, "tidy").session_id
    done = make_background(env, bot, "look").session_id
    with closing(env.conn()) as conn, db.transaction(conn):
        look_run = routines.begin_background_run(conn, bot.id, "look", cut_look, scheduled=True, now=10)
        tidy_run = routines.begin_background_run(conn, bot.id, "tidy", cut_tidy, scheduled=False, now=11)
        done_run = routines.begin_background_run(conn, bot.id, "look", done, scheduled=True, now=12)
        routines.end_background_run(conn, done_run, now=13)
    # The process of the look was held by the agentd and came back attached: it is running.
    set_script(env, lambda content: text_turn("s", "ok"))
    await env.sessions.send(cut_look, "olhe")
    await env.sent(cut_look)
    client = env.clients(cut_look)[0]
    assert not client.closed

    await background.close_abandoned(env.service, 99)

    by_id = {run["id"]: run for run in routines.background_runs(env.conn(), bot.id, "look")}
    look = by_id[look_run]
    assert (look["ended_at"], look["error_code"], look["alerted"]) == (99, "lookInterrupted", False)
    assert look["error"] == look_texts.LOOK_FAILURES["lookInterrupted"]
    [tidy] = routines.background_runs(env.conn(), bot.id, "tidy")
    assert tidy["id"] == tidy_run
    assert (tidy["ended_at"], tidy["error_code"], tidy["alerted"]) == (99, "tidyUpUnfinished", False)
    assert tidy["error"] == tidy_texts.TIDY_FAILURES["tidyUpUnfinished"]
    # The run that had ended stays as it was.
    ended = by_id[done_run]
    assert (ended["ended_at"], ended["error"], ended["error_code"]) == (13, None, None)
    # The process of the cut run is stopped, and its conversation is closed (hook of the old process is gone).
    assert client.closed
    assert env.sessions.get(cut_look).state == "closed"
    assert env.sessions.get(cut_look).record.finished is True
    # Asked again, there is nothing left to close.
    await background.close_abandoned(env.service, 100)
    assert routines.background_runs(env.conn(), bot.id, "tidy")[0]["ended_at"] == 99


async def test_close_abandoned_stops_a_conversation_whose_run_had_already_ended(bot_env):
    """A look stopped at its limit is closed as timed out while its conversation lives on, and one that ended well
    may have had its release cut short: either comes back from the agentd with nobody to let it go."""
    env = bot_env
    bot = await env.create(name="Ana")
    set_script(env, lambda content: text_turn("s", "ok"))
    sessions_left = {}
    for name, kind, error in (("timed_out", "look", "parou"), ("success", "look", None), ("tidy", "tidy", None)):
        session_id = make_background(env, bot, kind, f"{BACKGROUND_TITLE} {name}").session_id
        with closing(env.conn()) as conn, db.transaction(conn):
            run = routines.begin_background_run(conn, bot.id, kind, session_id, scheduled=True, now=10)
            routines.end_background_run(
                conn, run, now=20, error=error, error_code="lookTimedOut" if error else None
            )
        await env.sessions.send(session_id, "olhe")
        await env.sent(session_id)
        sessions_left[name] = session_id
    chat = side_chat(env, bot, "Comum")
    await env.sessions.send(chat, "oi")
    await env.sent(chat)
    assert not any(client.closed for client in env.factory.clients)

    await background.close_abandoned(env.service, 99)

    for session_id in sessions_left.values():
        assert env.sessions.get(session_id).record.finished is True
        assert all(client.closed for client in env.clients(session_id))
    # The runs that had ended stay as they were; an ordinary chat is not touched.
    assert {r["ended_at"] for r in routines.background_runs(env.conn(), bot.id, "look")} == {20}
    assert env.sessions.get(chat).record.finished is False
    assert not any(client.closed for client in env.clients(chat))
    # Asked again, there is nothing left to close.
    await background.close_abandoned(env.service, 100)


# --- Open by id ---------------------------------------------------------------------------------------


@pytest.fixture
def api(home, data_dir):
    factory = FakeAgentFactory(script=lambda content: text_turn("s", "ok"))
    app = create_app(
        settings=Settings(home_dir=home, data_dir=data_dir),
        agent_factory=factory,
        history_exists=lambda sid, cwd: any(c.options.session_id == sid and c.sent for c in factory.clients),
    )
    with TestClient(
        app, base_url=BACKEND_URL, headers={"origin": APP_ORIGIN, "x-maestro": "1"}
    ) as client:
        client.app_state = app
        yield client


def test_open_by_id_still_works(api):
    bot = api.post("/api/bots", json={"name": "Ana"}).json()
    service = api.app_state.state.bots
    with closing(db.connect(api.app_state.state.settings.db_path)) as conn, db.transaction(conn):
        record = chats.create_background_session(
            service, conn, store.get_bot(conn, bot["id"]), "look", BACKGROUND_TITLE
        )
    hidden = record.session_id
    # In no list...
    assert hidden not in {item["session_id"] for item in api.get("/api/sessions").json()}
    listed = api.get(f"/api/projects/{record.project_id}/sessions").json()
    assert hidden not in {item["session_id"] for item in listed}
    # ...and open by its id.
    response = api.get(f"/api/sessions/{hidden}")
    assert response.status_code == 200
    assert (response.json()["session_id"], response.json()["background"]) == (hidden, "look")
    assert response.json()["title"] == BACKGROUND_TITLE
    assert api.get(f"/api/sessions/{hidden}", headers={"x-maestro": ""}).status_code == 403
