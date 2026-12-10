"""`maestro bot item ...` against a real runtime socket, with the bot service on a scripted fake agent:
the commands and their flags, the grouping of `--ask` with its `--option`s from the command line, the
`-file` twins, the files of a comment (read by the CLI, sent in pieces), what is printed and the exit
codes."""

import io
import json
import os
import sys
from contextlib import closing
from types import SimpleNamespace

import pytest
from bots.conftest import bot_env  # noqa: F401
from bots.test_rpc import ready_bot, side_chat
from orchestration.helpers import (
    insert_dispatch,
    insert_run,
    insert_task,
    insert_worker,
)
from test_maestro_cli_bots import as_session, cli, server  # noqa: F401

from claudio_maestro.bots import items_texts as T
from claudio_maestro.maestro_cli import bot_items
from claudio_maestro.runtime_rpc import ENV_RUNTIME_SOCKET, ENV_SESSION_TOKEN

pytestmark = pytest.mark.anyio

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


async def run_json(capsys, *argv: str) -> dict:
    """Run the command with `--json` and give back the `result` of its answer (exit 0)."""
    assert await cli("--json", *argv) == 0
    envelope = json.loads(capsys.readouterr().out)
    assert envelope["ok"] is True
    return envelope["result"]


async def home(bot_env, monkeypatch):  # noqa: F811
    ana = await ready_bot(bot_env, "Ana")
    as_session(monkeypatch, bot_env, ana.chat_session_id)
    return ana


def rows(env, sql: str, *params) -> list[dict]:
    return env.rows(sql, *params)


# --- The shape of the commands ----------------------------------------------------------------------------


async def test_add_set_comment_done_cancel_link_list_show(server, bot_env, monkeypatch, capsys):  # noqa: F811
    await home(bot_env, monkeypatch)
    assert await cli(
        "bot", "item", "add", "--title", "Pagar a conta", "--description", "boleto de dezembro",
        "--done-means", "boleto pago", "--link", "pr:org/repo#7", "--link", "https://example.com/x",
    ) == 0
    assert capsys.readouterr().out.strip() == "item 1 · Planned · Pagar a conta · Home Chat"
    assert await cli("bot", "item", "set", "1", "--status", "in-progress") == 0
    assert capsys.readouterr().out.strip() == "item 1 · In progress · Pagar a conta · Home Chat"
    assert await cli("bot", "item", "set", "1", "--status", "in-progress") == 0
    assert capsys.readouterr().out.strip().endswith("· nada mudou")
    assert await cli("bot", "item", "comment", "1", "--text", "parcial") == 0
    assert capsys.readouterr().out.strip().startswith("item 1 · In progress")
    assert await cli("bot", "item", "link", "1", "pr:org/repo#9", "dispatch:ctx_x") == 0
    capsys.readouterr()
    assert await cli("bot", "item", "list") == 0
    line = capsys.readouterr().out.strip()
    assert line.startswith("1  In progress  Pagar a conta") and "#7" in line and "#9" in line
    assert await cli("bot", "item", "show", "1") == 0
    shown = capsys.readouterr().out
    assert shown.startswith("item 1 · In progress · Pagar a conta · Home Chat · dono Ana\nVersion: ")
    assert "Done means: boleto pago" in shown and "boleto de dezembro" in shown
    assert await cli("bot", "item", "done", "1", "--note", "pago") == 0
    assert capsys.readouterr().out.strip() == "item 1 · Done · Pagar a conta · Home Chat"
    assert await cli("bot", "item", "list") == 0
    assert capsys.readouterr().out.strip() == "Ana não tem itens aqui."
    assert await cli("bot", "item", "list", "--all") == 0
    assert capsys.readouterr().out.strip().startswith("1  Done  Pagar a conta")
    assert await cli("bot", "item", "add", "--title", "Outro") == 0
    capsys.readouterr()
    assert await cli("bot", "item", "cancel", "2", "--reason", "não vale") == 0
    assert capsys.readouterr().out.strip() == "item 2 · Canceled · Outro · Home Chat"

