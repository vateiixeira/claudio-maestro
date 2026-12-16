"""What a tidy-up does to the disk: the checked plan applied to the MEMORY.md and the topic files of a bot's folder
under the lock of its memory (RA T 10, 12, 14, 18), and the undo of what it did.

The topics and the archive are written before the MEMORY.md, never through a link; the MEMORY.md goes the way the
person's edits do (the snapshot, the lines forgotten in the open turns, one row of the History by the tidy-up).
Real conversations on a scripted fake agent, a folder of the test."""

import asyncio
import itertools
import os
import time
from contextlib import closing
from datetime import datetime

import pytest

from bots.test_tidy_draft import (
    EXAMPLE_INDEX,
    EXAMPLE_MEMORY,
    EXAMPLE_TOPIC,
    FRIDAYS,
    HEAD,
    NEVER,
    POINTER,
    QUICK,
    SHORT,
    STAGING,
    STEP_1,
    STEP_2,
    TAG,
    THURSDAYS,
    draft_of,
    example_draft,
    plan,
)
from bots.test_turn_end import ready_bot, set_script  # noqa: F401
from claudio_maestro import sessions
from claudio_maestro.agent.fake import text_turn
from claudio_maestro.bots import (
    memory,
    store,
    tidy_apply,
    tidy_draft,
    tidy_texts,
    turn_context,
    turns,
)
from claudio_maestro.bots import routines_store as routines
from claudio_maestro.bots.errors import BotError
from claudio_maestro.bots.tidy_draft import TidyRefusal

pytestmark = pytest.mark.anyio

NOW = int(datetime(2026, 12, 11, 12, 0).timestamp() * 1000)  # UTC, see `apply(..., zone="UTC")`
TODAY = "2026-12-11"


@pytest.fixture(autouse=True)
def ticking_clock(monkeypatch):
    ticks = itertools.count(int(time.time()) + 1000)
    monkeypatch.setattr(sessions, "_now", lambda: next(ticks))


class World:
    def __init__(self, env, bot) -> None:
        self.env, self.bot = env, bot
        self.home = env.service.home_of(bot)
        self.memory_path = self.home / "MEMORY.md"
        self.folder = self.home / "memory"

    def set_memory(self, text: str) -> None:
        self.memory_path.write_text(text, encoding="utf-8")
        with closing(self.env.conn()) as conn:
            conn.execute("UPDATE bots SET memory_snapshot = ? WHERE id = ?", (text, self.bot.id))

    def text(self) -> str:
        return self.memory_path.read_text(encoding="utf-8")

    def topic(self, name: str) -> str:
        return (self.folder / f"{name}.md").read_text(encoding="utf-8")

    def files(self) -> list[str]:
        """What the tidy-up may have made in `memory/`."""
        return sorted(p.name for p in self.folder.iterdir() if p.is_file()) if self.folder.exists() else []

    def history(self) -> list[dict]:
        return self.env.service.memory_history(self.bot.id)

    def snapshot(self) -> str | None:
        with closing(self.env.conn()) as conn:
            return store.get_bot(conn, self.bot.id).memory_snapshot

    def apply(self, made=None, memory_read: str = EXAMPLE_MEMORY):
        result = made if made is not None else plan(tidy_draft.check(example_draft(), EXAMPLE_MEMORY))
        return tidy_apply.apply(self.env.service, self.bot, result, memory_read, NOW, zone="UTC")


@pytest.fixture
async def world(bot_env):
    bot = await ready_bot(bot_env)
    result = World(bot_env, bot)
    result.set_memory(EXAMPLE_MEMORY)
    return result


def refused(result) -> str:
    assert isinstance(result, TidyRefusal), result
    return result.code


# --- The example of the reference, on the disk ---------------------------------------------------------------


