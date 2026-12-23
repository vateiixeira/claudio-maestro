"""The mail commands of the runtime socket: `send`, `check`, `inbox`, `reply` and `ask`."""

import asyncio
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from claudio_maestro.bots import texts as bot_texts
from claudio_maestro.orchestration import Unit, texts, views
from claudio_maestro.orchestration import params as arguments
from claudio_maestro.orchestration.access import (
    Sender,
    coordinated_run,
    identify,
    inspected_run,
)
from claudio_maestro.orchestration.addressing import (
    PROVIDER_GROUPS,
    dispatch_address,
    ensure_unbound_run,
    group_recipients,
    live_dispatches,
    parse,
    report_mailbox,
    run_address,
    session_address,
)
from claudio_maestro.orchestration.delivery import report_hint, resolve_session
from claudio_maestro.orchestration.errors import OrchestrationError
from claudio_maestro.orchestration.rpc import (
    method,
    service_of,
    session_id_of,
    watch_client,
)
from claudio_maestro.orchestration.store.dispatches import (
    ACTIVE_DISPATCH_STATES,
    get_dispatch,
    get_worker,
    heartbeat,
    set_progress_note,
    settle_worker_report,
)
from claudio_maestro.orchestration.store.messages import (
    MESSAGE_TYPES,
    PRIORITIES,
    bot_request_ids,
    get_message,
    inbox,
    insert_message,
    peek,
    retract_for_messages,
    sender_names,
    take_delivery,
)
from claudio_maestro.orchestration.store.questions import (
    answer_question,
    create_question,
    get_question,
)
from claudio_maestro.orchestration.store.runs import get_run, resolve_run
from claudio_maestro.orchestration.store.tasks import get_task
from claudio_maestro.orchestration.workers import FOLLOW_UP_TYPES, PendingFollowUp

if TYPE_CHECKING:
    from claudio_maestro.bots.errors import BotError

logger = logging.getLogger(__name__)

CHECK_WAIT_DEFAULT_MS = 120_000
CHECK_WAIT_MAX_MS = 3_600_000
ASK_WAIT_DEFAULT_MS = 600_000
ASK_WAIT_MAX_MS = 1_800_000
NOTE_MAX = 500
INTERRUPT_PROVIDERS = ("claude", "codex", "kimi")
# Messages that move the Dispatch itself (reports, asks for a decision) never interrupt a turn.
INTERRUPT_REFUSED_TYPES = ("worker_done", "heartbeat", "escalation", "decision_gate")


# --- Who and where ---------------------------------------------------------------------------------


def own_mailboxes(sender: Sender) -> list[str]:
    """The mailboxes a session reads, most specific first: its Dispatch, its Runs, its own."""
    boxes = []
    if sender.dispatch:
        boxes.append(dispatch_address(sender.dispatch["id"]))
    boxes.extend(run_address(run["id"]) for run in sender.runs)
    if sender.session_id:
        boxes.append(session_address(sender.session_id))
    return boxes


def sender_address(sender: Sender) -> str:
    if sender.dispatch:
        return dispatch_address(sender.dispatch["id"])
    if sender.run:
        return run_address(sender.run["id"])
    if sender.latest:
        return dispatch_address(sender.latest["id"])
    return session_address(sender.session_id or "")


def sender_run_id(unit: Unit, sender: Sender) -> str:
    """The Run the mail of this sender belongs to (the placeholder Run when it has none)."""
    if sender.dispatch:
        return sender.dispatch["run_id"]
    if sender.run:
        return sender.run["id"]
    if sender.latest:
        return sender.latest["run_id"]
    return ensure_unbound_run(unit.conn, unit.clock())


def require_sender(sender: Sender) -> str:
    if sender.session_id is None:
        raise OrchestrationError("no_active_sender_terminal", texts.NO_SENDER)
    return sender.session_id


# --- send ----------------------------------------------------------------------------------------------


class _FollowUp(Exception):
    """The recipient is a worker that finished: the message becomes its next Task."""

    def __init__(self, target: dict) -> None:
        super().__init__(target["id"])
        self.target = target


def format_status_note(subject: str, body: str) -> str:
    """A status subject and body as one bounded passive progress note."""
    clean_subject = " ".join(subject.split())
    clean_body = " ".join(body.split())
    if clean_body and clean_body != clean_subject:
        combined = f"{clean_subject}: {clean_body}" if clean_subject else clean_body
    else:
        combined = clean_subject
    return combined if len(combined) <= NOTE_MAX else combined[: NOTE_MAX - 1] + "…"


def _is_own_coordinator(unit: Unit, dispatch: dict, to: str) -> bool:
    """Whether `to` is where the worker of `dispatch` reports: its Run, the Dispatch or the
    conversation that started it, or the conversation that coordinates the Run."""
    targets = {run_address(dispatch["run_id"]), report_mailbox(unit.conn, dispatch)}
    if dispatch.get("creator_dispatch_id"):
        targets.add(dispatch_address(dispatch["creator_dispatch_id"]))
    if dispatch.get("creator_session_id"):
        targets.add(session_address(dispatch["creator_session_id"]))
    run = get_run(unit.conn, dispatch["run_id"])
    if run and run["coordinator_session_id"]:
        targets.add(session_address(run["coordinator_session_id"]))
    return to in targets


def _status_note(unit: Unit, sender: Sender, to: str, send: dict) -> dict | None:
    """A working worker's plain `status` to its own coordinator is a passive progress note: it
    is not mail and wakes nobody. A thread id (the answer to a question) or a Dispatch that is
    not `dispatched` make it mail."""
    dispatch = sender.dispatch
    if (
        send["type"] != "status"
        or send["thread_id"]
        or dispatch is None
        or dispatch["status"] != "dispatched"
        or not _is_own_coordinator(unit, dispatch, to)
    ):
        return None
    note = format_status_note(send["subject"], send["body"])
    set_progress_note(unit.conn, dispatch["id"], note, clock=unit.clock)
    updated = get_dispatch(unit.conn, dispatch["id"]) or {}
    return {
        "recorded": {
            "taskId": dispatch["task_id"],
            "dispatchId": dispatch["id"],
            "progressNote": updated["progress_note"],
            "progressUpdatedAt": updated["progress_updated_at"],
        },
        "messageIds": [],
        "recipients": 0,
        "next": texts.STATUS_NOTE_RECORDED.format(task_id=dispatch["task_id"]),
    }


