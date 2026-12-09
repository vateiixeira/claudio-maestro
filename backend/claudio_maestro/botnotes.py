"""The block of notes a bot's turn carries before the person's words, and how to take it off again.

The text that goes to the agent is `<maestro-notas>`, the notes, `</maestro-notas>`, a blank line and
the words. The screens never show the block: the live item keeps only the words, and when a saved
conversation is read again `split` takes the block off and says which kinds of notes were in it.

This module has no imports from the rest of the app on purpose: the conversation, the history and
the search index read user text with it. The headers of the notes live in `bots.texts`, and importing
that at the top (tried: there is no import cycle) makes `claudio_maestro.conversation` load the
orchestration packages, which the readers of user text have no use for; so `kinds_of` imports it when
it runs.
"""

NOTES_OPEN = "<maestro-notas>"
NOTES_CLOSE = "</maestro-notas>"

# What stands in for the tags if the notes themselves happen to hold them (a SOUL.md, say).
_ESCAPED_OPEN = "<​" + NOTES_OPEN[1:]
_ESCAPED_CLOSE = "<​" + NOTES_CLOSE[1:]


def wrap(notes: str, words: str) -> str:
    """The text for the agent: the block, then the words (just the block when there are none)."""
    safe = notes.replace(NOTES_OPEN, _ESCAPED_OPEN).replace(NOTES_CLOSE, _ESCAPED_CLOSE)
    block = f"{NOTES_OPEN}\n{safe}\n{NOTES_CLOSE}"
    return f"{block}\n\n{words}" if words else block


def kinds_of(notes: str) -> list[str]:
    """Which notes of the block the reader may care about: `soul` and `memory`."""
    from claudio_maestro.bots import texts

    kinds = []
    if texts.SOUL_UPDATE_HEAD in notes:
        kinds.append("soul")
    if texts.MEMORY_DIFF_HEAD in notes or texts.MEMORY_WHOLE_HEAD in notes:
        kinds.append("memory")
    return kinds


def _block(text: str) -> tuple[str, str] | None:
    """`(notes, words)` when `text` starts with a complete block; None otherwise."""
    if not text.startswith(NOTES_OPEN + "\n"):
        return None
    end = text.find("\n" + NOTES_CLOSE, len(NOTES_OPEN))
    if end < 0:
        return None
    after = end + 1 + len(NOTES_CLOSE)
    if text[after:after + 2] == "\n\n":
        after += 2
    elif after != len(text):
        # Something else follows the closing tag on its line: it is not the block we wrote.
        return None
    return text[len(NOTES_OPEN):end], text[after:]


def split(text: str) -> tuple[str, list[str]]:
    """`(words, kinds)`: the text without the block it starts with, and the kinds of notes in it.
    A text that does not start with a complete block is returned as it is, with no kinds."""
    found = _block(text)
    if found is None:
        return text, []
    notes, words = found
    return words, kinds_of(notes)


def strip_prefix(text: str | None) -> str | None:
    """A text cut short (the SDK's `first_prompt`, `summary`) without the block it starts with.
    A block that was cut before its closing tag leaves nothing: the words never came."""
    if not text or not text.startswith(NOTES_OPEN + "\n"):
        return text
    found = _block(text)
    if found is None:
        return None
    return found[1] or None