async def test_add_for_another_bot_and_in_another_chat(server, bot_env, monkeypatch, capsys):  # noqa: F811
    ana = await home(bot_env, monkeypatch)
    bia = await ready_bot(bot_env, "Bia")
    side = side_chat(bot_env, ana, "Lateral")
    assert await cli(
        "bot", "item", "add", "--title", "Revisar o PR", "--for", "bot:Bia", "--done-means", "PR revisado",
    ) == 0
    assert capsys.readouterr().out.strip() == "item 1 · Planned · para Bia · Revisar o PR · Home Chat"
    assert rows(bot_env, "SELECT owner_bot_id, chat_id FROM bot_items WHERE number = 1") == [
        {"owner_bot_id": bia.id, "chat_id": bia.chat_session_id}
    ]
    assert await cli("bot", "item", "add", "--title", "Para a lateral", "--chat", f"chat:{side}") == 0
    assert capsys.readouterr().out.strip().startswith("item 2 · Planned · Para a lateral · chat:")
    result = await run_json(capsys, "bot", "item", "add", "--title", "De novo", "--for", "bot:Bia")
    assert result["for"] == "Bia" and result["item"]["number"] == 3
    # The flags are read as the plan words them.
    assert await cli("bot", "item", "add", "--title", "x", "--for", "bot:") == 1
    assert T.ITEM_FOR_FLAG in capsys.readouterr().err
    assert await cli("bot", "item", "add", "--title", "x", "--chat", "new") == 1
    assert T.ITEM_CHAT_NEW in capsys.readouterr().err
    assert rows(bot_env, "SELECT COUNT(*) AS n FROM bot_items")[0]["n"] == 3


async def test_a_status_to_a_bot_prints_where_it_was_recorded(server, bot_env, monkeypatch, capsys):  # noqa: F811
    await home(bot_env, monkeypatch)
    await ready_bot(bot_env, "Bia")
    assert await cli("bot", "item", "add", "--title", "Subir o deploy") == 0
    capsys.readouterr()
    send = ("orchestration", "send", "--to", "bot:Bia", "--type", "status", "--subject", "Parei no deploy")
    assert await cli(*send) == 0
    short = capsys.readouterr().out
    assert short.startswith("recordedOnItem=1\nNext: ") and "NÃO entregue" in short
    assert await cli(*send, "--full") == 0
    full = capsys.readouterr().out.strip()
    assert full == T.STATUS_RECORDED.format(n=1, reader="Bia")
    assert await cli("--json", *send) == 0
    envelope = json.loads(capsys.readouterr().out)
    assert envelope["result"]["recorded"] == {"item": 1, "bot": "Ana"}
    # With no open item left there is nothing to record on, and the refusal says why.
    assert await cli("bot", "item", "done", "1") == 0
    capsys.readouterr()
    assert await cli(*send) == 1
    assert T.STATUS_NONE in capsys.readouterr().err



async def test_show_after_an_event_and_json_and_full(server, bot_env, monkeypatch, capsys):  # noqa: F811
    await home(bot_env, monkeypatch)
    made = await run_json(capsys, "bot", "item", "add", "--title", "T")
    await run_json(capsys, "bot", "item", "comment", "1", "--text", "um")
    shown = await run_json(capsys, "bot", "item", "show", "1", "--after", made["events"][0]["id"])
    assert [event["data"]["text"] for event in shown["events"]] == ["um"]
    assert await cli("bot", "item", "show", "1", "--after", made["events"][0]["id"]) == 0
    out = capsys.readouterr().out
    assert "um" in out and "criou" not in out
    assert await cli("--full", "bot", "item", "show", "1") == 0
    assert json.loads(capsys.readouterr().out)["item"]["number"] == 1
    assert await cli("bot", "item", "show", "1", "--json") == 0  # the flag may come last
    assert json.loads(capsys.readouterr().out)["ok"] is True


async def test_list_flags(server, bot_env, monkeypatch, capsys):  # noqa: F811
    ana = await ready_bot(bot_env, "Ana")
    side = side_chat(bot_env, ana, "Lado")
    as_session(monkeypatch, bot_env, ana.chat_session_id)
    await run_json(capsys, "bot", "item", "add", "--title", "Um", "--link", "pr:org/repo#3")
    as_session(monkeypatch, bot_env, side)
    await run_json(capsys, "bot", "item", "add", "--title", "Dois", "--status", "in-progress")
    listed = await run_json(capsys, "bot", "item", "list", "--here")
    assert [row["title"] for row in listed["items"]] == ["Dois"]
    listed = await run_json(capsys, "bot", "item", "list", "--chat", f"chat:{side}")
    assert [row["title"] for row in listed["items"]] == ["Dois"]
    listed = await run_json(capsys, "bot", "item", "list", "--link", "https://github.com/org/repo/pull/3")
    assert [row["title"] for row in listed["items"]] == ["Um"]
    listed = await run_json(capsys, "bot", "item", "list", "--limit", "1")
    assert len(listed["items"]) == 1 and listed["nextCursor"]
    assert await cli("bot", "item", "list", "--limit", "1") == 0
    assert capsys.readouterr().out.strip().splitlines()[-1].startswith("Mais: --cursor ")
    # Another bot's items are read naming the bot.
    bia = await ready_bot(bot_env, "Bia")
    as_session(monkeypatch, bot_env, bia.chat_session_id)
    assert await cli("bot", "item", "list") == 0
    assert capsys.readouterr().out.strip() == "Bia não tem itens aqui."
    listed = await run_json(capsys, "bot", "item", "list", "--bot", "Ana")
    assert len(listed["items"]) == 2
    assert await cli("bot", "item", "list", "--chat", "x", "--here") == 2


