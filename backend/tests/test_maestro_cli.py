"""The `maestro` command: talks to the runtime socket and prints the answer."""

import asyncio
import functools
import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
from collections.abc import AsyncIterator
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_runtime_server import SESSION_ID, FakeSessions
from test_sessions import make_project

from claudio_maestro import db
from claudio_maestro.maestro_cli import client
from claudio_maestro.maestro_cli.__main__ import main
from claudio_maestro.runtime_rpc import ENV_RUNTIME_SOCKET, ENV_SESSION_TOKEN, identity
from claudio_maestro.runtime_rpc.launcher import write_launcher
from claudio_maestro.runtime_rpc.server import RuntimeServer


@pytest.fixture
def tmp_dir() -> Path:
    # Short on purpose: a socket path holds ~108 bytes.
    path = Path(tempfile.mkdtemp(dir="/tmp", prefix="mcl"))
    yield path
    shutil.rmtree(path, ignore_errors=True)


@pytest.fixture
def db_path(tmp_dir: Path) -> Path:
    path = tmp_dir / "maestro.db"
    db.init_db(path)
    make_project(path, tmp_dir / "app")
    with closing(db.connect(path)) as conn:
        conn.execute(
            "INSERT INTO sessions (session_id, project_id, cwd, title, created_at, last_activity_at)"
            " VALUES (?, 1, '/tmp', 'old title', 0, 0)",
            (SESSION_ID,),
        )
    return path


@pytest.fixture
async def server(
    tmp_dir: Path, db_path: Path, monkeypatch
) -> AsyncIterator[RuntimeServer]:
    state = SimpleNamespace(sessions=FakeSessions({SESSION_ID: ("Fix the bug", 1)}))
    srv = RuntimeServer(tmp_dir / "runtime.sock", db_path, state)
    assert await srv.start() is True
    monkeypatch.setenv(ENV_RUNTIME_SOCKET, str(srv.socket_path))
    monkeypatch.delenv(ENV_SESSION_TOKEN, raising=False)
    yield srv
    await srv.stop()


async def run_cli(*argv: str) -> int:
    """The CLI is blocking; the server shares this event loop, so run it in a thread."""
    return await asyncio.to_thread(main, list(argv))


@pytest.mark.anyio
async def test_status_short_as_person(server: RuntimeServer, capsys):
    code = await run_cli("status")
    out = capsys.readouterr()
    assert code == 0
    assert out.err == ""
    lines = out.out.splitlines()
    assert lines[0].startswith(f"Maestro rodando (runtime {server.runtime_id}, versão ")
    assert lines[0].endswith(")")
    assert lines[1:] == ["Chamador: você"]


@pytest.mark.anyio
async def test_status_as_session(
    server: RuntimeServer, db_path: Path, capsys, monkeypatch
):
    monkeypatch.setenv(ENV_SESSION_TOKEN, identity.issue_token(db_path, SESSION_ID))
    code = await run_cli("status")
    out = capsys.readouterr().out.splitlines()
    assert code == 0
    assert out[1] == f'Chamador: sessão {SESSION_ID} "Fix the bug" do projeto app'


@pytest.mark.anyio
async def test_status_json_is_one_line_envelope(server: RuntimeServer, capsys):
    code = await run_cli("--json", "status")
    out = capsys.readouterr().out
    assert code == 0
    assert out.count("\n") == 1
    envelope = json.loads(out)
    assert envelope["ok"] is True
    assert envelope["result"]["runtimeId"] == server.runtime_id
    assert envelope["result"]["caller"] == {"kind": "person"}


@pytest.mark.anyio
async def test_flags_work_after_the_subcommand_too(server: RuntimeServer, capsys):
    code = await run_cli("status", "--json")
    assert code == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True


@pytest.mark.anyio
async def test_status_full_is_indented_result(server: RuntimeServer, capsys):
    code = await run_cli("status", "--full")
    out = capsys.readouterr().out
    assert code == 0
    assert out.count("\n") > 1
    result = json.loads(out)
    assert result["runtimeId"] == server.runtime_id
    assert result["caller"] == {"kind": "person"}
    assert '\n  "runtimeId"' in out


@pytest.mark.anyio
async def test_invalid_token_exit_1(server: RuntimeServer, capsys, monkeypatch):
    monkeypatch.setenv(ENV_SESSION_TOKEN, "nope")
    code = await run_cli("status")
    out = capsys.readouterr()
    assert code == 1
    assert out.out == ""
    assert out.err.startswith("Erro (invalid_token): ")


