"""The bot service: creating (folder, hidden project, Home Chat, kickoff), the hooks it gives the
session manager (preamble, launch policy, the bot of a conversation), renaming, pausing, the
settings and deleting. Real conversations on a scripted fake agent."""

import asyncio
import json
import time
from pathlib import Path

import pytest
from orchestration.helpers import insert_run

from claudio_maestro import botnotes
from claudio_maestro.bots import home as bot_home
from claudio_maestro.bots import store, texts
from claudio_maestro.bots.errors import BotError
from claudio_maestro.digest.closure import closure_candidate
from claudio_maestro.digest.config import DigestConfig
from claudio_maestro.digest.service import pre_eligible

pytestmark = pytest.mark.anyio


async def refused(awaitable) -> BotError:
    with pytest.raises(BotError) as caught:
        await awaitable
    return caught.value


def bot_home_of(env, bot) -> Path:
    return bot_home.bots_root(env.data_dir) / bot.folder


# --- Create ---------------------------------------------------------------------------------------


async def test_create_makes_folder_project_and_home_chat(bot_env):
    env = bot_env
    bot = await env.create(name="Ana", identity="Revisa PRs.")

    home = bot_home_of(env, bot)
    assert home.parent == env.data_dir / "bots" and bot.folder.startswith("ana-")
    assert (home / "SOUL.md").read_text(encoding="utf-8") == "# Ana\n\nRevisa PRs.\n"
    assert (home / "AGENTS.md").is_file() and (home / "bot.json").is_file()
    # The hidden project: named and colored after the bot, in its folder.
    project = env.rows("SELECT * FROM projects WHERE id = ?", bot.project_id)[0]
    assert project["kind"] == "bot" and project["name"] == "Ana" and project["color"] == bot.color
    assert project["path"] == str(home.resolve())
    # The Home Chat lives in it, and the kickoff is its first message.
    assert bot.chat_session_id is not None
    chat = env.rows("SELECT * FROM sessions WHERE session_id = ?", bot.chat_session_id)[0]
    assert chat["project_id"] == bot.project_id and chat["cwd"] == str(home.resolve())
    kickoff = (await env.sent(bot.chat_session_id))[0]
    assert kickoff == botnotes.wrap(texts.FIRST_RUN_RULES, texts.KICKOFF)
    assert store.get_bot(env.conn(), bot.id).chat_session_id == bot.chat_session_id
    assert env.changes >= 1


async def test_create_defaults_name_mascot_and_color(bot_env):
    env = bot_env
    first = await env.create()
    second = await env.create()
    assert (first.name, second.name) == ("Novo bot", "Novo bot 2")
    assert first.mascot in store.PICKABLE_MASCOTS and first.color == store.DEFAULT_COLOR
    assert first.first_run and not first.paused and first.permission_mode is None


async def test_create_with_choices_and_default_soul(bot_env):
    env = bot_env
    bot = await env.create(
        name="  Rex  ", mascot="B1", color="#f4c4cf", model="haiku", effort="low"
    )
    assert (bot.name, bot.mascot, bot.color, bot.model, bot.effort) == (
        "Rex", "B1", "#f4c4cf", "haiku", "low"
    )
    assert (bot_home_of(env, bot) / "SOUL.md").read_text(encoding="utf-8") == (
        bot_home.STARTER_SOUL.format(name="Rex")
    )
    chat = env.rows("SELECT * FROM sessions WHERE session_id = ?", bot.chat_session_id)[0]
    assert (chat["model"], chat["effort"]) == ("haiku", "low")


@pytest.mark.parametrize(
    "fields, message",
    [
        ({"name": "x" * 65}, store.NAME_TOO_LONG),
        ({"mascot": "ZZ"}, store.MASCOT_INVALID),
        ({"mascot": "S2"}, store.MASCOT_INVALID),
        ({"color": "azul"}, store.COLOR_INVALID),
        ({"identity": "y" * 1001}, None),
        ({"model": "no way!"}, None),
        ({"effort": "huge"}, None),
    ],
)
async def test_create_refuses_bad_input_and_leaves_nothing(bot_env, fields, message):
    env = bot_env
    error = await refused(env.create(**{"name": "Ana", **fields}))
    assert error.code == "invalid_argument"
    if message:
        assert error.message == message
    assert env.rows("SELECT * FROM bots") == []
    assert not (env.data_dir / "bots").exists() or list((env.data_dir / "bots").iterdir()) == []
    assert env.rows("SELECT * FROM projects WHERE kind = 'bot'") == []


async def test_create_refuses_a_taken_name_without_making_a_folder(bot_env):
    env = bot_env
    await env.create(name="Ana")
    error = await refused(env.create(name="ana"))
    assert error.message == store.NAME_TAKEN
    assert len(list((env.data_dir / "bots").iterdir())) == 1


async def test_create_undoes_the_rows_when_the_session_cannot_be_made(bot_env, monkeypatch):
    env = bot_env

    def boom(*args, **kwargs):
        raise RuntimeError("sem sessão")

    monkeypatch.setattr(env.sessions, "create_session_in_transaction", boom)
    with pytest.raises(RuntimeError):
        await env.create(name="Ana")
    assert env.rows("SELECT * FROM bots") == []
    assert env.rows("SELECT * FROM projects WHERE kind = 'bot'") == []


