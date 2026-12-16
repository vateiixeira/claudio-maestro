"""The run of an automation of a project: where it goes and how its prompt gets to a session.

Ported from the Orca's `automation-chat-agent-launch.ts`, `automation-chat-session-reuse.ts` and the observation of a
run (reference L 8, G 10 and 14.4; SPEC 4.6). The `ProjectRunner` is the `Runner` of the projects for the `Dispatcher`:
it resolves the target (a `Refusal` is a skip before the run starts), opens an ordinary session of the Maestro in the
project (or reuses the one of the last run), sends the prompt saved, as it is (no header, no preamble of a bot), and
closes the run when the turn that answers it ends. The result is only in the history (`output_snapshot`, the last
words of the turn): nothing is delivered anywhere.

The session of a run:

- a fresh session each run (`reuse_session` off): `create_session` in the project folder or in the linked worktree
  the automation names, with the model and effort of the automation (else the Preferences'), the default permission
  mode, and the title of the run (`<name> run <n>`, a title the person chose, so it is never renamed);
- `reuse_session`: the session of the newest run that `completed`, when it is still there, still open (not finished
  or discarded) and in the same project and folder. Each session counts only through the newest run that used it, as
  the Orca counts each pane. Nothing reusable: a fresh session.

The queue (reference G 10, `queue-if-active`). The prompt of a run never joins a turn in progress, and the ordinary
conversations of the Maestro have no persistent queue of prompts, so this runner keeps one in memory, per session:

- the prompt goes at once when the session takes it (`hold_if_busy`: the message is held, and not sent, when it
  would join a turn); otherwise it waits and goes at the end of a turn of that session, which the runner learns from
  `on_session_event` (the app passes it the events of the sessions, as it does the bots'). One prompt at a time:
  the next goes when the one before has answered. Two holds end with no event: the usage limit (a timer for the time
  it gave, plus a slack) and the short ones (a follow-up owed, a subagent's hold: a look again after a delay that
  doubles up to a ceiling), as the bots' queue does;
- the chat has the prompt, for the gate, the moment it is in the queue (the Orca's journal admits a prompt as soon
  as it queues it): a deadline that runs out afterwards does not fail the run;
- a run that is cancelled, timed out or gone meanwhile is dropped from the queue; a session the person finished or
  discarded gives up its queue (`AGENT_NO_COMPLETION`);
- the queue is not persistent: a backend that restarts with a prompt still in it left no mark of that prompt in the
  conversation, so `recover` finds neither the prompt nor a readable end and closes the run `STRANDED_BEFORE_RESULT`.

The end of a run:

- the turn whose result names the id of the prompt of the run (`turns.run_message_id`, handed to the agent as the
  `dispatch_id` of the message) closes it: `completed` with the last words of the assistant, or `dispatch_failed`
  with `AGENT_INTERRUPTED` when the turn failed or was cut short. The ids a turn answered are lost with the process
  (the conversation is built again after a restart): a result with none is taken as the end of the oldest run in
  flight of that session;
- a session that goes to `error` while the turn is open is `AGENT_INTERRUPTED` and one that closes, `AGENT_NO_COMPLETION`;
- 6 h after `dispatched_at` with no end: `OBSERVE_TIMED_OUT` (`sweep`, which the scheduler calls at the end of each
  pass, with the runs of the bots going to `Recovery.sweep`);
- the turn can end before the dispatcher writes `dispatched` (it writes it when the send returns). The run is closed
  from `dispatching` too, with the ids the dispatcher would have written, and what the dispatcher writes after that
  finds a settled run and leaves it be.

A start of the backend (`recover`, the `project_recovery` of `Recovery`) judges a run left `dispatched` by what the
conversation kept: its prompt must be in the transcript (by id, or the last prompt there has its words), else it never
got there. Then a process the agentd still holds that is in the middle of the turn keeps the run in flight (its end
comes through `on_session_event`, within the 6 h); otherwise the turn that ended in the transcript
(`transcript_turn_ended`) closes it `completed` with what the conversation says it ended with, and one with no
readable end is `dispatch_failed` with `STRANDED_BEFORE_RESULT`.
"""

