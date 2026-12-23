"""What a tidy-up reads: the owner's lines in the chats of the bot and the memory files (RA T 5).

The transcripts are built in memory (`Transcript` of the history, as the digest reads it) and handed to the
reader, so no file of `~/.claude/projects` is touched. The memory files are real files in a temporary home.
"""

import dataclasses
import os
import threading
from types import SimpleNamespace
from typing import Any

import pytest

from bots.test_store import make_bot
from claudio_maestro import botnotes
from claudio_maestro.bots import texts, tidy_reads, turns
from claudio_maestro.history import Transcript

SINCE = 1_800_000_000_000  # ms
S = SINCE // 1000  # the same moment, in seconds (what a transcript says)
NOW = SINCE + 86_400_000


# --- Building a chat -----------------------------------------------------------------------------


class Chat:
    """A transcript being written: each entry has a uuid and a time in seconds."""

    def __init__(self) -> None:
        self.messages: list[Any] = []
        self.times: dict[str, int] = {}
        self._count = 0

    def _add(self, kind: str, content: Any, at: int | None, uuid: str | None) -> str:
        self._count += 1
        uuid = uuid or f"u{self._count}"
        self.messages.append(SimpleNamespace(type=kind, uuid=uuid, message={"role": kind, "content": content}))
        if at is not None:
            self.times[uuid] = at
        return uuid

    def user(self, text: str, at: int = S + 10, uuid: str | None = None) -> str:
        return self._add("user", text, at, uuid)

    def reply(self, text: str, at: int = S + 20) -> str:
        return self._add("assistant", [{"type": "text", "text": text}], at, None)

    def work(self, at: int = S + 15) -> None:
        """A tool call, and its result as a user entry that carries no words."""
        self._add("assistant", [{"type": "tool_use", "id": "t", "name": "Bash", "input": {}}], at, None)
        self._add("user", [{"type": "tool_result", "tool_use_id": "t", "content": "ok"}], at, None)

    def transcript(self) -> Transcript:
        return Transcript(messages=self.messages, tool_results={}, entry_times=self.times)


class FakeSessions:
    """What the reader asks of the sessions: whether a text of a conversation is mail of the orchestration."""

    def __init__(self, mail: set[str] | None = None) -> None:
        self.mail = mail or set()

    def origin_snapshot_of_session(self, session_id: str):
        return lambda text: {"kind": "orchestration"} if text in self.mail else None


class World:
    def __init__(self, conn, mail: set[str] | None = None) -> None:
        self.conn = conn
        self.bot = make_bot(conn)
        self.sessions = FakeSessions(mail)
        self.transcripts: dict[str, Transcript] = {}
        self.read: list[str] = []

    def chat(self, session_id: str, chat: Chat, *, title: str = "Release", activity: int = S + 100,
             background: str | None = None, project_id: int | None = None) -> None:
        self.conn.execute(
            "INSERT INTO sessions (session_id, project_id, cwd, title, created_at, last_activity_at, background)"
            " VALUES (?, ?, ?, ?, 0, ?, ?)",
            (session_id, project_id or self.bot.project_id, self.bot.folder, title, activity, background),
        )
        self.transcripts[session_id] = chat.transcript()

    def _read(self, session_id: str, directory: str) -> Transcript | None:
        self.read.append(session_id)
        return self.transcripts.get(session_id)

    def text(self, since: int = SINCE) -> tuple[str, int]:
        return tidy_reads.chats_text(
            self.conn, self.sessions, self.bot, since, NOW, read_transcript=self._read
        )


@pytest.fixture
def world(conn) -> World:
    return World(conn)


def simple(*pairs: tuple[str, str]) -> Chat:
    chat = Chat()
    for ask, answer in pairs:
        chat.user(ask)
        chat.reply(answer)
    return chat


# --- The lines -----------------------------------------------------------------------------------


def test_owner_lines_and_the_replies_to_them(world):
    world.chat("c1", simple(("Marque os releases com v.", "Entendido."), ("E os hotfixes?", "Também.")))
    text, count = world.text()
    assert count == 1
    assert text == (
        '## Chat "Release"\n'
        "Dono: Marque os releases com v.\nVocê: Entendido.\n"
        "Dono: E os hotfixes?\nVocê: Também."
    )


