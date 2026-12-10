"""What the person does to a bot's soul, memory and skills: the files, the version of the soul, and the
memory edits that must not be undone by the end of a turn (the snapshot, the history, the forgotten
lines). Real conversations on a scripted fake agent."""

import asyncio
import itertools
import time
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest

from claudio_maestro import sessions
from claudio_maestro.agent.fake import text_turn
from claudio_maestro.bots import home as bot_home
from claudio_maestro.bots import home_edit, memory, store, texts, turn_context, turns
from claudio_maestro.bots.errors import BotError

pytestmark = pytest.mark.anyio

FACT = "- 2026-12-08 usa respostas curtas"
OTHER = "- 2026-12-07 gosta de café"


@pytest.fixture(autouse=True)
def ticking_clock(monkeypatch):
    ticks = itertools.count(int(time.time()) + 1000)
    monkeypatch.setattr(sessions, "_now", lambda: next(ticks))


def memory_with(*lines: str) -> str:
    return bot_home.MEMORY_SEED + "".join(f"{line}\n" for line in lines)


async def wait_idle(env, chat):
    async with asyncio.timeout(5):
        while env.sessions.get(chat).state != "idle" or env.sessions.get(chat).pending_turns:
            await asyncio.sleep(0.02)
        await env.service.settled()


async def ready_bot(env, name="Ada"):
    bot = await env.create(name=name)
    chat = bot.chat_session_id
    await env.sent(chat)
    await wait_idle(env, chat)
    with closing(env.conn()) as conn:
        store.update_bot(conn, bot.id, first_run=False)
        return store.get_bot(conn, bot.id)


def memory_path(env, bot) -> Path:
    return env.service.home_of(bot) / "MEMORY.md"


def memory_text(env, bot) -> str:
    return memory_path(env, bot).read_text(encoding="utf-8")


def history(env, bot) -> list[dict]:
    with closing(env.conn()) as conn:
        return memory.list_history(conn, bot.id)


# --- The soul ---------------------------------------------------------------------------------------


def test_soul_version_is_the_first_16_hex_of_the_sha256_of_the_bytes(tmp_path):
    home = tmp_path / "bot"
    home.mkdir()
    text, version = home_edit.read_soul(home)
    # A file that is not there is empty, with the version of no bytes.
    assert (text, version) == ("", "e3b0c44298fc1c14")
    (home / "SOUL.md").write_bytes("# Ana\n\nOlá, ação.\n".encode())
    text, version = home_edit.read_soul(home)
    assert text == "# Ana\n\nOlá, ação.\n"
    assert version == home_edit.version_of("# Ana\n\nOlá, ação.\n".encode())
    assert len(version) == 16


def test_write_soul_checks_the_version_and_returns_the_disk_on_conflict(tmp_path):
    home = tmp_path / "bot"
    home.mkdir()
    (home / "SOUL.md").write_text("# Ana\n\nUm.\n", encoding="utf-8")
    _, version = home_edit.read_soul(home)
    saved = home_edit.write_soul(home, "# Ana\n\nDois.\n", version)
    assert saved == ("# Ana\n\nDois.\n", home_edit.version_of(b"# Ana\n\nDois.\n"))
    assert (home / "SOUL.md").read_text(encoding="utf-8") == "# Ana\n\nDois.\n"
    with pytest.raises(BotError) as caught:
        home_edit.write_soul(home, "# Ana\n\nTrês.\n", version)
    assert caught.value.code == "soul_conflict"
    assert caught.value.data["disk"] == {"text": "# Ana\n\nDois.\n", "version": saved[1]}
    assert (home / "SOUL.md").read_text(encoding="utf-8") == "# Ana\n\nDois.\n"


def test_write_soul_refuses_a_link(tmp_path):
    home = tmp_path / "bot"
    home.mkdir()
    outside = tmp_path / "fora.md"
    outside.write_text("x", encoding="utf-8")
    (home / "SOUL.md").symlink_to(outside)
    _, version = home_edit.read_soul(home)
    with pytest.raises(BotError) as caught:
        home_edit.write_soul(home, "y", version)
    assert caught.value.code == "invalid_argument"
    assert outside.read_text(encoding="utf-8") == "x"


# --- The memory as the person reads it -----------------------------------------------------------------


def test_memory_view_lists_facts_sources_lines_and_topics(tmp_path):
    home = tmp_path / "bot"
    (home / "memory").mkdir(parents=True)
    (home / "memory" / "b.md").write_text("b", encoding="utf-8")
    (home / "memory" / "a.md").write_text("a", encoding="utf-8")
    (home / "memory" / "nota.txt").write_text("x", encoding="utf-8")
    (home / "MEMORY.md").write_text(
        memory_with(FACT + " · from: outro agente", OTHER), encoding="utf-8"
    )
    view = home_edit.memory_view(home)
    assert view["facts"] == [
        {"line": FACT + " · from: outro agente", "text": "2026-12-08 usa respostas curtas",
         "source": "outro agente"},
        {"line": OTHER, "text": "2026-12-07 gosta de café", "source": None},
    ]
    assert view["cap"] == 200
    assert view["lines"] == len(memory_with(FACT, OTHER).splitlines())
    assert view["topics"] == [
        {"name": "a.md", "path": str(home / "memory" / "a.md")},
        {"name": "b.md", "path": str(home / "memory" / "b.md")},
    ]
    assert view["path"] == str(home / "MEMORY.md")


