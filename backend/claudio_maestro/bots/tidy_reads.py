"""What a tidy-up reads (RA T 5): the owner's lines in the chats of the bot, and its memory files.

The chats come from the transcripts in `~/.claude/projects`, read the way the digest reads them
(`history.sdk_session_file` and `history.read_transcript_at`, the words of each prompt through
`conversation.classify_user_text`): no conversation is loaded in memory. Only what the owner said, and what the
bot answered in a turn only the owner asked, goes in: mail, the prompt or result of an automation, the kickoff of
the Maestro and anything else the owner did not write never comes back as the owner's or as the bot's words.

The memory files are read from the validated home of the bot, never through a link, and only as far as the
prompt shows them. Everything here blocks: run it in a thread.
"""

import codecs
import logging
import os
import sqlite3
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Any

from claudio_maestro import botnotes, history
from claudio_maestro.bots import chats, memory, quiet, texts, tidy_texts, turns
from claudio_maestro.bots.store import Bot
from claudio_maestro.conversation import classify_user_text

logger = logging.getLogger(__name__)

# The chats: how many, how much of each (its end) and how much in all.
CHATS_MAX = 20
CHAT_CHARS = 4_000
TOTAL_CHARS = 40_000
# The memory files: each topic (its start), all the topics, and the end of the archive.
TOPIC_CHARS = 3_000
TOPICS_CHARS = 12_000
ARCHIVE_CHARS = 6_000
ARCHIVE_NAME = "archive.md"
# The most a file is read whole when the part first read was mostly blanks.
WHOLE_FILE_BYTES = 4 * 1024 * 1024

ReadTranscript = Callable[[str, str], history.Transcript | None]


# --- The chats -------------------------------------------------------------------------------------


def _default_read(session_id: str, directory: str) -> history.Transcript | None:
    return history.read_transcript_at(history.sdk_session_file(session_id, directory))


def _automation_message_ids(conn: sqlite3.Connection, session_id: str) -> set[str]:
    """The ids of the messages the automations handed to this conversation: the prompt of each run and the
    message that told the bot its result. The agent gets them as the `uuid` of the entry in the transcript."""
    ids: set[str] = set()
    for row in conn.execute("SELECT id, message_id FROM automation_runs WHERE session_id = ?", (session_id,)):
        ids.update((turns.run_message_id(row["id"]), turns.result_message_id(row["id"])))
        if row["message_id"]:
            ids.add(row["message_id"])
    # What the rounds told this conversation: their runs ran elsewhere.
    ids.update(row["message_id"] for row in conn.execute(
        "SELECT message_id FROM automation_run_messages WHERE session_id = ? AND message_id IS NOT NULL", (session_id,)
    ))
    return ids


def _origin_lookup(sessions: Any, session_id: str) -> Callable[[str], dict | None]:
    """Whether a text of the conversation is a card of the orchestration (mail), as the loading of a conversation
    asks it. Without sessions, nothing is mail."""
    if sessions is None:
        return lambda text: None
    return sessions.origin_snapshot_of_session(session_id)


def _texts_of(content: Any) -> list[str]:
    if isinstance(content, str):
        return [content]
    if isinstance(content, list):
        return [
            block["text"] for block in content
            if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str)
        ]
    return []


def _prompt(
    uuid: str | None, content: Any, automation_ids: set[str], origin_of: Callable[[str], dict | None]
) -> tuple[bool, str] | None:
    """What a user entry is: None when it holds no words of anyone (a tool result, a command, a note); else
    `(owner, text)` where `owner` says the owner wrote it."""
    raws = _texts_of(content)
    if not raws or any("<command-name>" in raw for raw in raws):
        return None
    words = [botnotes.split(raw)[0] for raw in raws]
    if uuid in automation_ids:
        return False, ""
    if len(words) == 1 and origin_of(words[0]) is not None:
        return False, ""
    if any("<task-notification>" in word for word in words):
        return False, ""
    kept = "\n".join(part for part in (classify_user_text(raw)[0] for raw in raws) if part).strip()
    if not kept:
        return None
    if kept == texts.KICKOFF:
        return False, ""
    return True, kept


