"""Tests for scripts/e2e_server.py: the throwaway backend the E2E suite runs against."""

import asyncio
import importlib.util
import json
import os
import re
import signal
import subprocess
import tempfile
import time
from contextlib import closing
from pathlib import Path

import pytest
from claude_agent_sdk import list_sessions
from fastapi.testclient import TestClient
from git_helpers import GIT_ENV, git

from claudio_maestro import db, gitinfo, history, projects
from claudio_maestro.agent.base import AgentError, AgentOptions
from claudio_maestro.claudecli import ClaudeCliUnavailable
from claudio_maestro.config import load_settings
from claudio_maestro.digest.model import DigestModelError, DigestRequest

# The suite stubs these file lookups for every test; read before the stubs are applied.
REAL_FILE_LOOKUPS = {
    name: getattr(history, name)
    for name in ("sdk_session_file", "sdk_session_file_mtime", "sdk_session_file_exists")
}

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "e2e_server.py"
_spec = importlib.util.spec_from_file_location("e2e_server_script", SCRIPT)
e2e = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(e2e)


def apply_env(monkeypatch: pytest.MonkeyPatch, env: dict[str, str]) -> None:
    for key, value in env.items():
        monkeypatch.setenv(key, value)


# e2e_port --------------------------------------------------------------------


def test_port_defaults_to_6620():
    assert e2e.e2e_port({}) == 6620


def test_port_can_be_overridden():
    assert e2e.e2e_port({"MAESTRO_E2E_PORT": "6633"}) == 6633


@pytest.mark.parametrize("port", ["6660", "6600", "6610"])
def test_port_refuses_service_and_preview_ports(port):
    with pytest.raises(e2e.E2EError, match="serviços"):
        e2e.e2e_port({"MAESTRO_E2E_PORT": port})


@pytest.mark.parametrize("port", ["6667", "80", "abc", "70000"])
def test_port_refuses_blocked_or_invalid_ports(port):
    with pytest.raises(e2e.E2EError):
        e2e.e2e_port({"MAESTRO_E2E_PORT": port})


# isolated_env ----------------------------------------------------------------


def test_isolated_env_points_everything_inside_root(tmp_path):
    env = e2e.isolated_env({}, tmp_path, 6620)

    for key in ("HOME", "MAESTRO_HOME", "MAESTRO_DATA_DIR", "CLAUDE_CONFIG_DIR",
                "CODEX_HOME", "MAESTRO_CODEX_CLI"):
        assert Path(env[key]).is_relative_to(tmp_path), key
    assert env["MAESTRO_PORT"] == "6620"


def test_isolated_env_drops_inherited_variables(tmp_path):
    base = {
        "PATH": "/usr/bin",
        "MAESTRO_PREVIEW_PORT": "6610",
        "MAESTRO_DEV_PORT": "6600",
        "MAESTRO_RUN_MODE": "systemd",
        "MAESTRO_HOME": "/home/real",
        "CLAUDE_CODE_ENTRYPOINT": "cli",
        "CLAUDECODE": "1",
        "CODEX_HOME": "/host-codex",
        "MAESTRO_CODEX_CLI": "/host-codex/bin/codex",
        "OPENAI_API_KEY": "sentinel",
    }

    env = e2e.isolated_env(base, tmp_path, 6620)

    assert env["PATH"] == "/usr/bin"
    for dropped in ("MAESTRO_PREVIEW_PORT", "MAESTRO_DEV_PORT", "MAESTRO_RUN_MODE",
                    "CLAUDE_CODE_ENTRYPOINT", "CLAUDECODE", "OPENAI_API_KEY"):
        assert dropped not in env
    assert env["MAESTRO_HOME"] != "/home/real"
    assert env["CODEX_HOME"] != "/host-codex"
    assert env["MAESTRO_CODEX_CLI"] != "/host-codex/bin/codex"


def test_isolated_env_keeps_the_git_config_of_whoever_runs_it_out(tmp_path):
    base = {
        "XDG_CONFIG_HOME": "/home/real/.config",
        "GIT_CONFIG_GLOBAL": "/home/real/.gitconfig",
        "GIT_CONFIG_SYSTEM": "/etc/real-gitconfig",
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "core.hooksPath",
        "GIT_CONFIG_VALUE_0": "/home/real/hooks",
        "GIT_AUTHOR_NAME": "Real",
    }

    env = e2e.isolated_env(base, tmp_path, 6620)

    assert "XDG_CONFIG_HOME" not in env
    # Only for git run straight from the process: run_git drops GIT_* variables, so the server's
    # git still reads /etc/gitconfig. The personal config is out because of HOME and XDG above.
    assert env["GIT_CONFIG_NOSYSTEM"] == "1"
    for dropped in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0"):
        assert dropped not in env
    # The global config git reads then is the one in the fake HOME, which does not exist.
    assert Path(env["HOME"]).is_relative_to(tmp_path)


def test_isolated_env_turns_off_outside_work(tmp_path):
    env = e2e.isolated_env({}, tmp_path, 6620)
    assert 'MAESTRO_WORK_DISPATCHER' not in env
    assert env['MAESTRO_REMOTE_RECONNECT'] == '0'

    assert env["MAESTRO_AGENTD"] == "0"
    assert env["MAESTRO_UPDATE_CHECK"] == "0"
    assert env["MAESTRO_USAGE_CHECK"] == "0"
    assert env["MAESTRO_CLAUDE_CHECK"] == "0"


# seed --------------------------------------------------------------------------


def test_seed_registers_the_scenario_projects(tmp_path, monkeypatch):
    apply_env(monkeypatch, e2e.isolated_env({}, tmp_path, 6620))

    e2e.seed(tmp_path)

    with closing(db.connect(load_settings().db_path)) as conn:
        registered = projects.list_projects(conn)
    assert [p.name for p in registered] == [
        p["name"] for p in (*e2e.SCENARIO, *e2e.GIT_SCENARIO, e2e.IMAGES_PROJECT)
    ]
    assert all(Path(p.path).is_dir() for p in registered)
    assert all(Path(p.path).is_relative_to(tmp_path) for p in registered)


def _seeded(tmp_path, monkeypatch) -> Path:
    """Seed in an isolated environment; returns the fake HOME, where the projects are."""
    apply_env(monkeypatch, e2e.isolated_env({}, tmp_path, 6620))
    e2e.seed(tmp_path)
    return Path(os.environ["MAESTRO_HOME"]).resolve()


def test_seed_creates_the_history_project(tmp_path, monkeypatch):
    home = _seeded(tmp_path, monkeypatch)
    api = home / "projetos" / "historico-demo" / "api"
    log = git(api, "log", "--format=%s", "main").splitlines()
    assert len(log) == 35 and log[0] == "Ajustar a rota 35"
    assert git(api, "rev-list", "--left-right", "--count", "main...origin/main").split() == ["2", "1"]
    assert set(git(api, "branch", "--format=%(refname:short)").split()) == {"main", "feat/relatorios"}
    assert (home / "projetos" / "historico-demo" / "web" / ".git").is_dir()
    for path in (api, tmp_path / "remotes"):
        assert path.resolve().is_relative_to(tmp_path.resolve())


def test_seed_creates_the_changes_project(tmp_path, monkeypatch):
    home = _seeded(tmp_path, monkeypatch)
    repo = home / "projetos" / "alteracoes-demo"
    status = git(repo, "status", "--porcelain=v1", "--untracked-files=all")
    assert sorted(status.splitlines()) == sorted([" M src/carrinho.ts", "?? src/cupom.ts", " M README.md"])
    assert git(repo, "config", "user.email").strip() == "demo@example.com"