# --- --ask, --option, --recommended, --multi --------------------------------------------------------------------


async def test_ask_groups_in_order(server, bot_env, monkeypatch, capsys):  # noqa: F811
    await home(bot_env, monkeypatch)
    await run_json(capsys, "bot", "item", "add", "--title", "Decisão")
    result = await run_json(
        capsys, "bot", "item", "set", "1", "--status", "needs-you", "--comment", "O revisor saiu.",
        "--ask", "Mesclar sem revisão?", "--option", "Mesclar", "--option", "Esperar | até segunda",
        "--recommended", "2",
        "--ask", "Qual ambiente?", "--multi", "--option", "stg", "--option", "prod",
        "--ask", "E o changelog?",
    )
    commented = next(event for event in result["events"] if event["kind"] == "commented")
    ask = commented["data"]["ask"]
    assert ask["context"] == "O revisor saiu."
    first, second, third = ask["questions"]
    assert first == {
        "prompt": "Mesclar sem revisão?",
        "options": [{"label": "Mesclar"}, {"label": "Esperar", "detail": "até segunda"}],
        "recommended": 1,
    }
    assert second == {
        "prompt": "Qual ambiente?", "options": [{"label": "stg"}, {"label": "prod"}], "multi": True,
    }
    assert third == {"prompt": "E o changelog?", "options": []}
    assert result["item"]["status"] == "needs_you"


async def test_ask_flag_forms_with_equals(server, bot_env, monkeypatch, capsys):  # noqa: F811
    await home(bot_env, monkeypatch)
    await run_json(capsys, "bot", "item", "add", "--title", "Decisão")
    result = await run_json(
        capsys, "bot", "item", "set", "1", "--status=needs-you", "--ask=Vai?", "--option=Sim",
        "--option=Não", "--recommended=1",
    )
    ask = next(e for e in result["events"] if e["kind"] == "commented")["data"]["ask"]
    assert ask["questions"] == [{
        "prompt": "Vai?", "options": [{"label": "Sim"}, {"label": "Não"}], "recommended": 0,
    }]


async def test_a_comment_that_looks_like_a_flag_is_not_one(server, bot_env, monkeypatch, capsys):  # noqa: F811
    await home(bot_env, monkeypatch)
    await run_json(capsys, "bot", "item", "add", "--title", "Decisão")
    result = await run_json(
        capsys, "bot", "item", "set", "1", "--status", "needs-you", "--comment=--ask é só texto",
        "--ask", "Vai?", "--note=--option",
    )
    ask = next(e for e in result["events"] if e["kind"] == "commented")["data"]["ask"]
    assert [q["prompt"] for q in ask["questions"]] == ["Vai?"]


ASK_ERRORS = [
    (["--ask", ""], T.ASK_FLAG_QUESTION),
    (["--ask"], T.ASK_FLAG_QUESTION),
    (["--ask", "   "], T.ASK_FLAG_QUESTION),
    (["--ask", "--option", "A"], T.ASK_FLAG_QUESTION),
    (["--option", "A", "--ask", "Q?"], T.ASK_FLAG_ORDER),
    (["--multi", "--ask", "Q?"], T.ASK_FLAG_ORDER),
    (["--ask", "Q?", "--option"], T.ASK_FLAG_OPTION_VALUE),
    (["--ask", "Q?", "--option", ""], T.ASK_FLAG_OPTION_VALUE),
    (["--ask", "Q?", "--option", "  "], T.ASK_FLAG_OPTION_VALUE),
    (["--ask", "Q?", "--multi=x"], T.ASK_FLAG_MULTI),
    (["--ask", "Q?", "--option", "| dica"], T.ASK_FLAG_OPTION_VALUE),
    (["--ask", "Q?", "--option", "A", "--recommended", "2"], T.ASK_FLAG_RECOMMENDED),
    (["--ask", "Q?", "--option", "A", "--recommended", "0"], T.ASK_FLAG_RECOMMENDED),
    (["--ask", "Q?", "--option", "A", "--recommended", "x"], T.ASK_FLAG_RECOMMENDED),
    (["--ask", "Q?", "--option", "A", "--recommended"], T.ASK_FLAG_RECOMMENDED),
    (["--ask", "Q?", "--recommended", "1"], T.ASK_FLAG_RECOMMENDED),
    (["--recommended", "1"], T.ASK_FLAG_RECOMMENDED),
    # The option counted is one of this ask, given before the flag.
    (["--ask", "Q?", "--option", "A", "--ask", "R?", "--recommended", "1"], T.ASK_FLAG_RECOMMENDED),
    (["--ask", "Q?", "--recommended", "1", "--option", "A"], T.ASK_FLAG_RECOMMENDED),
]


