"""Application assembly: settings, database, middleware and routes."""

import asyncio
import logging
import os
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, closing, suppress
from pathlib import Path
from typing import Any

from fastapi import FastAPI

from claudio_maestro import db, gitinfo, history, malloc, projects, runmode, selfupdate
from claudio_maestro.activity import ActivityReader, SessionFile
from claudio_maestro.agent.agentd_client import AgentdClient
from claudio_maestro.agent.base import AgentFactory
from claudio_maestro.agent.sdk_client import clean_inherited_env
from claudio_maestro.api import router
from claudio_maestro.api.editor import SpawnEditor, spawn_detached
from claudio_maestro.automations.engine import AutomationEngine
from claudio_maestro.bots import background as bot_background
from claudio_maestro.bots.service import BotService
from claudio_maestro.claudecli import CACHE_SECONDS as CLAUDE_CLI_CACHE_SECONDS
from claudio_maestro.claudecli import ClaudeCli, ClaudeCliResolver
from claudio_maestro.claudeprofile import profile_environment
from claudio_maestro.cliwatch import CliWatcher
from claudio_maestro.codexcli import CodexCli
from claudio_maestro.commands import CommandCatalog
from claudio_maestro.config import (
    Settings,
    app_ports,
    backend_port,
    claude_projects_dir,
    legacy_data_dir,
    load_settings,
)
from claudio_maestro.digest.model import DigestModel, SdkDigestModel
from claudio_maestro.digest.service import AGENT_DIR_NAME, DigestService
from claudio_maestro.envpath import release_maestro_venv
from claudio_maestro.events import EventHub
from claudio_maestro.filesearch import FileIndex
from claudio_maestro.frontend_static import mount_frontend
from claudio_maestro.github.service import Watcher as GitHubWatcher
from claudio_maestro.gitmonitor import GitMonitor
from claudio_maestro.orchestration import OrchestrationService
from claudio_maestro.orchestration import load_settings as load_orchestration_settings
from claudio_maestro.orchestration import retention as orchestration_retention
from claudio_maestro.orchestration.origin import OriginResolver
from claudio_maestro.picker import PickFolder
from claudio_maestro.picker import pick_folder as system_pick_folder
from claudio_maestro.runmode import RunMode
from claudio_maestro.runtime_rpc import BIN_DIRNAME, SOCKET_FILENAME, identity
from claudio_maestro.runtime_rpc.launcher import write_launcher
from claudio_maestro.runtime_rpc.server import RuntimeServer
from claudio_maestro.security import (
    BodySizeLimitMiddleware,
    HostOriginMiddleware,
    allowed_hosts,
    allowed_origins,
)
from claudio_maestro.sessions import (
    HistoryExists,
    RenameSession,
    SessionError,
    SessionManager,
)
from claudio_maestro.terminal import TerminalManager
from claudio_maestro.textindex import INDEX_FILENAME, TextIndex
from claudio_maestro.updates import FetchRelease, UpdateChecker, fetch_latest_release
from claudio_maestro.usage import FetchUsage, UsageChecker
from claudio_maestro.usage import fetch_usage as default_fetch_usage

logger = logging.getLogger(__name__)


def publish_synced(publish: Callable[[dict[str, Any]], None], project_ids: set[int]) -> None:
    """Tell the frontend to reload these projects' sessions."""
    for project_id in sorted(project_ids):
        publish(
            {"session_id": None, "seq": 0, "type": "project.synced",
             "data": {"project_id": project_id}}
        )


