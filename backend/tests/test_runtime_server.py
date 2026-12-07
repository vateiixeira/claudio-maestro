"""The runtime socket: envelope, caller identity and the checks before it listens."""

import asyncio
import json
import os
import shutil
import socket
import stat
import tempfile
import threading
from collections.abc import AsyncIterator
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from test_sessions import make_project

from claudio_maestro import db
from claudio_maestro.agent.fake import FakeAgentFactory
from claudio_maestro.app import create_app
from claudio_maestro.config import Settings
from claudio_maestro.runtime_rpc import identity, methods
from claudio_maestro.runtime_rpc.protocol import MAX_LINE_BYTES
from claudio_maestro.runtime_rpc.server import RuntimeServer
from claudio_maestro.sessions import SessionNotFoundError

SESSION_ID = "11111111-1111-4111-8111-111111111111"


@pytest.fixture
def tmp_dir() -> "Path":
    # Short on purpose: a socket path holds ~108 bytes.
    path = Path(tempfile.mkdtemp(dir="/tmp", prefix="mrt"))
    yield path
    shutil.rmtree(path, ignore_errors=True)


class FakeSessions:
    def __init__(self, titles: dict[str, tuple[str, int]], loaded: set[str] | None = None):
        self.titles = titles
        self.loaded = loaded or set()
        self.read_threads: list[int] = []

    def _record(self, session_id: str):
        title, project_id = self.titles[session_id]
        return SimpleNamespace(session_id=session_id, title=title, project_id=project_id)

    def loaded_record(self, session_id: str):
        """In memory: the real one touches no file, and must run in the event loop."""
        return self._record(session_id) if session_id in self.loaded else None

    def read_record(self, session_id: str):
        self.read_threads.append(threading.get_ident())
        if session_id not in self.titles:
            raise SessionNotFoundError("Sessão não encontrada.")
        return self._record(session_id)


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
async def server(tmp_dir: Path, db_path: Path) -> AsyncIterator[RuntimeServer]:
    state = SimpleNamespace(sessions=FakeSessions({SESSION_ID: ("Fix the bug", 1)}))
    srv = RuntimeServer(tmp_dir / "runtime.sock", db_path, state)
    assert await srv.start() is True
    yield srv
    await srv.stop()


async def call(srv: RuntimeServer, *requests: object, raw: bytes | None = None) -> list[dict]:
    """One connection: send the requests (one JSON line each) and read one answer each."""
    reader, writer = await asyncio.open_unix_connection(str(srv.socket_path))
    try:
        if raw is not None:
            writer.write(raw)
            expected = 1
        else:
            for request in requests:
                writer.write(
                    (request if isinstance(request, str) else json.dumps(request)).encode() + b"\n"
                )
            expected = len(requests)
        await writer.drain()
        return [json.loads(await asyncio.wait_for(reader.readline(), 5)) for _ in range(expected)]
    finally:
        writer.close()


@pytest.mark.anyio
async def test_status_as_person(server: RuntimeServer):
    [answer] = await call(server, {"id": "1", "method": "status"})
    assert answer["id"] == "1"
    assert answer["ok"] is True
    assert answer["_meta"] == {"runtimeId": server.runtime_id}
    assert answer["result"]["caller"] == {"kind": "person"}
    assert answer["result"]["runtimeId"] == server.runtime_id
    assert answer["result"]["version"]


@pytest.mark.anyio
async def test_status_as_session(server: RuntimeServer, db_path: Path):
    token = identity.issue_token(db_path, SESSION_ID)
    [answer] = await call(server, {"id": "2", "method": "status", "params": {}, "token": token})
    assert answer["ok"] is True
    assert answer["result"]["caller"] == {
        "kind": "session",
        "sessionId": SESSION_ID,
        "title": "Fix the bug",
        "projectId": 1,
        "projectName": "app",
    }


@pytest.mark.anyio
async def test_status_reads_the_database_in_a_thread_only_when_not_in_memory(
    server: RuntimeServer, db_path: Path
):
    sessions = server.app_state.sessions
    token = identity.issue_token(db_path, SESSION_ID)
    await call(server, {"id": "1", "method": "status", "token": token})
    assert sessions.read_threads and threading.get_ident() not in sessions.read_threads
    sessions.read_threads.clear()
    sessions.loaded.add(SESSION_ID)  # now in memory: no file is read
    [answer] = await call(server, {"id": "2", "method": "status", "token": token})
    assert answer["result"]["caller"]["title"] == "Fix the bug"
    assert sessions.read_threads == []