@pytest.mark.parametrize(("flags", "message"), ASK_ERRORS)
async def test_ask_flag_errors(server, bot_env, monkeypatch, capsys, flags, message):  # noqa: F811
    await home(bot_env, monkeypatch)
    await run_json(capsys, "bot", "item", "add", "--title", "Decisão")
    before = len(rows(bot_env, "SELECT id FROM bot_item_events"))
    assert await cli("bot", "item", "set", "1", "--status", "needs-you", *flags) == 2
    err = capsys.readouterr().err
    assert message in err and "maestro bot item set" in err
    assert len(rows(bot_env, "SELECT id FROM bot_item_events")) == before  # nothing was written


def test_ask_flags_that_cannot_be_read_in_order():
    # What argparse counted does not match what the command line says: refuse, never guess.
    args = SimpleNamespace(ask=["Q?", "R?"], option=["A"], recommended=None, multi=None)
    with pytest.raises(bot_items.UsageError, match=T.ASK_FLAG_UNREADABLE):
        bot_items.ask_groups(["set", "1", "--ask", "Q?", "--option", "A"], args)
    args = SimpleNamespace(ask=["Q?"], option=[], recommended=None, multi=None)
    with pytest.raises(bot_items.UsageError, match=T.ASK_FLAG_UNREADABLE):
        bot_items.ask_groups(["set", "1", "--ask", "Q?", "--option", "A"], args)
    assert bot_items.ask_groups(["set", "1", "--title", "x"], SimpleNamespace(
        ask=None, option=None, recommended=None, multi=None
    )) is None


async def test_option_detail_split(server, bot_env, monkeypatch, capsys):  # noqa: F811
    await home(bot_env, monkeypatch)
    await run_json(capsys, "bot", "item", "add", "--title", "Decisão")
    result = await run_json(
        capsys, "bot", "item", "set", "1", "--status", "needs-you", "--ask", "Qual?",
        "--option", "A | primeira | com barra", "--option", "B|sem espaços", "--option", "  C  |  dica  ",
        "--option", "D | ", "--option", "E|", "--option", "Sim | agora", "--option", "Não|agora",
    )
    ask = next(e for e in result["events"] if e["kind"] == "commented")["data"]["ask"]
    # The first `|` splits the label from the hint, and both parts are trimmed (as the Orca does).
    assert ask["questions"][0]["options"] == [
        {"label": "A", "detail": "primeira | com barra"},
        {"label": "B", "detail": "sem espaços"},
        {"label": "C", "detail": "dica"},
        {"label": "D"},
        {"label": "E"},
        {"label": "Sim", "detail": "agora"},
        {"label": "Não", "detail": "agora"},
    ]


@pytest.mark.parametrize("tail", [
    ["--multi"],
    ["--multi", "1"],  # the id after the flag: --multi takes no value
])
async def test_multi_is_a_boolean_flag(server, bot_env, monkeypatch, capsys, tail):  # noqa: F811
    await home(bot_env, monkeypatch)
    await run_json(capsys, "bot", "item", "add", "--title", "Decisão")
    flags = ["--status", "needs-you", "--ask", "Q?", "--option", "a", "--option", "b", "--multi"]
    argv = ["set", "1", *flags] if tail == ["--multi"] else ["set", *flags[:-1], "--multi", "1"]
    result = await run_json(capsys, "bot", "item", *argv)
    ask = next(e for e in result["events"] if e["kind"] == "commented")["data"]["ask"]
    assert ask["questions"] == [{
        "prompt": "Q?", "options": [{"label": "a"}, {"label": "b"}], "multi": True,
    }]


