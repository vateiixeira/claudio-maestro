from pathlib import Path

import pytest

from claudio_maestro.systemopen import (
    SystemOpenUnavailable,
    opener_command,
    terminal_command,
)


def test_system_opener_uses_the_platform_default():
    assert opener_command(Path("/p/a.txt"), platform="linux", which=lambda _: "/usr/bin/xdg-open") == [
        "/usr/bin/xdg-open", "/p/a.txt",
    ]
    assert terminal_command(Path("/p"), platform="darwin", which=lambda _: "/usr/bin/open") == [
        "/usr/bin/open", "-a", "Terminal", "/p",
    ]


def test_system_terminal_uses_ptyxis_and_a_validated_folder():
    command = terminal_command(Path("/p/project"), platform="linux", which=lambda _: "/usr/bin/ptyxis")
    assert command == [
        "/usr/bin/ptyxis", "--new-window", "--working-directory=/p/project",
    ]


def test_system_terminal_reports_when_none_is_available():
    with pytest.raises(SystemOpenUnavailable, match="Nenhum terminal"):
        terminal_command(Path("/p"), platform="linux", which=lambda _: None)
