"""`maestro bot look-around set` against a real runtime socket, with the bot service on a scripted fake agent:
what changes, the line the chat shows, what is printed, the refusals and the `--json` answer."""

import json
from contextlib import closing

import pytest
from bots.conftest import bot_env  # noqa: F401
from bots.test_rpc import ready_bot
from test_maestro_cli_bots import as_session, cli, server  # noqa: F401

from claudio_maestro.bots import items_texts, look_config, look_texts, store
from claudio_maestro.bots import routines_store as routines
from claudio_maestro.conversation import NoticeItem
from claudio_maestro.runtime_rpc import ENV_SESSION_TOKEN

pytestmark = pytest.mark.anyio

DEFAULT = {"on": True, "every": "every-4h", "weekdaysOnly": True, "focus": ""}


def look_of(env, bot) -> dict:
    with closing(env.conn()) as conn:
        fresh = store.get_bot(conn, bot.id)
    return routines.look_config(fresh)


def stored_of(env, bot) -> dict:
    with closing(env.conn()) as conn:
        raw = store.get_bot(conn, bot.id).look_around
    return json.loads(raw) if raw else {}


def lines_of(env, chat: str) -> list[str]:
    return [
        item.text for item in env.sessions.get(chat).builder.items
        if isinstance(item, NoticeItem) and item.level == "info" and item.text.startswith("Look around")
    ]


async def test_off_from_the_chat_of_the_bot_changes_the_bot_and_writes_the_line(
    server, bot_env, monkeypatch, capsys,  # noqa: F811
):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    bea = await ready_bot(env, "Bea")
    as_session(monkeypatch, env, ana.chat_session_id)
    assert await cli("bot", "look-around", "set", "--off") == 0
    assert capsys.readouterr().out.strip() == look_texts.LOOK_CHANGE_OFF == "Look around desligado"
    assert look_of(env, ana)["on"] is False
    assert look_of(env, bea) == DEFAULT
    assert lines_of(env, ana.chat_session_id) == ["Look around desligado"]
    assert lines_of(env, bea.chat_session_id) == []
    assert await cli("bot", "look-around", "set", "--on") == 0
    assert capsys.readouterr().out.strip() == "Look around ligado"
    after = look_of(env, ana)
    assert after["on"] is True and isinstance(after["since"], int)
    assert lines_of(env, ana.chat_session_id) == ["Look around desligado", "Look around ligado"]


async def test_the_flags_change_only_those_fields(server, bot_env, monkeypatch, capsys):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    as_session(monkeypatch, env, ana.chat_session_id)
    assert await cli("bot", "look-around", "set", "--every", "every-2h", "--every-day", "--focus", "PRs") == 0
    line = "Look around alterado: procura: PRs; A cada 2 horas, das 8h às 20h, todo dia"
    assert capsys.readouterr().out.strip() == line
    assert look_of(env, ana) == {"on": True, "every": "every-2h", "weekdaysOnly": False, "focus": "PRs"}
    assert stored_of(env, ana) == {"every": "every-2h", "weekdaysOnly": False, "focus": "PRs"}
    assert lines_of(env, ana.chat_session_id) == [line]
    # `--focus` with no value, and `--focus ""`, clear it; `--weekdays-only` goes back to the weekdays.
    assert await cli("bot", "look-around", "set", "--focus") == 0
    assert capsys.readouterr().out.strip() == "Look around alterado: procura qualquer coisa que espere por você"
    assert look_of(env, ana)["focus"] == ""
    assert await cli("bot", "look-around", "set", "--focus", "x", "--weekdays-only") == 0
    capsys.readouterr()
    assert await cli("bot", "look-around", "set", "--focus", "") == 0
    assert look_of(env, ana) == {"on": True, "every": "every-2h", "weekdaysOnly": True, "focus": ""}
    capsys.readouterr()
    # Nothing to change: said so.
    assert await cli("bot", "look-around", "set", "--every", "every-2h") == 0
    assert capsys.readouterr().out.strip() == "Look around sem mudança"


async def test_json_answer(server, bot_env, monkeypatch, capsys):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    as_session(monkeypatch, env, ana.chat_session_id)
    assert await cli("--json", "bot", "look-around", "set", "--every", "mornings") == 0
    result = json.loads(capsys.readouterr().out)["result"]
    assert result == {
        "bot": "Ana",
        "change": "Look around alterado: Toda manhã, às 8h, dias úteis",
    }