def _reply(content: Any) -> str:
    if not isinstance(content, list):
        return ""
    text = "\n".join(
        block["text"] for block in content
        if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str)
    )
    return quiet.visible_text(text).strip()


def _collapse(text: str) -> str:
    return " ".join(text.split())


def owner_lines(
    transcript: history.Transcript, since_ms: int, automation_ids: set[str],
    origin_of: Callable[[str], dict | None],
) -> list[tuple[bool, str]]:
    """`(owner, text)` for each line of a conversation since `since_ms`, in order. A turn is the prompts that
    came before the agent answered (so mail and an owner message that arrived together are one turn) and what
    the agent said until the next prompt; the bot's words count only in a turn with no prompt but the owner's."""
    lines: list[tuple[bool, str]] = []
    owner_only = True
    answered = True  # the next prompt opens a turn
    for message in transcript.messages:
        body = message.message if isinstance(message.message, dict) else {}
        stamp = transcript.entry_times.get(message.uuid)
        since = stamp is not None and (stamp + 1) * 1000 > since_ms
        if message.type == "user":
            found = _prompt(message.uuid, body.get("content"), automation_ids, origin_of)
            if found is None:
                continue
            owner, text = found
            if answered:
                owner_only, answered = True, False
            owner_only = owner_only and owner
            if owner and since:
                lines.append((True, text))
        elif message.type == "assistant":
            answered = True
            reply = _reply(body.get("content"))
            if reply and owner_only and since:
                lines.append((False, reply))
    return lines


def chats_text(
    conn: sqlite3.Connection, sessions: Any, bot: Bot, since_ms: int, now: int,
    *, read_transcript: ReadTranscript | None = None,
) -> tuple[str, int]:
    """The chats of the bot with a turn since `since_ms`, newest first, as the prompt of the tidy-up shows them,
    and how many went in. At most 20 chats, a conversation that has no line of the owner since is dropped, each
    is cut to its last 4 000 characters and all of them to 40 000. A conversation of a Look around or of a tidy-up
    is no chat of the bot. `sessions` answers whether a text is mail; `now` is not used (the reading stops at the
    present by itself). `read_transcript(session_id, directory)` is the reader of transcripts (a test's)."""
    read = read_transcript or _default_read
    parts: list[str] = []
    left = TOTAL_CHARS
    for row in chats.chat_records(conn, bot):
        if len(parts) == CHATS_MAX or left <= 0:
            break
        if (row["last_activity_at"] + 1) * 1000 <= since_ms:
            break  # the rows come newest activity first: no other one has a turn since either
        try:
            transcript = read(row["session_id"], chats._directory(row))
            if transcript is None:
                continue
            lines = owner_lines(
                transcript, since_ms, _automation_message_ids(conn, row["session_id"]),
                _origin_lookup(sessions, row["session_id"]),
            )
        except Exception:
            logger.exception("Falha ao ler o chat %s para a arrumação", row["session_id"])
            continue
        if not any(owner for owner, _ in lines):
            continue
        labels = {True: tidy_texts.TIDY_LINE_OWNER, False: tidy_texts.TIDY_LINE_BOT}
        body = "\n".join(labels[owner].format(text=_collapse(text)) for owner, text in lines)
        body = body[-min(CHAT_CHARS, left):]
        left -= len(body)
        title = chats.display_title(bot, row["session_id"], row["title"])
        head = (
            tidy_texts.TIDY_CHAT_HEAD.format(title=_collapse(title)) if title
            else tidy_texts.TIDY_CHAT_HEAD_UNTITLED
        )
        parts.append(f"{head}\n{body}")
    return "\n\n".join(parts), len(parts)


# --- The memory files ------------------------------------------------------------------------------


def _open_regular(name: str, dir_fd: int) -> int | None:
    """The file `name` of the open folder `dir_fd`, opened without following a link and without blocking, only
    when it is a regular file with a single name (a second hard link may lead outside the home)."""
    try:
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
    except OSError:
        return None
    try:
        info = os.fstat(descriptor)
        if stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
            return descriptor
    except OSError:
        pass
    os.close(descriptor)
    return None


