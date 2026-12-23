"""Real agent client over `ClaudeSDKClient`.

Nothing here starts the `claude` process until `connect()` is called.
"""

import json
import logging
import os
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable, Collection
from typing import Any, Literal

from claude_agent_sdk import (
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ClaudeSDKError,
    CLIConnectionError,
    CLIJSONDecodeError,
    CLINotFoundError,
    HookMatcher,
    Message,
    ProcessError,
)

from claudio_maestro.agent.agentd_transport import AgentdConnectError, AgentdTransport
from claudio_maestro.agent.base import (
    AgentError,
    AgentOptions,
    PreToolUseCallback,
    StopCallback,
)
from claudio_maestro.agent.spawn import build_cli_spawn
from claudio_maestro.authsettings import selected_auth_settings

logger = logging.getLogger(__name__)

# Variables that mark the process as a child of a Claude Code session. When the
# backend is started from inside one, the spawned `claude` misbehaves unless
# they are removed. Config and auth variables (CLAUDE_CONFIG_DIR,
# CLAUDE_CODE_OAUTH_TOKEN) are kept on purpose.
INHERITED_ENV_VARS: tuple[str, ...] = (
    "CLAUDECODE",
    "CLAUDE_CODE_SESSION_ID",
    "CLAUDE_CODE_CHILD_SESSION",
    "CLAUDE_PID",
    "CLAUDE_EFFORT",
    "CLAUDE_CODE_ENTRYPOINT",
    "CLAUDE_CODE_EXECPATH",
    "CLAUDE_CODE_MESSAGING_SOCKET",
    "CLAUDE_CODE_MESSAGING_TOKEN",
    "CLAUDE_AGENT_SDK_VERSION",
    "CLAUDE_CODE_SESSION_ATTENDED",
    "CLAUDE_CODE_ENABLE_SDK_FILE_CHECKPOINTING",
    "CLAUDE_CODE_ENABLE_TASKS",
    # The identity of a Maestro session: a backend started from inside one must not
    # pass it on to the processes it starts (digest agent, Codex titles, agentd).
    "MAESTRO_SESSION_ID",
    "MAESTRO_SESSION_TOKEN",
    "MAESTRO_RUNTIME_SOCKET",
)

CLI_NOT_FOUND_MESSAGE = "O comando `claude` não foi encontrado nesta máquina."
LOGIN_MESSAGE = "O login do Claude expirou ou é inválido. Rode `claude` no terminal e faça /login."
# What the CLI writes when the subscription login is missing or expired. Phrases
# taken from the bundled CLI binary. A bare "/login" is not a marker: other
# messages tell the user to run it (e.g. another organization's Artifact) and
# it would turn any later process death into "login expired".
LOGIN_MARKERS = (
    "Not logged in",
    "Please run /login",
    "Invalid API key",
    "OAuth token has expired",
    "OAuth token revoked",
    "OAuth session expired",
    "Login expired",
)
# What the CLI prints when started with `session_id` of a session already on disk.
SESSION_IN_USE_MARKER = "already in use"
STDERR_LINES_KEPT = 50


def clean_inherited_env() -> None:
    """Remove from os.environ the variables inherited from a parent Claude Code session."""
    for name in INHERITED_ENV_VARS:
        os.environ.pop(name, None)


