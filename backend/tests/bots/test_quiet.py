"""The marker a bot ends a turn with to say nothing (RB A.6): when a message is quiet, what is left
to show, and the secrets that a memory card must hide."""

import pytest

from claudio_maestro.bots import quiet


@pytest.mark.parametrize(
    "text",
    [
        "NO_REPLY",
        "ok\n**NO_REPLY**",
        "`NO_REPLY`.",
        "NO_REPLY!",
        "Feito. NO_REPLY",
        "  NO_REPLY  \n",
        "__NO_REPLY__",
    ],
)
def test_the_marker_as_the_last_word_is_quiet(text):
    assert quiet.is_quiet(text)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "NO_REPLY e depois",
        "XNO_REPLY",
        "NO_REPLYX",
        "Use `NO_REPLY` para ficar em silêncio",
        "NO_REPLY\nmais uma linha",
    ],
)
def test_anything_else_is_not_quiet(text):
    assert not quiet.is_quiet(text)


@pytest.mark.parametrize(
    "text, shown",
    [
        ("Feito.\nNO_REPLY", "Feito."),
        ("NO_REPLY", ""),
        ("**NO_REPLY**", ""),
        ("Nada a fazer. `NO_REPLY`.", "Nada a fazer."),
        ("sem marcador", "sem marcador"),
        ("NO_REPLY e depois", "NO_REPLY e depois"),
    ],
)
def test_the_visible_text_has_no_marker(text, shown):
    assert quiet.visible_text(text) == shown


def test_the_texts_of_the_screen():
    assert quiet.QUIET_MARKER == "NO_REPLY"
    assert quiet.NOTHING_TO_REPORT == "Nada a relatar"


@pytest.mark.parametrize(
    "secret",
    [
        "sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123456789",
        "sk-abcdefghijklmnopqrstuvwx",
        "ghp_abcdefghijklmnopqrstuvwxyz0123456789",
        "xoxb-EXAMPLE-ONLY",
        "AKIAIOSFODNN7EXAMPLE",
        "dGhpcyBpcyBhIGxvbmcgYmFzZTY0IHN0cmluZyEhISE=",
        "QWxhZGRpbjpvcGVuIHNlc2FtZVF1aWNrQnJvd25Gb3g",
    ],
)
def test_a_secret_is_hidden(secret):
    hidden = quiet.hide_secrets(f"- 2026-12-09 a chave é {secret} e pronto")
    assert secret not in hidden
    assert hidden == f"- 2026-12-09 a chave é {quiet.HIDDEN_VALUE} e pronto"


def test_a_plain_line_is_left_alone():
    line = "- 2026-12-09 Prefere respostas curtas, sem emoji, e usa o fuso de São Paulo."
    assert quiet.hide_secrets(line) == line
    assert quiet.HIDDEN_VALUE == "valor oculto"


@pytest.mark.parametrize(
    "line",
    [
        # A path, however long, is no secret.
        "- 2026-12-09 O projeto está em /home/vi/dev/vini7-vibing/.claude/worktrees/orca-base/backend/claudio_maestro/bots/service.py",
        "- 2026-12-09 Guarda em /var/lib/claudio-maestro/data/AbCdEfGhIjKlMnOpQrStUvWxYz0123456789/notas.md",
        # Nor is a git SHA (40 hex), a SHA-256 or a UUID.
        "- 2026-12-09 O commit 8982e6ee3b1f0c7d5a4b9e2f6a1c8d7e0b3f5a42 fechou a tarefa 7",
        "- 2026-12-09 Soma 9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08 do arquivo",
        "- 2026-12-09 Sessão f8ccdae9-78ce-49e8-ac95-6b5716940ab7 do chat",
        # A long identifier with no digits or no capitals is a name, not a key.
        "- 2026-12-09 A classe ConversationBuilderWithQuietReplies guarda as respostas",
        "- 2026-12-09 pneumonoultramicroscopicsilicovolcanoconiosis é uma palavra longa",
    ],
)
def test_a_path_a_sha_or_a_long_name_is_not_hidden(line):
    assert quiet.hide_secrets(line) == line


@pytest.mark.parametrize(
    "line, shown",
    [
        ("API_KEY=wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", f"API_KEY={quiet.HIDDEN_VALUE}"),
        ("senha: abc/def+ghi/jkl012mno", f"senha: {quiet.HIDDEN_VALUE}"),
        ("Authorization: Bearer abc.def-ghi_jkl012mno345", f"Authorization: Bearer {quiet.HIDDEN_VALUE}"),
    ],
)
def test_a_value_after_a_key_name_is_hidden_even_with_slashes(line, shown):
    assert quiet.hide_secrets(line) == shown