def _start_of(name: str, dir_fd: int, chars: int) -> str:
    """The first `chars` characters of the trimmed text of a file. Reads a window of bytes, and the whole file only
    when the window was mostly blank; a character the window cuts in two is left out, not replaced."""
    descriptor = _open_regular(name, dir_fd)
    if descriptor is None:
        return ""
    with os.fdopen(descriptor, "rb") as handle:
        window = chars * 4 + 4  # a character is at most 4 bytes
        data = handle.read(window)
        whole = len(data) < window
        text = codecs.getincrementaldecoder("utf-8")(errors="replace").decode(data, final=whole).strip()
        if not whole and len(text) < chars:
            text = (data + handle.read(WHOLE_FILE_BYTES)).decode("utf-8", errors="replace").strip()
        return text[:chars]


def _end_of(name: str, dir_fd: int, chars: int) -> str:
    """The last `chars` characters of the trimmed text of a file, read from its end the same way."""
    descriptor = _open_regular(name, dir_fd)
    if descriptor is None:
        return ""
    with os.fdopen(descriptor, "rb") as handle:
        size = os.fstat(handle.fileno()).st_size
        window = chars * 4 + 4
        start = max(0, size - window)
        handle.seek(start)
        data = handle.read()
        if start:
            skip = 0
            while skip < 3 and skip < len(data) and (data[skip] & 0xC0) == 0x80:
                skip += 1  # the window began inside a character
            data = data[skip:]
        text = data.decode("utf-8", errors="replace").strip()
        if start and len(text) < chars:
            handle.seek(max(0, size - WHOLE_FILE_BYTES))
            text = handle.read().decode("utf-8", errors="replace").strip()
        return text[-chars:]


def _whole_of(name: str, dir_fd: int) -> str:
    """A file read whole (up to `WHOLE_FILE_BYTES`), as it is."""
    descriptor = _open_regular(name, dir_fd)
    if descriptor is None:
        return ""
    with os.fdopen(descriptor, "rb") as handle:
        return handle.read(WHOLE_FILE_BYTES).decode("utf-8", errors="replace")


def _topic_names(folder_fd: int) -> list[str]:
    """The `*.md` files at the root of the open `memory/` (no links, no subfolders), by name, the first hundred."""
    names: list[str] = []
    with os.scandir(folder_fd) as entries:
        for entry in entries:
            if not entry.name.endswith(".md") or not entry.name.isprintable():
                continue
            if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                continue
            names.append(entry.name)
    names.sort()
    return names[: memory.TOPICS_MAX_FILES]


def _open_folder(name: str, dir_fd: int | None = None) -> int | None:
    try:
        return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)
    except OSError:
        return None


def memory_files(home: Path) -> dict[str, Any]:
    """`{index, topics, archive}` of the home of a bot, as far as the prompt reads them: the whole MEMORY.md; each
    `memory/<name>.md` (no archive, no empty one) by its start, up to 3 000 characters and 12 000 in all, as
    `(name, text)` by the name; and `memory/archive.md` by its end, up to 6 000. The home is opened once and
    everything is opened relative to it (and to `memory/`, opened once too), never through a link, a FIFO or a
    file with another hard link, so nothing swapped meanwhile leads outside; what cannot be read is empty. The
    caller has validated `home`."""
    topics: list[tuple[str, str]] = []
    archive = ""
    index = ""
    home_fd = _open_folder(str(home))
    if home_fd is None:
        return {"index": "", "topics": [], "archive": ""}
    try:
        index = _whole_of("MEMORY.md", home_fd)
        folder_fd = _open_folder("memory", home_fd)
        if folder_fd is not None:
            try:
                try:
                    names = _topic_names(folder_fd)
                except OSError:
                    names = []
                left = TOPICS_CHARS
                for name in names:
                    if name == ARCHIVE_NAME or left <= 0:
                        continue
                    shown = _start_of(name, folder_fd, min(TOPIC_CHARS, left))
                    if shown:
                        topics.append((name.removesuffix(".md"), shown))
                        left -= len(shown)
                archive = _end_of(ARCHIVE_NAME, folder_fd, ARCHIVE_CHARS)
            finally:
                os.close(folder_fd)
    finally:
        os.close(home_fd)
    return {"index": index, "topics": topics, "archive": archive}
