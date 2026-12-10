"""The `orchestration.*` methods of the runtime socket: runs, tasks, gates, dispatch and reset.

Each method validates its parameters like Orca's zod contracts, applies the authority rules of
the caller, runs whole in one transaction (`OrchestrationService.run`) and answers with Orca's
fields plus a `next` hint. Refusals are `OrchestrationError`s; the transport keeps the code of the
ones Orca lets through and shows the rest as `runtime_error` with their data intact.
The mail commands (`send`, `check`, `inbox`, `reply`, `ask`) live in `rpc_mail.py`.
"""

import asyncio
import functools
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from typing import Any

from claudio_maestro.orchestration import (
    Listener,
    OrchestrationService,
    Unit,
    texts,
    views,
)
from claudio_maestro.orchestration import params as arguments
from claudio_maestro.orchestration.access import (
    Sender,
    coordinated_run,
    identify,
    inspected_run,
)
from claudio_maestro.orchestration.addressing import (
    UNBOUND_RUN_ID,
    dispatch_address,
    parse,
    run_address,
)
from claudio_maestro.orchestration.errors import OrchestrationError
from claudio_maestro.orchestration.lifecycle import TASK_STATES
from claudio_maestro.orchestration.preamble import build_preamble
from claudio_maestro.orchestration.store.dispatches import (
    ACTIVE_WORKER_STATES,
    claim_task_for_start,
    create_dispatch,
    get_dispatch,
    latest_dispatch,
    max_depth_check,
    set_progress_note,
)
from claudio_maestro.orchestration.store.gates import (
    create_gate,
    get_gate,
    list_gates,
    resolve_gate,
)
from claudio_maestro.orchestration.store.messages import (
    insert_message,
    queue_unread_cards,
)
from claudio_maestro.orchestration.store.runs import bound_runs, create_run, use_run
from claudio_maestro.orchestration.store.tasks import (
    create_task,
    get_task,
    list_tasks,
    update_task_status,
)
from claudio_maestro.orchestration.store.workers import has_active_worker
from claudio_maestro.runtime_rpc.protocol import RpcError, SessionCaller

Handler = Callable[[Any, dict[str, Any]], Awaitable[Any]]
METHODS: dict[str, Handler] = {}

# The codes Orca lets reach the CLI by name (REF 2.0, "Códigos no transporte"); every other
# refusal reaches it as `runtime_error`, with its data.
PASSTHROUGH_CODES = frozenset({
    "run_not_found", "run_required", "consumer_fenced", "task_not_found", "task_not_startable",
    "dispatch_not_found", "dispatch_inactive", "dispatch_run_mismatch", "terminal_not_found",
    "worker_never_started", "worker_identity_changed", "agent_unconfigured",
    "worker_prompt_too_large", "terminal_is_coordinator", "terminal_busy", "terminal_kept_open",
    "question_not_found", "answer_conflict", "approval_requires_person", "approval_not_open",
    "approval_option_missing", "approval_refused", "invalid_argument", "incompatible_runtime",
    "forbidden", "legacy_read_only", "orchestration_migration_required", "operation_unknown",
    "retry_not_replayable", "mutation_ledger_full", "worker_cannot_coordinate_own_run",
    "worker_cannot_take_over_run", "nested_worker_depth_exceeded", "no_active_sender_terminal",
    "request_mismatch", "check_connection_closed", "ask_connection_closed",
    "bots_disabled", "bot_not_found", "bot_chat_not_found", "bot_paused", "bot_self",
    "bot_request_type", "bot_request_worker", "bot_ask_waiting",
    # `worker-start --item`: the item is not there, or is closed (the codes of the bot items).
    "not_found", "item_closed",
    "unsupported_capability", "stale_delivery", "task_run_mismatch", "recipient_run_mismatch",
})


def to_rpc_error(error: OrchestrationError) -> RpcError:
    code = error.code if error.code in PASSTHROUGH_CODES else "runtime_error"
    return RpcError(code, error.message, error.data or None)


