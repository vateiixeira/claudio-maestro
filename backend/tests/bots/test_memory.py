from datetime import date
from pathlib import Path

import pytest

from claudio_maestro.bots import memory
from claudio_maestro.bots.errors import BotError

SEED = f"# Memória\n\n{memory.MEMORY_INTRO}\n"


def clock_at(value: float = 1000.0):
    return lambda: value


def test_is_fact_rules():
    assert not memory.is_fact("# Memória")
    assert not memory.is_fact("## Regras")
    assert not memory.is_fact("| a | b |")
    assert not memory.is_fact("<!-- nota -->")
    assert not memory.is_fact("---")
    assert not memory.is_fact("* * *")
    assert not memory.is_fact("===")
    assert not memory.is_fact("= = =")
    assert not memory.is_fact("")
    assert not memory.is_fact("   ")
    assert not memory.is_fact(memory.MEMORY_INTRO)
    assert not memory.is_fact("- x", in_fence=True)
    assert memory.is_fact("- 2026-01-02 Rule: x")
    assert memory.is_fact("texto solto")


def test_facts_skip_code_fences():
    text = "# T\n- a\n```\n- dentro\n```\n~~~\n- tilde\n~~~\n- b\n"
    assert memory.facts(text) == ["- a", "- b"]


def test_loaded_lines_caps_at_200():
    text = "\n".join(f"- f{n}" for n in range(250)) + "\n"
    lines, hidden = memory.loaded_lines(text)
    assert len(lines) == memory.CAP == 200
    assert hidden == 50
    assert memory.loaded_lines("- a\n- b\n") == (["- a", "- b"], 0)


def test_loaded_lines_trims_the_end_of_the_text():
    assert memory.loaded_lines("a\n\n\n") == (["a"], 0)
    assert memory.loaded_lines("a\n\nb  \n \n\t\n") == (["a", "", "b"], 0)
    assert memory.loaded_lines("") == ([], 0)
    assert memory.loaded_lines("\n\n") == ([], 0)
    text = "\n".join(f"- f{n}" for n in range(205)) + "\n\n\n\n"
    lines, hidden = memory.loaded_lines(text)
    assert (len(lines), hidden) == (200, 5)


def test_diff_ignores_source_marks_and_counts():
    before = "- a\n- b · from: alguém\n"
    after = "- b\n- c · from: outro\n- a\n"
    change = memory.diff(before, after)
    assert change == memory.Change(added=["- c"], removed=[])
    change = memory.diff("- a\n- a\n- b\n", "- a\n")
    assert change.removed == ["- a", "- b"]
    assert change.added == []


def test_tag_new_facts():
    before = "# M\n- a · from: antigo\n- b\n"
    after = "# M\n- n\n- a · from: antigo\n- b\n"
    tagged = memory.tag_new_facts(before, after, "outro agente")
    assert tagged == "# M\n- n · from: outro agente\n- a · from: antigo\n- b\n"
    assert memory.tag_new_facts(before, after, None) == after


def test_tag_new_facts_defuses_hand_written_source():
    before = "- a\n"
    after = "- x · from: y\n- a\n"
    assert memory.tag_new_facts(before, after, None) == "- x - from: y\n- a\n"
    assert memory.tag_new_facts(before, after, "z") == "- x - from: y · from: z\n- a\n"


def test_tag_new_facts_keeps_old_mark_when_bot_rewrites_it():
    before = "- a · from: antigo\n"
    after = "- a · from: forjado\n"
    assert memory.tag_new_facts(before, after, "z") == before


def test_tag_new_facts_leaves_fences_alone():
    after = "- n\n```\n- dentro · from: y\n```\n"
    assert memory.tag_new_facts("", after, "z") == (
        "- n · from: z\n```\n- dentro · from: y\n```\n"
    )


def test_restore_lost():
    before = "# M\n- a\n- b\n- c\n"
    after = "# M\n- a\n- c\n"
    assert memory.restore_lost(before, after, forgotten=set()) == before
    assert memory.restore_lost(before, after, forgotten={"b"}) == after
    assert memory.restore_lost(before, after, forgotten={"- 2026-01-01 B"}) == after