def test_add_fact_refuses_past_the_cap():
    lines = "".join(f"- 2026-01-01 f{n}\n" for n in range(memory.CAP))
    with pytest.raises(BotError) as caught:
        memory.add_fact(lines, "mais um", date(2026, 12, 10))
    assert caught.value.code == "bot_memory_full"
    assert memory.add_fact(lines[: lines.rindex("- ")], "cabe", date(2026, 12, 10)).startswith(
        "- 2026-12-10 cabe\n"
    )


def test_apply_change_is_tolerant():
    base = "# T\n- a\n- b · from: x\n"
    change = memory.Change(added=["- c"], removed=["- b", "- sumiu"])
    assert memory.apply_change(base, change) == "# T\n- c\n- a\n"
    # An added fact the text already has is not doubled.
    assert memory.apply_change("- a\n", memory.Change(added=["- a"], removed=[])) == "- a\n"


# --- Skills ---------------------------------------------------------------------------------------------


def test_own_skills_are_the_admitted_ones_by_name(tmp_path):
    home = tmp_path / "bot"
    skills = home / "skills"
    for folder, name, description in (
        ("zeta", "Zeta", "faz z"), ("alfa", "alfa", "faz a"), ("sem-descricao", "x", ""),
    ):
        (skills / folder).mkdir(parents=True)
        body = f"---\nname: {name}\ndescription: {description}\n---\n"
        (skills / folder / "SKILL.md").write_text(body, encoding="utf-8")
    (skills / "sem-skill-md").mkdir()
    (home / "outras").mkdir()
    outside = tmp_path / "fora"
    outside.mkdir()
    (outside / "SKILL.md").write_text("---\nname: f\ndescription: d\n---\n", encoding="utf-8")
    (skills / "link").symlink_to(outside)
    assert home_edit.own_skills(home) == [
        {"name": "alfa", "description": "faz a", "path": str(skills / "alfa")},
        {"name": "Zeta", "description": "faz z", "path": str(skills / "zeta")},
    ]
    assert home_edit.own_skills(tmp_path / "nada") == []


# --- Memory edits against the end of a turn ---------------------------------------------------------------