async def test_multi_with_a_value_is_refused(server, bot_env, monkeypatch, capsys):  # noqa: F811
    await home(bot_env, monkeypatch)
    await run_json(capsys, "bot", "item", "add", "--title", "Decisão")
    for flag in ("--multi=x", "--multi=true"):
        assert await cli("bot", "item", "set", "1", "--status", "needs-you", "--ask", "Q?", flag) == 2
        assert T.ASK_FLAG_MULTI in capsys.readouterr().err
    # The reading of the raw arguments refuses it too, whatever argparse said.
    args = SimpleNamespace(ask=["Q?"], option=None, recommended=None, multi=[True])
    with pytest.raises(bot_items.UsageError, match=T.ASK_FLAG_MULTI):
        bot_items.ask_groups(["set", "1", "--ask", "Q?", "--multi=x"], args)


async def test_ask_without_needs_you_is_refused_by_the_backend(server, bot_env, monkeypatch, capsys):  # noqa: F811
    await home(bot_env, monkeypatch)
    await run_json(capsys, "bot", "item", "add", "--title", "Decisão")
    assert await cli("bot", "item", "set", "1", "--ask", "Q?") == 1
    assert capsys.readouterr().err.strip() == "erro: invalid_argument: --ask vai com --status needs-you."


async def test_the_tip_of_a_hard_ask_is_printed(server, bot_env, monkeypatch, capsys):  # noqa: F811
    await home(bot_env, monkeypatch)
    await run_json(capsys, "bot", "item", "add", "--title", "Decisão")
    assert await cli(
        "bot", "item", "set", "1", "--status", "needs-you", "--ask", "Sem interrogação"
    ) == 0
    out = capsys.readouterr().out.strip().splitlines()
    assert out[0] == "item 1 · Needs you · Decisão · Home Chat"
    assert out[1] == T.CLI_TIP.format(tip=T.CLI_TIPS["no_question"])


# --- The -file twins and stdin ----------------------------------------------------------------------------------


async def test_text_file_twins_and_stdin(server, bot_env, monkeypatch, capsys, tmp_path):  # noqa: F811
    await home(bot_env, monkeypatch)
    body = tmp_path / "descricao.md"
    body.write_text("Linha com `crase` e \"aspas\"\nsegunda linha\n", encoding="utf-8")
    monkeypatch.setattr(sys, "stdin", io.StringIO("vindo do stdin"))
    made = await run_json(
        capsys, "bot", "item", "add", "--title", "T", "--description-file", str(body),
        "--done-means-file", "-",
    )
    assert made["item"]["description"] == "Linha com `crase` e \"aspas\"\nsegunda linha\n"
    assert made["item"]["doneMeans"] == "vindo do stdin"
    reason = tmp_path / "razao.txt"
    reason.write_text("não vale mais", encoding="utf-8")
    note = tmp_path / "nota.txt"
    note.write_text("feito", encoding="utf-8")
    text = tmp_path / "texto.txt"
    text.write_text("um comentário longo", encoding="utf-8")
    commented = await run_json(capsys, "bot", "item", "comment", "1", "--text-file", str(text))
    assert commented["events"][0]["data"]["text"] == "um comentário longo"
    moved = await run_json(
        capsys, "bot", "item", "set", "1", "--status", "in-progress", "--comment-file", str(text),
    )
    assert any(e["data"].get("text") == "um comentário longo" for e in moved["events"])
    done = await run_json(capsys, "bot", "item", "done", "1", "--note-file", str(note))
    assert done["item"]["closeNote"] == "feito"
    await run_json(capsys, "bot", "item", "add", "--title", "Outro")
    canceled = await run_json(capsys, "bot", "item", "cancel", "2", "--reason-file", str(reason))
    assert canceled["item"]["closeNote"] == "não vale mais"
    # An empty description clears it (from the flag and from a file).
    cleared = await run_json(capsys, "bot", "item", "set", "1", "--status", "planned", "--description", "")
    assert cleared["item"]["description"] is None
    # Both forms at once, or a file that is not there, are wrong usage.
    assert await cli("bot", "item", "comment", "1", "--text", "a", "--text-file", str(text)) == 2
    assert "--text ou --text-file" in capsys.readouterr().err
    assert await cli("bot", "item", "comment", "1", "--text-file", str(tmp_path / "nada")) == 2
    assert "Não consegui ler" in capsys.readouterr().err
    assert await cli("bot", "item", "cancel", "2") == 2
    assert "falta --reason ou --reason-file" in capsys.readouterr().err