def test_seed_creates_the_sync_project(tmp_path, monkeypatch):
    home = _seeded(tmp_path, monkeypatch)
    loja = home / "projetos" / "sincronia-demo" / "loja"
    assert git(loja, "rev-list", "--left-right", "--count", "main...origin/main").split() == ["1", "1"]
    site = home / "projetos" / "sincronia-demo" / "site"
    assert git(site, "symbolic-ref", "--short", "HEAD").strip() == "feat/nova"
    assert subprocess.run(["git", "-C", str(site), "rev-parse", "@{upstream}"], capture_output=True, env=GIT_ENV).returncode != 0
    for path in (loja, site):
        url = git(path, "remote", "get-url", "origin").strip()
        assert Path(url).resolve().is_relative_to(tmp_path.resolve())


def test_seed_creates_the_branches_project_with_three_repositories_and_a_conversation(tmp_path, monkeypatch):
    home = _seeded(tmp_path, monkeypatch)
    project = home / "projetos" / "ramos-demo"
    for name in ("api", "docs", "web"):
        assert git(project / name, "symbolic-ref", "--short", "HEAD").strip() == "main"
    folder = load_settings().claude_projects_dir / re.sub(r"[^a-zA-Z0-9]", "-", str(project.resolve()))
    assert len(list(folder.glob("*.jsonl"))) == 1


def test_seed_creates_the_merge_project(tmp_path, monkeypatch):
    home = _seeded(tmp_path, monkeypatch)
    repo = home / "projetos" / "merge-demo"
    branches = git(repo, "branch", "--format=%(refname:short)").split()
    assert set(branches) == {"main", "feat/cupom", "feat/docs", "feat/limpeza"}
    assert git(repo, "status", "--porcelain=v1") == ""

    def merge_tree(other: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", "-C", str(repo), "merge-tree", "--write-tree", "main", other],
            capture_output=True, text=True, env=GIT_ENV,
        )

    assert merge_tree("feat/cupom").returncode == 1  # conflicts with main, with markers
    assert merge_tree("feat/docs").returncode == 0
    deleted = merge_tree("feat/limpeza")
    assert deleted.returncode == 1 and "docs/antigo.md" in deleted.stdout


def test_seed_ignores_the_git_config_of_whoever_runs_it(tmp_path, monkeypatch):
    xdg = tmp_path / "xdg"
    (xdg / "git").mkdir(parents=True)
    (xdg / "git" / "config").write_text(
        "[commit]\n\tgpgsign = true\n[gpg]\n\tprogram = /nao/existe/gpg\n"
    )
    root = tmp_path / "root"
    root.mkdir()
    apply_env(monkeypatch, e2e.isolated_env({}, root, 6620))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))

    e2e.seed(root)

    api = Path(os.environ["MAESTRO_HOME"]) / "projetos" / "historico-demo" / "api"
    assert len(git(api, "log", "--format=%s", "main").splitlines()) == 35


def test_seed_turns_a_git_error_into_an_e2e_error(tmp_path, monkeypatch):
    async def broken(*args, **kwargs):
        raise e2e.gitinfo.GitError("tempo esgotado")

    monkeypatch.setattr(e2e.gitinfo, "run_git", broken)
    with pytest.raises(e2e.E2EError, match="git status falhou.*tempo esgotado"):
        e2e._git(tmp_path, "status")


def test_seed_makes_conversations_readable_by_the_sdk(tmp_path, monkeypatch):
    apply_env(monkeypatch, e2e.isolated_env({}, tmp_path, 6620))

    e2e.seed(tmp_path)

    home = Path(os.environ["MAESTRO_HOME"]).resolve()
    for project in e2e.SCENARIO:
        found = list_sessions(directory=str(home / "projetos" / project["slug"]))
        assert sorted(s.first_prompt for s in found) == sorted(
            c["prompt"] for c in project["conversations"]
        )


def test_seed_writes_the_phrase_conversation_with_turns_after_it(tmp_path, monkeypatch):
    apply_env(monkeypatch, e2e.isolated_env({}, tmp_path, 6620))

    e2e.seed(tmp_path)

    projects_dir = load_settings().claude_projects_dir.resolve()
    [session] = [
        path for path in projects_dir.glob("*/*.jsonl")
        if "tarefa automaticamente" in path.read_text(encoding="utf-8")
    ]
    lines = [json.loads(line) for line in session.read_text(encoding="utf-8").splitlines()]
    text = session.read_text(encoding="utf-8")
    # The phrase comes before the 20 filler turns, and the file is one linear chain.
    assert text.index("tarefa automaticamente") < text.index("Resposta de enchimento 1.")
    assert "Resposta de enchimento 20." in text
    uuids = {line["uuid"] for line in lines}
    assert all(line["parentUuid"] is None or line["parentUuid"] in uuids for line in lines)


def test_seed_writes_the_subagents_of_the_scenario_next_to_the_session(tmp_path, monkeypatch):
    apply_env(monkeypatch, e2e.isolated_env({}, tmp_path, 6620))

    e2e.seed(tmp_path)

    projects_dir = load_settings().claude_projects_dir.resolve()
    [session] = [
        path for path in projects_dir.glob("*/*.jsonl")
        if "Investigue o módulo de pagamentos" in path.read_text(encoding="utf-8")
    ]
    transcript = history.read_transcript_file(session, with_subagents=True)
    # Transcript model, alias only in the meta file, no model at all.
    assert transcript.subagent_models == {
        "toolu_e2e_agent_1": "claude-sonnet-5-5",
        "toolu_e2e_agent_2": "haiku",
    }
    calls = [
        block
        for line in session.read_text(encoding="utf-8").splitlines()
        for block in (json.loads(line).get("message", {}).get("content") or [])
        if isinstance(block, dict) and block.get("type") == "tool_use"
    ]
    assert [c["name"] for c in calls] == ["Agent"] * 3
    assert [c["id"] for c in calls] == [f"toolu_e2e_agent_{n}" for n in (1, 2, 3)]
    # Everything the seed wrote is inside the temporary root.
    assert all(
        path.resolve().is_relative_to(tmp_path.resolve())
        for path in projects_dir.rglob("*")
    )


def test_seed_writes_the_image_conversation_with_four_pictures_in_two_tool_results(
    tmp_path, monkeypatch
):
    home = _seeded(tmp_path, monkeypatch)
    project_dir = home / "projetos" / e2e.IMAGES_PROJECT["slug"]

    [found] = list_sessions(directory=str(project_dir))
    assert found.session_id == e2e.IMAGES_SESSION_ID
    assert found.first_prompt == e2e.IMAGES_TITLE
    session = REAL_FILE_LOOKUPS["sdk_session_file"](e2e.IMAGES_SESSION_ID, str(project_dir))
    assert session is not None and session.resolve().is_relative_to(tmp_path.resolve())

    transcript = history.read_transcript_file(session)
    read = transcript.tool_results[e2e.IMAGES_READ_ID]
    shot = transcript.tool_results[e2e.IMAGES_SHOT_ID]
    # The stream carries markers, in order, without the base64.
    assert [b["index"] for b in read["content"]] == [0, 1, 2]
    assert all(b["type"] == "image" and b["omitted"] is True for b in read["content"])
    assert [b["type"] for b in shot["content"]] == ["text", "image"]
    assert shot["content"][1]["index"] == 0

    pictures = [
        history.read_tool_result_image(session, tool_use_id, index)
        for tool_use_id, count in ((e2e.IMAGES_READ_ID, 3), (e2e.IMAGES_SHOT_ID, 1))
        for index in range(count)
    ]
    assert all(p is not None and p[1] == "image/png" for p in pictures)
    assert all(p[0].startswith(b"\x89PNG\r\n\x1a\n") for p in pictures)
    assert len({p[0] for p in pictures}) == 4
    assert history.read_tool_result_image(session, e2e.IMAGES_READ_ID, 3) is None

    calls = [
        (block["id"], block["name"])
        for line in session.read_text(encoding="utf-8").splitlines()
        for block in (json.loads(line).get("message", {}).get("content") or [])
        if isinstance(block, dict) and block.get("type") == "tool_use"
    ]
    assert calls == [
        (e2e.IMAGES_READ_ID, "Read"),
        (e2e.IMAGES_SHOT_ID, "mcp__playwright__browser_take_screenshot"),
    ]


