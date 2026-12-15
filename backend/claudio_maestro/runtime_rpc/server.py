"""The runtime socket: a Unix socket in the data folder, served from the backend process.

One JSON line per request, one per answer, any number of requests per connection (answered in
order). Only the user who runs the app may connect: the file is `600` in the private data
folder, and the peer uid is checked on every connection as well.
"""

import asyncio
import contextlib
import json
import logging
import os
import stat
import uuid
from pathlib import Path
from typing import Any

from claudio_maestro.agentd import peer
from claudio_maestro.agentd.paths import private_dir
from claudio_maestro.runtime_rpc import background_guard, identity, methods
from claudio_maestro.runtime_rpc.protocol import (
    BAD_REQUEST,
    INTERNAL_ERROR,
    INVALID_TOKEN,
    MAX_LINE_BYTES,
    REQUEST_TOO_LARGE,
    UNKNOWN_METHOD,
    Caller,
    PersonCaller,
    RpcError,
    SessionCaller,
    failure,
    success,
)

logger = logging.getLogger(__name__)

# How long a connect to an existing socket file may take before it counts as alive.
PROBE_TIMEOUT_SECONDS = 2.0
# After an oversized request, how much of the rest of its line is read and dropped.
MAX_DISCARD_BYTES = 64 << 20