async def test_create_does_not_wait_for_the_kickoff_turn(bot_env):
    env = bot_env
    release = asyncio.Event()
    original = env.sessions.send

    async def slow_send(session_id, text, *args, **kwargs):
        await release.wait()
        return await original(session_id, text, *args, **kwargs)

    env.sessions.send = slow_send
    bot = await asyncio.wait_for(env.create(name="Ana"), 2)
    assert bot.chat_session_id is not None and env.factory.clients == []
    release.set()
    assert botnotes.split((await env.sent(bot.chat_session_id))[0])[0] == texts.KICKOFF


# --- The hooks of the session manager -------------------------------------------------------------


async def test_system_prompt_for_bot_session_only(bot_env):
    env = bot_env
    bot = await env.create(name="Ana", identity="Revisa PRs.")
    chat = bot.chat_session_id
    await env.sent(chat)

    prompt = env.service.system_prompt(chat)
    assert prompt.startswith(texts.OPENING.format(name="Ana"))
    assert "Revisa PRs." in prompt
    assert env.clients(chat)[0].options.system_prompt_append == prompt

    plain = env.regular_session()
    assert env.service.system_prompt(plain) is None
    await env.sessions.send(plain, "oi")
    assert env.clients(plain)[0].options.system_prompt_append is None


