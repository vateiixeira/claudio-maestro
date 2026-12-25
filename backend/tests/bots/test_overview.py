"""What the sidebar and the panel of the bots read: the summary of every bot (unread, activity, who is
replying, what needs the person, the workers and the pending approvals and questions), the chats with
their state and workers, "mark as unread", `first_run` in the bot's view, and the news that a worker
tied to an item changed state."""

import asyncio
import time
from collections.abc import Iterator
from contextlib import closing

import pytest
from fastapi.testclient import TestClient
from git_helpers import git_home  # noqa: F401

from bots.conftest import bot_env  # noqa: F401
from bots.test_rpc import ready_bot, side_chat
from bots.test_work import make_worker, start_row
from claudio_maestro import db
from claudio_maestro.agent.fake import FakeAgentFactory, text_turn
from claudio_maestro.app import create_app
from claudio_maestro.bots import chats, items, overview, store, texts
from claudio_maestro.bots import items_store as istore
from claudio_maestro.config import Settings
from claudio_maestro.orchestration.store.dispatches import BOT_ITEM_ORIGIN
from claudio_maestro.sessions import PLAN_TOOL, QUESTION_TOOL, PendingPrompt

pytestmark = pytest.mark.anyio

DAY_MS = 86_400_000
APP_ORIGIN = "http://localhost:6600"
BACKEND_URL = "http://127.0.0.1:6660"


# --- Helpers --------------------------------------------------------------------------------------


def now_ms(env) -> int:
    return int(env.service.clock() * 1000)


def entry_of(rows: list[dict], bot) -> dict:
    [found] = [row for row in rows if row["botId"] == bot.id]
    return found


async def read_overview(env) -> list[dict]:
    return await overview.overview(env.service)


def set_activity(env, session_id: str, *, activity: int, seen: int | None) -> None:
    """The conversation's last activity and last look, in memory and in the database."""
    env.sessions.get(session_id).save(last_activity_at=activity, last_seen_at=seen)


def prompt(env, session_id: str, tool: str = "Bash") -> PendingPrompt:
    """A prompt the conversation waits on (the permission of a tool, or a question)."""
    pending = PendingPrompt(
        prompt_id=f"p-{session_id[:6]}-{tool}",
        future=asyncio.get_running_loop().create_future(),
        tool_name=tool,
        input={"command": "ls"} if tool == "Bash" else {"questions": [], "plan": "p"},
        display_name=None, description=None, title=None, tool_use_id=None, suggestions=[],
    )
    env.sessions.get(session_id).prompts[pending.prompt_id] = pending
    return pending


def clear_prompts(env, *session_ids: str) -> None:
    for session_id in session_ids:
        env.sessions.get(session_id).prompts.clear()


def new_item(env, bot, title: str = "Item", *, status: str = "needs-you", at: int | None = None) -> dict:
    at = now_ms(env) if at is None else at
    with closing(env.conn()) as conn, db.transaction(conn):
        written = items.add(conn, bot, bot.chat_session_id, title=title, now=at)
        if status == "needs-you":
            items.set_item(
                conn, bot, bot.chat_session_id, written.item["number"], status="needs-you",
                comment="Qual caminho?", now=at + 1,
            )
        return istore.get_item(conn, written.item["uid"])


# --- The summary of every bot ---------------------------------------------------------------------


