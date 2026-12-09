"""How `maestro` prints an answer: short text, one JSON line (`--json`) or all of it (`--full`)."""

import json
import sys
from typing import Any

EXIT_OK = 0
EXIT_RUNTIME_ERROR = 1
EXIT_USAGE = 2
EXIT_NOT_RUNNING = 3


def envelope_line(envelope: dict[str, Any]) -> str:
    return json.dumps(envelope, ensure_ascii=False)


def error_envelope(code: str, message: str) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "message": message}}


def error_text(envelope: dict[str, Any]) -> str:
    """`erro: <code>: <first line of the message>`, the one line every failure prints."""
    error = envelope.get("error")
    if not isinstance(error, dict):
        return "erro: bad_response: resposta inválida do Maestro."
    first_line = str(error.get("message") or "").splitlines()[:1]
    return f"erro: {error.get('code')}: {first_line[0] if first_line else ''}"


def print_failure(text: str, exit_code: int, as_json: bool, envelope: dict[str, Any]) -> int:
    """`text` on stderr, or with `--json` the error `envelope` on stdout."""
    if as_json:
        print(envelope_line(envelope))
    else:
        print(text, file=sys.stderr)
    return exit_code


def full_text(result: Any) -> str:
    return json.dumps(result, ensure_ascii=False, indent=2)


def status_text(result: dict[str, Any]) -> str:
    lines = [
        f"Maestro rodando (runtime {result.get('runtimeId')}, versão {result.get('version')})"
    ]
    caller = result.get("caller")
    if isinstance(caller, dict) and caller.get("kind") == "session":
        who = f"sessão {caller.get('sessionId')}"
        if caller.get("title"):
            who += f' "{caller["title"]}"'
        if caller.get("projectName"):
            who += f" do projeto {caller['projectName']}"
        lines.append(f"Chamador: {who}")
    else:
        lines.append("Chamador: você")
    return "\n".join(lines)