def build_sdk_options(
    options: AgentOptions,
    stderr: Callable[[str], None] | None = None,
    cli_path: str | None = None,
) -> ClaudeAgentOptions:
    """Translate the app options into SDK options. Pure: starts nothing.

    `cli_path`: the `claude` to start; None lets the SDK use its bundled CLI.
    """
    kwargs: dict[str, Any] = {
        "cwd": options.cwd,
        "include_partial_messages": True,
        # Text blocks of subagents also reach the stream (as items under the Agent call).
        "forward_subagent_text": True,
        "can_use_tool": options.can_use_tool,
        # Messages with several images exceed the SDK's 1 MB default for one JSON line.
        "max_buffer_size": 64 * 1024 * 1024,
        # Lets the session run in bypassPermissions, from the start (the default chosen in the
        # Preferências) or by switching later with set_permission_mode; it does not enable it.
        # The app asks for the confirmation when the user chooses the mode.
        # replay-user-messages makes the CLI echo the user messages on the live stream, which
        # is how the ones typed in the phone (Remote Control) reach the chat. It also echoes
        # the app's own messages (origin None); the conversation builder drops those.
        "extra_args": {"allow-dangerously-skip-permissions": None, "replay-user-messages": None},
    }
    if not options.allow_bypass:
        del kwargs["extra_args"]["allow-dangerously-skip-permissions"]
    if stderr is not None:
        kwargs["stderr"] = stderr
    if cli_path is not None:
        kwargs["cli_path"] = cli_path
    if options.resume:
        kwargs["resume"] = options.session_id
        if options.fork_session:
            kwargs["fork_session"] = True
            if options.fork_session_id is not None:
                kwargs["session_id"] = options.fork_session_id
    else:
        kwargs["session_id"] = options.session_id
    if options.model is not None:
        kwargs["model"] = options.model
    if options.effort is not None:
        kwargs["effort"] = options.effort
    if options.permission_mode is not None:
        kwargs["permission_mode"] = options.permission_mode
    if options.setting_sources is not None:
        kwargs["setting_sources"] = options.setting_sources
    settings = options.settings
    if options.disable_setting_hooks:
        settings = _with_hooks_disabled(settings)
    if settings is not None:
        kwargs["settings"] = settings
    if options.system_prompt_append:
        kwargs["system_prompt"] = {
            "type": "preset",
            "preset": "claude_code",
            "append": options.system_prompt_append,
        }
    if options.add_dirs:
        kwargs["add_dirs"] = list(options.add_dirs)
    if options.mcp_servers:
        kwargs["mcp_servers"] = dict(options.mcp_servers)
    if options.disallowed_tools:
        kwargs["disallowed_tools"] = list(options.disallowed_tools)
    if options.tools is not None:
        # `[]` is `--tools ""` in the SDK: no built-in tool at all.
        kwargs["tools"] = list(options.tools)
    if options.strict_mcp:
        kwargs["strict_mcp_config"] = True
    # The CLI keeps each callback by its place in this order, so a reattach must build the same one.
    hooks: dict[str, list[HookMatcher]] = {}
    if options.on_stop is not None:
        hooks["Stop"] = [HookMatcher(hooks=[_stop_hook(options.on_stop)])]
    if options.pre_tool_use is not None:
        # `block`: a timeout, a callback the CLI lost or an error is a refusal, not "no decision", which in
        # `bypassPermissions` would let the call run without the check.
        hooks["PreToolUse"] = [
            HookMatcher(hooks=[_pre_tool_use_hook(options.pre_tool_use)], on_failure="block")
        ]
    if hooks:
        kwargs["hooks"] = hooks
    # The SDK applies `env` over the inherited environment and its own default.
    env = dict(options.env)
    if options.entrypoint is not None:
        env["CLAUDE_CODE_ENTRYPOINT"] = options.entrypoint
    if env:
        kwargs["env"] = env
    # A selected folder changes authentication only. The helper/overlay contains
    # no credential, so it is safe in argv and survives agentd-backed sessions.
    # Reattaching starts no process and must not depend on the newly selected key.
    if options.attach is None:
        auth = selected_auth_settings(settings)
        if auth is not None:
            kwargs["env"] = {**env, **auth.env}
            kwargs["settings"] = auth.settings
    return ClaudeAgentOptions(**kwargs)


def _stop_hook(on_stop: StopCallback) -> Callable[..., Awaitable[dict[str, Any]]]:
    """SDK hook callback that hands the Stop input to `on_stop`. It never fails and
    answers `{}`, so it never changes how the turn ends."""

    async def stop(data: Any, tool_use_id: str | None, context: Any) -> dict[str, Any]:
        try:
            await on_stop(dict(data))
        except Exception:
            logger.exception("Falha ao tratar o hook Stop")
        return {}

    return stop


