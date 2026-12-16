"""Read-only Codex slash commands. Only selected fields reach the conversation."""

from pathlib import Path
from typing import Any

from claudio_maestro.agent.codex_messages import int_of, objects_of, string_of
from claudio_maestro.agent.codex_transport import CodexTransport, codex_pages

INFO_COMMANDS = {"/status", "/pwd", "/cwd", "/skills", "/mcp", "/ps"}
_MODES = {
    "default": "Pede permissão", "plan": "Planejamento", "acceptEdits": "Aceita edições",
    "auto": "Automático", "dontAsk": "Só o pré-aprovado", "bypassPermissions": "Sem perguntas (acesso completo)",
}
_CONNECTIONS = {
    "notStarted": "não iniciado", "starting": "iniciando", "connected": "conectado",
    "authenticationRequired": "login necessário", "failed": "falha", "cancelled": "cancelado",
    "disabled": "desativado",
}


def _listing(title: str, lines: list[str], empty: str) -> str:
    if not lines:
        return empty
    # Names and paths can contain Markdown. Render them as data, never as links.
    return title + "\n\n" + "\n".join("    " + " ".join(line.splitlines()) for line in lines)


def status_text(cwd: Path, model: str | None, effort: str | None, mode: str,
                usage: dict[str, Any] | None) -> str:
    context = (f"{usage['totalTokens']} / {usage['rawMaxTokens']} tokens"
               if usage else "ainda sem dados")
    return _listing("Sessão do Codex", [
        f"Modelo: {model or 'padrão'}",
        f"Raciocínio: {effort or 'padrão'}",
        f"Permissões: {_MODES.get(mode, mode)}",
        f"Contexto: {context}",
        f"Pasta: {cwd}",
    ], "")


async def inventory(command: str, transport: CodexTransport, thread_id: str, cwd: Path) -> str:
    if command in {"/pwd", "/cwd"}:
        return _listing("Pasta de trabalho", [str(cwd)], "")
    if command == "/skills":
        response = await transport.call("skills/list", {"cwds": [str(cwd)]})
        names = {
            "$" + name for entry in objects_of(response.get("data"))
            for skill in objects_of(entry.get("skills"))
            if skill.get("enabled") and (name := string_of(skill.get("name")))
        }
        return _listing("Skills disponíveis", sorted(names), "Nenhuma skill ativa.")

    params = {"threadId": thread_id}
    lines = []
    if command == "/mcp":
        async for page in codex_pages(transport, "mcpServerStatus/list", params):
            for server in objects_of(page.get("data")):
                status = _CONNECTIONS.get(string_of(server.get("runtimeStatus")), "sem estado")
                lines.append(f"{string_of(server.get('name'))} · {status}")
        return _listing("Servidores MCP", lines, "Nenhum servidor MCP encontrado.")

    assert command == "/ps"
    async for page in codex_pages(transport, "thread/backgroundTerminals/list", params):
        for terminal in objects_of(page.get("data")):
            # Full command lines can contain credentials.
            pid = int_of(terminal.get("osPid"))
            identity = f"PID {pid}" if pid else f"Terminal {string_of(terminal.get('processId'))}"
            lines.append(identity)
    return _listing("Terminais do Codex", lines, "Nenhum terminal do Codex em segundo plano.")
