"""Agent orchestration: Runs, Tasks, Dispatches and the mail between agents.

`OrchestrationService` is what the runtime socket and the rest of the backend talk to. Every
command that changes something runs whole in one `BEGIN IMMEDIATE` transaction, on its own
connection in a thread: it commits or rolls back as a unit, and two commands never interleave.
Waking whoever waits for mail happens on the event loop, after the commit.
"""

import asyncio
import dataclasses
import json
import logging
import sqlite3
import time
from collections.abc import Awaitable, Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from sqlite3 import Connection
from typing import TYPE_CHECKING, Any, TypeVar

from claudio_maestro import db
from claudio_maestro.orchestration.approvals import ApprovalService
from claudio_maestro.orchestration.autorelease import AutoRelease
from claudio_maestro.orchestration.delivery import Delivery, queue_cards
from claudio_maestro.orchestration.roles import Roles
from claudio_maestro.orchestration.turnstops import TurnStops

if TYPE_CHECKING:
    from claudio_maestro.orchestration.workers import WorkerService

T = TypeVar("T")

logger = logging.getLogger(__name__)

Clock = Callable[[], float]


@dataclass(frozen=True)
class OrchestrationSettings:
    """What the person tunes in the preferences: how deep workers nest and the rest."""

    nested_worker_max_depth: int = 4
    worker_auto_release: bool = True
    coordinator_approvals: bool = False


SETTINGS_KEY = "orchestration_settings"


def load_settings(db_path: Path) -> OrchestrationSettings:
    """The settings the person saved under `orchestration_settings` in `app_state` (a JSON
    object); anything missing or of the wrong type keeps its default."""
    try:
        with closing(db.connect(db_path)) as conn:
            row = conn.execute("SELECT value FROM app_state WHERE key = ?", (SETTINGS_KEY,)).fetchone()
        saved = json.loads(row["value"]) if row else None
    except (sqlite3.Error, OSError, ValueError, TypeError):
        return OrchestrationSettings()
    return _settings_from(saved if isinstance(saved, dict) else {})


def _settings_from(saved: dict) -> OrchestrationSettings:
    defaults = OrchestrationSettings()
    values: dict[str, Any] = {}
    for name in ("nested_worker_max_depth", "worker_auto_release", "coordinator_approvals"):
        value, default = saved.get(name), getattr(defaults, name)
        if type(value) is type(default) and (name != "nested_worker_max_depth" or value >= 1):
            values[name] = value
    return OrchestrationSettings(**values)


DEPTH_INVALID = "A profundidade precisa ser um número inteiro de 1 a 99."
OPTION_INVALID = "A opção precisa ser verdadeiro ou falso."
SETTINGS_UNKNOWN = "Configuração desconhecida: {name}."
MAX_DEPTH_SETTING = 99


def settings_to_dict(settings: OrchestrationSettings) -> dict[str, Any]:
    return dataclasses.asdict(settings)


def validate_settings(changes: dict[str, Any]) -> dict[str, Any]:
    """What the person asked to change, checked: the depth is an integer from 1 to 99 and the
    other two are booleans. A name that is not a setting, or a wrong value, is a `ValueError` whose
    message is for the person (Portuguese)."""
    for name, value in changes.items():
        if name == "nested_worker_max_depth":
            if type(value) is not int or not 1 <= value <= MAX_DEPTH_SETTING:
                raise ValueError(DEPTH_INVALID)
        elif name in ("worker_auto_release", "coordinator_approvals"):
            if type(value) is not bool:
                raise ValueError(OPTION_INVALID)
        else:
            raise ValueError(SETTINGS_UNKNOWN.format(name=name))
    return changes


def save_settings(conn: Connection, changes: dict[str, Any]) -> OrchestrationSettings:
    """Save `changes` over the settings now in force (the caller commits) and return the result."""
    row = conn.execute("SELECT value FROM app_state WHERE key = ?", (SETTINGS_KEY,)).fetchone()
    try:
        saved = json.loads(row["value"]) if row else {}
    except ValueError:
        saved = {}
    current = _settings_from(saved if isinstance(saved, dict) else {})
    merged = OrchestrationSettings(**{**settings_to_dict(current), **validate_settings(changes)})
    conn.execute(
        "INSERT INTO app_state (key, value) VALUES (?, ?)"
        " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (SETTINGS_KEY, json.dumps(settings_to_dict(merged))),
    )
    return merged


@dataclass
class Unit:
    """What a command works with inside its transaction."""

    conn: Connection
    clock: Clock
    settings: OrchestrationSettings
    # Messages written by the command: whoever waits for them is woken after the commit.
    wake: list[dict] = field(default_factory=list)
    # Mailboxes to wake with no message behind it (a question closed when its Task ended).
    poke: list[str] = field(default_factory=list)
    # The cards of those messages, queued in the same transaction: message id -> (conversation,
    # operation). A message with no reader (or a heartbeat) has none.
    cards: dict[str, tuple[str, str]] = field(default_factory=dict)
    # Conversations that were queued mail without a message written now (a Run they took over):
    # the delivery looks at them after the commit.
    deliver: list[str] = field(default_factory=list)
    # Workers armed to close by themselves in this transaction (a report settled them): once it
    # commits, the automatic closing is told, and starts its count if the worker already rests.
    armed: list[str] = field(default_factory=list)