@pytest.mark.anyio
async def test_invalid_token_json_prints_error_envelope(
    server: RuntimeServer, capsys, monkeypatch
):
    monkeypatch.setenv(ENV_SESSION_TOKEN, "nope")
    code = await run_cli("--json", "status")
    out = capsys.readouterr()
    assert code == 1
    assert out.err == ""
    envelope = json.loads(out.out)
    assert envelope["ok"] is False
    assert envelope["error"]["code"] == "invalid_token"


def test_not_running_exit_3(tmp_dir: Path, capsys, monkeypatch):
    socket_path = tmp_dir / "missing.sock"
    monkeypatch.setenv(ENV_RUNTIME_SOCKET, str(socket_path))
    code = main(["status"])
    out = capsys.readouterr()
    assert code == 3
    assert out.out == ""
    assert out.err == f"O Maestro não está rodando (socket {socket_path}).\n"


def test_not_running_json(tmp_dir: Path, capsys, monkeypatch):
    monkeypatch.setenv(ENV_RUNTIME_SOCKET, str(tmp_dir / "missing.sock"))
    code = main(["--json", "status"])
    out = capsys.readouterr()
    assert code == 3
    assert out.err == ""
    envelope = json.loads(out.out)
    assert envelope["ok"] is False
    assert envelope["error"]["code"] == "runtime_not_running"
    assert envelope["error"]["message"].startswith("O Maestro não está rodando")


def test_stale_socket_file_is_not_running(tmp_dir: Path, capsys, monkeypatch):
    import socket as socket_module

    path = tmp_dir / "stale.sock"
    with socket_module.socket(socket_module.AF_UNIX) as bound:
        bound.bind(str(path))  # nobody listens: connect is refused
    monkeypatch.setenv(ENV_RUNTIME_SOCKET, str(path))
    assert main(["status"]) == 3
    capsys.readouterr()


def test_unknown_command_exit_2_in_portuguese(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["nope"])
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "uso: maestro" in err
    assert "maestro: erro: comando desconhecido: nope" in err
    assert "usage" not in err and "invalid choice" not in err


def test_missing_command_exit_2_in_portuguese(capsys):
    with pytest.raises(SystemExit) as exc:
        main([])
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "maestro: erro: falta o comando" in err
    assert "required" not in err


def test_extra_argument_exit_2_in_portuguese(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["status", "extra"])
    assert exc.value.code == 2
    assert "argumentos não reconhecidos: extra" in capsys.readouterr().err


def test_help_is_in_portuguese(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert out.startswith("uso: maestro")
    assert "mostra esta ajuda e sai" in out
    assert "options:" not in out and "show this help" not in out


def test_default_socket_path_uses_env_override(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(ENV_RUNTIME_SOCKET, str(tmp_path / "x.sock"))
    assert client.default_socket_path() == tmp_path / "x.sock"


def test_default_socket_path_follows_data_dir(tmp_path: Path, monkeypatch):
    monkeypatch.delenv(ENV_RUNTIME_SOCKET, raising=False)
    monkeypatch.setenv("MAESTRO_DATA_DIR", str(tmp_path))
    assert client.default_socket_path() == tmp_path.resolve() / "runtime.sock"


def test_default_socket_path_without_overrides(tmp_path: Path, monkeypatch):
    monkeypatch.delenv(ENV_RUNTIME_SOCKET, raising=False)
    monkeypatch.delenv("MAESTRO_DATA_DIR", raising=False)
    monkeypatch.setenv("MAESTRO_HOME", str(tmp_path))
    assert (
        client.default_socket_path()
        == tmp_path.resolve() / ".local" / "share" / "claudio-maestro" / "runtime.sock"
    )


@pytest.mark.anyio
async def test_client_call_returns_envelope(server: RuntimeServer):
    envelope = await asyncio.to_thread(
        client.call, "status", {}, socket_path=server.socket_path, token=None
    )
    assert envelope["ok"] is True
    assert envelope["_meta"] == {"runtimeId": server.runtime_id}


def test_client_call_raises_when_not_running(tmp_dir: Path):
    with pytest.raises(client.RuntimeNotRunning):
        client.call("status", {}, socket_path=tmp_dir / "missing.sock", token=None)


@pytest.mark.anyio
async def test_launcher_runs_cli(server: RuntimeServer, tmp_dir: Path):
    launcher = write_launcher(tmp_dir / "bin")
    env = {"PATH": "/usr/bin:/bin", ENV_RUNTIME_SOCKET: str(server.socket_path)}

    def run() -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(launcher), "status", "--json"],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            cwd=tmp_dir,
        )

    proc = await asyncio.to_thread(run)
    assert proc.returncode == 0, proc.stderr
    envelope = json.loads(proc.stdout)
    assert envelope["ok"] is True
    assert envelope["result"]["runtimeId"] == server.runtime_id
    assert os.access(launcher, os.X_OK)