async def test_remember_edit_forget_write_history_as_person(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    service = env.service
    view = await asyncio.to_thread(service.person_remember, bot.id, "usa respostas curtas")
    today = date.fromtimestamp(service.clock()).isoformat()
    line = f"- {today} usa respostas curtas"
    assert [fact["line"] for fact in view["facts"]] == [line]
    assert memory_text(env, bot) == memory_with(line)
    view = await asyncio.to_thread(service.person_edit_fact, bot.id, line, "usa respostas longas")
    edited = "- usa respostas longas"
    assert [fact["line"] for fact in view["facts"]] == [edited]
    view = await asyncio.to_thread(service.person_forget, bot.id, edited)
    assert view["facts"] == []
    assert memory_text(env, bot) == memory_with()
    rows = history(env, bot)
    assert [row["author"] for row in rows[:3]] == [{"kind": "person"}] * 3
    assert [(row["added"], row["removed"]) for row in rows[:3]] == [
        ([], [edited]), ([edited], [line]), ([line], []),
    ]
    assert all(row["files"] == ["MEMORY.md"] and row["session_id"] is None for row in rows[:3])


async def test_person_forget_is_not_restored(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    service = env.service
    path = memory_path(env, bot)
    path.write_text(memory_with(FACT, OTHER), encoding="utf-8")
    # The Maestro last saw the file with both lines.
    with closing(env.conn()) as conn:
        conn.execute(
            "UPDATE bots SET memory_snapshot = ? WHERE id = ?", (memory_with(FACT, OTHER), bot.id)
        )
    seen: dict = {}

    def script(content):
        # A turn of the chat is open (the fake agent has not recorded its own yet) when the person
        # forgets the line.
        with closing(env.conn()) as conn:
            turns.open_turn(conn, chat, turns.start_of("owner", memory_with(FACT, OTHER), None), 1.0)
        service.person_forget(bot.id, FACT)
        with closing(env.conn()) as conn:
            seen["forgotten"] = turn_context.forgotten_lines(conn, chat)
        return text_turn("s", "ok")

    env.factory.script = script
    for client in env.factory.clients:
        client.script = script
    await env.sessions.send(chat, "oi")
    await wait_idle(env, chat)
    assert seen["forgotten"] == [FACT]
    assert memory_text(env, bot) == memory_with(OTHER)
    with closing(env.conn()) as conn:
        assert turn_context.forgotten_lines(conn, chat) == []
        assert store.get_bot(conn, bot.id).memory_snapshot == memory_with(OTHER)
    # One entry, the person's; the end of the turn found nothing to add to it.
    rows = history(env, bot)
    assert [(row["author"], row["removed"]) for row in rows if row["removed"]] == [
        ({"kind": "person"}, [FACT]),
    ]


async def test_a_line_the_person_forgot_stays_out_even_without_a_snapshot(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    chat = bot.chat_session_id
    path = memory_path(env, bot)
    path.write_text(memory_with(FACT, OTHER), encoding="utf-8")
    with closing(env.conn()) as conn:
        conn.execute("UPDATE bots SET memory_snapshot = NULL WHERE id = ?", (bot.id,))

    def script(content):
        env.service.person_forget(bot.id, FACT)
        return text_turn("s", "ok")

    env.factory.script = script
    for client in env.factory.clients:
        client.script = script
    await env.sessions.send(chat, "oi")
    await wait_idle(env, chat)
    assert memory_text(env, bot) == memory_with(OTHER)


async def test_the_next_turn_hears_of_the_persons_edit(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    await asyncio.to_thread(env.service.person_remember, bot.id, "gosta de café")
    notes = env.service.turn_notes(bot.chat_session_id, True)
    assert texts.MEMORY_DIFF_HEAD in notes
    assert "gosta de café" in notes


async def test_remember_refusals_keep_the_file(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    service = env.service
    await asyncio.to_thread(service.person_remember, bot.id, "um fato")
    before = memory_text(env, bot)
    for text, code in (
        ("   ", "bot_memory_no_fact"), ("- ", "bot_memory_no_fact"),
        ("UM  FATO", "bot_memory_duplicate"),
    ):
        with pytest.raises(BotError) as caught:
            await asyncio.to_thread(service.person_remember, bot.id, text)
        assert caught.value.code == code
        assert memory_text(env, bot) == before
    # Up to the cap: the 200th line is accepted, the next is refused.
    (memory_path(env, bot)).write_text(
        "".join(f"- 2026-01-01 f{n}\n" for n in range(memory.CAP - 1)), encoding="utf-8"
    )
    await asyncio.to_thread(service.person_remember, bot.id, "a ducentésima")
    full = memory_text(env, bot)
    with pytest.raises(BotError) as caught:
        await asyncio.to_thread(service.person_remember, bot.id, "a que passa")
    assert caught.value.code == "bot_memory_full"
    assert memory_text(env, bot) == full
    assert len(history(env, bot)) == 2


async def test_a_fact_that_is_gone_is_refused_for_edit_and_forget(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    service = env.service
    memory_path(env, bot).write_text(memory_with(OTHER), encoding="utf-8")
    for call in (
        lambda: service.person_edit_fact(bot.id, FACT, "novo"),
        lambda: service.person_forget(bot.id, FACT),
    ):
        with pytest.raises(BotError) as caught:
            await asyncio.to_thread(call)
        assert caught.value.code == "memory_fact_gone"
        assert caught.value.message == texts.MEMORY_FACT_GONE
    assert memory_text(env, bot) == memory_with(OTHER)


async def test_undo_puts_back_and_keeps_the_end_of_a_turn_from_undoing_it(bot_env):
    env = bot_env
    bot = await ready_bot(env)
    service = env.service
    await asyncio.to_thread(service.person_remember, bot.id, "um fato")
    entry = history(env, bot)[0]
    view = await asyncio.to_thread(service.person_undo, bot.id, entry["id"])
    assert view["facts"] == []
    assert memory_text(env, bot) == memory_with()
    # The snapshot lost the line too: a turn that ends now does not bring it back.
    env.factory.script = lambda content: text_turn("s", "ok")
    for client in env.factory.clients:
        client.script = env.factory.script
    await env.sessions.send(bot.chat_session_id, "oi")
    await wait_idle(env, bot.chat_session_id)
    assert memory_text(env, bot) == memory_with()
    with pytest.raises(BotError) as caught:
        await asyncio.to_thread(service.person_undo, bot.id, entry["id"])
    assert caught.value.code == "bot_memory_undo_stale"
    with pytest.raises(BotError) as caught:
        await asyncio.to_thread(service.person_undo, bot.id, 999_999)
    assert caught.value.code == "bot_memory_history_not_found"


async def test_a_memory_that_is_a_link_is_left_alone(bot_env, tmp_path):
    env = bot_env
    bot = await ready_bot(env)
    target = tmp_path / "fora.md"
    target.write_text("# fora\n", encoding="utf-8")
    path = memory_path(env, bot)
    path.unlink()
    path.symlink_to(target)
    with pytest.raises(BotError) as caught:
        await asyncio.to_thread(env.service.person_remember, bot.id, "um fato")
    assert caught.value.code == "invalid_argument"
    assert target.read_text(encoding="utf-8") == "# fora\n"


def test_own_skills_of_a_folder_that_cannot_be_read_is_empty(tmp_path):
    home = tmp_path / "bot"
    (home / "skills").mkdir(parents=True)
    (home / "skills").chmod(0o000)
    try:
        assert home_edit.own_skills(home) == []
    finally:
        (home / "skills").chmod(0o700)
