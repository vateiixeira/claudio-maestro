"""`maestro bot <command>`: the bots as an agent reads them (RB B.4, D.1.5; SPEC 4.14).

The commands are the ones of Orca's `orca bot` that a bot of the Maestro has: `list`, `chats`,
`chats open`, `new-chat`, `memory forget`, `item` (`maestro_cli/bot_items.py`) and `work list|forget`. Each builds the parameters of one `bots.*` method of
the runtime socket and prints the answer as the text the agent reads (`--json`: the answer line;
`--full`: all of it, indented). `--bot` names a bot to read; the bot that acts is the one of the
chat the call comes from, never a flag. The commands share the run loop of `maestro orchestration`.
"""

import argparse
import json
import time
from typing import Any

from claudio_maestro.bots import texts
from claudio_maestro.maestro_cli import bot_items
from claudio_maestro.maestro_cli.orchestration import Spec, _compact

# What `maestro bot chats` shows of a chat's title and last words: one line, cut.
LINE_MAX_LENGTH = 200
MINUTES_PER_HOUR = 60
HOURS_BEFORE_DAYS = 48


def ago(at: float | None, now: float) -> str | None:
    """How long ago, as the chats say it: `há 5 min`, `há 3 h`, `há 3 d` (RB `ago`)."""
    if not at:
        return None
    minutes = max(0, round((now - at) / 60))
    if minutes < MINUTES_PER_HOUR:
        return texts.CLI_AGO_MINUTES.format(count=minutes)
    hours = round(minutes / MINUTES_PER_HOUR)
    if hours < HOURS_BEFORE_DAYS:
        return texts.CLI_AGO_HOURS.format(count=hours)
    return texts.CLI_AGO_DAYS.format(count=round(hours / 24))


def _line(text: str | None) -> str | None:
    return (texts.inline_untrusted(text, LINE_MAX_LENGTH) or None) if text else None


# --- bot list -------------------------------------------------------------------------------------


def _chats_line(entry: dict[str, Any]) -> str:
    chats = entry["chats"]
    if not chats["count"]:
        return texts.CLI_ROSTER_CHATS_NONE
    command = "maestro bot chats"
    if not entry["self"]:
        command += f" --bot {json.dumps(entry['name'], ensure_ascii=False)}"
    where = ""
    current = chats["current"]
    if entry["self"]:
        if current is not None and current["home"]:
            where = texts.CLI_ROSTER_IN_HOME
        elif current is not None and _line(current["title"]):
            where = texts.CLI_ROSTER_IN_TITLE.format(
                title=json.dumps(_line(current["title"]), ensure_ascii=False)
            )
        elif current is not None:
            where = texts.CLI_ROSTER_IN_UNTITLED
    elif chats["home"]:
        others = chats["count"] - 1
        where = (
            texts.CLI_ROSTER_HOME_PLUS.format(
                count=others, others=texts.CLI_ROSTER_OTHER[0 if others == 1 else 1]
            )
            if others else texts.CLI_ROSTER_ONLY_HOME
        )
    return texts.CLI_ROSTER_CHATS.format(count=chats["count"], where=where, command=command)


def _roster_entry(entry: dict[str, Any]) -> str:
    state = [entry["agent"]]
    if entry["paused"]:
        state.append(texts.CLI_ROSTER_PAUSED)
    if entry["self"]:
        state.append(texts.CLI_ROSTER_YOU)
    specialty = _line(entry["specialty"])
    return "\n".join([
        texts.CLI_ROSTER_HEAD.format(
            address=entry["address"], state=", ".join(state), id=entry["id"]
        ),
        texts.CLI_ROSTER_FOR.format(specialty=json.dumps(specialty, ensure_ascii=False))
        if specialty else texts.CLI_ROSTER_FOR_NONE,
        _chats_line(entry),
    ])


def _list_short(result: dict[str, Any], args: argparse.Namespace) -> str:
    if not result["bots"]:
        return texts.CLI_ROSTER_NONE
    return "\n\n".join([*(_roster_entry(entry) for entry in result["bots"]), texts.CLI_ROSTER_COMMANDS])


# --- bot chats ------------------------------------------------------------------------------------


def _chat_block(chat: dict[str, Any], address: str, now: float) -> str:
    title = _line(chat["title"])
    if chat["closed"]:
        name = texts.CLI_CHAT_CLOSED + (f"  {json.dumps(title, ensure_ascii=False)}" if title else "")
    elif chat["home"]:
        name = texts.CLI_CHAT_HOME
    elif title:
        name = json.dumps(title, ensure_ascii=False)
    else:
        name = texts.CLI_CHAT_UNTITLED
    active = ago(chat["lastActivityAt"], now)
    head = [chat["id"], name]
    if active:
        head.append(texts.CLI_CHAT_ACTIVE.format(ago=active))
    if chat["self"]:
        head.append(texts.CLI_CHAT_THIS)
    if chat["home"] and not chat["closed"]:
        head.append(texts.CLI_CHAT_LANDS.format(address=address))
    lines = ["  ".join(head)]
    asked, said = _line(chat["lastAsked"]), _line(chat["lastSaid"])
    if asked:
        lines.append(texts.CLI_CHAT_ASKED.format(text=asked))
    if said:
        lines.append(texts.CLI_CHAT_SAID.format(text=said))
    return "\n".join(lines)


