"""The bots for the rest of the backend: creating, renaming, pausing, configuring and deleting a
bot, and the hooks that make a conversation in a bot's folder a bot's chat (its preamble in the
system prompt, its launch policy, the bot it belongs to).

Every change runs whole in one transaction on its own connection in a thread. What lives on disk
(the folder, `AGENTS.md`, `bot.json`) is written inside that transaction after the rows, so a
failure rolls the rows back; a folder that was already made may stay (as in the Orca).
"""

import asyncio
import json
import logging
import random
import shutil
import sqlite3
import threading
import time
import uuid
from collections.abc import Awaitable, Callable, Collection
from contextlib import closing, nullcontext
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import Any

from claudio_maestro import db, projects
from claudio_maestro.automations import chat_rows
from claudio_maestro.bots import (
    automation_notes,
    background,
    chats,
    home_edit,
    items_mail,
    items_notes,
    linked_project,
    look_config,
    memory,
    preamble,
    quiet,
    requests,
    routines_store,
    store,
    texts,
    turn_context,
    turn_end,
    turns,
    work,
)
from claudio_maestro.bots import home as bot_home
from claudio_maestro.bots import items_store as istore
from claudio_maestro.bots.errors import MEMORY_CHANGED, BotError
from claudio_maestro.bots.store import Bot
from claudio_maestro.conversation import RESULT_ERROR_TEXT
from claudio_maestro.orchestration.delivery import queue_cards
from claudio_maestro.orchestration.store.dispatches import BOT_ITEM_ORIGIN
from claudio_maestro.orchestration.store.runs import retire_coordinated_by
from claudio_maestro.security import is_within
from claudio_maestro.sessions import (
    EFFORTS,
    MODEL_PATTERN,
    PERMISSION_MODES,
    SEND_WITHDRAWN_TEXT,
    EmptyMessageError,
    InvalidImageError,
    SendWithdrawnError,
    SessionClosedError,
    SessionNotFoundError,
    validate_images,
)

logger = logging.getLogger(__name__)

Clock = Callable[[], float]

BOTS_DISABLED = (
    'Os bots estão desligados em Preferências → Bots. Ligue "Ativar bots" lá para criar ou usar um bot.'
)
PAUSED_SEND = "{name} está pausado. Retome-o para conversar."
NOT_A_BOT_CHAT = "Esta conversa não é um chat de bot."
RUN_NOT_TAKEN = "O chat não recebeu o prompt do run."
# What the row of the queue says when its message is not the prompt of a run but the result of one (`letBotReact`).
RESULT_REF = "result:"
# ... or the prompt of a run sent again (`again:<id the agent is given>:<run id>`): it has an id of its own.
AGAIN_REF = "again:"
# ... or what a later turn of the round of a run said (`followup:<id the agent is given>:<run id>`).
FOLLOWUP_REF = "followup:"

# What a later turn of a round said and could not be told is tried again after these waits (seconds)...
ROUND_RETRY_SECONDS = (0.5, 2.0)
# ... and then kept in the row of its turn for this many starts of the backend, no more: what can never be told
# (a record that cannot be read) does not come back for ever.
PARKED_STARTS = 3


def run_ref_parts(ref: str) -> tuple[str, str, str]:
    """`(run id, the id the agent is given for the message, kind)` of what a row of the queue (or a send) says
    about a run: `kind` is `prompt` (the id derived from the run), `result` (`letBotReact`), `followup` (a later
    turn of its round, `turns.followup_message_id`) or `again` (a prompt sent again, with an id of its own)."""
    if ref.startswith(RESULT_REF):
        run_id = ref.removeprefix(RESULT_REF)
        return run_id, turns.result_message_id(run_id), "result"
    for prefix, kind in ((AGAIN_REF, "again"), (FOLLOWUP_REF, "followup")):
        if ref.startswith(prefix):
            message_id, _, run_id = ref.removeprefix(prefix).partition(":")
            return run_id, message_id, kind
    return ref, turns.run_message_id(ref), "prompt"


def result_told(conn: sqlite3.Connection, run_id: str) -> bool:
    """Whether the result of the run is already on its way or arrived as a message: in the queue of a chat, or
    in the ledger of the messages given to the agent."""
    if chat_rows.was_recorded(conn, run_id, turns.result_message_id(run_id)):
        return True
    return conn.execute(
        "SELECT 1 FROM bot_pending_sends WHERE automation_run_id = ?", (f"{RESULT_REF}{run_id}",)
    ).fetchone() is not None


def followup_told(conn: sqlite3.Connection, run_id: str, message_id: str) -> bool:
    """Whether what a later turn of the round of the run said is already on its way or arrived, by any of its
    ways: the queue of a chat, the ledger of the messages given to the agent, or the note of the run."""
    if chat_rows.was_recorded(conn, run_id, message_id):
        return True
    ref = f"{FOLLOWUP_REF}{message_id}:{run_id}"
    if conn.execute("SELECT 1 FROM bot_pending_sends WHERE automation_run_id = ?", (ref,)).fetchone() is not None:
        return True
    note = automation_notes.get(conn, run_id)
    return note is not None and message_id in (note.get("followups") or [])


# The queue of the person's messages (see `person_send`): the wait before it looks again at a chat
# whose hold ends with no change of state, doubled up to the ceiling.
POLL_SECONDS = 1.0
POLL_CEILING_SECONDS = 30.0
# Sends of a queued message that fail in a row before the row is given up.
PENDING_SEND_ATTEMPTS = 5
# What the loop waits for the database (milliseconds) when it records the end of a turn: past it the
# record goes on in a thread, with the usual wait, so a lock another writer holds never stops the loop.
LOOP_BUSY_MS = 50
# How long closing the service waits for the turn writes in line (seconds).
DRAIN_SECONDS = 2.0
# How long after a start that could not ask the agentd the turns left open are looked at again.
TURN_RECHECK_SECONDS = 60.0
RELEASE_GRACE_SECONDS = 10.0
# Registrations of chats to be released whose turn never began are forgotten after this long (seconds).
RELEASE_FORGET_SECONDS = 24 * 3600.0
# A moment after the time a usage limit gives, before the queue is looked at again.
LIMIT_FLUSH_SLACK_SECONDS = 1.0
IDENTITY_MAX_LENGTH = 1000
IDENTITY_TOO_LONG = "A identidade vai até 1 000 caracteres."
IDENTITY_NOT_TEXT = "A identidade precisa ser um texto."
NAME_NOT_TEXT = "O nome precisa ser um texto."
MODEL_INVALID = "Modelo inválido."
EFFORT_INVALID = "Nível de raciocínio inválido."
MODE_INVALID = "Modo de permissão inválido."
MODE_PLAN = "O modo plano não vale para os chats de um bot. Escolha outro modo."
ITEMS_STALE_INVALID = "O prazo dos itens parados precisa ser 3, 5, 7, 14 ou never."
SIDEBAR_ORDER_INVALID = "A posição na barra lateral precisa ser um número inteiro."
SETTING_UNKNOWN = "Configuração que não existe: {name}."
HOME_OUTSIDE = "A pasta do bot está fora da pasta dos bots."

ITEMS_STALE_VALUES = ("3", "5", "7", "14", "never")
# What `update_settings` may change; `name` goes through `update` (and `rename`).
SETTINGS = (
    "mascot", "color", "model", "effort", "permission_mode", "notifications", "items_stale",
    "sidebar_order", "linked_project_id",
)
# The routines of a bot (milestone 51) the person changes with `PATCH /api/bots/{id}`: each takes a partial
# object, checked by `look_config` and saved by `routines_store`.
ROUTINES = ("look_around", "tidy_up")
ROUTINE_NOT_OBJECT = "{name} precisa ser um objeto."
# A bot's conversation is never in plan mode (SPEC 4.7): what it gets in its place.
PLAN_REPLACEMENT = "default"
BOT_PROJECT_POSITION = 0


def _text(value: Any, message: str) -> str | None:
    if value is not None and not isinstance(value, str):
        raise BotError("invalid_argument", message)
    return value


def _check_model(model: Any) -> str | None:
    if model is None:
        return None
    if not isinstance(model, str) or not MODEL_PATTERN.match(model):
        raise BotError("invalid_argument", MODEL_INVALID)
    return model


def _check_effort(effort: Any) -> str | None:
    if effort is None:
        return None
    if not isinstance(effort, str) or effort not in EFFORTS:
        raise BotError("invalid_argument", EFFORT_INVALID)
    return effort


def _check_mode(mode: Any) -> str | None:
    if mode is None:
        return None
    if not isinstance(mode, str) or mode not in PERMISSION_MODES:
        raise BotError("invalid_argument", MODE_INVALID)
    if mode == "plan":
        raise BotError("invalid_argument", MODE_PLAN)
    return mode


def _check_settings(changes: dict[str, Any]) -> None:
    """What the store does not check: the model, the effort, the mode, the stale period, the
    position. (Mascot, color and notifications are checked by `store.update_bot`.)"""
    for key, value in changes.items():
        if key == "model":
            _check_model(value)
        elif key == "effort":
            _check_effort(value)
        elif key == "permission_mode":
            _check_mode(value)
        elif key == "items_stale":
            if not isinstance(value, str) or value not in ITEMS_STALE_VALUES:
                raise BotError("invalid_argument", ITEMS_STALE_INVALID)
        elif key == "sidebar_order":
            if value is not None and (type(value) is not int or value < 0):
                raise BotError("invalid_argument", SIDEBAR_ORDER_INVALID)


@dataclass
class _Closing:
    """An item that a write closed, for the journal of its bot."""

    bot: Bot
    number: int
    status: str
    title: str
    prs: list[str]


@dataclass
class _ItemNews:
    """What a committed write on the items leaves to tell, besides the mail."""

    notes: list[tuple[str, dict]] = field(default_factory=list)
    asked: list[dict] = field(default_factory=list)
    closed: list[_Closing] = field(default_factory=list)


@dataclass(frozen=True)
class _Finish:
    """How a turn ended, as the run it answered needs it (read at the event: what the turn said may change)."""

    outcome: str  # success | failure | interrupted
    text: str | None  # its last words, `NO_REPLY` included
    asked: bool  # it stands at a question to the person
    message_ids: list[str] | None  # the messages it answered (None: the end carried no result)
    unavailable: str | None = None  # why its words cannot be read: removed | edited | unattributed | unread
    error: str | None = None  # why it failed, when it did and the agent said (`_failure_reason`)


@dataclass(frozen=True)
class _Ended:
    """What the record of the end of a turn leaves for the loop to finish."""

    bot: Bot
    turn_id: str
    changed: bool  # the bot's row changed (its first run ended, its kickoff was retried)
    updated: Bot
    retries: bool  # the kickoff goes once more
    run_id: str | None = None  # the run of an automation the turn answered
    finish: _Finish | None = None
    session_id: str = ""
    # What a later turn of a round said, for the Home Chat to hear (`_round_words`): empty when it did not
    # finish and said nothing, None when there is nothing to tell.
    round_words: str | None = None


