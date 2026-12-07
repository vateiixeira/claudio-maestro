"""One request to the runtime socket: a JSON line out, a JSON line back."""

import json
import os
import socket
import uuid
from pathlib import Path
from typing import Any

from claudio_maestro.config import default_data_dir
from claudio_maestro.runtime_rpc import ENV_RUNTIME_SOCKET, SOCKET_FILENAME

# Longest answer line the client accepts (the server's answers are far smaller).
MAX_ANSWER_BYTES = 16 << 20


class RuntimeNotRunning(Exception):
    """The socket does not exist or nobody answers on it."""

    def __init__(self, socket_path: Path) -> None:
        super().__init__(f"O Maestro não está rodando (socket {socket_path}).")
        self.socket_path = socket_path


class RuntimeCallError(Exception):
    """The runtime accepted the connection but did not give a usable answer."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def default_socket_path() -> Path:
    """`MAESTRO_RUNTIME_SOCKET`, or `runtime.sock` in the data folder (`MAESTRO_DATA_DIR`,
    else the default one, relative to `MAESTRO_HOME` when set), as `config.load_settings` finds it."""
    override = os.environ.get(ENV_RUNTIME_SOCKET)
    if override:
        return Path(override)
    data_env = os.environ.get("MAESTRO_DATA_DIR")
    if data_env:
        return Path(data_env).resolve() / SOCKET_FILENAME
    home_env = os.environ.get("MAESTRO_HOME")
    home = (Path(home_env) if home_env else Path.home()).resolve()
    return default_data_dir(home) / SOCKET_FILENAME


def _too_large() -> RuntimeCallError:
    return RuntimeCallError("bad_response", "Resposta grande demais do Maestro.")


def _read_line(sock: socket.socket) -> bytes:
    data = bytearray()
    while True:
        chunk = sock.recv(65536)
        if not chunk:
            break
        data += chunk
        newline = data.find(b"\n")
        if newline >= 0:
            del data[newline:]
            break
        if len(data) > MAX_ANSWER_BYTES:
            raise _too_large()
    if len(data) > MAX_ANSWER_BYTES:
        raise _too_large()
    return bytes(data)


def call(
    method: str,
    params: dict[str, Any],
    *,
    socket_path: Path,
    token: str | None,
    timeout: float = 30,
) -> dict[str, Any]:
    """Send the request and return the answer envelope (also when it is an error answer).

    Raises `RuntimeNotRunning` when the socket cannot be reached and `RuntimeCallError`
    when the answer does not come in time or is not an envelope.
    """
    request: dict[str, Any] = {
        "id": uuid.uuid4().hex,
        "method": method,
        "params": params,
    }
    if token:
        request["token"] = token
    payload = json.dumps(request, ensure_ascii=False).encode() + b"\n"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        try:
            sock.connect(str(socket_path))
        except OSError as exc:
            raise RuntimeNotRunning(socket_path) from exc
        try:
            sock.sendall(payload)
            line = _read_line(sock)
        except TimeoutError as exc:
            raise RuntimeCallError(
                "timeout", f"O Maestro não respondeu em {timeout:g} s."
            ) from exc
        except OSError as exc:
            raise RuntimeCallError(
                "connection_error", f"Falha ao falar com o Maestro: {exc}"
            ) from exc
    try:
        envelope = json.loads(line)
    except ValueError as exc:
        raise RuntimeCallError("bad_response", "Resposta inválida do Maestro.") from exc
    if not isinstance(envelope, dict) or not isinstance(envelope.get("ok"), bool):
        raise RuntimeCallError("bad_response", "Resposta inválida do Maestro.")
    return envelope
