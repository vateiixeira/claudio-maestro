"""`maestro bot item <command>`: the items of a bot, as the bot reads and writes them (RB C.3; SPEC 4.9).

`add`, `set`, `comment`, `done`, `cancel` and `link` are what a bot's chat writes, `list` and `show`
what anyone reads. Each builds the parameters of one `bots.items.*` method of the runtime socket and
prints its `short` text (`--json`: the answer line; `--full`: all of it, indented). Who writes is the
chat the call comes from, never a flag.

Four things set these commands apart from the rest of `maestro`:
- `--ask` groups the `--option`, `--recommended` and `--multi` that come after it, so the order of the
  command line matters; argparse keeps no order across flags, so `ask_groups` reads the raw arguments
  again and checks its count against argparse's;
- every text flag has a `-file` twin (`-` reads stdin), except the title;
- `--file` is read here, not by the Maestro: the limits are checked first, then the bytes go in pieces
  (`bots.items.files.*`) and the comment names the uploads. A bad file posts nothing;
- a status word is `planned`, `in-progress`, `waiting`, `needs-you`, `done` or `canceled`; the stored
  `working` is never a flag value (`--json` spells it `in_progress`).
"""

import argparse
import base64
import stat
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from claudio_maestro.bots import items_files
from claudio_maestro.bots import items_texts as T
from claudio_maestro.maestro_cli import client, output
from claudio_maestro.maestro_cli.orchestration import (
    UsageError,
    _compact,
    _int,
    _read_text,
)

PIECE_BYTES = items_files.CHUNK_MAX

# The texts of this module, none of them in the plan's "Textos" (decisão do Claude).
USAGE_ERROR = "maestro bot item {command}: erro: {error}"
CHAT_AND_HERE = "Use --chat ou --here, não os dois."

_STATUS_WORDS = {
    "planned": "planned", "in-progress": "in_progress", "in_progress": "in_progress",
    "waiting": "waiting", "needs-you": "needs_you", "needs_you": "needs_you", "done": "done",
    "canceled": "canceled",
}
_ADD_STATUSES = ("planned", "in_progress")
# The flags that take a value, the `--ask` ones included: what the reading of the raw arguments skips.
_VALUE_FLAGS = frozenset({
    "--title", "--description", "--done-means", "--status", "--comment", "--note", "--reason", "--text",
    "--expected-version", "--file", "--link", "--bot", "--chat", "--limit", "--cursor", "--after",
    "--description-file", "--done-means-file", "--comment-file", "--note-file", "--reason-file",
    "--text-file", "--ask", "--option", "--recommended", "--for",
})


class AdmissionError(Exception):
    """A file the command cannot attach: said with `NOTHING_POSTED`, exit 1."""


class _Exit(Exception):
    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class ItemSpec:
    name: str
    method: str
    help: str
    flags: Callable[[argparse.ArgumentParser], None]
    # The parameters of the call and the paths of the files to attach (`--file`).
    build: Callable[[argparse.Namespace], tuple[dict[str, Any], list[str]]]


# --- --status ----------------------------------------------------------------------------------------


def _status(value: str, *, add: bool = False) -> str:
    word = _STATUS_WORDS.get(value.strip())
    if word is None:
        raise UsageError(T.STATUS_FLAG)
    if add and word not in _ADD_STATUSES:
        raise UsageError(T.ADD_STATUS_FLAG)
    return word


def _statuses(value: str | None) -> list[str] | None:
    if value is None:
        return None
    return [_status(word) for word in value.split(",") if word.strip()] or None


# --- --ask and the flags that belong to it -------------------------------------------------------------


