#!/usr/bin/env python3
"""Backend descartável para os testes E2E do frontend (Playwright).

Cria um diretório temporário, aponta home, dados e conversas para dentro dele, semeia
projetos e conversas gravadas e serve o frontend compilado numa porta própria (6620 por
padrão quando chamado à mão; `MAESTRO_E2E_PORT` troca). O Playwright (`pnpm --dir frontend e2e`)
escolhe uma porta de 6620 a 6659 por worktree e a passa por essa variável. Nada toca em
`~/.claude`, no banco real ou no SDK.

    uv run python scripts/e2e_server.py
"""

import asyncio
import base64
import json
import os
import re
import shutil
import signal
import struct
import sys
import tempfile
import uuid
import zlib
from collections.abc import Mapping
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import FastAPI

from claudio_maestro import cli, db, gitinfo, projects
from claudio_maestro.agent.base import AgentClient, AgentError, AgentOptions
from claudio_maestro.claudecli import ClaudeCliResolver, CommandResult
from claudio_maestro.config import (
    DEFAULT_BACKEND_PORT,
    DEFAULT_DEV_PORT,
    PortError,
    app_ports,
    load_settings,
    validate_port,
)
from claudio_maestro.digest.model import DigestModelError, DigestRequest
from claudio_maestro.runmode import RunMode
from claudio_maestro.updates import ReleaseInfo
from claudio_maestro.usage import UsageReport

DEFAULT_PORT = 6620
PREVIEW_PORT = 6610
# Ports of the user's services and of the worktree preview; the E2E server never takes them.
RESERVED_PORTS = frozenset({DEFAULT_BACKEND_PORT, DEFAULT_DEV_PORT, PREVIEW_PORT})

# The scenario the specs in frontend/e2e/ expect. Change both sides together.
SCENARIO = [
    {
        "name": "Loja Demo",
        "slug": "loja-demo",
        "color": "#2f81f7",
        "conversations": [
            {
                "prompt": "Explique a estrutura do projeto",
                "reply": "O projeto tem uma pasta src com o código da loja.",
            },
            {
                "prompt": "Liste as tarefas pendentes",
                "reply": "Não há tarefas pendentes.",
            },
            {
                # Three `Agent` calls in the same answer; the specs read their model chips.
                # "model" goes in the subagent's transcript, "meta_model" in its meta file.
                "prompt": "Investigue o módulo de pagamentos",
                "reply": "Os três subagentes terminaram.",
                "subagents": [
                    {"description": "Mapear as rotas", "model": "claude-sonnet-5-5"},
                    {"description": "Ler os testes", "meta_model": "haiku"},
                    {"description": "Conferir a documentação"},
                ],
            },
        ],
    },
    {
        "name": "Painel Demo",
        "slug": "painel-demo",
        "color": "#3fb950",
        "conversations": [
            {
                "prompt": "Resuma o último commit",
                "reply": "O último commit ajusta o gráfico semanal.",
            },
            {
                # The phrase of the content search: in the middle of an answer, followed by many
                # short turns so that the page has to scroll to reach it.
                "prompt": "Como configuro a jornada do funil?",
                "reply": (
                    "Na jornada do funil você monta uma regra assim:\n\n"
                    "Se o card não responder:\n\n"
                    "Se a pessoa não responder, o sistema cria uma tarefa automaticamente "
                    "para o responsável do card."
                ),
                "filler_turns": 20,
            },
            {
                # More than the 500 items the chat loads: the term lives only in the first turn,
                # which is out of the loaded stretch (the "find-missed" notice).
                "prompt": "Registre o código xilofone-arquivado no histórico antigo",
                "reply": "Registrado.",
                "filler_turns": 260,
            },
        ],
    },
]


# Git projects the specs in frontend/e2e/git-*.e2e.ts expect. Each one is used by one spec
# only, because the specs change them (commit, merge, push) and the server lives for the run.
GIT_SCENARIO = [
    {"name": "Histórico Demo", "slug": "historico-demo", "color": "#d29922", "git": "history"},
    {"name": "Alterações Demo", "slug": "alteracoes-demo", "color": "#a371f7", "git": "changes"},
    {"name": "Merge Demo", "slug": "merge-demo", "color": "#3fb950", "git": "merge"},
    {"name": "Sincronia Demo", "slug": "sincronia-demo", "color": "#58a6ff", "git": "sync"},
    {"name": "Ramos Demo", "slug": "ramos-demo", "color": "#f0883e", "git": "branches"},
]


class E2EError(Exception):
    """A problem explained to the user (in Portuguese)."""


# The conversation with pictures in tool results that frontend/e2e/tool-images.e2e.ts expects, in a
# project of its own that no other spec changes (seeded by `_seed_images`). The `Read` result holds
# three pictures, the MCP screenshot one (after a text block). The spec finds the conversation by
# `IMAGES_TITLE` (the first prompt) and the results by the ids of their tool calls.
IMAGES_PROJECT = {"name": "Imagens Demo", "slug": "imagens-demo", "color": "#db61a2"}
IMAGES_TITLE = "Conversa com imagens"
IMAGES_SESSION_ID = "e2e00000-0000-4000-8000-000000000001"
IMAGES_READ_ID = "toolu_e2e_img_read"
IMAGES_SHOT_ID = "toolu_e2e_img_shot"
IMAGES_SHOT_TOOL = "mcp__playwright__browser_take_screenshot"
IMAGES_SHOT_TEXT = "Captura da página salva."
IMAGES_REPLY = "Li a tela e capturei a página: são quatro imagens no total."


def check_same_checkout() -> None:
    """Refuse to run when the installed `claudio_maestro` serves another checkout.

    The server compiles and serves the frontend of `cli.REPO_ROOT`; started from a worktree
    whose `uv run` resolves to the main checkout, it would test the wrong code.
    """
    script_root = Path(__file__).resolve().parents[1]
    if Path(cli.REPO_ROOT).resolve() != script_root:
        raise E2EError(
            "O servidor de E2E foi chamado de um checkout diferente do que o `claudio_maestro` "
            f"instalado serve ({cli.REPO_ROOT} em vez de {script_root}). "
            "Rode `uv run` de dentro da pasta do script."
        )


def e2e_port(environ: Mapping[str, str]) -> int:
    raw = environ.get("MAESTRO_E2E_PORT") or str(DEFAULT_PORT)
    try:
        port = validate_port(raw, "MAESTRO_E2E_PORT")
    except PortError as exc:
        raise E2EError(str(exc)) from exc
    if port in RESERVED_PORTS:
        raise E2EError(
            f"A porta {port} é dos serviços ou do preview. Escolha outra em MAESTRO_E2E_PORT."
        )
    return port


def isolated_env(base: Mapping[str, str], root: Path, port: int) -> dict[str, str]:
    """`base` without agent configuration or credentials, pointed at `root`."""
    env = {
        key: value
        for key, value in base.items()
        if not key.startswith(("MAESTRO_", "CLAUDE", "CODEX", "OPENAI_", "GIT_CONFIG",
                               "GH_", "GITHUB_")) and key != "XDG_CONFIG_HOME"
    }
    env.update(
        {
            "HOME": str(root / "home"),
            "MAESTRO_HOME": str(root / "home"),
            "MAESTRO_DATA_DIR": str(root / "data"),
            "CLAUDE_CONFIG_DIR": str(root / "claude-config"),
            "CODEX_HOME": str(root / "codex-config"),
            "MAESTRO_CODEX_CLI": str(root / "codex-fixture"),
            "MAESTRO_PORT": str(port),
            "MAESTRO_AGENTD": "0",
            "MAESTRO_REMOTE_RECONNECT": "0",
            "MAESTRO_E2E_CHAT": "1" if base.get("MAESTRO_E2E_CHAT") == "1" else "0",
            "MAESTRO_UPDATE_CHECK": "0",
            "MAESTRO_USAGE_CHECK": "0",
            "MAESTRO_CLAUDE_CHECK": "0",
            # The personal git config stays out because of the fake HOME (no ~/.gitconfig) and the
            # dropped XDG_CONFIG_HOME. This variable does not reach the server's git: `run_git`
            # removes every GIT_* variable, so /etc/gitconfig still applies there (SAFE_CONFIG
            # neutralises what matters). It only covers git run directly from this process.
            "GIT_CONFIG_NOSYSTEM": "1",
        }
    )
    return env


