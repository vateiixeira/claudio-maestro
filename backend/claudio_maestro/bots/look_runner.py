"""The runs of the Look around of the bots (milestone 51; the Orca's `bot-look-around-runner.ts`, reference K 3, 4
and 7).

A look is a new conversation of the bot, born hidden and marked (`sessions.background = 'look'`) in the same
transaction that records its run (`bot_background_runs`), so the policy that lets it only read knows it before any
word goes. The prompt (`look_prompt`) goes out as the message of a run (`carried=False`), and the run ends with the
turn that answers it: a success closes it quietly, anything else is a failure with its code and text
(`look_texts.LOOK_FAILURES`), and the failures in a row are counted by `background_runs`.

- `tick(now)` is the minute of the scheduler. It arms a bot at its first conversation with a turn (and runs nothing
  in that tick), and launches the look that is due (`look_schedule.due_at`) of each bot that is on and not paused,
  with the bots on, and with no look going: one look per bot at a time. A look that has gone over the limit is
  stopped here as well, in case its timer was late.
- `look_now(bot_id)` is "Olhar agora": refused for the reasons of `look_texts.LOOK_NOW_REFUSALS`, it arms the bot
  and starts a look that belongs to no slot. It works with the scheduler off (`MAESTRO_AUTOMATIONS=0`): it is an
  explicit request, as "Enviar de novo" is.
- The limit is 10 minutes from the start. The look is then closed as `lookTimedOut` and its turn is stopped; 10
  seconds later it is stopped again, and 30 seconds after the limit its conversation is let go whatever the turn
  does. The bot is still looking until then.
- What a start of the app finds open is closed by `background.close_abandoned`, as interrupted; the end of the turn
  of the old process, if it comes, finds the run closed and writes nothing.
- The 10th failure in a row, of any kind, turns the Look around off (`patch_look(on=False)`) and leaves a line in the
  Home Chat. Only a turn that failed (`lookUnfinished`) tells the screens (`bots.routine_failed`), and only when no
  failure of the streak told before it, or when it is the 10th: a timeout or a start that failed never does. Failures from before the Look around was last
  turned on do not count.

The suggestions are not here: `on_look_end(conn, bot_id, session_id, ok, now)` is called inside the transaction
that closes the run (a success replaces the open suggestions of other runs), and a callback that breaks never
keeps a run open.
"""

import asyncio
import logging
import sqlite3
from collections.abc import Callable, Coroutine
from contextlib import closing
from dataclasses import dataclass, field
from typing import Any

from claudio_maestro import db
from claudio_maestro.bots import (
    background_runs,
    chats,
    items_views,
    look_prompt,
    look_schedule,
    look_texts,
    store,
)
from claudio_maestro.bots import routines_store as routines
from claudio_maestro.bots.errors import BotError
from claudio_maestro.sessions import SessionNotFoundError

logger = logging.getLogger(__name__)

# The limit of a look, from its start; how long the turn gets to end before the Stop is asked again; and when,
# counted from the limit, the conversation is let go whatever the turn does.
LIMIT_S = 10 * 60.0
STOP_GRACE_S = 10.0
GIVE_UP_S = 30.0
LIMIT_MS = int(LIMIT_S * 1000)

CODE_UNFINISHED = "lookUnfinished"
CODE_TIMED_OUT = "lookTimedOut"
CODE_COULD_NOT_START = "lookCouldNotStart"

FAILED_EVENT = "bots.routine_failed"

CLOSING = "O Maestro está encerrando."

# What the history of the prompt remembers (`lookHistory`): the listed suggestions made in the last 3 days, the
# ones the person started in the last 14 and the ones they dismissed in the last 30.
DAY_MS = 24 * 60 * 60 * 1000
OPEN_DAYS, STARTED_DAYS, DISMISSED_DAYS = 3, 14, 30

# A look that is the bot's own: refused as the Orca's `LookNowRefusal`.
_REFUSALS = ("not_found", "off", "paused", "running")


def _no_end(conn: sqlite3.Connection, bot_id: str, session_id: str, ok: bool, now: int) -> None:
    """The default `on_look_end`: the Suggestions are not wired in."""


@dataclass
class _Look:
    bot_id: str
    session_id: str
    run_id: int
    started_at: int
    took: bool = False  # the agent has the prompt
    finished: bool = False  # the run is closed
    timed_out: bool = False
    released: bool = False  # its conversation is let go
    timers: dict[str, Any] = field(default_factory=dict)

    def taken(self) -> None:
        self.took = True