def method(name: str) -> Callable[[Handler], Handler]:
    """Register `orchestration.<name>`; refusals leave as `RpcError`s."""

    def register(handler: Handler) -> Handler:
        @functools.wraps(handler)
        async def wrapped(context: Any, params: dict[str, Any]) -> Any:
            try:
                return await handler(context, params)
            except OrchestrationError as error:
                raise to_rpc_error(error) from error

        METHODS[f"orchestration.{name}"] = wrapped
        return wrapped

    return register


def service_of(context: Any) -> OrchestrationService:
    return context.app_state.orchestration


def session_id_of(context: Any) -> str | None:
    caller = context.caller
    return caller.session_id if isinstance(caller, SessionCaller) else None


@contextmanager
def watch_client(context: Any, listener: Listener) -> Iterator[Callable[[], bool]]:
    """Wake `listener` when the client closes the connection; yields `connected()`, which a
    transaction calls just before it consumes anything for the client."""
    closed = getattr(context, "closed", None)
    relay = None
    if closed is not None:

        async def forward() -> None:
            await closed.wait()
            listener.disconnect()

        relay = asyncio.ensure_future(forward())
    try:
        yield lambda: closed is None or not closed.is_set()
    finally:
        if relay is not None:
            relay.cancel()


# --- Runs ------------------------------------------------------------------------------------------


@method("runCreate")
async def run_create(context: Any, params: dict[str, Any]) -> dict:
    objective = arguments.required_text(params, "objective", "--objective")
    service = service_of(context)
    session_id = session_id_of(context)

    def work(unit: Unit) -> dict:
        sender = identify(unit.conn, session_id)
        if session_id is None:
            coordinated_run(unit.conn, sender, None)  # the person: `run_required`
        row = unit.conn.execute(
            "SELECT p.kind AS kind FROM sessions s JOIN projects p ON p.id = s.project_id"
            " WHERE s.session_id = ?",
            (session_id,),
        ).fetchone()
        if row is None or row["kind"] == "scratch":
            raise arguments.invalid(texts.NO_PROJECT)
        return {"run": views.run(create_run(unit.conn, objective, session_id, clock=unit.clock))}

    answer = await service.run(work)
    service.cancel_waits(session_id or "")
    return answer


def _worker_run_refusal(unit: Unit, sender: Sender, run_id: str) -> None:
    """A worker cannot coordinate the Run it works in, nor one that its work started from."""
    dispatch = sender.dispatch
    if dispatch is None or dispatch["creator_session_id"] == dispatch["assignee_session_id"]:
        return
    row: dict | None = dispatch
    seen: set[str] = set()
    while row is not None and row["id"] not in seen:
        seen.add(row["id"])
        if row["run_id"] == run_id:
            text = (
                texts.RUN_USE_OWN_RUN if row["id"] == dispatch["id"] else texts.RUN_USE_STARTED_FROM
            )
            raise OrchestrationError(
                "worker_cannot_coordinate_own_run",
                text.format(dispatch_id=dispatch["id"], run_id=run_id, worked=dispatch["run_id"]),
                {"effects_applied": False, "dispatch_id": dispatch["id"]},
            )
        creator = row.get("creator_dispatch_id")
        row = get_dispatch(unit.conn, creator) if creator else None


@method("runUse")
async def run_use(context: Any, params: dict[str, Any]) -> dict:
    run_id = arguments.required_text(params, "id", "--id")
    service = service_of(context)
    session_id = session_id_of(context)

    def work(unit: Unit) -> dict:
        sender = identify(unit.conn, session_id)
        if session_id is None:
            coordinated_run(unit.conn, sender, None)
        _worker_run_refusal(unit, sender, run_id)
        run = use_run(unit.conn, run_id, session_id or "", clock=unit.clock)
        if session_id and queue_unread_cards(unit.conn, run_address(run_id), session_id):
            # The mail the Run's mailbox owes is the new coordinator's now, as new mail would be
            # (Orca: "the former coordinator's waiting report cards are the new one's mail now").
            unit.deliver.append(session_id)
        return {"run": views.run(run)}

    answer = await service.run(work)
    service.cancel_waits(session_id or "")
    return answer