def install_codex_fixture(path: Path) -> None:
    source = Path(__file__).with_name("e2e_codex.py")
    path.write_text(f"#!{sys.executable}\n" + source.read_text(encoding="utf-8"), encoding="utf-8")
    path.chmod(0o700)


def _history_folder(projects_dir: Path, project_dir: Path) -> Path:
    """Where the CLI keeps the conversations of `project_dir` (non-alphanumerics become `-`)."""
    return projects_dir / re.sub(r"[^a-zA-Z0-9]", "-", str(project_dir))


def _stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _write_subagents(
    session_file: Path, subagents: list[dict[str, str]], started: datetime
) -> list[str]:
    """Write the files the CLI keeps next to a session for its subagents and return the id of
    the `Agent` call of each one: `<session>/subagents/agent-<n>.meta.json` and `.jsonl`."""
    folder = session_file.parent / session_file.stem / "subagents"
    folder.mkdir(parents=True, exist_ok=True)
    tool_use_ids = []
    for number, subagent in enumerate(subagents, start=1):
        tool_use_id = f"toolu_e2e_agent_{number}"
        tool_use_ids.append(tool_use_id)
        meta = {
            "agentType": "Explore", "description": subagent["description"],
            "toolUseId": tool_use_id,
        }
        if "meta_model" in subagent:
            meta["model"] = subagent["meta_model"]
        (folder / f"agent-e2e{number}.meta.json").write_text(
            json.dumps(meta, ensure_ascii=False), encoding="utf-8"
        )
        lines = [
            {
                "type": "user", "isSidechain": True, "timestamp": _stamp(started),
                "message": {"role": "user", "content": subagent["description"]},
            }
        ]
        if "model" in subagent:
            lines.append(
                {
                    "type": "assistant", "isSidechain": True,
                    "timestamp": _stamp(started + timedelta(seconds=2)),
                    "message": {
                        "role": "assistant", "model": subagent["model"],
                        "content": [{"type": "text", "text": "Feito."}],
                    },
                }
            )
        (folder / f"agent-e2e{number}.jsonl").write_text(
            "\n".join(json.dumps(line, ensure_ascii=False) for line in lines) + "\n",
            encoding="utf-8",
        )
    return tool_use_ids


def _write_conversation(
    folder: Path, project_dir: Path, prompt: str, reply: str, started: datetime,
    subagents: list[dict[str, str]] | None = None, filler_turns: int = 0,
) -> None:
    """A minimal transcript: one user message and one assistant answer. With `subagents`, the
    answer first calls an `Agent` for each one (with its result) and the files of the subagents
    are written next to the session. With `filler_turns`, that many short question and answer
    turns follow the answer."""
    session_id, user_id, assistant_id = (str(uuid.uuid4()) for _ in range(3))
    folder.mkdir(parents=True, exist_ok=True)
    session_file = folder / f"{session_id}.jsonl"
    base = {"isSidechain": False, "sessionId": session_id, "cwd": str(project_dir)}
    lines = [
        {
            **base, "parentUuid": None, "type": "user", "uuid": user_id,
            "timestamp": _stamp(started),
            "message": {"role": "user", "content": prompt},
        }
    ]
    parent = user_id
    if subagents:
        call_ids = _write_subagents(session_file, subagents, started)
        calls_id, results_id = str(uuid.uuid4()), str(uuid.uuid4())
        lines.append(
            {
                **base, "parentUuid": parent, "type": "assistant", "uuid": calls_id,
                "timestamp": _stamp(started + timedelta(seconds=2)),
                "message": {
                    "id": "msg_e2e_agents", "role": "assistant", "model": "claude-haiku",
                    "content": [
                        {
                            "type": "tool_use", "id": call_id, "name": "Agent",
                            "input": {
                                "description": subagent["description"],
                                "subagent_type": "Explore", "prompt": subagent["description"],
                            },
                        }
                        for call_id, subagent in zip(call_ids, subagents, strict=True)
                    ],
                },
            }
        )
        lines.append(
            {
                **base, "parentUuid": calls_id, "type": "user", "uuid": results_id,
                "timestamp": _stamp(started + timedelta(seconds=4)),
                "message": {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result", "tool_use_id": call_id,
                            "content": [{"type": "text", "text": "Concluído."}],
                        }
                        for call_id in call_ids
                    ],
                },
            }
        )
        parent = results_id
    lines.append(
        {
            **base, "parentUuid": parent, "type": "assistant", "uuid": assistant_id,
            "timestamp": _stamp(started + timedelta(seconds=5)),
            "message": {
                "role": "assistant", "model": "claude-haiku",
                "content": [{"type": "text", "text": reply}],
            },
        }
    )
    parent = assistant_id
    for number in range(1, filler_turns + 1):
        question_id, answer_id = str(uuid.uuid4()), str(uuid.uuid4())
        moment = started + timedelta(seconds=5 + number * 10)
        lines.append(
            {
                **base, "parentUuid": parent, "type": "user", "uuid": question_id,
                "timestamp": _stamp(moment),
                "message": {"role": "user", "content": f"Continue ({number})"},
            }
        )
        lines.append(
            {
                **base, "parentUuid": question_id, "type": "assistant", "uuid": answer_id,
                "timestamp": _stamp(moment + timedelta(seconds=2)),
                "message": {
                    "role": "assistant", "model": "claude-haiku",
                    "content": [{"type": "text", "text": f"Resposta de enchimento {number}."}],
                },
            }
        )
        parent = answer_id
    session_file.write_text(
        "\n".join(json.dumps(line, ensure_ascii=False) for line in lines) + "\n",
        encoding="utf-8",
    )


