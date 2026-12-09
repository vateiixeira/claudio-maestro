"""The bots for the rest of the backend: creating, renaming, pausing, configuring and deleting a
bot, and the hooks that make a conversation in a bot's folder a bot's chat (its preamble in the
system prompt, its launch policy, the bot it belongs to).

Every change runs whole in one transaction on its own connection in a thread. What lives on disk
(the folder, `AGENTS.md`, `bot.json`) is written inside that transaction after the rows, so a
failure rolls the rows back; a folder that was already made may stay (as in the Orca).
"""

import asyncio
import logging
import random
import shutil
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

from claudio_maestro import db, projects
from claudio_maestro.bots import chats, preamble, store, texts, turn_context
from claudio_maestro.bots import home as bot_home
from claudio_maestro.bots.errors import BotError
from claudio_maestro.bots.store import Bot
from claudio_maestro.orchestration.store.runs import retire_coordinated_by
from claudio_maestro.security import is_within
from claudio_maestro.sessions import EFFORTS, MODEL_PATTERN, PERMISSION_MODES

logger = logging.getLogger(__name__)

Clock = Callable[[], float]

BOTS_DISABLED = (
    'Os bots estão desligados em Preferências → Bots. Ligue "Ativar bots" lá para criar ou usar um bot.'
)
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
    "sidebar_order",
)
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


