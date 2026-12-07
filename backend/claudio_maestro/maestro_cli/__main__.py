"""Entry point of the `maestro` command.

Exit codes: 0 ok, 1 error from the runtime, 2 wrong usage (argparse), 3 Maestro not running.
"""

import argparse
import os
import re
import sys
from typing import Any, NoReturn

from claudio_maestro.maestro_cli import client, output
from claudio_maestro.runtime_rpc import ENV_SESSION_TOKEN

EXIT_OK = 0
EXIT_RUNTIME_ERROR = 1
EXIT_USAGE = 2
EXIT_NOT_RUNNING = 3


class _Parser(argparse.ArgumentParser):
    """An argparse parser that speaks Portuguese and exits with 2 on wrong usage."""

    def format_usage(self) -> str:
        return super().format_usage().replace("usage:", "uso:", 1)

    def format_help(self) -> str:
        return (
            super()
            .format_help()
            .replace("usage:", "uso:", 1)
            .replace("positional arguments:", "comandos:", 1)
            .replace("options:", "opções:", 1)
            .replace("show this help message and exit", "mostra esta ajuda e sai", 1)
        )

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(EXIT_USAGE, f"{self.prog}: erro: {_translate(message)}\n")


def _translate(message: str) -> str:
    """The argparse messages this command can hit, in Portuguese."""
    if message.startswith("the following arguments are required"):
        return "falta o comando (use `maestro status`)"
    if match := re.search(r"invalid choice: '(.*?)'", message):
        return f"comando desconhecido: {match.group(1)} (use `maestro status`)"
    if message.startswith("unrecognized arguments:"):
        return "argumentos não reconhecidos:" + message.removeprefix(
            "unrecognized arguments:"
        )
    return message


def _global_flags() -> argparse.ArgumentParser:
    flags = _Parser(add_help=False)
    # SUPPRESS keeps a flag given before the subcommand from being reset by the subparser.
    flags.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="imprime a resposta numa linha de JSON",
    )
    flags.add_argument(
        "--full",
        action="store_true",
        default=argparse.SUPPRESS,
        help="imprime o resultado completo, indentado",
    )
    return flags


def _parser() -> argparse.ArgumentParser:
    flags = _global_flags()
    parser = _Parser(
        prog="maestro",
        description="Fala com o Maestro que está rodando.",
        parents=[flags],
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="comando")
    commands.add_parser(
        "status",
        parents=[flags],
        help="mostra se o Maestro responde e quem está chamando",
    )
    return parser


def _print_failure(
    text: str, exit_code: int, as_json: bool, envelope: dict[str, Any]
) -> int:
    """`text` on stderr, or with `--json` the error `envelope` on stdout."""
    if as_json:
        print(output.envelope_line(envelope))
    else:
        print(text, file=sys.stderr)
    return exit_code


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    as_json = getattr(args, "json", False)
    full = getattr(args, "full", False)
    socket_path = client.default_socket_path()
    token = os.environ.get(ENV_SESSION_TOKEN) or None
    try:
        envelope = client.call("status", {}, socket_path=socket_path, token=token)
    except client.RuntimeNotRunning as exc:
        failure = output.error_envelope("runtime_not_running", str(exc))
        return _print_failure(str(exc), EXIT_NOT_RUNNING, as_json, failure)
    except client.RuntimeCallError as exc:
        failure = output.error_envelope(exc.code, str(exc))
        return _print_failure(
            output.error_text(failure), EXIT_RUNTIME_ERROR, as_json, failure
        )
    if not envelope["ok"]:
        return _print_failure(
            output.error_text(envelope), EXIT_RUNTIME_ERROR, as_json, envelope
        )
    if as_json:
        print(output.envelope_line(envelope))
    elif full:
        print(output.full_text(envelope.get("result")))
    else:
        print(output.status_text(envelope.get("result") or {}))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
