"""Text from commands and tools made safe to show: no invisible characters, no tokens."""

import re
import unicodedata

ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")
# C0 controls but tab and newline, DEL, C1 controls, and the marks that reorder text (bidi).
_INVISIBLE = re.compile(
    "[\x00-\x08\x0b-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]"
)
_REMOVED = "[token removido]"
# A token starts at a word boundary: `sk-` inside `fix/risk-assessment` is a branch name.
_TOKENS = re.compile(
    r"(?<![A-Za-z0-9_-])(?:"
    r"github_pat_[A-Za-z0-9_]{20,}"
    r"|gh[pousr]_[A-Za-z0-9]{20,}"
    r"|sk-[A-Za-z0-9_-]{20,}"
    r"|xox[abposr]-[A-Za-z0-9-]{10,}"
    r")"
)
_BEARER = re.compile(r"\b(Bearer\s+)[A-Za-z0-9._~+/=-]{16,}")


# The joiner that composes emojis (a "Cf" that reorders nothing and breaks no line).
_ZERO_WIDTH_JOINER = "\u200d"


def is_control(char: str) -> bool:
    """A control or format character (but the emoji joiner), or a line or paragraph separator."""
    if char == _ZERO_WIDTH_JOINER:
        return False
    category = unicodedata.category(char)
    return category.startswith("C") or category in ("Zl", "Zp")


def one_line(text: str) -> str:
    """`text` with no line break or control character, for a value written into instructions, where
    a new line would read as one of them. A text that has none is returned as it is."""
    if not any(is_control(char) for char in text):
        return text
    return " ".join("".join(" " if is_control(char) else char for char in text).split())


def strip_invisible(text: str) -> str:
    """Without terminal escapes, control characters and bidi marks. A line redrawn with
    `\\r` (a progress bar) keeps only its last non-empty drawing."""
    lines = []
    for line in ANSI.sub("", text).replace("\r\n", "\n").split("\n"):
        drawings = [part for part in line.split("\r") if part.strip()]
        lines.append(drawings[-1] if drawings else "")
    return _INVISIBLE.sub("", "\n".join(lines))


def redact_tokens(text: str) -> str:
    """Known token shapes (GitHub, Anthropic/OpenAI, Slack, Bearer) replaced by a marker."""
    return _BEARER.sub(lambda match: match.group(1) + _REMOVED, _TOKENS.sub(_REMOVED, text))


def safe_display(text: str) -> str:
    return redact_tokens(strip_invisible(text))