class BotService:
    def __init__(
        self,
        db_path: Path,
        data_dir: Path,
        sessions: Any,
        orchestration: Any,
        clock: Clock = time.time,
        on_changed: Callable[[], None] | None = None,
    ) -> None:
        self.db_path = db_path
        self.data_dir = data_dir
        self.sessions = sessions
        self.orchestration = orchestration
        self.clock = clock
        # Told that the bots changed (created, renamed, deleted...): the screens read them again.
        self.on_changed = on_changed
        # The bot of each hidden project, in memory: every listing of conversations asks it.
        self._by_project: dict[int, Bot] = {}
        # The first message of each new bot's Home Chat, in flight (not waited for).
        self._kickoffs: dict[str, asyncio.Task[None]] = {}
        # Bots whose delete is running.
        self._deleting: set[str] = set()
        # One change at a time per bot, so their values reach the conversations in order.
        self._locks: dict[str, asyncio.Lock] = {}
        # Conversations whose kickoff is being handed to the agent (read by `turn_notes`, in a
        # thread): it is a message of the Maestro, not the owner's first words.
        self._kicking_off: set[str] = set()
        self._load()
        for hook, args in (
            ("set_system_prompt_provider", (self.system_prompt,)),
            ("set_turn_notes", (self.turn_notes, self.turn_notes_refused, self.turn_notes_accepted)),
            ("set_launch_policy", (self.launch_policy,)),
            ("set_bot_provider", (self.bot_of_conversation,)),
            ("add_question_denial", (self.question_denial,)),
            ("add_tool_denial", (self.disallowed_tools,)),
        ):
            setter = getattr(sessions, hook, None)
            if setter is not None:
                setter(*args)

    # --- Start, stop ----------------------------------------------------------------------------

    async def start(self) -> None:
        """Make every bot's folder complete (the files the Maestro writes, the skill links)."""

        def work() -> None:
            for bot in list(self._by_project.values()):
                try:
                    self._complete_home(bot)
                except Exception:
                    logger.exception("Falha ao conferir a pasta do bot %s", bot.id)

        await asyncio.to_thread(work)

    async def aclose(self) -> None:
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
        run. (What a message carried becomes given when the agent takes it: `turn_notes_accepted`.)
        Never raises."""
        if envelope.get("type") != "turn.result":
            return
        session_id = envelope.get("session_id")
        if not isinstance(session_id, str) or not self._is_bot_session(session_id):
            return
        try:
            self._on_turn_result(session_id, envelope.get("data") or {})
        except Exception:
            logger.exception("Falha ao registrar o turno da sessão %s do bot", session_id)

    def _on_turn_result(self, session_id: str, data: dict) -> None:
        now = self.clock()
        with closing(db.connect(self.db_path)) as conn:
            bot = store.bot_of_session(conn, session_id)
            if bot is None:
                return
            with db.transaction(conn):
                owner_turn = turn_context.turn_ended(
                    conn, bot.id, session_id, good=not data.get("is_error"), now=now
                )
                ends_first_run = owner_turn and bot.first_run and bot.chat_session_id == session_id
                if ends_first_run:
                    updated = store.update_bot(conn, bot.id, clock=self.clock, first_run=False)
        if ends_first_run:
            self._remember(updated)
            self.changed()

    async def notify_dropped_requests(self, rows: list[dict[str, Any]]) -> None:
        """Requests to a bot's chat that nobody read were dropped (`bot_requests` rows, now
        `dropped` with their `reason`): their senders must be told. The notice comes with the
        requests between bots (Task 9); until then nobody is told."""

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
            "items_stale": bot.items_stale,
            "project_id": bot.project_id,
            "folder": bot.folder,
            "home": str(home),
            "description": bot_home.soul_description(bot_home.read_soul(home)),
            "created_at": bot.created_at,
            "updated_at": bot.updated_at,
        }

    # --- The hooks of the session manager ---------------------------------------------------------

    def bot_of_conversation(self, session_id: str, project_id: int) -> dict[str, Any] | None:
        """Which bot a conversation belongs to (in memory), for its summary."""
        bot = self._by_project.get(project_id)
        if bot is None:
            return None
        return {
            "id": bot.id,
            "name": bot.name,
            "mascot": bot.mascot,
            "color": bot.color,
            "home": bot.chat_session_id == session_id,
        }

    def _is_bot_session(self, session_id: str) -> bool:
        """Memory only: the conversation is loaded (it is about to start or run a process) and its
        project is a bot's."""
        record = self.sessions.loaded_record(session_id)
        return record is not None and record.project_id in self._by_project

    def question_denial(self, session_id: str, tool_name: str) -> str | None:
        """A bot does not open the plan (it is the person's tool, and the chat is never in plan
        mode); it may ask its owner."""
        if tool_name == "EnterPlanMode" and self._is_bot_session(session_id):
            return texts.PLAN_DENIED
        return None

    def disallowed_tools(self, session_id: str) -> list[str]:
        """The tools a process of a bot's conversation starts without (in `bypassPermissions` the
        CLI never asks `can_use_tool`, so it has to be taken away at the process)."""
        return ["EnterPlanMode"] if self._is_bot_session(session_id) else []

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
            soul, memory = bot_home.read_soul(home), bot_home.read_memory(home)
            # What this process is told is what the conversation has been given: the notes of its
            # turns bring what changes from here on.
            try:
                with db.transaction(conn):
                    turn_context.record_spawn(
                        conn, bot, session_id, soul=soul, memory_text=memory, home=home,
                        now=self.clock(),
                    )
            except Exception:
                logger.exception("Falha ao gravar o que a sessão %s do bot recebeu", session_id)
        return preamble.build_preamble(name=bot.name, soul=soul, memory=memory)

    def turn_notes(self, session_id: str, carried: bool) -> str | None:
        """The notes that go ahead of the words of the message about to be sent to a bot's
        conversation (what changed since it last knew), or None for nothing to say and for any
        other conversation. What they carry is held until the agent takes the message
        (`turn_notes_accepted`). `carried` false is a message with no words of the person (mail);
        the kickoff is one too. Blocking: it reads the bot's files and chats, so it runs in a
        thread."""
        started = time.monotonic()
        with closing(db.connect(self.db_path)) as conn:
            bot = store.bot_of_session(conn, session_id)
            if bot is None:
                return None
            owner = carried and session_id not in self._kicking_off
            found = turn_context.plan(
                conn, bot, session_id, carried=owner, home=self.home_of(bot), now=self.clock(),
                deadline=started + turn_context.PLAN_BUDGET_SECONDS,
            )
            receipt = dict(found.receipt) if found is not None else {}
            if owner:
                receipt[turn_context.OWNER_TURN] = True
            with db.transaction(conn):
                turn_context.hold(conn, bot.id, session_id, receipt, self.clock())
        return found.text if found is not None else None

    def turn_notes_accepted(self, session_id: str) -> None:
        """The agent took the message the last notes of the conversation went with: what they
        carried is given now (and the turn it opens is the person's, or not). Blocking, but a
        single small write."""
        if not self._is_bot_session(session_id):
            return
        with closing(db.connect(self.db_path)) as conn, db.transaction(conn):
            turn_context.promote(conn, session_id, self.clock())

    def turn_notes_refused(self, session_id: str) -> None:
        """The agent did not take the message the last notes of the conversation went with: what
        they carried is owed again."""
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
            self._create, name, identity or None, mascot, color, model, effort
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
    ) -> Bot:
        with closing(db.connect(self.db_path)) as conn:
            if name is None or not name.strip():
                name = store.free_name(conn)
            name = store.validate_name(name)
            # A quick refusal before the folder is made; the one that counts is the insert's, inside
            # the transaction, where a concurrent create has either committed or waits.
            if self._name_taken(conn, name):
                raise BotError("invalid_argument", store.NAME_TAKEN)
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
                        clock=self.clock,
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

    def _start_kickoff(self, bot: Bot) -> None:
        chat = bot.chat_session_id
        if chat is None:
            return
        task = asyncio.create_task(self._kickoff(bot.id, chat))
        self._kickoffs[bot.id] = task
        task.add_done_callback(lambda done, bot_id=bot.id: self._kickoff_done(bot_id, done))

    def _kickoff_done(self, bot_id: str, task: asyncio.Task[None]) -> None:
        if self._kickoffs.get(bot_id) is task:
            del self._kickoffs[bot_id]

    async def _kickoff(self, bot_id: str, session_id: str) -> None:
        self._kicking_off.add(session_id)
        try:
            await self.sessions.send(session_id, texts.KICKOFF)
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
        self.require_enabled()
        return await self._write(bot_id, lambda conn, bot: {"paused": bool(paused)})

    async def update_settings(self, bot_id: str, changes: dict[str, Any]) -> Bot:
        """Change what the person configures: mascot, color, model, effort, permission mode
        (null or any but `plan`), notifications, the stale period of items and the sidebar
        position. All of them or none."""
        for key in changes:
            if key not in SETTINGS:
                raise BotError("invalid_argument", SETTING_UNKNOWN.format(name=key))
        return await self.update(bot_id, changes)

    async def update(self, bot_id: str, changes: dict[str, Any]) -> Bot:
        """`update_settings` and the name, in one transaction."""
        self.require_enabled()
        for key in changes:
            if key != "name" and key not in SETTINGS:
                raise BotError("invalid_argument", SETTING_UNKNOWN.format(name=key))
        if "name" in changes:
            _text(changes["name"], NAME_NOT_TEXT)
            if changes["name"] is None:
                raise BotError("invalid_argument", store.NAME_EMPTY)
        _check_settings(changes)
        return await self._write(bot_id, lambda conn, bot: dict(changes))

    async def _write(
        self, bot_id: str, changes: Callable[[sqlite3.Connection, Bot], dict[str, Any]]
    ) -> Bot:
        lock = self._locks.setdefault(bot_id, asyncio.Lock())
        async with lock:
            before, after = await asyncio.to_thread(self._write_blocking, bot_id, changes)
            self._remember(after)
            await self._apply_options(before, after)
        self.changed()
        if (before.name, before.mascot, before.color) != (after.name, after.mascot, after.color):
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
            after = store.update_bot(conn, bot_id, clock=self.clock, **fields) if fields else before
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

    async def _delete(self, bot_id: str) -> None:
        bot = await asyncio.to_thread(self.get, bot_id)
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
            session_ids = await asyncio.to_thread(self._forget, bot)
            # A conversation that was loaded between the close and the delete has no row now; its
            # process (if one opened) is closed here, and `get` no longer finds it.
            await self.sessions.close_project(bot.project_id)
        finally:
            self.sessions.end_project_removal(bot.project_id)
        self._by_project.pop(bot.project_id, None)
        self._locks.pop(bot_id, None)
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

    def _forget(self, bot: Bot) -> list[str]:
        with closing(db.connect(self.db_path)) as conn, db.transaction(conn):
            session_ids = self._session_ids(conn, bot.project_id)
            conn.execute("DELETE FROM bot_memory_history WHERE bot_id = ?", (bot.id,))
            conn.execute("DELETE FROM bot_requests WHERE to_bot_id = ?", (bot.id,))
            store.delete_bot_row(conn, bot.id)
            # The conversations of the project go with it (CASCADE); the folder is not touched.
            conn.execute("DELETE FROM projects WHERE id = ? AND kind = ?", (bot.project_id, projects.BOT_KIND))
            return session_ids

    # --- Helpers --------------------------------------------------------------------------------

    def _load(self) -> None:
        try:
            self._by_project = {bot.project_id: bot for bot in self.bots()}
        except sqlite3.Error:
            logger.exception("Falha ao ler os bots")

    def _remember(self, bot: Bot) -> None:
        self._by_project[bot.project_id] = bot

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
        for session_id in ids:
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