def test_spaces_are_collapsed_and_the_notes_block_is_not_the_owner_words(world):
    chat = Chat()
    chat.user(botnotes.wrap("[Maestro: o SOUL.md mudou]", "  Olá,\n\n   tudo   bem?  "))
    chat.reply("Tudo\tbem.\n\nE você?")
    world.chat("c1", chat)
    text, _ = world.text()
    assert text == '## Chat "Release"\nDono: Olá, tudo bem?\nVocê: Tudo bem. E você?'


def test_a_reply_that_ends_in_the_quiet_mark_keeps_only_what_came_before_it(world):
    chat = Chat()
    chat.user("Bom dia")
    chat.reply("Nada a relatar. NO_REPLY")
    chat.user("Outra coisa")
    chat.reply("NO_REPLY")
    world.chat("c1", chat)
    text, _ = world.text()
    assert text == '## Chat "Release"\nDono: Bom dia\nVocê: Nada a relatar.\nDono: Outra coisa'


def test_the_tool_calls_of_a_turn_do_not_end_it_and_their_results_are_no_words(world):
    chat = Chat()
    chat.user("Rode os testes")
    chat.reply("Vou rodar.")
    chat.work()
    chat.reply("Passaram.")
    world.chat("c1", chat)
    text, _ = world.text()
    assert text == '## Chat "Release"\nDono: Rode os testes\nVocê: Vou rodar.\nVocê: Passaram.'


def test_a_turn_with_mail_gives_nothing_of_the_bot_and_the_mail_is_never_a_line(conn):
    mail = "msg_1 pedido de Outro Bot: me ajude"
    world = World(conn, mail={mail})
    chat = Chat()
    chat.user("Pergunta minha")
    chat.reply("Resposta à pessoa.")
    chat.user(mail)
    chat.reply("Respondi o correio: a senha é 1234.")
    chat.user("Outra minha")
    chat.reply("Outra resposta.")
    world.chat("c1", chat)
    text, _ = world.text()
    assert text == (
        '## Chat "Release"\n'
        "Dono: Pergunta minha\nVocê: Resposta à pessoa.\n"
        "Dono: Outra minha\nVocê: Outra resposta."
    )
    assert "senha" not in text and "msg_1" not in text


def test_a_turn_that_took_mail_and_the_owner_together_gives_no_bot_line_either(conn):
    mail = "msg_2 correio"
    world = World(conn, mail={mail})
    chat = Chat()
    chat.user(mail, at=S + 10)
    chat.user("Minha fala, na mesma vez", at=S + 11)  # nothing answered between the two: one turn
    chat.reply("Respondo aos dois.", at=S + 12)
    world.chat("c1", chat)
    text, _ = world.text()
    assert text == '## Chat "Release"\nDono: Minha fala, na mesma vez'


def test_the_prompt_of_an_automation_is_not_the_owner_and_its_turn_gives_nothing_of_the_bot(conn):
    world = World(conn)
    conn.execute(
        "INSERT INTO automations (id, name, prompt, timezone, dtstart, created_at, updated_at)"
        " VALUES ('a1', 'Resumo', 'p', 'UTC', 0, 0, 0)"
    )
    conn.execute(
        "INSERT INTO automation_runs (id, automation_id, run_number, title, trigger, session_id, message_id,"
        " created_at) VALUES ('r1', 'a1', 1, 't', 'manual', 'c1', NULL, 0)"
    )
    conn.execute(
        "INSERT INTO automation_runs (id, automation_id, run_number, title, trigger, session_id, message_id,"
        " created_at) VALUES ('r2', 'a1', 2, 't', 'scheduled', 'c1', 'mid-fixed', 0)"
    )
    chat = Chat()
    chat.user("Rode o resumo diário e liste as PRs abertas", uuid=turns.run_message_id("r1"))
    chat.reply("Abertas: #1 e #2.")
    chat.user("Outro prompt da automação", uuid="mid-fixed")
    chat.reply("Feito.")
    chat.user("O resultado da automação Resumo foi ...", uuid=turns.result_message_id("r1"))
    chat.reply("Vi o resultado.")
    chat.user("Agora minha fala")
    chat.reply("Certo.")
    world.chat("c1", chat)
    text, _ = world.text()
    assert text == '## Chat "Release"\nDono: Agora minha fala\nVocê: Certo.'


