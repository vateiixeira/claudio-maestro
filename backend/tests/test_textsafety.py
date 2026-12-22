"""Text shown on screen: no invisible characters, no tokens."""

import pytest

from claudio_maestro import gitops
from claudio_maestro.textsafety import (
    is_control,
    one_line,
    redact_tokens,
    safe_display,
    strip_invisible,
)


def test_strip_invisible_removes_ansi_sequences():
    assert strip_invisible("\x1b[31merro\x1b[0m e \x1b]0;título\x07fim") == "erro e fim"


def test_strip_invisible_removes_control_and_bidi_characters():
    assert strip_invisible("a\u202eb\u2066c\u200fd\x07e\x7ff\x85g\u061ch") == "abcdefgh"


def test_strip_invisible_keeps_tabs_newlines_and_accents():
    assert strip_invisible("um\tdois\nTrês ação") == "um\tdois\nTrês ação"


def test_strip_invisible_keeps_the_last_drawing_of_a_progress_line():
    assert strip_invisible("10%\r50%\r100%\nfim") == "100%\nfim"
    assert strip_invisible("a\r\nb") == "a\nb"
    assert strip_invisible("pronto\r\n") == "pronto\n"


@pytest.mark.parametrize("token", [
    "ghp_" + "a1" * 18,
    "gho_" + "B2" * 18,
    "github_pat_" + "11ABC_" * 6,
    "sk-ant-api03-" + "x_Y-" * 8,
    "xoxb-1234-5678-abcdefghij",
])
def test_redact_tokens_hides_known_tokens(token):
    assert redact_tokens(f"falhou com {token} no fim") == "falhou com [token removido] no fim"


def test_redact_tokens_keeps_the_bearer_word():
    assert (redact_tokens("Authorization: Bearer abc.def-ghi_jkl012345")
            == "Authorization: Bearer [token removido]")


def test_redact_tokens_leaves_ordinary_words():
    text = "sk-learn, task-runner, xox e ghp_curto; Bearer curto"
    assert redact_tokens(text) == text


@pytest.mark.parametrize("text", [
    "To github.com:x/y.git\n * [new branch] fix/risk-assessment-for-new-module -> fix/risk-assessment-for-new-module",
    "Switched to branch task-runner-refactor-cleanup",
    "feat/desk-ghp_style-migration-of-the-old-module e mask-xoxb-renderer-component",
    "PreBearer abcdefghijklmnopqrstuvwxyz",
])
def test_redact_tokens_leaves_branch_names_with_token_like_pieces(text):
    assert redact_tokens(text) == text


def test_redact_tokens_finds_a_token_after_punctuation():
    token = "ghp_" + "a1" * 18
    assert redact_tokens(f"token={token}, ({token})") == "token=[token removido], ([token removido])"


def test_safe_display_does_both():
    assert safe_display("\x1b[32mok\x1b[0m ghp_" + "a" * 36) == "ok [token removido]"


def test_git_output_shown_on_screen_is_clean():
    text = "remote: \x1b[32mok\x1b[0m ghp_" + "a" * 36 + "\nTo https://user:senha@github.com/x/y\n"
    out = gitops.clean_output(text)
    assert "ghp_" not in out and "\x1b" not in out and "senha" not in out
    assert out.startswith("remote: ok [token removido]")


def test_the_emoji_joiner_is_no_control_character():
    text = "Loja \U0001F468\u200d\U0001F4BB"
    assert not is_control("\u200d")
    assert one_line(text) == text
    # Next to a line break, the break goes and the composed emoji stays whole.
    assert one_line(f"{text}\nnova") == f"{text} nova"


@pytest.mark.parametrize(
    "char", ["\n", "\r", "\t", "\x00", "\x1b", "\x85", "\u2028", "\u2029", "\u202e", "\u200e", "\u2066"]
)
def test_controls_line_breaks_and_bidi_marks_stay_blocked(char):
    assert is_control(char)
    assert char not in one_line(f"a{char}b")