async def test_the_example_of_the_reference_is_applied_on_disk(world):
    applied = world.apply()

    assert isinstance(applied, tidy_apply.Applied)
    assert world.text() == EXAMPLE_INDEX
    assert world.topic("release") == "\n".join(EXAMPLE_TOPIC) + "\n"
    assert world.topic("archive") == (
        f"{tidy_texts.ARCHIVE_TITLE}\n"
        f"{QUICK} · movida em {TODAY}\n"
        f"- 2026-11-02 ~~O release sai às quintas~~ · substituída em {TODAY}\n"
    )
    [row] = world.history()
    assert applied.row_id == row["id"]
    assert (row["author"], row["session_id"]) == ({"kind": "tidy-up"}, None)
    assert row["files"] == ["MEMORY.md", "memory/release.md", "memory/archive.md"]
    assert row["added"] == [POINTER, TAG]
    assert row["removed"] == [QUICK.split(" · from:")[0], THURSDAYS, STEP_1, STEP_2]
    assert applied.files == row["files"]
    assert applied.summary == {
        "learned": ["Marcar os releases com v"],
        "replaced": ["O release sai às quintas"],
        "filed": [{"topic": "release", "count": 2}],
        "moved": 1,
        "merged": 0,
    }
    # The Maestro last saw the file as it is now: the end of a turn finds nothing to restore or to credit.
    assert sorted(memory.fact_lines(world.snapshot())) == sorted(memory.fact_lines(EXAMPLE_INDEX))


async def test_new_lines_are_not_marked_with_an_origin(world):
    world.apply()
    assert memory.SOURCE_SEPARATOR not in [line for line in world.text().splitlines() if "release.md" in line][0]
    assert TAG in world.text().splitlines()
    # The marks the lines already had are kept.
    assert FRIDAYS in world.text().splitlines()


async def test_a_new_topic_gets_the_title_of_the_draft_or_its_name(world):
    titled = tidy_draft.check(example_draft(), EXAMPLE_MEMORY)
    untitled = draft_of(EXAMPLE_INDEX, {"release": [STEP_1, STEP_2]}, [THURSDAYS])
    world.apply(plan(titled))
    assert world.topic("release").startswith(EXAMPLE_TOPIC[0] + "\n")
    (world.folder / "release.md").unlink()
    world.set_memory(EXAMPLE_MEMORY)
    world.apply(plan(tidy_draft.check(untitled, EXAMPLE_MEMORY)))
    assert world.topic("release").splitlines()[0] == tidy_texts.TOPIC_TITLE.format(topic="release")


async def test_an_existing_topic_only_gets_the_lines_it_lacks_at_the_end(world):
    world.folder.mkdir(exist_ok=True)
    (world.folder / "release.md").write_text(f"# O que eu guardei\n{STEP_1}\n- uma linha minha", encoding="utf-8")
    applied = world.apply()
    # The title of the draft is ignored, the line the file has is not written again, the new one goes to the end.
    assert world.topic("release") == f"# O que eu guardei\n{STEP_1}\n- uma linha minha\n{STEP_2}\n"
    assert applied.summary["filed"] == [{"topic": "release", "count": 2}]  # the lines MEMORY.md lost for it


async def test_only_the_topics_changed_has_no_history_row(world):
    keep = draft_of(EXAMPLE_MEMORY, {"release": EXAMPLE_TOPIC})
    applied = world.apply(plan(tidy_draft.check(keep, EXAMPLE_MEMORY)))
    assert isinstance(applied, tidy_apply.Applied) and applied.row_id is None
    assert world.text() == EXAMPLE_MEMORY and world.history() == []
    assert world.topic("release") == "\n".join(EXAMPLE_TOPIC) + "\n"
    assert applied.files == ["memory/release.md"]


# --- What changed meanwhile ----------------------------------------------------------------------------------


async def test_memory_changed_meanwhile_is_changed_and_writes_nothing(world):
    ready = plan(tidy_draft.check(example_draft(), EXAMPLE_MEMORY))
    # A chat took a line the plan takes out, after the run read the file.
    world.set_memory(EXAMPLE_MEMORY.replace(STEP_1 + "\n", ""))
    before = world.text()

    result = world.apply(ready)

    assert refused(result) == "tidyUpChanged"
    assert result.text == tidy_texts.TIDY_FAILURES["tidyUpChanged"]
    assert world.text() == before and world.files() == [] and world.history() == []


