"""`maestro bot ...`, `maestro repo list`, `maestro worktree ps` and `maestro skills get bots` against
a real runtime socket, with the bot service on a scripted fake agent."""

import asyncio
import json
import shutil
import tempfile
from collections.abc import AsyncIterator
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest
from bots.conftest import bot_env  # noqa: F401
from bots.test_rpc import (
    conversation,
    memory_text,
    project,
    ready_bot,
    side_chat,
    write_memory,
)
from orchestration.helpers import (
    insert_dispatch,
    insert_run,
    insert_task,
    insert_worker,
)

from claudio_maestro.bots import chats, store, texts
from claudio_maestro.maestro_cli import skills
from claudio_maestro.maestro_cli.__main__ import main
from claudio_maestro.runtime_rpc import ENV_RUNTIME_SOCKET, ENV_SESSION_TOKEN, identity
from claudio_maestro.runtime_rpc.server import RuntimeServer

pytestmark = pytest.mark.anyio

FACT = "- 2026-12-09 prefere respostas curtas"


@pytest.fixture
async def server(bot_env, monkeypatch) -> AsyncIterator[RuntimeServer]:  # noqa: F811
    env = bot_env
    folder = Path(tempfile.mkdtemp(dir="/tmp", prefix="mcb"))
    state = SimpleNamespace(sessions=env.sessions, orchestration=env.orchestration, bots=env.service)
    srv = RuntimeServer(folder / "runtime.sock", env.db_path, state)
    assert await srv.start() is True
    monkeypatch.setenv(ENV_RUNTIME_SOCKET, str(srv.socket_path))
    monkeypatch.delenv(ENV_SESSION_TOKEN, raising=False)
    yield srv
    await srv.stop()
    shutil.rmtree(folder, ignore_errors=True)


async def cli(*argv: str) -> int:
    """The CLI blocks; the server shares this event loop, so it runs in a thread."""

    def call() -> int:
        try:
            return main(list(argv))
        except SystemExit as stop:  # argparse ends the process on a wrong command line
            return int(stop.code or 0)

    return await asyncio.to_thread(call)


def as_session(monkeypatch, env, session_id: str) -> None:
    monkeypatch.setenv(ENV_SESSION_TOKEN, identity.issue_token(env.db_path, session_id))


# --- bot list ----------------------------------------------------------------------------------


async def test_bot_list_short_for_a_bot(server, bot_env, monkeypatch, capsys):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    bia = await ready_bot(env, "Bia Maria")
    side_chat(env, bia)
    as_session(monkeypatch, env, ana.chat_session_id)
    assert await cli("bot", "list") == 0
    out = capsys.readouterr().out
    assert f"bot:Ana (claude, você)  endereço pelo id: bot:{ana.id}" in out
    assert f'"bot:Bia Maria" (claude)  endereço pelo id: bot:{bia.id}' in out
    assert "  Para: ainda não configurado" in out
    assert "  Chats: 1 (você está no Home; liste com: maestro bot chats)" in out
    assert '  Chats: 2 (Home mais 1 outro; liste com: maestro bot chats --bot "Bia Maria")' in out
    # The three commands that say how to hand work over, ask, and tell where it stands.
    # The status rule ends with where each bot's status lives: its item.
    assert out.rstrip().endswith(texts.AGENT_STATUS_RULE + " " + texts.ROSTER_STATUS_TAIL)
    assert "--type handoff" in out and "--type question" in out
    assert "slack" not in out.lower() and "--on" not in out


async def test_bot_list_says_what_each_bot_is_for_and_that_it_is_paused(
    server, bot_env, capsys  # noqa: F811
):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    (env.service.home_of(ana) / "SOUL.md").write_text(
        "# Ana\n\nRevisa pull requests do app.\n", encoding="utf-8"
    )
    await env.service.set_paused(ana.id, True)
    assert await cli("bot", "list") == 0
    out = capsys.readouterr().out
    assert "bot:Ana (claude, pausado)" in out
    assert '  Para: "Revisa pull requests do app."' in out


