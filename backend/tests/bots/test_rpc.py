"""The methods of the runtime socket for bots (`bots.list`, `bots.chats`, `bots.chats.open`,
`bots.chat.reset`, `bots.memory.forget`) and the two about the person's projects (`repo.list`,
`worktree.ps`): who may call, what they answer. Real conversations on a scripted fake agent; the
methods are called as the server does, with a caller and the state of the app."""

import asyncio
import time
from contextlib import closing
from types import SimpleNamespace

import pytest
from orchestration.helpers import (
    insert_dispatch,
    insert_run,
    insert_task,
    insert_worker,
)

from claudio_maestro import projects
from claudio_maestro.agent.fake import PauseStep, text_turn
from claudio_maestro.bots import chats, memory, store, texts, turn_context
from claudio_maestro.bots import home as bot_home
from claudio_maestro.runtime_rpc import methods
from claudio_maestro.runtime_rpc.protocol import PersonCaller, RpcError, SessionCaller

pytestmark = pytest.mark.anyio

FACT = "- 2026-12-09 prefere respostas curtas"
OTHER = "- 2026-12-08 usa pytest"


def context(env, caller):
    state = SimpleNamespace(sessions=env.sessions, orchestration=env.orchestration, bots=env.service)
    return methods.MethodContext(caller, state, "rt", env.db_path)


async def call(env, caller, method, **params):
    return await methods.METHODS[method](context(env, caller), params)


async def refused(env, caller, method, **params) -> RpcError:
    with pytest.raises(RpcError) as error:
        await call(env, caller, method, **params)
    return error.value


def as_session(session_id: str) -> SessionCaller:
    return SessionCaller(session_id)


async def wait_idle(env, chat):
    async with asyncio.timeout(5):
        while env.sessions.get(chat).state != "idle" or env.sessions.get(chat).pending_turns:
            await asyncio.sleep(0.02)
        await env.service.settled()


async def ready_bot(env, name="Ana"):
    """A bot whose kickoff turn ended: its Home Chat is idle."""
    bot = await env.create(name=name)
    await env.sent(bot.chat_session_id)
    await wait_idle(env, bot.chat_session_id)
    return bot


def fresh(env, bot):
    with closing(env.conn()) as conn:
        return store.get_bot(conn, bot.id)


def side_chat(env, bot, title: str | None = None) -> str:
    with closing(env.conn()) as conn:
        record = env.sessions.create_session(projects.get_project(conn, bot.project_id))
        if title is not None:
            conn.execute("UPDATE sessions SET title = ? WHERE session_id = ?", (title, record.session_id))
            conn.commit()
    return record.session_id


def project(env, name: str, kind: str = "regular") -> int:
    folder = env.data_dir / f"p-{name}"
    folder.mkdir(exist_ok=True)
    with closing(env.conn()) as conn, conn:
        return conn.execute(
            "INSERT INTO projects (name, path, color, position, created_at, kind)"
            " VALUES (?, ?, '#fff', (SELECT COUNT(*) FROM projects), 0, ?)",
            (name, str(folder), kind),
        ).lastrowid


def conversation(env, project_id: int, title: str = "Conversa", **columns) -> str:
    with closing(env.conn()) as conn:
        record = env.sessions.create_session(projects.get_project(conn, project_id))
        values = {"title": title, **columns}
        sets = ", ".join(f"{name} = ?" for name in values)
        conn.execute(
            f"UPDATE sessions SET {sets} WHERE session_id = ?", (*values.values(), record.session_id)
        )
        conn.commit()
    return record.session_id


def write_memory(env, bot, *lines: str) -> None:
    (env.service.home_of(bot) / "MEMORY.md").write_text(
        bot_home.MEMORY_SEED + "".join(f"{line}\n" for line in lines), encoding="utf-8"
    )


def memory_text(env, bot) -> str:
    return (env.service.home_of(bot) / "MEMORY.md").read_text(encoding="utf-8")


# --- Who calls ---------------------------------------------------------------------------------