def _report_ids(send: dict, sender: Sender) -> tuple[str | None, str | None, str | None]:
    """`(task_id, dispatch_id, outcome)` of a report: the payload, else the Dispatch it works."""
    payload = send["payload_object"] or {}
    dispatch_id = payload.get("dispatchId") or (sender.dispatch or {}).get("id")
    task_id = payload.get("taskId") or (sender.dispatch or {}).get("task_id")
    return task_id, dispatch_id, payload.get("outcome")


def lineage_latest(conn: Any, dispatch: dict) -> dict:
    """The newest Dispatch of the chain of follow-ups that starts at `dispatch` (itself when none
    followed it)."""
    seen = {dispatch["id"]}
    current = dispatch
    while True:
        row = conn.execute(
            "SELECT id FROM orch_dispatches WHERE follow_up_of_dispatch_id = ? ORDER BY rowid DESC LIMIT 1",
            (current["id"],),
        ).fetchone()
        if row is None or row["id"] in seen:
            return current
        seen.add(row["id"])
        current = get_dispatch(conn, row["id"]) or current
        if current["id"] != row["id"]:
            return current


def _resolve_recipient(unit: Unit, sender: Sender, to: str | None, send: dict) -> tuple[str, str]:
    """`(address, run_id)` of the one recipient; the refusals of REF 2.7."""
    if to and send["type"] in ("worker_done", "heartbeat"):
        # A report of a Dispatch goes to its report mailbox whatever `--to` says (Orca's
        # send-methods.ts); with no Dispatch behind it `--to` stands.
        named = get_dispatch(unit.conn, _report_ids(send, sender)[1] or "") or sender.dispatch
        if named is not None:
            to = report_mailbox(unit.conn, named)
    if not to:
        named = None
        if send["type"] in ("worker_done", "heartbeat"):
            named = get_dispatch(unit.conn, _report_ids(send, sender)[1] or "")
        worker = named or sender.dispatch or sender.latest
        if worker is None:
            raise OrchestrationError("run_required", texts.SEND_NEEDS_TO)
        to = report_mailbox(unit.conn, worker)
    parsed = parse(to)
    if parsed is None:
        raise OrchestrationError("terminal_not_found", texts.RECIPIENT_NOT_FOUND.format(to=to))
    kind, key = parsed
    if kind == "run":
        run = get_run(unit.conn, key)
        if run is None:
            raise OrchestrationError(
                "run_not_found", texts.RUN_NOT_FOUND.format(run_id=key), {"run_id": key}
            )
        return to, key
    if kind == "dispatch":
        target = get_dispatch(unit.conn, key)
        if target is None:
            raise OrchestrationError(
                "dispatch_not_found", texts.DISPATCH_NOT_FOUND.format(dispatch_id=key), {"dispatch_id": key}
            )
        if send["type"] in FOLLOW_UP_TYPES:
            # A message to an old Dispatch goes to the newest of its chain: mail when that one is
            # still working, a follow-up from it when it finished too.
            target = lineage_latest(unit.conn, target)
        if target["status"] not in ACTIVE_DISPATCH_STATES:
            if send["type"] in FOLLOW_UP_TYPES:
                raise _FollowUp(target)
            raise OrchestrationError(
                "dispatch_inactive", texts.FOLLOW_UP_ONLY_PLAIN, {"dispatch_id": key}
            )
        return dispatch_address(target["id"]), target["run_id"]
    exists = unit.conn.execute("SELECT 1 FROM sessions WHERE session_id = ?", (key,)).fetchone()
    if exists is None:
        raise OrchestrationError("terminal_not_found", texts.RECIPIENT_NOT_FOUND.format(to=to))
    return to, sender_run_id(unit, sender)


def _send_group(
    unit: Unit, sender: Sender, to: str, send: dict, states: dict[str, str]
) -> dict:
    if send["type"] in ("worker_done", "heartbeat"):
        raise arguments.invalid(texts.GROUP_NO_REPORT)
    own_run = (sender.dispatch or {}).get("run_id") or (sender.run or {}).get("id")
    if send["run"] and own_run and send["run"] != own_run:
        raise arguments.invalid(texts.GROUP_RUN_MISMATCH.format(group=to))
    known = to in ("@all", "@idle", *PROVIDER_GROUPS) or to.startswith("@worktree:")
    if not known:
        raise arguments.invalid(texts.UNKNOWN_GROUP.format(group=to))
    if own_run is None and not to.startswith("@worktree:"):
        raise arguments.invalid(texts.GROUP_NEEDS_RUN)

    def worktree_sessions(path: str) -> list[str]:
        rows = unit.conn.execute(
            "SELECT session_id FROM sessions WHERE COALESCE(worktree_path, cwd) = ?"
            " ORDER BY created_at, rowid",
            (path.rstrip("/") or "/",),
        ).fetchall()
        return [row["session_id"] for row in rows]

    recipients = group_recipients(
        unit.conn, to, run_id=own_run, sender_session_id=sender.session_id,
        state_of=states.get, worktree_sessions=worktree_sessions,
    )
    if not recipients:
        raise OrchestrationError("terminal_not_found", texts.RECIPIENT_GROUP_EMPTY.format(group=to))
    run_id = own_run or sender_run_id(unit, sender)
    ids = []
    for address in recipients:
        sent = _insert(unit, sender, run_id, address, send)
        ids.append(sent["id"])
    return {"messageIds": ids, "recipients": recipients, "group": True}