def test_restore_lost_top_and_keeps_added_and_mark():
    before = "# M\n- a · from: alguém\n- b\n"
    after = "# M\n- novo\n- b\n"
    restored = memory.restore_lost(before, after, forgotten=set())
    assert restored == "# M\n- a · from: alguém\n- novo\n- b\n"


def test_restore_lost_chain_and_no_op():
    before = "- a\n- b\n- c\n- d\n"
    after = "- a\n- d\n"
    assert memory.restore_lost(before, after, forgotten=set()) == before
    assert memory.restore_lost(before, before, forgotten=set()) == before


def test_restore_lost_never_lands_inside_a_fence():
    before = "- a\n- b\n"
    after = "# M\n```\nx\n"  # the bot dropped every fact and left a fence open
    restored = memory.restore_lost(before, after, forgotten=set())
    assert restored.index("- a") < restored.index("```")
    assert restored.index("- b") < restored.index("```")


def test_forget_matches_words():
    text = "# M\n- 2026-01-02 Rule: Sempre usar Pytest\n- 2026-01-03 Prefers: tabs · from: ele\n"
    new, line = memory.forget(text, "sempre USAR pytest")
    assert line == "- 2026-01-02 Rule: Sempre usar Pytest"
    assert new == "# M\n- 2026-01-03 Prefers: tabs · from: ele\n"
    new, line = memory.forget(text, "- 2026-01-03 Prefers: tabs · from: ele")
    assert line.startswith("- 2026-01-03")
    assert "tabs" not in new


def test_forget_errors():
    text = "- 2026-01-02 usar pytest\n- 2026-01-03 usar ruff\n"
    with pytest.raises(BotError) as none:
        memory.forget(text, "docker")
    assert none.value.code == "invalid_argument"
    assert none.value.message == "Nenhuma linha do MEMORY.md casa com essas palavras."
    with pytest.raises(BotError) as many:
        memory.forget(text, "usar")
    assert many.value.code == "invalid_argument"
    assert many.value.message.startswith("Mais de uma linha casa; use mais palavras: ")
    assert "usar pytest" in many.value.message and "usar ruff" in many.value.message


def test_forget_matches_whole_words_only():
    text = "- 2026-01-02 usar pytest\n- 2026-01-03 usar ruff\n"
    for part in ("t", "test", "pyt", "ruf"):
        with pytest.raises(BotError) as none:
            memory.forget(text, part)
        assert none.value.message == "Nenhuma linha do MEMORY.md casa com essas palavras."
    with pytest.raises(BotError):
        memory.forget(text, "...")
    new, line = memory.forget(text, "PYTEST usar")  # every word, any order
    assert line == "- 2026-01-02 usar pytest"
    assert new == "- 2026-01-03 usar ruff\n"


def test_forget_takes_every_line_stating_the_same_fact():
    text = (
        "- 2026-01-01 usar pytest\n"
        "- 2026-01-02 Usar  Pytest · from: alguém\n"
        "- 2026-01-03 usar ruff\n"
    )
    new, line = memory.forget(text, "pytest")
    assert line == "- 2026-01-01 usar pytest"
    assert new == "- 2026-01-03 usar ruff\n"
    # a longer line holding the same words is a different fact: still ambiguous
    other = "- a pytest\n- a pytest\n- a pytest forte\n"
    with pytest.raises(BotError):
        memory.forget(other, "pytest")
    new, _ = memory.forget(other, "a pytest")
    assert new == "- a pytest forte\n"


def test_forget_then_restore_lost_keeps_the_forgotten_line_out():
    before = "# M\n- 2026-01-01 usar pytest · from: ele\n- 2026-01-02 usar ruff\n"
    after, line = memory.forget(before, "pytest")
    assert memory.restore_lost(before, after, forgotten={line}) == after
    # the bot dropped the other one by hand: that one comes back
    by_hand = "# M\n"
    assert memory.restore_lost(before, by_hand, forgotten={line}) == (
        "# M\n- 2026-01-02 usar ruff\n"
    )