import asyncio
import contextlib
import logging
import os
from collections.abc import Callable, Coroutine
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from claudio_maestro import db, projects
from claudio_maestro.automations import store, texts
from claudio_maestro.automations.bot_runs import CODE_STRANDED_BEFORE_RESULT
from claudio_maestro.automations.changes import Changes
from claudio_maestro.automations.dispatch import (
    Gate,
    LaunchWithdrawn,
    Refusal,
    Sent,
    Target,
)
from claudio_maestro.automations.recovery import (
    AGENT,
    CODE_OBSERVE_TIMED_OUT,
    OBSERVE_LIMIT_MS,
)
from claudio_maestro.bots import turns
from claudio_maestro.sessions import (
    InvalidDecisionError,
    SendWithdrawnError,
    SessionManager,
    SessionNotFoundError,
    transcript_path,
)
from claudio_maestro.sessions import _session_folder as session_folder
from claudio_maestro.transcript_end import transcript_prompts, transcript_turn_ended

logger = logging.getLogger(__name__)

CODE_PROJECT_MISSING = "projectMissing"
CODE_WORKSPACE_MISSING = "workspaceMissing"
CODE_AGENT_INTERRUPTED = "agentInterrupted"
CODE_AGENT_NO_COMPLETION = "agentNoCompletion"
CODE_AGENT_NEVER_STARTED = "agentNeverStarted"

# A held prompt is looked at again when the usage limit it waits for ends (plus a slack), and, while the wait is a short
# one that ends with no change of state (a follow-up owed, a subagent's hold), after a delay that doubles up to the
# ceiling (the bots' `_arm_limit_flush` and `_poll`).
LIMIT_FLUSH_SLACK_SECONDS = 1.0
POLL_SECONDS = 1.0
POLL_CEILING_SECONDS = 30.0

# The states of a conversation whose process is in the middle of a turn.
_RUNNING_STATES = ("running", "awaiting_decision", "connecting")
# The statuses a run still watched can be in (`dispatching`: the turn ended before the dispatcher wrote `dispatched`).
_OPEN = ("dispatching", "dispatched")


class PromptNotTaken(Exception):
    """The session did not take the prompt (its agent failed, or it was closing): the run did not start."""


@dataclass
class _Queued:
    run_id: str
    text: str
    message_id: str


def _ours(prompts: list[tuple[str | None, str]], message_id: str, text: str) -> bool:
    """The prompt of the run is among the prompts of the transcript: by its id, or by its words when the last prompt
    has no id to say whose it is (one with the id of another message, another run's included, is not this run's)."""
    if any(uuid == message_id for uuid, _ in prompts):
        return True
    return bool(prompts) and prompts[-1][0] is None and prompts[-1][1].strip() == text.strip()