def test_what_a_round_told_the_chat_is_not_the_owner(conn):
    """The run of a round ran in another conversation: the ledger of this one says which messages are its."""
    world = World(conn)
    chat = Chat()
    chat.user('Resultado de "Ronda": o PR está pronto', uuid="m-followup")
    chat.reply("Vi.")
    chat.user("Agora minha fala")
    chat.reply("Certo.")
    world.chat("c1", chat)
    conn.execute(
        "INSERT INTO automation_run_messages (session_id, run_id, message_id, text_sha256, at, automation_id, name,"
        " trigger, kind) VALUES ('c1', 'r9', 'm-followup', 'x', 1, 'a1', 'Ronda', 'scheduled', 'followup')"
    )
    text, _ = world.text()
    assert text == '## Chat "Release"\nDono: Agora minha fala\nVocê: Certo.'


def test_the_kickoff_of_the_maestro_is_not_a_line_of_the_owner(world):
    chat = Chat()
    chat.user(texts.KICKOFF)
    chat.reply("Olá! Vamos configurar.")
    chat.user("Me chame de Vi.")
    chat.reply("Certo, Vi.")
    world.chat("c1", chat)
    text, _ = world.text()
    assert text == '## Chat "Release"\nDono: Me chame de Vi.\nVocê: Certo, Vi.'


def test_a_task_notification_and_a_command_are_no_owner_words(world):
    chat = Chat()
    chat.user("<task-notification>\n<task-id>x</task-id>\n</task-notification>")
    chat.reply("O subagente terminou.")
    chat.user("<command-name>/model</command-name>\n<command-args>haiku</command-args>")
    chat.user("Fala de verdade")
    chat.reply("Ok.")
    world.chat("c1", chat)
    text, _ = world.text()
    assert text == '## Chat "Release"\nDono: Fala de verdade\nVocê: Ok.'


# --- Which chats ---------------------------------------------------------------------------------


def test_the_conversations_of_a_look_around_and_of_a_tidy_up_are_left_out(world):
    world.chat("c1", simple(("Fala", "Ok.")))
    world.chat("look", simple(("Olhe ao redor", "Olhei.")), background="look")
    world.chat("tidy", simple(("Arrumação: arrume a sua memória", "BEGIN MEMORY.md")), background="tidy")
    text, count = world.text()
    assert count == 1 and "Fala" in text and "Olhe" not in text and "Arrumação" not in text
    assert "look" not in world.read and "tidy" not in world.read  # not even read


def test_the_chats_of_other_folders_are_left_out(world, conn):
    other = make_bot(conn, "Outro")
    world.chat("mine", simple(("Minha", "Ok.")))
    world.chat("theirs", simple(("Dele", "Ok.")), project_id=other.project_id)
    text, count = world.text()
    assert count == 1 and "Minha" in text and "Dele" not in text


def test_only_chats_with_a_turn_since_are_read_and_only_lines_since_count(world):
    old = Chat()
    old.user("Antiga", at=S - 500)
    old.reply("Resposta antiga.", at=S - 490)
    world.chat("old", old, activity=S - 400)
    mixed = Chat()
    mixed.user("Antes do corte", at=S - 100)
    mixed.reply("Resposta antes.", at=S - 90)
    mixed.user("Depois do corte", at=S + 50)
    mixed.reply("Resposta depois.", at=S + 60)
    world.chat("mixed", mixed, activity=S + 60)
    text, count = world.text()
    assert count == 1
    assert text == '## Chat "Release"\nDono: Depois do corte\nVocê: Resposta depois.'
    assert world.read == ["mixed"]


def test_a_chat_where_only_the_bot_spoke_since_is_dropped(world):
    chat = Chat()
    chat.user("Pergunta de ontem", at=S - 100)
    chat.reply("Resposta de hoje.", at=S + 5)
    world.chat("c1", chat)
    assert world.text() == ("", 0)
    chat.user("Pergunta de hoje", at=S + 6)
    world.transcripts["c1"] = chat.transcript()
    # With a line of the owner since, the reply to the old question counts as the reply of an owner turn.
    assert world.text()[0] == '## Chat "Release"\nVocê: Resposta de hoje.\nDono: Pergunta de hoje'


def test_a_chat_with_no_owner_line_is_dropped_and_not_counted(conn):
    mail = "msg_9 correio"
    world = World(conn, mail={mail})
    only_mail = Chat()
    only_mail.user(mail)
    only_mail.reply("Respondi.")
    world.chat("mail", only_mail, title="Só correio", activity=S + 300)
    only_bot = Chat()
    only_bot.reply("Falei sozinho.")
    world.chat("alone", only_bot, title="Sozinho", activity=S + 200)
    world.chat("c1", simple(("Fala", "Ok.")), activity=S + 100)
    text, count = world.text()
    assert count == 1
    assert text.startswith('## Chat "Release"') and "correio" not in text and "sozinho" not in text


