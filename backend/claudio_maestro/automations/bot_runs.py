"""The run of an automation of a bot: where it goes and how the prompt gets there.

Ported from the Orca's `bot-run-target.ts`, `bot-automation-launch.ts`, `bot-automation-sessions.ts` and
`runs-in-caller-chat.ts` (reference L 1.2 to 1.4, 2.3 and 3). The `BotRunner` is the `Runner` of the bots for the
`Dispatcher`: it resolves the target (a `Refusal` is a skip before the run starts), picks the chat the prompt
goes to and hands it to `BotService.run_send`, which queues it like a message of the person (a run never
joins a turn in progress). When the turn that answers the prompt ends, the service tells `on_run_turn_end`
and `deliver` closes the run (reference L 2.4, 5.1, 5.2): it reads how the turn ended, and the result goes
nowhere, to a note of the Home Chat, or (`letBotReact`) to the Home Chat as a message that opens a turn. The
failures, the "did not start" card and the start of the backend are task 8's.

The chat of a run:

- `runsIn = new`: a new chat of the bot, titled with the title of the run, born with the model and effort of
  the bot (or of the automation's own agent). It is a chat of the bot like any other: it acts for the owner,
  the agent of summaries leaves it alone, and it is let go as any idle chat is when its turn is over;
- `runsIn = chat` with a chosen chat: that chat; closed or gone, the Home Chat when the automation says
  `homeIfGone` (the chat was the Maestro's choice, not the person's), else a `botChatGone` refusal;
- `runsIn = chat` with no chat: the Home Chat, made when the bot has none. One the person finished is resumed
  by the message, as the mail resumes it.
"""

import asyncio
import logging
import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime
from typing import Any

from claudio_maestro import db
from claudio_maestro.automations import schedule, store, texts
from claudio_maestro.automations.dispatch import (
    Gate,
    LaunchWithdrawn,
    Notices,
    Refusal,
    Sent,
    Target,
)
from claudio_maestro.bots import automation_notes, chats, quiet, turns
from claudio_maestro.bots import store as bot_store
from claudio_maestro.bots.errors import BotError
from claudio_maestro.bots.service import BotService
from claudio_maestro.bots.store import Bot
from claudio_maestro.sessions import SendWithdrawnError

logger = logging.getLogger(__name__)

CODE_BOTS_OFF = "botsOff"
CODE_BOT_MISSING = "botMissing"
CODE_BOT_PAUSED = "botPaused"
CODE_BOT_FOLDER_MISSING = "botFolderMissing"
CODE_BOT_CHAT_GONE = "botChatGone"
CODE_CHAT_REFUSED = "botChatRefused"
# The codes of what the end of a turn writes on a run (`error_code`; the Orca keeps only the text).
CODE_ANSWERED_TOGETHER = "answeredTogether"
CODE_RESULT_UNAVAILABLE = "resultUnavailable"
CODE_TURN_ENDED_UNFINISHED = "turnEndedUnfinished"
CODE_RESULT_TO_CHAT_FAILED = "resultToChatFailed"
CODE_RESULT_NOTE_FAILED = "resultNoteFailed"

# Why the words of a turn cannot be read (reference L 5.1) and what the run says.
_UNAVAILABLE = {
    "removed": texts.UNAVAILABLE_REMOVED,
    "edited": texts.UNAVAILABLE_EDITED,
    "unattributed": texts.UNAVAILABLE_UNATTRIBUTED,
    "unread": texts.UNAVAILABLE_UNREAD,
}
# A turn can end a moment before the dispatcher writes `dispatched`: how long the delivery waits for it (seconds).
DISPATCHED_WAIT_S = 30.0
DISPATCHED_POLL_S = 0.05

# What `BotService.run_send` refuses with, as the codes of a refusal of a run.
_REFUSED_BY = {
    "bot_paused": CODE_BOT_PAUSED,
    "bots_disabled": CODE_BOTS_OFF,
    "bot_not_found": CODE_BOT_MISSING,
    "bot_chat_refused": CODE_CHAT_REFUSED,
}


def iso_utc(ms: float) -> str:
    """`2026-12-11T14:30:00.000Z`: a time in ms epoch as the agent is told it."""
    moment = datetime.fromtimestamp(ms / 1000, UTC)
    return f"{moment:%Y-%m-%dT%H:%M:%S}.{moment.microsecond // 1000:03d}Z"


