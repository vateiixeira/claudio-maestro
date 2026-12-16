"""The runs of the memory tidy-up of the bots (milestone 51; the Orca's `bot-memory-tidy-up-runner.ts` and
`-completion.ts`, reference T 3, 5, 6, 10-13 and 17).

A tidy-up is a new conversation of the bot, born hidden and marked (`sessions.background = 'tidy'`) with its run in
the same transaction, that only replies: the prompt (`tidy_prompt`) goes out as the message of the run, and the reply
is a draft that the Maestro checks (`tidy_draft`) and writes itself (`tidy_apply`). The run ends with the write, or
with the failure that stopped it (`tidy_texts.TIDY_FAILURES`), and the failures in a row are counted by
`background_runs`.

- `tick(now)` is the minute of the scheduler: a run for each bot that is on, not paused, has no chat with a turn
  going and owes a night (`tidy_schedule.owed`). `MAESTRO_AUTOMATIONS=0` stops it, not "Arrumar agora".
- A run reads the chats since the last tidy-up that applied (`tidy_through`, else `tidy_first_from`, else 24 h ago)
  and takes its slot (`tidy_slots`, two at a time on the whole machine, "now" first), then reads the memory, so what
  it works on is not stale by the time it has the slot. A scheduled run with no new chat is "checked" for the night
  and has no conversation at all.
- It applies what it read only if the bot is still the same as when it began (it exists, is not paused and no chat
  has a turn going); the file of the memory is read again by `tidy_apply`, under its lock, and a chat's newer
  change wins.
- A run that applied moves `tidy_through` to when its chats were read, forgets `tidy_first_from` and, when it
  changed something, becomes `tidy_last` and leaves a line in the Home Chat. A run that failed moves nothing: the same
  chats are read again, with the new ones.
- The limit is 10 minutes from the start of the conversation, as the Look around's (a Stop, again after 10 seconds,
  and the conversation is let go 30 seconds after the limit); applying has 60 seconds, and an apply that goes over is
  settled when it ends (`_settle_late`).
- The 10th failure in a row turns the tidy-up off and leaves a line in the Home Chat. Only a turn that failed
  (`tidyUpUnfinished`) tells the owner (`notices.routine_failed`), under the same rules as the look's.
"""

import asyncio
import json
import logging
import sqlite3
import uuid
from collections.abc import Callable, Coroutine
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from claudio_maestro import db
from claudio_maestro.automations.schedule import local_zone
from claudio_maestro.bots import (
    background_runs,
    chats,
    memory,
    store,
    tidy_apply,
    tidy_draft,
    tidy_prompt,
    tidy_reads,
    tidy_schedule,
    tidy_texts,
)
from claudio_maestro.bots import routines_store as routines
from claudio_maestro.bots.errors import BotError
from claudio_maestro.bots.tidy_draft import TidyRefusal
from claudio_maestro.bots.tidy_slots import SlotsClosed, TidySlots
from claudio_maestro.sessions import SessionNotFoundError

logger = logging.getLogger(__name__)

# The limit of a run, from the start of its conversation; how long the turn gets to end before the Stop is asked
# again; and when, counted from the limit, the conversation is let go whatever the turn does.
LIMIT_S = 10 * 60.0
STOP_GRACE_S = 10.0
GIVE_UP_S = 30.0
# How long the app closing waits for a write that is in the middle (it has 60 seconds of its own, `tidy_apply`).
CLOSE_WAIT_S = 20.0
LIMIT_MS = int(LIMIT_S * 1000)
# Where the first run begins reading when nothing says: a day back.
FIRST_LOOKBACK_MS = 24 * 3_600_000

CODE_UNFINISHED = "tidyUpUnfinished"
CODE_TIMED_OUT = "tidyUpTimedOut"
CODE_COULD_NOT_START = "tidyUpCouldNotStart"
CODE_UNREAD_CHATS = "tidyUpUnreadChats"
CODE_NO_DRAFT = "tidyUpNoDraft"
CODE_NOT_APPLIED = "tidyUpNotApplied"

NOTE_PRESENTATION = "tidy-up"

CLOSING = "O Maestro está encerrando."


@dataclass
class _Run:
    bot_id: str
    session_id: str
    run_id: int
    started_at: int
    read_at: int
    chats: int
    memory_read: str
    took: bool = False  # the agent has the prompt
    finished: bool = False  # the run is closed
    timed_out: bool = False
    released: bool = False  # its conversation is let go
    timers: dict[str, Any] = field(default_factory=dict)

    def taken(self) -> None:
        self.took = True


class _PrepTimedOut(Exception):
    """The reads that come before a run did not come back within its limit."""


@dataclass
class _Begun:
    session_id: str
    run_id: int
    prompt: str
    memory_read: str


@dataclass
class _Ended:
    """What closing a run found out."""

    code: str | None
    text: str
    streak: int = 0
    alerted: bool = False
    changes: int = 0
    chat_id: str | None = None


