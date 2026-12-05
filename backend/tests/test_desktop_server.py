import os
import socket
import sys
from pathlib import Path

import pytest

from claudio_maestro.agent.agentd_client import agentd_command
from claudio_maestro.authsettings import auth_helper_command
from claudio_maestro.desktop_server import bind_local_socket, take_desktop_token
from claudio_maestro.instance import InstanceLock, InstanceLockedError
from claudio_maestro.terminal import terminal_helper_command


def test_take_desktop_token_removes_it_from_the_environment(monkeypatch):
    monkeypatch.setenv("MAESTRO_DESKTOP_TOKEN", "a" * 64)
    assert take_desktop_token() == "a" * 64
    assert "MAESTRO_DESKTOP_TOKEN" not in os.environ


@pytest.mark.parametrize("value", [None, "", "short", "x" * 63])
def test_take_desktop_token_fails_closed(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("MAESTRO_DESKTOP_TOKEN", raising=False)
    else:
        monkeypatch.setenv("MAESTRO_DESKTOP_TOKEN", value)
    with pytest.raises(ValueError, match="token"):
        take_desktop_token()
    assert "MAESTRO_DESKTOP_TOKEN" not in os.environ


def test_bind_local_socket_uses_loopback_and_a_dynamic_port():
    sock = bind_local_socket()
    try:
        host, port = sock.getsockname()
        assert host == "127.0.0.1"
        assert port > 0
        assert sock.type == socket.SOCK_STREAM
    finally:
        sock.close()


def test_bind_local_socket_can_reuse_the_previous_port():
    first = bind_local_socket()
    port = first.getsockname()[1]
    first.close()
    second = bind_local_socket(port)
    try:
        assert second.getsockname()[1] == port
    finally:
        second.close()


def test_agentd_command_is_a_subcommand_when_frozen(monkeypatch, tmp_path):
    monkeypatch.setattr("claudio_maestro.agent.agentd_client.is_frozen", lambda: True)
    command = agentd_command(tmp_path, idle_exit=10, orphan_timeout=20)
    assert command == [
        sys.executable, "agentd", "--data-dir", str(tmp_path),
        "--idle-exit", "10", "--orphan-timeout", "20",
    ]


def test_agentd_command_keeps_python_module_in_the_web_mode(monkeypatch, tmp_path):
    monkeypatch.setattr("claudio_maestro.agent.agentd_client.is_frozen", lambda: False)
    assert agentd_command(tmp_path, idle_exit=10, orphan_timeout=20)[:3] == [
        sys.executable, "-m", "claudio_maestro.agentd",
    ]


def test_terminal_helper_is_a_subcommand_when_frozen(monkeypatch):
    monkeypatch.setattr("claudio_maestro.terminal.is_frozen", lambda: True)
    assert terminal_helper_command(["/bin/zsh", "-i"]) == [
        sys.executable, "terminal-helper", "/bin/zsh", "-i",
    ]


def test_terminal_helper_keeps_isolated_python_in_the_web_mode(monkeypatch):
    monkeypatch.setattr("claudio_maestro.terminal.is_frozen", lambda: False)
    command = terminal_helper_command(["/bin/bash", "-i"])
    assert command[:4] == [sys.executable, "-I", "-S", "-c"]
    assert command[-2:] == ["/bin/bash", "-i"]


def test_auth_helper_is_a_subcommand_when_frozen(monkeypatch, tmp_path):
    monkeypatch.setattr("claudio_maestro.authsettings.is_frozen", lambda: True)
    assert auth_helper_command(tmp_path) == [sys.executable, "auth-key-helper", str(tmp_path)]


def test_instance_lock_excludes_another_backend(tmp_path: Path):
    first = InstanceLock(tmp_path).acquire()
    second = InstanceLock(tmp_path)
    with pytest.raises(InstanceLockedError, match="outra instância"):
        second.acquire()
    first.release()
    second.acquire()
    second.release()


def test_instance_locks_are_independent_per_data_dir(tmp_path: Path):
    with InstanceLock(tmp_path / "one").acquire():
        with InstanceLock(tmp_path / "two").acquire():
            pass