def create_app(
    settings: Settings | None = None,
    agent_factory: AgentFactory | None = None,
    history_exists: HistoryExists | None = None,
    rename_session: RenameSession | None = None,
    list_sessions: history.ListSessions | None = None,
    get_session_messages: history.GetSessionMessages | None = None,
    read_tool_results: history.ReadToolResults | None = None,
    spawn_editor: SpawnEditor | None = None,
    pick_folder: PickFolder | None = None,
    refresh_models: bool | None = None,
    session_file: SessionFile | None = None,
    plan_sweep: bool | None = None,
    digest_model: DigestModel | None = None,
    ports: tuple[int, ...] | None = None,
    frontend_dir: Path | None = None,
    agentd: bool | None = None,
    fetch_release: FetchRelease | None = None,
    git_fetch: gitinfo.FetchUpstream | None = None,
    fetch_usage: FetchUsage | None = None,
    restart: Callable[[], None] | None = None,
    run_mode: RunMode | None = None,
    self_updater: Callable[..., Any] | None = None,
    claude_cli: ClaudeCliResolver | None = None,
    terminal_env_overrides: dict[str, str] | None = None,
    fetch_codex_version: Callable[[], str | None] | None = None,
) -> FastAPI:
    """Build the app. Without `settings`, they are read from the environment at startup.

    `agent_factory`, `history_exists`, `rename_session`, `list_sessions` and
    `get_session_messages` default to the real SDK; tests pass fakes.
    `refresh_models` turns on the periodic refresh of the models list, which starts
    a throwaway agent client: by default it runs only with the real agent, so
    tests with a fake factory keep seeing only the clients of their sessions.
    `plan_sweep` turns on the periodic reread of plan progress (same default).
    `digest_model` defaults to the real SDK; the agent only calls it when enabled or asked.
    `ports`: (Vite, backend[, preview]); None reads `MAESTRO_DEV_PORT`, `MAESTRO_PORT` and `MAESTRO_PREVIEW_PORT`.
    `frontend_dir`: the built frontend to serve at the root; None (development) serves only the API.
    `agentd`: keep sessions across restarts. None turns it on only with the real agent and
    when `MAESTRO_AGENTD` is not `0`.
    `fetch_release` replaces the GitHub read of the latest release (tests pass fakes).
    `git_fetch` replaces `gitinfo.fetch_upstream`, the one thing that reaches a git remote.
    `fetch_usage` replaces the read of the subscription usage (tests pass fakes).
    `restart`: called to restart the app in place (the CLI passes it); None disables the update button.
    `run_mode`: where the app runs; None detects it.
    `self_updater`: factory of the updater, called with `publish`, `data_dir` and `restart` (tests pass fakes).
    `claude_cli`: which `claude` the SDK starts; None builds the real resolver (it only reads the
    machine when running the real agent).
    `terminal_env_overrides`: environment variables set in the shells of the session terminals
    (tests pass a temporary `HOME`, so the user's `~/.bashrc` stays out of them).
    `fetch_codex_version`: replaces the release lookup for the Codex CLI.
    """

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        clean_inherited_env()
        # Sessions must not see the venv of the Maestro (`uv run` exports it).
        release_maestro_venv()
        app.state.settings = settings or load_settings()
        with profile_environment(app.state.settings):
            async with initialized_lifespan(app):
                yield

    @asynccontextmanager
    async def initialized_lifespan(app: FastAPI) -> AsyncIterator[None]:
        malloc.limit_arenas()  # before the first worker thread
        app.state.restart = restart
        db.init_db(app.state.settings.db_path)
        with closing(db.connect(app.state.settings.db_path)) as conn:
            projects.ensure_scratch_project(conn, app.state.settings.data_dir)
        app.state.hub = EventHub()
        app.state.spawn_editor = spawn_editor or spawn_detached
        app.state.pick_folder = pick_folder or system_pick_folder
        # Only one system folder picker open at a time.
        app.state.pick_lock = asyncio.Lock()
        app.state.git_monitor = GitMonitor(
            app.state.settings.db_path, app.state.hub, fetch=git_fetch
        )
        app.state.updates = UpdateChecker(
            app.state.hub.publish,
            enabled=app.state.settings.update_check,
            fetch=fetch_release or fetch_latest_release,
        )
        app.state.run_mode = run_mode or await asyncio.to_thread(runmode.current_run_mode)
        app.state.update_result = selfupdate.take_update_result(app.state.settings.data_dir)
        make_updater = self_updater or (
            lambda publish, data_dir, restart: selfupdate.SelfUpdater(
                selfupdate.REPO_ROOT, data_dir, publish, restart=restart
            )
        )
        app.state.self_updater = make_updater(
            publish=app.state.hub.publish, data_dir=app.state.settings.data_dir, restart=app.state.restart
        )
        app.state.usage = UsageChecker(
            app.state.hub.publish,
            # The subscription counter belongs to the default login, not API billing.
            enabled=app.state.settings.usage_check and app.state.settings.claude_auth_dir is None,
            fetch=fetch_usage or default_fetch_usage,
            cache_path=app.state.settings.data_dir / "usage.json",
        )
        # One-off tasks (e.g. syncing a new project), cancelled on shutdown.
        app.state.background = set()

        def refresh_git(project_id: int) -> None:
            task = asyncio.create_task(
                app.state.git_monitor.refresh_project(project_id, force=True)
            )
            app.state.background.add(task)
            task.add_done_callback(app.state.background.discard)

        def on_turn_end(project_id: int) -> None:
            refresh_git(project_id)
            if app.state.usage.wants_refresh():
                task = asyncio.create_task(app.state.usage.refresh())
                app.state.background.add(task)
                task.add_done_callback(app.state.background.discard)

        def finish_for_deliveries(session_id: str, finished_at: int) -> None:
            # "Entregas": the digest service records the click and queues the summary.
            task = asyncio.create_task(app.state.digest.record_finish(session_id, finished_at))
            app.state.background.add(task)
            task.add_done_callback(app.state.background.discard)

        use_agentd = agentd if agentd is not None else agent_factory is None
        new_through_agentd = os.environ.get("MAESTRO_AGENTD", "1") != "0"
        app.state.agentd = (
            AgentdClient(app.state.settings.data_dir, spawn_allowed=new_through_agentd)
            if use_agentd else None
        )
        # Sessions outlive a restart of the app only when new ones also go through the agentd.
        app.state.agentd_new_sessions = app.state.agentd is not None and new_through_agentd
        app.state.claude_cli = claude_cli or ClaudeCliResolver()
        app.state.codex_cli = CodexCli(
            app.state.settings.home_dir, app.state.hub.publish, fetch_codex_version,
        )

        def cli_identity() -> dict[str, Any]:
            cli = app.state.claude_cli.current()
            return {"path": cli.path, "version": cli.version}

        async def on_cli_change(old: ClaudeCli, new: ClaudeCli) -> None:
            # The models list is stale now (it tells which CLI it came from). Fetching starts
            # a client, so it does not hold the reading that noticed the change.
            task = asyncio.create_task(app.state.sessions.refresh_models_if_stale())
            app.state.background.add(task)
            task.add_done_callback(app.state.background.discard)

        if app.state.claude_cli.on_change is None:
            app.state.claude_cli.on_change = on_cli_change
        if app.state.claude_cli.publish is None:
            app.state.claude_cli.publish = app.state.hub.publish
        real_agent = agent_factory is None
        if real_agent:
            # Up to 5 s if `claude --version` hangs; then the bundled CLI is used.
            await app.state.claude_cli.refresh()
            from claudio_maestro.agent.sdk_client import sdk_agent_factory
            from claudio_maestro.sessions import provider_factory

            # Claude sessions use the SDK factory; other providers have their own clients.
            factory = provider_factory(sdk_agent_factory(app.state.claude_cli.cli_path))
        else:
            factory = agent_factory
        app.state.textindex = TextIndex(
            app.state.settings.db_path, app.state.settings.data_dir / INDEX_FILENAME, session_file
        )
        def remote_reconnect_allowed(record) -> bool:
            # This gates automatic starts only, not project tools or manual sends.
            return app.state.settings.remote_reconnect

        def publish_session_event(event: dict) -> None:
            app.state.hub.publish(event)
            # The orchestration watches what its workers do; it exists once the sessions do.
            orchestration = getattr(app.state, "orchestration", None)
            if orchestration is not None:
                orchestration.on_session_event(event)
            bots = getattr(app.state, "bots", None)
            if bots is not None:
                bots.on_session_event(event)
            # The runs of the automations of projects close with the turn that carried them.
            engine = getattr(app.state, "automation_engine", None)
            if engine is not None:
                engine.on_session_event(event)
            # A Look around (and a tidy-up) ends with the turn that carried it.
            routines = getattr(app.state, "routines", None)
            if routines is not None:
                routines.on_session_event(event)

        app.state.sessions = SessionManager(
            app.state.settings.db_path,
            publish_session_event,
            agent_factory=factory,
            history_exists=history_exists,
            rename_session=rename_session,
            idle_timeout=app.state.settings.idle_timeout_seconds,
            finished_after_days=app.state.settings.finished_after_days,
            list_sessions=list_sessions,
            get_session_messages=get_session_messages,
            read_tool_results=read_tool_results,
            on_turn_end=on_turn_end,
            on_finished=finish_for_deliveries,
            agentd=app.state.agentd,
            agentd_new_sessions=new_through_agentd,
            cli_identity=cli_identity,
            text_index=app.state.textindex,
            claude_projects=app.state.settings.claude_projects_dir,
            scratch_root=projects.scratch_root(app.state.settings.data_dir),
            session_env=lambda session_id: identity.session_env(
                app.state.settings.db_path,
                app.state.settings.data_dir,
                session_id,
                os.environ.get("PATH", ""),
            ),
            remote_reconnect_allowed=remote_reconnect_allowed,
            close_terminal=lambda session_id: app.state.terminals.kill(
                session_id, interrupted=True
            ),
        )
        # Before any conversation is loaded: the cards of the orchestration's mail in a history
        # are shown as such.
        origin_resolver = OriginResolver(app.state.settings.db_path)
        app.state.sessions.set_origin_provider(
            origin_resolver.resolve, origin_resolver.snapshot
        )
        # What the agentd may still hold, for the Remote Control reconnect below; `None`
        # when it could not be asked (nothing is reconnected then).
        agentd_held: set[str] | None = None
        try:
            agentd_held = await app.state.sessions.reattach_all()
        except Exception:
            # Sessions that could not be reattached show as interrupted; the app must start.
            logger.exception("Falha ao religar as sessões do agentd")
        try:
            # Turns the CLI ended before the app went away do not show as interrupted.
            await app.state.sessions.settle_ended_turns(agentd_held)
        except Exception:
            logger.exception("Falha ao conferir os turnos interrompidos")
        try:
            # Crons die with their process: a session no process kept has none left.
            await app.state.sessions.forget_dead_crons(agentd_held)
        except Exception:
            logger.exception("Falha ao apagar os agendamentos de sessões sem processo")
        app.state.commands = CommandCatalog(app.state.sessions.agent_factory)
        # What the `orchestration.*` methods of the socket and the person's routes run on. The screens
        # hear about every change by `orchestration.changed` (no session, no data) and read again.
        app.state.orchestration = OrchestrationService(
            app.state.settings.db_path,
            app.state.sessions,
            lambda: load_orchestration_settings(app.state.settings.db_path),
            on_changed=lambda: app.state.hub.publish(
                {"session_id": None, "seq": 0, "type": "orchestration.changed", "data": {}}
            ),
        )
        # The bots: the preamble and launch policy of their conversations, and the person's routes.
        app.state.bots = BotService(
            app.state.settings.db_path,
            app.state.settings.data_dir,
            app.state.sessions,
            app.state.orchestration,
            on_changed=lambda: app.state.hub.publish(
                {"session_id": None, "seq": 0, "type": "bots.changed", "data": {}}
            ),
            on_event=lambda type_, data: app.state.hub.publish(
                {"session_id": None, "seq": 0, "type": type_, "data": data}
            ),
        )
        # The automations: built before the bots start, because the runner of the bots takes the bot service's hook
        # for the end of a turn. The scheduler runs as a task below (only with `automations`); the methods of the
        # socket answer either way. A deleted bot takes its automations along (the engine sets the hook).
        app.state.automation_engine = AutomationEngine(
            app.state.settings.db_path,
            bots=app.state.bots,
            sessions=app.state.sessions,
            on_changed=lambda: app.state.hub.publish(
                {"session_id": None, "seq": 0, "type": "automations.changed", "data": {}}
            ),
            scheduler_on=app.state.settings.automations,
        )
        app.state.automations = app.state.automation_engine.service
        app.state.routines = app.state.automation_engine.routines
        # A worker that starts for a bot's item moves it and tells its owner after the commit.
        app.state.orchestration.on_item_written = app.state.bots.items_written
        try:
            # Every bot's folder is made whole (the files the Maestro writes, the skill links).
            await app.state.bots.start(agentd_held)
        except Exception:
            logger.exception("Falha ao conferir as pastas dos bots")
        try:
            # A Look around or a tidy-up the last process left open ends as interrupted, its conversation stopped. After
            # `reattach_all`, and whether or not the scheduler runs: nothing else would ever close it.
            await bot_background.close_abandoned(app.state.bots, int(time.time() * 1000))
        except Exception:
            logger.exception("Falha ao fechar os runs de fundo que o último processo deixou abertos")
        try:
            # Mail the queue kept across the restart goes to its conversations now.
            await app.state.orchestration.delivery.start()
        except Exception:
            logger.exception("Falha ao retomar a entrega do correio da orquestração")
        try:
            # Workers whose conversation did not come back from the restart are told to their coordinator.
            await app.state.orchestration.turnstops.start(agentd_held)
        except Exception:
            logger.exception("Falha ao conferir os workers da orquestração depois do reinício")
        try:
            # Workers that finished and close by themselves: the counts that were running go on.
            await app.state.orchestration.autorelease.start()
        except Exception:
            logger.exception("Falha ao retomar o fechamento automático dos workers")
        # The socket and the `maestro` command; the app starts even when they cannot.
        app.state.runtime = RuntimeServer(
            app.state.settings.data_dir / SOCKET_FILENAME,
            app.state.settings.db_path,
            app.state,
        )
        if await app.state.runtime.start():
            # Only the backend that owns the socket writes the command: another one on
            # the same data folder (a worktree) must not point it at its own python.
            try:
                write_launcher(app.state.settings.data_dir / BIN_DIRNAME)
            except Exception:
                logger.exception("Falha ao gravar o comando maestro")

        async def send_terminal_message(session_id: str, text: str) -> bool:
            """The output of a play button run goes to the session as a user message."""
            try:
                await app.state.sessions.send(session_id, text)
            except SessionError:
                return False
            return True

        app.state.terminals = TerminalManager(
            send_message=send_terminal_message, env_overrides=terminal_env_overrides
        )
        app.state.files = FileIndex()
        app.state.activity = ActivityReader(app.state.settings.db_path, session_file)
        agent_dir = (app.state.settings.data_dir / AGENT_DIR_NAME).resolve()
        # Sessions of the digest agent made before the rename live under the old folder.
        legacy_agent_dir = (
            legacy_data_dir(app.state.settings.home_dir) / AGENT_DIR_NAME
        ).resolve()
        app.state.digest = DigestService(
            app.state.settings.db_path,
            app.state.sessions,
            app.state.hub.publish,
            digest_model or SdkDigestModel(agent_dir, cli_path=app.state.claude_cli.cli_path),
        )

        def on_history_change(session_ids: set[str]) -> None:
            app.state.sessions.refresh_records(session_ids)
            # A worker whose conversation was deleted is told to its coordinator.
            orchestration = getattr(app.state, "orchestration", None)
            if orchestration is not None:
                orchestration.on_sessions_changed(session_ids)
            # New sessions are in the database now: index their text without waiting for the interval.
            app.state.textindex.kick()

        app.state.history = history.HistoryIndex(
            app.state.settings.db_path,
            list_sessions or history.sdk_list_sessions,
            on_change=on_history_change,
            on_projects_changed=lambda ids: publish_synced(app.state.hub.publish, ids),
            is_in_use=app.state.sessions.in_use,
            ignored_dirs=[agent_dir, legacy_agent_dir],
            is_throwaway=app.state.sessions.is_throwaway,
        )
        tasks = [
            asyncio.create_task(
                app.state.sessions.run_idle_sweep(app.state.settings.idle_sweep_interval_seconds)
            ),
            asyncio.create_task(
                app.state.sessions.run_scratchpad_sweep(
                    app.state.settings.scratchpad_sweep_interval_seconds,
                    app.state.settings.scratchpad_retention_hours * 3600,
                )
            ),
            asyncio.create_task(
                app.state.history.run_periodic(app.state.settings.history_sync_interval_seconds)
            ),
            asyncio.create_task(
                app.state.textindex.run_periodic(app.state.settings.history_sync_interval_seconds)
            ),
            asyncio.create_task(
                app.state.git_monitor.run_periodic(
                    app.state.settings.git_refresh_interval_seconds
                )
            ),
            asyncio.create_task(
                app.state.updates.run_periodic(
                    app.state.settings.update_check_delay_seconds,
                    app.state.settings.update_check_interval_seconds,
                )
            ),
            asyncio.create_task(
                app.state.usage.run_periodic(
                    app.state.settings.usage_check_delay_seconds,
                    app.state.settings.usage_check_interval_seconds,
                )
            ),
            asyncio.create_task(
                app.state.git_monitor.run_fetch_periodic(
                    app.state.settings.git_fetch_interval_seconds
                )
            ),
            asyncio.create_task(app.state.digest.run()),
            asyncio.create_task(malloc.run_periodic()),
            # Runs of the orchestration that went quiet are retired, at most once an hour.
            asyncio.create_task(orchestration_retention.run_periodic(app.state.orchestration)),
        ]
        if refresh_models if refresh_models is not None else agent_factory is None:
            tasks.append(
                asyncio.create_task(
                    app.state.sessions.run_models_refresh(
                        app.state.settings.models_refresh_interval_seconds
                    )
                )
            )
        if plan_sweep if plan_sweep is not None else agent_factory is None:
            tasks.append(
                asyncio.create_task(
                    app.state.sessions.run_plan_sweep(
                        app.state.settings.plan_sweep_interval_seconds
                    )
                )
            )
        if real_agent:
            tasks.append(
                asyncio.create_task(app.state.claude_cli.run_periodic(CLAUDE_CLI_CACHE_SECONDS))
            )
            if app.state.settings.claude_check:
                tasks.append(
                    asyncio.create_task(
                        app.state.claude_cli.run_latest_periodic(
                            app.state.settings.claude_check_delay_seconds,
                            app.state.settings.claude_check_interval_seconds,
                        )
                    )
                )

        async def reconnect_remote() -> None:
            # Sessions marked for Remote Control that no process holds (after a reboot):
            # in the background, so a slow start never delays the app.
            try:
                await app.state.sessions.reconnect_remote_sessions(agentd_held)
            except Exception:
                logger.exception("Falha ao religar o Remote Control das sessões")

        tasks.append(asyncio.create_task(reconnect_remote()))
        if app.state.settings.automations:
            # After `reattach_all`, `settle_ended_turns` and `bots.start` above: its start-up settles the runs the last
            # process left, and needs the sessions and the bots as they are now.
            tasks.append(asyncio.create_task(app.state.automation_engine.run()))
            watcher = GitHubWatcher(app.state.settings.db_path, app.state.automation_engine)
            tasks.append(asyncio.create_task(watcher.run()))
        claude_projects = (
            app.state.settings.claude_projects_dir or claude_projects_dir()
        )
        app.state.cli_watch_task = asyncio.create_task(
            CliWatcher(
                claude_projects, app.state.history, app.state.sessions,
                # Tests that inject a fake listing keep using it.
                session_info=(
                    None if list_sessions is not None
                    else lambda sid, cwd: history.sdk_get_session_info(sid, cwd)
                ),
            ).run()
        )
        tasks.append(app.state.cli_watch_task)
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                with suppress(asyncio.CancelledError):
                    await task
            for task in list(app.state.background):
                task.cancel()
            for task in list(app.state.background):
                with suppress(asyncio.CancelledError):
                    await task
            # The engine first: it stops launching runs before the bots and the sessions go away.
            await app.state.automation_engine.aclose()
            await app.state.bots.aclose()
            await app.state.orchestration.aclose()
            await app.state.runtime.stop()
            await app.state.commands.aclose()
            await app.state.terminals.aclose()
            await app.state.sessions.shutdown()
            if app.state.agentd is not None:
                await app.state.agentd.aclose()

    app = FastAPI(title="Cláudio Maestro", lifespan=lifespan)
    ports = ports or app_ports(backend_port())
    app.state.port = ports[1]  # (Vite, backend[, preview])
    app.add_middleware(BodySizeLimitMiddleware)
    app.add_middleware(
        HostOriginMiddleware,
        allowed_hosts=allowed_hosts(ports),
        allowed_origins=allowed_origins(ports),
    )
    app.include_router(router)
    if frontend_dir is not None:
        # Registered after the API so its routes win.
        mount_frontend(app, frontend_dir)
    return app


app = create_app()
