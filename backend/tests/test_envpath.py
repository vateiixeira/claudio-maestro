"""The venv of the Maestro: kept out of the environment of every process the app starts."""

import os
import sys
from pathlib import Path

import pytest

from claudio_maestro import envpath
from claudio_maestro.agent.fake import FakeAgentFactory
from claudio_maestro.app import create_app
from claudio_maestro.config import Settings


def test_release_removes_virtual_env_and_remembers_it(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("VIRTUAL_ENV", "/x/venv")
    monkeypatch.setattr(envpath, "_released_venv", None)
    envpath.release_maestro_venv()
    assert "VIRTUAL_ENV" not in os.environ
    assert envpath.maestro_venv() == "/x/venv"


def test_release_without_virtual_env_keeps_what_was_remembered(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.setattr(envpath, "_released_venv", "/x/venv")
    envpath.release_maestro_venv()
    assert envpath.maestro_venv() == "/x/venv"


def test_maestro_venv_prefers_the_environment(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("VIRTUAL_ENV", "/now/venv")
    monkeypatch.setattr(envpath, "_released_venv", "/before/venv")
    assert envpath.maestro_venv() == "/now/venv"


def test_maestro_venv_falls_back_to_sys_prefix_inside_a_venv(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.setattr(envpath, "_released_venv", None)
    monkeypatch.setattr(sys, "prefix", "/p/venv")
    monkeypatch.setattr(sys, "base_prefix", "/usr")
    assert envpath.maestro_venv() == "/p/venv"
    monkeypatch.setattr(sys, "prefix", "/usr")
    assert envpath.maestro_venv() is None


def test_app_lifespan_takes_virtual_env_out_of_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("VIRTUAL_ENV", "/x/venv")
    monkeypatch.setattr(envpath, "_released_venv", None)
    monkeypatch.setenv("PATH", f"/x/venv/bin:{os.environ['PATH']}")
    app = create_app(
        settings=Settings(home_dir=tmp_path / "h", data_dir=tmp_path / "d"),
        agent_factory=FakeAgentFactory(),
    )
    with TestClient(app):
        # What `build_cli_spawn`, Codex and Kimi copy into the sessions.
        assert "VIRTUAL_ENV" not in os.environ
        # The venv is still known, for the PATH of the sessions and of the terminals.
        assert envpath.maestro_venv() == "/x/venv"
        cleaned = envpath.without_venv_bin(os.environ["PATH"], envpath.maestro_venv())
        assert "/x/venv/bin" not in cleaned.split(os.pathsep)


def test_work_env_drops_what_belongs_to_the_maestro(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    venv = tmp_path / "venv"
    monkeypatch.setenv("VIRTUAL_ENV", str(venv))
    monkeypatch.setenv("PATH", f"{venv}/bin:/usr/bin")
    for name in ("MAESTRO_X", "CLAUDE_Y", "INVOCATION_ID", "JOURNAL_STREAM"):
        monkeypatch.setenv(name, "v")
    monkeypatch.setenv("KEEP", "1")
    env = envpath.work_env(extra={"MAESTRO_OSC_NONCE": "n", "TERM": "xterm"})
    assert env["PATH"] == "/usr/bin"
    assert env["KEEP"] == "1" and env["TERM"] == "xterm" and env["MAESTRO_OSC_NONCE"] == "n"
    for name in ("VIRTUAL_ENV", "MAESTRO_X", "CLAUDE_Y", "INVOCATION_ID", "JOURNAL_STREAM"):
        assert name not in env


def test_work_env_overrides_cannot_bring_the_venv_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    venv = tmp_path / "venv"
    monkeypatch.setenv("VIRTUAL_ENV", str(venv))
    env = envpath.work_env(overrides={"VIRTUAL_ENV": str(venv), "PATH": f"{venv}/bin:/bin"})
    assert "VIRTUAL_ENV" not in env
    assert env["PATH"] == "/bin"