async def test_system_prompt_rereads_soul_and_memory_at_each_call(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    home = bot_home_of(env, bot)
    (home / "SOUL.md").write_text("# Ana\n\nSó fala em haicai.\n", encoding="utf-8")
    (home / "MEMORY.md").write_text("# Memória\n\n- Gosta de café.\n", encoding="utf-8")
    prompt = env.service.system_prompt(bot.chat_session_id)
    assert "Só fala em haicai." in prompt and "Gosta de café." in prompt


async def test_system_prompt_makes_the_folder_complete_and_links_skills(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    home = bot_home_of(env, bot)
    (home / "AGENTS.md").write_text("mexido", encoding="utf-8")
    skill = home / "skills" / "revisar"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: revisar\ndescription: Revisa\n---\n", encoding="utf-8")
    env.service.system_prompt(bot.chat_session_id)
    assert (home / "AGENTS.md").read_text(encoding="utf-8").startswith("# Ana\n")
    assert (home / ".claude" / "skills" / "revisar").is_symlink()


async def settled(env, chat: str) -> None:
    """The kickoff sent and its process closed: the conversation has no process now."""
    await env.sent(chat)
    await env.sessions.close_silently(chat)


def session_row(env, session_id: str) -> dict:
    return env.rows("SELECT * FROM sessions WHERE session_id = ?", session_id)[0]


async def test_a_bot_session_is_born_with_the_bots_options_never_plan(bot_env):
    env = bot_env
    env.set_preferences(new_session_mode="plan")
    bot = await env.create(name="Ana")
    chat = bot.chat_session_id
    # "Igual às conversas": the preferences, with plan turned into default.
    assert session_row(env, chat)["permission_mode"] == "default"
    await settled(env, chat)

    await env.service.update_settings(bot.id, {"permission_mode": "acceptEdits"})
    assert session_row(env, chat)["permission_mode"] == "acceptEdits"
    # A side chat, made by the ordinary route, is born the same way.
    side = env.sessions.create_session(projects_get(env, bot.project_id))
    assert side.permission_mode == "acceptEdits"
    # Any other conversation keeps the preference as it is.
    plain = env.sessions.create_session(projects_get(env, env_plain_project(env)))
    assert plain.permission_mode == "plan"


def env_plain_project(env) -> int:
    env.regular_session()
    return env.rows("SELECT id FROM projects WHERE name = 'plain'")[0]["id"]


async def test_a_bot_session_follows_the_conversations_when_the_bot_has_no_choice(bot_env):
    env = bot_env
    env.set_preferences(
        new_session_mode="bypassPermissions", new_session_model="opus", new_session_effort="high"
    )
    bot = await env.create(name="Ana")
    chat = bot.chat_session_id
    row = session_row(env, chat)
    assert (row["permission_mode"], row["model"], row["effort"]) == ("bypassPermissions", "opus", "high")
    await settled(env, chat)
    await env.service.update_settings(bot.id, {"model": "haiku", "effort": "low"})
    row = session_row(env, chat)
    assert (row["model"], row["effort"]) == ("haiku", "low")
    # Clearing the choice goes back to the conversations' preference.
    await env.service.update_settings(bot.id, {"model": None})
    assert session_row(env, chat)["model"] == "opus"


async def test_changing_the_bot_reaches_every_session_without_a_live_process(bot_env):
    env = bot_env
    bot = await env.create(name="Ana", model="haiku")
    chat = bot.chat_session_id
    await env.sent(chat)
    await env.sessions.close_silently(chat)
    side = env.sessions.create_session(projects_get(env, bot.project_id))
    await env.service.update_settings(bot.id, {"model": "sonnet", "effort": "max"})
    for session_id in (chat, side.session_id):
        row = session_row(env, session_id)
        assert (row["model"], row["effort"]) == ("sonnet", "max")
    assert env.sessions.get(chat).record.model == "sonnet"
    # Other projects are not touched.
    plain = env.regular_session()
    assert session_row(env, plain)["model"] != "sonnet"


async def test_only_what_the_bot_changed_reaches_the_sessions(bot_env):
    env = bot_env
    bot = await env.create(name="Ana", model="haiku", effort="low")
    chat = bot.chat_session_id
    await settled(env, chat)
    env.sessions.get(chat).save(effort="max")  # the person's own choice in this chat
    await env.service.update_settings(bot.id, {"model": "sonnet"})
    row = session_row(env, chat)
    assert (row["model"], row["effort"]) == ("sonnet", "max")


async def test_clearing_the_bots_choice_goes_back_to_the_conversations_with_no_preference(bot_env):
    env = bot_env
    bot = await env.create(name="Ana", model="haiku", effort="low")
    chat = bot.chat_session_id
    assert (session_row(env, chat)["model"], session_row(env, chat)["effort"]) == ("haiku", "low")
    await settled(env, chat)
    await env.service.update_settings(bot.id, {"model": None, "effort": None})
    row = session_row(env, chat)
    assert row["model"] is None and row["effort"] is None
    assert env.sessions.get(chat).record.model is None


async def test_a_live_session_keeps_its_record_until_the_next_process(bot_env):
    env = bot_env
    bot = await env.create(name="Ana", model="haiku")
    chat = bot.chat_session_id
    await env.sent(chat)
    await env.service.update_settings(bot.id, {"model": "sonnet"})
    # The screen and the process still agree: haiku.
    assert env.sessions.get(chat).record.model == "haiku"
    assert session_row(env, chat)["model"] == "haiku"
    assert env.clients(chat)[-1].options.model == "haiku"
    # Reopened without any change by hand: the record, and the process, take the bot's model.
    await env.sessions.close_silently(chat)
    await env.sessions.send(chat, "de novo")
    assert env.sessions.get(chat).record.model == "sonnet"
    assert session_row(env, chat)["model"] == "sonnet"
    assert env.clients(chat)[-1].options.model == "sonnet"


async def test_a_choice_by_hand_in_a_live_session_reaches_its_process(bot_env):
    env = bot_env
    bot = await env.create(name="Ana", model="haiku")
    chat = bot.chat_session_id
    await env.sent(chat)
    await env.service.update_settings(bot.id, {"model": "sonnet"})
    changed = await env.sessions.get(chat).set_options(model="sonnet")
    assert changed and env.clients(chat)[-1].model_calls == ["sonnet"]


async def test_a_choice_by_hand_clears_only_the_field_the_person_changed(bot_env):
    env = bot_env
    bot = await env.create(name="Ana", model="haiku", effort="low")
    chat = bot.chat_session_id
    await env.sent(chat)
    await env.service.update_settings(bot.id, {"model": "sonnet", "effort": "high"})
    await env.sessions.get(chat).set_options(effort="max")
    # The bot's model is still pending; its effort lost to the person's.
    assert json.loads(pending_of(env, chat)) == {"model": "sonnet"}
    await env.sessions.close_silently(chat)
    await env.sessions.send(chat, "de novo")
    row = session_row(env, chat)
    assert (row["model"], row["effort"]) == ("sonnet", "max")
    assert env.clients(chat)[-1].options.model == "sonnet"
    assert pending_of(env, chat) is None


async def test_a_choice_by_hand_of_the_pending_field_wins(bot_env):
    env = bot_env
    bot = await env.create(name="Ana", model="haiku")
    chat = bot.chat_session_id
    await env.sent(chat)
    await env.service.update_settings(bot.id, {"model": "sonnet"})
    await env.sessions.get(chat).set_options(model="opus")
    assert pending_of(env, chat) is None
    await env.sessions.close_silently(chat)
    await env.sessions.send(chat, "de novo")
    assert session_row(env, chat)["model"] == "opus"


def pending_of(env, session_id: str):
    rows = env.rows(
        "SELECT config_pending FROM bot_session_context WHERE session_id = ?", session_id
    )
    return rows[0]["config_pending"] if rows else None


async def test_the_pending_change_is_kept_in_the_database_for_a_live_session(bot_env):
    env = bot_env
    bot = await env.create(name="Ana", model="haiku")
    chat = bot.chat_session_id
    await env.sent(chat)
    await env.service.update_settings(bot.id, {"model": "sonnet"})
    context = env.rows("SELECT * FROM bot_session_context WHERE session_id = ?", chat)[0]
    assert context["bot_id"] == bot.id and json.loads(context["config_pending"]) == {"model": "sonnet"}
    await env.service.update_settings(bot.id, {"effort": "max"})
    assert json.loads(pending_of(env, chat)) == {"model": "sonnet", "effort": "max"}
    # A conversation without a process needs no mark: the record takes the value at once.
    other = env.sessions.create_session(projects_get(env, bot.project_id))
    await env.service.update_settings(bot.id, {"model": "opus"})
    assert session_row(env, other.session_id)["model"] == "opus"
    assert pending_of(env, other.session_id) is None


async def test_the_pending_change_survives_the_session_leaving_memory(bot_env):
    env = bot_env
    bot = await env.create(name="Ana", model="haiku")
    chat = bot.chat_session_id
    await env.sent(chat)
    await env.service.update_settings(bot.id, {"model": "sonnet"})
    await env.sessions.close_silently(chat)
    env.sessions.forget_closed()
    assert chat not in env.sessions._sessions
    await env.sessions.send(chat, "de novo")
    assert env.clients(chat)[-1].options.model == "sonnet"
    assert session_row(env, chat)["model"] == "sonnet" and pending_of(env, chat) is None


async def test_the_pending_change_survives_a_restart(bot_env):
    from claudio_maestro.bots import BotService
    from claudio_maestro.sessions import SessionManager

    env = bot_env
    bot = await env.create(name="Ana", model="haiku")
    chat = bot.chat_session_id
    await env.sent(chat)
    await env.service.update_settings(bot.id, {"model": "sonnet"})
    # The backend restarts: a new manager and a new service over the same database.
    restarted = SessionManager(
        env.db_path, lambda event: None, agent_factory=env.factory,
        history_exists=lambda session_id, cwd: True, default_permission_mode=lambda: None,
    )
    BotService(env.db_path, env.data_dir, restarted, env.orchestration)
    try:
        await restarted.send(chat, "depois do reinício")
        assert env.clients(chat)[-1].options.model == "sonnet"
        assert restarted.get(chat).record.model == "sonnet"
    finally:
        await restarted.shutdown()


async def test_concurrent_updates_of_the_same_bot_apply_in_order(bot_env):
    env = bot_env
    bot = await env.create(name="Ana", model="haiku")
    chat = bot.chat_session_id
    await env.sent(chat)
    first = asyncio.create_task(env.service.update_settings(bot.id, {"model": "sonnet"}))
    second = asyncio.create_task(env.service.update_settings(bot.id, {"model": "opus"}))
    await asyncio.gather(first, second)
    assert store.get_bot(env.conn(), bot.id).model == "opus"
    assert json.loads(pending_of(env, chat)) == {"model": "opus"}
    await env.sessions.close_silently(chat)
    await env.sessions.send(chat, "de novo")
    assert env.clients(chat)[-1].options.model == "opus"


async def test_a_stale_mark_does_not_beat_a_later_value_written_directly(bot_env):
    env = bot_env
    bot = await env.create(name="Ana", model="haiku")
    chat = bot.chat_session_id
    await env.sent(chat)
    await env.service.update_settings(bot.id, {"model": "sonnet"})  # live: marked sonnet
    await env.sessions.close_silently(chat)
    await env.service.update_settings(bot.id, {"model": "opus"})  # no process: written directly
    assert session_row(env, chat)["model"] == "opus" and pending_of(env, chat) is None
    await env.sessions.send(chat, "de novo")
    assert env.clients(chat)[-1].options.model == "opus"


async def test_a_stale_mark_does_not_beat_a_later_value_after_leaving_memory(bot_env):
    env = bot_env
    bot = await env.create(name="Ana", model="haiku")
    chat = bot.chat_session_id
    await env.sent(chat)
    await env.service.update_settings(bot.id, {"model": "sonnet"})
    await env.sessions.close_silently(chat)
    env.sessions.forget_closed()
    await env.service.update_settings(bot.id, {"model": "opus"})
    await env.sessions.send(chat, "de novo")
    assert env.clients(chat)[-1].options.model == "opus"


async def test_a_direct_write_keeps_the_pending_fields_it_does_not_touch(bot_env):
    env = bot_env
    bot = await env.create(name="Ana", model="haiku", effort="low")
    chat = bot.chat_session_id
    await env.sent(chat)
    await env.service.update_settings(bot.id, {"model": "sonnet", "effort": "high"})
    await env.sessions.close_silently(chat)
    await env.service.update_settings(bot.id, {"model": "opus"})
    assert json.loads(pending_of(env, chat)) == {"effort": "high"}
    await env.sessions.send(chat, "de novo")
    row = session_row(env, chat)
    assert (row["model"], row["effort"]) == ("opus", "high")
    assert pending_of(env, chat) is None


def hold_project_write(monkeypatch):
    """Holds `write_project_options` in its thread until `release` is set; `entered` says it
    started (the bot's change is decided, not yet in the database)."""
    import threading

    from claudio_maestro import sessions as sessions_module

    entered, release = threading.Event(), threading.Event()
    real = sessions_module.write_project_options

    def held(*args, **kwargs):
        entered.set()
        release.wait(5)
        return real(*args, **kwargs)

    monkeypatch.setattr(sessions_module, "write_project_options", held)
    return entered, release


async def wait_for_thread(event) -> None:
    for _ in range(500):
        if event.is_set():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("the write never started")


async def test_a_reconnect_while_the_bots_change_is_being_written_waits_for_it(
    bot_env, monkeypatch
):
    env = bot_env
    bot = await env.create(name="Ana", model="haiku")
    chat = bot.chat_session_id
    await env.sent(chat)
    entered, release = hold_project_write(monkeypatch)
    update = asyncio.create_task(env.service.update_settings(bot.id, {"model": "sonnet"}))
    await wait_for_thread(entered)  # decided: live, so it will be a mark
    await env.sessions.close_silently(chat)
    send = asyncio.create_task(env.sessions.send(chat, "de novo"))
    await asyncio.sleep(0.05)
    release.set()
    await asyncio.gather(update, send)
    assert env.clients(chat)[-1].options.model == "sonnet"
    assert session_row(env, chat)["model"] == "sonnet" and pending_of(env, chat) is None


async def test_a_conversation_loaded_while_the_bots_change_is_being_written_takes_it(
    bot_env, monkeypatch
):
    env = bot_env
    bot = await env.create(name="Ana", model="haiku")
    chat = bot.chat_session_id
    await settled(env, chat)
    env.sessions.forget_closed()
    entered, release = hold_project_write(monkeypatch)
    update = asyncio.create_task(env.service.update_settings(bot.id, {"model": "sonnet"}))
    await wait_for_thread(entered)  # not in memory: the record is written directly, later
    send = asyncio.create_task(env.sessions.send(chat, "de novo"))
    await asyncio.sleep(0.05)
    release.set()
    await asyncio.gather(update, send)
    assert env.clients(chat)[-1].options.model == "sonnet"
    assert env.sessions.get(chat).record.model == "sonnet"


async def test_a_change_that_lands_while_connecting_leaves_a_coherent_record(bot_env):
    env = bot_env
    bot = await env.create(name="Ana", model="haiku")
    chat = bot.chat_session_id
    await env.sent(chat)
    await env.sessions.close_silently(chat)
    session = env.sessions.get(chat)
    session._connecting = True  # a process is being opened right now
    try:
        await env.service.update_settings(bot.id, {"model": "sonnet"})
    finally:
        session._connecting = False
    assert session.record.model == "haiku"  # the process being opened keeps what it read
    await env.sessions.send(chat, "de novo")
    assert session.record.model == "sonnet" and env.clients(chat)[-1].options.model == "sonnet"


async def test_opening_a_bot_chat_sends_no_option_changes(bot_env):
    env = bot_env
    env.set_preferences(new_session_mode="plan")
    bot = await env.create(name="Ana", model="haiku", effort="low")
    chat = bot.chat_session_id
    await env.sent(chat)
    await env.sessions.close_silently(chat)
    await env.sessions.send(chat, "de novo")
    for client in env.clients(chat):
        assert (client.model_calls, client.permission_mode_calls, client.effort_calls) == ([], [], [])
    assert env.clients(chat)[-1].options.permission_mode == "default"


async def test_what_the_person_changed_in_a_bot_chat_stays(bot_env):
    env = bot_env
    bot = await env.create(name="Ana", effort="low")
    chat = bot.chat_session_id
    await env.sent(chat)
    env.sessions.get(chat).save(effort="max")
    await env.sessions.close_silently(chat)
    await env.sessions.send(chat, "de novo")
    assert env.clients(chat)[-1].options.effort == "max"
    assert session_row(env, chat)["effort"] == "max"


async def test_plan_is_turned_into_default_before_the_process_opens(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    chat = bot.chat_session_id
    await env.sent(chat)
    env.sessions.get(chat).save(permission_mode="plan")
    await env.sessions.close_silently(chat)
    await env.sessions.send(chat, "de novo")
    client = env.clients(chat)[-1]
    assert client.options.permission_mode == "default" and client.permission_mode_calls == []
    assert session_row(env, chat)["permission_mode"] == "default"
    # Any other conversation may be in plan mode.
    plain = env.regular_session()
    env.sessions.get(plain).save(permission_mode="plan")
    await env.sessions.send(plain, "oi")
    assert env.clients(plain)[-1].options.permission_mode == "plan"


async def test_a_session_outside_the_bots_never_asks_the_service(bot_env, monkeypatch):
    env = bot_env
    await env.create(name="Ana")

    def forbidden(*args, **kwargs):
        raise AssertionError("a conversation outside the bots must not reach the service")

    monkeypatch.setattr(env.service, "system_prompt", forbidden)
    plain = env.regular_session()
    await env.sessions.send(plain, "oi")
    assert env.clients(plain)[0].options.system_prompt_append is None


async def test_the_preamble_of_a_bot_process_reads_the_database_once(bot_env, monkeypatch):
    import threading

    from claudio_maestro.bots import service as service_module

    env = bot_env
    bot = await env.create(name="Ana")
    await env.sent(bot.chat_session_id)
    # The end of the kickoff turn settles its requests in a thread after the chat reads as idle: wait for it,
    # so that no other open of the database falls inside the window below.
    async with asyncio.timeout(5):
        while env.sessions.get(bot.chat_session_id).state != "idle":
            await asyncio.sleep(0.02)
        await env.service.settled()
    opened = []
    real = service_module.db.connect
    me = threading.get_ident()

    def counting(path):
        # Only what the call below opens: it runs in this thread, and nothing else of the loop runs meanwhile.
        if threading.get_ident() == me:
            opened.append(path)
        return real(path)

    monkeypatch.setattr(service_module.db, "connect", counting)
    env.service.system_prompt(bot.chat_session_id)
    assert len(opened) == 1


async def test_a_session_summary_says_which_bot_it_belongs_to(bot_env):
    env = bot_env
    bot = await env.create(name="Ana", mascot="B1")
    summary = env.sessions.describe_record(env.sessions.read_record(bot.chat_session_id))
    assert summary["bot"] == {
        "id": bot.id, "name": "Ana", "mascot": "B1", "color": bot.color, "home": True,
        "closed": False, "first_run": True, "paused": False, "notifications": store.DEFAULT_NOTIFICATIONS,
    }
    side = env.sessions.create_session(
        projects_get(env, bot.project_id)
    )  # a side chat: same bot, not the Home Chat
    side_summary = env.sessions.describe_record(side)
    assert side_summary["bot"]["id"] == bot.id and side_summary["bot"]["home"] is False
    plain = env.sessions.read_record(env.regular_session())
    assert env.sessions.describe_record(plain)["bot"] is None


def projects_get(env, project_id):
    from claudio_maestro import projects

    return projects.get_project(env.conn(), project_id)


async def test_digest_skips_bot_sessions(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    plain = env.regular_session()
    listed = {s["session_id"]: s for s in env.sessions.list_sessions()}
    now = time.time()
    config = DigestConfig(enabled=True)
    for item in (listed[bot.chat_session_id], listed[plain]):
        item["last_activity_at"] = int(now - 60)
        item["created_at"] = int(now - 3600)
        item["state"] = "closed"
        item["display_state"] = "waiting"
    assert listed[bot.chat_session_id]["bot"]["id"] == bot.id
    assert not pre_eligible(listed[bot.chat_session_id], None, now - 5, config, now)
    assert pre_eligible(listed[plain], None, now - 5, config, now)
    # Nor does the closure check look at it.
    assert not closure_candidate(listed[bot.chat_session_id], config, now, automatic=False)
    assert closure_candidate(listed[plain], config, now, automatic=False)


async def test_start_makes_every_home_complete(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    home = bot_home_of(env, bot)
    (home / "AGENTS.md").unlink()
    (home / "bot.json").write_text("{}", encoding="utf-8")
    await env.service.start()
    assert (home / "AGENTS.md").read_text(encoding="utf-8").startswith("# Ana\n")
    assert json.loads((home / "bot.json").read_text(encoding="utf-8"))["id"] == bot.id


# --- Rename, pause, settings ----------------------------------------------------------------------


async def test_rename_updates_project_and_agents_md(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    renamed = await env.service.rename(bot.id, "  Bia ")
    assert renamed.name == "Bia"
    assert env.rows("SELECT name FROM projects WHERE id = ?", bot.project_id)[0]["name"] == "Bia"
    home = bot_home_of(env, bot)
    assert (home / "AGENTS.md").read_text(encoding="utf-8").startswith("# Bia\n")
    assert json.loads((home / "bot.json").read_text(encoding="utf-8"))["name"] == "Bia"
    assert bot_home_of(env, renamed) == home  # the folder keeps its name
    # The next open of a process says the new name.
    assert env.service.system_prompt(bot.chat_session_id).startswith(texts.OPENING.format(name="Bia"))


async def test_rename_refuses_a_taken_name_and_a_missing_bot(bot_env):
    env = bot_env
    await env.create(name="Ana")
    other = await env.create(name="Bia")
    assert (await refused(env.service.rename(other.id, "ANA"))).message == store.NAME_TAKEN
    assert (await refused(env.service.rename("bot_nope", "X"))).code == "bot_not_found"
    assert env.rows("SELECT name FROM projects WHERE id = ?", other.project_id)[0]["name"] == "Bia"


async def test_pause_and_resume(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    assert (await env.service.set_paused(bot.id, True)).paused
    assert store.get_bot(env.conn(), bot.id).paused
    assert not (await env.service.set_paused(bot.id, False)).paused
    assert (await refused(env.service.set_paused("bot_nope", True))).code == "bot_not_found"


async def test_disabled_bots_cannot_be_created_or_changed(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    with env.conn() as conn:
        store.save_bots_settings(conn, {"enabled": False})
    for call in (
        env.create(name="Bia"),
        env.service.rename(bot.id, "Bia"),
        env.service.set_paused(bot.id, True),
        env.service.update_settings(bot.id, {"color": "#ffffff"}),
    ):
        error = await refused(call)
        assert error.code == "bots_disabled" and "Ativar bots" in error.message
    assert env.rows("SELECT COUNT(*) AS n FROM bots")[0]["n"] == 1


async def test_update_with_only_a_routine_keeps_the_remembered_bot_current(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    updated = await env.service.update(bot.id, {"look_around": {"focus": "PRs"}, "tidy_up": {"every": "week"}})
    assert json.loads(updated.look_around) == {"focus": "PRs"}
    assert json.loads(updated.tidy_up) == {"every": "week"}
    assert env.service._by_project[bot.project_id].look_around == updated.look_around
    assert (await env.service.update_settings(bot.id, {"color": "#c9b8e8"})).look_around == updated.look_around
    refused = await refused_update(env.service, bot.id, {"look_around": {"every": "never"}})
    assert refused.code == "invalid_argument"


async def refused_update(service, bot_id, changes) -> BotError:
    return await refused(service.update(bot_id, changes))


async def test_set_look_around_gives_the_before_and_the_after(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    saved, before, after = await env.service.set_look_around(bot.id, {"on": False, "focus": "x"})
    assert before == {"on": True, "every": "every-4h", "weekdaysOnly": True, "focus": ""}
    assert after == {"on": False, "every": "every-4h", "weekdaysOnly": True, "focus": "x"}
    assert saved.look_around == json.dumps({"on": False, "focus": "x"})
    _, again, _ = await env.service.set_look_around(bot.id, {})
    assert again == after


async def test_update_settings(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    notifications = {**store.DEFAULT_NOTIFICATIONS, "muted": True}
    changed = await env.service.update_settings(
        bot.id,
        {
            "mascot": "D1", "color": "#c9b8e8", "model": "opus", "effort": "max",
            "permission_mode": "acceptEdits", "notifications": notifications,
            "items_stale": "never", "sidebar_order": 3,
        },
    )
    assert (changed.mascot, changed.color, changed.model, changed.effort) == (
        "D1", "#c9b8e8", "opus", "max"
    )
    assert changed.permission_mode == "acceptEdits" and changed.notifications == notifications
    assert (changed.items_stale, changed.sidebar_order) == ("never", 3)
    # The color of the bot is the color of its hidden project; bot.json follows.
    assert env.rows("SELECT color FROM projects WHERE id = ?", bot.project_id)[0]["color"] == "#c9b8e8"
    info = json.loads((bot_home_of(env, bot) / "bot.json").read_text(encoding="utf-8"))
    assert (info["mascot"], info["color"]) == ("D1", "#c9b8e8")
    # null clears the choice ("igual às conversas").
    cleared = await env.service.update_settings(
        bot.id, {"model": None, "effort": None, "permission_mode": None, "sidebar_order": None}
    )
    assert (cleared.model, cleared.effort, cleared.permission_mode, cleared.sidebar_order) == (
        None, None, None, None
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"permission_mode": "plan"},
        {"permission_mode": "yolo"},
        {"items_stale": "4"},
        {"items_stale": 5},
        {"mascot": "S2"},
        {"color": "red"},
        {"model": "no way!"},
        {"effort": "huge"},
        {"notifications": {"muted": True}},
        {"sidebar_order": "1"},
        {"chat_session_id": "x"},
        {"name": "X"},
    ],
)
async def test_update_settings_refuses_bad_values(bot_env, changes):
    env = bot_env
    bot = await env.create(name="Ana")
    error = await refused(env.service.update_settings(bot.id, changes))
    assert error.code == "invalid_argument"
    assert store.get_bot(env.conn(), bot.id) == bot


async def test_a_retired_mascot_stays_for_the_bot_that_has_it(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    with env.conn() as conn:
        conn.execute("UPDATE bots SET mascot = 'S2' WHERE id = ?", (bot.id,))
    kept = await env.service.update_settings(bot.id, {"mascot": "S2", "color": "#ffffff"})
    assert kept.mascot == "S2"


# --- Delete ---------------------------------------------------------------------------------------


async def test_delete_keeps_folder(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    chat = bot.chat_session_id
    await env.sent(chat)
    side = env.sessions.create_session(projects_get(env, bot.project_id))
    home = bot_home_of(env, bot)
    # A Run the Home Chat coordinates, and one a conversation outside the bot coordinates.
    outside = env.regular_session()
    with env.conn() as conn:
        insert_run(conn, "run_mine", coordinator_session_id=chat)
        insert_run(conn, "run_theirs", coordinator_session_id=outside)

    await env.service.delete(bot.id)

    assert home.is_dir() and (home / "SOUL.md").is_file()
    assert env.rows("SELECT * FROM bots") == []
    assert env.rows("SELECT * FROM projects WHERE id = ?", bot.project_id) == []
    assert env.rows("SELECT * FROM sessions WHERE session_id IN (?, ?)", chat, side.session_id) == []
    assert env.clients(chat)[0].closed
    runs = {r["id"]: r for r in env.rows("SELECT * FROM orch_runs")}
    assert runs["run_mine"]["retired_at"] is not None and runs["run_theirs"]["retired_at"] is None
    assert env.service.system_prompt(chat) is None
    assert env.sessions.describe_record(env.sessions.read_record(outside))["bot"] is None
    assert env.changes >= 1


async def test_delete_unknown_bot(bot_env):
    env = bot_env
    assert (await refused(env.service.delete("bot_nope"))).code == "bot_not_found"


async def test_delete_works_with_the_bots_turned_off(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    with env.conn() as conn:
        store.save_bots_settings(conn, {"enabled": False})
    await env.service.delete(bot.id)
    assert env.rows("SELECT * FROM bots") == []


async def test_require_enabled(bot_env):
    env = bot_env
    env.service.require_enabled()
    with env.conn() as conn:
        store.save_bots_settings(conn, {"enabled": False})
    with pytest.raises(BotError) as caught:
        env.service.require_enabled()
    assert caught.value.code == "bots_disabled"
    assert caught.value.message == (
        'Os bots estão desligados em Preferências → Bots. Ligue "Ativar bots" lá para criar ou usar um bot.'
    )


# --- Delete, with a conversation that comes back in the middle -------------------------------------


def wrap_first_close(env, then):
    """`close_project` of the sessions, run as it is and followed by `then()` the first time only."""
    original = env.sessions.close_project
    calls = []

    async def close_project(project_id):
        await original(project_id)
        calls.append(project_id)
        if len(calls) == 1:
            await then()

    env.sessions.close_project = close_project
    return calls


async def test_delete_retires_the_runs_before_closing_the_processes(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    with env.conn() as conn:
        insert_run(conn, "run_mine", coordinator_session_id=bot.chat_session_id)
    seen = []
    original = env.sessions.close_project

    async def close_project(project_id):
        seen.append(env.rows("SELECT retired_at FROM orch_runs WHERE id = 'run_mine'")[0]["retired_at"])
        await original(project_id)

    env.sessions.close_project = close_project
    await env.service.delete(bot.id)
    assert seen and all(value is not None for value in seen)


async def test_a_send_in_the_middle_of_a_delete_leaves_no_process_behind(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    chat = bot.chat_session_id
    await env.sent(chat)
    outcome = []

    async def late_send():
        try:
            await env.sessions.send(chat, "tarde demais")
        except Exception as error:
            outcome.append(error)

    wrap_first_close(env, late_send)
    await env.service.delete(bot.id)
    # The guard refused the late message: a conversation of a bot being removed is not served.
    assert len(outcome) == 1 and "não encontrada" in str(outcome[0])
    assert chat not in env.sessions.active_ids()
    assert all(client.closed for client in env.clients(chat))


async def test_a_second_close_catches_what_slipped_past_the_guard(bot_env, monkeypatch):
    env = bot_env
    bot = await env.create(name="Ana")
    chat = bot.chat_session_id
    await env.sent(chat)
    await env.sessions.close_silently(chat)
    # Without the guard, the late message opens a process before the rows are gone.
    monkeypatch.setattr(env.sessions, "begin_project_removal", lambda project_id: None)

    async def late_send():
        await env.sessions.send(chat, "tarde demais")

    wrap_first_close(env, late_send)
    await env.service.delete(bot.id)
    assert len(env.clients(chat)) == 2 and env.clients(chat)[-1].sent
    assert chat not in env.sessions.active_ids()
    assert all(client.closed for client in env.clients(chat))


async def test_a_failed_delete_lifts_the_guard(bot_env, monkeypatch):
    env = bot_env
    bot = await env.create(name="Ana")
    chat = bot.chat_session_id

    def boom(bot):
        raise RuntimeError("banco indisponível")

    monkeypatch.setattr(env.service, "_forget", boom)
    with pytest.raises(RuntimeError):
        await env.service.delete(bot.id)
    await env.sessions.send(chat, "ainda aqui")
    assert "ainda aqui" in [botnotes.split(m)[0] for m in await env.sent(chat, 1)]


# --- Names taken at the same time, and the folder of a bot -------------------------------------------


async def test_two_creates_with_the_same_name_give_one_bot_and_one_refusal(bot_env):
    env = bot_env
    results = await asyncio.gather(
        env.create(name="Ana"), env.create(name="ana"), return_exceptions=True
    )
    bots = [r for r in results if not isinstance(r, Exception)]
    errors = [r for r in results if isinstance(r, Exception)]
    assert len(bots) == 1 and len(errors) == 1
    assert isinstance(errors[0], BotError) and errors[0].message == store.NAME_TAKEN
    assert len(env.rows("SELECT * FROM bots")) == 1
    assert len(env.rows("SELECT * FROM projects WHERE kind = 'bot'")) == 1
    # The loser's folder does not stay behind.
    assert len(list((env.data_dir / "bots").iterdir())) == 1


async def test_a_name_taken_after_the_first_check_is_still_a_bot_error(bot_env, monkeypatch):
    env = bot_env
    await env.create(name="Ana")
    monkeypatch.setattr(env.service, "_name_taken", lambda conn, name: False)
    error = await refused(env.create(name="Ana"))
    assert error.code == "invalid_argument" and error.message == store.NAME_TAKEN
    assert len(env.rows("SELECT * FROM bots")) == 1
    assert len(list((env.data_dir / "bots").iterdir())) == 1


async def test_home_of_stays_inside_the_bots_folder(bot_env):
    import dataclasses

    env = bot_env
    bot = await env.create(name="Ana")
    assert env.service.home_of(bot) == env.data_dir / "bots" / bot.folder
    for folder in ("../escape", "/etc", "a/b", "..", ""):
        error = None
        try:
            env.service.home_of(dataclasses.replace(bot, folder=folder))
        except BotError as caught:
            error = caught
        assert error is not None and error.code == "invalid_argument", folder


# --- Plan mode never reaches a bot's chat; bots run on Claude only -----------------------------------


async def test_a_bot_chat_refuses_the_plan_mode_by_hand(bot_env):
    from claudio_maestro.sessions import InvalidDecisionError

    env = bot_env
    bot = await env.create(name="Ana")
    chat = bot.chat_session_id
    with pytest.raises(InvalidDecisionError) as caught:
        await env.sessions.get(chat).set_options(permission_mode="plan")
    assert str(caught.value) == "Chats de bot não usam o modo de planejamento."
    assert session_row(env, chat)["permission_mode"] != "plan"
    with pytest.raises(InvalidDecisionError):
        await env.sessions.update(chat, permission_mode="plan")
    plain = env.regular_session()
    assert await env.sessions.get(plain).set_options(permission_mode="plan")


async def test_enter_plan_mode_is_taken_away_from_bot_sessions_only(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    chat = bot.chat_session_id
    await env.sent(chat)
    assert "EnterPlanMode" in env.clients(chat)[0].options.disallowed_tools
    assert env.sessions._deny_tools(chat) == ["EnterPlanMode"]
    refusal = env.sessions._deny_question(chat, "EnterPlanMode")
    assert refusal and "bot" in refusal
    assert env.sessions._deny_question(chat, "AskUserQuestion") is None  # a bot may ask its owner
    plain = env.regular_session()
    await env.sessions.send(plain, "oi")
    assert "EnterPlanMode" not in env.clients(plain)[0].options.disallowed_tools
    assert env.sessions._deny_question(plain, "EnterPlanMode") is None


async def test_the_orchestrations_tool_denial_still_works_beside_the_bots(bot_env):
    env = bot_env
    env.sessions.add_tool_denial(lambda session_id: ["AskUserQuestion"])
    bot = await env.create(name="Ana")
    await env.sent(bot.chat_session_id)
    denied = env.clients(bot.chat_session_id)[0].options.disallowed_tools
    assert "EnterPlanMode" in denied and "AskUserQuestion" in denied


async def test_a_bot_project_takes_claude_sessions_only(bot_env):
    from claudio_maestro.sessions import InvalidDecisionError

    env = bot_env
    bot = await env.create(name="Ana")
    project = projects_get(env, bot.project_id)
    for provider in ("codex", "kimi", "outro"):
        with pytest.raises(InvalidDecisionError) as caught:
            env.sessions.create_session(project, provider=provider)
        assert str(caught.value) == "Chats de bot só rodam no Claude."
    assert len(env.rows("SELECT * FROM sessions WHERE project_id = ?", bot.project_id)) == 1


async def test_a_second_delete_of_the_same_bot_is_refused_while_the_first_runs(bot_env):
    env = bot_env
    bot = await env.create(name="Ana")
    reached, release = asyncio.Event(), asyncio.Event()
    original = env.sessions.close_project

    async def slow_close(project_id):
        reached.set()
        await release.wait()
        await original(project_id)

    env.sessions.close_project = slow_close
    first = asyncio.create_task(env.service.delete(bot.id))
    await asyncio.wait_for(reached.wait(), 3)
    error = await refused(env.service.delete(bot.id))
    assert error.code == "bot_not_found"
    release.set()
    await first
    assert env.rows("SELECT * FROM bots") == []
    assert env.sessions._removing_projects == {}


async def test_the_removal_guard_is_a_counter(bot_env):
    env = bot_env
    env.sessions.begin_project_removal(7)
    env.sessions.begin_project_removal(7)
    env.sessions.end_project_removal(7)
    assert env.sessions._removing_projects == {7: 1}
    env.sessions.end_project_removal(7)
    assert env.sessions._removing_projects == {}