@method("runCurrent")
async def run_current(context: Any, params: dict[str, Any]) -> dict:
    session_id = session_id_of(context)

    def work(unit: Unit) -> dict:
        runs = bound_runs(unit.conn, session_id) if session_id else []
        return {"run": views.run(runs[0]) if runs else None}

    return await service_of(context).read(work)


@method("runList")
async def run_list(context: Any, params: dict[str, Any]) -> dict:
    limit = arguments.integer(params, "limit", low=1, high=100) or 10

    def work(unit: Unit) -> dict:
        rows = unit.conn.execute(
            "SELECT * FROM orch_runs WHERE retired_at IS NULL AND id <> ?"
            " ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (UNBOUND_RUN_ID, limit),
        ).fetchall()
        return {"runs": [dict(row) for row in rows], "count": len(rows)}

    return await service_of(context).read(work)


@method("runShow")
async def run_show(context: Any, params: dict[str, Any]) -> dict:
    run_id = arguments.text(params, "id")
    session_id = session_id_of(context)

    def work(unit: Unit) -> dict:
        run = inspected_run(unit.conn, identify(unit.conn, session_id), run_id)
        counts = unit.conn.execute(
            "SELECT status, COUNT(*) AS n FROM orch_tasks WHERE run_id = ? GROUP BY status",
            (run["id"],),
        ).fetchall()
        return {"run": run, "taskCounts": {row["status"]: row["n"] for row in counts}}

    return await service_of(context).read(work)


# --- Tasks ---------------------------------------------------------------------------------------


def _task_view(unit: Unit, task: dict) -> dict:
    """The Task with the Dispatch it is on (or was last on) and who works it."""
    dispatch = latest_dispatch(unit.conn, task["id"])
    return {
        **task,
        "dispatch_id": dispatch["id"] if dispatch else None,
        "assignee_session_id": dispatch["assignee_session_id"] if dispatch else None,
    }


@method("taskCreate")
async def task_create(context: Any, params: dict[str, Any]) -> dict:
    spec = arguments.required_text(params, "spec", "--spec")
    deps = arguments.task_ids(params)
    title = arguments.text(params, "task_title", flag="--task-title")
    display = arguments.text(params, "display_name", flag="--display-name")
    parent = arguments.text(params, "parent")
    run_id = arguments.text(params, "run")
    session_id = session_id_of(context)

    def work(unit: Unit) -> dict:
        run = coordinated_run(unit.conn, identify(unit.conn, session_id), run_id)
        task = create_task(
            unit.conn, run["id"], spec, title=title, display_name=display, deps=deps,
            parent_id=parent, created_by=session_id, clock=unit.clock,
        )
        return {"task": task}

    return await service_of(context).run(work)


@method("taskList")
async def task_list(context: Any, params: dict[str, Any]) -> dict:
    status = arguments.choice(params, "status", TASK_STATES, texts.INVALID_STATUS)
    ready = arguments.boolean(params, "ready")
    brief = arguments.boolean(params, "brief")
    run_id = arguments.text(params, "run")
    session_id = session_id_of(context)

    def work(unit: Unit) -> dict:
        run = inspected_run(unit.conn, identify(unit.conn, session_id), run_id)
        tasks = list_tasks(unit.conn, run["id"], status=status, ready=ready, brief=brief)
        return {"tasks": [_task_view(unit, task) for task in tasks], "count": len(tasks)}

    return await service_of(context).read(work)