@dataclass
class _Begun:
    session_id: str
    run_id: int
    prompt: str


@dataclass
class _Ended:
    """What closing a failed run found out."""

    code: str
    text: str
    streak: int
    alerted: bool


def had_conversation(conn: sqlite3.Connection, bot: store.Bot) -> bool:
    """Whether the bot has had a conversation with a turn (the Orca arms the schedule at its first one): a chat of
    its own, not a look or a tidy-up, that was touched after it was made."""
    row = conn.execute(
        "SELECT 1 FROM sessions WHERE project_id = ? AND " + db.NOT_BACKGROUND
        + " AND (first_prompt IS NOT NULL OR last_activity_at > created_at) LIMIT 1",
        (bot.project_id,),
    ).fetchone()
    return row is not None


def history(conn: sqlite3.Connection, bot_id: str, now: int) -> dict[str, list[str]]:
    """The titles the prompt remembers, the newest first: the suggestions still listed, started and dismissed."""
    return {
        "open": [
            s["title"] for s in routines.suggestions(conn, bot_id, status="open")
            if s["created_at"] >= now - OPEN_DAYS * DAY_MS
        ],
        "started": [
            s["title"] for s in routines.suggestions(conn, bot_id, status="started")
            if (s["resolved_at"] or s["created_at"]) >= now - STARTED_DAYS * DAY_MS
        ],
        "dismissed": [
            d["title"] for d in routines.dismissals(conn, bot_id) if d["at"] >= now - DISMISSED_DAYS * DAY_MS
        ],
    }


def idle_items(conn: sqlite3.Connection, bot: store.Bot, now: int) -> list[dict[str, Any]]:
    """The In progress items nothing runs for, the same ones `bot work list` and the notes of a turn call idle, as
    `look_prompt.idle_facts` takes them: at most 12, by number, each with the chat that owns it."""
    found = items_views.TurnItems(conn, bot.id, now=now).idle_items()[: look_prompt.IDLE_ROWS]
    records = {row["session_id"]: row for row in chats.chat_records(conn, bot)} if found else {}
    rows = []
    for item in found:
        chat_id = item["chat_id"]
        record = records.get(chat_id) if chat_id else None
        rows.append({
            "number": item["number"],
            "title": item["title"],
            "home": chat_id is not None and chat_id == bot.chat_session_id,
            "chat": chats.display_title(bot, chat_id, record["title"]) if record is not None else None,
            "gone": chat_id is not None and record is None,
        })
    return rows


