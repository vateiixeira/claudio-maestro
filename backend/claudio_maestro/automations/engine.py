"""The engine of the automations, built once per process: the pieces of the package put together the way the
controller decided (spec 4, `app.py` wiring), so `app.py` has one object to create, feed and close.

What it holds, and why one of each:

- one `BotNotices`, shared by the dispatcher, the bot runner and the routines (what the owner hears, and the card "Não começou");
- one `BotRunner` (it takes the bot service's `on_run_turn_end`, so it must exist **before** `bots.start()`) and one
  `ProjectRunner`;
- one `Recovery`, used by the scheduler at start-up (`reconcile`) and at the end of every pass (`sweep`, together with
  the project runner's);
- the `Scheduler` (it ticks only when the app runs it: `run()`), the `Dispatcher` (the launcher) and the
  `AutomationService` the runtime RPC and the API call;
- the `RoutinesRunner` of the routines of the bots (the Look around and the memory tidy-up): it rides the minute of the
  scheduler, so with `MAESTRO_AUTOMATIONS=0` nothing of it is scheduled, and only what the person asks for ("Olhar
  agora", through the API) runs.

Deleting a bot deletes its automations (`bots.before_delete`, reference G 8.5). The events of the sessions reach the
runs of projects through `on_session_event` (the bots' arrive through the bot service, as before).

Closing: the scheduler first (it stops launching), then the dispatcher, then the project runner, then the routines;
the app closes the bot service and the sessions after this.
"""

import asyncio
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from claudio_maestro.automations import schedule
from claudio_maestro.automations.bot_runs import BotNotices, BotRunner, BotWaitEnds
from claudio_maestro.automations.changes import Changes
from claudio_maestro.automations.dispatch import Dispatcher, Refusal
from claudio_maestro.automations.event_runs import EventRuns
from claudio_maestro.automations.project_runs import ProjectRunner
from claudio_maestro.automations.recovery import Recovery
from claudio_maestro.automations.scheduler import Scheduler
from claudio_maestro.automations.service import AutomationService
from claudio_maestro.bots.look_runner import LookRunner
from claudio_maestro.bots.routines import RoutinesRunner
from claudio_maestro.bots.tidy_runner import TidyRunner
from claudio_maestro.bots.tidy_slots import TidySlots

logger = logging.getLogger(__name__)


def wall_clock_ms() -> float:
    return time.time() * 1000


class AutomationEngine:
    def __init__(
        self,
        db_path: Path,
        *,
        bots: Any,
        sessions: Any,
        on_changed: Callable[[], None] | None = None,
        scheduler_on: bool = True,
        clock: Callable[[], float] = wall_clock_ms,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        # What the pieces do by themselves (a run that starts, moves or ends, a wait that goes) reaches the screens
        # through this one: a pass of the scheduler tells once, whatever it did. The service tells what the person asks
        # for at once, one event each.
        self.changes = Changes(on_changed)
        self.notices = BotNotices(bots, clock)
        self.bot_runner = BotRunner(bots, self.notices, clock, changes=self.changes)
        self.project_runner = ProjectRunner(sessions, db_path, clock=clock, changes=self.changes)
        self.dispatcher = Dispatcher(
            db_path, bot_runner=self.bot_runner, project_runner=self.project_runner, notices=self.notices, clock=clock,
            changes=self.changes,
        )
        self.recovery = Recovery(
            db_path, runner=self.bot_runner, notices=self.notices, clock=clock,
            project_recovery=self.project_runner.recover, changes=self.changes,
        )
        self.wait_ends = BotWaitEnds(bots, clock)
        self.routines = RoutinesRunner(
            LookRunner(bots, sessions, clock, schedule.local_zone(), notices=self.notices),
            TidyRunner(bots, sessions, TidySlots(), clock, schedule.local_zone(), notices=self.notices),
        )
        self.scheduler = Scheduler(
            db_path, launcher=self.dispatcher, wait_ends=self.wait_ends, clock=clock, monotonic=monotonic,
            recovery=self.recovery.reconcile, sweeper=self.sweep, refusal=self.refusal, changes=self.changes,
        )
        self.service = AutomationService(
            db_path, clock=clock, bots=bots, sessions=sessions, launch=self.scheduler.launch_detached,
            canceller=self.dispatcher, wait_ends=self.wait_ends, on_changed=on_changed,
            running=lambda: scheduler_on,
        )
        self._event_runs = EventRuns(
            db_path, clock=clock, launch=self.scheduler.launch_detached, refusal=self.refusal, changes=self.changes,
        )
        self.ready = asyncio.Event()
        self._events_on = scheduler_on
        # A bot that is deleted takes its automations along, before anything of it goes.
        bots.before_delete = self.service.delete_for_bot

    async def deliver_event(self, automation_id: str, rule_id: str, event: dict) -> bool:
        if self._events_on:
            return await self._event_runs.deliver(automation_id, rule_id, event)
        return False

    async def flush_events(self) -> None:
        if self._events_on:
            await self._event_runs.flush()

    def refusal(self, automation: dict) -> tuple[str, str] | None:
        """`(code, text)` when the automation cannot start a run now (its bot is paused or gone, its project is not
        there, ...), asked by the scheduler before it makes the row of an occurrence."""
        runner = self.bot_runner if automation["bot_id"] else self.project_runner
        try:
            runner.resolve(automation)
        except Refusal as refused:
            return refused.code, refused.message
        except Exception:
            logger.exception("[automations] could not tell whether %s can start", automation.get("id"))
        return None

    async def sweep(self, now: int) -> None:
        """The end of a pass of the scheduler: the runs nobody finished in 6 h are closed, bots' and projects', and the
        routines of the bots take their minute."""
        for sweeping in (self.recovery.sweep, self.project_runner.sweep):
            try:
                await sweeping(now)
            except Exception:
                logger.exception("[automations] the sweep of the unfinished runs failed")
        try:
            await self.routines.tick(now)
        except Exception:
            logger.exception("[automations] the routines of the bots failed in their tick")

    def on_session_event(self, envelope: dict) -> None:
        """An event of a session: the runs of projects close with the turn that carried them."""
        self.project_runner.on_session_event(envelope)

    async def run(self) -> None:
        """The loop of the scheduler, for the app to keep as a task."""
        await self.scheduler.start()
        self.ready.set()
        await self.scheduler.run()

    async def aclose(self) -> None:
        self._events_on = False
        await self.scheduler.aclose()
        await self.dispatcher.aclose()
        await self.project_runner.aclose()
        await self.routines.aclose()