def _with_hooks_disabled(settings: str | None) -> str:
    """The inline settings with `disableAllHooks` on (other keys kept). A path is refused: only the app's
    own inline JSON reaches here."""
    values: dict[str, Any] = {}
    if settings:
        try:
            if not settings.lstrip().startswith("{"):
                raise ValueError
            parsed = json.loads(settings)
            if not isinstance(parsed, dict):
                raise ValueError
        except (ValueError, RecursionError):
            raise ValueError("As configurações da sessão precisam ser um JSON em linha.") from None
        values = parsed
    return json.dumps({**values, "disableAllHooks": True})


def _pre_tool_use_hook(decide: PreToolUseCallback) -> Callable[..., Awaitable[dict[str, Any]]]:
    """SDK hook callback that asks `decide` about a tool call and answers `allow` (None) or `deny` with the
    text. It never raises: a failure refuses the call, so an error never lets a tool through."""

    async def pre_tool_use(data: Any, tool_use_id: str | None, context: Any) -> dict[str, Any]:
        try:
            tool_input = data.get("tool_input")
            reason = await decide(
                str(data.get("tool_name", "")), tool_input if isinstance(tool_input, dict) else {}
            )
        except Exception:
            logger.exception("Falha ao decidir sobre uma ferramenta no hook PreToolUse")
            reason = "O Maestro não conseguiu conferir esta ferramenta e a recusou."
        output: dict[str, Any] = {
            "hookEventName": "PreToolUse",
            "permissionDecision": "allow" if reason is None else "deny",
        }
        if reason is not None:
            output["permissionDecisionReason"] = reason
        return {"hookSpecificOutput": output}

    return pre_tool_use


def to_agent_error(error: BaseException) -> AgentError:
    """Turn an SDK failure into an AgentError with a readable pt-BR message."""
    if isinstance(error, AgentError):
        return error
    if isinstance(error, CLINotFoundError):
        return AgentError(CLI_NOT_FOUND_MESSAGE)
    if isinstance(error, CLIJSONDecodeError):
        return AgentError("O agente enviou uma resposta ilegível.")
    if isinstance(error, CLIConnectionError):
        return AgentError("Não foi possível conectar ao agente.")
    if isinstance(error, ProcessError):
        if error.exit_code is not None:
            return AgentError(
                f"O processo do agente encerrou inesperadamente (código {error.exit_code})."
            )
        return AgentError("O processo do agente encerrou inesperadamente.")
    if isinstance(error, ClaudeSDKError):
        return AgentError(f"Falha no agente: {error}")
    return AgentError(f"Falha inesperada no agente: {error}")


def to_control_error(error: BaseException) -> AgentError:
    """Like `to_agent_error` for a model or mode change. The SDK raises a bare
    `Exception` carrying the CLI's text when the CLI answers the request with an
    error: the process is alive and only refused the change. Typed SDK errors,
    OS errors and timeouts of the transport mean the client is gone."""
    if type(error) is Exception:
        return AgentError(str(error), refused=True)
    return to_agent_error(error)


async def initialize_sdk_mcp_servers(sdk_client: Any, expected: Collection[str] = ()) -> None:
    """Run the MCP handshake on each in-process (SDK) MCP server of a client that attached.

    Why: when the backend restarts, the agentd keeps the `claude` process, which did the MCP
    `initialize` with the *previous* backend's server. The new backend builds new in-process
    servers that never saw it, and the `mcp` package rejects every request before an
    `initialize` ("Invalid request parameters"). The CLI cannot redo it either:
    `reconnect_mcp_server` does not work for SDK servers. So the backend plays the CLI's
    part itself, straight into the SDK bridge of each server.

    Reaches into private SDK API (`Query._sdk_mcp_bridges`, `SdkMcpBridge.handle`);
    `tests/test_agent_sdk_client.py` breaks when an upgrade removes them. A server that
    fails here is only logged: the session still works, minus that server's tools.

    `expected` are the names of the SDK servers in the options; one without a bridge
    (the SDK renamed its private attributes) is logged, not silently skipped.

    It runs after `connect()`, whose reader is already forwarding messages, so a tool
    call the agentd replays could in theory reach the server before this `initialize`.
    The bridges only exist once the SDK builds its `Query` inside `connect()`, right
    before it starts the reader, so there is no hook between the two to do it earlier
    without copying the SDK's connect. Such a call would fail once ("Invalid request
    parameters"), as it did before this handshake existed.
    """
    query = getattr(sdk_client, "_query", None)
    bridges: dict[str, Any] = getattr(query, "_sdk_mcp_bridges", None) or {}
    for name in sorted(set(expected) - set(bridges)):
        logger.warning(
            "Não achei a ponte do servidor MCP %r no SDK; ele não será religado "
            "(o SDK mudou?)", name,
        )
    for name, bridge in bridges.items():
        try:
            await bridge.handle({
                "jsonrpc": "2.0",
                "id": "maestro-reattach",
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "claudio-maestro", "version": "0"},
                },
            })
            await bridge.handle({"jsonrpc": "2.0", "method": "notifications/initialized"})
        except Exception:
            logger.warning(
                "Falha ao religar o servidor MCP %r depois de reatar a sessão", name, exc_info=True
            )