def test_seed_refuses_paths_outside_root(tmp_path, monkeypatch):
    root = tmp_path / "root"
    root.mkdir()
    elsewhere = tmp_path / "elsewhere"
    apply_env(monkeypatch, e2e.isolated_env({}, root, 6620))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(elsewhere))

    with pytest.raises(e2e.E2EError, match="fora"):
        e2e.seed(root)

    assert not elsewhere.exists()
    assert not (root / "data").exists()


# build_app -----------------------------------------------------------------------


def test_refusing_factory_explains_itself(tmp_path):
    async def deny(tool_name, tool_input, context):
        raise AssertionError("not called")

    options = AgentOptions(cwd=tmp_path, session_id="s", resume=False, can_use_tool=deny)

    with pytest.raises(AgentError, match="servidor de E2E não inicia o agente real"):
        e2e.refuse_agent(options)


def test_app_uses_the_refusing_factory(tmp_path, monkeypatch):
    apply_env(monkeypatch, e2e.isolated_env({}, tmp_path, 6620))
    e2e.seed(tmp_path)

    with TestClient(e2e.build_app(6620)) as client:
        assert client.app.state.sessions.agent_factory is e2e.refuse_agent
        assert client.app.state.agentd is None


def forbid_claude(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Make every way to the SDK or to the `claude` binary record the attempt and raise."""
    attempts: list[str] = []

    def forbidden(name: str):
        def refuse(*args, **kwargs):
            attempts.append(name)
            raise AssertionError(f"o servidor de E2E tocou em {name}")

        return refuse

    for target in (
        "claudio_maestro.agent.sdk_client.sdk_agent_factory",
        "claudio_maestro.agent.sdk_client.ClaudeSDKClient",
        "claude_agent_sdk.ClaudeSDKClient",
        "claude_agent_sdk.query",
        "claudio_maestro.digest.model._sdk_query",
        "claudio_maestro.claudecli.run_version_command",
        "claudio_maestro.claudecli.run_update_command",
    ):
        monkeypatch.setattr(target, forbidden(target))

    def guard(name: str, original):
        def wrapper(args, *rest, **kwargs):
            argv = [args] if isinstance(args, (str, os.PathLike)) else list(args)
            if argv and os.path.basename(str(argv[0])) == "claude":
                attempts.append(name)
                raise AssertionError(f"o servidor de E2E executou o claude por {name}")
            return original(args, *rest, **kwargs)

        return wrapper

    # Git runs for real (the projects are plain folders); only the `claude` binary is off limits.
    monkeypatch.setattr(subprocess, "Popen", guard("subprocess.Popen", subprocess.Popen))
    monkeypatch.setattr(
        asyncio, "create_subprocess_exec",
        guard("create_subprocess_exec", asyncio.create_subprocess_exec),
    )
    return attempts


def test_app_never_reaches_the_sdk_or_the_claude_binary(tmp_path, monkeypatch):
    apply_env(monkeypatch, e2e.isolated_env({}, tmp_path, 6620))
    e2e.seed(tmp_path)
    attempts = forbid_claude(monkeypatch)
    # The suite stubs the history listing; the seeded conversations need the real one (it only
    # reads files).
    monkeypatch.setattr("claudio_maestro.history.sdk_list_sessions", list_sessions)
    for name, real in REAL_FILE_LOOKUPS.items():
        monkeypatch.setattr(f"claudio_maestro.history.{name}", real)

    app = e2e.build_app(6620)
    with TestClient(
        app,
        base_url="http://127.0.0.1:6620",
        headers={"origin": "http://localhost:6620", "x-maestro": "1"},
    ) as client:
        time.sleep(0.5)  # long enough for any startup task to have opened a client
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/projects").status_code == 200
        for _ in range(50):  # the first history sync runs in the background
            found = client.get("/api/sessions").json()
            if found:
                break
            time.sleep(0.1)
        assert found, "as conversas semeadas não apareceram"
        session_id = found[0]["session_id"]

        client.post(f"/api/sessions/{session_id}/digest")
        client.post("/api/digest/run")
        client.post(f"/api/sessions/{session_id}/messages", json={"text": "oi"})
        client.get("/api/projects/1/commands")
        client.get(f"/api/sessions/{session_id}/commands")
        client.get("/api/models")
        client.get("/api/updates")
        client.get("/api/usage")
        cli = client.get("/api/claude-cli")
        update = client.post("/api/claude-cli/update")
        time.sleep(1.0)  # the digest worker and the other background tasks get their turn

        assert cli.status_code == 200
        assert cli.json()["system"] is None
        assert cli.json()["can_update"] is False
        assert update.status_code == 409
        assert client.get("/api/health").status_code == 200

    assert attempts == []


def test_digest_model_refuses_with_a_clear_message():
    request = DigestRequest(system_prompt="s", prompt="p", model="haiku", effort="low")

    with pytest.raises(DigestModelError, match="agente de resumos") as raised:
        asyncio.run(e2e.RefusingDigestModel().summarize(request))
    assert raised.value.stop_pass is True


def test_claude_resolver_runs_nothing_from_the_system(monkeypatch):
    attempts = forbid_claude(monkeypatch)
    resolver = e2e.inert_claude_resolver()

    state = asyncio.run(resolver.refresh(force=True))
    assert state.system_path is None
    assert state.source == "bundled"
    with pytest.raises(ClaudeCliUnavailable):
        asyncio.run(resolver.update(lambda: asyncio.sleep(0, result=False)))
    outcome = asyncio.run(e2e.refuse_claude_update(["claude", "update"], 1.0))
    assert outcome.returncode is None
    assert "E2E" in outcome.output
    assert attempts == []


def test_serve_returns_cleanly_when_a_signal_arrives_while_building(tmp_path, monkeypatch):
    apply_env(monkeypatch, e2e.isolated_env({}, tmp_path, 6620))
    # `serve` swaps this global; the line makes monkeypatch restore it afterwards.
    monkeypatch.setattr(gitinfo, "FETCH_ALLOWED_PROTOCOLS", gitinfo.FETCH_ALLOWED_PROTOCOLS)

    def interrupted(port):
        raise KeyboardInterrupt

    monkeypatch.setattr(e2e, "build_app", interrupted)
    monkeypatch.setattr(e2e.cli, "port_available", lambda port: True)

    e2e.serve(6620)  # returns instead of raising


def test_serve_uses_the_same_asyncio_loop_as_the_app(tmp_path, monkeypatch):
    import uvicorn

    apply_env(monkeypatch, e2e.isolated_env({}, tmp_path, 6620))
    monkeypatch.setattr(gitinfo, "FETCH_ALLOWED_PROTOCOLS", gitinfo.FETCH_ALLOWED_PROTOCOLS)
    monkeypatch.setattr(e2e, "build_app", lambda port: "test-app")
    monkeypatch.setattr(e2e.cli, "port_available", lambda port: True)
    seen = []

    class Server:
        def __init__(self, config):
            self.config = config

        def run(self):
            seen.append((self.config.loop, self.config.host, self.config.port))

    monkeypatch.setattr(uvicorn, "Server", Server)
    e2e.serve(6620)
    assert seen == [("asyncio", "127.0.0.1", 6620)]


def test_serve_limits_git_remotes_to_local_folders(tmp_path, monkeypatch):
    apply_env(monkeypatch, e2e.isolated_env({}, tmp_path, 6620))
    monkeypatch.setattr(gitinfo, "FETCH_ALLOWED_PROTOCOLS", gitinfo.FETCH_ALLOWED_PROTOCOLS)  # restored after
    seen = []

    def interrupted(port):
        seen.append(gitinfo.FETCH_ALLOWED_PROTOCOLS)
        raise KeyboardInterrupt

    monkeypatch.setattr(e2e, "build_app", interrupted)
    monkeypatch.setattr(e2e.cli, "port_available", lambda port: True)
    e2e.serve(6620)
    assert seen == [("file",)]


def test_sigterm_becomes_keyboard_interrupt():
    # uvicorn shuts down and then re-raises the signal with the handler it found, so SIGTERM
    # must unwind the stack (and remove the temporary folder) instead of killing the process.
    previous = signal.getsignal(signal.SIGTERM)
    try:
        e2e.stop_on_sigterm()
        with pytest.raises(KeyboardInterrupt):
            signal.raise_signal(signal.SIGTERM)
    finally:
        signal.signal(signal.SIGTERM, previous)


# check_same_checkout -----------------------------------------------------------


def test_same_checkout_refuses_a_different_repo_root(tmp_path, monkeypatch):
    monkeypatch.setattr(e2e.cli, "REPO_ROOT", tmp_path)

    with pytest.raises(e2e.E2EError, match="checkout diferente"):
        e2e.check_same_checkout()


def test_same_checkout_accepts_the_script_repo_root(monkeypatch):
    monkeypatch.setattr(e2e.cli, "REPO_ROOT", SCRIPT.parents[1])

    e2e.check_same_checkout()


def test_same_checkout_compares_resolved_paths(tmp_path, monkeypatch):
    link = tmp_path / "link"
    link.symlink_to(SCRIPT.parents[1])
    monkeypatch.setattr(e2e.cli, "REPO_ROOT", link)

    e2e.check_same_checkout()


# main ----------------------------------------------------------------------------


def test_main_refuses_a_different_checkout_before_building(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(e2e.cli, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(
        e2e.cli, "needs_build", lambda frontend: pytest.fail("compilou o frontend")
    )

    assert e2e.main() == 1
    assert "checkout diferente" in capsys.readouterr().err


def test_main_handles_sigterm_before_seeding(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(e2e, "check_same_checkout", lambda: None)
    monkeypatch.setattr(e2e.cli, "needs_build", lambda frontend: False)
    monkeypatch.setattr(e2e, "stop_on_sigterm", lambda: calls.append("sigterm"))
    monkeypatch.setattr(e2e, "seed", lambda root: calls.append("seed"))
    monkeypatch.setattr(e2e, "serve", lambda port: calls.append("serve"))
    monkeypatch.setattr(os, "environ", dict(os.environ))

    assert e2e.main() == 0
    assert calls == ["sigterm", "seed", "serve"]


def test_main_cleans_the_temporary_folder_when_interrupted_while_seeding(
    tmp_path, monkeypatch
):
    root = tmp_path / "maestro-e2e-fake"
    root.mkdir()
    monkeypatch.setattr(e2e, "check_same_checkout", lambda: None)
    monkeypatch.setattr(e2e.cli, "needs_build", lambda frontend: False)
    monkeypatch.setattr(e2e.tempfile, "mkdtemp", lambda prefix: str(root))
    monkeypatch.setattr(e2e, "stop_on_sigterm", lambda: None)
    monkeypatch.setattr(e2e, "serve", lambda port: pytest.fail("serviu depois de interrompido"))
    monkeypatch.setattr(os, "environ", dict(os.environ))

    def interrupted(path):
        raise KeyboardInterrupt

    monkeypatch.setattr(e2e, "seed", interrupted)

    assert e2e.main() == 1
    assert not root.exists()


def test_chat_e2e_uses_only_the_opt_in_fake_client(tmp_path, monkeypatch):
    env = e2e.isolated_env({'MAESTRO_E2E_CHAT': '1'}, tmp_path, 6620)
    assert env['MAESTRO_E2E_CHAT'] == '1'
    apply_env(monkeypatch, env)
    e2e.seed(tmp_path)
    attempts = forbid_claude(monkeypatch)
    with TestClient(e2e.build_app(6620), base_url="http://127.0.0.1:6620",
                    headers={"x-maestro": "1", "origin": "http://localhost:6620"}) as client:
        assert client.app.state.sessions.agent_factory.__name__ == "chat_agent"
        assert client.app.state.agentd is None
        project_id = client.get("/api/projects").json()[0]["id"]
        assert client.get(f"/api/projects/{project_id}/commands").status_code == 200
    assert attempts == []


def test_chat_e2e_simulates_a_model_swap(tmp_path, monkeypatch):
    apply_env(monkeypatch, e2e.isolated_env({'MAESTRO_E2E_CHAT': '1'}, tmp_path, 6620))
    e2e.seed(tmp_path)
    attempts = forbid_claude(monkeypatch)
    with TestClient(e2e.build_app(6620), base_url="http://127.0.0.1:6620",
                    headers={"x-maestro": "1", "origin": "http://localhost:6620"}) as client:
        scratch = next(p for p in client.get("/api/projects").json() if p["kind"] == "scratch")
        created = client.post(f"/api/projects/{scratch['id']}/sessions", json={})
        assert created.status_code == 201, created.text
        route = f"/api/sessions/{created.json()['session_id']}"
        assert client.post(f"{route}/messages", json={"text": "simular troca de modelo"}).is_success
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            snapshot = client.get(route).json()
            if snapshot["state"] == "idle":
                break
            time.sleep(0.05)
        assert [item["type"] for item in snapshot["items"]] == ["user", "notice", "text"]
        assert snapshot["model_switch"] == {
            "original_model": "claude-opus-5-6", "fallback_model": "claude-opus-4-8",
        }
    assert attempts == []


def test_e2e_drops_github_credentials(tmp_path):
    env = e2e.isolated_env({'GH_TOKEN': 'sentinel', 'GITHUB_TOKEN': 'sentinel',
                            'GH_CONFIG_DIR': '/host-gh-config', 'GITHUB_API_URL': 'https://external.invalid'}, tmp_path, 6620)
    assert not any(k.startswith(('GH_', 'GITHUB_')) for k in env)


def test_chat_e2e_has_no_old_work_scenario(tmp_path, monkeypatch):
    apply_env(monkeypatch, e2e.isolated_env({'MAESTRO_E2E_CHAT': '1'}, tmp_path, 6620))
    e2e.seed(tmp_path)
    attempts = forbid_claude(monkeypatch)
    with TestClient(e2e.build_app(6620), base_url='http://127.0.0.1:6620',
                    headers={'x-maestro': '1', 'origin': 'http://localhost:6620'}) as client:
        names = [p['name'] for p in client.get('/api/projects').json()]
        assert 'Trabalho Demo' not in names and 'Coleta Demo' not in names
        assert not hasattr(client.app.state, 'work')
    assert attempts == []


def test_codex_native_session_replays_after_backend_restart(tmp_path, monkeypatch):
    env = e2e.isolated_env({}, tmp_path, 6620)
    apply_env(monkeypatch, env)
    e2e.install_codex_fixture(Path(env["MAESTRO_CODEX_CLI"]))
    e2e.seed(tmp_path)
    headers = {"x-maestro": "1", "origin": "http://localhost:6620"}
    reply = "Resposta do Codex de teste: Retomar depois"

    def wait_for_reply(client, route):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            response = client.get(route)
            assert response.is_success, response.text
            snapshot = response.json()
            if any(item.get("text") == reply for item in snapshot["items"]):
                return snapshot
            time.sleep(0.05)
        pytest.fail("A conversa do Codex não trouxe a resposta.")

    with TestClient(e2e.build_app(6620), base_url="http://127.0.0.1:6620", headers=headers) as client:
        project = next(p for p in client.get("/api/projects").json() if p["name"] == "Loja Demo")
        assert client.put("/api/state/preferences", json={"codex_enabled": True}).is_success
        created = client.post(f"/api/projects/{project['id']}/sessions", json={"provider": "codex"})
        assert created.status_code == 201, created.text
        route = f"/api/sessions/{created.json()['session_id']}"
        assert client.post(f"{route}/messages", json={"text": "Retomar depois"}).is_success
        original = wait_for_reply(client, route)
        assert original["codex_thread_id"]

    with TestClient(e2e.build_app(6620), base_url="http://127.0.0.1:6620", headers=headers) as client:
        restored = wait_for_reply(client, route)
        assert restored["codex_thread_id"] == original["codex_thread_id"]
        assert [item.get("text") for item in restored["items"]].count(reply) == 1


# bot item seed route -----------------------------------------------------------


SEED_URL = "/api/e2e/bot-items"
SEED_ASK = {
    "prompt": "Mesclar sem a revisão?",
    "options": [{"label": "Mesclar"}, {"label": "Esperar", "detail": "até segunda"}],
    "recommended": 1,
}


@pytest.fixture
def seeded_app(tmp_path, monkeypatch):
    """The E2E app, started, with a bot whose Home Chat exists; the screens' events are recorded."""
    # The seed routes that write to the database want the root `maestro-e2e-*` straight inside the temporary folder.
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    root = tmp_path / "maestro-e2e-seeded"
    apply_env(monkeypatch, e2e.isolated_env({}, root, 6620))
    e2e.seed(root)
    with TestClient(
        e2e.build_app(6620),
        base_url="http://127.0.0.1:6620",
        headers={"origin": "http://localhost:6620", "x-maestro": "1"},
    ) as client:
        created = client.post("/api/bots", json={"name": "Bot de Semente"})
        assert created.status_code == 201, created.text
        client.bot = created.json()
        client.published = []
        hub = client.app.state.hub
        original = hub.publish

        def record(event):
            client.published.append(event)
            return original(event)

        hub.publish = record
        yield client


def test_seed_route_creates_needs_you_with_ask(seeded_app):
    client = seeded_app
    response = client.post(SEED_URL, json={
        "bot_id": client.bot["id"], "title": "Decidir a mesclagem", "status": "needs_you",
        "description": "A revisão atrasou.", "done_means": "PR mesclado ou adiado",
        "question": {"text": "O revisor saiu.", "ask": SEED_ASK},
    })

    assert response.status_code == 201, response.text
    made = response.json()
    assert made["number"] == 1 and made["uid"]
    groups = client.get(f"/api/bots/{client.bot['id']}/items").json()
    assert groups["needs_you"]["count"] == 1
    item = groups["needs_you"]["items"][0]
    assert item["uid"] == made["uid"] and item["title"] == "Decidir a mesclagem"
    assert item["status"] == "needs_you"
    assert item["question"]["decisions"] == [SEED_ASK]
    shown = client.get(f"/api/bot-items/{made['uid']}").json()
    assert shown["item"]["description"] == "A revisão atrasou."
    assert shown["item"]["doneMeans"] == "PR mesclado ou adiado"
    assert shown["item"]["chat"]["id"] == client.bot["chat_session_id"]
    assert shown["events"][0]["actor"]["kind"] == "bot"
    assert shown["events"][0]["actor"]["botId"] == client.bot["id"]


@pytest.mark.parametrize("status", ["planned", "in_progress", "waiting"])
def test_seed_route_makes_the_other_statuses(seeded_app, status):
    client = seeded_app
    body = {"bot_id": client.bot["id"], "title": f"Item {status}", "status": status}
    if status == "waiting":
        body["wait"] = "o deploy de sexta"

    response = client.post(SEED_URL, json=body)

    assert response.status_code == 201, response.text
    shown = client.get(f"/api/bot-items/{response.json()['uid']}").json()["item"]
    assert shown["status"] == status
    if status == "waiting":
        assert shown["wait"]["text"] == "o deploy de sexta"


def test_seed_route_defaults_to_planned_and_asks_without_a_decision_list(seeded_app):
    client = seeded_app
    plain = client.post(SEED_URL, json={"bot_id": client.bot["id"], "title": "Simples"}).json()
    asked = client.post(SEED_URL, json={
        "bot_id": client.bot["id"], "title": "Pergunta livre", "status": "needs_you",
        "question": {"text": "Posso apagar a pasta?"},
    })

    assert client.get(f"/api/bot-items/{plain['uid']}").json()["item"]["status"] == "planned"
    assert asked.status_code == 201, asked.text
    question = client.get(f"/api/bot-items/{asked.json()['uid']}").json()["item"]["question"]
    assert "Posso apagar a pasta?" in question["text"]


def test_seed_route_announces(seeded_app):
    client = seeded_app
    client.post(SEED_URL, json={"bot_id": client.bot["id"], "title": "Quieto"})
    assert [e["data"] for e in client.published if e["type"] == "bots.items_changed"] == [
        {"botId": client.bot["id"]}
    ]
    assert not [e for e in client.published if e["type"] == "bots.item_asked"]

    made = client.post(SEED_URL, json={
        "bot_id": client.bot["id"], "title": "Decidir", "status": "needs_you",
        "question": {"text": "Mesclar?", "ask": SEED_ASK},
    }).json()

    asked = [e["data"] for e in client.published if e["type"] == "bots.item_asked"]
    assert len(asked) == 1
    assert asked[0]["botId"] == client.bot["id"] and asked[0]["uid"] == made["uid"]
    assert asked[0]["number"] == made["number"] and asked[0]["title"] == "Decidir"
    assert len([e for e in client.published if e["type"] == "bots.items_changed"]) >= 2


def test_seed_route_refusals_are_the_items_own(seeded_app):
    client = seeded_app

    missing_bot = client.post(SEED_URL, json={"bot_id": "bot_nope", "title": "x"})
    empty_title = client.post(SEED_URL, json={"bot_id": client.bot["id"], "title": "  "})
    bad_status = client.post(SEED_URL, json={"bot_id": client.bot["id"], "title": "x", "status": "done"})
    unknown = client.post(SEED_URL, json={"bot_id": client.bot["id"], "title": "x", "nope": 1})
    not_object = client.post(SEED_URL, json=["x"])

    assert missing_bot.status_code == 404
    assert missing_bot.json()["detail"]["code"] == "bot_not_found"
    for refused in (empty_title, bad_status, unknown, not_object):
        assert refused.status_code == 400
        assert set(refused.json()["detail"]) == {"code", "message"}


def test_seed_route_absent_from_real_app(tmp_path, monkeypatch):
    from claudio_maestro.app import create_app
    from claudio_maestro.config import Settings

    app = create_app(settings=Settings(home_dir=tmp_path / "plain-home", data_dir=tmp_path / "plain-data"))

    assert SEED_URL not in {getattr(route, "path", None) for route in app.routes}
    with TestClient(
        app, base_url="http://127.0.0.1:6660",
        headers={"origin": "http://localhost:6660", "x-maestro": "1"},
    ) as client:
        assert client.post(SEED_URL, json={"bot_id": "x", "title": "y"}).status_code in (404, 405)


def test_seed_route_needs_header_and_origin(seeded_app):
    client = seeded_app
    body = {"bot_id": client.bot["id"], "title": "Sem cabeçalho"}

    no_header = client.post(SEED_URL, json=body, headers={"x-maestro": ""})
    no_origin = client.post(SEED_URL, json=body, headers={"origin": ""})
    foreign = client.post(SEED_URL, json=body, headers={"origin": "http://evil.example"})

    assert no_header.status_code == 403
    assert no_origin.status_code == 403
    assert foreign.status_code == 403
    assert client.get(f"/api/bots/{client.bot['id']}/items").json()["planned"]["count"] == 0


def _seeded_items(client) -> int:
    return sum(group["count"] for group in client.get(f"/api/bots/{client.bot['id']}/items").json().values())


@pytest.mark.parametrize("move", [
    {"status": "needs_you", "question": {"text": "Mesclar?", "ask": {"options": [{"label": "a"}]}}},
    {"status": "needs_you", "question": {"text": "Mesclar?", "ask": "não é um objeto"}},
    {"status": "needs_you", "question": {"text": "x" * 9000}},
    {"status": "waiting"},
    {"status": "waiting", "wait": "duas\nlinhas"},
    {"status": "waiting", "wait": "y" * 201},
])
def test_seed_route_refused_move_leaves_no_item(seeded_app, move):
    client = seeded_app

    response = client.post(SEED_URL, json={"bot_id": client.bot["id"], "title": "Não nasce", **move})

    assert response.status_code == 400, response.text
    assert set(response.json()["detail"]) == {"code", "message"}
    assert _seeded_items(client) == 0
    assert not [e for e in client.published if e["type"] == "bots.items_changed"]


@pytest.mark.parametrize("extra", [
    {"status": "planned", "wait": "o deploy"},
    {"status": "in_progress", "wait": "o deploy"},
    {"wait": "o deploy"},
    {"status": "waiting", "wait": "o deploy", "question": {"text": "Mesclar?"}},
    {"status": "planned", "question": {"text": "Mesclar?"}},
    {"question": {"text": "Mesclar?"}},
    {"status": None},
    {"status": ""},
    {"status": 0},
    {"status": False},
    {"status": ["needs_you"]},
])
def test_seed_route_refuses_fields_that_do_not_fit_the_status(seeded_app, extra):
    client = seeded_app

    response = client.post(SEED_URL, json={"bot_id": client.bot["id"], "title": "x", **extra})

    assert response.status_code == 400, response.text
    assert response.json()["detail"]["code"] == "invalid_argument"
    assert _seeded_items(client) == 0


SECOND_ASK = {"prompt": "Avisar o time?", "options": [{"label": "Sim"}, {"label": "Não"}], "multi": False}


def test_seed_route_takes_several_decisions(seeded_app):
    client = seeded_app

    response = client.post(SEED_URL, json={
        "bot_id": client.bot["id"], "title": "Duas decisões", "status": "needs_you",
        "question": {"text": "O revisor saiu.", "asks": [SEED_ASK, SECOND_ASK]},
    })

    assert response.status_code == 201, response.text
    question = client.get(f"/api/bot-items/{response.json()['uid']}").json()["item"]["question"]
    assert len(question["decisions"]) == 2
    assert question["decisions"][0]["prompt"] == SEED_ASK["prompt"]
    assert question["decisions"][1]["prompt"] == SECOND_ASK["prompt"]
    assert question["open"] == [0, 1]


def test_seed_route_refuses_ask_and_asks_together(seeded_app):
    client = seeded_app

    response = client.post(SEED_URL, json={
        "bot_id": client.bot["id"], "title": "Os dois", "status": "needs_you",
        "question": {"text": "x", "ask": SEED_ASK, "asks": [SEED_ASK]},
    })

    assert response.status_code == 400, response.text
    assert _seeded_items(client) == 0


@pytest.mark.parametrize("asks", [[], [SEED_ASK] * 6, "não é lista", [{"options": [{"label": "a"}]}, SEED_ASK]])
def test_seed_route_refuses_a_bad_list_of_decisions_and_leaves_no_item(seeded_app, asks):
    client = seeded_app

    response = client.post(SEED_URL, json={
        "bot_id": client.bot["id"], "title": "Não nasce", "status": "needs_you",
        "question": {"text": "x", "asks": asks},
    })

    assert response.status_code == 400, response.text
    assert set(response.json()["detail"]) == {"code", "message"}
    assert _seeded_items(client) == 0


@pytest.mark.parametrize("ask", [{}, None, "texto", []])
def test_seed_route_refuses_an_empty_or_odd_ask_and_leaves_no_item(seeded_app, ask):
    client = seeded_app

    response = client.post(SEED_URL, json={
        "bot_id": client.bot["id"], "title": "Não nasce", "status": "needs_you",
        "question": {"text": "x", "ask": ask},
    })

    assert response.status_code == 400, response.text
    assert set(response.json()["detail"]) == {"code", "message"}
    assert _seeded_items(client) == 0


# automation chat seed route ----------------------------------------------------


CHAT_URL = "/api/e2e/automation-chat"
WAIT_CARD = {
    "presentation": "wait-ended", "ending": {"kind": "expired", "at": 5},
    "automation": {"id": "a1", "name": "Resposta da Nora"}, "at": 5,
}


def _plain_session(client) -> str:
    project = next(p for p in client.get("/api/projects").json() if p["name"] == "Loja Demo")
    created = client.post(f"/api/projects/{project['id']}/sessions", json={})
    assert created.status_code == 201, created.text
    return created.json()["session_id"]


def _automation_items(client, session_id: str) -> list[dict]:
    snapshot = client.get(f"/api/sessions/{session_id}")
    assert snapshot.is_success, snapshot.text
    return [i for i in snapshot.json()["items"] if str(i.get("id", "")).startswith("automation-")]


def test_e2e_automation_chat_seeds_a_card(seeded_app):
    client = seeded_app
    session_id = _plain_session(client)

    response = client.post(CHAT_URL, json={
        "sessionId": session_id, "kind": "card", "id": "wait-ended:a1", "payload": WAIT_CARD,
        "text": "A wait Resposta da Nora expirou.",
    })

    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True}
    [card] = _automation_items(client, session_id)
    assert card["id"] == "automation-card:wait-ended:a1"
    assert card["automation_card"] == WAIT_CARD and card["text"] == "A wait Resposta da Nora expirou."