def _png(width: int, height: int, color: tuple[int, int, int]) -> bytes:
    """A solid-colour PNG (8-bit RGB), built with the standard library only."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    row = b"\x00" + bytes(color) * width
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(row * height))
        + chunk(b"IEND", b"")
    )


def _image_block(png: bytes) -> dict:
    return {
        "type": "image",
        "source": {
            "type": "base64", "media_type": "image/png",
            "data": base64.b64encode(png).decode("ascii"),
        },
    }


def _write_image_conversation(folder: Path, project_dir: Path, started: datetime) -> None:
    """The conversation of `IMAGES_TITLE`, in the format the CLI writes: one line per tool call
    and one per result. The `Read` of `tela.png` returns three pictures (and, as the CLI does,
    repeats the first one in `toolUseResult.file.base64`); the MCP screenshot returns a text block
    and one picture."""
    folder.mkdir(parents=True, exist_ok=True)
    base = {"isSidechain": False, "sessionId": IMAGES_SESSION_ID, "cwd": str(project_dir)}
    pictures = [_png(32, 24, color) for color in ((220, 50, 47), (38, 139, 210), (133, 153, 0))]
    screenshot = _png(32, 24, (181, 137, 0))
    shot_content = [{"type": "text", "text": IMAGES_SHOT_TEXT}, _image_block(screenshot)]
    steps = [
        ("user", {"role": "user", "content": IMAGES_TITLE}, None),
        (
            "assistant",
            {
                "id": "msg_e2e_img_read", "role": "assistant", "model": "claude-haiku",
                "content": [
                    {
                        "type": "tool_use", "id": IMAGES_READ_ID, "name": "Read",
                        "input": {"file_path": str(project_dir / "tela.png")},
                    }
                ],
            },
            None,
        ),
        (
            "user",
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result", "tool_use_id": IMAGES_READ_ID,
                        "content": [_image_block(png) for png in pictures],
                    }
                ],
            },
            {
                "type": "image",
                "file": {
                    "base64": base64.b64encode(pictures[0]).decode("ascii"),
                    "type": "image/png", "originalSize": len(pictures[0]),
                    "dimensions": {
                        "originalWidth": 32, "originalHeight": 24,
                        "displayWidth": 32, "displayHeight": 24,
                    },
                },
            },
        ),
        (
            "assistant",
            {
                "id": "msg_e2e_img_shot", "role": "assistant", "model": "claude-haiku",
                "content": [
                    {
                        "type": "tool_use", "id": IMAGES_SHOT_ID, "name": IMAGES_SHOT_TOOL,
                        "input": {"type": "png", "fullPage": True},
                    }
                ],
            },
            None,
        ),
        (
            "user",
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result", "tool_use_id": IMAGES_SHOT_ID,
                        "content": shot_content,
                    }
                ],
            },
            shot_content,
        ),
        (
            "assistant",
            {
                "id": "msg_e2e_img_reply", "role": "assistant", "model": "claude-haiku",
                "content": [{"type": "text", "text": IMAGES_REPLY}],
            },
            None,
        ),
    ]
    lines = []
    parent = None
    for number, (kind, message, details) in enumerate(steps):
        entry_id = str(uuid.uuid4())
        entry = {
            **base, "parentUuid": parent, "type": kind, "uuid": entry_id,
            "timestamp": _stamp(started + timedelta(seconds=2 * number)), "message": message,
        }
        if details is not None:
            entry["toolUseResult"] = details
        lines.append(entry)
        parent = entry_id
    (folder / f"{IMAGES_SESSION_ID}.jsonl").write_text(
        "\n".join(json.dumps(line, ensure_ascii=False) for line in lines) + "\n",
        encoding="utf-8",
    )


# The seed must not depend on who runs it: no user or system git config (signing, hooks path...).
_GIT_ENV = {"XDG_CONFIG_HOME": None, "GIT_CONFIG_NOSYSTEM": "1"}
_GIT_CONFIG = [("commit.gpgsign", "false")]


def _git(repo: Path, *args: str) -> str:
    """git through the app's own runner (hooks and filters off). Raises E2EError on failure."""
    try:
        code, out, err = asyncio.run(
            gitinfo.run_git(repo, *args, timeout=30, env=_GIT_ENV, config=_GIT_CONFIG)
        )
    except gitinfo.GitError as exc:
        raise E2EError(f"git {args[0]} falhou ao preparar {repo.name}: {exc}") from exc
    if code != 0:
        raise E2EError(f"git {args[0]} falhou ao preparar {repo.name}: {err.strip()}")
    return out


def _new_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.name", "Pessoa Demo")
    _git(path, "config", "user.email", "demo@example.com")
    return path


def _commit(repo: Path, name: str, message: str, text: str | None = None) -> None:
    target = repo / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text if text is not None else f"{message}\n")
    _git(repo, "add", "--", name)
    _git(repo, "commit", "-q", "-m", message)


def _bare(root: Path, name: str) -> Path:
    remotes = root / "remotes"
    remotes.mkdir(exist_ok=True)
    bare = remotes / f"{name}.git"
    _git(remotes, "init", "-q", "--bare", "-b", "main", str(bare))
    return bare


def _seed_history(project_dir: Path, root: Path) -> None:
    """`api`: 35 commits on main, 2 not pushed, 1 on the remote to pull, branch feat/relatorios.
    `web`: 3 commits and no remote."""
    bare = _bare(root, "historico-api")
    api = _new_repo(project_dir / "api")
    for number in range(1, 34):
        _commit(api, f"rotas/rota{number}.txt", f"Ajustar a rota {number}")
    _git(api, "remote", "add", "origin", str(bare))
    _git(api, "push", "-q", "-u", "origin", "main")
    _git(api, "switch", "-q", "-c", "feat/relatorios")
    _commit(api, "relatorio.txt", "Criar o relatório de vendas", "vendas por dia\n")
    _git(api, "switch", "-q", "main")
    for number in (34, 35):
        _commit(api, f"rotas/rota{number}.txt", f"Ajustar a rota {number}")
    other = root / "remotes" / "historico-outro"
    _git(root / "remotes", "clone", "-q", str(bare), str(other))
    _git(other, "config", "user.name", "Outra Pessoa")
    _git(other, "config", "user.email", "outra@example.com")
    _commit(other, "cabecalho.txt", "Corrigir o cabeçalho no remoto")
    _git(other, "push", "-q", "origin", "main")
    _git(api, "fetch", "-q", "origin")
    web = _new_repo(project_dir / "web")
    for number in range(1, 4):
        _commit(web, f"pagina{number}.html", f"Montar a página {number}")


def _seed_changes(project_dir: Path, root: Path) -> None:
    """One repository (the project folder itself): two modified files and one new one."""
    repo = _new_repo(project_dir)
    _commit(repo, "README.md", "Criar o leia-me", "# Loja\n")
    _commit(repo, "src/carrinho.ts", "Criar o carrinho", "export const total = 0\n")
    (repo / "README.md").write_text("# Loja\n\nComo rodar.\n")
    (repo / "src" / "carrinho.ts").write_text("export const total = 10\n")
    (repo / "src" / "cupom.ts").write_text("export const cupom = 'NATAL'\n")


def _seed_merge(project_dir: Path, root: Path) -> None:
    """One repository. `feat/cupom` conflicts with main in src/frete.ts (with markers);
    `feat/limpeza` deletes docs/antigo.md, which main changed (a conflict without markers, so
    the E2E can mark it resolved without editing files); `feat/docs` merges clean."""
    repo = _new_repo(project_dir)
    _commit(repo, "src/frete.ts", "Criar o frete", "export const frete = 10\n")
    _commit(repo, "docs/antigo.md", "Criar a página antiga", "# Antigo\n")
    _git(repo, "switch", "-q", "-c", "feat/limpeza")
    _git(repo, "rm", "-q", "--", "docs/antigo.md")
    _git(repo, "commit", "-q", "-m", "Apagar a página antiga")
    _git(repo, "switch", "-q", "-c", "feat/cupom", "main")
    _commit(repo, "src/frete.ts", "Dar desconto no frete com cupom", "export const frete = 5\n")
    _git(repo, "switch", "-q", "-c", "feat/docs", "main")
    _commit(repo, "docs/frete.md", "Documentar o frete", "# Frete\n")
    _git(repo, "switch", "-q", "main")
    _commit(repo, "src/frete.ts", "Subir o frete fixo", "export const frete = 12\n")
    _commit(repo, "docs/antigo.md", "Revisar a página antiga", "# Antigo, revisado\n")


def _seed_sync(project_dir: Path, root: Path) -> None:
    """`loja`: 1 commit to send and 1 to pull, no conflict. `site`: a branch never published."""
    bare = _bare(root, "sincronia-loja")
    loja = _new_repo(project_dir / "loja")
    _commit(loja, "README.md", "Criar a loja", "# Loja\n")
    _git(loja, "remote", "add", "origin", str(bare))
    _git(loja, "push", "-q", "-u", "origin", "main")
    other = _new_repo(root / "outro-clone-loja")
    _git(other, "remote", "add", "origin", str(bare))
    _git(other, "fetch", "-q", "origin")
    _git(other, "reset", "-q", "--hard", "origin/main")
    _commit(other, "frete.md", "Documentar o frete", "frete\n")
    _git(other, "push", "-q", "origin", "main")
    _git(loja, "fetch", "-q", "origin")
    _commit(loja, "carrinho.md", "Documentar o carrinho", "carrinho\n")

    site_bare = _bare(root, "sincronia-site")
    site = _new_repo(project_dir / "site")
    _commit(site, "index.html", "Criar o site", "<h1>Loja</h1>\n")
    _git(site, "remote", "add", "origin", str(site_bare))
    _git(site, "push", "-q", "-u", "origin", "main")
    _git(site, "switch", "-q", "-c", "feat/nova")
    _commit(site, "nova.html", "Criar a página nova", "<p>nova</p>\n")