class Listener:
    """A reader waiting for mail in some mailboxes, or for its waits to be cancelled."""

    def __init__(self) -> None:
        self._event = asyncio.Event()
        self.cancelled = False
        self.disconnected = False

    def poke(self) -> None:
        self._event.set()

    def cancel(self) -> None:
        self.cancelled = True
        self._event.set()

    def disconnect(self) -> None:
        self.disconnected = True
        self._event.set()

    async def wait(self, timeout: float) -> str:
        """`mail` when something arrived, `closed` when the client went away, `cancelled`, or
        `timeout`."""
        try:
            await asyncio.wait_for(self._event.wait(), max(timeout, 0))
        except TimeoutError:
            return "timeout"
        if self.disconnected:
            return "closed"
        return "cancelled" if self.cancelled else "mail"


class OrchestrationService:
    # A burst of commits is announced once, this long after the first of them.
    CHANGED_DELAY = 0.3

    def __init__(
        self,
        db_path: Path,
        sessions: Any,
        settings: Callable[[], OrchestrationSettings] = OrchestrationSettings,
        clock: Clock = time.time,
        on_changed: Callable[[], None] | None = None,
    ) -> None:
        self.db_path = db_path
        self.sessions = sessions
        self._settings = settings
        self.clock = clock
        # Told (at most once every `CHANGED_DELAY`) that the records changed: the screens read again.
        self.on_changed = on_changed
        # Also told, at the same moment, by whoever follows what the commits leave (the bots decide
        # a question again when a worker ends): `listener()`; never raises into the orchestration.
        self.commit_listeners: list[Callable[[], None]] = []
        # Awaited with the conversations whose role changed, before the sessions are announced.
        self.role_listeners: list[Callable[[set[str]], Awaitable[None]]] = []
        self._changed_timer: asyncio.TimerHandle | None = None
        # Told, once the transaction of a start or a follow-up commits, of the write that linked its
        # worker to an item of a bot: `await hear([result], actor_session=<the chat that started it>)`.
        # The bot service listens (`BotService.items_written`); None where there are no bots.
        self.on_item_written: Callable[..., Awaitable[None]] | None = None
        self._by_mailbox: dict[str, set[Listener]] = {}
        self._by_session: dict[str, set[Listener]] = {}
        # Hands the mail to the conversations; it takes the next card whenever one goes idle.
        self.delivery = Delivery(self)
        # Watches the conversations of the workers and tells the coordinator when one stops.
        self.turnstops = TurnStops(self)
        # Takes the permission requests of the workers to the coordinator, and answers them.
        self.approvals = ApprovalService(self, sessions)
        # Closes the conversation of a worker by itself two minutes after it finished (REF 7.6).
        self.autorelease = AutoRelease(self)
        self._workers: Any = None
        # Who is a worker or a coordinator: the sessions show it, and the workers stay out of
        # what asks for the person's attention.
        self.roles = Roles(db_path)
        set_roles = getattr(sessions, "set_role_provider", None)
        if set_roles is not None:
            set_roles(self.roles.role_of)
        on_idle = getattr(sessions, "on_idle", None)
        if on_idle is not None:
            on_idle(self.delivery.on_idle)
            sessions.on_real_idle(self.delivery.on_real_idle)
        # A worker asks its coordinator, not the person (SPEC 4.5).
        deny = getattr(sessions, "set_question_denial", None)
        if deny is not None:
            deny(lambda session_id, tool_name: self.workers.question_denial(session_id, tool_name))
        # ... and its process starts without the tools that would reach the person.
        take_away = getattr(sessions, "set_tool_denial", None)
        if take_away is not None:
            take_away(lambda session_id: self.workers.disallowed_tools(session_id))

    @property
    def settings(self) -> OrchestrationSettings:
        return self._settings()

    @property
    def workers(self) -> "WorkerService":
        """The workers (loaded on first use: the `maestro` command imports this package and must
        not pull in the sessions)."""
        if self._workers is None:
            from claudio_maestro.orchestration.workers import WorkerService

            self._workers = WorkerService(self)
        return self._workers

    # --- Transactions ---------------------------------------------------------------------------

    async def run(self, work: Callable[[Unit], T]) -> T:
        """Run `work` in a thread inside one transaction, then wake what it wrote to. The cards
        of the mail it wrote are queued in that same transaction, so a crash right after the
        commit leaves the mail with its card (`Delivery.start` hands it over)."""

        def job() -> tuple[T, Unit, set[str]]:
            self.roles.ensure_loaded()
            with closing(db.connect(self.db_path)) as conn, db.transaction(conn):
                unit = Unit(conn, self.clock, self.settings)
                result = work(unit)
                unit.cards = queue_cards(conn, unit.wake)
            return result, unit, self.roles.invalidate()

        result, unit, changed = await asyncio.to_thread(job)
        self._announce_changed()
        await self._announce_roles(changed)
        for message in unit.wake:
            self.notify_message(message, unit.cards.get(message["id"]))
        for session_id in unit.deliver:
            self.delivery.wake(session_id)
        for mailbox in unit.poke:
            self.poke(mailbox)
        for dispatch_id in unit.armed:
            try:
                await self.autorelease.on_armed(dispatch_id)
            except Exception:
                logger.exception("Falha ao armar o fechamento automático do worker %s", dispatch_id)
        return result

    def _announce_changed(self) -> None:
        """Something was committed: `on_changed` runs `CHANGED_DELAY` later, once for all that was
        committed meanwhile."""
        if (self.on_changed is None and not self.commit_listeners) or self._changed_timer is not None:
            return
        self._changed_timer = asyncio.get_running_loop().call_later(self.CHANGED_DELAY, self._fire_changed)

    def _fire_changed(self) -> None:
        self._changed_timer = None
        if self.on_changed is not None:
            try:
                self.on_changed()
            except Exception:
                logger.exception("Falha ao avisar que a orquestração mudou")
        for listener in list(self.commit_listeners):
            try:
                listener()
            except Exception:
                logger.exception("Falha ao avisar que a orquestração mudou")

    async def _announce_roles(self, session_ids: set[str]) -> None:
        """The conversations whose role changed are announced, so the screens show it."""
        # Only when a role changed: an ordinary transaction waits for nobody (the commit timer
        # covers the rest).
        for listener in list(self.role_listeners) if session_ids else ():
            try:
                await listener(session_ids)
            except Exception:
                logger.exception("Falha ao avisar que o papel de uma sessão mudou")
        announce = getattr(self.sessions, "announce_session", None)
        if announce is None:
            return
        for session_id in sorted(session_ids):
            try:
                await announce(session_id)
            except Exception:
                logger.exception("Falha ao anunciar o novo papel da sessão %s", session_id)

    async def read(self, work: Callable[[Unit], T]) -> T:
        """Run `work` in a thread on its own connection, with no transaction."""

        def job() -> T:
            with closing(db.connect(self.db_path)) as conn:
                return work(Unit(conn, self.clock, self.settings))

        return await asyncio.to_thread(job)

    # --- Mail that arrives ---------------------------------------------------------------------

    def notify_message(self, message: dict, card: tuple[str, str] | None = None) -> None:
        """A message was written: wake the readers waiting on its mailbox, and hand its card to
        the conversation that reads it (`card` is the queued one; without it the card is queued
        now)."""
        self.poke(message["to_address"])
        self.delivery.notify(message, card)

    async def aclose(self) -> None:
        """Stop what the service has in flight (the observation of the workers, the delivery of
        mail, workers still starting)."""
        if self._changed_timer is not None:
            self._changed_timer.cancel()
            self._changed_timer = None
        await self.autorelease.aclose()
        await self.turnstops.aclose()
        await self.delivery.aclose()
        if self._workers is not None:
            await self._workers.aclose()

    def poke(self, mailbox: str) -> None:
        """Wake the readers of `mailbox` so they look again, though no message was written."""
        for listener in list(self._by_mailbox.get(mailbox, ())):
            listener.poke()

    def on_session_event(self, envelope: dict) -> None:
        """A session event reached the backend: the workers' conversations are watched."""
        self.turnstops.handle(envelope)

    def on_sessions_changed(self, session_ids: set[str]) -> None:
        """The history sync added, changed or removed these conversations: a worker whose
        conversation was deleted loses its Dispatch, as when the person finishes it."""
        if session_ids:
            self.turnstops.spawn(self.turnstops.close_deleted())

    def is_waiting(self, session_id: str) -> bool:
        """Whether the conversation is blocked in a `check --wait` or an `ask` (a worker that
        rests while it waits is not stopped)."""
        return bool(self._by_session.get(session_id))

    # --- Waiting for mail -----------------------------------------------------------------------

    @contextmanager
    def listen(self, mailboxes: list[str], session_id: str | None) -> Iterator[Listener]:
        """Be woken by mail to `mailboxes`, or by `cancel_waits(session_id)`. Start listening
        before reading the mailbox, so mail written in between is not missed."""
        listener = Listener()
        for mailbox in mailboxes:
            self._by_mailbox.setdefault(mailbox, set()).add(listener)
        if session_id is not None:
            self._by_session.setdefault(session_id, set()).add(listener)
        try:
            yield listener
        finally:
            for mailbox in mailboxes:
                self._discard(self._by_mailbox, mailbox, listener)
            if session_id is not None:
                self._discard(self._by_session, session_id, listener)

    def cancel_waits(self, session_id: str) -> None:
        for listener in list(self._by_session.get(session_id, ())):
            listener.cancel()

    @staticmethod
    def _discard(registry: dict[str, set[Listener]], key: str, listener: Listener) -> None:
        listeners = registry.get(key)
        if listeners is not None:
            listeners.discard(listener)
            if not listeners:
                del registry[key]