class SdkAgentClient:
    """AgentClient backed by the real SDK.

    `sdk_client` exists for tests: they pass a stub so no process is started.
    """

    provider = "claude"

    def __init__(
        self,
        options: AgentOptions,
        sdk_client: Any | None = None,
        cli_path: Callable[[], str | None] | None = None,
    ) -> None:
        self.options = options
        self.stderr_lines: deque[str] = deque(maxlen=STDERR_LINES_KEPT)
        self.sdk_options = build_sdk_options(
            options,
            stderr=self.stderr_lines.append,
            cli_path=cli_path() if cli_path is not None else None,
        )
        self._transport: AgentdTransport | None = None
        if sdk_client is None and options.agentd is not None:
            attach = options.attach
            self._transport = AgentdTransport(
                options.agentd,
                session_id=options.session_id,
                spawn=None if attach else (lambda: build_cli_spawn(self.sdk_options)),
                attach_id=attach.agentd_id if attach else None,
                attach_from=attach.from_pos if attach else 0,
                attach_init=attach.init_response if attach else None,
                on_stderr=self.stderr_lines.append,
            )
            sdk_client = ClaudeSDKClient(self.sdk_options, transport=self._transport)
        self._client = sdk_client or ClaudeSDKClient(self.sdk_options)

    async def connect(self) -> None:
        try:
            await self._client.connect()
            if self.options.attach is not None:
                await initialize_sdk_mcp_servers(
                    self._client,
                    [
                        name for name, config in (self.options.mcp_servers or {}).items()
                        if isinstance(config, dict) and config.get("type") == "sdk"
                    ],
                )
        except AgentdConnectError:
            if self.options.attach is not None:
                raise AgentError("O processo que guardava a sessão não está mais rodando.")
            logger.warning("agentd indisponível; abrindo o agente direto (sem sobreviver ao reinício)")
            self._transport = None
            self._client = ClaudeSDKClient(self.sdk_options)
            await self.connect()
        except Exception as error:
            agent_error = to_agent_error(error)
            texts = [*self.stderr_lines, str(error), getattr(error, "stderr", None) or ""]
            if any(SESSION_IN_USE_MARKER in text for text in texts):
                agent_error.session_in_use = True
            elif self._login_failed(texts):
                agent_error = AgentError(LOGIN_MESSAGE)
            raise agent_error from error

    @staticmethod
    def _login_failed(texts: list[str]) -> bool:
        return any(marker in text for text in texts for marker in LOGIN_MARKERS)

    async def send(self, content: str | list[dict[str, Any]], *, message_id: str | None = None) -> None:
        try:
            if isinstance(content, str) and message_id is None:
                await self._client.query(content)
            else:
                await self._client.query(_single_user_message(content, message_id=message_id))
        except Exception as error:
            raise to_agent_error(error) from error

    async def messages(self) -> AsyncIterator[Message]:
        # receive_messages keeps going after each ResultMessage, unlike
        # receive_response, so messages sent mid-turn are not lost.
        try:
            async for message in self._client.receive_messages():
                yield message
                # Back here only after the session handled it: confirm it to the agentd.
                if self._transport is not None:
                    self._transport.processed(message)
        except Exception as error:
            texts = [*self.stderr_lines, getattr(error, "stderr", None) or ""]
            if not isinstance(error, AgentError) and self._login_failed(texts):
                raise AgentError(LOGIN_MESSAGE) from error
            raise to_agent_error(error) from error

    async def interrupt(self) -> None:
        try:
            await self._client.interrupt()
        except Exception as error:
            raise to_agent_error(error) from error

    async def stop_task(self, task_id: str) -> None:
        try:
            await self._client.stop_task(task_id)
        except Exception as error:
            raise to_agent_error(error) from error

    async def set_model(self, model: str | None) -> None:
        try:
            await self._client.set_model(model)
        except Exception as error:
            raise to_control_error(error) from error

    async def set_permission_mode(self, mode: str) -> None:
        try:
            await self._client.set_permission_mode(mode)
        except Exception as error:
            raise to_control_error(error) from error

    async def _control(self, request: dict[str, Any]) -> dict[str, Any]:
        """Send a control request the SDK has no public method for. The only place
        that touches the SDK's private `_query`."""
        try:
            response = await self._client._query._send_control_request(request)
        except Exception as error:
            raise to_control_error(error) from error
        return response if isinstance(response, dict) else {}

    async def set_effort(self, effort: str) -> None:
        # The CLI silently ignores an invalid level and answers `{}` either way,
        # so the level it ends up with is checked afterwards.
        await self._control(
            {"subtype": "apply_flag_settings", "settings": {"effortLevel": effort}}
        )
        settings = await self._control({"subtype": "get_settings"})
        applied = settings.get("applied")
        if not isinstance(applied, dict) or applied.get("effort") != effort:
            raise AgentError(f"O agente não aceitou o raciocínio {effort}.", refused=True)

    async def get_applied_model(self) -> str | None:
        applied = (await self._control({"subtype": "get_settings"})).get("applied")
        model = applied.get("model") if isinstance(applied, dict) else None
        return model if isinstance(model, str) and model else None

    async def set_remote_control(
        self,
        enabled: bool,
        *,
        name: str | None = None,
        reattach_session_id: str | None = None,
    ) -> dict[str, Any]:
        if not enabled:
            await self._control({"subtype": "remote_control", "enabled": False})
            return {}
        request: dict[str, Any] = {
            "subtype": "remote_control",
            "enabled": True,
            "keep_session_on_exit": True,
        }
        if name is not None:
            request["name"] = name
        if reattach_session_id is not None:
            request["reattach_session_id"] = reattach_session_id
        return await self._control(request)

    async def get_server_info(self) -> dict[str, Any] | None:
        try:
            return await self._client.get_server_info()
        except Exception as error:
            raise to_agent_error(error) from error

    async def get_context_usage(
        self, detail: Literal["summary", "full"] = "full"
    ) -> dict[str, Any] | None:
        # The SDK's public `get_context_usage()` takes no `detail`, so the request
        # goes through `_control`. The CLI's schema is not strict: a CLI that does not
        # know the field ignores it (and one that does not know the request refuses
        # the public call too), so there is no fallback.
        return await self._control({"subtype": "get_context_usage", "detail": detail})

    async def detach(self) -> bool:
        if self._transport is None:
            return False
        self._transport.detach()
        try:
            await self._client.disconnect()
        except Exception as error:
            raise to_agent_error(error) from error
        return True

    async def close(self) -> None:
        try:
            await self._client.disconnect()
        except Exception as error:
            raise to_agent_error(error) from error
        finally:
            if self._transport is not None:
                await self._transport.kill()


async def _single_user_message(
    blocks: str | list[dict[str, Any]], *, message_id: str | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """One user message with content blocks, in the SDK streaming-input format."""
    yield {
        "type": "user",
        "message": {"role": "user", "content": blocks},
        "parent_tool_use_id": None,
        **({"uuid": message_id} if message_id is not None else {}),
    }


def sdk_agent_factory(
    cli_path: Callable[[], str | None],
) -> Callable[[AgentOptions], SdkAgentClient]:
    """Agent factory of the real SDK that starts the `claude` chosen at each connect."""

    def factory(options: AgentOptions) -> SdkAgentClient:
        return SdkAgentClient(options, cli_path=cli_path)

    return factory