async def test_a_line_a_chat_added_meanwhile_is_kept(world):
    ready = plan(tidy_draft.check(example_draft(), EXAMPLE_MEMORY))
    newer = EXAMPLE_MEMORY.rstrip("\n") + "\n- 2026-12-11 Uma linha que um chat acabou de anotar\n"
    world.set_memory(newer)

    world.apply(ready)

    assert "- 2026-12-11 Uma linha que um chat acabou de anotar" in world.text().splitlines()
    assert STEP_1 not in world.text()


async def test_a_result_over_the_cap_and_longer_is_too_long_and_writes_nothing(world):
    grows = HEAD + "\n".join(
        [SHORT, QUICK, THURSDAYS, FRIDAYS, STEP_1, STEP_2, STAGING, NEVER,
         "- 2026-12-11 Um fato novo", "- 2026-12-11 Outro fato novo"]
    ) + "\n"
    ready = plan(tidy_draft.check(draft_of(grows), EXAMPLE_MEMORY))
    # Meanwhile the file filled up to one line below the cap: the plan would take it over, and longer.
    crowded = EXAMPLE_MEMORY + "".join(f"- 2026-01-02 fato {n}\n" for n in range(memory.CAP - 11))
    world.set_memory(crowded)

    result = world.apply(ready)

    assert refused(result) == "tidyUpTooLong"
    assert result.text == tidy_texts.TIDY_FAILURES["tidyUpTooLong"].format(max=memory.CAP)
    assert world.text() == crowded and world.files() == []


# --- The order and what is refused ---------------------------------------------------------------------------


async def test_topics_written_before_memory(world, monkeypatch):
    def broken(path, text):
        raise OSError("disco cheio")

    monkeypatch.setattr(memory, "_write_atomic", broken)

    result = world.apply()

    assert refused(result) == "tidyUpNotApplied"
    assert result.text == tidy_texts.TIDY_FAILURES["tidyUpNotApplied"]
    # The topics stay, the MEMORY.md never goes without them, and no row of the History or snapshot is left.
    assert world.topic("release") and world.topic("archive")
    assert world.text() == EXAMPLE_MEMORY
    assert world.history() == [] and world.snapshot() == EXAMPLE_MEMORY

    # The next attempt does not write the lines twice.
    monkeypatch.undo()
    applied = world.apply()
    assert isinstance(applied, tidy_apply.Applied) and world.text() == EXAMPLE_INDEX
    assert world.topic("release") == "\n".join(EXAMPLE_TOPIC) + "\n"
    assert world.topic("archive").count("movida em") == 1


async def test_archive_symlink_refused(world, tmp_path):
    outside = tmp_path / "fora.md"
    outside.write_text("não me toque\n", encoding="utf-8")
    world.folder.mkdir(exist_ok=True)
    os.symlink(outside, world.folder / "archive.md")

    result = world.apply()

    assert refused(result) == "tidyUpNotApplied"
    assert outside.read_text(encoding="utf-8") == "não me toque\n"
    # Everything is checked before anything is written.
    assert not (world.folder / "release.md").exists()
    assert world.text() == EXAMPLE_MEMORY and world.history() == []


async def test_a_topic_symlink_is_refused_too(world, tmp_path):
    outside = tmp_path / "fora.md"
    outside.write_text("não me toque\n", encoding="utf-8")
    world.folder.mkdir(exist_ok=True)
    os.symlink(outside, world.folder / "release.md")

    assert refused(world.apply()) == "tidyUpNotApplied"
    assert outside.read_text(encoding="utf-8") == "não me toque\n"
    assert not (world.folder / "archive.md").exists()


async def test_a_memory_folder_that_is_a_link_is_refused(world, tmp_path):
    elsewhere = tmp_path / "outra"
    elsewhere.mkdir()
    world.folder.rmdir()
    os.symlink(elsewhere, world.folder)

    assert refused(world.apply()) == "tidyUpNotApplied"
    assert list(elsewhere.iterdir()) == []
    assert world.text() == EXAMPLE_MEMORY


async def test_a_file_with_another_hard_link_is_refused(world, tmp_path):
    outside = tmp_path / "fora.md"
    outside.write_text("não me toque\n", encoding="utf-8")
    world.folder.mkdir(exist_ok=True)
    os.link(outside, world.folder / "archive.md")

    assert refused(world.apply()) == "tidyUpNotApplied"
    assert outside.read_text(encoding="utf-8") == "não me toque\n"


