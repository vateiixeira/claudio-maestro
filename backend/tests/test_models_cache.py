"""Models list kept in SQLite and refreshed at most a few times a day."""

import asyncio
import json
from contextlib import closing
from pathlib import Path

import pytest

from claudio_maestro import db
from claudio_maestro.agent.fake import DEFAULT_SERVER_MODELS, FakeAgentFactory
from claudio_maestro.sessions import (
    FALLBACK_MODELS,
    MODELS_CACHE_KEY,
    MODELS_MAX_AGE,
    SessionManager,
    prune_superseded_models,
)

HOUR = 3600
NEW_INFO = {"models": [{"value": "opus-x", "displayName": "Opus X"}]}


class Clock:
    def __init__(self, now: float = 1_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class Env:
    def __init__(self, tmp_path: Path, info=None, clock=None) -> None:
        self.db_path = tmp_path / "maestro.db"
        db.init_db(self.db_path)
        self.clock = clock or Clock()
        self.events: list[dict] = []
        self.factory = FakeAgentFactory(server_info=info)

    def manager(self, cli_identity=None) -> SessionManager:
        return SessionManager(
            self.db_path,
            self.events.append,
            agent_factory=self.factory,
            clock=self.clock,
            cli_identity=cli_identity,
        )

    def updates(self) -> list[dict]:
        return [e for e in self.events if e["type"] == "models.updated"]

    def calls(self) -> int:
        return sum(c.server_info_calls for c in self.factory.clients)


def test_max_age_is_eight_hours():
    assert MODELS_MAX_AGE == 8 * HOUR


def test_fallback_only_without_stored_list(tmp_path):
    env = Env(tmp_path)
    assert env.manager().list_models() == FALLBACK_MODELS


@pytest.mark.anyio
async def test_stored_list_survives_new_manager(tmp_path):
    env = Env(tmp_path)
    first = env.manager()
    assert await first.refresh_models_if_stale() is True
    assert first.list_models() == DEFAULT_SERVER_MODELS

    second = env.manager()
    assert second.list_models() == DEFAULT_SERVER_MODELS
    assert second.list_models() != FALLBACK_MODELS


@pytest.mark.anyio
async def test_on_connected_queries_when_missing_and_publishes(tmp_path):
    env = Env(tmp_path)
    manager = env.manager()
    client = env.factory(None)
    await manager._on_connected(client)
    assert client.server_info_calls == 1
    assert len(env.updates()) == 1


@pytest.mark.anyio
async def test_on_connected_skips_when_fresh(tmp_path):
    env = Env(tmp_path)
    await env.manager().refresh_models_if_stale()
    manager = env.manager()
    client = env.factory(None)
    env.clock.now += 7 * HOUR
    await manager._on_connected(client)
    assert client.server_info_calls == 0


@pytest.mark.anyio
async def test_on_connected_queries_when_stale(tmp_path):
    env = Env(tmp_path)
    await env.manager().refresh_models_if_stale()
    env.factory.server_info = NEW_INFO
    manager = env.manager()
    client = env.factory(None)
    env.clock.now += 9 * HOUR
    await manager._on_connected(client)
    assert client.server_info_calls == 1
    assert [m["value"] for m in manager.list_models()] == ["opus-x"]
    assert [m["value"] for m in env.updates()[-1]["data"]["models"]] == ["opus-x"]
    assert [m["value"] for m in env.manager().list_models()] == ["opus-x"]


@pytest.mark.anyio
async def test_unchanged_list_does_not_publish_but_renews_time(tmp_path):
    env = Env(tmp_path)
    manager = env.manager()
    await manager.refresh_models_if_stale()
    env.clock.now += 9 * HOUR
    assert await manager.refresh_models_if_stale() is True
    assert len(env.updates()) == 1
    env.clock.now += 5 * HOUR  # fresh again relative to the renewed time
    assert await manager.refresh_models_if_stale() is False


@pytest.mark.anyio
async def test_empty_new_list_keeps_stored(tmp_path):
    env = Env(tmp_path)
    manager = env.manager()
    await manager.refresh_models_if_stale()
    env.factory.server_info = {"models": []}
    env.clock.now += 9 * HOUR
    await manager.refresh_models_if_stale()
    assert manager.list_models() == DEFAULT_SERVER_MODELS
    assert env.manager().list_models() == DEFAULT_SERVER_MODELS


@pytest.mark.anyio
async def test_refresh_uses_temporary_client_and_closes_it(tmp_path):
    env = Env(tmp_path)
    await env.manager().refresh_models_if_stale()
    assert len(env.factory.clients) == 1
    client = env.factory.clients[0]
    assert client.server_info_calls == 1
    assert client.options.cwd == Path.home() or client.options.cwd.exists()
    assert client.sent == []
    assert client.closed
    # No hooks, plugins or settings of the user or project run for this client.
    assert client.options.setting_sources == []


@pytest.mark.anyio
async def test_refresh_failure_is_swallowed(tmp_path):
    env = Env(tmp_path)
    env.factory.connect_error = "sem login"
    manager = env.manager()
    assert await manager.refresh_models_if_stale() is False
    assert manager.list_models() == FALLBACK_MODELS


@pytest.mark.anyio
async def test_periodic_task_refreshes_and_repeats(tmp_path):
    env = Env(tmp_path)
    manager = env.manager()
    ticks = asyncio.Queue()
    sleeps = 0

    async def fake_sleep(seconds):
        nonlocal sleeps
        sleeps += 1
        env.clock.now += seconds
        await ticks.get()

    task = asyncio.create_task(manager.run_models_refresh(8 * HOUR, sleep=fake_sleep))
    try:
        async with asyncio.timeout(2):
            while sleeps < 1:
                await asyncio.sleep(0)
            assert env.calls() == 1  # at startup, list absent
            env.factory.server_info = NEW_INFO
            ticks.put_nowait(None)  # 8 h later: stale
            while sleeps < 2:
                await asyncio.sleep(0)
        assert env.calls() == 2
        assert [m["value"] for m in manager.list_models()] == ["opus-x"]
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


@pytest.mark.anyio
async def test_periodic_task_idle_when_fresh_and_survives_failure(tmp_path):
    env = Env(tmp_path)
    await env.manager().refresh_models_if_stale()
    before = env.calls()
    manager = env.manager()
    seen = asyncio.Event()

    async def fake_sleep(seconds):
        seen.set()
        await asyncio.Event().wait()

    task = asyncio.create_task(manager.run_models_refresh(8 * HOUR, sleep=fake_sleep))
    async with asyncio.timeout(2):
        await seen.wait()
    assert env.calls() == before
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.anyio
async def test_periodic_task_survives_failure(tmp_path):
    env = Env(tmp_path)
    env.factory.connect_error = "falhou"
    manager = env.manager()
    seen = asyncio.Event()

    async def fake_sleep(seconds):
        seen.set()
        await asyncio.Event().wait()

    task = asyncio.create_task(manager.run_models_refresh(8 * HOUR, sleep=fake_sleep))
    async with asyncio.timeout(2):
        await seen.wait()
    assert not task.done()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


def test_models_cache_lives_in_app_state(tmp_path):
    env = Env(tmp_path)
    with db.connect(env.db_path) as conn:
        assert conn.execute(
            "SELECT 1 FROM app_state WHERE key = 'models_cache'"
        ).fetchone() is None


@pytest.mark.anyio
async def test_models_refresh_client_keeps_the_sdk_entrypoint(tmp_path):
    env = Env(tmp_path)
    await env.manager().refresh_models_if_stale()
    assert [c.options.entrypoint for c in env.factory.clients] == [None]


@pytest.mark.anyio
async def test_force_refresh_asks_even_when_fresh(tmp_path):
    env = Env(tmp_path, info=NEW_INFO)
    manager = env.manager()
    assert await manager.refresh_models_if_stale() is True
    assert await manager.refresh_models_if_stale() is False
    assert await manager.refresh_models_if_stale(force=True) is True
    assert env.calls() == 2


# The list follows the CLI it came from -----------------------------------------------


class Identity:
    def __init__(self, path: str | None = "/opt/bin/claude", version: str = "2.1.292") -> None:
        self.value = {"path": path, "version": version}

    def __call__(self) -> dict:
        return dict(self.value)


@pytest.mark.anyio
async def test_list_from_another_cli_is_stale_at_startup(tmp_path):
    env = Env(tmp_path)
    await env.manager(Identity("/opt/bin/claude", "2.1.292")).refresh_models_if_stale()
    env.factory.server_info = NEW_INFO
    # Restart with MAESTRO_CLAUDE_CLI=bundled: the stored list came from the other CLI.
    manager = env.manager(Identity(None, "2.1.284"))
    assert await manager.refresh_models_if_stale() is True
    assert [m["value"] for m in manager.list_models()] == ["opus-x"]
    # Now it belongs to the bundled CLI and is fresh again.
    assert await env.manager(Identity(None, "2.1.284")).refresh_models_if_stale() is False


@pytest.mark.anyio
async def test_list_from_the_same_cli_stays_fresh(tmp_path):
    env = Env(tmp_path)
    await env.manager(Identity()).refresh_models_if_stale()
    assert await env.manager(Identity()).refresh_models_if_stale() is False
    assert env.calls() == 1


@pytest.mark.anyio
async def test_new_version_of_the_same_path_is_stale(tmp_path):
    env = Env(tmp_path)
    await env.manager(Identity()).refresh_models_if_stale()
    assert await env.manager(Identity(version="2.1.295")).refresh_models_if_stale() is True


@pytest.mark.anyio
async def test_cli_changing_while_running_makes_the_list_stale(tmp_path):
    env = Env(tmp_path)
    identity = Identity()
    manager = env.manager(identity)
    await manager.refresh_models_if_stale()
    assert await manager.refresh_models_if_stale() is False
    identity.value = {"path": "/opt/bin/claude", "version": "2.1.295"}
    assert await manager.refresh_models_if_stale() is True
    assert await manager.refresh_models_if_stale() is False


@pytest.mark.anyio
async def test_list_stored_without_cli_is_stale_when_the_cli_is_known(tmp_path):
    env = Env(tmp_path)
    await env.manager().refresh_models_if_stale()  # old format: no "cli" saved
    assert await env.manager(Identity()).refresh_models_if_stale() is True


@pytest.mark.anyio
async def test_on_connected_refetches_when_the_cli_changed(tmp_path):
    env = Env(tmp_path)
    await env.manager(Identity()).refresh_models_if_stale()
    manager = env.manager(Identity(version="2.1.295"))
    client = env.factory(None)
    await manager._on_connected(client)
    assert client.server_info_calls == 1


@pytest.mark.anyio
@pytest.mark.parametrize("fail", [False, True, "cancel"])
async def test_catalog_auth_survives_until_client_close(tmp_path, fail):
    import json

    from claudio_maestro import config

    folder = config.claude_config_dir()
    folder.mkdir(parents=True)
    (folder / "settings.json").write_text(json.dumps({
        "env": {"ANTHROPIC_API_KEY": "catalog-fake"}, "apiKeyHelper": "printf fake",
        "hooks": {"SessionStart": ["bad"]}, "enabledPlugins": {"bad": True},
    }))
    env = Env(tmp_path)
    manager = env.manager()
    paths = []
    closed = []

    def factory(options):
        assert options.env == {"ANTHROPIC_API_KEY": "catalog-fake"}
        assert options.setting_sources == []
        path = Path(options.settings)
        paths.append(path)
        assert json.loads(path.read_text()) == {"apiKeyHelper": "printf fake"}
        client = env.factory(options)
        original_close = client.close

        async def close():
            assert path.exists()
            closed.append(True)
            await original_close()

        client.close = close
        if fail == "cancel":
            async def connect():
                raise asyncio.CancelledError
            client.connect = connect
        return client

    manager._agent_factory = factory
    if fail:
        env.factory.connect_error = "fake failure"
    if fail == "cancel":
        with pytest.raises(asyncio.CancelledError):
            await manager.refresh_models_if_stale()
    else:
        assert await manager.refresh_models_if_stale() is not fail
    assert closed == [True]
    assert len(paths) == 1 and not paths[0].exists()


# Versions the CLI still lists after an alias moved on ------------------------


def _model(value: str, name: str) -> dict:
    return {"value": value, "displayName": name, "description": "", "supportsEffort": True,
            "supportedEffortLevels": []}


CLI_MODELS = [
    _model("default", "Default (recommended)"),
    _model("opus", "Opus 5.5"),
    _model("fable", "Fable 5.2"),
    _model("sonnet", "Sonnet 5.5"),
    _model("haiku", "Haiku 5.5"),
    _model("claude-fable-5-1", "Fable 5.1"),
    _model("claude-haiku-4-5-20251001", "Haiku 4.5"),
    _model("claude-opus-4-8", "Opus 4.8"),
    _model("claude-opus-5-5", "Opus 5.5"),
    _model("claude-sonnet-4-6", "Sonnet 4.6"),
]


def test_prune_drops_versions_an_alias_already_covers():
    pruned = prune_superseded_models(CLI_MODELS)
    assert [m["value"] for m in pruned] == ["default", "opus", "fable", "sonnet", "haiku"]


def test_prune_keeps_what_no_alias_covers():
    models = [
        _model("opus", "Opus 5.5"),
        _model("claude-opus-6", "Opus 6"),  # newer than the alias
        _model("claude-mythos-5-2", "Mythos 5.2"),  # family without an alias
        _model("claude-sonnet-5", "Sonnet 5"),  # no alias for sonnet in this list
        _model("claude-haiku-4-5", "Haiku"),  # no version in the name
    ]
    assert prune_superseded_models(models) == models


def test_prune_keeps_everything_when_the_alias_has_no_version():
    models = [_model("haiku", "Haiku"), _model("claude-haiku-4-5", "Haiku 4.5")]
    assert prune_superseded_models(models) == models


def test_prune_reads_the_family_of_an_alias_with_a_suffix():
    models = [_model("opus[1m]", "Opus 5.5 (1M)"), _model("claude-opus-4-8", "Opus 4.8")]
    assert [m["value"] for m in prune_superseded_models(models)] == ["opus[1m]"]


@pytest.mark.anyio
async def test_fetched_list_is_pruned_before_it_is_stored(tmp_path):
    env = Env(tmp_path, info={"models": CLI_MODELS})
    manager = env.manager()
    assert await manager.refresh_models_if_stale() is True
    expected = ["default", "opus", "fable", "sonnet", "haiku"]
    assert [m["value"] for m in manager.list_models()] == expected
    assert [m["value"] for m in env.updates()[-1]["data"]["models"]] == expected
    assert [m["value"] for m in _stored_values(env.db_path)] == expected


def test_stored_list_with_old_versions_is_pruned_on_load(tmp_path):
    env = Env(tmp_path)
    with closing(db.connect(env.db_path)) as conn:
        conn.execute(
            "INSERT INTO app_state (key, value) VALUES (?, ?)",
            (MODELS_CACHE_KEY, json.dumps({"models": CLI_MODELS, "fetched_at": env.clock.now})),
        )
    manager = env.manager()
    expected = ["default", "opus", "fable", "sonnet", "haiku"]
    assert [m["value"] for m in manager.list_models()] == expected
    assert [m["value"] for m in _stored_values(env.db_path)] == expected


def _stored_values(db_path: Path) -> list[dict]:
    with closing(db.connect(db_path)) as conn:
        row = conn.execute(
            "SELECT value FROM app_state WHERE key = ?", (MODELS_CACHE_KEY,)
        ).fetchone()
    return json.loads(row["value"])["models"]