def test_add_fact_top_and_duplicate():
    text = f"{SEED}\n- 2026-01-01 antigo\n"
    new = memory.add_fact(text, "novo fato", date(2026, 12, 9))
    assert new == f"{SEED}\n- 2026-12-09 novo fato\n- 2026-01-01 antigo\n"
    with pytest.raises(BotError) as dup:
        memory.add_fact(new, "Novo  FATO", date(2026, 12, 10))
    assert dup.value.code == "bot_memory_duplicate"
    assert dup.value.message == "Esse fato já está na memória."
    for empty in ("...", "", "  - "):
        with pytest.raises(BotError) as no_fact:
            memory.add_fact(new, empty, date(2026, 12, 10))
        assert no_fact.value.code == "bot_memory_no_fact"
        assert no_fact.value.message == "Escreva o que lembrar."


def test_add_fact_without_facts_goes_to_the_end():
    assert memory.add_fact(SEED, "um", date(2026, 12, 9)) == SEED + "- 2026-12-09 um\n"
    assert memory.add_fact("", "um", date(2026, 12, 9)) == "- 2026-12-09 um\n"
    assert memory.add_fact("# M", "um", date(2026, 12, 9)) == "# M\n- 2026-12-09 um\n"


def test_add_fact_collapses_to_one_line():
    new = memory.add_fact("- 2026-01-01 a\n", "- linha\ndupla", date(2026, 12, 9))
    assert new == "- 2026-12-09 linha dupla\n- 2026-01-01 a\n"


def test_edit_fact():
    text = "# M\n- 2026-01-01 a · from: x\n- 2026-01-02 b\n"
    new = memory.edit_fact(text, "- 2026-01-01 a · from: x", "- 2026-01-01 a corrigido")
    assert new == "# M\n- 2026-01-01 a corrigido\n- 2026-01-02 b\n"
    with pytest.raises(BotError) as stale:
        memory.edit_fact(text, "- 2026-01-09 sumiu", "x")
    assert stale.value.code == "bot_memory_changed"
    with pytest.raises(BotError) as empty:
        memory.edit_fact(text, "- 2026-01-02 b", "...")
    assert empty.value.code == "bot_memory_no_fact"
    with pytest.raises(BotError) as dup:
        memory.edit_fact(text, "- 2026-01-02 b", "- 2026-01-01 a")
    assert dup.value.code == "bot_memory_duplicate"


def test_history_and_undo(conn, tmp_path: Path):
    home = tmp_path / "bot-home"
    home.mkdir()
    before = "# M\n- 2026-01-01 a\n"
    after = "# M\n- 2026-12-09 novo\n- 2026-01-01 a\n"
    (home / "MEMORY.md").write_text(after, encoding="utf-8")
    change = memory.diff(before, after)
    entry = memory.record_history(
        conn,
        bot_id="bot_1",
        session_id="s1",
        author={"kind": "chat", "title": "Conversa"},
        change=change,
        files=["MEMORY.md"],
        clock=clock_at(500.0),
    )
    assert isinstance(entry, int)
    rows = memory.list_history(conn, "bot_1")
    assert len(rows) == 1
    assert rows[0] == {
        "id": entry,
        "bot_id": "bot_1",
        "session_id": "s1",
        "author": {"kind": "chat", "title": "Conversa"},
        "added": ["- 2026-12-09 novo"],
        "removed": [],
        "files": ["MEMORY.md"],
        "undone_at": None,
        "created_at": 500,
    }
    assert memory.list_history(conn, "bot_2") == []

    assert memory.undo(conn, home, "bot_1", entry, clock_at(600.0)) == before
    assert (home / "MEMORY.md").read_text(encoding="utf-8") == before
    assert memory.list_history(conn, "bot_1")[0]["undone_at"] == 600
    with pytest.raises(BotError) as again:
        memory.undo(conn, home, "bot_1", entry, clock_at(700.0))
    assert again.value.code == "bot_memory_undo_stale"