async def test_a_file_changed_between_the_read_and_the_write_is_not_applied(world, monkeypatch):
    world.folder.mkdir(exist_ok=True)
    (world.folder / "release.md").write_text("# Release\n- 2026-10-09 antiga\n", encoding="utf-8")
    real = tidy_apply._append

    def racing(folder_fd, name, before, text):
        if name == "release.md":  # an agent writes the topic after it was read, before it is replaced
            (world.folder / "release.md").write_text("# Release\n- 2026-10-09 antiga\n- chegou agora\n", encoding="utf-8")
        return real(folder_fd, name, before, text)

    monkeypatch.setattr(tidy_apply, "_append", racing)

    result = world.apply()

    assert refused(result) == "tidyUpNotApplied"
    assert "chegou agora" in world.topic("release") and world.text() == EXAMPLE_MEMORY


async def test_memory_changed_right_before_its_write_is_changed_and_does_not_write_it(world, monkeypatch):
    newer = EXAMPLE_MEMORY.rstrip("\n") + "\n- 2026-12-11 Uma linha que um chat acabou de anotar\n"
    real = memory.record_history

    def late_chat(*args, **kwargs):
        row = real(*args, **kwargs)
        world.memory_path.write_text(newer, encoding="utf-8")  # after the read under the lock, before the write
        return row

    monkeypatch.setattr(memory, "record_history", late_chat)

    result = world.apply()

    assert refused(result) == "tidyUpChanged"
    assert world.text() == newer
    assert world.history() == []  # the row of the History went back with the transaction
    assert world.topic("release") == "\n".join(EXAMPLE_TOPIC) + "\n"  # what the topics took stays


async def test_a_database_that_breaks_leaves_the_memory_as_it_was(world, monkeypatch):
    monkeypatch.setattr(memory, "record_history", lambda *a, **k: 1 / 0)
    assert refused(world.apply()) == "tidyUpNotApplied"
    assert world.text() == EXAMPLE_MEMORY


# --- The open chats ------------------------------------------------------------------------------------------


async def test_open_chat_turn_end_does_not_restore_tidied_lines(world):
    env, bot = world.env, world.bot
    chat = bot.chat_session_id
    result: dict = {}

    def script(content):
        # A turn of the chat is open when the tidy-up writes its file.
        with closing(env.conn()) as conn:
            turns.open_turn(conn, chat, turns.start_of("owner", EXAMPLE_MEMORY, None), 1.0)
        result["applied"] = world.apply()
        with closing(env.conn()) as conn:
            result["forgotten"] = turn_context.forgotten_lines(conn, chat)
        return text_turn("s", "ok")

    set_script(env, script)
    await env.sessions.send(chat, "oi")
    async with asyncio.timeout(5):
        while env.sessions.get(chat).state != "idle" or env.sessions.get(chat).pending_turns:
            await asyncio.sleep(0.02)
        await env.service.settled()

    assert isinstance(result["applied"], tidy_apply.Applied)
    # Every line the tidy-up took out is noted as forgotten for the turn, and the end of the turn cleared them.
    assert {STEP_1, STEP_2, THURSDAYS} <= set(result["forgotten"])
    assert world.text() == EXAMPLE_INDEX
    with closing(env.conn()) as conn:
        assert turn_context.forgotten_lines(conn, chat) == []
    # One row, the tidy-up's: the end of the turn added none.
    assert [row["author"] for row in world.history()] == [{"kind": "tidy-up"}]


# --- Undo ----------------------------------------------------------------------------------------------------


def runner_of(env):
    from claudio_maestro.bots import tidy_runner, tidy_slots

    return tidy_runner.TidyRunner(env.service, env.sessions, tidy_slots.TidySlots(), lambda: float(NOW), "UTC")


