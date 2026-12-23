"""What a start of the backend finds of the runs the last process left, and the sweep of the runs nobody finished.

Ported from the Orca's `runtime-automation-service.ts` and `automation-restart-catch-up.ts` (reference G 6.5, L 5.5),
with the one thing SPEC 3, decision 11 adds: a turn that ended while the backend was away gets its result delivered.

`Recovery.reconcile` is the `recovery` of the scheduler: it runs once, before the catch-up of the `pending` rows
(which is the scheduler's own: the newest scheduled row of each automation is relaunched inside its grace, every
other `pending` row, a Run now included, is failed with `STRANDED_BEFORE_LAUNCH`). It deals with the rows that had
already left `pending`. What the last process left of a run is read directly (no waiting for a turn to end): a row
of `bot_turns` or of the queue, with the run's id, is the receipt that its prompt went (as `_left_of_the_turn`).

- `dispatching` (the backend stopped while the run started; `Dispatcher.aclose` writes nothing):
  - with a receipt, the prompt went: it is `dispatched` now, and watched as any run is;
  - without one, `dispatch_failed` with `STRANDED_BEFORE_STARTED`, and the owner hears it did not start (a notice;
    no card: nothing failed in a send, and "Enviar de novo" would duplicate a prompt that may be on its way).
- `dispatched`, a project's: left to `project_recovery` (the project runs of task 9), or ignored.
- `dispatched`, a bot's, by what the last process left of its turn:
  - the result was already on its way to the Home Chat (the run carries it), or its note is already written: closed
    `completed`, never sent again;
  - a turn still open, or the prompt still in the queue: watched as before, by the normal end of the turn. These
    runs, and only these, have 6 h after `dispatched_at` (`OBSERVE_TIMED_OUT`): `reconcile` closes at once one
    already past, `sweep` the rest as they get there. A run this process launched has no deadline, even one a usage
    limit holds in a queue;
  - nothing at all, but the run knows its turn ended (`turn_ended_at`, written with the end of the turn: the row of
    the turn is gone once settled, maybe before the run closed): `dispatch_failed` with `STRANDED_BEFORE_RESULT`,
    no notice (it began);
  - nothing at all: `dispatch_failed` with `RESTART_UNCONFIRMED`, and the owner hears it did not start (a notice).

A turn that ended while the backend was away is not here: `BotService.start` finds its row (`_close_turns_left`), reads
what it said from the saved conversation and tells the runner, which delivers once (a note or a message) and closes the
run `completed`; a turn whose process is gone, or that left nothing readable, closes it `dispatch_failed` with
`STRANDED_BEFORE_RESULT`. So the service starts first; `reconcile` waits (a short while) for the deliveries that start
put in flight, and leaves alone the run being delivered. Running twice changes nothing: a closed run is not looked at
again.
"""

import json
import logging
from collections.abc import Awaitable, Callable
from contextlib import closing
from pathlib import Path

from claudio_maestro import db
from claudio_maestro.automations import store, texts
from claudio_maestro.automations.bot_runs import (
    CODE_STRANDED_BEFORE_RESULT,
    CODE_TURN_ENDED_UNFINISHED,
    BotRunner,
)
from claudio_maestro.automations.changes import Changes
from claudio_maestro.automations.dispatch import Notices
from claudio_maestro.bots import automation_notes
from claudio_maestro.bots.service import run_ref_parts

logger = logging.getLogger(__name__)

# How long a run is watched after it was handed to its chat (reference L 5.5, `OBSERVE_DEADLINE_MS`).
OBSERVE_LIMIT_MS = 6 * 60 * 60 * 1000
AGENT = "Claude"
# How long a start waits for the deliveries it put in flight before it judges the rest (seconds).
DELIVERIES_WAIT_S = 10.0

CODE_STRANDED_BEFORE_STARTED = "strandedBeforeStarted"
CODE_RESTART_UNCONFIRMED = "restartUnconfirmed"
CODE_OBSERVE_TIMED_OUT = "observeTimedOut"

ProjectRecovery = Callable[[dict, dict], Awaitable[None]]