def test_record_history_none_when_nothing_changed(conn):
    result = memory.record_history(
        conn,
        bot_id="bot_1",
        session_id=None,
        author={"kind": "owner"},
        change=memory.Change(added=[], removed=[]),
        files=[],
        clock=clock_at(),
    )
    assert result is None
    assert memory.list_history(conn, "bot_1") == []


def test_undo_stale_when_added_fact_is_gone(conn, tmp_path: Path):
    home = tmp_path
    entry = memory.record_history(
        conn,
        bot_id="bot_1",
        session_id=None,
        author={"kind": "owner"},
        change=memory.Change(added=["- 2026-12-09 novo"], removed=[]),
        files=["MEMORY.md"],
        clock=clock_at(),
    )
    (home / "MEMORY.md").write_text("# M\n- 2026-01-01 outra\n", encoding="utf-8")
    with pytest.raises(BotError) as stale:
        memory.undo(conn, home, "bot_1", entry, clock_at())
    assert stale.value.code == "bot_memory_undo_stale"
    assert stale.value.message == "Nada a desfazer: essas linhas mudaram desde então."
    assert memory.list_history(conn, "bot_1")[0]["undone_at"] is None


def test_undo_puts_back_removed_and_stale_if_already_back(conn, tmp_path: Path):
    home = tmp_path
    (home / "MEMORY.md").write_text("# M\n- 2026-01-02 b\n", encoding="utf-8")
    entry = memory.record_history(
        conn,
        bot_id="bot_1",
        session_id=None,
        author={"kind": "forget"},
        change=memory.Change(added=[], removed=["- 2026-01-01 a"]),
        files=["MEMORY.md"],
        clock=clock_at(),
    )
    assert memory.undo(conn, home, "bot_1", entry, clock_at()) == "# M\n- 2026-01-01 a\n- 2026-01-02 b\n"

    other = memory.record_history(
        conn,
        bot_id="bot_1",
        session_id=None,
        author={"kind": "forget"},
        change=memory.Change(added=[], removed=["- 2026-01-02 b"]),
        files=["MEMORY.md"],
        clock=clock_at(),
    )
    with pytest.raises(BotError) as stale:
        memory.undo(conn, home, "bot_1", other, clock_at())  # "- 2026-01-02 b" is still there
    assert stale.value.code == "bot_memory_undo_stale"


def test_undo_unknown_entry(conn, tmp_path: Path):
    with pytest.raises(BotError) as missing:
        memory.undo(conn, tmp_path, "bot_1", 999, clock_at())
    assert missing.value.code == "bot_memory_history_not_found"


def test_history_is_trimmed_by_age_and_count(conn):
    def record(n: int, at: float) -> int | None:
        return memory.record_history(
            conn,
            bot_id="bot_1",
            session_id=None,
            author={"kind": "owner"},
            change=memory.Change(added=[f"- {n}"], removed=[]),
            files=[],
            clock=clock_at(at),
        )

    record(1, 0.0)
    record(2, memory.HISTORY_MAX_AGE_SECONDS + 10.0)
    assert [row["added"] for row in memory.list_history(conn, "bot_1")] == [["- 2"]]


def test_journal_line(tmp_path: Path):
    kwargs = {"day": date(2026, 12, 9), "number": 12, "status": "done", "title": "A | b"}
    memory.append_journal(tmp_path, prs=["#47"], **kwargs)
    path = tmp_path / "memory" / "journal" / "2026-12.md"
    # One line for each PR linked (the Orca's journal), and a plain one only when none is.
    assert path.read_text(encoding="utf-8") == (
        "# Journal 2026-12\n"
        "- 2026-12-09 | item #12 | done | PR #47 | A / b\n"
    )
    memory.append_journal(tmp_path, prs=["#47"], **kwargs)
    assert path.read_text(encoding="utf-8").count("item #12") == 1
    memory.append_journal(tmp_path, prs=["o/r#7", "p/q#7"], **{**kwargs, "number": 14})
    assert path.read_text(encoding="utf-8").splitlines()[-2:] == [
        "- 2026-12-09 | item #14 | done | PR o/r#7 | A / b",
        "- 2026-12-09 | item #14 | done | PR p/q#7 | A / b",
    ]
    memory.append_journal(tmp_path, prs=[], **{**kwargs, "number": 1, "title": "outro"})
    memory.append_journal(tmp_path, prs=[], **{**kwargs, "number": 13, "title": "mais"})
    lines = path.read_text(encoding="utf-8").splitlines()
    assert "- 2026-12-09 | item #1 | done | outro" in lines
    assert "- 2026-12-09 | item #13 | done | mais" in lines