@pytest.mark.anyio
async def test_invalid_token_never_falls_back_to_person(server: RuntimeServer):
    [answer] = await call(server, {"id": "3", "method": "status", "token": "nope"})
    assert answer["ok"] is False
    assert answer["error"]["code"] == "invalid_token"
    assert answer["id"] == "3"
    assert answer["_meta"] == {"runtimeId": server.runtime_id}


@pytest.mark.anyio
async def test_unknown_method(server: RuntimeServer):
    [answer] = await call(server, {"id": "4", "method": "nope"})
    assert answer["ok"] is False
    assert answer["error"]["code"] == "unknown_method"


@pytest.mark.anyio
async def test_malformed_and_oversized(server: RuntimeServer):
    [not_json] = await call(server, "not json")
    assert not_json["error"]["code"] == "bad_request"
    assert not_json["id"] is None
    [no_method] = await call(server, {})
    assert no_method["error"]["code"] == "bad_request"
    [bad_params] = await call(server, {"id": "5", "method": "status", "params": []})
    assert bad_params["error"]["code"] == "bad_request"
    assert bad_params["id"] == "5"
    [bad_token] = await call(server, {"id": "6", "method": "status", "token": 7})
    assert bad_token["error"]["code"] == "bad_request"
    [too_large] = await call(server, raw=b"x" * (MAX_LINE_BYTES + 10) + b"\n")
    assert too_large["error"]["code"] == "request_too_large"
    # The next connection still works.
    [ok] = await call(server, {"id": "7", "method": "status"})
    assert ok["ok"] is True


@pytest.mark.anyio
async def test_deeply_nested_json_is_bad_request(server: RuntimeServer):
    answers = await call(server, "[" * 200_000, {"id": "1", "method": "status"})
    assert answers[0]["error"]["code"] == "bad_request"
    assert answers[1]["ok"] is True


@pytest.mark.anyio
async def test_oversized_line_with_newline_closes_without_waiting(server: RuntimeServer):
    # The whole line and its newline are in the buffer: the connection ends right after the answer.
    reader = asyncio.StreamReader()
    reader.feed_data(b"x" * (MAX_LINE_BYTES + 10) + b"\n")  # no EOF: waiting would hang
    sent: list[bytes] = []

    class Writer:
        def write(self, data: bytes) -> None:
            sent.append(data)

        async def drain(self) -> None:
            pass

    await asyncio.wait_for(server._serve(reader, Writer()), 2)
    assert json.loads(sent[0])["error"]["code"] == "request_too_large"


@pytest.mark.anyio
async def test_bad_request_keeps_the_connection(server: RuntimeServer):
    answers = await call(server, "not json", {"id": "8", "method": "status"})
    assert [a["ok"] for a in answers] == [False, True]


@pytest.mark.anyio
async def test_several_requests_one_connection(server: RuntimeServer):
    answers = await call(
        server,
        {"id": "a", "method": "status"},
        {"id": "b", "method": "nope"},
        {"id": "c", "method": "status"},
    )
    assert [a["id"] for a in answers] == ["a", "b", "c"]
    assert [a["ok"] for a in answers] == [True, False, True]


@pytest.mark.anyio
async def test_method_exception_is_internal_error(server: RuntimeServer, monkeypatch):
    async def boom(context, params):
        raise RuntimeError("secret detail")

    monkeypatch.setitem(methods.METHODS, "status", boom)
    [answer] = await call(server, {"id": "9", "method": "status"})
    assert answer["error"]["code"] == "internal_error"
    assert "secret detail" not in answer["error"]["message"]


@pytest.mark.anyio
async def test_socket_mode_600(server: RuntimeServer):
    mode = stat.S_IMODE(os.stat(server.socket_path).st_mode)
    assert mode == 0o600


@pytest.mark.anyio
async def test_other_uid_refused(server: RuntimeServer, monkeypatch):
    monkeypatch.setattr("claudio_maestro.agentd.peer.peer_uid", lambda sock: os.getuid() + 1)
    reader, writer = await asyncio.open_unix_connection(str(server.socket_path))
    writer.write(b'{"id":"1","method":"status"}\n')
    await writer.drain()
    try:
        data = await asyncio.wait_for(reader.read(), 5)
    except ConnectionResetError:
        data = b""  # closed with the request unread
    assert data == b""
    writer.close()