def prompt_text(automation: dict, run: dict) -> str:
    """What the agent receives (reference L 3): the prompt saved, as it is, for a recurring run and for
    Run now; for the run a wait makes on its deadline (`once.by`, `scheduled`) the prompt with a line that says
    why it came, whether the wait had events to wait for (`on_rules`) or is a reminder."""
    prompt = automation["prompt"]
    by = (automation.get("once") or {}).get("by")
    if by is None or run["trigger"] != "scheduled":
        return prompt
    template = texts.DEADLINE_PROMPT if automation.get("on_rules") else texts.REMINDER_PROMPT
    return template.format(prompt=prompt, by=iso_utc(by))


class BotRunner:
    """The `Runner` of the automations of the bots, and the one who closes their runs when the turn ends. One per
    service: it takes the service's `on_run_turn_end`.

    `notices` hears of the turn that ended before it finished (`could_not_finish`); `clock` is the wall clock in
    ms (the service's by default)."""

    def __init__(
        self, service: BotService, notices: Notices | None = None, clock: Callable[[], float] | None = None,
    ) -> None:
        self._service = service
        self._notices = notices
        self._clock = clock or (lambda: service.clock() * 1000)
        self._delivering: set[str] = set()
        service.on_run_turn_end = self.on_run_turn_end

    # --- the target ---------------------------------------------------------------------------------

    def resolve(self, automation: dict) -> Target:
        """Where the run goes now, or the `Refusal` that makes it a skip, in the order of the Orca: the bots
        turned off, a bot that is gone, paused, its folder gone. Paused comes before the folder on purpose: a
        folder deleted during a pause is told only after the bot is resumed."""
        service = self._service
        if not service.settings().enabled:
            raise Refusal(CODE_BOTS_OFF, texts.BOTS_OFF)
        with closing(db.connect(service.db_path)) as conn:
            bot = bot_store.get_bot(conn, automation["bot_id"])
        if bot is None:
            raise Refusal(CODE_BOT_MISSING, texts.BOT_MISSING)
        if bot.paused:
            raise Refusal(CODE_BOT_PAUSED, texts.BOT_PAUSED.format(bot=bot.name))
        try:
            home = service.home_of(bot)
            available = home.is_dir()
        except (BotError, OSError):
            available = False
        if not available:
            raise Refusal(CODE_BOT_FOLDER_MISSING, texts.BOT_FOLDER_MISSING)
        saved = automation.get("bot_target") or {}
        return Target(cwd=home, kind="bot", bot_id=bot.id, runs_in=saved.get("runsIn") or "new")

    # --- the send -----------------------------------------------------------------------------------

    async def send(self, run: dict, automation: dict, target: Target, gate: Gate) -> Sent:
        """Hand the prompt to its chat. The gate is asked before the chat is made and, by the service, right
        before anything is recorded, sent or queued (`still_wanted`); it accepts the moment the chat took the
        prompt (`on_accepted`): the row of the queue written (behind a turn in progress, or while the usage
        limit holds the chat) or the agent given the message. That is the point where the Orca's chat journal
        admits the prompt (reference L 1.3): from then on the prompt is the chat's, and a deadline that runs out
        does not fail the run; before it a withdrawal still stops everything."""
        service = self._service
        gate.check()
        bot = await asyncio.to_thread(self._bot, target.bot_id)
        session_id, made = await self._chat_for(bot, run, automation, target)
        try:
            outcome = await service.run_send(
                session_id, prompt_text(automation, run), run_id=run["id"], still_wanted=gate.open,
                on_accepted=lambda message_id: gate.accept(Sent(session_id=session_id, message_id=message_id)),
            )
        except BaseException as error:
            if made and not gate.accepted:
                await self._discard(session_id)  # the empty chat made for this run
            if isinstance(error, SendWithdrawnError):
                raise LaunchWithdrawn from error
            if isinstance(error, BotError):
                raise self._refusal(error) from error
            raise
        sent = Sent(session_id=session_id, message_id=outcome["message_id"])
        gate.accept(sent)
        return sent

    @staticmethod
    def _refusal(error: BotError) -> Refusal:
        """What the bot service refuses with, as the refusal of a run (codes as the Orca's)."""
        text = texts.HOME_CHAT_REFUSED if error.code == "bot_chat_refused" else error.message
        return Refusal(_REFUSED_BY.get(error.code, error.code), text)

    async def _discard(self, session_id: str) -> None:
        """A chat made for a run that did not start: put away, as the person discards a chat."""
        self._service.forget_release(session_id)
        try:
            await self._service.sessions.update(session_id, mark="discarded")
        except Exception:
            logger.exception("Falha ao descartar o chat %s que o run não chegou a usar", session_id)

    def _bot(self, bot_id: str | None) -> Bot:
        with closing(db.connect(self._service.db_path)) as conn:
            bot = bot_store.get_bot(conn, bot_id) if bot_id else None
        if bot is None:
            raise Refusal(CODE_BOT_MISSING, texts.BOT_MISSING)
        return bot

    async def _chat_for(self, bot: Bot, run: dict, automation: dict, target: Target) -> tuple[str, bool]:
        """The chat the prompt goes to, and whether it was made for this run."""
        service = self._service
        saved = automation.get("bot_target") or {}
        try:
            if target.runs_in == "new":
                session_id = await chats.start_side_chat(service, bot, title=run["title"], first_message=None)
                service.release_when_done(session_id)
                try:
                    await self._own_agent(session_id, saved.get("agentSetup"))
                except BaseException:
                    await self._discard(session_id)
                    raise
                return session_id, True
            chat = saved.get("chat") or {}
            chosen = chat.get("sessionId")
            if chosen:
                open_chat = await asyncio.to_thread(self._open_chat, bot, chosen)
                if open_chat is not None:
                    return open_chat, False
                if not chat.get("homeIfGone"):
                    raise Refusal(CODE_BOT_CHAT_GONE, texts.BOT_CHAT_GONE.format(bot=bot.name, id=chosen))
            return await chats.ensure_home_chat(service, bot), False
        except BotError as error:
            raise self._refusal(error) from error

    def _open_chat(self, bot: Bot, session_id: str) -> str | None:
        """`session_id` when it is an open chat of the bot, None when it is closed, gone or another's."""
        with closing(db.connect(self._service.db_path)) as conn:
            rows = chats.chat_records(conn, bot, session_id)
            return session_id if rows and not chats.is_closed(rows[0], bot) else None

    async def _own_agent(self, session_id: str, setup: Any) -> None:
        """The model and effort an automation chose for its own agent (only a new conversation has one)."""
        if not isinstance(setup, dict):
            return
        model, effort = setup.get("model"), setup.get("effort")
        if model or effort:
            await self._service.sessions.update(session_id, model=model or None, effort=effort or None)


    # --- the end of the turn ------------------------------------------------------------------------

    def on_run_turn_end(
        self, run_id: str, outcome: str, text: str | None, asked: bool, *,
        message_ids: list[str] | None = None, unavailable: str | None = None,
    ) -> None:
        """The turn that answered the prompt of a run ended (`BotService._run_ended`): close the run. A turn that
        stands at a question to the person does not end the run; it waits for the next end. Runs in a task of the
        service, because delivering may write, send and wait."""
        if asked:
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            logger.warning("O fim do turno do run %s chegou sem laço de eventos; fica para a subida", run_id)
            return
        self._service.spawn(self._deliver_safely(run_id, outcome, text, message_ids, unavailable))

    async def _deliver_safely(
        self, run_id: str, outcome: str, text: str | None, message_ids: list[str] | None, unavailable: str | None,
    ) -> None:
        try:
            await self.deliver(run_id, outcome, text, message_ids=message_ids, unavailable=unavailable)
        except Exception:
            logger.exception("Falha ao entregar o resultado do run %s", run_id)

    async def deliver(
        self, run_id: str, outcome: str, text: str | None, *, message_ids: list[str] | None = None,
        unavailable: str | None = None,
    ) -> None:
        """Close the run whose turn ended, in the order of reference L 2.4:

        1. its prompt was answered together with another message: `completed`, `ANSWERED_TOGETHER`;
        2. its words cannot be read (removed, edited, no author, unreadable): `dispatch_failed`;
        3. the turn did not end well: `dispatch_failed`, the owner is told and, when the result was a note, a note;
        4. nothing to deliver (no words, `NO_REPLY`, `resultsTo none`, a result that stays in the chat it ran in):
           `completed`; a note in the Home Chat; or, with `letBotReact`, a message to the Home Chat that opens a turn.

        A failure to deliver does not fail the run: it is `completed` with what went wrong. Only a run that is
        `dispatched` is closed; one already settled stays as it is."""
        if run_id in self._delivering:
            return
        self._delivering.add(run_id)
        try:
            seen = await self._dispatched(run_id)
            if seen is None:
                return
            run, automation = seen
            if message_ids and turns.run_message_id(run_id) in message_ids and len(message_ids) > 1:
                await self._settle(run_id, {
                    "status": "completed", "output_snapshot": None, "error": texts.ANSWERED_TOGETHER,
                    "error_code": CODE_ANSWERED_TOGETHER,
                })
                return
            if unavailable is None and message_ids and turns.run_message_id(run_id) not in message_ids:
                unavailable = "unattributed"
            if unavailable is not None:
                await self._settle(run_id, {
                    "status": "dispatch_failed", "error": _UNAVAILABLE[unavailable],
                    "error_code": CODE_RESULT_UNAVAILABLE, "error_params": {"reason": unavailable},
                })
                return
            if outcome != "success":
                await self._unfinished(run, automation, outcome, text)
                return
            await self._result(run, automation, text)
        finally:
            self._delivering.discard(run_id)

    async def _dispatched(self, run_id: str) -> tuple[dict, dict] | None:
        """`(run, automation)` of a run that is `dispatched`, once it is: a turn can end in the moment between the chat
        taking the prompt and the dispatcher writing it down. None for a run that is gone, has no bot's automation, or is
        settled (the watch of a run that already failed or was cancelled changes nothing)."""
        waited = 0.0
        while True:
            seen = await asyncio.to_thread(self._read, run_id)
            if seen is None:
                return None
            run, automation = seen
            if run["status"] == "dispatched":
                return run, automation
            if run["status"] != "dispatching" or waited >= DISPATCHED_WAIT_S:
                if run["status"] == "dispatching":
                    logger.warning("O run %s ainda não foi marcado como iniciado; o fim do turno fica para a subida", run_id)
                return None
            await asyncio.sleep(DISPATCHED_POLL_S)
            waited += DISPATCHED_POLL_S

    def _read(self, run_id: str) -> tuple[dict, dict] | None:
        with closing(db.connect(self._service.db_path)) as conn:
            run = store.get_run(conn, run_id)
            automation = store.get_automation(conn, run["automation_id"]) if run is not None else None
        if run is None or automation is None or not automation["bot_id"]:
            return None
        return run, automation

    async def _settle(self, run_id: str, fields: dict) -> bool:
        """Write `fields` on the run while it is `dispatched` (a settled run stays settled)."""
        return await asyncio.to_thread(self._settle_blocking, run_id, fields)

    def _settle_blocking(self, run_id: str, fields: dict) -> bool:
        now = int(self._clock())
        with closing(db.connect(self._service.db_path)) as conn, db.transaction(conn):
            run = store.get_run(conn, run_id)
            if run is None or run["status"] != "dispatched":
                return False
            store.update_run(conn, run_id, fields, now=now)
        return True

    @staticmethod
    def _target(automation: dict) -> tuple[str, str, bool]:
        """`(runsIn, resultsTo, letBotReact)` of the automation, with the defaults of the Orca."""
        saved = automation.get("bot_target") or {}
        return saved.get("runsIn") or "new", saved.get("resultsTo") or "chat", bool(saved.get("letBotReact"))

    def _takes_note(self, automation: dict) -> bool:
        """The result of this run goes to the Home Chat as a note (`takesNote`)."""
        runs_in, results_to, react = self._target(automation)
        return results_to == "chat" and runs_in == "new" and not react

    async def _unfinished(self, run: dict, automation: dict, outcome: str, text: str | None) -> None:
        """The turn did not end well (reference L 5.2): the owner is told, the note says so when the result was a
        note, and the run fails."""
        error = texts.TURN_ENDED_UNFINISHED.format(outcome=outcome)
        bot = await asyncio.to_thread(self._bot_or_none, automation["bot_id"])
        if bot is not None:
            self._tell_owner(bot, automation, run)
            if self._takes_note(automation):
                try:
                    await self._add_note(bot, automation, run, "couldNotFinish", (text or "").strip() or error)
                except Exception:
                    logger.exception("Falha ao gravar a nota do run %s que não terminou", run["id"])
        await self._settle(run["id"], {
            "status": "dispatch_failed", "error": error, "error_code": CODE_TURN_ENDED_UNFINISHED,
            "error_params": {"outcome": outcome},
        })

    def _tell_owner(self, bot: Bot, automation: dict, run: dict) -> None:
        """`couldNotFinish` (reference L 5.3): silent for a paused or muted bot, and when the owner turned it off."""
        switches = bot.notifications
        if self._notices is None or bot.paused or switches.get("muted") or not switches.get("couldNotFinish", True):
            return
        try:
            self._notices.could_not_finish(bot.id, automation, run["session_id"] or bot.chat_session_id or "")
        except Exception:
            logger.exception("Falha ao avisar que o run %s não terminou", run["id"])

    async def _result(self, run: dict, automation: dict, text: str | None) -> None:
        """A turn that ended well: its last words are the result, kept whole in the run (reference L 2.4)."""
        snapshot = (text or "").strip() or None
        run_id = run["id"]
        runs_in, results_to, react = self._target(automation)
        if snapshot is None or quiet.is_quiet(snapshot) or results_to != "chat" or runs_in == "chat":
            await self._settle(run_id, {"status": "completed", "output_snapshot": snapshot, "error": None})
            return
        bot = await asyncio.to_thread(self._bot_or_none, automation["bot_id"])
        failure: tuple[str, str] | None = None
        try:
            if bot is None:
                raise LookupError(automation["bot_id"])
            if react:
                home = await chats.ensure_home_chat(self._service, bot)
                await self._service.run_send(
                    home, texts.RESULT_MESSAGE.format(automation=automation["name"], message=snapshot),
                    run_id=run_id, result=True,
                )
            else:
                await self._add_note(bot, automation, run, "finished", snapshot)
        except Exception:
            logger.exception("Falha ao entregar o resultado do run %s ao Home Chat", run_id)
            failure = (
                (texts.RESULT_TO_CHAT_FAILED, CODE_RESULT_TO_CHAT_FAILED) if react
                else (texts.RESULT_NOTE_FAILED, CODE_RESULT_NOTE_FAILED)
            )
        fields: dict = {"status": "completed", "output_snapshot": snapshot, "error": None}
        if failure is not None:
            fields.update(error=failure[0], error_code=failure[1])
        await self._settle(run_id, fields)

    def _bot_or_none(self, bot_id: str | None) -> Bot | None:
        with closing(db.connect(self._service.db_path)) as conn:
            return bot_store.get_bot(conn, bot_id) if bot_id else None

    async def _add_note(self, bot: Bot, automation: dict, run: dict, outcome: str, result: str) -> None:
        """The note of the run in the bot's Home Chat: saved (the agent reads it with the person's next message) and
        shown in the chat if it is open."""
        service = self._service
        home = await chats.ensure_home_chat(service, bot)
        note = {
            "automationId": automation["id"], "automationName": automation["name"], "botName": bot.name,
            "runId": run["id"], "sessionId": run["session_id"],
            "trigger": "schedule" if schedule.has_schedule(automation["dtstart"]) else "event",
            "outcome": outcome, "result": result, "at": int(self._clock()),
        }
        if note["sessionId"] is None:
            del note["sessionId"]

        def write() -> dict:
            with closing(db.connect(service.db_path)) as conn, db.transaction(conn):
                return automation_notes.save(conn, home, note, now=note["at"])

        saved = await asyncio.to_thread(write)
        try:
            service.sessions.add_automation_note(home, saved, automation_notes.old_client_text(saved))
        except Exception:
            logger.exception("Falha ao mostrar a nota do run %s no Home Chat", run["id"])


