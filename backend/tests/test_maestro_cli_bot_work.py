"""`maestro bot work list|forget` against a real runtime socket, with the bot service on a scripted fake
agent: what is printed, the `--json` answer, the refusals and the exit codes."""

import json

import pytest
from bots.conftest import bot_env  # noqa: F401
from bots.test_rpc import ready_bot
from bots.test_work import make_worker, start_row, work_rows
from test_maestro_cli_bots import as_session, cli, server  # noqa: F401

from claudio_maestro.bots import items_texts as T
from claudio_maestro.bots import work
from claudio_maestro.runtime_rpc import ENV_SESSION_TOKEN

pytestmark = pytest.mark.anyio


async def test_list_and_forget(server, bot_env, monkeypatch, capsys):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    as_session(monkeypatch, env, ana.chat_session_id)
    assert await cli("bot", "work", "list") == 0
    assert capsys.readouterr().out.strip() == T.WORK_EMPTY

    row = start_row(env, ana, make_worker(env, "a", progress="rodando os testes"))
    assert await cli("bot", "work", "list") == 0
    line = capsys.readouterr().out.strip()
    assert line.startswith(f"{row['id']} Corrigir o bug (claude) · trabalhando · rodando os testes · ")
    assert line.endswith(' · de "Home Chat" · dispatch:d_a')

    assert await cli("--json", "bot", "work", "list") == 0
    envelope = json.loads(capsys.readouterr().out)
    assert envelope["ok"] is True
    [view] = envelope["result"]["work"]
    assert (view["id"], view["state"], view["dispatch"]) == (row["id"], "working", "d_a")
    assert envelope["result"]["short"] == line

    assert await cli("bot", "work", "forget") == 0
    assert capsys.readouterr().out.strip() == T.WORK_FORGOT
    assert work_rows(env)[0]["close_reason"] == "owner_reset"
    assert await cli("bot", "work", "forget") == 0
    assert capsys.readouterr().out.strip() == T.WORK_NOTHING
    assert await cli("bot", "work", "list", "--bot", "Ana") == 0
    assert capsys.readouterr().out.strip() == T.WORK_EMPTY


async def test_refusals(server, bot_env, monkeypatch, capsys):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    await ready_bot(env, "Bea")
    as_session(monkeypatch, env, ana.chat_session_id)
    assert await cli("bot", "work", "list", "--bot", "Bea") == 1
    assert capsys.readouterr().err.strip() == f"erro: forbidden: {T.WORK_ONLY_OWN}"
    # With no chat to speak from, the person names the bot to read, and has nothing to forget.
    monkeypatch.delenv(ENV_SESSION_TOKEN, raising=False)
    assert await cli("bot", "work", "list") == 1
    assert T.READ_NEEDS_BOT in capsys.readouterr().err
    assert await cli("bot", "work", "list", "--bot", "Bea") == 0
    assert capsys.readouterr().out.strip() == T.WORK_EMPTY
    assert await cli("bot", "work", "forget") == 1
    assert work.FORGET_NEEDS_CHAT in capsys.readouterr().err


async def test_the_work_group_is_left_out_of_the_help(server, capsys):  # noqa: F811
    assert await cli("bot", "--help") == 0
    help_text = capsys.readouterr().out
    assert "item" in help_text and "work" not in help_text.replace("workers", "")
    # Hidden, but there: the commands run.
    assert await cli("bot", "work", "--help") == 0