def _insert(unit: Unit, sender: Sender, run_id: str, to: str, send: dict) -> dict:
    message = insert_message(
        unit.conn, run_id=run_id, from_address=sender_address(sender), to_address=to,
        subject=send["subject"], body=send["body"], type=send["type"], priority=send["priority"],
        thread_id=send["thread_id"], payload=send["payload"], clock=unit.clock,
    )
    if send["type"] != "heartbeat":
        unit.wake.append(message)
    return message


def _send_one(unit: Unit, sender: Sender, to: str | None, send: dict) -> tuple[dict, OrchestrationError | None]:
    kind = send["type"]
    if kind in ("worker_done", "heartbeat"):
        require_sender(sender)
    if kind == "worker_done":
        if not send["body"].strip():
            raise arguments.invalid(texts.WORKER_DONE_EMPTY)
        if _report_ids(send, sender)[2] not in ("succeeded", "failed"):
            raise arguments.invalid(texts.WORKER_DONE_NEEDS_OUTCOME)
    address, run_id = _resolve_recipient(unit, sender, to, send)
    if kind == "status":
        note = _status_note(unit, sender, address, send)
        if note is not None:
            return note, None
    message = _insert(unit, sender, run_id, address, send)
    answer: dict[str, Any] = {
        "messageId": message["id"], "message": views.message(message),
        "messageIds": [message["id"]], "recipients": [address],
    }
    if kind == "heartbeat":
        _, dispatch_id, _ = _report_ids(send, sender)
        answer["heartbeat"] = heartbeat(unit.conn, dispatch_id or "", clock=unit.clock)
    elif kind == "worker_done":
        task_id, dispatch_id, outcome = _report_ids(send, sender)
        named = (send["payload_object"] or {}).get("dispatchId")
        begun = named or (get_worker(unit.conn, dispatch_id or "") or {}).get("state") != "starting"
        # A report that names no Dispatch is not of the follow-up the conversation has yet to be
        # given: it repeats the report that ended the last one.
        if not task_id or not dispatch_id or not begun:
            raise arguments.invalid(texts.WORKER_DONE_NEEDS_IDS)
        lifecycle = settle_worker_report(
            unit.conn, task_id=task_id, dispatch_id=dispatch_id, sender_session_id=sender.session_id,
            outcome=outcome, body=send["body"], clock=unit.clock,  # type: ignore[arg-type]
            auto_release=unit.settings.worker_auto_release,
        )
        answer["lifecycle"] = lifecycle
        if lifecycle["action"] == "settled" and not lifecycle["duplicate"]:
            worker = get_worker(unit.conn, dispatch_id)
            if worker is not None and worker["release_state"] == "armed":
                # Once it commits, the closing by itself is told whether the worker already rests.
                unit.armed.append(dispatch_id)
        if lifecycle["action"] == "rejected":
            # The report stays recorded as mail; the caller is told why it did not settle.
            return answer, OrchestrationError(
                lifecycle["code"], lifecycle["reason"],
                {"messageId": message["id"], "lifecycle": lifecycle},
            )
        answer["next"] = texts.NEXT_WORKER_DONE_RECORDED
    elif sender.dispatch is None and sender.latest and kind == "status":
        answer["next"] = texts.NEXT_FINISHED_WORKER_MAIL
    return answer, None


# The keys of a payload only the Maestro writes: the view of a request between bots (the sender it
# names is the one the banner shows) and the view of its answer.
MAESTRO_PAYLOAD_KEYS = ("botRequest", "requestId", "botAnswer")


def _without_bot_request(
    payload: str | None, payload_object: dict[str, Any] | None
) -> tuple[str | None, dict[str, Any] | None]:
    """The agent's `--payload` without the keys only the Maestro writes (`MAESTRO_PAYLOAD_KEYS`). A
    payload with none of them is left exactly as it came."""
    if not payload_object or not any(key in payload_object for key in MAESTRO_PAYLOAD_KEYS):
        return payload, payload_object
    kept = {key: value for key, value in payload_object.items() if key not in MAESTRO_PAYLOAD_KEYS}
    return (json.dumps(kept, ensure_ascii=False) if kept else None), (kept or None)