def test_journal_refuses_symlinks(tmp_path: Path):
    outside = tmp_path / "fora"
    outside.mkdir()
    kwargs = {
        "day": date(2026, 12, 9), "number": 1, "status": "done", "title": "t", "prs": [],
    }

    memory_link = tmp_path / "a"
    memory_link.mkdir()
    (memory_link / "memory").symlink_to(outside, target_is_directory=True)
    with pytest.raises(BotError):
        memory.append_journal(memory_link, **kwargs)

    journal_link = tmp_path / "b"
    (journal_link / "memory").mkdir(parents=True)
    (journal_link / "memory" / "journal").symlink_to(outside, target_is_directory=True)
    with pytest.raises(BotError):
        memory.append_journal(journal_link, **kwargs)

    file_link = tmp_path / "c"
    (file_link / "memory" / "journal").mkdir(parents=True)
    target = outside / "alvo.md"
    target.write_text("intacto\n", encoding="utf-8")
    (file_link / "memory" / "journal" / "2026-12.md").symlink_to(target)
    with pytest.raises(BotError):
        memory.append_journal(file_link, **kwargs)

    assert target.read_text(encoding="utf-8") == "intacto\n"
    assert list(outside.iterdir()) == [target]


def test_journal_refuses_a_fifo_in_place_of_the_month_file(tmp_path: Path):
    import os
    import stat

    folder = tmp_path / "memory" / "journal"
    folder.mkdir(parents=True)
    fifo = folder / "2026-12.md"
    os.mkfifo(fifo)
    kwargs = {"day": date(2026, 12, 9), "number": 1, "status": "done", "title": "t", "prs": []}
    # Opened without waiting for a reader or a writer, and refused for what it is.
    with pytest.raises(BotError) as refused:
        memory.append_journal(tmp_path, **kwargs)
    assert refused.value.code == "bot_memory_unsafe_path"
    assert stat.S_ISFIFO(os.lstat(fifo).st_mode)


def test_clean_work_text_is_one_short_line_without_brackets_quotes_or_code():
    assert memory.clean_work_text('  um [dois] `três` "quatro"\n\tcinco  ') == "um dois três quatro cinco"
    assert memory.clean_work_text("a" * 200) == "a" * 120
    assert memory.clean_work_text("[]`\"") == ""


def test_undo_does_not_reuse_a_fixed_temp_name(conn, tmp_path: Path):
    import os

    home = tmp_path / "bot-home"
    home.mkdir()
    (home / "MEMORY.md").write_text("# M\n- 2026-12-09 novo\n", encoding="utf-8")
    entry = memory.record_history(
        conn,
        bot_id="bot_1",
        session_id=None,
        author={"kind": "owner"},
        change=memory.Change(added=["- 2026-12-09 novo"], removed=[]),
        files=["MEMORY.md"],
        clock=clock_at(),
    )
    squatter = home / f".MEMORY.md.{os.getpid()}.tmp"
    squatter.write_text("de outro escritor", encoding="utf-8")
    memory.undo(conn, home, "bot_1", entry, clock_at())
    assert squatter.read_text(encoding="utf-8") == "de outro escritor"
    assert (home / "MEMORY.md").read_text(encoding="utf-8") == "# M\n"
    assert sorted(path.name for path in home.iterdir()) == sorted([squatter.name, "MEMORY.md"])