@method("taskUpdate")
async def task_update(context: Any, params: dict[str, Any]) -> dict:
    task_id = arguments.text(params, "id")
    status = arguments.choice(params, "status", TASK_STATES, texts.INVALID_STATUS)
    result = arguments.text(params, "result")
    note = arguments.text(params, "note")
    run_id = arguments.text(params, "run")
    session_id = session_id_of(context)
    if status is not None and note is not None:
        raise arguments.invalid(texts.NOTE_ONLY_STATUS_OR_NOTE)
    if status is None and note is None:
        raise arguments.invalid(texts.MISSING_FLAG.format(flag=texts.FLAG_STATUS_OR_NOTE))
    if result is not None and status is None:
        raise arguments.invalid(texts.RESULT_NEEDS_STATUS)
    if note is not None and not 1 <= len(note.strip()) <= 500:
        raise arguments.invalid(texts.NOTE_LENGTH.format(max=500))
    if status is not None and task_id is None:
        raise arguments.invalid(texts.MISSING_FLAG.format(flag="--id"))

    def work(unit: Unit) -> dict:
        sender = identify(unit.conn, session_id)
        if note is not None:
            return _record_note(unit, sender, task_id, note)
        run = coordinated_run(unit.conn, sender, run_id)
        task = get_task(unit.conn, task_id or "")
        if task is None or task["run_id"] != run["id"]:
            raise OrchestrationError(
                "task_not_found", texts.TASK_NOT_FOUND.format(task_id=task_id), {"task_id": task_id}
            )
        updated = update_task_status(
            unit.conn, task["id"], status or "", result,
            active_worker=lambda target: has_active_worker(unit.conn, target), clock=unit.clock,
        )
        dispatch = latest_dispatch(unit.conn, task["id"])
        _wake_askers(unit, task["id"])
        return {"task": updated, **({"dispatchId": dispatch["id"]} if dispatch else {})}

    return await service_of(context).run(work)


def _wake_askers(unit: Unit, task_id: str) -> None:
    """Settling a Task closes the questions of its Dispatches: wake whoever waits on them."""
    rows = unit.conn.execute("SELECT id FROM orch_dispatches WHERE task_id = ?", (task_id,)).fetchall()
    unit.poke.extend(dispatch_address(row["id"]) for row in rows)


def _record_note(unit: Unit, sender: Sender, task_id: str | None, note: str) -> dict:
    """The passive progress line of the Dispatch the caller works: nobody is woken."""
    dispatch = sender.dispatch
    if dispatch is None:
        if sender.runs:
            raise OrchestrationError("forbidden", texts.COORDINATORS_NO_NOTES)
        raise OrchestrationError("dispatch_inactive", texts.NOTE_NEEDS_DISPATCH)
    if task_id is not None and task_id != dispatch["task_id"]:
        raise OrchestrationError("forbidden", texts.NOTE_NOT_YOUR_TASK.format(task_id=task_id))
    set_progress_note(unit.conn, dispatch["id"], note, clock=unit.clock)
    task = get_task(unit.conn, dispatch["task_id"]) or {}
    updated = get_dispatch(unit.conn, dispatch["id"]) or {}
    return {
        "task": task,
        "dispatchId": dispatch["id"],
        "note": updated["progress_note"],
        "updatedAt": updated["progress_updated_at"],
    }


# --- Gates ---------------------------------------------------------------------------------------


@method("gateCreate")
async def gate_create(context: Any, params: dict[str, Any]) -> dict:
    task_id = arguments.required_text(params, "task", "--task")
    question = arguments.required_text(params, "question", "--question")
    options = arguments.option_list(params)
    run_id = arguments.text(params, "run")
    session_id = session_id_of(context)

    def work(unit: Unit) -> dict:
        run = coordinated_run(unit.conn, identify(unit.conn, session_id), run_id)
        task = get_task(unit.conn, task_id)
        if task is not None and task["run_id"] != run["id"]:
            raise OrchestrationError(
                "task_not_found", texts.TASK_NOT_FOUND.format(task_id=task_id), {"task_id": task_id}
            )
        gate = create_gate(
            unit.conn, task_id, question, options,
            active_worker=lambda target: has_active_worker(unit.conn, target), clock=unit.clock,
        )
        _wake_askers(unit, task_id)
        return {"gate": gate}

    return await service_of(context).run(work)


@method("gateResolve")
async def gate_resolve(context: Any, params: dict[str, Any]) -> dict:
    gate_id = arguments.required_text(params, "id", "--id")
    resolution = arguments.required_text(params, "resolution", "--resolution")
    run_id = arguments.text(params, "run")
    session_id = session_id_of(context)

    def work(unit: Unit) -> dict:
        run = coordinated_run(unit.conn, identify(unit.conn, session_id), run_id)
        gate = get_gate(unit.conn, gate_id)
        if gate is not None and gate["run_id"] != run["id"]:
            gate = None  # a gate of another Run is not there for this caller
        if gate is None:
            raise OrchestrationError(
                "gate_not_found", texts.GATE_NOT_FOUND.format(gate_id=gate_id), {"gate_id": gate_id}
            )
        return {"gate": resolve_gate(unit.conn, gate_id, resolution, clock=unit.clock)}

    return await service_of(context).run(work)