async def test_the_title_has_no_file_twin(server, capsys):  # noqa: F811
    assert await cli("bot", "item", "add", "--title-file", "x") == 2
    capsys.readouterr()


# --- Files --------------------------------------------------------------------------------------------------------


async def test_files_of_a_comment(server, bot_env, monkeypatch, capsys, tmp_path):  # noqa: F811
    await home(bot_env, monkeypatch)
    made = await run_json(capsys, "bot", "item", "add", "--title", "T")
    shot = tmp_path / "tela.png"
    shot.write_bytes(PNG)
    log = tmp_path / "build.log"
    log.write_bytes(b"x" * (600 * 1024))  # more than one piece
    result = await run_json(
        capsys, "bot", "item", "comment", "1", "--text", "resultado", "--file", str(shot),
        "--file", str(log),
    )
    event = result["events"][0]
    folder = bot_env.data_dir / "bot-items" / "files" / made["item"]["uid"]
    final_log = folder / f"{event['id']}-1-build.log"
    assert final_log.read_bytes() == log.read_bytes()
    assert event["data"]["images"][0]["path"] == str(folder / f"{event['id']}-0-tela.png")
    assert (folder / f"{event['id']}-0-tela.png").read_bytes() == PNG
    assert event["data"]["text"] == f"resultado\n\n@{final_log}"
    # A comment may be only files; `set --comment` takes them too.
    result = await run_json(capsys, "bot", "item", "comment", "1", "--file", str(shot))
    assert result["events"][0]["data"]["images"]
    moved = await run_json(
        capsys, "bot", "item", "set", "1", "--status", "in-progress", "--comment", "olhe",
        "--file", str(shot),
    )
    assert next(e for e in moved["events"] if e["kind"] == "commented")["data"]["images"]
    assert await cli("bot", "item", "comment", "1", "--text", "t", "--file", str(shot)) == 0
    capsys.readouterr()
    uploads = bot_env.data_dir / "bot-items" / "uploads"
    assert not list(uploads.glob("*"))


async def test_file_limits_post_nothing(server, bot_env, monkeypatch, capsys, tmp_path):  # noqa: F811
    await home(bot_env, monkeypatch)
    await run_json(capsys, "bot", "item", "add", "--title", "T")
    events = len(rows(bot_env, "SELECT id FROM bot_item_events"))
    good = tmp_path / "bom.txt"
    good.write_text("ok")
    images = []
    for n in range(21):
        path = tmp_path / f"i{n}.png"
        path.write_bytes(PNG)
        images.append(str(path))
    others = []
    for n in range(11):
        path = tmp_path / f"o{n}.txt"
        path.write_text("x")
        others.append(str(path))
    huge = tmp_path / "enorme.bin"
    with open(huge, "wb") as handle:
        handle.truncate(51 * 1024 * 1024)  # sparse: only its size is read before it is refused
    folder = tmp_path / "pasta"
    folder.mkdir()
    cases = [
        (images, T.FILES_IMAGES.format(max=20)),
        (others, T.FILES_OTHERS.format(max=10)),
        (["relativo.txt"], T.FILES_FULL_PATH.format(path="relativo.txt")),
        ([str(good), "relativo.txt"], T.FILES_FULL_PATH.format(path="relativo.txt")),
        ([str(tmp_path / "nada.txt")], T.FILES_UNREADABLE.format(path=tmp_path / "nada.txt")),
        ([str(folder)], T.FILES_UNREADABLE.format(path=folder)),
        ([str(good), str(huge)], T.FILES_TOO_BIG.format(path=huge, mb="51.0")),
        ([str(huge), str(good)], T.FILES_TOO_BIG.format(path=huge, mb="51.0")),
    ]
    for paths, message in cases:
        flags = [flag for path in paths for flag in ("--file", path)]
        assert await cli("bot", "item", "comment", "1", "--text", "t", *flags) == 1
        assert capsys.readouterr().err.strip() == f"erro: invalid_argument: {message}{T.NOTHING_POSTED}"
        assert await cli(
            "bot", "item", "set", "1", "--status", "in-progress", "--comment", "t", *flags
        ) == 1
        assert capsys.readouterr().err.strip() == f"erro: invalid_argument: {message}{T.NOTHING_POSTED}"
    # With --json the failure is an envelope on stdout.
    assert await cli("--json", "bot", "item", "comment", "1", "--file", "relativo.txt") == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "invalid_argument"
    assert len(rows(bot_env, "SELECT id FROM bot_item_events")) == events
    uploads = bot_env.data_dir / "bot-items" / "uploads"
    assert not uploads.exists() or not list(uploads.glob("*"))  # nothing was even sent
    # Exactly at the limits it goes.
    assert await cli(
        "bot", "item", "comment", "1", "--text", "ok",
        *[flag for path in [*images[:20], *others[:10]] for flag in ("--file", path)],
    ) == 0
    capsys.readouterr()