@method("send")
async def send(context: Any, params: dict[str, Any]) -> dict:
    service = service_of(context)
    to = arguments.text(params, "to")
    subject = arguments.required_text(params, "subject", "--subject")
    body = arguments.text(params, "body") or ""
    kind = arguments.choice(params, "type", MESSAGE_TYPES, texts.INVALID_TYPE) or "status"
    priority = arguments.choice(params, "priority", PRIORITIES, texts.INVALID_PRIORITY) or "normal"
    payload = arguments.text(params, "payload")
    payload_object = arguments.json_object(params)
    payload, payload_object = _without_bot_request(payload, payload_object)
    interrupt = arguments.boolean(params, "interrupt")
    if interrupt and not (to and to.startswith("dispatch:")):
        raise arguments.invalid(texts.INTERRUPT_ONLY_DISPATCH)
    if interrupt and kind in INTERRUPT_REFUSED_TYPES:
        raise arguments.invalid(texts.INTERRUPT_NO_REPORTS)
    if to and to.startswith("task:"):
        raise arguments.invalid(texts.TASK_RECIPIENT)
    send_params = {
        "subject": subject, "body": body, "type": kind, "priority": priority,
        "thread_id": arguments.text(params, "thread_id", flag="--thread-id"),
        "payload": payload, "payload_object": payload_object,
        "run": arguments.text(params, "run"),
    }
    session_id = session_id_of(context)
    chat = arguments.text(params, "chat")
    item = arguments.text(params, "item")
    parsed_to = parse(to) if to else None
    if parsed_to is not None and parsed_to[0] == "bot":
        return await _send_to_bot(context, session_id, parsed_to[1], send_params, chat, item)
    if chat is not None:
        raise arguments.invalid(bot_texts.REQUEST_CHAT_NEEDS_BOT)
    if item is not None:
        # Only a follow-up takes `--item`: the worker it gives more work to is started for that item.
        if not (to and to.startswith("dispatch:")):
            raise arguments.invalid(bot_texts.REQUEST_ITEM_NEEDS_BOT)
        if kind in ("worker_done", "heartbeat"):
            # A report writes through the lifecycle of its Dispatch: never attempted for an item.
            raise arguments.invalid(bot_texts.REQUEST_ITEM_FOLLOW_UP_ONLY)
        send_params["item"] = item
    states = service.sessions.session_states() if to and to.startswith("@idle") else {}
    resumable: dict[str, bool] = {}
    if kind == "worker_done" and session_id is not None:
        # The mail this worker did not read may continue it (`continue_unread_mail`).
        states = service.sessions.session_states()
        resumable[session_id] = await service.sessions.can_resume(session_id)
    elif to and to.startswith("dispatch:") and kind in FOLLOW_UP_TYPES:
        # Whether a worker that finished can be resumed is asked before the transaction: it reads
        # the history of the conversation, which a transaction must not wait for. It is asked of a
        # working one too: its report may land before the transaction.
        states = service.sessions.session_states()
        target_id = to.removeprefix("dispatch:")

        def latest_assignee(unit: Unit) -> str | None:
            found = get_dispatch(unit.conn, target_id)
            return lineage_latest(unit.conn, found)["assignee_session_id"] if found else None

        assignee = await service.read(latest_assignee)
        if assignee:
            resumable[assignee] = await service.sessions.can_resume(assignee)
    interrupted: dict[str, str] = {}
    continued: list[PendingFollowUp] = []

    def work(unit: Unit) -> tuple[Any, OrchestrationError | None]:
        sender = identify(unit.conn, session_id)
        require_sender(sender)
        if to and to.startswith("@"):
            return _send_group(unit, sender, to, send_params, states), None
        if interrupt:
            interrupted.update(_interrupt_target(unit, to or ""))
        try:
            answered = _send_one(unit, sender, to, send_params)
            if item is not None:
                if answered[1] is not None:
                    return answered  # the refusal of the send itself says why, as it does without `--item`
                # Not a follow-up (the worker still works, or the type gives it no more work): nothing
                # is written for a `--item` that could not start anything. What `_send_one` raises
                # (a Dispatch that is gone, one that ended and takes no such mail) comes first.
                raise arguments.invalid(bot_texts.REQUEST_ITEM_FOLLOW_UP_ONLY)
            settled = answered[0].get("lifecycle")
            if answered[1] is None and settled and not settled["duplicate"]:
                dispatch_id = _report_ids(send_params, sender)[1] or ""
                pending = service.workers.continue_unread_mail(
                    unit, dispatch_id, resumable=resumable, states=states
                )
                if pending is not None:
                    continued.append(pending)
                    # The conversation goes on with the follow-up, which arms itself when it reports.
                    unit.armed = [item for item in unit.armed if item != dispatch_id]
            return answered
        except _FollowUp as follow:
            pending = service.workers.prepare_follow_up(
                unit, sender, follow.target, send_params, resumable=resumable, states=states
            )
            return pending, None

    answer, refusal = await service.run(work)
    for pending in continued:
        service.workers.deliver_in_background(pending)
    if refusal is not None:
        raise refusal
    if isinstance(answer, PendingFollowUp):
        return await service.workers.deliver_follow_up(answer)
    if interrupt and interrupted:
        # The message is written and queued first, so the turn that ends hands it over next.
        stopped = await service.workers.interrupt_turn(interrupted["session_id"])
        answer["interrupt"] = {"interrupted": stopped}
        answer["next"] = texts.NEXT_INTERRUPTED if stopped else texts.NEXT_INTERRUPT_NOT_RUNNING
    return answer


# --- send to a bot -----------------------------------------------------------------------------------


def _refusal(error: "BotError") -> OrchestrationError:
    return OrchestrationError(error.code, error.message, error.data or None)


