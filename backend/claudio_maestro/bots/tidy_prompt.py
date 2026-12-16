"""The prompt of a tidy-up (RA T 7, texts appendix of part 4B, section 2.1).

The lines come from `tidy_texts`; this module only puts them in order and fills the four sections the run reads
(the MEMORY.md, the topic files, the end of `archive.md` and the chats), each one as data, in a fence that grows
over what it holds, so a text of the owner cannot close it.
"""

from typing import Any

from claudio_maestro.bots import memory, texts, tidy_texts

# What the prompt asks of the bot: a MEMORY.md of about this many lines, at most this many lines filed a night.
TARGET_FACTS = 60
MAX_FILED = 20


def _block(name: str, body: str) -> str:
    return f"{tidy_texts.TIDY_BEGIN.format(name=name)}\n{body}\n{tidy_texts.TIDY_END.format(name=name)}"


def _topics(topics: list[tuple[str, str]]) -> str:
    heads = [f"{tidy_texts.TIDY_TOPIC_HEAD.format(name=name)}\n{text.strip()}" for name, text in topics]
    return "\n\n".join(heads)


def prompt(today: str, memory_files: dict[str, Any], chats: str) -> str:
    """The message that opens the session of a tidy-up. `today` is `AAAA-MM-DD`; `memory_files` is what
    `tidy_reads.memory_files` read (`index`, `topics` as `(name, text)` and `archive`); `chats` is the text of
    `tidy_reads.chats_text`. An empty section reads as its mark of the appendix."""
    numbers = {"today": today, "target": TARGET_FACTS, "max_filed": MAX_FILED, "cap": memory.CAP}
    rules = [
        tidy_texts.TIDY_PROMPT_RULE_INDEX,
        tidy_texts.TIDY_PROMPT_RULE_TOPICS,
        tidy_texts.TIDY_PROMPT_RULE_MERGE,
        tidy_texts.TIDY_PROMPT_RULE_REPLACED,
        tidy_texts.TIDY_PROMPT_RULE_LEAVE_OUT,
        tidy_texts.TIDY_PROMPT_RULE_OVER_CAP,
        tidy_texts.TIDY_PROMPT_RULE_ADD,
    ]
    sections = [
        (tidy_texts.TIDY_MEMORY_LABEL, memory_files["index"].strip() or texts.EMPTY),
        (tidy_texts.TIDY_TOPICS_LABEL, _topics(memory_files["topics"]) or tidy_texts.TIDY_NONE_TOPICS),
        (tidy_texts.TIDY_ARCHIVE_LABEL, memory_files["archive"].strip() or texts.EMPTY),
        (tidy_texts.TIDY_CHATS_LABEL, chats or tidy_texts.TIDY_NONE_CHATS),
    ]
    lines = [
        tidy_texts.TIDY_PROMPT_OPENING,
        "",
        *(rule.format(**numbers) for rule in rules),
        "",
        tidy_texts.TIDY_PROMPT_REPLY,
        _block(tidy_texts.TIDY_BLOCK_INDEX, tidy_texts.TIDY_BLOCK_INDEX_BODY),
        _block(tidy_texts.TIDY_BLOCK_TOPIC, tidy_texts.TIDY_BLOCK_TOPIC_BODY),
        _block(tidy_texts.TIDY_BLOCK_REPLACED, tidy_texts.TIDY_BLOCK_REPLACED_BODY),
    ]
    for label, body in sections:
        lines += ["", label, texts.fence(body)]
    return "\n".join(lines)
