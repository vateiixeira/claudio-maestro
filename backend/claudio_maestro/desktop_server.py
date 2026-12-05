import argparse
import json
import os
import socket
import sys
import threading
from dataclasses import replace
from pathlib import Path

from claudio_maestro.runmode import RunMode

HOST = "127.0.0.1"
TOKEN_ENV = "MAESTRO_DESKTOP_TOKEN"
DEFAULT_DESKTOP_ORIGIN = "tauri://localhost"


def take_desktop_token() -> str:
    token = os.environ.pop(TOKEN_ENV, "")
    if len(token) < 64 or any(char.isspace() for char in token):
        raise ValueError("O token do aplicativo desktop está ausente ou é inválido.")
    return token


def bind_local_socket(port: int = 0) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((HOST, port))
    sock.listen()
    return sock


def _watch_stdin(server) -> None:
    def wait() -> None:
        try:
            sys.stdin.buffer.read()
        except (OSError, ValueError):
            pass
        server.should_exit = True

    threading.Thread(target=wait, name="maestro-desktop-parent", daemon=True).start()


def serve(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="maestro-backend serve")
    parser.add_argument("--origin", default=DEFAULT_DESKTOP_ORIGIN)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--watch-parent", action="store_true")
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535:
        parser.error("--port precisa estar entre 0 e 65535")
    token = take_desktop_token()

    import uvicorn

    from claudio_maestro.app import create_app
    from claudio_maestro.config import dev_port, load_settings

    sock = bind_local_socket(args.port)
    port = sock.getsockname()[1]
    settings = replace(load_settings(), update_check=False)
    app = create_app(
        settings=settings,
        ports=(dev_port(), port),
        desktop_token=token,
        desktop_origin=args.origin,
        run_mode=RunMode("desktop"),
        lock_instance=True,
    )
    config = uvicorn.Config(
        app, host=HOST, port=port, loop="asyncio", access_log=False,
        timeout_graceful_shutdown=10,
    )
    server = uvicorn.Server(config)
    if args.watch_parent:
        _watch_stdin(server)
    print(json.dumps({"type": "listening", "port": port}), flush=True)
    try:
        server.run(sockets=[sock])
    finally:
        sock.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print("Uso: maestro-backend serve|agentd|terminal-helper|auth-key-helper", file=sys.stderr)
        return 2
    command, rest = args[0], args[1:]
    if command == "serve":
        return serve(rest)
    if command == "agentd":
        from claudio_maestro.agentd.__main__ import main as agentd_main

        return agentd_main(rest)
    if command == "terminal-helper":
        from claudio_maestro.terminal import run_terminal_helper

        run_terminal_helper(rest)
        return 0
    if command == "auth-key-helper":
        if len(rest) != 1:
            return 1
        from claudio_maestro import auth_key_helper

        previous = sys.argv
        sys.argv = ["auth-key-helper", str(Path(rest[0]))]
        try:
            return auth_key_helper.main()
        finally:
            sys.argv = previous
    print(f"Comando desconhecido: {command}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
