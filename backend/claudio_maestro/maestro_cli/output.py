"""How `maestro` prints an answer: short text, one JSON line (`--json`) or all of it (`--full`)."""

import json
from typing import Any


def envelope_line(envelope: dict[str, Any]) -> str:
    return json.dumps(envelope, ensure_ascii=False)


def error_envelope(code: str, message: str) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "message": message}}


def error_text(envelope: dict[str, Any]) -> str:
    error = envelope.get("error")
    if not isinstance(error, dict):
        return "Erro (bad_response): resposta inválida do Maestro."
    return f"Erro ({error.get('code')}): {error.get('message')}"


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
