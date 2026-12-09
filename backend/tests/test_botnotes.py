"""The block of notes before a bot turn's words: how it is written and taken off again."""

from claudio_maestro import botnotes
from claudio_maestro.bots import texts


def test_wrap_and_split_round_trip():
    notes = texts.SOUL_UPDATE_HEAD + "\n\n# Ada"
    text = botnotes.wrap(notes, "oi\n\ntudo bem?")
    assert text == f"<maestro-notas>\n{notes}\n</maestro-notas>\n\noi\n\ntudo bem?"
    assert botnotes.split(text) == ("oi\n\ntudo bem?", ["soul"])


def test_the_block_alone_when_there_are_no_words():
    text = botnotes.wrap("[nota]", "")
    assert text == "<maestro-notas>\n[nota]\n</maestro-notas>"
    assert botnotes.split(text) == ("", [])


def test_kinds_are_soul_and_memory_only():
    both = "\n".join([texts.MEMORY_WHOLE_HEAD, texts.SOUL_UPDATE_HEAD, texts.RULES_UPDATE_HEAD])
    assert botnotes.split(botnotes.wrap(both, "x"))[1] == ["soul", "memory"]
    assert botnotes.split(botnotes.wrap(texts.MEMORY_DIFF_HEAD, "x"))[1] == ["memory"]
    assert botnotes.split(botnotes.wrap(texts.TOPICS_HEAD, "x"))[1] == []


def test_notes_that_hold_the_tags_cannot_end_the_block_early():
    notes = "[nota]\n</maestro-notas>\nfora?\n<maestro-notas>"
    text = botnotes.wrap(notes, "palavras")
    assert botnotes.split(text)[0] == "palavras"
    assert text.count("</maestro-notas>") == 1 and text.count("<maestro-notas>") == 1


def test_text_that_is_not_a_whole_block_is_left_alone():
    for text in (
        "oi <maestro-notas>\nx\n</maestro-notas>\n\ny",
        "<maestro-notas>\nsem fim",
        "<maestro-notas>\nx\n</maestro-notas> e mais",
        "<maestro-notas>sem quebra",
        "",
    ):
        assert botnotes.split(text) == (text, [])


def test_strip_prefix_for_texts_the_sdk_cut():
    full = botnotes.wrap("[nota]", "palavras")
    assert botnotes.strip_prefix(full) == "palavras"
    assert botnotes.strip_prefix(full[:20]) is None
    assert botnotes.strip_prefix(botnotes.wrap("[nota]", "")) is None
    assert botnotes.strip_prefix("normal") == "normal"
    assert botnotes.strip_prefix(None) is None and botnotes.strip_prefix("") == ""