class ProjectRunner:
    """The `Runner` of the automations of the projects, and the one who closes their runs when the turn ends.

    `clock` is the wall clock in ms. `on_session_event(envelope)` takes the events of the sessions (the app calls it
    where it calls the bots')."""

    def __init__(
        self, sessions: SessionManager, db_path: Path, *, clock: Callable[[], float],
        call_later: Callable[[float, Callable[[], None]], Any] | None = None,
        changes: Changes | None = None,
    ) -> None:
        self._sessions = sessions
        self._db_path = db_path
        self._clock = clock
        # Tells the screens a run was closed.
        self._changes = changes or Changes()
        # Arms the timers of the held prompts (a handle with `cancel`); injected so the tests never sleep.
        self._call_later = call_later or (lambda delay, call: asyncio.get_running_loop().call_later(delay, call))
        self._timers: dict[str, Any] = {}
        self._poll_delay: dict[str, float] = {}
        self._closed = False
        # Per session: the prompts that wait for its turn to end (oldest first) and the runs whose prompt it took and
        # whose turn has not ended (oldest first). Memory only; see the module docstring.
        self._queues: dict[str, list[_Queued]] = {}
        self._running: dict[str, list[str]] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._tasks: set[asyncio.Task[Any]] = set()

    # --- the target ---------------------------------------------------------------------------------

    def resolve(self, automation: dict) -> Target:
        """Where the run goes now, or the `Refusal` that makes it a skip: a project that is gone, a bot's or the
        built-in "Sem projeto", or whose folder is not there (`projectMissing`); a folder that is neither the project
        nor a worktree linked to it, by the same check as the sessions (`workspaceMissing`)."""
        project = self._project(automation)
        try:
            folder, _, _ = session_folder(project, automation.get("workspace_path"))
        except InvalidDecisionError:
            raise Refusal(CODE_WORKSPACE_MISSING, texts.WORKSPACE_OTHER_REPO) from None
        return Target(cwd=Path(folder), kind="project", project_id=project.id)

    def _project(self, automation: dict) -> projects.Project:
        gone = Refusal(CODE_PROJECT_MISSING, texts.PROJECT_GONE)
        project_id = automation.get("project_id")
        if project_id is None:
            raise gone
        with closing(db.connect(self._db_path)) as conn:
            try:
                project = projects.require_regular(projects.get_project(conn, project_id))
            except projects.ProjectError:
                raise gone from None
        # The foreign key removes an automation with its project, so an id the next project reuses never reaches here.
        if not project.available:
            raise gone
        return project

    # --- the send -----------------------------------------------------------------------------------

    async def send(self, run: dict, automation: dict, target: Target, gate: Gate) -> Sent:
        """Hand the prompt to its session, in the queue when the session is busy. The gate is asked before the
        session is made, before the prompt is offered and, by the session, right before it is recorded and sent
        (`still_wanted`); it accepts the moment the session took the prompt or the prompt is in the queue."""
        gate.check()
        run_id = run["id"]
        session_id, made = await self._session_for(run, automation, target)
        sent = Sent(session_id=session_id, message_id=turns.run_message_id(run_id))
        item = _Queued(run_id, automation["prompt"], sent.message_id)
        try:
            async with self._lock(session_id):
                gate.check()
                if self._queues.get(session_id) or not await self._offer(
                    session_id, item, still_wanted=gate.open, on_sent=lambda: gate.accept(sent)
                ):
                    # Behind a turn in progress (or behind prompts already waiting): FIFO, one at a time.
                    self._queues.setdefault(session_id, []).append(item)
                    gate.accept(sent)
                    await self._wait_for_the_hold(session_id)
                gate.accept(sent)
        except BaseException as error:
            if made and not gate.accepted:
                await self._discard(session_id)  # the empty session made for this run
            if isinstance(error, SendWithdrawnError):
                raise LaunchWithdrawn from error
            raise
        return sent

    async def _offer(
        self, session_id: str, item: _Queued, *, still_wanted: Callable[[], bool] | None = None,
        on_sent: Callable[[], None] | None = None,
    ) -> bool:
        """True when the session took the prompt; False when it would have joined a turn (held, nothing sent)."""
        took = False

        def taken() -> None:
            nonlocal took
            took = True
            # Watched from the moment the agent has it: a quick turn may end before `send` returns, and the events of
            # a session with no run in flight are not looked at.
            self._running.setdefault(session_id, []).append(item.run_id)
            if on_sent is not None:
                on_sent()

        outcome = await self._sessions.send(
            session_id, item.text, dispatch_id=item.message_id, automation_run_id=item.run_id, carried=False,
            hold_if_busy=True, still_wanted=still_wanted, on_sent=taken,
        )
        if outcome.get("held"):
            return False
        if not took:  # the agent failed or the session is closing: `send` does not raise for that
            raise PromptNotTaken(texts.PROMPT_UNCONFIRMED.format(agent=AGENT))
        return True

    async def _session_for(self, run: dict, automation: dict, target: Target) -> tuple[str, bool]:
        """The session the prompt goes to, and whether it was made for this run."""
        if automation["reuse_session"]:
            reused = await self._reusable(run, automation, target)
            if reused is not None:
                return reused, False
        session_id = await asyncio.to_thread(self._create, automation, run["id"])
        try:
            await self._sessions.update(session_id, title=run["title"])
        except BaseException:
            await self._discard(session_id)
            raise
        return session_id, True

    def _create(self, automation: dict, run_id: str) -> str:
        with closing(db.connect(self._db_path)) as conn:
            project = projects.get_project(conn, automation["project_id"])
        record = self._sessions.create_session(
            project, model=automation["model"], effort=automation["effort"], cwd=automation.get("workspace_path"),
            automation_run_id=run_id,
        )
        return record.session_id

    async def _reusable(self, run: dict, automation: dict, target: Target) -> str | None:
        """The session of the newest run of this automation that `completed`, when it is still there, still open and
        in the same project and folder (reference G 10). Each session counts through the newest run that used it."""
        history = await asyncio.to_thread(self._history, automation["id"])
        seen: set[str] = set()
        for previous in history:
            session_id = previous["session_id"]
            if previous["id"] == run["id"] or not session_id or session_id in seen:
                continue
            seen.add(session_id)
            if previous["status"] != "completed":
                continue
            if await self._fits(session_id, target):
                return session_id
        return None

    def _history(self, automation_id: str) -> list[dict]:
        with closing(db.connect(self._db_path)) as conn:
            return store.runs_page(conn, automation_id=automation_id)[0]

    async def _fits(self, session_id: str, target: Target) -> bool:
        try:
            record = await asyncio.to_thread(self._sessions.find_record, session_id)
        except SessionNotFoundError:
            return False
        if (
            record.project_id != target.project_id or os.path.realpath(record.cwd) != os.path.realpath(target.cwd)
        ):
            return False
        # Finished, discarded or deleted conversations are the person's to reopen, not a run's.
        return await self._sessions.mail_state(session_id) != "parked"

    async def _discard(self, session_id: str) -> None:
        """A session made for a run that did not start: put away, as the person discards a conversation."""
        try:
            await self._sessions.update(session_id, mark="discarded")
        except Exception:
            logger.exception("Falha ao descartar a sessão %s que o run não chegou a usar", session_id)

    def _lock(self, session_id: str) -> asyncio.Lock:
        return self._locks.setdefault(session_id, asyncio.Lock())

    # --- the events of the sessions -----------------------------------------------------------------

    def on_session_event(self, envelope: dict) -> None:
        """An event of a session reached the backend. Only the sessions that have a run in flight or a prompt waiting
        matter: a turn that ended closes its run and lets the next prompt go, a session that failed or closed with
        a turn open fails its runs, and a session that became idle lets the next prompt go (a change of its state
        and nothing else: its other updates do not). Never raises."""
        kind = envelope.get("type")
        session_id = envelope.get("session_id")
        if self._closed or kind not in ("turn.result", "session.state"):
            return
        if not isinstance(session_id, str) or (session_id not in self._running and session_id not in self._queues):
            return
        data = envelope.get("data")
        data = data if isinstance(data, dict) else {}
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            logger.warning("Um evento da sessão %s chegou sem laço de eventos; fica para a subida", session_id)
            return
        # What the turn said is read now, at the event: a prompt that goes while this waits for the lock would be in it.
        seen = None
        if kind == "turn.result":
            seen = (self._sessions.worker_facts(session_id) or {}, self._sessions.final_words(session_id) or {})
        self._spawn(self._on_event(kind, session_id, data, seen))

    async def _on_event(self, kind: str, session_id: str, data: dict, seen: tuple[dict, dict] | None = None) -> None:
        try:
            async with self._lock(session_id):
                if kind == "turn.result":
                    await self._turn_ended(session_id, data, seen or ({}, {}))
                elif kind == "session.state" and data.get("state") in ("error", "closed"):
                    await self._broken(session_id, data.get("state"))
                elif kind == "session.state" and data.get("state") != "idle":
                    return  # nothing that lets a prompt go
                await self._flush(session_id)
        except Exception:
            logger.exception("Falha ao tratar um evento da sessão %s", session_id)

    async def _turn_ended(self, session_id: str, data: dict, seen: tuple[dict, dict]) -> None:
        running = list(self._running.get(session_id, ()))
        if not running:
            return
        ids = data.get("message_ids")
        answered = [item for item in ids if isinstance(item, str)] if isinstance(ids, list) else []
        if answered:
            ours = [run_id for run_id in running if turns.run_message_id(run_id) in answered]
        else:
            ours = running[:1]  # the ids were lost with the process that held the turn: the oldest run in flight
        if not ours:
            return  # a turn that answered other messages (the person's)
        facts, words = seen
        if data.get("is_error") or words.get("interrupted"):
            for run_id in ours:
                await self._fail(run_id, session_id, texts.AGENT_INTERRUPTED, CODE_AGENT_INTERRUPTED)
            return
        output = (facts.get("last_output") or "").strip() or None
        for run_id in ours:
            await self._complete(run_id, session_id, output)

    async def _broken(self, session_id: str, state: str | None) -> None:
        """The session went to `error` or `closed`: the turns it had open ended with no result."""
        text, code = (
            (texts.AGENT_INTERRUPTED, CODE_AGENT_INTERRUPTED) if state == "error"
            else (texts.AGENT_NO_COMPLETION, CODE_AGENT_NO_COMPLETION)
        )
        for run_id in list(self._running.get(session_id, ())):
            await self._fail(run_id, session_id, text, code)

    async def _flush(self, session_id: str) -> None:
        """Let the next waiting prompt go, if the session takes it now. Holding the lock of the session."""
        queue = self._queues.get(session_id)
        if self._running.get(session_id):
            return  # one at a time: a prompt that went has not been answered yet (its result is handled first)
        while queue:
            item = queue[0]
            if await self._status(item.run_id) not in _OPEN:
                queue.pop(0)  # cancelled, timed out or gone while it waited: it never goes
                continue
            if await self._sessions.mail_state(session_id) == "parked":
                queue.pop(0)
                await self._fail(item.run_id, session_id, texts.AGENT_NO_COMPLETION, CODE_AGENT_NO_COMPLETION)
                continue
            try:
                went = await self._offer(session_id, item)
            except Exception as error:
                queue.pop(0)
                await self._fail(
                    item.run_id, session_id, str(error) or texts.PROMPT_UNCONFIRMED.format(agent=AGENT),
                    CODE_AGENT_NEVER_STARTED,
                )
                continue
            if not went:
                break
            queue.pop(0)
            self._poll_delay.pop(session_id, None)
            break  # one at a time: the next goes when this one has answered
        if not queue:
            self._queues.pop(session_id, None)
            self._cancel_timer(session_id)
        elif not self._running.get(session_id):
            await self._wait_for_the_hold(session_id)

    # --- a prompt held with nothing to say when it ends -------------------------------------------------

    async def _wait_for_the_hold(self, session_id: str) -> None:
        """A prompt was held and no event of the session is sure to follow: the usage limit ends by the clock, and a
        short hold ends with no change of state. Look again then (holding the lock of the session)."""
        remaining = self._sessions.usage_hold_seconds(session_id)
        if remaining is not None:
            self._arm(session_id, remaining + LIMIT_FLUSH_SLACK_SECONDS)
        elif await self._sessions.mail_state(session_id) == "soon":
            delay = self._poll_delay.get(session_id, POLL_SECONDS)
            self._poll_delay[session_id] = min(delay * 2, POLL_CEILING_SECONDS)
            self._arm(session_id, delay)
        # Any other hold (a turn, a prompt) ends with an event of the session.

    def _arm(self, session_id: str, delay: float) -> None:
        self._cancel_timer(session_id)
        if self._closed:
            return
        self._timers[session_id] = self._call_later(delay, lambda: self._timer_fired(session_id))

    def _cancel_timer(self, session_id: str) -> None:
        handle = self._timers.pop(session_id, None)
        if handle is not None:
            handle.cancel()

    def _timer_fired(self, session_id: str) -> None:
        self._timers.pop(session_id, None)
        if not self._closed and session_id in self._queues:
            self._spawn(self._on_event("timer", session_id, {}))

    # --- closing a run ------------------------------------------------------------------------------

    async def _status(self, run_id: str) -> str | None:
        def read() -> str | None:
            with closing(db.connect(self._db_path)) as conn:
                run = store.get_run(conn, run_id)
            return run["status"] if run is not None else None

        return await asyncio.to_thread(read)

    async def _complete(self, run_id: str, session_id: str, output: str | None) -> None:
        await self._settle(run_id, session_id, {"status": "completed", "output_snapshot": output, "error": None})

    async def _fail(self, run_id: str, session_id: str | None, text: str, code: str) -> None:
        await self._settle(run_id, session_id, {"status": "dispatch_failed", "error": text, "error_code": code})

    async def _settle(self, run_id: str, session_id: str | None, fields: dict) -> bool:
        """Write `fields` on the run while it is `dispatching` or `dispatched` (a settled run stays settled), with
        the ids the dispatcher would have written when the end came first. The run leaves the watch."""
        written = await asyncio.to_thread(self._settle_blocking, run_id, session_id, fields)
        self._forget(run_id, session_id)
        if written:
            self._changes.notify()
        return written

    def _settle_blocking(self, run_id: str, session_id: str | None, fields: dict) -> bool:
        now = int(self._clock())
        with closing(db.connect(self._db_path)) as conn, db.transaction(conn):
            run = store.get_run(conn, run_id)
            if run is None or run["status"] not in _OPEN:
                return False
            fields = dict(fields)
            if run["session_id"] is None and session_id is not None:
                fields["session_id"] = session_id
            if run["message_id"] is None and session_id is not None:
                fields["message_id"] = turns.run_message_id(run_id)
            if run["dispatched_at"] is None:
                fields["dispatched_at"] = run["started_at"] if run["started_at"] is not None else now
            store.update_run(conn, run_id, fields, now=now)
        return True

    def _forget(self, run_id: str, session_id: str | None) -> None:
        """The run is settled: nothing is watched or waited for on its behalf."""
        for table in (self._running, self._queues):
            for key in [session_id] if session_id in table else list(table):
                entries = table[key]
                entries[:] = [e for e in entries if (e.run_id if isinstance(e, _Queued) else e) != run_id]
                if not entries:
                    del table[key]

    # --- the 6 h --------------------------------------------------------------------------------------

    async def sweep(self, now: int) -> None:
        """The 6 h of watching are over for the runs of projects nobody finished: they fail (`OBSERVE_TIMED_OUT`), in
        flight or waiting in the queue. The scheduler calls it at the end of each pass, with its `now` (ms)."""
        overdue = await asyncio.to_thread(self._overdue, now)
        for run_id, session_id in overdue:
            try:
                async with self._lock(session_id) if session_id else contextlib.nullcontext():
                    await self._timed_out(run_id, session_id)
            except Exception:
                logger.exception("[automations] could not sweep run %s", run_id)

    def _overdue(self, now: int) -> list[tuple[str, str | None]]:
        with closing(db.connect(self._db_path)) as conn:
            rows = conn.execute(
                "SELECT r.id, r.session_id FROM automation_runs r JOIN automations a ON a.id = r.automation_id"
                " WHERE r.status = 'dispatched' AND a.bot_id IS NULL"
                " AND COALESCE(r.dispatched_at, r.started_at) <= ? ORDER BY r.created_at, r.id",
                (now - OBSERVE_LIMIT_MS,),
            ).fetchall()
        return [(row["id"], row["session_id"]) for row in rows]

    async def _timed_out(self, run_id: str, session_id: str | None) -> None:
        await self._fail(
            run_id, session_id, texts.OBSERVE_TIMED_OUT.format(agent=AGENT), CODE_OBSERVE_TIMED_OUT
        )

    # --- a start of the backend -----------------------------------------------------------------------

    async def recover(self, run: dict, automation: dict) -> None:
        """What a start of the backend does with a run of a project the last process left `dispatched` (the
        `project_recovery` of `Recovery`). See the module docstring."""
        run_id, session_id = run["id"], run["session_id"]
        if run["status"] != "dispatched" or automation["bot_id"]:
            return
        if not session_id or not await self._prompt_reached(run, automation, session_id):
            await self._stranded(run_id, session_id)
            return
        facts = self._sessions.worker_facts(session_id)
        if facts is not None and facts["state"] in _RUNNING_STATES:
            # The agentd kept the process and the turn goes on; it ends through `on_session_event`.
            started = run["dispatched_at"] if run["dispatched_at"] is not None else run["started_at"]
            if started is not None and int(self._clock()) - started >= OBSERVE_LIMIT_MS:
                await self._timed_out(run_id, session_id)
            elif run_id not in self._running.setdefault(session_id, []):
                self._running[session_id].append(run_id)
            return
        record = await asyncio.to_thread(self._sessions.find_record, session_id)
        path = transcript_path(record)
        if await asyncio.to_thread(transcript_turn_ended, path) is not True:
            await self._stranded(run_id, session_id)
            return
        words = await self._sessions.read_final_words(session_id)
        if words is None:
            await self._stranded(run_id, session_id)
        elif words["interrupted"]:
            await self._fail(run_id, session_id, texts.AGENT_INTERRUPTED, CODE_AGENT_INTERRUPTED)
        else:
            await self._complete(run_id, session_id, (words["text"] or "").strip() or None)

    async def _prompt_reached(self, run: dict, automation: dict, session_id: str) -> bool:
        """The prompt of the run got to the conversation (it may have been only in the queue of the last process)."""
        try:
            record = await asyncio.to_thread(self._sessions.find_record, session_id)
        except SessionNotFoundError:
            return False
        prompts = await asyncio.to_thread(transcript_prompts, transcript_path(record))
        message_id = run["message_id"] or turns.run_message_id(run["id"])
        return prompts is not None and _ours(prompts, message_id, automation["prompt"])

    async def _stranded(self, run_id: str, session_id: str | None) -> None:
        await self._fail(run_id, session_id, texts.STRANDED_BEFORE_RESULT, CODE_STRANDED_BEFORE_RESULT)

    # --- tasks ----------------------------------------------------------------------------------------

    def _spawn(self, coroutine: Coroutine) -> asyncio.Task[Any]:
        task = asyncio.get_running_loop().create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def settled(self, timeout: float | None = None) -> None:
        """Wait for the events of the sessions in flight to be handled (what the tests wait for)."""
        pending = [task for task in self._tasks if not task.done()]
        if pending:
            await asyncio.wait(pending, timeout=timeout)

    async def aclose(self) -> None:
        """Stop: what is being handled is cancelled. Nothing is written: a run stays as it is for the recovery of the
        next start."""
        self._closed = True
        for session_id in list(self._timers):
            self._cancel_timer(session_id)
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

