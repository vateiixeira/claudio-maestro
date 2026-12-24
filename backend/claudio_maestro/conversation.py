"""Turns the SDK message stream into a list of conversation items and events.

Two events are enough for the conversation: `item.upsert` (whole item, new or
replaced) and `item.append` (text chunk for an existing item). All translation
logic lives here, so the frontend only inserts by id and concatenates text.

Item ids for assistant blocks are f"{message_id}:{index}". The SDK emits one
AssistantMessage per content block; blocks of the same response share the
message_id, and each AssistantMessage arrives before its `content_block_stop`,
so the block index comes from the `content_block_start` that is open.
"""

import json
import re
import time
import uuid
from collections.abc import Callable, Iterable, Iterator
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from itertools import chain
from typing import Any, Literal

from claude_agent_sdk import (
    AssistantMessage,
    RateLimitEvent,
    ResultMessage,
    ServerToolResultBlock,
    ServerToolUseBlock,
    StreamEvent,
    SystemMessage,
    TaskNotificationMessage,
    TaskProgressMessage,
    TaskStartedMessage,
    TaskUpdatedMessage,
    TextBlock,
    ThinkingBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

from claudio_maestro import botnotes
from claudio_maestro.automations import chat_rows
from claudio_maestro.bots import quiet
from claudio_maestro.codex_edits import CodexEdits
from claudio_maestro.termformat import parse_terminal_message, split_terminal_snippets
from claudio_maestro.textsafety import safe_display

NoticeLevel = Literal["info", "warning", "error"]


# Retain several screens of completed work. In-flight operations may temporarily
# exceed these budgets: their ids and contents are still needed to finish the turn.
WINDOW_BYTES = 8 * 1024 * 1024
WINDOW_ITEMS = 2000


# Items ---------------------------------------------------------------------


@dataclass
class UserItem:
    id: str
    text: str
    images: list[Any] = field(default_factory=list)
    # Epoch seconds when the item was created; None when the history does not say.
    # Left out of equality: it is metadata, not content.
    at: int | None = field(default=None, compare=False)
    # True only for a message that arrived live from another surface (the phone, via
    # Remote Control); history reloaded from the JSONL never sets it.
    remote: bool = False
    # A command run with the play button of the session terminal (or a `!` command the CLI
    # wrote): {command, output, exit_code, duration_ms, notes}. The card replaces the text.
    terminal_run: dict[str, Any] | None = None
    # Terminal output attached to the message, one string per snippet; `text` is what the
    # user wrote after them.
    terminal_snippets: list[str] = field(default_factory=list)
    # Set when the orchestration wrote the message (mail of agents, handed over as a card):
    # `{kind: "orchestration", pointer, messages: [...]}`. None for what the person typed.
    origin: dict[str, Any] | None = None
    # The notes a bot's turn carried before the words (`botnotes`), which are never shown: only
    # the kinds the screen may mention, `soul` and `memory`. Set when a saved conversation is read.
    # Set live too: when the notes are wrapped for the agent, the item names their kinds.
    bot_notes: list[str] = field(default_factory=list)
    # The message the Maestro sends to a bot's Home Chat to start the setup (`bots.texts.KICKOFF`),
    # when the bot is created and again when the setup is retried: the screen shows it as a line of
    # its own, not as the person's. The first one marked is the creation, the next ones a restart.
    kickoff: bool = False
    # A message of the person to a bot's chat that waits for the chat to be idle (it leaves in a
    # turn of its own); the item is replaced, with the same id, when it is sent.
    pending: bool = False
    type: Literal["user"] = field(default="user", init=False)


@dataclass
class TextItem:
    id: str
    text: str
    streaming: bool
    parent_tool_use_id: str | None = None
    at: int | None = field(default=None, compare=False)
    # The final reply of a bot's turn ended in `NO_REPLY`: `text` is what came before the marker
    # (maybe nothing, and the screen then says there is nothing to report).
    quiet: bool = False
    type: Literal["text"] = field(default="text", init=False)


@dataclass
class ThinkingItem:
    id: str
    text: str
    streaming: bool
    parent_tool_use_id: str | None = None
    at: int | None = field(default=None, compare=False)
    type: Literal["thinking"] = field(default="thinking", init=False)


@dataclass
class ToolItem:
    id: str
    tool_use_id: str
    name: str
    input: dict[str, Any]
    result: dict[str, Any] | None
    streaming: bool
    parent_tool_use_id: str | None = None
    # Loaded from history without a result anywhere in the transcript.
    result_missing: bool = False
    # Agent/Task only: {task_id, subagent_type, description, status, last_activity,
    # usage, summary, started_at, last_activity_at}, updated by the SDK task messages.
    # The last two are epoch seconds, None when the history does not say.
    subagent: dict[str, Any] | None = None
    # Background Bash/Monitor: {task_id, status, summary}, updated by
    # SDK task messages or live history reconstruction. Absent without a live process.
    background: dict[str, Any] | None = None
    at: int | None = field(default=None, compare=False)
    type: Literal["tool"] = field(default="tool", init=False)


@dataclass
class NoticeItem:
    id: str
    level: NoticeLevel
    text: str
    parent_tool_use_id: str | None = None
    at: int | None = field(default=None, compare=False)
    # The card of a bot's memory update: `{added, removed, files}`, secrets already hidden.
    memory: dict[str, Any] | None = None
    # The note of a change on a bot's items: `{actor, words, items: [{uid, number, title}]}`. Shown
    # only; the agent never reads it.
    item_note: dict[str, Any] | None = None
    # How the screen paints a status item that is no plain notice (`automation-result`: the result of a run of an
    # automation, in `automation_result`: the note, whose `readWith` says which message of the person carried it).
    presentation: str | None = None
    automation_result: dict[str, Any] | None = None
    # The card an automation leaves in a chat (`automation-run-not-started`, `wait-ended`): shown only, and its fields.
    automation_card: dict[str, Any] | None = None
    type: Literal["notice"] = field(default="notice", init=False)


Item = UserItem | TextItem | ThinkingItem | ToolItem | NoticeItem


# Events --------------------------------------------------------------------


@dataclass
class Event:
    """`data` is a JSON-ready snapshot taken when the event was created."""

    type: str
    data: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.type, "data": self.data}


@dataclass
class SessionInit:
    session_id: str | None
    model: str | None
    permission_mode: str | None
    # MCP servers the CLI reports on init: `{"name", "status"}` of each.
    mcp_servers: list[dict[str, str]] = field(default_factory=list)


@dataclass
class TurnResult:
    subtype: str
    is_error: bool
    duration_ms: int
    total_cost_usd: float | None
    usage: dict[str, Any] | None
    errors: list[str] | None
    # The ids (`uuid`) of the messages the turn answered, those sent with an id of their own
    # (`add_user_message(sdk_id=...)`): how the result of a run of an automation finds its turn.
    message_ids: list[str] = field(default_factory=list)


@dataclass
class RateLimit:
    status: str
    resets_at: int | None
    rate_limit_type: str | None


ASSISTANT_ERROR_TEXT = {
    "authentication_failed": "Falha de autenticação. Rode `claude` no terminal e faça /login.",
    "billing_error": "Problema de cobrança na conta. Confira sua assinatura.",
    "rate_limit": "Limite de uso atingido. Tente de novo mais tarde.",
    "invalid_request": "A requisição foi recusada pela API.",
    "server_error": "A API está com problemas. Tente de novo em instantes.",
    "unknown": "Erro desconhecido na resposta do modelo.",
}

RESULT_ERROR_TEXT = {
    "error_max_turns": "O limite de turnos foi atingido.",
    "error_max_budget_usd": "O limite de custo foi atingido.",
    "error_during_execution": "O turno terminou com erro.",
}

# The `system` messages that say the CLI swapped the model by itself (same names in the saved file).
MODEL_SWITCH_SUBTYPES = frozenset(
    {"model_refusal_fallback", "model_refusal_no_fallback", "model_fallback"}
)
# Category of a refusal, an open set: one not listed here is not mentioned.
REFUSAL_CATEGORIES = {
    "cyber": "cibersegurança",
    "bio": "biologia",
    "frontier_llm": "desenvolvimento de modelos de IA",
}
ERROR_DETAIL_LIMIT = 2_000

_MODEL_ALIASES = ("sonnet", "opus", "haiku", "fable")
_CONTEXT_SUFFIX = re.compile(r"\[(\d+m)\]$", re.IGNORECASE)
_DATE_SUFFIX = re.compile(r"-\d{8}$")


def _model_key(model: str) -> str:
    return _DATE_SUFFIX.sub("", re.sub(r"\[[^\]]*\]$", "", model.strip().lower()))


def same_model(first: str | None, second: str | None) -> bool:
    """The same model, whatever the context suffix (`[1m]`) or the date of the id."""
    return bool(first) and bool(second) and _model_key(first) == _model_key(second)


def model_is_choice(choice: str | None, model: str, swapped_from: str) -> bool:
    """Whether the person's `choice` (an alias, an id or the default) is `model`, which the
    session reached by a swap from `swapped_from`. An alias of the family that refused asked for
    that one, not for the older model of the same family the CLI fell to."""
    if not choice:
        return False
    if same_model(choice, model):
        return True
    alias = _model_key(choice)
    return alias in _MODEL_ALIASES and _model_family(model) == alias \
        and _model_family(swapped_from) != alias


def _model_family(model: str) -> str | None:
    name = _model_key(model).removeprefix("claude-")
    found = re.fullmatch(r"([a-z]+)(?:-\d+){0,2}", name) \
        or re.fullmatch(r"(?:\d+-){1,2}([a-z]+)", name)
    return found[1] if found else None


def format_model_name(model: str) -> str:
    """A model id as people say it ("claude-opus-5-6" -> "Opus 5.6"), as `formatModelName` of
    the frontend does; an id it does not know comes back as it is."""
    context = _CONTEXT_SUFFIX.search(model.strip())
    suffix = f" ({context[1].upper()})" if context else ""
    key = _model_key(model)
    claude = key.startswith("claude-")
    name = key.removeprefix("claude-")
    if name in _MODEL_ALIASES:
        return name.capitalize() + suffix
    if (found := re.fullmatch(r"([a-z]+)-(\d+)(?:-(\d+))?", name)) is not None:
        family, major, minor = found.groups()
    elif (found := re.fullmatch(r"(\d+)(?:-(\d+))?-([a-z]+)", name)) is not None:
        major, minor, family = found.groups()
    else:
        return model
    if not claude and family not in _MODEL_ALIASES:
        return model
    version = f"{major}.{minor}" if minor else major
    return f"{family.capitalize()} {version}{suffix}"


def _model_switch_notice(subtype: str, data: dict[str, Any]) -> tuple[NoticeLevel, str]:
    def name(key: str, unknown: str) -> str:
        value = data.get(key)
        return format_model_name(value) if isinstance(value, str) and value else unknown

    original = name("original_model", "modelo escolhido")
    fallback = name("fallback_model", "outro modelo")
    if subtype == "model_fallback":
        return "warning", f"O {original} não está disponível agora. O {fallback} responde no lugar."
    category = data.get("api_refusal_category")
    label = REFUSAL_CATEGORIES.get(category) if isinstance(category, str) else None
    about = f" ({label})" if label else ""
    subject = f"O filtro de segurança do {original} barrou"
    if subtype == "model_refusal_no_fallback":
        return "error", f"{subject} esta mensagem{about}. Nenhum outro modelo respondeu no lugar."
    if data.get("scope") == "local":
        return "warning", (
            f"{subject} um pedido de um ajudante ou de uma pergunta lateral{about}. "
            f"Só esse pedido foi para o {fallback}; o modelo da conversa não mudou."
        )
    return "warning", f"{subject} esta mensagem{about}. A conversa continua no {fallback}."


BACKGROUND_ITEMS_MAX = 5
BACKGROUND_LABEL_MAX = 80
INTERRUPTED_REASONS = {"aborted_streaming", "aborted_tools"}

ECHO_PREFIXES = ("Set model to ",)

SUBAGENT_TOOLS = {"Agent", "Task", "Codex: subagente"}
BACKGROUND_TOOLS = {"Bash", "Monitor"}
# A subagent or background command with no sign of life (Task* message or message of its
# own) for longer than this is assumed lost: it stops counting as running and
# `expire_lost_subagents` moves its card to "stopped".
SUBAGENT_MAX_SECONDS = 3 * 60 * 60
# SDK task status -> status shown ("running" | "completed" | "failed" | "stopped").
_SUBAGENT_STATUS = {
    "pending": "running",
    "running": "running",
    "paused": "running",
    "completed": "completed",
    "failed": "failed",
    "killed": "stopped",
    "stopped": "stopped",
}

_TEXT_BLOCKS = {"text"}
_THINKING_BLOCKS = {"thinking", "redacted_thinking"}
_TOOL_BLOCKS = {"tool_use", "server_tool_use", "mcp_tool_use"}


_BLOCK_EVENTS = {"content_block_start", "content_block_delta", "content_block_stop"}


@dataclass
class _Stream:
    """Streaming state of one response, per parent_tool_use_id."""

    message_id: str | None = None
    open_index: int | None = None
    finalized: set[int] = field(default_factory=set)
    # What `message_start` said answers it; `stopped` once the response ended, `refused` when
    # it ended because the safety filter refused it.
    model: str | None = None
    stopped: bool = False
    refused: bool = False