@method("gateList")
async def gate_list(context: Any, params: dict[str, Any]) -> dict:
    task_id = arguments.text(params, "task")
    status = arguments.choice(
        params, "status", ("pending", "resolved", "timeout"), texts.INVALID_STATUS
    )
    run_id = arguments.text(params, "run")
    session_id = session_id_of(context)

    def work(unit: Unit) -> dict:
        run = inspected_run(unit.conn, identify(unit.conn, session_id), run_id)
        gates = list_gates(unit.conn, run["id"], task_id=task_id, status=status)
        return {"gates": gates, "count": len(gates)}

    return await service_of(context).read(work)


# --- Dispatch --------------------------------------------------------------------------------------


def _preamble(unit: Unit, run: dict, task: dict, dispatch_id: str, worker: str, depth: int) -> str:
    return build_preamble(
        coordinator_session_id=run["coordinator_session_id"] or "",
        worker_session_id=worker,
        task_id=task["id"],
        dispatch_id=dispatch_id,
        spec=task["spec"],
        can_dispatch_sub_workers=depth < unit.settings.nested_worker_max_depth,
        unread_mail=False,
        base_drift=None,
    )


@method("dispatch")
async def dispatch(context: Any, params: dict[str, Any]) -> dict:
    task_id = arguments.required_text(params, "task", "--task")
    target = arguments.text(params, "to")
    dry_run = arguments.boolean(params, "dry_run")
    with_preamble = arguments.boolean(params, "return_preamble")
    run_id = arguments.text(params, "run")
    session_id = session_id_of(context)
    inject = arguments.boolean(params, "inject")
    if target is None and not dry_run:
        raise arguments.invalid(texts.DISPATCH_NEEDS_TO)

    def work(unit: Unit) -> dict:
        sender = identify(unit.conn, session_id)
        run = coordinated_run(unit.conn, sender, run_id)
        task = get_task(unit.conn, task_id)
        if task is None or task["run_id"] != run["id"]:
            raise OrchestrationError(
                "task_not_found", texts.TASK_NOT_FOUND.format(task_id=task_id), {"task_id": task_id}
            )
        depth = max_depth_check(
            (sender.dispatch["depth"] + 1) if sender.dispatch else 1,
            unit.settings.nested_worker_max_depth,
        )
        if dry_run:
            claim_task_for_start(unit.conn, task_id)
            preview = {"id": "ctx_dryrun", "task_id": task_id, "run_id": run["id"], "depth": depth}
            answer: dict[str, Any] = {"dispatch": {**preview, "status": "pending"}, "dryRun": True}
            if with_preamble:
                answer["preamble"] = _preamble(unit, run, task, "ctx_dryrun", target or "", depth)
            return answer
        parsed = parse(target or "")
        if parsed is None or parsed[0] != "session":
            raise OrchestrationError(
                "terminal_not_found", texts.RECIPIENT_NOT_FOUND.format(to=target)
            )
        worker = parsed[1]
        if worker == session_id:
            raise OrchestrationError(
                "terminal_is_coordinator", texts.DISPATCH_SELF.format(session_id=worker)
            )
        if unit.conn.execute("SELECT 1 FROM sessions WHERE session_id = ?", (worker,)).fetchone() is None:
            raise OrchestrationError(
                "terminal_not_found", texts.DISPATCH_SESSION_NOT_FOUND.format(to=target)
            )
        created = create_dispatch(
            unit.conn, task_id, worker, creator_session_id=session_id,
            creator_dispatch_id=sender.dispatch["id"] if sender.dispatch else None,
            depth=depth, status="dispatched", clock=unit.clock,
        )
        answer = {"dispatch": created, "injected": inject}
        body = _preamble(unit, run, task, created["id"], worker, depth)
        if inject:
            # `--inject` types the Task into the conversation, as a card of mail from the Run;
            # without it the Dispatch only records who works the Task.
            mail = insert_message(
                unit.conn, run_id=run["id"], from_address=run_address(run["id"]),
                to_address=dispatch_address(created["id"]),
                subject=texts.DISPATCH_SUBJECT.format(task_id=task_id), body=body,
                type="dispatch", payload={"taskId": task_id, "dispatchId": created["id"]},
                clock=unit.clock,
            )
            unit.wake.append(mail)
            answer["messageId"] = mail["id"]
        if with_preamble:
            answer["preamble"] = body
        return answer

    return await service_of(context).run(work)


