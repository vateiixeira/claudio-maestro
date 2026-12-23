"""Active sessions: one agent client per session, turn counting and permission prompts.

`SessionManager` (one per app) creates sessions and keeps the active ones in
memory. `ActiveSession` owns the conversation, the agent client (created on the
first message), the pending-turn counter and the pending permission prompts.
Every change is published as an envelope `{session_id, seq, type, data}`.
"""

import asyncio
import base64
import binascii
import json
import logging
import os
import re
import sqlite3
import time
import unicodedata
import uuid
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Collection, Iterable, Iterator
from contextlib import ExitStack, closing, suppress
from dataclasses import asdict, dataclass
from pathlib import Path
from types import EllipsisType
from typing import Any, Literal, Protocol

from claude_agent_sdk import (
    AssistantMessage,
    PermissionResultAllow,
    PermissionResultDeny,
    PermissionUpdate,
    RateLimitEvent,
    ResultMessage,
    StreamEvent,
    SystemMessage,
    TaskNotificationMessage,
    ToolPermissionContext,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

from claudio_maestro import botnotes as botnotes_module
from claudio_maestro import db, groups, labels, sessiontemp
from claudio_maestro import history as history_module
from claudio_maestro import providers as providers_module
from claudio_maestro import scratch as scratch_module
from claudio_maestro.agent import codex_commands, codex_messages, codex_rollout
from claudio_maestro.agent.agentd_client import AgentdUnavailable
from claudio_maestro.agent.base import (
    AgentClient,
    AgentError,
    AgentFactory,
    AgentOptions,
    AttachInfo,
    ReportsAppliedModel,
)
from claudio_maestro.authsettings import auxiliary_auth_settings
from claudio_maestro.automations import chat_rows
from claudio_maestro.bots import look_policy, tidy_texts
from claudio_maestro.bots import titles as bot_titles
from claudio_maestro.codexcli import CODEX_EFFORTS
from claudio_maestro.config import claude_projects_dir, read_user_claude_settings
from claudio_maestro.contextprobe import delete_fork_files, probe_context
from claudio_maestro.contextusage import context_breakdown
from claudio_maestro.conversation import (
    ConversationBuilder,
    Event,
    cap_items,
    model_is_choice,
    rate_limit_text,
    same_model,
)
from claudio_maestro.digest import store as digest_store
from claudio_maestro.digest.closure_store import closure_briefs
from claudio_maestro.foreign import foreign_reply_uuids
from claudio_maestro.gitinfo import project_worktree
from claudio_maestro.plans import (
    PLAN_TOOLS,
    PlanCache,
    is_plan_path,
    last_plan_ref,
    looks_like_plan_path,
    read_new_lines,
)
from claudio_maestro.procinfo import process_started_at
from claudio_maestro.projects import BOT_KIND, SCRATCH_KIND, Project
from claudio_maestro.projects import project_roots as registered_project_roots
from claudio_maestro.termformat import SNIPPET_TITLE, terminal_title_text
from claudio_maestro.textindex import Match
from claudio_maestro.textsafety import safe_display
from claudio_maestro.transcript_end import transcript_turn_ended
from claudio_maestro.worktree import linked_worktree

logger = logging.getLogger(__name__)


class TextSearch(Protocol):
    """The content index the manager asks (see `textindex.TextIndex`)."""

    def matching(self, query: str) -> dict[str, int]: ...

    def match_for(self, query: str, rowid: int) -> Match | None: ...


DEFAULT_TITLE = history_module.DEFAULT_APP_TITLE
TITLE_MAX_LENGTH = 80
LAST_ACTION_MAX = 80
_FILE_TOOLS = frozenset({"Read", "Edit", "MultiEdit", "Write", "NotebookEdit"})
# Tools shown as "Name: argument", with the input key holding the argument.
_ARGUMENT_KEYS = {"Bash": "command", "Grep": "pattern", "Glob": "pattern",
                  "Agent": "description", "Task": "description"}


def last_action_text(name: str, tool_input: dict[str, Any]) -> str:
    """One short line for the dashboard: `Edit sessions.py`, `Bash: pnpm test`."""
    text = name
    if name in _FILE_TOOLS:
        path = tool_input.get("file_path") or tool_input.get("notebook_path")
        if isinstance(path, str) and path.strip():
            text = f"{name} {Path(path).name}"
    elif name in _ARGUMENT_KEYS:
        value = tool_input.get(_ARGUMENT_KEYS[name])
        if isinstance(value, str) and value.strip():
            text = f"{name}: {value}"
    text = " ".join(text.split())
    if len(text) > LAST_ACTION_MAX:
        text = text[: LAST_ACTION_MAX - 1] + "…"
    return text
DENY_MESSAGE = "O usuário recusou."
CANCELLED_MESSAGE = "O pedido foi cancelado."

# The conversations of a Look around and of a tidy-up (`sessions.background`).
BACKGROUND_KINDS = ("look", "tidy")

SessionState = Literal["closed", "connecting", "running", "awaiting_decision", "idle", "error"]
# What is true of the session's Remote Control now: "off" (no process has it), "connecting"
# (asked, the bridge is not up yet), "on", "failed" (see `remote_error`) or "elsewhere"
# (another process holds the conversation).
RemoteState = Literal["off", "connecting", "on", "failed", "elsewhere"]
# Wait before each automatic attempt to turn Remote Control on again after a failure
# (seconds); the last one repeats.
REMOTE_RETRY_DELAYS: tuple[float, ...] = (30, 60, 120, 300, 600)
REMOTE_NAME_MAX = 60  # characters of the name the session has in the Claude app
REMOTE_NAME_FALLBACK = "Cláudio Maestro"
REMOTE_FAILED_PREFIX = "Não foi possível ligar o Remote Control: "
REMOTE_OFF_FAILED_PREFIX = "Não foi possível desligar o Remote Control: "
REMOTE_BRIDGE_FAILED_TEXT = "O Remote Control perdeu a conexão."
# Processes started with `--replay-user-messages` (every one this version creates). A
# `claude` the agentd kept from an older version lacks it: its Remote Control would not
# echo the messages typed on the phone, so that process is replaced first.
SPAWN_VERSION = 1
# Sessions marked for Remote Control that are connected at the same time on startup.
REMOTE_STARTUP_PARALLEL = 3
REMOTE_CLI_BUSY_TEXT = "A conversa parece estar em uso em outro lugar. Tentando de novo em instantes."
REMOTE_UNEXPECTED_TEXT = "Falha inesperada ao ligar o Remote Control."
REMOTE_POLICY_TEXT = "O Remote Control está desativado pela política da organização."
Decision = Literal["allow_once", "allow_always", "deny", "answer", "approve", "reject"]
DECISIONS: tuple[str, ...] = ("allow_once", "allow_always", "deny", "answer", "approve", "reject")
PromptKind = Literal["tool", "question", "plan"]
# Decisions accepted by each kind of prompt.
KIND_DECISIONS: dict[str, tuple[str, ...]] = {
    "tool": ("allow_once", "allow_always", "deny"),
    "question": ("answer", "deny"),
    "plan": ("approve", "reject"),
}
QUESTION_TOOL = "AskUserQuestion"
ENTER_PLAN_TOOL = "EnterPlanMode"
PLAN_TOOL = "ExitPlanMode"
# How a multiSelect answer (a list of labels) is sent to the model.
MULTI_ANSWER_SEPARATOR = ", "
MAX_ANSWER_LENGTH = 2000

EFFORTS: tuple[str, ...] = ("low", "medium", "high", "xhigh", "max")
PERMISSION_MODES: tuple[str, ...] = (
    "default", "acceptEdits", "plan", "bypassPermissions", "auto", "dontAsk"
)
# Model ids and aliases, e.g. "opus", "claude-opus-5-5", "opus[1m]", "kimi-code/k3".
MODEL_PATTERN = re.compile(r"^[A-Za-z0-9._/\[\]-]{1,100}$")
DEFAULT_MODEL_VALUE = "default"
BOT_PLAN_REFUSED = "Chats de bot não usam o modo de planejamento."
BOT_CLAUDE_ONLY = "Chats de bot só rodam no Claude."
# Entrypoint written to the transcripts of the app's sessions. The editor extension
# hides `sdk-cli`, `sdk-ts` and `sdk-py`, and the CLI turns `cli` into `sdk-cli`
# when not interactive, so the app uses its own value.
SESSION_ENTRYPOINT = "claudio-maestro"
MODE_AUTO_UNAVAILABLE = "O modo Automático não está disponível para este modelo."
MODEL_FIELDS = ("value", "displayName", "description", "supportsEffort", "supportedEffortLevels")
# The stored models list is asked again after this long (3 times a day).
MODELS_MAX_AGE = 8 * 3600
MODELS_CACHE_KEY = "models_cache"
KIMI_MODELS_CACHE_KEY = "kimi_models_cache"
# After the last background subagent ends, the CLI opens a turn by itself. The
# session keeps showing the subagent as running this long, waiting for that turn, so
# the state does not flash "waiting" in between. Past it, the session settles.
SUBAGENT_END_GRACE_SECONDS = 3.0
# Shown by GET /api/models while no list is stored yet.
FALLBACK_MODELS: list[dict[str, Any]] = [
    {
        "value": value,
        "displayName": name,
        "description": description,
        "supportsEffort": True,
        "supportedEffortLevels": list(EFFORTS),
    }
    for value, name, description in (
        ("default", "Padrão", "Modelo recomendado da conta"),
        ("opus", "Opus", "O mais capaz"),
        ("sonnet", "Sonnet", "Equilíbrio entre velocidade e capacidade"),
        ("haiku", "Haiku", "O mais rápido"),
    )
]

IMAGE_MEDIA_TYPES: tuple[str, ...] = ("image/png", "image/jpeg", "image/gif", "image/webp")
MEGABYTE = 1024 * 1024
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGES = 10
MAX_IMAGES_TOTAL_BYTES = 30 * 1024 * 1024

DisplayState = Literal["running", "background", "waiting", "finished"]
# States in which the session has a client of the app.
_WITH_CLIENT: tuple[str, ...] = ("idle", "running", "awaiting_decision")
DISPLAY_STATES: tuple[str, ...] = ("running", "background", "waiting", "finished")
MARKS: tuple[str, ...] = ("on_hold", "blocked", "review", "discarded")
MARK_NOTE_MAX = 80

Publish = Callable[[dict[str, Any]], None]
HistoryExists = Callable[[str, str], bool]
# rename_session(session_id, title, directory): writes the title to the SDK history.
RenameSession = Callable[[str, str, str], None]

# get_session_messages(session_id, directory) and list_sessions(directory), from the SDK.
GetSessionMessages = history_module.GetSessionMessages
ListSessions = history_module.ListSessions
ReadToolResults = history_module.ReadToolResults
# file_mtime(session_id, directory): modification time of the session file, or None.
FileMtime = Callable[[str, str], float | None]

DEFAULT_IDLE_TIMEOUT = 30 * 60  # seconds
SCRATCHPAD_FIRST_SWEEP_DELAY = 60.0  # seconds after startup
SCRATCHPAD_AGENTD_TIMEOUT = 5.0  # seconds to reach the agentd before a sweep
# How long a discarded session may live on (finishing a turn, background work, its
# terminal) before the sweep closes it; the user can take the mark off meanwhile.
DEFAULT_DISCARD_GRACE = 60 * 60  # seconds
DEFAULT_HISTORY_LIMIT = 500  # messages loaded when opening an old session
# A history file modified this recently by someone else counts as external activity.
EXTERNAL_ACTIVITY_WINDOW = 60  # seconds
HISTORY_LOAD_FAILED = "Não foi possível carregar a conversa salva desta sessão."
HISTORY_LINES_SKIPPED = "Parte do histórico não pôde ser lida."
INTERRUPTED_TEXT = "Interrompido: o app reiniciou enquanto o turno rodava."
CHILD_EXITED_TEXT = "O agente encerrou enquanto o app reiniciava: {detail}"
EXIT_DETAIL_LIMIT = 300  # characters of the last stderr line shown
# Size of the items of a snapshot (JSON); older items beyond it are left out.
SNAPSHOT_MAX_BYTES = 2 * 1024 * 1024
# A file written this long after the app's own last write still counts as the app's.
APP_WRITE_TOLERANCE = 2  # seconds
# How long removing a project waits for a send or connect still running.
PROJECT_CLOSE_WAIT = 30.0  # seconds
DEFAULT_FINISHED_AFTER_DAYS = 3.0
DAY_SECONDS = 86_400
# Farthest wake time accepted for a session on hold.
MARK_UNTIL_MAX = 365 * DAY_SECONDS
# Context window of a model; ids ending in "[1m]" have the large one.
DEFAULT_CONTEXT_WINDOW = 200_000
LARGE_CONTEXT_WINDOW = 1_000_000
# How long a context read holds its slot; a call that takes longer is abandoned.
CONTEXT_READ_LIMIT = 10.0  # seconds
APPLIED_MODEL_LIMIT = 5.0  # seconds, for a reattached process to say which model it is on
# How long a temporary process may take to measure a closed conversation, from its start
# (connect included) to its answer.
CONTEXT_PROBE_LIMIT = 30.0  # seconds
# How many ids of temporary conversation copies are remembered (see `mark_throwaway`).
THROWAWAY_ID_LIMIT = 1024
# An error of the CLI that tells it does not know the `get_context_usage` request.
_UNSUPPORTED_CONTEXT = re.compile(
    r"unsupported control request|unknown control|unrecognized.*subtype", re.IGNORECASE
)
# After an autonomous turn ends with a message sent meanwhile, how long to wait for
# the turn that answers it before deciding the CLI answered inside the autonomous one.
AUTONOMOUS_FOLLOWUP_GRACE = 3.0  # seconds
# Entries of the cache of contexts read from history files.
CONTEXT_CACHE_SIZE = 512
# Last context breakdowns kept for sessions forgotten from memory (oldest dropped first).
KEPT_BREAKDOWN_LIMIT = 200
# Operations of orchestration mail remembered as sent (bounded; the database holds the rest).
MAIL_DONE_LIMIT = 4096
PERMISSION_SUMMARY_MAX = 200  # characters
PLAN_EDITS_MAX = 64  # edit calls on plans waiting for their result, per session
# A CLI turn signal older than this (since the last write of the session file or of a
# subagent file) is dropped: the CLI probably died in the middle of the turn.
CLI_TURN_STALE_SECONDS = 20 * 60
# A session kept by the agentd must attach within this long at startup (seconds).
REATTACH_TIMEOUT = 5.0
REATTACH_TOTAL_TIMEOUT = 10.0
KILL_TIMEOUT = 2.0  # one `kill` to the agentd while reattaching (seconds)
# read_context(session_id, directory): {used_tokens, model} of the last assistant message.
ReadContext = Callable[[str, str], dict[str, Any] | None]


# Errors --------------------------------------------------------------------


class SessionError(Exception):
    """Base error. The message is shown to the user."""


class MailInDoubtError(Exception):
    """The agent failed while taking a card of orchestration mail: the card is in the
    conversation, but whether the agent got it is not known. Deliberately not a
    `SessionError`: the delivery keeps the card in doubt instead of putting it back in the queue."""


class ProcessAdmissionDenied(SessionError):
    """A pre-factory control refusal; it is not a failed SDK turn."""


class SessionNotFoundError(SessionError):
    pass


class ProjectUnavailableError(SessionError):
    pass


class EmptyMessageError(SessionError):
    pass


class PromptNotFoundError(SessionError):
    pass


class AlwaysNotAvailableError(SessionError):
    pass


class InvalidDecisionError(SessionError):
    pass


class SessionClosedError(SessionError):
    """The app is shutting down; the session accepts nothing else."""


class SendWithdrawnError(SessionError):
    """The caller does not want the message sent any more (`still_wanted` said so): nothing was sent."""


class BypassNotConfirmedError(SessionError):
    pass


class InvalidAnswerError(SessionError):
    pass


class RejectMessageRequiredError(SessionError):
    pass


class InvalidImageError(SessionError):
    pass


class InvalidMarkError(SessionError):
    pass


REMOTE_UNAVAILABLE_TEXT = "Reabra a sessão para ligar o Remote Control."


class RemoteControlUnavailable(SessionError):
    pass


class ProviderUnavailableError(SessionError):
    """The session asked for a provider that is disabled or not installed."""


REMOTE_KIMI_TEXT = "O Remote Control só existe nas sessões do Claude Code."


SEND_WITHDRAWN_TEXT = "A mensagem foi retirada antes de ser enviada."
CONTINUED_ELSEWHERE_TEXT = (
    "Esta conversa continuou em outro processo enquanto uma tarefa em segundo plano "
    "rodava aqui. Pare as tarefas em segundo plano para o app retomar a conversa do disco."
)


class ContinuedElsewhereError(SessionError):
    pass


# Records -------------------------------------------------------------------


@dataclass
class SessionRecord:
    session_id: str
    project_id: int
    cwd: str
    title: str
    created_at: int
    last_activity_at: int
    last_seen_at: int | None = None
    finished: bool = False
    summary: str | None = None
    first_prompt: str | None = None
    # Title set by the user in the app: the history sync never replaces it.
    title_custom: bool = False
    # Title set before the conversation existed on disk: written to the SDK later.
    rename_pending: bool = False
    # Last modification of the history file (SDK `last_modified`), in seconds.
    file_modified_at: int | None = None
    # Modification time of the history file as the app itself last left it
    # (end of a turn, close, failure), in seconds. Survives restarts.
    app_modified_at: int | None = None
    # Options used when connecting; None lets the CLI decide.
    model: str | None = None
    effort: str | None = None
    permission_mode: str | None = None
    # When the user finished the session (seconds); None when open or finished by inactivity.
    finished_at: int | None = None
    # Plan in docs/superpowers/plans the conversation executes (resolved path) and
    # how it was linked: "auto", "manual" or "off" (None = auto without a plan).
    plan_path: str | None = None
    plan_link: str | None = None
    # Group of related sessions (only the app knows it); None when loose.
    group_id: int | None = None
    # Folder whose CLI history holds the transcript, when it differs from `cwd` (the
    # CLI moves the file when a session enters a worktree). SDK reads use it.
    history_dir: str | None = None
    # Linked worktree the session works in now (from the transcript's last cwd).
    worktree_name: str | None = None
    worktree_path: str | None = None
    # Newest branch recorded in the transcript.
    git_branch: str | None = None
    # A turn was running when the app last left this session (see INTERRUPTED_TEXT).
    turn_open: bool = False
    # What the user plans to do with the session: "on_hold", "blocked", "review", "discarded" or None.
    mark: str | None = None
    # Short note of a blocked session.
    mark_note: str | None = None
    # When a session on hold wakes up (seconds); None without a date.
    mark_until: int | None = None
    # Pinned above the others.
    priority: bool = False
    # When the backend let go of this session's process on shutdown (the agentd kept
    # it); cleared once reattached. Where writes by other processes are judged from.
    detached_at: float | None = None
    # The user wants Remote Control on: kept across restarts, and the session gets it
    # back by itself whenever it has a process.
    remote_control: bool = False
    # Id of the Remote Control bridge, so a new process of this conversation keeps the
    # same entry in the Claude app.
    remote_control_bridge: str | None = None
    # Version of the code that spawned the process (what its arguments contain).
    spawn_version: int = 0
    # Agent provider: "claude", "kimi" or "codex".
    provider: str = "claude"
    # The id the provider's CLI gave the conversation, to resume it.
    provider_session_id: str | None = None
    # JSON list of the session's crons from the last Stop hook; None: not known.
    crons: str | None = None
    # "look" or "tidy" for the conversation of a Look around or a tidy-up of a bot: hidden from every list;
    # None for any other. Written with the row, before the conversation exists.
    background: str | None = None
    # The run of an automation that opened this conversation (`{automation_id, run_id, run_number}`), None for any
    # other. Read with the row (the run's number is not in `sessions`); kept as it was when the conversation was made.
    automation_run: dict[str, Any] | None = None

    @property
    def history_directory(self) -> str:
        """Directory to hand the SDK when reading or renaming this session."""
        return self.history_dir or self.cwd

    def work_dir(self) -> str:
        """Folder the session works in: its worktree while it exists and the transcript
        lives in that worktree's history folder, else `cwd`. Resuming elsewhere than
        where the file is would split the conversation."""
        # cliwatch imports this module, so the import cannot be at the top.
        from claudio_maestro.cliwatch import history_folder_name

        if (
            self.worktree_path
            and self.history_dir
            and Path(self.worktree_path).is_dir()
            and history_folder_name(self.history_dir) == history_folder_name(self.worktree_path)
        ):
            return self.worktree_path
        return self.cwd


@dataclass
class SessionSummary:
    record: SessionRecord
    state: SessionState
    error: str | None

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self.record), "state": self.state, "error": self.error}


_INSERT_COLUMNS = (
    "session_id, project_id, cwd, title, created_at, last_activity_at, last_seen_at, finished"
)
_COLUMNS = (
    _INSERT_COLUMNS
    + ", summary, first_prompt, title_custom, rename_pending, file_modified_at, app_modified_at"
    + ", model, effort, permission_mode, finished_at, plan_path, plan_link, group_id"
    + ", history_dir, worktree_name, worktree_path, git_branch, turn_open"
    + ", mark, mark_note, mark_until, priority, detached_at"
    + ", remote_control, remote_control_bridge, spawn_version"
    + ", provider, provider_session_id, crons, background"
    + ", (SELECT json_object('automation_id', r.automation_id, 'run_id', r.id, 'run_number', r.run_number)"
    + " FROM automation_runs r WHERE r.id = sessions.automation_run_id) AS automation_run"
)
# Record fields kept out of what the frontend receives.
_INTERNAL_FIELDS = (
    "title_custom", "rename_pending", "file_modified_at", "app_modified_at",
    "plan_path", "plan_link", "history_dir", "turn_open", "detached_at",
    "remote_control_bridge", "spawn_version", "provider_session_id", "crons",
)
_BOOL_FIELDS = (
    "finished", "title_custom", "rename_pending", "turn_open", "priority", "remote_control"
)


def _record(row: sqlite3.Row) -> SessionRecord:
    fields = {key: row[key] for key in row.keys()}
    for key in _BOOL_FIELDS:
        fields[key] = bool(fields[key])
    if isinstance(fields.get("automation_run"), str):
        fields["automation_run"] = json.loads(fields["automation_run"])
    return SessionRecord(**fields)


def remote_name(record: SessionRecord) -> str:
    """Name the session has in the Claude app: its title (or first prompt) on one line,
    cut at REMOTE_NAME_MAX characters."""
    for text in (record.title if record.title != DEFAULT_TITLE else "", record.first_prompt):
        name = " ".join((text or "").split())[:REMOTE_NAME_MAX].rstrip()
        if name:
            return name
    return REMOTE_NAME_FALLBACK


def _strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def display_state(
    state: SessionState,
    *,
    finished: bool,
    last_activity_at: int,
    last_seen_at: int | None,
    now: float,
    finished_after: float,
    cli_running: bool = False,
    subagents_running: bool = False,
    marked: bool = False,
    last_turn_failed: bool = False,
) -> DisplayState:
    """State shown to the user: running, in the background, waiting for them, or finished.

    `finished_after` is in seconds: a session without activity for longer counts
    as finished. A pending decision always waits for the user. A session without a
    client (`closed`) whose CLI is mid-turn is running. An idle one whose client still
    runs a subagent or a background command after the main turn ended is in the
    background, unless that turn failed or was interrupted (`last_turn_failed`): then
    it waits for the person. A marked session (`marked`) never finishes by inactivity.
    """
    if state in ("connecting", "running"):
        return "running"
    if state == "awaiting_decision":
        return "waiting"
    if cli_running and state == "closed":
        return "running"
    if subagents_running and state == "idle":
        return "waiting" if last_turn_failed else "background"
    if finished:
        return "finished"
    if not marked and now - last_activity_at > finished_after:
        return "finished"
    return "waiting"


def resolve_mark(
    record: SessionRecord,
    *,
    mark: str | None | EllipsisType,
    mark_note: str | None | EllipsisType,
    mark_until: int | None | EllipsisType,
    now: int,
) -> dict[str, Any]:
    """Record fields a mark request changes; `...` keeps the current value.

    Changing `mark` drops the note and the wake time not sent along. A note needs
    `blocked`, a wake time `on_hold`; a wake time sent must be in the future and at
    most MARK_UNTIL_MAX away; a note (spaces collapsed) has at most MARK_NOTE_MAX
    characters. Raises InvalidMarkError."""
    if mark is ... and mark_note is ... and mark_until is ...:
        return {}
    new_mark = record.mark if mark is ... else mark
    if new_mark is not None and new_mark not in MARKS:
        raise InvalidMarkError("Marcação inválida.")
    switched = mark is not ... and mark != record.mark
    if mark_note is ...:
        note = None if switched else record.mark_note
    else:
        note = " ".join((mark_note or "").split()) or None
        if note is not None and len(note) > MARK_NOTE_MAX:
            raise InvalidMarkError(f"A nota pode ter até {MARK_NOTE_MAX} caracteres.")
    until = (None if switched else record.mark_until) if mark_until is ... else mark_until
    if note is not None and new_mark != "blocked":
        raise InvalidMarkError("A nota só vale para sessões bloqueadas.")
    if until is not None and new_mark != "on_hold":
        raise InvalidMarkError("A data só vale para sessões em espera.")
    if mark_until is not ... and until is not None and not now < until <= now + MARK_UNTIL_MAX:
        raise InvalidMarkError("Escolha uma data no futuro, em até um ano.")
    wanted = {"mark": new_mark, "mark_note": note, "mark_until": until}
    return {key: value for key, value in wanted.items() if getattr(record, key) != value}


def context_window(*models: str | None) -> int:
    """Context window of the model: the large one when any id ends in `[1m]`."""
    if any(model and model.endswith("[1m]") for model in models):
        return LARGE_CONTEXT_WINDOW
    return DEFAULT_CONTEXT_WINDOW


def _percent(used: int, limit: int) -> float:
    return round(min(used / limit * 100, 100.0), 1)


def context_from_usage(
    used_tokens: int, *models: str | None
) -> dict[str, Any] | None:
    """`{used_tokens, max_tokens, percent}` from the tokens of the last message.

    Without `[1m]` in any model id, more than 200k tokens can only fit the large window.
    """
    if used_tokens <= 0:
        return None
    limit = context_window(*models)
    if used_tokens > limit:
        limit = LARGE_CONTEXT_WINDOW
    return {"used_tokens": used_tokens, "max_tokens": limit, "percent": _percent(used_tokens, limit)}


def context_from_sdk(usage: Any) -> dict[str, Any] | None:
    """Context of a `get_context_usage()` response; None when it is unusable."""

    def integer(value: Any) -> int | None:
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    if not isinstance(usage, dict):
        return None
    used = integer(usage.get("totalTokens"))
    limit = integer(usage.get("rawMaxTokens")) or integer(usage.get("maxTokens"))
    if used is None or used < 0 or limit is None or limit <= 0:
        return None
    # The SDK's `percentage` is over `maxTokens` (smaller than `rawMaxTokens`): it would
    # not match the maximum shown, so the percent is computed over the same base.
    return {"used_tokens": used, "max_tokens": limit, "percent": _percent(used, limit)}


CRON_PROMPT_MAX = 200
# A foreground tool without a result for this long shows in the lists ("Comando há 17 min").
LONG_TOOL_SECONDS = 10 * 60
# Tools answered and nothing from the model for this long: the session looks stalled.
STALLED_SECONDS = 5 * 60
# Tools that schedule a cron of the session.
CRON_TOOLS = frozenset({"CronCreate", "ScheduleWakeup"})


def cron_summaries(value: Any) -> list[dict[str, Any]] | None:
    """The `session_crons` of a Stop hook as the app keeps them: id, schedule,
    recurring and the start of the prompt, made safe to show. None when not a list;
    entries without a string id and schedule are left out."""
    if not isinstance(value, list):
        return None
    crons = []
    for entry in value:
        if not isinstance(entry, dict):
            continue
        cron_id, schedule = entry.get("id"), entry.get("schedule")
        if not isinstance(cron_id, str) or not isinstance(schedule, str):
            continue
        prompt = entry.get("prompt")
        crons.append({
            "id": safe_display(cron_id)[:64],
            "schedule": safe_display(schedule)[:64],
            "recurring": entry.get("recurring") is True,
            "prompt": safe_display(prompt)[:CRON_PROMPT_MAX] if isinstance(prompt, str) else "",
        })
    return crons


def parse_crons(raw: str | None) -> list[dict[str, Any]] | None:
    """Crons saved in the record; None when not known or unreadable."""
    if raw is None:
        return None
    try:
        return cron_summaries(json.loads(raw))
    except ValueError:
        return None


def transcript_path(record: SessionRecord) -> Path:
    """The CLI's JSONL of a Claude session."""
    # cliwatch imports this module, so the import cannot be at the top.
    from claudio_maestro.cliwatch import history_folder_name

    folder = claude_projects_dir() / history_folder_name(record.history_directory)
    return folder / f"{record.session_id}.jsonl"