async def _send_to_bot(
    context: Any, session_id: str | None, ref: str, send: dict, chat: str | None, item: str | None
) -> dict:
    """`send --to bot:<name|id>` (RB D.2.2): the request lands in the bot's Home Chat, in the chat
    `--chat` names, or in a chat of its own that `--chat new` starts, titled from the subject. The
    rules and the texts are in `bots/requests.py`."""
    from claudio_maestro.bots import chats, store
    from claudio_maestro.bots import items_texts as item_texts
    from claudio_maestro.bots import requests as bot_requests
    from claudio_maestro.bots.errors import BotError

    service = service_of(context)
    bots = getattr(context.app_state, "bots", None)
    if bots is None:
        raise OrchestrationError("bots_disabled", bot_texts.REQUEST_BOTS_DISABLED)
    kind = send["type"]
    created: str | None = None
    if chat is not None and item is not None:
        # Before anything else, a status recorded on an item included.
        raise OrchestrationError("invalid_argument", bot_texts.REQUEST_CHAT_AND_ITEM)

    def look(unit: Unit) -> tuple[Any, Any]:
        """The checks of a send, before anything is made for it, and the title of a new chat."""
        sender = identify(unit.conn, session_id)
        require_sender(sender)
        acting = bot_requests.acting_sender(unit.conn, session_id)
        recorded = acting.bot_id is not None and kind == "status"
        recipient = bot_requests.resolve_recipient(
            unit.conn, ref, chat=chat, sender_session=acting.session_id,
            bots_enabled=store.bots_enabled(unit.conn), type=kind, from_worker=acting.worker,
            item=None if recorded else item, recorded=recorded,
        )
        title = None
        if recipient.new_chat:
            title = bot_requests.chat_title(
                acting.bot_id, bot_requests.sender_name(unit.conn, acting), recipient.bot.id,
                send["subject"],
            )
        return recipient, title

    async def prepare() -> Any:
        if chat is None:
            # The Home Chat is made when the bot has none (RB `withChat`).
            found = await service.read(lambda unit: store.find_bot(unit.conn, ref))
            if found is not None and not found.paused and found.chat_session_id is None:
                # A request that will be refused makes no chat, and a status a bot sends is written
                # on its own item: it lands in no chat.
                def known_sender(unit: Unit) -> Any:
                    # A sender nobody knows is refused before anything is made for it.
                    require_sender(identify(unit.conn, session_id))
                    return bot_requests.acting_sender(unit.conn, session_id)

                acting = await service.read(known_sender)
                bot_requests.check_request(
                    chat=chat, item=item, type=kind, from_worker=acting.worker
                )
                if acting.bot_id is not None and kind == "status":
                    return await service.read(look)
                if item is not None:
                    # The chat of the item may take it: the Home Chat is made only when it must be.
                    try:
                        return await service.read(look)
                    except BotError as error:
                        if error.code != "bot_chat_not_found":
                            raise
                try:
                    await chats.ensure_home_chat(bots, found)
                except BotError:
                    pass  # the checks below say why
        return await service.read(look)

    try:
        recipient, title = await prepare()
        chat_arg = chat
        if recipient.new_chat:
            created = await chats.start_side_chat(
                bots, recipient.bot, title=title, first_message=None
            )
            chat_arg = f"{chats.CHAT_ID_PREFIX}{created}"
        now = service.clock()

        def work(unit: Unit) -> Any:
            sender = identify(unit.conn, session_id)
            require_sender(sender)
            acting = bot_requests.acting_sender(unit.conn, session_id)
            recorded = acting.bot_id is not None and kind == "status"
            found = bot_requests.resolve_recipient(
                unit.conn, ref, chat=chat_arg, sender_session=acting.session_id,
                bots_enabled=store.bots_enabled(unit.conn), type=kind,
                from_worker=acting.worker, item=None if recorded else item, recorded=recorded,
            )
            if recorded:
                return _record_status(unit, session_id, acting, found, send, item)
            assert found.session_id is not None
            sent = bot_requests.admit(
                unit.conn, recipient=found, session_id=found.session_id, acting=acting,
                sender_session=sender.session_id or "", from_address=sender_address(sender),
                run_id=sender_run_id(unit, sender), purpose=kind, subject=send["subject"],
                body=send["body"], priority=send["priority"], thread_id=send["thread_id"],
                now=int(now), clock=unit.clock,
            )
            unit.wake.append(sent.message)
            return sent

        sent = await service.run(work)
        if isinstance(sent, _Recorded):
            bots.announce("bots.items_changed", {"botId": sent.bot.id})
            return sent.answer(item_texts)
    except BotError as error:
        await _close_unused_chat(bots, created)
        raise _refusal(error) from error
    except BaseException:
        await _close_unused_chat(bots, created)
        raise
    facts = bots.sessions.worker_facts(sent.session_id)
    held = (
        bot_requests.held_chat_label(sent.recipient, sent.session_id)
        if bot_requests.usage_limited(facts) else None
    )
    answer: dict[str, Any] = {
        "messageId": sent.message["id"], "message": views.message(sent.message),
        "messageIds": [sent.message["id"]], "recipients": [sent.message["to_address"]],
        "next": bot_requests.sent_next(kind, sent.recipient.bot.name, held=held),
    }
    if created is not None:
        answer["chat"] = f"{chats.CHAT_ID_PREFIX}{created}"
    return answer


@dataclass(frozen=True)
class _Recorded:
    """A status a bot sent that was written on one of its items, and not delivered."""

    bot: Any
    item: dict
    reader: str

    def answer(self, item_texts: Any) -> dict:
        return {
            "recorded": {"item": self.item["number"], "bot": self.bot.name},
            "messages": [], "recipients": 0,
            "next": item_texts.STATUS_RECORDED.format(n=self.item["number"], reader=self.reader),
        }


def _record_status(
    unit: Unit, session_id: str | None, acting: Any, recipient: Any, send: dict, item: str | None
) -> _Recorded:
    """The status of a bot to a bot is a passive note on the sender's item (`bots/status_note.py`):
    the item is chosen, and refused with the list when it is not one, before anything is written."""
    from claudio_maestro.bots import items_store as istore
    from claudio_maestro.bots import items_texts as item_texts
    from claudio_maestro.bots import requests as bot_requests
    from claudio_maestro.bots import status_note, store

    sender_bot = store.get_bot(unit.conn, acting.bot_id)
    assert sender_bot is not None and session_id is not None
    # A status to a bot that waits for the answer, or to the bot's other chat that does, is no answer.
    same_bot = recipient.bot.id == sender_bot.id
    asker_session = (
        (recipient.session_id or recipient.bot.chat_session_id) if same_bot and not acting.worker else None
    )
    if not same_bot or asker_session:
        named = None
        if item is not None and item.strip():
            ref = item.strip()
            found = (
                istore.by_number(unit.conn, int(ref)) if ref.isascii() and ref.isdigit()
                else istore.get_item(unit.conn, ref)
            )
            named = found["uid"] if found else None
        bot_requests.assert_no_waiting_ask(
            unit.conn, asker=recipient.bot, asker_session=asker_session, asked_bot_id=sender_bot.id,
            session_id=acting.session_id or "", named_uid=named, now=int(unit.clock()),
        )
    target = status_note.target_item(unit.conn, sender_bot, acting, session_id, item)
    status_note.record(
        unit.conn, target, target_name=recipient.bot.name, subject=send["subject"],
        body=send["body"], sender_label=bot_requests.sender_name(unit.conn, acting),
        now_ms=int(unit.clock() * 1000),
    )
    reader = item_texts.STATUS_READER_SELF if recipient.bot.id == sender_bot.id else recipient.bot.name
    return _Recorded(sender_bot, target, reader)


async def _close_unused_chat(bots: Any, session_id: str | None) -> None:
    """A chat `--chat new` made for a request that went nowhere is finished again."""
    if session_id is None:
        return
    try:
        await bots.sessions.update(session_id, finished=True)
    except Exception:
        logger.exception("Falha ao fechar o chat %s que ficou sem pedido", session_id)