def test_e2e_automation_chat_seeds_a_note(seeded_app):
    client = seeded_app
    session_id = _plain_session(client)
    note = {"runId": "r1", "readWith": None}

    response = client.post(CHAT_URL, json={
        "sessionId": session_id, "kind": "note", "id": "r1", "payload": note, "text": "Resultado da run.",
    })

    assert response.status_code == 200, response.text
    [item] = _automation_items(client, session_id)
    assert item["id"] == "automation-result:r1" and item["automation_result"] == note


@pytest.mark.parametrize("body", [
    {"kind": "card", "id": "x", "payload": WAIT_CARD, "text": "t"},
    {"sessionId": "s", "kind": "outro", "id": "x", "payload": WAIT_CARD, "text": "t"},
    {"sessionId": "s", "kind": "card", "id": "", "payload": WAIT_CARD, "text": "t"},
    {"sessionId": "s", "kind": "card", "id": "x", "payload": "texto", "text": "t"},
    {"sessionId": "s", "kind": "card", "id": "x", "payload": WAIT_CARD},
    {"sessionId": "s", "kind": "note", "id": "x", "payload": {"sem": "runId"}, "text": "t"},
    {"sessionId": "s", "kind": "card", "id": "x", "payload": WAIT_CARD, "text": "t", "extra": 1},
])
def test_e2e_automation_chat_refuses_a_bad_body(seeded_app, body):
    response = seeded_app.post(CHAT_URL, json=body)

    assert response.status_code == 400, response.text
    assert set(response.json()["detail"]) == {"code", "message"}