async def test_overview_fields(bot_env, tmp_path, git_home):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    bia = await ready_bot(env, "Bia")
    home, other = ana.chat_session_id, side_chat(env, ana, "Outro")
    later = int(time.time()) + 500

    # An empty summary for a bot that did nothing: read, quiet, nothing waits.
    set_activity(env, home, activity=1000, seen=1000)
    set_activity(env, other, activity=900, seen=900)
    set_activity(env, bia.chat_session_id, activity=800, seen=800)
    quiet = entry_of(await read_overview(env), ana)
    assert quiet == {
        "botId": ana.id, "unread": False, "lastActivityAt": 1000, "replying": False,
        "needsYou": 0, "working": 0, "pending": [],
    }
    # The order of the bots is the sidebar's.
    assert [row["botId"] for row in await read_overview(env)] == [bot.id for bot in env.service.bots()]

    # Unread: a side chat the person did not look at after its last activity (the sidebar's rule).
    set_activity(env, other, activity=later, seen=900)
    row = entry_of(await read_overview(env), ana)
    assert (row["unread"], row["lastActivityAt"]) == (True, later)
    assert entry_of(await read_overview(env), bia)["unread"] is False
    set_activity(env, other, activity=later, seen=later)
    assert entry_of(await read_overview(env), ana)["unread"] is False

    # A closed side chat counts for nothing: neither its activity nor its unread mark.
    env.sessions.get(other).save(finished=True)
    set_activity(env, other, activity=later + 100, seen=0)
    row = entry_of(await read_overview(env), ana)
    assert (row["unread"], row["lastActivityAt"]) == (False, 1000)
    env.sessions.get(other).save(finished=False)
    set_activity(env, other, activity=900, seen=900)

    # Replying: some chat has a turn running.
    env.sessions.get(home).pending_turns = 1
    assert entry_of(await read_overview(env), ana)["replying"] is True
    assert entry_of(await read_overview(env), bia)["replying"] is False
    env.sessions.get(home).pending_turns = 0

    # Needs you: the items that are not stale and not snoozed.
    new_item(env, ana, "Fresco")
    new_item(env, ana, "Antigo", at=now_ms(env) - 30 * DAY_MS)
    adiado = new_item(env, ana, "Adiado")
    with closing(env.conn()) as conn, conn:
        conn.execute(
            "UPDATE bot_items SET snoozed_until = ? WHERE uid = ?", (now_ms(env) + DAY_MS, adiado["uid"])
        )
    new_item(env, ana, "Planejado", status="planned")
    new_item(env, bia, "De outra")
    assert entry_of(await read_overview(env), ana)["needsYou"] == 1
    assert entry_of(await read_overview(env), bia)["needsYou"] == 1

    # Working: the live workers the bot's chats started; a worker that is over does not count.
    live, over = make_worker(env, "live"), make_worker(env, "over", status="completed", state="succeeded")
    start_row(env, ana, live, now=now_ms(env))
    start_row(env, ana, over, chat=other, now=now_ms(env))
    assert entry_of(await read_overview(env), ana)["working"] == 1
    assert entry_of(await read_overview(env), bia)["working"] == 0

    # Pending: the approval and the question of the bot's own chats.
    prompt(env, home, "Bash")
    prompt(env, other, QUESTION_TOOL)
    pending = entry_of(await read_overview(env), ana)["pending"]
    assert pending == [
        {
            "sessionId": home, "kind": "permission", "tool": "Bash", "plan": False,
            "title": "Home Chat", "source": "chat", "chatId": home,
        },
        {
            "sessionId": other, "kind": "question", "tool": None, "plan": False,
            "title": "Outro", "source": "chat", "chatId": other,
        },
    ]
    # A plan to approve is an approval with no tool.
    clear_prompts(env, other)
    prompt(env, other, PLAN_TOOL)
    assert entry_of(await read_overview(env), ana)["pending"][1] == {
        "sessionId": other, "kind": "permission", "tool": None, "plan": True,
        "title": "Outro", "source": "chat", "chatId": other,
    }
    assert entry_of(await read_overview(env), bia)["pending"] == []
    clear_prompts(env, home, other)