def _interrupt_target(unit: Unit, to: str) -> dict[str, str]:
    """The conversation `--interrupt` would cancel the turn of, or nothing when the Dispatch is
    not active (a worker that finished takes the message as a follow-up instead). Providers that
    cannot interrupt a turn are refused before anything is sent."""
    parsed = parse(to)
    target = get_dispatch(unit.conn, parsed[1]) if parsed and parsed[0] == "dispatch" else None
    target = lineage_latest(unit.conn, target) if target else None
    if target is None or target["status"] not in ACTIVE_DISPATCH_STATES:
        return {}
    session_id = target["assignee_session_id"]
    row = unit.conn.execute(
        "SELECT provider FROM sessions WHERE session_id = ?", (session_id,)
    ).fetchone()
    provider = row["provider"] if row else None
    if provider not in INTERRUPT_PROVIDERS:
        raise OrchestrationError(
            "unsupported_capability", texts.INTERRUPT_UNSUPPORTED.format(provider=provider),
            {"effects_applied": False},
        )
    return {"session_id": session_id}


# --- check ---------------------------------------------------------------------------------------------------


def _resolve_mailbox(unit: Unit, sender: Sender, run_id: str | None, read_only: bool) -> dict:
    """Which mailbox `check` reads: the named Run, else the Dispatch the caller works, else the
    Run it coordinates (it takes its own direct mail with it), else its own address."""
    if sender.is_person:
        if not (read_only and run_id):
            coordinated_run(unit.conn, sender, None)
        run = inspected_run(unit.conn, sender, run_id)
        return {"mailbox": run_address(run["id"]), "generation": run["consumer_generation"], "run_id": run["id"]}
    if run_id:
        run = resolve_run(unit.conn, sender.session_id, run_id)
        return _run_mailbox(unit, sender, run)
    if sender.dispatch:
        dispatch = sender.dispatch
        return {
            "mailbox": dispatch_address(dispatch["id"]),
            "generation": dispatch["consumer_generation"],
            "run_id": dispatch["run_id"],
        }
    if sender.run:
        return _run_mailbox(unit, sender, sender.run)
    return {"mailbox": session_address(sender.session_id or ""), "generation": 0, "run_id": None}


def _run_mailbox(unit: Unit, sender: Sender, run: dict) -> dict:
    unit.conn.execute(
        "UPDATE orch_messages SET to_address = ?, run_id = ? WHERE to_address = ? AND read = 0",
        (run_address(run["id"]), run["id"], session_address(sender.session_id or "")),
    )
    return {"mailbox": run_address(run["id"]), "generation": run["consumer_generation"], "run_id": run["id"]}


def _check_next(unit: Unit, sender: Sender, mailbox: str, messages: list[dict]) -> str | None:
    if messages:
        if peek(unit.conn, mailbox, limit=1):
            return texts.NEXT_MORE_MAIL
        if any(item["type"] == "question" for item in messages):
            return texts.NEXT_FINISH_MAILBOX
        return None
    if sender.run and live_dispatches(unit.conn, sender.run["id"]):
        return texts.NEXT_AWAIT_WORKER_REPORTS
    return None


def _check_once(
    unit: Unit, session_id: str | None, check: dict, connected: Callable[[], bool] | None = None
) -> dict:
    sender = identify(unit.conn, session_id)
    box = _resolve_mailbox(unit, sender, check["run"], check["peek"] or check["all"])
    delivery_id = None
    if check["peek"] or check["all"]:
        messages = peek(unit.conn, box["mailbox"], all=check["all"], types=check["types"])
    else:
        if connected is not None and not connected():
            # The client is gone: leave the mail unread for the next `check`.
            raise OrchestrationError("check_connection_closed", texts.CHECK_CONNECTION_CLOSED)
        batch = take_delivery(
            unit.conn, box["mailbox"], box["generation"], wake_types=check["types"],
            run_id=box["run_id"], clock=unit.clock,
        )
        messages = batch["messages"] if batch else []
        delivery_id = batch["delivery"]["id"] if batch else None
    answer: dict[str, Any] = {
        "messages": [views.message(item) for item in messages],
        "count": len(messages),
        "deliveryId": delivery_id,
        "runId": box["run_id"],
    }
    if messages:
        answer["formatted"] = views.formatted_mail(
            messages, bot_request_ids(unit.conn, [item["id"] for item in messages]),
            sender_names(unit.conn, [item["from_address"] for item in messages]),
            {
                item["id"]: hint for item in messages
                if (hint := report_hint(unit.conn, item)) is not None
            },
        )
    next_hint = None if check["peek"] or check["all"] else _check_next(unit, sender, box["mailbox"], messages)
    if next_hint:
        answer["next"] = next_hint
    return answer


@method("check")
async def check(context: Any, params: dict[str, Any]) -> dict:
    service = service_of(context)
    session_id = session_id_of(context)
    modes = [name for name in ("unread", "peek", "all") if arguments.boolean(params, name)]
    if len(modes) > 1:
        raise arguments.invalid(texts.READ_MODES)
    types_text = arguments.text(params, "types")
    types = [part.strip() for part in types_text.split(",") if part.strip()] if types_text else None
    for name in types or []:
        if name not in MESSAGE_TYPES:
            raise arguments.invalid(texts.INVALID_TYPE.format(allowed=", ".join(MESSAGE_TYPES)))
    timeout_ms = arguments.integer(params, "timeout_ms", low=1, high=CHECK_WAIT_MAX_MS)
    options = {
        "run": arguments.text(params, "run"),
        "peek": arguments.boolean(params, "peek"),
        "all": arguments.boolean(params, "all"),
        "types": types,
    }
    if not arguments.boolean(params, "wait"):
        return await service.run(lambda unit: _check_once(unit, session_id, options))

    sender = await service.read(lambda unit: identify(unit.conn, session_id))
    boxes = own_mailboxes(sender)
    if options["run"]:
        boxes.append(run_address(options["run"]))
    deadline = asyncio.get_running_loop().time() + (timeout_ms or CHECK_WAIT_DEFAULT_MS) / 1000
    while True:
        with service.listen(boxes, session_id) as listener, watch_client(context, listener) as connected:
            answer = await service.run(lambda unit: _check_once(unit, session_id, options, connected))
            if answer["count"]:
                return answer
            outcome = await listener.wait(deadline - asyncio.get_running_loop().time())
        if outcome == "closed":
            raise OrchestrationError("check_connection_closed", texts.CHECK_CONNECTION_CLOSED)
        if outcome == "cancelled":
            return {**answer, "cancelled": True}
        if outcome == "timeout":
            return {**answer, "timedOut": True}