def _seed_branches(project_dir: Path, root: Path) -> None:
    """Three repositories (`api`, `docs`, `web`) and one conversation, to read the Branch line of
    Detalhes: only the first repository shows until the toggle is clicked."""
    for name in ("api", "docs", "web"):
        _commit(_new_repo(project_dir / name), "README.md", f"Criar {name}", f"# {name}\n")
    settings = load_settings()
    cwd = project_dir.resolve()
    _write_conversation(
        _history_folder(settings.claude_projects_dir, cwd), cwd,
        "Confira os ramos dos repositórios", "Os três repositórios estão na main.",
        datetime.now(UTC) - timedelta(hours=3),
    )


GIT_SEEDERS = {
    "history": _seed_history, "changes": _seed_changes, "merge": _seed_merge, "sync": _seed_sync,
    "branches": _seed_branches,
}


def seed_git(root: Path, home: Path, conn, data_dir: Path) -> None:
    for entry in GIT_SCENARIO:
        project_dir = home / "projetos" / entry["slug"]
        if not project_dir.resolve().is_relative_to(root):
            raise E2EError(f"A pasta {project_dir} está fora de {root}; nada foi gravado.")
        project_dir.mkdir(parents=True, exist_ok=True)
        GIT_SEEDERS[entry["git"]](project_dir, root)
        projects.create_project(
            conn, name=entry["name"], path=str(project_dir), color=entry["color"], home=home,
            data_dir=data_dir,
        )


def _seed_images(settings, conn, now: datetime) -> None:
    """The project "Imagens Demo" with the conversation of `IMAGES_TITLE` (see `IMAGES_PROJECT`).
    Old enough to stay out of the top of the lists of recent conversations."""
    project_dir = settings.home_dir / "projetos" / IMAGES_PROJECT["slug"]
    project_dir.mkdir(parents=True, exist_ok=True)
    project = projects.create_project(
        conn, name=IMAGES_PROJECT["name"], path=str(project_dir), color=IMAGES_PROJECT["color"],
        home=settings.home_dir, data_dir=settings.data_dir,
    )
    _write_image_conversation(
        _history_folder(settings.claude_projects_dir, Path(project.path)), Path(project.path),
        now - timedelta(hours=4),
    )


def seed(root: Path) -> None:
    """Create the database, the projects and the conversations of `SCENARIO`, the git
    projects of `GIT_SCENARIO` and the project of `IMAGES_PROJECT`.

    Reads the environment (see `isolated_env`) and refuses to write anything when a folder
    it would use is not inside `root`.
    """
    root = root.resolve()
    settings = load_settings()
    projects_dir = settings.claude_projects_dir
    for label, folder in (
        ("home", settings.home_dir),
        ("dados", settings.data_dir),
        ("conversas", projects_dir),
    ):
        if folder is None or not folder.resolve().is_relative_to(root):
            raise E2EError(f"A pasta de {label} ({folder}) está fora de {root}; nada foi gravado.")

    settings.data_dir.mkdir(parents=True, exist_ok=True)
    db.init_db(settings.db_path)
    now = datetime.now(UTC)
    with closing(db.connect(settings.db_path)) as conn:
        for position, entry in enumerate(SCENARIO):
            project_dir = settings.home_dir / "projetos" / entry["slug"]
            project_dir.mkdir(parents=True, exist_ok=True)
            project = projects.create_project(
                conn, name=entry["name"], path=str(project_dir), color=entry["color"],
                home=settings.home_dir, data_dir=settings.data_dir,
            )
            folder = _history_folder(projects_dir, Path(project.path))
            for index, conversation in enumerate(entry["conversations"]):
                started = now - timedelta(minutes=10 * (position * 3 + index + 1))
                _write_conversation(
                    folder, Path(project.path), conversation["prompt"], conversation["reply"],
                    started, conversation.get("subagents"), conversation.get("filler_turns", 0),
                )
        seed_git(root, settings.home_dir, conn, settings.data_dir)
        _seed_images(settings, conn, now)


def refuse_agent(options: AgentOptions) -> AgentClient:
    """Agent factory of the E2E app: no feature of the test server may start the real agent."""
    raise AgentError("O servidor de E2E não inicia o agente real.")


class RefusingDigestModel:
    """Digest model of the E2E app: the digest agent never reaches the SDK."""

    async def summarize(self, request: DigestRequest) -> dict:
        raise DigestModelError(
            "O servidor de E2E não inicia o agente de resumos.", stop_pass=True
        )


async def refuse_claude_update(argv: list[str], timeout: float) -> CommandResult:
    """`claude update` of the E2E app: never runs the user's binary."""
    return CommandResult(None, "O servidor de E2E não atualiza o Claude.")


def inert_claude_resolver() -> ClaudeCliResolver:
    """A resolver that finds no `claude` on the system: nothing is executed to look for one."""
    return ClaudeCliResolver(
        env={},
        which=lambda name: None,
        run_version=lambda path: None,
        run_update=refuse_claude_update,
    )


async def _no_release() -> ReleaseInfo | None:
    return None


async def _refuse_usage() -> UsageReport:
    raise RuntimeError("O servidor de E2E não consulta o uso da assinatura.")


async def _no_git_fetch(repo: Path, **kwargs: object) -> bool:
    return False


async def _refuse_editor(argv: list[str]) -> None:
    raise FileNotFoundError("O servidor de E2E não abre o editor.")


async def _refuse_picker(initial: Path) -> str | None:
    return None


BOT_ITEM_STATUSES = ("planned", "in_progress", "waiting", "needs_you")
BOT_ITEM_FIELDS = ("bot_id", "title", "status", "description", "done_means", "wait", "question", "session_id")