class FakeServer:
    """A minimal Unix socket server: reads one request line, then runs `behavior(conn)`."""

    def __init__(self, path: Path, behavior) -> None:
        self.path = path
        self._behavior = behavior
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock.bind(str(path))
        self._sock.listen(1)
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        try:
            conn, _ = self._sock.accept()
        except OSError:
            return
        with conn:
            data = b""
            while not data.endswith(b"\n"):
                chunk = conn.recv(65536)
                if not chunk:
                    return
                data += chunk
            self._behavior(conn)

    def close(self) -> None:
        self._sock.close()
        self._thread.join(timeout=5)


@pytest.fixture
def fake_server(tmp_dir: Path):
    servers: list[FakeServer] = []

    def make(behavior) -> Path:
        server = FakeServer(tmp_dir / f"fake{len(servers)}.sock", behavior)
        servers.append(server)
        return server.path

    yield make
    for server in servers:
        server.close()


ANSWER = {
    "id": "x",
    "ok": True,
    "result": {"runtimeId": "r"},
    "_meta": {"runtimeId": "r"},
}


def test_client_reads_answer_without_newline_before_close(fake_server):
    path = fake_server(lambda conn: conn.sendall(json.dumps(ANSWER).encode()))
    assert client.call("status", {}, socket_path=path, token=None, timeout=5) == ANSWER


def test_client_times_out_on_silent_server(fake_server, monkeypatch, capsys):
    release = threading.Event()
    path = fake_server(lambda conn: release.wait(5))
    try:
        with pytest.raises(client.RuntimeCallError) as exc:
            client.call("status", {}, socket_path=path, token=None, timeout=0.2)
        assert exc.value.code == "timeout"
    finally:
        release.set()


def test_cli_silent_server_exit_1(fake_server, monkeypatch, capsys):
    release = threading.Event()
    path = fake_server(lambda conn: release.wait(5))
    monkeypatch.setenv(ENV_RUNTIME_SOCKET, str(path))
    monkeypatch.setattr(client, "call", functools.partial(client.call, timeout=0.2))
    try:
        assert main(["status"]) == 1
    finally:
        release.set()
    out = capsys.readouterr()
    assert out.out == ""
    assert out.err.startswith("Erro (timeout): ")


def test_client_rejects_answer_over_the_limit(fake_server, monkeypatch):
    monkeypatch.setattr(client, "MAX_ANSWER_BYTES", 1024)
    sent = []

    def flood(conn):
        try:
            for _ in range(
                10_000
            ):  # no newline: the client must give up long before this ends
                conn.sendall(b"x" * 65536)
                sent.append(1)
        except OSError:
            pass

    path = fake_server(flood)
    with pytest.raises(client.RuntimeCallError) as exc:
        client.call("status", {}, socket_path=path, token=None, timeout=5)
    assert exc.value.code == "bad_response"
    assert len(sent) < 100


def test_cli_oversized_answer_exit_1(fake_server, monkeypatch, capsys):
    monkeypatch.setattr(client, "MAX_ANSWER_BYTES", 1024)
    path = fake_server(lambda conn: conn.sendall(b"x" * 100_000 + b"\n"))
    monkeypatch.setenv(ENV_RUNTIME_SOCKET, str(path))
    assert main(["status"]) == 1
    assert capsys.readouterr().err.startswith("Erro (bad_response): ")


def test_cli_oversized_single_chunk_with_newline_exit_1(
    fake_server, monkeypatch, capsys
):
    monkeypatch.setattr(client, "MAX_ANSWER_BYTES", 10)
    path = fake_server(lambda conn: conn.sendall(b"x" * 50 + b"\n"))
    monkeypatch.setenv(ENV_RUNTIME_SOCKET, str(path))
    assert main(["status"]) == 1
    assert capsys.readouterr().err.startswith("Erro (bad_response): ")