@dataclass(slots=True)
class _EvictedBlock:
    """Only the data needed for a late withdrawal in the open turn."""

    tool_use_id: str | None
    parent: str | None
    name: str | None
    error: bool


class ConversationBuilder:
    def __init__(
        self,
        origin_of: Callable[[str], dict[str, Any] | None] | None = None,
        origin_snapshot: Callable[[], Callable[[str], dict[str, Any] | None]] | None = None,
        quiet_replies: Callable[[], bool] | None = None,
        bot_chat: Callable[[], bool] | None = None,
        run_origin_snapshot: Callable[[], Callable[[str, str | None], dict[str, Any] | None]] | None = None,
    ) -> None:
        # Says which message of a conversation a run of an automation sent: `run_origin_snapshot()` is the lookup
        # of a whole load, `lookup(text, message_id)` with the id the file keeps for the message. Asked after
        # `origin_of`/`origin_snapshot` (the orchestration's mail comes first). None marks none.
        self._run_origin_snapshot = run_origin_snapshot
        self._load_run_origin: Callable[[str, str | None], dict[str, Any] | None] | None = None
        # Whether the conversation is a bot's (the Home Chat it had, too: the one a new Home Chat
        # replaced is still the bot's): a message with the text of the kickoff there is the
        # kickoff. None: no conversation here is.
        self._bot_chat = bot_chat
        # Whether the conversation is a bot's, whose final reply may end in `NO_REPLY` (the marker
        # is then never shown). None: no conversation here is.
        self._quiet_replies = quiet_replies
        # The last turn ended with a quiet reply (set when it ends, for a bot's conversation).
        self.last_turn_quiet = False
        # Says where a user message came from by its text (the orchestration's mail), for the
        # messages loaded from the saved conversation; None marks none. `origin_snapshot` gives
        # that lookup for a whole load at once (one read of what the lookup needs), and is
        # preferred over `origin_of` there.
        self._origin_of = origin_of
        self._origin_snapshot = origin_snapshot
        # The lookup of the load in progress: taken from `origin_snapshot` once, when a message
        # first needs it.
        self._load_origin: Callable[[str], dict[str, Any] | None] | None = None
        self.items: list[Item] = []
        self.truncated = False
        self.codex_edits = CodexEdits()
        self._window_bytes = 2
        self._extra_bytes = self._extra_items = 0
        self._positions: dict[str, int] = {}
        self._tools: dict[str, str] = {}  # tool_use_id -> item id
        self._streams: dict[str | None, _Stream] = {}
        self._next_index: dict[str, int] = {}
        self._turn_error_shown = False
        # Subagent state by tool_use_id of the Agent/Task call, and task_id -> tool_use_id.
        self._subagents: dict[str, dict[str, Any]] = {}
        self._task_tools: dict[str, str] = {}
        # Background Bash/Monitor state by tool_use_id; task_id maps in `_task_tools` too.
        self._backgrounds: dict[str, dict[str, Any]] = {}
        # Agent/Task calls whose task started in the foreground: `background_tasks_changed`
        # never lists them, so an empty list does not end them.
        self._foreground_subagents: set[str] = set()
        # Monotonic time of the last sign of life of each subagent or background task
        # (its start, then every Task* message or message of its own), by tool_use_id.
        self._subagent_started: dict[str, float] = {}
        # Cards `expire_lost_subagents` moved to "stopped": only these come back to
        # "running" when a Task* message shows they were alive after all.
        self._lapsed: set[str] = set()
        # Wall clock, in epoch seconds, for the times shown (a test replaces it).
        self._wall_clock: Callable[[], float] = time.time
        # While rebuilding from the saved conversation: items take the time of their entry
        # (`_entry_time`, None when unknown) instead of the clock.
        self._loading = False
        self._entry_time: int | None = None
        # Echoes still expected from live changes by the app, counted by prefix.
        self._expected_echoes: dict[str, int] = {}
        # Ids loaded from the saved conversation in live mode (a reattached session):
        # the replay from the agentd may bring them again and must not duplicate them.
        self._history_uuids: set[str] = set()
        self._history_message_ids: set[str] = set()
        # Stream of a message already on disk, by parent: ignored until the next message_start.
        self._skipped_streams: set[str | None] = set()
        # Set by `load_history(live=True)`: a replay may start in the middle of a message.
        self._live = False
        # Output tokens of the running turn, by message id. Only the main agent's messages
        # count (`parent_tool_use_id is None`): a subagent's work is reported by its own card.
        # Zeroed when the turn ends. The value is a total per message, never a sum of deltas,
        # so a replayed stream cannot count a message twice.
        self._turn_tokens: dict[str, int] = {}
        # What each message of the stream (by its `uuid`) put here: item ids, and the tool calls
        # it answered. The CLI names these uuids when it withdraws messages.
        # The open screen may still display evicted blocks. Until the turn ends,
        # retain their tool and parent ids for retractions, never their payloads.
        self._evicted_turn: dict[str, _EvictedBlock] = {}
        self._uuid_items: dict[str, list[str]] = {}
        self._uuid_results: dict[str, list[str]] = {}
        # Items whose block came in a complete message (the others are only what streamed).
        self._whole_blocks: set[str] = set()
        self._retracted_uuids: set[str] = set()
        self._retracted_tools: set[str] = set()
        # Model swap events already handled live (by their `uuid`): a replay changes nothing.
        self._seen_switches: set[str] = set()
        # (original, fallback) of a swap of the whole session not yet taken by the session.
        self._model_switch: tuple[str, str] | None = None
        self.init: SessionInit | None = None
        self.last_result: TurnResult | None = None
        # The last turn ended with an error or an interruption: what still runs after it
        # is no longer the agent working, the person decides what comes next.
        self.last_turn_failed = False
        # The person (or the app, for them) stopped that turn: not the same as one that failed.
        self.last_turn_stopped = False
        # The last words of the main agent in the turn that ended last, of that turn alone (None: it said none).
        self.last_turn_text: str | None = None
        # Items before this index belong to turns that already ended.
        self._turn_floor = 0
        # The ids of the messages sent since the last result (see `TurnResult.message_ids`).
        self._turn_message_ids: list[str] = []
        self.rate_limit: RateLimit | None = None

    # Public API ------------------------------------------------------------

    @property
    def turn_output_tokens(self) -> int:
        """Output tokens the main agent generated in the running turn, as far as it is known."""
        return sum(self._turn_tokens.values())

    def get(self, item_id: str) -> Item | None:
        position = self._positions.get(item_id)
        return None if position is None else self.items[position]

    def snapshot(self) -> list[dict[str, Any]]:
        return [asdict(item) for item in self.items]

    def snapshot_window(self, max_bytes: int) -> tuple[list[dict[str, Any]], bool]:
        """Copy only the part of the conversation that fits in the response."""
        return _cap_tail((asdict(item) for item in reversed(self.items)), max_bytes)

    def _pinned_items(self) -> set[str]:
        """Keep pending deliveries, live tools, and the current question and answer."""
        keep = set()
        question = answer = False
        for index in reversed(range(len(self.items))):
            item = self.items[index]
            if isinstance(item, UserItem):
                if item.pending or not question:
                    keep.add(item.id)
                if not item.pending:
                    question = True
            if (not question and not answer and isinstance(item, TextItem)
                    and item.parent_tool_use_id is None and (item.quiet or item.text.strip())):
                keep.add(item.id)
                answer = True
            if getattr(item, "streaming", False):
                keep.add(item.id)
            if isinstance(item, ToolItem) and (
                (index >= self._turn_floor and item.result is None and not item.result_missing)
                or (item.subagent or {}).get("status") == "running"
                or (item.background or {}).get("status") == "running"
            ):
                keep.add(item.id)
        return keep

    def trim(self, *, force: bool = False) -> None:
        """Evict old display items, never retract messages or change turn accounting."""
        if self._loading or (not force and len(self.items) <= WINDOW_ITEMS + self._extra_items
                             and self._window_bytes <= WINDOW_BYTES + self._extra_bytes):
            return
        # Upserts overcount replacements. Measure only when the estimate crosses
        # the threshold or after reconstructing a transcript outside the live path.
        sizes = [len(json.dumps(vars(item))) + 2 for item in self.items]
        self._window_bytes = sum(sizes) + 2
        self._extra_items = self._extra_bytes = 0
        if len(self.items) <= WINDOW_ITEMS and self._window_bytes <= WINDOW_BYTES:
            return
        keep = self._pinned_items()
        total = 2
        for index in reversed(range(len(self.items))):
            total += sizes[index]
            if index < len(self.items) - 1 and (
                total > WINDOW_BYTES * 3 // 4 or len(self.items) - index > WINDOW_ITEMS * 3 // 4
            ):
                break
            keep.add(self.items[index].id)
        # A retained nested block still needs its parent card.
        pending = list(keep)
        while pending:
            parent = getattr(self.get(pending.pop()), "parent_tool_use_id", None)
            owner = self._tools.get(parent) if parent else None
            if owner and owner not in keep:
                keep.add(owner)
                pending.append(owner)
        if len(keep) < len(self.items):
            self.truncated = True
            self._window_bytes = 2 + sum(sizes[self._positions[key]] for key in keep)
            self._evict(keep)
        # Avoid a full scan per delta when protected work alone exceeds a budget.
        self._extra_bytes = max(0, self._window_bytes - WINDOW_BYTES * 3 // 4)
        self._extra_items = max(0, len(self.items) - WINDOW_ITEMS * 3 // 4)

    def _evict(self, keep: set[str]) -> None:
        for index, item in enumerate(self.items):
            if item.id in keep:
                continue
            if index >= self._turn_floor:
                self._evicted_turn[item.id] = _EvictedBlock(
                    item.tool_use_id if isinstance(item, ToolItem) else None,
                    getattr(item, "parent_tool_use_id", None),
                    item.name if isinstance(item, ToolItem) else None,
                    isinstance(item, NoticeItem) and item.level == "error",
                )
            if isinstance(item, ToolItem):
                self.codex_edits.remember(item)
                self._forget_tool(item.tool_use_id, item.id, retracted=False)
        self._turn_floor = sum(item.id in keep for item in self.items[:self._turn_floor])
        self.items = [item for item in self.items if item.id in keep]
        self._positions = {item.id: i for i, item in enumerate(self.items)}
        self._whole_blocks.intersection_update(keep)
        self._prune_sources()

    def _prune_sources(self) -> None:
        known = self._positions.keys() | self._evicted_turn.keys()
        messages = {key.rpartition(":")[0] for key in known}
        messages.update(stream.message_id for stream in self._streams.values() if stream.message_id)
        self._next_index = {k: v for k, v in self._next_index.items() if k in messages}
        tools = self._tools.keys() | {
            row.tool_use_id for row in self._evicted_turn.values() if row.tool_use_id
        }
        for mapping, valid in ((self._uuid_items, known), (self._uuid_results, tools)):
            for key, ids in list(mapping.items()):
                remaining = [i for i in ids if i in valid]
                if remaining:
                    mapping[key] = remaining
                else:
                    del mapping[key]

    def last_assistant_text(self) -> str | None:
        """The last words of the main agent since the last message it was sent, or None."""
        for item in reversed(self.items):
            if isinstance(item, UserItem):
                if item.pending:
                    continue  # waiting in a bot's queue: it has not been sent, so it ends nothing
                return None
            if isinstance(item, TextItem) and item.parent_tool_use_id is None:
                if item.text.strip():
                    return item.text
                if item.quiet:
                    # The turn ended saying nothing: what it said before is not its last word.
                    return None
        return None

    def request_texts(self) -> Iterator[str]:
        """What the main agent was asked, newest first (a message still waiting in a bot's queue was
        not)."""
        for item in reversed(self.items):
            if isinstance(item, UserItem) and not item.pending:
                yield item.text

    def add_user_message(
        self, text: str, images: list[dict[str, Any]] | None = None, *,
        message_id: str | None = None, origin: dict[str, Any] | None = None,
        pending: bool = False,
    ) -> list[Event]:
        """`images` are light markers ({type, media_type, size}), never the base64. `origin`
        says the message is mail of the orchestration (see `UserItem.origin`). `pending`: the
        message waits to be sent (a bot's queue); adding it again with the same `message_id`
        and no `pending` replaces the item."""
        item = _user_item(f"user-{message_id or uuid.uuid4().hex}", text, list(images or []))
        item.origin = origin
        item.pending = pending
        item.kickoff = not pending and origin is None and self._is_kickoff(item.text)
        events: list[Event] = []
        if not pending:
            # A message that waited in the queue is sent now: it takes its place at the end, where
            # the saved conversation will have it, not where it was shown while it waited.
            events += self.remove_pending_message(message_id)
        events.append(self._put(item))
        self.trim()
        return events

    def _is_kickoff(self, text: str) -> bool:
        """Whether a user message with this text is a kickoff: the exact text of
        `bots.texts.KICKOFF` in a bot's conversation, live and read back alike. The kickoff sent
        again (a retry) is marked too; the first one marked is the creation, the rest start over."""
        if self._bot_chat is None:
            return False
        from claudio_maestro.bots import texts

        return text == texts.KICKOFF and self._bot_chat()

    def set_user_notes(self, item_id: str, kinds: list[str]) -> list[Event]:
        """The notes wrapped for the agent with a message already shown (`botnotes.kinds_of`): the
        item names their kinds, as it does when the saved conversation is read back. No event when
        there is nothing to say."""
        item = self.get(item_id)
        if not isinstance(item, UserItem) or not kinds or item.bot_notes == kinds:
            return []
        item.bot_notes = list(kinds)
        return [self._put(item)]

    def note_sent_message(self, sdk_id: str) -> None:
        """The agent is about to be given a message under the id `sdk_id` (its `uuid`): the result of the
        turn that answers it reports it (`TurnResult.message_ids`)."""
        self._turn_message_ids.append(sdk_id)

    def forget_sent_message(self, sdk_id: str) -> None:
        """The message did not reach the agent after all."""
        if sdk_id in self._turn_message_ids:
            self._turn_message_ids.remove(sdk_id)

    def drop_sent_messages(self) -> None:
        """The turns that were open ended with no result (the process failed or was closed): the messages
        they were to answer are not answered by the next turn's."""
        self._turn_message_ids.clear()

    def remove_pending_message(self, message_id: str | None) -> list[Event]:
        """Take a pending message (see `add_user_message`) out of the conversation: the event that
        says so, or none when there is no such message or it was already sent."""
        return self._remove_user_message(message_id, only_pending=True)

    def remove_user_message(self, message_id: str | None) -> list[Event]:
        """Take a message that was recorded and will not be sent out of the conversation."""
        return self._remove_user_message(message_id, only_pending=False)

    def _remove_user_message(self, message_id: str | None, *, only_pending: bool) -> list[Event]:
        item = self.get(f"user-{message_id}") if message_id else None
        if not isinstance(item, UserItem) or (only_pending and not item.pending):
            return []
        position = self._positions[item.id]
        del self.items[position]
        self._positions = {item.id: index for index, item in enumerate(self.items)}
        if position < self._turn_floor:
            self._turn_floor -= 1
        return [Event("item.remove", {"item_id": item.id})]

    def add_memory_card(self, summary: str, memory: dict[str, Any]) -> list[Event]:
        """The card a bot's turn leaves when it changed the memory files (`NoticeItem.memory`)."""
        return [self._put(NoticeItem(
            id=f"notice-{uuid.uuid4().hex}", level="info", text=summary, memory=memory
        ))]

    def add_automation_note(self, note: dict[str, Any], text: str) -> list[Event]:
        """The status item the result of a run of an automation leaves in a bot's Home Chat: one per run
        (`automation-result:<run id>`; written again, it replaces itself). `text` is the line an old client paints."""
        return [self._put(NoticeItem(
            id=f"{chat_rows.NOTE_ID_PREFIX}{note['runId']}", level="info", text=text,
            presentation="automation-result", automation_result=note,
        ))]

    def replace_automation_note(self, note: dict[str, Any], text: str) -> list[Event]:
        """The note of a run written again, only where the conversation already shows it: no event when it does not
        (a long chat reads only its end, and an old note must not appear at the end of it)."""
        if f"{chat_rows.NOTE_ID_PREFIX}{note['runId']}" not in self._positions:
            return []
        return self.add_automation_note(note, text)

    def add_automation_card(self, card_id: str, card: dict[str, Any], text: str) -> list[Event]:
        """A card of an automation in a chat (`NoticeItem.automation_card`; `card["presentation"]` says which): a run
        that did not start, a wait that ended. `card_id` keeps one card per subject (written again, it replaces
        itself). `text` is the line an old client paints."""
        return [self._put(NoticeItem(
            id=chat_rows.card_item_id(card_id), level="info", text=text,
            presentation=card.get("presentation"), automation_card=card,
        ))]

    def first_item_at(self) -> int | None:
        """The earliest time among the items (None when none has one)."""
        times = [item.at for item in self.items if item.at is not None]
        return min(times) if times else None

    def restore_automation_rows(self, rows: list[dict[str, Any]]) -> None:
        """Put back the automation lines a chat kept (`automations/chat_rows.py`) among the items read from the
        saved conversation: each goes after the last item whose time is not later than its own (before them all
        when none is that old, after them all when none has a time). A line whose item is already here, or that no
        longer reads as a note or a card, is skipped. Shows no event: the snapshot is taken after the load."""
        has_dated = any(item.at is not None for item in self.items)
        inserted = False
        for row in sorted(rows, key=lambda r: r["at"]):
            item_id = row["id"]
            if item_id in self._positions:
                continue
            payload = row["payload"]
            if item_id.startswith(chat_rows.NOTE_ID_PREFIX):
                item = NoticeItem(
                    id=item_id, level="info", text=row["text"], at=row["at"],
                    presentation=row["presentation"] or None, automation_result=payload,
                )
            elif item_id.startswith((chat_rows.CARD_ID_PREFIX, chat_rows.CONNECTOR_OFFER_PREFIX)):
                item = NoticeItem(
                    id=item_id, level="info", text=row["text"], at=row["at"],
                    presentation=row["presentation"] or None, automation_card=payload,
                )
            else:
                continue
            index = self._slot_of(row["at"], has_dated)
            # What stands at or after the slot moves down one: the floor of the open turn keeps pointing at the
            # same item (or at the end, when the line closes the conversation).
            if index <= self._turn_floor:
                self._turn_floor += 1
            self.items.insert(index, item)
            self._positions[item_id] = -1  # a mark against a repeated id of `rows`; rebuilt below
            has_dated = True
            inserted = True
        if inserted:
            self._positions = {each.id: position for position, each in enumerate(self.items)}
            self.trim(force=True)

    def _slot_of(self, at: int, has_dated: bool) -> int:
        """Where a line of time `at` goes among the items."""
        for index in range(len(self.items) - 1, -1, -1):
            item_at = self.items[index].at
            if item_at is not None and item_at <= at:
                return index + 1
        return 0 if has_dated else len(self.items)

    def final_text(self) -> str | None:
        """The last words of the main agent in the turn that just ended, with `NO_REPLY` as the agent wrote it (the
        item keeps what came before it, and says it is quiet). None when the turn said nothing."""
        return self._last_words(self.items)

    @staticmethod
    def _last_words(items: list[Item]) -> str | None:
        for item in reversed(items):
            if isinstance(item, UserItem):
                if item.pending:
                    continue  # waiting in a bot's queue: it has not been sent, so it ends nothing
                return None
            if isinstance(item, TextItem) and item.parent_tool_use_id is None:
                if item.quiet:
                    visible = item.text.strip()
                    return f"{visible}\n\n{quiet.QUIET_MARKER}" if visible else quiet.QUIET_MARKER
                if item.text.strip():
                    return item.text
        return None

    def add_item_note(self, summary: str, note: dict[str, Any]) -> list[Event]:
        """The note a chat shows of a change on a bot's items (`NoticeItem.item_note`)."""
        return [self._put(NoticeItem(
            id=f"notice-{uuid.uuid4().hex}", level="info", text=summary, item_note=note
        ))]

    def _quiet_final(self, items: list[Item]) -> list[Event]:
        """The last words of the main agent in `items` (one turn), when they end in `NO_REPLY`:
        the marker leaves the text and the item says it is quiet."""
        for item in reversed(items):
            if isinstance(item, TextItem) and item.parent_tool_use_id is None and item.text.strip():
                if item.quiet or not quiet.is_quiet(item.text):
                    return []
                item.text = quiet.visible_text(item.text)
                item.quiet = True
                return [self._put(item)]
        return []

    def _quiet_turns(self) -> None:
        """After a load: each turn of a bot's conversation whose last words are quiet shows them
        without the marker (the saved conversation keeps it)."""
        turn: list[Item] = []
        for item in [*self.items, None]:
            if item is None or isinstance(item, UserItem):
                self._quiet_final(turn)
                turn = []
            else:
                turn.append(item)

    def expect_local_echo(self, text: str) -> None:
        """The app changed the model live: the CLI answers at the next turn with a
        `<local-command-stdout>Set model to ...` line; one such line is dropped
        per expectation. `text` only selects the prefix."""
        for prefix in ECHO_PREFIXES:
            if text.startswith(prefix):
                self._expected_echoes[prefix] = self._expected_echoes.get(prefix, 0) + 1

    def cancel_local_echo(self, text: str) -> None:
        """The change `expect_local_echo` announced was refused: no echo will come."""
        for prefix in ECHO_PREFIXES:
            if text.startswith(prefix) and self._expected_echoes.get(prefix, 0) > 0:
                self._expected_echoes[prefix] -= 1

    def clear_local_echo(self) -> None:
        self._expected_echoes.clear()

    def take_model_switch(self) -> tuple[str, str] | None:
        """(original, fallback) when a message just handled swapped the model of the session."""
        switch, self._model_switch = self._model_switch, None
        return switch

    def add_notice(self, level: NoticeLevel, text: str) -> list[Event]:
        """Notice raised by the app itself (e.g. the agent process failed)."""
        return [self._notice(level, text)]

    def load_history(
        self,
        entries: list[Any],
        tool_results: dict[str, dict[str, Any]] | None = None,
        compact_uuids: set[str] | None = None,
        *,
        live: bool = False,
        tool_times: dict[str, dict[str, int]] | None = None,
        entry_times: dict[str, int] | None = None,
        task_endings: dict[str, dict[str, Any]] | None = None,
        task_resumes: dict[str, int] | None = None,
        subagent_models: dict[str, str] | None = None,
        process_started_at: float | None = None,
        background_entries: list[Any] | None = None,
        background_launches: dict[str, str] | None = None,
        model_switches: list[dict[str, Any]] | None = None,
    ) -> None:
        """Rebuild items from a saved conversation (`get_session_messages`).

        `user` entries carry text, images or tool result blocks; each `assistant`
        entry carries one block in the API format, as in the live stream.

        `get_session_messages` follows a single `parentUuid` chain, so results of
        parallel tool calls are often missing from `entries`. `tool_results`
        (read from the raw transcript, by `tool_use_id`) completes them and adds
        `details` (`toolUseResult`). A tool still without a result gets
        `result_missing`. Base64 images are never kept. Entries in
        `compact_uuids` (`isCompactSummary`) become a "Conversa compactada" notice.

        With `live` (a session reattached to a process still running) nothing is
        declared lost: tools without a result stay pending, subagents and background
        commands keep running, and the entry uuids and assistant message ids are
        remembered so the replay of the same messages is dropped by `handle`.

        `tool_times` ({tool_use_id: {started_at, ended_at}}, epoch seconds, from the
        transcript timestamps) gives the subagents their times; without it they stay None.
        `entry_times` ({entry uuid: epoch seconds}) gives each item its `at`; an entry it
        does not list leaves `at` None.

        `task_endings` ({tool_use_id: {status, at, task_id, summary}}, from the transcript's
        `<task-notification>` texts) gives the subagents that ended while the app was not
        watching their final status, live or not: a reattached process never sends those
        notifications again. A subagent without one keeps running (live). `task_resumes`
        ({task_id: epoch seconds}) lists the SendMessage resumes: one later than the
        subagent's notification means it is running again (live only, as in the stream).
        Subagent cards still running take their real start as the base of SUBAGENT_MAX_SECONDS.
        Open Bash/Monitor launches instead restart that guard on live load; a known
        `process_started_at` excludes commands launched before this process (2 s tolerance).
        `background_entries` supplies launches outside the display window: only their open
        background state is kept; their messages and tool cards are never rendered here.
        `background_launches` ({tool_use_id: name}) also supplies launches before compaction,
        collected from the entire transcript independently of its visible message chain.
        `model_switches` ({after, at, subtype, data}) are the model swaps saved in the file: each
        is shown after the entry whose uuid is `after`.
        `subagent_models` ({tool_use_id: model}, from the subagents' own transcripts) gives
        the cards the model they ran on, over the one the Agent call asked for.
        """
        tool_results = tool_results or {}
        tool_times = tool_times or {}
        entry_times = entry_times or {}
        compact_uuids = compact_uuids or set()
        self._live = self._live or live
        self._loading = True
        self._load_origin = None
        self._load_run_origin = None
        # Live only: the output tokens the saved messages of the open turn already generated
        # (those after the last message of the user), by message id.
        saved_tokens: dict[str, int] = {}
        switches_after: dict[str, list[dict[str, Any]]] = {}
        for switch in model_switches or []:
            switches_after.setdefault(switch["after"], []).append(switch)
        for entry in entries:
            self._entry_time = entry_times.get(getattr(entry, "uuid", None) or "")
            if live:
                if getattr(entry, "uuid", None):
                    self._history_uuids.add(entry.uuid)
                raw_message = entry.message if isinstance(entry.message, dict) else {}
                message_id = raw_message.get("id")
                if entry.type == "assistant" and message_id:
                    self._history_message_ids.add(message_id)
                    usage = raw_message.get("usage")
                    tokens = usage.get("output_tokens") if isinstance(usage, dict) else None
                    if isinstance(tokens, int) and not isinstance(tokens, bool):
                        saved_tokens[message_id] = max(saved_tokens.get(message_id, 0), tokens)
                elif entry.type == "user" and _is_user_prompt(raw_message.get("content")):
                    saved_tokens.clear()
            message = entry.message if isinstance(entry.message, dict) else {}
            content = message.get("content")
            if entry.type == "user" and getattr(entry, "uuid", None) in compact_uuids:
                self.add_notice("info", COMPACTED_TEXT)
            elif entry.type == "user":
                if _is_user_prompt(content):
                    # The open turn (live load) starts at the last prompt: a tool left
                    # without a result before it is no longer running.
                    self._turn_floor = len(self.items)
                self._load_user(content, getattr(entry, "uuid", None))
            elif entry.type == "assistant" and isinstance(content, list):
                blocks = [b for b in (_block_from_dict(raw) for raw in content) if b is not None]
                if blocks:
                    self._on_assistant(
                        AssistantMessage(
                            content=blocks,
                            model=str(message.get("model") or ""),
                            message_id=message.get("id") or entry.uuid,
                            uuid=getattr(entry, "uuid", None),
                        )
                    )
            for switch in switches_after.get(getattr(entry, "uuid", None) or "", []):
                self._entry_time = switch.get("at")
                self._on_model_switch(switch["subtype"], switch["data"])
        self._loading = False
        self._load_origin = None
        self._load_run_origin = None
        self._entry_time = None
        self.close_open_items()
        if self._quiet_replies is not None and self._quiet_replies():
            self._quiet_turns()
        # After `close_open_items`, which zeroes the count. Limitation: a turn the CLI opened by
        # itself has no message of the user to mark its start, so the closing messages of the
        # turn before it are counted too; and the saved usage of a message still being written
        # may be lower than the final one.
        self._turn_tokens = dict(saved_tokens) if live else {}
        for item in self.items:
            if not isinstance(item, ToolItem):
                continue
            raw = tool_results.get(item.tool_use_id)
            if raw is not None:
                self._note_agent_id(item, raw.get("details"))
                if item.result is None:
                    item.result = {
                        "content": cap_content(omit_images(raw.get("content"))),
                        "is_error": raw.get("is_error"),
                        "details": slim_details(item.name, raw.get("details")),
                    }
                elif item.result.get("details") is None:
                    item.result["details"] = slim_details(item.name, raw.get("details"))
            item.result_missing = item.result is None and not live
            if item.subagent is not None:
                times = tool_times.get(item.tool_use_id) or {}
                item.subagent["started_at"] = times.get("started_at")
                item.subagent["last_activity_at"] = times.get("ended_at")
                model = (subagent_models or {}).get(item.tool_use_id)
                if model:
                    item.subagent["model"] = model
        if live:
            self._restore_backgrounds(
                tool_times, task_endings or {}, process_started_at,
                background_entries or [], tool_results, background_launches or {},
            )
        self._apply_task_endings(task_endings or {}, task_resumes or {}, live)
        for item in self.items:
            if not isinstance(item, ToolItem) or item.subagent is None:
                continue
            sub = item.subagent
            if not live and sub["status"] == "running":
                if item.result is None:
                    sub["status"] = "stopped"
                elif item.result.get("is_error"):
                    sub["status"] = "failed"
                else:
                    sub["status"] = "completed"
            if sub["status"] == "running" and sub["started_at"] is not None:
                # The guard counts from its last sign of life (the start, or a later
                # activity the transcript showed), not from this load.
                last_seen = max(sub["started_at"], sub["last_activity_at"] or 0)
                age = max(0.0, self._wall_clock() - last_seen)
                self._subagent_started[item.tool_use_id] = time.monotonic() - age
        self.trim(force=True)

    def load_messages(self, messages: Iterable[tuple[Any, int | None]]) -> None:
        """Rebuild items from messages a provider kept (Codex's saved history).

        Each message goes through `handle` as if it had just arrived, but the items
        take `at` (epoch seconds, None when unknown) as their time, and nothing is
        left streaming or open when it ends."""
        self._loading = True
        try:
            for message, at in messages:
                self._entry_time = at
                self.handle(message)
        finally:
            self._loading = False
            self._entry_time = None
        self.close_open_items()
        self.trim(force=True)

    def _background_calls(
        self, entries: list[Any], results: dict[str, dict[str, Any]],
    ) -> Iterator[tuple[str, str, dict[str, Any] | None]]:
        """Launch metadata only: do not build or retain cards for older messages."""
        for entry in entries:
            if entry.type != "assistant" or not isinstance(entry.message, dict):
                continue
            content = entry.message.get("content")
            if not isinstance(content, list):
                continue
            for block in content:
                if not isinstance(block, dict) or block.get("type") != "tool_use":
                    continue
                tool_id, name, input_ = block.get("id"), block.get("name"), block.get("input")
                if not isinstance(tool_id, str) or not isinstance(input_, dict):
                    continue
                if name == "Monitor" or (name == "Bash" and input_.get("run_in_background") is True):
                    yield tool_id, name, results.get(tool_id)

    def _restore_backgrounds(
        self, times: dict[str, dict[str, int]], endings: dict[str, dict[str, Any]],
        process_started_at: float | None, entries: list[Any], results: dict[str, dict[str, Any]],
        launches: dict[str, str],
    ) -> None:
        """Restore successful open launches that belong to the reattached process.

        Without its start time, keep open commands conservatively. With a known start,
        missing launch times cannot establish that this process launched the command.
        The three-hour guard restarts here, as it does for the reattached turn.
        """
        ended_tasks = {end["task_id"] for end in endings.values() if end.get("task_id")}
        visible = ((item.tool_use_id, item.name, item.result)
                   for item in self.items if isinstance(item, ToolItem) and (
                       item.name == "Monitor" or (
                           item.name == "Bash" and item.input.get("run_in_background") is True)))
        compacted = ((tool_id, name, results.get(tool_id)) for tool_id, name in launches.items())
        for tool_id, name, result in chain(visible, self._background_calls(entries, results), compacted):
            if tool_id in self._backgrounds:
                continue
            if result is None or result.get("is_error"):
                continue
            details = result.get("details")
            task_id = details.get("backgroundTaskId" if name == "Bash" else "taskId") \
                if isinstance(details, dict) else None
            if not isinstance(task_id, str) or not task_id:
                task_id = None
            if tool_id in endings or (task_id is not None and (
                task_id in endings or task_id in ended_tasks
            )):
                continue
            started = times.get(tool_id, {}).get("started_at")
            if process_started_at is not None and (
                started is None or started < process_started_at - 2
            ):
                continue
            state = {"task_id": task_id, "status": "running", "summary": None}
            self._backgrounds[tool_id] = state
            self._subagent_started[tool_id] = time.monotonic()
            if task_id is not None:
                self._task_tools[task_id] = tool_id
            tool = self._tool_item(tool_id)
            if tool is not None:
                tool.background = state

    def _apply_task_endings(
        self, endings: dict[str, dict[str, Any]], resumes: dict[str, int], live: bool
    ) -> None:
        """Give the subagent cards the status of their `<task-notification>` (see `load_history`)."""
        by_task = {e["task_id"]: e for e in endings.values() if e.get("task_id")}
        for item in self.items:
            if not isinstance(item, ToolItem) or item.subagent is None:
                continue
            sub = item.subagent
            # Insertion order: the first `agentId` the result named comes first.
            task_ids = {t: None for t, tool_use_id in self._task_tools.items()
                        if tool_use_id == item.tool_use_id}
            if sub["task_id"]:
                task_ids[sub["task_id"]] = None
            found = [e for e in (endings.get(item.tool_use_id),
                                 *(by_task.get(t) for t in task_ids)) if e is not None]
            end = max(found, key=lambda e: -1 if e.get("at") is None else e["at"], default=None)
            if end is not None and end.get("task_id"):
                self._task_tools.setdefault(end["task_id"], item.tool_use_id)
                sub["task_id"] = sub["task_id"] or end["task_id"]
                task_ids[end["task_id"]] = None
            result = item.result
            details = result.get("details") if result is not None else None
            background = _is_background_launch(details)
            if not sub["task_id"] and task_ids and background:
                # No Task* message in the transcript (a card still running when the app
                # reattached): the `agentId` of the result is what lets "Stop subagents"
                # reach it. A synchronous Agent result carries one too, but it is no task.
                sub["task_id"] = next(iter(task_ids))
            resumed_ids = [t for t in task_ids if t in resumes]
            resumed = max((resumes[t] for t in resumed_ids), default=None)
            stopped = end is not None and _SUBAGENT_STATUS.get(str(end.get("status"))) == "stopped"
            if resumed is not None and (end is None or end.get("at") is None or resumed > end["at"]
                                        or (stopped and resumed == end["at"])):
                # Woken by a SendMessage after it ended (or with no notification at all).
                # Times are whole seconds: a stop and the resume that follows it can
                # share one, and taking it as stopped would let the idle close kill it.
                if live:
                    sub["task_id"] = sub["task_id"] or max(resumed_ids, key=resumes.__getitem__)
                    sub["status"] = "running"
                    sub["started_at"] = resumed
                    sub["last_activity_at"] = resumed
                continue
            if end is None and live and result is not None and isinstance(details, dict) \
                    and not background:
                # A synchronous call that already returned and nothing woke it again:
                # no notification will ever come, so it is over (as when not live). Without
                # `details` we cannot tell it from a background launch: it stays running.
                sub["status"] = "failed" if result.get("is_error") else "completed"
                continue
            if end is None:
                continue
            status = _SUBAGENT_STATUS.get(str(end.get("status")))
            if status is None or status == "running":
                continue
            sub["status"] = status
            sub["summary"] = end.get("summary") or sub["summary"]
            if end.get("at") is not None:
                sub["last_activity_at"] = end["at"]

    def _load_user(self, content: Any, entry_uuid: str | None = None) -> None:
        """`entry_uuid`: the id the file gives the message. The item takes it, so the same
        message coming again live (the agentd replays what the backend never acknowledged)
        replaces this item instead of repeating it."""
        if isinstance(content, str):
            content = [{"type": "text", "text": content}]
        if not isinstance(content, list):
            return
        texts: list[str] = []
        images: list[dict[str, Any]] = []
        notices: list[str] = []
        terminal_run: dict[str, Any] | None = None
        snippets: list[str] = []
        raw_texts: list[str] = []
        notes_kinds: list[str] = []
        for raw in content:
            if not isinstance(raw, dict):
                continue
            kind = raw.get("type")
            if kind == "text":
                # A bot's turn notes come before the words and are not part of them.
                words, block_kinds = botnotes.split(raw.get("text") or "")
                notes_kinds.extend(note for note in block_kinds if note not in notes_kinds)
                raw_texts.append(words)
                # The terminal formats come first: their output may hold reserved tags
                # (`<system-reminder>`...) that the classification would act on.
                block_run, block_snippets, block_text = _split_terminal(words)
                if block_run is not None and terminal_run is None:
                    terminal_run = block_run
                snippets.extend(block_snippets)
                text, notice = (
                    _classify_user_text(block_text) if block_text else ("", None)
                )
                if notice:
                    notices.append(notice)
                if text:
                    texts.append(text)
            elif kind in ("image", "document"):
                images.append(_media_marker(raw))
        # A saved conversation has no result: the mark the CLI writes says the turn was stopped.
        if INTERRUPTED_TEXT in notices:
            self.last_turn_stopped = True
        elif texts or notices:
            self.last_turn_stopped = False
        item = UserItem(
            id=f"user-{entry_uuid or uuid.uuid4().hex}",
            text="\n".join(texts),
            images=images,
            terminal_run=terminal_run,
            terminal_snippets=snippets,
            bot_notes=notes_kinds,
        )
        if len(raw_texts) == 1 and not terminal_run and not snippets:
            # Plain text: a card of the orchestration is told by its exact text.
            lookup = self._origin_for_load()
            if lookup is not None:
                item.origin = lookup(raw_texts[0])
            if item.origin is None and self._run_origin_snapshot is not None:
                if self._load_run_origin is None:
                    self._load_run_origin = self._run_origin_snapshot()
                item.origin = self._load_run_origin(raw_texts[0], entry_uuid)
        if item.text.strip() or images or item.terminal_run or item.terminal_snippets:
            if item.origin is None and not terminal_run and not snippets:
                item.kickoff = self._is_kickoff(item.text)
            self._put(item)
        for notice in notices:
            self.add_notice("info", notice)
        for raw in content:
            if not isinstance(raw, dict) or raw.get("type") != "tool_result":
                continue
            if self._tool_item(str(raw.get("tool_use_id"))) is None:
                continue
            if entry_uuid:
                self._uuid_results.setdefault(entry_uuid, []).append(raw["tool_use_id"])
            self._attach_tool_result(
                ToolResultBlock(
                    tool_use_id=raw["tool_use_id"],
                    content=omit_images(raw.get("content")),
                    is_error=raw.get("is_error"),
                ),
                None,
            )

    def _origin_for_load(self) -> Callable[[str], dict[str, Any] | None] | None:
        if self._origin_snapshot is None:
            return self._origin_of
        if self._load_origin is None:
            self._load_origin = self._origin_snapshot()
        return self._load_origin

    def handle(self, message: Any) -> list[Event]:
        events = self._handle(message)
        self.trim(force=isinstance(message, ResultMessage) and bool(self._extra_items or self._extra_bytes))
        return events

    def _handle(self, message: Any) -> list[Event]:
        if isinstance(message, (AssistantMessage, UserMessage)) and \
                getattr(message, "uuid", None) in self._retracted_uuids:
            return []  # withdrawn by the CLI before it arrived
        parent = getattr(message, "parent_tool_use_id", None)
        if parent is not None and parent in self._retracted_tools:
            return self._follow_orphan(message, parent)
        if isinstance(message, (AssistantMessage, UserMessage)) and \
                getattr(message, "uuid", None) in self._history_uuids:
            return self._close_stream_of(message)
        if isinstance(message, StreamEvent):
            return self._on_stream_event(message)
        if isinstance(message, AssistantMessage):
            return self._on_assistant(message)
        if isinstance(message, UserMessage):
            return self._on_user(message)
        if isinstance(message, ResultMessage):
            return self._on_result(message)
        if isinstance(message, RateLimitEvent):
            return self._on_rate_limit(message)
        if isinstance(message, SystemMessage):
            return self._on_system(message)
        return []

    def _follow_orphan(self, message: Any, parent: str) -> list[Event]:
        """A subagent whose call was withdrawn goes on talking: nothing of it is shown, nor of
        what it launches. It is still a sign of life of the work being counted."""
        if isinstance(message, AssistantMessage):
            self._retracted_tools.update(
                block.id for block in message.content
                if isinstance(block, (ToolUseBlock, ServerToolUseBlock))
            )
        if parent in self._backgrounds:
            self._subagent_started[parent] = time.monotonic()
        return []

    def _close_stream_of(self, message: Any) -> list[Event]:
        """A message already loaded from disk came again: only end its open stream item."""
        stream = self._streams.get(getattr(message, "parent_tool_use_id", None))
        message_id = getattr(message, "message_id", None)
        if stream is None or stream.message_id != message_id or stream.open_index is None:
            return []
        item = self.get(f"{message_id}:{stream.open_index}")
        stream.finalized.add(stream.open_index)
        if item is None or not getattr(item, "streaming", False):
            return []
        item.streaming = False  # type: ignore[union-attr]
        return [self._put(item)]

    # Items -----------------------------------------------------------------

    def _put(self, item: Item) -> Event:
        if isinstance(item, ToolItem):
            # A Write of a big file would otherwise weigh on every snapshot.
            item.input = _cut_strings(item.input, TOOL_INPUT_STRING_LIMIT)
        position = self._positions.get(item.id)
        if item.at is None:
            before = self.items[position].at if position is not None else None
            if before is not None:
                item.at = before
            elif self._loading:
                item.at = self._entry_time
            else:
                item.at = int(self._wall_clock())
        if position is None:
            self._positions[item.id] = len(self.items)
            self.items.append(item)
        else:
            self.items[position] = item
        if isinstance(item, ToolItem):
            self._tools[item.tool_use_id] = item.id
            if item.name in SUBAGENT_TOOLS:
                item.subagent = self._subagent_for(item)
            # The block is sent again by the final assistant message: keep the state.
            item.background = self._backgrounds.get(item.tool_use_id)
        data = asdict(item)
        if not self._loading:
            self._window_bytes += len(json.dumps(data)) + 2
        return Event("item.upsert", data)

    def _subagent_for(self, item: ToolItem) -> dict[str, Any]:
        sub = self._subagents.get(item.tool_use_id)
        if sub is None or "subagent_type" not in sub:
            now = int(self._wall_clock())
            sub = {
                "task_id": None,
                "subagent_type": None,
                "description": None,
                "status": "running",
                "last_activity": None,
                "usage": None,
                "summary": None,
                # The model it runs on: the one the Agent call asked for until its first
                # message names the real one.
                "model": None,
                "started_at": now,
                "last_activity_at": now,
                **(sub or {}),  # restore task and status from an evicted Agent
            }
            self._subagents[item.tool_use_id] = sub
            self._subagent_started[item.tool_use_id] = time.monotonic()
        if sub["subagent_type"] is None and isinstance(item.input.get("subagent_type"), str):
            sub["subagent_type"] = item.input["subagent_type"]
        if sub["description"] is None and isinstance(item.input.get("description"), str):
            sub["description"] = item.input["description"]
        if sub["model"] is None:
            asked = item.input.get("model")
            # "inherit" (the default) names no model: wait for the subagent's own messages.
            if isinstance(asked, str) and asked.strip() and asked.strip().lower() != "inherit":
                sub["model"] = asked.strip()
        return sub

    def _notice(self, level: NoticeLevel, text: str) -> Event:
        return self._put(NoticeItem(id=f"notice-{uuid.uuid4().hex}", level=level, text=text))

    def _tool_item(self, tool_use_id: str) -> ToolItem | None:
        item_id = self._tools.get(tool_use_id)
        item = self.get(item_id) if item_id else None
        return item if isinstance(item, ToolItem) else None

    # Stream events ---------------------------------------------------------

    def _on_stream_event(self, message: StreamEvent) -> list[Event]:
        event = message.event
        kind = event.get("type")
        parent = message.parent_tool_use_id
        if kind == "message_start":
            message_id = (event.get("message") or {}).get("id")
            if message_id in self._history_message_ids:
                self._skipped_streams.add(parent)
                return []
            self._skipped_streams.discard(parent)
            self._streams[parent] = _Stream(
                message_id=message_id, model=(event.get("message") or {}).get("model")
            )
            return []
        if parent in self._skipped_streams:
            return []
        if self._live and parent not in self._streams and kind in _BLOCK_EVENTS:
            # The replay began after this message's `message_start` (an earlier block was
            # already acked): its message id is unknown, so inventing one would show the
            # reply twice. Skip the stream; the complete message still creates the item.
            self._skipped_streams.add(parent)
            return []
        if kind == "message_delta":
            stream = self._streams.get(parent)
            if stream is None:
                return []
            if (event.get("delta") or {}).get("stop_reason") == "refusal":
                stream.refused = True
            usage = event.get("usage")
            if parent is None and stream.message_id is not None and isinstance(usage, dict):
                return self._note_tokens(stream.message_id, usage.get("output_tokens"))
            return []
        if kind == "message_stop":
            stream = self._streams.get(parent)
            if stream is not None:
                stream.stopped = True
            return []
        if kind == "content_block_start":
            return self._on_block_start(parent, event)
        if kind == "content_block_delta":
            return self._on_block_delta(parent, event)
        if kind == "content_block_stop":
            stream = self._streams.get(parent)
            if stream is not None and stream.open_index == event.get("index"):
                stream.open_index = None
        return []

    def _note_tokens(self, message_id: str, tokens: Any) -> list[Event]:
        """The message generated `tokens` output tokens so far (cumulative, never lowers)."""
        if (
            not isinstance(tokens, int)
            or isinstance(tokens, bool)
            or tokens <= self._turn_tokens.get(message_id, 0)
            or message_id in self._history_message_ids
        ):
            return []
        self._turn_tokens[message_id] = tokens
        return [Event("turn.tokens", {"output_tokens": self.turn_output_tokens})]

    def _on_block_start(self, parent: str | None, event: dict[str, Any]) -> list[Event]:
        stream = self._streams.setdefault(parent, _Stream())
        if stream.message_id is None:
            stream.message_id = f"msg-{uuid.uuid4().hex}"
        index = event.get("index", 0)
        block = event.get("content_block") or {}
        stream.open_index = index
        message_id = stream.message_id
        self._next_index[message_id] = max(self._next_index.get(message_id, 0), index + 1)

        item_id = f"{message_id}:{index}"
        block_type = block.get("type")
        item: Item
        if block_type in _TEXT_BLOCKS:
            item = TextItem(item_id, block.get("text", ""), True, parent)
        elif block_type in _THINKING_BLOCKS:
            item = ThinkingItem(item_id, block.get("thinking", ""), True, parent)
        elif block_type in _TOOL_BLOCKS and block.get("id"):
            item = ToolItem(
                id=item_id,
                tool_use_id=block["id"],
                name=block.get("name", ""),
                input=block.get("input") or {},
                result=None,
                streaming=True,
                parent_tool_use_id=parent,
            )
        else:
            # Server tool results and unknown blocks get no item of their own.
            return []
        return [self._put(item)]

    def _on_block_delta(self, parent: str | None, event: dict[str, Any]) -> list[Event]:
        stream = self._streams.get(parent)
        if stream is None or stream.message_id is None:
            return []
        item = self.get(f"{stream.message_id}:{event.get('index')}")
        if item is None or not getattr(item, "streaming", False):
            return []
        delta = event.get("delta") or {}
        if delta.get("type") == "text_delta" and isinstance(item, TextItem):
            chunk = delta.get("text", "")
        elif delta.get("type") == "thinking_delta" and isinstance(item, ThinkingItem):
            chunk = delta.get("thinking", "")
        else:
            return []
        item.text += chunk
        self._window_bytes += len(json.dumps(chunk)) - 2
        return [Event("item.append", {"item_id": item.id, "text": chunk})]

    # Assistant and user messages ------------------------------------------

    def _on_assistant(self, message: AssistantMessage) -> list[Event]:
        if message.error:
            self._turn_error_shown = True
            event = self._notice("error", _assistant_error_text(message))
            if message.uuid:
                self._uuid_items.setdefault(message.uuid, []).append(event.data["id"])
            return [event]

        parent = message.parent_tool_use_id
        message_id = message.message_id or message.uuid or f"msg-{uuid.uuid4().hex}"
        stream = self._streams.get(parent)
        events: list[Event] = []
        if parent is not None:
            events.extend(self._note_alive(parent))
            events.extend(self._note_model(parent, message.model))
        elif message.usage:
            events.extend(self._note_tokens(message_id, message.usage.get("output_tokens")))
        for block in message.content:
            if (
                stream is not None
                and stream.message_id == message_id
                and stream.open_index is not None
                and stream.open_index not in stream.finalized
            ):
                index = stream.open_index
                stream.finalized.add(index)
            else:
                index = self._next_index.get(message_id, 0)
            self._next_index[message_id] = max(self._next_index.get(message_id, 0), index + 1)
            events.extend(self._apply_block(block, f"{message_id}:{index}", parent))
            self._whole_blocks.add(
                self._tools.get(block.id, f"{message_id}:{index}")
                if isinstance(block, (ToolUseBlock, ServerToolUseBlock))
                else f"{message_id}:{index}"
            )
            if message.uuid:
                self._note_source(message.uuid, block, f"{message_id}:{index}")
        return events

    def _note_source(self, message_uuid: str, block: Any, item_id: str) -> None:
        """Keep what the block of a message put in the conversation (see `_retract`)."""
        if isinstance(block, (ToolResultBlock, ServerToolResultBlock)) and self.get(item_id) is None:
            self._uuid_results.setdefault(message_uuid, []).append(block.tool_use_id)
            return
        if isinstance(block, (ToolUseBlock, ServerToolUseBlock)):
            item_id = self._tools.get(block.id, item_id)
        self._uuid_items.setdefault(message_uuid, []).append(item_id)

    def _note_model(self, tool_use_id: str, model: str) -> list[Event]:
        """A message of the subagent names the model it really runs on."""
        state = self._subagents.get(tool_use_id)
        tool = self._tool_item(tool_use_id)
        if state is None or tool is None or not model or model == "<synthetic>":
            return []
        if state["model"] == model:
            return []
        state["model"] = model
        return [self._put(tool)]

    def _apply_block(self, block: Any, item_id: str, parent: str | None) -> list[Event]:
        if isinstance(block, TextBlock):
            return [self._put(TextItem(item_id, block.text, False, parent))]
        if isinstance(block, ThinkingBlock):
            return [self._put(ThinkingItem(item_id, block.thinking, False, parent))]
        if isinstance(block, (ToolUseBlock, ServerToolUseBlock)):
            existing = self._tool_item(block.id)
            return [
                self._put(
                    ToolItem(
                        id=existing.id if existing else item_id,
                        tool_use_id=block.id,
                        name=block.name,
                        input=block.input,
                        result=existing.result if existing else None,
                        streaming=False,
                        parent_tool_use_id=parent,
                    )
                )
            ]
        if isinstance(block, ServerToolResultBlock):
            content_type = str(block.content.get("type", ""))
            result = {
                "content": block.content,
                "is_error": content_type.endswith("_error"),
                "details": None,
            }
            tool = self._tool_item(block.tool_use_id)
            if tool is not None:
                tool.result = result
                tool.streaming = False
                return [self._put(tool)]
            return [
                self._put(
                    ToolItem(
                        id=item_id,
                        tool_use_id=block.tool_use_id,
                        name=content_type or "server_tool",
                        input={},
                        result=result,
                        streaming=False,
                        parent_tool_use_id=parent,
                    )
                )
            ]
        if isinstance(block, ToolResultBlock):
            return self._attach_tool_result(block, None)
        return []

    def _on_user(self, message: UserMessage) -> list[Event]:
        events: list[Event] = []
        origin = message.origin or {}
        if message.parent_tool_use_id is not None:
            events.extend(self._note_alive(message.parent_tool_use_id))
        elif origin.get("kind") == "codex_replay" and isinstance(message.content, str):
            return self.add_user_message(
                message.content, origin.get("images"), message_id=message.uuid
            )
        elif origin.get("kind") == "human":
            return [*events, *self._on_remote_user(message)]
        # Plain text is the echo of what the user sent; add_user_message has it.
        # Output of a local command (e.g. after set_model) becomes a notice.
        if isinstance(message.content, str):
            if "<local-command-stdout>" not in message.content:
                return events
            output = _STDOUT.sub("", message.content).strip()
            prefix = next((p for p in ECHO_PREFIXES if output.startswith(p)), None)
            if prefix is not None and self._expected_echoes.get(prefix, 0) > 0:
                self._expected_echoes[prefix] -= 1
                return events
            return [*events, self._notice("info", output)] if output else events
        for block in message.content:
            if isinstance(block, ToolResultBlock):
                events.extend(self._attach_tool_result(block, message.tool_use_result))
                if message.uuid:
                    self._uuid_results.setdefault(message.uuid, []).append(block.tool_use_id)
        return events

    def _on_remote_user(self, message: UserMessage) -> list[Event]:
        """A message typed in the phone: the CLI echoes it with origin kind "human"
        (the app's own messages come back with origin None and are ignored). Images
        sent from the phone are left out."""
        if isinstance(message.content, str):
            raw_texts = [message.content]
        else:
            raw_texts = [
                block.text if isinstance(block, TextBlock) else block.get("text") or ""
                for block in message.content
                if isinstance(block, TextBlock)
                or (isinstance(block, dict) and block.get("type") == "text")
            ]
        texts = [text for raw in raw_texts if (text := _classify_user_text(raw)[0])]
        if not texts:
            return []
        uuid_ = message.uuid or uuid.uuid4().hex
        item = UserItem(id=f"user-{uuid_}", text="\n".join(texts), remote=True)
        return [self._put(item)]

    def _attach_tool_result(
        self, block: ToolResultBlock, details: dict[str, Any] | None
    ) -> list[Event]:
        tool = self._tool_item(block.tool_use_id)
        if tool is None:
            if block.tool_use_id in self._retracted_tools:
                return []
            return [
                self._notice(
                    "warning",
                    f"Chegou o resultado de uma ferramenta desconhecida ({block.tool_use_id}).",
                )
            ]
        tool.result = {
            # No base64 on the stream: the screen fetches the picture when it needs it.
            "content": cap_content(omit_images(block.content)),
            "is_error": block.is_error,
            "details": slim_details(tool.name, details),
        }
        tool.streaming = False
        if tool.subagent is not None:
            tool.subagent["last_activity_at"] = int(self._wall_clock())
        if block.is_error and tool.subagent is not None and tool.subagent["status"] == "running":
            tool.subagent["status"] = "failed"
        self._note_agent_id(tool, details)
        events = [self._put(tool)]
        if tool.name == "SendMessage" and not block.is_error:
            events.extend(self._resume_subagent(details))
        if tool.name == "TaskStop" and not block.is_error:
            events.extend(self._end_stopped_task(details))
        return events

    def _end_stopped_task(self, details: dict[str, Any] | None) -> list[Event]:
        """The model stopped a task with TaskStop: the CLI sends no task notification for a
        background Bash/Monitor stopped this way, so the result (`task_id`) ends its card."""
        task_id = details.get("task_id") if isinstance(details, dict) else None
        tool_use_id = self._task_tools.get(task_id) if isinstance(task_id, str) else None
        if tool_use_id is None:
            return []
        state = self._backgrounds.get(tool_use_id) or self._subagents.get(tool_use_id)
        if state is None or state["status"] != "running":
            return []
        state["status"] = "stopped"
        tool = self._tool_item(tool_use_id)
        return [self._put(tool)] if tool is not None else []

    def _note_agent_id(self, tool: ToolItem, details: Any) -> None:
        """The Agent/Task result names the task (`agentId`): a later SendMessage
        resume finds the card by it even without any Task* message."""
        agent_id = details.get("agentId") if isinstance(details, dict) else None
        if tool.name in SUBAGENT_TOOLS and isinstance(agent_id, str) and agent_id:
            self._task_tools.setdefault(agent_id, tool.tool_use_id)

    def _resume_subagent(self, details: dict[str, Any] | None) -> list[Event]:
        """SendMessage woke a subagent that had ended: its Agent/Task card runs again."""
        task_id = details.get("resumedAgentId") if isinstance(details, dict) else None
        tool_use_id = self._task_tools.get(task_id) if isinstance(task_id, str) else None
        tool = self._tool_item(tool_use_id) if tool_use_id else None
        if tool_use_id not in self._subagents:
            return []
        # A card loaded from history has no task_id; stopping it needs one.
        self._subagents[tool_use_id]["task_id"] = task_id
        self._subagents[tool_use_id]["status"] = "running"
        self._subagents[tool_use_id]["started_at"] = int(self._wall_clock())
        self._subagents[tool_use_id]["last_activity_at"] = int(self._wall_clock())
        self._subagent_started[tool_use_id] = time.monotonic()
        self._lapsed.discard(tool_use_id)
        return [self._put(tool)] if tool is not None else []

    # System, result, rate limit ------------------------------------------

    def _on_task(self, message: SystemMessage) -> list[Event]:
        """Task* messages update the subagent card of the Agent/Task call, or the
        background state of a Bash/Monitor call. Tasks the CLI keeps for itself (`ambient`,
        `skip_transcript`: artifact live updates, presence) are not work and are ignored;
        their later messages repeat the flag."""
        if message.data.get("ambient") is True or message.data.get("skip_transcript") is True:
            return []
        task_id = getattr(message, "task_id", None)
        tool_use_id = getattr(message, "tool_use_id", None)
        tool = self._tool_item(tool_use_id) if tool_use_id else None
        if tool is None and tool_use_id in self._backgrounds:
            return self._on_background_task(message, None, tool_use_id)
        if (tool is None and tool_use_id not in self._subagents) or (
            tool is not None and tool.name not in SUBAGENT_TOOLS | BACKGROUND_TOOLS
        ):
            # After a SendMessage resume the CLI names the SendMessage call, not the
            # Agent/Task one; the card is still the one that started the task.
            # `task_updated` carries no tool_use_id at all.
            tool_use_id = self._task_tools.get(task_id)
            tool = self._tool_item(tool_use_id) if tool_use_id else None
        if tool is None:
            if tool_use_id in self._backgrounds:
                return self._on_background_task(message, None, tool_use_id)
            # A completed Agent can be resumed long after its card left the window.
            sub = self._subagents.get(tool_use_id)
            if sub is not None:
                self._touch(tool_use_id, sub)
                self._task_tools[task_id] = tool_use_id
                sub["task_id"] = task_id
                if isinstance(message, TaskStartedMessage):
                    sub["status"] = "running"
                    sub["started_at"] = int(self._wall_clock())
                elif isinstance(message, TaskUpdatedMessage):
                    status = message.status or message.patch.get("status")
                    sub["status"] = _SUBAGENT_STATUS.get(str(status), sub["status"])
                elif isinstance(message, TaskNotificationMessage):
                    sub["status"] = _SUBAGENT_STATUS.get(message.status, sub["status"])
            return []
        if tool.name in BACKGROUND_TOOLS:
            return self._on_background_task(message, tool, tool.tool_use_id)
        if tool.name not in SUBAGENT_TOOLS:
            return []
        self._task_tools[task_id] = tool.tool_use_id
        sub = self._subagent_for(tool)
        self._touch(tool.tool_use_id, sub)
        sub["task_id"] = task_id
        sub["last_activity_at"] = int(self._wall_clock())
        if isinstance(message, TaskStartedMessage):
            if (message.data.get("is_backgrounded") is False
                    and tool.input.get("run_in_background") is not True):
                self._foreground_subagents.add(tool.tool_use_id)
            else:
                self._foreground_subagents.discard(tool.tool_use_id)
            sub["subagent_type"] = message.data.get("subagent_type") or sub["subagent_type"]
            sub["description"] = message.description or sub["description"]
            sub["status"] = "running"
        elif isinstance(message, TaskProgressMessage):
            # `description` here describes the current action ("Running cd ..."), not
            # the task: the card title (`sub["description"]`) is the one from the launch.
            # The description is more informative than the bare tool name.
            sub["last_activity"] = (
                message.description or message.last_tool_name or sub["last_activity"]
            )
            sub["usage"] = dict(message.usage) if message.usage else sub["usage"]
        elif isinstance(message, TaskUpdatedMessage):
            status = message.status or message.patch.get("status")
            sub["status"] = _SUBAGENT_STATUS.get(str(status), sub["status"])
        elif isinstance(message, TaskNotificationMessage):
            sub["status"] = _SUBAGENT_STATUS.get(message.status, sub["status"])
            sub["summary"] = message.summary
            if message.usage:
                sub["usage"] = dict(message.usage)
        return [self._put(tool)]

    def _on_background_task(
        self, message: SystemMessage, tool: ToolItem | None, tool_use_id: str,
    ) -> list[Event]:
        """Track a Monitor on any `task_started`; Bash requires a backgrounded call.
        Messages about a call never started that way are ignored."""
        task_id = message.task_id  # type: ignore[attr-defined]
        state = self._backgrounds.get(tool_use_id)
        if state is not None:
            self._subagent_started[tool_use_id] = time.monotonic()
        if state is None:
            if tool is None or not isinstance(message, TaskStartedMessage):
                return []
            if not (
                tool.name == "Monitor"
                or message.data.get("is_backgrounded") is True
                or tool.input.get("run_in_background") is True
            ):
                return []
            state = {"task_id": task_id, "status": "running", "summary": None}
            self._backgrounds[tool_use_id] = state
            self._subagent_started[tool_use_id] = time.monotonic()
            self._task_tools[task_id] = tool_use_id
        elif isinstance(message, TaskStartedMessage):
            # A restored launch may not have had an id until this replay.
            state["task_id"] = task_id
            self._task_tools[task_id] = tool_use_id
        elif isinstance(message, TaskUpdatedMessage):
            status = message.status or message.patch.get("status")
            state["status"] = _SUBAGENT_STATUS.get(str(status), state["status"])
        elif isinstance(message, TaskNotificationMessage):
            state["status"] = _SUBAGENT_STATUS.get(message.status, state["status"])
            state["summary"] = message.summary or state["summary"]
        else:
            return []
        return [self._put(tool)] if tool is not None else []

    def _on_system(self, message: SystemMessage) -> list[Event]:
        if isinstance(
            message,
            (TaskStartedMessage, TaskProgressMessage, TaskUpdatedMessage, TaskNotificationMessage),
        ):
            return self._on_task(message)
        if message.subtype == "background_tasks_changed":
            return self._on_background_tasks(message.data)
        if message.subtype in MODEL_SWITCH_SUBTYPES:
            return self._on_model_switch(message.subtype, message.data)
        if message.subtype != "init":
            return []
        data = message.data
        self.init = SessionInit(
            session_id=data.get("session_id"),
            model=data.get("model"),
            permission_mode=data.get("permissionMode"),
            mcp_servers=_init_mcp_servers(data.get("mcp_servers")),
        )
        return [Event("session.init", asdict(self.init))]

    # Model swaps by the CLI ------------------------------------------------

    def _on_model_switch(self, subtype: str, data: dict[str, Any]) -> list[Event]:
        """The CLI swapped the model: withdraw what it says it withdrew and tell the person.
        The same event again (a replay, or one already read from the file) adds no notice and
        swaps nothing: what the process is on now is asked to it."""
        event_id = data.get("uuid") if isinstance(data.get("uuid"), str) else None
        if event_id in self._retracted_uuids:
            return []  # a provisional swap a later one withdrew
        if not self._loading and event_id is not None:
            if event_id in self._seen_switches:
                return []
            self._seen_switches.add(event_id)
        item_id = f"notice-model-{event_id or uuid.uuid4().hex}"
        shown = item_id in self._positions
        events: list[Event] = []
        if subtype == "model_refusal_fallback":
            raw = data.get("retracted_message_uuids")
            listed = isinstance(raw, list)
            uuids = [u for u in raw if isinstance(u, str)] if listed else []
            events = self._retract(uuids, self._take_refused_responses(data), listed=listed)
        elif subtype == "model_fallback":
            events = self._drop_unfinished(data.get("fallback_model"))
        if not shown:
            level, text = _model_switch_notice(subtype, data)
            events.append(self._put(NoticeItem(id=item_id, level=level, text=text)))
            if event_id is not None:
                # A later swap of the same request withdraws this one by its uuid.
                self._uuid_items[event_id] = [item_id]
        original, fallback = data.get("original_model"), data.get("fallback_model")
        if (
            not shown
            and not self._loading
            and subtype == "model_refusal_fallback"
            and data.get("scope") != "local"
            and isinstance(original, str)
            and isinstance(fallback, str)
        ):
            self._model_switch = (original, fallback)
        return events

    def _take_refused_responses(self, data: dict[str, Any]) -> list[str]:
        """Ids of the responses being written that the refusal withdraws: those that ended
        refused and, for a swap of the session, the main one still unfinished. Their half-written
        blocks have no uuid the event could name."""
        fallback = data.get("fallback_model")
        session_wide = data.get("scope") != "local"
        found: list[str] = []
        for parent, stream in list(self._streams.items()):
            unfinished = (
                session_wide and parent is None and not stream.stopped
                and not same_model(stream.model, fallback)
            )
            if stream.message_id is not None and (stream.refused or unfinished):
                found.append(stream.message_id)
                del self._streams[parent]
        return found

    def _drop_unfinished(self, fallback: Any) -> list[Event]:
        """The request is made again elsewhere: a block still streaming will never finish."""
        stream = self._streams.get(None)
        if stream is None or stream.message_id is None or stream.stopped \
                or same_model(stream.model, fallback):
            return []
        prefix = f"{stream.message_id}:"
        del self._streams[None]
        return self._remove_items({
            item.id for item in self.items
            if item.id.startswith(prefix) and getattr(item, "streaming", False)
        })

    def _retract(
        self, uuids: list[str], message_ids: list[str], *, listed: bool
    ) -> list[Event]:
        """Take out what the messages `uuids` put in the conversation, and what was being written
        of the responses `message_ids` (all of them when the CLI `listed` no uuids at all). An
        unknown or already withdrawn uuid does nothing."""
        item_ids: set[str] = set()
        answered: list[str] = []
        if self._loading:
            # The uuids of the blocks of a saved message are derived from it: like the CLI, only
            # the first 24 characters are compared.
            stems = {u[:24] for u in uuids}
            known = self._uuid_items.keys() | self._uuid_results.keys()
            uuids = [*uuids, *(u for u in known if u[:24] in stems and u not in uuids)]
        for message_uuid in uuids:
            self._retracted_uuids.add(message_uuid)
            item_ids.update(self._uuid_items.pop(message_uuid, []))
            answered.extend(self._uuid_results.pop(message_uuid, []))
        prefixes = tuple(f"{message_id}:" for message_id in message_ids)
        if prefixes:
            item_ids.update(
                item.id for item in self.items
                if item.id.startswith(prefixes) and not (listed and item.id in self._whole_blocks)
            )
            if not listed:
                item_ids.update(key for key in self._evicted_turn if key.startswith(prefixes))
        events = self._remove_items(item_ids)
        for tool_use_id in answered:
            tool = self._tool_item(tool_use_id)
            if tool is not None and tool.result is not None:
                tool.result = None
                events.append(self._put(tool))
            elif tool is None:
                # Only the result was withdrawn. Restore the waiting card under
                # the original id so a replacement result updates the same row.
                for key, row in self._evicted_turn.items():
                    if row.tool_use_id == tool_use_id:
                        del self._evicted_turn[key]
                        events.append(self._put(ToolItem(
                            key, tool_use_id, row.name or "", {}, None, False, row.parent,
                        )))
                        break
        return events

    def _remove_items(self, item_ids: set[str]) -> list[Event]:
        """Remove items (and everything under a removed tool call), keeping positions, tools,
        subagents and per-message counts coherent."""
        doomed = {key for key in item_ids if key in self._positions or key in self._evicted_turn}
        parents = [
            item.tool_use_id for item in self.items
            if item.id in doomed and isinstance(item, ToolItem)
        ]
        parents.extend(
            row.tool_use_id for key, row in self._evicted_turn.items()
            if key in doomed and row.tool_use_id
        )
        while parents:
            parent = parents.pop()
            for key, row in self._evicted_turn.items():
                if row.parent == parent and key not in doomed:
                    doomed.add(key)
                    if row.tool_use_id:
                        parents.append(row.tool_use_id)
            for item in self.items:
                if item.id not in doomed and getattr(item, "parent_tool_use_id", None) == parent:
                    doomed.add(item.id)
                    if isinstance(item, ToolItem):
                        parents.append(item.tool_use_id)
        if not doomed:
            return []
        removed = [item for item in self.items if item.id in doomed]
        self._turn_floor -= sum(1 for item in self.items[: self._turn_floor] if item.id in doomed)
        self.items = [item for item in self.items if item.id not in doomed]
        self._positions = {item.id: index for index, item in enumerate(self.items)}
        withdrawn = [key for key in self._evicted_turn if key in doomed]
        for key in withdrawn:
            row = self._evicted_turn.pop(key)
            if row.error:
                self._turn_error_shown = False
            if row.tool_use_id:
                self._forget_tool(row.tool_use_id, key)
        for item in removed:
            if isinstance(item, ToolItem):
                self._forget_tool(item.tool_use_id, item.id)
        events = [Event("item.remove", {"item_id": key}) for key in withdrawn]
        events.extend(Event("item.remove", {"item_id": item.id}) for item in removed)
        if any(isinstance(item, NoticeItem) and item.level == "error" for item in removed):
            self._turn_error_shown = False  # that error did not happen after all

        def message_of(item_id: str) -> str:
            return item_id.rpartition(":")[0]

        emptied = {message_of(key) for key in doomed} - {message_of(i.id) for i in self.items}
        emptied.difference_update(message_of(key) for key in self._evicted_turn)
        counted = self.turn_output_tokens
        for message_id in emptied:
            self._turn_tokens.pop(message_id, None)
            self._next_index.pop(message_id, None)
        if self.turn_output_tokens != counted:
            events.append(Event("turn.tokens", {"output_tokens": self.turn_output_tokens}))
        return events

    def _forget_tool(self, tool_use_id: str, item_id: str, *, retracted: bool = True) -> None:
        """Drop the state of a withdrawn tool call. A task it left running in the background may
        still be alive: it stays counted, without a card."""
        if retracted:
            self._retracted_tools.add(tool_use_id)
        if self._tools.get(tool_use_id) == item_id:
            del self._tools[tool_use_id]
        if not retracted and tool_use_id in self._subagents and (
            tool_use_id in self._task_tools.values() or tool_use_id in self._lapsed
        ):
            sub = self._subagents[tool_use_id]
            self._subagents[tool_use_id] = {"task_id": sub["task_id"], "status": sub["status"]}
            self._subagent_started.pop(tool_use_id, None)
            self._foreground_subagents.discard(tool_use_id)
            return
        sub = self._subagents.pop(tool_use_id, None)
        foreground = tool_use_id in self._foreground_subagents
        self._foreground_subagents.discard(tool_use_id)
        self._lapsed.discard(tool_use_id)
        if sub is not None and sub["status"] == "running" and sub["task_id"] and not foreground:
            self._backgrounds[tool_use_id] = {
                "task_id": sub["task_id"], "status": "running", "summary": None,
            }
        state = self._backgrounds.get(tool_use_id)
        if state is not None and state["status"] == "running":
            return
        self._backgrounds.pop(tool_use_id, None)
        self._subagent_started.pop(tool_use_id, None)
        for task_id in [t for t, owner in self._task_tools.items() if owner == tool_use_id]:
            del self._task_tools[task_id]

    def _running_states(self) -> Iterator[tuple[str, dict[str, Any]]]:
        """(tool_use_id, state) of every subagent and background Bash/Monitor."""
        yield from self._subagents.items()
        yield from self._backgrounds.items()

    def _is_lost(self, tool_use_id: str, state: dict[str, Any], now: float) -> bool:
        """Running, but without a sign of life for longer than SUBAGENT_MAX_SECONDS
        (the single rule behind `subagents_running` and `expire_lost_subagents`)."""
        return (
            state["status"] == "running"
            and now - self._subagent_started.get(tool_use_id, now) > SUBAGENT_MAX_SECONDS
        )

    def _touch(self, tool_use_id: str, state: dict[str, Any]) -> bool:
        """A sign of life of a subagent: restart its clock, and bring
        it back to "running" if `expire_lost_subagents` had stopped it (a later
        notification or update then sets its real status). True when it came back."""
        self._subagent_started[tool_use_id] = time.monotonic()
        if tool_use_id not in self._lapsed:
            return False
        self._lapsed.discard(tool_use_id)
        state["status"] = "running"
        return True

    def _note_alive(self, tool_use_id: str) -> list[Event]:
        """The subagent of this call produced a message of its own."""
        state = self._subagents.get(tool_use_id)
        tool = self._tool_item(tool_use_id)
        if state is None:
            return []
        return [self._put(tool)] if self._touch(tool_use_id, state) and tool is not None else []

    @property
    def subagents_running(self) -> bool:
        """Some subagent or background Bash/Monitor has not
        finished yet.

        Last resort: one without a sign of life for SUBAGENT_MAX_SECONDS no longer counts.
        """
        now = time.monotonic()
        return any(
            state["status"] == "running" and not self._is_lost(tool_use_id, state, now)
            for tool_use_id, state in self._running_states()
        )

    def expire_lost_subagents(self) -> list[Event]:
        """Move to "stopped" the subagent cards `subagents_running` no longer counts (the
        subagent died and the CLI never said so), so the screen and "Stop subagents" agree
        with the count. A later Task* message of the same task brings the card back.

        Background Bash/Monitor is left alone: it often lives silent for hours (a dev
        server, a watcher) and the CLI sends no progress for it, so it only stops counting in
        `subagents_running`; its card stays "running" and "Stop subagents" still reaches it."""
        now = time.monotonic()
        events: list[Event] = []
        for tool_use_id, state in list(self._subagents.items()):
            tool = self._tool_item(tool_use_id)
            if not self._is_lost(tool_use_id, state, now):
                continue
            state["status"] = "stopped"
            self._lapsed.add(tool_use_id)
            if tool is not None:
                events.append(self._put(tool))
        return events

    def _end_subagents(
        self, status_for: Callable[[str, ToolItem | None], str | None],
    ) -> list[Event]:
        """Give running subagents and background Bash/Monitor the status `status_for` returns
        (None keeps them)."""
        events: list[Event] = []
        for tool_use_id, state in list(self._running_states()):
            tool = self._tool_item(tool_use_id)
            if state["status"] != "running":
                continue
            status = status_for(tool_use_id, tool)
            if status is not None:
                state["status"] = status
                if tool is not None:
                    events.append(self._put(tool))
        return events

    def background_items(self, limit: int = BACKGROUND_ITEMS_MAX) -> list[dict[str, Any]]:
        """What still runs, oldest first: {kind: "command" | "monitor" | "subagent",
        label, since (epoch seconds)}. Counts the same work `subagents_running` does."""
        now = time.monotonic()
        items = []
        for tool_use_id, state in self._running_states():
            if state["status"] != "running" or self._is_lost(tool_use_id, state, now):
                continue
            tool = self._tool_item(tool_use_id)
            tool_input = tool.input if tool is not None else {}
            if tool_use_id in self._subagents:
                kind = "subagent"
                label = state.get("description") or tool_input.get("description") or "Subagente"
                since = state.get("started_at")
            else:
                kind = "monitor" if tool is not None and tool.name == "Monitor" else "command"
                label = tool_input.get("description") if kind == "monitor" else None
                label = label or tool_input.get("command") or (tool.name if tool else "Comando")
                since = None
            if not isinstance(since, int):
                since = tool.at if tool is not None and tool.at is not None else int(self._wall_clock())
            text = safe_display(label if isinstance(label, str) else str(label))
            items.append({"kind": kind, "label": " ".join(text.split())[:BACKGROUND_LABEL_MAX],
                          "since": since})
        items.sort(key=lambda item: item["since"])
        return items[:limit]

    def oldest_foreground_tool(self) -> tuple[str, int] | None:
        """(label, start in epoch seconds) of the oldest tool of the main agent in the
        current turn still without a result. Subagents, background commands and calls
        loaded from history without a result are left out."""
        for item in self.items[self._turn_floor:]:
            if (
                not isinstance(item, ToolItem)
                or item.parent_tool_use_id is not None
                or item.result is not None
                or item.result_missing
                or item.name in SUBAGENT_TOOLS
                or item.tool_use_id in self._subagents
                or item.tool_use_id in self._backgrounds
                or item.input.get("run_in_background") is True
            ):
                continue
            command = item.input.get("command") if item.name == "Bash" else None
            label = command if isinstance(command, str) and command.strip() else item.name
            since = item.at if item.at is not None else int(self._wall_clock())
            return " ".join(safe_display(label).split())[:BACKGROUND_LABEL_MAX], since
        return None

    def last_tools_answered(self) -> bool:
        """The main agent's latest step in the current turn was tool calls, and every
        one of them has its result: the model is the one expected to speak next."""
        answered = False
        for item in reversed(self.items[self._turn_floor:]):
            if isinstance(item, (ThinkingItem, NoticeItem)) or getattr(item, "parent_tool_use_id", None):
                continue
            if not isinstance(item, ToolItem):
                break
            if item.result is None:
                return False
            answered = True
        return answered

    def running_task_ids(self) -> list[str]:
        """Task ids still running (those the CLI already announced)."""
        return [
            state["task_id"] for _id, state in self._running_states()
            if state["status"] == "running" and state["task_id"]
        ]

    def stop_running_subagents(self) -> list[Event]:
        """The client went away: subagents and background commands still running died with it."""
        return self._end_subagents(lambda _id, _tool: "stopped")

    def _on_background_tasks(self, data: Any) -> list[Event]:
        """No background task left: every background subagent and Bash/Monitor still running
        has ended. The list only names background tasks, so a subagent still running in the
        foreground (no result yet) is kept. Any other shape of `tasks` is ignored."""
        tasks = data.get("tasks") if isinstance(data, dict) else None
        if not isinstance(tasks, list) or tasks:
            return []

        def status_for(tool_use_id: str, tool: ToolItem | None) -> str | None:
            if tool is None:
                # A command without a card was restored from a successful launch.
                return "completed"
            if tool_use_id in self._foreground_subagents and tool.result is None:
                return None
            return "completed" if tool.result is not None else "stopped"

        return self._end_subagents(status_for)

    def close_open_items(self) -> list[Event]:
        """End every item still streaming; used at the end of a turn or on failure."""
        events: list[Event] = []
        for item in self.items:
            if getattr(item, "streaming", False):
                item.streaming = False  # type: ignore[union-attr]
                events.append(self._put(item))
        self._streams.clear()
        if self._evicted_turn:
            self._evicted_turn.clear()
            self._prune_sources()
        if self._turn_tokens:
            self._turn_tokens.clear()
            events.append(Event("turn.tokens", {"output_tokens": 0}))
        return events

    def _on_result(self, message: ResultMessage) -> list[Event]:
        events = self.close_open_items()
        # A subagent that never got a task_id did not survive the turn (a background
        # Bash/Monitor only exists once it has one), nor did a foreground one still
        # without its result: it lives inside the turn.
        events.extend(self._end_subagents(
            lambda tool_use_id, tool: (
                "stopped"
                if tool_use_id in self._subagents
                and (self._subagents[tool_use_id]["task_id"] is None
                     or (tool_use_id in self._foreground_subagents
                         and tool is not None and tool.result is None))
                else None
            )
        ))
        self._foreground_subagents.clear()
        self.last_turn_quiet = False
        if self._quiet_replies is not None and self._quiet_replies():
            quieted = self._quiet_final(self.items[self._turn_floor:])
            events.extend(quieted)
            self.last_turn_quiet = bool(quieted)

        if message.terminal_reason in INTERRUPTED_REASONS:
            events.append(self._notice("info", "Interrompido."))
        elif message.is_error and not self._turn_error_shown:
            events.append(self._notice("error", result_error_text(message)))
        self._turn_error_shown = False

        self.last_turn_failed = bool(
            message.is_error or message.terminal_reason in INTERRUPTED_REASONS
        )
        self.last_turn_stopped = message.terminal_reason in INTERRUPTED_REASONS
        # Unlike `final_text`, never the words of the turn before: one the CLI opens by itself has no message
        # ahead of it to stop at.
        self.last_turn_text = self._last_words(self.items[self._turn_floor:])
        self._turn_floor = len(self.items)
        message_ids, self._turn_message_ids = self._turn_message_ids, []
        self.last_result = TurnResult(
            subtype=message.subtype,
            is_error=message.is_error,
            duration_ms=message.duration_ms,
            total_cost_usd=message.total_cost_usd,
            usage=message.usage,
            errors=message.errors,
            message_ids=message_ids,
        )
        events.append(Event("turn.result", asdict(self.last_result)))
        return events

    def _on_rate_limit(self, message: RateLimitEvent) -> list[Event]:
        info = message.rate_limit_info
        self.rate_limit = RateLimit(
            status=info.status,
            resets_at=info.resets_at,
            rate_limit_type=info.rate_limit_type,
        )
        events = [Event("rate_limit", asdict(self.rate_limit))]
        if info.status == "rejected":
            events.append(self._notice("error", rate_limit_text(info.resets_at)))
        return events


def rate_limit_text(resets_at: int | None, now: datetime | None = None) -> str:
    """"Limite da assinatura atingido. Libera às 14:30." in local time; the date
    is added when the release is not today."""
    text = "Limite da assinatura atingido."
    if not resets_at:
        return text
    when = datetime.fromtimestamp(resets_at, UTC).astimezone()
    today = (now or datetime.now(UTC)).astimezone().date()
    if when.date() == today:
        return f"{text} Libera às {when:%H:%M}."
    return f"{text} Libera às {when:%H:%M} de {when:%d/%m}."


def cap_items(items: list[dict[str, Any]], max_bytes: int) -> tuple[list[dict[str, Any]], bool]:
    """The newest items whose JSON fits in `max_bytes`; True when some were left out."""
    return _cap_tail(reversed(items), max_bytes)


def _cap_tail(newest: Iterable[dict[str, Any]], max_bytes: int) -> tuple[list[dict[str, Any]], bool]:
    total = 2  # the brackets
    kept = []
    for item in newest:
        size = len(json.dumps(item)) + 2  # ", " between items
        if total + size > max_bytes:
            return kept[::-1], True
        total += size
        kept.append(item)
    return kept[::-1], False


_SYSTEM_REMINDER = re.compile(r"<system-reminder>.*?(</system-reminder>|$)", re.DOTALL)
_COMMAND_NAME = re.compile(r"<command-name>(.*?)</command-name>", re.DOTALL)
_COMMAND_ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.DOTALL)
_STDOUT = re.compile(r"</?local-command-std(out|err)>")
INTERRUPTED_TEXT = "Interrompido."
COMPACTED_TEXT = "Conversa compactada"
# How the CLI opens the summary it writes when a conversation is compacted.
COMPACT_SUMMARY_PREFIX = "This session is being continued from a previous conversation"


def _is_user_prompt(content: Any) -> bool:
    """A user entry the person wrote (text or image), not one that only carries tool results."""
    if isinstance(content, str):
        return bool(content.strip())
    if isinstance(content, list):
        return any(isinstance(b, dict) and b.get("type") in ("text", "image") for b in content)
    return False


def _classify_user_text(text: str) -> tuple[str, str | None]:
    """Split what the CLI writes as a user message: (text kept, notice text)."""
    text = _SYSTEM_REMINDER.sub("", botnotes.split(text)[0]).strip()
    if not text or text.startswith("Caveat:"):
        return "", None
    match = _COMMAND_NAME.search(text)
    if match:
        name = match.group(1).strip()
        args = _COMMAND_ARGS.search(text)
        arguments = args.group(1).strip() if args else ""
        return (f"{name} {arguments}" if arguments else name), None
    if "<local-command-stdout>" in text or "<local-command-stderr>" in text:
        output = _STDOUT.sub("", text).strip()
        return "", output or None
    if "<task-notification>" in text:
        return "", "Subagente em segundo plano terminou"
    if text.startswith("[Request interrupted by user"):
        return "", INTERRUPTED_TEXT
    if text.startswith(COMPACT_SUMMARY_PREFIX):
        return "", COMPACTED_TEXT
    return text, None


def _split_terminal(text: str) -> tuple[dict[str, Any] | None, list[str], str]:
    """(terminal run, terminal snippets, text left) of a user text."""
    run = parse_terminal_message(text)
    if run is not None:
        return dict(run), [], ""
    snippets, rest = split_terminal_snippets(text)
    return None, snippets, rest


def _user_item(item_id: str, text: str, images: list[Any]) -> UserItem:
    """A user item, with the terminal card or snippets when the text came from the terminal."""
    run, snippets, rest = _split_terminal(text)
    return UserItem(
        id=item_id, text=rest, images=images, terminal_run=run, terminal_snippets=snippets
    )


def classify_user_text(text: str) -> tuple[str, str | None]:
    """Public name of `_classify_user_text`, used by the digest agent."""
    return _classify_user_text(text)


DETAILS_STRING_LIMIT = 20_000
TOOL_INPUT_STRING_LIMIT = 20_000
CONTENT_LIMIT = 200_000
_EDIT_TOOLS = {"Edit", "MultiEdit", "Write"}
_EDIT_DETAIL_KEYS = ("filePath", "structuredPatch", "type", "userModified")
_READ_DROPPED_KEYS = {"content", "base64"}


def _cut(text: str, limit: int) -> str:
    # Already cut (its marker starts right at the limit): cutting again is a no-op.
    if len(text) <= limit or text.startswith("…[cortado ", limit):
        return text
    return f"{text[:limit]}…[cortado {len(text) - limit} caracteres]"


def _cut_strings(value: Any, limit: int) -> Any:
    if isinstance(value, str):
        return _cut(value, limit)
    if isinstance(value, list):
        return [_cut_strings(v, limit) for v in value]
    if isinstance(value, dict):
        return {k: _cut_strings(v, limit) for k, v in value.items()}
    return value


def _is_background_launch(details: Any) -> bool:
    """Whether an Agent/Task result says the subagent was launched in the background."""
    return isinstance(details, dict) and (
        details.get("isAsync") is True or details.get("status") == "async_launched"
    )


def slim_details(tool_name: str, details: Any) -> Any:
    """`toolUseResult` without whole-file copies, so snapshots stay small.

    Edit/MultiEdit/Write keep the patch (the frontend's diff only uses
    `structuredPatch`); Read keeps path and line counts (the text is in the
    result content); any other tool gets long strings cut.
    """
    if not isinstance(details, dict):
        return _cut_strings(details, DETAILS_STRING_LIMIT)
    if tool_name in _EDIT_TOOLS:
        return {key: details[key] for key in _EDIT_DETAIL_KEYS if key in details}
    if tool_name == "Read":
        slim = {k: v for k, v in details.items() if k not in _READ_DROPPED_KEYS}
        file = details.get("file")
        if isinstance(file, dict):
            slim["file"] = {k: v for k, v in file.items() if k not in _READ_DROPPED_KEYS}
        return _cut_strings(slim, DETAILS_STRING_LIMIT)
    return _cut_strings(details, DETAILS_STRING_LIMIT)


def cap_content(content: Any) -> Any:
    """Tool result content with each text cut at 200 000 characters."""
    return _cut_strings(content, CONTENT_LIMIT)


def _base64_size(data: Any) -> int | None:
    if not isinstance(data, str):
        return None
    return len(data) * 3 // 4 - data[-2:].count("=")


def _media_marker(raw: dict[str, Any]) -> dict[str, Any]:
    """Light stand-in for an image or document: type, media type and size, no data."""
    if raw.get("omitted") is True:
        return {key: raw.get(key) for key in ("type", "media_type", "size")}
    source = raw.get("source") if isinstance(raw.get("source"), dict) else {}
    return {
        "type": raw.get("type"),
        "media_type": source.get("media_type"),
        "size": _base64_size(source.get("data")),
    }


def omit_images(content: Any) -> Any:
    """Tool result content with image blocks replaced by a marker without the base64.

    The marker carries the media type, the decoded size and `index`, the position among the
    image blocks of this result: the screen asks `/tool-results/<id>/images/<index>` for the
    picture. A block that is already a marker is kept as it is (idempotent).
    """
    if not isinstance(content, list):
        return content
    result = []
    index = 0
    for block in content:
        if isinstance(block, dict) and block.get("type") == "image":
            if block.get("omitted") is not True:
                source = block.get("source") if isinstance(block.get("source"), dict) else {}
                block = {
                    "type": "image",
                    "omitted": True,
                    "media_type": source.get("media_type"),
                    "index": index,
                    "size": _base64_size(source.get("data")),
                }
            index += 1
        result.append(block)
    return result


def _block_from_dict(raw: Any) -> Any:
    """API-format content block to the SDK block type, or None when not shown."""
    if not isinstance(raw, dict):
        return None
    kind = raw.get("type")
    if kind == "text":
        return TextBlock(text=raw.get("text", ""))
    if kind == "thinking":
        # Saved thinking is often empty (only the signature is kept): not shown.
        thinking = raw.get("thinking") or ""
        if not thinking.strip():
            return None
        return ThinkingBlock(thinking=thinking, signature=raw.get("signature", ""))
    if kind in _TOOL_BLOCKS and raw.get("id"):
        return ToolUseBlock(id=raw["id"], name=raw.get("name", ""), input=raw.get("input") or {})
    return None


def _init_mcp_servers(raw: Any) -> list[dict[str, str]]:
    """Name and status of each MCP server of an init message; anything else is dropped."""
    if not isinstance(raw, list):
        return []
    servers: list[dict[str, str]] = []
    for entry in raw:
        if isinstance(entry, dict) and isinstance(entry.get("name"), str):
            status = entry.get("status")
            servers.append({"name": entry["name"], "status": status if isinstance(status, str) else ""})
    return servers


def _assistant_error_text(message: AssistantMessage) -> str:
    """The sentence of the error and, when the message brings one, the text of the CLI."""
    text = ASSISTANT_ERROR_TEXT.get(message.error or "", ASSISTANT_ERROR_TEXT["unknown"])
    detail = "\n".join(b.text for b in message.content if isinstance(b, TextBlock)).strip()
    # "Please run /login" says what the sentence about the login already says.
    if not detail or detail in text or (
        message.error == "authentication_failed" and "/login" in detail
    ):
        return text
    detail = _cut(detail, ERROR_DETAIL_LIMIT)
    return detail if text in detail else f"{text}\n{detail}"


def result_error_text(message: ResultMessage) -> str:
    text = RESULT_ERROR_TEXT.get(message.subtype, "O turno terminou com erro.")
    detail = "; ".join(message.errors) if message.errors else message.result
    return f"{text} {detail}" if detail else text
