"""`maestro bot <command>`: the bots as an agent reads them (RB B.4, D.1.5; SPEC 4.14).

The commands are the ones of Orca's `orca bot` that a bot of the Maestro has: `list`, `chats`,
`chats open`, `new-chat`, `memory forget`, `item` (`maestro_cli/bot_items.py`), `work list|forget`, `look-around set` and `suggest`. Each builds the parameters of one `bots.*` method of
the runtime socket and prints the answer as the text the agent reads (`--json`: the answer line;
`--full`: all of it, indented). `--bot` names a bot to read; the bot that acts is the one of the
chat the call comes from, never a flag. The commands share the run loop of `maestro orchestration`.
"""

import argparse
import json
import time
from typing import Any

from claudio_maestro.bots import look_texts, texts
from claudio_maestro.maestro_cli import bot_github, bot_items
from claudio_maestro.maestro_cli.orchestration import Spec, UsageError, _compact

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


def _look_flags(parser: argparse.ArgumentParser) -> None:
    help_of = texts.CLI_LOOK_SET_FLAG_HELP
    parser.description = texts.CLI_LOOK_SET_HELP
    parser.epilog = "\n".join(texts.CLI_LOOK_SET_NOTES)
    parser.usage = texts.CLI_LOOK_SET_USAGE
    parser.add_argument("--bot", help=help_of["bot"])
    parser.add_argument("--on", action="store_true", help=help_of["on"])
    parser.add_argument("--off", action="store_true", help=help_of["off"])
    # The preset is checked by the runtime, which says which ones there are.
    parser.add_argument("--every", metavar="PRESET", help=help_of["every"])
    parser.add_argument("--weekdays-only", action="store_true", help=help_of["weekdays-only"])
    parser.add_argument("--every-day", action="store_true", help=help_of["every-day"])
    # `--focus` with no value clears the focus, as `--focus ""` does.
    parser.add_argument("--focus", nargs="?", const="", default=None, metavar="TEXTO", help=help_of["focus"])


def _suggest_flags(parser: argparse.ArgumentParser) -> None:
    help_of = texts.CLI_SUGGEST_FLAG_HELP
    parser.description = texts.CLI_SUGGEST_HELP
    parser.epilog = "\n".join(texts.CLI_SUGGEST_NOTES)
    parser.usage = texts.CLI_SUGGEST_USAGE
    # The three texts are checked by the runtime, which says what is wrong with each one.
    parser.add_argument("--title", required=True, help=help_of["title"])
    parser.add_argument("--why", required=True, help=help_of["why"])
    parser.add_argument("--ask", required=True, help=help_of["ask"])
    parser.add_argument("--link", help=help_of["link"])


def _look_params(args: argparse.Namespace) -> dict[str, Any]:
    if args.on and args.off:
        raise UsageError(look_texts.LOOK_SET_ON_AND_OFF)
    if args.weekdays_only and args.every_day:
        raise UsageError(look_texts.LOOK_SET_WEEKDAYS_AND_EVERY_DAY)
    values = {
        "bot": args.bot,
        "on": True if args.on else False if args.off else None,
        "every": args.every,
        "weekdaysOnly": True if args.weekdays_only else False if args.every_day else None,
        "focus": args.focus,
    }
    # A `False` is a choice here (`--off`, `--every-day`): only what was not given is left out.
    return {key: value for key, value in values.items() if value is not None}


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
LOOK_SET = Spec(
    "bot-look-around-set", "bots.lookAround.set", texts.CLI_LOOK_SET_HELP,
    _look_flags, _look_params, lambda result, args: result["change"], hidden=True,
)
SUGGEST = Spec(
    "bot-suggest", "bots.suggest", texts.CLI_SUGGEST_HELP, _suggest_flags,
    lambda args: _compact({"title": args.title, "why": args.why, "ask": args.ask, "link": args.link}),
    lambda result, args: look_texts.SUGGESTED.format(title=result["suggestion"]["title"]), hidden=True,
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

    def add(name: str, spec: Spec, *, parents: list[argparse.ArgumentParser] | None = None) -> argparse.ArgumentParser:
        # With no `help`, argparse leaves the command out of the list and still runs it.
        extra = {} if spec.hidden else {"help": spec.help}
        parser = sub.add_parser(name, parents=[flags] if parents is None else parents, **extra)
        spec.flags(parser)
        parser.set_defaults(command_spec=spec)
        return parser

    add("connectors", bot_github.CONNECTORS).allow_abbrev = False
    github_reply = add("reply", bot_github.REPLY, parents=[])
    github_reply.allow_abbrev = False
    github_reply.add_argument(
        "--json", action="store_true", default=argparse.SUPPRESS, help="imprime a resposta numa linha de JSON",
    )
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
    look = sub.add_parser("look-around", parents=[flags])  # no `help`: hidden, as in Orca
    look_sub = look.add_subparsers(dest="look_command", required=True, metavar="comando")
    looking = look_sub.add_parser("set", parents=[flags], add_help=True)
    LOOK_SET.flags(looking)
    looking.set_defaults(command_spec=LOOK_SET)
    add("suggest", SUGGEST)
    item = sub.add_parser("item", parents=[flags], help="os itens do bot: o que ele faz e espera do dono")
    bot_items.register(item, flags)