async def test_bot_identity_from_token(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    bia = await ready_bot(env, "Bia")
    write_memory(env, ana, FACT)
    plain = env.regular_session()
    # An ordinary conversation is nobody's bot: it cannot forget a line, whatever it names.
    for params in ({"fact": "respostas curtas"}, {"fact": "respostas curtas", "bot": "Ana"}):
        error = await refused(env, as_session(plain), "bots.memory.forget", **params)
        assert error.code == "invalid_argument" and error.message == texts.CLI_FORGET_FROM_BOT_CHAT
    # A bot's chat acts on its own bot only: the parameter cannot name another one.
    error = await refused(
        env, as_session(bia.chat_session_id), "bots.memory.forget", fact="respostas curtas", bot="Ana"
    )
    assert error.code == "forbidden"
    assert FACT in memory_text(env, ana)
    # The bot comes from the token, even when the parameter says nothing.
    done = await call(
        env, as_session(ana.chat_session_id), "bots.memory.forget", fact="respostas curtas"
    )
    assert done["bot"] == "Ana" and done["line"] == FACT


async def test_bots_methods_need_the_bots_on(bot_env):
    env = bot_env
    with closing(env.conn()) as conn, conn:
        store.save_bots_settings(conn, {"enabled": False})
    for method in ("bots.list", "bots.chats", "bots.chat.reset"):
        error = await refused(env, PersonCaller(), method, bot="Ana")
        assert error.code == "bots_disabled"


# --- bots.list ---------------------------------------------------------------------------------


async def test_bots_list_has_every_bot_with_its_address(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    await ready_bot(env, "Bia Maria")
    await env.service.set_paused(ana.id, True)
    listed = await call(env, PersonCaller(), "bots.list")
    by_name = {entry["name"]: entry for entry in listed["bots"]}
    assert set(by_name) == {"Ana", "Bia Maria"}
    assert by_name["Ana"]["address"] == "bot:Ana"
    assert by_name["Ana"]["paused"] is True and by_name["Bia Maria"]["paused"] is False
    assert by_name["Bia Maria"]["address"] == '"bot:Bia Maria"'
    assert by_name["Ana"]["idAddress"] == f"bot:{ana.id}"
    assert by_name["Ana"]["self"] is False
    assert by_name["Ana"]["chats"] == {"count": 1, "home": True, "current": None}
    assert "description" in by_name["Ana"] and "specialty" in by_name["Ana"]


async def test_bots_list_marks_the_bot_that_asks_and_the_chat_it_is_in(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    await ready_bot(env, "Bia")
    side = side_chat(env, ana, "Revisão do PR")
    at_home = await call(env, as_session(ana.chat_session_id), "bots.list")
    mine = next(entry for entry in at_home["bots"] if entry["name"] == "Ana")
    assert mine["self"] is True
    assert mine["chats"] == {"count": 2, "home": True, "current": {"home": True, "title": None}}
    in_side = await call(env, as_session(side), "bots.list")
    mine = next(entry for entry in in_side["bots"] if entry["name"] == "Ana")
    assert mine["chats"]["current"] == {"home": False, "title": "Revisão do PR"}
    other = next(entry for entry in in_side["bots"] if entry["name"] == "Bia")
    assert other["self"] is False and other["chats"]["current"] is None


async def test_the_specialty_is_the_cut_description(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    soul = env.service.home_of(ana) / "SOUL.md"
    soul.write_text("# Ana\n\n" + "palavra " * 40 + "\n", encoding="utf-8")
    listed = await call(env, PersonCaller(), "bots.list")
    entry = listed["bots"][0]
    assert entry["description"].startswith("palavra palavra")
    assert len(entry["specialty"]) <= 120 and entry["specialty"].endswith("…")


# --- bots.chats and bots.chats.open ------------------------------------------------------------


async def test_chats_of_the_bot_that_asks(bot_env, monkeypatch):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    side = side_chat(env, ana, "Revisão")
    monkeypatch.setattr(chats, "read_last_texts", lambda session_id, directory: ("pediu", "disse"))
    answer = await call(env, as_session(side), "bots.chats")
    assert answer["bot"] == "Ana" and answer["address"] == "bot:Ana"
    rows = {row["id"]: row for row in answer["chats"]}
    assert rows[f"chat:{ana.chat_session_id}"]["home"] is True
    assert rows[f"chat:{side}"]["self"] is True and rows[f"chat:{side}"]["title"] == "Revisão"
    assert rows[f"chat:{side}"]["lastAsked"] == "pediu" and rows[f"chat:{side}"]["lastSaid"] == "disse"


async def test_chats_need_a_bot(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    for caller in (PersonCaller(), as_session(env.regular_session())):
        error = await refused(env, caller, "bots.chats")
        assert error.code == "invalid_argument" and error.message == texts.CLI_NAME_THE_BOT
        named = await call(env, caller, "bots.chats", bot="ana")
        assert named["bot"] == "Ana" and len(named["chats"]) == 1
    error = await refused(env, PersonCaller(), "bots.chats", bot="Zé")
    assert error.code == "bot_not_found" and "Zé" in error.message
    # A bot reads another bot's chats too.
    bia = await ready_bot(env, "Bia")
    other = await call(env, as_session(ana.chat_session_id), "bots.chats", bot=bia.id)
    assert other["bot"] == "Bia" and not any(row["self"] for row in other["chats"])


async def test_chats_hide_closed_ones_unless_all(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    old = ana.chat_session_id
    await call(env, as_session(old), "bots.chat.reset")
    shown = await call(env, PersonCaller(), "bots.chats", bot="Ana")
    assert [row["id"] for row in shown["chats"]] == [f"chat:{fresh(env, ana).chat_session_id}"]
    everything = await call(env, PersonCaller(), "bots.chats", bot="Ana", all=True)
    closed = [row for row in everything["chats"] if row["closed"]]
    assert [row["id"] for row in closed] == [f"chat:{old}"]
    error = await refused(env, PersonCaller(), "bots.chats", bot="Ana", all="sim")
    assert error.code == "invalid_argument"


async def test_chats_open_only_checks_and_returns_the_line(bot_env, monkeypatch):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    side = side_chat(env, ana, "Revisão")
    monkeypatch.setattr(chats, "read_last_texts", lambda session_id, directory: (None, "disse"))
    for chat_id in (f"chat:{side}", side):
        opened = await call(env, PersonCaller(), "bots.chats.open", id=chat_id, bot="Ana")
        assert opened["bot"] == "Ana" and opened["opened"] is False
        assert opened["chat"]["id"] == f"chat:{side}" and opened["chat"]["lastSaid"] == "disse"
    missing = await refused(env, as_session(ana.chat_session_id), "bots.chats.open", id="chat:nada")
    assert missing.code == "bot_chat_not_found"
    assert missing.message == texts.CLI_CHAT_NOT_OPEN.format(name="Ana", bot_arg='"Ana"', chat_id="chat:nada")
    await call(env, as_session(ana.chat_session_id), "bots.chat.reset")
    closed = await refused(env, PersonCaller(), "bots.chats.open", id=ana.chat_session_id, bot="Ana")
    assert closed.code == "bot_chat_not_found"
    no_id = await refused(env, PersonCaller(), "bots.chats.open", bot="Ana")
    assert no_id.code == "invalid_argument"


async def test_chat_not_open_suggests_the_command_with_the_name_quoted(bot_env):
    env = bot_env
    await ready_bot(env, "Bia Maria")
    error = await refused(env, PersonCaller(), "bots.chats.open", id="chat:nada", bot="Bia Maria")
    assert "`maestro bot chats --bot \"Bia Maria\"` lista os chats" in error.message
    assert error.message.startswith("Bia Maria não tem o chat aberto chat:nada.")


# --- bots.chat.reset ---------------------------------------------------------------------------


async def test_chat_reset_only_from_home(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    bia = await ready_bot(env, "Bia")
    side = side_chat(env, ana)
    plain = env.regular_session()
    for caller in (as_session(side), as_session(plain), as_session(bia.chat_session_id)):
        error = await refused(env, caller, "bots.chat.reset", bot="Ana")
        assert error.code == "invalid_argument" and error.message == texts.CLI_RESET_FORBIDDEN
    # Without naming a bot, a chat of a bot that is not its Home Chat is refused the same way.
    error = await refused(env, as_session(side), "bots.chat.reset")
    assert error.code == "invalid_argument" and error.message == texts.CLI_RESET_FORBIDDEN
    # A conversation that is no bot's names no bot: it is told to name one.
    error = await refused(env, as_session(plain), "bots.chat.reset")
    assert error.code == "invalid_argument" and error.message == texts.CLI_NAME_THE_BOT
    assert fresh(env, ana).chat_session_id == ana.chat_session_id
    old = ana.chat_session_id
    started = await call(env, as_session(old), "bots.chat.reset")
    assert started["bot"] == "Ana"
    assert started["sessionId"] == fresh(env, ana).chat_session_id != old
    assert started["chat"] == f"chat:{started['sessionId']}"


async def test_chat_reset_by_the_person_names_the_bot(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    error = await refused(env, PersonCaller(), "bots.chat.reset")
    assert error.code == "invalid_argument" and error.message == texts.CLI_NAME_THE_BOT
    started = await call(env, PersonCaller(), "bots.chat.reset", bot="ana")
    assert started["sessionId"] == fresh(env, ana).chat_session_id != ana.chat_session_id
    error = await refused(env, PersonCaller(), "bots.chat.reset", bot="Zé")
    assert error.code == "bot_not_found"


async def test_chat_reset_from_inside_the_turn_is_immediate(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    old = ana.chat_session_id
    pause = PauseStep()
    env.factory.script = lambda content: [*text_turn("s", "pronto")[:-1], pause, text_turn("s", "pronto")[-1]]
    for client in env.factory.clients:
        client.script = env.factory.script
    await env.sessions.send(old, "recomece")
    async with asyncio.timeout(5):
        await pause.reached.wait()
    # The agent runs `maestro bot new-chat` in the middle of its own turn: like Orca, the swap is
    # immediate; the old conversation stops and stays in the history.
    answer = await call(env, as_session(old), "bots.chat.reset")
    new = fresh(env, ana).chat_session_id
    assert new != old and answer["sessionId"] == new and answer["chat"] == f"chat:{new}"
    assert "deferred" not in answer
    pause.release.set()
    await env.service.settled()
    assert fresh(env, ana).chat_session_id == new
    assert [row["id"] for row in chats_open(env, ana)] == [f"chat:{new}"]


def chats_open(env, bot):
    with closing(env.conn()) as conn:
        return chats.list_chats(conn, fresh(env, bot), include_closed=False, caller_session_id=None)


# --- bots.memory.forget ------------------------------------------------------------------------


async def test_forget_takes_the_line_out_and_tells_the_turn(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    chat = ana.chat_session_id
    write_memory(env, ana, FACT, OTHER)
    done = await call(env, as_session(chat), "bots.memory.forget", fact="Respostas CURTAS")
    assert done == {"bot": "Ana", "forgot": True, "line": FACT}
    assert memory_text(env, ana) == bot_home.MEMORY_SEED + f"{OTHER}\n"
    with closing(env.conn()) as conn:
        assert turn_context.forgotten_lines(conn, chat) == [FACT]
        # The record of the change is the end of the turn's: nothing is written twice.
        assert memory.list_history(conn, ana.id) == []


async def test_forget_works_from_a_side_chat_of_the_bot(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    side = side_chat(env, ana)
    write_memory(env, ana, FACT)
    done = await call(env, as_session(side), "bots.memory.forget", fact=FACT)
    assert done["line"] == FACT and FACT not in memory_text(env, ana)


async def test_forget_refusals(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    caller = as_session(ana.chat_session_id)
    write_memory(env, ana, FACT, OTHER, "- 2026-12-07 usa ruff")
    error = await refused(env, caller, "bots.memory.forget", fact="docker")
    assert error.code == "invalid_argument" and error.message == texts.CLI_FORGET_NO_MATCH
    for params in ({}, {"fact": ""}, {"fact": "   "}, {"fact": 3}):
        error = await refused(env, caller, "bots.memory.forget", **params)
        assert error.code == "invalid_argument" and error.message == texts.CLI_FORGET_NO_FACT
    error = await refused(env, caller, "bots.memory.forget", fact="usa respostas")
    assert error.code == "invalid_argument"  # no line has all those words
    several = await refused(env, caller, "bots.memory.forget", fact="usa")
    assert several.code == "invalid_argument" and several.message.startswith("Mais de uma linha")
    assert memory_text(env, ana) == bot_home.MEMORY_SEED + f"{FACT}\n{OTHER}\n- 2026-12-07 usa ruff\n"
    with closing(env.conn()) as conn:
        assert turn_context.forgotten_lines(conn, ana.chat_session_id) == []


async def test_forget_leaves_a_memory_that_is_a_link_alone(bot_env, tmp_path):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    home = env.service.home_of(ana)
    real = tmp_path / "outro.md"
    real.write_text(f"{FACT}\n", encoding="utf-8")
    (home / "MEMORY.md").unlink()
    (home / "MEMORY.md").symlink_to(real)
    error = await refused(env, as_session(ana.chat_session_id), "bots.memory.forget", fact=FACT)
    assert error.code == "invalid_argument"
    assert real.read_text(encoding="utf-8") == f"{FACT}\n"


async def test_forget_is_only_for_the_bot_itself(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    write_memory(env, ana, FACT, OTHER)
    # The person has no chat: forgetting is the bot's own act (spec: only the bot itself calls).
    for params in ({"fact": "curtas"}, {"fact": "curtas", "bot": "Ana"}):
        error = await refused(env, PersonCaller(), "bots.memory.forget", **params)
        assert error.code == "invalid_argument" and error.message == texts.CLI_FORGET_FROM_BOT_CHAT
    # A conversation that is no bot's gets the same message, and nothing about `--bot`.
    error = await refused(env, as_session(env.regular_session()), "bots.memory.forget", fact="curtas")
    assert error.message == texts.CLI_FORGET_FROM_BOT_CHAT and "--bot" not in error.message
    assert FACT in memory_text(env, ana)


async def test_forget_leaves_the_history_and_the_snapshot_at_once(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    chat = ana.chat_session_id
    write_memory(env, ana, FACT, OTHER)
    with closing(env.conn()) as conn, conn:
        conn.execute("UPDATE bots SET memory_snapshot = ? WHERE id = ?", (memory_text(env, ana), ana.id))
    done = await call(env, as_session(chat), "bots.memory.forget", fact="curtas")
    assert done["line"] == FACT
    with closing(env.conn()) as conn:
        entries = memory.list_history(conn, ana.id)
    assert [(e["author"], e["removed"]) for e in entries] == [
        ({"kind": "bot", "sessionId": chat}, [FACT])
    ]
    assert FACT not in fresh(env, ana).memory_snapshot and OTHER in fresh(env, ana).memory_snapshot
    # The end of the turn sees nothing to record: the change is not written twice.
    env.service._settle_memory(ana, chat, None)
    with closing(env.conn()) as conn:
        assert len(memory.list_history(conn, ana.id)) == 1
    assert FACT not in memory_text(env, ana)


async def test_forget_of_a_side_chat_survives_the_end_of_another_chats_turn(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    side = side_chat(env, ana)
    write_memory(env, ana, FACT, OTHER)
    with closing(env.conn()) as conn, conn:
        conn.execute("UPDATE bots SET memory_snapshot = ? WHERE id = ?", (memory_text(env, ana), ana.id))
    await call(env, as_session(side), "bots.memory.forget", fact="curtas")
    assert FACT not in memory_text(env, ana)
    # The Home Chat's turn ends before the side chat's: it does not bring the line back.
    env.service._settle_memory(ana, ana.chat_session_id, None)
    assert FACT not in memory_text(env, ana)
    env.service._settle_memory(ana, side, None)
    assert FACT not in memory_text(env, ana) and OTHER in memory_text(env, ana)
    with closing(env.conn()) as conn:
        entries = memory.list_history(conn, ana.id)
    assert [(e["author"], e["removed"]) for e in entries] == [({"kind": "bot", "sessionId": side}, [FACT])]


async def test_forget_without_a_snapshot_makes_one_without_the_line(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    chat = ana.chat_session_id
    write_memory(env, ana, FACT, OTHER)
    with closing(env.conn()) as conn, conn:
        conn.execute("UPDATE bots SET memory_snapshot = NULL WHERE id = ?", (ana.id,))
    await call(env, as_session(chat), "bots.memory.forget", fact="curtas")
    assert fresh(env, ana).memory_snapshot == memory_text(env, ana)
    assert FACT not in memory_text(env, ana) and OTHER in memory_text(env, ana)
    with closing(env.conn()) as conn:
        entries = memory.list_history(conn, ana.id)
        assert [(e["author"], e["removed"]) for e in entries] == [({"kind": "bot", "sessionId": chat}, [FACT])]
        # The second guard stays: the end of this turn does not put the line back either.
        assert turn_context.forgotten_lines(conn, chat) == [FACT]


# --- repo.list ---------------------------------------------------------------------------------


async def test_repo_list_hides_bots_and_scratch(bot_env):
    env = bot_env
    await ready_bot(env, "Ana")
    with closing(env.conn()) as conn:
        projects.ensure_scratch_project(conn, env.data_dir)
    app = project(env, "app")
    site = project(env, "site")
    listed = await call(env, PersonCaller(), "repo.list")
    assert [(repo["id"], repo["name"]) for repo in listed["repos"]] == [(app, "app"), (site, "site")]
    assert listed["repos"][0]["path"] == str(env.data_dir / "p-app")
    assert listed["repos"][0]["available"] is True
    # A conversation can ask too, and a bot's folder never shows.
    assert await call(env, as_session(env.regular_session()), "repo.list") is not None


async def test_repo_list_names_the_repositories_of_a_folder_that_is_not_one(bot_env):
    env = bot_env
    multi = project(env, "multi")
    project(env, "app")
    project(env, "gone")
    for folder in ("p-multi/web", "p-multi/mobile", "p-app", "p-app/vendor"):
        (env.data_dir / folder / ".git").mkdir(parents=True)
    (env.data_dir / "p-gone").rmdir()
    listed = {repo["name"]: repo for repo in (await call(env, PersonCaller(), "repo.list"))["repos"]}
    assert listed["multi"]["id"] == multi
    assert listed["multi"]["repositories"] == [
        str(env.data_dir / "p-multi" / "mobile"), str(env.data_dir / "p-multi" / "web"),
    ]
    assert listed["app"]["repositories"] == []  # the folder is the repository
    assert listed["gone"]["repositories"] == [] and listed["gone"]["available"] is False


# --- worktree.ps -------------------------------------------------------------------------------


async def test_worktree_ps_lists_open_conversations(bot_env, monkeypatch):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    app = project(env, "app")
    site = project(env, "site")
    plain = conversation(env, app, "Consertar login")
    worker = conversation(env, site, "Ajustar [header]\nnovo", worktree_name="fix-header")
    texts_by_session = {
        plain: ("o login falha", "corrigi o login"),
        worker: ("ajuste o header\ncom calma", None),
    }
    monkeypatch.setattr(
        chats, "read_last_texts", lambda session_id, directory: texts_by_session.get(session_id, (None, None))
    )
    with closing(env.conn()) as conn, conn:
        insert_run(conn, "run_a")
        insert_task(conn, "task_a", "run_a", "dispatched")
        insert_dispatch(
            conn, "ctx_a", "run_a", "task_a", "dispatched",
            assignee_session_id=worker, creator_session_id=ana.chat_session_id,
        )
        insert_worker(conn, "ctx_a")
    listed = await call(env, PersonCaller(), "worktree.ps")
    rows = {row["sessionId"]: row for row in listed["rows"]}
    # The bot's own chats and the scratch folder never show; the two conversations do.
    assert set(rows) == {plain, worker}
    assert rows[plain]["project"] == "app" and rows[plain]["title"] == "Consertar login"
    assert rows[plain]["selector"] == f"id:{plain}" and rows[plain]["worker"] is None
    assert rows[plain]["lastAsked"] == "o login falha" and rows[plain]["lastSaid"] == "corrigi o login"
    assert rows[plain]["state"] == "closed"
    assert rows[worker]["worker"] == "bot:Ana" and rows[worker]["folder"] == "fix-header"
    # Text of the conversation never breaks the line: no brackets, no line breaks.
    assert rows[worker]["title"] == "Ajustar header novo"
    assert rows[worker]["lastAsked"] == "ajuste o header com calma" and rows[worker]["lastSaid"] is None
    assert listed["truncated"] is False


async def test_worktree_ps_marks_a_worker_of_a_worker_of_a_bot(bot_env):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    app = project(env, "app")
    first = conversation(env, app, "Primeiro")
    second = conversation(env, app, "Segundo")
    with closing(env.conn()) as conn, conn:
        insert_run(conn, "run_a")
        insert_task(conn, "task_a", "run_a", "completed")
        insert_task(conn, "task_b", "run_a", "completed")
        insert_dispatch(
            conn, "ctx_a", "run_a", "task_a", "completed",
            assignee_session_id=first, creator_session_id=ana.chat_session_id,
        )
        insert_dispatch(
            conn, "ctx_b", "run_a", "task_b", "completed",
            assignee_session_id=second, creator_session_id=first, creator_dispatch_id="ctx_a",
        )
        insert_worker(conn, "ctx_a")
        insert_worker(conn, "ctx_b")
    listed = await call(env, PersonCaller(), "worktree.ps")
    assert {row["sessionId"]: row["worker"] for row in listed["rows"]} == {
        first: "bot:Ana", second: "bot:Ana",
    }


async def test_worktree_ps_leaves_out_finished_and_discarded_but_keeps_a_worktree(bot_env):
    env = bot_env
    app = project(env, "app")
    open_one = conversation(env, app, "Aberta")
    conversation(env, app, "Finalizada", finished=1)
    conversation(env, app, "Descartada", mark="discarded")
    done_in_worktree = conversation(
        env, app, "Na worktree", finished=1, worktree_name="feat-x", worktree_path="/tmp/feat-x"
    )
    listed = await call(env, PersonCaller(), "worktree.ps")
    by_session = {row["sessionId"]: row for row in listed["rows"]}
    assert set(by_session) == {open_one, done_in_worktree}
    assert by_session[done_in_worktree]["state"] == "finished"
    assert by_session[done_in_worktree]["folder"] == "feat-x"


async def test_worktree_ps_since(bot_env):
    env = bot_env
    app = project(env, "app")
    now = int(time.time())
    recent = conversation(env, app, "Recente", last_activity_at=now - 600)
    day_old = conversation(env, app, "De ontem", last_activity_at=now - 20 * 3600)
    week_old = conversation(env, app, "Da semana", last_activity_at=now - 5 * 86400)
    ancient = conversation(env, app, "Antiga", last_activity_at=now - 30 * 86400)

    async def sessions(**params):
        return {row["sessionId"] for row in (await call(env, PersonCaller(), "worktree.ps", **params))["rows"]}

    assert await sessions() == {recent, day_old, week_old, ancient}
    assert await sessions(since="30m") == {recent}
    assert await sessions(since="24h") == {recent, day_old}
    assert await sessions(since="7d") == {recent, day_old, week_old}
    for bad in ("7", "d7", "7 dias", "0d", 7, "-1h"):
        error = await refused(env, PersonCaller(), "worktree.ps", since=bad)
        assert error.code == "invalid_argument" and error.message == texts.CLI_SINCE_INVALID


async def test_worktree_ps_cuts_a_long_list(bot_env, monkeypatch):
    env = bot_env
    app = project(env, "app")
    monkeypatch.setattr("claudio_maestro.bots.rpc.WORKTREE_PS_MAX_ROWS", 2)
    for number in range(3):
        conversation(env, app, f"Conversa {number}", last_activity_at=100 + number)
    listed = await call(env, PersonCaller(), "worktree.ps")
    assert [row["title"] for row in listed["rows"]] == ["Conversa 2", "Conversa 1"]
    assert listed["truncated"] is True and listed["omitted"] == 1
