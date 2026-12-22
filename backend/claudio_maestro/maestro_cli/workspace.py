"""`maestro repo list` and `maestro worktree ps`: the projects of the person and what runs in them,
for an agent that has to find where some work belongs before it hands it to a worker (RB B.4, SPEC
3 and 4.14). The commands share the run loop of `maestro orchestration`."""

import argparse
from typing import Any

from claudio_maestro.bots import texts
from claudio_maestro.maestro_cli.orchestration import Spec, _compact


def _repo_short(result: dict[str, Any], args: argparse.Namespace) -> str:
    if not result["repos"]:
        return texts.CLI_REPO_NONE
    lines: list[str] = []
    for repo in result["repos"]:
        lines.append(
            texts.CLI_REPO_LINE.format(id=repo["id"], name=repo["name"], path=repo["path"])
            + ("" if repo["available"] else texts.CLI_REPO_MISSING)
        )
        lines += [texts.CLI_REPO_REPOSITORY.format(path=path) for path in repo["repositories"]]
    return "\n".join(lines)


def _ps_line(row: dict[str, Any]) -> str:
    return texts.CLI_PS_LINE.format(
        project=row["project"] or "?",
        folder=row["folder"] or "?",
        title=row["title"] or texts.CLI_CHAT_UNTITLED,
        state=row["state"],
        asked=texts.CLI_PS_ASKED.format(text=row["lastAsked"]) if row["lastAsked"] else "",
        said=texts.CLI_PS_SAID.format(text=row["lastSaid"]) if row["lastSaid"] else "",
        worker=texts.CLI_PS_WORKER.format(address=row["worker"]) if row["worker"] else "",
        selector=row["selector"],
    )


def _ps_short(result: dict[str, Any], args: argparse.Namespace) -> str:
    if not result["rows"]:
        return texts.CLI_PS_NONE
    lines = [_ps_line(row) for row in result["rows"]]
    if result["omitted"]:
        lines.append(texts.CLI_PS_OMITTED.format(count=result["omitted"]))
    return "\n".join(lines)


def _no_flags(parser: argparse.ArgumentParser) -> None:
    return None


def _ps_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--since", help="só o que teve atividade neste tempo: 7d, 24h ou 30m (padrão: tudo)"
    )


REPO_LIST = Spec(
    "repo-list", "repo.list", "lista os projetos registrados", _no_flags, lambda args: {},
    _repo_short,
)
WORKTREE_PS = Spec(
    "worktree-ps", "worktree.ps",
    "mostra as conversas abertas de cada projeto: o último pedido, a última resposta e o seletor",
    _ps_flags, lambda args: _compact({"since": args.since}), _ps_short,
)


def register(commands: Any, flags: argparse.ArgumentParser) -> None:
    """Add `repo list` and `worktree ps` to the parser of `maestro`."""
    for group, name, spec, help_text in (
        ("repo", "list", REPO_LIST, "os projetos registrados"),
        ("worktree", "ps", WORKTREE_PS, "o que roda em cada projeto"),
    ):
        parser = commands.add_parser(group, parents=[flags], help=help_text)
        sub = parser.add_subparsers(dest=f"{group}_command", required=True, metavar="comando")
        command = sub.add_parser(name, parents=[flags], help=spec.help)
        spec.flags(command)
        command.set_defaults(command_spec=spec)