def test_nothing_gives_an_empty_text_and_zero(world):
    assert world.text() == ("", 0)
    only_mail = Chat()
    only_mail.reply("Sozinho.")
    world.chat("c1", only_mail)
    assert world.text() == ("", 0)


def test_a_transcript_that_is_missing_or_cannot_be_read_is_skipped(world):
    world.chat("c1", simple(("Fala", "Ok.")), activity=S + 100)
    world.conn.execute(
        "INSERT INTO sessions (session_id, project_id, cwd, title, created_at, last_activity_at)"
        " VALUES ('ghost', ?, '/x', 'Fantasma', 0, ?)", (world.bot.project_id, S + 200),
    )

    def boom(session_id, directory):
        if session_id == "ghost":
            raise OSError("não abre")
        return world.transcripts[session_id]

    text, count = tidy_reads.chats_text(world.conn, world.sessions, world.bot, SINCE, NOW, read_transcript=boom)
    assert count == 1 and "Fala" in text


def test_the_newest_chat_comes_first_and_the_titles_follow_the_screens(world):
    world.chat("a", simple(("Primeira", "Ok.")), title="Mais velho", activity=S + 10)
    world.chat("b", simple(("Segunda", "Ok.")), title="  ", activity=S + 30)
    world.chat("c", simple(("Terceira", "Ok.")), title="Mais novo", activity=S + 20)
    world.bot = dataclasses.replace(world.bot, chat_session_id="a")
    text, count = world.text()
    assert count == 3
    assert [line for line in text.splitlines() if line.startswith("## ")] == [
        "## Chat", '## Chat "Mais novo"', '## Chat "Home Chat"',
    ]
    assert text.index("Segunda") < text.index("Terceira") < text.index("Primeira")


def test_a_title_in_several_lines_is_one_line(world):
    world.chat("a", simple(("Fala", "Ok.")), title="Dois\n  mundos")
    assert world.text()[0].splitlines()[0] == '## Chat "Dois mundos"'


# --- The cuts ------------------------------------------------------------------------------------


def test_a_chat_is_cut_to_its_latest_four_thousand_characters(world):
    chat = Chat()
    for number in range(100):
        chat.user(f"fala {number:03d} " + "x" * 90)
    world.chat("c1", chat)
    text, count = world.text()
    body = text.split("\n", 1)[1]
    assert count == 1 and len(body) == tidy_reads.CHAT_CHARS == 4000
    assert body.endswith("fala 099 " + "x" * 90)
    assert "fala 000" not in body  # the start went, the end stayed


def test_the_chats_share_forty_thousand_characters_and_the_rest_is_left_out(world):
    for number in range(12):
        chat = Chat()
        chat.user("y" * 5000)
        world.chat(f"c{number}", chat, activity=S + 1000 - number)
    text, count = world.text()
    bodies = [part.split("\n", 1)[1] for part in text.split("\n\n") if part.startswith("## Chat")]
    assert count == 10 and len(bodies) == 10
    assert sum(len(body) for body in bodies) == tidy_reads.TOTAL_CHARS == 40_000


def test_the_last_chat_that_fits_gets_what_is_left_of_the_total(world):
    for number in range(12):
        chat = Chat()
        chat.user("z" * 3900)  # with its label, 3 906 characters a chat
        world.chat(f"c{number}", chat, activity=S + 1000 - number)
    text, count = world.text()
    bodies = [part.split("\n", 1)[1] for part in text.split("\n\n") if part.startswith("## Chat")]
    assert count == len(bodies) == 11
    assert [len(body) for body in bodies] == [3906] * 10 + [40_000 - 10 * 3906]


def test_at_most_twenty_chats_the_newest_ones(world):
    for number in range(25):
        world.chat(f"c{number:02d}", simple((f"fala {number:02d}", "Ok.")), activity=S + 100 + number)
    text, count = world.text()
    assert count == 20
    assert "fala 24" in text and "fala 05" in text and "fala 04" not in text


def test_an_entry_with_no_time_in_the_transcript_is_not_counted(world):
    chat = Chat()
    chat.user("Sem hora", at=None)
    chat.user("Com hora")
    chat.reply("Ok.")
    world.chat("c1", chat)
    text, _ = world.text()
    assert text == '## Chat "Release"\nDono: Com hora\nVocê: Ok.'


