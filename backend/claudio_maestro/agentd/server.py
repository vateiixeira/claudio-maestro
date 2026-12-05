"""The agentd server: owns agent processes and their stdout log.

It tracks unanswered control requests, Claude's initialize response, and the
position and status of the Codex turn. The backend interprets the conversation.
"""

import asyncio
import contextlib
import fcntl
import json
import logging
import os
import shutil
import signal
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from claudio_maestro.agentd import PROTOCOL, descendants, peer
from claudio_maestro.agentd.paths import (
    lock_path,
    private_dir,
    socket_dirs,
    socket_path,
)

logger = logging.getLogger("claudio_maestro.agentd")

LOG_LIMIT_BYTES = 64 * 1024 * 1024
STDERR_LINES = 50
KILL_GRACE = 5.0  # as the SDK: close stdin and wait, then SIGTERM and wait, then SIGKILL
KILL_FORCE_WAIT = 2.0  # time the process gets to disappear after SIGKILL
STREAM_LIMIT = 256 * 1024 * 1024  # one JSON line can carry many images
WATCH_INTERVAL = 0.1
EXIT_POLL = 0.1
DRAIN_GRACE = 1.0  # time the pumps get to read what is buffered after a process exits


class LockedError(Exception):
    """Another agentd holds the lock of this data dir."""


@dataclass
class Child:
    id: str
    session_id: str
    proc: asyncio.subprocess.Process
    wire: str = "claude"
    turn_id: str | None = None
    turn_status: str | None = None
    turn_pos: int | None = None
    lines: deque[tuple[int, str, int]] = field(default_factory=deque)  # (pos, text, bytes)
    pumps: list[asyncio.Task[None]] = field(default_factory=list)
    next_pos: int = 0
    ack: int = 0
    size: int = 0
    truncated_from: int = 0
    pending: dict[str, str] = field(default_factory=dict)
    init_request: str | None = None
    init: Any = None
    stderr: deque[str] = field(default_factory=lambda: deque(maxlen=STDERR_LINES))
    exit_code: int | None = None
    terminating: bool = False
    reaper: asyncio.Task[None] | None = None  # the `_reap` that ends it and its leftovers
    subscribers: set["Client"] = field(default_factory=set)
    done: asyncio.Event = field(default_factory=asyncio.Event)

    def info(self) -> dict[str, Any]:
        return {"id": self.id, "session_id": self.session_id, "pid": self.proc.pid,
                "next_pos": self.next_pos, "ack": self.ack, "exit_code": self.exit_code,
                "init": self.init, "stderr": list(self.stderr), "wire": self.wire,
                "turn_id": self.turn_id, "turn_status": self.turn_status, "turn_pos": self.turn_pos}


class Client:
    """One backend connection. Every outgoing message goes through one queue,
    so replies and events keep their order."""

    def __init__(self, writer: asyncio.StreamWriter) -> None:
        self.writer = writer
        self.queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        self.task = asyncio.create_task(self._drain())

    def send(self, message: dict[str, Any]) -> None:
        self.queue.put_nowait(message)

    async def _drain(self) -> None:
        with contextlib.suppress(OSError):  # ConnectionError is an OSError
            while (message := await self.queue.get()) is not None:
                self.writer.write((json.dumps(message) + "\n").encode())
                await self.writer.drain()

    async def close(self) -> None:
        self.queue.put_nowait(None)
        with contextlib.suppress(Exception):
            await asyncio.wait_for(self.task, 2)
        self.writer.close()


def _peek(line: str) -> dict[str, Any] | None:
    """Parse only lines that may matter to the agentd's own bookkeeping."""
    if '"control_' not in line:
        return None
    return _json_object(line)


def _json_object(line: str) -> dict[str, Any] | None:
    try:
        message = json.loads(line)
    except ValueError:
        return None
    return message if isinstance(message, dict) else None


def _codex_request_key(request_id: Any) -> str | None:
    if type(request_id) is int:
        return f"int:{request_id}"
    if isinstance(request_id, str):
        return f"str:{request_id}"
    return None