async def test_a_focus_of_501_characters_is_refused_and_500_is_not(
    server, bot_env, monkeypatch, capsys,  # noqa: F811
):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    as_session(monkeypatch, env, ana.chat_session_id)
    assert await cli("bot", "look-around", "set", "--focus", "x" * 501) == 1
    assert capsys.readouterr().err.strip() == f"erro: invalid_argument: {look_texts.LOOK_SET_FOCUS_LONG}"
    assert look_of(env, ana) == DEFAULT and lines_of(env, ana.chat_session_id) == []
    assert await cli("bot", "look-around", "set", "--focus", "x" * 500) == 0
    assert look_of(env, ana)["focus"] == "x" * 500


async def test_an_every_that_is_no_preset_is_refused(server, bot_env, monkeypatch, capsys):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    as_session(monkeypatch, env, ana.chat_session_id)
    assert await cli("bot", "look-around", "set", "--every", "never") == 1
    assert capsys.readouterr().err.strip() == f"erro: invalid_argument: {look_texts.LOOK_SET_EVERY_VALUES}"
    assert look_of(env, ana) == DEFAULT


async def test_the_pairs_of_flags_that_exclude_each_other(server, bot_env, monkeypatch, capsys):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    as_session(monkeypatch, env, ana.chat_session_id)
    assert await cli("bot", "look-around", "set", "--on", "--off") == 2
    assert look_texts.LOOK_SET_ON_AND_OFF in capsys.readouterr().err
    assert await cli("bot", "look-around", "set", "--weekdays-only", "--every-day") == 2
    assert look_texts.LOOK_SET_WEEKDAYS_AND_EVERY_DAY in capsys.readouterr().err
    assert look_of(env, ana) == DEFAULT


async def test_a_chat_of_another_bot_is_refused(server, bot_env, monkeypatch, capsys):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    bea = await ready_bot(env, "Bea")
    as_session(monkeypatch, env, ana.chat_session_id)
    assert await cli("bot", "look-around", "set", "--bot", "Bea", "--off") == 1
    assert capsys.readouterr().err.strip() == f"erro: forbidden: {look_config.SET_FORBIDDEN}"
    assert look_of(env, bea) == DEFAULT and lines_of(env, bea.chat_session_id) == []
    # Naming itself is the same as naming nothing.
    assert await cli("bot", "look-around", "set", "--bot", "ana", "--off") == 0
    assert look_of(env, ana)["on"] is False
    # A conversation that is no bot's has no bot to change either.
    as_session(monkeypatch, env, env.regular_session())
    assert await cli("bot", "look-around", "set", "--bot", "Bea", "--off") == 1
    assert "forbidden" in capsys.readouterr().err.splitlines()[-1]
    assert look_of(env, bea) == DEFAULT


async def test_the_person_names_the_bot_and_no_line_is_written(server, bot_env, monkeypatch, capsys):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    monkeypatch.delenv(ENV_SESSION_TOKEN, raising=False)
    assert await cli("bot", "look-around", "set", "--off") == 1
    assert capsys.readouterr().err.strip() == f"erro: invalid_argument: {items_texts.READ_NEEDS_BOT}"
    assert await cli("bot", "look-around", "set", "--bot", "Nina", "--off") == 1
    assert "bot_not_found" in capsys.readouterr().err
    assert await cli("bot", "look-around", "set", "--bot", "Ana", "--off") == 0
    assert capsys.readouterr().out.strip() == "Look around desligado"
    assert look_of(env, ana)["on"] is False
    assert lines_of(env, ana.chat_session_id) == []


def test_it_is_left_out_of_the_help_and_has_its_own_help(capsys):
    from claudio_maestro.bots import texts
    from claudio_maestro.maestro_cli.__main__ import main

    with pytest.raises(SystemExit):
        main(["bot", "--help"])
    assert "look-around" not in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main(["bot", "look-around", "set", "--help"])
    out = " ".join(capsys.readouterr().out.split())
    assert texts.CLI_LOOK_SET_HELP in out
    for note in texts.CLI_LOOK_SET_NOTES:
        assert " ".join(note.split()) in out
    for flag, text in texts.CLI_LOOK_SET_FLAG_HELP.items():
        assert f"--{flag}" in out and " ".join(text.split()) in out