def test_e2e_automation_chat_refuses_a_session_that_does_not_exist(seeded_app):
    response = seeded_app.post(CHAT_URL, json={
        "sessionId": "nao-existe", "kind": "card", "id": "x", "payload": WAIT_CARD, "text": "t",
    })

    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "session_not_found"


def test_e2e_automation_chat_absent_from_real_app(tmp_path):
    from claudio_maestro.app import create_app
    from claudio_maestro.config import Settings

    app = create_app(settings=Settings(home_dir=tmp_path / "plain-home", data_dir=tmp_path / "plain-data"))

    assert CHAT_URL not in {getattr(route, "path", None) for route in app.routes}
    with TestClient(
        app, base_url="http://127.0.0.1:6660",
        headers={"origin": "http://localhost:6660", "x-maestro": "1"},
    ) as client:
        body = {"sessionId": "s", "kind": "card", "id": "x", "payload": WAIT_CARD, "text": "t"}
        assert client.post(CHAT_URL, json=body).status_code in (404, 405)


def test_e2e_automation_chat_needs_header_and_origin(seeded_app):
    client = seeded_app
    session_id = _plain_session(client)
    body = {"sessionId": session_id, "kind": "card", "id": "x", "payload": WAIT_CARD, "text": "t"}

    assert client.post(CHAT_URL, json=body, headers={"x-maestro": ""}).status_code == 403
    assert client.post(CHAT_URL, json=body, headers={"origin": "http://evil.example"}).status_code == 403
    assert _automation_items(client, session_id) == []