def test_undo_of_another_bots_entry_is_not_found(conn, tmp_path: Path):
    (tmp_path / "MEMORY.md").write_text("# M\n- 2026-12-09 novo\n", encoding="utf-8")
    entry = memory.record_history(
        conn,
        bot_id="bot_2",
        session_id=None,
        author={"kind": "owner"},
        change=memory.Change(added=["- 2026-12-09 novo"], removed=[]),
        files=["MEMORY.md"],
        clock=clock_at(),
    )
    with pytest.raises(BotError) as other:
        memory.undo(conn, tmp_path, "bot_1", entry, clock_at())
    assert other.value.code == "bot_memory_history_not_found"
    assert "novo" in (tmp_path / "MEMORY.md").read_text(encoding="utf-8")
    assert memory.list_history(conn, "bot_2")[0]["undone_at"] is None


def make_topics(home: Path) -> Path:
    topics = home / "memory"
    topics.mkdir(parents=True, exist_ok=True)
    return topics


def test_topic_changes(tmp_path: Path):
    topics = make_topics(tmp_path)
    (topics / "journal").mkdir()
    (topics / "journal" / "2026-12.md").write_text("x", encoding="utf-8")
    (topics / "x.md").write_text("conteúdo", encoding="utf-8")
    (topics / "notas.txt").write_text("não é md", encoding="utf-8")
    text, known = memory.topic_changes(tmp_path, {})
    assert text == "Novo: memory/x.md, leia se for relevante"
    assert known == {"x.md": "conteúdo"}

    assert memory.topic_changes(tmp_path, known) == (None, known)

    (topics / "x.md").unlink()
    text, known2 = memory.topic_changes(tmp_path, known)
    assert text == "Apagado: memory/x.md"
    assert known2 == {}


def test_topic_changes_diff_lines(tmp_path: Path):
    topics = make_topics(tmp_path)
    (topics / "x.md").write_text("um\ndois\n\ntrês\n", encoding="utf-8")
    _, known = memory.topic_changes(tmp_path, {})
    (topics / "x.md").write_text("um\nTRÊS\nquatro\n", encoding="utf-8")
    text, known2 = memory.topic_changes(tmp_path, known)
    assert text == (
        "Alterado: memory/x.md\n"
        "Adicionadas:\n<<<\nTRÊS\nquatro\n>>>\n"
        "Removidas:\n<<<\ndois\ntrês\n>>>"
    )
    assert known2 == {"x.md": "um\nTRÊS\nquatro\n"}

    # only lines added: no Removidas section
    (topics / "x.md").write_text("um\nTRÊS\nquatro\ncinco\n", encoding="utf-8")
    text, _ = memory.topic_changes(tmp_path, known2)
    assert text == "Alterado: memory/x.md\nAdicionadas:\n<<<\ncinco\n>>>"


def test_topic_changes_diff_too_long_or_empty_goes_by_name(tmp_path: Path):
    topics = make_topics(tmp_path)
    (topics / "x.md").write_text("a\n", encoding="utf-8")
    _, known = memory.topic_changes(tmp_path, {})
    (topics / "x.md").write_text("\n".join(f"l{n}" for n in range(21)), encoding="utf-8")
    text, _ = memory.topic_changes(tmp_path, known)
    assert text == "Alterado: memory/x.md, leia se for relevante"
    (topics / "x.md").write_text("\n".join(f"l{n}" for n in range(19)), encoding="utf-8")
    text, known = memory.topic_changes(tmp_path, {"x.md": "a\n"})
    assert text.startswith("Alterado: memory/x.md\nAdicionadas:")
    # only blank lines or order changed: nothing to show, still told by name
    (topics / "x.md").write_text("\n\nl1\nl0\n", encoding="utf-8")
    text, _ = memory.topic_changes(tmp_path, {"x.md": "l0\nl1\n"})
    assert text == "Alterado: memory/x.md, leia se for relevante"