class RuntimeServer:
    def __init__(self, socket_path: Path, db_path: Path, app_state: Any) -> None:
        self.socket_path = socket_path
        self.db_path = db_path
        self.app_state = app_state
        # A new id on every start of the backend.
        self.runtime_id = uuid.uuid4().hex
        self._server: asyncio.Server | None = None
        self._inode: int | None = None
        self._writers: set[asyncio.StreamWriter] = set()

    async def start(self) -> bool:
        """Listen on the socket. False (with the reason in the log) when it cannot."""
        try:
            return await self._start()
        except OSError as error:
            logger.error(
                "Não foi possível abrir o socket do runtime em %s: %s (o caminho de um socket "
                "unix cabe em ~108 bytes; ele tem %d)",
                self.socket_path, error, len(str(self.socket_path).encode()),
            )
            await self.stop()
            return False
        except Exception:
            logger.exception("Não foi possível abrir o socket do runtime em %s", self.socket_path)
            await self.stop()
            return False

    async def _start(self) -> bool:
        private_dir(self.socket_path.parent)
        if not await self._clear_stale_file():
            return False
        self._server = await asyncio.start_unix_server(
            self._handle, path=str(self.socket_path)
        )
        self._inode = os.lstat(self.socket_path).st_ino
        os.chmod(self.socket_path, 0o600)
        return True

    async def _clear_stale_file(self) -> bool:
        """Make room at the socket path. False when what is there must stay."""
        try:
            info = os.lstat(self.socket_path)
        except FileNotFoundError:
            return True
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
            logger.error(
                "%s já existe e não é um socket deste usuário; o runtime do Maestro não sobe",
                self.socket_path,
            )
            return False
        if await self._answers(self.socket_path):
            logger.error(
                "Outro backend usa esta pasta de dados (%s responde); o runtime do Maestro não sobe",
                self.socket_path,
            )
            return False
        os.unlink(self.socket_path)
        return True

    @staticmethod
    async def _answers(path: Path) -> bool:
        """Whether something accepts connections on the socket file."""
        try:
            _reader, writer = await asyncio.wait_for(
                asyncio.open_unix_connection(str(path)), PROBE_TIMEOUT_SECONDS
            )
        except TimeoutError:
            return True  # busy is not dead
        except OSError:
            return False
        writer.close()
        with contextlib.suppress(OSError):
            await writer.wait_closed()
        return True

    async def stop(self) -> None:
        """Stop listening, drop the open connections and remove the socket file."""
        server, self._server = self._server, None
        if server is not None:
            server.close()
        for writer in list(self._writers):
            writer.close()
        if server is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(server.wait_closed(), 5)
        inode, self._inode = self._inode, None
        if inode is not None:
            # Only the file this instance bound: another backend may have replaced it.
            try:
                if os.lstat(self.socket_path).st_ino == inode:
                    os.unlink(self.socket_path)
            except FileNotFoundError:
                pass

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            if peer.peer_uid(writer.get_extra_info("socket")) not in (os.getuid(), None):
                logger.warning("Conexão de outro usuário no socket do runtime recusada")
                return
            self._writers.add(writer)
            await self._serve(reader, writer)
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        except Exception:
            logger.exception("Falha ao atender uma conexão do runtime")
        finally:
            self._writers.discard(writer)
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        buffer = bytearray()
        while True:
            end = buffer.find(b"\n")
            if end == -1:
                if len(buffer) > MAX_LINE_BYTES:
                    # Over the limit and the line is still coming: answer, drop the rest of it
                    # and end the connection.
                    await self._send(writer, self._too_large())
                    await self._discard_line(reader)
                    return
                chunk = await reader.read(1 << 16)
                if chunk:
                    buffer += chunk
                    continue
                # End of input: a last line with no newline still counts.
                line = bytes(buffer)
                buffer.clear()
                if line.strip():
                    await self._send(writer, await self._answer(line))
                return
            line = bytes(buffer[:end])
            del buffer[: end + 1]
            if end > MAX_LINE_BYTES:
                # The whole line (and its newline) is already here: nothing left to drop.
                await self._send(writer, self._too_large())
                return
            await self._send(writer, await self._answer_watching(line, reader, buffer))

    async def _answer_watching(
        self, line: bytes, reader: asyncio.StreamReader, buffer: bytearray
    ) -> dict[str, Any]:
        """Answer one request while watching the connection. A method that waits (check, ask)
        learns through `context.closed` that its client is gone and must not consume what
        arrives later. Bytes that come in meanwhile are the next request: they go to `buffer`."""
        closed = asyncio.Event()
        task = asyncio.ensure_future(self._answer(line, closed))
        watcher: asyncio.Future[bytes] | None = None
        try:
            while not task.done():
                if closed.is_set() or len(buffer) > MAX_LINE_BYTES:
                    await asyncio.wait({task})
                    break
                if watcher is None:
                    watcher = asyncio.ensure_future(reader.read(1 << 16))
                await asyncio.wait({task, watcher}, return_when=asyncio.FIRST_COMPLETED)
                if watcher.done():
                    try:
                        chunk = watcher.result()
                    except (ConnectionError, OSError):
                        chunk = b""
                    watcher = None
                    if chunk:
                        buffer += chunk
                    else:
                        closed.set()
        finally:
            if not task.done():
                task.cancel()
            if watcher is not None and not watcher.done():
                # Only one read may wait on the reader: let this one end before the next.
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)
            elif watcher is not None and not watcher.cancelled() and watcher.exception() is None:
                buffer += watcher.result()  # bytes that arrived as the answer was ready
        return task.result()

    def _too_large(self) -> dict[str, Any]:
        return failure(None, REQUEST_TOO_LARGE, "A requisição passa de 1 MiB.", self.runtime_id)

    @staticmethod
    async def _discard_line(reader: asyncio.StreamReader) -> None:
        dropped = 0
        while dropped < MAX_DISCARD_BYTES:
            try:
                chunk = await asyncio.wait_for(reader.read(1 << 16), 5)
            except TimeoutError:
                return
            if not chunk or b"\n" in chunk:
                return
            dropped += len(chunk)

    @staticmethod
    async def _send(writer: asyncio.StreamWriter, answer: dict[str, Any]) -> None:
        writer.write(json.dumps(answer, ensure_ascii=False, default=str).encode() + b"\n")
        await writer.drain()

    async def _answer(self, line: bytes, closed: asyncio.Event | None = None) -> dict[str, Any]:
        runtime_id = self.runtime_id
        try:
            request = json.loads(line)
        except (ValueError, RecursionError):
            # RecursionError: JSON nested deeper than the parser allows.
            return failure(None, BAD_REQUEST, "A requisição não é um JSON válido.", runtime_id)
        if not isinstance(request, dict):
            return failure(None, BAD_REQUEST, "A requisição precisa ser um objeto JSON.", runtime_id)
        request_id = request.get("id")
        if not isinstance(request_id, str):
            request_id = None
        method = request.get("method")
        params = request.get("params", {})
        token = request.get("token")
        if (
            not isinstance(method, str)
            or not method
            or request_id is None
            or not isinstance(params, dict)
            or (token is not None and not isinstance(token, str))
        ):
            return failure(
                request_id,
                BAD_REQUEST,
                "A requisição precisa de id (texto), method (texto), params (objeto) "
                "e, se houver, token (texto).",
                runtime_id,
            )
        handler = methods.METHODS.get(method)
        if handler is None:
            return failure(request_id, UNKNOWN_METHOD, f"Método desconhecido: {method}", runtime_id)
        caller = await self._caller(token)
        if caller is None:
            return failure(request_id, INVALID_TOKEN, "O token da sessão não é válido.", runtime_id)
        if isinstance(caller, SessionCaller):
            try:
                refused = await background_guard.refusal(self.db_path, caller.session_id, method)
            except Exception:
                logger.exception("Falha ao conferir a rotina da sessão %s", caller.session_id)
                return failure(request_id, INTERNAL_ERROR, "Erro interno do Maestro.", runtime_id)
            if refused is not None:
                return failure(request_id, refused.code, refused.message, runtime_id)
        context = methods.MethodContext(caller, self.app_state, runtime_id, self.db_path, closed)
        try:
            result = await handler(context, params)
        except RpcError as error:
            return failure(request_id, error.code, error.message, runtime_id, error.data)
        except Exception:
            logger.exception("Falha no método %s do runtime", method)
            return failure(request_id, INTERNAL_ERROR, "Erro interno do Maestro.", runtime_id)
        return success(request_id, result, runtime_id)

    async def _caller(self, token: str | None) -> Caller | None:
        """Who calls: the session the token names, or the person when there is no token.
        None for a token that names no session (never falls back to the person)."""
        if token is None:
            return PersonCaller()
        session_id = await asyncio.to_thread(identity.session_for_token, self.db_path, token)
        return SessionCaller(session_id) if session_id else None