# routine screens seed routes ---------------------------------------------------


SUGGESTIONS_URL = "/api/e2e/bot-suggestions"
FAILURE_URL = "/api/e2e/bot-routine-failure"
TIDY_LAST_URL = "/api/e2e/bot-tidy-last"
ROUTINE_URLS = (SUGGESTIONS_URL, FAILURE_URL, TIDY_LAST_URL)
SUGGESTIONS = [
    {"title": "Revisar o PR 41", "why": "Está parado há dois dias.", "ask": "Revise o PR 41 e resuma o que falta."},
    {
        "title": "Atualizar o changelog", "why": "Saíram duas correções.", "ask": "Anote as correções no changelog.",
        "link": "https://example.com/changelog",
    },
]
TIDY_BEFORE = ["# Memória", "", "- 2026-12-01 usa pytest", "- 2026-12-02 usa pytest com -n 2"]
TIDY_AFTER = ["# Memória", "", "- 2026-12-01 usa pytest com -n 2"]
TIDY_SUMMARY = {"learned": [], "replaced": ["usa pytest com -n 2"], "filed": [], "moved": 0, "merged": 1}


def test_e2e_bot_suggestions_seeds_the_up_next(seeded_app):
    client = seeded_app
    bot_id = client.bot["id"]

    response = client.post(SUGGESTIONS_URL, json={"botId": bot_id, "suggestions": SUGGESTIONS})

    assert response.status_code == 200, response.text
    made = response.json()
    assert set(made) == {"sessionId", "ids"} and len(made["ids"]) == 2
    up_next = client.get(f"/api/bots/{bot_id}/up-next").json()
    assert [item["id"] for item in up_next["items"]] == made["ids"]
    assert [item["title"] for item in up_next["items"]] == [s["title"] for s in SUGGESTIONS]
    assert up_next["items"][1]["link"] == "https://example.com/changelog"
    # The look is over and well: the screens read a Look around that finished, not one that is running.
    assert up_next["state"]["running"] is False
    assert up_next["state"]["lastSessionId"] == made["sessionId"] and "error" not in up_next["state"]
    # What a look makes is hidden from the lists of chats.
    chats = client.get(f"/api/bots/{bot_id}/chats").json()
    assert made["sessionId"] not in str(chats)