# --- inbox ---------------------------------------------------------------------------------------------------


@method("inbox")
async def inbox_method(context: Any, params: dict[str, Any]) -> dict:
    limit = arguments.integer(params, "limit", low=1, high=100) or 20
    run_id = arguments.text(params, "run")
    session_id = session_id_of(context)

    def work(unit: Unit) -> dict:
        sender = identify(unit.conn, session_id)
        boxes: list[str] | None = None
        if run_id:
            run = inspected_run(unit.conn, sender, run_id)
            boxes = [run_address(run["id"])]
        elif not sender.is_person:
            boxes = own_mailboxes(sender)
        rows = inbox(unit.conn, boxes, limit, run_id=run_id)
        return {"messages": [views.message(row) for row in rows], "count": len(rows)}

    return await service_of(context).read(work)


# --- reply ---------------------------------------------------------------------------------------------------


def _reply(unit: Unit, sender: Sender, message_id: str, body: str, run_id: str | None) -> dict:
    session = require_sender(sender)
    message = get_message(unit.conn, message_id)
    if message is None:
        raise OrchestrationError(
            "message_not_found", texts.MESSAGE_NOT_FOUND.format(message_id=message_id),
            {"message_id": message_id},
        )
    question = get_question(unit.conn, message_id)
    if question is not None:
        own = sender.dispatch
        if own is not None and message["to_address"] == dispatch_address(own["id"]):
            answered = answer_question(
                unit.conn, own["run_id"], message_id, body, own["consumer_generation"],
                answerer_dispatch_id=own["id"], clock=unit.clock,
            )
        else:
            run = resolve_run(unit.conn, session, run_id or question["run_id"])
            answered = answer_question(
                unit.conn, run["id"], message_id, body, run["consumer_generation"], clock=unit.clock
            )
        if not answered["duplicate"]:
            unit.wake.append(answered["message"])
        return {
            "message": views.message(answered["message"]),
            "duplicate": answered["duplicate"],
            "next": texts.NEXT_FINISH_MAILBOX,
        }
    if message["to_address"] not in own_mailboxes(sender):
        raise OrchestrationError(
            "forbidden", texts.REPLY_NOT_YOURS.format(message_id=message_id)
        )
    source, run_id = message["from_address"], message["run_id"]
    subject = message["subject"]
    answer = _record_bot_answer(unit, message)
    parsed = parse(source)
    finished = get_dispatch(unit.conn, parsed[1]) if parsed and parsed[0] == "dispatch" else None
    if finished is not None and finished["status"] not in ACTIVE_DISPATCH_STATES:
        # Nobody reads the mailbox of a worker that is over: a reply left there would be lost.
        reader = None
        if message["type"] != "worker_done":
            reader = _reader_after(unit, finished, message, session, requested=answer is not None)
        if reader is not None:
            source = reader
            if source == report_mailbox(unit.conn, finished):
                # Not who asked: the one the worker reported to reads what this answers.
                run_id, answer = finished["run_id"], None
                body = texts.REPLY_FOR_FINISHED.format(
                    message_id=message_id, dispatch_id=finished["id"],
                    subject=" ".join(subject.split()),
                    task=texts.task_label(
                        (get_task(unit.conn, finished["task_id"]) or {}).get("task_title", ""),
                        finished["task_id"],
                    ),
                ) + "\n\n" + body
        elif answer is None:
            raise OrchestrationError(
                "dispatch_inactive",
                texts.REPLY_FINISHED.format(message_id=message_id, dispatch_id=finished["id"]),
                {"dispatch_id": finished["id"], "followUp": True},
            )
    reply = insert_message(
        unit.conn, run_id=run_id, from_address=message["to_address"], to_address=source,
        subject=subject if subject.startswith(texts.REPLY_PREFIX) else texts.REPLY_PREFIX + subject, body=body,
        type="status", thread_id=message["thread_id"] or message["id"], reply_to=message["id"],
        payload=answer, clock=unit.clock,
    )
    unit.wake.append(reply)
    return {"message": views.message(reply), "next": texts.NEXT_FINISH_MAILBOX}


def _reader_after(
    unit: Unit, finished: dict, message: dict, replier: str, *, requested: bool
) -> str | None:
    """Who reads a reply to a worker that is over: the worker itself when it goes on with a follow-up,
    or else whom it reported to. A request to a bot (`requested`) that the conversation made after its
    report was not for that work, so its answer goes back to the conversation. None when that leaves
    nobody, or only the one who replies: the way to go on is then the follow-up they can start."""
    latest = lineage_latest(unit.conn, finished)
    boxes = [dispatch_address(latest["id"]), report_mailbox(unit.conn, finished)]
    if requested:
        own = session_address(finished["assignee_session_id"] or "")
        later = finished["completed_at"] is not None and message["created_at"] > finished["completed_at"]
        boxes.insert(0 if later else len(boxes), own)
    return next(
        (box for box in boxes if resolve_session(unit.conn, box) not in (None, replier)), None
    )