class Agentd:
    def __init__(self, data_dir: Path, *, idle_exit: float, orphan_timeout: float,
                 session_nice: int = 0) -> None:
        self.data_dir = data_dir
        self.instance_id = uuid.uuid4().hex
        self.session_nice = session_nice
        self.idle_exit = idle_exit
        self.orphan_timeout = orphan_timeout
        self.children: dict[str, Child] = {}
        self.clients: set[Client] = set()
        self.ready = asyncio.Event()
        self._stopping = asyncio.Event()
        self._alone_since = time.monotonic()
        self._lock_fd: int | None = None
        self._tasks: set[asyncio.Task[Any]] = set()

    # Lifecycle -------------------------------------------------------------

    def _acquire_lock(self) -> None:
        private_dir(self.data_dir)
        fd = os.open(lock_path(self.data_dir), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            os.close(fd)
            raise LockedError from error
        os.ftruncate(fd, 0)
        os.write(fd, str(os.getpid()).encode())
        self._lock_fd = fd

    async def serve(self) -> None:
        self._acquire_lock()
        path = socket_path(self.data_dir)
        for folder in socket_dirs(self.data_dir):
            private_dir(folder)
        with contextlib.suppress(FileNotFoundError):
            path.unlink()
        server = await asyncio.start_unix_server(self._handle, str(path), limit=STREAM_LIMIT)
        os.chmod(path, 0o600)
        logger.info("agentd %s ouvindo em %s", os.getpid(), path)
        self.ready.set()
        watcher = asyncio.create_task(self._watch())
        try:
            await self._stopping.wait()
        finally:
            watcher.cancel()
            server.close()
            with contextlib.suppress(FileNotFoundError):
                path.unlink()
            try:
                for client in list(self.clients):
                    await client.close()
                await self._kill_all()
            finally:
                if self._lock_fd is not None:
                    os.close(self._lock_fd)
                logger.info("agentd %s encerrado", os.getpid())

    def request_stop(self) -> None:
        """Synchronous variant of `stop`, safe in signal handlers."""
        self._stopping.set()

    async def stop(self) -> None:
        self.request_stop()

    def _background(self, coro: Any) -> asyncio.Task[Any]:
        """Run `coro` as a task, keeping a reference so it is not garbage-collected."""
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def _watch(self) -> None:
        while True:
            await asyncio.sleep(WATCH_INTERVAL)
            if self.clients:
                self._alone_since = time.monotonic()
                continue
            alone = time.monotonic() - self._alone_since
            if not self.children and alone >= self.idle_exit:
                logger.info("Sem sessões e sem backend; saindo")
                self._stopping.set()
                return
            if self.children and alone >= self.orphan_timeout:
                logger.info("Sem backend há %.0f s; encerrando as sessões", alone)
                self._stopping.set()
                return

    async def _kill_all(self) -> None:
        children = list(self.children.values())
        for child in children:
            self._terminate(child)
        # The reapers, not only the exits: each ends what its process left running after
        # the exit, and once `serve` returns `asyncio.run` cancels whatever is pending.
        waits = [child.reaper for child in children if child.reaper is not None]
        if waits:
            _done, pending = await asyncio.wait(
                waits, timeout=KILL_GRACE * 2 + KILL_FORCE_WAIT + descendants.DESCENDANT_KILL_GRACE
                + DRAIN_GRACE * 3 + 1.0)
            if pending:
                logger.warning("Alguns processos não encerraram a tempo")

    # Connections -----------------------------------------------------------

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        sock = writer.get_extra_info("socket")
        if peer.peer_uid(sock) not in (os.getuid(), None):
            logger.warning("Conexão de outro usuário recusada")
            writer.close()
            return
        client = Client(writer)
        self.clients.add(client)
        try:
            while line := await reader.readline():
                request: Any = {}
                try:
                    request = json.loads(line)
                    reply = await self._dispatch(client, request)
                except Exception as error:  # noqa: BLE001 - one bad request must not kill the server
                    logger.exception("Pedido inválido")
                    reply = {"ok": False, "error": str(error)}
                    if not isinstance(request, dict):
                        request = {}
                if reply.get("ok"):
                    reply["instance_id"] = self.instance_id
                reply["req"] = request.get("req")
                client.send(reply)
                # Backlog of a subscribe goes after its reply.
                if request.get("op") == "subscribe" and reply.get("ok"):
                    self._replay(client, self.children[request["id"]], request["from"])
        finally:
            self.clients.discard(client)
            for child in self.children.values():
                child.subscribers.discard(client)
            self._alone_since = time.monotonic()
            await client.close()

    async def _dispatch(self, client: Client, request: dict[str, Any]) -> dict[str, Any]:
        op = request.get("op")
        if op == "hello":
            if request.get("protocol") != PROTOCOL:
                return {"ok": False, "error": "protocol"}
            return {"ok": True, "protocol": PROTOCOL, "pid": os.getpid(),
                    "instance_id": self.instance_id, "codex_stdio": True}
        if op == "spawn":
            wire = request.get("wire", "claude")
            if wire not in ("claude", "codex"):
                return {"ok": False, "error": "unknown wire format"}
            child = await self._spawn(request["session_id"], request["cmd"],
                                      request.get("cwd"), request.get("env") or {}, wire=wire)
            return {"ok": True, "id": child.id, "instance_id": self.instance_id}
        if op == "list":
            return {"ok": True, "children": [c.info() for c in self.children.values()], "instance_id": self.instance_id}
        if op == "shutdown":
            self._stopping.set()
            return {"ok": True}
        child = self.children.get(request.get("id", ""))
        if child is None:
            return {"ok": False, "error": "unknown child"}
        if op == "write":
            await self._write(child, request["data"])
            return {"ok": True}
        if op == "subscribe":
            start = request.get("from")
            if not isinstance(start, int) or isinstance(start, bool):
                return {"ok": False, "error": "from must be an integer"}
            child.subscribers.add(client)
            return {"ok": True}
        if op == "unsubscribe":
            child.subscribers.discard(client)
            return {"ok": True}
        if op == "ack":
            self._ack(child, int(request["pos"]))
            return {"ok": True}
        if op == "pending":
            return {"ok": True, "lines": list(child.pending.values())}
        if op == "kill":
            self._terminate(child)
            return {"ok": True}
        return {"ok": False, "error": f"unknown op {op!r}"}

    # Children --------------------------------------------------------------

    async def _spawn(self, session_id: str, cmd: list[str], cwd: str | None,
                     env: dict[str, str], *, wire: str = "claude") -> Child:
        if self.session_nice > 0:
            # `nice` execs the `claude` (same pid, cwd and env), so the priority holds for all of
            # its threads from the start.
            nice_bin = shutil.which("nice")
            if nice_bin:
                # `which` answers "bin/nice" for a relative PATH entry, and the child starts with
                # the project as cwd: a relative path would run `<project>/bin/nice`.
                cmd = [os.path.abspath(nice_bin), "-n", str(self.session_nice), *cmd]
            else:
                logger.warning("Sessão %s: o comando `nice` não foi encontrado; a sessão sobe "
                               "sem prioridade reduzida.", session_id)
        proc = await asyncio.create_subprocess_exec(
            *cmd, cwd=cwd, env=env, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            limit=STREAM_LIMIT, start_new_session=wire == "codex",
        )
        child = Child(id=uuid.uuid4().hex, session_id=session_id, proc=proc, wire=wire)
        self.children[child.id] = child
        logger.info("Sessão %s: processo %s iniciado (%s)", session_id, proc.pid, child.id)
        child.pumps = [self._background(self._pump_stdout(child)),
                       self._background(self._pump_stderr(child))]
        self._background(self._watch_exit(child))
        return child

    async def _write(self, child: Child, data: str) -> None:
        stdin = child.proc.stdin
        if (stdin is None or child.terminating or child.exit_code is not None
                or child.proc.returncode is not None):
            raise RuntimeError("process has exited")
        stdin.write(data.encode())
        await stdin.drain()
        # Bookkeeping only after the process took the line: a refused response
        # must leave its request pending.
        if child.wire == "codex":
            message = _json_object(data) if '"id"' in data else None
            if message and "method" not in message and ("result" in message or "error" in message):
                child.pending.pop(_codex_request_key(message.get("id")), None)
            return
        message = _peek(data)
        if message is None:
            return
        kind = message.get("type")
        if kind == "control_response":
            child.pending.pop(str((message.get("response") or {}).get("request_id")), None)
        elif kind == "control_request" and \
                (message.get("request") or {}).get("subtype") == "initialize":
            child.init_request = message.get("request_id")

    def _ack(self, child: Child, pos: int) -> None:
        child.ack = max(child.ack, min(pos, child.next_pos))
        while child.lines and child.lines[0][0] < child.ack:
            child.size -= child.lines.popleft()[2]
        child.truncated_from = max(child.truncated_from, child.ack)

    def _replay(self, client: Client, child: Child, start: int) -> None:
        if child.wire == "codex":
            for text in child.pending.values():
                client.send({"ev": "line", "id": child.id, "line": text})
        first = child.lines[0][0] if child.lines else child.next_pos
        if start < first and start < child.next_pos:
            client.send({"ev": "gap", "id": child.id, "from": first})
        for pos, text, _size in child.lines:
            if pos >= start:
                if self._answered_request(child, text):
                    continue
                client.send({"ev": "line", "id": child.id, "pos": pos, "line": text})
        if child.exit_code is not None:
            client.send({"ev": "exit", "id": child.id, "code": child.exit_code,
                         "stderr": list(child.stderr)})

    @staticmethod
    def _answered_request(child: Child, text: str) -> bool:
        """A logged control request the CLI no longer waits on (answered or cancelled).
        Replaying it would ask the user again about something already decided; the
        requests still waiting are in `child.pending` and are replayed."""
        if child.wire == "codex":
            # Pending requests were sent above; completed requests are never replayed.
            rpc = _json_object(text) if '"id"' in text and '"method"' in text else None
            return bool(rpc and isinstance(rpc.get("method"), str)
                        and _codex_request_key(rpc.get("id")) is not None)
        message = _peek(text)
        return (message is not None and message.get("type") == "control_request"
                and str(message.get("request_id")) not in child.pending)

    async def _pump_stdout(self, child: Child) -> None:
        stdout = child.proc.stdout
        assert stdout is not None
        while True:
            try:
                raw = await stdout.readline()
            except ValueError:
                # A line over STREAM_LIMIT; the stream is out of sync, so stop the session.
                logger.exception("Sessão %s: linha grande demais no stdout", child.session_id)
                self._terminate(child)
                return
            if not raw:
                return
            text = raw.decode(errors="replace").rstrip("\n")
            if not text:
                continue
            self._note_output(child, text)
            pos = child.next_pos
            child.next_pos += 1
            child.lines.append((pos, text, len(raw)))
            child.size += len(raw)
            while child.size > LOG_LIMIT_BYTES and child.lines:
                child.size -= child.lines.popleft()[2]
                child.truncated_from = child.lines[0][0] if child.lines else child.next_pos
            for client in child.subscribers:
                client.send({"ev": "line", "id": child.id, "pos": pos, "line": text})

    async def _watch_exit(self, child: Child) -> None:
        """Detect the exit from `returncode`, not from stdout EOF: a grandchild
        that inherited the pipes keeps them open after `claude` is gone."""
        while child.proc.returncode is None:
            await asyncio.sleep(EXIT_POLL)
        _done, pending = await asyncio.wait(child.pumps, timeout=DRAIN_GRACE)
        for pump in pending:
            pump.cancel()
        if pending:
            await asyncio.wait(pending)
        # Release our ends of the pipes even if a grandchild still holds the other ones.
        transport = getattr(child.proc, "_transport", None)
        if transport is not None:
            with contextlib.suppress(Exception):
                transport.close()
        child.exit_code = child.proc.returncode
        logger.info("Sessão %s: processo saiu com código %s", child.session_id, child.exit_code)
        for client in child.subscribers:
            client.send({"ev": "exit", "id": child.id, "code": child.exit_code,
                         "stderr": list(child.stderr)})
        child.done.set()
        if child.terminating:
            self.children.pop(child.id, None)

    def _note_output(self, child: Child, text: str) -> None:
        if child.wire == "codex":
            message = _json_object(text) if '"method"' in text else None
            if not message:
                return
            method = message.get("method")
            key = _codex_request_key(message.get("id"))
            if isinstance(method, str) and key is not None:
                child.pending[key] = text
            elif method == "serverRequest/resolved" and isinstance(params := message.get("params"), dict):
                child.pending.pop(_codex_request_key(params.get("requestId")), None)
            elif method in ("turn/started", "turn/completed"):
                params = message.get("params")
                turn = params.get("turn") if isinstance(params, dict) else None
                if isinstance(turn, dict) and isinstance(turn.get("id"), str):
                    if method == "turn/started" or child.turn_id != turn["id"]:
                        child.turn_pos = child.next_pos
                    child.turn_id = turn["id"]
                    child.turn_status = (
                        "inProgress" if method == "turn/started" else turn.get("status")
                    )
                    if method == "turn/started":
                        return
                    # The CLI has resolved outstanding requests for an ended turn.
                    for pending_key, line in list(child.pending.items()):
                        pending = (_json_object(line) or {}).get("params")
                        if isinstance(pending, dict) and pending.get("turnId") == turn["id"]:
                            child.pending.pop(pending_key, None)
            return
        message = _peek(text)
        if message is None:
            return
        kind = message.get("type")
        if kind == "control_request":
            child.pending[str(message.get("request_id"))] = text
        elif kind == "control_cancel_request":
            child.pending.pop(str(message.get("request_id")), None)
        elif kind == "control_response":
            response = message.get("response") or {}
            if child.init_request and response.get("request_id") == child.init_request:
                child.init = response.get("response")

    async def _pump_stderr(self, child: Child) -> None:
        stderr = child.proc.stderr
        assert stderr is not None
        while True:
            try:
                raw = await stderr.readline()
            except ValueError:
                logger.exception("Sessão %s: linha grande demais no stderr", child.session_id)
                return
            if not raw:
                return
            child.stderr.append(raw.decode(errors="replace").rstrip("\n"))

    def _terminate(self, child: Child) -> None:
        """Stop the process without blocking the caller. Like the SDK's own close: stdin
        first, so the CLI finishes writing its transcript (a SIGTERM without that grace can
        lose the last assistant message), then SIGTERM, then SIGKILL."""
        if child.terminating:
            return
        child.terminating = True
        child.reaper = self._background(self._reap(child))

    async def _wait_exit(self, child: Child, timeout: float) -> bool:
        try:
            await asyncio.wait_for(child.proc.wait(), timeout)
        except TimeoutError:
            return False
        return True

    async def _reap(self, child: Child) -> None:
        # What the CLI started (dev servers, watchers, a stuck test run) would outlive it:
        # take the picture while it still runs, end the survivors once it exited. Codex
        # runs in its own process group, which the signals already reach.
        taken: dict[int, descendants.ProcId] = {}
        if child.wire == "claude" and child.exit_code is None and child.proc.returncode is None:
            try:
                taken = await asyncio.to_thread(descendants.snapshot, child.proc.pid)
            except Exception:
                logger.exception("Sessão %s: falha ao listar os processos do agente",
                                 child.session_id)
        if child.exit_code is None and child.proc.returncode is None:
            stdin = child.proc.stdin
            if stdin is not None:
                with contextlib.suppress(Exception):
                    stdin.close()
            if not await self._wait_exit(child, KILL_GRACE):
                with contextlib.suppress(ProcessLookupError):
                    self._signal_child(child, signal.SIGTERM)
                if not await self._wait_exit(child, KILL_GRACE):
                    with contextlib.suppress(ProcessLookupError):
                        self._signal_child(child, signal.SIGKILL)
                    if not await self._wait_exit(child, KILL_FORCE_WAIT):
                        logger.warning("Sessão %s: processo %s não saiu nem com SIGKILL",
                                       child.session_id, child.proc.pid)
        if taken and child.proc.returncode is not None:
            try:
                await descendants.kill_survivors(taken)
            except Exception:
                logger.exception("Sessão %s: falha ao encerrar os processos que sobraram",
                                 child.session_id)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(child.done.wait(), DRAIN_GRACE * 3)
        if child.proc.returncode is not None or child.exit_code is not None:
            self.children.pop(child.id, None)
        # A timeout (even after SIGKILL) is not exit proof. Keep the child
        # visible to list/strict wait; _watch_exit removes it when exit arrives.

    @staticmethod
    def _signal_child(child: Child, sig: signal.Signals) -> None:
        if child.wire == "codex":
            os.killpg(child.proc.pid, sig)
        else:
            child.proc.send_signal(sig)