def test_e2e_bot_suggestions_announces_the_change(seeded_app):
    client = seeded_app
    client.post(SUGGESTIONS_URL, json={"botId": client.bot["id"], "suggestions": SUGGESTIONS[:1]})

    assert any(event.get("type") == "bots.changed" for event in client.published)


def test_e2e_bot_suggestions_with_none_is_a_look_that_found_nothing(seeded_app):
    client = seeded_app
    bot_id = client.bot["id"]

    response = client.post(SUGGESTIONS_URL, json={"botId": bot_id, "suggestions": []})

    assert response.status_code == 200 and response.json()["ids"] == []
    assert client.get(f"/api/bots/{bot_id}/up-next").json()["items"] == []


def test_e2e_bot_suggestions_refuses_what_the_look_would_refuse_and_leaves_nothing(seeded_app):
    client = seeded_app
    bot_id = client.bot["id"]
    bad = [SUGGESTIONS[0], {**SUGGESTIONS[1], "link": "ftp://nao-e-http"}]

    response = client.post(SUGGESTIONS_URL, json={"botId": bot_id, "suggestions": bad})

    assert response.status_code == 400, response.text
    assert set(response.json()["detail"]) == {"code", "message"}
    assert client.get(f"/api/bots/{bot_id}/up-next").json()["items"] == []


def test_e2e_bot_routine_failure_closes_a_run_with_the_text_of_the_51(seeded_app):
    client = seeded_app
    bot_id = client.bot["id"]

    look = client.post(FAILURE_URL, json={"botId": bot_id, "kind": "look", "code": "lookTimedOut"})
    tidy = client.post(FAILURE_URL, json={"botId": bot_id, "kind": "tidy", "code": "tidyUpNoDraft"})

    assert look.status_code == 200 and look.json() == {"ok": True}
    assert tidy.status_code == 200 and tidy.json() == {"ok": True}
    state = client.get(f"/api/bots/{bot_id}/up-next").json()["state"]
    assert state["running"] is False
    assert state["error"] == "O último Look around foi parado depois de 10 min."
    assert state["failure"] == {"code": "lookTimedOut"}
    shown = client.get(f"/api/bots/{bot_id}/tidy-up").json()["tidyUp"]
    assert shown["running"] is False
    assert (shown["error"], shown["failure"]) == ("A última arrumação não respondeu com um MEMORY.md novo.", "tidyUpNoDraft")


@pytest.mark.parametrize("body", [
    {"kind": "look", "code": "lookUnfinished", "botId": None},
    {"kind": "look", "code": "lookUnfinished", "botId": "nao-existe"},
    {"kind": "outro", "code": "lookUnfinished"},
    {"kind": "look", "code": "tidyUpNoDraft"},
    {"kind": "tidy", "code": "lookUnfinished"},
    {"kind": "look", "code": "lookUnfinished", "extra": 1},
])
def test_e2e_bot_routine_failure_refuses_a_bad_body(seeded_app, body):
    body = {**body, "botId": body["botId"] if "botId" in body else seeded_app.bot["id"]}
    if body["botId"] is None:
        del body["botId"]

    response = seeded_app.post(FAILURE_URL, json=body)

    assert response.status_code in (400, 404), response.text
    assert set(response.json()["detail"]) == {"code", "message"}


def test_e2e_bot_tidy_last_writes_what_a_tidy_up_would(seeded_app):
    client = seeded_app
    bot_id = client.bot["id"]

    response = client.post(TIDY_LAST_URL, json={
        "botId": bot_id, "before": TIDY_BEFORE, "after": TIDY_AFTER, "summary": TIDY_SUMMARY, "chats": 3,
        "tookMs": 42_000,
    })

    assert response.status_code == 200, response.text
    row_id = response.json()["rowId"]
    assert isinstance(row_id, int)
    # MEMORY.md is what the tidy-up left.
    memory = client.get(f"/api/bots/{bot_id}/memory").json()
    assert "usa pytest com -n 2" in str(memory) and "2026-12-02" not in str(memory)
    # The History has the row, written by the tidy-up.
    history = client.get(f"/api/bots/{bot_id}/memory/history").json()
    [row] = [entry for entry in history if entry["id"] == row_id]
    assert row["author"] == {"kind": "tidy-up"}
    # `last` of the tidy-up carries the row, the summary and what the run read.
    last = client.get(f"/api/bots/{bot_id}/tidy-up").json()["tidyUp"]["last"]
    assert last["rowId"] == row_id and (last["chats"], last["tookMs"]) == (3, 42_000)
    assert last["replaced"] == ["usa pytest com -n 2"] and last["merged"] == 1 and last["undone"] is False
    assert isinstance(last["at"], int)
    # The Home Chat has the note of the tidy-up, as a run that applied leaves it.
    items = client.get(f"/api/sessions/{client.bot['chat_session_id']}").json()["items"]
    [note] = [item for item in items if item.get("presentation") == "tidy-up"]
    assert note["automation_card"]["tidyUp"] == {"botId": bot_id, "changes": 2}