def mount_bot_item_seed(app: FastAPI) -> None:
    """`POST /api/e2e/bot-items`: a bot's item for the specs to find, made as the bot makes it.

    Only `build_app` calls this, so the real app has no such route. The item goes through the same
    functions `maestro bot item add` and `set` run (`bots.items.add`, `bots.items.set`), as a call
    from the bot's Home Chat, so the notes in the chat, `bots.items_changed`, `bots.item_asked` (for
    Needs you) and the journal come out as in a real write. The middleware of the app already asks
    `/api/` for `X-Maestro` and a write for the Origin of the app.

    With `session_id` the call comes from that chat of the bot (as from a run of an automation) instead of
    from its Home Chat; a conversation that is not a chat of the bot is refused.

    Body: `{bot_id, title, status?: planned|in_progress|waiting|needs_you, description?, done_means?,
    wait?, question?: {text, ask? | asks?}, session_id?}`. `asks` is 1 to 5 decisions, `ask` one; not both. Each is
    `{prompt, options: [{label, detail?}], recommended?, multi?}`.
    Answers `{uid, number}` with 201; a refusal is `detail: {code, message}`.
    """
    from fastapi import HTTPException, Request
    from fastapi.responses import JSONResponse

    from claudio_maestro.bots import chats, items, store
    from claudio_maestro.bots.errors import BotError
    from claudio_maestro.bots.items_store import ASK_QUESTIONS_MAX
    from claudio_maestro.runtime_rpc.methods import METHODS, MethodContext
    from claudio_maestro.runtime_rpc.protocol import RpcError, SessionCaller

    def refuse(status_code: int, code: str, message: str) -> HTTPException:
        return HTTPException(status_code=status_code, detail={"code": code, "message": message})

    def text_of(body: dict, name: str) -> str | None:
        value = body.get(name)
        if value is not None and not isinstance(value, str):
            raise refuse(400, "invalid_argument", f"{name} precisa ser um texto.")
        return value

    @app.post("/api/e2e/bot-items", status_code=201)
    async def seed_bot_item(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise refuse(400, "invalid_argument", "O corpo precisa ser um objeto JSON.")
        unknown = sorted(set(body) - set(BOT_ITEM_FIELDS))
        if unknown:
            raise refuse(400, "invalid_argument", f"Campo que não existe: {', '.join(unknown)}.")
        bot_id, title = text_of(body, "bot_id"), text_of(body, "title")
        description, done_means = text_of(body, "description"), text_of(body, "done_means")
        wait = text_of(body, "wait")
        status = body.get("status", "planned")
        question = body.get("question")
        if not isinstance(status, str) or status not in BOT_ITEM_STATUSES:
            raise refuse(400, "invalid_argument", f"status precisa ser um de: {', '.join(BOT_ITEM_STATUSES)}.")
        if question is not None and (
            not isinstance(question, dict) or not isinstance(question.get("text"), str)
            or not set(question) <= {"text", "ask", "asks"}
        ):
            raise refuse(400, "invalid_argument", "question precisa ser {text, ask? | asks?}.")
        if question is not None and "ask" in question and "asks" in question:
            raise refuse(400, "invalid_argument", "question leva ask ou asks, não os dois.")
        if question is not None and "ask" in question and (
            not isinstance(question["ask"], dict) or not question["ask"]
        ):
            raise refuse(400, "invalid_argument", "ask precisa ser uma decisão {prompt, options}.")
        if question is not None and "asks" in question and (
            not isinstance(question["asks"], list) or not 1 <= len(question["asks"]) <= ASK_QUESTIONS_MAX
        ):
            raise refuse(400, "invalid_argument", f"asks precisa ter de 1 a {ASK_QUESTIONS_MAX} decisões.")
        if wait is not None and status != "waiting":
            raise refuse(400, "invalid_argument", "wait só vale com o status waiting.")
        if question is not None and status != "needs_you":
            raise refuse(400, "invalid_argument", "question só vale com o status needs_you.")
        if not bot_id:
            raise refuse(400, "invalid_argument", "bot_id é obrigatório.")

        service = request.app.state.bots
        db_path = request.app.state.settings.db_path

        def read_bot() -> object:
            with closing(db.connect(db_path)) as conn:
                return store.get_bot(conn, bot_id)

        bot = await asyncio.to_thread(read_bot)
        if bot is None:
            raise refuse(404, "bot_not_found", store.BOT_NOT_FOUND)
        chat_id = text_of(body, "session_id")
        if chat_id is None:
            chat_id = bot.chat_session_id or await chats.ensure_home_chat(service, bot)
        else:
            def chat_of_bot() -> bool:
                with closing(db.connect(db_path)) as conn:
                    return bool(chats.chat_records(conn, bot, chat_id))

            if not await asyncio.to_thread(chat_of_bot):
                raise refuse(404, "session_not_found", "A conversa não é deste bot.")
        context = MethodContext(SessionCaller(chat_id), request.app.state, "e2e-seed", db_path)

        async def call(method: str, **params: object) -> dict:
            try:
                return await METHODS[method](context, params)
            except RpcError as error:
                code = 404 if error.code in ("bot_not_found", "not_found") else (
                    409 if error.code in ("item_closed", "item_changed", "bots_disabled", "bot_paused") else 400
                )
                raise refuse(code, error.code, error.message) from None

        # What the move needs is checked before the item is made, so a refusal leaves nothing behind.
        # One decision (`ask`) or several (`asks`), as the `--ask` flags of the bot give them.
        asks = ([question["ask"]] if "ask" in question else question.get("asks")) if question else None
        try:
            if status == "waiting":
                items._wait_text(wait)
            elif status == "needs_you":
                items._check_set_input(
                    title=None, description=None, done_means=None, target="needs_you",
                    comment=question["text"] if question else None, files=None,
                    asks=asks, note=None, reason=None,
                )
        except BotError as error:
            raise refuse(400, error.code, error.message) from None

        # An item is born Planned or In progress; Waiting and Needs you are moves of an item that exists.
        added = await call(
            "bots.items.add", title=title or "", description=description, doneMeans=done_means,
            status="in-progress" if status == "in_progress" else None,
        )
        number = added["item"]["number"]
        if status == "waiting":
            await call("bots.items.set", id=number, status="waiting", note=wait)
        elif status == "needs_you":
            await call(
                "bots.items.set", id=number, status="needs-you",
                comment=question["text"] if question else None, asks=asks,
            )
        return JSONResponse({"uid": added["item"]["uid"], "number": number}, status_code=201)


BOT_HELPER_FIELDS = ("sessionId", "folder", "title", "spec")


def mount_bot_helper_seed(app: FastAPI) -> None:
    """`POST /api/e2e/bot-helper`: a helper (worker) started by a conversation of a bot, for the specs.

    Only `build_app` calls this, so the real app has no such route. The call is the one `maestro orchestration
    worker-start` makes (`orchestration.workerStart`) with that conversation as the caller. Refuses (403) unless the
    database is the throwaway one (`require_e2e_database`); the conversation has to be one of a bot.

    Body: `{sessionId, folder, title, spec}` (`folder` is the folder of a registered project). Answers what
    `worker-start` answers.
    """
    from fastapi import HTTPException, Request

    from claudio_maestro.runtime_rpc.methods import METHODS, MethodContext
    from claudio_maestro.runtime_rpc.protocol import RpcError, SessionCaller

    def refuse(status_code: int, code: str, message: str) -> HTTPException:
        return HTTPException(status_code=status_code, detail={"code": code, "message": message})

    @app.post("/api/e2e/bot-helper", status_code=201)
    async def seed_bot_helper(request: Request) -> dict:
        db_path = request.app.state.settings.db_path
        require_e2e_database(db_path)
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict) or set(body) != set(BOT_HELPER_FIELDS) or not all(
            isinstance(value, str) and value for value in body.values()
        ):
            raise refuse(400, "invalid_argument", f"O corpo precisa ser {{{', '.join(BOT_HELPER_FIELDS)}}}.")

        def of_a_bot() -> bool:
            with closing(db.connect(db_path)) as conn:
                return conn.execute(
                    "SELECT 1 FROM sessions s JOIN bots b ON b.project_id = s.project_id WHERE s.session_id = ?",
                    (body["sessionId"],),
                ).fetchone() is not None

        if not await asyncio.to_thread(of_a_bot):
            raise refuse(404, "session_not_found", "A conversa não é de um bot.")
        context = MethodContext(SessionCaller(body["sessionId"]), request.app.state, "e2e-seed", db_path)
        try:
            return await METHODS["orchestration.workerStart"](context, {
                "spec": body["spec"], "task_title": body["title"], "worktree": body["folder"], "agent": "claude", "timeout_ms": 5000,
            })
        except RpcError as error:
            raise refuse(400, error.code, error.message) from None


AUTOMATION_CHAT_FIELDS = ("sessionId", "kind", "id", "payload", "text")
AUTOMATION_CHAT_KINDS = ("card", "note")