def _record_bot_answer(unit: Unit, message: dict) -> str | None:
    """A reply to a request between bots answers it: the request is `answered`, and the sender
    reads beside the reply what it is (RB `botAnswerView`). None for any other mail."""
    if message["type"] not in ("handoff", "question"):
        return None
    from claudio_maestro.bots import requests as bot_requests

    answer = bot_requests.record_answer(unit.conn, message["id"], int(unit.clock()))
    return None if answer is None else json.dumps(answer, ensure_ascii=False)


@method("reply")
async def reply(context: Any, params: dict[str, Any]) -> dict:
    message_id = arguments.required_text(params, "id", "--id")
    body = arguments.required_text(params, "body", "--body")
    run_id = arguments.text(params, "run")
    session_id = session_id_of(context)

    def work(unit: Unit) -> dict:
        return _reply(unit, identify(unit.conn, session_id), message_id, body, run_id)

    return await service_of(context).run(work)


# --- ask -----------------------------------------------------------------------------------------------------


def _ask_state(
    unit: Unit, message_id: str, timeout_ms: int, connected: Callable[[], bool] | None = None
) -> dict | None:
    """The answer to a question, or why there will be none; None while it is still open."""
    question = get_question(unit.conn, message_id)
    base = {"answer": None, "messageId": message_id, "threadId": message_id, "timedOut": False}
    if question is None:
        return None
    if question["status"] == "answered":
        if connected is not None and not connected():
            raise OrchestrationError("ask_connection_closed", texts.ASK_CONNECTION_CLOSED)
        # Taking the answer here means `check` will not hand it over again.
        unit.conn.execute(
            "UPDATE orch_messages SET read = 1 WHERE id = ?", (question["answer_message_id"],)
        )
        retract_for_messages(unit.conn, [question["answer_message_id"]])
        return {**base, "answer": question["answer_body"], "answerMessageId": question["answer_message_id"]}
    if question["status"] == "closed":
        return {**base, "told": "unanswered", "notice": texts.ASK_CLOSED}
    return None


def _resume_next(message_id: str, timeout_ms: int) -> str:
    command = texts.ASK_RESUME_COMMAND.format(message_id=message_id, timeout_ms=timeout_ms)
    return texts.NEXT_ASK_RESUME.format(command=command)


@method("ask")
async def ask(context: Any, params: dict[str, Any]) -> dict:
    service = service_of(context)
    session_id = session_id_of(context)
    question_text = arguments.text(params, "question")
    resume = arguments.text(params, "resume")
    options = arguments.csv_options(params)
    to = arguments.text(params, "to")
    run_id = arguments.text(params, "run")
    wait = arguments.boolean(params, "wait")
    requested = params.get("timeout_ms")
    if isinstance(requested, int) and not isinstance(requested, bool) and requested > ASK_WAIT_MAX_MS:
        raise arguments.invalid(texts.ASK_TIMEOUT_TOO_LONG.format(max=ASK_WAIT_MAX_MS))
    timeout_ms = (
        arguments.integer(params, "timeout_ms", low=1, high=ASK_WAIT_MAX_MS) or ASK_WAIT_DEFAULT_MS
    )
    if (question_text is None) == (resume is None):
        raise arguments.invalid(texts.ASK_ONE_OF)
    if resume is not None and options is not None:
        raise arguments.invalid(texts.ASK_OPTIONS_NEW_ONLY)
    if to and to.startswith("@"):
        raise arguments.invalid(texts.ASK_NO_GROUP)

    def open_question(unit: Unit) -> dict:
        sender = identify(unit.conn, session_id)
        session = require_sender(sender)
        dispatch = sender.dispatch or sender.latest
        if dispatch is None:
            raise OrchestrationError("dispatch_inactive", texts.ASK_NEEDS_DISPATCH)
        mailbox = report_mailbox(unit.conn, dispatch)
        if (to and to not in (mailbox, run_address(dispatch["run_id"]))) or (
            run_id and run_id != dispatch["run_id"]
        ):
            raise OrchestrationError(
                "dispatch_run_mismatch", texts.ASK_DESTINATION_MISMATCH.format(to=to or run_id, mailbox=mailbox)
            )
        active = dispatch["status"] in ACTIVE_DISPATCH_STATES
        if resume is not None:
            question = get_question(unit.conn, resume)
            if question is None or question["dispatch_id"] != dispatch["id"]:
                raise OrchestrationError(
                    "question_not_found", texts.QUESTION_NOT_FOUND.format(message_id=resume),
                    {"message_id": resume},
                )
            return {"messageId": resume, "dispatchId": dispatch["id"], "active": active}
        created = create_question(
            unit.conn, dispatch["run_id"], dispatch["id"], session, question_text or "", options,
            to=mailbox, clock=unit.clock,
        )
        unit.wake.append(created["message"])
        return {"messageId": created["message"]["id"], "dispatchId": dispatch["id"], "active": active}

    opened = await service.run(open_question)
    message_id, dispatch_id = opened["messageId"], opened["dispatchId"]
    if resume is None and opened["active"] and not wait:
        return {
            "answer": None, "messageId": message_id, "threadId": message_id,
            "timedOut": False, "pending": True, "next": texts.NEXT_ASKED,
        }
    deadline = asyncio.get_running_loop().time() + timeout_ms / 1000
    while True:
        with (
            service.listen([dispatch_address(dispatch_id)], session_id) as listener,
            watch_client(context, listener) as connected,
        ):
            state = await service.run(lambda unit: _ask_state(unit, message_id, timeout_ms, connected))
            if state is not None:
                return state
            outcome = await listener.wait(deadline - asyncio.get_running_loop().time())
        if outcome == "closed":
            raise OrchestrationError("ask_connection_closed", texts.ASK_CONNECTION_CLOSED)
        base = {"answer": None, "messageId": message_id, "threadId": message_id}
        if outcome == "cancelled":
            return {**base, "timedOut": False, "cancelled": True}
        if outcome == "timeout":
            return {**base, "timedOut": True, "timeoutMs": timeout_ms, "next": _resume_next(message_id, timeout_ms)}