@pytest.mark.anyio
async def test_stale_socket_replaced(tmp_dir: Path, db_path: Path):
    path = tmp_dir / "runtime.sock"
    stale = socket.socket(socket.AF_UNIX)
    stale.bind(str(path))
    stale.close()  # the file stays, nobody listens
    assert path.exists()
    srv = RuntimeServer(path, db_path, SimpleNamespace())
    try:
        assert await srv.start() is True
        [answer] = await call(srv, {"id": "1", "method": "status"})
        assert answer["ok"] is True
    finally:
        await srv.stop()


@pytest.mark.anyio
async def test_live_socket_not_replaced(tmp_dir: Path, db_path: Path):
    path = tmp_dir / "runtime.sock"
    first = RuntimeServer(path, db_path, SimpleNamespace())
    second = RuntimeServer(path, db_path, SimpleNamespace())
    assert await first.start() is True
    try:
        assert await second.start() is False
        [answer] = await call(first, {"id": "1", "method": "status"})
        assert answer["ok"] is True
    finally:
        await second.stop()
        await first.stop()
    assert not path.exists()


@pytest.mark.anyio
async def test_regular_file_not_replaced(tmp_dir: Path, db_path: Path):
    path = tmp_dir / "runtime.sock"
    path.write_text("mine")
    srv = RuntimeServer(path, db_path, SimpleNamespace())
    assert await srv.start() is False
    await srv.stop()
    assert path.read_text() == "mine"


@pytest.mark.anyio
async def test_start_fails_softly_when_path_too_long(tmp_dir: Path, db_path: Path):
    srv = RuntimeServer(tmp_dir / ("x" * 200) / "runtime.sock", db_path, SimpleNamespace())
    assert await srv.start() is False
    await srv.stop()


@pytest.mark.anyio
async def test_stop_removes_socket(server: RuntimeServer):
    assert server.socket_path.exists()
    await server.stop()
    assert not server.socket_path.exists()


@pytest.mark.anyio
async def test_stop_closes_open_connections(server: RuntimeServer):
    reader, writer = await asyncio.open_unix_connection(str(server.socket_path))
    writer.write(b'{"id":"1","method":"status"}\n')
    assert json.loads(await reader.readline())["ok"] is True  # the server has accepted it
    await server.stop()
    assert await asyncio.wait_for(reader.read(), 5) == b""
    writer.close()


def test_app_lifespan_starts_socket(tmp_dir: Path):
    data_dir = tmp_dir / "d"
    home = tmp_dir / "h"
    app = create_app(
        settings=Settings(home_dir=home, data_dir=data_dir), agent_factory=FakeAgentFactory()
    )
    socket_path = data_dir / "runtime.sock"
    with TestClient(app):
        assert stat.S_ISSOCK(os.stat(socket_path).st_mode)
        with socket.socket(socket.AF_UNIX) as client:
            client.connect(str(socket_path))
            client.sendall(b'{"id":"1","method":"status"}\n')
            answer = json.loads(client.makefile().readline())
        assert answer["ok"] is True
        assert answer["result"]["caller"] == {"kind": "person"}
        assert (data_dir / "bin" / "maestro").exists()
    assert not socket_path.exists()


def test_second_backend_on_the_same_data_dir_leaves_the_launcher_alone(
    tmp_dir: Path, monkeypatch: pytest.MonkeyPatch
):
    """A backend that cannot take the socket (another one answers) does not rewrite `bin/maestro`."""
    from claudio_maestro import app as app_module

    data_dir = tmp_dir / "d"
    settings = Settings(home_dir=tmp_dir / "h", data_dir=data_dir)
    first = create_app(settings=settings, agent_factory=FakeAgentFactory())
    calls: list[Path] = []
    real = app_module.write_launcher
    monkeypatch.setattr(
        app_module, "write_launcher", lambda bin_dir: calls.append(bin_dir) or real(bin_dir)
    )
    with TestClient(first):
        assert len(calls) == 1
        second = create_app(settings=settings, agent_factory=FakeAgentFactory())
        with TestClient(second):
            assert len(calls) == 1  # the first one's script stays
        assert stat.S_ISSOCK(os.stat(data_dir / "runtime.sock").st_mode)