def mount_automation_chat_seed(app: FastAPI) -> None:
    """`POST /api/e2e/automation-chat`: a line of an automation in a conversation, for the specs to find.

    Only `build_app` calls this, so the real app has no such route. The line goes through the same
    functions the engine uses to write one (`SessionManager.add_automation_card` and
    `add_automation_note`): it is saved with the conversation (it comes back on a reload) and shown in
    the live one. The middleware of the app already asks `/api/` for `X-Maestro` and a write for the
    Origin of the app.

    Body: `{sessionId, kind: "card"|"note", id, payload, text}`. `id` is the id of the card (the line
    is `automation-card:<id>`); for a note the line is `automation-result:<payload.runId>`, so `id` only
    has to be a text. Answers `{ok: true}`; a refusal is `detail: {code, message}`.
    """
    from fastapi import HTTPException, Request

    from claudio_maestro.sessions import SessionNotFoundError

    def refuse(status_code: int, code: str, message: str) -> HTTPException:
        return HTTPException(status_code=status_code, detail={"code": code, "message": message})

    @app.post("/api/e2e/automation-chat")
    async def seed_automation_chat(request: Request) -> dict:
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise refuse(400, "invalid_argument", "O corpo precisa ser um objeto JSON.")
        unknown = sorted(set(body) - set(AUTOMATION_CHAT_FIELDS))
        if unknown:
            raise refuse(400, "invalid_argument", f"Campo que não existe: {', '.join(unknown)}.")
        session_id, kind, line_id = body.get("sessionId"), body.get("kind"), body.get("id")
        payload, text = body.get("payload"), body.get("text")
        if not isinstance(session_id, str) or not session_id:
            raise refuse(400, "invalid_argument", "sessionId é obrigatório.")
        if kind not in AUTOMATION_CHAT_KINDS:
            raise refuse(400, "invalid_argument", f"kind precisa ser um de: {', '.join(AUTOMATION_CHAT_KINDS)}.")
        if not isinstance(line_id, str) or not line_id:
            raise refuse(400, "invalid_argument", "id é obrigatório.")
        if not isinstance(payload, dict):
            raise refuse(400, "invalid_argument", "payload precisa ser um objeto.")
        if not isinstance(text, str):
            raise refuse(400, "invalid_argument", "text precisa ser um texto.")
        if kind == "note" and not isinstance(payload.get("runId"), str):
            raise refuse(400, "invalid_argument", "A nota precisa de payload.runId.")

        sessions = request.app.state.sessions
        try:
            await asyncio.to_thread(sessions.find_record, session_id)
        except SessionNotFoundError:
            raise refuse(404, "session_not_found", "A conversa não existe.") from None
        if kind == "card":
            sessions.add_automation_card(session_id, line_id, payload, text)
        else:
            sessions.add_automation_note(session_id, payload, text)
        return {"ok": True}


def require_e2e_database(
    database: Path, env: Mapping[str, str] | None = None, tmp: Path | None = None,
) -> None:
    """Refuse (403 `not_e2e_database`) unless `database` is the `maestro.db` of the throwaway layout `isolated_env`
    makes: `<root>/data/maestro.db`, with the home and the Claude folder of the same `<root>`, and `<root>` is a
    `maestro-e2e-*` folder straight inside the temporary folder (`tmp`, by default the system's), as `main` makes it,
    judged after the links are resolved. The seed routes that
    write straight to the database call this first, so a server that was not started by this script, or whose
    environment points elsewhere, never has them write to the real data (the same refusal as `e2eDatabase` in
    `frontend/e2e/e2e-database.ts`)."""
    from fastapi import HTTPException

    env = os.environ if env is None else env
    try:
        data = Path(env["MAESTRO_DATA_DIR"]).resolve()
        root = data.parent
        inside = (
            root.name.startswith("maestro-e2e-")
            and root.parent == Path(tempfile.gettempdir() if tmp is None else tmp).resolve()
            and data.name == "data"
            and Path(database).resolve() == data / "maestro.db"
            and Path(env["MAESTRO_HOME"]).resolve() == root / "home"
            and Path(env["CLAUDE_CONFIG_DIR"]).resolve() == root / "claude-config"
        )
    except (KeyError, OSError, RuntimeError):
        inside = False
    if not inside:
        raise HTTPException(status_code=403, detail={
            "code": "not_e2e_database",
            "message": "O banco não é o do servidor de E2E; recuso gravar.",
        })


ROUTINE_SEED_KINDS = ("look", "tidy")