async def test_bot_list_json_and_full(server, bot_env, capsys):  # noqa: F811
    env = bot_env
    await ready_bot(env, "Ana")
    assert await cli("--json", "bot", "list") == 0
    envelope = json.loads(capsys.readouterr().out)
    assert envelope["ok"] is True and envelope["result"]["bots"][0]["address"] == "bot:Ana"
    assert await cli("--full", "bot", "list") == 0
    assert json.loads(capsys.readouterr().out)["bots"][0]["name"] == "Ana"


async def test_bot_list_with_no_bots(server, capsys):
    assert await cli("bot", "list") == 0
    assert capsys.readouterr().out.strip() == texts.CLI_ROSTER_NONE


async def test_bot_commands_say_when_the_maestro_is_not_running(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv(ENV_RUNTIME_SOCKET, str(tmp_path / "nada.sock"))
    for argv in (("bot", "list"), ("repo", "list"), ("worktree", "ps")):
        assert await cli(*argv) == 3
        assert "O Maestro não está rodando" in capsys.readouterr().err
    assert await cli("--json", "bot", "chats") == 3
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "runtime_not_running"


# --- bot chats ---------------------------------------------------------------------------------


async def test_bot_chats_marks_this_chat_and_where_mail_lands(
    server, bot_env, monkeypatch, capsys  # noqa: F811
):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    side = side_chat(env, ana, "Revisão do PR")
    untitled = side_chat(env, ana)
    monkeypatch.setattr(
        chats, "read_last_texts", lambda session_id, directory: ("o que pediram", "o que respondi")
    )
    as_session(monkeypatch, env, side)
    assert await cli("bot", "chats") == 0
    out = capsys.readouterr().out
    blocks = out.strip().split("\n\n")
    home = next(block for block in blocks if block.startswith(f"chat:{ana.chat_session_id}"))
    assert home.splitlines()[0] == (
        f"chat:{ana.chat_session_id}  Home Chat (atual)  ativo há 0 min  <- onde --to bot:Ana chega"
    )
    assert home.splitlines()[1:] == [
        "  última pergunta: o que pediram", "  última resposta: o que respondi",
    ]
    this = next(block for block in blocks if block.startswith(f"chat:{side}"))
    assert this.splitlines()[0] == f'chat:{side}  "Revisão do PR"  ativo há 0 min  (este chat)'
    other = next(block for block in blocks if block.startswith(f"chat:{untitled}"))
    assert other.splitlines()[0] == f"chat:{untitled}  (sem título)  ativo há 0 min"
    assert "<- onde" not in this and "<- onde" not in other
    footer = blocks[-1]
    assert footer.startswith("Os títulos só ajudam a casar com as palavras do seu dono;")
    assert (
        'Pergunte a um: maestro orchestration send --to bot:Ana --chat <id> '
        '--type question|handoff --subject "<texto>"'
    ) in footer


async def test_bot_chats_of_another_bot_and_closed_ones(
    server, bot_env, monkeypatch, capsys  # noqa: F811
):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    bia = await ready_bot(env, "Bia Maria")
    old = bia.chat_session_id
    as_session(monkeypatch, env, bia.chat_session_id)
    assert await cli("bot", "new-chat") == 0
    capsys.readouterr()
    as_session(monkeypatch, env, ana.chat_session_id)
    assert await cli("bot", "chats", "--bot", "bia maria") == 0
    out = capsys.readouterr().out
    assert "(este chat)" not in out and f"chat:{old}" not in out
    assert '--to "bot:Bia Maria" chega' in out
    assert await cli("bot", "chats", "--bot", "bia maria", "--all") == 0
    out = capsys.readouterr().out
    assert f"chat:{old}  chat anterior, fechado (não recebe correio)" in out
    # With the name given first, `open` finds the same bot.
    assert await cli("bot", "chats", "--bot", "Bia Maria", "open", f"chat:{old}") == 1
    assert "erro: bot_chat_not_found" in capsys.readouterr().err


async def test_bot_chats_errors(server, bot_env, capsys):  # noqa: F811
    env = bot_env
    await ready_bot(env, "Ana")
    assert await cli("bot", "chats") == 1
    assert capsys.readouterr().err.strip() == f"erro: invalid_argument: {texts.CLI_NAME_THE_BOT}"
    assert await cli("bot", "chats", "--bot", "Zé") == 1
    assert capsys.readouterr().err.strip() == "erro: bot_not_found: Não há bot chamado Zé."
    assert await cli("--json", "bot", "chats") == 1
    failure = json.loads(capsys.readouterr().out)
    assert failure["ok"] is False and failure["error"]["code"] == "invalid_argument"
    assert await cli("bot", "chats", "--all", "extra") == 2


async def test_bot_with_no_chat_that_takes_mail(server, bot_env, capsys):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    with closing(env.conn()) as conn, conn:
        conn.execute("UPDATE sessions SET finished = 1 WHERE project_id = ?", (ana.project_id,))
        conn.execute("UPDATE bots SET chat_session_id = NULL WHERE id = ?", (ana.id,))
    assert await cli("bot", "chats", "--bot", "Ana") == 0
    assert capsys.readouterr().out.strip() == "Ana não tem chat que receba correio."


# --- bot chats open ----------------------------------------------------------------------------


async def test_bot_chats_open_prints_the_line_of_the_chat(
    server, bot_env, monkeypatch, capsys  # noqa: F811
):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    side = side_chat(env, ana, "Revisão")
    monkeypatch.setattr(chats, "read_last_texts", lambda session_id, directory: (None, "feito"))
    as_session(monkeypatch, env, ana.chat_session_id)
    assert await cli("bot", "chats", "open", f"chat:{side}") == 0
    out = capsys.readouterr().out
    assert out.splitlines() == [f'chat:{side}  "Revisão"  ativo há 0 min', "  última resposta: feito"]
    assert await cli("--json", "bot", "chats", "open", side, "--bot", "Ana") == 0
    result = json.loads(capsys.readouterr().out)["result"]
    assert result["chat"]["id"] == f"chat:{side}" and result["opened"] is False
    assert await cli("bot", "chats", "open", "chat:nada") == 1
    assert capsys.readouterr().err.strip() == (
        "erro: bot_chat_not_found: "
        + texts.CLI_CHAT_NOT_OPEN.format(name="Ana", bot_arg='"Ana"', chat_id="chat:nada")
    )
    assert await cli("bot", "chats", "open") == 1
    assert capsys.readouterr().err.startswith("erro: invalid_argument:")


# --- bot new-chat ------------------------------------------------------------------------------


async def test_bot_new_chat(server, bot_env, monkeypatch, capsys):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    old = ana.chat_session_id
    as_session(monkeypatch, env, old)
    assert await cli("bot", "new-chat") == 0
    assert capsys.readouterr().out.strip() == "Novo Home Chat começou. O antigo fica no histórico."
    with closing(env.conn()) as conn:
        new = conn.execute("SELECT chat_session_id FROM bots WHERE id = ?", (ana.id,)).fetchone()[0]
    assert new != old
    # The old chat is closed now: only the Home Chat may do it, and this one is not.
    assert await cli("bot", "new-chat") == 1
    assert capsys.readouterr().err.strip() == f"erro: invalid_argument: {texts.CLI_RESET_FORBIDDEN}"
    assert await cli("--json", "bot", "new-chat") == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "invalid_argument"


async def test_bot_new_chat_is_refused_to_anyone_but_the_home_chat(
    server, bot_env, monkeypatch, capsys  # noqa: F811
):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    as_session(monkeypatch, env, side_chat(env, ana))
    assert await cli("bot", "new-chat") == 1
    assert capsys.readouterr().err.strip() == f"erro: invalid_argument: {texts.CLI_RESET_FORBIDDEN}"
    # A conversation that is no bot's names no bot: it is told to name one.
    as_session(monkeypatch, env, env.regular_session())
    assert await cli("bot", "new-chat") == 1
    assert capsys.readouterr().err.strip() == f"erro: invalid_argument: {texts.CLI_NAME_THE_BOT}"
    monkeypatch.delenv(ENV_SESSION_TOKEN)
    assert await cli("bot", "new-chat") == 1  # the person at the terminal names no bot
    assert "erro: invalid_argument:" in capsys.readouterr().err

async def test_bot_new_chat_by_the_person_names_the_bot(server, bot_env, monkeypatch, capsys):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    monkeypatch.delenv(ENV_SESSION_TOKEN, raising=False)
    assert await cli("bot", "new-chat") == 1
    assert capsys.readouterr().err.strip() == f"erro: invalid_argument: {texts.CLI_NAME_THE_BOT}"
    assert await cli("bot", "new-chat", "--bot", "Ana") == 0
    assert capsys.readouterr().out.strip() == texts.CLI_NEW_CHAT_DONE
    with closing(env.conn()) as conn:
        assert store.get_bot(conn, ana.id).chat_session_id != ana.chat_session_id
    # From a session the rule is the Home Chat's own: another bot's name is refused.
    bia = await ready_bot(env, "Bia")
    as_session(monkeypatch, env, bia.chat_session_id)
    assert await cli("bot", "new-chat", "--bot", "Ana") == 1
    assert capsys.readouterr().err.strip() == f"erro: invalid_argument: {texts.CLI_RESET_FORBIDDEN}"
    assert await cli("bot", "new-chat", "--bot", "Bia") == 0


# --- bot memory forget -------------------------------------------------------------------------


async def test_bot_memory_forget(server, bot_env, monkeypatch, capsys):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    write_memory(env, ana, FACT, "- 2026-12-08 usa pytest")
    as_session(monkeypatch, env, ana.chat_session_id)
    assert await cli("bot", "memory", "forget", "--fact", "respostas curtas") == 0
    assert capsys.readouterr().out.strip() == f"Esquecido: {FACT}"
    assert FACT not in memory_text(env, ana) and "usa pytest" in memory_text(env, ana)
    assert await cli("--json", "bot", "memory", "forget", "--fact", "pytest") == 0
    assert json.loads(capsys.readouterr().out)["result"] == {
        "bot": "Ana", "forgot": True, "line": "- 2026-12-08 usa pytest",
    }


async def test_bot_memory_forget_errors(server, bot_env, monkeypatch, capsys):  # noqa: F811
    env = bot_env
    ana = await ready_bot(env, "Ana")
    write_memory(env, ana, FACT)
    as_session(monkeypatch, env, ana.chat_session_id)
    assert await cli("bot", "memory", "forget", "--fact", "docker") == 1
    assert capsys.readouterr().err.strip() == f"erro: invalid_argument: {texts.CLI_FORGET_NO_MATCH}"
    assert await cli("bot", "memory", "forget") == 1
    assert capsys.readouterr().err.strip() == f"erro: invalid_argument: {texts.CLI_FORGET_NO_FACT}"
    # Only the bot itself forgets: a conversation that is no bot's, and the person at the terminal,
    # are told to run it from a bot's chat (and `--bot` is not offered, it does not exist here).
    as_session(monkeypatch, env, env.regular_session())
    assert await cli("bot", "memory", "forget", "--fact", "curtas") == 1
    assert capsys.readouterr().err.strip() == f"erro: invalid_argument: {texts.CLI_FORGET_FROM_BOT_CHAT}"
    monkeypatch.delenv(ENV_SESSION_TOKEN)
    assert await cli("bot", "memory", "forget", "--fact", "curtas") == 1
    assert capsys.readouterr().err.strip() == f"erro: invalid_argument: {texts.CLI_FORGET_FROM_BOT_CHAT}"
    assert "--bot" not in texts.CLI_FORGET_FROM_BOT_CHAT
    assert FACT in memory_text(env, ana)


# --- repo list and worktree ps -----------------------------------------------------------------


async def test_repo_list(server, bot_env, capsys):  # noqa: F811
    env = bot_env
    assert await cli("repo", "list") == 0
    assert capsys.readouterr().out.strip() == texts.CLI_REPO_NONE
    await ready_bot(env, "Ana")
    app = project(env, "app")
    assert await cli("repo", "list") == 0
    assert capsys.readouterr().out.splitlines() == [f"{app}  app  {env.data_dir / 'p-app'}"]
    for name in ("web", "mobile"):
        (env.data_dir / "p-app" / name / ".git").mkdir(parents=True)
    assert await cli("repo", "list") == 0
    assert capsys.readouterr().out.splitlines() == [
        f"{app}  app  {env.data_dir / 'p-app'}",
        f"      repositório: {env.data_dir / 'p-app' / 'mobile'}",
        f"      repositório: {env.data_dir / 'p-app' / 'web'}",
    ]
    shutil.rmtree(env.data_dir / "p-app")
    assert await cli("repo", "list") == 0
    assert capsys.readouterr().out.strip().endswith("(pasta ausente)")
    assert await cli("--json", "repo", "list") == 0
    assert json.loads(capsys.readouterr().out)["result"]["repos"][0]["name"] == "app"


async def test_worktree_ps_prints_one_line_per_conversation(
    server, bot_env, monkeypatch, capsys  # noqa: F811
):
    env = bot_env
    ana = await ready_bot(env, "Bia Maria")
    app = project(env, "app")
    site = project(env, "site")
    plain = conversation(env, app, "Consertar login")
    worker = conversation(env, site, "Ajustar header", worktree_name="fix-header")
    monkeypatch.setattr(
        chats, "read_last_texts",
        lambda session_id, directory: ("ajuste o header", "feito [ok]") if session_id == worker
        else (None, None),
    )
    with closing(env.conn()) as conn, conn:
        insert_run(conn, "run_a")
        insert_task(conn, "task_a", "run_a", "dispatched")
        insert_dispatch(
            conn, "ctx_a", "run_a", "task_a", "dispatched",
            assignee_session_id=worker, creator_session_id=ana.chat_session_id,
        )
        insert_worker(conn, "ctx_a")
    assert await cli("worktree", "ps") == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines == [
        f"app · p-app · Consertar login · closed · --worktree id:{plain}",
        'site · fix-header · Ajustar header · closed · última pergunta: "ajuste o header"'
        f' · última resposta: "feito ok" · worker de "bot:Bia Maria" · --worktree id:{worker}',
    ]
    assert await cli("--json", "worktree", "ps", "--since", "1h") == 0
    rows = json.loads(capsys.readouterr().out)["result"]["rows"]
    assert {row["selector"] for row in rows} == {f"id:{plain}", f"id:{worker}"}


async def test_worktree_ps_without_conversations_and_with_a_bad_since(server, bot_env, capsys):  # noqa: F811
    env = bot_env
    await ready_bot(env, "Ana")
    assert await cli("worktree", "ps") == 0
    assert capsys.readouterr().out.strip() == texts.CLI_PS_NONE
    assert await cli("worktree", "ps", "--since", "uma semana") == 1
    assert capsys.readouterr().err.strip() == f"erro: invalid_argument: {texts.CLI_SINCE_INVALID}"


async def test_worktree_ps_says_how_many_it_left_out(server, bot_env, monkeypatch, capsys):  # noqa: F811
    env = bot_env
    app = project(env, "app")
    monkeypatch.setattr("claudio_maestro.bots.rpc.WORKTREE_PS_MAX_ROWS", 1)
    conversation(env, app, "Um", last_activity_at=2)
    conversation(env, app, "Dois", last_activity_at=1)
    assert await cli("worktree", "ps") == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2 and lines[0].startswith("app · ")
    assert lines[1] == texts.CLI_PS_OMITTED.format(count=1)


# --- skills get bots ---------------------------------------------------------------------------


async def test_skills_get_bots_prints_the_core_guide(capsys):
    assert await cli("skills", "get", "bots") == 0
    guide = capsys.readouterr().out
    assert guide == skills.load_skill("bots")
    for command in (
        "maestro repo list", "maestro worktree ps", "maestro bot list", "maestro bot chats",
        "maestro orchestration send --to bot:", "--chat new", "gh pr view",
        "maestro bot connectors", "maestro bot reply",
    ):
        assert command in guide
    lowered = guide.lower()
    for left_out in ("slack", "linear", "automations", "composio", "--on "):
        assert left_out not in lowered
    assert "orca" not in lowered
    # The items and the work the bot started, the worker flags, and `--item` on a send.
    for command in (
        "maestro bot item add", "maestro bot item set", "maestro bot item comment",
        "maestro bot item show", "maestro bot item list", "maestro bot work list",
        "--for bot:", "--item <n>", "--repo <projeto>", "--worktree <seletor>",
    ):
        assert command in guide, command
    assert "<!-- marco 47" not in guide
    # The two phrases of the Orca guide the first version left out.
    assert "ou o que o SOUL.md nomear" in guide
    assert "`--type status` com `--item <n>` é registrado no item n" in guide


def test_the_bots_skill_has_a_stub_that_points_to_the_guide():
    assert "bots" in skills.skill_names()
    stub = skills.load_stub("bots")
    assert stub.startswith("---\nname: maestro-bots\n")
    assert "maestro skills get bots" in stub