class Recovery:
    def __init__(
        self,
        db_path: Path,
        *,
        runner: BotRunner,
        notices: Notices,
        clock: Callable[[], float],
        project_recovery: ProjectRecovery | None = None,
        changes: Changes | None = None,
    ) -> None:
        self._db_path = db_path
        # Tells the screens a run was closed or adopted.
        self._changes = changes or Changes()
        self._runner = runner
        self._notices = notices
        self._clock = clock
        self._project_recovery = project_recovery
        # The runs `reconcile` found still going: the only ones the 6 h of `sweep` are for.
        self._found: set[str] = set()

    async def reconcile(self) -> None:
        """Settle the runs the last process left `dispatching` or `dispatched`. Never raises for one run: a run
        that cannot be settled is logged and left for the next start.

        The runs to judge are listed before the wait: a run made in these seconds (a Run now of this process) is not
        one the last process left, and a `dispatching` run with no receipt yet would be stranded under its launch."""
        left = self._run_ids(("dispatching", "dispatched"))
        await self._runner.settled(DELIVERIES_WAIT_S)
        for run, automation in self._load(left):
            try:
                if self._runner.delivering(run["id"]):
                    continue  # its turn ended and is being delivered: it closes the run itself
                if run["status"] == "dispatching":
                    self._dispatching(run, automation)
                elif automation["bot_id"]:
                    self._bot_dispatched(run, automation)
                elif self._project_recovery is not None:
                    await self._project_recovery(run, automation)
            except Exception:
                logger.exception("[automations] could not settle run %s after the restart", run["id"])

    async def sweep(self, now: int) -> None:
        """The 6 h of watching are over for a run `reconcile` found still going: it is failed (`OBSERVE_TIMED_OUT`).
        The tick calls it. A run launched in this process has no deadline."""
        for run, _automation in self._runs(("dispatched",), bots_only=True):
            try:
                if run["id"] in self._found and self._timed_out(run, now):
                    self._fail(run, texts.OBSERVE_TIMED_OUT.format(agent=AGENT), CODE_OBSERVE_TIMED_OUT, "dispatched")
            except Exception:
                logger.exception("[automations] could not sweep run %s", run["id"])

    # --- the runs ---------------------------------------------------------------------------------------

    def _runs(self, statuses: tuple[str, ...], *, bots_only: bool = False) -> list[tuple[dict, dict]]:
        return self._load(self._run_ids(statuses, bots_only=bots_only))

    def _run_ids(self, statuses: tuple[str, ...], *, bots_only: bool = False) -> list[str]:
        marks = ",".join("?" for _ in statuses)
        where = " AND a.bot_id IS NOT NULL" if bots_only else ""
        with closing(db.connect(self._db_path)) as conn:
            return [
                row["id"] for row in conn.execute(
                    f"SELECT r.id FROM automation_runs r JOIN automations a ON a.id = r.automation_id"
                    f" WHERE r.status IN ({marks}){where} ORDER BY r.created_at, r.id",
                    statuses,
                )
            ]

    def _load(self, ids: list[str]) -> list[tuple[dict, dict]]:
        """The runs and their automations as they are now (a run that was deleted meanwhile is left out)."""
        with closing(db.connect(self._db_path)) as conn:
            found = []
            for run_id in ids:
                run = store.get_run(conn, run_id)
                automation = store.get_automation(conn, run["automation_id"]) if run is not None else None
                if run is not None and automation is not None:
                    found.append((run, automation))
        return found

    def _dispatching(self, run: dict, automation: dict) -> None:
        chat = self._receipt(run) if automation["bot_id"] else None
        if chat is not None or (automation["bot_id"] and run["turn_ended_at"] is not None):
            # Its prompt went (a turn, or a row of the queue, carries the run): it was handed over, only the
            # write that says so was lost.
            adopted = self._runner.adopt(run["id"], chat)
            if adopted is not None:
                self._changes.notify()
                self._bot_dispatched(adopted, automation)
            return
        if self._fail(run, texts.STRANDED_BEFORE_STARTED, CODE_STRANDED_BEFORE_STARTED, "dispatching"):
            self._tell_not_started(automation)

    def _bot_dispatched(self, run: dict, automation: dict) -> None:
        if run["output_snapshot"] is not None:
            # The result was being delivered when the backend stopped (a message to the Home Chat that opens a turn):
            # whether it went is not known, and sending it twice is worse than once lost.
            self._settle_completed(run)
            return
        written = self._note_written(run)
        if written is not None:
            # The note of the result is already in the Home Chat: the end was delivered, only the run was not closed.
            if written.get("outcome") == "couldNotFinish":
                # The note of a turn that did not end well is written before the run fails (`BotRunner._unfinished`).
                said = written.get("result")
                error = said.strip() if isinstance(said, str) and said.strip() else texts.TURN_ENDED_UNFINISHED.format(
                    outcome="interrupted"
                )
                self._fail(run, error, CODE_TURN_ENDED_UNFINISHED, "dispatched")
                return
            self._settle_completed(run, written)
            return
        if self._left_of_the_turn(run):
            self._found.add(run["id"])
            if self._timed_out(run, int(self._clock())):
                self._fail(run, texts.OBSERVE_TIMED_OUT.format(agent=AGENT), CODE_OBSERVE_TIMED_OUT, "dispatched")
            return
        if run["turn_ended_at"] is not None:
            # Its turn ended and was settled (its row is gone) before the run was closed: it began, only what it said
            # was lost. Not a run that did not start, so no notice and nothing to send again.
            self._fail(run, texts.STRANDED_BEFORE_RESULT, CODE_STRANDED_BEFORE_RESULT, "dispatched")
            return
        if self._fail(run, texts.RESTART_UNCONFIRMED.format(agent=AGENT), CODE_RESTART_UNCONFIRMED, "dispatched"):
            self._tell_not_started(automation)

    def _note_written(self, run: dict) -> dict | None:
        """The note a run left in the Home Chat (`bot_automation_notes`), as a dict that may carry its result; None
        when there is none. What later turns of its round added says nothing of how the run ended: a note that
        holds them gives the outcome and the words of the run's own turn."""
        with closing(db.connect(self._db_path)) as conn:
            row = conn.execute("SELECT note FROM bot_automation_notes WHERE run_id = ?", (run["id"],)).fetchone()
        if row is None:
            return None
        try:
            note = json.loads(row["note"])
        except (TypeError, ValueError):
            return {}
        if not isinstance(note, dict):
            return {}
        if automation_notes.only_followups(note):
            return None
        if "runOutcome" in note:
            return {**note, "outcome": note["runOutcome"], "result": note.get("runResult")}
        return note

    def _left_of_the_turn(self, run: dict) -> bool:
        """The last process left something that will still end by itself: a turn of the run (open, or ended and
        waiting to be settled) or its prompt in the queue of its chat."""
        return self._receipt(run) is not None

    def _receipt(self, run: dict) -> str | None:
        """The chat of the turn or of the queued row that carries the run (the receipt that its prompt went); None
        when there is none."""
        with closing(db.connect(self._db_path)) as conn:
            turn = conn.execute(
                "SELECT session_id FROM bot_turns WHERE automation_run_id = ? LIMIT 1", (run["id"],)
            ).fetchone()
            if turn is not None:
                return turn["session_id"]
            queued = conn.execute(
                "SELECT session_id, automation_run_id FROM bot_pending_sends WHERE automation_run_id IS NOT NULL"
            ).fetchall()
        for row in queued:
            run_id, _, kind = run_ref_parts(row["automation_run_id"])
            if run_id == run["id"] and kind != "followup":  # what its round said later is no prompt of it
                return row["session_id"]
        return None

    @staticmethod
    def _timed_out(run: dict, now: int) -> bool:
        started = run["dispatched_at"] if run["dispatched_at"] is not None else run["started_at"]
        return started is not None and now - started >= OBSERVE_LIMIT_MS

    # --- the writes -------------------------------------------------------------------------------------

    def _fail(self, run: dict, error: str, code: str, expected: str) -> bool:
        """`dispatch_failed` while the run is still `expected` (a run another path closed meanwhile stays as it is)."""
        now = int(self._clock())
        with closing(db.connect(self._db_path)) as conn, db.transaction(conn):
            current = store.get_run(conn, run["id"])
            if current is None or current["status"] != expected:
                return False
            store.update_run(
                conn, run["id"], {"status": "dispatch_failed", "error": error, "error_code": code}, now=now,
            )
        self._changes.notify()
        return True

    def _settle_completed(self, run: dict, note: dict | None = None) -> None:
        now = int(self._clock())
        fields: dict = {"status": "completed", "error": None}
        if note and note.get("outcome") == "finished" and isinstance(note.get("result"), str):
            fields["output_snapshot"] = note["result"]
        with closing(db.connect(self._db_path)) as conn, db.transaction(conn):
            current = store.get_run(conn, run["id"])
            written = current is not None and current["status"] == "dispatched"
            if written:
                store.update_run(conn, run["id"], fields, now=now)
        if written:
            self._changes.notify()

    def _tell_not_started(self, automation: dict) -> None:
        """The owner hears that the run did not start (once per automation). A run a restart stranded leaves no card."""
        try:
            self._notices.not_launched(automation, None)
        except Exception:
            logger.exception("[automations] a notice to the owner failed")