class BotService:
    def __init__(
        self,
        db_path: Path,
        data_dir: Path,
        sessions: Any,
        orchestration: Any,
        clock: Clock = time.time,
        on_changed: Callable[[], None] | None = None,
        on_event: Callable[[str, dict], None] | None = None,
    ) -> None:
        self.db_path = db_path
        self.data_dir = data_dir
        self.sessions = sessions
        self.orchestration = orchestration
        self.clock = clock
        # Told that the bots changed (created, renamed, deleted...): the screens read them again.
        self.on_changed = on_changed
        # Told the events of the bots' items (`bots.items_changed`...): the screens listening to the
        # Maestro's events get them (`announce`).
        self.on_event = on_event
        # Told how the turn of a run of an automation ended: `(run_id, outcome, text, asked, message_ids=,
        # unavailable=, error=)` (see `_run_ended`). The runner of the bots sets it. Never raises into the service.
        self.on_run_turn_end: Callable[..., None] | None = None
        # Told what a turn of a round that is not the run's prompt said (empty: it did not finish and said
        # nothing), when the owner did not open it: `(turn_id, session_id, text)`. The runner of the bots sets it
        # and hands its delivery to `hold_turn`: the row of the turn stays until it is done.
        self.on_round_turn_end: Callable[[str, str, str], None] | None = None
        self._round_deliveries: dict[str, asyncio.Task[Any]] = {}
        # Told that the queue gives up the row of a result or of a later turn of a round, so the words are kept:
        # `(run_id, message_id, kind, text, take)`. The runner of the bots sets it. It calls `take(conn)` in the
        # transaction that keeps them (it removes the row; a no keeps nothing) and raises when it could not: the
        # row stays. It may wait for the lock of the bot, so no lock of a queue is held around it.
        self.on_run_message_untold: (
            Callable[[str, str, str, str, Callable[[sqlite3.Connection], bool]], Awaitable[None]] | None
        ) = None
        # One run of the item mail at a time: two of them would write the same message twice.
        self._mail_lock = asyncio.Lock()
        # The bot of each hidden project, in memory: every listing of conversations asks it.
        self._by_project: dict[int, Bot] = {}
        # The project of each bot, by id (`acting_for_bot` looks the bot up for every summary).
        self._project_of: dict[str, int] = {}
        # The bot each worker acts for, in memory (`acting_for_bot` of every summary): session id ->
        # bot id, only for the workers a bot's chat started (`started_for_bot`); and the newest worker
        # Dispatch each worker was read at, so a pass reads again only the ones that changed. One pass
        # at a time (`refresh_acting`).
        self._acting: dict[str, str] = {}
        self._acting_at: dict[str, str] = {}
        self._acting_lock = asyncio.Lock()
        # The earlier Home Chats (a new Home Chat closed them for good), in memory like the bot.
        self._closed_chats: set[str] = set()
        # The first message of each new bot's Home Chat, in flight (not waited for).
        self._kickoffs: dict[str, asyncio.Task[None]] = {}
        # Bots whose delete is running.
        self._deleting: set[str] = set()
        # Called with the bot's id when a delete starts, before anything of the bot is touched: the automations
        # of the bot go first (`automations/service.py`, reference G 8.5). What it raises is logged, not fatal.
        self.before_delete: Callable[[str], Awaitable[None]] | None = None
        # What each bot's items' workers last looked like (`_item_worker_marks`), to tell the screens
        # when it changes; None until the first look.
        self._item_workers: dict[str, tuple] | None = None
        self._item_workers_lock = asyncio.Lock()
        # One change at a time per bot, so their values reach the conversations in order.
        self._locks: dict[str, asyncio.Lock] = {}
        # Conversations whose kickoff is being handed to the agent (read by `turn_notes`, in a
        # thread): it is a message of the Maestro, not the owner's first words.
        self._kicking_off: set[str] = set()
        # The memory files of a bot are written one turn's end (or edit of the person) at a time:
        # a lock of their own, apart from the lock of the chats (`memory_lock`).
        self._memory_locks: dict[str, threading.Lock] = {}
        # (Who opened each turn and the memory files when it began live in `bot_turns`, not here: a
        # restart in the middle of a turn must not lose them. See `turns`.)
        # Conversations whose silent kickoff is sent once more at their next idle moment.
        self._retry_kickoffs: dict[str, Bot] = {}
        # The conversations of each paused bot (by project), so that `mail_hold` never reads the
        # database in the loop.
        self._paused_sessions: dict[int, set[str]] = {}
        # The messages of the person waiting for a chat to be idle: the conversations that have
        # rows in `bot_pending_sends` (they hold the mail back), the tasks that send them, the
        # timers that look again at a chat whose hold ends silently, and the changes under way.
        self._owed: set[str] = set()
        # The conversations a message of the person is being written to the queue for (it holds the
        # mail back from the moment `person_send` decides to queue it), and the ends of turn whose
        # memory is still being settled (the next message, the mail and the kickoff wait for them).
        self._reserved: dict[str, int] = {}
        # Conversations whose queue does not go out now: the Home Chat being replaced, which is
        # being closed (its queue goes to the new one).
        self._no_flush: set[str] = set()
        self._settling: dict[str, asyncio.Task[Any]] = {}
        # The last write of the turns of each conversation that waits in line (`_write_in_order`).
        self._writes: dict[str, asyncio.Task[Any]] = {}
        self._queue_lock = asyncio.Lock()
        # The new chats a run of an automation made, whose process is let go when their turn is over
        # and nobody looks at them (`release_when_done`): the time their turn ended, once it did.
        self._release_chats: dict[str, float | None] = {}
        # When each such chat was registered (monotonic), so one whose turn never opens is forgotten.
        self._release_since: dict[str, float] = {}
        # The timers that look at a chat's queue again when the usage limit that holds a run ends.
        self._limit_timers: dict[str, asyncio.TimerHandle] = {}
        # How long after the end of such a turn the chat is looked at (seconds): the screen that shows
        # it marks it seen within moments.
        self.release_grace = RELEASE_GRACE_SECONDS
        self._flush_locks: dict[str, asyncio.Lock] = {}
        # The rows given up whose words are still to be kept in a note (they never go again): the chat each was
        # given up in, and whether the agent may have it. And the ones whose note is being written.
        self._given_up: dict[int, tuple[str, bool]] = {}
        self._noting: set[int] = set()
        self._tasks: set[asyncio.Task[Any]] = set()
        # Set when the service closes: no task is made for an end of turn after that (the next start
        # settles what the turns left).
        self._closed = False
        self._polls: dict[str, asyncio.TimerHandle] = {}
        # The turns a start left open because the agentd did not answer (nothing said their process
        # is gone), and the timer that looks at them again. The agentd connecting again looks too.
        self._doubtful_turns: set[str] = set()
        self._recheck_handle: asyncio.TimerHandle | None = None
        self._rechecking = False
        self._poll_delay: dict[str, float] = {}
        listeners = getattr(orchestration, "commit_listeners", None)
        if listeners is not None:
            listeners.append(self._orchestration_committed)
        # A conversation became a worker: its bot is known before the sessions are announced.
        role_listeners = getattr(orchestration, "role_listeners", None)
        if role_listeners is not None:
            role_listeners.append(self._roles_changed)
        self._load()
        self._acting_at, self._acting = self._read_acting({}, {})
        self._closed_chats = self._read_closed_chats()
        self._paused_sessions = self._read_paused()
        self._owed = self._read_owed()
        for hook, args in (
            ("set_system_prompt_provider", (self.system_prompt,)),
            ("set_turn_notes", (self.turn_notes, self.turn_notes_refused, self.turn_notes_accepted)),
            ("set_launch_policy", (self.launch_policy,)),
            ("set_bot_provider", (self.bot_of_conversation,)),
            ("set_acting_provider", (self.acting_for_bot,)),
            ("add_question_denial", (self.question_denial,)),
            ("add_tool_denial", (self.disallowed_tools,)),
            ("set_session_policy", (self.session_policy,)),
            ("set_turn_unread", (self.turn_unread,)),
            ("set_round_provider", (self._holds_nothing,)),
            ("set_mail_hold", (self.mail_hold,)),
            ("set_mail_resumes", (self.resumes_when_finished,)),
            ("set_queued_sends", (self.queued_sends,)),
            ("on_idle", (self._on_idle,)),
        ):
            setter = getattr(sessions, hook, None)
            if setter is not None:
                setter(*args)
        # The agentd connecting again looks at the turns left in doubt; given back when the service closes.
        self._unsubscribe_agentd = self._subscribe_agentd()

    def _subscribe_agentd(self) -> Callable[[], None]:
        subscribe = getattr(self.sessions, "on_agentd_connect", None)
        return subscribe(self._agentd_connected) if subscribe is not None else (lambda: None)

    # --- Start, stop ----------------------------------------------------------------------------

    async def start(self, agentd_held: Collection[str] | None = frozenset()) -> None:
        """Make every bot's folder complete (the files the Maestro writes, the skill links), settle
        what the turns left and send what the person queued. `agentd_held` is what `reattach_all`
        answered: the conversations whose process the agentd may still hold, or None when it could
        not be asked; a turn left open is closed only when its process is known to be gone."""

        def work() -> None:
            for bot in list(self._by_project.values()):
                try:
                    self._complete_home(bot)
                except Exception:
                    logger.exception("Falha ao conferir a pasta do bot %s", bot.id)

        await asyncio.to_thread(work)
        self._doubtful_turns |= await self._close_turns_left(agentd_held)
        self._arm_recheck()
        self._paused_sessions = await asyncio.to_thread(self._read_paused)
        # What the person queued before the Maestro stopped goes out now (or at the next idle moment).
        owed = await asyncio.to_thread(self._read_owed)
        async with self._queue_lock:
            self._owed |= owed
        for session_id in list(self._owed):
            self._spawn(self._flush(session_id))
        # The mail of the items a restart caught between the event and the message goes out now.
        await self.flush_item_mail()
        # A question the chat read before the restart, left open for a worker that is gone, is decided now.
        self._spawn(self.reconcile_questions())
        # The workers of the items as they are now: only what changes from here on is announced.
        try:
            self._item_workers = await asyncio.to_thread(self._item_worker_marks)
        except Exception:
            logger.exception("Falha ao ler os workers dos itens dos bots")

    def _read_turns_left(
        self, only: Collection[str] | None
    ) -> tuple[list[turns.Turn], list[turns.Turn], dict[str, Bot | None]]:
        """The ended and the open turns, and the bot of each one's conversation. Blocking."""
        with closing(db.connect(self.db_path)) as conn:
            ended, opened = turns.every(conn, turns.ENDED), turns.every(conn, turns.OPEN)
            if only is not None:
                ended, opened = [], [turn for turn in opened if turn.id in only]
            bots = {
                turn.session_id: store.bot_of_session(conn, turn.session_id)
                for turn in [*ended, *opened]
            }
        return ended, opened, bots

    async def _close_turns_left(
        self, agentd_held: Collection[str] | None = frozenset(), only: Collection[str] | None = None
    ) -> set[str]:
        """What a restart left of the turns of the bots' chats: an end that was not settled is
        settled now; a turn still open whose conversation runs no turn now (its process is gone,
        or it ended while nobody listened) is closed, as one that failed unless its process is
        there and idle. Only a process the agentd confirmed gone counts as gone: one it may still
        hold (`agentd_held`, or every one when the agentd could not be asked) keeps its turn open,
        and its end comes as usual. Gives the open turns left only because nothing confirms their
        process gone (the agentd could not be asked, or still holds it): they are looked at again
        (`_recheck_turns`) until the agentd says it is gone, or the conversation runs again. The
        reading is in a thread; the closing, which publishes, is here. `only` (turn ids)
        leaves every other turn alone: that look is not a start, and a turn that just opened must
        not be taken for one a restart left."""
        doubtful: set[str] = set()
        try:
            ended, opened, bots = await asyncio.to_thread(self._read_turns_left, only)
        except sqlite3.Error:
            logger.exception("Falha ao ler os turnos dos bots")
            return set(only or ())  # nothing was looked at: what was in doubt still is
        # What a conversation says now is the words of its newest turn alone (`ended` is oldest first).
        newest = {turn.session_id: turn.id for turn in ended if turn.parked is None}
        newest.update({turn.session_id: turn.id for turn in opened})
        for turn in ended:
            bot = bots.get(turn.session_id)
            if bot is None:
                self._forget_turn(turn.id)
                continue
            if turn.parked is not None:
                self._spawn(self._tell_parked(turn))  # settled already: only its words are left
                continue
            if newest[turn.session_id] == turn.id:
                words = await self._restart_words(turn, failed=turn.failed)
            else:
                # The words of the conversation are of a newer turn by now; that this one failed is in its row.
                words = "" if turn.failed and self._later_round_turn(turn) else None
            self._close_turn(bot, turn.session_id, turn.id, words)
            if turn.automation_run_id is not None:
                # The end of the turn of a run was recorded but the run was never told (the backend stopped
                # in between): tell it now. A run already closed ignores it.
                finish = await self._restart_finish(turn, "failure" if turn.failed else "success", turn.reason)
                if finish is not None:
                    self._run_ended(_Ended(
                        bot, turn.id, False, bot, False, turn.automation_run_id, finish, turn.session_id
                    ))
        for turn in opened:
            facts = self.sessions.worker_facts(turn.session_id)
            state = facts["state"] if facts is not None else "closed"
            if state in ("running", "awaiting_decision", "connecting"):
                continue  # the agentd kept its process: its end comes as usual
            if state != "idle" and (agentd_held is None or turn.session_id in agentd_held):
                # Nothing says its process is gone: in doubt the turn stays open.
                doubtful.add(turn.id)
                continue
            try:
                good = state == "idle"
                if good and await self._failed_unheard(turn):
                    good = False
                    round_words = await self._restart_words(turn, failed=True)
                elif good:
                    round_words = await self._restart_words(turn, failed=False)
                else:
                    # A round's turn found dead is told with no words: nothing it said can be trusted.
                    round_words = "" if self._later_round_turn(turn) else None
                outcome = "success" if good else ("interrupted" if state == "closed" else "failure")
                # A process that is gone left no result to read: the run says the Maestro stopped before it
                # knew (spec 8.1), not that the turn ended badly. One that is idle says what it said.
                self._end_turn(
                    turn.session_id, good=good, reason=None, require_open=True, mark_held=False,
                    finish=await self._restart_finish(turn, outcome, None, gone=state != "idle"),
                    round_words=round_words,
                )
            except Exception:
                logger.exception("Falha ao fechar o turno deixado aberto na sessão %s", turn.session_id)
        return doubtful

    def _later_round_turn(self, turn: turns.Turn) -> bool:
        """Whether the row is of a turn the Home Chat may have to hear of: of a round, not the prompt of a run,
        not opened by the owner. A failed read is a no: the start goes on with the other turns."""
        if self.on_round_turn_end is None or turn.automation_run_id is not None or turn.source == turns.OWNER:
            return False
        try:
            return self._is_round(turn.session_id)
        except sqlite3.Error:
            logger.exception("Falha ao ler se a sessão %s é uma ronda", turn.session_id)
            return False

    async def _failed_unheard(self, turn: turns.Turn) -> bool:
        """Whether a turn left open whose process is idle now ended badly while nobody listened: only asked
        of what a round's Home Chat may hear (a run's turn says it by `_restart_finish`)."""
        if not self._later_round_turn(turn):
            return False
        words = await self.sessions.read_final_words(turn.session_id)
        return words is not None and words["interrupted"] and not words.get("stopped")

    async def _restart_words(self, turn: turns.Turn, *, failed: bool) -> str | None:
        """`_round_words` for a turn that ended while the backend was away: its row says who opened it, and
        its words are read from the saved conversation."""
        if not self._later_round_turn(turn):
            return None
        words = await self.sessions.read_final_words(turn.session_id)
        if words is None:
            return "" if failed else None
        if words.get("stopped") or (not failed and words["interrupted"]):
            return None
        said = words["text"] or ""
        return said if said or failed else None

    async def _restart_finish(
        self, turn: turns.Turn, outcome: str, error: str | None, *, gone: bool = False,
    ) -> "_Finish | None":
        """How the turn of a run that ended while the backend was away ended, for the run: its last words are
        read from the saved conversation (it may not be in memory). None when the turn is no run's or nobody
        listens. `gone` is a turn whose process is gone (the agentd lost it too): nothing it said can be trusted
        or read, and the run is `stranded` (`STRANDED_BEFORE_RESULT`), as one whose words cannot be read. A turn
        that ended well whose conversation was left at a failed turn (`interrupted`) did not end well: its last
        words are an error, never a result. The message ids it answered are not known after a restart
        (`None`): the result is taken as the run's, as the runner decides."""
        if turn.automation_run_id is None or self.on_run_turn_end is None:
            return None
        if gone:
            return _Finish(outcome, None, False, None, "stranded", error)
        words = await self.sessions.read_final_words(turn.session_id)
        if words is None:
            return _Finish(outcome, None, False, None, "stranded" if outcome == "success" else None, error)
        if outcome == "success" and words["interrupted"]:
            return _Finish("interrupted", None, False, None, None, error)
        if outcome != "success":
            return _Finish(outcome, None, False, None, None, error)
        return _Finish(outcome, words["text"], words["asked"], None, None, error)

    def _arm_recheck(self) -> None:
        if not self._doubtful_turns or self._closed or self._recheck_handle is not None:
            return
        self._recheck_handle = asyncio.get_running_loop().call_later(
            TURN_RECHECK_SECONDS, self._recheck_due
        )

    def _recheck_due(self) -> None:
        self._recheck_handle = None
        if not self._closed and self._doubtful_turns:
            self._spawn(self._recheck_turns())

    def _agentd_connected(self) -> None:
        """The backend connected to the agentd (a new one, or the same after a lost connection)."""
        if self._doubtful_turns and not self._closed and not self._rechecking:
            self._spawn(self._recheck_turns())

    async def _recheck_turns(self) -> None:
        """Look again at the turns a start left open because nothing confirmed their process gone:
        now that the agentd answers, the turns whose process it does not hold are closed, as the
        start would have. While it still does not answer nothing is closed, and the look comes again
        after the delay. A turn whose process it still holds without the backend attached stays on
        the list (looked at again later); one that runs again keeps its own end and leaves it."""
        if self._rechecking or not self._doubtful_turns:
            return
        self._rechecking = True
        try:
            held = await self.sessions.agentd_held_now()
            if self._closed:
                return
            if held is None:
                self._arm_recheck()
                return
            looked, self._doubtful_turns = self._doubtful_turns, set()
            try:
                self._doubtful_turns |= await self._close_turns_left(held, only=looked)
            except BaseException:
                self._doubtful_turns |= looked
                raise
            self._arm_recheck()  # what the agentd still holds is looked at again
        except Exception:
            logger.exception("Falha ao conferir de novo os turnos dos bots")
            self._arm_recheck()
        finally:
            self._rechecking = False

    async def aclose(self) -> None:
        self._closed = True
        self._unsubscribe_agentd()
        # The turn writes already in line get a moment to land (the shutdown never waits for more):
        # what does not is settled at the next start.
        lines = [task for task in self._writes.values() if not task.done()]
        if lines:
            await asyncio.wait(lines, timeout=DRAIN_SECONDS)
        for handle in (*self._polls.values(), *self._limit_timers.values()):
            handle.cancel()
        self._polls.clear()
        self._limit_timers.clear()
        if self._recheck_handle is not None:
            self._recheck_handle.cancel()
            self._recheck_handle = None
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        tasks = list(self._kickoffs.values())
        for task in tasks:
            task.cancel()
        for task in tasks:
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        self._kickoffs.clear()

    def on_session_event(self, envelope: dict) -> None:
        """A session event reached the backend. For a bot's conversation: a turn that ends is
        counted, and the first good one the person opened in the Home Chat ends the bot's first
        run. A turn also ends with no result, when its conversation goes to `error` or `closed`
        while it is open (its process died, the usage limit stopped it, its chat was closed): it is
        closed then as a turn that failed. (What a message carried becomes given when the agent
        takes it: `turn_notes_accepted`.) Never raises."""
        kind = envelope.get("type")
        if self._closed or kind not in ("turn.result", "session.state", "session.updated"):
            return
        session_id = envelope.get("session_id")
        if not isinstance(session_id, str):
            return
        if self._is_background(session_id):
            return  # a Look around or a tidy-up: no turn of a chat, no question of the person's
        data = envelope.get("data") or {}
        if kind == "session.updated":
            # A chat that was closed is read by nobody: the questions it read end now (the Home Chat is
            # never closed: the reconciler leaves it be).
            if (data.get("finished") or data.get("mark") == "discarded") and self._loop_running():
                self._spawn(self.reconcile_questions(session_id))
            return
        if not self._is_bot_session(session_id):
            return
        try:
            if kind == "turn.result":
                self._on_turn_result(session_id, data)
            elif data.get("state") in ("error", "closed"):
                self._on_turn_broken(session_id, data.get("error"), data.get("state"), bool(data.get("autonomous")))
        except Exception:
            logger.exception("Falha ao registrar o turno da sessão %s do bot", session_id)

    @staticmethod
    def _loop_running() -> bool:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return False
        return True

    def _on_turn_result(self, session_id: str, data: dict) -> None:
        """The end of a turn of a bot's conversation, with its result (see `_end_turn`)."""
        good = not data.get("is_error")
        self._end_turn(
            session_id, good=good, reason=None if good else self._failure_reason(data),
            finish=self._finish_of(session_id, data), round_words=self._round_words(session_id, good),
        )

    def _on_turn_broken(self, session_id: str, error: Any, state: Any = None, autonomous: bool = False) -> None:
        """The conversation went to `error` or `closed`: the turn that was open, if any, ended with
        no result. A turn whose result already closed it is not closed again. In a round, one that broke
        (`error`; `closed` is somebody's doing) is told to the Home Chat, also one the CLI had opened by
        itself (`autonomous`), which has no row yet. Any other turn with no row never began (a message the agent
        did not take), and a process that fails idle cuts no turn."""
        reason = texts.inline_untrusted(error, 300) if isinstance(error, str) and error else None
        # No result: the turn is over, and how it ended is what the conversation went to.
        outcome = "interrupted" if state == "closed" else "failure"
        # No words: what the conversation shows last is of the turn before.
        round_words = "" if state == "error" and self._is_others_round(session_id) else None
        self._end_turn(
            session_id, good=False, reason=reason,
            require_open=round_words is None or not autonomous, round_words=round_words,
            finish=_Finish(outcome, None, False, None, error=reason) if self.on_run_turn_end is not None else None,
        )

    def _end_turn(
        self, session_id: str, *, good: bool, reason: str | None, require_open: bool = False,
        mark_held: bool = True, read_offered: bool = True, finish: "_Finish | None" = None,
        round_words: str | None = None,
    ) -> None:
        """The end of a turn of a bot's conversation: it is counted (and may end the first run), its
        row ends with how it ended and the requests it read, then, in this order, the memory is
        settled and its card written, the requests it read are settled and a kickoff that ended in
        silence is planned again (`_close_turn`). With `require_open` it closes only a turn that is
        open (an end with no result). `read_offered` false leaves out of the requests it read the
        cards handed to the chat and not yet marked read (see `requests.read_by_turn`). The write
        goes through the line of the conversation's turn writes (`_write_in_order`). What the turn said
        is read now, at the event, not when the write runs: it may wait in the line while the
        conversation goes on. `finish` is how the turn ended for the run of an automation it may have answered."""
        said_nothing = good and self._kickoff_may_retry(session_id) and self._said_nothing(session_id)

        def work(busy_ms: int | None) -> "_Ended | None":
            return self._record_end(
                session_id, busy_ms=busy_ms, good=good, reason=reason, require_open=require_open,
                mark_held=mark_held, read_offered=read_offered, said_nothing=said_nothing, finish=finish,
                round_words=round_words,
            )

        self._write_in_order(session_id, work, lambda ended: self._after_end(session_id, ended))

    # --- The writes of the turns of a conversation, in order ---------------------------------------

    def _write_in_order(
        self, session_id: str, work: Callable[[int | None], Any], follow: Callable[[Any], None]
    ) -> None:
        """Every write that opens or closes a turn of a conversation goes through here, so they land
        in the order the events came. `work(busy_ms)` is the write: one transaction, safe to run in a
        thread, deciding what it closes from the database as the writes before it left it (`busy_ms`
        is how long to wait for the database, None for the usual wait). `follow(result)` runs in the
        loop after it.

        With nothing in line the write is made at once, in the loop, waiting for the database only a
        moment (`LOOP_BUSY_MS`), so no other event of the conversation comes between an event and its
        record. When something is in line, or another writer holds the database, it joins the line: a
        task that runs the writes one at a time in a thread. While the line is not empty the
        conversation counts as settling (the next message, the mail and a kickoff wait for it)."""
        if session_id not in self._writes:
            try:
                result = work(LOOP_BUSY_MS)
            except sqlite3.OperationalError as error:
                if "locked" not in str(error).lower() or not self._loop_running():
                    raise
            else:
                follow(result)
                return
        if self._closed or not self._loop_running():
            return
        previous = self._writes.get(session_id)
        task = self._spawn(self._run_write(previous, session_id, work, follow))
        self._writes[session_id] = task
        task.add_done_callback(lambda done, sid=session_id: self._writes_done(sid, done))

    async def _run_write(
        self, previous: asyncio.Task[Any] | None, session_id: str,
        work: Callable[[int | None], Any], follow: Callable[[Any], None],
    ) -> None:
        if previous is not None:
            await asyncio.wait([previous])
        try:
            result = await asyncio.to_thread(work, None)
            follow(result)
        except Exception:
            logger.exception("Falha ao gravar o turno da sessão %s do bot (gravação adiada)", session_id)

    def _writes_done(self, session_id: str, task: asyncio.Task[Any]) -> None:
        if self._writes.get(session_id) is not task:
            return
        del self._writes[session_id]
        if not task.cancelled():
            self.sessions.announce_idle(session_id)

    def _record_end(
        self, session_id: str, *, good: bool, reason: str | None, require_open: bool,
        mark_held: bool, read_offered: bool, said_nothing: bool, busy_ms: int | None,
        finish: "_Finish | None" = None, round_words: str | None = None,
    ) -> "_Ended | None":
        """The writes of the end of a turn, in one transaction (None: there was nothing to end)."""
        with closing(db.connect(self.db_path)) as conn:
            if busy_ms is not None:
                conn.execute(f"PRAGMA busy_timeout = {int(busy_ms)}")
            with db.transaction(conn):
                return self._end_in(
                    conn, session_id, good=good, reason=reason, require_open=require_open,
                    mark_held=mark_held, read_offered=read_offered, said_nothing=said_nothing,
                    finish=finish, round_words=round_words,
                )

    def _end_in(
        self, conn: sqlite3.Connection, session_id: str, *, good: bool, reason: str | None,
        require_open: bool, mark_held: bool, read_offered: bool, said_nothing: bool = False,
        finish: "_Finish | None" = None, round_words: str | None = None,
    ) -> "_Ended | None":
        """The end of a turn, inside the transaction of the caller: the turn that is open now (the
        writes before this one are in the database), or none. `said_nothing`: the turn had no words
        to show when it ended (only a turn that ended well, in the first run, looks at it)."""
        now = self.clock()
        bot = store.bot_of_session(conn, session_id)
        if bot is None:
            return None
        opened = turns.open_of(conn, session_id)
        if require_open and opened is None:
            return None
        owner_turn = turn_context.turn_ended(
            conn, bot.id, session_id, good=good, now=now, mark_held=mark_held
        )
        ends_first_run = owner_turn and bot.first_run and bot.chat_session_id == session_id
        # The first turn of a new bot's Home Chat, over before it said a word: its kickoff
        # goes once more (RB D.1.3).
        retries = (
            good and not require_open and bot.first_run and not bot.kickoff_retried
            and bot.chat_session_id == session_id
            and self._turns_ended(conn, session_id) == 1 and said_nothing
        )
        changes: dict[str, Any] = {}
        if ends_first_run:
            changes["first_run"] = False
        if retries:
            changes["kickoff_retried"] = True
        updated = store.update_bot(conn, bot.id, clock=self.clock, **changes) if changes else bot
        turn = turns.end(
            conn, opened, bot_id=bot.id, session_id=session_id, failed=not good,
            reason=reason, requests=requests.read_by_turn(conn, session_id, offered=read_offered),
            now=now,
        )
        ids = (finish.message_ids or []) if finish is not None else []
        if turn.automation_run_id is not None and not self._is_reaction(conn, session_id, turn.automation_run_id, ids):
            # The row of this turn goes once it is settled, maybe before the run is closed: the run keeps that the turn
            # ended, so a start that finds it open with no turn left does not say it never began (`Recovery`).
            conn.execute(
                "UPDATE automation_runs SET turn_ended_at = ? WHERE id = ? AND turn_ended_at IS NULL"
                " AND status IN ('dispatching', 'dispatched')",
                (int(now * 1000), turn.automation_run_id),
            )
        return _Ended(
            bot, turn.id, bool(changes), updated, bool(retries), turn.automation_run_id, finish, session_id,
            round_words if turn.automation_run_id is None else None,  # the run's own turn goes by the run
        )

    def _after_end(self, session_id: str, ended: "_Ended | None") -> None:
        """What follows the commit of the end of a turn, in the loop."""
        if ended is None:
            return
        if ended.changed:
            self._remember(ended.updated)
            self.changed()
        if ended.retries:
            self._retry_kickoffs[session_id] = ended.updated
        self._close_turn(ended.bot, session_id, ended.turn_id, ended.round_words)
        self._run_ended(ended)

    def _finish_of(self, session_id: str, data: dict) -> "_Finish | None":
        """How the turn that just ended ended, for the run it may have answered (None: no run is watched).
        Read now, at the event, from the conversation: its last words (with `NO_REPLY` as the agent wrote it),
        whether it stands at a question to the person, and the messages the result says it answered."""
        if self.on_run_turn_end is None:
            return None
        ids = data.get("message_ids")
        message_ids = [item for item in ids if isinstance(item, str)] if isinstance(ids, list) else []
        try:
            words = self.sessions.final_words(session_id)
        except Exception:
            logger.exception("Falha ao ler o fim do turno da sessão %s", session_id)
            words = None
        if words is None:
            # The conversation is not in memory: what the turn said cannot be read.
            return _Finish("failure" if data.get("is_error") else "success", None, False, message_ids, "unread")
        if data.get("is_error"):
            outcome = "failure"
        else:
            outcome = "interrupted" if words["interrupted"] else "success"
        error = self._failure_reason(data) if outcome == "failure" else ""
        return _Finish(outcome, words["text"], words["asked"], message_ids, error=error or None)

    def _is_others_round(self, session_id: str) -> bool:
        """Whether the turn that just ended is one the Home Chat may have to hear of: of a round, and not
        opened by the owner (they are there). Never raises."""
        if self.on_round_turn_end is None:
            return False
        try:
            return self._is_round(session_id) and not self.opened_by_owner(session_id)
        except Exception:
            logger.exception("Falha ao ler de quem é o turno da sessão %s", session_id)
            return False

    def _round_words(self, session_id: str, good: bool) -> str | None:
        """What a turn of a round that ended with a result said that the Home Chat may have to hear, read now,
        at the event: None when there is nothing to tell (`_is_others_round`, a turn somebody stopped, one that
        ended well and said nothing). One that did not finish is told with no words too (empty). Whether it is
        the run's own prompt is told by its row (`_end_in`)."""
        if not self._is_others_round(session_id):
            return None
        try:
            words = self.sessions.final_words(session_id)
        except Exception:
            logger.exception("Falha ao ler o que o turno da sessão %s disse", session_id)
            words = None
        if words is None:
            return None if good else ""
        if words.get("stopped") or (good and words["interrupted"]):
            return None
        said = words.get("turn_text") or ""
        return said if said or not good else None

    def hold_turn(self, turn_id: str, delivery: Any) -> asyncio.Task[Any]:
        """The delivery of what the turn said (`on_round_turn_end`): the row of the turn goes after it. The task
        gives the error of a delivery that failed (None: it is done)."""

        async def deliver() -> Exception | None:
            try:
                await delivery
            except Exception as error:
                return error
            return None

        task = self._spawn(deliver())
        self._round_deliveries[turn_id] = task
        return task

    async def _tell_round(self, turn_id: str, session_id: str, words: str) -> bool:
        """Hand the words to the runner and wait until it recorded them, trying again a few times: a restart
        finds the row of the turn (and tells again, which knows what was already recorded) or the record.
        False: they could not be recorded."""
        if self.on_round_turn_end is None:
            return True
        for wait in (*ROUND_RETRY_SECONDS, None):
            try:
                self.on_round_turn_end(turn_id, session_id, words)
            except Exception:
                logger.exception("Falha ao avisar o fim do turno da sessão %s", session_id)
            delivery = self._round_deliveries.pop(turn_id, None)
            if delivery is None:
                return True
            await asyncio.wait([delivery])
            if delivery.cancelled():
                raise asyncio.CancelledError  # the Maestro is closing: the row stays for the next start
            error = delivery.result()
            if error is None:
                return True
            logger.warning("Falha ao levar à conversa principal o turno da sessão %s", session_id, exc_info=error)
            if wait is not None:
                await asyncio.sleep(wait)
        return False

    async def _tell_parked(self, turn: turns.Turn) -> None:
        """A start of the backend finds the row of a settled turn that could not be told: it is tried again,
        and let go once told or after `PARKED_STARTS` starts."""
        if self.on_round_turn_end is None:
            return
        kept = turns.parked_words(turn)
        if kept is None or kept[1] >= PARKED_STARTS:
            logger.error("O que o turno da sessão %s disse não chegou à conversa principal", turn.session_id)
            self._forget_turn(turn.id)
            return
        words, starts = kept
        # Counted before the try, so a start that dies in it counts too.
        await asyncio.to_thread(self._park_turn, turn.id, words, starts + 1)
        if await self._tell_round(turn.id, turn.session_id, words):
            await asyncio.to_thread(self._forget_turn, turn.id)

    def _park_turn(self, turn_id: str, words: str, starts: int) -> None:
        try:
            with closing(db.connect(self.db_path)) as conn, db.transaction(conn):
                turns.park(conn, turn_id, words, starts)
        except Exception:
            logger.exception("Falha ao guardar o que o turno %s do bot disse", turn_id)

    def _run_ended(self, ended: "_Ended") -> None:
        """The turn of a run of an automation ended: tell the runner (after the end is recorded). A turn
        that answered the result of a run (`letBotReact`) is the bot's reaction, not the end of the run."""
        hook, run_id = self.on_run_turn_end, ended.run_id
        if hook is None or run_id is None:
            return
        finish = ended.finish or _Finish("interrupted", None, False, None)
        ids = finish.message_ids or []
        if turns.result_message_id(run_id) in ids and turns.run_message_id(run_id) not in ids:
            return
        try:
            with closing(db.connect(self.db_path)) as conn:
                if self._is_reaction(conn, ended.session_id, run_id, ids):
                    return
        except sqlite3.Error:
            logger.exception("Falha ao ler as mensagens do run %s", run_id)
        try:
            hook(
                run_id, finish.outcome, finish.text, finish.asked, message_ids=finish.message_ids,
                unavailable=finish.unavailable, error=finish.error,
            )
        except Exception:
            logger.exception("Falha ao avisar o fim do turno do run %s", run_id)

    @staticmethod
    def _is_reaction(conn: sqlite3.Connection, session_id: str, run_id: str, message_ids: list[str]) -> bool:
        """Whether the turn answered what a run told the conversation, not its prompt, by the ledger. With no
        ids (an end read after a restart): the conversation was told of the run and never got its prompt."""
        rows = conn.execute(
            "SELECT message_id, kind FROM automation_run_messages WHERE session_id = ? AND run_id = ?",
            (session_id, run_id),
        ).fetchall()
        told = {row["message_id"] for row in rows if row["kind"] is not None}
        if not told:
            return False
        if message_ids:
            return bool(told & set(message_ids)) and turns.run_message_id(run_id) not in message_ids
        return all(row["kind"] is not None for row in rows)

    def run_message_lost(self, run_id: str, reason: str = "removed") -> None:
        """The prompt of a run will never reach the agent (its row of the queue was given up): the runner is told
        that the message was `reason` (removed | edited)."""
        hook = self.on_run_turn_end
        if hook is None:
            return
        try:
            hook(run_id, "failure", None, False, message_ids=None, unavailable=reason, error=None)
        except Exception:
            logger.exception("Falha ao avisar que a mensagem do run %s se perdeu", run_id)

    def spawn(self, coroutine: Any) -> asyncio.Task[Any]:
        """A task of the service (waited for by `settled`, cancelled when it closes)."""
        return self._spawn(coroutine)

    @staticmethod
    def _turns_ended(conn: sqlite3.Connection, session_id: str) -> int:
        row = conn.execute(
            "SELECT turns_ended FROM bot_session_context WHERE session_id = ?", (session_id,)
        ).fetchone()
        return row["turns_ended"] if row is not None else 0

    def _kickoff_may_retry(self, session_id: str) -> bool:
        """Memory only: the conversation is the Home Chat of a bot still in its first run whose kickoff
        has not been sent again, the one case `_end_in` asks what the turn said. The bot in memory
        never reads first run later than the database does (it only goes from true to false)."""
        record = self.sessions.loaded_record(session_id)
        bot = self._by_project.get(record.project_id) if record is not None else None
        return bot is not None and bot.first_run and not bot.kickoff_retried and bot.chat_session_id == session_id

    def _said_nothing(self, session_id: str) -> bool:
        """The turn that just ended has no words to show (none, or only `NO_REPLY`)."""
        facts = self.sessions.worker_facts(session_id)
        return facts is not None and facts["last_output"] is None

    @staticmethod
    def _failure_reason(data: dict) -> str:
        """Why a turn failed, in a line, as the senders of the requests it read are told."""
        errors = data.get("errors")
        reason = "; ".join(str(error) for error in errors) if isinstance(errors, list) else ""
        return texts.inline_untrusted(
            reason or RESULT_ERROR_TEXT.get(data.get("subtype") or "", ""), 300
        )

    def _settle_requests(
        self, session_id: str, turn_id: str, untold: str | None = None
    ) -> tuple[list[dict[str, Any]], dict[str, tuple[str, str]]] | None:
        """The requests (mail between bots) the ended turn read are settled: a handoff it read and
        did not answer is left unanswered, a turn that failed fails them, and their senders are told
        (`requests.settle_turn`). Its row goes then: the turn is over (with `untold`, what it said and could
        not be told, the row is parked instead). Blocking: a few small writes,
        so the loop runs it in a thread; the notices it wrote (and the cards of their mail) are
        returned, to be woken after the commit (`_wake_notices`)."""
        try:
            with closing(db.connect(self.db_path)) as conn, db.transaction(conn):
                turn = turns.get(conn, turn_id)
                if turn is None:
                    return None
                written = requests.settle_turn(
                    conn, session_id, failed=turn.failed, reason=turn.reason or None,
                    now=int(self.clock()), clock=self.clock, only=turn.requests,
                )
                cards = queue_cards(conn, written)
                if untold is None:
                    turns.delete(conn, turn_id)
                else:
                    turns.park(conn, turn_id, untold, 0)
        except BaseException:
            # The row goes all the same: a turn left behind would mark every later fact of the bot
            # as another agent's. One that holds words untold is parked, which marks nothing.
            if untold is None:
                self._forget_turn(turn_id)
            else:
                self._park_turn(turn_id, untold, 0)
            raise
        return written, cards

    def _forget_turn(self, turn_id: str) -> None:
        try:
            with closing(db.connect(self.db_path)) as conn, db.transaction(conn):
                turns.delete(conn, turn_id)
        except Exception:
            logger.exception("Falha ao apagar o turno %s do bot", turn_id)

    def _wake_notices(
        self, messages: list[dict[str, Any]], cards: dict[str, tuple[str, str]]
    ) -> None:
        """The notices to the senders were committed: the orchestration hands them over."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return  # no loop: the delivery hands the queued cards over when it starts
        for message in messages:
            self.orchestration.notify_message(message, cards.get(message["id"]))

    # --- The end of a turn: memory ----------------------------------------------------------------

    def memory_lock(self, bot_id: str) -> threading.Lock:
        """The lock of the bot's memory files: whoever changes MEMORY.md and the record of what
        the Maestro last saw of it (`bots.memory_snapshot`) does both holding it."""
        return self._memory_locks.setdefault(bot_id, threading.Lock())

    # --- What the person edits in the bot's home ---------------------------------------------------
    # The person's reads and writes of the soul, the memory and the skills. They act on the folder,
    # so they work for a paused bot and with the bots turned off. All blocking (a thread).

    def soul_view(self, bot_id: str) -> dict[str, str]:
        """The text of the bot's SOUL.md and its version."""
        home = self.home_of(self.get(bot_id))
        text, version = home_edit.read_soul(home)
        return {"text": text, "version": version}

    def save_soul(self, bot_id: str, text: str, base_version: str) -> dict[str, str]:
        """Save the person's SOUL.md unless the file changed since they read it (`soul_conflict`).
        Under the bot's memory lock, so two saves do not cross. It runs in a thread, so it does not
        announce `bots.changed` (the description is the soul's first paragraph): the route does, in
        the loop."""
        bot = self.get(bot_id)
        home = self.home_of(bot)
        with self.memory_lock(bot.id):
            saved, version = home_edit.write_soul(home, text, base_version)
        return {"text": saved, "version": version}

    def memory_view(self, bot_id: str) -> dict[str, Any]:
        return home_edit.memory_view(self.home_of(self.get(bot_id)))

    def memory_history(self, bot_id: str, limit: int = 100) -> list[dict[str, Any]]:
        """The bot's memory changes, newest first, each with `at` (milliseconds)."""
        bot = self.get(bot_id)
        with closing(db.connect(self.db_path)) as conn:
            rows = memory.list_history(conn, bot.id, limit)
        return [{**row, "at": row["created_at"] * 1000} for row in rows]

    def own_skills(self, bot_id: str) -> list[dict[str, str]]:
        return home_edit.own_skills(self.home_of(self.get(bot_id)))

    def person_remember(self, bot_id: str, text: str) -> dict[str, Any]:
        """The person adds a fact to the memory, dated today."""
        today = date.fromtimestamp(self.clock())
        return self._person_memory(
            bot_id, lambda conn, current: memory.add_fact(current, text, today)
        )

    def person_edit_fact(self, bot_id: str, line: str, text: str) -> dict[str, Any]:
        """The person rewrites the fact `line` (as the screen read it); `memory_fact_gone` when it is
        not in the file any more."""

        def change(conn: sqlite3.Connection, current: str) -> str:
            self._require_fact(current, line)
            return memory.edit_fact(current, line, text)

        return self._person_memory(bot_id, change)

    def person_forget(self, bot_id: str, line: str) -> dict[str, Any]:
        """The person takes the fact `line` out of the memory; `memory_fact_gone` when it is not in
        the file any more. The open turns do not put it back."""

        def change(conn: sqlite3.Connection, current: str) -> str:
            self._require_fact(current, line)
            return memory.forget(current, line)[0]

        return self._person_memory(bot_id, change)

    def person_undo(self, bot_id: str, entry_id: int, *, lock_held: bool = False) -> dict[str, Any]:
        """The person undoes one entry of the history (refused when its lines changed since). The
        entry is marked undone; no entry of the person's is written for it. `lock_held`: the caller
        already holds `memory_lock(bot_id)` (the tidy-up's undo, which reads its own state under it)."""
        home = self.home_of(self.get(bot_id))

        def undo(conn: sqlite3.Connection, current: str) -> str:
            path = home / "MEMORY.md"
            if not path.exists():
                memory._write_atomic(path, current)  # the seed: the undo reads the file itself
            return memory.undo(conn, home, bot_id, entry_id, self.clock)

        return self._person_memory(bot_id, undo, writes_itself=True, lock_held=lock_held)

    @staticmethod
    def _require_fact(text: str, line: str) -> None:
        if line.strip() not in memory.facts(text):
            raise BotError("memory_fact_gone", texts.MEMORY_FACT_GONE)

    def _person_memory(
        self,
        bot_id: str,
        change: Callable[[sqlite3.Connection, str], str],
        *,
        writes_itself: bool = False,
        lock_held: bool = False,
    ) -> dict[str, Any]:
        """Change the MEMORY.md as the person, under the memory lock, and the records that go with it
        in one transaction (the file is written inside it, so a failed write leaves them as they
        were): what the Maestro last saw of the file (`bots.memory_snapshot`) takes the same change,
        so the end of a turn neither credits it to a chat nor puts a line the person took out back;
        the lines taken out are also noted as forgotten in every turn still unsettled (as the
        agent's own `forget` does); and the history says the person did it. The next turn of each
        chat is told by the usual comparison of the file (RB A.3.5). `writes_itself`: `change`
        writes the file (the undo), and writes no history entry of the person's."""
        bot = self.get(bot_id)
        home = self.home_of(bot)
        with nullcontext() if lock_held else self.memory_lock(bot.id), closing(db.connect(self.db_path)) as conn:
            text = home_edit.read_memory_for_edit(home)
            with db.transaction(conn):
                new_text = change(conn, text)
                found = memory.diff(text, new_text)
                self._settle_memory_change(conn, bot, text, found)
                if not writes_itself:
                    memory.record_history(
                        conn, bot_id=bot.id, session_id=None, author={"kind": "person"},
                        change=found, files=["MEMORY.md"], clock=self.clock,
                    )
                    memory._write_atomic(home / "MEMORY.md", new_text)
        return home_edit.memory_view(home)

    def _settle_memory_change(
        self, conn: sqlite3.Connection, bot: Bot, text: str, found: memory.Change
    ) -> None:
        """What a change of the MEMORY.md that is not a chat's does to the records (inside the transaction of
        the write, under the memory lock): what the Maestro last saw of the file takes the same change, and the
        lines it took out are noted as forgotten in every turn still unsettled. `text` is the file before."""
        current = store.get_bot(conn, bot.id)
        base = current.memory_snapshot if current is not None else None
        if base is None:
            base = turns.memory_floor(conn, bot.id)
        if base is None:
            base = text
        conn.execute(
            "UPDATE bots SET memory_snapshot = ? WHERE id = ?",
            (memory.apply_change(base, found), bot.id),
        )
        now = self.clock()
        for row in conn.execute(
            "SELECT DISTINCT session_id FROM bot_turns WHERE bot_id = ? AND parked IS NULL", (bot.id,)
        ).fetchall():
            for line in found.removed:
                turn_context.note_forgotten(conn, bot.id, row["session_id"], line, now)

    def write_tidied_memory(
        self, bot: Bot, home: Path, text: str, new_text: str, files: list[str]
    ) -> int | None:
        """The MEMORY.md as the tidy-up of the bot made it (`tidy_apply`), by the way of the person's edits:
        the records and the History row of the tidy-up (`files` are the ones it touched, the topics first) are
        written in one transaction with the file, so a write that fails leaves them as they were. Returns the
        id of the row, None when the facts did not change. A file that is no longer `text` is not written
        (`BotError` with `MEMORY_CHANGED`, and the transaction goes back). Blocking; the caller holds
        `memory_lock(bot.id)`."""
        with closing(db.connect(self.db_path)) as conn, db.transaction(conn):
            found = memory.diff(text, new_text)
            self._settle_memory_change(conn, bot, text, found)
            row_id = memory.record_history(
                conn, bot_id=bot.id, session_id=None, author=dict(memory.AUTHOR_TIDY_UP), change=found,
                files=files, clock=self.clock,
            )
            if home_edit.read_memory_for_edit(home) != text:  # a write that came in since the caller read it
                raise BotError(MEMORY_CHANGED, "O MEMORY.md mudou antes de ser gravado.")
            memory._write_atomic(home / "MEMORY.md", new_text)
            return row_id

    def note_forgotten(self, session_id: str, line: str) -> None:
        """The agent of the conversation took `line` out of its MEMORY.md with `forget`: the end of
        its open turn does not put the line back (and clears it). Blocking: one small write."""
        with closing(db.connect(self.db_path)) as conn, db.transaction(conn):
            bot = store.bot_of_session(conn, session_id)
            if bot is not None:
                turn_context.note_forgotten(conn, bot.id, session_id, line, self.clock())

    def release_when_done(self, session_id: str) -> None:
        """The chat is new and made for one run of an automation (`runsIn = new`): when its turn is over
        and nobody is looking at it, its process is let go (the next message resumes it), as the Orca does
        (`releaseIdleSession`). Without this the process would wait for the idle timeout of any chat."""
        now = time.monotonic()
        for stale in [sid for sid, since in self._release_since.items() if now - since > RELEASE_FORGET_SECONDS]:
            self.forget_release(stale)
        self._release_chats[session_id] = None
        self._release_since[session_id] = now

    def forget_release(self, session_id: str) -> None:
        """The run made no turn in the chat (it did not start, or failed): nothing to let go of."""
        self._release_chats.pop(session_id, None)
        self._release_since.pop(session_id, None)

    def _schedule_release(self, session_id: str) -> None:
        since = self._release_chats.pop(session_id, None)
        self._release_since.pop(session_id, None)
        # With no loop nothing can be waited for: the chat keeps its process until the idle timeout.
        if since is None or self._closed or not self._loop_running():
            return
        self._spawn(self._release_unwatched(session_id, since))

    async def _release_unwatched(self, session_id: str, since: float) -> None:
        """After a moment for a screen to say it is looking: let the process go unless the chat has a
        message on its way, its turn is still being settled, or somebody looked since the turn ended."""
        if self.release_grace:
            await asyncio.sleep(self.release_grace)
        if (
            self._closed or session_id in self._owed or session_id in self._settling
            or session_id in self._writes
        ):
            return
        try:
            await self.sessions.release_if_unwatched(session_id, since)
        except Exception:
            logger.exception("Falha ao soltar o processo do chat %s do run", session_id)

    def _close_turn(self, bot: Bot, session_id: str, turn_id: str, round_words: str | None = None) -> None:
        """The memory of the turn that ended is settled in a thread, then its card is shown and the
        requests it read are settled, in the loop. What the turn left (who opened it, the files as
        they were when it began) is in its row (`bot_turns`); until the task ends the next message,
        the mail and a kickoff wait for it. A service that closed makes no task: what the turn left
        is settled at the next start."""
        if self._closed:
            return
        if session_id in self._release_chats:
            self._release_chats[session_id] = time.monotonic()
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            # No loop: in line.
            self._finish_turn(session_id, turn_id, self._settle_memory_safely(bot, session_id, turn_id))
            return
        previous = self._settling.get(session_id)
        task = self._spawn(self._settle_turn(previous, bot, session_id, turn_id, round_words))
        self._settling[session_id] = task
        task.add_done_callback(lambda done, sid=session_id: self._settling_done(sid, done))

    def _settling_done(self, session_id: str, task: asyncio.Task[Any]) -> None:
        if self._settling.get(session_id) is not task:
            return
        del self._settling[session_id]
        if not task.cancelled():
            # What waited for the memory (the mail) may go now.
            self.sessions.announce_idle(session_id)
            self._schedule_release(session_id)

    async def _settle_turn(
        self, previous: asyncio.Task[Any] | None, bot: Bot, session_id: str, turn_id: str,
        round_words: str | None = None,
    ) -> None:
        if previous is not None:
            await asyncio.wait([previous])  # one end of turn at a time per conversation
        published = await asyncio.to_thread(self._settle_memory_safely, bot, session_id, turn_id)
        await self._finish_turn_in_loop(session_id, turn_id, published, round_words)

    def _show_card(self, session_id: str, published: tuple[memory.Change, list[str], int] | None) -> None:
        if published is None:
            return
        try:
            self._publish_card(session_id, *published)
        except Exception:
            logger.exception("Falha ao mostrar o cartão de memória da sessão %s", session_id)

    def _finish_turn(
        self, session_id: str, turn_id: str,
        published: tuple[memory.Change, list[str], int] | None,
    ) -> None:
        """No loop: everything in line."""
        self._show_card(session_id, published)
        try:
            settled = self._settle_requests(session_id, turn_id)
        except Exception:
            logger.exception("Falha ao fechar os pedidos do turno da sessão %s", session_id)
            return
        if settled:
            self._wake_notices(*settled)

    async def _finish_turn_in_loop(
        self, session_id: str, turn_id: str,
        published: tuple[memory.Change, list[str], int] | None, round_words: str | None = None,
    ) -> None:
        """The card is shown in the loop; the writes that settle the requests go to a thread (the
        write lock may be taken for a while, and the loop serves everyone), and the notices are
        woken back in the loop. The task of the turn waits for them, so the turns of a conversation
        keep their order. What a later turn of a round said is delivered first: the row of the turn goes
        with the requests, or stays with the words when they could not be recorded (`_tell_parked`)."""
        self._show_card(session_id, published)
        untold = None
        if round_words is not None and not await self._tell_round(turn_id, session_id, round_words):
            untold = round_words
        try:
            settled = await asyncio.to_thread(self._settle_requests, session_id, turn_id, untold)
        except Exception:
            logger.exception("Falha ao fechar os pedidos do turno da sessão %s", session_id)
            return
        if settled:
            self._wake_notices(*settled)

    async def _wait_settled(self, session_id: str) -> None:
        """Wait for the end of the last turn's memory work, if it is still under way."""
        task = self._writes.get(session_id) or self._settling.get(session_id)
        while task is not None and not task.done():
            await asyncio.wait([task])
            task = self._writes.get(session_id) or self._settling.get(session_id)

    def _settle_memory_safely(
        self, bot: Bot, session_id: str, turn_id: str | None
    ) -> tuple[memory.Change, list[str], int] | None:
        try:
            return self._settle_memory(bot, session_id, turn_id)
        except Exception:
            logger.exception("Falha ao fechar a memória do turno da sessão %s", session_id)
            return None

    def _settle_memory(
        self, bot: Bot, session_id: str, turn_id: str | None
    ) -> tuple[memory.Change, list[str], int] | None:
        """Blocking (a thread): the files and the records of the end of the turn `turn_id` (None:
        an end with no record of its turn, labelled only by the other turns of the bot). What the
        card is made of, or None when there is no card."""
        home = self.home_of(bot)
        now = self.clock()
        with self.memory_lock(bot.id), closing(db.connect(self.db_path)) as conn:
            current = store.get_bot(conn, bot.id)
            if current is None:
                return None
            turn = turns.get(conn, turn_id) if turn_id is not None else None
            if turn_id is not None and turn is None:
                return None  # already settled
            # The facts the turn takes are another agent's when it came from outside, or when a turn
            # of the bot's other chats did (open, or ended and not settled yet): it may have written
            # them (RB A.4.4).
            beside = turns.outside_beside(conn, bot.id, turn_id)
            outside = (turn is not None and turn.outside) or beside
            label = turn_end.OUTSIDE_LABEL if outside else None
            if turn is not None and turn.source == turns.AUTOMATION and not beside:
                # The prompt of a run opened it: its facts say which automation they came from.
                label = (
                    turn_end.automation_label(conn, turn.automation_run_id)
                    if turn.automation_run_id else turn_end.AUTOMATION_LABEL
                )
            memory_start = turn.memory_start if turn is not None else None
            topics_before = turn.topics_start if turn is not None else None
            title_row = conn.execute(
                "SELECT title FROM sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
            title = (
                chats.display_title(current, session_id, title_row["title"])
                if title_row is not None else None
            )
            home_chat = session_id == current.chat_session_id
            # The memory as the Maestro last saw it. A bot with no record of it (an older one, or
            # the first turn) has the file as it was when the turn began, else as it is now: what
            # was there before is nobody's new fact.
            if current.memory_snapshot is not None:
                before = current.memory_snapshot
            elif memory_start is not None:
                before = memory_start
            else:
                before = bot_home.read_memory(home)
            forgotten = set(turn_context.forgotten_lines(conn, session_id))
            settled = turn_end.settle_memory(home, before, forgotten, label)
            touched = (
                {} if topics_before is None
                else turn_end.touched_topics(topics_before, turn_end.topic_state(home))
            )
            change = memory.Change([], []) if settled is None else memory.diff(before, settled.final)
            files = ["MEMORY.md"] if settled is not None and settled.final != before else []
            files += [f"memory/{name}" for name in touched]
            with db.transaction(conn):
                if settled is not None:
                    conn.execute(
                        "UPDATE bots SET memory_snapshot = ? WHERE id = ?", (settled.final, bot.id)
                    )
                    if memory_start is not None:
                        turn_context.mark_memory_written(
                            conn, bot.id, session_id, memory_start, settled.final, now
                        )
                if not beside:
                    # What changed in `memory/` is this turn's writing only when no turn from
                    # outside ran beside it: the next turn tells the rest.
                    turn_context.mark_topics_known(conn, bot.id, session_id, touched, now)
                turn_context.clear_forgotten(conn, bot.id, session_id, now)
                memory.record_history(
                    conn, bot_id=bot.id, session_id=session_id,
                    author={
                        "kind": "chat", "sessionId": session_id, "title": title,
                        **({"home": True} if home_chat else {}),
                    },
                    change=change, files=files, clock=self.clock,
                )
        return (change, files, len(touched)) if files else None

    def _publish_card(
        self, session_id: str, change: memory.Change, files: list[str], notes: int
    ) -> None:
        """The card of the turn's memory changes in the live conversation, and the event that says
        so, with the values that look like secrets hidden."""
        added = [quiet.hide_secrets(line) for line in change.added]
        removed = [quiet.hide_secrets(line) for line in change.removed]
        other = not added and not removed and "MEMORY.md" in files
        summary = turn_end.card_summary(len(added), len(removed), notes, other)
        card = {"added": added, "removed": removed, "files": files}
        self.sessions.add_memory_card(session_id, summary, card)
        self.sessions.emit_session_event(
            session_id, "bot.memory_updated", {"session_id": session_id, **card}
        )

    async def notify_dropped_requests(self, rows: list[dict[str, Any]]) -> None:
        """Requests to a bot's chat that nobody read were dropped (`bot_requests` rows, now
        `dropped` with their `reason`): their senders are told, once, and the requests' mail is
        taken back. A sender that is gone is told nothing."""
        if not rows:
            return

        def work(unit: Any) -> None:
            unit.wake.extend(
                requests.tell_dropped(unit.conn, rows, now=int(unit.clock()), clock=unit.clock)
            )

        await self.orchestration.run(work)

    # --- Reading --------------------------------------------------------------------------------

    def settings(self) -> store.BotsSettings:
        return store.load_bots_settings(self.db_path)

    def require_enabled(self) -> None:
        if not self.settings().enabled:
            raise BotError("bots_disabled", BOTS_DISABLED)

    def home_of(self, bot: Bot) -> Path:
        """The bot's folder: a folder directly under the bots folder, or `BotError`."""
        root = bot_home.bots_root(self.data_dir)
        home = root / bot.folder
        if (
            not bot.folder
            or not is_within(home, root)
            or home.resolve().parent != root.resolve()
        ):
            raise BotError("invalid_argument", HOME_OUTSIDE, {"folder": bot.folder})
        return home

    def get(self, bot_id: str) -> Bot:
        """The bot, or `bot_not_found`. Blocking."""
        with closing(db.connect(self.db_path)) as conn:
            return self._require(conn, bot_id)

    def bots(self) -> list[Bot]:
        """Every bot, in the sidebar order. Blocking."""
        with closing(db.connect(self.db_path)) as conn:
            return store.list_bots(conn)

    def view(self, bot: Bot) -> dict[str, Any]:
        """The bot as the screens read it: its columns, its folder and the description in its
        SOUL.md. Blocking (it reads the file)."""
        home = self.home_of(bot)
        return {
            "id": bot.id,
            "name": bot.name,
            "mascot": bot.mascot,
            "color": bot.color,
            "paused": bot.paused,
            "model": bot.model,
            "effort": bot.effort,
            "permission_mode": bot.permission_mode,
            "notifications": bot.notifications,
            "sidebar_order": bot.sidebar_order,
            "chat_session_id": bot.chat_session_id,
            "first_run": bot.first_run,
            "items_stale": bot.items_stale,
            "items_seen": bot.items_seen,
            "look_around": routines_store.look_config(bot),
            "tidy_up": routines_store.tidy_config(bot),
            "project_id": bot.project_id,
            "linked_project_id": bot.linked_project_id,
            "folder": bot.folder,
            "home": str(home),
            "description": bot_home.soul_description(bot_home.read_soul(home)),
            "created_at": bot.created_at,
            "updated_at": bot.updated_at,
        }

    # --- The hooks of the session manager ---------------------------------------------------------

    def bot_of_conversation(
        self, session_id: str, project_id: int, record: Any = None
    ) -> dict[str, Any] | None:
        """Which bot a conversation belongs to (in memory), for its summary. `record` (the
        conversation's, when the caller has it) tells whether the chat is closed."""
        bot = self._by_project.get(project_id)
        if bot is None:
            return None
        home = bot.chat_session_id == session_id
        if record is None:
            record = self.sessions.loaded_record(session_id)
        # The rule of `chats.is_closed`, from memory: the Home Chat is never closed; a side chat the
        # person finished or discarded is, until reopened; an earlier Home Chat is for good.
        closed = not home and (
            session_id in self._closed_chats
            or (record is not None and (bool(record.finished) or record.mark == "discarded"))
        )
        return {
            "id": bot.id,
            "name": bot.name,
            "mascot": bot.mascot,
            "color": bot.color,
            "home": home,
            "closed": closed,
            "first_run": bot.first_run,
            "paused": bot.paused,
            # The screen filters the notifications of the browser by them (see `turn_unread`).
            "notifications": dict(bot.notifications),
        }

    def acting_for_bot(self, session_id: str) -> dict[str, Any] | None:
        """The bot a worker acts for (in memory), for its summary: only a worker `worker-start` made,
        started by a bot's chat or by a worker that was (`orchestration.workers.started_for_bot`)."""
        bot_id = self._acting.get(session_id)
        project_id = None if bot_id is None else self._project_of.get(bot_id)
        bot = None if project_id is None else self._by_project.get(project_id)
        if bot is None:
            return None
        return {
            "id": bot.id, "name": bot.name, "mascot": bot.mascot, "color": bot.color,
            "notifications": dict(bot.notifications),
        }

    def _read_acting(
        self, at: dict[str, str], acting: dict[str, str]
    ) -> tuple[dict[str, str], dict[str, str]]:
        """The newest worker Dispatch of each conversation, and the bot each worker acts for: the
        ones whose newest Dispatch is the one they were read at keep what they had, the others are
        read through `started_for_bot` (the chain of creators, through the Dispatches `worker-start`
        made only). Blocking."""
        from claudio_maestro.orchestration.store.dispatches import (
            latest_worker_dispatch,
        )
        from claudio_maestro.orchestration.workers import started_for_bot

        newest: dict[str, str] = {}
        found: dict[str, str] = {}
        try:
            with closing(db.connect(self.db_path)) as conn:
                for row in conn.execute(
                    "SELECT d.assignee_session_id AS session_id, d.id AS id FROM orch_dispatches d"
                    " JOIN orch_workers w ON w.dispatch_id = d.id"
                    " WHERE d.assignee_session_id IS NOT NULL ORDER BY d.rowid"
                ):
                    newest[row["session_id"]] = row["id"]
                for session_id, dispatch_id in newest.items():
                    if at.get(session_id) == dispatch_id:
                        if session_id in acting:
                            found[session_id] = acting[session_id]
                        continue
                    dispatch = latest_worker_dispatch(conn, session_id)
                    bot = None if dispatch is None else started_for_bot(conn, dispatch)
                    if bot is not None:
                        found[session_id] = bot.id
        except sqlite3.Error:
            logger.exception("Falha ao ler os bots a quem os workers servem")
            return at, acting
        return newest, found

    def _read_closed_chats(self) -> set[str]:
        try:
            with closing(db.connect(self.db_path)) as conn:
                return {
                    row["session_id"]
                    for row in conn.execute(
                        "SELECT session_id FROM bot_session_context WHERE closed_at IS NOT NULL"
                    )
                }
        except sqlite3.Error:
            logger.exception("Falha ao ler os chats antigos dos bots")
            return set()

    async def refresh_acting(self, *, announce: bool = True) -> set[str]:
        """Read again which bot each worker acts for (a worker started, or a new Dispatch made a
        worker's newest one) and announce the sessions whose bot changed (`session.updated`, in the
        loop). Returns them. Never raises."""
        async with self._acting_lock:
            try:
                # Copies: the thread must not see what the loop changes meanwhile (`delete`).
                at, acting = await asyncio.to_thread(
                    self._read_acting, dict(self._acting_at), dict(self._acting)
                )
            except Exception:
                logger.exception("Falha ao ler os bots a quem os workers servem")
                return set()
            # A bot deleted while the pass read: its workers do not come back.
            acting = {
                session_id: bot_id for session_id, bot_id in acting.items()
                if bot_id in self._project_of
            }
            changed = {
                session_id
                for session_id in self._acting.keys() | acting.keys()
                if self._acting.get(session_id) != acting.get(session_id)
            }
            self._acting_at, self._acting = at, acting
        if announce:
            await self._announce_sessions(sorted(changed))
        return changed

    async def _announce_sessions(self, session_ids: Collection[str]) -> None:
        announce = getattr(self.sessions, "announce_session", None)
        if announce is None:
            return
        for session_id in session_ids:
            try:
                await announce(session_id)
            except Exception:
                logger.exception("Falha ao anunciar a sessão %s", session_id)

    async def _roles_changed(self, session_ids: set[str]) -> None:
        """A conversation took a role in the orchestration (before the screens are told): a new
        worker's bot is known by then, and its announcement carries it."""
        changed = await self.refresh_acting(announce=False)
        # The ones whose role changed are announced by the caller, with this already in the summary.
        await self._announce_sessions(sorted(changed - set(session_ids)))

    def _workers_of(self, bot_id: str) -> list[str]:
        return sorted(session_id for session_id, owner in self._acting.items() if owner == bot_id)

    def _is_background(self, session_id: str) -> bool:
        """Memory only: the conversation is loaded and is the one of a Look around or of a tidy-up
        (`sessions.background`). Such a conversation is no chat of the bot: it counts no turn, asks
        nothing of the person, leaves nothing unread and is told nothing by the notes of the turns."""
        record = self.sessions.loaded_record(session_id)
        return record is not None and record.background is not None

    def session_policy(self, session_id: str) -> str | None:
        """`look` or `tidy` when the conversation is a routine of a bot, else None: what its process is
        restricted to (`SessionManager.set_session_policy`). The mark it was born with, from memory when it is
        loaded and from the database when not (a start after a restart): it runs while a process opens, on the
        event loop, and is one indexed read of one row."""
        record = self.sessions.loaded_record(session_id)
        if record is not None:
            return record.background
        with closing(db.connect(self.db_path)) as conn:
            return background.is_background(conn, session_id)

    def _is_bot_session(self, session_id: str) -> bool:
        """Memory only: the conversation is loaded (it is about to start or run a process) and its
        project is a bot's."""
        record = self.sessions.loaded_record(session_id)
        return record is not None and record.project_id in self._by_project

    def _is_round(self, session_id: str) -> bool:
        """One indexed read (see `chats.is_round`): the record in memory only knows the run while the
        history of the automation keeps it."""
        with closing(db.connect(self.db_path)) as conn:
            return chats.is_round(conn, session_id)

    def _holds_nothing(self, session_id: str, run_id: str | None) -> bool:
        """The conversation is a round and the message of `run_id` (None: of no run) is its own: the run that
        opened it, or nothing a person asked to be told there. A run sent to it is the owner's choice of chat."""
        with closing(db.connect(self.db_path)) as conn:
            opened_by = chats.round_run(conn, session_id)
        return opened_by is not None and run_id in (None, opened_by)

    def _turn_run(self, session_id: str) -> str | None:
        """The run whose message opened the turn the conversation runs, or the one that just ended, read as
        `opened_by_owner` reads who opened it."""
        if self.sessions.turn_by_owner(session_id) is not None:
            return self.sessions.turn_run_id(session_id)
        with closing(db.connect(self.db_path)) as conn:
            opened = turns.open_of(conn, session_id)
        return None if opened is None else opened.automation_run_id

    def question_denial(self, session_id: str, tool_name: str) -> str | None:
        """A bot does not open the plan (it is the person's tool, and the chat is never in plan
        mode); it may ask its owner, except in a round, which the owner does not follow."""
        if tool_name not in ("EnterPlanMode", "AskUserQuestion") or not self._is_bot_session(session_id):
            return None
        if tool_name == "EnterPlanMode":
            return texts.PLAN_DENIED
        return texts.ROUND_QUESTION_DENIED if self._is_round(session_id) else None

    def disallowed_tools(self, session_id: str) -> list[str]:
        """The tools a process of a bot's conversation starts without (in `bypassPermissions` the
        CLI never asks `can_use_tool`, so it has to be taken away at the process)."""
        if not self._is_bot_session(session_id):
            return []
        return ["EnterPlanMode", "AskUserQuestion"] if self._is_round(session_id) else ["EnterPlanMode"]

    def system_prompt(self, session_id: str) -> str | None:
        """The preamble of a bot's conversation, with its SOUL.md and MEMORY.md read now; None for
        any other conversation. It makes the folder complete first (a process of a bot opens in a
        whole home: generated files, skill links)."""
        with closing(db.connect(self.db_path)) as conn:
            bot = store.bot_of_session(conn, session_id)
            if bot is None:
                return None
            home = self.home_of(bot)
            try:
                self._complete_home(bot)
            except Exception:
                logger.exception("Falha ao conferir a pasta do bot %s", bot.id)
            soul, memory_text = bot_home.read_soul(home), bot_home.read_memory(home)
            # Read once, so that the preamble and the record of it tell the same project.
            project = linked_project.load(conn, bot)
            if background.is_background(conn, session_id):
                # No notes follow its turns, so there is nothing to compare with what it was told.
                return preamble.build_preamble(
                    name=bot.name, soul=soul, memory=memory_text, project=project
                )
            # What this process is told is what the conversation has been given: the notes of its
            # turns bring what changes from here on.
            try:
                with db.transaction(conn):
                    turn_context.record_spawn(
                        conn, bot, session_id, soul=soul, memory_text=memory_text, home=home,
                        now=self.clock(), project=project,
                    )
            except Exception:
                logger.exception("Falha ao gravar o que a sessão %s do bot recebeu", session_id)
        return preamble.build_preamble(name=bot.name, soul=soul, memory=memory_text, project=project)

    def turn_notes(
        self, session_id: str, carried: bool, automation_run_id: str | None = None,
        message_id: str | None = None,
    ) -> str | None:
        """The notes that go ahead of the words of the message about to be sent to a bot's
        conversation (what changed since it last knew), or None for nothing to say and for any
        other conversation. What they carry is held until the agent takes the message
        (`turn_notes_accepted`). `carried` false is a message with no words of the person (mail);
        the kickoff is one too, and so is the prompt of a run of an automation
        (`automation_run_id`: the turn it opens belongs to that run). `message_id` is the id the agent is given
        for the message: the result notes of the automations the notes carry are read with it. Blocking: it reads
        the bot's files and chats, so it runs in a thread."""
        started = time.monotonic()
        with closing(db.connect(self.db_path)) as conn:
            bot = store.bot_of_session(conn, session_id)
            if bot is None or background.is_background(conn, session_id):
                return None
            owner = carried and session_id not in self._kicking_off and automation_run_id is None
            # What opens the turn decides the label of the facts it writes, and the topic files as
            # they stand now say which ones the turn itself changed: the turn's row takes them when
            # the agent takes the message (`turn_notes_accepted`).
            source = (
                turns.OWNER if owner else turns.KICKOFF if session_id in self._kicking_off
                else turns.AUTOMATION if automation_run_id is not None else turns.AGENT
            )
            home = self.home_of(bot)
            start = turns.start_of(
                source, bot_home.read_memory(home), turn_end.topic_state(home), automation_run_id
            )
            found = turn_context.plan(
                conn, bot, session_id, carried=owner, home=self.home_of(bot), now=self.clock(),
                deadline=started + turn_context.PLAN_BUDGET_SECONDS,
            )
            receipt = dict(found.receipt) if found is not None else {}
            if owner:
                receipt[turn_context.OWNER_TURN] = True
            if turn_context.AUTOMATION_NOTES in receipt and message_id is not None:
                receipt[turn_context.NOTES_MESSAGE] = message_id
            receipt[turn_context.TURN_START] = start
            with db.transaction(conn):
                turn_context.hold(conn, bot.id, session_id, receipt, self.clock())
        return found.text if found is not None else None

    def turn_notes_accepted(self, session_id: str) -> None:
        """The agent took the message the last notes of the conversation went with: what they
        carried is given now (and the turn it opens is the person's, or not). A turn of the
        conversation still open then has its end never seen (no event told it): the message just
        taken opens a turn of its own, so that one ended without a result. Both are one write, in
        the line of the conversation's turn writes (`_write_in_order`). Whether the turn found open
        may be closed (the conversation runs no other) is decided here, in the loop, at the event."""
        if not self._is_bot_session(session_id) or self._is_background(session_id):
            return
        only_new = self._only_turn_is_new(session_id)

        def work(busy_ms: int | None) -> "tuple[_Ended | None, list[dict[str, Any]]]":
            return self._record_accepted(session_id, only_new, busy_ms)

        def follow(result: "tuple[_Ended | None, list[dict[str, Any]]]") -> None:
            ended, read = result
            self._show_notes_read(session_id, read)
            self._after_end(session_id, ended)

        self._write_in_order(session_id, work, follow)

    def _show_notes_read(self, session_id: str, read: list[dict[str, Any]]) -> None:
        """The chat shows the notes the message just taken marked as read (`readWith`), where it already shows them:
        one that is not among its items is not put at the end."""
        for each in read:
            try:
                self.sessions.replace_automation_note(session_id, each, automation_notes.old_client_text(each))
            except Exception:
                logger.exception("Falha ao mostrar a nota do run %s como lida", each.get("runId"))

    def _record_accepted(
        self, session_id: str, close_stale: bool, busy_ms: int | None
    ) -> "tuple[_Ended | None, list[dict[str, Any]]]":
        """One transaction: the turn left open is ended (when `close_stale`), the receipt of the
        message is given, and the turn it opens begins. The card of the message just taken is handed
        to the chat, not read by the turn that ended. The result notes the message carried are read now:
        their lines of the chat are written again with `readWith` (keeping their time), and handed back to be
        shown as read."""
        with closing(db.connect(self.db_path)) as conn:
            if busy_ms is not None:
                conn.execute(f"PRAGMA busy_timeout = {int(busy_ms)}")
            with db.transaction(conn):
                ended = None
                if close_stale:
                    stale = turns.open_of(conn, session_id)
                    # A round's later turn whose end nobody saw did not finish: the Home Chat hears of it.
                    untold = (
                        stale is not None and self.on_round_turn_end is not None and stale.source != turns.OWNER
                        and chats.is_round(conn, session_id)
                    )
                    ended = self._end_in(
                        conn, session_id, good=False, reason=None, require_open=True,
                        mark_held=False, read_offered=False, round_words="" if untold else None,
                    )
                start, read = turn_context.promote(conn, session_id, self.clock())
                if start is not None:
                    turns.open_turn(conn, session_id, start, self.clock())
                for each in read:
                    # A line that cannot be rewritten must not undo the read: the agent was told all the same.
                    try:
                        chat_rows.save_note(
                            conn, session_id, each, automation_notes.old_client_text(each), int(self.clock())
                        )
                    except sqlite3.Error:
                        logger.exception("Falha ao regravar a linha da nota do run %s", each.get("runId"))
        return ended, read

    def _only_turn_is_new(self, session_id: str) -> bool:
        """The conversation runs no turn but the one the message just taken opens (a chat of a bot
        takes a message only when idle; anything else is left for the turn's own end)."""
        try:
            return self.sessions.get(session_id).pending_turns <= 1
        except Exception:
            return False

    def turn_notes_refused(self, session_id: str) -> None:
        """The agent did not take the message the last notes of the conversation went with: what
        they carried is owed again (and the turn it would open never began)."""
        with closing(db.connect(self.db_path)) as conn, db.transaction(conn):
            turn_context.drop_pending(conn, session_id, self.clock())

    def launch_policy(self, conn: sqlite3.Connection, project_id: int) -> dict[str, Any] | None:
        """What a new conversation of the project is born with: the bot's own choices, and for what
        it leaves to "igual às conversas" the preferences for new conversations. Never plan mode.
        None when the project is no bot's. It runs inside the transaction that creates the
        conversation, so a bot being created is already visible."""
        bot = store.bot_of_project(conn, project_id)
        return None if bot is None else self._launch_values(conn, bot)

    def _launch_values(self, conn: sqlite3.Connection, bot: Bot) -> dict[str, Any]:
        model, effort, mode = self.sessions.new_session_options(conn)
        mode = bot.permission_mode or mode
        if mode == "plan":
            mode = PLAN_REPLACEMENT
        return {
            "permission_mode": mode,
            "model": bot.model or model,
            "effort": bot.effort or effort,
        }

    def opened_by_owner(self, session_id: str) -> bool:
        """Whether the owner opened the turn the conversation runs, or the one that just ended. A turn
        the CLI opens by itself is of whoever opened the last one. The session says it
        (`turn_by_owner`); when it cannot (a restart of the backend, a session let go), the turn still
        open does, else the last one the database recorded. Only asked of rounds: the kickoff, which
        the session would take for the owner's words, never happens in one."""
        known = self.sessions.turn_by_owner(session_id)
        if known is not None:
            return known
        with closing(db.connect(self.db_path)) as conn:
            opened = turns.open_of(conn, session_id)
            source = opened.source if opened is not None else turns.last_source(conn, session_id)
        return source == turns.OWNER

    def turn_unread(self, session_id: str, failed: bool, quiet_reply: bool) -> bool | None:
        """Whether the turn of a bot's conversation that just ended leaves it unread (RB D.6.1),
        or None for a conversation that is no bot's. A paused or muted bot marks nothing; a quiet
        reply is no news; a failed turn counts under "Não conseguiu terminar", any other under
        "Tarefa concluída". A round leaves nothing unread, unless the owner wrote what it answers or
        it is the turn of another run sent to it.
        It runs at the end of every turn, in the loop: at most one indexed read or two."""
        record = self.sessions.loaded_record(session_id)
        bot = self._by_project.get(record.project_id) if record is not None else None
        if bot is None:
            return None
        if record is not None and record.background is not None:
            return False  # a Look around or a tidy-up is read by nobody and never notifies
        if (
            self._is_round(session_id) and not self.opened_by_owner(session_id)
            and self._holds_nothing(session_id, self._turn_run(session_id))
        ):
            return False  # what a round has for the owner goes to the Home Chat
        switches = bot.notifications
        if bot.paused or switches.get("muted"):
            return False
        if failed:
            return bool(switches.get("couldNotFinish", True))
        if quiet_reply:
            return False
        return bool(switches.get("taskComplete", True))

    # --- The queue of the person's messages -------------------------------------------------------

    def mail_hold(self, session_id: str) -> bool:
        """The conversation owes its person something that goes before the mail of the
        orchestration: a message waiting in the queue, or being written to it, or the memory of the
        turn that just ended, still being settled; or it belongs to a paused bot."""
        return (
            session_id in self._owed or session_id in self._settling or session_id in self._writes
            or self._reserved.get(session_id, 0) > 0 or self._paused_chat(session_id)
        )

    def resumes_when_finished(self, record: Any) -> bool:
        """The Home Chat is never closed (SPEC 8.1): finished by the person, it still takes mail,
        which resumes it. A side chat does not, nor does a Home Chat being replaced or whose bot
        is being deleted (the close of those is the service's own)."""
        bot = self._by_project.get(record.project_id)
        return (
            bot is not None and bot.chat_session_id == record.session_id
            and record.session_id not in self._no_flush and bot.id not in self._deleting
        )

    def _paused_chat(self, session_id: str) -> bool:
        """The conversation is a chat of a paused bot: it takes no orchestration mail until the
        bot is resumed (RB D.2.3). Answered from memory: the conversation if it is loaded, else
        the ones noted when the bot was paused (or at the start)."""
        if not self._paused_sessions:
            return False
        record = self.sessions.loaded_record(session_id)
        if record is not None:
            bot = self._by_project.get(record.project_id)
            return bot is not None and bot.paused
        return any(session_id in ids for ids in self._paused_sessions.values())

    def _read_paused(self) -> dict[int, set[str]]:
        """The conversations of every paused bot. Blocking."""
        paused = [bot for bot in self._by_project.values() if bot.paused]
        if not paused:
            return {}
        try:
            with closing(db.connect(self.db_path)) as conn:
                return {bot.project_id: set(self._session_ids(conn, bot.project_id)) for bot in paused}
        except sqlite3.Error:
            logger.exception("Falha ao ler as conversas dos bots pausados")
            return {}

    def _read_owed(self) -> set[str]:
        """The conversations that have rows in the queue. Blocking."""
        try:
            with closing(db.connect(self.db_path)) as conn:
                return {
                    row["session_id"]
                    for row in conn.execute("SELECT DISTINCT session_id FROM bot_pending_sends")
                }
        except sqlite3.Error:
            logger.exception("Falha ao ler as mensagens da fila dos bots")
            return set()

    @staticmethod
    def _queued_origin(conn: sqlite3.Connection, run_ref: str | None, at: int) -> dict[str, Any] | None:
        """Where a message of a run that waits in the queue comes from: the origin the send gives it once it goes.
        None for the person's own, and when nothing knows the run or the read failed."""
        if run_ref is None:
            return None
        run_id, _, kind = run_ref_parts(run_ref)
        try:
            facts = chat_rows.run_facts(conn, run_id)
        except Exception:
            logger.exception("Falha ao ler o run %s de uma mensagem da fila", run_id)
            return None
        if facts is None:
            return None
        return chat_rows.origin_of(run_id, facts, at, kind if kind in ("result", "followup") else None)

    def _queued_rows(self, session_id: str) -> list[dict[str, Any]]:
        """What waits in the queue of a conversation, oldest first: `{"id", "item_id", "text",
        "images", "origin"}`. Blocking."""
        with closing(db.connect(self.db_path)) as conn:
            rows = conn.execute(
                "SELECT * FROM bot_pending_sends WHERE session_id = ? ORDER BY id", (session_id,)
            ).fetchall()
            found = []
            for row in rows:
                try:
                    images = json.loads(row["images"])
                except ValueError:
                    images = []
                found.append({
                    "id": row["id"], "item_id": self._item_id(row["id"]), "text": row["text"],
                    "images": images if isinstance(images, list) else [],
                    "origin": self._queued_origin(conn, row["automation_run_id"], row["created_at"]),
                })
        return found

    def queued_sends(self, session_id: str) -> list[dict[str, Any]]:
        """What the screen of a conversation built from the saved one shows again as pending (see
        `SessionManager.set_queued_sends`). Blocking."""
        return [
            {key: row[key] for key in ("item_id", "text", "images", "origin")}
            for row in self._queued_rows(session_id)
        ]

    def _spawn(self, coroutine: Any) -> asyncio.Task[Any]:
        task = asyncio.ensure_future(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._task_done)
        return task

    def _task_done(self, task: asyncio.Task[Any]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logger.error("Falha ao mandar a fila de um bot", exc_info=task.exception())

    async def settled(self) -> None:
        """Wait until no send of the queue is in flight (timers do not count)."""
        while self._tasks:
            pending = [task for task in self._tasks if not task.done()]
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            else:
                # Finished, but the loop has not yet run the callback that forgets them: a gather
                # of finished tasks completes at once, without giving it the chance (the loop
                # would spin here for good, past any timeout).
                await asyncio.sleep(0)

    def _on_idle(self, session_id: str) -> None:
        """A conversation can take a message: the oldest of the person's queue goes first (one per
        turn, ahead of the mail, which `mail_hold` keeps back meanwhile), else a kickoff that
        ended in silence goes again. Once the person has spoken, it does not."""
        if session_id in self._owed:
            self._retry_kickoffs.pop(session_id, None)
            self._spawn(self._flush(session_id))
        elif session_id in self._retry_kickoffs:
            self._start_kickoff(self._retry_kickoffs.pop(session_id), retry=True)
        if self._is_bot_session(session_id) and not self._is_background(session_id):
            self._spawn(self.reconcile_questions(session_id))

    async def reconcile_questions(self, session_id: str | None = None) -> None:
        """The questions a chat read and did not answer end as `unanswered`, and their senders are
        told, once the chat is idle and nothing would still wake it (RB D.3.2): no turn running or
        settling, nothing owed to the person, no worker it started still running and no card of mail
        waiting for it. A chat that was closed (a finished or discarded side chat, an earlier Home
        Chat) is read by nobody again: its questions end at once. The Home Chat is never closed: one
        the person finished keeps its questions `read` until the mail that resumes it is decided.
        It runs when a turn ends (after the queue), when a chat is closed, when the orchestration
        commits something (a worker may have ended with no mail) and at the start, for what a
        restart left; without `session_id` it looks at every chat. What may still
        wake a chat is read again inside the write (`requests.reconcile_questions`); in doubt the
        question stays open. The reads are in a thread; never raises."""
        try:
            candidates = await asyncio.to_thread(
                self._read_questions, session_id, frozenset(self._deleting)
            )
            idle: list[str] = []
            closed: set[str] = set()
            owners = dict(candidates)
            for candidate in owners:
                if candidate in self._no_flush:
                    continue  # the Home Chat being replaced: its requests are dropped, not ended
                state = await self.sessions.mail_state(candidate, for_person=True)
                if state == "parked":
                    closed.add(candidate)
                elif await self.sessions.is_finished(candidate):
                    continue  # a Home Chat the person finished: it is not closed, the next mail resumes it
                elif not self.mail_hold(candidate) and await self.sessions.mail_state(candidate) == "idle":
                    idle.append(candidate)
            # Looked at again, with nothing awaited since: what a close drops is not the reconciler's.
            idle = [chat for chat in idle if chat not in self._no_flush]
            closed = {chat for chat in closed if chat not in self._no_flush}
            if not idle and not closed:
                return
            deciding = [*idle, *closed]
            written, cards = await asyncio.to_thread(
                self._reconcile_questions, deciding, closed, {chat: owners[chat] for chat in deciding}
            )
        except Exception:
            logger.exception("Falha ao decidir as perguntas sem resposta dos bots")
            return
        self._wake_notices(written, cards)

    def _read_questions(self, session_id: str | None, deleting: frozenset[str]) -> list[tuple[str, str]]:
        with closing(db.connect(self.db_path)) as conn:
            return requests.chats_with_read_questions(conn, session_id, except_bots=deleting)

    def _reconcile_questions(
        self, session_ids: list[str], closed: set[str], owners: dict[str, str]
    ) -> tuple[list[dict[str, Any]], dict[str, tuple[str, str]]]:
        """The write, in a thread. The loop's looks are a moment old: with the write lock taken and
        before each chat is decided, a Home Chat that is being replaced (`_no_flush`) or a bot that is
        being deleted (`_deleting`) is left alone, since what it read is dropped right after. Both
        marks go up before anything is closed and come down after the drop is committed."""
        with closing(db.connect(self.db_path)) as conn:
            # A look without the write lock first: every batch of commits of the orchestration comes
            # here, and a chat a worker still holds should not cost a `BEGIN IMMEDIATE` to be left
            # alone. It only spares the write; the same look is taken again inside it.
            session_ids = requests.undecided(conn, session_ids, closed)
            if not session_ids:
                return [], {}
            with db.transaction(conn):
                session_ids = [
                    chat for chat in session_ids
                    if chat not in self._no_flush and owners.get(chat) not in self._deleting
                ]
                written = requests.reconcile_questions(
                    conn, session_ids, now=int(self.clock()), clock=self.clock, closed=closed
                )
                return written, queue_cards(conn, written)

    def _orchestration_committed(self) -> None:
        """Something the orchestration committed may have ended a worker that mailed nothing: the
        questions the chats read are decided again."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        self._spawn(self.reconcile_questions())
        self._spawn(self._announce_item_workers())
        self._spawn(self.refresh_acting())

    def _item_worker_marks(self) -> dict[str, tuple]:
        """Per bot, what the item views read of the workers started for its items (`bot-item:<uid>`)
        that only an end changes: for each Dispatch, whether it ended (`completed`, `failed` or
        `circuit_broken`), whether its worker was stopped or abandoned, and whether it was released.
        A worker going from working to resting and back is no change. Blocking."""
        marks: dict[str, list[tuple]] = {}
        with closing(db.connect(self.db_path)) as conn:
            for row in conn.execute(
                "SELECT i.owner_bot_id, d.id,"
                " CASE WHEN d.status IN ('completed', 'failed', 'circuit_broken') THEN d.status END,"
                " CASE WHEN w.state IN ('stopped', 'abandoned') THEN w.state END,"
                " w.release_state = 'released'"
                " FROM orch_dispatches d JOIN bot_items i ON i.uid = substr(d.origin_ref, ?)"
                " LEFT JOIN orch_workers w ON w.dispatch_id = d.id"
                " WHERE d.origin_ref LIKE ?",
                (len(BOT_ITEM_ORIGIN) + 1, f"{BOT_ITEM_ORIGIN}%"),
            ):
                marks.setdefault(row[0], []).append(tuple(row[1:]))
        return {bot_id: tuple(sorted(rows, key=repr)) for bot_id, rows in marks.items()}

    async def _announce_item_workers(self) -> None:
        """A worker tied to an item ended, failed or was stopped (the orchestration committed it): the
        screens read the items of its owner again, once per bot for a batch of commits. One look at a
        time, so two overlapping ones never write back an older picture. Never raises."""
        async with self._item_workers_lock:
            try:
                marks = await asyncio.to_thread(self._item_worker_marks)
            except Exception:
                logger.exception("Falha ao ler os workers dos itens dos bots")
                return
            before, self._item_workers = self._item_workers or {}, marks
            # In the loop, after the read: the hub is not thread-safe.
            for bot_id in sorted(marks.keys() | before.keys()):
                if marks.get(bot_id) != before.get(bot_id):
                    self.announce("bots.items_changed", {"botId": bot_id})

    async def person_send(
        self, session_id: str, text: str, images: list[dict[str, Any]]
    ) -> dict[str, Any] | None:
        """A message of the person to a conversation. None for one that is no bot's (the caller
        sends it as always). In a bot's chat it never joins a turn in progress (RB D.2.1): it goes
        at once when the chat is idle, else it waits in the queue (`bot_pending_sends`), shown as
        pending, and leaves at the next idle moment, one per turn. Answers like a send, or with
        `{"queued": true, "state"}`. A paused bot refuses (`bot_paused`)."""
        session = self.sessions.get(session_id)
        bot = self._by_project.get(session.record.project_id)
        if bot is None:
            return None
        if bot.paused:
            raise BotError("bot_paused", PAUSED_SEND.format(name=bot.name), {"bot": bot.id})
        text = text or ""
        if not text.strip() and not images:
            raise EmptyMessageError("A mensagem está vazia.")
        validate_images(list(images))
        if text.split(None, 1)[:1] == ["/clear"]:
            # The agent starts over: what the automations told the chat and it had not read never goes.
            cleared = await asyncio.to_thread(self._clear_notes, session_id)
            for each in cleared:
                # The chat shows them as what they are now: they arrived before the clear and will not go.
                try:
                    self.sessions.replace_automation_note(session_id, each, automation_notes.old_client_text(each))
                except Exception:
                    logger.exception("Falha ao mostrar a nota do run %s como anterior ao /clear", each.get("runId"))
        return await self._submit(session, session_id, text, images)

    def _clear_notes(self, session_id: str) -> list[dict[str, Any]]:
        """Leave the unread notes behind and rewrite their lines of the chat with `cleared`; those notes."""
        try:
            with closing(db.connect(self.db_path)) as conn, db.transaction(conn):
                cleared = automation_notes.clear_unread(conn, session_id, self.clock())
                for each in cleared:
                    # A line that cannot be rewritten must not undo the mark: the note stays behind all the same.
                    try:
                        chat_rows.save_note(
                            conn, session_id, each, automation_notes.old_client_text(each), int(self.clock())
                        )
                    except sqlite3.Error:
                        logger.exception("Falha ao regravar a linha da nota do run %s", each.get("runId"))
                return cleared
        except sqlite3.Error:
            logger.exception("Falha ao deixar para trás as notas de resultado da sessão %s", session_id)
            return []

    async def run_send(
        self, session_id: str, text: str, *, run_id: str,
        still_wanted: Callable[[], bool] | None = None,
        on_accepted: Callable[[str], None] | None = None,
        result: bool = False, again_id: str | None = None, followup: str | None = None,
        claim: Callable[[sqlite3.Connection], bool] | None = None,
    ) -> dict[str, Any]:
        """The prompt of a run of an automation to a bot's chat, as `person_send` sends the person's
        message: at once when the chat is idle, else in the queue (`bot_pending_sends`), one per turn,
        never into a turn in progress. The row, and the turn the agent opens with the message, keep
        `run_id`; the turn has no words of the person and its facts of the memory carry the name of
        the automation. Answers `{"sent": True, "message_id"}` or `{"queued": True, "message_id"}`
        (the id the agent is given for the message, which the result of its turn reports); a paused bot
        refuses (`bot_paused`), a conversation that is no bot's `bot_chat_not_found`, a chat that did not
        take the message `bot_chat_refused`, bots turned off `bots_disabled`. A chat held by the usage limit queues the prompt: the row
        waits until the person's next message gets the chat going again.

        `still_wanted` (the gate of the launch) is asked right before anything is recorded or sent, holding
        the chat's lock, and right before the row of the queue is written: a no sends nothing and writes
        nothing (`SendWithdrawnError`). `on_accepted(message_id)` is called the moment the chat has taken
        the prompt: the row of the queue is written (it outlives a restart, and the chat gets to it when it
        is free), or the agent was given the message.

        `result` says the message is not the prompt of the run but its result, told to the bot's Home Chat
        (`letBotReact`): it has an id of its own, the turn it opens belongs to the run only for the label of its
        memory facts, and the end of that turn is not the end of the run. It has no gate: the run is `dispatched`
        by then (or `dispatch_failed`, when it is sent again); only a send that has a `still_wanted` asks that the
        run be `dispatching`. It always goes by the queue: `claim(conn)` writes what says the result is on its way
        in the transaction of the row, so a backend that stops leaves both or neither; a no queues nothing
        (`SendWithdrawnError`). `again_id` is the prompt sent again ("Enviar de novo"): it goes with an id of its own,
        a new one, because the agent may take the id of the first send for a message it already has.
        `followup` (the message id, `turns.followup_message_id`) says the message is what a later turn of the
        run's round said: it always goes by the queue, so it is recorded before anything is sent, and is left
        out when it is already there or arrived (`followup_told`)."""
        self.require_enabled()
        session = self.sessions.get(session_id)
        bot = self._by_project.get(session.record.project_id)
        if bot is None:
            raise BotError("bot_chat_not_found", NOT_A_BOT_CHAT)
        if bot.paused:
            raise BotError("bot_paused", PAUSED_SEND.format(name=bot.name), {"bot": bot.id})
        if not text.strip():
            raise EmptyMessageError("A mensagem está vazia.")
        if again_id is not None or followup is not None:
            message_id = followup or again_id
        else:
            message_id = turns.result_message_id(run_id) if result else turns.run_message_id(run_id)
        accepted = None if on_accepted is None else (lambda: on_accepted(message_id))
        outcome = await self._submit(
            session, session_id, text, [], run_id=run_id, still_wanted=still_wanted, on_accepted=accepted,
            result=result, again_id=again_id, followup=followup, claim=claim,
        )
        if outcome.get("queued"):
            return {"queued": True, "message_id": message_id}
        if not outcome.get("send_started"):
            raise BotError("bot_chat_refused", RUN_NOT_TAKEN, {"session_id": session_id})
        return {"sent": True, "message_id": message_id}

    async def _submit(
        self, session: Any, session_id: str, text: str, images: list[dict[str, Any]],
        run_id: str | None = None, still_wanted: Callable[[], bool] | None = None,
        on_accepted: Callable[[], None] | None = None, result: bool = False, again_id: str | None = None,
        followup: str | None = None, claim: Callable[[sqlite3.Connection], bool] | None = None,
    ) -> dict[str, Any]:
        """What `person_send` and `run_send` share: the message goes at once or waits in the queue.
        `run_id`, `still_wanted`, `on_accepted`, `result`, `followup` and `claim` are for a run (see
        `run_send`)."""
        ref = f"{RESULT_REF}{run_id}" if result and run_id is not None else run_id
        if again_id is not None and run_id is not None:
            ref = f"{AGAIN_REF}{again_id}:{run_id}"
        if followup is not None and run_id is not None:
            ref = f"{FOLLOWUP_REF}{followup}:{run_id}"
        # The memory of the turn before is settled first: this one's notes start from it.
        await self._wait_settled(session_id)
        # From here until the row is in the queue the mail waits: the turn may end meanwhile.
        self._reserved[session_id] = self._reserved.get(session_id, 0) + 1
        landed = False  # the message went out, or a row of the queue holds it
        queued: tuple[int, dict[str, Any] | None] | None = None  # the row, and where it comes from
        try:
            # A chat the usage limit holds takes the person's message at once, past a prompt of a run that
            # waits in its queue: the message is the retry that lifts the limit, and the run waits for it.
            if followup is None and not result and (
                session_id not in self._owed or (run_id is None and session.usage_hold_seconds() is not None)
            ):
                # The session decides, holding its own lock, whether the message would join a turn.
                sent = await self.sessions.send(
                    session_id, text, images, hold_if_busy=True, still_wanted=still_wanted,
                    on_sent=on_accepted, **self._run_kwargs(ref),
                )
                if not sent.get("held"):
                    landed = True
                    return sent
            async with self._queue_lock:
                was_owed = session_id in self._owed
                self._owed.add(session_id)
                try:
                    queued = await asyncio.to_thread(
                        self._insert_pending, session_id, text, images, ref, still_wanted, claim
                    )
                except BaseException:
                    if not was_owed:
                        self._owed.discard(session_id)
                    raise
                if queued is None and not was_owed:
                    self._owed.discard(session_id)
                landed = queued is not None
        finally:
            count = self._reserved.get(session_id, 1) - 1
            if count > 0:
                self._reserved[session_id] = count
            else:
                self._reserved.pop(session_id, None)
                if not landed:
                    # The message did not go and nothing waits for it: the mail that was held
                    # back for it may go now.
                    self._release_mail(session_id)
        if queued is None:
            return {"queued": True, "state": session.state}  # a later turn already told
        row_id, origin = queued
        if on_accepted is not None:
            try:
                on_accepted()
            except Exception:
                logger.exception("Falha ao avisar que a fila da sessão %s guardou a mensagem", session_id)
        try:
            await self.sessions.show_pending_message(session_id, self._item_id(row_id), text, images, origin)
        except Exception:
            logger.exception("Falha ao mostrar a mensagem da fila da sessão %s", session_id)
        self._spawn(self._flush(session_id))
        return {"queued": True, "state": session.state}

    @staticmethod
    def _run_kwargs(ref: str | None) -> dict[str, Any]:
        """What the session is told of a message that is the prompt of a run (or its result, `RESULT_REF`): the
        id the agent is given for it, that it holds no words of the person, and the run its turn belongs to."""
        if ref is None:
            return {}
        run_id, dispatch_id, kind = run_ref_parts(ref)
        kwargs = {"dispatch_id": dispatch_id, "carried": False, "automation_run_id": run_id}
        if kind in ("result", "followup"):
            kwargs["run_message_kind"] = kind
        return kwargs

    def _release_mail(self, session_id: str) -> None:
        """Nothing is owed to the person in the conversation any more (its queue is empty, or a
        message that was about to join it did not): the mail that waited may go, unless the end of
        a turn is still being settled (`_settling_done` says so then)."""
        if (
            session_id not in self._owed and session_id not in self._settling
            and session_id not in self._writes
        ):
            self.sessions.announce_idle(session_id)

    @staticmethod
    def _item_id(row_id: int) -> str:
        return f"queued-{row_id}"

    def _insert_pending(
        self, session_id: str, text: str, images: list[dict[str, Any]], run_ref: str | None = None,
        still_wanted: Callable[[], bool] | None = None,
        claim: Callable[[sqlite3.Connection], bool] | None = None,
    ) -> tuple[int, dict[str, Any] | None] | None:
        """The row of the queue and where it comes from (`_queued_origin`), or None for a later turn of a round
        that was already told. `claim` writes in the same transaction (see `run_send`)."""
        if still_wanted is not None and not still_wanted():
            raise SendWithdrawnError(SEND_WITHDRAWN_TEXT)
        with closing(db.connect(self.db_path)) as conn, db.transaction(conn):
            if still_wanted is not None and run_ref is not None and not self._run_is_dispatching(
                conn, run_ref_parts(run_ref)[0]
            ):
                # The run stopped waiting on this launch (it failed, was cancelled, its automation went
                # away) between the last look and the write: no row is left behind for it.
                raise SendWithdrawnError(SEND_WITHDRAWN_TEXT)
            if claim is not None and not claim(conn):
                raise SendWithdrawnError(SEND_WITHDRAWN_TEXT)
            if run_ref is not None and run_ref.startswith(FOLLOWUP_REF):
                run_id, message_id, _ = run_ref_parts(run_ref)
                if followup_told(conn, run_id, message_id):  # in the same transaction as the row
                    return None
            at = int(self.clock())
            row_id = conn.execute(
                "INSERT INTO bot_pending_sends (session_id, text, images, created_at, automation_run_id)"
                " VALUES (?, ?, ?, ?, ?)",
                (session_id, text, json.dumps(images), at, run_ref),
            ).lastrowid
            return row_id, self._queued_origin(conn, run_ref, at)

    @staticmethod
    def _run_is_dispatching(conn: sqlite3.Connection, run_id: str) -> bool:
        row = conn.execute("SELECT status FROM automation_runs WHERE id = ?", (run_id,)).fetchone()
        return row is not None and row["status"] == "dispatching"

    def _oldest_pending(self, session_id: str) -> sqlite3.Row | None:
        with closing(db.connect(self.db_path)) as conn:
            return conn.execute(
                "SELECT * FROM bot_pending_sends WHERE session_id = ? ORDER BY id LIMIT 1",
                (session_id,),
            ).fetchone()

    def _delete_pending(self, row_id: int, session_id: str) -> bool:
        """Drop the row; whether the conversation still has others."""
        with closing(db.connect(self.db_path)) as conn, db.transaction(conn):
            conn.execute("DELETE FROM bot_pending_sends WHERE id = ?", (row_id,))
            return conn.execute(
                "SELECT 1 FROM bot_pending_sends WHERE session_id = ? LIMIT 1", (session_id,)
            ).fetchone() is not None

    async def _flush(self, session_id: str) -> None:
        """Send the oldest queued message of the conversation if it can take it now.

        The lock of the queue of a chat is never held while the lock of a bot is waited for, directly or not:
        "Nova conversa" holds that one while it waits for this queue (`hold_queue`). So the end of the last turn,
        which may tell the Home Chat, is waited for before it, and a row given up becomes a note after it."""
        lock = self._flush_locks.setdefault(session_id, asyncio.Lock())
        for _ in range(3):
            await self._wait_settled(session_id)
            async with lock:
                step = await self._flush_one(session_id)
            if isinstance(step, sqlite3.Row):
                step = await self._keep_in_note(step, session_id)
            if step != "again":
                return
        self._poll(session_id)

    async def _flush_one(self, session_id: str) -> str | sqlite3.Row:
        """One step of `_flush`, with the lock of the queue held: `done`, `again`, or the row given up whose
        words are to be kept in a note."""
        if session_id in self._no_flush:
            return "done"
        if any(
            task is not None and not task.done()
            for task in (self._writes.get(session_id), self._settling.get(session_id))
        ):
            return "again"  # a turn ended meanwhile: waited for with no lock held
        async with self._queue_lock:
            row = await asyncio.to_thread(self._oldest_pending, session_id)
            if row is None:
                held = session_id in self._owed
                self._owed.discard(session_id)
        if row is None:
            # Nothing is owed any more: the mail that waited may go now.
            if held:
                self.sessions.announce_idle(session_id)
            return "done"
        record = self.sessions.loaded_record(session_id)
        bot = self._by_project.get(record.project_id) if record is not None else None
        if bot is not None and bot.paused:
            return "done"  # `set_paused(False)` sends it
        item_id = self._item_id(row["id"])
        run_id, message_id, kind = (
            run_ref_parts(row["automation_run_id"]) if row["automation_run_id"] else (None, "", "")
        )
        kept = bool(run_id) and kind in ("result", "followup")  # its words must not be lost
        if kept and row["id"] in self._noting:
            return "done"
        if kept and row["id"] in self._given_up:
            given_in, uncertain = self._given_up[row["id"]]
            if not uncertain and given_in != session_id:
                # "Nova conversa" took it to another chat: it is tried there, from the start.
                del self._given_up[row["id"]]
                await asyncio.to_thread(self._clear_failures, row["id"])
                return "again"
            # Its note is still to be written: it never goes again.
            return "done" if session_id in self._polls else row
        if kept and row["failures"] and session_id in self._polls:
            return "done"  # it failed: the next try waits, whatever tells the chat is idle meanwhile
        if kept and await asyncio.to_thread(self._was_told, run_id, message_id, kind):
            # A backend that stopped after handing it to the agent (or after keeping its words in the note) and
            # before taking the row off: never twice.
            await self._drop_row(row["id"], session_id)
            self.sessions.remove_pending_message(session_id, item_id)
            self._release_mail(session_id)
            return "again"
        if kind == "prompt" and run_id and await asyncio.to_thread(self._run_is_over, run_id):
            # The prompt of a run that was cancelled, finished or deleted (its wait, its automation) while it waited:
            # it never goes (a result and a prompt sent again are the person's to have, whatever the run became).
            await self._drop_row(row["id"], session_id)
            self.sessions.remove_pending_message(session_id, item_id)
            self._release_mail(session_id)
            return "again"
        try:
            try:
                images = json.loads(row["images"])
            except ValueError as error:
                raise InvalidImageError("As imagens da mensagem da fila estão corrompidas.") from error
            if kept and self._paused_chat(session_id):
                # Asked again with nothing awaited before the send: the bot may have been paused since the look
                # above, or its conversation not be loaded yet by the start of the backend. `set_paused` sends it.
                return "done"
            sent = await self.sessions.send(
                session_id, row["text"], images, item_id=item_id, hold_if_busy=True,
                **self._run_kwargs(row["automation_run_id"]),
            )
        except SessionClosedError:
            return "done"  # the Maestro is closing: it stays for the next start
        except SessionNotFoundError:
            if kept:  # the chat is gone for good: the words go to the note of the run
                return await self._give_up(row, session_id)
            async with self._queue_lock:
                self._owed.discard(session_id)
            return "done"
        except (EmptyMessageError, InvalidImageError):
            # A message the chat will never take: drop it (and its pending item), go on with the next.
            logger.exception("A mensagem da fila da sessão %s foi recusada", session_id)
            return await self._give_up(row, session_id)
        except Exception:
            # Anything else may pass (another process holds the conversation, a failed read): the
            # message stays in the queue and goes again after a wait, but not for ever: after
            # `PENDING_SEND_ATTEMPTS` failures in a row the row is given up like a refused one.
            logger.exception("Falha ao mandar a mensagem da fila da sessão %s", session_id)
            if kept and await asyncio.to_thread(self._was_given, run_id, message_id):
                # It broke after the record: the agent may have it, so it never goes again.
                return await self._give_up(row, session_id, uncertain=True)
            return await self._failed_send(row, session_id, kept=kept)
        if kept and sent.get("send_started") is False:
            # The chat did not take it (its process did not start), and nothing was recorded: the record goes
            # right before the agent is given the message.
            return await self._failed_send(row, session_id, kept=True)
        if sent.get("held"):
            self._arm_limit_flush(session_id)
            if row["failures"]:
                # The send did not fail this time: the failures counted are not "in a row" any more.
                await asyncio.to_thread(self._clear_failures, row["id"])
            state = await self.sessions.mail_state(session_id, for_person=True)
            if state == "soon":
                self._poll(session_id)
                return "done"
            return "again" if state in ("idle", "parked") else "done"
        self._poll_delay.pop(session_id, None)
        await self._drop_row(row["id"], session_id)
        return "done"

    async def _failed_send(self, row: sqlite3.Row, session_id: str, *, kept: bool) -> str | sqlite3.Row:
        """A send of the row failed: it waits and goes again, and after `PENDING_SEND_ATTEMPTS` in a row it is
        given up. `kept`: it holds what a run or its round said, which stays pending on the screen and becomes a
        note; anything else is given up with a notice in the chat."""
        if kept:
            await self._show_pending_again(row, session_id)
        if await self._count_failure(row["id"]) < PENDING_SEND_ATTEMPTS:
            self._poll(session_id)
            return "done"
        done = await self._give_up(row, session_id)
        if not kept and done == "again":
            warning = texts.PENDING_SEND_GIVEN_UP.format(
                excerpt=texts.inline_untrusted(row["text"], 60), attempts=PENDING_SEND_ATTEMPTS
            )
            if not self.sessions.add_warning(session_id, warning):
                # The conversation is not in memory: nobody sees a notice, and none is saved.
                logger.warning("Sessão %s: %s", session_id, warning)
        return done

    async def _show_pending_again(self, row: sqlite3.Row, session_id: str) -> None:
        item_id = self._item_id(row["id"])
        try:
            queued = await asyncio.to_thread(self._queued_rows, session_id)
            found = next((each for each in queued if each["id"] == row["id"]), None)
            if found is not None:
                self.sessions.requeue_message(session_id, item_id, found["text"], found["images"], found["origin"])
        except Exception:
            logger.exception("Falha ao mostrar a mensagem da fila da sessão %s", session_id)

    async def _give_up(self, row: sqlite3.Row, session_id: str, *, uncertain: bool = False) -> str | sqlite3.Row:
        """Take off a row that will never go. What a run or its round said is kept in a note first: the row is
        answered back, for `_keep_in_note` (`uncertain`: the agent may have it). A run whose prompt it held is
        told it will not go."""
        ref = row["automation_run_id"]
        if ref and run_ref_parts(ref)[2] in ("result", "followup") and self.on_run_message_untold is not None:
            self._given_up[row["id"]] = (session_id, uncertain)
            return row
        await self._drop_row(row["id"], session_id)
        self.sessions.remove_pending_message(session_id, self._item_id(row["id"]))
        self._lose_run_message(row)
        # The next message of the queue starts its own waits from the beginning.
        self._poll_delay.pop(session_id, None)
        # Its last row may have been the one that held the mail back.
        self._release_mail(session_id)
        return "again"

    async def _keep_in_note(self, row: sqlite3.Row, session_id: str) -> str:
        """The note of a row given up, with no lock of the queue held: writing it waits for the lock of the bot.
        The row goes in the transaction of the note, so there is never one without the other, and only while it
        is still in the chat it was given up in: "Nova conversa" may have taken it to the new one meanwhile,
        where it goes on in the queue. One the agent may have is noted wherever it is. A note that cannot be
        written leaves the row, and it is tried again."""
        row_id = row["id"]
        if row_id in self._noting or self.on_run_message_untold is None:
            return "done"
        run_id, message_id, kind = run_ref_parts(row["automation_run_id"])
        uncertain = self._given_up.get(row_id, (session_id, False))[1]
        taken_from: list[str] = []

        def take(conn: sqlite3.Connection) -> bool:
            found = conn.execute("SELECT session_id FROM bot_pending_sends WHERE id = ?", (row_id,)).fetchone()
            if found is None or (not uncertain and found["session_id"] != session_id):
                return False
            conn.execute("DELETE FROM bot_pending_sends WHERE id = ?", (row_id,))
            taken_from.append(found["session_id"])
            return True

        self._noting.add(row_id)
        try:
            await self.on_run_message_untold(run_id, message_id, kind, row["text"], take)
            left_in = await asyncio.to_thread(self._take_or_find, row_id, take)
        except Exception:
            logger.exception("Falha ao guardar o que o run %s disse e não pôde ser enviado", run_id)
            self._poll(session_id)
            return "done"
        finally:
            self._noting.discard(row_id)
        self._given_up.pop(row_id, None)
        if left_in is not None:
            await asyncio.to_thread(self._clear_failures, row_id)
            self._spawn(self._flush(left_in))
            return "again"
        went_from = taken_from[-1] if taken_from else session_id
        self.sessions.remove_pending_message(went_from, self._item_id(row_id))
        self._poll_delay.pop(session_id, None)
        async with self._queue_lock:
            if await asyncio.to_thread(self._oldest_pending, went_from) is None:
                self._owed.discard(went_from)
        self._release_mail(went_from)
        return "again"

    def _take_or_find(self, row_id: int, take: Callable[[sqlite3.Connection], bool]) -> str | None:
        """Where the row still is after its note: None once it is gone. With nobody to tell (the automation or
        the bot is gone) no note took it, and it goes here."""
        with closing(db.connect(self.db_path)) as conn, db.transaction(conn):
            take(conn)
            found = conn.execute("SELECT session_id FROM bot_pending_sends WHERE id = ?", (row_id,)).fetchone()
            return None if found is None else found["session_id"]

    def _run_is_over(self, run_id: str) -> bool:
        """The run is gone (its automation was deleted) or is no longer waiting to start or running."""
        with closing(db.connect(self.db_path)) as conn:
            row = conn.execute("SELECT status FROM automation_runs WHERE id = ?", (run_id,)).fetchone()
        return row is None or row["status"] not in ("dispatching", "dispatched")

    def _was_given(self, run_id: str, message_id: str) -> bool:
        with closing(db.connect(self.db_path)) as conn:
            return chat_rows.was_recorded(conn, run_id, message_id)

    def _was_told(self, run_id: str, message_id: str, kind: str) -> bool:
        """The words of a result or of a later turn are with the agent, or in the note of the run."""
        with closing(db.connect(self.db_path)) as conn:
            if chat_rows.was_recorded(conn, run_id, message_id):
                return True
            note = automation_notes.get(conn, run_id)
        if note is None:
            return False
        if kind == "followup":
            return message_id in (note.get("followups") or [])
        return not automation_notes.only_followups(note)

    def _lose_run_message(self, row: sqlite3.Row) -> None:
        """A row of the queue was given up: when it held the prompt of a run, the run is told it will not go."""
        ref = row["automation_run_id"]
        if ref:
            run_id, _, kind = run_ref_parts(ref)
            if kind not in ("result", "followup"):  # not the run's prompt: its run has nothing to hear
                self.run_message_lost(run_id)

    async def _count_failure(self, row_id: int) -> int:
        """A send of the row failed: how many have failed in a row now. When the count cannot be
        written it counts for nothing: the message is tried again, never given up on a guess."""
        try:
            return await asyncio.to_thread(self._bump_failures, row_id)
        except sqlite3.Error:
            logger.exception("Falha ao contar o erro da mensagem da fila %s", row_id)
            return 0

    def _bump_failures(self, row_id: int) -> int:
        with closing(db.connect(self.db_path)) as conn, db.transaction(conn):
            conn.execute("UPDATE bot_pending_sends SET failures = failures + 1 WHERE id = ?", (row_id,))
            found = conn.execute(
                "SELECT failures FROM bot_pending_sends WHERE id = ?", (row_id,)
            ).fetchone()
            return found["failures"] if found is not None else 0

    def _clear_failures(self, row_id: int) -> None:
        with closing(db.connect(self.db_path)) as conn, db.transaction(conn):
            conn.execute("UPDATE bot_pending_sends SET failures = 0 WHERE id = ?", (row_id,))

    async def _drop_row(self, row_id: int, session_id: str) -> None:
        # The row goes after the send, so a Maestro that falls between the two sends the person's message
        # again at the next start: "at least once" is the choice for it (losing a message is worse). What a run
        # or its round said (`result`, `followup`) is in the ledger before it goes, and is never sent twice.
        async with self._queue_lock:
            more = await asyncio.to_thread(self._delete_pending, row_id, session_id)
            if not more:
                self._owed.discard(session_id)

    def _poll(self, session_id: str) -> None:
        """Look again at a chat whose hold ends with no change of state (a send in flight, a turn
        the CLI is about to open), after a wait that doubles up to the ceiling."""
        if session_id in self._polls:
            return
        delay = self._poll_delay.get(session_id, POLL_SECONDS)
        self._poll_delay[session_id] = min(delay * 2, POLL_CEILING_SECONDS)
        self._polls[session_id] = asyncio.get_running_loop().call_later(
            delay, self._poll_fired, session_id
        )

    def _arm_limit_flush(self, session_id: str) -> None:
        """The usage limit holds the prompt of a run in the queue: nothing says when it lifts but the time
        the limit gave, so the queue is looked at again then (a limit that does not end a chat's wait on
        its own would leave a night's run waiting for a message of the person)."""
        remaining = self.sessions.usage_hold_seconds(session_id)
        if remaining is None or not self._loop_running():
            return
        handle = self._limit_timers.pop(session_id, None)
        if handle is not None:
            handle.cancel()
        self._limit_timers[session_id] = asyncio.get_running_loop().call_later(
            remaining + LIMIT_FLUSH_SLACK_SECONDS, self._limit_fired, session_id
        )

    def _limit_fired(self, session_id: str) -> None:
        self._limit_timers.pop(session_id, None)
        if session_id in self._owed and not self._closed:
            self._spawn(self._flush(session_id))

    def _poll_fired(self, session_id: str) -> None:
        self._polls.pop(session_id, None)
        if session_id in self._owed:
            self._spawn(self._flush(session_id))

    async def hold_queue(self, session_id: str) -> None:
        """The queue of the conversation does not go out until `release_queue` (it is being
        closed). A send of it already under way is waited for."""
        self._no_flush.add(session_id)
        async with self._flush_locks.setdefault(session_id, asyncio.Lock()):
            pass

    def release_queue(self, session_id: str) -> None:
        self._no_flush.discard(session_id)
        if session_id in self._owed:
            self._spawn(self._flush(session_id))

    async def requeue(self, session_id: str, old: str | None = None) -> None:
        """The rows of the queue changed in the database (a new Home Chat took the old one's):
        what is owed is read again (merged with what is known, never replacing it), the new chat
        shows the messages as pending, the old one (`old`) stops showing them, and what is owed
        goes out."""
        async with self._queue_lock:
            # Read and swapped under the lock: a message queued meanwhile is neither lost nor
            # counted twice.
            rows = await asyncio.to_thread(self._queued_rows, session_id)
            old_rows = await asyncio.to_thread(self._queued_rows, old) if old is not None else []
            if rows:
                self._owed.add(session_id)
            if old is not None and not old_rows:
                self._owed.discard(old)
        for row in rows:
            if old is not None:
                self.sessions.remove_pending_message(old, row["item_id"])
            try:
                await self.sessions.show_pending_message(
                    session_id, row["item_id"], row["text"], row["images"], row["origin"]
                )
            except Exception:
                logger.exception("Falha ao mostrar a mensagem da fila da sessão %s", session_id)
        if rows:
            # One that went while it was being shown (its note took it) does not stay pending: a message
            # that was sent is no longer pending, and this leaves it.
            left = {row["id"] for row in await asyncio.to_thread(self._queued_rows, session_id)}
            for row in rows:
                if row["id"] not in left:
                    self.sessions.remove_pending_message(session_id, row["item_id"])
            self._spawn(self._flush(session_id))

    # --- Create ---------------------------------------------------------------------------------

    async def create(
        self,
        *,
        name: str | None,
        identity: str | None,
        mascot: str | None,
        color: str | None,
        model: str | None,
        effort: str | None,
        linked_project_id: int | None = None,
    ) -> Bot:
        """A new bot: its folder, its hidden project, its Home Chat, and the kickoff sent to that
        chat without waiting for the turn."""
        self.require_enabled()
        _text(name, NAME_NOT_TEXT)
        identity = _text(identity, IDENTITY_NOT_TEXT)
        identity = identity.strip() if identity else None
        if identity and len(identity) > IDENTITY_MAX_LENGTH:
            raise BotError("invalid_argument", IDENTITY_TOO_LONG)
        _check_model(model)
        _check_effort(effort)
        if mascot is not None:
            store.validate_mascot(mascot)
        if color is not None:
            store.validate_color(color)
        bot = await asyncio.to_thread(
            self._create, name, identity or None, mascot, color, model, effort, linked_project_id
        )
        self._remember(bot)
        self.changed()
        await self._announce(bot)
        self._start_kickoff(bot)
        return bot

    def _create(
        self,
        name: str | None,
        identity: str | None,
        mascot: str | None,
        color: str | None,
        model: str | None,
        effort: str | None,
        linked_project_id: int | None,
    ) -> Bot:
        with closing(db.connect(self.db_path)) as conn:
            if name is None or not name.strip():
                name = store.free_name(conn)
            name = store.validate_name(name)
            # A quick refusal before the folder is made; the one that counts is the insert's, inside
            # the transaction, where a concurrent create has either committed or waits.
            if self._name_taken(conn, name):
                raise BotError("invalid_argument", store.NAME_TAKEN)
            # The same for the project: the check that counts is the insert's.
            store.validate_linked_project(conn, linked_project_id)
            mascot = mascot or random.choice(store.PICKABLE_MASCOTS)
            color = color or store.DEFAULT_COLOR
            folder = bot_home.folder_name(name)
            root = bot_home.bots_root(self.data_dir)
            home = bot_home.create_home(root, folder, name=name, soul=identity)
            try:
                with db.transaction(conn):
                    project_id = conn.execute(
                        "INSERT INTO projects (name, path, color, position, created_at, kind)"
                        " VALUES (?, ?, ?, ?, ?, ?)",
                        (name, str(home.resolve()), color, BOT_PROJECT_POSITION,
                         int(self.clock()), projects.BOT_KIND),
                    ).lastrowid
                    bot = store.insert_bot(
                        conn, name=name, folder=folder, project_id=project_id, mascot=mascot,
                        color=color, model=model, effort=effort, permission_mode=None,
                        linked_project_id=linked_project_id, clock=self.clock,
                    )
                    self._write_home(bot, home)
                    # Born with the bot's model, effort and mode (`launch_policy`).
                    record = chats.create_chat_session(self, conn, bot)
                    return store.update_bot(
                        conn, bot.id, clock=self.clock, chat_session_id=record.session_id
                    )
            except BotError:
                # A refusal (the name was taken meanwhile): the rows rolled back, and the folder
                # this call just made, with only its seeds, goes too. Any other failure leaves it.
                shutil.rmtree(home, ignore_errors=True)
                raise

    @staticmethod
    def _name_taken(conn: sqlite3.Connection, name: str) -> bool:
        return conn.execute(
            "SELECT 1 FROM bots WHERE name_key = ?", (store.name_key(name),)
        ).fetchone() is not None

    def _start_kickoff(self, bot: Bot, *, retry: bool = False) -> None:
        chat = bot.chat_session_id
        if chat is None:
            return
        task = asyncio.create_task(self._kickoff(bot.id, chat, retry=retry))
        self._kickoffs[bot.id] = task
        task.add_done_callback(lambda done, bot_id=bot.id: self._kickoff_done(bot_id, done))

    def _kickoff_done(self, bot_id: str, task: asyncio.Task[None]) -> None:
        if self._kickoffs.get(bot_id) is task:
            del self._kickoffs[bot_id]

    async def _kickoff(self, bot_id: str, session_id: str, *, retry: bool = False) -> None:
        """The first message of a Home Chat. Sent again (`retry`), it follows the rule of the
        person's messages: it never joins a turn under way (the person already spoke then)."""
        self._kicking_off.add(session_id)
        try:
            await self._wait_settled(session_id)
            await self.sessions.send(session_id, texts.KICKOFF, hold_if_busy=retry)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Falha ao mandar o primeiro pedido ao bot %s", bot_id)
        finally:
            self._kicking_off.discard(session_id)

    # --- Rename, pause, settings ------------------------------------------------------------------

    async def rename(self, bot_id: str, name: str) -> Bot:
        return await self.update(bot_id, {"name": name})

    async def set_paused(self, bot_id: str, paused: bool) -> Bot:
        """Pause or resume a bot. Pausing drops the requests its chats did not read yet, with
        their senders told (RB D.2.3), and its chats hold the rest of the orchestration's mail
        (`mail_hold`). Resuming hands the held mail over and sends what the person queued."""
        self.require_enabled()
        dropped: list[dict[str, Any]] = []
        noted: list[int] = []

        def changes(conn: sqlite3.Connection, bot: Bot) -> dict[str, Any]:
            if paused:
                # In the transaction that pauses, so no request slips in between, and the chats
                # that hold the mail from now on are noted.
                dropped.extend(
                    requests.drop_unread(conn, bot.id, requests.REASON_PAUSED, int(self.clock()))
                )
                self._paused_sessions[bot.project_id] = set(self._session_ids(conn, bot.project_id))
                noted.append(bot.project_id)
            return {"paused": bool(paused)}

        try:
            bot = await self._write(bot_id, changes)
        except BaseException:
            # The pause did not happen: the chats noted for it hold nothing.
            for project_id in noted:
                known = self._by_project.get(project_id)
                if known is None or not known.paused:
                    self._paused_sessions.pop(project_id, None)
            raise
        if not paused:
            self._paused_sessions.pop(bot.project_id, None)
        if paused:
            try:
                await self.notify_dropped_requests(dropped)
            except Exception:
                logger.exception("Falha ao avisar quem mandou os pedidos descartados")
            return bot
        # What the person queued meanwhile goes now, and so does the mail the chats held.
        for session_id in list(self._owed):
            self._spawn(self._flush(session_id))
        for session_id in await asyncio.to_thread(self._conversations, bot.project_id):
            self.orchestration.delivery.wake(session_id)
        return bot

    async def update_settings(self, bot_id: str, changes: dict[str, Any]) -> Bot:
        """Change what the person configures: mascot, color, model, effort, permission mode
        (null or any but `plan`), notifications, the stale period of items and the sidebar
        position. All of them or none."""
        for key in changes:
            if key not in SETTINGS:
                raise BotError("invalid_argument", SETTING_UNKNOWN.format(name=key))
        return await self.update(bot_id, changes)

    async def update(self, bot_id: str, changes: dict[str, Any]) -> Bot:
        """`update_settings`, the name and the routines (`look_around`, `tidy_up`: partial objects), in one
        transaction. All of them or none."""
        self.require_enabled()
        for key in changes:
            if key != "name" and key not in SETTINGS and key not in ROUTINES:
                raise BotError("invalid_argument", SETTING_UNKNOWN.format(name=key))
        if "name" in changes:
            _text(changes["name"], NAME_NOT_TEXT)
            if changes["name"] is None:
                raise BotError("invalid_argument", store.NAME_EMPTY)
        routines = self._check_routines(changes)
        fields = {key: value for key, value in changes.items() if key not in ROUTINES}
        _check_settings(fields)

        def apply(conn: sqlite3.Connection, bot: Bot) -> dict[str, Any]:
            self._patch_routines(conn, bot.id, routines)
            return fields

        return await self._write(bot_id, apply)

    @staticmethod
    def _check_routines(changes: dict[str, Any]) -> dict[str, dict[str, Any]]:
        """The routine changes in `changes`, each checked: an object that holds only fields of the routine."""
        checks = {
            "look_around": lambda patch: look_config.check_look_patch(patch, screen=True),
            "tidy_up": look_config.check_tidy_patch,
        }
        checked: dict[str, dict[str, Any]] = {}
        for name in ROUTINES:
            if name not in changes:
                continue
            if not isinstance(changes[name], dict):
                raise BotError("invalid_argument", ROUTINE_NOT_OBJECT.format(name=name))
            checked[name] = checks[name](changes[name])
        return checked

    def _patch_routines(
        self, conn: sqlite3.Connection, bot_id: str, routines: dict[str, dict[str, Any]]
    ) -> dict[str, dict[str, Any]]:
        """Save the routine changes in the transaction of the caller; the configuration each one ended with."""
        now = int(self.clock() * 1000)
        saved: dict[str, dict[str, Any]] = {}
        if "look_around" in routines:
            saved["look_around"] = routines_store.patch_look(conn, bot_id, routines["look_around"], now)
        if "tidy_up" in routines:
            saved["tidy_up"] = routines_store.patch_tidy(conn, bot_id, routines["tidy_up"], now)
        return saved

    async def set_look_around(self, bot_id: str, patch: dict[str, Any]) -> tuple[Bot, dict, dict]:
        """Change the Look around of a bot (`bot look-around set`): the bot, and the configuration it had and
        the one it has now, read in the same transaction so that the line that says what changed is true."""
        self.require_enabled()
        checked = look_config.check_look_patch(patch)
        seen: dict[str, dict[str, Any]] = {}

        def apply(conn: sqlite3.Connection, bot: Bot) -> dict[str, Any]:
            seen["before"] = routines_store.look_config(bot)
            seen["after"] = self._patch_routines(conn, bot.id, {"look_around": checked})["look_around"]
            return {}

        bot = await self._write(bot_id, apply)
        return bot, seen["before"], seen["after"]

    def note_in_chat(self, session_id: str, text: str) -> None:
        """A plain line in a conversation, for the person to read: kept with the conversation (it comes back when
        it is read again) and shown in the live one. It is a card of the presentation `bot-status`, which the chat
        draws as the plain text it is. A sessions object that cannot keep it (a double of a test) only shows it.
        Never raises."""
        keep = getattr(self.sessions, "add_automation_card", None)
        try:
            if keep is not None:
                keep(session_id, f"bot-status:{uuid.uuid4().hex}", {"presentation": "bot-status"}, text)
                return
            add = getattr(self.sessions, "add_info", None)
            if add is not None:
                add(session_id, text)
        except Exception:
            logger.exception("Falha ao mostrar a linha na sessão %s", session_id)

    async def _write(
        self, bot_id: str, changes: Callable[[sqlite3.Connection, Bot], dict[str, Any]]
    ) -> Bot:
        lock = self._locks.setdefault(bot_id, asyncio.Lock())
        async with lock:
            before, after = await asyncio.to_thread(self._write_blocking, bot_id, changes)
            self._remember(after)
            await self._apply_options(before, after)
        self.changed()
        if (before.name, before.mascot, before.color, before.notifications) != (
            after.name, after.mascot, after.color, after.notifications
        ):
            await self._announce(after)
        return after

    async def _apply_options(self, before: Bot, after: Bot) -> None:
        """What the bot changed in its model, effort or mode goes to its conversations: the ones
        without a process take it now, the others at their next process. Only the fields that
        changed are written, so what the person chose by hand in another one stays."""
        changed = {
            field
            for field in ("model", "effort", "permission_mode")
            if getattr(before, field) != getattr(after, field)
        }
        apply = getattr(self.sessions, "apply_project_options", None)
        if not changed or apply is None:
            return

        def resolve() -> dict[str, Any]:
            with closing(db.connect(self.db_path)) as conn:
                values = self._launch_values(conn, after)
            return {field: values[field] for field in changed}

        await apply(after.project_id, await asyncio.to_thread(resolve), after.id)

    def _write_blocking(
        self, bot_id: str, changes: Callable[[sqlite3.Connection, Bot], dict[str, Any]]
    ) -> tuple[Bot, Bot]:
        with closing(db.connect(self.db_path)) as conn, db.transaction(conn):
            before = self._require(conn, bot_id)
            fields = changes(conn, before)
            # With no field to write the routines may still have changed: read the row again.
            after = store.update_bot(conn, bot_id, clock=self.clock, **fields) if fields else self._require(conn, bot_id)
            if (before.name, before.color) != (after.name, after.color):
                conn.execute(
                    "UPDATE projects SET name = ?, color = ? WHERE id = ?",
                    (after.name, after.color, after.project_id),
                )
            if (before.name, before.mascot, before.color) != (after.name, after.mascot, after.color):
                self._write_home(after, self.home_of(after))
            return before, after

    # --- Delete ---------------------------------------------------------------------------------

    async def delete(self, bot_id: str) -> None:
        """Forget the bot: close its conversations' processes, retire the Runs they coordinate,
        and remove the bot, its hidden project and its conversations from the Maestro. The folder
        stays, and so do the conversations in the CLI's own history (nothing there is touched)."""
        if bot_id in self._deleting:
            # Another delete of the same bot is running: for this one the bot is already gone.
            raise BotError("bot_not_found", store.BOT_NOT_FOUND)
        self._deleting.add(bot_id)
        try:
            await self._delete(bot_id)
        finally:
            self._deleting.discard(bot_id)

    def is_deleting(self, bot_id: str) -> bool:
        """Whether the bot's delete is running: it takes nothing new (an automation, say)."""
        return bot_id in self._deleting

    async def _delete(self, bot_id: str) -> None:
        bot = await asyncio.to_thread(self.get, bot_id)
        if self.before_delete is not None:
            try:
                await self.before_delete(bot_id)
            except Exception:
                logger.exception("Falha ao apagar as automações do bot %s", bot.name)
        task = self._kickoffs.pop(bot_id, None)
        if task is not None:
            task.cancel()
        # From here on no message may open a process in the bot's folder; whatever slips through
        # before the rows are gone is closed by the second `close_project` below.
        self.sessions.begin_project_removal(bot.project_id)
        try:
            # The Runs first: once the sessions vanish, SET NULL would lose who coordinated them.
            retired = await self.orchestration.run(
                lambda unit: retire_coordinated_by(
                    unit.conn, self._session_ids(unit.conn, bot.project_id), unit.clock()
                )
            )
            await self.sessions.close_project(bot.project_id)
            session_ids, unread = await asyncio.to_thread(self._forget, bot)
            # A conversation that was loaded between the close and the delete has no row now; its
            # process (if one opened) is closed here, and `get` no longer finds it.
            await self.sessions.close_project(bot.project_id)
        finally:
            self.sessions.end_project_removal(bot.project_id)
        self._by_project.pop(bot.project_id, None)
        self._project_of.pop(bot.id, None)
        workers = self._workers_of(bot.id)
        for session_id in workers:
            self._acting.pop(session_id, None)
        self._closed_chats.difference_update(session_ids)
        await self._announce_sessions(workers)
        self._paused_sessions.pop(bot.project_id, None)
        self._locks.pop(bot_id, None)
        try:
            # What the bot was asked and never settled: its senders are told it is gone.
            await self.notify_dropped_requests(unread)
        except Exception:
            logger.exception("Falha ao avisar quem mandou os pedidos ao bot %s", bot.name)
        # What hung from the conversations went with them.
        reconcile = getattr(self.sessions, "reconcile_label_ids", None)
        if reconcile is not None:
            reconcile()
        on_deleted = getattr(self.orchestration, "on_sessions_changed", None)
        if on_deleted is not None:
            on_deleted(set(session_ids))
        if retired:
            logger.info("Runs de orquestração aposentados com o bot %s: %s", bot.name, ", ".join(retired))
        self.changed()

    @staticmethod
    def _session_ids(conn: sqlite3.Connection, project_id: int) -> list[str]:
        return [
            row["session_id"]
            for row in conn.execute("SELECT session_id FROM sessions WHERE project_id = ?", (project_id,))
        ]

    def _forget(self, bot: Bot) -> tuple[list[str], list[dict[str, Any]]]:
        """The rows of the bot go. Returns the conversations that went with it and the requests it
        had not settled (`dropped`, to tell their senders): what it asked others and nobody
        settled becomes `dropped` too, with nobody told."""
        with closing(db.connect(self.db_path)) as conn, db.transaction(conn):
            session_ids = self._session_ids(conn, bot.project_id)
            unread = requests.drop_for_deletion(conn, bot.id, int(self.clock()))
            work.forget_bot(conn, bot.id, int(self.clock() * 1000))
            conn.execute("DELETE FROM bot_memory_history WHERE bot_id = ?", (bot.id,))
            conn.execute("DELETE FROM bot_requests WHERE to_bot_id = ?", (bot.id,))
            store.delete_bot_row(conn, bot.id)
            # The conversations of the project go with it (CASCADE); the folder is not touched.
            conn.execute("DELETE FROM projects WHERE id = ? AND kind = ?", (bot.project_id, projects.BOT_KIND))
            return session_ids, unread

    # --- Helpers --------------------------------------------------------------------------------

    def _load(self) -> None:
        try:
            self._by_project = {bot.project_id: bot for bot in self.bots()}
            self._project_of = {bot.id: bot.project_id for bot in self._by_project.values()}
        except sqlite3.Error:
            logger.exception("Falha ao ler os bots")

    def _remember(self, bot: Bot) -> None:
        self._by_project[bot.project_id] = bot
        self._project_of[bot.id] = bot.project_id

    def announce(self, type_: str, data: dict) -> None:
        """Tell whoever listens to the Maestro's events (`bots.items_changed`...). Never raises."""
        if self.on_event is None:
            return
        try:
            self.on_event(type_, data)
        except Exception:
            logger.exception("Falha ao anunciar o evento %s", type_)

    async def flush_item_mail(self) -> None:
        """Sends the mail the items owe the chats (`items_mail`, off the loop, the files read outside
        the write lock) and tells the orchestration of each message written. Never raises: what could
        not go stays owed, and the next write or the next start sends it."""
        async with self._mail_lock:
            try:
                sent = await asyncio.to_thread(self._send_item_mail)
            except Exception:
                logger.exception("Falha ao entregar o correio dos itens")
                return
        # Committed: wake the readers of the mailbox and hand the cards over, as for any mail written.
        for message, card in sent:
            self.orchestration.notify_message(message, card)

    def _send_item_mail(self) -> list[items_mail.Sent]:
        """A page of owed mail at a time: read and composed (the images are read and encoded here)
        with no write lock taken, then written in a short transaction that checks the events are
        still owed. `_mail_lock` keeps two sends from running together. Blocking."""
        root = items_mail.files_root(self.data_dir)
        sent: list[items_mail.Sent] = []
        after = 0
        while True:
            with closing(db.connect(self.db_path)) as conn:
                prepared, last = items_mail.prepare_page(conn, after=after, root=root)
            if last is None:
                return sent
            if prepared:
                try:
                    with closing(db.connect(self.db_path)) as conn, db.transaction(conn):
                        sent += items_mail.write_prepared(conn, prepared, now=int(self.clock()), clock=self.clock)
                except Exception:
                    # What went before is committed and is told; the rest stays owed.
                    logger.exception("Falha ao gravar o correio dos itens")
                    return sent
            after = last

    async def items_written(self, results: list[Any], *, actor_session: str | None) -> None:
        """What follows a write on the items (the caller already committed it), in this order: the
        mail they owe goes out; the chats show a note of what changed; the person is told, once,
        that a bot asked; the screens are told which bots' items changed; and what closed goes to the
        journal of its bot. `results` are the `WriteResult`s of the write; `actor_session` is the chat
        that made it (None: the person). Never raises: the write stands whatever happens to the news."""
        await self.flush_item_mail()
        try:
            news = await asyncio.to_thread(self._item_news, results, actor_session)
        except Exception:
            logger.exception("Falha ao preparar as notas dos itens")
            news = _ItemNews()
        add_note = getattr(self.sessions, "add_item_note", None)
        for session_id, note in news.notes if add_note is not None else []:
            try:
                add_note(session_id, items_notes.line(note), note)
            except Exception:
                logger.exception("Falha ao mostrar a nota de item na sessão %s", session_id)
        for asked in news.asked:
            self.announce("bots.item_asked", asked)
        for bot_id in dict.fromkeys(result.item["owner_bot_id"] for result in results):
            self.announce("bots.items_changed", {"botId": bot_id})
        if news.closed:
            await asyncio.to_thread(self._journal_closes, news.closed)

    def _item_news(self, results: list[Any], actor_session: str | None) -> "_ItemNews":
        """What a committed write leaves to tell, read in one connection (blocking)."""
        news = _ItemNews()
        with closing(db.connect(self.db_path)) as conn:
            news.notes = items_notes.build(conn, results, actor_session=actor_session)
            for result in results:
                item = istore.get_item(conn, result.item["uid"])
                if item is None or not result.events:
                    continue
                asked = self._asked_you(conn, item, result.events)
                if asked is not None:
                    news.asked.append(asked)
                close = self._closing(conn, item, result.events)
                if close is not None:
                    news.closed.append(close)
        return news

    def _asked_you(self, conn: sqlite3.Connection, item: dict, events: list[dict]) -> dict | None:
        """`bots.item_asked` for a write of the bot that moved its item to Needs you (RB C.2.5.3), when
        the person wants to hear it: the bot is not paused or muted and its "needs permission" switch is
        on. The question is the first line of the first decision of the ask, or of the comment."""
        moved = [
            event for event in events
            if event["kind"] == "status" and event["data"].get("to") == "needs_you"
            and event["actor"].get("kind") == "bot"
        ]
        bot = store.get_bot(conn, item["owner_bot_id"])
        if not moved or bot is None or bot.paused:
            return None
        switches = bot.notifications
        if switches.get("muted") or not switches.get("needsPermission"):
            return None
        question = ""
        row = (
            conn.execute("SELECT * FROM bot_item_events WHERE id = ?", (item["question_event"],)).fetchone()
            if item["question_event"] else None
        )
        if row is not None:
            data = istore._event_of(row)["data"]
            text = data.get("text") if isinstance(data.get("text"), str) else ""
            try:
                text = istore.parse_ask(data["ask"])["questions"][0]["prompt"] if "ask" in data else text
            except BotError:
                pass
            question = istore.question_line(text)
        return {
            "botId": bot.id, "uid": item["uid"], "number": item["number"], "title": item["title"],
            "question": question, "eventId": istore.event_ref(moved[-1]["id"]),
        }

    def _closing(self, conn: sqlite3.Connection, item: dict, events: list[dict]) -> "_Closing | None":
        """The close this write made on the item (RB 4.5 of the bots reference), with what the journal
        says of it: the status, the title and the PRs linked now, each by its number (by its whole
        reference when two of them share one)."""
        closed = [
            event for event in events
            if event["kind"] == "status" and event["data"].get("to") in istore.CLOSED_STATUSES
        ]
        bot = store.get_bot(conn, item["owner_bot_id"])
        if not closed or bot is None:
            return None
        refs = list(dict.fromkeys(
            link["ref"] for link in istore.get_links(conn, item["uid"]) if link["kind"] == "pr"
        ))
        numbers = [ref.rpartition("#")[2] for ref in refs]
        prs = [ref if numbers.count(number) > 1 else f"#{number}" for ref, number in zip(refs, numbers)]
        return _Closing(bot, item["number"], closed[-1]["data"]["to"], item["title"], prs)

    def _journal_closes(self, closes: list["_Closing"]) -> None:
        """One line (and one per PR) in the journal of the bot for each item that closed, on the day
        it closed here. Outside the transaction of the write, and on the bot's memory lock: a journal
        that cannot be written (a pipe or a link where its file should be, a folder that is not ours)
        is refused, logged, and leaves the write as it was."""
        day = date.fromtimestamp(self.clock())
        for close in closes:
            try:
                home = self.home_of(close.bot)
                with self.memory_lock(close.bot.id):
                    memory.append_journal(
                        home, day=day, number=close.number, status=close.status,
                        title=memory.clean_work_text(close.title), prs=close.prs,
                    )
            except Exception:
                logger.warning(
                    "Diário do bot %s: não deu para registrar o item %s", close.bot.id, close.number,
                    exc_info=True,
                )

    def linked_project_removed(self, project_id: int) -> None:
        """A project of the person left the Maestro: the database already cleared it from the bots
        that had it (ON DELETE SET NULL); forget it in memory too and tell the screens."""
        had = [bot for bot in self._by_project.values() if bot.linked_project_id == project_id]
        for bot in had:
            self._by_project[bot.project_id] = replace(bot, linked_project_id=None)
        if had:
            self.changed()

    def changed(self) -> None:
        """Tell the screens the bots changed (they read them again)."""
        if self.on_changed is None:
            return
        try:
            self.on_changed()
        except Exception:
            logger.exception("Falha ao avisar que os bots mudaram")

    async def _announce(self, bot: Bot) -> None:
        """The summaries of the bot's conversations changed (its name, mascot or color)."""
        announce = getattr(self.sessions, "announce_session", None)
        if announce is None:
            return
        ids = await asyncio.to_thread(self._conversations, bot.project_id)
        # The workers that act for it show its name, mascot and switches too.
        for session_id in [*ids, *self._workers_of(bot.id)]:
            try:
                await announce(session_id)
            except Exception:
                logger.exception("Falha ao anunciar a sessão %s do bot", session_id)

    def _conversations(self, project_id: int) -> list[str]:
        with closing(db.connect(self.db_path)) as conn:
            return self._session_ids(conn, project_id)

    @staticmethod
    def _require(conn: sqlite3.Connection, bot_id: str) -> Bot:
        bot = store.get_bot(conn, bot_id)
        if bot is None:
            raise BotError("bot_not_found", store.BOT_NOT_FOUND)
        return bot

    def _write_home(self, bot: Bot, home: Path) -> None:
        bot_home.ensure_home(home, bot_id=bot.id, name=bot.name, mascot=bot.mascot, color=bot.color)

    def _complete_home(self, bot: Bot) -> None:
        home = self.home_of(bot)
        self._write_home(bot, home)
        bot_home.link_skills(home)