async def test_a_file_that_vanishes_while_sending_posts_nothing(  # noqa: F811
    server, bot_env, monkeypatch, capsys, tmp_path
):
    await home(bot_env, monkeypatch)
    await run_json(capsys, "bot", "item", "add", "--title", "T")
    events = len(rows(bot_env, "SELECT id FROM bot_item_events"))
    path = tmp_path / "grande.bin"
    path.write_bytes(b"x" * 1000)
    # The file reads short: it changed after it was measured.
    monkeypatch.setattr(bot_items, "_read_piece", lambda handle, size: b"")
    assert await cli("bot", "item", "comment", "1", "--text", "t", "--file", str(path)) == 1
    assert capsys.readouterr().err.strip() == (
        f"erro: invalid_argument: {T.FILES_UNREADABLE.format(path=path)}{T.NOTHING_POSTED}"
    )
    assert len(rows(bot_env, "SELECT id FROM bot_item_events")) == events


# --- Status words and JSON ------------------------------------------------------------------------------------------


async def test_json_status_wire_names(server, bot_env, monkeypatch, capsys):  # noqa: F811
    await home(bot_env, monkeypatch)
    await run_json(capsys, "bot", "item", "add", "--title", "Um")
    await run_json(capsys, "bot", "item", "add", "--title", "Dois", "--status", "in-progress")
    moved = await run_json(capsys, "bot", "item", "set", "1", "--status", "in-progress")
    assert moved["item"]["status"] == "in_progress"
    needs = await run_json(capsys, "bot", "item", "set", "2", "--status", "needs-you", "--ask", "Vai?")
    assert needs["item"]["status"] == "needs_you"
    listed = await run_json(capsys, "bot", "item", "list", "--status", "in-progress,needs-you")
    assert {row["number"]: row["status"] for row in listed["items"]} == {1: "in_progress", 2: "needs_you"}
    listed = await run_json(capsys, "bot", "item", "list", "--status", "in_progress")
    assert [row["number"] for row in listed["items"]] == [1]
    # The stored word is never a flag value.
    for argv in (
        ("bot", "item", "set", "1", "--status", "working"),
        ("bot", "item", "list", "--status", "working"),
        ("bot", "item", "list", "--status", "done,working"),
        ("bot", "item", "add", "--title", "x", "--status", "working"),
        ("bot", "item", "add", "--title", "x", "--status", "waiting"),
    ):
        assert await cli(*argv) == 2, argv
        assert capsys.readouterr().err.count("erro:") == 1
    assert await cli("bot", "item", "set", "1", "--status", "working") == 2
    assert T.STATUS_FLAG in capsys.readouterr().err
    assert await cli("bot", "item", "add", "--title", "x", "--status", "waiting") == 2
    assert T.ADD_STATUS_FLAG in capsys.readouterr().err
    # The words in the list lines are the ones the agent reads.
    assert await cli("bot", "item", "list", "--status", "needs-you") == 0
    assert capsys.readouterr().out.startswith("2  Needs you  Dois")


async def test_expected_version_flag(server, bot_env, monkeypatch, capsys):  # noqa: F811
    await home(bot_env, monkeypatch)
    made = await run_json(capsys, "bot", "item", "add", "--title", "Um")
    for value in ("0", "-1", "x", "1.5", ""):
        assert await cli("bot", "item", "set", "1", "--expected-version", value, "--title", "Novo") == 2
        assert T.EXPECTED_VERSION_FLAG in capsys.readouterr().err
    version = made["item"]["version"]
    assert await cli("bot", "item", "set", "1", "--expected-version", str(version), "--title", "Novo") == 0
    capsys.readouterr()
    assert await cli("bot", "item", "set", "1", "--expected-version", str(version), "--title", "Outro") == 1
    assert capsys.readouterr().err.startswith("erro: item_changed:")


# --- Who may, exit codes ------------------------------------------------------------------------------------------