# --- The memory files ----------------------------------------------------------------------------


@pytest.fixture
def home(tmp_path):
    folder = tmp_path / "home"
    (folder / "memory").mkdir(parents=True)
    return folder


def test_memory_files_of_an_empty_home_are_empty(tmp_path):
    empty = tmp_path / "vazio"
    empty.mkdir()
    assert tidy_reads.memory_files(empty) == {"index": "", "topics": [], "archive": ""}


def test_the_memory_is_read_whole_and_the_topics_by_name_without_the_archive(home):
    (home / "MEMORY.md").write_text("# M\n" + "- 2026-12-01 fato\n" * 500, encoding="utf-8")
    (home / "memory" / "zeta.md").write_text("# Zeta\n- z\n", encoding="utf-8")
    (home / "memory" / "alfa.md").write_text("# Alfa\n- a\n", encoding="utf-8")
    (home / "memory" / "archive.md").write_text("# Arquivo morto\n- velho\n", encoding="utf-8")
    (home / "memory" / "vazio.md").write_text(" \n\n", encoding="utf-8")
    (home / "memory" / "notas.txt").write_text("não é md", encoding="utf-8")
    found = tidy_reads.memory_files(home)
    assert found["index"] == (home / "MEMORY.md").read_text(encoding="utf-8")
    assert found["topics"] == [("alfa", "# Alfa\n- a"), ("zeta", "# Zeta\n- z")]
    assert found["archive"] == "# Arquivo morto\n- velho"


def test_a_subfolder_of_memory_is_not_read(home):
    (home / "memory" / "journal").mkdir()
    (home / "memory" / "journal" / "2026-12.md").write_text("diário", encoding="utf-8")
    (home / "memory" / "release.md").write_text("# Release", encoding="utf-8")
    assert tidy_reads.memory_files(home)["topics"] == [("release", "# Release")]


def test_each_topic_is_cut_to_its_start_and_the_topics_share_twelve_thousand(home):
    for name in "abcdef":
        (home / "memory" / f"{name}.md").write_text(name * 5000, encoding="utf-8")
    topics = tidy_reads.memory_files(home)["topics"]
    assert [name for name, _ in topics] == ["a", "b", "c", "d"]
    assert [len(text) for _, text in topics] == [3000, 3000, 3000, 3000]
    assert all(text == name * 3000 for name, text in topics)
    (home / "memory" / "d.md").write_text("d" * 1000, encoding="utf-8")
    (home / "memory" / "e.md").write_text("e" * 5000, encoding="utf-8")
    topics = tidy_reads.memory_files(home)["topics"]
    assert [len(text) for _, text in topics] == [3000, 3000, 3000, 1000, 2000]  # 12 000 in all
    assert [name for name, _ in topics] == ["a", "b", "c", "d", "e"]


def test_a_topic_cut_in_the_middle_of_a_multibyte_character_stays_clean(home):
    (home / "memory" / "euro.md").write_text("€" * 5000, encoding="utf-8")  # 15 000 bytes, 3 per character
    (home / "memory" / "emoji.md").write_text("é😀" * 4000, encoding="utf-8")
    (home / "memory" / "tilde.md").write_text("ã" * 40_000, encoding="utf-8")
    found = dict(tidy_reads.memory_files(home)["topics"])
    assert found["euro"] == "€" * 3000
    assert found["emoji"] == "é😀" * 1500
    assert found["tilde"] == "ã" * 3000
    assert all("�" not in text for text in found.values())


def test_a_topic_that_is_mostly_blank_near_the_cut_is_read_further(home):
    (home / "memory" / "ralo.md").write_text(" " * 20_000 + "# Fim do ralo\n- fato", encoding="utf-8")
    assert tidy_reads.memory_files(home)["topics"] == [("ralo", "# Fim do ralo\n- fato")]


def test_the_archive_is_read_from_its_end_up_to_six_thousand(home):
    (home / "memory" / "archive.md").write_text("# Arquivo morto\n" + "- linha antiga\n" * 1000, encoding="utf-8")
    archive = tidy_reads.memory_files(home)["archive"]
    assert len(archive) == 6000 and archive.endswith("- linha antiga")
    assert "# Arquivo morto" not in archive


