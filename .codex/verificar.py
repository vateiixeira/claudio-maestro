"""Verifica os perfis efetivos do Codex sem enviar pedidos ao modelo."""

import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def codex(*args):
    return json.loads(subprocess.check_output(["codex", *args], cwd=ROOT, text=True))


def validate(policy, profiles, models, roles):
    expected = set(re.findall(r"^\| [^|\n]+ \| `([a-z0-9_-]+)` \|$", policy, re.M))
    if not expected:
        raise ValueError("Tabela de perfis vazia em AGENTS.md.")
    if different := sorted(expected ^ profiles.keys()):
        raise ValueError(f"Confira a tabela e os TOMLs de {', '.join(different)}.")
    for name, profile in profiles.items():
        if profile.get("name") != name:
            raise ValueError(f"Nome incorreto em {name}.toml.")
        for field in ("description", "developer_instructions"):
            if not profile.get(field, "").strip():
                raise ValueError(f"Falta {field} em {name}.toml.")
        model = profile.get("model", "")
        effort = profile.get("model_reasoning_effort")
        if not model.startswith("gpt-") or effort not in models.get(model, ()):
            raise ValueError(f"{name} usa {model} / {effort} fora do catálogo.")
        # O CLI inclui o modelo e o esforço na descrição de cada agent_type.
        role = roles.partition(f"\n{name}: {{\n")[2].partition("\n}")[0]
        if f"`{model}`" not in role or f"`{effort}`" not in role:
            raise ValueError(f"O cliente não expôs {name} com {model} / {effort}.")


def main():
    codex("--strict-config", "app-server", "--print-startup-config")
    models = {
        model["slug"]: {
            level["effort"] for level in model["supported_reasoning_levels"]
        }
        for model in codex("debug", "models")["models"]
        if model["visibility"] == "list"
    }
    prompt = codex("debug", "prompt-input")
    policy = (ROOT / "AGENTS.md").read_text().strip()
    if not any(
        policy in part.get("text", "")
        for item in prompt
        if item.get("role") == "user"
        for part in item.get("content", [])
    ):
        raise ValueError("O Codex não carregou o AGENTS.md completo da raiz.")
    spawn = next(
        (
            tool
            for item in prompt
            for group in item.get("tools", [])
            for tool in group.get("tools", [])
            if tool.get("name") == "spawn_agent"
        ),
        None,
    )
    if not spawn:
        raise ValueError("O cliente não oferece spawn_agent.")
    roles = (
        spawn["parameters"]["properties"].get("agent_type", {}).get("description", "")
    )
    profiles = {
        path.stem: tomllib.loads(path.read_text())
        for path in sorted((ROOT / ".codex/agents").glob("*.toml"))
    }
    validate(policy, profiles, models, roles)
    for name, profile in profiles.items():
        print(f"{name:20} {profile['model']:18} {profile['model_reasoning_effort']}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"Falha no diagnóstico do Codex. {error}")