def describe(
    record: SessionRecord,
    state: SessionState,
    error: str | None,
    seq: int,
    *,
    finished_after: float,
    now: float | None = None,
    effort_pending: bool = False,
    model_resolved: str | None = None,
    model_switch: dict[str, str] | None = None,
    context: dict[str, Any] | None = None,
    pending_permission: dict[str, Any] | None = None,
    last_action: str | None = None,
    pending_kind: str | None = None,
    plan: dict[str, Any] | None = None,
    cli_running: bool = False,
    digest_short: str | None = None,
    plan_done: bool = False,
    closure_verdict: str | None = None,
    subagents_running: bool = False,
    label_ids: list[int] | None = None,
    remote_state: RemoteState = "off",
    remote_url: str | None = None,
    remote_error: str | None = None,
    cron_hint: bool = False,
    last_turn_failed: bool = False,
    background_items: list[dict[str, Any]] | None = None,
    long_tool: dict[str, Any] | None = None,
    stalled_since: int | None = None,
    orchestration_role: str | None = None,
    bot: dict[str, Any] | None = None,
    acting_for_bot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Session as sent to the frontend by listings, PATCH and `session.updated`.

    `cli_running` (the CLI is in the middle of a turn) only counts for a session
    without a client (`closed`): with one, the app itself knows what is going on.
    `subagents_running` (a subagent of the app's client has not finished) only
    counts with a client. A worker of the orchestration (`orchestration_role`) is out of the
    person's attention: it is never unread, and an idle one rests as `waiting` (quiet, because it is
    not unread) instead of counting as work."""
    now = time.time() if now is None else now
    subagents_running = subagents_running and state in _WITH_CLIENT
    fields = asdict(record)
    for key in _INTERNAL_FIELDS:
        del fields[key]
    if bot is not None:
        # "Home Chat" is what the screens call the bot's conversation, not the stored title (which
        # is the kickoff): every list, notice and header reads this one.
        fields["title"] = bot_titles.session_title(record.title, home=bool(bot.get("home")))
    return {
        **fields,
        # Same shape for every provider, as SessionOut returns it.
        "codex_thread_id": (
            record.provider_session_id if record.provider == providers_module.CODEX else None
        ),
        "state": state,
        "error": error,
        "seq": seq,
        "display_state": display_state(
            state,
            finished=record.finished,
            last_activity_at=record.last_activity_at,
            last_seen_at=record.last_seen_at,
            now=now,
            finished_after=finished_after,
            cli_running=cli_running,
            subagents_running=subagents_running,
            marked=record.mark is not None,
            last_turn_failed=last_turn_failed,
        ),
        "unread": orchestration_role != "worker"
        and record.last_activity_at > (record.last_seen_at or 0),
        "orchestration_role": orchestration_role,
        "bot": bot,
        # The bot a worker of the orchestration acts for (`{id, name, mascot, color, notifications}`),
        # None for any other conversation; never set together with `bot`.
        "acting_for_bot": acting_for_bot,
        "awaiting_decision": state == "awaiting_decision",
        "effort_pending": effort_pending,
        "model_resolved": model_resolved,
        "model_switch": model_switch,
        "context": context,
        "pending_permission": pending_permission,
        "last_action": last_action,
        "pending_kind": pending_kind,
        "plan": plan,
        "cli_running": cli_running and state == "closed",
        "subagents_running": subagents_running,
        "digest_short": digest_short,
        "plan_done": plan_done,
        "closure_verdict": closure_verdict,
        "label_ids": list(label_ids or []),
        "interrupted": bool(record.turn_open) and state in ("closed", "error"),
        # `remote_control` (in the record) is what the user asked for; the state is
        # what is true now.
        "remote_control_state": remote_state,
        "remote_control_url": remote_url,
        "remote_control_error": remote_error,
        # Crons of the session as the last Stop hook listed them (None: not known), and
        # whether one was created live since then.
        "crons": parse_crons(record.crons),
        "cron_hint": cron_hint,
        "last_turn_failed": last_turn_failed,
        # What still runs after the main turn ended (shown while in the background).
        "background_items": list(background_items or []) if subagents_running else [],
        # A foreground tool running for long, and a turn whose model went quiet after its
        # tools answered (both only with a client and an open turn).
        "long_tool": long_tool,
        "stalled_since": stalled_since,
    }


@dataclass
class PendingPrompt:
    prompt_id: str
    future: asyncio.Future[PermissionResultAllow | PermissionResultDeny]
    tool_name: str
    input: dict[str, Any]
    display_name: str | None
    description: str | None
    title: str | None
    tool_use_id: str | None
    suggestions: list[PermissionUpdate]

    @property
    def kind(self) -> PromptKind:
        if self.tool_name == QUESTION_TOOL:
            return "question"
        if self.tool_name == PLAN_TOOL:
            return "plan"
        return "tool"

    def subject(self) -> str:
        """One readable line: the command, file, path or URL the tool works on."""
        for key in ("command", "file_path", "path", "url"):
            value = self.input.get(key)
            if isinstance(value, str) and value.strip():
                text = value
                break
        else:
            try:
                text = json.dumps(self.input, ensure_ascii=False)
            except (TypeError, ValueError):
                text = str(self.input)
        text = " ".join(text.split())
        if len(text) > PERMISSION_SUMMARY_MAX:
            text = text[: PERMISSION_SUMMARY_MAX - 1] + "…"
        return text

    def pending_dict(self) -> dict[str, Any]:
        """What the session summary shows for a pending tool permission."""
        return {
            "prompt_id": self.prompt_id,
            "tool_name": self.tool_name,
            "summary": self.subject(),
            "can_allow_always": bool(self.suggestions),
        }

    def to_dict(self) -> dict[str, Any]:
        extra: dict[str, Any] = {}
        if self.kind == "question":
            questions = self.input.get("questions")
            extra["questions"] = questions if isinstance(questions, list) else []
        elif self.kind == "plan":
            plan = self.input.get("plan")
            extra["plan"] = plan if isinstance(plan, str) else ""
        return {
            "kind": self.kind,
            **extra,
            "prompt_id": self.prompt_id,
            "tool_name": self.tool_name,
            "input": self.input,
            "display_name": self.display_name,
            "description": self.description,
            "title": self.title,
            "tool_use_id": self.tool_use_id,
            "suggestions": [s.to_dict() for s in self.suggestions],
            "can_always": bool(self.suggestions),
        }


def validate_images(
    images: list[dict[str, Any]],
    *,
    max_count: int = MAX_IMAGES,
    max_bytes: int = MAX_IMAGE_BYTES,
    max_total_bytes: int = MAX_IMAGES_TOTAL_BYTES,
    what: str = "mensagem",
) -> list[dict[str, Any]]:
    """Check format, size and count of base64 images. Returns their markers
    ({type, media_type, size}); raises InvalidImageError with a pt-BR message. The limits are a
    message's unless the caller gives its own (`what` names the thing that carries them)."""
    if len(images) > max_count:
        raise InvalidImageError(f"Envie no máximo {max_count} imagens por {what}.")
    markers = []
    for position, image in enumerate(images, start=1):
        media_type = image.get("media_type")
        if media_type not in IMAGE_MEDIA_TYPES:
            raise InvalidImageError(
                f"Imagem {position}: formato não aceito. Use PNG, JPEG, GIF ou WebP."
            )
        data = image.get("data")
        try:
            if not isinstance(data, str) or not data:
                raise ValueError
            size = len(base64.b64decode(data, validate=True))
        except (ValueError, binascii.Error):
            raise InvalidImageError(f"Imagem {position}: conteúdo inválido.") from None
        if size > max_bytes:
            raise InvalidImageError(f"Imagem {position}: maior que {max_bytes // MEGABYTE} MB.")
        markers.append({"type": "image", "media_type": media_type, "size": size})
    if sum(marker["size"] for marker in markers) > max_total_bytes:
        raise InvalidImageError(
            f"As imagens somam mais de {max_total_bytes // MEGABYTE} MB. Envie menos imagens."
        )
    return markers


def build_answers(tool_input: dict[str, Any], answers: Any) -> dict[str, str]:
    """Answers of an AskUserQuestion in the format the SDK expects.

    Every question must be answered with non-blank text (one of its labels or
    free text, up to 2000 characters); `multiSelect` takes a list, sent joined
    by ", ". Raises InvalidAnswerError.
    """
    questions = tool_input.get("questions")
    if not isinstance(answers, dict) or not isinstance(questions, list):
        raise InvalidAnswerError("Responda a todas as perguntas.")
    texts = [q.get("question") for q in questions if isinstance(q, dict)]
    if set(answers) != set(texts):
        raise InvalidAnswerError("As respostas não correspondem às perguntas.")

    def clean(value: Any, question: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise InvalidAnswerError(f"Resposta vazia para: {question}")
        value = value.strip()
        if len(value) > MAX_ANSWER_LENGTH:
            raise InvalidAnswerError(f"Resposta longa demais para: {question}")
        return value

    result: dict[str, str] = {}
    for question in questions:
        text = question["question"]
        answer = answers[text]
        if question.get("multiSelect"):
            if not isinstance(answer, list) or not answer:
                raise InvalidAnswerError(f"Escolha ao menos uma opção em: {text}")
            result[text] = MULTI_ANSWER_SEPARATOR.join(clean(a, text) for a in answer)
        else:
            if isinstance(answer, list):
                raise InvalidAnswerError(f"Escolha só uma opção em: {text}")
            result[text] = clean(answer, text)
    return result


def normalize_models(info: dict[str, Any] | None) -> list[dict[str, Any]] | None:
    """The models of `get_server_info()`, only with the fields the app uses."""
    models = info.get("models") if isinstance(info, dict) else None
    if not isinstance(models, list):
        return None
    result = [
        {key: model.get(key) for key in MODEL_FIELDS}
        for model in models
        if isinstance(model, dict) and isinstance(model.get("value"), str)
    ]
    return result or None


# "Opus 4.8", "Opus 5.5 (1M)": the family and the version of a model's display name.
_MODEL_NAME_VERSION = re.compile(r"^([A-Za-z]+) (\d+(?:\.\d+)*)\b")


def _family_version(model: dict[str, Any]) -> tuple[str, tuple[int, ...]] | None:
    """(family, version) of a Claude model, when its id and display name agree on the family."""
    value, name = model.get("value"), model.get("displayName")
    if not isinstance(value, str) or not isinstance(name, str):
        return None
    match = _MODEL_NAME_VERSION.match(name)
    if match is None:
        return None
    family = match.group(1).lower()
    id_family = value.split("-")[1] if value.startswith("claude-") else value.split("[")[0]
    if id_family != family:
        return None
    return family, tuple(int(part) for part in match.group(2).split("."))


def prune_superseded_models(models: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The Claude models without the fixed ids that an alias already covers.

    The CLI lists, besides the aliases (`opus`, `sonnet`...), the fixed ids of older
    versions (`claude-opus-4-8`). A fixed id goes away when an alias of the same family
    points to that version or a newer one. Ids of a family without an alias, newer
    than the alias, or whose version is unknown stay.
    """
    latest: dict[str, tuple[int, ...]] = {}
    for model in models:
        if str(model.get("value", "")).startswith("claude-"):
            continue
        found = _family_version(model)
        if found is not None:
            family, version = found
            latest[family] = max(version, latest.get(family, version))

    def superseded(model: dict[str, Any]) -> bool:
        if not str(model.get("value", "")).startswith("claude-"):
            return False
        found = _family_version(model)
        return found is not None and found[0] in latest and found[1] <= latest[found[0]]

    return [model for model in models if not superseded(model)]


def _session_folder(project: Project, cwd: str | None) -> tuple[str, str | None, str | None]:
    """(cwd, worktree name, worktree path) for a new session of `project`.

    `cwd` is None or the project folder itself: the session opens in the project. Otherwise it
    must be the root of a linked worktree whose pointers agree in both directions (no git
    process: `linked_worktree`) and whose main repository is inside the project. The session
    then records that worktree the way `history` records one it finds in a transcript: the
    resolved folder as `cwd` and as `worktree_path`, with no `history_dir` (the CLI keeps the
    transcript where `cwd` says). This is the cheap half of `gitinfo.project_worktree`.
    """
    if project.kind == SCRATCH_KIND:
        # Every conversation without a project gets a folder of its own, never one the
        # client names.
        if cwd is not None:
            raise InvalidDecisionError("Conversas sem projeto sempre abrem numa pasta nova.")
        return str(scratch_module.new_folder(Path(project.path))), None, None
    if cwd is None or os.path.realpath(cwd) == os.path.realpath(project.path):
        return project.path, None, None
    error = InvalidDecisionError("A pasta da sessão precisa ser o projeto ou uma worktree dele.")
    if not os.path.isabs(cwd) or "\x00" in cwd:
        raise error
    found = linked_worktree(cwd)
    root = Path(os.path.realpath(project.path))
    if (
        found is None
        or str(found.path) != os.path.realpath(cwd)
        or not found.main_repo.is_relative_to(root)
    ):
        raise error
    return str(found.path), found.name, str(found.path)


def new_session_defaults(conn: sqlite3.Connection) -> tuple[str | None, str | None, str | None]:
    """Saved model, effort and mode for new sessions, as `(model, effort, mode)`.

    They come from `preferences` in `app_state`. A missing, unreadable or invalid
    value is None, which leaves the decision to the CLI.
    """
    row = conn.execute("SELECT value FROM app_state WHERE key = 'preferences'").fetchone()
    if row is None:
        return None, None, None
    try:
        preferences = json.loads(row["value"])
    except ValueError:
        return None, None, None
    if not isinstance(preferences, dict):
        return None, None, None
    model = preferences.get("new_session_model")
    effort = preferences.get("new_session_effort")
    mode = preferences.get("new_session_mode")
    model = model.strip() if isinstance(model, str) else None
    if not model or len(model) > 100:
        model = None
    if not isinstance(effort, str) or effort not in EFFORTS:
        effort = None
    if not isinstance(mode, str) or mode not in PERMISSION_MODES:
        mode = None
    return model, effort, mode


def provider_efforts(provider: str) -> tuple[str, ...]:
    return CODEX_EFFORTS if provider == providers_module.CODEX else EFFORTS


def provider_new_session_defaults(
    conn: sqlite3.Connection, provider: str
) -> tuple[str | None, str | None, str | None]:
    """Saved model, effort and mode for an optional provider."""
    preferences = providers_module.preferences_from(conn)
    model = preferences.get(f"{provider}_new_session_model")
    effort = preferences.get(f"{provider}_new_session_effort")
    model = model.strip() if isinstance(model, str) else None
    if not model or len(model) > 100 or not MODEL_PATTERN.match(model):
        model = None
    if not isinstance(effort, str) or effort not in provider_efforts(provider):
        effort = None
    mode = preferences.get("codex_new_session_mode") if provider == providers_module.CODEX else None
    if not isinstance(mode, str) or mode not in PERMISSION_MODES:
        mode = None
    return model, effort, mode


def user_default_permission_mode() -> str | None:
    """`permissions.defaultMode` of the user's CLI settings, used by new sessions.

    The SDK does not inherit it (verified with `auto`). Unknown values are
    ignored, and so is `bypassPermissions`: "Sem perguntas" only applies to new
    sessions when it was chosen (with a confirmation) in the app's Preferências.
    """
    permissions = read_user_claude_settings().get("permissions")
    mode = permissions.get("defaultMode") if isinstance(permissions, dict) else None
    if mode == "bypassPermissions":
        logger.warning(
            "defaultMode bypassPermissions do settings.json ignorado: sessões novas"
            " começam no modo padrão"
        )
        return None
    return mode if isinstance(mode, str) and mode in PERMISSION_MODES else None


def sdk_history_exists(session_id: str, cwd: str) -> bool:
    """Production check: the SDK has a conversation on disk for this session.

    `get_session_info` returns None for a session without an extractable
    summary (e.g. interrupted before any text), so messages are checked too.
    """
    import claude_agent_sdk

    if claude_agent_sdk.get_session_info(session_id, directory=cwd) is not None:
        return True
    return bool(claude_agent_sdk.get_session_messages(session_id, directory=cwd, limit=1))


def sdk_rename_session(session_id: str, title: str, directory: str) -> None:
    import claude_agent_sdk

    claude_agent_sdk.rename_session(session_id, title, directory=directory)


def provider_factory(claude_factory: AgentFactory) -> AgentFactory:
    """Dispatch a session to its provider's client."""

    def factory(options: AgentOptions) -> AgentClient:
        if options.provider == providers_module.KIMI:
            from claudio_maestro.agent.kimi_client import KimiAgentClient

            return KimiAgentClient(options)
        if options.provider == providers_module.CODEX:
            from claudio_maestro.agent.codex_client import CodexAgentClient

            return CodexAgentClient(options)
        return claude_factory(options)

    return factory


def default_agent_factory(options: AgentOptions) -> AgentClient:
    from claudio_maestro.agent.sdk_client import SdkAgentClient

    return provider_factory(lambda opts: SdkAgentClient(opts))(options)


def _stored_details(
    breakdown: dict[str, Any], measured_at: float, context: dict[str, Any] | None
) -> dict[str, Any]:
    """Answer of the context route from the last breakdown kept in memory (no process).

    Without a known context, the breakdown's own total stands in for it (same limit and
    percent as `context_from_sdk`)."""
    if context is None:
        context = {
            "used_tokens": breakdown["total_tokens"],
            "max_tokens": breakdown["max_tokens"],
            "percent": breakdown["percent"],
        }
    return {
        "available": True,
        "live": False,
        "measured_at": measured_at,
        "context": context,
        "breakdown": breakdown,
    }


def _tool_result_text(content: str | list[dict[str, Any]] | None) -> str:
    """The text of a tool result, whether it came as a string or as content blocks."""
    if isinstance(content, str):
        return content
    if not content:
        return ""
    return "\n".join(
        part["text"] for part in content
        if isinstance(part, dict) and isinstance(part.get("text"), str)
    )


def _now() -> int:
    return int(time.time())


async def _deny_all(
    tool_name: str, tool_input: dict[str, Any], context: Any
) -> PermissionResultDeny:
    """Permission callback of the throwaway client that only lists the models."""
    return PermissionResultDeny(message="Cliente só de consulta.")


@dataclass
class _Probe:
    """A measurement of a closed conversation by a temporary process, shared by every
    request for that session. `started` turns true once it has the app-wide slot (before
    that it is only waiting in line and nothing is running)."""

    task: "asyncio.Task[tuple[dict[str, Any], float] | None] | None" = None
    waiters: int = 0
    started: bool = False


@dataclass
class _CliTurn:
    """A session file left mid-turn: `activity_at` (epoch seconds) is the latest write of
    the session file or of one of its subagent files. `announced` is whether clients
    were told it is running, so only the expiry of a signal they saw is announced."""

    activity_at: float
    announced: bool


# Active session ------------------------------------------------------------


BOT_PENDING_FIELDS = ("model", "effort", "permission_mode")


def take_config_pending(db_path: Path, session_id: str) -> dict[str, Any]:
    """The bot's options for the next process of a conversation, and the mark cleared, in one
    transaction (two openers never take the same): the record's values in the database (written
    there by the bot while no process ran, even if this record was read before) with what the bot
    changed while it had a process on top. Blocking: run it in a thread."""
    with closing(db.connect(db_path)) as conn, db.transaction(conn):
        current = conn.execute(
            "SELECT model, effort, permission_mode FROM sessions WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        row = conn.execute(
            "SELECT config_pending FROM bot_session_context"
            " WHERE session_id = ? AND config_pending IS NOT NULL",
            (session_id,),
        ).fetchone()
        if row is not None:
            conn.execute(
                "UPDATE bot_session_context SET config_pending = NULL WHERE session_id = ?",
                (session_id,),
            )
    options = dict(current) if current is not None else {}
    try:
        pending = json.loads(row["config_pending"]) if row is not None else {}
    except ValueError:
        pending = {}
    return {**options, **(pending if isinstance(pending, dict) else {})}


def drop_config_pending(db_path: Path, session_id: str, fields: set[str]) -> None:
    """The person changed `fields` of the conversation by hand: the bot's pending values for them
    are dropped (the others stay). Blocking: run it in a thread."""
    with closing(db.connect(db_path)) as conn, db.transaction(conn):
        row = conn.execute(
            "SELECT config_pending FROM bot_session_context"
            " WHERE session_id = ? AND config_pending IS NOT NULL",
            (session_id,),
        ).fetchone()
        if row is None:
            return
        try:
            pending = json.loads(row["config_pending"])
        except ValueError:
            pending = {}
        kept = {key: value for key, value in pending.items() if key not in fields}
        if kept != pending:
            conn.execute(
                "UPDATE bot_session_context SET config_pending = ? WHERE session_id = ?",
                (json.dumps(kept) if kept else None, session_id),
            )


def write_project_options(
    db_path: Path, project_id: int, values: dict[str, Any], bot_id: str, live: set[str], now: int
) -> None:
    """The bot's new `values` for the Claude conversations of a project, in one transaction: the
    ones in `live` (with a process) get them as pending, merged over what was pending; every other
    one gets them in its record, and those fields leave its pending mark. Blocking: run it in a
    thread."""
    with closing(db.connect(db_path)) as conn, db.transaction(conn):
        assignments = ", ".join(f"{column} = ?" for column in values)
        marks = ", ".join("?" for _ in live)
        conn.execute(
            f"UPDATE sessions SET {assignments} WHERE project_id = ? AND provider = 'claude'"
            + (f" AND session_id NOT IN ({marks})" if live else ""),
            (*values.values(), project_id, *live),
        )
        # What an older change left pending for them would beat these values at their next
        # process: those fields leave the mark (and the mark goes when nothing is left).
        stale = conn.execute(
            "SELECT context.session_id, context.config_pending FROM bot_session_context context"
            " JOIN sessions ON sessions.session_id = context.session_id"
            " WHERE sessions.project_id = ? AND sessions.provider = 'claude'"
            " AND context.config_pending IS NOT NULL"
            + (f" AND context.session_id NOT IN ({marks})" if live else ""),
            (project_id, *live),
        ).fetchall()
        for row in stale:
            try:
                pending = json.loads(row["config_pending"])
            except ValueError:
                pending = {}
            pending = pending if isinstance(pending, dict) else {}
            kept = {key: value for key, value in pending.items() if key not in values}
            if kept != pending:
                conn.execute(
                    "UPDATE bot_session_context SET config_pending = ? WHERE session_id = ?",
                    (json.dumps(kept) if kept else None, row["session_id"]),
                )
        for session_id in sorted(live):
            row = conn.execute(
                "SELECT config_pending FROM bot_session_context WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            try:
                pending = json.loads(row["config_pending"]) if row and row["config_pending"] else {}
            except ValueError:
                pending = {}
            merged = {**(pending if isinstance(pending, dict) else {}), **values}
            conn.execute(
                "INSERT INTO bot_session_context (session_id, bot_id, config_pending, updated_at)"
                " VALUES (?, ?, ?, ?) ON CONFLICT(session_id) DO UPDATE SET"
                " config_pending = excluded.config_pending, updated_at = excluded.updated_at",
                (session_id, bot_id, json.dumps(merged), now),
            )


class ActiveSession:
    def __init__(
        self,
        record: SessionRecord,
        *,
        db_path: Path,
        publish: Publish,
        agent_factory: AgentFactory,
        history_exists: HistoryExists,
        describe: Callable[["ActiveSession"], dict[str, Any]] | None = None,
        get_session_messages: GetSessionMessages | None = None,
        rename_session: RenameSession | None = None,
        history_limit: int = DEFAULT_HISTORY_LIMIT,
        read_tool_results: ReadToolResults | None = None,
        file_mtime: FileMtime | None = None,
        session_file: Callable[[str, str], Path | None] | None = None,
        on_turn_end: Callable[[int], None] | None = None,
        on_connected: Callable[[AgentClient], Any] | None = None,
        read_transcript: history_module.ReadTranscript | None = None,
        link_plan: Callable[[str, str], bool] | None = None,
        refresh_plan: Callable[[str], Awaitable[bool]] | None = None,
        agentd: Any | None = None,
        agentd_any: Any | None = None,
        cli_running: Callable[[str], bool] | None = None,
        agentd_held: set[str] | None = None,
        remote_reconnect_allowed: Callable[[SessionRecord], bool] | None = None,
        scratch_root: Path | None = None,
        session_env: Callable[[str], dict[str, str]] | None = None,
        on_idle: Callable[[str, bool], None] | None = None,
        question_denial: Callable[[str, str], str | None] | None = None,
        tool_denial: Callable[[str], list[str]] | None = None,
        session_policy: Callable[[str], str | None] | None = None,
        origin_of: Callable[[str, str], dict[str, Any] | None] | None = None,
        origin_snapshot: Callable[[str], Callable[[str], dict[str, Any] | None]] | None = None,
        system_prompt: Callable[[str], str | None] | None = None,
        bot_of: Callable[[str, int], dict[str, Any] | None] | None = None,
        bot_options_settled: Callable[[int], Awaitable[None]] | None = None,
        turn_notes: Callable[[str, bool, str | None, str | None], str | None] | None = None,
        turn_notes_refused: Callable[[str], None] | None = None,
        turn_notes_accepted: Callable[[str], None] | None = None,
        turn_unread: Callable[[str, bool, bool], bool | None] | None = None,
        round_of: Callable[[str], bool] | None = None,
        queued_sends: Callable[[str], list[dict[str, Any]]] | None = None,
    ) -> None:
        self.record = record
        # The text a process of this session gets in its system prompt (a bot's preamble), None
        # for none; read at every start (see `SessionManager.set_system_prompt_provider`).
        self._system_prompt = system_prompt
        # The notes a bot's turn carries before the person's words, and the call that says the
        # agent did not take them (see `SessionManager.set_turn_notes`); None: no bots here.
        self._turn_notes = turn_notes
        self._turn_notes_refused = turn_notes_refused
        self._turn_notes_accepted = turn_notes_accepted
        # Whether a bot's turn that ended (`turn_unread(session_id, failed, quiet)`) leaves the
        # conversation unread; None (also as an answer): as for any conversation.
        self._turn_unread = turn_unread
        # Whether the conversation is a round: one a run of a bot's automation opened.
        self._round_of = round_of
        # Whether the person opened the turn that runs, or the last one (mail and a run are not them);
        # None: not known here. The bots ask it of their rounds. It is kept only in memory: after a
        # restart in the middle of a turn, one the person typed on the phone is not told any more (the
        # database never saw it).
        self.turn_by_owner: bool | None = None
        # The run of an automation whose message opened that turn (None: none), kept beside it.
        self.turn_run_id: str | None = None
        # What waits in a bot's queue (`queued_sends(session_id)`: `{"item_id", "text", "images"}`
        # each): a conversation built from the saved one shows it again, as pending.
        self._queued_sends = queued_sends
        # Whether the conversation had been seen when the open turn began: the message that opens
        # it counts as activity, and a turn that must leave nothing unread gives that back.
        self._read_before_turn: bool | None = None
        # Which bot this conversation belongs to, in memory (None: the bots do not exist here).
        self._bot_of = bot_of
        # Waits until no change of a bot's options is being written for a project (see
        # `SessionManager.apply_project_options`); None: nothing to wait for.
        self._bot_options_settled = bot_options_settled
        # Says where a user message came from (`origin_of(session_id, text)`: the orchestration's
        # mail), for the messages loaded from the saved conversation and the cards sent to it.
        self._origin_of = origin_of
        # `origin_snapshot(session_id)` is the same lookup for a whole load, read at once.
        self._origin_snapshot = origin_snapshot
        # Says why this session may not ask the person a question or open the plan (a worker
        # of the orchestration asks its coordinator instead); None allows it.
        self._question_denial = question_denial
        # The tools a process of this session starts without (read at every start).
        self._tool_denial = tool_denial
        # The kind of background run this session is (`look`, `tidy`) or None (see
        # `SessionManager.set_session_policy`); read at every start and reattach.
        self._session_policy = session_policy
        # Told when the session becomes idle (the manager fans it out to whoever waits for it).
        self._on_idle = on_idle
        # Environment of a process this session starts (its identity); None: none is added.
        self._session_env = session_env
        # Root of the folders of conversations without a project (see `scratch`).
        self._scratch_root = scratch_root
        self._remote_reconnect_allowed = remote_reconnect_allowed
        # The manager's signals for the automatic Remote Control reconnect: a terminal
        # `claude` is running in this conversation, and the sessions whose process the
        # agentd may still hold after the last startup (shared set; connecting removes us).
        self._cli_running = cli_running
        self._agentd_held = agentd_held if agentd_held is not None else set()
        # AgentdClient for new processes (None: children of this process) and the one
        # used to attach to processes the agentd kept (whenever the manager has one).
        self._agentd = agentd
        self._agentd_any = agentd_any
        self._read_transcript = read_transcript
        # The manager links a plan the conversation touches and rereads its progress.
        self._link_plan = link_plan
        self._refresh_plan = refresh_plan
        # Plan refreshes scheduled by this session; cancelled when the client goes away.
        self._plan_tasks: set[asyncio.Task[bool]] = set()
        # Edit-like plan-tool calls waiting for their result: tool_use_id -> file_path.
        self._plan_edits: dict[str, str] = {}
        # The last load failed: the next open tries again.
        self._history_failed = False
        # Why the process kept by the agentd died while the app was down (its last stderr
        # line), shown with the interrupted-turn notice.
        self._exit_note: str | None = None
        self._on_turn_end = on_turn_end
        # Awaited after each successful connect (the manager caches the models).
        self._on_connected = on_connected
        # A new effort waits for a reconnect between turns.
        self.effort_pending = False
        # The process came from an older version (see SPAWN_VERSION) and is replaced
        # between turns, the way a pending effort is, so Remote Control can start on one
        # that echoes the phone's messages. Not an effort change: nothing is announced.
        self.respawn_pending = False
        # Context usage read from the connected client at the end of each turn.
        self.context: dict[str, Any] | None = None
        # Last normalized context breakdown and when it was measured (epoch seconds), from
        # the per-turn `summary` read or the on-demand `full` one, whichever came last.
        # Memory only: it answers the context panel while there is no client.
        self.last_breakdown: dict[str, Any] | None = None
        self.last_breakdown_at: float | None = None
        # Model id the CLI resolved (from the last init); not saved.
        self.model_resolved: str | None = None
        # The CLI swapped the model of the session by itself ({original_model, fallback_model}):
        # it stands until the person chooses a model again, the process goes away or the original
        # model answers in a later turn. Memory only; `record.model` stays the person's choice.
        self.model_switch: dict[str, str] | None = None
        self._resolved_before: str | None = None
        self._switch_turn_over = False
        # Models a chain of swaps went through: an init naming one does not end the switch.
        self._switch_passed: set[str] = set()
        # The models of the last swap the saved conversation shows (`Transcript.model_chain`).
        self._saved_model_chain: list[str] = []
        # Counts what says which model is in use (the person's choice, a swap): an older
        # answer of the process about it is then dropped.
        self._model_changes = 0
        self._model_query: asyncio.Task[None] | None = None
        # Last tool used by the main conversation, for the dashboard; memory only.
        self.last_action: str | None = None
        self._effort_task: asyncio.Task[None] | None = None
        self._context_task: asyncio.Task[None] | None = None
        self._context_again = False
        # Every background read of the client (context usage, model in use) still running,
        # including abandoned ones.
        self._context_calls: set[asyncio.Future[Any]] = set()
        # The on-demand `full` read in flight (shared by simultaneous requests).
        self._details_task: asyncio.Task[dict[str, Any]] | None = None
        # A turn the CLI opened by itself (no send pending) is running.
        self._autonomous_turn = False
        # When the open turn began (epoch seconds), None while no turn is open. It is the
        # moment the session went from idle to running, by a message or by the CLI itself; a
        # message sent in the middle of the turn does not restart it, but a queued message
        # whose own turn begins after the result does (see `_read`). After the backend
        # restarts and reattaches to a turn still running, it counts from the reattachment.
        self.turn_started_at: int | None = None
        # Wall clock, in epoch seconds (a test replaces it).
        self._wall_clock: Callable[[], float] = time.time
        # Messages sent during an autonomous turn: the CLI answers them in the turn
        # that follows it (`_followup_owed`), or, if none starts within the grace
        # period (`_followup_task`), it answered them inside the autonomous one.
        self._followup_owed = 0
        self._followup_task: asyncio.Task[None] | None = None
        self.builder = self._new_builder()
        self.pending_turns = 0
        # A CronCreate or ScheduleWakeup came on the live stream after the last Stop hook
        # (which lists the crons and clears this).
        self.cron_hint = False
        # Wall clock of the last message the current client delivered, and what the clients
        # last heard about `long_tool` and `stalled_since` (set or not).
        self._last_message_at: float | None = None
        self._attention_announced = (False, False)
        self.prompts: dict[str, PendingPrompt] = {}
        self.client: AgentClient | None = None
        self.process_closed = False
        self.process_close_failed = False
        self._last_admission_error: ProcessAdmissionDenied | None = None
        self._unclosed_clients: list[AgentClient] = []
        # Uuids of the main-chain messages the current client's stream delivered, and
        # when that client started (wall clock): what tells the app's own writes apart.
        self.own_uuids: set[str] = set()
        self.client_since: float | None = None
        # Uuids of replies written by another process while the app held a client that
        # was not idle (the client is released as soon as it is, or by the next send).
        # Kept apart from `own_uuids`: the app's own reply can reach the file before
        # the stream, and stops counting once the stream delivers it.
        self.foreign_candidates: set[str] = set()
        self.error: str | None = None
        # What kind of failure `error` is, for whoever watches the conversation: `usage_limit`,
        # `connect` (it could not start), `error` (the turn failed) or `exited` (the process went
        # away with no turn running).
        self.error_kind: str | None = None
        self.error_autonomous = False
        # The last turn stopped at the usage limit: orchestration mail waits until someone writes.
        self.usage_limited = False
        # When the usage limit lifts (epoch seconds), when the agent said.
        self.usage_resets_at: int | None = None
        self.seq = 0

        self._db_path = db_path
        # The writes of the origin of a run's message in flight (`_send_message`), kept so they are not collected.
        self._run_note_tasks: set[asyncio.Task[None]] = set()
        self._publish = publish
        self._agent_factory = agent_factory
        self._history_exists = history_exists
        self._connecting = False
        # The automatic reconnect of a failed session keeps showing `error` meanwhile, so
        # each attempt is not a new "stopped with an error" for the clients.
        self._quiet_connect = False
        self._reader: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self._message_lock = asyncio.Lock()
        self._sent_messages = 0
        # Whether the last `_send_message` hit an agent error in `client.send`.
        self._send_failed = False
        self._title_task: asyncio.Task[None] | None = None
        # True once a client connected: the conversation then exists on disk.
        self._has_connected = False
        # A client connected in an earlier instance of this session (forgotten from
        # memory): the next connect resumes, but the history still loads from disk.
        self._connected_before = False
        # Bumped whenever the client is discarded (close or failure), so an
        # in-flight connect or send notices it lost its client.
        self._generation = 0
        self._final = False  # set by shutdown: nothing else is accepted
        self._published_state: tuple[str, str | None] = (self.state, None)
        self._describe = describe
        # Monotonic time the session last became idle; None while not idle.
        self.idle_since: float | None = None
        # Monotonic time of the last time a screen said it was looking at the conversation (`mark_seen`).
        self.viewed_at: float | None = None
        # Disposal of a discarded client still in progress.
        self._disposal: asyncio.Task[None] | None = None
        # Background reconnect that replays a Kimi conversation on open.
        self._replay_task: asyncio.Task[None] | None = None

        self._get_session_messages = get_session_messages
        self._read_tool_results = read_tool_results
        self._rename_session = rename_session
        self._history_limit = history_limit
        self._history_loaded = False
        # The history of a Codex conversation came from its rollout file: the process
        # that connects later must not replay it again.
        self._history_from_disk = False
        self._history_lock = asyncio.Lock()
        self.history_truncated = False
        self._file_mtime = file_mtime
        # session_file(session_id, directory): path of the conversation's `.jsonl`, or None.
        self._session_file = session_file
        # Modification time of the session file at the last load (None: unknown).
        self._loaded_mtime: float | None = None
        # Operations of the manager in progress (open, send): not forgotten meanwhile.
        self.users = 0
        # Wall time of the app's own last activity in this session (seconds).
        self._app_activity_at = 0.0
        # `subagents_running` as last announced in a `session.updated`.
        self._subagents_announced = False
        # Timer of the grace period after the last subagent ended (see
        # SUBAGENT_END_GRACE_SECONDS); while it is set, the session still counts as
        # having a subagent running. Only ever set while idle.
        self._subagent_hold: asyncio.TimerHandle | None = None
        # The app asked the client to stop its tasks and has not seen them end yet:
        # their end is not one the CLI follows with a turn of its own.
        self._stop_requested = False
        # Remote Control as it is now (the record only holds what the user asked for).
        self.remote_state: RemoteState = "off"
        self.remote_url: str | None = None
        self.remote_error: str | None = None
        # Seconds to wait before each automatic attempt after a failure (a test replaces it).
        self.remote_retry_delays: tuple[float, ...] = REMOTE_RETRY_DELAYS
        self._remote_retry_task: asyncio.Task[None] | None = None
        # The task above is inside the call to the agent (not waiting for its turn).
        self._remote_calling = False
        # A `failed` of the bridge came while that call was in flight (see `_schedule_remote_retry`).
        self._remote_retry_wanted = False
        # Automatic attempts since the last time it worked or the user changed it.
        self._remote_attempts = 0

    @property
    def session_id(self) -> str:
        return self.record.session_id

    # State -----------------------------------------------------------------

    @property
    def state(self) -> SessionState:
        if self._connecting and not self._quiet_connect:
            return "connecting"
        if self.client is None:
            return "error" if self.error is not None else "closed"
        if self.prompts:
            return "awaiting_decision"
        if self.pending_turns > 0 or self._autonomous_turn:
            return "running"
        return "idle"

    @property
    def pending_permission(self) -> dict[str, Any] | None:
        """The oldest tool permission still pending (questions and plans do not count)."""
        for prompt in self.prompts.values():
            if prompt.kind == "tool":
                return prompt.pending_dict()
        return None

    @property
    def pending_kind(self) -> str | None:
        """Kind of the oldest pending prompt: tool, question or plan."""
        for prompt in self.prompts.values():
            return prompt.kind
        return None

    def _pending_view(self) -> tuple[dict[str, Any] | None, str | None]:
        return (self.pending_permission, self.pending_kind)

    @property
    def subagents_running(self) -> bool:
        """A subagent or a Bash command (usually in the background) is still running in
        the client, or the last one just ended and the turn the CLI opens for it has not started."""
        return self.builder.subagents_running or (
            self._subagent_hold is not None and self.client is not None
        )

    def _hold_subagent_end(self) -> None:
        """The last subagent just ended while idle: hold the "running" display for
        the autonomous turn that follows. A turn start, close or the timer ends it."""
        self._release_subagent_hold(announce=False)
        self._subagent_hold = asyncio.get_running_loop().call_later(
            SUBAGENT_END_GRACE_SECONDS, self._release_subagent_hold
        )

    def _release_subagent_hold(self, announce: bool = True) -> None:
        hold, self._subagent_hold = self._subagent_hold, None
        if hold is not None:
            hold.cancel()
        if announce:
            self.sync_subagents()

    @property
    def crons(self) -> list[dict[str, Any]] | None:
        """Crons of the session from the last Stop hook (kept in the record); None:
        not known."""
        return parse_crons(self.record.crons)

    @property
    def has_crons(self) -> bool:
        """A cron would wake the session: closing its client would lose it."""
        return bool(self.crons) or self.cron_hint

    async def _on_stop_hook(self, data: dict[str, Any]) -> None:
        """The CLI's Stop hook: its `session_crons` replace what the session knew."""
        crons = cron_summaries(data.get("session_crons"))
        if crons is None:
            return
        raw = json.dumps(crons, ensure_ascii=False)
        changed = raw != self.record.crons or self.cron_hint
        self.cron_hint = False
        if raw != self.record.crons:
            try:
                self.save(crons=raw)
            except Exception:
                logger.exception("Falha ao gravar os agendamentos da sessão %s", self.session_id)
                self.record.crons = raw
        if changed:
            self.emit_updated()

    def _forget_crons(self) -> None:
        """The process ended, and its crons with it (the CLI keeps them in memory; a
        resumed process starts without them)."""
        if self.record.crons is None and not self.cron_hint:
            return
        self.cron_hint = False
        try:
            self.save(crons=None)
        except Exception:
            logger.exception("Falha ao apagar os agendamentos da sessão %s", self.session_id)
            self.record.crons = None
        if not self._final:
            self.emit_updated()

    def long_tool(self, now: float | None = None) -> dict[str, Any] | None:
        """{label, since} of a foreground tool running for LONG_TOOL_SECONDS or more in
        the open turn; None otherwise."""
        if self.state != "running" or self.prompts:
            return None
        found = self.builder.oldest_foreground_tool()
        if found is None:
            return None
        label, since = found
        now = time.time() if now is None else now
        return {"label": label, "since": since} if now - since >= LONG_TOOL_SECONDS else None

    def stalled_since(self, now: float | None = None) -> int | None:
        """Epoch seconds of the last message when the open turn of a Claude session got
        every tool result and nothing came for STALLED_SECONDS (no pending prompt, no
        subagent running); None otherwise. Only what the stream proves."""
        if (
            self.record.provider != providers_module.CLAUDE
            or self.state != "running"
            or self.prompts
            or self.subagents_running
            or self._last_message_at is None
            or not self.builder.last_tools_answered()
        ):
            return None
        now = time.time() if now is None else now
        if now - self._last_message_at < STALLED_SECONDS:
            return None
        return int(self._last_message_at)

    def sync_attention(self) -> None:
        """Announce the session when `long_tool` or `stalled_since` appeared or went
        away since the clients last heard (time alone moves them)."""
        if (self.long_tool() is not None, self.stalled_since() is not None) != self._attention_announced:
            self.emit_updated()

    def _note_live_crons(self, message: Any) -> None:
        """A cron tool called on the live stream: the session has one until the next
        Stop hook says otherwise. History loads never come through here."""
        if self.cron_hint or not isinstance(message, AssistantMessage):
            return
        if any(isinstance(block, ToolUseBlock) and block.name in CRON_TOOLS
               for block in message.content):
            self.cron_hint = True
            self.emit_updated()

    @property
    def busy(self) -> bool:
        """A send or connect holds the lock."""
        return self._lock.locked()

    @property
    def sending_message(self) -> bool:
        """A message is being recorded and sent (it may not hold the send lock yet)."""
        return self._message_lock.locked()

    @property
    def foreign_pending(self) -> bool:
        """Another process continued the conversation (candidates the stream did not deliver)."""
        return bool(self.foreign_candidates - self.own_uuids)

    @property
    def idle_client_only(self) -> bool:
        """The app holds a client but is doing nothing with it: the condition under
        which it would also close it for idleness, and no follow-up turn is owed."""
        return (
            self.state == "idle"
            and not self.busy
            and not self.subagents_running
            and self._followup_owed == 0
        )

    def mail_wait(self, *, holding_message_lock: bool = False) -> str | None:
        """Why a card of orchestration mail could not open a turn of its own now (None: it can).

        `edge`: something long holds it (a turn, a prompt, a connect, the usage limit, a turn left
        open by a restart) and a state change will tell when it ends. `soon`: a short hold that
        ends with no state change (a send in flight, a turn the CLI is about to open), so the
        caller has to look again. Any error but the usage limit does not hold: the next message
        restarts the conversation, as the person's would."""
        if self._final or self.usage_limited:
            return "edge"
        if self.busy or (self.sending_message and not holding_message_lock):
            return "soon"
        if self._followup_owed or self._subagent_hold is not None:
            return "soon"
        state = self.state
        if state == "closed":
            return "edge" if self.record.turn_open else None
        return None if state in ("idle", "error") else "edge"

    def takes_mail(self, *, holding_message_lock: bool = False) -> bool:
        """A card of orchestration mail would open a turn of its own now, not join one."""
        return self.mail_wait(holding_message_lock=holding_message_lock) is None

    def usage_hold_seconds(self) -> float | None:
        """How long the usage limit still holds the chat for what is not the person's message (a prompt of
        a run waits for the limit, the person's message is the retry), or None when it does not: no limit,
        or one with no time to end that is known (a limit nobody says when it lifts holds nothing, so
        the run is not left waiting for a message that may never come), or one that has ended already."""
        if self._final or not self.usage_limited or self.usage_resets_at is None:
            return None
        remaining = self.usage_resets_at - self._wall_clock()
        return remaining if remaining > 0 else None

    def person_must_wait(self, *, holding_message_lock: bool = False) -> bool:
        """A message of the person would join a turn in progress (or a send in flight, a prompt
        waiting): in a bot's chat it waits for the chat to be idle instead. The usage limit does
        not hold the person: a message of theirs is the retry."""
        if self._final or self.usage_limited:
            return False
        wait = self.mail_wait(holding_message_lock=holding_message_lock)
        # A closed conversation whose turn a restart cut: the message resumes it, as it always did.
        return wait is not None and not (wait == "edge" and self.state == "closed")

    def _new_builder(self) -> ConversationBuilder:
        return ConversationBuilder(
            self._origin_for_text, self._origin_snapshot_for_load, self._is_bot_conversation,
            bot_chat=self._is_bot_conversation, run_origin_snapshot=self._run_origins_for_load,
        )

    def _is_read(self) -> bool:
        return self.record.last_activity_at <= (self.record.last_seen_at or 0)

    async def show_pending_message(
        self, item_id: str, text: str, images: list[dict[str, Any]], origin: dict[str, Any] | None = None
    ) -> None:
        """Show a message that waits in the queue of a bot's chat, as pending (once: a message already
        there, pending or sent, is left as it is). The saved conversation comes first, so the message
        shows after it. The message that goes out under the same `item_id` takes its place at the end.
        `origin`: where the message comes from when it is not the person's (see `UserItem.origin`)."""
        await self.ensure_history()
        self._show_queued(item_id, text, images, origin)

    def _show_queued(
        self, item_id: str, text: str, images: list[dict[str, Any]], origin: dict[str, Any] | None = None
    ) -> None:
        if self.builder.get(f"user-{item_id}") is not None:
            return
        markers = validate_images(list(images))
        self._emit_events(self.builder.add_user_message(
            text, markers, message_id=item_id, origin=origin, pending=True
        ))

    def remove_pending_message(self, item_id: str) -> None:
        """Take a message that waited in the queue off the screen (it went to another chat, or the
        chat will never take it)."""
        self._emit_events(self.builder.remove_pending_message(item_id))

    def requeue_message(
        self, item_id: str, text: str, images: list[dict[str, Any]], origin: dict[str, Any] | None = None
    ) -> None:
        """A message of the queue that was recorded on the screen and did not go: it shows as pending again.
        One still pending is left where it is."""
        if getattr(self.builder.get(f"user-{item_id}"), "pending", False):
            return
        self._emit_events(self.builder.remove_user_message(item_id))
        self._show_queued(item_id, text, images, origin)

    async def _show_queued_sends(self) -> None:
        """After the saved conversation is loaded: what waits in the queue is not in the file."""
        if self._queued_sends is None or not self._is_bot_conversation():
            return
        try:
            queued = await asyncio.to_thread(self._queued_sends, self.session_id)
        except Exception:
            logger.exception("Falha ao ler a fila da sessão %s", self.session_id)
            return
        for row in queued:
            try:
                self._show_queued(row["item_id"], row["text"], row["images"], row.get("origin"))
            except Exception:
                logger.exception("Falha ao mostrar uma mensagem da fila da sessão %s", self.session_id)

    def add_memory_card(self, summary: str, memory: dict[str, Any]) -> None:
        """The card of a bot's memory update, in the live conversation."""
        self._emit_events(self.builder.add_memory_card(summary, memory))

    def add_item_note(self, summary: str, note: dict[str, Any]) -> None:
        """The note of a change on a bot's items, in the live conversation."""
        self._emit_events(self.builder.add_item_note(summary, note))

    def add_automation_note(self, note: dict[str, Any], text: str) -> None:
        """The note of the result of a run of an automation, in the live conversation (a status item that
        the agent never reads on its own)."""
        self._emit_events(self.builder.add_automation_note(note, text))

    def replace_automation_note(self, note: dict[str, Any], text: str) -> None:
        """The note of a run written again in the live conversation, when it shows it (it never adds one)."""
        self._emit_events(self.builder.replace_automation_note(note, text))

    def add_automation_card(self, card_id: str, card: dict[str, Any], text: str) -> None:
        """A card of an automation (a run that did not start, a wait that ended), in the live conversation."""
        self._emit_events(self.builder.add_automation_card(card_id, card, text))

    def final_words(self) -> dict[str, Any]:
        """How the turn that just ended ended, as the run it answered needs it: `text`, the last words of
        the main agent in it, with `NO_REPLY` as the agent wrote it (None when it said nothing), `asked`,
        whether it stands at a question to the person, and `interrupted`, whether it was cut short.
        `turn_text` is `text` of the ended turn alone, known only of a turn that ended with a result;
        `stopped`, whether the person stopped it (an interrupted turn that nobody stopped is a failed one)."""
        return {
            "text": self.builder.final_text(),
            "turn_text": self.builder.last_turn_text,
            "asked": bool(self.prompts),
            "interrupted": self.builder.last_turn_failed,
            "stopped": self.builder.last_turn_stopped,
        }

    def add_warning(self, text: str) -> None:
        """A warning of the Maestro's in the live conversation (a notice)."""
        self._emit_events(self.builder.add_notice("warning", text))

    def add_info(self, text: str) -> None:
        """A plain line of the Maestro's in the live conversation (a notice that is no warning)."""
        self._emit_events(self.builder.add_notice("info", text))

    def emit_event(self, type_: str, data: dict[str, Any]) -> None:
        """An event of this conversation that is no change of its items (`bot.memory_updated`)."""
        self._emit(type_, data)

    def mail_ready_edge(self) -> bool:
        """The state a session is in when it can take mail, as far as its state shows."""
        return not self.usage_limited and (
            self.state in ("idle", "error")
            or (self.state == "closed" and not self.record.turn_open)
        )

    def _origin_for_text(self, text: str) -> dict[str, Any] | None:
        if self._origin_of is None:
            return None
        try:
            return self._origin_of(self.session_id, text)
        except Exception:
            logger.exception("Falha ao ler a origem de uma mensagem da sessão %s", self.session_id)
            return None

    def _origin_snapshot_for_load(self) -> Callable[[str], dict[str, Any] | None]:
        if self._origin_snapshot is None:
            return self._origin_for_text
        try:
            return self._origin_snapshot(self.session_id)
        except Exception:
            logger.exception("Falha ao ler a origem das mensagens da sessão %s", self.session_id)
            return lambda text: None

    def _run_facts(self, run_id: str) -> dict[str, Any] | None:
        """The facts of a run a message of it keeps (`chat_rows.run_facts`); None when nothing knows the run or the
        read failed (the message then goes with no origin)."""
        try:
            with closing(db.connect(self._db_path)) as conn:
                return chat_rows.run_facts(conn, run_id)
        except Exception:
            logger.exception("Falha ao ler o run %s da sessão %s", run_id, self.session_id)
            return None

    def _note_run_message(
        self, run_id: str, message_id: str | None, text: str, at: int, facts: dict[str, Any],
        kind: str | None = None,
    ) -> None:
        """Keep that the chat took `text` as the message the run `run_id` sent (`chat_rows.note_run_message`).
        Never fails the send: what could not be kept shows the message as the person's after a reload."""
        try:
            with closing(db.connect(self._db_path)) as conn, db.transaction(conn):
                chat_rows.note_run_message(conn, self.session_id, run_id, message_id, text, at, facts, kind)
        except Exception:
            logger.exception("Falha ao guardar a origem da mensagem do run %s na sessão %s", run_id, self.session_id)

    def _run_origins_for_load(self) -> Callable[[str, str | None], dict[str, Any] | None]:
        """Whether a message of the conversation is the one a run of an automation sent: `lookup(text, message_id)`
        is its origin or None (`chat_rows.run_origins`; one read answers the whole load)."""
        try:
            with closing(db.connect(self._db_path)) as conn:
                return chat_rows.run_origins(conn, self.session_id)
        except sqlite3.Error:
            logger.exception("Falha ao ler a origem dos runs da sessão %s", self.session_id)
            return lambda text, message_id=None: None

    async def send_mail(
        self,
        text: str,
        images: list[dict[str, Any]] | None,
        operation_id: str,
        done: OrderedDict[str, None],
        *,
        resume_finished: bool | Callable[[], bool] = False,
    ) -> str:
        """Send a card of orchestration mail if it opens a turn of its own: `started`, or
        `queued` when it would join the turn in progress (or the conversation is held). `done`
        holds the operations already sent, so repeating one sends nothing. `resume_finished` (the
        Home Chat of a bot): a conversation the person finished reopens with the mail; any other
        stays finished, whatever the mail did meanwhile. A function is asked again inside the
        lock, right before the reopening: connecting takes seconds, and a new Home Chat made
        meanwhile must not have the old one reopened."""
        async with self._message_lock:
            if operation_id in done:
                return "started"
            if not self.takes_mail(holding_message_lock=True):
                return "queued"
            # Connect before the card is written to the conversation: a connection that fails
            # (a folder that is gone) leaves nothing behind, so trying again copies nothing, and
            # quietly: the failure shows in the state, with no line in the chat per attempt.
            await self.ensure_history()

            def finished_for_mail() -> bool:
                """Finished and not a conversation that mail reopens (the question is asked again at
                each step: connecting takes seconds, and a new Home Chat may be made meanwhile)."""
                if not self.record.finished:
                    return False
                return not (resume_finished() if callable(resume_finished) else resume_finished)

            if finished_for_mail():
                return "queued"
            connected_here = False
            async with self._lock:
                await self._wait_disposal()
                if self.client is None and not self._final:
                    connected_here = await self._connect(quiet=True)
                    if not connected_here:
                        return "queued"
            if finished_for_mail():
                # No longer to be reopened: the card stays out of it, queued, and its next look
                # sends it to the conversation that takes it. The process this mail started closes.
                if connected_here:
                    await self.close()
                return "queued"
            # The Home Chat of a bot, finished by the person, takes mail anyway: the mail resumes
            # it, but leaves the mark as it is.
            if self.record.finished:
                self.save(finished=False, finished_at=None)
            # The delivery saved the card's hash when it offered it: the item says it is mail.
            if not await self._send_message(
                text, images, reopen=False, origin=self._origin_for_text(text), carried=False
            ):
                return "queued"
            if self._send_failed:
                # The card is in the conversation but the agent failed taking it: not done, and
                # not to be sent again whole.
                raise MailInDoubtError(operation_id)
            done[operation_id] = None
            while len(done) > MAIL_DONE_LIMIT:
                done.popitem(last=False)
            return "started"

    async def release_for_external(self) -> bool:
        """Another process continued this conversation: drop the idle client, so the
        next message resumes from the file. Does nothing if the app started working."""
        if not self.idle_client_only:
            return False
        logger.info("Sessão %s alterada por outro processo; cliente solto", self.session_id)
        # The file's mtime now includes the other process's write: keep it out of
        # `app_modified_at`, so the "modificada fora do app" notice stays.
        await self.close(record_mtime=False)
        if self.record.remote_control:
            # The mark stays and the chip says so; the next send resumes and turns it on.
            self._set_remote("elsewhere")
        return True

    def _refresh_state(self) -> None:
        turn_open = self.pending_turns > 0 or self._autonomous_turn
        if turn_open:
            self._exit_note = None  # a new turn: the old death is history
            if self.turn_started_at is None:
                self.turn_started_at = int(self._wall_clock())
                self._emit("turn.started", {"started_at": self.turn_started_at})
        else:
            self.turn_started_at = None
        if not self._final and turn_open != self.record.turn_open:
            try:
                self.save(turn_open=turn_open)
            except Exception:
                logger.exception("Falha ao gravar o turno da sessão %s", self.session_id)
        if self.state == "idle":
            if self.idle_since is None:
                self.idle_since = time.monotonic()
        else:
            self.idle_since = None
        current = (self.state, self.error)
        if current != self._published_state:
            before = self._published_state
            self._published_state = current
            data: dict[str, Any] = {"state": current[0], "error": current[1]}
            if current[0] == "error":
                data["error_kind"] = self.error_kind
                if self.error_autonomous:
                    data["autonomous"] = True
                if self.error_kind == "usage_limit":
                    data["resets_at"] = self.usage_resets_at
            self._emit("session.state", data)
            if current[0] != before[0] and self.mail_ready_edge():
                # A turn that worked (idle again after running) is a real change; the rest
                # (closing, a failed connection) may be what an attempt to deliver caused.
                self._announce_idle(
                    real=current[0] == "idle" and before[0] in ("running", "awaiting_decision")
                )

    def forgive_interrupted(self) -> bool:
        """A closed conversation whose turn a restart cut stops counting as interrupted (whoever
        watches it was told), so orchestration mail may start it again. True when it changed."""
        if self.state != "closed" or not self.record.turn_open:
            return False
        self.save(turn_open=False)
        self.emit_updated()
        self._announce_idle()
        return True

    def _announce_idle(self, *, real: bool = False) -> None:
        """Tell the manager this session can take its next card of mail. A failing listener
        never breaks the session."""
        if self._on_idle is None:
            return
        try:
            self._on_idle(self.session_id, real)
        except Exception:
            logger.exception("Falha ao avisar que a sessão %s está ociosa", self.session_id)

    # Events ----------------------------------------------------------------

    def _emit(self, type_: str, data: dict[str, Any]) -> None:
        self.seq += 1
        self._publish(
            {"session_id": self.session_id, "seq": self.seq, "type": type_, "data": data}
        )

    def _emit_events(self, events: list[Event]) -> None:
        for event in events:
            self._emit(event.type, event.data)

    def snapshot(self) -> dict[str, Any]:
        init = self.builder.init
        items, cut = cap_items(self.builder.snapshot(), SNAPSHOT_MAX_BYTES)
        return {
            **self.summary(),
            "items": items,
            "prompts": [prompt.to_dict() for prompt in self.prompts.values()],
            "init": asdict(init) if init is not None else None,
            "history_truncated": self.history_truncated or cut,
            "external_activity": self.external_activity,
            "turn_output_tokens": self.builder.turn_output_tokens,
            "turn_started_at": self.turn_started_at,
        }

    @property
    def active(self) -> bool:
        """A client is connected or connecting in this app."""
        return self.client is not None or self._connecting

    @property
    def external_activity(self) -> bool:
        """The history file changed in the last minute while the app was not using it.

        What the app itself wrote does not count: `app_modified_at` (the file's
        mtime saved at the end of each turn, close or failure) survives restarts.
        """
        modified = self.record.file_modified_at
        if self.active or modified is None:
            return False
        own = max(self._app_activity_at, self.record.app_modified_at or 0)
        return (
            time.time() - modified <= EXTERNAL_ACTIVITY_WINDOW
            and modified > own + APP_WRITE_TOLERANCE
        )

    async def _record_app_mtime(self) -> None:
        """Save the file's mtime as the app leaves it (not external activity)."""
        current = await self._current_mtime()
        if current is None:
            return
        try:
            self.save(app_modified_at=int(current))
        except Exception:
            logger.exception("Falha ao gravar a data do arquivo da sessão %s", self.session_id)

    # History ---------------------------------------------------------------

    @property
    def forgettable(self) -> bool:
        """Closed, without client, prompts, turns or operations in progress."""
        return (
            self.state == "closed"
            and self.users == 0
            and self.pending_turns == 0
            and not self.busy
            and not self._history_lock.locked()
            and (self._disposal is None or self._disposal.done())
            # Only memory says another process holds the conversation.
            and self.remote_state != "elsewhere"
        )

    async def delete_temp_folder(self, delete: Callable[[], bool]) -> bool:
        """Run the blocking `delete` (the sweep of the session's temp folder) in a thread, as
        a disposal: a connect or send waits for it, so a process never starts on a folder
        being deleted. Does nothing, and returns False, when the session may have a process.
        The check and the start of the disposal share no await."""
        if self.process_may_run:
            return False
        task = asyncio.create_task(asyncio.to_thread(delete))
        self._disposal = task
        try:
            return await asyncio.shield(task)
        finally:
            if self._disposal is task and task.done():
                self._disposal = None

    @property
    def process_may_run(self) -> bool:
        """The session has, or may still have, a process or work using its temp folders:
        a client (even one whose close failed), a connect, a turn, a send, a disposal."""
        return (
            self.active
            or self.client is not None
            or bool(self._unclosed_clients)
            or self.pending_turns > 0
            or self._autonomous_turn
            or self.busy
            or self.sending_message
            or self.record.turn_open
            or (self._disposal is not None and not self._disposal.done())
        )

    async def _current_mtime(self) -> float | None:
        if self._file_mtime is None or self.record.provider != providers_module.CLAUDE:
            return None
        try:
            return await asyncio.to_thread(self._file_mtime, self.session_id, self.record.history_directory)
        except Exception:
            logger.exception("Falha ao consultar o arquivo da sessão %s", self.session_id)
            return None

    async def reload_if_modified(self) -> None:
        """Without a client, reload the conversation if its file changed since the last load."""
        if (
            self.active or self.prompts or self.pending_turns
            or (self._get_session_messages is None and self._read_transcript is None)
            # Another operation (a send holding the lock, a second open) is running:
            # replacing the builder now could drop a message just sent.
            or self.busy or self.users > 1
        ):
            return
        current = await self._current_mtime()
        if current is None or (self._loaded_mtime is not None and current <= self._loaded_mtime):
            return
        if self._loaded_mtime is None and not self._history_loaded:
            return  # never loaded: ensure_history reads it
        async with self._history_lock:
            if self.active:
                return
            self.builder = self._new_builder()
            self.history_truncated = False
            self._history_loaded = False
            self._has_connected = False
            # The frontend drops what it shows and fetches the snapshot again.
            self._emit("conversation.reset", {})
        await self.ensure_history()

    async def ensure_history(
        self, *, live: bool = False, process_started_at: float | None = None
    ) -> None:
        """Load the saved conversation once, before anything else is shown or sent (and show what
        waits in a bot's queue after it)."""
        loaded = self._history_loaded
        await self._load_history_once(live=live, process_started_at=process_started_at)
        if self._history_loaded and not loaded:
            await self._show_queued_sends()

    async def _load_history_once(
        self, *, live: bool = False, process_started_at: float | None = None
    ) -> None:
        """Load the saved conversation once, before anything else is shown or sent.

        Only the last `history_limit` messages are kept (`history_truncated`).
        No client is created. A failed load leaves a warning and is tried again
        on the next call. With `live`, a process still runs the open turn (reattach):
        the unanswered tool calls stay open and there is no "interrupted" notice.
        """
        if self._history_loaded:
            return
        if self.record.provider != providers_module.CLAUDE:
            if self.record.provider == providers_module.CODEX and not live:
                await self._load_codex_history()
            else:
                # The other providers (and a reattached Codex process) replay their
                # native history when the client connects.
                self._history_loaded = True
            return
        async with self._history_lock:
            if self._history_loaded:
                return
            if self._history_failed and self._only_failure_notice():
                # Drop the warning of the failed attempt and try again.
                self.builder = self._new_builder()
            if (
                (self._get_session_messages is None and self._read_transcript is None)
                or self._has_connected
                or self.builder.items
            ):
                self._history_loaded = True
                return
            retry = self._history_failed
            self._loaded_mtime = await self._current_mtime()
            try:
                loaded = await self._load_entries()
            except Exception:
                logger.exception("Falha ao carregar o histórico da sessão %s", self.session_id)
                self.builder.add_notice("warning", HISTORY_LOAD_FAILED)
                self._history_failed = True
                return
            (entries, tool_results, skipped, compact, tool_times, entry_times,
             task_endings, task_resumes, subagent_models, background_launches,
             model_switches) = loaded
            self._history_failed = False
            self._link_history_plan(entries)
            background_entries = None
            if len(entries) > self._history_limit:
                self.history_truncated = True
                # Scan launches beyond the display window without rendering old messages.
                background_entries = entries if live else None
                entries = entries[-self._history_limit:]
            self.builder.load_history(
                entries, tool_results, compact, live=live, tool_times=tool_times,
                entry_times=entry_times, task_endings=task_endings, task_resumes=task_resumes,
                subagent_models=subagent_models, process_started_at=process_started_at,
                background_entries=background_entries, background_launches=background_launches,
                model_switches=model_switches,
            )
            await self._restore_automation_rows()
            if (
                self.record.turn_open and not self.active and not live
                and not await asyncio.to_thread(self._settle_ended_turn)
            ):
                self.builder.add_notice("warning", INTERRUPTED_TEXT)
                if self._exit_note:
                    self.builder.add_notice("warning", self._exit_note)
            if skipped:
                self.builder.add_notice("warning", HISTORY_LINES_SKIPPED)
            self._history_loaded = True
            if retry:
                # Other tabs still show the warning: they fetch the snapshot again.
                self._emit("conversation.reset", {})

    async def _restore_automation_rows(self) -> None:
        """Put back, among the items just read, the lines the automations left in this chat (cards, result notes).
        A failed read leaves the conversation as the file has it."""
        # Only the end of the conversation was read: what the lines kept from before it stays out.
        since = self.builder.first_item_at() if self.history_truncated else None
        try:
            rows = await asyncio.to_thread(self._read_automation_rows, since)
        except Exception:
            logger.exception("Falha ao ler as linhas das automações da sessão %s", self.session_id)
            return
        if rows:
            self.builder.restore_automation_rows(rows)

    def _read_automation_rows(self, since: int | None) -> list[dict[str, Any]]:
        with closing(db.connect(self._db_path)) as conn:
            return chat_rows.for_session(conn, self.session_id, since)

    async def _load_codex_history(self) -> None:
        """Show a closed Codex conversation from its rollout file, as Claude's is shown.

        Without this, the conversation only appears after a Codex process connects and
        replays it item by item. When there is no usable file (not found, unreadable,
        a format this version does not know), nothing changes: the connect replays."""
        async with self._history_lock:
            if self._history_loaded:
                return
            thread_id = self.record.provider_session_id
            if (
                self._has_connected or self.builder.items or self.active
                or not thread_id
            ):
                self._history_loaded = True
                return
            model = self.record.model if self.record.model != DEFAULT_MODEL_VALUE else None
            try:
                found = await asyncio.to_thread(self._read_codex_history, thread_id, model)
            except Exception:
                logger.exception("Falha ao ler o histórico do Codex da sessão %s", self.session_id)
                found = None
            self._history_loaded = True
            # A connect that started meanwhile replays by itself.
            if found is None or self._has_connected or self.builder.items or self.active:
                return
            history, messages = found
            self.builder.load_messages(messages)
            if not self.builder.items:
                return
            self._history_from_disk = True
            self.history_truncated = history.total > len(history.items)
            await self._restore_automation_rows()
            if self.record.turn_open:
                self.builder.add_notice("warning", INTERRUPTED_TEXT)
                if self._exit_note:
                    self.builder.add_notice("warning", self._exit_note)
            if history.skipped:
                self.builder.add_notice("warning", HISTORY_LINES_SKIPPED)
            if self.context is None:
                self.context = context_from_sdk(
                    codex_messages.context_from_usage(history.usage, model, full=False)
                )

    def _read_codex_history(
        self, thread_id: str, model: str | None
    ) -> tuple[codex_rollout.RolloutHistory, list[tuple[Any, int | None]]] | None:
        found = codex_rollout.read_codex_history(
            thread_id, self._history_limit, Path(self.record.work_dir())
        )
        if found is None:
            return None
        history, _ = found
        return history, codex_rollout.messages_of(history, self.session_id, model)

    def _only_failure_notice(self) -> bool:
        items = self.builder.items
        return all(getattr(item, "text", None) == HISTORY_LOAD_FAILED for item in items)

    def ensure_replay(self) -> None:
        """Reconnect in the background when the provider replays history on connect."""
        if (
            self.record.provider == providers_module.CLAUDE
            or self._history_from_disk
            or self.client is not None
            or self._connecting
            or self._final
            or not self.record.provider_session_id
            or (self._replay_task is not None and not self._replay_task.done())
        ):
            return
        self._replay_task = asyncio.create_task(self._replay_history())

    async def _replay_history(self) -> None:
        try:
            async with self._lock:
                await self._wait_disposal()
                if self.client is None and not self._connecting and not self._final:
                    await self._connect(enable_remote=False)
        except Exception:
            logger.exception("Falha ao recarregar a conversa da sessão %s", self.session_id)

    async def _load_entries(
        self,
    ) -> tuple[
        list[Any], dict[str, dict[str, Any]], int, set[str], dict[str, dict[str, int]],
        dict[str, int], dict[str, dict[str, Any]], dict[str, int], dict[str, str], dict[str, str],
        list[dict[str, Any]]
    ]:
        """(entries, tool results, skipped lines, compact summary uuids, subagent times,
        entry times, task endings, task resumes, subagent models, background launches,
        model swaps)."""
        if self._read_transcript is not None:
            transcript = await asyncio.to_thread(
                self._read_transcript, self.session_id, self.record.history_directory
            )
            if transcript is None:
                return [], {}, 0, set(), {}, {}, {}, {}, {}, {}, []
            self._saved_model_chain = list(getattr(transcript, "model_chain", None) or [])
            return (
                list(transcript.messages), transcript.tool_results,
                transcript.skipped_lines, set(transcript.compact_uuids),
                dict(getattr(transcript, "tool_times", None) or {}),
                dict(getattr(transcript, "entry_times", None) or {}),
                dict(getattr(transcript, "task_endings", None) or {}),
                dict(getattr(transcript, "task_resumes", None) or {}),
                dict(getattr(transcript, "subagent_models", None) or {}),
                dict(getattr(transcript, "background_launches", None) or {}),
                list(getattr(transcript, "model_switches", None) or []),
            )
        assert self._get_session_messages is not None
        entries = list(
            await asyncio.to_thread(self._get_session_messages, self.session_id, self.record.history_directory)
            or []
        )
        tool_results: dict[str, dict[str, Any]] = {}
        if self._read_tool_results is not None and entries:
            try:
                tool_results = await asyncio.to_thread(
                    self._read_tool_results, self.session_id, self.record.history_directory
                )
            except Exception:
                logger.exception(
                    "Falha ao ler os resultados de ferramentas da sessão %s", self.session_id
                )
        return entries, tool_results, 0, set(), {}, {}, {}, {}, {}, {}, []

    async def _apply_pending_rename(self) -> None:
        """Write a title chosen before the conversation existed on disk."""
        if (
            not self.record.rename_pending
            or self._rename_session is None
            or self.record.provider != providers_module.CLAUDE
        ):
            return
        try:
            await asyncio.to_thread(
                self._rename_session, self.session_id, self.record.title, self.record.history_directory
            )
        except Exception:
            logger.exception("Falha ao aplicar o nome pendente da sessão %s", self.session_id)
            return
        self.save(rename_pending=False)

    def summary(self) -> dict[str, Any]:
        if self._describe is not None:
            return self._describe(self)
        return describe(
            self.record, self.state, self.error, self.seq,
            finished_after=DEFAULT_FINISHED_AFTER_DAYS * DAY_SECONDS,
            effort_pending=self.effort_pending,
            model_resolved=self.model_resolved,
            model_switch=self.model_switch,
            context=self.context,
            pending_permission=self.pending_permission,
            last_action=self.last_action,
            pending_kind=self.pending_kind,
            subagents_running=self.subagents_running,
            remote_state=self.remote_state,
            remote_url=self.remote_url,
            remote_error=self.remote_error,
            cron_hint=self.cron_hint,
            last_turn_failed=self.builder.last_turn_failed,
            background_items=self.builder.background_items(),
            long_tool=self.long_tool(),
            stalled_since=self.stalled_since(),
        )

    def emit_updated(self) -> None:
        data = self.summary()
        data["seq"] = self.seq + 1  # the seq of this very event
        self._subagents_announced = bool(data.get("subagents_running"))
        self._attention_announced = (
            data.get("long_tool") is not None, data.get("stalled_since") is not None,
        )
        self._emit("session.updated", data)

    def sync_subagents(self) -> None:
        """Announce the session when `subagents_running` differs from what the
        clients last saw: a subagent started or ended without the state changing
        (an idle session shows as running while one works), or the last one
        outlived SUBAGENT_MAX_SECONDS and no longer counts. The cards of those lost
        subagents are announced as stopped first."""
        self._emit_events(self.builder.expire_lost_subagents())
        if self.subagents_running != self._subagents_announced:
            self.emit_updated()

    def save(self, **changes: Any) -> None:
        """Write record fields to the database and memory."""
        assignments = ", ".join(f"{column} = ?" for column in changes)
        with closing(db.connect(self._db_path)) as conn:
            conn.execute(
                f"UPDATE sessions SET {assignments} WHERE session_id = ?",
                (*changes.values(), self.session_id),
            )
        for key, value in changes.items():
            setattr(self.record, key, value)

    async def has_history(self) -> bool:
        return self._has_connected or await self._check_history()

    # Sending ---------------------------------------------------------------

    async def send(
        self, text: str, images: list[dict[str, Any]] | None = None, *,
        dispatch_id: str | None = None, item_id: str | None = None, hold_if_busy: bool = False,
        carried: bool = True, automation_run_id: str | None = None,
        still_wanted: Callable[[], bool] | None = None, on_sent: Callable[[], None] | None = None,
        run_message_kind: str | None = None,
    ) -> bool | None:
        """Send a message. `item_id` names the item of the message in the conversation (the one
        a pending message showed); `dispatch_id` is the id the agent is given for it (its `uuid`),
        which the result of the turn reports. `hold_if_busy` (a bot's chat): nothing is sent, and None
        is returned, when the message would join a turn in progress (`person_must_wait`). `carried`
        false and `automation_run_id` (the message is the prompt of a run of an automation) are what
        a bot's turn notes are told (`_send_message`). `still_wanted` is asked, holding the lock,
        right before the message is recorded and again right before it goes to the agent: a no
        stops it (`SendWithdrawnError`, nothing sent, nothing left on the screen). The prompt of a
        run is also held while the usage limit holds the chat (the person's message is the retry; a
        run is not). `on_sent` is called when the agent took the message.
        """
        # Preparing announcements and committing their receipt share the same lock:
        # concurrent messages cannot pick up the same pending announcements.
        async with self._message_lock:
            if hold_if_busy and (
                self.person_must_wait(holding_message_lock=True)
                or (automation_run_id is not None and self.usage_hold_seconds() is not None)
            ):
                return None
            return await self._send_message(
                text, images, dispatch_id=dispatch_id, item_id=item_id, carried=carried,
                automation_run_id=automation_run_id, still_wanted=still_wanted, on_sent=on_sent,
                run_message_kind=run_message_kind,
            )

    async def _send_message(
        self, text: str, images: list[dict[str, Any]] | None = None, *,
        dispatch_id: str | None = None, reopen: bool = True, origin: dict[str, Any] | None = None,
        carried: bool = True, item_id: str | None = None, automation_run_id: str | None = None,
        still_wanted: Callable[[], bool] | None = None, on_sent: Callable[[], None] | None = None,
        run_message_kind: str | None = None,
    ) -> bool:
        """Record the message, connect if needed and send it.

        `reopen` false (orchestration mail) leaves the person's mark on the conversation, and
        `origin` marks the item as that mail. `carried` false (mail) says the message holds no
        words of the person: a bot's turn notes then bring only the rules and the first run.
        `item_id` is the id of the item when the message was already shown as pending.
        `automation_run_id` says the message is the prompt of a run of an automation: the turn it
        opens belongs to that run (a bot's turn notes record it). `run_message_kind` (`result`,
        `followup`) says it is not the prompt of that run but what it, or its round, said: it shows as
        a result, and is kept in the ledger before the agent is given it. `still_wanted` and `on_sent`:
        see `send`; a message that was recorded and is then no longer wanted is taken off the screen.

        `images` are `{media_type, data}` in base64; they go as content blocks and
        the item keeps only markers. Agent failures do not raise: they move the
        session to `error`.
        """
        images = list(images or [])
        markers = validate_images(images)
        text = text or ""
        if not text.strip() and not images:
            raise EmptyMessageError("A mensagem está vazia.")
        if self._final:
            raise SessionClosedError("O servidor está encerrando. A mensagem não foi enviada.")
        # The saved conversation comes first, so the new message goes after it.
        await self.ensure_history()
        if (
            self.record.provider != providers_module.CLAUDE
            and self.client is None
            and self.record.provider_session_id is not None
        ):
            # Replaying the conversation comes before the new message is recorded.
            async with self._lock:
                await self._wait_disposal()
                if not self._final and self.client is None:
                    await self._connect()
        if still_wanted is not None and not still_wanted():
            raise SendWithdrawnError(SEND_WITHDRAWN_TEXT)
        run_facts = None
        run_at = int(self._wall_clock())
        if automation_run_id is not None:
            # The prompt of a run (or its "Enviar de novo"), or what it said, told to a bot: it shows where it
            # comes from, and is kept for the load (below).
            run_facts = await asyncio.to_thread(self._run_facts, automation_run_id)
            if run_facts is not None and origin is None:
                origin = chat_rows.origin_of(automation_run_id, run_facts, run_at, run_message_kind)
        # The user's message is recorded first so it is never lost.
        if dispatch_id is None and (
            self.record.provider == providers_module.CODEX or self._is_bot_conversation()
        ):
            # The id the agent gets for the message: what the result of its turn names (`message_ids`).
            dispatch_id = str(uuid.uuid4())
        sent_text = text
        added = self.builder.add_user_message(
            sent_text, markers, message_id=item_id or dispatch_id, origin=origin
        )
        self._emit_events(added)
        user_item_id = next((e.data["id"] for e in added if e.type == "item.upsert"), None)
        opens_turn = self.pending_turns == 0 and not self._autonomous_turn
        if opens_turn:
            # The turn this message opens: was the conversation seen before it?
            self._read_before_turn = self._is_read()
        self._touch()
        by_owner = carried and automation_run_id is None
        if opens_turn and not by_owner and self._read_before_turn and self._round_holds_nothing(automation_run_id):
            # A round holds nothing for the owner, however its turn ends (or does not): the activity
            # of a message that is not theirs is seen from the start. Not a run sent to it: its owner
            # chose that chat.
            self.save(last_seen_at=max(self.record.last_seen_at or 0, self.record.last_activity_at))
        # What the person had set aside (finished, a mark), to put back if the message is taken back.
        reopened = (
            self.record.finished, self.record.finished_at, self.record.mark, self.record.mark_note,
            self.record.mark_until,
        )
        if reopen:
            self._reopen_if_finished()
        self.emit_updated()
        first = self._sent_messages == 0
        self._sent_messages += 1
        title_source = ""
        if not self.record.title_custom:
            if self.record.provider == providers_module.CODEX:
                title_source = self._seed_codex_title(text)
            elif first and self.record.title == DEFAULT_TITLE:
                self._set_title(terminal_title_text(text))

        async with self._lock:
            # A close still disposing of the old client must finish first, or
            # two processes would run the same session.
            await self._wait_disposal()
            if self._final:
                return False
            if self.client is None and not await self._connect():
                return False
            # A new effort still pending is applied before this turn.
            if not await self._reconnect_for_effort():
                return False
            client = self.client
            assert client is not None
            # After the connect: a process that just opened has the preamble, and what it was
            # given is what the plan compares with.
            notes_asked = self._turn_notes is not None and self._is_bot_conversation()
            notes = await self._take_turn_notes(carried, automation_run_id, dispatch_id)
            if still_wanted is not None and not still_wanted():
                # The last look before the agent is given the message: it was recorded, so it goes away again.
                if user_item_id is not None:
                    self._emit_events(self.builder.remove_user_message(user_item_id.removeprefix("user-")))
                self._sent_messages -= 1
                finished, finished_at, mark, mark_note, mark_until = reopened
                if (finished, mark) != (self.record.finished, self.record.mark):
                    # Nothing was sent: the chat the person had finished or marked stays as they left it.
                    self.save(
                        finished=finished, finished_at=finished_at, mark=mark, mark_note=mark_note,
                        mark_until=mark_until,
                    )
                    self.emit_updated()
                if notes_asked:
                    await asyncio.shield(self._notes_settled(self._turn_notes_refused))
                raise SendWithdrawnError(SEND_WITHDRAWN_TEXT)
            if run_message_kind is not None and run_facts is not None and automation_run_id is not None:
                # A result is never sent twice: the record goes before the agent is given it, so a backend that
                # stops in between loses it at worst (`BotService._flush_one` reads the record).
                await asyncio.to_thread(
                    self._note_run_message, automation_run_id, dispatch_id, text, run_at, run_facts, run_message_kind
                )
            agent_text = botnotes_module.wrap(notes, sent_text) if notes else sent_text
            if notes and user_item_id is not None:
                # The words stay on the screen; the item says which notes went with them (as it
                # does when the saved conversation is read back).
                self._emit_events(
                    self.builder.set_user_notes(user_item_id, botnotes_module.kinds_of(notes))
                )
            # The message goes now: it opens a turn, or joins the one that runs (which the person's
            # words make theirs; anything else leaves it as it was).
            if self.pending_turns == 0 and not self._autonomous_turn:
                self.turn_by_owner = by_owner
                self.turn_run_id = automation_run_id
            elif by_owner:
                self.turn_by_owner = True
            self.pending_turns += 1
            # A turn goes out again: the usage limit no longer holds the mail.
            self.usage_limited = False
            self.usage_resets_at = None
            self._refresh_state()
            content: str | list[dict[str, Any]] = agent_text
            if images:
                content = [{"type": "text", "text": agent_text}] if agent_text.strip() else []
                content += [
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": image["media_type"],
                            "data": image["data"],
                        },
                    }
                    for image in images
                ]
            self._send_failed = False
            # Until the agent takes the message the notes it carries are only held: any way out
            # that is not an acceptance (an agent error, a cancellation, anything else) gives them back.
            settled = not notes_asked
            run_taken = False
            if dispatch_id is not None:
                self.builder.note_sent_message(dispatch_id)
            try:
                if dispatch_id is None:
                    await client.send(content)
                else:
                    await client.send(content, message_id=dispatch_id)
                run_taken = True
                if on_sent is not None:
                    try:
                        on_sent()
                    except Exception:
                        logger.exception("Falha ao avisar que a sessão %s recebeu a mensagem", self.session_id)
                if not settled:
                    settled = True
                    # Not in a thread: the end of a turn is recorded on the loop, and the mark of
                    # the person's turn must be set before an event can end it. One small write.
                    self._notes_accepted()
                generate_title = getattr(client, "generate_title", None)
                if (
                    title_source and generate_title is not None and self.client is client
                    and not self._final and not self.record.title_custom
                ):
                    self._title_task = asyncio.create_task(
                        self._generate_title(generate_title, title_source, self.record.title)
                    )
            except AgentError as error:
                self._send_failed = True
                # If close() discarded this client meanwhile, the error is expected.
                if self.client is client:
                    await self._fail(error.message_pt)
            except BaseException:
                if dispatch_id is not None:
                    self.builder.forget_sent_message(dispatch_id)
                raise
            finally:
                if not settled:
                    await asyncio.shield(self._notes_settled(self._turn_notes_refused))
            if run_taken and run_message_kind is None and run_facts is not None and automation_run_id is not None:
                # The chat took it: the load tells it from the person's by the id the file keeps for it. Only a
                # message that was taken leaves a row (a withdrawn one, or one the chat refused, leaves none). The
                # write goes to a thread without holding the send: the turn it opened is already running.
                task = asyncio.create_task(asyncio.to_thread(
                    self._note_run_message, automation_run_id, dispatch_id, text, run_at, run_facts
                ))
                self._run_note_tasks.add(task)
                task.add_done_callback(self._run_note_tasks.discard)
            # True means client.send was entered. An error there may have happened
            # after delivery; callers must not blindly retry that uncertain send.
            return True

    def _reopen_if_finished(self) -> bool:
        """Writing to a session (here, or from the phone) means working on it again:
        a finished session reopens and a mark goes; the priority stays. Returns whether
        anything changed (the caller announces it)."""
        changed = False
        if self.record.finished:
            self.save(finished=False, finished_at=None)
            changed = True
        if self.record.mark is not None:
            self.save(mark=None, mark_note=None, mark_until=None)
            changed = True
        return changed

    def _seed_codex_title(self, text: str) -> str:
        if text.strip() in codex_commands.INFO_COMMANDS:
            return ""
        if self.record.title not in (DEFAULT_TITLE, SNIPPET_TITLE) or self.record.first_prompt:
            return ""
        source = terminal_title_text(text, snippet_fallback="").strip()
        if source:
            self._set_title(source, first_prompt=history_module.truncate_text(source))
        elif text.strip() and self.record.title == DEFAULT_TITLE:
            self._set_title(SNIPPET_TITLE)
        return source

    async def _generate_title(
        self, generate: Callable[[str], Awaitable[str | None]], text: str, provisional: str,
    ) -> None:
        try:
            title = await generate(text)
            if (
                title and self.record.title == provisional and title != provisional
                and not self.record.title_custom and not self._final
            ):
                self._set_title(title)
        except (AgentError, TimeoutError):
            logger.debug("O Codex não gerou um título para a sessão %s", self.session_id)
        except Exception:
            logger.exception("Falha ao gerar título para a sessão %s", self.session_id)
        finally:
            self._title_task = None

    async def _cancel_title(self) -> None:
        task = self._title_task
        if task is not None:
            if not task.cancelling():
                task.cancel()
            await asyncio.wait([task])
            if self._title_task is task:
                self._title_task = None

    def _set_title(self, text: str, *, first_prompt: str | None = None) -> None:
        title = " ".join(text.split())[:TITLE_MAX_LENGTH].rstrip()
        if not title:
            return
        changes = {"title": title}
        if first_prompt is not None:
            changes["first_prompt"] = first_prompt
        self.save(**changes)
        self._emit("session.title", {"title": title})

    async def _connect(self, *, enable_remote: bool = True, quiet: bool = False) -> bool:
        """Create and connect a client. Called with the lock held.

        A session marked for Remote Control turns it on in the new process, in the
        background (the message that caused the connect does not wait for the bridge);
        a caller that wants to wait for it passes `enable_remote=False` and does it.

        `resume` comes from memory (connected before) or from the disk check.
        A fresh connect that fails is retried once with `resume=True` when the
        error says the session is in use or the history now shows up.

        `quiet` (the automatic reconnect of a failed session): the state stays `error`
        while connecting and a new failure adds no notice to the chat.
        """
        generation = self._generation
        self._connecting = True
        self._quiet_connect = quiet
        if not quiet:
            self.error = None
            self.error_kind = None
        self._refresh_state()
        client: AgentClient | None = None
        self._last_admission_error = None
        try:
            if self._in_scratch_folder():
                # Its folder may have been cleaned away since the last turn.
                scratch_module.ensure_folder(self.record.work_dir(), self._scratch_root)
            missing = self._missing_folder_text()
            if missing is not None:
                raise AgentError(missing)
            if self.record.provider == providers_module.CODEX:
                await self._validate_codex_cwd()
            resume = (
                self._has_connected or self._connected_before or await self._check_history()
            )
            await self._apply_pending_bot_config()
            self._leave_plan_mode_if_bot()
            options = self._client_options()
            # A process that may not open records nothing as told: the admission is checked first.
            self._check_admission(None)
            # Read in a thread: it reads and writes the database and the bot's folder, and the loop
            # must not wait for either.
            provided = await self._provided_prompt()
            client = self._new_client(resume, provided_prompt=provided)
            try:
                await client.connect()
            except AgentError as error:
                if resume or not (error.session_in_use or await self._check_history()):
                    raise
                logger.info("Sessão %s já existe; reconectando com resume", self.session_id)
                failed, client = client, None
                await self._dispose(failed, None)
                client = self._new_client(resume=True, provided_prompt=provided)
                await client.connect()
        except ProcessAdmissionDenied as error:
            self._connecting = False
            self._quiet_connect = False
            self._last_admission_error = error
            if not quiet:
                self._emit_events(self.builder.add_notice('warning', str(error)))
            if self.record.remote_control:
                self._set_remote('failed', error=str(error))
            self._refresh_state()
            return False
        except asyncio.CancelledError:
            self._connecting = False
            self._quiet_connect = False
            if client is not None:
                # Tracked in `_disposal`: a later send or forget waits for it
                # even if this task is cancelled again.
                with suppress(asyncio.CancelledError):
                    await self._dispose(client, None)
            self._refresh_state()
            raise
        except Exception as error:  # AgentError or anything unexpected
            self._connecting = False
            self._quiet_connect = False
            if generation != self._generation:
                # Closed while connecting: nothing to report.
                if client is not None:
                    await self._dispose(client, None)
                self._refresh_state()
                return False
            if isinstance(error, AgentError):
                message = error.message_pt
            else:
                logger.exception("Falha ao conectar a sessão %s", self.session_id)
                message = f"Falha inesperada ao iniciar o agente: {error}"
            await self._fail(message, client, notice=not quiet, kind="connect")
            return False
        self._connecting = False
        self._quiet_connect = False
        if quiet:
            self.error = None
            self.error_kind = None
        if generation != self._generation:
            # close() ran while connecting: discard the new client.
            await self._dispose(client, None)
            self._refresh_state()
            return False
        self._start_reader(client)
        provider_session_id = getattr(client, "provider_session_id", None)
        if provider_session_id and provider_session_id != self.record.provider_session_id:
            # The id the provider's CLI gave the conversation, kept to resume it.
            self.save(provider_session_id=provider_session_id)
            if self.record.provider == providers_module.CODEX:
                self.emit_updated()
        if self.record.provider != providers_module.CLAUDE:
            # The wire log already has the turns from before a restart: the meter
            # shows a value at once, not only at the end of the next turn.
            self._request_context(client)
        if not await self._reconcile_options(client, options):
            return False
        if self._on_connected is not None:
            try:
                await self._on_connected(client)
            except Exception:
                logger.exception("Falha após conectar a sessão %s", self.session_id)
        if enable_remote and self.record.remote_control and self.client is client:
            self._start_remote(client)
        return True

    def _client_options(self) -> tuple[str | None, str | None, str | None]:
        return self.record.model, self.record.permission_mode, self.record.effort

    async def _reconcile_options(
        self, client: AgentClient, used: tuple[str | None, str | None, str | None]
    ) -> bool:
        """Model, mode or effort changed while connecting: apply them live now.
        Returns False when the client failed meanwhile."""
        model, mode, effort = (
            self.record.model, self.record.permission_mode, self.record.effort
        )
        return await self._apply_live(
            client,
            model=(model, used[0]) if model != used[0] else None,
            mode=(mode, used[1]) if mode != used[1] and mode is not None else None,
            effort=(effort or DEFAULT_MODEL_VALUE, used[2]) if effort != used[2] else None,
        )

    async def _apply_live(
        self,
        client: AgentClient,
        *,
        model: tuple[str | None, str | None] | None,
        mode: tuple[str, str | None] | None,
        effort: tuple[str, str | None] | None = None,
    ) -> bool:
        """Send a model, mode and/or effort change to the client; each is
        `(new, previous)`.

        An error the agent answered (`AgentError.refused`, its process is alive)
        does not end the session: the option goes back to the previous value and a
        notice says why. Any other error means the client is gone and fails the
        session. Effort is the exception to the revert: a refusal (an older CLI that
        does not know the live change) leaves it saved and falls back to reconnecting
        between turns, with no notice. Returns False when the session failed or lost
        this client."""
        if model is not None:
            new, previous = model
            self.builder.expect_local_echo(f"Set model to {new}")
            try:
                await client.set_model(None if new in (None, DEFAULT_MODEL_VALUE) else new)
            except AgentError as error:
                if not await self._control_failed(client, error):
                    return False
                self.builder.cancel_local_echo(f"Set model to {new}")
                self._revert_option(
                    "model", new, previous, f"Não foi possível trocar o modelo: {error.message_pt}"
                )
            else:
                if self.model_switch is not None and self.client is client:
                    self._end_model_switch(self._model_before_switch() if new == previous else None)
        if mode is not None:
            new, previous = mode
            try:
                # Verified with the real SDK: this one sends no echo.
                await client.set_permission_mode(new)
            except AgentError as error:
                if not await self._control_failed(client, error):
                    return False
                text = (
                    MODE_AUTO_UNAVAILABLE
                    if "auto mode unavailable" in error.message_pt.lower()
                    else f"Não foi possível trocar o modo: {error.message_pt}"
                )
                self._revert_option("permission_mode", new, previous, text)
        if effort is not None:
            try:
                await client.set_effort(effort[0])
            except AgentError as error:
                if not await self._control_failed(client, error):
                    return False
                self.effort_pending = True
                self._emit_options()
                self._schedule_effort()
            else:
                if self.effort_pending and self.client is client:
                    # An earlier refused change was waiting for a swap; this one went
                    # through live and replaces it, so nothing is left to swap for.
                    self.effort_pending = False
                    self._emit_options()
        return True

    async def _control_failed(self, client: AgentClient, error: AgentError) -> bool:
        """True when the change was only refused and the session goes on."""
        if self.client is not client:
            return False
        if error.refused:
            return True
        await self._fail(error.message_pt)
        return False

    def _revert_option(self, field: str, attempted: Any, previous: Any, text: str) -> None:
        # Something else (e.g. the CLI's init) may have set it meanwhile: leave that.
        if getattr(self.record, field) == attempted:
            self.save(**{field: previous})
        self._emit_events(self.builder.add_notice("warning", text))
        self._emit_options()

    def _check_admission(self, attach: AttachInfo | None) -> None:
        if attach is None and (self.process_close_failed or self._unclosed_clients):
            raise ProcessAdmissionDenied('O processo anterior não tem encerramento confirmado. Concilie antes de iniciar outro.')

    def _new_client(
        self, resume: bool, attach: AttachInfo | None = None, *, provided_prompt: str | None = None
    ) -> AgentClient:
        """`provided_prompt` is what `_provided_prompt` answered for a new process (it is read
        before, off the loop); a process the agentd kept takes none."""
        self._check_admission(attach)
        model = self.record.model
        if attach is None and self.record.spawn_version != SPAWN_VERSION:
            # A process started now has what Remote Control needs from this version on.
            self.save(spawn_version=SPAWN_VERSION)
        # A process the agentd kept (`attach`) keeps the prompt it started with, and what the bots
        # recorded as given at that start: building one again here would record what it never read.
        system_prompt = (
            scratch_module.SCRATCH_PROMPT
            if self._in_scratch_folder()
            else provided_prompt if attach is None else None
        )
        # Only a new process gets an identity (and a new token): one the agentd kept keeps
        # the environment, and so the token, it was started with.
        env = self._session_env(self.session_id) if attach is None and self._session_env else {}
        disallowed = self._tool_denial(self.session_id) if attach is None and self._tool_denial else []
        background_kind = self._background_kind()
        if background_kind is not None and self.record.provider != providers_module.CLAUDE:
            # The other agents ignore the hook, the tools and the denials that hold a routine.
            raise ProcessAdmissionDenied(
                "Uma rotina de bot só roda no Claude: o processo não foi iniciado."
            )
        pre_tool_use = None
        tools: list[str] | None = None
        if background_kind is not None:
            # A Look around only reads and a tidy-up only answers, whatever the permission mode: the hook
            # of the process asks about every call, and the tools that write are taken away. It is built
            # for a process the agentd kept too (the CLI keeps the id of the callbacks).
            pre_tool_use = self._tidy_pre_tool_use if background_kind == "tidy" else self._look_pre_tool_use
            if attach is None:
                disallowed = [
                    *disallowed, *(t for t in look_policy.LOOK_DISALLOWED_TOOLS if t not in disallowed)
                ]
            if background_kind == "tidy":
                tools = []
        return self._agent_factory(
            AgentOptions(
                cwd=Path(self.record.work_dir()),
                session_id=self.session_id,
                resume=resume,
                can_use_tool=self._can_use_tool,
                provider=self.record.provider,
                provider_session_id=self.record.provider_session_id,
                replay_history=not (self._has_connected or self._history_from_disk),
                model=None if model == DEFAULT_MODEL_VALUE else model,
                effort=self.record.effort,
                permission_mode=self.record.permission_mode,
                entrypoint=SESSION_ENTRYPOINT,
                # New processes go through the agentd only when the manager allows it;
                # attaching always uses it (MAESTRO_AGENTD=0 still reattaches).
                agentd=self._agentd if attach is None else self._agentd_any,
                attach=attach,
                on_stop=(
                    self._on_stop_hook
                    if self.record.provider == providers_module.CLAUDE
                    else None
                ),
                system_prompt_append=system_prompt,
                env=env,
                disallowed_tools=disallowed,
                pre_tool_use=pre_tool_use,
                tools=tools,
                strict_mcp=background_kind == "tidy",
                disable_setting_hooks=background_kind == "tidy",
            )
        )

    def _background_kind(self) -> str | None:
        """`look` or `tidy` when this conversation is a bot's background run, else None. Decided by the
        manager's policy or, when it says nothing or fails, by the mark the conversation was born with
        (`record.background`): a run is never started free of its restrictions because a lookup failed."""
        policy: str | None = None
        if self._session_policy is not None:
            try:
                policy = self._session_policy(self.session_id)
            except Exception:
                logger.exception("Falha ao decidir o tipo de rotina da sessão %s", self.session_id)
        # Closed on the safe side: the mark is never lifted by a policy that answers nothing.
        return policy or self.record.background

    @staticmethod
    async def _look_pre_tool_use(tool: str, tool_input: dict[str, Any]) -> str | None:
        return look_policy.tool_decision(tool, tool_input)

    @staticmethod
    async def _tidy_pre_tool_use(tool: str, tool_input: dict[str, Any]) -> str | None:
        return tidy_texts.TIDY_UP_REFUSAL

    def _is_bot_conversation(self) -> bool:
        """Whether the conversation lives in a bot's folder (memory only: no database)."""
        return self._bot_of is not None and bool(
            self._bot_of(self.session_id, self.record.project_id)
        )

    async def _take_turn_notes(
        self, carried: bool, automation_run_id: str | None = None, message_id: str | None = None
    ) -> str | None:
        """The notes of a bot's conversation for the message about to go (None for any other, or
        when there is nothing to say). `message_id` is the id the agent is given for the message.
        The plan reads files, so it runs in a thread; a failure sends the message without notes rather
        than not sending it."""
        if self._turn_notes is None or not self._is_bot_conversation():
            return None
        try:
            return await asyncio.to_thread(
                self._turn_notes, self.session_id, carried, automation_run_id, message_id
            )
        except Exception:
            logger.exception("Falha ao montar as notas do turno da sessão %s", self.session_id)
            # Whatever an earlier message left pending is not this message's.
            await self._notes_settled(self._turn_notes_refused)
            return None

    def _notes_accepted(self) -> None:
        if self._turn_notes_accepted is None:
            return
        try:
            self._turn_notes_accepted(self.session_id)
        except Exception:
            logger.exception("Falha ao registrar as notas do turno da sessão %s", self.session_id)

    async def _notes_settled(self, call: Callable[[str], None] | None) -> None:
        """Tell the bots whether the agent took the message the notes went with (`client.send`
        returned, or it did not). The write runs in a thread. A failure here only means the notes
        may come again."""
        if call is None:
            return
        try:
            await asyncio.to_thread(call, self.session_id)
        except Exception:
            logger.exception("Falha ao registrar as notas do turno da sessão %s", self.session_id)

    async def _provided_prompt(self) -> str | None:
        """The preamble of a bot's conversation (None for any other, and for a conversation
        without a project, without asking anyone). It reads the database and the bot's folder and
        records what the process is told, so it runs in a thread. A failure leaves the process
        without it rather than not starting."""
        if (
            self._system_prompt is None or self._in_scratch_folder()
            or not self._is_bot_conversation()
        ):
            return None
        try:
            return await asyncio.to_thread(self._system_prompt, self.session_id)
        except Exception:
            logger.exception("Falha ao montar o prompt de sistema da sessão %s", self.session_id)
            return None

    async def _apply_pending_bot_config(self) -> None:
        """What the bot changed while this conversation had a process (kept in the database, so it
        outlives the session in memory and a restart) goes into the record now, before the options
        of the new process are read, and the mark is cleared. One statement, in a thread."""
        if not self._is_bot_conversation():
            return
        try:
            if self._bot_options_settled is not None:
                # A change being written now is decided already: read after it lands, or this
                # process would open with the old values and the mark wait for the next one.
                await self._bot_options_settled(self.record.project_id)
            pending = await asyncio.to_thread(take_config_pending, self._db_path, self.session_id)
        except Exception:
            logger.exception("Falha ao ler a configuração pendente da sessão %s", self.session_id)
            return
        changes = {
            field: value
            for field, value in pending.items()
            if field in BOT_PENDING_FIELDS and getattr(self.record, field) != value
        }
        if changes:
            self.save(**changes)
            self._emit_options()

    def _leave_plan_mode_if_bot(self) -> None:
        """A bot's conversation never opens a process in plan mode (SPEC 4.7): it becomes `default`
        in the record before the options are read, so no `set_*` follows the start."""
        if (
            self.record.permission_mode == "plan"
            and self.record.provider == providers_module.CLAUDE
            and self._is_bot_conversation()
        ):
            self.save(permission_mode="default")

    async def _check_history(self) -> bool:
        if self.record.provider != providers_module.CLAUDE:
            # These conversations can be resumed after the CLI assigns their id.
            return self.record.provider_session_id is not None
        try:
            return await asyncio.to_thread(
                self._history_exists, self.session_id, self.record.history_directory
            )
        except Exception:
            logger.exception("Falha ao consultar o histórico da sessão %s", self.session_id)
            return False

    def _start_reader(self, client: AgentClient, since: float | None = None) -> None:
        """Adopt a connected client: a new stream, so new own uuids and start time
        (`since`, when the stream really began earlier than now)."""
        self.client = client
        self.process_closed = False
        self._has_connected = True
        self.own_uuids = set()
        self.client_since = time.time() if since is None else since
        self.foreign_candidates = set()
        if self.record.detached_at is not None:
            # Whatever shutdown left it is history now: never reused by a later reattach.
            try:
                self.save(detached_at=None)
            except Exception:
                logger.exception("Falha ao limpar o desligamento da sessão %s", self.session_id)
        self._reader = asyncio.create_task(self._read(client))

    async def _read(self, client: AgentClient) -> None:
        try:
            async for message in client.messages():
                if self._starts_turn(message):
                    # The turn the hold waited for (or another one) has begun.
                    self._release_subagent_hold(announce=False)
                    self._stop_requested = False
                    if self.pending_turns == 0:
                        # The CLI opened a turn by itself (a background subagent finished).
                        self._autonomous_turn = True
                    else:
                        # The turn that answers a message sent during an autonomous one.
                        self._clear_followup()
                elif (
                    self._followup_owed
                    and isinstance(message, SystemMessage)
                    and message.subtype == "init"
                ):
                    # The follow-up turn opens with an init ~0.6 s after the autonomous
                    # one ends; the first stream event only comes after the time to
                    # the first byte, which can outlast the grace period. A debt only
                    # exists right after an autonomous result, so this init is that turn's.
                    self._clear_followup()
                had_subagents = self.builder.subagents_running
                self._last_message_at = time.time()
                self._emit_events(self.builder.handle(message))
                self._follow_model_switch(message)
                self._note_live_crons(message)
                if any(self._attention_announced):
                    self.sync_attention()
                if (
                    had_subagents
                    and self._announces_task_end(message)
                    and not self.builder.subagents_running
                    and self.state == "idle"
                ):
                    # The CLI is about to open a turn for this: do not announce yet.
                    self._hold_subagent_end()
                if (
                    isinstance(message, (AssistantMessage, UserMessage))
                    and message.parent_tool_use_id is None
                    and message.uuid
                    and self.client is client
                ):
                    self.own_uuids.add(message.uuid)
                if isinstance(message, AssistantMessage):
                    if message.parent_tool_use_id is None:
                        self._note_tool_use(message)
                    self._note_plan_use(message)
                elif isinstance(message, UserMessage):
                    self._note_plan_result(message)
                    if (
                        message.parent_tool_use_id is None
                        and (message.origin or {}).get("kind") == "human"
                        # Only the phone writes to a Claude session; a Kimi replay
                        # also carries human messages and must not reopen anything.
                        and self.record.provider == providers_module.CLAUDE
                    ):
                        # Typed in the phone: it is the person's, and reopens the session as a send would.
                        self.turn_by_owner = True
                        if self._reopen_if_finished():
                            self.emit_updated()
                if (
                    isinstance(message, RateLimitEvent)
                    and message.rate_limit_info.status == "rejected"
                ):
                    # The builder already showed the notice with the release time.
                    if self.client is client:
                        # Mail waits for someone to write to the conversation (not for a retry).
                        self.usage_limited = True
                        self.usage_resets_at = message.rate_limit_info.resets_at
                        await self._fail(
                            rate_limit_text(message.rate_limit_info.resets_at),
                            notice=False, kind="usage_limit",
                        )
                    return
                if isinstance(message, SystemMessage) and message.subtype == "init":
                    self._apply_init()
                elif isinstance(message, SystemMessage) and message.subtype == "bridge_state":
                    self._on_bridge_state(message.data)
                if isinstance(message, ResultMessage):
                    # Read in the background: the turn does not wait for it.
                    self._request_context(client)
                    self._schedule_plan_refresh()
                    if self._autonomous_turn:
                        # It started with no message pending, so it does not answer
                        # any: those sent since get a turn of their own (or, if none
                        # starts, the grace period settles the count).
                        self._autonomous_turn = False
                    else:
                        self.pending_turns = max(0, self.pending_turns - 1)
                    # A message still queued gets a turn of its own: its clock starts anew.
                    self.turn_started_at = None
                    # Whatever is still pending may have been folded into the turn that
                    # just ended (the CLI sends no result of its own for those), or may
                    # get a turn of its own: the grace period tells them apart.
                    self._expect_followup(client)
                    read_before = (
                        self._read_before_turn if self._read_before_turn is not None
                        else self._is_read()
                    )
                    self._read_before_turn = None
                    self._touch()
                    self._settle_unread(message, read_before)
                    self.emit_updated()
                    # The conversation is on disk after the first turn.
                    await self._apply_pending_rename()
                    if self._on_turn_end is not None:
                        self._on_turn_end(self.record.project_id)
                    # Last: the reconnect it may start cancels this reader.
                    self._schedule_effort()
                self._refresh_state()
                self.sync_subagents()
                if isinstance(message, ResultMessage):
                    # After every event of the turn: this only writes the database.
                    await self._record_app_mtime()
        except asyncio.CancelledError:
            raise
        except AgentError as error:
            if self.client is client:
                await self._fail(error.message_pt)
            return
        except Exception as error:
            logger.exception("Falha ao ler mensagens da sessão %s", self.session_id)
            if self.client is client:
                await self._fail(f"Falha inesperada ao ler a resposta do agente: {error}")
            return
        # The stream ended without close() from us: the process went away.
        if self.client is client:
            await self._fail("O agente encerrou a conexão.")

    def _settle_unread(self, message: ResultMessage, read_before: bool) -> None:
        """A bot's turn leaves the conversation unread only when the bot's switches say so (a
        quiet reply, a paused or muted bot, a switch that is off): otherwise the activity of the
        turn is marked as seen, when the conversation was seen before the turn began."""
        if self._turn_unread is None or not read_before or not self._is_bot_conversation():
            return
        try:
            wanted = self._turn_unread(
                self.session_id, bool(message.is_error), self.builder.last_turn_quiet
            )
        except Exception:
            logger.exception("Falha ao decidir se o turno da sessão %s fica não lido", self.session_id)
            return
        if wanted is False:
            self.save(last_seen_at=max(self.record.last_seen_at or 0, self.record.last_activity_at))

    def _round_holds_nothing(self, run_id: str | None) -> bool:
        if self._round_of is None or not self._is_bot_conversation():
            return False
        try:
            return self._round_of(self.session_id, run_id)
        except Exception:
            logger.exception("Falha ao conferir se a sessão %s é um run de automação", self.session_id)
            return False

    def _expect_followup(self, client: AgentClient) -> None:
        """A turn ended while messages sent during it still wait for an answer."""
        self._clear_followup()
        if self.pending_turns == 0:
            return
        self._followup_owed = self.pending_turns
        self._followup_task = asyncio.create_task(self._followup_expired(client))

    def _clear_followup(self) -> None:
        task, self._followup_task = self._followup_task, None
        self._followup_owed = 0
        if task is not None and task is not asyncio.current_task():
            task.cancel()

    async def _followup_expired(self, client: AgentClient) -> None:
        await asyncio.sleep(AUTONOMOUS_FOLLOWUP_GRACE)
        if self.client is not client or self._followup_task is not asyncio.current_task():
            return
        # No turn came: the CLI answered those messages inside the autonomous turn.
        self.pending_turns = max(0, self.pending_turns - self._followup_owed)
        self._followup_task = None
        self._followup_owed = 0
        self._refresh_state()
        self.emit_updated()
        # No `_schedule_effort()` here: a reconnect could still lose an answer the CLI
        # is preparing. A pending effort is applied by the next send.

    def _request_context(self, client: AgentClient) -> None:
        """Read the context usage in the background; the turn does not wait for it.

        One read at a time, for at most `CONTEXT_READ_LIMIT`: a turn that ends while
        one is running makes it read again when it finishes. A call that does not
        answer in time is abandoned (its late result is discarded) but not cancelled,
        which would leave its control request orphaned in the SDK: it ends on its own
        or when the client goes away (`_cancel_context_read`)."""
        if self._context_task is not None and not self._context_task.done():
            self._context_again = True
            return
        self._context_task = asyncio.create_task(self._read_context_usage(client))

    async def _read_context_usage(self, client: AgentClient) -> None:
        """Read until no turn ended meanwhile; a failure keeps the last value."""
        while self.client is client:
            self._context_again = False
            call = asyncio.ensure_future(client.get_context_usage("summary"))
            self._context_calls.add(call)
            call.add_done_callback(self._context_call_done)
            await asyncio.wait([call], timeout=CONTEXT_READ_LIMIT)
            usage = None
            if not call.done():
                logger.warning(
                    "Leitura do uso de contexto da sessão %s passou do limite", self.session_id
                )
            elif call.cancelled():
                return
            elif call.exception() is not None:
                logger.warning(
                    "Falha ao ler o uso de contexto da sessão %s",
                    self.session_id,
                    exc_info=call.exception(),
                )
            else:
                usage = call.result()
            context = context_from_sdk(usage)
            if self.client is not client:
                return
            self._keep_breakdown(usage)
            if context is not None and context != self.context:
                self.context = context
                self.emit_updated()
            if not self._context_again:
                return

    def _keep_breakdown(self, usage: Any) -> dict[str, Any] | None:
        """Remember the breakdown of a read that came from the current client."""
        breakdown = context_breakdown(usage)
        if breakdown is not None:
            self.last_breakdown = breakdown
            self.last_breakdown_at = time.time()
        return breakdown

    async def read_context_details(self) -> dict[str, Any]:
        """The `full` context usage, read on demand (the route behind the context panel).

        Simultaneous requests share one read. Like the per-turn read, a call that
        does not answer within `CONTEXT_READ_LIMIT` is abandoned, not cancelled (it stays
        in `_context_calls` until it ends or the client goes away), and the request is
        answered with `timeout`. Never raises: a failure is an `available: False` answer."""
        client = self.client
        if client is None:
            if self.last_breakdown is None or self.last_breakdown_at is None:
                return {"available": False, "reason": "no_process", "context": self.context}
            return _stored_details(self.last_breakdown, self.last_breakdown_at, self.context)
        task = self._details_task
        if task is None or task.done():
            task = asyncio.create_task(self._read_context_details(client))
            self._details_task = task
        # `wait` does not cancel the read when this caller goes away.
        await asyncio.wait([task])
        if task.cancelled():
            # The session closed (or its client went away) during the read.
            return self._details_gone()
        if task.exception() is not None:
            return self._details_failure("failed")
        return task.result()

    def _details_failure(self, reason: str) -> dict[str, Any]:
        return {"available": False, "reason": reason, "context": self.context}

    def _details_gone(self) -> dict[str, Any]:
        """The client that was reading went away (closed, replaced): the last breakdown
        kept still answers, as it does for a session with no client; without one, `failed`."""
        if self.last_breakdown is None or self.last_breakdown_at is None:
            return self._details_failure("failed")
        return _stored_details(self.last_breakdown, self.last_breakdown_at, self.context)

    async def _read_context_details(self, client: AgentClient) -> dict[str, Any]:
        call = asyncio.ensure_future(client.get_context_usage("full"))
        self._context_calls.add(call)
        call.add_done_callback(self._context_call_done)
        try:
            await asyncio.wait([call], timeout=CONTEXT_READ_LIMIT)
        finally:
            if self._details_task is asyncio.current_task():
                self._details_task = None
        if not call.done():
            logger.warning(
                "Leitura completa do contexto da sessão %s passou do limite", self.session_id
            )
            return self._details_failure("timeout")
        if call.cancelled():
            return self._details_gone()
        error = call.exception()
        if error is not None:
            if _UNSUPPORTED_CONTEXT.search(str(error)):
                return self._details_failure("unsupported")
            logger.warning(
                "Falha ao ler o contexto completo da sessão %s",
                self.session_id,
                exc_info=error,
            )
            return self._details_failure("failed")
        if self.client is not client:
            # The client went away meanwhile: its answer is not for the current one.
            return self._details_gone()
        usage = call.result()
        context, breakdown = context_from_sdk(usage), self._keep_breakdown(usage)
        if context is None or breakdown is None:
            return self._details_failure("failed")
        if context != self.context:
            self.context = context
            self.emit_updated()
        return {
            "available": True,
            "live": True,
            "measured_at": self.last_breakdown_at,
            "context": context,
            "breakdown": breakdown,
        }

    def _context_call_done(self, call: asyncio.Future[Any]) -> None:
        self._context_calls.discard(call)
        if not call.cancelled():
            call.exception()  # an abandoned call that fails: nobody else reads it

    def _cancel_context_read(self) -> None:
        """The client is going away: nothing pending or abandoned is left running."""
        task, self._context_task = self._context_task, None
        self._context_again = False
        if task is not None and not task.done():
            task.cancel()
        details, self._details_task = self._details_task, None
        if details is not None and not details.done():
            details.cancel()
        for call in list(self._context_calls):
            call.cancel()
        self._context_calls.clear()

    def _announces_task_end(self, message: Any) -> bool:
        """The message tells that the last background task ended, and the CLI then
        opens a turn to tell the model: a `task_notification`, or the empty
        `background_tasks_changed` a background Bash sends before its notification
        (unless the app itself stopped the tasks)."""
        if isinstance(message, TaskNotificationMessage):
            return True
        if (
            isinstance(message, SystemMessage)
            and message.subtype == "background_tasks_changed"
            and message.data.get("tasks") == []
        ):
            stopped, self._stop_requested = self._stop_requested, False
            return not stopped
        return False

    @staticmethod
    def _starts_turn(message: Any) -> bool:
        # Not the init: it also arrives right after connecting, outside any turn.
        return (
            isinstance(message, StreamEvent)
            and message.parent_tool_use_id is None
            and message.event.get("type") == "message_start"
        )

    # Remote Control --------------------------------------------------------

    def remote_retry_delay(self, attempt: int) -> float:
        """Seconds before automatic attempt number `attempt` (from 0); the last repeats."""
        delays = self.remote_retry_delays
        return delays[min(attempt, len(delays) - 1)]

    def _set_remote(
        self, state: RemoteState, *, url: str | None = None, error: str | None = None
    ) -> None:
        """Change what is known of Remote Control and tell the clients if it differs."""
        if (self.remote_state, self.remote_url, self.remote_error) == (state, url, error):
            return
        self.remote_state, self.remote_url, self.remote_error = state, url, error
        self._emit_options()

    def _remote_down(self) -> None:
        """No client holds Remote Control now (closed, failed, replaced): the saved mark
        stays, the state goes back to off and no attempt is pending."""
        self._cancel_remote_retry()
        self._remote_attempts = 0
        self._set_remote("off")

    def _in_scratch_folder(self) -> bool:
        """True for a conversation without a project (its folder is inside the scratch root)."""
        return (
            self._scratch_root is not None
            and scratch_module.is_scratch_cwd(self.record.work_dir(), self._scratch_root)
        )

    def _missing_folder_text(self) -> str | None:
        work_dir = self.record.work_dir()
        if Path(work_dir).is_dir():
            return None
        return f"A pasta do projeto não existe mais: {work_dir}"

    async def _validate_codex_cwd(self) -> None:
        """Recheck the registered root and worktree before opening the CLI."""
        with closing(db.connect(self._db_path)) as conn:
            row = conn.execute(
                "SELECT path FROM projects WHERE id = ?", (self.record.project_id,)
            ).fetchone()
        folder = Path(self.record.work_dir())
        root = Path(row["path"]) if row is not None else None
        if root is not None and root == root.resolve() and folder == folder.resolve():
            if folder.is_relative_to(root) or await project_worktree(folder, [root]):
                return
        raise AgentError("A pasta da sessão do Codex precisa pertencer ao projeto.")

    def _remote_lost(self, reason: str) -> None:
        """The session failed and lost its process (usage limit, login, the CLI died, a
        failed connect). A marked session shows `failed` with the reason and the backend
        tries to bring it back by itself, with the growing intervals of the retries;
        without the mark it is just `off`."""
        if not self.record.remote_control or self._final or self.record.finished:
            self._remote_down()
            return
        self._cancel_remote_retry()
        # A folder that is gone does not come back by waiting: say so and stop trying.
        missing = self._missing_folder_text()
        self._set_remote("failed", error=missing or reason)
        if missing is None:
            self._schedule_remote_reconnect()

    def _schedule_remote_reconnect(self) -> None:
        """No process holds a marked session: connect again (resuming the conversation)
        and turn Remote Control on after the next interval."""
        task = self._remote_retry_task
        if (
            not self.record.remote_control
            or self.record.finished
            or self.client is not None
            or self._final
            or (task is not None and not task.done() and task is not asyncio.current_task())
        ):
            return
        delay = self.remote_retry_delay(self._remote_attempts)
        self._remote_attempts += 1
        self._remote_retry_task = asyncio.create_task(self._remote_reconnect(delay))

    async def _remote_reconnect(self, delay: float) -> None:
        await asyncio.sleep(delay)
        # Checks the mark, the state of the session and whether another program took the
        # conversation meanwhile; a failure is in the state and schedules the next try.
        await self.reconnect_remote(automatic=True)

    def _cancel_remote_retry(self, *, unless_calling: bool = False) -> None:
        """Cancel the pending attempt (or the one in the middle of its call: closing,
        detaching and turning it off need that; a good report from the bridge does not,
        with `unless_calling`). The task that is running this keeps its own reference,
        so what comes after it can still cancel it."""
        task = self._remote_retry_task
        if task is None or task is asyncio.current_task():
            return
        if unless_calling and self._remote_calling:
            return
        self._remote_retry_task = None
        if not task.done():
            task.cancel()

    def _schedule_remote_retry(self) -> None:
        """After a failure, try again on its own while the mark is on and the client lives."""
        task = self._remote_retry_task
        if (
            not self.record.remote_control
            or self.client is None
            or self.remote_state != "failed"
            or self._final
        ):
            return
        if task is not None and not task.done() and task is not asyncio.current_task():
            # Another task is waiting to try, or is in the middle of its call: in the
            # second case its end looks at this flag, so the failure it did not see
            # coming is not left without a new attempt.
            self._remote_retry_wanted = True
            return
        delay = self.remote_retry_delay(self._remote_attempts)
        self._remote_attempts += 1
        self._remote_retry_task = asyncio.create_task(self._remote_retry(delay))

    async def _remote_retry(self, delay: float) -> None:
        await asyncio.sleep(delay)
        async with self._lock:
            client = self.client
            if (
                client is None
                or self._final
                or not self.record.remote_control
                or self.remote_state != "failed"
            ):
                return
            await self._enable_remote(client)

    def _start_remote(self, client: AgentClient, *, attached: bool = False) -> None:
        """Turn Remote Control on in the background, once the lock is free: a process
        that was just connected or reattached. The task is the retry task, so closing,
        detaching and turning it off reach it."""
        self._cancel_remote_retry()
        self._remote_retry_task = asyncio.create_task(self._remote_start(client, attached))

    async def _remote_start(self, client: AgentClient, attached: bool) -> None:
        async with self._lock:
            if self._final or self.client is not client:
                return
            await self._enable_remote(client, attached=attached)

    def _on_bridge_state(self, data: dict[str, Any]) -> None:
        """The CLI reports the state of the Remote Control bridge."""
        if not self.record.remote_control:
            return  # a late report after the user turned it off
        state = data.get("state")
        detail = data.get("detail")
        detail = detail.strip() if isinstance(detail, str) and detail.strip() else None
        if state == "connected":
            self._remote_attempts = 0
            self._cancel_remote_retry(unless_calling=True)
            self._set_remote("on", url=self.remote_url)
        elif state == "ready":
            self._set_remote("connecting", url=self.remote_url)
        elif state == "failed":
            self._set_remote(
                "failed", url=self.remote_url, error=detail or REMOTE_BRIDGE_FAILED_TEXT
            )
            self._schedule_remote_retry()
        elif state == "policy_disabled":
            # The organization forbids it: trying again changes nothing. It waits for the
            # user (turn it off and on) and drops an attempt that was already waiting.
            self._cancel_remote_retry(unless_calling=True)
            self._remote_retry_wanted = False
            self._set_remote("failed", url=self.remote_url, error=detail or REMOTE_POLICY_TEXT)

    def _remote_failed(self, text: str) -> None:
        """Turning it on failed but the session goes on: the mark stays, the chip says why
        (one warning in the chat per run of failures) and a new attempt is scheduled."""
        first = self._remote_attempts == 0
        self._set_remote("failed", error=text)
        if first:
            self._emit_events(self.builder.add_notice("warning", REMOTE_FAILED_PREFIX + text))
        self._schedule_remote_retry()

    async def set_remote_control(self, enabled: bool) -> bool:
        """Turn Remote Control on or off for this session; the choice is saved and comes
        back after restarts. Returns True when something was done: the saved choice
        changed, or it was on already but not working (`failed`, or no process holds it)
        and an attempt was made at once.

        Turning it on connects the client first when there is none (resuming the
        conversation). A finished session cannot turn it on. Turning it off takes
        effect at once (mark, bridge and state); the request to the client follows
        under the lock, after an `enable` still in flight."""
        if enabled and self.record.provider != providers_module.CLAUDE:
            raise RemoteControlUnavailable(REMOTE_KIMI_TEXT)
        if enabled == self.record.remote_control and not (
            enabled
            and self.remote_state in ("failed", "off")
            and not self.record.finished
            and not self._final
        ):
            return False
        # Asking for what is already saved while it is not working: try now instead of
        # waiting for the next automatic attempt.
        if enabled:
            if self.record.finished:
                raise RemoteControlUnavailable(REMOTE_UNAVAILABLE_TEXT)
            if self._final:
                raise SessionClosedError("O servidor está encerrando.")
            self._cancel_remote_retry()
            self._remote_attempts = 0
            self.save(remote_control=True)
            self._set_remote("connecting")
            async with self._lock:
                await self._wait_disposal()
                if self._final or not self.record.remote_control:
                    return True
                if self.client is None and not await self._connect(enable_remote=False):
                    if self._last_admission_error is not None:
                        raise self._last_admission_error
                    if self.record.remote_control and self.error is not None:
                        self._set_remote("failed", error=self.error)
                    return True
                if self.client is not None and self.record.spawn_version < SPAWN_VERSION:
                    # A process kept from an older version does not echo the phone's
                    # messages: replace it (now, or once the turn running ends) and
                    # turn Remote Control on in the new one.
                    self.respawn_pending = True
                    swapped = await self._reconnect_for_effort(enable_remote=False)
                    if self.respawn_pending:
                        return True  # a turn is running: the swap (and the request) follow it
                    if not swapped:
                        if self.record.remote_control and self.error is not None:
                            self._set_remote("failed", error=self.error)
                        return True
                client = self.client
                if client is not None:
                    await self._enable_remote(client)
            return True
        self._cancel_remote_retry()
        self._remote_attempts = 0
        self.save(remote_control=False, remote_control_bridge=None)
        self._set_remote("off")
        async with self._lock:
            client = self.client
            if client is None or self.record.remote_control:
                return True
            try:
                await client.set_remote_control(False)
            except AgentError as error:
                if await self._control_failed(client, error):
                    self._emit_events(
                        self.builder.add_notice("warning", REMOTE_OFF_FAILED_PREFIX + error.message_pt)
                    )
        return True

    def _automatic_remote_allowed(self) -> bool:
        if self._remote_reconnect_allowed is None:
            return True
        try:
            return self._remote_reconnect_allowed(self.record)
        except Exception:
            logger.exception('Falha ao conferir a admissão da reconexão da sessão %s', self.session_id)
            return False

    async def reconnect_remote(self, *, automatic: bool = False) -> bool:
        """Startup: the session is marked, nothing holds its conversation and it is not
        finished. Start a process (resuming the conversation) and turn Remote Control on,
        so the session shows in the phone without the user opening the app. Returns
        whether it connected; a failure is in the session's state, never raised.

        `automatic`: the attempt after a failure, which makes no noise when it fails
        again (see `_connect`). Neither runs when the agentd may still hold the process
        or when a terminal `claude` is running in the conversation (`elsewhere`)."""
        if not self.record.remote_control or self.record.finished or self._final:
            return False
        if not self._automatic_remote_allowed():
            return False
        async with self._lock:
            await self._wait_disposal()
            if (
                self.client is not None
                or self._final
                or not self.record.remote_control
                or self.record.finished
            ):
                return False
            if self.session_id in self._agentd_held:
                logger.warning(
                    "Remote Control da sessão %s não religado: o agentd ainda segura o processo",
                    self.session_id,
                )
                return False
            if await self._written_elsewhere():
                # Another process (terminal, editor) continued the conversation after the
                # app left it: starting a second one would write to the same file.
                self._set_remote("elsewhere")
                return False
            if self._cli_running is not None and self._cli_running(self.session_id):
                # The watcher sees a turn open in the file. It may be a terminal, but also
                # the app's own process that died mid-turn: only a reply of another
                # process in the file (above) is proof. Wait and look again.
                self._set_remote("failed", error=REMOTE_CLI_BUSY_TEXT)
                self._schedule_remote_reconnect()
                return False
            # Before the connect: once it ran, the saved conversation is not read (the
            # live stream is taken as the whole of it) and the chat would open empty.
            await self.ensure_history()
            if not self._automatic_remote_allowed():
                return False
            if not await self._connect(enable_remote=False, quiet=automatic):
                if self.record.remote_control and self.error is not None:
                    self._set_remote("failed", error=self.error)
                return False
            self._agentd_held.discard(self.session_id)
            client = self.client
            if client is not None:
                await self._enable_remote(client)
            return client is not None and self.client is client

    async def _written_elsewhere(self) -> bool:
        """Another program continued the conversation after the app left it: the file
        holds an assistant reply of the main chain written after `app_modified_at` (the
        mtime saved at the app's last turn, close or failure; `release_for_external`
        leaves it untouched). The CLI also appends metadata entries after the last turn
        (`bridge-session`, `cost-state`, `last-prompt`, `ai-title`...), so the file's mtime
        says nothing; only replies count. Unknown dates or an unreadable file count as
        not written."""
        own = self.record.app_modified_at
        if own is None or self._session_file is None:
            return False
        try:
            path = await asyncio.to_thread(
                self._session_file, self.session_id, self.record.history_directory
            )
            if path is None:
                return False
            lines, _ = await asyncio.to_thread(read_new_lines, path, None)
        except Exception:
            logger.exception("Falha ao ler o arquivo da sessão %s", self.session_id)
            return False
        return bool(foreign_reply_uuids(lines, set(), own + APP_WRITE_TOLERANCE))

    async def _enable_remote(self, client: AgentClient, *, attached: bool = False) -> None:
        """Ask `client` to turn Remote Control on (the mark is on). Called with the lock
        held: by `set_remote_control`, by the automatic retries and, on new processes, by
        the connect.

        The saved bridge id goes as `reattach_session_id` so the Claude app keeps the
        same entry; if the CLI refuses it, the request is made once more without it. Any
        other refusal leaves the session as it is, with the failed state and a notice;
        an error that kills the client fails the session.

        `attached`: the process is one the agentd kept, so its bridge may be up already.
        The CLI then answers at once with the bridge's data and sends no `bridge_state`
        again: when the answer names the bridge saved before the request, it is `on`."""
        if self.client is not client or not self.record.remote_control:
            return
        self._cancel_remote_retry()
        self._remote_retry_wanted = False
        if self.remote_state != "on":
            self._set_remote("connecting", url=self.remote_url)
        name = remote_name(self.record)
        bridge = saved_bridge = self.record.remote_control_bridge
        self._remote_calling = True
        try:
            try:
                response = await client.set_remote_control(
                    True, name=name, reattach_session_id=bridge
                )
            except AgentError as error:
                if bridge is None or not error.refused or self.client is not client:
                    raise
                logger.info("Ponte %s recusada na sessão %s; ligando sem ela", bridge, self.session_id)
                # The bridge is dead: forget it now, so a failure of the call below does
                # not leave it to be offered again at every attempt.
                self.save(remote_control_bridge=None)
                bridge = None
                response = await client.set_remote_control(True, name=name)
        except AgentError as error:
            if not await self._control_failed(client, error):
                return
            if self.record.remote_control:
                self._remote_failed(error.message_pt)
            return
        except Exception:
            # Not something the agent answered: the session goes on, the chip says so.
            logger.exception("Falha ao ligar o Remote Control da sessão %s", self.session_id)
            if self.client is client and self.record.remote_control:
                self._remote_failed(REMOTE_UNEXPECTED_TEXT)
            return
        finally:
            self._remote_calling = False
        if self.client is not client or not self.record.remote_control:
            return  # closed or turned off meanwhile; the off request follows
        answer = response if isinstance(response, dict) else {}
        bridge_id = answer.get("bridge_session_id")
        if isinstance(bridge_id, str) and bridge_id and bridge_id != bridge:
            self.save(remote_control_bridge=bridge_id)
        url = answer.get("session_url")
        url = url if isinstance(url, str) and url else self.remote_url
        if self.remote_state in ("on", "failed"):
            # The bridge reported while the request was in flight: keep what it said.
            self._set_remote(self.remote_state, url=url, error=self.remote_error)
            if self.remote_state == "failed" and self._remote_retry_wanted:
                self._remote_retry_wanted = False
                self._schedule_remote_retry()
        elif attached and saved_bridge is not None and bridge_id == saved_bridge:
            self._remote_attempts = 0
            self._set_remote("on", url=url)
        else:
            self._set_remote("connecting", url=url)

    # Options ---------------------------------------------------------------

    def options(self) -> dict[str, Any]:
        return {
            "model": self.record.model,
            "effort": self.record.effort,
            "permission_mode": self.record.permission_mode,
            "effort_pending": self.effort_pending,
            "model_resolved": self.model_resolved,
            "model_switch": self.model_switch,
            "remote_control": self.record.remote_control,
            "remote_control_state": self.remote_state,
            "remote_control_url": self.remote_url,
            "remote_control_error": self.remote_error,
        }

    def _emit_options(self) -> None:
        self._emit("session.options", self.options())

    def _apply_init(self) -> None:
        """The CLI reports model and mode on each init (the mode changes by itself
        from `plan` to `default` when a plan is approved)."""
        init = self.builder.init
        if init is None:
            return
        changes = {}
        emit = False
        if init.model and self.model_switch is not None:
            # The CLI may name either model of a swap: neither says it is over. A third one does.
            named = (*self.model_switch.values(), *self._switch_passed)
            if not any(same_model(init.model, model) for model in named):
                self._end_model_switch(init.model, announce=False)
                emit = True
        elif init.model and init.model != self.model_resolved:
            # The resolved id; `model` keeps the alias the user chose.
            self.model_resolved = init.model
            emit = True
        if init.permission_mode and init.permission_mode != self.record.permission_mode:
            changes["permission_mode"] = init.permission_mode
        if changes:
            self.save(**changes)
        if changes or emit:
            self._emit_options()

    # Model swaps by the CLI ------------------------------------------------

    def _start_model_switch(
        self, original: str, fallback: str, passed: Collection[str] = ()
    ) -> None:
        if self.record.provider != providers_module.CLAUDE:
            return
        self._model_changes += 1
        if self.model_switch is None:
            self._resolved_before = self.model_resolved
            self._switch_passed = set(passed)
        else:
            # A further swap: the way back is the same.
            self._switch_passed |= {original, self.model_switch["fallback_model"], *passed}
            original = self.model_switch["original_model"]
        self.model_switch = {"original_model": original, "fallback_model": fallback}
        self.model_resolved = fallback
        self._switch_turn_over = False
        self._emit_options()

    def _ask_model_in_use(self, client: AgentClient) -> None:
        """Ask a reattached process which model it is on, in the background."""
        if self.record.provider != providers_module.CLAUDE \
                or not isinstance(client, ReportsAppliedModel):
            return
        self._model_query = asyncio.create_task(
            self._read_model_in_use(client, self._model_changes)
        )

    async def _read_model_in_use(self, client: ReportsAppliedModel, changes: int) -> None:
        """The answer is the truth about the model; without one in time, nothing changes."""
        call = asyncio.ensure_future(client.get_applied_model())
        self._context_calls.add(call)
        call.add_done_callback(self._context_call_done)
        await asyncio.wait([call], timeout=APPLIED_MODEL_LIMIT)
        if not call.done() or call.cancelled():
            return  # abandoned, not cancelled: see `_request_context`
        if call.exception() is not None:
            logger.warning(
                "Falha ao ler o modelo em uso da sessão %s", self.session_id,
                exc_info=call.exception(),
            )
            return
        in_use = call.result()
        if not in_use or self.client is not client or changes != self._model_changes:
            return
        switch = self._saved_switch_standing(in_use)
        if switch is not None:
            self._start_model_switch(*switch)
            # Between turns, the next answer of the original model is a later turn.
            self._switch_turn_over = not (self.pending_turns or self._autonomous_turn)
        elif in_use != self.model_resolved:
            self.model_resolved = in_use
            self._emit_options()

    def _saved_switch_standing(self, in_use: str) -> tuple[str, str, list[str]] | None:
        """(original, model in use, models between) when the process is still on the model the
        last swap of the saved conversation fell to and the person did not choose it."""
        chain = self._saved_model_chain
        if len(chain) < 2 or not same_model(in_use, chain[-1]):
            return None
        # The way back is where the chain began, unless the person chose one of its steps.
        start = 0
        for step in range(1, len(chain) - 1):
            if model_is_choice(self.record.model, chain[step], chain[step - 1]):
                start = step
        original = chain[start]
        if same_model(original, in_use) or model_is_choice(self.record.model, in_use, original):
            return None
        return original, in_use, chain[start + 1:-1]

    def _end_model_switch(self, resolved: str | None, *, announce: bool = True) -> None:
        """The swap is over; `resolved` is the model in use now (None: the next init says)."""
        self.model_switch = None
        self.model_resolved = resolved
        if announce:
            self._emit_options()

    def _model_before_switch(self) -> str:
        assert self.model_switch is not None
        original = self.model_switch["original_model"]
        before = self._resolved_before
        return before if before is not None and same_model(before, original) else original

    def _drop_model_switch(self) -> None:
        """The process that swapped is gone: the next one starts on the person's choice."""
        if self.model_switch is not None:
            self._end_model_switch(self._model_before_switch())

    def _follow_model_switch(self, message: Any) -> None:
        switch = self.builder.take_model_switch()
        if switch is not None:
            self._start_model_switch(*switch)
        if self.model_switch is None:
            return
        if isinstance(message, ResultMessage):
            self._switch_turn_over = True
        elif (
            self._switch_turn_over
            and isinstance(message, AssistantMessage)
            and message.parent_tool_use_id is None
            and not message.error
            and same_model(message.model, self.model_switch["original_model"])
        ):
            # A later turn answered by the original model: the CLI went back by itself.
            self._end_model_switch(self._model_before_switch())

    async def set_options(
        self,
        *,
        model: str | None = None,
        effort: str | None = None,
        permission_mode: str | None = None,
    ) -> bool:
        """Save new options and apply them to the client, if any. Returns True when
        something changed. Model, mode and effort change live; only when the CLI
        refuses the effort change does it wait for a reconnect between turns. A bot's conversation
        never takes plan mode (`InvalidDecisionError`)."""
        if permission_mode == "plan" and self._is_bot_conversation():
            raise InvalidDecisionError(BOT_PLAN_REFUSED)
        changes: dict[str, Any] = {}
        # After a swap by the CLI, choosing the saved model again is the way back.
        if model is not None and (model != self.record.model or self.model_switch is not None):
            changes["model"] = model
        if effort is not None:
            next_effort = None if effort == DEFAULT_MODEL_VALUE else effort
            if next_effort != self.record.effort:
                changes["effort"] = next_effort
        if permission_mode is not None and permission_mode != self.record.permission_mode:
            changes["permission_mode"] = permission_mode
        if not changes:
            return False
        previous = {
            "model": self.record.model,
            "effort": self.record.effort,
            "permission_mode": self.record.permission_mode,
        }
        if "model" in changes:
            self._model_changes += 1
        self.save(**changes)
        client = self.client
        self._emit_options()
        if self._is_bot_conversation():
            # What the person chose here wins over a change the bot made meanwhile, field by field.
            try:
                await asyncio.to_thread(
                    drop_config_pending, self._db_path, self.session_id, set(changes)
                )
            except Exception:
                logger.exception("Falha ao limpar a configuração pendente da sessão %s", self.session_id)
        if client is not None:
            applied = await self._apply_live(
                client,
                model=(changes["model"], previous["model"]) if "model" in changes else None,
                mode=(
                    (changes["permission_mode"], previous["permission_mode"])
                    if "permission_mode" in changes
                    else None
                ),
                effort=(effort, previous["effort"]) if "effort" in changes else None,
            )
            if not applied:
                return True
        self._schedule_effort()
        return True

    def _schedule_effort(self) -> None:
        """Reconnect with the new effort (or replace an old process, see `respawn_pending`)
        once the session is between turns."""
        if (
            not (self.effort_pending or self.respawn_pending)
            or self.client is None
            or self.pending_turns
            or self._autonomous_turn
            or self.prompts
            or self.subagents_running
            or (self._effort_task is not None and not self._effort_task.done())
        ):
            return
        self._effort_task = asyncio.create_task(self._effort_reconnect())

    async def _effort_reconnect(self) -> None:
        async with self._lock:
            await self._reconnect_for_effort()

    async def _reconnect_for_effort(self, *, enable_remote: bool = True) -> bool:
        """With the lock held: replace the client by one resumed with the new
        effort (or, for `respawn_pending`, by one of this version). Returns False when the
        session ended up without a client."""
        if not (self.effort_pending or self.respawn_pending):
            return True
        if self.client is None:
            self.effort_pending = False
            self.respawn_pending = False
            self._emit_options()
            return True
        if self.pending_turns or self._autonomous_turn or self.prompts or self.subagents_running:
            return True  # a turn or subagent is running: tried again when it ends
        client, reader = self.client, self._reader
        self._generation += 1
        generation = self._generation
        self.client = None
        self._reader = None
        self.builder.clear_local_echo()
        self._drop_model_switch()
        self._remote_down()
        self._release_subagent_hold(announce=False)
        self._emit_events(self.builder.stop_running_subagents())
        self.sync_subagents()
        self._forget_crons()
        await self._dispose(client, reader)
        if self._final or generation != self._generation:
            # close() ran meanwhile: no new client.
            self.effort_pending = False
            self.respawn_pending = False
            return False
        connected = await self._connect(enable_remote=enable_remote)
        self.effort_pending = False
        self.respawn_pending = False
        self._emit_options()
        self._refresh_state()
        return connected

    def _note_tool_use(self, message: AssistantMessage) -> None:
        """Keep the last tool of the main conversation and publish it when it changes."""
        uses = [block for block in message.content if isinstance(block, ToolUseBlock)]
        if not uses:
            return
        action = last_action_text(uses[-1].name, uses[-1].input or {})
        if action != self.last_action:
            self.last_action = action
            self.emit_updated()

    # Plan of the conversation ------------------------------------------

    def _on_linked_plan(self, file_path: str) -> bool:
        """`file_path` is the plan this session is linked to."""
        linked = self.record.plan_path
        if not linked or not Path(file_path).is_absolute():
            return False  # a relative path would resolve against the server's directory
        try:
            return str(Path(file_path).expanduser().resolve()) == linked
        except (OSError, RuntimeError, ValueError):
            return False

    def _note_plan_use(self, message: AssistantMessage) -> None:
        """Link the conversation to a plan it reads or edits (subagents included)."""
        if self._link_plan is None:
            return
        for block in message.content:
            if not isinstance(block, ToolUseBlock) or block.name not in PLAN_TOOLS:
                continue
            file_path = (block.input or {}).get("file_path")
            if not isinstance(file_path, str) or not file_path:
                continue
            if not looks_like_plan_path(file_path):
                continue  # cheap filter: no database and no disk for other files
            try:
                changed = self._link_plan(self.session_id, file_path)
            except Exception:
                logger.exception("Falha ao vincular o plano da sessão %s", self.session_id)
                continue
            on_plan = self._on_linked_plan(file_path)
            if changed or on_plan:
                self._schedule_plan_refresh()
            if block.name != "Read" and on_plan:
                if len(self._plan_edits) >= PLAN_EDITS_MAX:
                    self._plan_edits.clear()
                self._plan_edits[block.id] = file_path

    def _link_history_plan(self, entries: list[Any]) -> None:
        """Resuming: link the last plan the saved conversation touched (all of it, even
        what the history limit will cut), and read its progress when the link changed.
        A link that was already there keeps its cached progress: the sweep refreshes it."""
        if self._link_plan is None:
            return
        try:
            ref = last_plan_ref(entries)
            changed = self._link_plan(self.session_id, ref) if ref else False
        except Exception:
            logger.exception("Falha ao vincular o plano da sessão %s", self.session_id)
            return
        if changed:
            self._schedule_plan_refresh()

    def _note_plan_result(self, message: UserMessage) -> None:
        """The result of an edit of the linked plan: its progress may have changed."""
        if not self._plan_edits or isinstance(message.content, str):
            return
        for block in message.content:
            if isinstance(block, ToolResultBlock) and block.tool_use_id in self._plan_edits:
                file_path = self._plan_edits.pop(block.tool_use_id)
                if self._on_linked_plan(file_path):
                    self._schedule_plan_refresh()

    def _schedule_plan_refresh(self) -> None:
        if self._refresh_plan is None or not self.record.plan_path:
            return
        task = asyncio.create_task(self._refresh_plan(self.session_id))
        self._plan_tasks.add(task)
        task.add_done_callback(self._plan_refresh_done)

    def _plan_refresh_done(self, task: asyncio.Task[bool]) -> None:
        self._plan_tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logger.error(
                "Falha ao atualizar o plano da sessão %s", self.session_id,
                exc_info=task.exception(),
            )

    def _cancel_plan_tasks(self) -> None:
        for task in list(self._plan_tasks):
            task.cancel()
        self._plan_edits.clear()

    def _touch(self) -> None:
        self._app_activity_at = time.time()
        self.save(last_activity_at=_now())

    # Interruption and failure ---------------------------------------------

    async def interrupt(self) -> None:
        """Interrupt the turn; without a turn, stop the background subagents."""
        client = self.client
        if client is None:
            return
        if self.pending_turns == 0 and not self.prompts and not self._autonomous_turn:
            await self._stop_subagents(client)
            return
        try:
            await client.interrupt()
        except AgentError as error:
            if self.client is client:
                await self._fail(error.message_pt)
            return
        # The SDK cancels the callback of a pending prompt; this catches any left.
        self._cancel_prompts()
        self._refresh_state()

    async def stop_subagents(self) -> None:
        """Stop every running subagent, in any state, without touching the main turn.
        Without a client or a running subagent it does nothing."""
        client = self.client
        if client is not None:
            await self._stop_subagents(client)

    async def _stop_subagents(self, client: AgentClient) -> None:
        # A task that cannot be stopped (e.g. it just ended) must not end the
        # session: logged, and the others are still stopped.
        for task_id in self.builder.running_task_ids():
            self._stop_requested = True
            try:
                await client.stop_task(task_id)
            except Exception:
                logger.exception(
                    "Falha ao parar o subagente %s da sessão %s", task_id, self.session_id
                )

    async def _fail(
        self, message: str, client: AgentClient | None = None, *, notice: bool = True,
        kind: str | None = None,
    ) -> None:
        """Move the session to `error`. `kind` names the failure (see `error_kind`); without one
        it is `error` when a turn or a prompt was open and `exited` when the process went away
        while idle."""
        client = client or self.client
        reader = self._reader
        working = self.pending_turns > 0 or self._autonomous_turn or bool(self.prompts)
        self._generation += 1
        self.client = None
        self._reader = None
        self.error = message
        self.error_kind = kind or ("error" if working else "exited")
        # The turn cut short is one the CLI had opened by itself: no message of ours, so a bot's chat has no record
        # of it yet (`BotService._on_turn_broken`).
        self.error_autonomous = self._autonomous_turn
        self.pending_turns = 0
        self._autonomous_turn = False
        self._clear_followup()
        self._release_subagent_hold(announce=False)
        self.builder.clear_local_echo()
        self.builder.drop_sent_messages()
        self._drop_model_switch()
        self._remote_lost(message)
        self._emit_events(self.builder.close_open_items())
        self._emit_events(self.builder.stop_running_subagents())
        if notice:
            self._emit_events(self.builder.add_notice("error", message))
        self._cancel_prompts()
        self._refresh_state()
        self.sync_subagents()
        self._forget_crons()
        await self._dispose(client, reader)
        if client is not None:
            await self._record_app_mtime()

    async def close(self, *, final: bool = False, record_mtime: bool = True) -> None:
        """Close the client, if any. The session goes back to `closed`.

        An in-flight send or connect notices it through `_generation` and stops
        without touching the discarded client. With `final`, later sends are refused.
        With `record_mtime` false the file's mtime is not saved as the app's own.
        Once an owned client closes successfully, only its pytest temp roots are removed;
        the transcript and every other scratchpad artifact stay in place.
        """
        if final:
            self._final = True
        effort_task = self._effort_task
        if (
            effort_task is not None and not effort_task.done()
            and effort_task is not asyncio.current_task()
        ):
            effort_task.cancel()
            with suppress(asyncio.CancelledError):
                await effort_task
        if self.effort_pending:
            # Without a client, the new effort is simply used on the next connect.
            self.effort_pending = False
            self._emit_options()
        self.respawn_pending = False  # the next connect starts a process of this version
        client, reader = self.client, self._reader
        self._generation += 1
        self.client = None
        self._reader = None
        self.own_uuids = set()
        self.client_since = None
        self.foreign_candidates = set()
        self.pending_turns = 0
        self._autonomous_turn = False
        self._clear_followup()
        self._release_subagent_hold(announce=False)
        self.builder.clear_local_echo()
        self.builder.drop_sent_messages()
        self._drop_model_switch()
        self._remote_down()
        if client is not None:
            self._emit_events(self.builder.stop_running_subagents())
        self._cancel_prompts()
        self._refresh_state()
        self.sync_subagents()
        self._forget_crons()
        await self._dispose(client, reader, cleanup_temp=True)
        if client is not None and record_mtime:
            await self._record_app_mtime()

    async def detach(self) -> None:
        """Backend shutdown: let the agentd keep the process running. Without an agentd
        (or a client that cannot detach) this is close(final=True)."""
        self._final = True
        # A connect or reattach still running notices it through `_generation` and
        # discards what it created; waiting for the lock leaves no untracked child.
        self._generation += 1
        await self._cancel_title()
        effort_task = self._effort_task
        if (
            effort_task is not None and not effort_task.done()
            and effort_task is not asyncio.current_task()
        ):
            effort_task.cancel()
            with suppress(asyncio.CancelledError):
                await effort_task
        self._cancel_remote_retry()
        await self.wait_settled()
        self._clear_followup()
        self._release_subagent_hold(announce=False)
        self._cancel_context_read()
        self._cancel_plan_tasks()
        client = self.client
        if client is None:
            return
        # The reader goes first: once the client lets go, its stream ends and the reader
        # would take that for the process dying and kill it through `_fail`.
        reader, self._reader = self._reader, None
        if reader is not None and not reader.done():
            reader.cancel()
            with suppress(asyncio.CancelledError):
                await reader
        try:
            detached = await client.detach()
        except Exception:
            logger.exception("Falha ao soltar a sessão %s", self.session_id)
            detached = False
        if not detached:
            await self.close(final=True)
            return
        try:
            # Where the next reattach starts judging writes by other processes from.
            self.save(detached_at=time.time())
        except Exception:
            logger.exception("Falha ao gravar o desligamento da sessão %s", self.session_id)
        self._generation += 1
        self.client = None

    def note_child_exit(self, stderr: list[str]) -> None:
        """The process the agentd kept for this session died while the app was down:
        remember the last line it wrote, so the cause (login expired, crash) is not lost."""
        detail = next((line.strip() for line in reversed(stderr) if line.strip()), "")
        if not detail:
            return
        if len(detail) > EXIT_DETAIL_LIMIT:
            detail = detail[:EXIT_DETAIL_LIMIT] + "…"
        self._exit_note = CHILD_EXITED_TEXT.format(detail=detail)
        if self._history_loaded and self.record.turn_open and not self.active:
            self._emit_events(self.builder.add_notice("warning", self._exit_note))

    async def reattach(self, child: Any) -> bool:
        """Attach to a process the agentd kept across a backend restart.

        Returns False when it could not (the session is then failed or closed and the
        caller kills the child); a cancellation disposes the client and propagates."""
        async with self._lock:
            if self.client is not None:
                return False  # already attached: never replace a client that is in use
            codex = self.record.provider == providers_module.CODEX
            if codex != (getattr(child, "wire", "claude") == "codex"):
                return False
            started = await asyncio.to_thread(process_started_at, child.pid)
            if codex and self._history_from_disk:
                # Attaching replays the whole conversation: start from an empty one.
                self.builder = self._new_builder()
                self.history_truncated = False
                self._history_from_disk = False
                self._emit("conversation.reset", {})
            await self.ensure_history(live=True, process_started_at=started)
            was_open = self.record.turn_open
            client: AgentClient | None = None
            generation = self._generation
            # Before connect: a pending permission delivered during connect refreshes
            # the state, and turn_open must not flip to 0 meanwhile.
            self._autonomous_turn = bool(was_open) or (codex and child.turn_status == "inProgress")
            try:
                if codex:
                    await self._validate_codex_cwd()
                start = child.next_pos if codex else child.ack
                if codex and child.turn_pos is not None and (
                    was_open or child.turn_status == "inProgress"
                ):
                    start = child.turn_pos
                client = self._new_client(
                    resume=True,
                    attach=AttachInfo(
                        agentd_id=child.id, from_pos=start,
                        init_response=child.init, turn_open=bool(was_open),
                        turn_id=child.turn_id if codex else None,
                        turn_status=child.turn_status if codex else None,
                    ),
                )
                await client.connect()
            except asyncio.CancelledError:
                if codex:
                    if client is not None:
                        with suppress(Exception):
                            await client.detach()
                    raise
                self._autonomous_turn = False
                if client is not None:
                    with suppress(asyncio.CancelledError):
                        await self._dispose(client, None)
                self._mark_interrupted(was_open)
                self._refresh_state()
                raise
            except Exception as error:  # AgentError or anything unexpected
                if isinstance(error, AgentError):
                    message = error.message_pt
                else:
                    logger.exception("Falha ao religar a sessão %s", self.session_id)
                    message = f"Falha inesperada ao religar o agente: {error}"
                await self._fail(message, client)
                self._mark_interrupted(was_open)
                return False
            if generation != self._generation:
                if self._final:
                    # The backend is shutting down: the process keeps running.
                    with suppress(Exception):
                        await client.detach()
                    return True
                self._autonomous_turn = False
                await self._dispose(client, None)
                self._refresh_state()
                return False
            # What other processes wrote while the backend was away counts too.
            detached_at = self.record.detached_at
            self._start_reader(client, since=detached_at)  # which clears it
            # The process may have swapped its model, or gone back: this backend asks it.
            self._ask_model_in_use(client)
            self._refresh_state()
            self.emit_updated()
            self._resume_remote(client)
            return True

    def _resume_remote(self, client: AgentClient) -> None:
        """A process the agentd kept is attached again and the session is marked: its
        Remote Control is still up, but the state is lost with the old backend, so ask
        again (the CLI answers with the same entry). A process from an older version is
        replaced between turns first, the way a pending effort is."""
        if not self.record.remote_control or self.record.finished or self._final:
            return
        self._set_remote("connecting")
        if self.record.spawn_version >= SPAWN_VERSION:
            self._start_remote(client, attached=True)
        else:
            self.respawn_pending = True
            self._schedule_effort()

    def _mark_interrupted(self, was_open: bool) -> None:
        """The turn that was open when the backend went away has no process to finish it,
        unless the transcript shows that the CLI ended it before that."""
        if was_open and not self._settle_ended_turn():
            self._emit_events(self.builder.add_notice("warning", INTERRUPTED_TEXT))

    def _settle_ended_turn(self) -> bool:
        """True when the transcript shows the open turn of a Claude session over: the
        record then stops saying so (nothing is announced). Blocking: reads the file."""
        if self.record.provider != providers_module.CLAUDE:
            return False
        if transcript_turn_ended(self.transcript_path()) is not True:
            return False
        try:
            self.save(turn_open=False)
        except Exception:
            logger.exception("Falha ao gravar o turno da sessão %s", self.session_id)
            self.record.turn_open = False
        return True

    def transcript_path(self) -> Path:
        """The CLI's JSONL of this session."""
        return transcript_path(self.record)

    async def wait_settled(self) -> None:
        """Wait for a send or connect still holding the lock and for any disposal."""
        async with self._lock:
            pass
        await self._wait_disposal()

    async def _close_quietly(self, client: AgentClient) -> None:
        try:
            await client.close()
            self._unclosed_clients = [old for old in self._unclosed_clients if old is not client]
            self.process_closed = not self._unclosed_clients
            self.process_close_failed = bool(self._unclosed_clients)
        except BaseException as error:
            self.process_closed = False
            self.process_close_failed = True
            if not any(old is client for old in self._unclosed_clients):
                self._unclosed_clients.append(client)
            if isinstance(error, asyncio.CancelledError):
                raise
            logger.exception("Falha ao fechar o cliente da sessão %s", self.session_id)

    async def retry_failed_process_closes(self) -> bool:
        """Retry only exact client references retained after a failed close."""
        await self._wait_disposal()
        if self.client is not None or not self._unclosed_clients:
            return False
        for client in list(self._unclosed_clients):
            await self._close_quietly(client)
        return self.process_closed and not self.process_close_failed

    async def _wait_disposal(self) -> None:
        disposal = self._disposal
        if disposal is not None and disposal is not asyncio.current_task():
            await asyncio.wait([disposal])

    async def _dispose(
        self, client: AgentClient | None, reader: asyncio.Task[None] | None,
        cleanup_temp: bool = False,
    ) -> None:
        if reader is asyncio.current_task():
            reader = None  # the reader is failing itself: it must not be cancelled
        self._cancel_context_read()
        self._cancel_plan_tasks()
        task = asyncio.create_task(self._do_dispose(client, reader, cleanup_temp))
        self._disposal = task
        try:
            await asyncio.shield(task)
        finally:
            if self._disposal is task and task.done():
                self._disposal = None

    async def _do_dispose(
        self, client: AgentClient | None, reader: asyncio.Task[None] | None,
        cleanup_temp: bool = False,
    ) -> None:
        await self._cancel_title()
        if client is not None:
            await self._close_quietly(client)
        if reader is not None and not reader.done():
            reader.cancel()
            await asyncio.wait([reader])
        if cleanup_temp and client is not None and self.process_closed:
            await asyncio.to_thread(sessiontemp.clean_scratchpad, self.record)

    # Permissions -----------------------------------------------------------

    async def _can_use_tool(
        self, tool_name: str, tool_input: dict[str, Any], context: ToolPermissionContext
    ) -> PermissionResultAllow | PermissionResultDeny:
        if tool_name in (QUESTION_TOOL, ENTER_PLAN_TOOL) and self._question_denial is not None:
            reason = self._question_denial(self.session_id, tool_name)
            if reason:
                return PermissionResultDeny(message=reason)
        prompt = PendingPrompt(
            prompt_id=uuid.uuid4().hex,
            future=asyncio.get_running_loop().create_future(),
            tool_name=tool_name,
            input=tool_input,
            display_name=context.display_name,
            description=context.description,
            title=context.title,
            tool_use_id=context.tool_use_id,
            suggestions=list(context.suggestions),
        )
        before = self._pending_view()
        self.prompts[prompt.prompt_id] = prompt
        self._emit("prompt.request", prompt.to_dict())
        self._refresh_state()
        self._emit_pending_change(before)
        try:
            return await prompt.future
        except asyncio.CancelledError:
            # The SDK cancels this task when the turn is interrupted.
            before = self._pending_view()
            if self.prompts.pop(prompt.prompt_id, None) is not None:
                self._emit_resolved(prompt.prompt_id, "cancelled")
                self._refresh_state()
                self._emit_pending_change(before)
            raise

    def _emit_pending_change(self, before: tuple[dict[str, Any] | None, str | None]) -> None:
        """Update the summary when the pending permission or prompt kind it shows changed."""
        if self._pending_view() != before:
            self.emit_updated()

    def resolve_prompt(
        self,
        prompt_id: str,
        decision: str,
        *,
        answers: Any = None,
        message: str | None = None,
    ) -> None:
        """Answer a pending prompt. `answers` goes with `answer` (questions) and
        `message` with `reject` (plans)."""
        if decision not in DECISIONS:
            raise InvalidDecisionError("Decisão inválida.")
        prompt = self.prompts.get(prompt_id)
        if prompt is None or prompt.future.done():
            raise PromptNotFoundError("Este pedido já foi respondido ou não existe mais.")
        if decision not in KIND_DECISIONS[prompt.kind]:
            raise InvalidDecisionError("Esta decisão não vale para este pedido.")
        result: PermissionResultAllow | PermissionResultDeny
        if decision == "answer":
            result = PermissionResultAllow(
                updated_input={**prompt.input, "answers": build_answers(prompt.input, answers)}
            )
        elif decision == "approve":
            result = PermissionResultAllow()
        elif decision == "reject":
            if not message or not message.strip():
                raise RejectMessageRequiredError("Diga o que mudar no plano.")
            result = PermissionResultDeny(message=message.strip())
        elif decision == "allow_once":
            result = PermissionResultAllow()
        elif decision == "allow_always":
            if not prompt.suggestions:
                raise AlwaysNotAvailableError("Este pedido não oferece a opção de permitir sempre.")
            result = PermissionResultAllow(updated_permissions=list(prompt.suggestions))
        else:
            result = PermissionResultDeny(message=DENY_MESSAGE)
        before = self._pending_view()
        del self.prompts[prompt_id]
        prompt.future.set_result(result)
        self._emit_resolved(prompt_id, decision)
        if decision == "approve" and self.record.permission_mode != "default":
            # The CLI leaves plan mode on approval; the init that confirms it may come late.
            self.save(permission_mode="default")
            self._emit_options()
        self._refresh_state()
        self._emit_pending_change(before)
        self._schedule_effort()

    def _cancel_prompts(self) -> None:
        before = self._pending_view()
        for prompt_id in list(self.prompts):
            prompt = self.prompts.pop(prompt_id)
            if not prompt.future.done():
                prompt.future.set_result(
                    PermissionResultDeny(message=CANCELLED_MESSAGE, interrupt=True)
                )
            self._emit_resolved(prompt_id, "cancelled")
        self._emit_pending_change(before)

    def _emit_resolved(self, prompt_id: str, decision: str) -> None:
        self._emit("prompt.resolved", {"prompt_id": prompt_id, "decision": decision})


# Manager -------------------------------------------------------------------


class SessionManager:
    def __init__(
        self,
        db_path: Path,
        publish: Publish,
        *,
        agent_factory: AgentFactory | None = None,
        history_exists: HistoryExists | None = None,
        rename_session: RenameSession | None = None,
        idle_timeout: float = DEFAULT_IDLE_TIMEOUT,
        finished_after_days: float = DEFAULT_FINISHED_AFTER_DAYS,
        list_sessions: ListSessions | None = None,
        get_session_messages: GetSessionMessages | None = None,
        history_limit: int = DEFAULT_HISTORY_LIMIT,
        read_tool_results: ReadToolResults | None = None,
        file_mtime: FileMtime | None = None,
        session_file: Callable[[str, str], Path | None] | None = None,
        on_turn_end: Callable[[int], None] | None = None,
        on_finished: Callable[[str, int], None] | None = None,
        close_terminal: Callable[[str], Awaitable[None]] | None = None,
        discard_grace: float = DEFAULT_DISCARD_GRACE,
        default_permission_mode: Callable[[], str | None] | None = None,
        read_transcript: history_module.ReadTranscript | None = None,
        read_edits: history_module.ReadEdits | None = None,
        clock: Callable[[], float] = time.time,
        read_context: ReadContext | None = None,
        agentd: Any | None = None,
        agentd_new_sessions: bool = True,
        cli_identity: Callable[[], dict[str, Any]] | None = None,
        text_index: TextSearch | None = None,
        remote_reconnect_allowed: Callable[[SessionRecord], bool] | None = None,
        claude_projects: Path | None = None,
        scratch_root: Path | None = None,
        session_env: Callable[[str], dict[str, str]] | None = None,
    ) -> None:
        # Root of the folders of conversations without a project (None: none are special).
        self._scratch_root = scratch_root
        # Identity environment of a new session process, with a fresh token (None: none).
        self._session_env = session_env
        # The CLI's projects folder (None: `claude_projects_dir()` when needed).
        self._claude_projects = claude_projects
        # Ids of the temporary copies context measurements open, oldest first. Kept after
        # the measurement too (bounded), so a file the CLI writes late is still ignored.
        self._throwaway_ids: OrderedDict[str, None] = OrderedDict()
        self._remote_reconnect_allowed = remote_reconnect_allowed
        # `{"path", "version"}` of the `claude` in use now. The models list is saved with
        # the one it came from and is stale when they differ (None: not checked).
        self._cli_identity = cli_identity
        self._text_index = text_index
        # Told when a session becomes idle (the orchestration delivers its mail then).
        self._idle_callbacks: list[Callable[[str], None]] = []
        # Why a session may not use AskUserQuestion (the orchestration sets it for workers).
        self._question_denial: Callable[[str, str], str | None] | None = None
        self._tool_denial: Callable[[str], list[str]] | None = None
        self._session_policy: Callable[[str], str | None] | None = None
        self._role_provider: Callable[[str], str | None] | None = None
        self._system_prompt_provider: Callable[[str], str | None] | None = None
        self._turn_notes_provider: Callable[[str, bool, str | None], str | None] | None = None
        # Whether a bot's turn that ended leaves its conversation unread, and who may hold the
        # orchestration's mail back (the bots: the person's queue goes first).
        self._turn_unread_provider: Callable[[str, bool, bool], bool | None] | None = None
        self._round_provider: Callable[[str], bool] | None = None
        self._mail_hold: Callable[[str], bool] | None = None
        self._mail_resumes: Callable[[SessionRecord], bool] | None = None
        self._turn_notes_refused: Callable[[str], None] | None = None
        self._turn_notes_accepted: Callable[[str], None] | None = None
        # The messages of the person waiting in a bot's queue, shown again when the conversation
        # is built from the saved one (`set_queued_sends`).
        self._queued_sends_provider: Callable[[str], list[dict[str, Any]]] | None = None
        self._launch_policy: Callable[[sqlite3.Connection, int], dict[str, Any] | None] | None = None
        # Projects being removed (a bot being deleted): their conversations are not served.
        self._removing_projects: dict[int, int] = {}
        # Held while a bot's new options are decided and written for its project (see
        # `apply_project_options`); a bot conversation opening a process waits for it.
        self._project_options_locks: dict[int, asyncio.Lock] = {}
        # Extra denials besides the orchestration's (the bots add theirs): see `add_*_denial`.
        self._extra_question_denials: list[Callable[[str, str], str | None]] = []
        self._extra_tool_denials: list[Callable[[str], list[str]]] = []
        self._bot_provider: Callable[..., dict[str, Any] | None] | None = None
        self._acting_provider: Callable[[str], dict[str, Any] | None] | None = None
        self._origin_provider: Callable[[str, str], dict[str, Any] | None] | None = None
        self._origin_snapshot_provider: (
            Callable[[str], Callable[[str], dict[str, Any] | None]] | None
        ) = None
        self._turn_callbacks: list[Callable[[str], None]] = []
        # Orchestration mail already sent, by operation id: repeating one sends nothing.
        self._mail_done: OrderedDict[str, None] = OrderedDict()
        # Keeps `claude` processes across restarts; None runs them as children of this process.
        self._agentd = agentd
        self._agentd_new_sessions = agentd_new_sessions
        self._clock = clock
        # Context usage of sessions without a client, from the last assistant message.
        self._read_context = read_context or history_module.sdk_read_context
        # session_id -> (file modification it was read at, read result); see `_history_context`.
        self._history_contexts: OrderedDict[str, tuple[int, dict[str, Any] | None]] = OrderedDict()
        # Mode of new sessions (the user's CLI `defaultMode`).
        self._default_permission_mode = default_permission_mode or user_default_permission_mode
        # One pass over the transcript file. Only by default: tests that inject
        # get_session_messages or read_tool_results keep using them.
        if read_transcript is None and get_session_messages is None and read_tool_results is None:
            read_transcript = history_module.sdk_read_transcript
        self._read_transcript = read_transcript
        self._read_edits = read_edits or history_module.sdk_read_edits
        # Called with the project id after each turn (e.g. to refresh git).
        self._on_turn_end = on_turn_end
        # Called with (session_id, finished_at) when a session goes from open to finished.
        self._on_finished = on_finished
        # Closes the terminal of a session (the terminals live in the app, not here).
        self._close_terminal = close_terminal
        self._discard_grace = discard_grace
        # Monotonic time each session was discarded, kept in memory only: after a restart
        # the grace starts again at the first sweep that finds it open (see close_discarded).
        self._discarded_at: dict[str, float] = {}
        self._db_path = db_path
        self._file_mtime = file_mtime or history_module.sdk_session_file_mtime
        # session_file(session_id, directory): path of the session's `.jsonl`, or None.
        self._session_file = session_file or history_module.sdk_session_file
        # State of sessions forgotten from memory (seq, connected before, app
        # activity), so events keep increasing and they resume as before.
        self._forgotten: dict[str, tuple[int, bool, float, float | None]] = {}
        # session_id -> (last context breakdown, when it was measured) of forgotten sessions,
        # so the context panel still has something to show; memory only, bounded.
        self._kept_breakdowns: OrderedDict[str, tuple[dict[str, Any], float]] = OrderedDict()
        self._read_tool_results = read_tool_results or history_module.sdk_read_tool_results
        self._list_sessions = list_sessions or history_module.sdk_list_sessions
        self._get_session_messages = (
            get_session_messages or history_module.sdk_get_session_messages
        )
        self._history_limit = history_limit
        self._publish = publish
        self._agent_factory = agent_factory or default_agent_factory
        self._history_exists = history_exists or sdk_history_exists
        self._rename_session = rename_session or sdk_rename_session
        self._idle_timeout = idle_timeout
        self._finished_after_days = finished_after_days
        self._sessions: dict[str, ActiveSession] = {}
        # Parsed plans by file (reread only when the file changes) and the last
        # progress known per plan path, kept in memory: listings only read the latter.
        self.plan_cache = PlanCache()
        self._plan_progress: dict[str, dict[str, Any] | None] = {}
        self._plan_locks: dict[str, asyncio.Lock] = {}
        # Sessions whose CLI is in the middle of a turn, from the CLI watcher (memory only).
        self._cli_turns: dict[str, _CliTurn] = {}
        # Sessions whose process the agentd may still hold (from the last `reattach_all`),
        # shared with the sessions: their automatic Remote Control reconnect waits.
        self._agentd_held: set[str] = set()
        self._codex_reattaches: set[asyncio.Task[None]] = set()
        # Temporary-process context measurements of closed conversations, by session id,
        # and the slot that lets only one of them run in the whole app.
        self._probes: dict[str, _Probe] = {}
        self._probe_slot = asyncio.Semaphore(1)
        # Models of `get_server_info()`, kept in `app_state` so a restart starts
        # with the last list. `_models_fetched_at` is when it was last confirmed.
        self._models: list[dict[str, Any]] | None = None
        self._models_fetched_at = 0.0
        self._models_cli: dict[str, Any] | None = None
        # Kimi models, from the config options of a connected (or throwaway) client.
        self._kimi_models: list[dict[str, Any]] | None = None
        self._load_models()
        # Short sentence and plan seal of the digest agent, by session (memory copy).
        self._digest_briefs: dict[str, tuple[str | None, bool]] = {}
        # Closure verdict and check time of the digest agent, by session (memory copy).
        self._closure_briefs: dict[str, tuple[str | None, int | None]] = {}
        self._load_digest_briefs()
        # Label ids of each session, kept in memory so listings and events never query them.
        self._label_ids: dict[str, list[int]] = {}
        self._load_label_ids()

    def list_models(self, provider: str = providers_module.CLAUDE) -> list[dict[str, Any]]:
        if provider == providers_module.KIMI:
            return [dict(m) for m in (self._kimi_models or [])]
        return [dict(m) for m in (self._models or FALLBACK_MODELS)]

    def _load_models(self) -> None:
        try:
            with closing(db.connect(self._db_path)) as conn:
                row = conn.execute(
                    "SELECT value FROM app_state WHERE key = ?", (MODELS_CACHE_KEY,)
                ).fetchone()
                kimi_row = conn.execute(
                    "SELECT value FROM app_state WHERE key = ?", (KIMI_MODELS_CACHE_KEY,)
                ).fetchone()
            stored = json.loads(row["value"]) if row is not None else None
            models = normalize_models(stored)
            fetched_at = stored.get("fetched_at") if isinstance(stored, dict) else None
            cli = stored.get("cli") if isinstance(stored, dict) else None
            kimi_stored = json.loads(kimi_row["value"]) if kimi_row is not None else None
        except (sqlite3.Error, ValueError):
            logger.exception("Falha ao ler a lista de modelos guardada")
            return
        if models is not None and isinstance(fetched_at, int | float):
            self._models = prune_superseded_models(models)
            self._models_fetched_at = float(fetched_at)
            self._models_cli = cli if isinstance(cli, dict) else None
            if self._models != models:
                self._save_models()
        kimi_models = normalize_models(kimi_stored)
        if kimi_models is not None:
            self._kimi_models = kimi_models

    def _save_models(self) -> None:
        value = json.dumps(
            {"models": self._models, "fetched_at": self._models_fetched_at, "cli": self._models_cli},
            ensure_ascii=False,
        )
        try:
            with closing(db.connect(self._db_path)) as conn:
                conn.execute(
                    "INSERT INTO app_state (key, value) VALUES (?, ?)"
                    " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (MODELS_CACHE_KEY, value),
                )
        except sqlite3.Error:
            logger.exception("Falha ao guardar a lista de modelos")

    def _models_stale(self) -> bool:
        if self._models is None or self._clock() - self._models_fetched_at >= MODELS_MAX_AGE:
            return True
        # Another `claude` than the one that gave the list (the terminal's updated itself,
        # it was installed or removed, or MAESTRO_CLAUDE_CLI changed across a restart).
        return self._cli_identity is not None and self._models_cli != self._cli_identity()

    async def _fetch_models(self, client: AgentClient) -> bool:
        """Ask the client for the models. True when a valid list was received."""
        try:
            info = await client.get_server_info()
        except Exception:
            logger.exception("Falha ao consultar os modelos do agente")
            return False
        models = normalize_models(info)
        if models is None:
            return False
        models = prune_superseded_models(models)
        changed = models != self._models
        self._models = models
        self._models_fetched_at = self._clock()
        self._models_cli = self._cli_identity() if self._cli_identity is not None else None
        self._save_models()
        if changed:
            self._publish({
                "session_id": None, "seq": 0, "type": "models.updated",
                "data": {"models": self.list_models(), "provider": providers_module.CLAUDE},
            })
        return True

    async def _fetch_kimi_models(self, client: AgentClient) -> bool:
        """Keep the Kimi model list from a connected (or throwaway) Kimi client."""
        try:
            info = await client.get_server_info()
        except Exception:
            logger.exception("Falha ao consultar os modelos do Kimi")
            return False
        models = normalize_models(info)
        if models is None or models == self._kimi_models:
            return models is not None
        self._kimi_models = models
        try:
            with closing(db.connect(self._db_path)) as conn:
                conn.execute(
                    "INSERT INTO app_state (key, value) VALUES (?, ?)"
                    " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (KIMI_MODELS_CACHE_KEY, json.dumps({"models": models}, ensure_ascii=False)),
                )
        except sqlite3.Error:
            logger.exception("Falha ao guardar a lista de modelos do Kimi")
        self._publish({
            "session_id": None, "seq": 0, "type": "models.updated",
            "data": {"models": self.list_models(providers_module.KIMI),
                     "provider": providers_module.KIMI},
        })
        return True

    async def refresh_kimi_models(self) -> bool:
        """Fetch the Kimi models with a throwaway client when none is stored yet."""
        if self._kimi_models is not None or not providers_module.kimi_available():
            return False
        from claudio_maestro.agent.kimi_client import KimiAgentClient

        client: AgentClient | None = None
        try:
            client = KimiAgentClient(AgentOptions(
                cwd=Path.home(),
                session_id=str(uuid.uuid4()),
                resume=False,
                can_use_tool=_deny_all,
                provider=providers_module.KIMI,
            ))
            await client.connect()
            return await self._fetch_kimi_models(client)
        except Exception:
            logger.exception("Falha ao atualizar a lista de modelos do Kimi")
            return False
        finally:
            if client is not None:
                with suppress(Exception):
                    await client.close()

    async def _on_connected(self, client: AgentClient) -> None:
        provider = getattr(client, "provider", providers_module.CLAUDE)
        if provider == providers_module.KIMI:
            await self._fetch_kimi_models(client)
        elif provider == providers_module.CLAUDE and self._models_stale():
            await self._fetch_models(client)

    async def refresh_models_if_stale(self, force: bool = False) -> bool:
        """Ask the SDK for the models with a throwaway client, when the stored
        list is missing or old (or always, with `force`). True when a new list
        was received; failures are logged and leave the stored list as it is."""
        if not force and not self._models_stale():
            return False
        with ExitStack() as stack:
            client: AgentClient | None = None
            try:
                auth = stack.enter_context(auxiliary_auth_settings())
                client = self._agent_factory(
                    AgentOptions(
                        cwd=Path.home(),
                        session_id=str(uuid.uuid4()),
                        resume=False,
                        can_use_tool=_deny_all,
                        setting_sources=[],
                        env=auth.env,
                        settings=auth.settings,
                    )
                )
                await client.connect()
                return await self._fetch_models(client)
            except Exception:
                logger.exception("Falha ao atualizar a lista de modelos")
                return False
            finally:
                if client is not None:
                    with suppress(Exception):
                        await client.close()

    async def run_models_refresh(
        self, interval: float, sleep: Callable[[float], Any] = asyncio.sleep
    ) -> None:
        """At startup and every `interval` seconds, refreshes a stale models list."""
        while True:
            try:
                await self.refresh_models_if_stale()
            except Exception:
                logger.exception("Falha na atualização periódica dos modelos")
            await sleep(interval)

    def create_session(
        self,
        project: Project,
        group_id: int | None = None,
        *,
        model: str | None = None,
        effort: str | None = None,
        cwd: str | None = None,
        provider: str = providers_module.CLAUDE,
        automation_run_id: str | None = None,
    ) -> SessionRecord:
        """A new session. `cwd` is the folder it works in: the project folder (default) or a linked worktree of
        the project (see `_session_folder`). Optional providers must be enabled. `automation_run_id` is the run
        of an automation the session is made for."""
        with closing(db.connect(self._db_path)) as conn, db.transaction(conn):
            return self.create_session_in_transaction(conn, project, group_id,
                model=model, effort=effort, cwd=cwd, provider=provider, automation_run_id=automation_run_id)

    def new_session_options(
        self, conn: sqlite3.Connection
    ) -> tuple[str | None, str | None, str | None]:
        """The model, effort and permission mode a new Claude conversation gets when nobody chose:
        the saved preferences, and for the mode the user's CLI `defaultMode` after them."""
        model, effort, mode = new_session_defaults(conn)
        return model, effort, mode or self._default_permission_mode()

    def create_session_in_transaction(
        self,
        conn: sqlite3.Connection,
        project: Project,
        group_id: int | None = None,
        *,
        model: str | None = None,
        effort: str | None = None,
        cwd: str | None = None,
        provider: str = providers_module.CLAUDE,
        background: str | None = None,
        title: str | None = None,
        automation_run_id: str | None = None,
    ) -> SessionRecord:
        """A new session. `cwd` is the folder it works in: the project folder (default) or a linked worktree of
        the project (see `_session_folder`). `background` ("look" or "tidy") marks the conversation of a routine
        of a bot as hidden from every list, in the very row that creates it; `title` names it for good (the
        app never retitles it). `automation_run_id` is the run of an automation the session is made for, written
        with the row."""
        if not conn.in_transaction:
            raise RuntimeError('Criar sessão exige uma transação ativa.')
        if project.kind == BOT_KIND and provider != providers_module.CLAUDE:
            raise InvalidDecisionError(BOT_CLAUDE_ONLY)
        if background is not None and (background not in BACKGROUND_KINDS or project.kind != BOT_KIND):
            raise InvalidDecisionError("Sessão de fundo inválida.")
        if not providers_module.valid_provider(provider):
            raise InvalidDecisionError("Provedor de agente inválido.")
        if effort is not None and effort not in provider_efforts(provider):
            raise InvalidDecisionError("Nível de raciocínio inválido.")
        if model is not None and not MODEL_PATTERN.match(model):
            raise InvalidDecisionError("Modelo inválido.")
        if not project.available:
            raise ProjectUnavailableError("A pasta do projeto não está disponível.")
        if provider == providers_module.KIMI:
            preferences = providers_module.preferences_from(conn)
            if not providers_module.kimi_enabled(preferences):
                raise ProviderUnavailableError(
                    "O Kimi Code está desativado. Ligue-o em Preferências → Geral."
                )
            if not providers_module.kimi_available():
                raise ProviderUnavailableError(
                    "O comando `kimi` não foi encontrado nesta máquina."
                )
        elif provider == providers_module.CODEX:
            if not providers_module.codex_enabled(providers_module.preferences_from(conn)):
                raise ProviderUnavailableError(
                    "O Codex CLI está desativado. Ligue-o em Preferências → Conversas."
                )
            if not providers_module.codex_available():
                raise ProviderUnavailableError("O comando `codex` não foi encontrado nesta máquina.")
        # Same transaction: the group cannot vanish between the check and the insert. It comes
        # before the folder, which a scratch session creates on disk: a failure leaves no orphan.
        if group_id is not None:
            groups.get_group(conn, group_id)
        folder, worktree_name, worktree_path = _session_folder(project, cwd)
        now = _now()
        if provider == providers_module.CLAUDE:
            default_model, default_effort, default_mode = self.new_session_options(conn)
            if project.kind == BOT_KIND and self._launch_policy is not None:
                # A bot's conversation is born with the bot's choices (what it leaves open stays
                # the preference), and never in plan mode.
                wanted = self._launch_policy(conn, project.id) or {}
                default_model = wanted.get("model") or default_model
                default_effort = wanted.get("effort") or default_effort
                default_mode = wanted.get("permission_mode") or default_mode
                if default_mode == "plan":
                    default_mode = "default"
        else:
            default_model, default_effort, default_mode = provider_new_session_defaults(conn, provider)
        record = SessionRecord(
            session_id=str(uuid.uuid4()),
            project_id=project.id,
            cwd=folder,
            worktree_name=worktree_name,
            worktree_path=worktree_path,
            title=title or DEFAULT_TITLE,
            title_custom=bool(title),
            created_at=now,
            last_activity_at=now,
            last_seen_at=now,
            finished=False,
            model=model or default_model,
            effort=effort or default_effort,
            permission_mode=default_mode,
            group_id=group_id,
            provider=provider,
            background=background,
        )
        conn.execute(
            f"INSERT INTO sessions ({_INSERT_COLUMNS}, model, effort, permission_mode, group_id,"
            " worktree_name, worktree_path, provider, title_custom, background)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                record.session_id,
                record.project_id,
                record.cwd,
                record.title,
                record.created_at,
                record.last_activity_at,
                record.last_seen_at,
                int(record.finished),
                record.model,
                record.effort,
                record.permission_mode,
                record.group_id,
                record.worktree_name,
                record.worktree_path,
                record.provider,
                int(record.title_custom),
                record.background,
            ),
        )
        if automation_run_id is not None:
            conn.execute(
                "UPDATE sessions SET automation_run_id = ? WHERE session_id = ?", (automation_run_id, record.session_id)
            )
            found = conn.execute(
                "SELECT automation_id, id, run_number FROM automation_runs WHERE id = ?", (automation_run_id,)
            ).fetchone()
            if found is not None:
                record.automation_run = {
                    "automation_id": found["automation_id"], "run_id": found["id"], "run_number": found["run_number"],
                }
        return record

    @property
    def agent_factory(self) -> AgentFactory:
        """The factory sessions use; throwaway clients (command catalog) share it."""
        return self._agent_factory

    def find_record(self, session_id: str) -> SessionRecord:
        """The session's record, from memory or the database, without loading the
        session into memory."""
        return self.loaded_record(session_id) or self.read_record(session_id)

    def session_states(self) -> dict[str, str]:
        """The state of every session held in memory (a copy, for the event loop)."""
        return {session_id: session.state for session_id, session in self._sessions.items()}

    def turn_by_owner(self, session_id: str) -> bool | None:
        """`ActiveSession.turn_by_owner` of a session held in memory; None when it is not, or when it
        does not know."""
        session = self._sessions.get(session_id)
        return session.turn_by_owner if session is not None else None

    def turn_run_id(self, session_id: str) -> str | None:
        """`ActiveSession.turn_run_id` of a session held in memory; None when it is not."""
        session = self._sessions.get(session_id)
        return session.turn_run_id if session is not None else None

    def loaded_record(self, session_id: str) -> SessionRecord | None:
        """The record of a session held in memory, or None. Reads no file: for the event loop."""
        session = self._sessions.get(session_id)
        return session.record if session is not None else None

    def read_record(self, session_id: str) -> SessionRecord:
        """The record from the database (blocking: run it in a thread)."""
        row = self._read_row(session_id)
        if row is None:
            raise SessionNotFoundError("Sessão não encontrada.")
        return _record(row)

    def get(self, session_id: str) -> ActiveSession:
        session = self._sessions.get(session_id)
        if session is not None:
            if session.record.project_id in self._removing_projects:
                raise SessionNotFoundError("Sessão não encontrada.")
            return session
        with closing(db.connect(self._db_path)) as conn:
            row = conn.execute(
                f"SELECT {_COLUMNS} FROM sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
        if row is None or row["project_id"] in self._removing_projects:
            raise SessionNotFoundError("Sessão não encontrada.")
        session = ActiveSession(
            _record(row),
            db_path=self._db_path,
            publish=self._publish,
            agent_factory=self._agent_factory,
            history_exists=self._history_exists,
            describe=self._describe_active,
            get_session_messages=self._get_session_messages,
            rename_session=self._rename_session,
            history_limit=self._history_limit,
            read_tool_results=self._read_tool_results,
            file_mtime=self._file_mtime,
            session_file=self._session_file,
            on_turn_end=self._on_turn_end,
            on_connected=self._on_connected,
            read_transcript=self._read_transcript,
            link_plan=lambda sid, path: self.link_plan(sid, path, source="auto"),
            refresh_plan=self.refresh_plan,
            agentd=self._agentd if self._agentd_new_sessions else None,
            agentd_any=self._agentd,
            cli_running=self._cli_running,
            agentd_held=self._agentd_held,
            remote_reconnect_allowed=self._remote_reconnect_allowed,
            scratch_root=self._scratch_root,
            session_env=self._session_env,
            on_idle=self._announce_idle,
            question_denial=self._deny_question,
            tool_denial=self._deny_tools,
            session_policy=self._policy_of,
            origin_of=self._origin_of_message,
            origin_snapshot=self.origin_snapshot_of_session,
            system_prompt=self._provided_system_prompt,
            bot_of=self.bot_of,
            bot_options_settled=self._project_options_settled,
            turn_notes=self._provided_turn_notes,
            turn_notes_refused=self._refused_turn_notes,
            turn_notes_accepted=self._accepted_turn_notes,
            turn_unread=self._turn_unread,
            round_of=self._round_of,
            queued_sends=self._queued_sends_of,
        )
        forgotten = self._forgotten.pop(session_id, None)
        if forgotten is not None:
            (session.seq, session._connected_before,
             session._app_activity_at, session._loaded_mtime) = forgotten
            # Recreated empty: the conversation comes from disk, and the frontend
            # drops what it shows before any other event of this session.
            session._emit("conversation.reset", {})
        kept = self._kept_breakdowns.pop(session_id, None)
        if kept is not None:
            session.last_breakdown, session.last_breakdown_at = kept
        self._sessions[session_id] = session
        return session

    def active_ids(self) -> set[str]:
        return set(self._sessions)

    def live_count(self) -> int:
        """Sessions with a client connected or connecting in this app."""
        return sum(1 for session in self._sessions.values() if session.active)

    # History -----------------------------------------------------------------

    async def open(self, session_id: str) -> dict[str, Any]:
        """Snapshot of a session, loading its saved conversation if needed."""
        session = self.get(session_id)
        session.users += 1
        try:
            await session.reload_if_modified()
            await session.ensure_history()
            session.ensure_replay()
            await self.refresh_file_info(session)
            if session.record.provider == providers_module.CLAUDE and (
                session.client is None or session.context is None
            ):
                # No value from a connected client: the last message of the history.
                before = session.context
                history = await self._history_context(session)
                # A turn that ended during the read already set a newer value.
                if history is not None and session.context is before:
                    session.context = history
            return session.snapshot()
        finally:
            session.users -= 1

    async def context_details(self, session_id: str) -> dict[str, Any]:
        """Context breakdown of a session, read on demand from its client.

        A session without a client has no process to ask: it answers the last breakdown
        kept in memory. With none kept (and nothing using the conversation), a temporary
        process measures a copy of it (`_probe_details`), so the answer is `live: False`
        with the time of that measurement. Without anything to show, `no_process`."""
        record = self.find_record(session_id)  # SessionNotFoundError for an unknown id
        if record.provider == providers_module.KIMI:
            # ACP does not expose context window usage.
            return {"available": False, "reason": "no_process", "context": None}
        session = self._sessions.get(session_id)
        if session is None:
            kept = self._kept_breakdowns.get(session_id)
            if kept is not None:
                breakdown, measured_at = kept
                return _stored_details(breakdown, measured_at, None)
        elif session.client is not None or session.last_breakdown is not None:
            return await session.read_context_details()
        context = session.context if session is not None else None
        if record.provider == providers_module.CODEX:
            # Opening the conversation reconnects and picks up the native usage.
            return {"available": False, "reason": "no_process", "context": context}
        if (
            self.app_writing(session_id)
            # The agentd may still hold a process on this conversation (restart): a second
            # one, even a fork, is not wanted next to it.
            or session_id in self._agentd_held
            or not await self._has_history(record)
        ):
            return {"available": False, "reason": "no_process", "context": context}
        measured = await self._probe_details(session_id, record)
        if measured is None:
            return {"available": False, "reason": "no_process", "context": context}
        breakdown, measured_at = measured
        return _stored_details(breakdown, measured_at, context)

    async def _has_history(self, record: SessionRecord) -> bool:
        """The conversation exists on disk: without it there is nothing to resume."""
        try:
            return await asyncio.to_thread(
                self._history_exists, record.session_id, record.history_directory
            )
        except Exception:
            logger.exception("Falha ao consultar o histórico da sessão %s", record.session_id)
            return False

    async def _probe_details(
        self, session_id: str, record: SessionRecord
    ) -> tuple[dict[str, Any], float] | None:
        """(breakdown, measured_at) from a temporary process, or None when it failed.

        Requests for the same session share one measurement. A caller that goes away does
        not cancel it once its process started: it ends on its own within
        `CONTEXT_PROBE_LIMIT` and its result is kept for the next request. A measurement
        still waiting in line with nobody left to answer is dropped instead. A caller
        "goes away" when its task is cancelled: the route cancels it when the HTTP client
        hangs up (the server does not do that by itself)."""
        probe = self._probes.get(session_id)
        if probe is None or probe.task is None or probe.task.done():
            probe = _Probe()
            task = asyncio.create_task(self._run_probe(session_id, record, probe))
            probe.task = task
            self._probes[session_id] = probe

            def forget(_done: asyncio.Future[Any], probe: _Probe = probe) -> None:
                if self._probes.get(session_id) is probe:
                    del self._probes[session_id]

            task.add_done_callback(forget)
        task = probe.task
        assert task is not None
        probe.waiters += 1
        try:
            # `wait` does not cancel the measurement when this caller goes away.
            await asyncio.wait([task])
        finally:
            probe.waiters -= 1
            if probe.waiters == 0 and not probe.started and not task.done():
                task.cancel()
                # A request arriving before the cancel lands starts a new measurement.
                if self._probes.get(session_id) is probe:
                    del self._probes[session_id]
        if task.cancelled() or task.exception() is not None:
            return None
        return task.result()

    async def _run_probe(
        self, session_id: str, record: SessionRecord, probe: _Probe
    ) -> tuple[dict[str, Any], float] | None:
        async with self._probe_slot:
            probe.started = True
            started_at = time.time()
            try:
                options = self._probe_options(record)
                fork_id = options.fork_session_id
                loop = asyncio.get_running_loop()
                usage = await probe_context(
                    self._agent_factory,
                    options,
                    CONTEXT_PROBE_LIMIT,
                    after_close=lambda: self._discard_fork(fork_id, loop) if fork_id else None,
                )
            except Exception as error:
                # An `AgentError` (connect, read, a factory that refuses) or the timeout.
                logger.warning(
                    "Não foi possível medir o contexto da sessão %s: %s",
                    session_id,
                    str(error) or type(error).__name__,
                )
                return None
            breakdown = context_breakdown(usage)
            if breakdown is None:
                return None
            # The conversation was read when the process opened, so that is its time.
            self._keep_probed(session_id, breakdown, started_at)
            return breakdown, started_at

    def _probe_options(self, record: SessionRecord) -> AgentOptions:
        """A resumed copy of the conversation that sends nothing and runs no tool or hook.

        It loads the folder's settings (MCP, skills, CLAUDE.md, agents), so the breakdown
        is the real one; the SDK starts it directly, not through the agentd.

        The copy is not always invisible: when the conversation had a background subagent
        alive (the machine froze), the CLI queues a notification about it on loading, and
        that makes it save the copy as `<new id>.jsonl`, with the whole history and the
        same title, under the folder of the original conversation's cwd. So the copy gets
        an id chosen here: it is marked throwaway before the process starts (the history
        sync, the CLI watcher and the search index never register it) and its files are
        deleted when the process is gone (`_discard_fork`)."""
        fork_id = str(uuid.uuid4())
        self.mark_throwaway(fork_id)
        return AgentOptions(
            cwd=Path(record.work_dir()),
            session_id=record.session_id,
            resume=True,
            fork_session=True,
            fork_session_id=fork_id,
            can_use_tool=_deny_all,
            model=None if record.model == DEFAULT_MODEL_VALUE else record.model,
            settings='{"disableAllHooks": true}',
            setting_sources=None,
            agentd=None,
        )

    def mark_throwaway(self, session_id: str) -> None:
        """Never register this id as a session (a temporary copy of a conversation)."""
        self._throwaway_ids[session_id] = None
        self._throwaway_ids.move_to_end(session_id)
        while len(self._throwaway_ids) > THROWAWAY_ID_LIMIT:
            self._throwaway_ids.popitem(last=False)

    def is_throwaway(self, session_id: str) -> bool:
        return session_id in self._throwaway_ids

    def _discard_fork(self, fork_id: str, loop: asyncio.AbstractEventLoop) -> None:
        """Delete what a measurement's copy left (its files, and its row if some path
        registered it anyway). Blocking: runs in a thread, once the process is gone;
        the event is published on `loop`."""
        try:
            delete_fork_files(self._claude_projects or claude_projects_dir(), fork_id)
        except OSError:
            logger.warning("Não foi possível apagar a cópia temporária %s", fork_id, exc_info=True)
        with closing(db.connect(self._db_path)) as conn, db.transaction(conn):
            row = conn.execute(
                "SELECT project_id FROM sessions WHERE session_id = ?", (fork_id,)
            ).fetchone()
            if row is None:
                return
            conn.execute("DELETE FROM sessions WHERE session_id = ?", (fork_id,))
        loop.call_soon_threadsafe(
            self._publish,
            {"session_id": None, "seq": 0, "type": "project.synced",
             "data": {"project_id": row["project_id"]}},
        )

    def _keep_probed(self, session_id: str, breakdown: dict[str, Any], measured_at: float) -> None:
        """Keep what a probe measured, unless something newer is already kept (a live
        client may have measured the session while the probe ran)."""
        session = self._sessions.get(session_id)
        if session is not None:
            if session.last_breakdown_at is None or session.last_breakdown_at < measured_at:
                session.last_breakdown, session.last_breakdown_at = breakdown, measured_at
            return
        kept = self._kept_breakdowns.get(session_id)
        if kept is None or kept[1] < measured_at:
            self._kept_breakdowns[session_id] = (breakdown, measured_at)
            self._kept_breakdowns.move_to_end(session_id)
            while len(self._kept_breakdowns) > KEPT_BREAKDOWN_LIMIT:
                self._kept_breakdowns.popitem(last=False)

    async def send(
        self, session_id: str, text: str, images: list[dict[str, Any]] | None = None,
        *, dispatch_id: str | None = None, item_id: str | None = None, hold_if_busy: bool = False,
        carried: bool = True, automation_run_id: str | None = None,
        still_wanted: Callable[[], bool] | None = None, on_sent: Callable[[], None] | None = None,
        run_message_kind: str | None = None,
    ) -> dict[str, Any]:
        """Send a message. `external_activity` tells whether the resumed history was
        modified in the last minute by another process. `hold_if_busy` (the queue of a bot's
        chat): a message that would join a turn in progress is not sent, and the answer says
        `held`; `item_id` is the item the message already has in the conversation. `dispatch_id`
        is the id the agent is given for the message, and `carried` false with `automation_run_id`
        say it is the prompt of a run of an automation, `still_wanted` and `on_sent` that the caller can
        take it back until the agent has it (see `ActiveSession.send`; `SendWithdrawnError`)."""
        session = self.get(session_id)
        session.users += 1
        try:
            external = await self._prepare_send(session)
            if (
                dispatch_id is None and item_id is None and not hold_if_busy
                and carried and automation_run_id is None and still_wanted is None and on_sent is None
            ):
                send_started = await session.send(text, images)
            else:
                send_started = await session.send(
                    text, images, dispatch_id=dispatch_id, item_id=item_id, hold_if_busy=hold_if_busy,
                    carried=carried, automation_run_id=automation_run_id,
                    still_wanted=still_wanted, on_sent=on_sent, run_message_kind=run_message_kind,
                )
            if send_started is None:
                return {"state": session.state, "external_activity": external, "held": True}
            return {"state": session.state, "external_activity": external, "send_started": send_started}
        finally:
            session.users -= 1

    async def show_pending_message(
        self, session_id: str, item_id: str, text: str, images: list[dict[str, Any]],
        origin: dict[str, Any] | None = None,
    ) -> None:
        """Show a message that waits in a bot's queue (see `ActiveSession`)."""
        await self.get(session_id).show_pending_message(item_id, text, images, origin)

    def remove_pending_message(self, session_id: str, item_id: str) -> None:
        """Take a queued message off a conversation's screen, if the conversation is in memory."""
        session = self._sessions.get(session_id)
        if session is not None:
            session.remove_pending_message(item_id)

    def requeue_message(
        self, session_id: str, item_id: str, text: str, images: list[dict[str, Any]],
        origin: dict[str, Any] | None = None,
    ) -> None:
        """A queued message that did not go shows as pending again (see `ActiveSession`)."""
        session = self._sessions.get(session_id)
        if session is not None:
            session.requeue_message(item_id, text, images, origin)

    def set_queued_sends(self, provider: Callable[[str], list[dict[str, Any]]]) -> None:
        """`provider(session_id)` lists what waits in a conversation's queue, oldest first, as
        `{"item_id", "text", "images", "origin"}`. A conversation built from the saved one shows it again.
        The bots set it. Blocking: it reads the database."""
        self._queued_sends_provider = provider

    def _queued_sends_of(self, session_id: str) -> list[dict[str, Any]]:
        if self._queued_sends_provider is None:
            return []
        return self._queued_sends_provider(session_id)

    def add_memory_card(self, session_id: str, summary: str, memory: dict[str, Any]) -> None:
        """The card of a bot's memory update, in the conversation if it is in memory."""
        session = self._sessions.get(session_id)
        if session is not None:
            session.add_memory_card(summary, memory)

    def add_item_note(self, session_id: str, summary: str, note: dict[str, Any]) -> None:
        """The note of a change on a bot's items, in the conversation if it is in memory."""
        session = self._sessions.get(session_id)
        if session is not None:
            session.add_item_note(summary, note)

    def _keep_automation_row(self, write: Callable[[sqlite3.Connection], None], what: str) -> None:
        """Save a line of the chat, so it comes back when the conversation is read again (`chat_rows`), whether or
        not the conversation is in memory. Never fails what is being shown: a line that could not be saved is
        logged and shows once. One small write, on the caller's thread: the callers of the cards are not async;
        the async one (`bot_runs`) saves in the thread of its own write and says so (`saved`)."""
        try:
            with closing(db.connect(self._db_path)) as conn, db.transaction(conn):
                write(conn)
        except Exception:
            logger.exception("Falha ao guardar a linha %s da conversa", what)

    def add_automation_note(self, session_id: str, note: dict[str, Any], text: str, *, saved: bool = False) -> bool:
        """The note of the result of a run, in the conversation if it is in memory (whether it was shown). Saved
        first, in any case, to come back when the conversation is read again (`saved`: the caller did it already,
        with `chat_rows.save_note`, in its own thread)."""
        if not saved:
            self._keep_automation_row(
                lambda conn: chat_rows.save_note(conn, session_id, note, text, int(self._clock())),
                f"{chat_rows.NOTE_ID_PREFIX}{note['runId']} ({session_id})",
            )
        session = self._sessions.get(session_id)
        if session is None:
            return False
        session.add_automation_note(note, text)
        return True

    def replace_automation_note(self, session_id: str, note: dict[str, Any], text: str) -> bool:
        """The note of a run written again in the conversation when it is in memory and already shows it (whether it
        was shown). Never adds the line, and saves nothing: the caller kept it with `chat_rows.save_note`."""
        session = self._sessions.get(session_id)
        if session is None:
            return False
        session.replace_automation_note(note, text)
        return True

    def add_automation_card(
        self, session_id: str, card_id: str, card: dict[str, Any], text: str, *, saved: bool = False,
    ) -> bool:
        """Show a persisted card in the live conversation. Save it first unless the caller already did."""
        if not saved:
            self._keep_automation_row(
                lambda conn: chat_rows.save_card(conn, session_id, card_id, card, text, int(self._clock())),
                f"{chat_rows.card_item_id(card_id)} ({session_id})",
            )
        session = self._sessions.get(session_id)
        if session is None:
            return False
        session.add_automation_card(card_id, card, text)
        return True

    async def read_final_words(self, session_id: str) -> dict[str, Any] | None:
        """What the last turn of a conversation ended with, reading the saved conversation first when it is not
        in memory (what a turn that ended while the backend was away said). None when the conversation does not
        exist or cannot be read: what it said is not known."""
        try:
            session = self.get(session_id)
            await session.ensure_history()
        except Exception:
            logger.exception("Falha ao ler o fim do turno da sessão %s", session_id)
            return None
        return session.final_words()

    def final_words(self, session_id: str) -> dict[str, Any] | None:
        """What the turn of a conversation in memory ended with (see `ActiveSession.final_words`); None when
        the conversation is not in memory: what it said cannot be read."""
        session = self._sessions.get(session_id)
        return session.final_words() if session is not None else None

    def add_warning(self, session_id: str, text: str) -> bool:
        """A warning notice in the conversation, if it is in memory (whether it was shown)."""
        session = self._sessions.get(session_id)
        if session is None:
            return False
        session.add_warning(text)
        return True

    def add_info(self, session_id: str, text: str) -> bool:
        """A plain line in the conversation, if it is in memory (whether it was shown)."""
        session = self._sessions.get(session_id)
        if session is None:
            return False
        session.add_info(text)
        return True

    def emit_session_event(self, session_id: str, type_: str, data: dict[str, Any]) -> None:
        """An event of a conversation in memory that changes none of its items."""
        session = self._sessions.get(session_id)
        if session is not None:
            session.emit_event(type_, data)

    def announce_idle(self, session_id: str) -> None:
        """Tell the listeners the conversation can take mail now (a hold on it ended)."""
        self._announce_idle(session_id)

    async def _prepare_send(self, session: ActiveSession) -> bool:
        """What comes before any send: settle writes another process made to the conversation.
        Returns whether the resumed history was modified in the last minute by another process."""
        await self._note_foreign_writes(session)
        if session.foreign_pending and session.client is not None:
            # Another process continued the conversation while the app was busy:
            # this client's view is stale and a send would fork the history.
            if session.subagents_running:
                raise ContinuedElsewhereError(CONTINUED_ELSEWHERE_TEXT)
            await session.release_for_external()
        external = False
        if not session.active:
            await session.reload_if_modified()
            await self.refresh_file_info(session)
            external = session.external_activity
        return external

    # Mail ------------------------------------------------------------------

    def on_idle(self, callback: Callable[[str], None]) -> None:
        """Call `callback(session_id)` whenever a conversation becomes idle (a turn ended with
        nothing pending, a prompt was answered after its turn, the person reopened it)."""
        self._idle_callbacks.append(callback)

    def on_real_idle(self, callback: Callable[[str], None]) -> None:
        """Call `callback(session_id)` first when the idle is a real change: a turn that worked
        ended, or the person reopened the conversation (not a failure or a close)."""
        self._turn_callbacks.append(callback)

    def _announce_idle(self, session_id: str, real: bool = False) -> None:
        for callback in list(self._turn_callbacks if real else ()):
            try:
                callback(session_id)
            except Exception:
                logger.exception("Falha ao avisar que a sessão %s está ociosa", session_id)
        for callback in list(self._idle_callbacks):
            try:
                callback(session_id)
            except Exception:
                logger.exception("Falha ao avisar que a sessão %s está ociosa", session_id)

    def set_question_denial(self, policy: Callable[[str, str], str | None]) -> None:
        """`policy(session_id, tool_name)` is the reason a session may not use AskUserQuestion or
        EnterPlanMode (it then gets a refusal carrying that text), or None to let the person be
        asked. The orchestration sets it: a worker asks its coordinator, not the person. It is
        the fallback of `set_tool_denial`, for a process already running."""
        self._question_denial = policy

    def _deny_question(self, session_id: str, tool_name: str = QUESTION_TOOL) -> str | None:
        for policy in (self._question_denial, *self._extra_question_denials):
            if policy is None:
                continue
            try:
                reason = policy(session_id, tool_name)
            except Exception:
                logger.exception("Falha ao decidir se a sessão %s pode perguntar", session_id)
                continue
            if reason is not None:
                return reason
        return None

    def set_role_provider(self, provider: Callable[[str], str | None]) -> None:
        """`provider(session_id)` is the role of a conversation in the orchestration ("worker",
        "coordinator" or None). The orchestration sets it; a worker is left out of the person's
        attention."""
        self._role_provider = provider

    def set_origin_provider(
        self,
        provider: Callable[[str, str], dict[str, Any] | None],
        snapshot: Callable[[str], Callable[[str], dict[str, Any] | None]] | None = None,
    ) -> None:
        """`provider(session_id, text)` says whether a user message of a conversation is mail of
        the orchestration (see `UserItem.origin`), or None. Read when a card is sent to it.
        `snapshot(session_id)` gives the same answer for every text of a conversation with one
        read: it is what loading a conversation from its file uses (`provider` when absent)."""
        self._origin_provider = provider
        self._origin_snapshot_provider = snapshot

    def origin_snapshot_of_session(self, session_id: str) -> Callable[[str], dict[str, Any] | None]:
        """Whether a text of the conversation is a card of the orchestration (mail): `lookup(text)` is its origin
        or None. One read answers every text of the conversation."""
        snapshot = self._origin_snapshot_provider
        if snapshot is None:
            return lambda text: self._origin_of_message(session_id, text)
        return snapshot(session_id)

    def _origin_of_message(self, session_id: str, text: str) -> dict[str, Any] | None:
        if self._origin_provider is None:
            return None
        return self._origin_provider(session_id, text)

    def set_system_prompt_provider(self, provider: Callable[[str], str | None]) -> None:
        """`provider(session_id)` is the text appended to the system prompt of a process of the
        session (the preamble of a bot), or None for none. The bots set it; it is read at every
        start, and a conversation without a project keeps its own prompt."""
        self._system_prompt_provider = provider

    def _provided_system_prompt(self, session_id: str) -> str | None:
        if self._system_prompt_provider is None:
            return None
        return self._system_prompt_provider(session_id)

    def set_turn_notes(
        self, provider: Callable[[str, bool, str | None, str | None], str | None],
        refused: Callable[[str], None] | None = None,
        accepted: Callable[[str], None] | None = None,
    ) -> None:
        """`provider(session_id, carried, automation_run_id, message_id)` is the text that goes ahead of the words of
        a message to a bot's conversation (what changed since the agent last knew), or None for
        nothing; it runs in a thread, once per message, and holds what it carried until the agent
        takes the message. `carried` is false for a message with no words of the person (mail, the
        prompt of a run); `automation_run_id` is the run the message is the prompt of, if any; `message_id` is
        the id the agent is given for the message (what the notes of results are read with).
        `accepted(session_id)` says the
        agent took the message the notes went with (what they carried is given from then on), and
        `refused(session_id)` that it did not. The bots set them."""
        self._turn_notes_provider = provider
        self._turn_notes_refused = refused
        self._turn_notes_accepted = accepted

    def _provided_turn_notes(
        self, session_id: str, carried: bool, automation_run_id: str | None = None,
        message_id: str | None = None,
    ) -> str | None:
        if self._turn_notes_provider is None:
            return None
        return self._turn_notes_provider(session_id, carried, automation_run_id, message_id)

    def _refused_turn_notes(self, session_id: str) -> None:
        if self._turn_notes_refused is not None:
            self._turn_notes_refused(session_id)

    def _accepted_turn_notes(self, session_id: str) -> None:
        if self._turn_notes_accepted is not None:
            self._turn_notes_accepted(session_id)

    def set_turn_unread(self, policy: Callable[[str, bool, bool], bool | None]) -> None:
        """`policy(session_id, failed, quiet)` says whether the turn of a bot's conversation that
        just ended leaves it unread (False: it does not; None: as for any conversation). `failed`:
        the turn ended with an error; `quiet`: its reply ended in `NO_REPLY`. The bots set it."""
        self._turn_unread_provider = policy

    def _turn_unread(self, session_id: str, failed: bool, quiet: bool) -> bool | None:
        if self._turn_unread_provider is None:
            return None
        return self._turn_unread_provider(session_id, failed, quiet)

    def set_round_provider(self, provider: Callable[[str, str | None], bool]) -> None:
        """`provider(session_id, run_id)` is whether a bot's conversation is a round (one a run of an automation
        opened) that holds nothing of a message that is not the person's (`run_id`: the run the message is of,
        if any): such a message leaves nothing unread in it. On the loop."""
        self._round_provider = provider

    def _round_of(self, session_id: str, run_id: str | None) -> bool:
        return self._round_provider is not None and self._round_provider(session_id, run_id)

    def set_mail_hold(self, hold: Callable[[str], bool]) -> None:
        """`hold(session_id)` is true while the conversation owes its person something that goes
        before the orchestration's mail (the bots: the messages waiting in their queue): the mail
        stays queued, and the conversation reads as `busy` to it."""
        self._mail_hold = hold

    def set_mail_resumes(self, resumes: Callable[[SessionRecord], bool]) -> None:
        """`resumes(record)` is true for a conversation that is never closed to mail even when the
        person finished it (the Home Chat of a bot): the mail reopens it, as a message would."""
        self._mail_resumes = resumes

    def _resumes_finished(self, record: SessionRecord) -> bool:
        if self._mail_resumes is None:
            return False
        try:
            return bool(self._mail_resumes(record))
        except Exception:
            logger.exception("Falha ao perguntar se a sessão %s retoma com o correio", record.session_id)
            return False

    async def is_finished(self, session_id: str) -> bool:
        """The conversation is finished (the person closed it); false when it is gone."""
        try:
            record = self.loaded_record(session_id) or await asyncio.to_thread(
                self.read_record, session_id
            )
        except SessionNotFoundError:
            return False
        return bool(record.finished)

    def _mail_held(self, session_id: str) -> bool:
        if self._mail_hold is None:
            return False
        try:
            return bool(self._mail_hold(session_id))
        except Exception:
            logger.exception("Falha ao perguntar se o correio da sessão %s espera", session_id)
            return False

    def set_launch_policy(
        self, policy: Callable[[sqlite3.Connection, int], dict[str, Any] | None]
    ) -> None:
        """`policy(conn, project_id)` is what a new conversation of that project is born with, as
        `{"permission_mode", "model", "effort"}` (a key that is None leaves the preference), or None
        when the project has no policy. The bots set it: their conversations follow the bot. It
        runs in the transaction that creates the conversation, on the same connection."""
        self._launch_policy = policy

    def begin_project_removal(self, project_id: int) -> None:
        """From now on `get` refuses the conversations of the project (it is being removed: a
        message that arrives meanwhile must not open a process that nobody would close). It
        counts: every `begin` needs its `end`."""
        self._removing_projects[project_id] = self._removing_projects.get(project_id, 0) + 1

    def end_project_removal(self, project_id: int) -> None:
        left = self._removing_projects.get(project_id, 0) - 1
        if left > 0:
            self._removing_projects[project_id] = left
        else:
            self._removing_projects.pop(project_id, None)

    async def apply_project_options(
        self, project_id: int, values: dict[str, Any], bot_id: str
    ) -> None:
        """The bot changed `values` (a model, an effort and/or a permission mode; None is "igual às
        conversas" resolved to nothing): the Claude conversations of the project take them. One
        with a process, or opening one, keeps what the process runs: the values are kept in the
        database for its next process (`bot_session_context.config_pending`, see
        `ActiveSession._apply_pending_bot_config`). The others are rewritten now, in memory and in
        the database. Memory is decided here, on the event loop; the database in a thread, under a
        lock per project that a conversation opening a process waits for (see
        `_project_options_settled`)."""
        if not values:
            return
        lock = self._project_options_locks.setdefault(project_id, asyncio.Lock())
        async with lock:
            await self._apply_project_options(project_id, values, bot_id)

    async def _project_options_settled(self, project_id: int) -> None:
        """Returns once no change of a bot's options is being applied to `project_id`."""
        lock = self._project_options_locks.get(project_id)
        if lock is not None and lock.locked():
            async with lock:
                pass

    async def _apply_project_options(
        self, project_id: int, values: dict[str, Any], bot_id: str
    ) -> None:
        live: set[str] = set()
        for session in list(self._sessions.values()):
            record = session.record
            if record.project_id != project_id or record.provider != providers_module.CLAUDE:
                continue
            if session.client is not None or session._connecting:
                live.add(session.session_id)
                continue
            changed = False
            for key, value in values.items():
                if getattr(record, key) != value:
                    setattr(record, key, value)
                    changed = True
            if changed:
                session.emit_updated()
        await asyncio.to_thread(
            write_project_options, self._db_path, project_id, values, bot_id, live, int(self._clock())
        )

    def add_question_denial(self, policy: Callable[[str, str], str | None]) -> None:
        """Another reason a session may not use AskUserQuestion or EnterPlanMode, besides the one
        `set_question_denial` holds: the first policy with an answer wins. The bots add theirs."""
        self._extra_question_denials.append(policy)

    def add_tool_denial(self, policy: Callable[[str], list[str]]) -> None:
        """More tools a process starts without, besides those of `set_tool_denial` (the lists
        join). The bots add theirs."""
        self._extra_tool_denials.append(policy)

    def set_bot_provider(self, provider: Callable[..., dict[str, Any] | None]) -> None:
        """`provider(session_id, project_id, record)` says which bot a conversation belongs to, as
        `{"id", "name", "mascot", "color", "home", "closed", ...}`, or None (see `describe`); `record`
        is the conversation's when the caller has it (it says whether the chat is closed). In memory:
        it runs for every conversation of every listing."""
        self._bot_provider = provider

    def bot_of(
        self, session_id: str, project_id: int, record: SessionRecord | None = None
    ) -> dict[str, Any] | None:
        if self._bot_provider is None:
            return None
        try:
            return self._bot_provider(session_id, project_id, record)
        except Exception:
            logger.exception("Falha ao ler o bot da sessão %s", session_id)
            return None

    def set_acting_provider(self, provider: Callable[[str], dict[str, Any] | None]) -> None:
        """`provider(session_id)` says which bot a worker acts for, as `{"id", "name", "mascot",
        "color", "notifications"}`, or None (see `describe`). In memory, like the bot's."""
        self._acting_provider = provider

    def acting_bot_of(self, session_id: str) -> dict[str, Any] | None:
        if self._acting_provider is None:
            return None
        try:
            return self._acting_provider(session_id)
        except Exception:
            logger.exception("Falha ao ler o bot a quem a sessão %s serve", session_id)
            return None

    def orchestration_role(self, session_id: str) -> str | None:
        if self._role_provider is None:
            return None
        try:
            return self._role_provider(session_id)
        except Exception:
            logger.exception("Falha ao ler o papel da sessão %s", session_id)
            return None

    async def announce_session(self, session_id: str) -> None:
        """`session.updated` of a session, in memory or not (its role or the like changed)."""
        await self._announce_session(session_id)

    def set_tool_denial(self, policy: Callable[[str], list[str]]) -> None:
        """`policy(session_id)` lists the tools a process of the session starts without (the
        `disallowed_tools` of the agent options). In `bypassPermissions` the CLI does not call
        `can_use_tool`, so only a tool taken away at the process cannot reach the person."""
        self._tool_denial = policy

    def set_session_policy(self, policy: Callable[[str], str | None]) -> None:
        """`policy(session_id)` says which routine of a bot a conversation is, `look` or `tidy`, or None for
        any other. The process of such a conversation starts (and is retaken) restricted: a `look` asks the
        Look around policy before every tool and loses the tools that write; a `tidy` has no tools, no MCP
        and no hooks of the settings, and the hook refuses whatever it calls. The bots set it."""
        self._session_policy = policy

    def _policy_of(self, session_id: str) -> str | None:
        policy = self._session_policy
        if policy is not None:
            return policy(session_id)
        # No policy installed (the bots are not here): the mark the conversation was born with.
        record = self.loaded_record(session_id)
        return record.background if record is not None else None

    def _deny_tools(self, session_id: str) -> list[str]:
        denied: list[str] = []
        for policy in (self._tool_denial, *self._extra_tool_denials):
            if policy is None:
                continue
            try:
                denied.extend(tool for tool in policy(session_id) if tool not in denied)
            except Exception:
                logger.exception("Falha ao decidir as ferramentas da sessão %s", session_id)
        return denied

    def relocate_new_session(self, session_id: str, project: Project, cwd: str) -> SessionRecord:
        """Move a session that has not started to `cwd`, the folder of a worktree just made for
        it. `cwd` goes through the same proof as in `create_session` (a linked worktree of the
        project, pointers agreeing both ways). Blocking: run it in a thread."""
        folder, worktree_name, worktree_path = _session_folder(project, cwd)
        session = self._sessions.get(session_id)
        if session is not None:
            session.save(cwd=folder, worktree_name=worktree_name, worktree_path=worktree_path)
            return session.record
        with closing(db.connect(self._db_path)) as conn, db.transaction(conn):
            conn.execute(
                "UPDATE sessions SET cwd = ?, worktree_name = ?, worktree_path = ?"
                " WHERE session_id = ?",
                (folder, worktree_name, worktree_path, session_id),
            )
        return self.read_record(session_id)

    async def can_resume(self, session_id: str) -> bool:
        """Whether the conversation has a history to resume (it can be reopened with `--resume`)."""
        try:
            session = self.get(session_id)
        except SessionNotFoundError:
            return False
        session.users += 1
        try:
            return await session.has_history()
        finally:
            session.users -= 1

    async def interrupt_turn(self, session_id: str) -> bool:
        """Cancel the turn the conversation is running; False when there is none (or no
        process). A conversation with a prompt pending counts as running a turn."""
        session = self._sessions.get(session_id)
        if session is None or session.client is None:
            return False
        if session.pending_turns == 0 and not session.prompts and not session._autonomous_turn:
            return False
        await session.interrupt()
        return True

    async def close_silently(self, session_id: str, *, interrupt: bool = False) -> None:
        """Close the process of a conversation and finish it (it leaves "Conversas abertas"),
        with none of what the person's "Finalizar" does: no Entrega, no summary. The conversation
        and its history stay, and the next message resumes it. The mark and the priority drop, as
        when the person finishes it. With `interrupt` the turn in progress is cancelled first."""
        session = self.get(session_id)
        session.users += 1
        try:
            if interrupt:
                await self.interrupt_turn(session_id)
            now = _now()
            session.save(
                finished=True, finished_at=now, mark=None, mark_note=None, mark_until=None,
                priority=False,
            )
            await session.close()
            session.emit_updated()
        finally:
            session.users -= 1

    def turn_live(self, session_id: str) -> bool:
        """Whether a conversation held in memory has a turn going that is alive: open, and not closed or in error.
        Reads two plain fields, so a thread may ask it while the loop works."""
        session = self._sessions.get(session_id)
        return (
            session is not None and bool(session.record.turn_open) and session.state not in ("closed", "error")
        )

    def worker_facts(self, session_id: str) -> dict[str, Any] | None:
        """What the observation of a worker needs to know about a conversation held in memory (None
        when it is not): state, error, background work, a tool or prompt that holds the turn, and
        what it said last."""
        session = self._sessions.get(session_id)
        if session is None:
            return None
        return {
            "state": session.state,
            "error": session.error,
            "error_kind": session.error_kind,
            "usage_limited": session.usage_limited,
            "resets_at": session.usage_resets_at,
            "subagents_running": session.subagents_running,
            "background_items": session.builder.background_items(),
            "tool_running": session.builder.oldest_foreground_tool() is not None,
            "prompts": bool(session.prompts),
            "last_output": session.builder.last_assistant_text(),
            "last_action": session.last_action,
            "turn_open": bool(session.record.turn_open),
            "finished": bool(session.record.finished),
        }

    def request_texts(self, session_id: str) -> Iterator[str]:
        """What was sent to a conversation held in memory, newest first (nothing when it is not)."""
        session = self._sessions.get(session_id)
        return iter(()) if session is None else session.builder.request_texts()

    def settle_interrupted(self, session_id: str) -> bool:
        """A conversation closed in the middle of a turn that someone was told about stops counting
        as interrupted, so mail may start it again. True when it changed."""
        session = self._sessions.get(session_id)
        if session is not None:
            return session.forgive_interrupted()
        with closing(db.connect(self._db_path)) as conn:
            changed = conn.execute(
                "UPDATE sessions SET turn_open = 0 WHERE session_id = ? AND turn_open = 1",
                (session_id,),
            ).rowcount
        return changed > 0

    async def mail_state(self, session_id: str, *, for_person: bool = False) -> str:
        """`parked`: finished, discarded or deleted (mail waits for the person to reopen it);
        `idle`: a card would open a turn now; `busy`: a turn, prompt or the usage limit holds it
        and a change of state will say when it ends; `soon`: a short hold that ends silently.
        Mail is also `busy` while the conversation owes its person something (`set_mail_hold`);
        `for_person` asks without that hold, as the queue of the person does."""
        try:
            record = self.loaded_record(session_id) or await asyncio.to_thread(
                self.read_record, session_id
            )
        except SessionNotFoundError:
            return "parked"
        if record.mark == "discarded" or (record.finished and not self._resumes_finished(record)):
            return "parked"
        if not for_person and self._mail_held(session_id):
            return "busy"
        if self._cli_running(session_id):
            return "soon"
        session = self._sessions.get(session_id)
        if session is None:
            return "busy" if record.turn_open else "idle"
        return {None: "idle", "soon": "soon"}.get(session.mail_wait(), "busy")

    async def send_mail(
        self, session_id: str, text: str, *, operation_id: str,
        images: list[dict[str, Any]] | None = None,
    ) -> str:
        """Hand a card of orchestration mail to a conversation, as a message of its own.

        `started`: the conversation was idle (or closed with no turn open; it resumes) and the
        card opened a turn through the normal send. `queued`: a turn, a prompt or an error holds
        it, so nothing was sent: the mail never joins the turn in progress. `parked`: discarded or
        deleted, or finished, which the mail does not reopen, except the current Home Chat of a
        bot: finished by the person, it still takes the mail, which reopens it (SPEC 8.1).
        Repeating an `operation_id` that started sends nothing again.
        """
        if operation_id in self._mail_done:
            return "started"
        if await self.mail_state(session_id) == "parked":
            return "parked"
        if self._mail_held(session_id):
            return "queued"
        try:
            session = self.get(session_id)
        except SessionNotFoundError:
            return "parked"
        session.users += 1
        try:
            if self._cli_running(session_id):
                return "queued"
            await self._prepare_send(session)
            return await session.send_mail(
                text, images, operation_id, self._mail_done,
                resume_finished=lambda: self._resumes_finished(session.record),
            )
        except SessionError as error:
            logger.warning("Correio para a sessão %s não saiu: %s", session_id, error)
            return "queued"
        finally:
            session.users -= 1

    async def _note_foreign_writes(self, session: ActiveSession) -> None:
        """Read the end of the session's file, as the watcher's first pass does, and
        remember replies another process wrote that no watcher pass judged (the write
        happened with the backend down, or a pass was lost). Only for an idle session,
        where the stream has delivered every uuid the process emitted. Never fails the
        send."""
        if (
            session.record.provider != providers_module.CLAUDE
            or session.client is None
            or session.state != "idle"
        ):
            # Not idle: an app turn or prompt may have its own reply in the file before
            # the stream delivers it (the watcher covers that case).
            return
        try:
            path = await asyncio.to_thread(
                self._session_file, session.session_id, session.record.history_directory
            )
            if path is None:
                return
            try:
                lines, _ = await asyncio.to_thread(read_new_lines, path, None)
            except OSError:
                return  # missing or unreadable: nothing to judge
            session.foreign_candidates |= foreign_reply_uuids(
                lines, session.own_uuids, session.client_since
            )
        except Exception:
            logger.exception(
                "Falha ao checar escrita de outro processo na sessão %s", session.session_id
            )

    async def refresh_file_info(self, session: ActiveSession) -> None:
        """Read the history file's mtime (one `stat`) for a session not active in the app."""
        if session.active:
            return
        current = await session._current_mtime()
        if current is None:
            return
        modified = int(current)
        if modified != session.record.file_modified_at:
            session.save(file_modified_at=modified)

    async def transcript_edits(self, session_id: str) -> list[dict[str, Any]]:
        """Every edit tool call in the session's whole transcript (name, path, counts)."""
        session = self.get(session_id)
        try:
            return await asyncio.to_thread(self._read_edits, session_id, session.record.history_directory)
        except Exception:
            logger.exception("Falha ao ler as edições da sessão %s", session_id)
            return []

    def reconcile_label_ids(self) -> None:
        """Make the in-memory labels match the database after `sessions` rows went away.

        Removing a project or a conversation whose file vanished deletes `session_labels`
        by cascade, behind this cache's back. Sessions whose labels changed are announced
        (when they still exist), so no screen keeps a label nobody applied.
        """
        try:
            with closing(db.connect(self._db_path)) as conn:
                fresh = labels.session_label_ids(conn)
        except sqlite3.Error:
            logger.exception("Falha ao ler as etiquetas das sessões")
            return
        stale = self._label_ids
        self._label_ids = fresh
        outside = []
        for session_id in stale.keys() | fresh.keys():
            if stale.get(session_id) == fresh.get(session_id):
                continue
            session = self._sessions.get(session_id)
            if session is None:
                outside.append(session_id)
            else:
                session.emit_updated()
        if outside:
            marks = ", ".join("?" * len(outside))
            with closing(db.connect(self._db_path)) as conn:
                rows = conn.execute(
                    f"SELECT {_COLUMNS} FROM sessions WHERE session_id IN ({marks})", outside
                ).fetchall()
            for row in rows:
                self._publish_closed_update(_record(row))

    def refresh_records(self, session_ids: set[str]) -> None:
        """Reload records changed by the history sync for sessions kept in memory."""
        # Only a session that has labels can leave a stale cache behind when its row goes.
        if not session_ids.isdisjoint(self._label_ids):
            self.reconcile_label_ids()
        cached = [self._sessions[sid] for sid in session_ids if sid in self._sessions]
        if not cached:
            return
        with closing(db.connect(self._db_path)) as conn:
            for session in cached:
                row = conn.execute(
                    f"SELECT {_COLUMNS} FROM sessions WHERE session_id = ?",
                    (session.session_id,),
                ).fetchone()
                if row is None:
                    continue
                fresh = _record(row)
                if fresh != session.record:
                    session.record = fresh
                    session.emit_updated()

    def remove_group(self, group_id: int) -> groups.Group:
        """Delete a group; its sessions become loose, and each gets a `session.updated`."""
        with closing(db.connect(self._db_path)) as conn:
            group, released = groups.delete_group(conn, group_id)
        self.announce_group_released(released)
        return group

    def announce_group_released(self, session_ids: list[str]) -> None:
        """Announce sessions whose group is gone (the database already dropped it).

        Loaded sessions drop it in memory; the others are read back and announced as closed."""
        outside = []
        for session_id in session_ids:
            session = self._sessions.get(session_id)
            if session is None:
                outside.append(session_id)
                continue
            session.record.group_id = None
            session.emit_updated()
        if outside:
            marks = ", ".join("?" * len(outside))
            with closing(db.connect(self._db_path)) as conn:
                rows = conn.execute(
                    f"SELECT {_COLUMNS} FROM sessions WHERE session_id IN ({marks})", outside
                ).fetchall()
            for row in rows:
                self._publish_closed_update(_record(row))

    async def set_labels(self, session_id: str, label_ids: list[int]) -> dict[str, Any]:
        """Make `label_ids` the labels of the session and announce it."""
        session = self.get(session_id)
        try:
            with closing(db.connect(self._db_path)) as conn:
                final = labels.set_session_labels(conn, session_id, label_ids)
        except sqlite3.IntegrityError as exc:
            # The session was deleted between the check above and the write.
            raise SessionNotFoundError("Sessão não encontrada.") from exc
        if final:
            self._label_ids[session_id] = final
        else:
            self._label_ids.pop(session_id, None)
        session.emit_updated()
        return session.summary()

    def remove_label(self, label_id: int) -> labels.Label:
        """Delete a label; every session that had it is announced without it."""
        with closing(db.connect(self._db_path)) as conn:
            label, released = labels.delete_label(conn, label_id)
        outside = []
        for session_id in released:
            remaining = [i for i in self._label_ids.get(session_id, []) if i != label_id]
            if remaining:
                self._label_ids[session_id] = remaining
            else:
                self._label_ids.pop(session_id, None)
            session = self._sessions.get(session_id)
            if session is None:
                outside.append(session_id)
            else:
                session.emit_updated()
        if outside:
            marks = ", ".join("?" * len(outside))
            with closing(db.connect(self._db_path)) as conn:
                rows = conn.execute(
                    f"SELECT {_COLUMNS} FROM sessions WHERE session_id IN ({marks})", outside
                ).fetchall()
            for row in rows:
                self._publish_closed_update(_record(row))
        return label

    def search(self, query: str, limit: int = 50) -> list[dict[str, Any]]:
        """Sessions whose title, summary, first prompt, group name or label slug contain `query`,
        then those whose messages do (with a `match` snippet), ignoring case and accents. Includes
        finished ones, not discarded ones; each group newest first, `limit` for both together."""
        needle = _strip_accents(" ".join(query.split()))
        if not needle:
            return []
        with closing(db.connect(self._db_path)) as conn:
            group_names = {group.id: group.name for group in groups.list_groups(conn)}
            label_slugs = {label.id: label.slug for label in labels.list_labels(conn)}
        by_content: dict[str, int] = {}
        if self._text_index is not None:
            try:
                by_content = self._text_index.matching(query)
            except Exception:
                # No message text in the log: only that the index failed.
                logger.exception("Falha ao procurar no conteúdo das conversas")
        by_metadata: list[dict[str, Any]] = []
        by_text: list[dict[str, Any]] = []
        for item in self.list_sessions():
            if item.get("mark") == "discarded":
                continue
            haystack = " ".join(
                [item.get(key) or "" for key in ("title", "summary", "first_prompt")]
                + [group_names.get(item.get("group_id"), "")]
                + [label_slugs.get(label_id, "") for label_id in item.get("label_ids", [])]
            )
            if needle in _strip_accents(haystack):
                by_metadata.append(item)
            elif item["session_id"] in by_content:
                by_text.append(item)
        result = [*by_metadata, *by_text][:limit]
        for item in result:
            rowid = by_content.get(item["session_id"])
            if rowid is None or self._text_index is None:
                continue
            try:
                match = self._text_index.match_for(query, rowid)
            except Exception:
                logger.exception("Falha ao montar o trecho da sessão %s", item["session_id"])
                continue
            if match is not None:
                item["match"] = asdict(match)
        return result

    def hidden_counts(self) -> dict[int, int]:
        """Per project, sessions finished by inactivity (not marked finished)."""
        counts: dict[int, int] = {}
        for item in self.list_sessions():
            if item["display_state"] == "finished" and not item["finished"]:
                counts[item["project_id"]] = counts.get(item["project_id"], 0) + 1
        return counts

    # Descriptions ------------------------------------------------------------

    def finished_after(self) -> float:
        """Seconds without activity after which a session counts as finished.

        `preferences.finished_after_days` in `app_state` overrides the default.
        """
        days = self._finished_after_days
        with closing(db.connect(self._db_path)) as conn:
            row = conn.execute("SELECT value FROM app_state WHERE key = 'preferences'").fetchone()
        if row is not None:
            try:
                value = json.loads(row["value"]).get("finished_after_days")
            except (ValueError, AttributeError):
                value = None
            if isinstance(value, int | float) and not isinstance(value, bool) and value > 0:
                days = float(value)
        return days * DAY_SECONDS

    async def _history_context(self, session: ActiveSession) -> dict[str, Any] | None:
        """Context of a session from its last assistant message in the history file.

        The file is read in a thread, once per modification of the history file
        (`file_modified_at`, bounded cache); a session whose file is not indexed
        yet is read every time. Only the snapshot calls this: listings, search
        and events never read history files.
        """
        record = session.record
        key = record.file_modified_at
        cached = self._history_contexts.get(record.session_id)
        if key is not None and cached is not None and cached[0] == key:
            self._history_contexts.move_to_end(record.session_id)
            found = cached[1]
        else:
            try:
                found = await asyncio.to_thread(self._read_context, record.session_id, record.history_directory)
            except Exception:
                logger.exception("Falha ao ler o contexto da sessão %s", record.session_id)
                found = None
            if key is not None:
                self._history_contexts[record.session_id] = (key, found)
                self._history_contexts.move_to_end(record.session_id)
                while len(self._history_contexts) > CONTEXT_CACHE_SIZE:
                    self._history_contexts.popitem(last=False)
        if found is None:
            return None
        return context_from_usage(
            found["used_tokens"], record.model, session.model_resolved, found.get("model")
        )

    def _extras(
        self, record: SessionRecord, active: ActiveSession | None = None
    ) -> dict[str, Any]:
        """In-memory fields of a session (context, pending prompt, last action, plan
        progress, CLI turn signal), for `describe`."""
        plan = self.plan_summary(record)
        cli_running = self._cli_running(record.session_id)
        short, plan_done = self._digest_briefs.get(record.session_id, (None, False))
        verdict, checked_at = self._closure_briefs.get(record.session_id, (None, None))
        if record.finished or checked_at is None or record.last_activity_at > checked_at:
            verdict = None
        role = self.orchestration_role(record.session_id)
        bot = self.bot_of(record.session_id, record.project_id, record)
        # A worker of a bot is no chat of the bot: it only says whom it acts for.
        acting = None if bot is not None else self.acting_bot_of(record.session_id)
        if active is None:
            return {"context": None, "pending_permission": None, "last_action": None,
                    "pending_kind": None, "plan": plan, "cli_running": cli_running,
                    "digest_short": short, "plan_done": plan_done,
                    "closure_verdict": verdict, "subagents_running": False,
                    "label_ids": self._label_ids.get(record.session_id, []),
                    "orchestration_role": role, "bot": bot, "acting_for_bot": acting}
        return {
            "orchestration_role": role,
            "bot": bot,
            "acting_for_bot": acting,
            "model_switch": active.model_switch,
            "context": active.context,
            "pending_permission": active.pending_permission,
            "last_action": active.last_action,
            "pending_kind": active.pending_kind,
            "plan": plan,
            "cli_running": cli_running,
            "digest_short": short,
            "plan_done": plan_done,
            "closure_verdict": verdict,
            "subagents_running": active.subagents_running,
            "label_ids": self._label_ids.get(record.session_id, []),
            "remote_state": active.remote_state,
            "remote_url": active.remote_url,
            "remote_error": active.remote_error,
            "cron_hint": active.cron_hint,
            "last_turn_failed": active.builder.last_turn_failed,
            "background_items": active.builder.background_items(),
            "long_tool": active.long_tool(),
            "stalled_since": active.stalled_since(),
        }

    def _load_digest_briefs(self) -> None:
        try:
            with closing(db.connect(self._db_path)) as conn:
                self._digest_briefs = digest_store.briefs(conn)
                self._closure_briefs = closure_briefs(conn)
        except sqlite3.Error:
            logger.exception("Falha ao ler os resumos do agente")

    def _load_label_ids(self) -> None:
        try:
            with closing(db.connect(self._db_path)) as conn:
                self._label_ids = labels.session_label_ids(conn)
        except sqlite3.Error:
            logger.exception("Falha ao ler as etiquetas das sessões")

    async def set_digest_brief(self, session_id: str, short: str | None, plan_done: bool) -> None:
        """The digest agent wrote a new summary: show its sentence and seal in the lists."""
        brief = (short, plan_done)
        if self._digest_briefs.get(session_id) == brief:
            return
        self._digest_briefs[session_id] = brief
        await self._announce_session(session_id)

    async def set_closure_brief(
        self, session_id: str, verdict: str | None, checked_at: int | None
    ) -> None:
        """The digest agent checked the session: show its closure verdict in the lists."""
        brief = (verdict, checked_at)
        if self._closure_briefs.get(session_id) == brief:
            return
        self._closure_briefs[session_id] = brief
        await self._announce_session(session_id)

    def _describe_active(self, session: ActiveSession) -> dict[str, Any]:
        return describe(
            session.record, session.state, session.error, session.seq,
            finished_after=self.finished_after(), effort_pending=session.effort_pending,
            model_resolved=session.model_resolved, **self._extras(session.record, session),
        )

    def describe_record(self, record: SessionRecord) -> dict[str, Any]:
        """A session without an active client (e.g. just created)."""
        return describe(
            record, "closed", None, 0, finished_after=self.finished_after(),
            **self._extras(record),
        )

    def summary(self, session_id: str) -> dict[str, Any]:
        return self.get(session_id).summary()

    def list_for_project(self, project_id: int) -> list[SessionSummary]:
        with closing(db.connect(self._db_path)) as conn:
            rows = conn.execute(
                f"SELECT {_COLUMNS} FROM sessions WHERE project_id = ? AND {db.NOT_BACKGROUND}"
                " ORDER BY last_activity_at DESC, created_at DESC",
                (project_id,),
            ).fetchall()
        summaries = []
        for row in rows:
            active = self._sessions.get(row["session_id"])
            if active is not None:
                summaries.append(SessionSummary(active.record, active.state, active.error))
            else:
                summaries.append(SessionSummary(_record(row), "closed", None))
        return summaries

    def list_sessions(
        self,
        *,
        project_id: int | None = None,
        display_state: str | None = None,
    ) -> list[dict[str, Any]]:
        """Sessions of every project (or one), newest activity first, with the current seq. The conversations of
        a Look around and of a tidy-up are not here (`db.NOT_BACKGROUND`); they open by their id.

        The context is only the in-memory value of active sessions: no history file is read.
        """
        try:
            self.wake_marks()
        except Exception:
            logger.exception("Falha ao acordar sessões em espera")
        query = f"SELECT {_COLUMNS} FROM sessions WHERE {db.NOT_BACKGROUND}"
        params: tuple[Any, ...] = ()
        if project_id is not None:
            query += " AND project_id = ?"
            params = (project_id,)
        query += " ORDER BY last_activity_at DESC, created_at DESC"
        with closing(db.connect(self._db_path)) as conn:
            rows = conn.execute(query, params).fetchall()
        return self.describe_rows(rows, finished_after=self.finished_after(), display_state=display_state)

    @staticmethod
    def read_rows(conn: sqlite3.Connection, project_ids: Collection[int]) -> list[sqlite3.Row]:
        """The sessions of these projects (not the background ones), newest activity first, as
        `describe_rows` takes them.
        Blocking: run it in a thread, on the caller's connection."""
        ids = list(project_ids)
        if not ids:
            return []
        return conn.execute(
            f"SELECT {_COLUMNS} FROM sessions WHERE project_id IN ({','.join('?' * len(ids))})"
            f" AND {db.NOT_BACKGROUND} ORDER BY last_activity_at DESC, created_at DESC",
            ids,
        ).fetchall()

    def describe_rows(
        self, rows: Iterable[sqlite3.Row], *, finished_after: float, display_state: str | None = None
    ) -> list[dict[str, Any]]:
        """The summaries of rows read from `sessions`: from memory for a session that is loaded (it may
        be ahead of the database), from the row otherwise. Reads nothing from the database."""
        now = time.time()
        result = []
        for row in rows:
            active = self._sessions.get(row["session_id"])
            if active is not None:
                item = describe(
                    active.record, active.state, active.error, active.seq,
                    finished_after=finished_after, now=now,
                    effort_pending=active.effort_pending,
                    model_resolved=active.model_resolved,
                    **self._extras(active.record, active),
                )
            else:
                record = _record(row)
                item = describe(record, "closed", None, 0,
                                finished_after=finished_after, now=now,
                                **self._extras(record))
            if display_state is None or item["display_state"] == display_state:
                result.append(item)
        return result

    def pending_prompt(self, session_id: str) -> tuple[str, str] | None:
        """The oldest prompt a loaded session waits on, as `(kind, tool_name)` with kind `tool`,
        `question` or `plan`; None when it waits on nothing. Memory only: for the event loop."""
        session = self._sessions.get(session_id)
        if session is None:
            return None
        for prompt in session.prompts.values():
            return prompt.kind, prompt.tool_name
        return None

    def loaded_prompts(self, session_id: str) -> list[dict[str, Any]]:
        """Every prompt a loaded session waits on, as the `prompts` of its state, oldest first; empty
        when it is not held in memory. Memory only: for the event loop."""
        session = self._sessions.get(session_id)
        return [prompt.to_dict() for prompt in session.prompts.values()] if session is not None else []

    # Plans -------------------------------------------------------------------

    def project_roots(self) -> list[Path]:
        """Folders of the registered projects."""
        with closing(db.connect(self._db_path)) as conn:
            return registered_project_roots(conn)

    def plan_summary(self, record: SessionRecord) -> dict[str, Any] | None:
        """Last known progress of the record's plan. Memory only: never reads a file."""
        if not record.plan_path:
            return None
        return self._plan_progress.get(record.plan_path)

    async def refresh_plan(self, session_id: str) -> bool:
        """Reread the session's plan (the file only when it changed) and announce a
        new progress. Returns whether the progress changed."""
        try:
            record = self.get(session_id).record
        except SessionNotFoundError:
            return False
        if not record.plan_path:
            return False
        return await self._refresh_plan_path(record.plan_path)

    async def _refresh_plan_path(self, path: str) -> bool:
        """Reread a plan file (only when it changed) and announce a new progress."""
        # One refresh per plan at a time: a read that started earlier must not
        # publish its older summary after a later one.
        async with self._plan_locks.setdefault(path, asyncio.Lock()):
            progress = await asyncio.to_thread(self.plan_cache.read, Path(path))
            summary = progress.summary(path) if progress is not None else None
            if path in self._plan_progress and self._plan_progress[path] == summary:
                return False
            self._plan_progress[path] = summary
        await self._emit_plan_change(path)
        return True

    async def _emit_plan_change(self, path: str) -> None:
        """`session.updated` for every unfinished session linked to this plan: the ones in
        memory and, from the database, the ones that are not."""
        for session in list(self._sessions.values()):
            if session.record.plan_path == path:
                session.emit_updated()
        rows = await asyncio.to_thread(self._unfinished_rows_for_plan, path)
        for row in rows:
            if row["session_id"] not in self._sessions:
                self._publish_closed_update(_record(row))

    def _unfinished_rows_for_plan(self, path: str) -> list[sqlite3.Row]:
        with closing(db.connect(self._db_path)) as conn:
            return conn.execute(
                f"SELECT {_COLUMNS} FROM sessions WHERE plan_path = ? AND finished = 0", (path,)
            ).fetchall()

    def link_plan(
        self, session_id: str, path: str, *, source: Literal["auto", "manual"]
    ) -> bool:
        """Link a session to a plan file. The path must be a plan of a registered
        project. The automatic source never replaces a `manual` or `off` link.
        Returns whether the link changed."""
        if not Path(path).is_absolute():
            return False  # a relative path would resolve against the server's directory
        session = self.get(session_id)
        record = session.record
        if source == "auto" and record.plan_link in ("manual", "off"):
            return False
        resolved = is_plan_path(path, self.project_roots())
        if resolved is None:
            return False
        if record.plan_path == str(resolved) and record.plan_link == source:
            return False
        session.save(plan_path=str(resolved), plan_link=source)
        session.emit_updated()
        return True

    def unlink_plan(self, session_id: str) -> None:
        """Turn the plan off: no plan and no automatic link."""
        session = self.get(session_id)
        session.save(plan_path=None, plan_link="off")
        session.emit_updated()

    def auto_plan(self, session_id: str) -> None:
        """Back to the automatic link, keeping the current plan if any."""
        session = self.get(session_id)
        session.save(plan_link="auto")
        session.emit_updated()

    # Changes -----------------------------------------------------------------

    async def update(
        self,
        session_id: str,
        *,
        finished: bool | None = None,
        title: str | None = None,
        model: str | None = None,
        effort: str | None = None,
        permission_mode: str | None = None,
        confirm_bypass: bool = False,
        group_id: int | None | EllipsisType = ...,
        mark: str | None | EllipsisType = ...,
        mark_note: str | None | EllipsisType = ...,
        mark_until: int | None | EllipsisType = ...,
        priority: bool | None = None,
        remote_control: bool | None = None,
    ) -> dict[str, Any]:
        """Finish, reopen, rename or change options (model, effort, permission mode).

        `group_id` moves the session to a group (of any project); `None` takes it out,
        `...` keeps it. Finishing closes the client immediately; a later send resumes it.
        `bypassPermissions` needs `confirm_bypass`. Emits `session.updated` when
        something changed, and `session.options` when an option changed. `mark`,
        `mark_note` and `mark_until` follow `resolve_mark`; finishing drops them and the
        priority, and marking a finished session reopens it. `remote_control` turns Remote
        Control on or off (`RemoteControlUnavailable` for a finished session that stays so).
        """
        session = self.get(session_id)
        if remote_control and (finished is True or (session.record.finished and finished is not False)):
            raise RemoteControlUnavailable(REMOTE_UNAVAILABLE_TEXT)
        if group_id is not ... and group_id is not None:
            with closing(db.connect(self._db_path)) as conn:
                groups.get_group(conn, group_id)
        efforts = provider_efforts(session.record.provider)
        if session.record.provider == providers_module.CODEX:
            efforts = (*efforts, DEFAULT_MODEL_VALUE)
        if effort is not None and effort not in efforts:
            raise InvalidDecisionError("Nível de raciocínio inválido.")
        if model is not None and not MODEL_PATTERN.match(model):
            raise InvalidDecisionError("Modelo inválido.")
        if permission_mode is not None and permission_mode not in PERMISSION_MODES:
            raise InvalidDecisionError("Modo de permissão inválido.")
        if (
            permission_mode == "bypassPermissions"
            and not confirm_bypass
            and session.record.permission_mode != "bypassPermissions"
        ):
            raise BypassNotConfirmedError(
                "Confirme que quer rodar sem perguntas antes de ativar este modo."
            )
        mark_changes = resolve_mark(
            session.record, mark=mark, mark_note=mark_note, mark_until=mark_until, now=_now()
        )
        options_changed = await session.set_options(
            model=model, effort=effort, permission_mode=permission_mode
        )
        changes: dict[str, Any] = {}
        if finished is not None and finished != session.record.finished:
            changes["finished"] = finished
        if finished is False and session.summary()["display_state"] == "finished":
            # Finished by inactivity: fresh activity brings it back.
            changes["finished"] = False
            changes["last_activity_at"] = _now()
        if title is not None:
            title = title.strip()
            if title and title != session.record.title:
                changes["title"] = title
                changes["title_custom"] = True
            elif (
                title and session.record.provider == providers_module.CODEX
                and not session.record.title_custom
            ):
                changes["title_custom"] = True
        if group_id is not ... and group_id != session.record.group_id:
            changes["group_id"] = group_id
        changes.update(mark_changes)
        if (
            "mark" in mark_changes
            and mark_changes["mark"] is None
            and finished is not True
            and _now() - session.record.last_activity_at > self.finished_after()
        ):
            # Taking off a long-standing mark must not finish the session by inactivity on the spot.
            changes["last_activity_at"] = _now()
        if priority is not None and priority != session.record.priority:
            changes["priority"] = priority
        if finished is True:
            # Finishing (even a session already finished) drops the mark and the priority.
            changes.update(mark=None, mark_note=None, mark_until=None, priority=False)
        elif (changes.get("mark") not in (None, "discarded") or changes.get("priority")) and finished is not True:
            # Marking a finished session reopens it, like "Reabrir". Discarding does not: it only hides.
            if session.record.finished:
                changes["finished"] = False
            if session.summary()["display_state"] == "finished":
                changes["last_activity_at"] = _now()
        if "finished" in changes:
            changes["finished_at"] = _now() if changes["finished"] else None
        if not changes:
            remote_changed = remote_control is not None and await session.set_remote_control(
                remote_control
            )
            if options_changed or remote_changed:
                session.emit_updated()
            return session.summary()
        try:
            session.save(**changes)
        except sqlite3.IntegrityError as exc:
            # The group was removed between the check and the write.
            raise groups.GroupNotFoundError("Agrupador não encontrado.") from exc
        if changes.get("finished") is True and self._on_finished is not None:
            # "Entregas": each open-to-finished passage becomes a delivery record.
            try:
                self._on_finished(session_id, changes["finished_at"])
            except Exception:
                logger.exception("Falha ao registrar a entrega da sessão %s", session_id)
        if "title" in changes:
            if session.record.provider != providers_module.CLAUDE:
                # Providers without an SDK transcript keep the title in the app.
                pass
            elif await session.has_history():
                try:
                    await asyncio.to_thread(
                        self._rename_session, session_id, changes["title"], session.record.history_directory
                    )
                except Exception:
                    logger.exception("Falha ao renomear a sessão %s no SDK", session_id)
                    session.save(rename_pending=True)
                else:
                    if session.record.rename_pending:
                        session.save(rename_pending=False)
            else:
                # No conversation on disk yet: applied after the first turn.
                session.save(rename_pending=True)
        if finished is True or changes.get("mark") == "discarded":
            # Only finishing or discarding ends it (inactivity and "Em espera" do not).
            remote_control = False
        if remote_control is not None:
            # After the changes above: reopening and turning it on can come together.
            await session.set_remote_control(remote_control)
        if "mark" in changes:
            # A discarded session is closed for real once the grace is over (close_discarded).
            if changes["mark"] == "discarded":
                self._discarded_at[session_id] = time.monotonic()
            else:
                self._discarded_at.pop(session_id, None)
        if finished is True:
            await session.close()
        session.emit_updated()
        if finished is not True and (
            changes.get("finished") is False
            or ("mark" in changes and changes["mark"] != "discarded")
        ):
            # Mail parked while it was finished or discarded can go out now.
            self._announce_idle(session_id, real=True)
        return session.summary()

    async def mark_seen(self, session_id: str) -> dict[str, Any]:
        session = self.get(session_id)
        session.viewed_at = time.monotonic()
        session.save(last_seen_at=max(_now(), session.record.last_activity_at))
        session.emit_updated()
        return session.summary()

    async def mark_unread(self, session_id: str) -> dict[str, Any]:
        """Show the session as unread again: seen just before its last activity."""
        session = self.get(session_id)
        session.save(last_seen_at=max(0, session.record.last_activity_at - 1))
        session.emit_updated()
        return session.summary()

    async def mark_seen_many(self, session_ids: list[str]) -> int:
        """Mark each known session as seen (one `session.updated` each); unknown ids are skipped.

        One transaction in a worker thread, so a failure writes nothing and the
        event loop is not held by up to hundreds of updates.
        """
        now = _now()
        unique = list(dict.fromkeys(session_ids))
        # Memory may be ahead of the database (activity not yet saved): honour it too.
        marks = [
            (session_id, max(now, self._sessions[session_id].record.last_activity_at)
             if session_id in self._sessions else now)
            for session_id in unique
        ]
        # The thread hands back the value it really wrote per session, so memory
        # ends up equal to the database even if a `_touch()` ran meanwhile.
        write = asyncio.ensure_future(asyncio.to_thread(self._write_seen, marks))
        try:
            written = await asyncio.shield(write)
        except asyncio.CancelledError:
            # The transaction may still commit after the caller is gone (shutdown,
            # client disconnect): apply memory and events when the thread finishes,
            # without holding the cancellation back.
            write.add_done_callback(self._apply_seen_after_cancel)
            raise
        self._apply_seen(written)
        return len(written)

    def _apply_seen_after_cancel(self, write: "asyncio.Future[dict[str, int]]") -> None:
        if write.cancelled() or write.exception() is not None:
            return  # nothing committed (or the error was already the caller's to see)
        self._apply_seen(write.result())

    def _apply_seen(self, written: dict[str, int]) -> None:
        for session_id, seen_at in written.items():
            try:
                session = self.get(session_id)
            except SessionNotFoundError:
                continue  # removed while writing
            session.record.last_seen_at = seen_at
            session.emit_updated()

    def _write_seen(self, marks: list[tuple[str, int]]) -> dict[str, int]:
        """Set `last_seen_at` of every existing session in one transaction.

        Returns the value written per session found (`MAX(mark, last_activity_at)`
        as the database computed it).
        """
        written: dict[str, int] = {}
        with closing(db.connect(self._db_path)) as conn, db.transaction(conn):
            for session_id, mark in marks:
                row = conn.execute(
                    "UPDATE sessions SET last_seen_at = MAX(?, last_activity_at)"
                    " WHERE session_id = ? RETURNING last_seen_at",
                    (mark, session_id),
                ).fetchone()
                if row is not None:
                    written[session_id] = row[0]
        return written

    # Closing -----------------------------------------------------------------

    async def close_project(self, project_id: int) -> None:
        """Close and forget every active session of a project being removed."""
        targets = [
            (session_id, session) for session_id, session in list(self._sessions.items())
            if session.record.project_id == project_id
        ]
        for _session_id, session in targets:
            await session.close(final=True)
        # A send still connecting would otherwise leave its process behind.
        # One deadline for the whole project, the sessions waited in parallel.
        waits = [asyncio.create_task(session.wait_settled()) for _, session in targets]
        if waits:
            _done, pending = await asyncio.wait(waits, timeout=PROJECT_CLOSE_WAIT)
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.wait(pending)
                logger.warning(
                    "%d sessão(ões) ainda conectando ao remover o projeto %s",
                    len(pending), project_id,
                )
        for session_id, _session in targets:
            self._sessions.pop(session_id, None)

    def wake_marks(self, now: int | None = None) -> list[str]:
        """Sessions on hold whose wake time came: drop the mark, count the wake as fresh
        activity (unread, back in the queue) and announce each one. Returns their ids."""
        now = _now() if now is None else now
        with closing(db.connect(self._db_path)) as conn:
            rows = conn.execute(
                "SELECT session_id FROM sessions"
                " WHERE mark = 'on_hold' AND mark_until IS NOT NULL AND mark_until <= ?"
                " ORDER BY mark_until",
                (now,),
            ).fetchall()
        woken: list[str] = []
        for row in rows:
            # One session failing must not hold back the ones after it (the sweep retries every minute).
            try:
                session = self.get(row["session_id"])
                record = session.record
                if record.mark != "on_hold" or record.mark_until is None or record.mark_until > now:
                    continue
                session.save(
                    mark=None, mark_until=None, last_activity_at=max(record.last_activity_at, now)
                )
                session.emit_updated()
            except SessionNotFoundError:
                continue
            except Exception:
                logger.exception("Falha ao acordar a sessão %s", row["session_id"])
                continue
            woken.append(record.session_id)
        return woken

    async def close_idle(self) -> None:
        """Close clients idle longer than the timeout. They resume on the next message."""
        now = time.monotonic()
        for session in list(self._sessions.values()):
            # A subagent that outlived its limit has its card stopped and stops counting:
            # tell the clients, so the session stops showing as running.
            session.sync_subagents()
            session.sync_attention()
            if session.foreign_pending and session.idle_client_only:
                await session.release_for_external()
                continue
            if (
                session.state == "idle"
                and not session.busy
                and not session.subagents_running
                # A cron (CronCreate, ScheduleWakeup, /loop) dies with the process.
                and not session.has_crons
                and session.idle_since is not None
                and now - session.idle_since >= self._idle_timeout
                # Closing would end the access from the phone while the user is away.
                and not session.record.remote_control
            ):
                logger.info("Sessão %s ociosa; fechando o cliente", session.session_id)
                await session.close()
        self.forget_closed()

    def usage_hold_seconds(self, session_id: str) -> float | None:
        """How long the usage limit still holds a conversation in memory for the prompts of runs (None: not
        held, or not in memory)."""
        session = self._sessions.get(session_id)
        return None if session is None else session.usage_hold_seconds()

    async def release_if_unwatched(self, session_id: str, since: float) -> bool:
        """Let go of the process of a conversation that is doing nothing and that no screen has looked at
        since `since` (monotonic time; a screen showing the conversation marks it seen as it changes): it
        is resumed by the next message. The conversation stays as it is. Like the idle sweep, it leaves
        alone one with background work, a cron, Remote Control or a message on its way. True when it closed."""
        session = self._sessions.get(session_id)
        if (
            session is None
            or session.client is None
            or not session.idle_client_only
            or session.sending_message
            or session.has_crons
            or session.record.remote_control
            or (session.viewed_at is not None and session.viewed_at >= since)
        ):
            return False
        logger.info("Sessão %s sem ninguém olhando no fim do turno; fechando o cliente", session_id)
        await session.close()
        return True

    async def close_discarded(self) -> None:
        """Close the sessions discarded longer than the grace: the client (turn, subagents
        and background work with it) and the terminal. Unlike the idle sweep it does not
        wait for the session to stop. One still discarded is checked first (a message takes
        the mark off); one busy with a message, send or connect is tried again at the next
        sweep."""
        now = time.monotonic()
        for session_id, session in self._sessions.items():
            if (
                session.record.mark == "discarded"
                and session.state != "closed"
                and session_id not in self._discarded_at
            ):
                # Discarded before a backend restart: the grace starts again now.
                self._discarded_at[session_id] = now
        for session_id, since in list(self._discarded_at.items()):
            if now - since < self._discard_grace:
                continue
            session = self._sessions.get(session_id)
            try:
                mark = session.record.mark if session is not None else self.find_record(
                    session_id
                ).mark
            except SessionNotFoundError:
                mark = None
            if mark != "discarded":
                self._discarded_at.pop(session_id, None)
                continue
            if session is not None and (session.busy or session.sending_message):
                continue
            self._discarded_at.pop(session_id, None)
            logger.info("Sessão %s descartada há mais de %ss; fechando", session_id,
                        int(self._discard_grace))
            if session is not None and session.state != "closed":
                await session.close()
                if session.record.mark != "discarded":
                    continue  # a message took the mark off during the close: keep the terminal
            if self._close_terminal is not None:
                try:
                    await self._close_terminal(session_id)
                except Exception:
                    logger.exception("Falha ao fechar o terminal da sessão %s", session_id)

    def forget_closed(self) -> None:
        """Drop from memory sessions that are closed and not in use."""
        for session_id, session in list(self._sessions.items()):
            if session.forgettable:
                self._forgotten[session_id] = (
                    session.seq, session._has_connected or session._connected_before,
                    session._app_activity_at, session._loaded_mtime,
                )
                if session.last_breakdown is not None and session.last_breakdown_at is not None:
                    self._kept_breakdowns[session_id] = (
                        session.last_breakdown, session.last_breakdown_at,
                    )
                    self._kept_breakdowns.move_to_end(session_id)
                    while len(self._kept_breakdowns) > KEPT_BREAKDOWN_LIMIT:
                        self._kept_breakdowns.popitem(last=False)
                del self._sessions[session_id]

    def app_writing(self, session_id: str) -> bool:
        """The app has a client, a turn or an operation on this session's file."""
        session = self._sessions.get(session_id)
        return session is not None and (
            session.active or session.pending_turns > 0 or bool(session.prompts) or session.busy
        )

    async def release_if_foreign(self, session_id: str, lines: list[str]) -> bool:
        """`lines` (new lines of the session's file) hold a reply written by another
        process: with only an idle client the app releases it. With a client that is
        busy (a turn, a prompt, background work) the reply is remembered in
        `foreign_pending`, to release the client once it can."""
        session = self._sessions.get(session_id)
        if session is None or session.client is None:
            return False
        found = foreign_reply_uuids(lines, session.own_uuids, session.client_since)
        if not found:
            return False
        if not session.idle_client_only:
            if found - session.foreign_candidates:
                logger.info(
                    "Sessão %s alterada por outro processo com o app ocupado; soltura adiada",
                    session_id,
                )
            session.foreign_candidates |= found
            return False
        return await session.release_for_external()

    async def apply_external_change(self, session_id: str, *, reload: bool = True) -> bool:
        """The CLI changed a session's file (its row is already updated): refresh
        the record, announce it and, with `reload`, reload an open column.

        Emits nothing while the app is writing the session. Returns whether a
        reload was attempted.
        """
        if self.app_writing(session_id):
            return False
        with closing(db.connect(self._db_path)) as conn:
            row = conn.execute(
                f"SELECT {_COLUMNS} FROM sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
        if row is None:
            return False
        record = _record(row)
        session = self._sessions.get(session_id)
        if session is None:
            forgotten = self._forgotten.get(session_id)
            seq = self._publish_closed_update(record)
            if forgotten is None or not reload:
                return False
            # Forgotten from memory, but a column may still show it: it drops what
            # it shows and fetches the snapshot again (which reloads from disk).
            seq += 1
            self._forgotten[session_id] = (seq, *forgotten[1:])
            self._publish(
                {"session_id": session_id, "seq": seq, "type": "conversation.reset", "data": {}}
            )
            return True
        session.record = record
        session.emit_updated()
        # An open() in progress reloads by itself.
        if not reload or session.users > 0:
            return False
        # Emits `conversation.reset` and reloads when the file changed since the last load.
        await session.reload_if_modified()
        return True

    def _publish_closed_update(self, record: SessionRecord) -> int:
        """`session.updated` of a session that is not in memory (no client). Returns
        the seq it went out with."""
        forgotten = self._forgotten.get(record.session_id)
        seq = forgotten[0] if forgotten is not None else 0
        data = describe(
            record, "closed", None, seq, finished_after=self.finished_after(),
            **self._extras(record),
        )
        self._publish(
            {"session_id": record.session_id, "seq": seq, "type": "session.updated", "data": data}
        )
        return seq

    # CLI turns ---------------------------------------------------------------

    def note_cli_turn(self, session_id: str, *, open: bool, activity_at: float) -> None:
        """The CLI watcher read the end of a session file: the turn is `open` or not, and
        `activity_at` (epoch seconds) is the latest write of the file or of a subagent
        file. The caller announces the session afterwards."""
        if not open:
            self._cli_turns.pop(session_id, None)
            return
        turn = _CliTurn(activity_at, False)
        self._cli_turns[session_id] = turn
        turn.announced = self._turn_running(turn)

    def forget_cli_turn(self, session_id: str) -> None:
        """The app took over the session (or its file is gone): no CLI signal."""
        self._cli_turns.pop(session_id, None)

    def cli_activity_is_fresh(self, activity_at: float) -> bool:
        """A write at `activity_at` (epoch seconds) is at most `CLI_TURN_STALE_SECONDS` old,
        by the manager's own wall clock."""
        return self._clock() - activity_at <= CLI_TURN_STALE_SECONDS

    def _turn_running(self, turn: _CliTurn) -> bool:
        return self.cli_activity_is_fresh(turn.activity_at)

    def _cli_running(self, session_id: str) -> bool:
        """The session's CLI is mid-turn and wrote within `CLI_TURN_STALE_SECONDS`.
        `describe` only reports it for sessions without a client."""
        turn = self._cli_turns.get(session_id)
        return turn is not None and self._turn_running(turn)

    async def _announce_session(self, session_id: str) -> None:
        """`session.updated` for a session without a client, in memory or not."""
        session = self._sessions.get(session_id)
        if session is not None:
            session.emit_updated()
            return
        row = await asyncio.to_thread(self._read_row, session_id)
        if row is not None:
            self._publish_closed_update(_record(row))

    def _read_row(self, session_id: str) -> sqlite3.Row | None:
        with closing(db.connect(self._db_path)) as conn:
            return conn.execute(
                f"SELECT {_COLUMNS} FROM sessions WHERE session_id = ?", (session_id,)
            ).fetchone()

    async def sweep_cli_turns(self) -> None:
        """Announce the signals that expired since the last round, so a CLI that died in
        the middle of a turn stops showing as running. One failure does not stop the rest."""
        for session_id, turn in list(self._cli_turns.items()):
            if self._turn_running(turn):
                continue
            if self._cli_turns.get(session_id) is turn:
                del self._cli_turns[session_id]
            if not turn.announced:
                continue  # clients were never told it was running
            try:
                await self._announce_session(session_id)
            except Exception:
                logger.exception("Falha ao anunciar o fim do turno do CLI da sessão %s", session_id)

    def in_use(self, session_id: str) -> bool:
        """The app is using the session (client, prompts, turns or an operation)."""
        session = self._sessions.get(session_id)
        return session is not None and not session.forgettable

    def _plan_link_rows(self) -> list[sqlite3.Row]:
        """Sessions linked to a plan and not finished by the user. Database only: it runs
        in a thread, so it must not touch anything the event loop owns."""
        with closing(db.connect(self._db_path)) as conn:
            return conn.execute(
                "SELECT session_id, plan_path, last_activity_at FROM sessions"
                " WHERE plan_path IS NOT NULL AND finished = 0"
            ).fetchall()

    def _sweepable_plan_paths(self, rows: list[sqlite3.Row]) -> list[str]:
        """Plans of sessions not finished (by the user or by inactivity), each once.
        Runs in the event loop: it reads the sessions in memory."""
        cutoff = time.time() - self.finished_after()
        paths: dict[str, None] = {}
        for row in rows:
            active = self._sessions.get(row["session_id"])
            busy = active is not None and active.state != "closed"
            if busy or row["last_activity_at"] >= cutoff:
                paths[row["plan_path"]] = None
        return list(paths)

    async def sweep_plans(self) -> None:
        """One round: reread each plan of an unfinished session once. A plan that
        fails is logged and does not stop the others."""
        rows = await asyncio.to_thread(self._plan_link_rows)
        for path in self._sweepable_plan_paths(rows):
            try:
                await self._refresh_plan_path(path)
            except Exception:
                logger.exception("Falha ao atualizar o plano %s", path)

    async def run_plan_sweep(
        self, interval: float, sleep: Callable[[float], Any] = asyncio.sleep
    ) -> None:
        """At startup and every `interval` seconds, refresh the progress of plans linked
        to unfinished sessions (file reads happen outside the event loop) and announce
        the CLI turn signals that expired."""
        while True:
            try:
                await self.sweep_plans()
            except Exception:
                logger.exception("Falha na varredura de planos")
            try:
                await self.sweep_cli_turns()
            except Exception:
                logger.exception("Falha na varredura dos turnos do CLI")
            await sleep(interval)

    def on_agentd_connect(self, callback: Callable[[], None]) -> Callable[[], None]:
        """`callback()` runs each time the backend connects to the agentd (never when there is no
        agentd): a turn left in doubt because the agentd did not answer is looked at again then.
        Gives the function that takes the callback back out."""
        listeners = getattr(self._agentd, "connect_listeners", None)
        if listeners is None:
            return lambda: None
        listeners.append(callback)

        def remove() -> None:
            with suppress(ValueError):
                listeners.remove(callback)

        return remove

    async def agentd_held_now(self) -> set[str] | None:
        """The sessions whose process the agentd holds now: empty when there is no agentd (or none
        runs), None when one runs and does not answer, so nothing is confirmed gone."""
        try:
            return await self._agentd_session_ids()
        except AgentdUnavailable:
            return None

    async def _agentd_session_ids(self) -> set[str]:
        """Sessions whose process the agentd holds now. Empty when no agentd exists or none
        is running (the sweep never starts one). Raises `AgentdUnavailable` when one runs
        but did not answer: it may hold processes nobody knows about (`reattach_all` can
        have failed too), so the sweep must delete nothing then."""
        if self._agentd is None:
            return set()
        ensure_running = getattr(self._agentd, "ensure_running", None)
        try:
            async with asyncio.timeout(SCRATCHPAD_AGENTD_TIMEOUT):
                if ensure_running is not None:
                    await ensure_running(start=False)
        except AgentdUnavailable:
            return set()  # no agentd running: no process of its own either
        except TimeoutError as error:
            raise AgentdUnavailable("agentd não respondeu") from error
        children = await self._agentd.live_children()
        if children is None:  # it ran a moment ago: a hang or a connection that dropped
            raise AgentdUnavailable("agentd não respondeu")
        return {child.session_id for child in children if child.exit_code is None}

    def _scratchpad_in_use(self, session_id: str) -> bool:
        session = self._sessions.get(session_id)
        return (
            session_id in self._agentd_held
            or self._cli_running(session_id)
            or (session is not None and session.process_may_run)
        )

    def _claude_slugs(self, session_ids: Collection[str]) -> dict[str, set[str]]:
        """session_id -> temp folder names of the known Claude sessions among `session_ids`."""
        ids = list(session_ids)
        slugs: dict[str, set[str]] = {}
        with closing(db.connect(self._db_path)) as conn:
            for start in range(0, len(ids), 500):
                chunk = ids[start:start + 500]
                marks = ",".join("?" * len(chunk))
                for row in conn.execute(
                    f"SELECT {_COLUMNS} FROM sessions WHERE provider = ? AND session_id IN ({marks})",
                    (providers_module.CLAUDE, *chunk),
                ):
                    slugs[row["session_id"]] = sessiontemp.session_slugs(_record(row))
        return slugs

    async def sweep_scratchpads(self, retention_seconds: float, now: float | None = None) -> int:
        """Delete the CLI's temp folder (`scratchpad/`, `tasks/`) of sessions that are known
        Claude sessions of the app, have nothing running and have not changed within the
        retention. Anything else (the CLI outside the app, other projects) is left alone,
        and so is everything when it is not certain no process holds the session. Returns
        how many folders were deleted. A failure on one folder is logged, not raised."""
        listed = await asyncio.to_thread(sessiontemp.list_session_folders)
        if not listed:
            return 0
        slugs = await asyncio.to_thread(self._claude_slugs, {item.session_id for item in listed})
        # Only what could be deleted has its tree walked: the CLI's own folders are not.
        known = [item for item in listed if item.slug in slugs.get(item.session_id, ())]
        folders = await asyncio.to_thread(sessiontemp.only_stale, known, retention_seconds, now)
        folders = [item for item in folders if not self._scratchpad_in_use(item.session_id)]
        if not folders:
            return 0
        try:
            held = await self._agentd_session_ids()
            # A `claude --resume <id>` opened by hand and idle for long is no one's client.
            running = await asyncio.to_thread(sessiontemp.session_ids_in_processes)
        except Exception:
            logger.warning(
                "Não foi possível saber quais processos seguram as sessões; "
                "temporários antigos mantidos",
                exc_info=True,
            )
            return 0
        removed = 0
        for folder in folders:
            if folder.session_id in held or folder.session_id in running:
                continue
            try:
                session = self.get(folder.session_id)
                # The session re-checks it has no process and blocks its own connect
                # until the deletion ends.
                if self._scratchpad_in_use(folder.session_id) or not await session.delete_temp_folder(
                    lambda folder=folder: sessiontemp.delete_session_folder(
                        folder, retention_seconds, now
                    )
                ):
                    continue
                removed += 1
                logger.info("Temporários da sessão %s apagados", folder.session_id)
            except Exception:
                logger.warning(
                    "Não foi possível apagar os temporários da sessão %s",
                    folder.session_id, exc_info=True,
                )
        return removed

    async def run_scratchpad_sweep(
        self, interval: float, retention_seconds: float, sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep
    ) -> None:
        """Sweep the temp folders of old sessions: shortly after startup, then every
        `interval`. Slow on purpose; the disk is only walked here."""
        delay = min(interval, SCRATCHPAD_FIRST_SWEEP_DELAY)
        while True:
            await sleep(delay)
            delay = interval
            try:
                await self.sweep_scratchpads(retention_seconds)
            except Exception:
                logger.exception("Falha na varredura dos temporários das sessões")

    async def run_idle_sweep(self, interval: float) -> None:
        while True:
            await asyncio.sleep(interval)
            try:
                await self.close_discarded()
            except Exception:
                logger.exception("Falha na varredura de sessões descartadas")
            try:
                await self.close_idle()
            except Exception:
                logger.exception("Falha na varredura de sessões ociosas")
            try:
                self.wake_marks()
            except Exception:
                logger.exception("Falha ao acordar sessões em espera")

    async def shutdown(self) -> None:
        attaching = list(self._codex_reattaches)
        for task in attaching:
            task.cancel()
        if attaching:
            await asyncio.gather(*attaching, return_exceptions=True)
        # Temporary measurement processes go away with the app (the task closes its client).
        probes = [probe.task for probe in self._probes.values() if probe.task is not None]
        for task in probes:
            task.cancel()
        if probes:
            await asyncio.wait(probes)
        for session in list(self._sessions.values()):
            await session.detach()

    async def reconnect_remote_sessions(
        self, held: Collection[str] | None = frozenset()
    ) -> None:
        """Startup, after `reattach_all`: connect each session marked for Remote Control
        that is open and has no process (the machine rebooted, the agentd was gone), so it
        shows in the phone again. A few at a time; one failing never stops the others.

        `held` is what `reattach_all` returned: the sessions whose process the agentd may
        still hold. Those are skipped, and with `None` (the agentd could not be asked)
        nothing is connected: a `--resume` next to a process that is still alive would put
        two on the same conversation. Without the argument nothing is held."""
        if held is None:
            logger.warning("Remote Control não religado: o agentd não pôde ser consultado")
            return
        self._agentd_held.update(held)
        with closing(db.connect(self._db_path)) as conn:
            rows = conn.execute(
                "SELECT s.session_id FROM sessions s JOIN projects p ON p.id = s.project_id"
                " WHERE s.remote_control = 1 AND s.finished = 0"
                " AND (s.mark IS NULL OR s.mark != 'discarded') ORDER BY s.last_activity_at DESC"
            ).fetchall()
        gate = asyncio.Semaphore(REMOTE_STARTUP_PARALLEL)

        async def one(session_id: str) -> None:
            if session_id in held:
                logger.warning(
                    "Remote Control da sessão %s não religado: o agentd ainda segura o processo",
                    session_id,
                )
                return
            async with gate:
                try:
                    session = self.get(session_id)
                    if not session._automatic_remote_allowed():
                        return
                    if session.client is None and not session.active:
                        await session.reconnect_remote()
                except SessionNotFoundError:
                    return
                except Exception:
                    logger.exception("Falha ao religar o Remote Control da sessão %s", session_id)

        await asyncio.gather(*(one(row["session_id"]) for row in rows))

    async def forget_dead_crons(self, held: set[str] | None) -> None:
        """Startup, after `reattach_all`: crons live in the CLI process, so a session
        whose process is gone (none attached, none `held` by the agentd) has none left.
        With `held` None (the agentd could not be asked) nothing changes."""
        if held is None:
            return
        with closing(db.connect(self._db_path)) as conn:
            rows = conn.execute(
                "SELECT session_id FROM sessions WHERE crons IS NOT NULL"
            ).fetchall()
        dead = []
        for row in rows:
            session_id = row["session_id"]
            active = self._sessions.get(session_id)
            if session_id in held or (active is not None and active.client is not None):
                continue
            dead.append(session_id)
            if active is not None:
                active.record.crons = None
                active.cron_hint = False
        if not dead:
            return
        with closing(db.connect(self._db_path)) as conn:
            conn.executemany(
                "UPDATE sessions SET crons = NULL WHERE session_id = ?",
                [(session_id,) for session_id in dead],
            )

    async def settle_ended_turns(self, held: set[str] | None) -> None:
        """Startup, after `reattach_all`: a Claude session left with its turn open and no
        process (none attached, none `held` by the agentd) stops showing as interrupted
        when its transcript shows the turn over. With `held` None (the agentd could not
        be asked) nothing changes."""
        if held is None:
            return
        with closing(db.connect(self._db_path)) as conn:
            rows = conn.execute(
                f"SELECT {_COLUMNS} FROM sessions WHERE turn_open = 1 AND provider = ?",
                (providers_module.CLAUDE,),
            ).fetchall()
        for row in rows:
            session_id = row["session_id"]
            active = self._sessions.get(session_id)
            if session_id in held or (active is not None and active.client is not None):
                continue
            record = _record(row)
            try:
                ended = await asyncio.to_thread(transcript_turn_ended, transcript_path(record))
                if ended is not True:
                    continue
                with closing(db.connect(self._db_path)) as conn:
                    conn.execute(
                        "UPDATE sessions SET turn_open = 0 WHERE session_id = ? AND turn_open = 1",
                        (session_id,),
                    )
            except Exception:
                logger.exception("Falha ao conferir o fim do turno da sessão %s", session_id)
                continue
            if active is not None:
                active.record.turn_open = False

    async def reattach_all(self) -> set[str] | None:
        """Startup: attach to every session the agentd kept running. Never raises: a
        child that does not attach in time is killed and its session closed.

        Returns the sessions whose process may still be alive in the agentd (a kill that
        failed), or `None` when the agentd could not be asked what it holds. Nothing held
        (no agentd, or none running) is an empty set. Whoever opens processes at startup
        (`reconnect_remote_sessions`) needs it: a second process on the same conversation
        writes to the same file."""
        if self._agentd is None:
            return set()
        try:
            children = await asyncio.wait_for(self._agentd.list(), REATTACH_TOTAL_TIMEOUT)
        except AgentdUnavailable:
            logger.info("Nenhum agentd rodando; nada a religar")
            return set()
        except Exception as error:  # includes TimeoutError
            logger.warning("Não foi possível listar as sessões do agentd: %r", error)
            return None
        held: set[str] = set()
        if not children:
            return held  # asyncio.wait below refuses an empty set

        async def kill(child: Any) -> None:
            try:
                await asyncio.wait_for(self._agentd.kill(child.id), KILL_TIMEOUT)
            except Exception as error:
                logger.warning("Falha ao encerrar o processo da sessão %s: %r",
                               child.session_id, error)
                if child.exit_code is None:
                    held.add(child.session_id)

        # Two live children for one session (a leftover of a failed kill): keep the one
        # that has produced the most, kill the rest. Attaching both would replace a client.
        newest: dict[str, Any] = {}
        for child in children:
            if child.exit_code is None:
                best = newest.get(child.session_id)
                if best is None or child.next_pos >= best.next_pos:
                    newest[child.session_id] = child
        extra = {c.id for c in children if c.exit_code is None
                 and newest[c.session_id].id != c.id}

        async def one(child: Any) -> None:
            try:
                known = self._read_row(child.session_id) is not None
                session = self.get(child.session_id) if known else None
            except Exception as error:
                # Leaving it alone would keep an unattached process for the session.
                logger.warning("Falha ao ler a sessão %s: %r", child.session_id, error)
                await kill(child)
                return
            if session is None or child.exit_code is not None or child.id in extra:
                if session is not None and child.exit_code is not None:
                    session.note_child_exit(child.stderr)
                await kill(child)
                return
            try:
                if getattr(child, "wire", "claude") == "codex":
                    attached = await session.reattach(child)
                else:
                    attached = await asyncio.wait_for(session.reattach(child), REATTACH_TIMEOUT)
            except Exception as error:  # includes TimeoutError
                logger.warning("Falha ao religar a sessão %s: %r", child.session_id, error)
                attached = False
            if not attached:
                await kill(child)

        tasks = {asyncio.create_task(one(child)): child for child in children}
        _done, pending = await asyncio.wait(tasks, timeout=REATTACH_TOTAL_TIMEOUT)
        # A long Codex history can take longer than startup. Keep reading it
        # under the session lock while the app starts, without killing the turn.
        delayed = {task for task in pending if getattr(tasks[task], "wire", "claude") == "codex"}
        for task in delayed:
            held.add(tasks[task].session_id)
            self._codex_reattaches.add(task)
            task.add_done_callback(self._codex_reattaches.discard)
        pending -= delayed
        for task in pending:
            task.cancel()  # the session disposes its half-made client
        if pending:
            await asyncio.wait(pending)
            logger.warning("Tempo esgotado ao religar %d sessão(ões)", len(pending))
            for task in pending:
                await kill(tasks[task])
        for task, child in tasks.items():
            if task not in pending and task not in delayed and not task.cancelled() and task.exception() is not None:
                logger.warning("Falha ao religar a sessão %s: %r", child.session_id,
                               task.exception())
                if child.exit_code is None:
                    held.add(child.session_id)  # unknown what became of the process
        return held