def mount_bot_routines_seed(app: FastAPI) -> None:
    """The seeds of the screens of the routines of a bot (Suggestions, Look around, memory tidy-up), for the specs.

    Only `build_app` calls this, so the real app has no such routes. The middleware of the app already asks
    `/api/` for `X-Maestro` and a write for the Origin of the app, and each route refuses (403) unless the database
    is the throwaway one (`require_e2e_database`). A refusal is `detail: {code, message}`.

    - `POST /api/e2e/bot-suggestions` `{botId, suggestions: [{title, why, ask, link?}]}`: a look that began, made its
      suggestions as the bot does (`bots.suggestions.suggest`) and ended well (`end_look`). `{sessionId, ids}`.
    - `POST /api/e2e/bot-routine-failure` `{botId, kind: "look"|"tidy", code}`: a run of the routine that is over, with
      the code and the text of its failure (`look_texts.LOOK_FAILURES`, `tidy_texts.TIDY_FAILURES`). `{ok: true}`.
    - `POST /api/e2e/bot-tidy-last` `{botId, before: [lines], after: [lines], summary, chats, tookMs}`: the MEMORY.md
      `before`, then `after` written as a tidy-up writes it (`BotService.write_tidied_memory`: the History row of
      the author `tidy-up` and the records, in one transaction with the file), `tidy_last` of the bot with that row,
      and the note of the tidy-up in the Home Chat, as a run that applied leaves them. `{rowId}`.
    """
    from fastapi import HTTPException, Request

    from claudio_maestro.bots import (
        chats,
        look_texts,
        memory,
        store,
        suggestions,
        tidy_draft,
        tidy_runner,
        tidy_texts,
    )
    from claudio_maestro.bots import routines_store as routines
    from claudio_maestro.bots.errors import BotError

    def refuse(status_code: int, code: str, message: str) -> HTTPException:
        return HTTPException(status_code=status_code, detail={"code": code, "message": message})

    def of_bot(error: BotError) -> HTTPException:
        code = 404 if error.code in ("bot_not_found", "not_found") else (409 if error.code == "bots_disabled" else 400)
        return refuse(code, error.code, error.message)

    async def read_body(request: Request, fields: tuple[str, ...]) -> dict:
        require_e2e_database(request.app.state.settings.db_path)
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise refuse(400, "invalid_argument", "O corpo precisa ser um objeto JSON.")
        unknown = sorted(set(body) - set(fields))
        if unknown:
            raise refuse(400, "invalid_argument", f"Campo que não existe: {', '.join(unknown)}.")
        bot_id = body.get("botId")
        if not isinstance(bot_id, str) or not bot_id:
            raise refuse(400, "invalid_argument", "botId é obrigatório.")
        return body

    async def read_bot(request: Request, bot_id: str) -> store.Bot:
        service, db_path = request.app.state.bots, request.app.state.settings.db_path

        def read() -> store.Bot | None:
            with closing(db.connect(db_path)) as conn:
                return store.get_bot(conn, bot_id)

        try:
            service.require_enabled()
        except BotError as error:
            raise of_bot(error) from None
        bot = await asyncio.to_thread(read)
        if bot is None:
            raise refuse(404, "bot_not_found", store.BOT_NOT_FOUND)
        return bot

    @app.post("/api/e2e/bot-suggestions")
    async def seed_suggestions(request: Request) -> dict:
        body = await read_body(request, ("botId", "suggestions"))
        made = body.get("suggestions")
        if not isinstance(made, list) or not all(
            isinstance(one, dict) and set(one) <= {"title", "why", "ask", "link"} for one in made
        ):
            raise refuse(400, "invalid_argument", "suggestions precisa ser uma lista de {title, why, ask, link?}.")
        if len(made) > suggestions.PER_RUN:
            raise refuse(400, "invalid_argument", f"Um look faz no máximo {suggestions.PER_RUN} sugestões.")
        bot = await read_bot(request, body["botId"])
        service, db_path = request.app.state.bots, request.app.state.settings.db_path
        try:  # what a look would refuse is refused before anything is made (no conversation is left behind)
            checked = [suggestions._checked(one.get("title"), one.get("why"), one.get("ask"), one.get("link")) for one in made]
        except BotError as error:
            raise of_bot(error) from None
        if len({suggestions.key(title, link) for title, _, _, link in checked}) != len(checked):
            raise refuse(400, "invalid_argument", look_texts.SUGGEST_REPEATED)

        def write() -> tuple[str, list[str]]:
            now = int(service.clock() * 1000)
            with closing(db.connect(db_path)) as conn, db.transaction(conn):
                record = chats.create_background_session(service, conn, bot, "look", look_texts.LOOK_SESSION_TITLE)
                run_id = routines.begin_background_run(conn, bot.id, "look", record.session_id, scheduled=False, now=now)
                ids = [
                    suggestions.suggest(conn, record.session_id, title, why, ask, link, now)["suggestion"]["id"]
                    for title, why, ask, link in checked
                ]
                routines.end_background_run(conn, run_id, now=now)
                suggestions.end_look(conn, bot.id, record.session_id, ok=True, now=now)
            return record.session_id, ids

        try:
            session_id, ids = await asyncio.to_thread(write)
        except BotError as error:
            raise of_bot(error) from None
        service.changed()
        try:  # a look lets its conversation go when it ends
            await request.app.state.sessions.close_silently(session_id)
        except Exception:
            pass
        return {"sessionId": session_id, "ids": ids}

    @app.post("/api/e2e/bot-routine-failure")
    async def seed_routine_failure(request: Request) -> dict:
        body = await read_body(request, ("botId", "kind", "code"))
        kind, code = body.get("kind"), body.get("code")
        if kind not in ROUTINE_SEED_KINDS:
            raise refuse(400, "invalid_argument", f"kind precisa ser um de: {', '.join(ROUTINE_SEED_KINDS)}.")
        failures = look_texts.LOOK_FAILURES if kind == "look" else tidy_texts.TIDY_FAILURES
        if code not in failures:
            raise refuse(400, "invalid_argument", f"code precisa ser um de: {', '.join(failures)}.")
        bot = await read_bot(request, body["botId"])
        service, db_path = request.app.state.bots, request.app.state.settings.db_path
        text = failures[code].format(minutes=10, max=memory.CAP)
        title = look_texts.LOOK_SESSION_TITLE if kind == "look" else tidy_texts.TIDY_SESSION_TITLE

        def write() -> None:
            now = int(service.clock() * 1000)
            with closing(db.connect(db_path)) as conn, db.transaction(conn):
                record = chats.create_background_session(service, conn, bot, kind, title)
                run_id = routines.begin_background_run(conn, bot.id, kind, record.session_id, scheduled=False, now=now)
                routines.end_background_run(conn, run_id, now=now, error=text, error_code=code)

        await asyncio.to_thread(write)
        service.changed()
        return {"ok": True}

    @app.post("/api/e2e/bot-tidy-last")
    async def seed_tidy_last(request: Request) -> dict:
        body = await read_body(request, ("botId", "before", "after", "summary", "chats", "tookMs"))
        before, after, summary = body.get("before"), body.get("after"), body.get("summary")
        for name, lines in (("before", before), ("after", after)):
            if not isinstance(lines, list) or not all(isinstance(line, str) for line in lines):
                raise refuse(400, "invalid_argument", f"{name} precisa ser uma lista de linhas.")
        if not isinstance(summary, dict) or not set(summary) <= {"learned", "replaced", "filed", "moved", "merged"}:
            raise refuse(400, "invalid_argument", "summary precisa ser {learned, replaced, filed, moved, merged}.")
        summary = {"learned": [], "replaced": [], "filed": [], "moved": 0, "merged": 0, **summary}
        for name in ("chats", "tookMs"):
            if type(body.get(name)) is not int or body[name] < 0:
                raise refuse(400, "invalid_argument", f"{name} precisa ser um número inteiro.")
        before_text, after_text = "\n".join(before) + "\n", "\n".join(after) + "\n"
        found = memory.diff(before_text, after_text)
        if not found.added and not found.removed:
            raise refuse(400, "invalid_argument", "before e after não mudam nenhum fato.")
        bot = await read_bot(request, body["botId"])
        service, db_path = request.app.state.bots, request.app.state.settings.db_path
        chat_id = bot.chat_session_id or await chats.ensure_home_chat(service, bot)
        changes = tidy_draft.change_count(summary)

        def write() -> int | None:
            home = service.home_of(bot)
            with service.memory_lock(bot.id):
                memory._write_atomic(home / "MEMORY.md", before_text)
                with closing(db.connect(db_path)) as conn, db.transaction(conn):
                    conn.execute("UPDATE bots SET memory_snapshot = ? WHERE id = ?", (before_text, bot.id))
                row_id = service.write_tidied_memory(bot, home, before_text, after_text, ["MEMORY.md"])
                with closing(db.connect(db_path)) as conn, db.transaction(conn):
                    routines.set_tidy_state(conn, bot.id, tidy_last={
                        "at": int(service.clock() * 1000), "tookMs": body["tookMs"], "chats": body["chats"],
                        "rowId": row_id, **summary,
                    })
            return row_id

        try:
            row_id = await asyncio.to_thread(write)
        except BotError as error:
            raise of_bot(error) from None
        tidy_runner.note_tidied(request.app.state.sessions, chat_id, bot.id, changes)
        service.changed()
        return {"rowId": row_id}


def mount_github_fixture(app: FastAPI) -> None:
    """Keep every call, including a read by a background task, inside this test process."""
    from contextlib import asynccontextmanager
    from unittest.mock import patch

    from fastapi import HTTPException, Request

    from claudio_maestro.github import gh, signin

    state = "signed-out"
    lifespan = app.router.lifespan_context

    async def fake(args, stdin=None, *, before_spawn=None):
        if before_spawn is not None:
            before_spawn()
        if args == ["auth", "token"]:
            return {
                "signed-out": gh.GhResult(1, stderr="not logged in"),
                "missing": gh.GhResult(missing=True),
                "unread": gh.GhResult(timed_out=True),
                "signed-in": gh.GhResult(0, stdout="present"),
            }[state]
        if args == ["api", "user", "--jq", ".login"] and state == "signed-in":
            return gh.GhResult(0, stdout="ana-demo")
        return gh.GhResult(1)

    @asynccontextmanager
    async def isolated(application):
        with (
            patch.object(gh, "_run_once", fake),
            patch.object(gh, "_budget", None),
            patch.object(signin, "_status_cache", None),
            patch.object(signin, "_login_cache", None),
        ):
            async with lifespan(application) as resources:
                yield resources

    app.router.lifespan_context = isolated

    @app.post("/api/e2e/github")
    async def seed_github(request: Request) -> dict:
        nonlocal state
        require_e2e_database(request.app.state.settings.db_path)
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict) or body.get("status") not in ("signed-in", "signed-out", "missing", "unread"):
            raise HTTPException(status_code=400, detail="Estado do GitHub inválido.")
        state = body["status"]
        return {"status": await signin.status(refresh=True)}


# Words in a message that make the fake agent play something else than the plain answer. The answers it gives never
# repeat them: what a run says is sent to the Home Chat of its bot, which must not play them again.
E2E_PERMISSION = "[e2e:permissao]"
E2E_TWO_PERMISSIONS = "[e2e:duas-permissoes]"
E2E_FAILURE = "[e2e:falha]"


