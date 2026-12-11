"""The run of an automation of a bot: where it goes and how the prompt gets there.

Ported from the Orca's `bot-run-target.ts`, `bot-automation-launch.ts`, `bot-automation-sessions.ts` and
`runs-in-caller-chat.ts` (reference L 1.2 to 1.4, 2.3 and 3). The `BotRunner` is the `Runner` of the bots for the
`Dispatcher`: it resolves the target (a `Refusal` is a skip before the run starts), picks the chat the prompt
goes to and hands it to `BotService.run_send`, which queues it like a message of the person (a run never
joins a turn in progress). The delivery of the result, the watch of the turn and the notes are task 8's.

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
from contextlib import closing
from datetime import UTC, datetime
from typing import Any

from claudio_maestro import db
from claudio_maestro.automations import texts
from claudio_maestro.automations.dispatch import (
    Gate,
    LaunchWithdrawn,
    Refusal,
    Sent,
    Target,
)
from claudio_maestro.bots import chats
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
    """The `Runner` of the automations of the bots."""

    def __init__(self, service: BotService) -> None:
        self._service = service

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
