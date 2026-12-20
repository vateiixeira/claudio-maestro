"""Entry point of the `maestro` command.

Exit codes: 0 ok, 1 error from the runtime, 2 wrong usage (argparse), 3 Maestro not running.
"""

import argparse
import os
import re
import sys
from typing import NoReturn

from claudio_maestro.bots.items_texts import ASK_FLAG_MULTI
from claudio_maestro.maestro_cli import automations as automations_cli
from claudio_maestro.maestro_cli import bot_github, bot_items, client, output, skills
from claudio_maestro.maestro_cli import bots as bots_cli
from claudio_maestro.maestro_cli import orchestration as orchestration_cli
from claudio_maestro.maestro_cli import workspace as workspace_cli
from claudio_maestro.maestro_cli.output import (
    EXIT_NOT_RUNNING,
    EXIT_OK,
    EXIT_RUNTIME_ERROR,
    EXIT_USAGE,
)
from claudio_maestro.runtime_rpc import ENV_SESSION_TOKEN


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
    if match := re.match(r"the following arguments are required: (--.*)", message):
        return f"falta {match.group(1)}"
    if "--multi: ignored explicit argument" in message:
        return ASK_FLAG_MULTI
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
    orchestration_cli.register(commands, flags)
    bots_cli.register(commands, flags)
    workspace_cli.register(commands, flags)
    automations_cli.register(commands, flags)
    skills_parser = commands.add_parser(
        "skills", parents=[flags], help="guias para agentes sobre como usar o maestro"
    )
    skills_commands = skills_parser.add_subparsers(
        dest="skills_command", required=True, metavar="comando"
    )
    get = skills_commands.add_parser("get", parents=[flags], help="imprime um guia")
    get.add_argument("name", help="nome do guia (orchestration, bots, automations)")
    get.add_argument("--reference", help="imprime só um documento de referência")
    return parser


def _skills_get(args: argparse.Namespace) -> int:
    as_json = getattr(args, "json", False)
    try:
        text = skills.load_skill(
            args.name, full=getattr(args, "full", False), reference=args.reference
        )
    except KeyError as exc:
        what = f"referência {args.reference}" if args.reference else f"guia {args.name}"
        failure = output.error_envelope("skill_not_found", f"Não achei o {what}: {exc.args[0]}")
        return output.print_failure(output.error_text(failure), EXIT_RUNTIME_ERROR, as_json, failure)
    except ValueError as exc:
        failure = output.error_envelope("invalid_argument", str(exc))
        return output.print_failure(output.error_text(failure), EXIT_RUNTIME_ERROR, as_json, failure)
    if as_json:
        print(output.envelope_line({"ok": True, "result": {"name": args.name, "text": text}}))
    else:
        print(text, end="" if text.endswith("\n") else "\n")
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args, extra = parser.parse_known_args(argv)
    if extra:
        if getattr(args, "command_spec", None) in (bot_github.CONNECTORS, bot_github.REPLY):
            unknown_flags = [value.split("=", 1)[0] for value in extra if value.startswith("--")]
            if unknown_flags:
                parser.error(f"estas opções não existem no Maestro: {', '.join(unknown_flags)}")
        parser.error(f"unrecognized arguments: {' '.join(extra)}")
    if getattr(args, "command_spec", None) is bot_github.REPLY and getattr(args, "full", False):
        parser.error("estas opções não existem no Maestro: --full")
    as_json = getattr(args, "json", False)
    full = getattr(args, "full", False)
    socket_path = client.default_socket_path()
    token = os.environ.get(ENV_SESSION_TOKEN) or None
    if args.command == "skills":
        return _skills_get(args)
    if args.command == "automations":
        return automations_cli.run(args, socket_path=socket_path, token=token)
    if args.command in ("orchestration", "bot", "repo", "worktree"):
        if isinstance(getattr(args, "command_spec", None), bot_items.ItemSpec):
            # `--ask` and the flags that belong to it are read in the order they were typed.
            args.raw_argv = list(sys.argv[1:] if argv is None else argv)
            return bot_items.run(args, socket_path=socket_path, token=token)
        if args.command_spec is bot_github.CONNECTORS and args.offer is not None:
            args.command_spec = bot_github.OFFER
        return orchestration_cli.run(args, socket_path=socket_path, token=token)
    try:
        envelope = client.call("status", {}, socket_path=socket_path, token=token)
    except client.RuntimeNotRunning as exc:
        failure = output.error_envelope("runtime_not_running", str(exc))
        return output.print_failure(str(exc), EXIT_NOT_RUNNING, as_json, failure)
    except client.RuntimeCallError as exc:
        failure = output.error_envelope(exc.code, str(exc))
        return output.print_failure(
            output.error_text(failure), EXIT_RUNTIME_ERROR, as_json, failure
        )
    if not envelope["ok"]:
        return output.print_failure(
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