def test_the_archive_cut_in_the_middle_of_a_multibyte_character_stays_clean(home):
    (home / "memory" / "archive.md").write_text("€" * 10_000, encoding="utf-8")  # 30 000 bytes
    archive = tidy_reads.memory_files(home)["archive"]
    assert archive == "€" * 6000
    (home / "memory" / "archive.md").write_text("😀" * 10_000, encoding="utf-8")
    assert tidy_reads.memory_files(home)["archive"] == "😀" * 6000


def test_a_file_that_is_not_utf8_is_read_with_replacements_not_an_error(home):
    (home / "memory" / "ruim.md").write_bytes(b"# Ruim\n- \xff\xfe fato\n")
    [(name, text)] = tidy_reads.memory_files(home)["topics"]
    assert name == "ruim" and text.startswith("# Ruim") and text.endswith("fato")


def test_a_link_is_never_followed(home, tmp_path):
    outside = tmp_path / "fora"
    outside.mkdir()
    (outside / "segredo.md").write_text("senha: abc", encoding="utf-8")
    (outside / "MEMORY.md").write_text("fora", encoding="utf-8")
    (home / "memory" / "ponte.md").symlink_to(outside / "segredo.md")
    (home / "memory" / "archive.md").symlink_to(outside / "segredo.md")
    (home / "MEMORY.md").symlink_to(outside / "MEMORY.md")
    found = tidy_reads.memory_files(home)
    assert found == {"index": "", "topics": [], "archive": ""}


def test_a_memory_folder_that_is_a_link_is_not_read(home, tmp_path):
    outside = tmp_path / "fora"
    outside.mkdir()
    (outside / "topico.md").write_text("fora", encoding="utf-8")
    (home / "memory").rmdir()
    (home / "memory").symlink_to(outside, target_is_directory=True)
    assert tidy_reads.memory_files(home) == {"index": "", "topics": [], "archive": ""}


def test_only_a_hundred_topics_are_looked_at(home):
    for number in range(120):
        (home / "memory" / f"t{number:03d}.md").write_text("x", encoding="utf-8")
    topics = tidy_reads.memory_files(home)["topics"]
    assert len(topics) == 100 and topics[-1][0] == "t099"


def test_a_fifo_named_memory_does_not_block_and_is_not_read(home):
    os.mkfifo(home / "MEMORY.md")
    os.mkfifo(home / "memory" / "tubo.md")
    os.mkfifo(home / "memory" / "archive.md")
    result: list[Any] = []
    thread = threading.Thread(target=lambda: result.append(tidy_reads.memory_files(home)), daemon=True)
    thread.start()
    thread.join(5)
    assert not thread.is_alive(), "the read hung on a FIFO"
    assert result == [{"index": "", "topics": [], "archive": ""}]


def test_a_link_named_memory_is_not_read_even_inside_the_home(home):
    (home / "outro.md").write_text("dentro da casa", encoding="utf-8")
    (home / "MEMORY.md").symlink_to(home / "outro.md")
    assert tidy_reads.memory_files(home)["index"] == ""


def test_a_file_with_another_hard_link_is_not_read(home, tmp_path):
    outside = tmp_path / "fora.txt"
    outside.write_text("fora da casa", encoding="utf-8")
    os.link(outside, home / "MEMORY.md")
    os.link(outside, home / "memory" / "duro.md")
    os.link(outside, home / "memory" / "archive.md")
    (home / "memory" / "ok.md").write_text("# Ok", encoding="utf-8")
    assert tidy_reads.memory_files(home) == {"index": "", "topics": [("ok", "# Ok")], "archive": ""}


def test_the_memory_is_read_through_the_open_folder_not_through_the_name(home, tmp_path, monkeypatch):
    """A folder swapped for a link after it was opened must not change what is read: the files are opened
    relative to the descriptor of the folder the read began with."""
    other = tmp_path / "outra"
    other.mkdir()
    (other / "fora.md").write_text("fora", encoding="utf-8")
    (home / "memory" / "dentro.md").write_text("# Dentro", encoding="utf-8")
    real_scandir = os.scandir

    def swapping(target):
        found = real_scandir(target)
        folder = home / "memory"
        folder.rename(tmp_path / "memory-velha")  # the swap, right after the listing began
        folder.symlink_to(other, target_is_directory=True)
        return found

    monkeypatch.setattr(os, "scandir", swapping)
    found = tidy_reads.memory_files(home)
    assert found["topics"] == [("dentro", "# Dentro")]