def note_tidied(sessions: Any, chat_id: str, bot_id: str, changes: int) -> None:
    """The line a tidy-up that changed something leaves in the Home Chat: kept with the conversation and shown in
    the live one. Never raises."""
    line = tidy_texts.TIDY_NOTE_ONE if changes == 1 else tidy_texts.TIDY_NOTE.format(count=changes)
    card = {"presentation": NOTE_PRESENTATION, "tidyUp": {"botId": bot_id, "changes": changes}}
    try:
        sessions.add_automation_card(chat_id, f"{NOTE_PRESENTATION}:{uuid.uuid4().hex}", card, line)
    except Exception:
        logger.exception("Falha ao mostrar a linha da Arrumação no Home Chat do bot %s", bot_id)


def _local_day(now: int, zone: str) -> str:
    try:
        tz = ZoneInfo(zone or local_zone())
    except (ValueError, OSError, KeyError):
        tz = ZoneInfo("UTC")
    return datetime.fromtimestamp(now / 1000, tz).date().isoformat()


class TidyRunner:
    """The tidy-ups of the bots. `clock` is the wall clock in ms and `zone` the local zone of the schedule;
    `call_later(delay_s, callback)` arms a timer (a handle with `cancel`), the event loop's by default, so the tests
    never sleep. `slots` is the queue between the bots (`tidy_slots.TidySlots`)."""

    def __init__(
        self,
        service: Any,
        sessions: Any,
        slots: TidySlots,
        clock: Callable[[], float],
        zone: str,
        *,
        call_later: Callable[[float, Callable[[], None]], Any] | None = None,
        notices: Any | None = None,
    ) -> None:
        self._service = service
        self._notices = notices
        self._sessions = sessions
        self.slots = slots
        self._clock = clock
        self._zone = zone
        self._call_later = call_later or (lambda delay, call: asyncio.get_running_loop().call_later(delay, call))
        # The runs in flight by conversation; the bots whose run is one the person asked for ("Arrumar agora", or a
        # scheduled one promoted to it). A bot is a runner's while the queue holds its place.
        self._runs: dict[str, _Run] = {}
        self._asked_now: set[str] = set()
        self._tasks: set[asyncio.Task[Any]] = set()
        self._protected: set[asyncio.Future[Any]] = set()  # the writes the app closing waits for
        self._ticking = False
        self._closed = False
        self._logged: dict[str, str] = {}

    def _now(self) -> int:
        return int(self._clock())

    def is_running(self, bot_id: str) -> bool:
        return self.slots.holds(bot_id)

    def _spawn(self, coroutine: Coroutine[Any, Any, Any]) -> None:
        if self._closed:  # nothing new is begun once the app is closing
            coroutine.close()
            return
        task = asyncio.get_running_loop().create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._done)

    def _done(self, task: asyncio.Task[Any]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logger.error("Falha numa Arrumação da memória", exc_info=task.exception())

    async def wait_launches(self) -> None:
        """Wait for the runs being made and for what is in flight at their ends (not for their turns)."""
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
            for bot_id in await asyncio.to_thread(self._plan, now):
                if not self._closed and self.slots.hold(bot_id):  # taken before anything is awaited
                    self._spawn(self._run(bot_id))
        finally:
            self._ticking = False

    def _plan(self, now: int) -> list[str]:
        """Blocking: the bots that owe a night now."""
        due: list[str] = []
        with closing(db.connect(self._service.db_path)) as conn:
            if not store.bots_enabled(conn):
                return due
            for bot in store.list_bots(conn):
                try:
                    if self.slots.holds(bot.id) or bot.paused or not routines.tidy_config(bot)["on"]:
                        continue
                    runs = routines.background_runs(conn, bot.id, "tidy")
                    if tidy_schedule.owed(bot, bot, runs, now, self._zone) and not self._chat_turn_going(conn, bot):
                        due.append(bot.id)
                except Exception:
                    logger.exception("Falha ao conferir a Arrumação do bot %s", bot.id)
        return due

    def _chat_turn_going(self, conn: sqlite3.Connection, bot: store.Bot) -> bool:
        """Whether a chat of the bot has a turn going, a live one: a chat that a start of the app left with
        `turn_open` (closed or in error, or not in memory) is "Interrompida" and holds nothing. A Look around or a
        tidy-up is no chat."""
        rows = conn.execute(
            "SELECT session_id FROM sessions WHERE project_id = ? AND " + db.NOT_BACKGROUND + " AND turn_open = 1",
            (bot.project_id,),
        ).fetchall()
        return any(self._sessions.turn_live(row["session_id"]) for row in rows)

    def _stop_late(self, now: int) -> None:
        """The runs whose limit has passed, in case their timer did not fire."""
        for run in list(self._runs.values()):
            if not run.finished and not run.timed_out and now - run.started_at >= LIMIT_MS:
                self._spawn(self._time_out(run))

    # --- Arrumar agora ---------------------------------------------------------------------------

    async def tidy_now(self, bot_id: str) -> None:
        """Start a run now, or refuse with `tidy_now_<reason>`: `not_found`, `paused`, `running` or `busy`, in that
        order. It runs on whatever chats are new, even none, and goes ahead of the scheduled runs. A scheduled run
        that is only waiting for a slot becomes this one."""
        if self._closed:
            raise BotError("tidy_now_closing", CLOSING)
        self._service.require_enabled()
        bot, busy = await asyncio.to_thread(self._facts, bot_id)
        if self._closed:  # it closed while the bot was being read
            raise BotError("tidy_now_closing", CLOSING)
        waiting = self.slots.waiting(bot_id)
        if bot is None:
            reason = "not_found"
        elif bot.paused:
            reason = "paused"
        elif self.slots.holds(bot_id) and not waiting:
            reason = "running"
        elif busy:
            reason = "busy"
        else:
            reason = None
        if reason is not None:
            code = f"tidy_now_{reason}"
            raise BotError(code, tidy_texts.TIDY_NOW_REFUSALS[code])
        self._asked_now.add(bot_id)
        if waiting:
            self.slots.promote(bot_id)
            self._service.changed()  # the screen sees it running
        elif self.slots.hold(bot_id):
            self._spawn(self._run(bot_id))
            self._service.changed()
        else:  # not reached: nothing is awaited since the check above
            self._asked_now.discard(bot_id)
            raise BotError("tidy_now_running", tidy_texts.TIDY_NOW_REFUSALS["tidy_now_running"])

    def _facts(self, bot_id: str) -> tuple[store.Bot | None, bool]:
        with closing(db.connect(self._service.db_path)) as conn:
            bot = store.get_bot(conn, bot_id)
            return bot, bot is not None and self._chat_turn_going(conn, bot)

    # --- The run ---------------------------------------------------------------------------------

    def _free(self, bot_id: str) -> None:
        self._asked_now.discard(bot_id)
        self.slots.release(bot_id)

    async def _run(self, bot_id: str) -> None:
        """One run, from reading the chats to sending the prompt. The place of the bot in the queue is held by whoever
        spawned it, and is given back here unless the conversation took over (its release gives it back)."""
        begun: tuple[_Run, str] | None = None
        try:
            begun = await self._begin(bot_id)
        except SlotsClosed:
            pass
        except asyncio.CancelledError:
            self._free(bot_id)
            raise
        except Exception as error:
            kind = f"{type(error).__name__}: {error}"
            if self._logged.get(bot_id) != kind:
                self._logged[bot_id] = kind
                logger.error("Falha ao começar a Arrumação do bot %s", bot_id, exc_info=error)
        if begun is None:
            self._free(bot_id)
            return
        run, prompt = begun
        self._logged.pop(bot_id, None)
        self._runs[run.session_id] = run
        self._service.changed()
        run.timers["limit"] = self._call_later(LIMIT_S, lambda: self._spawn(self._time_out(run)))
        try:
            await self._sessions.send(run.session_id, prompt, carried=False, on_sent=run.taken)
        except asyncio.CancelledError:
            raise  # the app is closing: the next start closes the run as interrupted
        except Exception:
            logger.exception("Falha ao enviar a Arrumação %s", run.session_id)
            await self._finish(run, CODE_COULD_NOT_START)
            return
        if not run.took:  # the agent failed or the conversation was closing: `send` does not raise for that
            await self._finish(run, CODE_COULD_NOT_START)

    async def _begin(self, bot_id: str) -> tuple[_Run, str] | None:
        """What comes before the conversation: the chats, the slot, the memory, and the conversation with its run
        in one transaction, with the prompt to send. None when there is to be no run (no chat for the night, a bot
        that is not the same). The reads are under the limit of the run (not the wait for the slot): one that does
        not come back fails the run, so it never holds a slot and the bot for good."""
        try:
            first = await self._bounded(self._read_first(bot_id))
        except _PrepTimedOut:
            await self._after_failure(bot_id, await asyncio.to_thread(self._unstarted, bot_id, CODE_TIMED_OUT))
            return None
        if first is None:
            return None
        bot, read_from, read_at, found = first
        if found is None:  # the chats could not be read: the watermark stays
            if self._asked(bot_id):
                await self._after_failure(bot_id, await asyncio.to_thread(self._unstarted, bot_id, CODE_UNREAD_CHATS))
            return None
        text, count = found
        if count == 0 and not self._asked(bot_id):
            await asyncio.to_thread(self._checked, bot_id, read_at)
            return None
        await self.slots.acquire(bot_id, now=self._asked(bot_id))
        # The memory is read with the slot in hand, so a long wait never works from an old copy; a run the person
        # asked for that waited reads the chats again, so what was said meanwhile is in it.
        if self._asked(bot_id) and self._now() > read_at:
            try:
                again = await self._bounded(self._read_again(bot, read_from))
            except _PrepTimedOut:
                await self._after_failure(bot_id, await asyncio.to_thread(self._unstarted, bot_id, CODE_TIMED_OUT))
                return None
            read_at, found = again
            if found is None:
                await self._after_failure(bot_id, await asyncio.to_thread(self._unstarted, bot_id, CODE_UNREAD_CHATS))
                return None
            text, count = found
        begun = await asyncio.to_thread(self._start, bot_id, self._asked(bot_id), read_at, count, text)
        if begun is None or self._closed:
            return None
        run = _Run(bot_id, begun.session_id, begun.run_id, self._now(), read_at, count, begun.memory_read)
        return run, begun.prompt

    async def _read_first(self, bot_id: str) -> tuple[store.Bot, int, int, tuple[str, int] | None] | None:
        """The bot, where its chats are read from, when, and the chats (None inside when they could not be read)."""
        window = await asyncio.to_thread(self._window, bot_id, self._now())
        if window is None:
            return None
        bot, read_from = window
        read_at = self._now()
        return bot, read_from, read_at, await self._read_chats(bot, read_from, read_at)

    async def _read_again(self, bot: store.Bot, read_from: int) -> tuple[int, tuple[str, int] | None]:
        read_at = self._now()
        return read_at, await self._read_chats(bot, read_from, read_at)

    async def _bounded(self, work: Coroutine[Any, Any, Any]) -> Any:
        """`work` under the limit of a run. A read in a thread cannot be stopped: it is let go, and whatever it
        brings when it comes back is not used."""
        task = asyncio.ensure_future(work)
        expired: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        timer = self._call_later(LIMIT_S, lambda: expired.done() or expired.set_result(None))
        try:
            await asyncio.wait({task, expired}, return_when=asyncio.FIRST_COMPLETED)
        except BaseException:
            task.cancel()
            raise
        finally:
            timer.cancel()
        if not task.done():
            task.cancel()
            raise _PrepTimedOut
        return task.result()

    def _window(self, bot_id: str, now: int) -> tuple[store.Bot, int] | None:
        """Blocking. The bot and where its chats are read from. Before any run applied, where the reading starts is
        kept first, so a run that fails never moves the next one's start later."""
        with closing(db.connect(self._service.db_path)) as conn, db.transaction(conn):
            bot = store.get_bot(conn, bot_id)
            if bot is None or not store.bots_enabled(conn):
                return None
            read_from = bot.tidy_through
            if read_from is None:
                read_from = bot.tidy_first_from
            if read_from is None:
                read_from = now - FIRST_LOOKBACK_MS
                routines.set_tidy_state(conn, bot_id, tidy_first_from=read_from)
            return bot, read_from

    async def _read_chats(self, bot: store.Bot, read_from: int, read_at: int) -> tuple[str, int] | None:
        def read() -> tuple[str, int]:
            with closing(db.connect(self._service.db_path)) as conn:
                return tidy_reads.chats_text(conn, self._sessions, bot, read_from, read_at)

        try:
            return await asyncio.to_thread(read)
        except Exception:
            logger.warning("A Arrumação do bot %s não conseguiu ler os chats", bot.id, exc_info=True)
            return None

    def _checked(self, bot_id: str, now: int) -> None:
        """A night with no chat to read: it is given, and no conversation is made."""
        with closing(db.connect(self._service.db_path)) as conn, db.transaction(conn):
            routines.set_tidy_state(conn, bot_id, tidy_checked_at=now)

    def _unstarted(self, bot_id: str, code: str) -> _Ended:
        """A run that could not begin (its chats could not be read, or the reading did not come back): a run with
        no conversation, closed as a failure that tells nobody."""
        now = self._now()
        with closing(db.connect(self._service.db_path)) as conn, db.transaction(conn):
            run_id = routines.begin_background_run(
                conn, bot_id, "tidy", f"tidy-unread-{uuid.uuid4().hex}", scheduled=not self._asked(bot_id), now=now
            )
            return self._close_failed(conn, bot_id, run_id, code, None, now, alerts=False)

    def _asked(self, bot_id: str) -> bool:
        return bot_id in self._asked_now

    def _start(self, bot_id: str, asked: bool, read_at: int, chats_count: int, chats_text: str) -> _Begun | None:
        """Blocking. The bot as it is after the wait and the reads, as near the start as it can be: it may be paused,
        gone, a chat may have begun a turn, or it may no longer owe the night. If it is the same, the conversation of
        the run and the run, in one transaction (the policy of the tidy-up reads the mark from the row)."""
        now = self._now()
        with closing(db.connect(self._service.db_path)) as conn, db.transaction(conn):
            bot = store.get_bot(conn, bot_id)
            if bot is None or not store.bots_enabled(conn) or bot.paused or self._chat_turn_going(conn, bot):
                return None
            if not asked:
                runs = routines.background_runs(conn, bot_id, "tidy")
                if not tidy_schedule.owed(bot, bot, runs, now, self._zone):
                    return None
            files = tidy_reads.memory_files(self._service.home_of(bot))
            prompt = tidy_prompt.prompt(_local_day(now, self._zone), files, chats_text)
            record = chats.create_background_session(self._service, conn, bot, "tidy", tidy_texts.TIDY_SESSION_TITLE)
            run_id = routines.begin_background_run(
                conn, bot_id, "tidy", record.session_id, scheduled=not asked, now=now
            )
        return _Begun(record.session_id, run_id, prompt, files["index"])

    # --- The end ---------------------------------------------------------------------------------

    def on_session_event(self, envelope: dict) -> None:
        """An event of a conversation. The end of the turn of a run closes it (after the reply is applied); so does
        the conversation going to `error` or `closed` while the turn was open. Never raises."""
        kind, session_id = envelope.get("type"), envelope.get("session_id")
        if self._closed or kind not in ("turn.result", "session.state") or not isinstance(session_id, str):
            return
        run = self._runs.get(session_id)
        if run is None:
            return
        data = envelope.get("data")
        data = data if isinstance(data, dict) else {}
        reply: str | None = None
        if kind == "turn.result":
            words = self._sessions.final_words(session_id) or {}
            ok = not data.get("is_error") and not words.get("interrupted")
            reply = words.get("text") if isinstance(words.get("text"), str) else None
        elif data.get("state") in ("error", "closed"):
            ok = False
        else:
            return
        try:
            self._spawn(self._turn_over(run, bool(ok), reply))
        except RuntimeError:
            logger.warning("Um evento da sessão %s chegou sem laço de eventos; fica para a subida", session_id)

    async def _turn_over(self, run: _Run, ok: bool, reply: str | None) -> None:
        if run.finished:
            if run.timed_out:
                await self._release(run)  # the turn it was stopped for has ended
            return
        if not ok:
            await self._finish(run, CODE_UNFINISHED if run.took else CODE_COULD_NOT_START)
        else:
            await self._conclude(run, reply)

    async def _conclude(self, run: _Run, reply: str | None) -> None:
        """The turn ended with a reply: the draft, its checks, and the write."""
        if not await asyncio.to_thread(self._is_open, run):
            # A start of the app closed the run: nothing is written for it, and its conversation is let go.
            await self._finish(run, CODE_UNFINISHED)
            return
        draft = tidy_draft.parse(reply or "")
        if draft is None:
            await self._finish(run, CODE_NO_DRAFT)
            return
        plan = tidy_draft.check(draft, run.memory_read)
        if isinstance(plan, TidyRefusal):
            await self._finish(run, plan.code, text=plan.text)
            return
        bot = await asyncio.to_thread(self._bot, run.bot_id)
        if bot is None:
            await self._finish(run, CODE_NOT_APPLIED)
            return
        if run.finished:  # closed while the reads above were going (the limit): nothing is written for it
            return
        # The write and the closing of the run are one piece the app closing does not cut in two: a write that went
        # through is never left as an unfinished run with no `tidy_last` (`aclose` waits for it).
        work = asyncio.ensure_future(self._apply_and_close(run, plan, bot))
        self._protected.add(work)
        work.add_done_callback(self._protected.discard)
        await asyncio.shield(work)

    async def _apply_and_close(self, run: _Run, plan: tidy_draft.Plan, bot: store.Bot) -> None:
        loop = asyncio.get_running_loop()
        applying = asyncio.ensure_future(asyncio.to_thread(
            tidy_apply.apply, self._service, bot, plan, run.memory_read, self._now(), zone=self._zone
        ))
        expired: asyncio.Future[None] = loop.create_future()
        timer = self._call_later(
            tidy_apply.APPLY_LIMIT_S, lambda: expired.done() or expired.set_result(None)
        )
        try:
            await asyncio.wait({applying, expired}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            timer.cancel()
        if not applying.done() or run.finished:
            # It cannot be stopped: the run ends as timed out (it already did, when it was the limit of the whole
            # run that came first), and what the write does is settled when it ends.
            applying.add_done_callback(lambda done: self._spawn(self._settle_late(run, done)))
            await self._finish(run, CODE_TIMED_OUT)
            return
        try:
            outcome = applying.result()
        except Exception:
            logger.exception("Falha ao gravar a Arrumação %s", run.session_id)
            outcome = TidyRefusal(CODE_NOT_APPLIED, tidy_texts.TIDY_FAILURES[CODE_NOT_APPLIED])
        if isinstance(outcome, TidyRefusal):
            await self._finish(run, outcome.code, text=outcome.text)
        else:
            await self._finish(run, None, applied=outcome)

    def _is_open(self, run: _Run) -> bool:
        with closing(db.connect(self._service.db_path)) as conn:
            return conn.execute(
                "SELECT 1 FROM bot_background_runs WHERE id = ? AND ended_at IS NULL", (run.run_id,)
            ).fetchone() is not None

    def _bot(self, bot_id: str) -> store.Bot | None:
        with closing(db.connect(self._service.db_path)) as conn:
            return store.get_bot(conn, bot_id)

    async def _finish(
        self,
        run: _Run,
        code: str | None,
        *,
        text: str | None = None,
        applied: tidy_apply.Applied | None = None,
        keep: bool = False,
    ) -> None:
        """Close the run (`code` None is a success, with what `applied` did), tell who is to be told and, unless
        `keep`, let the conversation go. Once."""
        if run.finished:
            return
        run.finished = True
        self._cancel(run, "limit")
        ended: _Ended | None = None
        for attempt in (1, 2):  # a closing that failed is tried once more
            try:
                ended = await asyncio.to_thread(self._end_run, run, code, text, applied)
                break
            except Exception:
                logger.exception("Falha ao fechar a Arrumação %s (tentativa %d)", run.session_id, attempt)
        else:
            await asyncio.to_thread(self._end_run_bare, run)
        if ended is not None and ended.code is not None:
            await self._after_failure(run.bot_id, ended)
        elif ended is not None:
            self._service.changed()
            self._note_tidied(run, ended)
        if not keep:
            await self._release(run, interrupt=code == CODE_COULD_NOT_START)

    def _end_run(
        self, run: _Run, code: str | None, text: str | None, applied: tidy_apply.Applied | None
    ) -> _Ended | None:
        """Blocking. Close the run in one transaction with the state the schedule keeps. `None` for a run that came
        closed (a start of the app closed it): nothing is written again."""
        with closing(db.connect(self._service.db_path)) as conn, db.transaction(conn):
            open_run = conn.execute(
                "SELECT 1 FROM bot_background_runs WHERE id = ? AND ended_at IS NULL", (run.run_id,)
            ).fetchone()
            if open_run is None:
                return None
            now = self._now()
            if code is None:
                return self._close_applied(conn, run, applied, now)
            return self._close_failed(conn, run.bot_id, run.run_id, code, text, now, chats=run.chats, read_at=run.read_at)

    def _end_run_bare(self, run: _Run) -> None:
        """Blocking. The last resort when the closing keeps failing: only the end of the run, so it is not left
        open (`running`) until the next start. Never raises."""
        try:
            with closing(db.connect(self._service.db_path)) as conn, db.transaction(conn):
                conn.execute(
                    "UPDATE bot_background_runs SET ended_at = ? WHERE id = ? AND ended_at IS NULL",
                    (self._now(), run.run_id),
                )
        except Exception:
            logger.exception("Falha ao fechar a Arrumação %s, nem pelo mínimo", run.session_id)

    def _close_applied(
        self, conn: sqlite3.Connection, run: _Run, applied: tidy_apply.Applied | None, now: int,
        *, superseded: bool = False,
    ) -> _Ended:
        """A run that applied: the chats it read are behind it, and what it changed is `tidy_last`. A `superseded`
        one (a newer run applied while it was late) is closed and nothing else moves back."""
        routines.end_background_run(conn, run.run_id, now=now, chats=run.chats, read_at=run.read_at)
        if superseded:
            return _Ended(None, "")
        state: dict[str, Any] = {"tidy_through": run.read_at, "tidy_first_from": None}
        changes = tidy_draft.change_count(applied.summary) if applied is not None else 0
        if applied is not None and changes > 0:
            state["tidy_last"] = {
                "at": now, "tookMs": now - run.started_at, "chats": run.chats, "rowId": applied.row_id,
                **applied.summary,
            }
        routines.set_tidy_state(conn, run.bot_id, **state)
        bot = store.get_bot(conn, run.bot_id)
        return _Ended(None, "", changes=changes, chat_id=bot.chat_session_id if bot is not None else None)

    def _close_failed(
        self,
        conn: sqlite3.Connection,
        bot_id: str,
        run_id: int,
        code: str,
        text: str | None,
        now: int,
        *,
        alerts: bool = True,
        **extra: Any,
    ) -> _Ended:
        """A run that failed: its code and text, and whether the owner is told. Only a turn that failed tells, and
        only the first failure of the streak that told, or the one that turns the routine off."""
        text = text or tidy_texts.TIDY_FAILURES[code].format(minutes=LIMIT_MS // 60_000, max=memory.CAP)
        bot = store.get_bot(conn, bot_id)
        since = routines.tidy_config(bot).get("since", 0) if bot is not None else 0
        before = [
            run for run in routines.background_runs(conn, bot_id, "tidy")
            if run["id"] != run_id and (run["started_at"] or 0) >= since
        ]
        streak = background_runs.failure_streak([{"ended_at": now, "error": text}, *before])
        alerted = alerts and code == CODE_UNFINISHED and (
            background_runs.should_alert(streak) or not background_runs.streak_alerted(before)
        )
        routines.end_background_run(
            conn, run_id, now=now, error=text, error_code=code, alerted=alerted, **extra
        )
        return _Ended(code, text, streak, alerted)

    def _note_tidied(self, run: _Run, ended: _Ended) -> None:
        """The line a tidy-up that changed something leaves in the Home Chat (no turn, no notification)."""
        if ended.changes <= 0 or not ended.chat_id:
            return
        note_tidied(self._sessions, ended.chat_id, run.bot_id, ended.changes)

    async def _after_failure(self, bot_id: str, ended: _Ended) -> None:
        self._service.changed()
        if ended.alerted and self._notices is not None:
            try:
                self._notices.routine_failed(bot_id, "tidy", ended.text)
            except Exception:
                logger.exception("Falha ao avisar que a Arrumação falhou")
        if ended.streak >= background_runs.TURN_OFF_AFTER:
            await self._turn_off(bot_id, ended.text)

    async def _turn_off(self, bot_id: str, error: str) -> None:
        try:
            bot = await self._service.update(bot_id, {"tidy_up": {"on": False}})
        except Exception:
            logger.exception("Falha ao desligar a Arrumação do bot %s", bot_id)
            return
        if bot.chat_session_id:
            self._service.note_in_chat(
                bot.chat_session_id,
                tidy_texts.TIDY_TURNED_OFF.format(count=background_runs.TURN_OFF_AFTER, error=error),
            )

    async def _settle_late(self, run: _Run, applying: "asyncio.Future[Any]") -> None:
        """An apply that went over its 60 seconds has ended: the run was closed as timed out, and if the write did
        happen the run is what it would have been, the chats it read behind it."""
        try:
            outcome = applying.result()
        except BaseException:
            return
        if not isinstance(outcome, tidy_apply.Applied):
            return
        try:
            ended = await asyncio.to_thread(self._reconcile, run, outcome)
        except Exception:
            logger.exception("Falha ao acertar a Arrumação atrasada %s", run.session_id)
            return
        if ended is not None:
            self._service.changed()
            self._note_tidied(run, ended)

    def _reconcile(self, run: _Run, applied: tidy_apply.Applied) -> _Ended | None:
        with closing(db.connect(self._service.db_path)) as conn, db.transaction(conn):
            if conn.execute("SELECT 1 FROM bot_background_runs WHERE id = ?", (run.run_id,)).fetchone() is None:
                return None
            bot = store.get_bot(conn, run.bot_id)
            newer = bot is not None and (bot.tidy_through or 0) >= run.read_at
            return self._close_applied(conn, run, applied, self._now(), superseded=newer)

    async def _release(self, run: _Run, *, interrupt: bool = False) -> None:
        """Let the conversation of a run go (finished, with no process) and free its bot."""
        if run.released:
            return
        run.released = True
        for name in list(run.timers):
            self._cancel(run, name)
        self._runs.pop(run.session_id, None)
        try:
            await self._sessions.close_silently(run.session_id, interrupt=interrupt)
        except SessionNotFoundError:
            pass
        except Exception:
            logger.exception("Falha ao soltar a conversa da Arrumação %s", run.session_id)
        finally:
            self._free(run.bot_id)

    # --- The limit -------------------------------------------------------------------------------

    async def _time_out(self, run: _Run) -> None:
        """Ten minutes: the run is closed as timed out, and the turn is stopped. It is stopped again after the
        grace, and the conversation is let go after the give up."""
        if run.finished or run.timed_out:
            return
        run.timed_out = True
        await self._finish(run, CODE_TIMED_OUT, keep=True)
        await self._stop(run)
        if run.released:
            return
        run.timers["grace"] = self._call_later(STOP_GRACE_S, lambda: self._spawn(self._stop_again(run)))
        run.timers["give_up"] = self._call_later(GIVE_UP_S, lambda: self._spawn(self._give_up(run)))

    async def _stop(self, run: _Run) -> None:
        try:
            await self._sessions.interrupt_turn(run.session_id)
        except SessionNotFoundError:
            pass
        except Exception:
            logger.exception("Falha ao parar a Arrumação %s", run.session_id)

    async def _stop_again(self, run: _Run) -> None:
        if not run.released:
            await self._stop(run)

    async def _give_up(self, run: _Run) -> None:
        if not run.released:
            await self._release(run, interrupt=True)

    def _cancel(self, run: _Run, name: str) -> None:
        timer = run.timers.pop(name, None)
        if timer is not None:
            timer.cancel()

    async def aclose(self) -> None:
        """Stop launching and watching. A run in flight is left as it is: the next start closes it. A write in the
        middle is waited for, up to `CLOSE_WAIT_S`, and closes its run."""
        self._closed = True
        self.slots.close()
        for run in self._runs.values():
            for name in list(run.timers):
                self._cancel(run, name)
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self._protected:  # a write in the middle goes on to its end, within a limit
            await asyncio.wait(set(self._protected), timeout=CLOSE_WAIT_S)

    # --- What the screens read -------------------------------------------------------------------

    async def view(self, bot_id: str) -> dict[str, Any]:
        """The tidy-up of a bot as the screen reads it: `{setting: {on, every}, last, running, turnedOff,
        turnedOffFailure?, error, failure?}`. `last` is the summary of the last run that changed something, with
        whether it was undone; `running` is a run that is going or the one the person asked for, waiting for a
        slot; `turnedOff` is the last error once it turned itself off."""
        self._service.require_enabled()
        asked = bot_id in self._asked_now and self.slots.holds(bot_id)
        return await asyncio.to_thread(self._view, bot_id, asked)

    def _view(self, bot_id: str, asked: bool) -> dict[str, Any]:
        with closing(db.connect(self._service.db_path)) as conn:
            bot = store.get_bot(conn, bot_id)
            if bot is None:
                raise BotError("bot_not_found", store.BOT_NOT_FOUND)
            config = routines.tidy_config(bot)
            runs = routines.background_runs(conn, bot_id, "tidy")
            last_run = runs[0] if runs else None
            last = _last_of(bot)
            undone = False
            if last is not None and last.get("rowId") is not None:
                row = conn.execute(
                    "SELECT undone_at FROM bot_memory_history WHERE id = ? AND bot_id = ?", (last["rowId"], bot_id)
                ).fetchone()
                undone = row is not None and row["undone_at"] is not None
            since = config.get("since", 0)
            streak_runs = [run for run in runs if (run["started_at"] or 0) >= since]
            ended = last_run is not None and last_run["ended_at"] is not None
            error = last_run["error"] if ended else None
            turned_off = None
            if not config["on"] and background_runs.failure_streak(streak_runs) >= background_runs.TURN_OFF_AFTER:
                turned_off = next((run["error"] for run in streak_runs if run["ended_at"] is not None), None)
            view: dict[str, Any] = {
                "setting": {"on": config["on"], "every": config["every"]},
                "last": {**last, "undone": undone} if last is not None else None,
                "running": (last_run is not None and not ended) or asked,
                "turnedOff": turned_off,
                "error": error,
            }
            if turned_off:
                view["turnedOffFailure"] = next(run["error_code"] for run in streak_runs if run["ended_at"] is not None)
            if error:
                view["failure"] = last_run["error_code"]
            return view

    async def undo(self, bot_id: str, row_id: int) -> dict[str, Any]:
        """Undo the last tidy-up: all of its MEMORY.md changes or none (the topic files and the archive stay).
        `tidy_up_stale` when `row_id` is not the row of the last one (a newer tidy-up took its place). As the Orca
        answers, a row that was undone already, or whose lines were changed after it, is a success with
        `undone: false` (and `message` with why, for the second), never an error."""
        self._service.require_enabled()
        outcome = await asyncio.to_thread(self._undo_locked, bot_id, row_id)
        if outcome == "undone":
            self._service.changed()
        answer: dict[str, Any] = {"undone": outcome == "undone", "tidyUp": await self.view(bot_id)}
        if outcome == "changed":
            answer["message"] = tidy_texts.TIDY_UNDO_CHANGED
        return answer

    def _undo_locked(self, bot_id: str, row_id: int) -> str:
        """Blocking. What the last tidy-up is, and its undo, under the memory lock of the bot: a new tidy-up does
        not come in between. `undone`, `already` or `changed`."""
        with self._service.memory_lock(bot_id):
            bot = self._bot(bot_id)
            if bot is None:
                raise BotError("bot_not_found", store.BOT_NOT_FOUND)
            last = _last_of(bot)
            if last is None or last.get("rowId") is None or last["rowId"] != row_id:
                raise BotError("tidy_up_stale", tidy_texts.TIDY_UNDO_STALE)
            with closing(db.connect(self._service.db_path)) as conn:
                row = conn.execute(
                    "SELECT undone_at FROM bot_memory_history WHERE id = ? AND bot_id = ?", (row_id, bot_id)
                ).fetchone()
            if row is not None and row["undone_at"] is not None:
                return "already"
            try:
                self._service.person_undo(bot_id, row_id, lock_held=True)
            except BotError as error:
                if error.code == "bot_memory_undo_stale":
                    return "changed"
                raise
            return "undone"


def _last_of(bot: store.Bot) -> dict[str, Any] | None:
    if not bot.tidy_last:
        return None
    try:
        last = json.loads(bot.tidy_last)
    except ValueError:
        return None
    return last if isinstance(last, dict) else None