def ask_groups(raw: list[str], args: argparse.Namespace) -> list[dict[str, Any]] | None:
    """The questions of the `--ask` flags, each with the `--option`s, `--recommended` and `--multi`
    that come after it and before the next `--ask`: `[{prompt, options: [{label, detail?}],
    recommended? (from 0), multi?}]`, or None without `--ask`.

    A flag's value is the argument after it (or what follows `=`). What argparse counted is checked
    against what is read here, and a mismatch is refused (`ASK_FLAG_UNREADABLE`)."""
    asks: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    seen = {"--ask": 0, "--option": 0, "--recommended": 0, "--multi": 0}
    index = 0
    while index < len(raw):
        token = raw[index]
        index += 1
        if token == "--":
            break
        if not token.startswith("--"):
            continue
        name, has_value, inline = token.partition("=")
        value: str | None = inline if has_value else None
        if name == "--multi":
            if has_value:
                raise UsageError(T.ASK_FLAG_MULTI)
            if current is None:
                raise UsageError(T.ASK_FLAG_ORDER)
            current["multi"] = True
            seen[name] += 1
            continue
        if name not in _VALUE_FLAGS:
            continue
        if value is None and index < len(raw) and not raw[index].startswith("--"):
            value = raw[index]
            index += 1
        if name not in seen:
            continue
        seen[name] += 1
        text = (value or "").strip()
        if name == "--ask":
            if not text:
                raise UsageError(T.ASK_FLAG_QUESTION)
            current = {"prompt": text, "options": []}
            asks.append(current)
        elif name == "--option":
            if current is None:
                raise UsageError(T.ASK_FLAG_ORDER)
            if not text:
                raise UsageError(T.ASK_FLAG_OPTION_VALUE)
            # The first `|` splits the label from the hint, and both are trimmed (as the Orca does).
            label, _, detail = text.partition("|")
            if not label.strip():
                raise UsageError(T.ASK_FLAG_OPTION_VALUE)
            option = {"label": label.strip()}
            if detail.strip():
                option["detail"] = detail.strip()
            current["options"].append(option)
        else:  # --recommended
            number = int(text) if text.isascii() and text.isdigit() else 0
            if current is None or not 1 <= number <= len(current["options"]):
                raise UsageError(T.ASK_FLAG_RECOMMENDED)
            current["recommended"] = number - 1
    counted = {
        "--ask": len(args.ask or []), "--option": len(args.option or []),
        "--recommended": len(args.recommended or []), "--multi": len(args.multi or []),
    }
    if counted != seen:
        raise UsageError(T.ASK_FLAG_UNREADABLE)
    return asks or None


# --- Files -------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Attachment:
    path: Path
    shown: str
    name: str
    size: int
    image: bool


def _is_image(head: bytes) -> bool:
    return (
        head.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a"))
        or (head[:4] == b"RIFF" and head[8:12] == b"WEBP")
    )


def admit(paths: list[str]) -> list[Attachment]:
    """The files to attach, checked before any byte is sent: absolute path, a readable regular file
    of at most 50 MB, at most 20 images and 10 other files. One bad file refuses all of them."""
    found: list[Attachment] = []
    for shown in paths:
        path = Path(shown)
        if not path.is_absolute():
            raise AdmissionError(T.FILES_FULL_PATH.format(path=shown))
        try:
            status = path.stat()
            if not stat.S_ISREG(status.st_mode):
                raise OSError(shown)
            with open(path, "rb") as handle:
                head = handle.read(12)
        except OSError:
            raise AdmissionError(T.FILES_UNREADABLE.format(path=shown)) from None
        if status.st_size > items_files.MAX_FILE_BYTES:
            raise AdmissionError(
                T.FILES_TOO_BIG.format(path=shown, mb=f"{status.st_size / (1024 * 1024):.1f}")
            )
        found.append(Attachment(path, shown, path.name, status.st_size, _is_image(head)))
    images = sum(1 for file in found if file.image)
    if images > items_files.MAX_IMAGES:
        raise AdmissionError(T.FILES_IMAGES.format(max=items_files.MAX_IMAGES))
    if len(found) - images > items_files.MAX_OTHERS:
        raise AdmissionError(T.FILES_OTHERS.format(max=items_files.MAX_OTHERS))
    return found


def _read_piece(handle: Any, size: int) -> bytes:
    return handle.read(size)


# --- Reading flags --------------------------------------------------------------------------------------------