def test_e2e_bot_tidy_last_can_be_undone_like_a_real_one(seeded_app):
    client = seeded_app
    bot_id = client.bot["id"]
    row_id = client.post(TIDY_LAST_URL, json={
        "botId": bot_id, "before": TIDY_BEFORE, "after": TIDY_AFTER, "summary": TIDY_SUMMARY, "chats": 1, "tookMs": 1,
    }).json()["rowId"]

    undone = client.post(f"/api/bots/{bot_id}/tidy-up/undo", json={"rowId": row_id})

    assert undone.status_code == 200, undone.text
    assert undone.json()["undone"] is True


@pytest.mark.parametrize("body", [
    {"botId": None, "before": TIDY_BEFORE, "after": TIDY_AFTER, "summary": TIDY_SUMMARY, "chats": 1, "tookMs": 1},
    {"botId": "nao-existe", "before": TIDY_BEFORE, "after": TIDY_AFTER, "summary": TIDY_SUMMARY, "chats": 1, "tookMs": 1},
    {"before": "texto", "after": TIDY_AFTER, "summary": TIDY_SUMMARY, "chats": 1, "tookMs": 1},
    {"before": TIDY_BEFORE, "after": TIDY_BEFORE, "summary": TIDY_SUMMARY, "chats": 1, "tookMs": 1},
    {"before": TIDY_BEFORE, "after": TIDY_AFTER, "summary": "texto", "chats": 1, "tookMs": 1},
    {"before": TIDY_BEFORE, "after": TIDY_AFTER, "summary": TIDY_SUMMARY, "chats": "1", "tookMs": 1},
    {"before": TIDY_BEFORE, "after": TIDY_AFTER, "summary": TIDY_SUMMARY, "chats": 1, "tookMs": 1, "extra": 1},
])
def test_e2e_bot_tidy_last_refuses_a_bad_body(seeded_app, body):
    if "botId" not in body:
        body = {"botId": seeded_app.bot["id"], **body}
    memory_before = seeded_app.get(f"/api/bots/{seeded_app.bot['id']}/memory").json()
    if body["botId"] is None:
        del body["botId"]

    response = seeded_app.post(TIDY_LAST_URL, json=body)

    assert response.status_code in (400, 404), response.text
    assert set(response.json()["detail"]) == {"code", "message"}
    assert seeded_app.get(f"/api/bots/{seeded_app.bot['id']}/memory").json() == memory_before


@pytest.mark.parametrize("url", ROUTINE_URLS)
def test_e2e_routine_seeds_absent_from_real_app(tmp_path, url):
    from claudio_maestro.app import create_app
    from claudio_maestro.config import Settings

    app = create_app(settings=Settings(home_dir=tmp_path / "plain-home", data_dir=tmp_path / "plain-data"))

    assert url not in {getattr(route, "path", None) for route in app.routes}
    with TestClient(
        app, base_url="http://127.0.0.1:6660",
        headers={"origin": "http://localhost:6660", "x-maestro": "1"},
    ) as client:
        assert client.post(url, json={"botId": "x"}).status_code in (404, 405)


@pytest.mark.parametrize("url", ROUTINE_URLS)
def test_e2e_routine_seeds_need_header_and_origin(seeded_app, url):
    client = seeded_app
    body = {"botId": client.bot["id"], "suggestions": SUGGESTIONS, "kind": "look", "code": "lookUnfinished"}

    assert client.post(url, json=body, headers={"x-maestro": ""}).status_code == 403
    assert client.post(url, json=body, headers={"origin": "http://evil.example"}).status_code == 403
    assert client.get(f"/api/bots/{client.bot['id']}/up-next").json()["items"] == []


@pytest.mark.parametrize("url", ROUTINE_URLS)
def test_e2e_routine_seeds_refuse_to_write_outside_the_e2e_database(seeded_app, monkeypatch, tmp_path, url):
    """The data folder the server was started with is not the throwaway one: nothing is written."""
    client = seeded_app
    bot_id = client.bot["id"]
    real_data_dir = os.environ["MAESTRO_DATA_DIR"]
    monkeypatch.setenv("MAESTRO_DATA_DIR", str(tmp_path / "somewhere-else" / "data"))
    body = {
        "botId": bot_id, "suggestions": SUGGESTIONS, "kind": "look", "code": "lookUnfinished",
        "before": TIDY_BEFORE, "after": TIDY_AFTER, "summary": TIDY_SUMMARY, "chats": 1, "tookMs": 1,
    }

    response = client.post(url, json=body)

    assert response.status_code == 403, response.text
    assert response.json()["detail"]["code"] == "not_e2e_database"
    monkeypatch.setenv("MAESTRO_DATA_DIR", real_data_dir)
    assert client.get(f"/api/bots/{bot_id}/up-next").json()["items"] == []
    assert client.get(f"/api/bots/{bot_id}/tidy-up").json()["tidyUp"]["last"] is None


def test_e2e_database_guard_accepts_only_the_isolated_layout(tmp_path):
    root = tmp_path / "maestro-e2e-abc"
    env = e2e.isolated_env({}, root, 6620)
    database = root / "data" / "maestro.db"

    e2e.require_e2e_database(database, env, tmp_path)  # does not raise
    for other in (tmp_path / "data" / "maestro.db", root / "data" / "other.db", Path.home() / ".local" / "share" / "maestro.db"):
        with pytest.raises(Exception) as refused:
            e2e.require_e2e_database(other, env, tmp_path)
        assert getattr(refused.value, "status_code", None) == 403


def _refused(database, env, tmp):
    with pytest.raises(Exception) as refused:
        e2e.require_e2e_database(database, env, tmp)
    assert getattr(refused.value, "status_code", None) == 403


def test_e2e_database_guard_wants_a_maestro_e2e_root_straight_inside_the_temporary_folder(tmp_path):
    # A layout that is well formed but not named `maestro-e2e-*`.
    named_wrong = tmp_path / "something-else"
    env = e2e.isolated_env({}, named_wrong, 6620)
    _refused(named_wrong / "data" / "maestro.db", env, tmp_path)

    # Named right, but not straight inside the temporary folder.
    nested = tmp_path / "deeper" / "maestro-e2e-abc"
    env = e2e.isolated_env({}, nested, 6620)
    _refused(nested / "data" / "maestro.db", env, tmp_path)
    e2e.require_e2e_database(nested / "data" / "maestro.db", env, tmp_path / "deeper")  # inside its own temporary folder it is fine

    # A link named right that leads out of the temporary folder is judged by where it goes.
    outside = tmp_path / "outside" / "real-root"
    outside.mkdir(parents=True)
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    (tmp / "maestro-e2e-link").symlink_to(outside)
    env = e2e.isolated_env({}, tmp / "maestro-e2e-link", 6620)
    _refused(tmp / "maestro-e2e-link" / "data" / "maestro.db", env, tmp)


def test_github_fixture_is_only_on_a_disposable_server(seeded_app, monkeypatch):
    client = seeded_app
    bot = client.bot["id"]
    url = f"/api/bots/{bot}/github?refresh=true"
    assert client.get(url).json()["status"] == "signed-out"
    assert client.post("/api/e2e/github", json={"status": "signed-in"}).is_success
    assert client.get(url).json()["login"] == "ana-demo"
    assert client.post("/api/e2e/github", json={"status": "other"}).status_code == 400
    monkeypatch.setenv("MAESTRO_DATA_DIR", "/wrong")
    assert client.post("/api/e2e/github", json={"status": "missing"}).status_code == 403


def test_github_fixture_absent_in_real_app(client):
    assert client.post("/api/e2e/github", json={"status": "signed-in"}).status_code == 404
