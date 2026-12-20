"""The local GitHub connector's bot commands."""

import argparse
import re
import sys
import uuid
from pathlib import Path
from typing import Any

from claudio_maestro.github import reply
from claudio_maestro.maestro_cli.orchestration import Spec, UsageError

_NOTE = re.compile(r"(.+?):([0-9]+):(.+)", re.DOTALL)


def _connector_flags(parser: argparse.ArgumentParser) -> None:
    parser.description = "Mostra o estado do gh e os repositórios vigiados pelas automações deste bot."
    parser.add_argument("--offer", choices=["github"], help="mostra ao dono um cartão do GitHub neste chat")


def _reply_flags(parser: argparse.ArgumentParser) -> None:
    parser.description = "Responde na issue ou no pull request do GitHub que acordou este turno."
    parser.epilog = (
        "Com notas, publica uma revisão de comentário no PR com --text como corpo. Numa issue, "
        "as notas seguem o texto. Em outras conversas, use gh. Passe texto de várias linhas com --text-file."
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--text", help="comentário ou corpo da revisão")
    source.add_argument("--text-file", metavar="CAMINHO|-", help="lê o texto de um arquivo ou de stdin (-)")
    parser.add_argument("--note", action="append", default=[], metavar="CAMINHO:LINHA:TEXTO",
                        help="nota numa linha de código (repetível, até 30)")
    parser.add_argument("--react", metavar="EMOJI", help="só reage ao comentário, issue ou PR")


def _file_text(path: str) -> str:
    try:
        if path == "-":
            return sys.stdin.read(reply.MAX_TEXT + 1)
        with Path(path).open(encoding="utf-8") as file:
            return file.read(reply.MAX_TEXT + 1)
    except (OSError, UnicodeError) as exc:
        raise UsageError(f"Não consegui ler --text-file: {exc}") from exc


def _reply_params(args: argparse.Namespace) -> dict[str, Any]:
    text = _file_text(args.text_file) if args.text_file is not None else args.text or ""
    notes = []
    try:
        if len(args.note) > reply.MAX_NOTES:
            raise ValueError(f"Use at most {reply.MAX_NOTES} review notes.")
        for value in args.note:
            found = _NOTE.fullmatch(value)
            if not found or len(found[2]) > 10:
                raise ValueError("Invalid review note. Use --note path:line:text.")
            notes.append(reply.note(found[1], int(found[2]), found[3]))
        text, notes, react = reply.body_of({"text": text, "notes": notes, "react": args.react})
    except ValueError as exc:
        raise UsageError(str(exc)) from exc
    params = {"replyId": str(uuid.uuid4()), "text": text, "notes": notes}
    if react is not None:
        params["react"] = react
    return params


CONNECTORS = Spec(
    "bot-connectors", "bots.connectors", "mostra a conexão do bot com o GitHub",
    _connector_flags, lambda args: {}, lambda result, args: result["short"],
)
OFFER = Spec(
    "bot-connectors", "bots.connectors.offer", CONNECTORS.help,
    _connector_flags, lambda args: {"offer": args.offer}, lambda result, args: result["short"],
)
REPLY = Spec(
    "bot-reply", "bots.reply", "responde no GitHub onde este turno foi acordado",
    _reply_flags, _reply_params, lambda result, args: result["short"],
    wait_ms=lambda params: 120_000,
)
