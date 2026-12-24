import asyncio
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from claudio_maestro.app import create_app

APP_ORIGIN = "http://localhost:6600"
BACKEND_URL = "http://127.0.0.1:6660"


@pytest.hookimpl(optionalhook=True)
def pytest_xdist_auto_num_workers(config: pytest.Config) -> int | None:
    """`-n auto` uses half the cores on a developer's machine, which is also running the app.

    On the CI, or with `PYTEST_XDIST_AUTO_NUM_WORKERS` set, xdist decides (every core).
    """
    if os.environ.get("CI") or os.environ.get("PYTEST_XDIST_AUTO_NUM_WORKERS"):
        return None
    return max(1, (os.process_cpu_count() or 1) // 2)


@pytest.fixture
def anyio_backend() -> str:
    """Async tests (`@pytest.mark.anyio`) run on asyncio only."""
    return "asyncio"


@pytest.fixture(autouse=True)
def no_real_sdk_history(monkeypatch: pytest.MonkeyPatch) -> None:
    """Default history functions must never reach the real SDK in tests."""
    monkeypatch.setattr("claudio_maestro.history.sdk_list_sessions", lambda directory: [])
    monkeypatch.setattr(
        "claudio_maestro.history.sdk_get_session_messages", lambda session_id, directory: []
    )
    monkeypatch.setattr(
        "claudio_maestro.history.sdk_read_tool_results", lambda session_id, directory: {}
    )
    monkeypatch.setattr(
        "claudio_maestro.history.sdk_session_file_mtime", lambda session_id, directory: None
    )
    monkeypatch.setattr(
        "claudio_maestro.history.sdk_session_file_exists", lambda session_id, directory: None
    )
    monkeypatch.setattr(
        "claudio_maestro.history.sdk_read_transcript", lambda session_id, directory, *, limit=None: None
    )
    monkeypatch.setattr("claudio_maestro.history.sdk_read_edits", lambda session_id, directory: [])
    monkeypatch.setattr("claudio_maestro.history.sdk_read_context", lambda session_id, directory: None)
    monkeypatch.setattr(
        "claudio_maestro.history.sdk_get_session_info", lambda session_id, directory: None
    )
    monkeypatch.setattr("claudio_maestro.history.sdk_folder_signature", lambda directory: None)
    monkeypatch.setattr("claudio_maestro.history.sdk_session_file", lambda session_id, directory: None)

    async def no_worktrees(repo):
        return []

    # The index would start git processes on every sync; slow and racy against the app's
    # startup sync. Tests of `git_worktrees` itself use history_fakes.REAL_GIT_WORKTREES.
    monkeypatch.setattr("claudio_maestro.history.git_worktrees", no_worktrees)
    monkeypatch.setattr(
        "claudio_maestro.sessions.sdk_rename_session", lambda session_id, title, directory: None
    )
    monkeypatch.setattr("claudio_maestro.sessions.sdk_history_exists", lambda session_id, cwd: False)

    def no_real_agent(options):
        raise RuntimeError("Os testes não podem criar o cliente real do SDK.")

    monkeypatch.setattr("claudio_maestro.sessions.default_agent_factory", no_real_agent)


@pytest.fixture(autouse=True)
def no_real_folder_picker(monkeypatch: pytest.MonkeyPatch) -> None:
    """The native folder picker (zenity) is never opened in tests."""

    async def no_real_zenity(*argv, **kwargs):
        raise FileNotFoundError("zenity")

    monkeypatch.setattr("claudio_maestro.picker.default_spawn", no_real_zenity)


@pytest.fixture(autouse=True)
def no_real_digest_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """The digest agent never reaches the real SDK in tests."""

    def no_real_query(*, prompt, options):
        raise RuntimeError("Os testes não podem chamar o SDK real no agente de resumos.")

    monkeypatch.setattr("claudio_maestro.digest.model._sdk_query", no_real_query)
    monkeypatch.setattr(
        "claudio_maestro.digest.model._sdk_delete", lambda session_id, directory: None
    )


@pytest.fixture(autouse=True)
def no_real_update_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """The release check never reaches GitHub in tests."""

    def no_network(*args, **kwargs):
        raise RuntimeError("Os testes não podem consultar o GitHub.")

    monkeypatch.setattr("claudio_maestro.updates._get_latest", no_network)


@pytest.fixture(autouse=True)
def no_real_claude_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """The check of the latest `claude` version never reaches storage.googleapis.com in tests."""

    def no_network(*args, **kwargs):
        raise RuntimeError("Os testes não podem consultar a última versão do Claude.")

    monkeypatch.setattr("claudio_maestro.claudecli._get_latest_version", no_network)


@pytest.fixture(autouse=True)
def no_real_usage_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """The usage check never reaches api.anthropic.com in tests."""

    def no_network(*args, **kwargs):
        raise RuntimeError("Os testes não podem consultar o uso da assinatura.")

    monkeypatch.setattr("claudio_maestro.usage._get_usage", no_network)


@pytest.fixture(autouse=True)
def sdk_connect_attempts(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> list[object]:
    """No test starts the real `claude` through the SDK. This covers both ways the app
    builds the real client (`default_agent_factory` and `sdk_agent_factory`): it cuts the
    SDK's own `connect`, which is what starts the process, and records each attempt.
    Stubs injected as `sdk_client` never reach it. Some files connect the real client on
    purpose, with the process replaced by a fake CLI or by a patched launch, so they are
    left alone."""
    attempts: list[object] = []
    if request.node.path.name in (
        "test_agent_spawn.py",
        "test_sdk_mcp_reattach.py",
        "test_sdk_over_agentd.py",
        "test_sessions_restart.py",
    ):
        return attempts

    async def no_real_connect(self, *args, **kwargs):
        attempts.append(self)
        raise RuntimeError("Os testes não podem conectar ao SDK real.")

    monkeypatch.setattr("claude_agent_sdk.ClaudeSDKClient.connect", no_real_connect)
    return attempts


@pytest.fixture(autouse=True)
def no_real_claude_cli(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """The real `claude` is never run in tests: no system CLI is found, and
    `claude update` refuses. test_claudecli.py runs the real runners on fake scripts."""
    if request.node.path.name == "test_claudecli.py" and request.node.name.startswith(
        ("test_run_version_command", "test_run_update_command")
    ):
        return

    def no_version(path):
        return None

    async def no_update(argv, timeout):
        raise RuntimeError("Os testes não podem rodar o claude real.")

    monkeypatch.setattr("claudio_maestro.claudecli.run_version_command", no_version)
    monkeypatch.setattr("claudio_maestro.claudecli.run_update_command", no_update)


@pytest.fixture(autouse=True)
def no_usage_background_check(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests that build `Settings(...)` by hand do not pass `usage_check=False`, so the
    periodic check and the end-of-turn refresh would run, log an error and publish
    `app.usage` on the socket, which makes other tests flaky. Only the usage tests
    keep the real scheduling."""
    if request.node.path.name in ("test_usage.py", "test_usage_api.py"):
        return

    async def no_periodic(self, initial_delay, interval):
        return None

    monkeypatch.setattr("claudio_maestro.usage.UsageChecker.run_periodic", no_periodic)
    monkeypatch.setattr("claudio_maestro.usage.UsageChecker.wants_refresh", lambda self: False)


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point home and data dirs to temporary folders in every test."""
    home = tmp_path / "home"
    data = tmp_path / "data"
    home.mkdir()
    monkeypatch.setenv("MAESTRO_HOME", str(home))
    monkeypatch.setenv("MAESTRO_DATA_DIR", str(data))
    # Ports from the developer's shell must not leak into tests that expect the defaults.
    monkeypatch.delenv("MAESTRO_PORT", raising=False)
    monkeypatch.delenv("MAESTRO_DEV_PORT", raising=False)
    monkeypatch.delenv("MAESTRO_PREVIEW_PORT", raising=False)
    # Tests that start the app with the real agent must not launch an agentd process.
    monkeypatch.setenv("MAESTRO_AGENTD", "0")
    # The update check never runs by default in tests (no request to GitHub).
    monkeypatch.setenv("MAESTRO_UPDATE_CHECK", "0")
    # The latest-claude check never runs by default in tests (no request to Google storage).
    monkeypatch.setenv("MAESTRO_CLAUDE_CHECK", "0")
    # The usage check never runs by default in tests (no request to Anthropic).
    monkeypatch.setenv("MAESTRO_USAGE_CHECK", "0")
    # The CLI history watcher never looks at the real ~/.claude.
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude-config"))
    # Codex tests explicitly provide a fake executable or transport.
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-config"))
    monkeypatch.setenv("MAESTRO_CODEX_CLI", str(tmp_path / "codex-unavailable"))


@pytest.fixture(autouse=True)
def no_real_run_mode(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """The app never runs the real detection (it would call `systemctl show`) in tests."""
    if request.node.module.__name__.endswith("test_runmode"):
        return  # those tests exercise the real detection with fakes of their own
    from claudio_maestro import runmode

    monkeypatch.setattr(runmode, "current_run_mode", lambda **kw: runmode.RunMode("unknown"))


@pytest.fixture
def home(tmp_path: Path) -> Path:
    return (tmp_path / "home").resolve()


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    return tmp_path / "data"


@pytest.fixture
def client():
    """Client that looks like the frontend: valid Host and Origin."""
    with TestClient(
        create_app(), base_url=BACKEND_URL, headers={"origin": APP_ORIGIN, "x-maestro": "1"}
    ) as c:
        yield c


@pytest.fixture(autouse=True)
def fresh_fetch_registry() -> None:
    """What the app remembers about `git fetch` never leaks from one test to the next."""
    from claudio_maestro import gitfetch

    gitfetch.registry.reset()


@pytest.fixture(autouse=True)
def no_real_gh(monkeypatch):
    """Even a test that creates an event rule must never touch the developer's gh."""
    spawn = asyncio.create_subprocess_exec

    async def isolated(program, *args, **kwargs):
        if program == "gh":
            raise FileNotFoundError("gh")
        return await spawn(program, *args, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", isolated)