async def test_overview_pending_of_a_fresh_home_chat_is_not_titled_with_the_kickoff(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    home = ana.chat_session_id
    with closing(env.conn()) as conn, conn:
        conn.execute("UPDATE sessions SET title = ? WHERE session_id = ?", (texts.KICKOFF, home))
    env.sessions.get(home).record.title = texts.KICKOFF
    prompt(env, home, "Bash")
    [line] = entry_of(await read_overview(env), ana)["pending"]
    assert line["title"] == "Home Chat" and line["chatId"] == home
    clear_prompts(env, home)


async def test_overview_pending_from_worker_points_to_chat(bot_env, git_home):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    other = side_chat(env, ana, "Outro")
    worker = make_worker(env, "w")
    start_row(env, ana, worker, chat=other, now=now_ms(env))
    prompt(env, worker["session"], "Bash")

    pending = entry_of(await read_overview(env), ana)["pending"]
    assert pending == [{
        "sessionId": worker["session"], "kind": "permission", "tool": "Bash", "plan": False,
        "title": "Corrigir o bug", "source": "worker", "chatId": other,
    }]
    # A worker's question points to the chat that started it as well.
    clear_prompts(env, worker["session"])
    prompt(env, worker["session"], QUESTION_TOOL)
    [question] = entry_of(await read_overview(env), ana)["pending"]
    assert (question["kind"], question["tool"], question["source"], question["chatId"]) == (
        "question", None, "worker", other,
    )
    # Nothing is pending for a worker that waits on nothing.
    clear_prompts(env, worker["session"])
    assert entry_of(await read_overview(env), ana)["pending"] == []


# --- What the rounds ask permission for ---------------------------------------------------------------


async def start_round(env, bot, title: str) -> str:
    """The conversation a run of an automation of the bot opens."""
    return await chats.start_side_chat(
        env.service, bot, title=title, first_message=None, automation_run_id=f"run-{title}"
    )


async def test_round_prompts_lists_only_the_rounds_that_ask_for_permission(bot_env, git_home):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    bea = await ready_bot(env, "Bea")
    first = await start_round(env, ana, "Ronda 1")
    second = await start_round(env, ana, "Ronda 2")
    quiet = await start_round(env, ana, "Ronda 3")
    foreign = await start_round(env, bea, "Ronda de outra")
    assert await overview.round_prompts(env.service, ana) == []

    side = side_chat(env, ana, "Outro")
    worker = make_worker(env, "w")
    start_row(env, ana, worker, chat=first, now=now_ms(env))
    for session_id in (ana.chat_session_id, side, worker["session"], foreign):
        prompt(env, session_id, "Bash")
    asked = [prompt(env, first, "Bash"), prompt(env, first, "Write")]
    other = prompt(env, second, "Bash")

    found = await overview.round_prompts(env.service, ana)

    assert found == [
        {"sessionId": second, "title": "Ronda 2", "prompts": [other.to_dict()]},
        {"sessionId": first, "title": "Ronda 1", "prompts": [each.to_dict() for each in asked]},
    ]
    assert quiet not in [entry["sessionId"] for entry in found]
    clear_prompts(env, ana.chat_session_id, side, worker["session"], foreign, first, second)


async def test_round_prompts_leaves_the_questions_and_plans_out(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    asking = await start_round(env, ana, "Pergunta antiga")
    planning = await start_round(env, ana, "Plano")
    both = await start_round(env, ana, "Os dois")
    prompt(env, asking, QUESTION_TOOL)
    prompt(env, planning, PLAN_TOOL)
    prompt(env, both, QUESTION_TOOL)
    permission = prompt(env, both, "Bash")

    assert await overview.round_prompts(env.service, ana) == [
        {"sessionId": both, "title": "Os dois", "prompts": [permission.to_dict()]},
    ]
    clear_prompts(env, asking, planning, both)


async def test_round_prompts_opens_no_conversation(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    with closing(env.conn()) as conn, conn:
        conn.execute(
            "INSERT INTO sessions (session_id, project_id, cwd, title, created_at, last_activity_at,"
            " automation_run_id) VALUES ('old-round', ?, '/tmp', 'Antiga', 0, 0, 'run-old')",
            (ana.project_id,),
        )

    assert await overview.round_prompts(env.service, ana) == []
    assert "old-round" not in env.sessions.active_ids()


# --- The chats of a bot -----------------------------------------------------------------------------


async def test_chats_have_state_unread_workers(bot_env, git_home):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    home, other = ana.chat_session_id, side_chat(env, ana, "Outro")
    base = int(time.time()) - 60
    set_activity(env, home, activity=base, seen=base)
    set_activity(env, other, activity=base + 20, seen=base)
    worker = make_worker(env, "w", title="Corrigir o bug")
    start_row(env, ana, worker, chat=other, now=now_ms(env))

    listed = await overview.chats(env.service, ana, include_closed=False)
    by_id = {chat["id"]: chat for chat in listed}
    assert (by_id[f"chat:{home}"]["sessionId"], by_id[f"chat:{other}"]["sessionId"]) == (home, other)
    assert by_id[f"chat:{home}"]["state"] == "waiting"
    assert (by_id[f"chat:{home}"]["unread"], by_id[f"chat:{home}"]["workers"]) == (False, [])
    assert by_id[f"chat:{other}"]["unread"] is True
    assert by_id[f"chat:{other}"]["workers"] == [{
        "dispatchId": "d_w", "sessionId": worker["session"], "title": "Corrigir o bug", "state": "working",
    }]
    # What the list already said stays: the Home Chat first, the title, the activity.
    assert [chat["home"] for chat in listed] == [True, False]
    assert by_id[f"chat:{other}"]["title"] == "Outro"

    env.sessions.get(home).pending_turns = 1
    listed = await overview.chats(env.service, ana, include_closed=False)
    assert {chat["id"]: chat["state"] for chat in listed}[f"chat:{home}"] == "running"
    env.sessions.get(home).pending_turns = 0
    prompt(env, home, "Bash")
    listed = await overview.chats(env.service, ana, include_closed=False)
    assert {chat["id"]: chat["state"] for chat in listed}[f"chat:{home}"] == "waiting"
    clear_prompts(env, home)


# --- The view and "mark as unread" ------------------------------------------------------------------


async def test_view_has_first_run(bot_env):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    with closing(env.conn()) as conn:
        fresh = store.get_bot(conn, ana.id)
    assert env.service.view(fresh)["first_run"] is fresh.first_run
    with closing(env.conn()) as conn, conn:
        conn.execute("UPDATE bots SET first_run = 1 WHERE id = ?", (ana.id,))
        assert env.service.view(store.get_bot(conn, ana.id))["first_run"] is True
        conn.execute("UPDATE bots SET first_run = 0 WHERE id = ?", (ana.id,))
        assert env.service.view(store.get_bot(conn, ana.id))["first_run"] is False


def test_view_has_items_seen(api):
    from claudio_maestro.bots import items_store

    bot = make_api_bot(api)
    assert bot["items_seen"] == 0
    assert api.get(f"/api/bots/{bot['id']}").json()["items_seen"] == 0
    with closing(db.connect(api.app_state.state.settings.db_path)) as conn:
        with db.transaction(conn):
            items_store.new_item(
                conn, owner_bot_id=bot["id"], chat_id=bot["chat_session_id"],
                source={"kind": "home", "title": None}, title="Item", status="planned",
                actor={"kind": "bot", "botId": bot["id"], "chatId": bot["chat_session_id"]}, now=1_000,
            )
        last = conn.execute("SELECT MAX(last_event_id) FROM bot_items").fetchone()[0]
    assert api.post(f"/api/bots/{bot['id']}/items/opened").json() == {"cursor": last}
    assert last > 0
    assert api.get(f"/api/bots/{bot['id']}").json()["items_seen"] == last
    assert [row["items_seen"] for row in api.get("/api/bots").json()] == [last]


@pytest.fixture
def api(home, data_dir) -> Iterator[TestClient]:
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
        client.published = []
        original = app.state.hub.publish

        def record(event):
            client.published.append(event)
            return original(event)

        app.state.hub.publish = record
        yield client


def settle(api: TestClient, bot: dict) -> None:
    deadline = time.monotonic() + 5
    sessions = api.app_state.state.sessions
    while True:
        with closing(db.connect(api.app_state.state.settings.db_path)) as conn:
            turns = conn.execute("SELECT 1 FROM bot_turns WHERE bot_id = ?", (bot["id"],)).fetchall()
        session = sessions.get(bot["chat_session_id"])
        # Before the first turn begins there is no turn either: its answer says that it ran.
        answered = any(item.type == "text" for item in session.builder.items)
        if answered and not turns and session.state == "idle":
            return
        assert time.monotonic() < deadline, "tempo esgotado"
        time.sleep(0.02)


def make_api_bot(api: TestClient, name: str = "Ana") -> dict:
    response = api.post("/api/bots", json={"name": name})
    assert response.status_code == 201, response.text
    bot = response.json()
    settle(api, bot)
    return bot


def test_view_and_overview_over_the_api(api):
    bot = make_api_bot(api)
    assert isinstance(bot["first_run"], bool)
    assert api.get(f"/api/bots/{bot['id']}").json()["first_run"] is bot["first_run"]
    # `/overview` is not taken for a bot id.
    response = api.get("/api/bots/overview")
    assert response.status_code == 200
    [row] = response.json()
    assert row["botId"] == bot["id"]
    assert set(row) == {"botId", "unread", "lastActivityAt", "replying", "needsYou", "working", "pending"}
    chats = api.get(f"/api/bots/{bot['id']}/chats").json()
    assert {"state", "unread", "workers"} <= set(chats[0])
    # Like every route of `/api/`: it needs the header of the app.
    assert api.get("/api/bots/overview", headers={"x-maestro": ""}).status_code == 403


def test_mark_unread_home_chat(api):
    bot = make_api_bot(api)
    home = bot["chat_session_id"]
    assert api.post(f"/api/sessions/{home}/seen").status_code == 200
    assert api.get("/api/bots/overview").json()[0]["unread"] is False
    api.published.clear()

    response = api.post(f"/api/bots/{bot['id']}/unread")
    assert response.status_code == 200, response.text
    record = api.app_state.state.sessions.get(home).record
    assert record.last_seen_at == record.last_activity_at - 1
    assert response.json() == {"id": f"chat:{home}", "session_id": home, "unread": True}
    assert api.get("/api/bots/overview").json()[0]["unread"] is True
    updated = [e for e in api.published if e["type"] == "session.updated" and e["session_id"] == home]
    assert updated and updated[-1]["data"]["unread"] is True
    # Seen again, it reads as read.
    api.post(f"/api/sessions/{home}/seen")
    assert api.get("/api/bots/overview").json()[0]["unread"] is False

    # The refusals of every bot route; the person acts with no token.
    gone = api.post("/api/bots/nao-existe/unread")
    assert gone.status_code == 404 and gone.json()["detail"]["code"] == "bot_not_found"
    assert api.post(f"/api/bots/{bot['id']}/unread", headers={"origin": "http://evil.example"}).status_code == 403


# --- A worker tied to an item changes state ----------------------------------------------------------


def item_worker(env, bot, name: str, **columns) -> dict:
    """A worker the way `worker-start --item` leaves it: a Dispatch with `bot-item:<uid>`."""
    item = new_item(env, bot, f"Item {name}", status="planned")
    worker = make_worker(env, name, origin_ref=f"{BOT_ITEM_ORIGIN}{item['uid']}", **columns)
    return {**worker, "item": item}


def settle_worker(env, worker: dict, *, status: str, state: str) -> None:
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("UPDATE orch_dispatches SET status = ? WHERE id = ?", (status, worker["dispatch"]))
        conn.execute("UPDATE orch_workers SET state = ? WHERE dispatch_id = ?", (state, worker["dispatch"]))


async def commit(env) -> None:
    """What the orchestration does after a batch of commits: tell the listeners, and wait for them."""
    env.orchestration._fire_changed()
    await env.service.settled()


async def test_worker_state_change_announces_items_changed(bot_env, git_home):  # noqa: F811
    env = bot_env
    ana, bia = await ready_bot(env, "Ana"), await ready_bot(env, "Bia")
    heard: list[tuple[str, dict]] = []
    env.service.on_event = lambda type_, data: heard.append((type_, data))
    one, two, loner = item_worker(env, ana, "a"), item_worker(env, ana, "b"), item_worker(env, bia, "c")
    idler = item_worker(env, bia, "d")
    plain = make_worker(env, "plain")  # a worker that no item started

    await env.service.start()  # the first look is the one later changes are told against
    heard.clear()
    await commit(env)
    assert heard == []  # nothing changed

    # Two workers of one bot end in the same batch: one announcement, for the owner of the items.
    settle_worker(env, one, status="completed", state="succeeded")
    settle_worker(env, two, status="failed", state="failed")
    await commit(env)
    assert heard == [("bots.items_changed", {"botId": ana.id})]

    # The same state again tells nothing; a worker stopped, abandoned or released does.
    heard.clear()
    await commit(env)
    assert heard == []
    settle_worker(env, loner, status="dispatched", state="stopped")
    await commit(env)
    assert heard == [("bots.items_changed", {"botId": bia.id})]
    heard.clear()
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("UPDATE orch_workers SET release_state = 'released' WHERE dispatch_id = ?", (two["dispatch"],))
    await commit(env)
    assert heard == [("bots.items_changed", {"botId": ana.id})]

    # A worker that goes from working to resting (and back) every turn is no news.
    heard.clear()
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute(
            "UPDATE orch_workers SET presence = 'resting', state = 'stopping' WHERE dispatch_id = ?",
            (idler["dispatch"],),
        )
        conn.execute("UPDATE orch_dispatches SET progress_note = 'x' WHERE id = ?", (idler["dispatch"],))
    await commit(env)
    assert heard == []

    # A Dispatch with no item moves nobody's items.
    heard.clear()
    settle_worker(env, plain, status="completed", state="succeeded")
    await commit(env)
    assert heard == []


# --- Reading in batch --------------------------------------------------------------------------------


def count_queries(conn, call):
    seen: list[str] = []
    conn.set_trace_callback(seen.append)
    try:
        call()
    finally:
        conn.set_trace_callback(None)
    return len(seen)


async def test_overview_query_count_constant(bot_env, git_home):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")

    def read():
        with closing(env.conn()) as conn:
            return count_queries(
                conn, lambda: overview.read(conn, env.service, env.service.bots(), now_ms=now_ms(env))
            )

    first = make_worker(env, "first")
    start_row(env, ana, first, now=now_ms(env))
    new_item(env, ana, "Primeiro")
    one = read()

    for number in range(49):
        chat = side_chat(env, ana, f"Chat {number}")
        for part in range(2):
            worker = make_worker(env, f"w{number}-{part}")
            start_row(env, ana, worker, chat=chat, now=now_ms(env))
        new_item(env, ana, f"Item {number}")
    with closing(env.conn()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM bot_work WHERE closed_at IS NULL").fetchone()[0] == 99
    many = read()
    assert many == one

    row = entry_of(await read_overview(env), ana)
    assert (row["working"], row["needsYou"]) == (99, 50)
    # The same for the chats of one bot: 50 chats and 99 workers cost no more than a chat and a worker.
    with closing(env.conn()) as conn:
        chat_count = count_queries(
            conn, lambda: overview.read(conn, env.service, [ana], now_ms=now_ms(env))
        )
    assert chat_count <= many
