"""The permission requests of the workers, taken to the coordinator (REF 6).

A worker's conversation never waits for the person on its own: when its agent asks for a tool, the
request becomes an approval (`orch_approvals`, with the id of the request), the coordinator is told
once, and whoever answers first wins: the person (in the Maestro), the coordinator (`deny` and,
when the person allows it, `approve`) or the person in the worker's own chat. The record is what
makes "first" checkable: the request of the session vanishes once answered.

Every change of the records happens in one transaction (`OrchestrationService.run`), and the
session is answered only after the commit that claimed the approval. Events of one conversation
are handled in order, one at a time, with the lock of the observation of the workers.
"""

import hashlib
import json
import logging
import sqlite3
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any, Literal

from claudio_maestro.orchestration import texts
from claudio_maestro.orchestration.access import identify
from claudio_maestro.orchestration.addressing import (
    dispatch_address,
    report_mailbox,
    run_address,
    session_address,
)
from claudio_maestro.orchestration.errors import OrchestrationError
from claudio_maestro.orchestration.store.dispatches import (
    get_dispatch,
    require_dispatch,
)
from claudio_maestro.orchestration.store.messages import get_message, insert_message
from claudio_maestro.orchestration.store.tasks import get_task
from claudio_maestro.orchestration.store.workers import stable_report_id

if TYPE_CHECKING:
    from claudio_maestro.orchestration import OrchestrationService, Unit

logger = logging.getLogger(__name__)

Decision = Literal["allow", "deny"]
By = Literal["person", "coordinator"]

# M/workers/approvals/worker-approval.ts:38 (`detail` is cut here), REF 6.1.
DETAIL_MAX = 2000
# The reason of an answer (REF 6.3).
REASON_MAX = 4000
# What the session is told for each decision (the option the receipt names).
OPTIONS: dict[str, str] = {"allow": "allow_once", "deny": "deny"}
# What a session says when the request was answered in its own chat.
CHAT_DECISIONS: dict[str, Decision] = {"allow_once": "allow", "allow_always": "allow", "deny": "deny"}
# The `from` of what the Maestro writes by itself (`turnstops.SYSTEM_SENDER`).
SYSTEM_SENDER = "maestro:"
# How many answers given in a worker's own chat are remembered (see `ApprovalService.on_resolved`).
CHAT_ANSWERS_KEPT = 256
# The conversations of workers still on their Dispatch (`turnstops.WATCHED_WORKER_STATES`).
WORKING_STATES = ("starting", "start_unknown", "ready")