def test_topic_changes_big_file_by_name_only(tmp_path: Path):
    import hashlib

    topics = make_topics(tmp_path)
    big = "x" * 25_000
    (topics / "grande.md").write_text(big, encoding="utf-8")
    text, known = memory.topic_changes(tmp_path, {})
    assert text == "Novo: memory/grande.md, leia se for relevante"
    assert known == {"grande.md": "sha256:" + hashlib.sha256(big.encode()).hexdigest()}
    assert memory.topic_changes(tmp_path, known) == (None, known)

    (topics / "grande.md").write_text(big + "y", encoding="utf-8")
    text, known2 = memory.topic_changes(tmp_path, known)
    assert text == "Alterado: memory/grande.md, leia se for relevante"
    assert known2 != known

    # a file that shrinks under the limit is told by name too (the old text is unknown)
    (topics / "grande.md").write_text("pequeno", encoding="utf-8")
    text, known3 = memory.topic_changes(tmp_path, known2)
    assert text == "Alterado: memory/grande.md, leia se for relevante"
    assert known3 == {"grande.md": "pequeno"}


def test_topic_changes_without_memory_folder(tmp_path: Path):
    assert memory.topic_changes(tmp_path, {}) == (None, {})
    text, known = memory.topic_changes(tmp_path, {"velho.md": "abc"})
    assert text == "Apagado: memory/velho.md"
    assert known == {}


def test_topic_changes_limits(tmp_path: Path):
    topics = make_topics(tmp_path)
    for n in range(120):
        (topics / f"t{n:03d}.md").write_text("x", encoding="utf-8")
    text, known = memory.topic_changes(tmp_path, {})
    assert len(known) == memory.TOPICS_MAX_FILES == 100
    assert text is not None and len(text) <= memory.TOPICS_MAX_CHARS

    for old in list(topics.glob("t*.md")):
        old.unlink()
    for n in range(60):
        (topics / f"{'n' * 150}{n:03d}.md").write_text("y", encoding="utf-8")
    text, _ = memory.topic_changes(tmp_path, {})
    assert text is not None
    assert len(text) <= memory.TOPICS_MAX_CHARS
    assert text.splitlines()[-1].startswith("(")
    assert "mais mudaram; liste memory/ para ver" in text


def test_topic_changes_diff_blocks_stay_in_the_character_budget(tmp_path: Path):
    topics = make_topics(tmp_path)
    for n in range(5):
        (topics / f"t{n}.md").write_text("velho", encoding="utf-8")
    _, known = memory.topic_changes(tmp_path, {})
    for n in range(5):
        lines = [f"{n}-{k}-" + "z" * 120 for k in range(15)]
        (topics / f"t{n}.md").write_text("\n".join(lines), encoding="utf-8")
    text, _ = memory.topic_changes(tmp_path, known)
    assert text is not None and len(text) <= memory.TOPICS_MAX_CHARS
    assert "Alterado: memory/t4.md" in text or "mais mudaram" in text


def test_topic_changes_keeps_known_entries_it_could_not_check(tmp_path: Path):
    topics = make_topics(tmp_path)
    for n in range(120):
        (topics / f"t{n:03d}.md").write_text("x", encoding="utf-8")
    beyond = {"t119.md": "antigo"}  # past the 100th file: not looked at, not deleted
    text, known = memory.topic_changes(tmp_path, beyond)
    assert known["t119.md"] == "antigo"
    assert text is None or "Apagado" not in text

    locked = topics / "t000.md"
    locked.chmod(0)
    try:
        text, known = memory.topic_changes(tmp_path, {"t000.md": "x"})
    finally:
        locked.chmod(0o644)
    assert known["t000.md"] == "x"
    assert "t000.md" not in (text or "")


def test_topic_changes_skips_symlinks_and_odd_names(tmp_path: Path):
    topics = make_topics(tmp_path)
    outside = tmp_path / "fora.md"
    outside.write_text("segredo", encoding="utf-8")
    (topics / "link.md").symlink_to(outside)
    (topics / "linha\nnova.md").write_text("x", encoding="utf-8")
    text, known = memory.topic_changes(tmp_path, {})
    assert text is None and known == {}