def remember_last(world, row_id, **fields) -> None:
    summary = {
        "at": NOW, "tookMs": 1000, "chats": 2, "rowId": row_id, "learned": ["x"], "replaced": [], "filed": [],
        "moved": 0, "merged": 0, **fields,
    }
    with closing(world.env.conn()) as conn:
        routines.set_tidy_state(conn, world.bot.id, tidy_last=summary)


async def test_undo_puts_memory_back_topics_stay(world):
    applied = world.apply()
    remember_last(world, applied.row_id)
    runner = runner_of(world.env)

    done = await runner.undo(world.bot.id, applied.row_id)

    assert done["undone"] is True and done["tidyUp"]["last"]["undone"] is True
    # The facts of the tidy-up are back in the file (at the top: the history puts back what it removed there),
    # what it added is gone, and the copies in the topic files and the archive stay.
    assert sorted(memory.fact_lines(world.text())) == sorted(memory.fact_lines(EXAMPLE_MEMORY))
    assert world.topic("release") == "\n".join(EXAMPLE_TOPIC) + "\n"
    assert "movida em" in world.topic("archive")


async def test_undo_after_later_change_refused(world):
    applied = world.apply()
    remember_last(world, applied.row_id)
    # A chat took one of the lines the tidy-up added: nothing is undone, and nothing is half undone.
    world.set_memory(world.text().replace(TAG + "\n", ""))
    before = world.text()
    runner = runner_of(world.env)

    done = await runner.undo(world.bot.id, applied.row_id)

    # Like the Orca: a success that says nothing was undone (the text of why is in `message`), the row not undone.
    assert (done["undone"], done["message"]) == (False, tidy_texts.TIDY_UNDO_CHANGED)
    assert done["tidyUp"]["last"]["undone"] is False
    assert world.text() == before


async def test_undo_stale_row(world):
    applied = world.apply()
    remember_last(world, applied.row_id + 1)  # a newer tidy-up has taken the place of `last`
    runner = runner_of(world.env)

    with pytest.raises(BotError) as refusal:
        await runner.undo(world.bot.id, applied.row_id)

    assert (refusal.value.code, refusal.value.message) == ("tidy_up_stale", tidy_texts.TIDY_UNDO_STALE)
    assert world.text() == EXAMPLE_INDEX


async def test_undone_twice_is_left_as_it_is(world, monkeypatch):
    applied = world.apply()
    remember_last(world, applied.row_id)
    runner = runner_of(world.env)
    await runner.undo(world.bot.id, applied.row_id)
    after = world.text()
    calls = []
    real = world.env.service.person_undo
    monkeypatch.setattr(world.env.service, "person_undo", lambda *a, **k: calls.append(a) or real(*a, **k))

    again = await runner.undo(world.bot.id, applied.row_id)

    # The row is undone already: a success that says so, and the History is not asked.
    assert again["undone"] is False and "message" not in again and again["tidyUp"]["last"]["undone"] is True
    assert calls == [] and world.text() == after


async def test_undo_runs_under_the_memory_lock_of_the_bot(world, monkeypatch):
    applied = world.apply()
    remember_last(world, applied.row_id)
    held = []
    real = world.env.service.person_undo
    service = world.env.service

    def spy(*args, **kwargs):
        held.append(service.memory_lock(world.bot.id).locked())
        return real(*args, **kwargs)

    monkeypatch.setattr(service, "person_undo", spy)

    done = await runner_of(world.env).undo(world.bot.id, applied.row_id)

    assert done["undone"] is True and held == [True]


async def test_a_topic_the_draft_checks_never_lets_in_is_never_a_path(world):
    ready = plan(tidy_draft.check(example_draft(), EXAMPLE_MEMORY))
    ready.topics["../fora"] = ["- 2026-10-01 x"]  # what a bug upstream could hand over
    assert refused(world.apply(ready)) == "tidyUpNotApplied"
    assert world.files() == [] and world.text() == EXAMPLE_MEMORY


async def test_a_replaced_topic_keeps_the_mode_of_the_file(world):
    world.folder.mkdir(exist_ok=True)
    path = world.folder / "release.md"
    path.write_text(f"# Release\n{STEP_1}\n", encoding="utf-8")
    path.chmod(0o640)
    world.apply()
    assert (path.stat().st_mode & 0o777) == 0o640
