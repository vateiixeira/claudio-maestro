"""What a Look around is asked (milestone 51; the Orca's `bot-look-around-prompt.ts`, reference K 4.3 and 5).

`prompt` puts the constants of `look_texts` (appendix of part 4B, 1.1 and 1.2) together: the idle items of the bot
in a fence at the head of the opening turn, then the text with the focus and the history of the Suggestions. The
blank lines that come out twice in a row are one, so a block with nothing in it leaves no hole.
"""

import json
import re
from typing import Any

from claudio_maestro.bots import look_texts

# What a run may suggest and how long a title may be (`SUGGESTION_LIMITS.perRun` and `.title` of the Orca).
SUGGESTIONS_PER_RUN = 5
TITLE_MAX = 80
# The idle items the opening turn names, and how much of a title or a chat name it quotes
# (`BOT_ACTIVE_WORK.rows` and `.titleChars`).
IDLE_ROWS = 12
QUOTED_CHARS = 60

_HISTORY_HEADINGS = (
    ("open", look_texts.LOOK_HISTORY_OPEN),
    ("started", look_texts.LOOK_HISTORY_STARTED),
    ("dismissed", look_texts.LOOK_HISTORY_DISMISSED),
)


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _quoted(text: str) -> str:
    """A title or a chat name as data: one line, cut, between the double quotes of a JSON string."""
    return json.dumps(_one_line(text)[:QUOTED_CHARS], ensure_ascii=False)


def fence(text: str) -> str:
    """The text between markers it cannot close: both are one longer than its longest run of `>`, three at least
    (the Orca's `fenceQuotedText`)."""
    longest = max((len(run) for run in re.findall(r">+", text)), default=0)
    size = max(3, longest + 1)
    return "<" * size + "\n" + text + "\n" + ">" * size


def idle_facts(items: list[dict[str, Any]]) -> str:
    """The idle items and the chats that own them, as quoted data. Each item is `{number, title, chat, home,
    gone}`: `chat` is the stored title of its chat (or none), `home` that it is the Home Chat and `gone` that the
    chat the item records no longer exists. Empty text when there is none."""
    lines = []
    for item in items[:IDLE_ROWS]:
        label = look_texts.LOOK_IDLE_HOME if item.get("home") else (item.get("chat") or look_texts.LOOK_IDLE_CHAT)
        lines.append(look_texts.LOOK_IDLE_LINE.format(
            number=item["number"], title=_quoted(item["title"]), chat=_quoted(label),
            gone=look_texts.LOOK_IDLE_GONE if item.get("gone") else "",
        ))
    if not lines:
        return ""
    return look_texts.LOOK_IDLE_HEAD + "\n" + fence("\n".join(lines))


def _history(history: dict[str, list[str]]) -> list[str]:
    lines: list[str] = []
    for key, heading in _HISTORY_HEADINGS:
        titles = [_one_line(title) for title in history.get(key) or []]
        if titles:
            lines += ["", heading, *(look_texts.LOOK_HISTORY_LINE.format(title=title) for title in titles)]
    return lines


def prompt(
    focus: str, history: dict[str, list[str]], idle_items: list[dict[str, Any]],
    *, github_signed_in: bool = False,
) -> str:
    """The text of the opening turn. `focus` is the one the bot saved (blank: `DEFAULT_FOCUS`); `history` has the
    titles of the Suggestions in `open` (listed, made in the last 3 days), `started` (the last 14 days) and
    `dismissed` (the last 30 days)."""
    lines = [
        look_texts.LOOK_PROMPT_OPENING.format(max=SUGGESTIONS_PER_RUN),
        "",
        look_texts.LOOK_PROMPT_READS_ONLY.format(github=look_texts.LOOK_GITHUB_READS if github_signed_in else ""),
        "",
        look_texts.LOOK_PROMPT_FOCUS.format(focus=focus.strip() or (look_texts.GITHUB_FOCUS if github_signed_in else look_texts.DEFAULT_FOCUS)),
        "",
        look_texts.LOOK_PROMPT_WORKTREES,
        *_history(history),
        "",
        look_texts.LOOK_PROMPT_SUGGEST_HEAD,
        look_texts.LOOK_PROMPT_FIELD_TITLE.format(title_max=TITLE_MAX),
        look_texts.LOOK_PROMPT_FIELD_WHY,
        look_texts.LOOK_PROMPT_FIELD_ASK,
        look_texts.LOOK_PROMPT_GITHUB_LINK if github_signed_in else look_texts.LOOK_PROMPT_FIELD_LINK,
        look_texts.LOOK_PROMPT_IDLE,
        look_texts.LOOK_PROMPT_QUOTING,
        "",
        look_texts.LOOK_PROMPT_CLOSING,
    ]
    body = "\n".join(line for index, line in enumerate(lines) if line != "" or lines[index - 1] != "")
    facts = idle_facts(idle_items)
    return facts + "\n\n" + body if facts else body