def _twins(parser: argparse.ArgumentParser, name: str, help_: str) -> None:
    parser.add_argument(f"--{name}", help=help_)
    parser.add_argument(f"--{name}-file", help=f"como --{name}, lendo de um arquivo (`-` lê o stdin)")


def _text(args: argparse.Namespace, name: str, *, required: bool = False) -> str | None:
    return _read_text(args, name, required=required)


def _expected_version(args: argparse.Namespace) -> int | None:
    value = args.expected_version
    if value is None:
        return None
    if not value.isascii() or not value.isdigit() or int(value) < 1:
        raise UsageError(T.EXPECTED_VERSION_FLAG)
    return int(value)


def _id_flag(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("id", help="o número do item")


def _add_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--title", required=True, help="o título do item")
    _twins(parser, "description", "os detalhes, em markdown (vazio apaga)")
    _twins(parser, "done-means", "o que faz o item estar feito")
    parser.add_argument("--status", help="planned (padrão) ou in-progress")
    parser.add_argument(
        "--link", action="append", help="um worker (dispatch:<id>), um PR (pr:<dono/repo#n> ou a URL), "
        "uma URL ou um caminho de arquivo; repita para vários",
    )
    parser.add_argument(
        "--for", dest="for_bot", metavar="bot:<nome>",
        help="faz o item para outro bot, que o recebe no correio como um handoff",
    )
    parser.add_argument(
        "--chat", metavar="chat:<id>",
        help="o chat que fica com o item (do bot do --for, ou outro chat deste bot); sem ele, o Home Chat",
    )


def _add_params(args: argparse.Namespace) -> tuple[dict[str, Any], list[str]]:
    return _compact({
        "title": args.title, "description": _text(args, "description"),
        "doneMeans": _text(args, "done_means"),
        "status": _status(args.status, add=True) if args.status is not None else None,
        "links": args.link or None, "for": args.for_bot, "chat": args.chat,
    }), []


def _set_flags(parser: argparse.ArgumentParser) -> None:
    _id_flag(parser)
    parser.add_argument("--expected-version", help="a Version que o `show` imprimiu; recusa se o item mudou")
    parser.add_argument("--title", help="o novo título")
    _twins(parser, "description", "os novos detalhes (vazio apaga)")
    _twins(parser, "done-means", "o novo `done means` (vazio apaga)")
    parser.add_argument(
        "--status", help="planned, in-progress, waiting (com --note), needs-you, done ou canceled (com --reason)"
    )
    _twins(parser, "comment", "o comentário que vai com a mudança (no needs-you, o contexto da pergunta)")
    parser.add_argument("--file", action="append", help="anexa um arquivo ao --comment; repita para vários")
    parser.add_argument(
        "--ask", action="append", nargs="?", const="",
        help="uma pergunta ao dono (com --status needs-you); repita para várias",
    )
    parser.add_argument(
        "--option", action="append", nargs="?", const="",
        help="uma opção da --ask anterior: \"<rótulo>\" ou \"<rótulo> | <dica>\"",
    )
    parser.add_argument(
        "--recommended", action="append", nargs="?", const="",
        help="o número (de 1) da opção recomendada, entre as dadas antes dele",
    )
    parser.add_argument(
        "--multi", action="append_const", const=True,
        help="a --ask anterior aceita várias opções numa resposta (sem valor)",
    )
    _twins(parser, "note", "o que ele espera (com --status waiting) ou a nota de fechamento")
    _twins(parser, "reason", "por que foi cancelado (com --status canceled)")


def _set_params(args: argparse.Namespace) -> tuple[dict[str, Any], list[str]]:
    asks = ask_groups(args.raw_argv, args)
    return _compact({
        "id": args.id, "expectedVersion": _expected_version(args), "title": args.title,
        "description": _text(args, "description"), "doneMeans": _text(args, "done_means"),
        "status": _status(args.status) if args.status is not None else None,
        "comment": _text(args, "comment"), "note": _text(args, "note"), "reason": _text(args, "reason"),
        "asks": asks,
    }), list(args.file or [])


def _comment_flags(parser: argparse.ArgumentParser) -> None:
    _id_flag(parser)
    _twins(parser, "text", "o comentário")
    parser.add_argument("--file", action="append", help="anexa um arquivo; repita para vários")


def _comment_params(args: argparse.Namespace) -> tuple[dict[str, Any], list[str]]:
    return _compact({"id": args.id, "text": _text(args, "text")}), list(args.file or [])


def _done_flags(parser: argparse.ArgumentParser) -> None:
    _id_flag(parser)
    _twins(parser, "note", "uma nota de fechamento")


def _done_params(args: argparse.Namespace) -> tuple[dict[str, Any], list[str]]:
    return _compact({"id": args.id, "note": _text(args, "note")}), []


def _cancel_flags(parser: argparse.ArgumentParser) -> None:
    _id_flag(parser)
    _twins(parser, "reason", "por que o item foi abandonado")


def _cancel_params(args: argparse.Namespace) -> tuple[dict[str, Any], list[str]]:
    return {"id": args.id, "reason": _text(args, "reason", required=True)}, []


def _link_flags(parser: argparse.ArgumentParser) -> None:
    _id_flag(parser)
    parser.add_argument(
        "refs", nargs="+", metavar="ref",
        help="dispatch:<id>, pr:<dono/repo#n> (ou a URL do PR), uma URL ou um caminho de arquivo",
    )


def _link_params(args: argparse.Namespace) -> tuple[dict[str, Any], list[str]]:
    return {"id": args.id, "refs": list(args.refs)}, []


def _bot_flag(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--bot", help="o bot a ler (nome ou id); sem isto, o bot deste chat")


def _list_flags(parser: argparse.ArgumentParser) -> None:
    _bot_flag(parser)
    parser.add_argument(
        "--status", help="só estes status, separados por vírgula (vale mais que --all): planned, "
        "in-progress, waiting, needs-you, done, canceled",
    )
    parser.add_argument("--all", action="store_true", help="inclui os itens fechados")
    parser.add_argument("--chat", help="só os itens deste chat (chat:<id>)")
    parser.add_argument("--here", action="store_true", help="só os itens deste chat")
    parser.add_argument("--link", help="só os itens que ligam este PR, URL, arquivo ou worker")
    parser.add_argument("--limit", type=_int, help="itens por página (padrão 50, no máximo 100)")
    parser.add_argument("--cursor", help="o cursor que a página anterior imprimiu")


def _list_params(args: argparse.Namespace) -> tuple[dict[str, Any], list[str]]:
    if args.chat and args.here:
        raise UsageError(CHAT_AND_HERE)
    return _compact({
        "bot": args.bot, "status": _statuses(args.status), "all": args.all, "chat": args.chat,
        "here": args.here, "link": args.link, "limit": args.limit, "cursor": args.cursor,
    }), []


def _show_flags(parser: argparse.ArgumentParser) -> None:
    _id_flag(parser)
    _bot_flag(parser)
    parser.add_argument("--after", help="só os eventos depois deste (por exemplo e41)")


def _show_params(args: argparse.Namespace) -> tuple[dict[str, Any], list[str]]:
    return _compact({"id": args.id, "bot": args.bot, "after": args.after}), []


SPECS = (
    ItemSpec("add", "bots.items.add", "cria um item para acompanhar uma entrega ou decisão do dono",
             _add_flags, _add_params),
    ItemSpec("set", "bots.items.set", "muda título, detalhes, `done means` ou status de um item",
             _set_flags, _set_params),
    ItemSpec("comment", "bots.items.comment", "comenta num item o que o dono vai querer ler depois",
             _comment_flags, _comment_params),
    ItemSpec("done", "bots.items.done", "fecha um item cujo `done means` foi cumprido",
             _done_flags, _done_params),
    ItemSpec("cancel", "bots.items.cancel", "fecha um item abandonado, com o motivo",
             _cancel_flags, _cancel_params),
    ItemSpec("link", "bots.items.link", "liga workers, PRs, URLs ou arquivos a um item",
             _link_flags, _link_params),
    ItemSpec("list", "bots.items.list", "lista os itens de um bot, o que mudou por último primeiro",
             _list_flags, _list_params),
    ItemSpec("show", "bots.items.show", "mostra um item e a atividade dele", _show_flags, _show_params),
)


def register(item: Any, flags: argparse.ArgumentParser) -> None:
    """Add the commands of `bot item` to its parser."""
    sub = item.add_subparsers(dest="item_command", required=True, metavar="comando")
    for spec in SPECS:
        # No abbreviations: `--as` must not read as `--ask`, and the raw arguments are read by exact name.
        parser = sub.add_parser(spec.name, parents=[flags], help=spec.help, allow_abbrev=False)
        spec.flags(parser)
        parser.set_defaults(command_spec=spec)


# --- Running ---------------------------------------------------------------------------------------------------------


def run(args: argparse.Namespace, *, socket_path: Path, token: str | None) -> int:
    """Run the command the parser chose: read the files, send them, make the call and print its
    answer. The exit code of the process."""
    spec: ItemSpec = args.command_spec
    as_json = getattr(args, "json", False)
    full = getattr(args, "full", False)

    def fail(text: str, code: int, envelope: dict[str, Any]) -> _Exit:
        return _Exit(output.print_failure(text, code, as_json, envelope))

    def call(method: str, params: dict[str, Any]) -> dict[str, Any]:
        try:
            envelope = client.call(method, params, socket_path=socket_path, token=token)
        except client.RuntimeNotRunning as exc:
            raise fail(str(exc), output.EXIT_NOT_RUNNING, output.error_envelope("runtime_not_running", str(exc))) from None
        except client.RuntimeCallError as exc:
            failure = output.error_envelope(exc.code, str(exc))
            raise fail(output.error_text(failure), output.EXIT_RUNTIME_ERROR, failure) from None
        if not envelope["ok"]:
            raise fail(output.error_text(envelope), output.EXIT_RUNTIME_ERROR, envelope)
        return envelope

    try:
        params, paths = spec.build(args)
    except UsageError as error:
        print(USAGE_ERROR.format(command=spec.name, error=error), file=sys.stderr)
        return output.EXIT_USAGE
    try:
        try:
            attachments = admit(paths)
            uploads = [_upload(attachment, call) for attachment in attachments]
        except AdmissionError as error:
            message = f"{error}{T.NOTHING_POSTED}"
            raise fail(
                output.error_text(output.error_envelope("invalid_argument", message)),
                output.EXIT_RUNTIME_ERROR, output.error_envelope("invalid_argument", message),
            ) from None
        if uploads:
            params["files"] = uploads
        envelope = call(spec.method, params)
    except _Exit as stop:
        return stop.code
    result = envelope.get("result") or {}
    if as_json and full:
        print(output.full_text(envelope))
    elif as_json:
        print(output.envelope_line(envelope))
    elif full:
        print(output.full_text(result))
    else:
        print(result["short"])
    return output.EXIT_OK


def _upload(attachment: Attachment, call: Callable[[str, dict[str, Any]], dict[str, Any]]) -> str:
    """Send one file in pieces: the id of its upload."""
    begun = call("bots.items.files.begin", {
        "name": attachment.name, "bytes": attachment.size, "image": attachment.image,
    })
    upload = begun["result"]["upload"]
    sent = 0
    try:
        with open(attachment.path, "rb") as handle:
            while sent < attachment.size:
                piece = _read_piece(handle, min(PIECE_BYTES, attachment.size - sent))
                if not piece:
                    raise AdmissionError(T.FILES_UNREADABLE.format(path=attachment.shown))
                call("bots.items.files.chunk", {
                    "upload": upload, "data": base64.b64encode(piece).decode("ascii"), "offset": sent,
                })
                sent += len(piece)
    except OSError:
        raise AdmissionError(T.FILES_UNREADABLE.format(path=attachment.shown)) from None
    call("bots.items.files.end", {"upload": upload})
    return upload

