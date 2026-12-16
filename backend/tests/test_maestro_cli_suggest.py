"""`maestro bot suggest` against a real runtime socket, with the bot service on a scripted fake agent: from a Look
around it adds a suggestion for the owner and prints `Sugerido: <título>`; from any other conversation it is refused;
the sixth in a run is refused; and the command is left out of the help of `maestro bot`."""

import json
from contextlib import closing

import pytest
from bots.conftest import bot_env  # noqa: F401
from bots.test_rpc import ready_bot
from test_maestro_cli_bots import as_session, cli, server  # noqa: F401

from claudio_maestro import db
from claudio_maestro.bots import chats, look_texts, store, texts
from claudio_maestro.bots import routines_store as routines
from claudio_maestro.runtime_rpc import ENV_SESSION_TOKEN

pytestmark = pytest.mark.anyio

NOW = 1_797_231_600_000
SECRET = "sk-abcdefghijklmnopqrstuvwxyz"


def look_session(env, bot) -> str:
    """A Look around of the bot that is going: its hidden conversation and its open run."""
    with closing(env.conn()) as conn, db.transaction(conn):
        fresh = store.get_bot(conn, bot.id)
        record = chats.create_background_session(env.service, conn, fresh, "look", look_texts.LOOK_SESSION_TITLE)
        routines.begin_background_run(conn, bot.id, "look", record.session_id, scheduled=False, now=NOW)
    return record.session_id


def listed(env, bot) -> list[dict]:
    with closing(env.conn()) as conn:
        return routines.suggestions(conn, bot.id)


async def test_a_look_adds_a_suggestion_and_prints_it(server, bot_env, monkeypatch, capsys):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    as_session(monkeypatch, env, look_session(env, ana))
    before = env.changes
    code = await cli(
        "bot", "suggest", "--title", "Revisar o PR 12", "--why", "Está esperando há 2 dias",
        "--ask", "Revise o PR 12 do repo", "--link", "https://github.com/acme/repo/pull/12",
    )
    assert code == 0
    assert capsys.readouterr().out.strip() == "Sugerido: Revisar o PR 12" == look_texts.SUGGESTED.format(
        title="Revisar o PR 12")
    [row] = listed(env, ana)
    assert (row["title"], row["why"], row["ask"], row["status"], row["source"]) == (
        "Revisar o PR 12", "Está esperando há 2 dias", "Revise o PR 12 do repo", "open", "github")
    assert row["link"] == "https://github.com/acme/repo/pull/12"
    # The screens are told the list changed.
    assert env.changes > before


async def test_json_answer(server, bot_env, monkeypatch, capsys):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    as_session(monkeypatch, env, look_session(env, ana))
    assert await cli("--json", "bot", "suggest", "--title", "T", "--why", "W", "--ask", "A") == 0
    result = json.loads(capsys.readouterr().out)["result"]
    [row] = listed(env, ana)
    assert result == {"suggestion": {"id": row["id"], "title": "T"}}


async def test_a_common_chat_is_refused(server, bot_env, monkeypatch, capsys):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    for session_id in (ana.chat_session_id, env.regular_session()):
        as_session(monkeypatch, env, session_id)
        assert await cli("bot", "suggest", "--title", "T", "--why", "W", "--ask", "A") == 1
        assert capsys.readouterr().err.strip() == f"erro: invalid_argument: {look_texts.SUGGEST_NOT_A_LOOK}"
    assert listed(env, ana) == []


async def test_the_person_without_a_session_is_told_to_run_it_from_a_look(
    server, bot_env, monkeypatch, capsys,  # noqa: F811
):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    monkeypatch.delenv(ENV_SESSION_TOKEN, raising=False)
    assert await cli("bot", "suggest", "--title", "T", "--why", "W", "--ask", "A") == 1
    assert capsys.readouterr().err.strip() == f"erro: invalid_argument: {look_texts.SUGGEST_RUN_FROM_LOOK}"
    assert listed(env, ana) == []


async def test_the_sixth_in_a_run_is_refused(server, bot_env, monkeypatch, capsys):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    as_session(monkeypatch, env, look_session(env, ana))
    for number in range(5):
        assert await cli("bot", "suggest", "--title", f"Passo {number}", "--why", "W", "--ask", "A") == 0
    capsys.readouterr()
    assert await cli("bot", "suggest", "--title", "Passo 5", "--why", "W", "--ask", "A") == 1
    assert capsys.readouterr().err.strip() == f"erro: invalid_argument: {look_texts.SUGGEST_FULL.format(max=5)}"
    assert len(listed(env, ana)) == 5


async def test_what_the_runtime_refuses_comes_out_as_the_error(server, bot_env, monkeypatch, capsys):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    as_session(monkeypatch, env, look_session(env, ana))
    assert await cli("bot", "suggest", "--title", "T", "--why", "W", "--ask", f"use {SECRET}") == 1
    assert capsys.readouterr().err.strip() == f"erro: invalid_argument: {look_texts.SUGGEST_SECRET}"
    assert await cli("bot", "suggest", "--title", "T", "--why", "W", "--ask", "A", "--link", "ftp://x") == 1
    assert capsys.readouterr().err.strip() == f"erro: invalid_argument: {look_texts.SUGGEST_LINK_NOT_HTTP}"
    assert await cli("bot", "suggest", "--title", "x" * 81, "--why", "W", "--ask", "A") == 1
    assert "--title passa de 80 caracteres." in capsys.readouterr().err
    assert listed(env, ana) == []


async def test_the_three_flags_are_required(server, bot_env, monkeypatch, capsys):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    as_session(monkeypatch, env, look_session(env, ana))
    assert await cli("bot", "suggest", "--title", "T", "--ask", "A") == 2
    assert "falta --why" in capsys.readouterr().err
    assert await cli("bot", "suggest") == 2
    assert "falta --title, --why, --ask" in capsys.readouterr().err
    assert listed(env, ana) == []


def test_it_is_left_out_of_the_help_and_has_its_own_help(capsys):
    from claudio_maestro.maestro_cli.__main__ import main

    with pytest.raises(SystemExit):
        main(["bot", "--help"])
    assert "suggest" not in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main(["bot", "suggest", "--help"])
    out = " ".join(capsys.readouterr().out.split())
    assert " ".join(texts.CLI_SUGGEST_HELP.split()) in out
    assert " ".join(texts.CLI_SUGGEST_USAGE.split()) in out
    for note in texts.CLI_SUGGEST_NOTES:
        assert " ".join(note.split()) in out
    for flag, text in texts.CLI_SUGGEST_FLAG_HELP.items():
        assert f"--{flag}" in out and " ".join(text.split()) in out