def fingerprint(tool: str, tool_input: Any) -> str:
    """What makes two requests the same one: the tool and everything it was asked to do."""
    text = json.dumps([tool, tool_input], sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def summarize(prompt: dict) -> dict:
    """What the card of a request shows (REF 6.1): the title, the tool, the detail and the reason
    the agent gave."""
    # The sessions are loaded here, not at the top: the `maestro` command imports this package.
    from claudio_maestro.sessions import PendingPrompt

    tool = prompt.get("tool_name") or ""
    tool_input = prompt.get("input")
    pending = PendingPrompt(
        prompt_id=prompt.get("prompt_id") or "", future=None,  # type: ignore[arg-type]
        tool_name=tool, input=tool_input if isinstance(tool_input, dict) else {},
        display_name=prompt.get("display_name"), description=prompt.get("description"),
        title=prompt.get("title"), tool_use_id=None, suggestions=[],
    )
    detail = "\n".join(part for part in (prompt.get("description"), pending.subject()) if part)
    return {
        "title": texts.APPROVAL_TITLE.format(tool=prompt.get("display_name") or tool),
        "tool": tool,
        "detail": detail[:DETAIL_MAX],
        "reason": prompt.get("title") or None,
        # Not shown: it lets the same request be recognised under a new id after a restart.
        "fingerprint": fingerprint(tool, prompt.get("input")),
    }


def _outcome(decision: str | None, by: str, reason: str | None) -> str:
    return json.dumps({"decision": decision, "by": by, "reason": reason}, ensure_ascii=False)


def _not_open(approval_id: str) -> OrchestrationError:
    return OrchestrationError(
        "approval_not_open", texts.APPROVAL_NOT_OPEN.format(approval_id=approval_id),
        {"approval_id": approval_id, "effects_applied": False},
    )


class ApprovalService:
    def __init__(self, service: "OrchestrationService", sessions: Any = None) -> None:
        self.service = service
        self.sessions = sessions if sessions is not None else service.sessions
        # Requests whose record is still being written: what was answered meanwhile waits for it.
        self._opening: set[str] = set()
        # What the person decided in a worker's own chat, by request, newest last: a coordinator
        # who claimed the request first learns there that it was answered, and how.
        self._chat_answers: OrderedDict[str, str | None] = OrderedDict()

    # --- What the sessions publish ---------------------------------------------------------------

    def on_request(self, session_id: str, prompt: dict) -> None:
        """A session asks for something (`prompt.request`): a tool of a worker becomes an
        approval, in order with the rest of what the conversation does."""
        prompt_id = prompt.get("prompt_id")
        if prompt_id:
            self._opening.add(prompt_id)

        async def record() -> None:
            try:
                await self._record_request(session_id, prompt)
            finally:
                self._opening.discard(prompt_id)

        self._in_order(session_id, record)

    def on_resolved(self, session_id: str, prompt_id: str | None, decision: str | None) -> None:
        """A request of a session was answered or cancelled (`prompt.resolved`). Almost every one
        is of a conversation that is no worker's: those cost a read, never a write."""
        if not prompt_id:
            return
        self._chat_answers[prompt_id] = decision
        while len(self._chat_answers) > CHAT_ANSWERS_KEPT:
            self._chat_answers.popitem(last=False)
        self.service.turnstops.spawn(self._resolved_if_open(session_id, prompt_id, decision))

    async def _resolved_if_open(self, session_id: str, prompt_id: str, decision: str | None) -> None:
        if prompt_id not in self._opening:
            opened = await self.service.read(lambda unit: (self._get(unit.conn, prompt_id) or {}).get("state") == "open")
            if not opened:
                return
        # In order with what the conversation did before, which includes recording the request.
        await self.service.turnstops.run_in_order(
            session_id, lambda: self._record_resolved(prompt_id, decision)
        )

    def _in_order(self, session_id: str, step: Callable[[], Awaitable[None]]) -> None:
        self.service.turnstops.spawn_in_order(session_id, step)

    def _pending_prompts(self, session_id: str) -> dict[str, Any]:
        """The requests the conversation waits on now (empty when it is not held in memory).
        Event loop only."""
        if self.sessions.worker_facts(session_id) is None:
            return {}
        try:
            return dict(self.sessions.get(session_id).prompts)
        except Exception:
            return {}

    def pending(self, session_id: str) -> dict[str, str]:
        """The requests the conversation waits on now, with their kind."""
        return {prompt_id: prompt.kind for prompt_id, prompt in self._pending_prompts(session_id).items()}

    # --- A request becomes an approval --------------------------------------------------------------

    async def _record_request(self, session_id: str, prompt: dict) -> None:
        approval_id = prompt.get("prompt_id")
        if prompt.get("kind") != "tool" or not approval_id:
            return  # questions and plans stay with the `needs_input` report
        summary = summarize(prompt)
        # What the conversation waits on now: an open approval whose request is not among them
        # and is the same one was asked again (a restart gave it a new id).
        asked = set(self._pending_prompts(session_id)) - {approval_id}

        def work(unit: "Unit") -> None:
            info = self.service.turnstops._find(unit.conn, session_id)
            if info is None or info["dispatch"]["status"] != "dispatched":
                return
            if self._get(unit.conn, approval_id) is not None:
                return
            dispatch_id = info["dispatch"]["id"]
            if self._readopt(unit, dispatch_id, approval_id, summary, asked):
                return
            unit.conn.execute(
                "INSERT INTO orch_approvals (approval_id, dispatch_id, state, summary, created_at)"
                " VALUES (?, ?, 'open', ?, ?)",
                (approval_id, dispatch_id, json.dumps(summary, ensure_ascii=False), int(unit.clock())),
            )
            worker, task = self.service.turnstops._names(info, session_id)
            self.service.turnstops._report(
                unit, info, session_id, prefix="msg_stop", key=f"approval:{approval_id}",
                subject=texts.SUBJECT_APPROVAL_WAITING,
                body=texts.approval_waiting(
                    worker=worker, task=task, title=summary["title"], detail=summary["detail"],
                    reason=summary["reason"], dispatch_id=dispatch_id, approval_id=approval_id,
                    coordinator_approves=unit.settings.coordinator_approvals,
                ),
                reason="approval",
                extra={"approvalId": approval_id, "approval": summary},
            )

        await self.service.run(work)

    def _readopt(
        self, unit: "Unit", dispatch_id: str, approval_id: str, summary: dict, asked: set[str]
    ) -> bool:
        """The same request, asked again under a new id: the open approval takes the new id, and
        nothing is told to the coordinator (it was told once). The old id still answers it. One that
        was answered in the worker's chat meanwhile is not asked again: the next request is its own."""
        rows = unit.conn.execute(
            "SELECT * FROM orch_approvals WHERE dispatch_id = ? AND state = 'open' ORDER BY rowid",
            (dispatch_id,),
        ).fetchall()
        for row in rows:
            saved = json.loads(row["summary"] or "{}")
            if (
                row["approval_id"] in asked
                or row["approval_id"] in self._chat_answers  # answered in the chat, its record is on the way
                or saved.get("fingerprint") != summary["fingerprint"]
            ):
                continue
            saved["previous"] = [*saved.get("previous", []), row["approval_id"]]
            unit.conn.execute(
                "UPDATE orch_approvals SET approval_id = ?, summary = ? WHERE approval_id = ?",
                (approval_id, json.dumps(saved, ensure_ascii=False), row["approval_id"]),
            )
            return True
        return False

    async def _record_resolved(self, prompt_id: str, decision: str | None) -> None:
        """The request was answered where the Maestro did not answer it (the worker's chat), or
        cancelled with the turn."""

        def work(unit: "Unit") -> None:
            row = self._get(unit.conn, prompt_id)
            if row is None or row["state"] != "open":
                return  # not a worker's, or answered by the Maestro (who wrote the outcome)
            answered = CHAT_DECISIONS.get(decision or "")
            if answered is None:
                self._settle(unit, row, "open", state="closed", decision=None, by="worker_ended")
            else:
                self._settle(unit, row, "open", state="answered", decision=answered, by="worker_chat")

        await self.service.run(work)

    # --- Answering -------------------------------------------------------------------------------------

    async def answer(
        self, *, approval_id: str, dispatch_id: str, decision: Decision, reason: str | None,
        by: By, caller_session_id: str | None,
    ) -> dict:
        """Answer an open approval. The first answer wins; the same answer again gives the same
        receipt. A coordinator's reason reaches the worker as a message of its own."""
        if decision not in OPTIONS or by not in ("person", "coordinator"):
            raise ValueError(f"invalid answer: {decision!r} by {by!r}")
        reason = (reason or "").strip() or None
        if reason is not None and len(reason) > REASON_MAX:
            raise OrchestrationError(
                "invalid_argument", texts.APPROVAL_REASON_TOO_LONG.format(limit=REASON_MAX),
                {"effects_applied": False},
            )

        def claim(unit: "Unit") -> dict:
            dispatch = require_dispatch(unit.conn, dispatch_id)
            # Who asks comes first, as in Orca: someone who may not answer learns nothing of it.
            if by == "coordinator":
                self._coordinator_of(unit, caller_session_id, dispatch)
            if dispatch["status"] != "dispatched":
                raise OrchestrationError(
                    "dispatch_inactive", texts.APPROVAL_DISPATCH_INACTIVE.format(dispatch_id=dispatch_id),
                    {"dispatch_id": dispatch_id, "effects_applied": False},
                )
            if by == "coordinator":
                self._coordinator_may(unit, decision, reason, approval_id)
            row = self._named(unit.conn, dispatch_id, approval_id)
            if row is None or row["dispatch_id"] != dispatch_id:
                raise _not_open(approval_id)
            if row["state"] != "open":
                saved = json.loads(row["outcome"] or "{}")
                if row["state"] == "answered" and saved.get("by") == by and saved.get("decision") == decision:
                    return {"receipt": self._receipt(unit.conn, row, saved)}
                raise _not_open(approval_id)
            unit.conn.execute(
                "UPDATE orch_approvals SET state = 'answered', outcome = ?, closed_at = ?"
                " WHERE approval_id = ? AND state = 'open'",
                (_outcome(decision, by, reason), int(unit.clock()), row["approval_id"]),
            )
            return {"session_id": dispatch["assignee_session_id"], "approval_id": row["approval_id"]}

        claimed = await self.service.run(claim)
        if "receipt" in claimed:
            return claimed["receipt"]
        approval_id = claimed["approval_id"]  # the current one, whichever the caller named

        from claudio_maestro.sessions import PromptNotFoundError, SessionNotFoundError

        try:
            self.sessions.get(claimed["session_id"] or "").resolve_prompt(approval_id, OPTIONS[decision])
        except (PromptNotFoundError, SessionNotFoundError):
            # Answered elsewhere, or the conversation is gone: nobody is waiting for this any more.
            await self.service.run(lambda unit: self._close_gone(unit, approval_id))
            raise _not_open(approval_id) from None
        except Exception:
            await self.service.run(lambda unit: self._reopen(unit, approval_id))
            raise

        def finish(unit: "Unit") -> dict:
            row = self._get(unit.conn, approval_id) or {}
            dispatch = get_dispatch(unit.conn, dispatch_id) or {}
            if by == "coordinator" and reason:
                self._mail_reason(unit, dispatch, approval_id, row, decision, reason, caller_session_id)
            self._fyi(unit, dispatch, row, decision, by, reason)
            return self._receipt(unit.conn, row, {"decision": decision, "by": by, "reason": reason})

        return await self.service.run(finish)

    @staticmethod
    def _coordinator_of(unit: "Unit", caller_session_id: str | None, dispatch: dict) -> None:
        """Only the coordinator of the Dispatch's Run answers for a coordinator (REF 6.3)."""
        sender = identify(unit.conn, caller_session_id)
        if sender.session_id is None or dispatch["run_id"] not in {run["id"] for run in sender.runs}:
            raise OrchestrationError("forbidden", texts.WORKER_NOT_YOURS, {"effects_applied": False})

    @staticmethod
    def _coordinator_may(unit: "Unit", decision: str, reason: str | None, approval_id: str) -> None:
        """What a coordinator may answer, and with what (REF 6.3)."""
        if decision == "allow" and not unit.settings.coordinator_approvals:
            raise OrchestrationError(
                "approval_requires_person", texts.APPROVAL_REQUIRES_PERSON.format(approval_id=approval_id),
                {"approval_id": approval_id, "effects_applied": False},
            )
        if reason is None:
            raise OrchestrationError(
                "invalid_argument", texts.APPROVAL_REASON_MISSING, {"effects_applied": False}
            )

    def _mail_reason(
        self, unit: "Unit", dispatch: dict, approval_id: str, row: dict, decision: str, reason: str,
        caller_session_id: str | None,
    ) -> dict:
        """The coordinator's reason, to the worker, as a message of its own and once. It comes from
        the conversation that answered, as Orca's does (the Run when that is not known)."""
        title = json.loads(row.get("summary") or "{}").get("title") or ""
        message = insert_message(
            unit.conn,
            run_id=dispatch["run_id"],
            from_address=(
                session_address(caller_session_id) if caller_session_id else run_address(dispatch["run_id"])
            ),
            to_address=dispatch_address(dispatch["id"]),
            subject=texts.APPROVAL_REASON_SUBJECT[decision].format(title=title),
            body=reason,
            type="status",
            message_id=self._reason_id(dispatch["id"], approval_id),
            clock=unit.clock,
        )
        unit.wake.append(message)
        return message

    @staticmethod
    def _reason_id(dispatch_id: str, approval_id: str) -> str:
        return stable_report_id("msg_stop", dispatch_id, f"approval:{approval_id}:reason")

    def _receipt(self, conn: sqlite3.Connection, row: dict, saved: dict) -> dict:
        reason_mail = get_message(conn, self._reason_id(row["dispatch_id"], row["approval_id"]))
        return {
            "approvalId": row["approval_id"],
            "dispatchId": row["dispatch_id"],
            "decision": saved["decision"],
            "option": OPTIONS[saved["decision"]],
            "reasonMessageId": reason_mail["id"] if reason_mail and saved.get("by") == "coordinator" else None,
        }

    # --- Closing ---------------------------------------------------------------------------------------

    @staticmethod
    def _get(conn: sqlite3.Connection, approval_id: str) -> dict | None:
        row = conn.execute("SELECT * FROM orch_approvals WHERE approval_id = ?", (approval_id,)).fetchone()
        return dict(row) if row else None

    def _named(self, conn: sqlite3.Connection, dispatch_id: str, approval_id: str) -> dict | None:
        """The approval of a Dispatch by the id the coordinator was told: its current one, or an
        earlier one it had before a restart asked the same request again."""
        row = self._get(conn, approval_id)
        if row is not None:
            return row
        rows = conn.execute(
            "SELECT * FROM orch_approvals WHERE dispatch_id = ? AND summary LIKE ? ORDER BY rowid",
            (dispatch_id, f'%"{approval_id}"%'),
        ).fetchall()
        for found in rows:
            if approval_id in json.loads(found["summary"] or "{}").get("previous", []):
                return dict(found)
        return None

    def _settle(
        self, unit: "Unit", row: dict, expected: str, *, state: str, decision: str | None, by: str,
        reason: str | None = None,
    ) -> bool:
        """Move an approval from `expected` to `state` with its outcome and tell the coordinator.
        False when it was not in `expected` any more (someone settled it first)."""
        changed = unit.conn.execute(
            "UPDATE orch_approvals SET state = ?, outcome = ?, closed_at = ?"
            " WHERE approval_id = ? AND state = ?",
            (state, _outcome(decision, by, reason), int(unit.clock()), row["approval_id"], expected),
        ).rowcount
        if changed:
            dispatch = get_dispatch(unit.conn, row["dispatch_id"]) or {}
            self._fyi(unit, dispatch, row, decision, by, reason)
        return bool(changed)

    def _close_gone(self, unit: "Unit", approval_id: str) -> None:
        """The request was gone when this answer reached the session. If the person answered it
        in the worker's chat meanwhile, that is how it ended; otherwise nobody is left to answer."""
        row = self._get(unit.conn, approval_id)
        if row is None:
            return
        chat = CHAT_DECISIONS.get(self._chat_answers.get(approval_id) or "")
        if chat is not None:
            self._settle(unit, row, "answered", state="answered", decision=chat, by="worker_chat")
        else:
            self._settle(unit, row, "answered", state="closed", decision=None, by="worker_ended")

    def _reopen(self, unit: "Unit", approval_id: str) -> None:
        unit.conn.execute(
            "UPDATE orch_approvals SET state = 'open', outcome = NULL, closed_at = NULL"
            " WHERE approval_id = ? AND state = 'answered'",
            (approval_id,),
        )

    def _fyi(
        self, unit: "Unit", dispatch: dict, row: dict, decision: str | None, by: str, reason: str | None
    ) -> None:
        """Tell the coordinator how a request ended: once per approval, a message of normal
        priority that needs nothing from it (REF 6.2)."""
        if not dispatch:
            return
        message_id = stable_report_id("msg_stop", dispatch["id"], f"approval-closed:{row['approval_id']}")
        if get_message(unit.conn, message_id) is not None:
            return
        summary = json.loads(row.get("summary") or "{}")
        task = get_task(unit.conn, dispatch["task_id"]) or {}
        worker = f"maestro_session_id:{dispatch['assignee_session_id']}"
        closed = decision is None
        message = insert_message(
            unit.conn,
            run_id=dispatch["run_id"],
            from_address=f"{SYSTEM_SENDER}{dispatch['id']}",
            to_address=report_mailbox(unit.conn, dispatch),
            subject=texts.SUBJECT_APPROVAL_CLOSED if closed else texts.SUBJECT_APPROVAL_ANSWERED,
            body=texts.approval_outcome(
                decision=decision, by=by, approval_id=row["approval_id"], worker=worker,
                title=summary.get("title") or "", reason=reason,
            ),
            type="status",
            payload={
                "taskId": dispatch["task_id"], "dispatchId": dispatch["id"], "handle": worker,
                "approvalId": row["approval_id"], "task": texts.task_label(
                    task.get("task_title", ""), task.get("id", dispatch["task_id"])
                ),
                "outcome": {"decision": decision, "by": by, "reason": reason},
            },
            message_id=message_id,
            clock=unit.clock,
        )
        unit.wake.append(message)

    # --- After a restart -------------------------------------------------------------------------------

    async def reconcile(self) -> None:
        """Settle the approvals after a restart. The requests the workers still wait on are taken
        up first (the same one asked again under a new id keeps its approval, a new one is
        recorded and told); then the approvals whose request the session no longer has are
        closed, since nobody can answer them."""
        await self.adopt()

        def load(unit: "Unit") -> list[dict]:
            rows = unit.conn.execute(
                "SELECT o.approval_id, d.assignee_session_id AS session_id FROM orch_approvals o"
                " JOIN orch_dispatches d ON d.id = o.dispatch_id WHERE o.state = 'open'"
            ).fetchall()
            return [dict(row) for row in rows]

        open_ones = await self.service.read(load)
        gone = [
            row["approval_id"] for row in open_ones
            if row["approval_id"] not in self.pending(row["session_id"] or "")
        ]
        if not gone:
            return

        def work(unit: "Unit") -> None:
            for approval_id in gone:
                row = self._get(unit.conn, approval_id)
                if row is not None:
                    self._settle(unit, row, "open", state="closed", decision=None, by="worker_ended")

        await self.service.run(work)

    async def adopt(self) -> None:
        """Record what the workers wait on and has no approval yet: the requests that came back
        with the conversations (the agentd gives them again, with new ids) before the
        orchestration was watching."""

        def load(unit: "Unit") -> list[str]:
            marks = ", ".join("?" for _ in WORKING_STATES)
            rows = unit.conn.execute(
                "SELECT DISTINCT d.assignee_session_id AS session_id FROM orch_dispatches d"
                " JOIN orch_workers w ON w.dispatch_id = d.id"
                f" WHERE d.status = 'dispatched' AND d.assignee_session_id IS NOT NULL"
                f" AND w.state IN ({marks})",
                WORKING_STATES,
            ).fetchall()
            return [row["session_id"] for row in rows]

        for session_id in await self.service.read(load):
            for prompt in self._pending_prompts(session_id).values():
                if prompt.kind != "tool":
                    continue
                request = prompt.to_dict()
                try:
                    await self.service.turnstops.run_in_order(
                        session_id, lambda s=session_id, r=request: self._record_request(s, r)
                    )
                except Exception:
                    logger.exception("Falha ao registrar um pedido de permissão pendente")