class LookRunner:
    """The looks of the bots. `clock` is the wall clock in ms and `zone` the local zone of the schedules
    (`automations.schedule.local_zone()`); `call_later(delay_s, callback)` arms a timer (a handle with `cancel`), the
    event loop's by default, so the tests never sleep."""

    def __init__(
        self,
        service: Any,
        sessions: Any,
        clock: Callable[[], float],
        zone: str,
        *,
        on_look_end: Callable[[sqlite3.Connection, str, str, bool, int], None] = _no_end,
        call_later: Callable[[float, Callable[[], None]], Any] | None = None,
    ) -> None:
        self._service = service
        self._sessions = sessions
        self._clock = clock
        self._zone = zone
        self.on_look_end = on_look_end
        self._call_later = call_later or (lambda delay, call: asyncio.get_running_loop().call_later(delay, call))
        # The looks in flight by conversation, and the bots that have one (a look being made counts).
        self._looks: dict[str, _Look] = {}
        self._running: set[str] = set()
        self._tasks: set[asyncio.Task[Any]] = set()
        self._ticking = False
        self._closed = False
        # The error a bot's start last failed with, so one that repeats every minute is logged once.
        self._start_errors: dict[str, str] = {}

    def _now(self) -> int:
        return int(self._clock())

    def is_running(self, bot_id: str) -> bool:
        return bot_id in self._running

    def _spawn(self, coroutine: Coroutine[Any, Any, Any]) -> None:
        task = asyncio.get_running_loop().create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._done)

    def _done(self, task: asyncio.Task[Any]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logger.error("Falha num Look around", exc_info=task.exception())

    async def wait_launches(self) -> None:
        """Wait for the looks being made and for what is in flight at their ends (not for their turns)."""
        while pending := [task for task in self._tasks if not task.done()]:
            await asyncio.gather(*pending, return_exceptions=True)

    # --- The schedule ----------------------------------------------------------------------------

    async def tick(self, now: int) -> None:
        """The minute of the scheduler. One tick at a time."""
        if self._ticking or self._closed:
            return
        self._ticking = True
        try:
            self._stop_late(now)
            for bot_id in await asyncio.to_thread(self._plan, now, frozenset(self._running)):
                if bot_id not in self._running and not self._closed:
                    self._start(bot_id, scheduled=True, arm=False)
        finally:
            self._ticking = False

    def _plan(self, now: int, running: frozenset[str]) -> list[str]:
        """Blocking: arm the bots that had their first conversation and say which have a look due now."""
        due: list[str] = []
        with closing(db.connect(self._service.db_path)) as conn:
            if not store.bots_enabled(conn):
                return due
            for bot in store.list_bots(conn):
                try:
                    if not routines.look_config(bot)["on"] or bot.paused or bot.id in running:
                        continue
                    if bot.look_armed_at is None:
                        if had_conversation(conn, bot):
                            routines.arm_look(conn, bot.id, now)
                        continue  # armed, a look is not made in the same tick
                    runs = routines.background_runs(conn, bot.id, "look")
                    if look_schedule.due_at(bot, runs, now, self._zone) is not None:
                        due.append(bot.id)
                except Exception:
                    logger.exception("Falha ao conferir o Look around do bot %s", bot.id)
        return due

    def _stop_late(self, now: int) -> None:
        """The looks whose limit has passed, in case their timer did not fire."""
        for look in list(self._looks.values()):
            if not look.finished and not look.timed_out and now - look.started_at >= LIMIT_MS:
                self._spawn(self._time_out(look))

    # --- Olhar agora -----------------------------------------------------------------------------

    async def look_now(self, bot_id: str) -> None:
        """Start a look now, or refuse with `look_now_<reason>`: `not_found`, `off`, `paused` or `running`, in that
        order. It arms the bot, and no slot is taken by it."""
        if self._closed:
            raise BotError("look_now_closing", CLOSING)
        self._service.require_enabled()
        bot = await asyncio.to_thread(self._bot, bot_id)
        if self._closed:  # it closed while the bot was being read
            raise BotError("look_now_closing", CLOSING)
        if bot is None:
            reason = "not_found"
        elif not routines.look_config(bot)["on"]:
            reason = "off"
        elif bot.paused:
            reason = "paused"
        elif bot_id in self._running:
            reason = "running"
        else:
            reason = None
        if reason is not None:
            code = f"look_now_{reason}"
            raise BotError(code, look_texts.LOOK_NOW_REFUSALS[code])
        self._start(bot_id, scheduled=False, arm=True)

    def _bot(self, bot_id: str) -> store.Bot | None:
        with closing(db.connect(self._service.db_path)) as conn:
            return store.get_bot(conn, bot_id)

    # --- The launch ------------------------------------------------------------------------------

    def _start(self, bot_id: str, *, scheduled: bool, arm: bool) -> None:
        # Marked before anything is awaited: from here the bot has a look, however slow its start is.
        self._running.add(bot_id)
        self._spawn(self._launch(bot_id, scheduled, arm))

    async def _launch(self, bot_id: str, scheduled: bool, arm: bool) -> None:
        try:
            begun = await asyncio.to_thread(self._begin, bot_id, scheduled, arm, self._now())
        except BaseException as error:
            self._running.discard(bot_id)
            if not isinstance(error, asyncio.CancelledError):
                kind = f"{type(error).__name__}: {error}"
                if self._start_errors.get(bot_id) != kind:
                    self._start_errors[bot_id] = kind
                    logger.error("Falha ao começar o Look around do bot %s", bot_id, exc_info=error)
                return
            raise
        self._start_errors.pop(bot_id, None)
        if begun is None:
            self._running.discard(bot_id)
            return
        look = _Look(bot_id, begun.session_id, begun.run_id, self._now())
        self._looks[look.session_id] = look
        look.timers["limit"] = self._call_later(LIMIT_S, lambda: self._spawn(self._time_out(look)))
        try:
            await self._sessions.send(look.session_id, begun.prompt, carried=False, on_sent=look.taken)
        except asyncio.CancelledError:
            raise  # the app is closing: the next start closes the run as interrupted
        except Exception:
            logger.exception("Falha ao enviar o Look around %s", look.session_id)
            await self._finish(look, CODE_COULD_NOT_START)
            return
        if not look.took:  # the agent failed or the conversation was closing: `send` does not raise for that
            await self._finish(look, CODE_COULD_NOT_START)

    def _begin(self, bot_id: str, scheduled: bool, arm: bool, now: int) -> _Begun | None:
        """Blocking. The conversation and its run, in one transaction (the policy of the look reads the mark from
        the row), with the prompt it will be sent. `None` when the bot is no longer to look (a slot that was due
        when the tick looked)."""
        with closing(db.connect(self._service.db_path)) as conn, db.transaction(conn):
            bot = store.get_bot(conn, bot_id)
            if bot is None:
                raise BotError("bot_not_found", store.BOT_NOT_FOUND)
            config = routines.look_config(bot)
            if scheduled and (not store.bots_enabled(conn) or not config["on"] or bot.paused):
                return None
            if arm:
                routines.arm_look(conn, bot_id, now)
            prompt = look_prompt.prompt(config["focus"], history(conn, bot_id, now), self._idle(conn, bot, now))
            record = chats.create_background_session(
                self._service, conn, bot, "look", look_texts.LOOK_SESSION_TITLE
            )
            run_id = routines.begin_background_run(
                conn, bot_id, "look", record.session_id, scheduled=scheduled, now=now
            )
        return _Begun(record.session_id, run_id, prompt)

    @staticmethod
    def _idle(conn: sqlite3.Connection, bot: store.Bot, now: int) -> list[dict[str, Any]]:
        try:
            return idle_items(conn, bot, now)
        except Exception:
            logger.exception("Falha ao ler os itens ociosos do bot %s", bot.id)
            return []

    # --- The end ---------------------------------------------------------------------------------

    def on_session_event(self, envelope: dict) -> None:
        """An event of a conversation. The end of the turn of a look closes its run; so does the conversation
        going to `error` or `closed` while the turn was open. Never raises."""
        kind, session_id = envelope.get("type"), envelope.get("session_id")
        if self._closed or kind not in ("turn.result", "session.state") or not isinstance(session_id, str):
            return
        look = self._looks.get(session_id)
        if look is None:
            return
        data = envelope.get("data")
        data = data if isinstance(data, dict) else {}
        if kind == "turn.result":
            words = self._sessions.final_words(session_id) or {}
            ok = not data.get("is_error") and not words.get("interrupted")
        elif data.get("state") in ("error", "closed"):
            ok = False
        else:
            return
        try:
            self._spawn(self._turn_over(look, bool(ok)))
        except RuntimeError:
            logger.warning("Um evento da sessão %s chegou sem laço de eventos; fica para a subida", session_id)

    async def _turn_over(self, look: _Look, ok: bool) -> None:
        if look.finished:
            if look.timed_out:
                await self._release(look)  # the turn it was stopped for has ended
            return
        if ok:
            await self._finish(look, None)
        else:
            await self._finish(look, CODE_UNFINISHED if look.took else CODE_COULD_NOT_START)

    async def _finish(self, look: _Look, code: str | None, *, keep: bool = False) -> None:
        """Close the run (`code` None is a success), tell who is to be told and, unless `keep`, let the
        conversation go. Once."""
        if look.finished:
            return
        look.finished = True
        self._cancel(look, "limit")
        ended: _Ended | None = None
        try:
            ended = await asyncio.to_thread(self._end_run, look, code)
        except Exception:
            logger.exception("Falha ao fechar o Look around %s", look.session_id)
        if ended is not None:
            await self._after_failure(look, ended)
        elif code is None:
            self._service.changed()
        if not keep:
            await self._release(look, interrupt=code == CODE_COULD_NOT_START)

    def _end_run(self, look: _Look, code: str | None) -> _Ended | None:
        """Blocking. Close the run in one transaction with what the Suggestions do at its end. `None` for a
        success, and for a run that came closed (a start of the app closed it): nothing is written again."""
        with closing(db.connect(self._service.db_path)) as conn, db.transaction(conn):
            open_run = conn.execute(
                "SELECT 1 FROM bot_background_runs WHERE id = ? AND ended_at IS NULL", (look.run_id,)
            ).fetchone()
            if open_run is None:
                return None
            now = self._now()
            if code is None:
                routines.end_background_run(conn, look.run_id, now=now)
                self._notify(conn, look, True, now)
                return None
            text = look_texts.LOOK_FAILURES[code].format(minutes=LIMIT_MS // 60_000)
            bot = store.get_bot(conn, look.bot_id)
            since = routines.look_config(bot).get("since", 0) if bot is not None else 0
            before = [
                run for run in routines.background_runs(conn, look.bot_id, "look")
                if run["id"] != look.run_id and (run["started_at"] or 0) >= since
            ]
            streak = background_runs.failure_streak([{"ended_at": now, "error": text}, *before])
            alerted = code == CODE_UNFINISHED and (
                background_runs.should_alert(streak) or not background_runs.streak_alerted(before)
            )
            routines.end_background_run(
                conn, look.run_id, now=now, error=text, error_code=code, alerted=alerted
            )
            self._notify(conn, look, False, now)
            return _Ended(code, text, streak, alerted)

    def _notify(self, conn: sqlite3.Connection, look: _Look, ok: bool, now: int) -> None:
        """`on_look_end` in a savepoint: what it breaks is undone, and the run closes all the same."""
        conn.execute("SAVEPOINT look_end")
        try:
            self.on_look_end(conn, look.bot_id, look.session_id, ok, now)
        except Exception:
            logger.exception("Falha ao fechar as sugestões do Look around %s", look.session_id)
            conn.execute("ROLLBACK TO look_end")
        conn.execute("RELEASE look_end")

    async def _after_failure(self, look: _Look, ended: _Ended) -> None:
        self._service.changed()
        if ended.alerted:
            emit = getattr(self._service, "on_event", None)
            if emit is not None:
                try:
                    emit(FAILED_EVENT, {
                        "botId": look.bot_id, "kind": "look", "code": ended.code, "text": ended.text,
                    })
                except Exception:
                    logger.exception("Falha ao avisar que o Look around falhou")
        if ended.streak >= background_runs.TURN_OFF_AFTER:
            await self._turn_off(look.bot_id)

    async def _turn_off(self, bot_id: str) -> None:
        try:
            bot, _, _ = await self._service.set_look_around(bot_id, {"on": False})
        except Exception:
            logger.exception("Falha ao desligar o Look around do bot %s", bot_id)
            return
        if bot.chat_session_id:
            self._service.note_in_chat(
                bot.chat_session_id, look_texts.LOOK_TURNED_OFF.format(count=background_runs.TURN_OFF_AFTER)
            )

    async def _release(self, look: _Look, *, interrupt: bool = False) -> None:
        """Let the conversation of a look go (finished, with no process) and free its bot."""
        if look.released:
            return
        look.released = True
        for name in list(look.timers):
            self._cancel(look, name)
        self._looks.pop(look.session_id, None)
        try:
            await self._sessions.close_silently(look.session_id, interrupt=interrupt)
        except SessionNotFoundError:
            pass
        except Exception:
            logger.exception("Falha ao soltar a conversa do Look around %s", look.session_id)
        finally:
            self._running.discard(look.bot_id)

    # --- The limit -------------------------------------------------------------------------------

    async def _time_out(self, look: _Look) -> None:
        """Ten minutes: the run is closed as timed out, and the turn is stopped. It is stopped again after the
        grace, and the conversation is let go after the give up."""
        if look.finished or look.timed_out:
            return
        look.timed_out = True
        await self._finish(look, CODE_TIMED_OUT, keep=True)
        await self._stop(look)
        if look.released:
            return
        look.timers["grace"] = self._call_later(STOP_GRACE_S, lambda: self._spawn(self._stop_again(look)))
        look.timers["give_up"] = self._call_later(GIVE_UP_S, lambda: self._spawn(self._give_up(look)))

    async def _stop(self, look: _Look) -> None:
        try:
            await self._sessions.interrupt_turn(look.session_id)
        except SessionNotFoundError:
            pass
        except Exception:
            logger.exception("Falha ao parar o Look around %s", look.session_id)

    async def _stop_again(self, look: _Look) -> None:
        if not look.released:
            await self._stop(look)

    async def _give_up(self, look: _Look) -> None:
        if not look.released:
            await self._release(look, interrupt=True)

    def _cancel(self, look: _Look, name: str) -> None:
        timer = look.timers.pop(name, None)
        if timer is not None:
            timer.cancel()

    async def aclose(self) -> None:
        """Stop launching and watching. A look in flight is left as it is: the next start closes its run."""
        self._closed = True
        for look in self._looks.values():
            for name in list(look.timers):
                self._cancel(look, name)
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