async def test_a_worker_cannot_write_but_reads(server, bot_env, monkeypatch, capsys):  # noqa: F811
    env = bot_env
    ana = await home(env, monkeypatch)
    await run_json(capsys, "bot", "item", "add", "--title", "Um")
    worker = side_chat(env, ana, "Worker")
    with closing(env.conn()) as conn, conn:
        insert_run(conn, "run_w")
        insert_task(conn, "task_w", "run_w")
        insert_dispatch(
            conn, "ctx_w", "run_w", "task_w", status="dispatched", assignee_session_id=worker,
            creator_session_id=ana.chat_session_id,
        )
        insert_worker(conn, "ctx_w")
    as_session(monkeypatch, env, worker)
    assert await cli("bot", "item", "add", "--title", "do worker") == 1
    assert capsys.readouterr().err.strip() == f"erro: forbidden: {T.WRITER_ONLY_CHAT}"
    assert await cli("bot", "item", "set", "1", "--status", "done") == 1
    assert "erro: forbidden:" in capsys.readouterr().err
    assert await cli("bot", "item", "comment", "1", "--text", "t") == 1
    assert await cli("bot", "item", "list") == 0
    assert capsys.readouterr().out.startswith("1  Planned  Um")
    assert len(rows(env, "SELECT number FROM bot_items")) == 1
    # The person at the terminal, and a conversation that is no bot's, are told the same.
    monkeypatch.delenv(ENV_SESSION_TOKEN)
    assert await cli("bot", "item", "add", "--title", "x") == 1
    assert capsys.readouterr().err.strip() == f"erro: forbidden: {T.WRITER_ONLY_CHAT}"
    assert await cli("bot", "item", "list") == 1
    assert capsys.readouterr().err.strip() == f"erro: invalid_argument: {T.READ_NEEDS_BOT}"
    assert await cli("bot", "item", "list", "--bot", "Ana") == 0
    capsys.readouterr()


async def test_exit_codes(server, bot_env, monkeypatch, capsys, tmp_path):  # noqa: F811
    await home(bot_env, monkeypatch)
    assert await cli("bot", "item", "add", "--title", "Um") == 0  # ok
    capsys.readouterr()
    assert await cli("bot", "item", "show", "99") == 1  # an answer that is an error
    assert capsys.readouterr().err.strip() == f"erro: not_found: {T.ITEM_NOT_FOUND.format(n=99)}"
    assert await cli("--json", "bot", "item", "show", "99") == 1
    failure = json.loads(capsys.readouterr().out)
    assert failure["ok"] is False and failure["error"]["code"] == "not_found"
    assert await cli("bot", "item", "add") == 2  # wrong usage
    assert "falta --title" in capsys.readouterr().err
    assert await cli("bot", "item", "set") == 2
    capsys.readouterr()
    assert await cli("bot", "item", "set", "1", "--nope") == 2
    capsys.readouterr()
    assert await cli("bot", "item") == 2
    capsys.readouterr()
    assert await cli("bot", "item", "link", "1") == 2  # a link needs a ref
    capsys.readouterr()
    assert await cli("bot", "item", "show", "1", "--after", "nada") == 1
    assert "erro: invalid_argument:" in capsys.readouterr().err
    monkeypatch.setenv(ENV_RUNTIME_SOCKET, str(tmp_path / "nada.sock"))  # the Maestro is not running
    for argv in (("add", "--title", "x"), ("list",), ("show", "1"), ("comment", "1", "--text", "t")):
        assert await cli("bot", "item", *argv) == 3
        assert "O Maestro não está rodando" in capsys.readouterr().err
    assert await cli("--json", "bot", "item", "list") == 3
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "runtime_not_running"
    assert not os.path.exists(tmp_path / "nada.sock")


async def test_the_other_bots_item_is_read_and_linked_but_not_changed(  # noqa: F811
    server, bot_env, monkeypatch, capsys
):
    env = bot_env
    ana = await ready_bot(env, "Ana")
    bia = await ready_bot(env, "Bia")
    as_session(monkeypatch, env, bia.chat_session_id)
    await run_json(capsys, "bot", "item", "add", "--title", "Do Bia")
    as_session(monkeypatch, env, ana.chat_session_id)
    shown = await run_json(capsys, "bot", "item", "show", "1", "--bot", "Bia")
    assert shown["item"]["owner"]["name"] == "Bia"
    linked = await run_json(capsys, "bot", "item", "link", "1", "pr:org/repo#5")
    assert linked["for"] == "Bia"
    assert await cli("bot", "item", "done", "1") == 1
    assert capsys.readouterr().err.startswith("erro: not_owner:")
    assert await cli("bot", "item", "comment", "1", "--text", "oi") == 1
    assert capsys.readouterr().err.startswith("erro: not_owner:")