def _chats_short(result: dict[str, Any], args: argparse.Namespace) -> str:
    if not result["chats"]:
        return texts.CLI_CHATS_NONE.format(bot=result["bot"])
    now = time.time()
    blocks = [_chat_block(chat, result["address"], now) for chat in result["chats"]]
    return "\n\n".join([*blocks, texts.CLI_CHATS_FOOTER.format(address=result["address"])])


def _open_short(result: dict[str, Any], args: argparse.Namespace) -> str:
    return _chat_block(result["chat"], result["address"], time.time())


# --- The commands ---------------------------------------------------------------------------------


def _bot_flag(parser: argparse.ArgumentParser, *, suppress: bool = False) -> None:
    kwargs: dict[str, Any] = {"default": argparse.SUPPRESS} if suppress else {}
    parser.add_argument(
        "--bot", help="o bot a ler (nome ou id); sem isto, o bot deste chat", **kwargs
    )


def _list_flags(parser: argparse.ArgumentParser) -> None:
    return None


def _chats_flags(parser: argparse.ArgumentParser) -> None:
    _bot_flag(parser)
    parser.add_argument(
        "--all", action="store_true", help="inclui os Home Chats anteriores, já fechados"
    )


def _open_flags(parser: argparse.ArgumentParser) -> None:
    # The bot may come before `open`: the flag of this parser must not reset it.
    _bot_flag(parser, suppress=True)
    parser.add_argument("id", nargs="?", help="o id do chat que `maestro bot chats` imprime")


def _new_chat_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--bot", help="o bot que ganha o novo Home Chat (só de fora de um chat de bot, pela pessoa)"
    )


def _forget_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--fact", help="as palavras do fato, ou a linha inteira dele")


def _work_flags(parser: argparse.ArgumentParser) -> None:
    _bot_flag(parser)


def _none(parser: argparse.ArgumentParser) -> None:
    return None


LIST = Spec(
    "bot-list", "bots.list", "lista os bots, para que serve cada um e o endereço que o alcança",
    _list_flags, lambda args: {}, _list_short,
)
CHATS = Spec(
    "bot-chats", "bots.chats",
    "lista os chats de um bot: id, título, atividade, último pedido e última resposta",
    _chats_flags, lambda args: _compact({"bot": args.bot, "all": args.all}), _chats_short,
)
OPEN = Spec(
    "bot-chats-open", "bots.chats.open", "confere um chat aberto de um bot e mostra a linha dele",
    _open_flags, lambda args: _compact({"id": args.id, "bot": getattr(args, "bot", None)}),
    _open_short,
)
NEW_CHAT = Spec(
    "bot-new-chat", "bots.chat.reset",
    "começa um novo Home Chat: o bot esquece esta conversa, mas guarda a alma e a memória",
    _new_chat_flags, lambda args: _compact({"bot": args.bot}),
    lambda result, args: texts.CLI_NEW_CHAT_DONE, hidden=True,
)
FORGET = Spec(
    "bot-memory-forget", "bots.memory.forget", "tira um fato do MEMORY.md",
    _forget_flags, lambda args: _compact({"fact": args.fact}),
    lambda result, args: texts.CLI_FORGOT.format(line=result["line"]), hidden=True,
)


WORK_LIST = Spec(
    "bot-work-list", "bots.work.list",
    "lista o trabalho que o bot iniciou: cada worker, o estado, o PR, a idade e o chat de origem",
    _work_flags, lambda args: _compact({"bot": args.bot}), lambda result, args: result["short"],
    hidden=True,
)
WORK_FORGET = Spec(
    "bot-work-forget", "bots.work.forget",
    "esquece o trabalho desta conversa: o próximo pedido começa um worker do zero",
    _none, lambda args: {}, lambda result, args: result["short"], hidden=True,
)


def register(commands: Any, flags: argparse.ArgumentParser) -> None:
    """Add `bot <command>` to the parser of `maestro`."""
    bot = commands.add_parser("bot", parents=[flags], help="os bots: quem são, seus chats e sua memória")
    sub = bot.add_subparsers(dest="bot_command", required=True, metavar="comando")

    def add(name: str, spec: Spec) -> argparse.ArgumentParser:
        # With no `help`, argparse leaves the command out of the list and still runs it.
        extra = {} if spec.hidden else {"help": spec.help}
        parser = sub.add_parser(name, parents=[flags], **extra)
        spec.flags(parser)
        parser.set_defaults(command_spec=spec)
        return parser

    add("list", LIST)
    chats = add("chats", CHATS)
    chats_sub = chats.add_subparsers(dest="chats_command", metavar="comando")
    opened = chats_sub.add_parser("open", parents=[flags], help=OPEN.help)
    OPEN.flags(opened)
    opened.set_defaults(command_spec=OPEN)
    add("new-chat", NEW_CHAT)
    memory = sub.add_parser("memory", parents=[flags], help="a memória do bot")
    memory_sub = memory.add_subparsers(dest="memory_command", required=True, metavar="comando")
    forget = memory_sub.add_parser("forget", parents=[flags])
    FORGET.flags(forget)
    forget.set_defaults(command_spec=FORGET)
    work = sub.add_parser("work", parents=[flags])  # no `help`: hidden, as in Orca
    work_sub = work.add_subparsers(dest="work_command", required=True, metavar="comando")
    for name, spec in (("list", WORK_LIST), ("forget", WORK_FORGET)):
        parser = work_sub.add_parser(name, parents=[flags])
        spec.flags(parser)
        parser.set_defaults(command_spec=spec)
    item = sub.add_parser("item", parents=[flags], help="os itens do bot: o que ele faz e espera do dono")
    bot_items.register(item, flags)