# --- Made in a chat of the bot (reference L 2.3) -------------------------------------------------------


def target_in_caller_chat(
    conn: sqlite3.Connection, bot: Bot, target: dict, caller_session_id: str | None, *,
    wait: bool, runs_in_default: bool = False,
) -> dict:
    """The target an automation made from a chat gets: when the person did not say where it runs (`runs_in_default`),
    or for a wait that has no chat chosen, an automation made in a side chat of the bot runs in that chat
    (`homeIfGone`: the Maestro chose it). Not moved: no caller, a caller that is not an open side chat of this
    bot (the Home Chat, a closed chat, another bot's), a target that already has a chat, a wait that is not in a
    chat, and a recurring run that has its own agent or a thread to answer in (they need a conversation of their
    own). `wait` is whether it is a wait (`--once`)."""
    chat_wait = wait and target.get("runsIn") == "chat" and not target.get("chat")
    if not (runs_in_default or chat_wait) or not caller_session_id or target.get("chat"):
        return target
    movable = (
        target.get("runsIn") == "chat" if wait
        else target.get("runsIn") == "new" and target.get("resultsTo") != "thread" and not target.get("agentSetup")
    )
    if not movable:
        return target
    if caller_session_id == bot.chat_session_id:
        return target
    rows = chats.chat_records(conn, bot, caller_session_id)
    if not rows or chats.is_closed(rows[0], bot):
        return target
    return {**target, "runsIn": "chat", "chat": {"sessionId": caller_session_id, "homeIfGone": True}}
