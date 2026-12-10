"""How a message looks in a chat, and how the CLI prints a result for an agent.

Ported from Orca: the banner of a message (`message-formatting.ts`), the batch and the pointer
(`structured-mail-batch.ts`), and the "agent view" (`cli/orchestration/agent-view.ts`).
"""

import json
import re

from claudio_maestro.orchestration import texts as catalog

# What one chat message may carry: 256 KiB of the JSON text, as in Orca (MAX_PROMPT_BYTES).
MAX_CARD_BYTES = 256 * 1024

SEPARATOR = "─" * 60

_PRIORITY_TAGS = {"urgent": " [URGENTE]", "high": " [ALTA]"}

# JavaScript's `\s`, not Python's: Python also counts the separators 0x1c-0x1f and 0x85.
_PLAIN_VALUE = re.compile("^[^\t\n\x0b\x0c\r    -     　﻿\"',=]+$")


def fits_card(text: str) -> bool:
    """Whether the text fits one chat message: its JSON is at most 256 KiB in UTF-8."""
    return len(json.dumps(text, ensure_ascii=False).encode("utf-8")) <= MAX_CARD_BYTES


def follow_up_line(dispatch_id: str) -> str:
    """The action line under a finished Task's report: how to give the worker more work."""
    return catalog.FOLLOW_UP_LINE.format(dispatch_id=dispatch_id)


def reply_line(message_id: str) -> str:
    """The action line under any other message: how to reply to it."""
    return catalog.REPLY_LINE.format(message_id=message_id)


def with_agent_mail(text: str) -> str:
    """The text with the agent-mail paragraph, or alone when the paragraph would not fit a card."""
    noted = f"{text}\n\n{catalog.AGENT_MAIL_PARAGRAPH}"
    return noted if fits_card(noted) else text


SYSTEM_SENDER_PREFIX = "maestro:"
SYSTEM_SENDER_NAME = "Maestro"


def _sender_name(message: dict, bot_request: bool, known: str | None = None) -> str:
    """The name the banner shows: `Maestro` for what the Maestro says by itself; (`bot_request`:
    the message is a request between bots the Maestro itself recorded) who the request says sent
    it; `known`, the name the Maestro found for the address itself (a bot's chat: its bot, RB
    `homeBotName`); else the address. The payload of any other message says nothing about its
    sender: an agent writes its own."""
    sender = message["from_address"]
    if sender.startswith(SYSTEM_SENDER_PREFIX):
        return SYSTEM_SENDER_NAME
    fallback = known if isinstance(known, str) and known.strip() else sender
    payload = message.get("payload")
    if not bot_request or not payload or '"botRequest"' not in payload:
        return fallback
    try:
        request = json.loads(payload).get("botRequest")
    except (ValueError, AttributeError):
        return fallback
    name = request.get("from") if isinstance(request, dict) else None
    return name if isinstance(name, str) and name.strip() else fallback


def banner(
    message: dict, *, action_line: str | None, agent_mail: bool, bot_request: bool = False,
    sender_name: str | None = None, hint: str | None = None,
) -> str:
    """One message as the chat shows it: sender, subject, body, payload and what to do next.

    `message` has the `orch_messages` columns `from_address`, `type`, `priority`, `subject`, `body`
    and `payload` (JSON text or None). `action_line` is the text of the last line, without the
    brackets. With `agent_mail` the agent-mail paragraph follows, unless the message would then no
    longer fit a card: the paragraph goes first. `bot_request` says the message is a recorded
    request between bots, whose payload may name its sender. `sender_name` is the name the Maestro
    found for the sender's address (`messages.sender_names`). `hint` is the line under the body of
    the report of a worker started for an item of a bot.
    """
    sender = message["from_address"]
    tag = _PRIORITY_TAGS.get(message.get("priority") or "normal", "")
    lines = [
        f"──── De: {_sender_name(message, bot_request, sender_name).upper()} ({sender}){tag} ({message['type']}) ────",
        f"Assunto: {message['subject']}",
    ]
    if message.get("body"):
        lines.append(message["body"])
    if hint:
        lines.append(hint)
    if message.get("payload"):
        lines.append(f"[Payload: {message['payload']}]")
    if action_line:
        lines.append(f"[{action_line}]")
    lines.append(SEPARATOR)
    text = "\n".join(lines)
    return with_agent_mail(text) if agent_mail else text


def batch(texts: list[str]) -> str:
    """Several banners in one card, oldest first, under the batch header."""
    header = catalog.BATCH_HEADER.format(count=len(texts))
    return "\n\n".join([header, *texts])


def pointer(message_id: str, run_id: str | None) -> str:
    """The card that stands for a message too big to send whole: it says to run `check`."""
    run_flag = f" --run {run_id}" if run_id else ""
    return catalog.POINTER.format(message_id=message_id, run_flag=run_flag)


def _escape_control_characters(text: str) -> str:
    """Control bytes as `\\xNN`, so the terminal never gets them raw (a line break stays)."""
    return "".join(
        char
        if char == "\n" or 0x20 <= ord(char) < 0x7F or ord(char) > 0x9F
        else f"\\x{ord(char):02x}"
        for char in text
    )


def quote(value: object) -> str:
    """One value of an agent view: `none` for null and empty list, quoted when it could split.

    A value with a space, quote, comma or `=` goes between JSON quotes; lists join with commas.
    """
    if value is None:
        return "none"
    if isinstance(value, list):
        return ",".join(quote(item) for item in value) if value else "none"
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    if not _PLAIN_VALUE.fullmatch(text):
        text = json.dumps(text, ensure_ascii=False)
    return _escape_control_characters(text)


def _pairs(record: dict, prefix: str = "") -> str:
    parts = []
    for key, value in record.items():
        if isinstance(value, dict):
            nested = _pairs(value, f"{prefix}{key}.")
            if nested:
                parts.append(nested)
        else:
            parts.append(f"{prefix}{key}={quote(value)}")
    return " ".join(parts)


def agent_view(result: dict, *, fields: list[str], next: str | None) -> str:
    """The text a command prints for an agent: `name=value` pairs, then `Next: …`.

    Scalars go on one line in the order of `fields`; a field that is a list of records puts each
    record on its own line; a field missing from `result` is skipped. `none` stands for null
    and for an empty list; with nothing to show and no `next`, the text is `none`.
    """
    head: list[str] = []
    rows: list[str] = []
    for key in fields:
        if key not in result:
            continue
        value = result[key]
        if isinstance(value, list) and any(isinstance(item, dict) for item in value):
            rows.extend(
                _pairs(item) if isinstance(item, dict) else str(item) for item in value
            )
        elif isinstance(value, dict):
            head.append(_pairs({key: value}))
        else:
            head.append(f"{key}={quote(value)}")
    text = "\n".join(
        line for line in [" ".join(part for part in head if part), *rows] if line
    )
    text = text or "none"
    return f"{text}\nNext: {next}" if next else text
