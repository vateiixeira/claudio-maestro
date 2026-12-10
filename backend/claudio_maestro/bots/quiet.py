"""The marker a bot ends its turn with to say nothing, and the secrets a memory card hides
(RB A.6, A.3.14).

A message is quiet when `NO_REPLY` is its last word, bare or dressed in `*`, `_` and backticks, with
a `.` or `!` after it (`XNO_REPLY` does not count). What came before it is a note for the owner.
"""

import re

QUIET_MARKER = "NO_REPLY"
NOTHING_TO_REPORT = "Nada a relatar"
HIDDEN_VALUE = "valor oculto"

_ENDING = re.compile(r"(?:^|\s)[`*_]*" + QUIET_MARKER + r"[`*_.!]*\s*$")

# What looks like a secret: an Anthropic or OpenAI key, a GitHub token, a Slack token, an AWS access
# key id, or a run of 32 base64 characters or more that mixes capitals, lowercase and digits and has
# no `/` (so a path, a git SHA, a UUID or a long identifier is left alone).
_SECRET = re.compile(
    r"sk-[A-Za-z0-9_-]{10,}"
    r"|ghp_[A-Za-z0-9]{10,}"
    r"|xox[a-z]-[A-Za-z0-9-]{10,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|(?<![A-Za-z0-9+/=])(?=[A-Za-z0-9+]*[A-Z])(?=[A-Za-z0-9+]*[a-z])(?=[A-Za-z0-9+]*[0-9])"
    r"[A-Za-z0-9+]{32,}={0,2}(?![A-Za-z0-9+/])"
)
# A value that follows the name of a secret (`API_KEY=...`, `senha: ...`, `Authorization: Bearer ...`):
# hidden whatever it holds, slashes included (an AWS secret key has them).
_NAMED = re.compile(
    r"(?P<name>\b(?:[A-Za-z_-]*(?:api[_-]?key|secret|token|passw(?:or)?d|senha)[A-Za-z_-]*|authorization)"
    r"\s*[=:]\s*(?:Bearer\s+)?)(?P<value>[^\s'\"`]{16,})",
    re.IGNORECASE,
)


def is_quiet(text: str) -> bool:
    """Whether `NO_REPLY` is the last word of `text`."""
    return _ENDING.search(text) is not None


def visible_text(text: str) -> str:
    """`text` without its quiet marker (what the owner may read); unchanged when it is not quiet."""
    found = _ENDING.search(text)
    return text if found is None else text[: found.start()].rstrip()


def hide_secrets(text: str) -> str:
    """`text` with each token-looking value replaced by "valor oculto"."""
    named = _NAMED.sub(lambda found: found.group("name") + HIDDEN_VALUE, text)
    return _SECRET.sub(HIDDEN_VALUE, named)