@method("dispatchShow")
async def dispatch_show(context: Any, params: dict[str, Any]) -> dict:
    task_id = arguments.text(params, "task")
    with_preamble = arguments.boolean(params, "preamble")
    run_id = arguments.text(params, "run")
    session_id = session_id_of(context)
    if task_id is None:
        raise OrchestrationError("task_required", texts.TASK_REQUIRED)

    def work(unit: Unit) -> dict:
        run = inspected_run(unit.conn, identify(unit.conn, session_id), run_id)
        task = get_task(unit.conn, task_id)
        if task is None or task["run_id"] != run["id"]:
            raise OrchestrationError(
                "task_not_found", texts.TASK_NOT_FOUND.format(task_id=task_id), {"task_id": task_id}
            )
        latest = latest_dispatch(unit.conn, task_id)
        answer: dict[str, Any] = {"dispatch": latest}
        if with_preamble:
            answer["preamble"] = _preamble(
                unit, run, task, latest["id"] if latest else "ctx_preview",
                (latest or {}).get("assignee_session_id") or "", (latest or {}).get("depth") or 1,
            )
        return answer

    return await service_of(context).read(work)


# --- Reset ---------------------------------------------------------------------------------------------


def _count(unit: Unit, sql: str, *args: Any) -> int:
    return unit.conn.execute(sql, args).fetchone()[0]


@method("reset")
async def reset(context: Any, params: dict[str, Any]) -> dict:
    scopes = [name for name in ("all", "tasks", "messages") if arguments.boolean(params, name)]
    if len(scopes) != 1:
        raise arguments.invalid(texts.RESET_ONE_SCOPE)
    scope = scopes[0]

    def work(unit: Unit) -> dict:
        marks = ", ".join("?" for _ in ACTIVE_WORKER_STATES)
        removed = {
            "runs": 0,
            "tasks": _count(unit, "SELECT COUNT(*) FROM orch_tasks") if scope != "messages" else 0,
            "dispatches": (
                _count(unit, "SELECT COUNT(*) FROM orch_dispatches") if scope != "messages" else 0
            ),
            "workers": _count(unit, "SELECT COUNT(*) FROM orch_workers") if scope != "messages" else 0,
            "messages": _count(unit, "SELECT COUNT(*) FROM orch_messages") if scope != "tasks" else 0,
        }
        running = (
            _count(unit, f"SELECT COUNT(*) FROM orch_workers WHERE state IN ({marks})", *ACTIVE_WORKER_STATES)
            if scope != "messages"
            else 0
        )
        removed["runs"] = (
            _count(unit, "SELECT COUNT(DISTINCT run_id) FROM orch_tasks") if scope == "tasks" else 0
        )
        if scope == "all":
            removed["runs"] = _count(unit, "SELECT COUNT(*) FROM orch_runs")
            unit.conn.execute("DELETE FROM orch_runs")
        elif scope == "tasks":
            # Gates, Dispatches (with their workers, questions and approvals) and Tasks go.
            unit.conn.execute("DELETE FROM orch_gates")
            unit.conn.execute("DELETE FROM orch_dispatches")
            unit.conn.execute("DELETE FROM orch_tasks")
        else:
            unit.conn.execute("DELETE FROM orch_deliveries")
            unit.conn.execute("DELETE FROM orch_messages")
        return {"scope": scope, "removed": removed, "next": views.reset_next(scope, removed, running)}

    return await service_of(context).run(work)


# The mail and worker commands register themselves on import.
from claudio_maestro.orchestration import rpc_mail, rpc_workers  # noqa: E402,F401

__all__ = ["METHODS", "method", "service_of", "session_id_of", "to_rpc_error"]