def round_client(options: AgentOptions, fallback) -> AgentClient:
    """A fake client that also asks for permission (one request, or two at once) when the
    message says so (or dies in the middle of it); anything else goes to `fallback(content)`."""
    from claudio_maestro.agent import fake

    class TwoPermissions:
        def __init__(self, *calls: tuple[str, dict]) -> None:
            self.calls = calls

    class Client(fake.FakeAgentClient):
        async def _run_steps(self, steps: list) -> None:
            for step in steps:
                if isinstance(step, TwoPermissions):
                    await asyncio.gather(*(
                        self.options.can_use_tool(name, data, fake.ToolPermissionContext(
                            suggestions=[], tool_use_id=fake.new_tool_use_id(), display_name=name,
                        ))
                        for name, data in step.calls
                    ))
                    continue
                await super()._run_steps([step])
                if isinstance(step, fake.FailStep):
                    return

    def script(content) -> list:
        text = content if isinstance(content, str) else " ".join(
            str(block.get("text", "")) for block in content if isinstance(block, dict)
        )
        session_id = options.session_id
        if E2E_TWO_PERMISSIONS in text:
            return [
                fake.init_message(session_id), fake.status_message(session_id),
                TwoPermissions(("Bash", {"command": "echo primeiro"}), ("Bash", {"command": "echo segundo"})),
                *fake.response_messages(session_id, [fake.TextBlock(text="Os dois comandos rodaram.")]),
                fake.result_message(session_id, result="Os dois comandos rodaram."),
            ]
        if E2E_PERMISSION in text:
            return fake.tool_turn(
                session_id, tool_name="Bash", tool_input={"command": "rm -rf build"}, ask_permission=True,
                final_text="Comando conferido.",
            )
        if E2E_FAILURE in text:  # the process dies in the middle of the turn: the conversation stops with an error
            return [fake.init_message(session_id), fake.status_message(session_id), fake.FailStep("Falha simulada.")]
        return fallback(content)

    return Client(options, script=script)


def build_app(port: int) -> FastAPI:
    """The app on top of the real frontend build, with every way out switched off.

    Needs the environment of `isolated_env` already applied. `cli.main` is not used because
    it builds the app with the real agent (model refresh, command catalog, agentd, plan sweep,
    digest model, `claude` resolver). Every `create_app` parameter is listed here on purpose:
    `settings` (None: read from the isolated environment), `agent_factory`, `history_exists`,
    `rename_session`, `list_sessions`, `get_session_messages`, `read_tool_results` and
    `session_file` (None: the SDK's file readers, which only read the isolated folders),
    `spawn_editor`, `pick_folder`, `digest_model`, `fetch_release`, `fetch_usage`, `git_fetch`
    and `claude_cli` (refusals or inert fakes), `refresh_models`, `plan_sweep` and `agentd`
    (off), `ports` and `frontend_dir` (this server), `restart` (None: no restart or update
    button), `run_mode` (fixed, reads nothing from the system) and `self_updater` (None: the
    real one, which with `restart=None` refuses before running anything).

    """
    from claudio_maestro.agent.fake import FakeAgentClient, model_switch_turn, text_turn
    from claudio_maestro.app import create_app
    from claudio_maestro.commands import NO_HOOKS
    from claudio_maestro.sessions import provider_factory

    clients: list[FakeAgentClient] = []

    def chat_agent(options: AgentOptions) -> AgentClient:
        # Conversations that append to the system prompt (without a project) and read-only
        # command probes use the fake. Ordinary conversations retain the refusal that the
        # existing specs exercise.
        # The helper a bot's conversation started (`POST /api/e2e/bot-helper`) has no system prompt of its own either.
        if not options.system_prompt_append and options.settings != NO_HOOKS and not is_helper(options.session_id):
            return refuse_agent(options)
        # A message that asks to simulate a model swap gets that turn (see `model_switch_turn`).
        client = round_client(
            options, lambda content: (
                model_switch_turn(options.session_id, content)
                or text_turn(options.session_id, f"Resposta de teste: {content}")
            )
        )
        clients.append(client)
        return client

    def is_helper(session_id: str) -> bool:
        with closing(db.connect(load_settings().db_path)) as conn:
            return conn.execute(
                "SELECT 1 FROM orch_dispatches d JOIN orch_runs r ON r.id = d.run_id"
                " JOIN sessions c ON c.session_id = r.coordinator_session_id JOIN bots b ON b.project_id = c.project_id"
                " WHERE d.assignee_session_id = ?",
                (session_id,),
            ).fetchone() is not None

    chat_enabled = os.environ.get("MAESTRO_E2E_CHAT") == "1"

    def isolated_agent(options: AgentOptions) -> AgentClient:
        # Codex may run only the fixture installed in the temporary root.
        if options.provider == "codex":
            return provider_factory(refuse_agent)(options)
        return chat_agent(options) if chat_enabled else refuse_agent(options)

    factory = isolated_agent if Path(os.environ["MAESTRO_CODEX_CLI"]).is_file() else (
        chat_agent if chat_enabled else refuse_agent
    )
    app = create_app(
        agent_factory=factory,
        rename_session=(lambda *args: None) if chat_enabled else None,
        history_exists=(lambda sid, cwd: any(c.options.session_id == sid and c.sent for c in clients)) if chat_enabled else None,
        spawn_editor=_refuse_editor,
        pick_folder=_refuse_picker,
        refresh_models=False,
        plan_sweep=False,
        digest_model=RefusingDigestModel(),
        ports=app_ports(port),
        frontend_dir=cli.FRONTEND_DIR / "dist",
        agentd=False,
        fetch_release=_no_release,
        git_fetch=_no_git_fetch,
        fetch_usage=_refuse_usage,
        restart=None,
        run_mode=RunMode("unknown"),
        claude_cli=inert_claude_resolver(),
        fetch_codex_version=lambda: "0.173.0",
    )
    mount_bot_item_seed(app)
    mount_automation_chat_seed(app)
    mount_bot_helper_seed(app)
    mount_bot_routines_seed(app)
    mount_github_fixture(app)
    return app


def stop_on_sigterm() -> None:
    """Make SIGTERM unwind like SIGINT: uvicorn re-raises the signal after its shutdown, and
    the default action would skip the cleanup of the temporary folder."""

    def handler(signum: int, frame: object) -> None:
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, handler)


def restrict_git_remotes() -> None:
    """The E2E remotes are folders inside the temporary root: allow only the file transport.

    https and ssh stay off, so nothing the tests do can reach a real remote.
    """
    gitinfo.FETCH_ALLOWED_PROTOCOLS = ("file",)


def serve(port: int) -> None:
    """Run uvicorn on 127.0.0.1 until it stops (SIGINT or SIGTERM). No restart."""
    import uvicorn

    try:
        restrict_git_remotes()
        if not cli.port_available(port):
            raise E2EError(f"A porta {port} já está em uso. Escolha outra em MAESTRO_E2E_PORT.")
        config = uvicorn.Config(
            build_app(port), host=cli.HOST, port=port, loop="asyncio",
            timeout_graceful_shutdown=cli.GRACEFUL_SHUTDOWN_SECONDS,
        )
        print(f"Servidor de E2E em http://localhost:{port}", flush=True)
        uvicorn.Server(config).run()
    except KeyboardInterrupt:
        # SIGINT/SIGTERM: uvicorn re-raises the signal after its shutdown, and one that arrives
        # while the app is being built lands here too.
        pass


def main() -> int:
    try:
        check_same_checkout()
        port = e2e_port(os.environ)
    except E2EError as exc:
        print(f"e2e_server: {exc}", file=sys.stderr)
        return 1
    try:
        # Build with the real environment (pnpm needs its own HOME and caches), then isolate.
        if cli.needs_build(cli.FRONTEND_DIR):
            print("Compilando o frontend...", flush=True)
            cli.build_frontend(cli.FRONTEND_DIR)
    except cli.CliError as exc:
        print(f"e2e_server: {exc}", file=sys.stderr)
        return 1
    root = Path(tempfile.mkdtemp(prefix="maestro-e2e-")).resolve()
    try:
        stop_on_sigterm()  # before the seed, so a SIGTERM while seeding still cleans `root`
        env = isolated_env(os.environ, root, port)
        os.environ.clear()
        os.environ.update(env)
        install_codex_fixture(Path(env["MAESTRO_CODEX_CLI"]))
        seed(root)
        serve(port)
        return 0
    except E2EError as exc:
        print(f"e2e_server: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 1
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
