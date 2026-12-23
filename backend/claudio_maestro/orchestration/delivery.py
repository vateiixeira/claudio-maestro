"""Mail reaching the conversations (REF 4.1 to 4.4).

Every message written to a mailbox is queued as a card for the conversation that reads the
mailbox (`orch_chat_sends`, which survives a restart) and handed over when that conversation is
idle: the card then opens a turn of its own. The mail never joins a turn in progress, and one
card leaves per turn, in order. A conversation that is finished, discarded or deleted keeps its
cards parked until the person reopens it. Mail a worker had not read when it reported becomes its
next Task (`workers.continue_unread_mail`); any other left behind by a worker that is over is told
to its coordinator (`take_back`), never dropped in silence.

What goes in a card:

- one message is its banner (plus the agent-mail paragraph when an agent wrote it);
- an idle conversation takes the ready messages in one card, oldest first, under the batch
  header; a message with an image goes alone, and so does one that was queued behind a running turn;
- a message the chat took whole is read once its card is delivered; one too big for a card
  becomes a pointer to `check` and stays unread; one already offered whole in a send that is in
  doubt (or whose send the agent failed) only comes back as a pointer;
- FYI status for a coordinator waits 2 s for the rest of its burst; anything asking for action
  starts the turn at once and takes the waiting messages along.
"""

import asyncio
import hashlib
import json
import logging
import sqlite3
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from claudio_maestro.orchestration import addressing, formatting, texts
from claudio_maestro.orchestration.errors import OrchestrationError
from claudio_maestro.orchestration.origin import card_sha
from claudio_maestro.orchestration.store.messages import (
    bot_request_ids,
    insert_message,
    mark_chat_send,
    queue_chat_send,
    retract_for_messages,
    sender_names,
)
from claudio_maestro.orchestration.store.workers import unstarted_mail

if TYPE_CHECKING:
    from claudio_maestro.orchestration import OrchestrationService, Unit

logger = logging.getLogger(__name__)

# How long FYI-only mail waits before it starts an idle conversation (STRUCTURED_MAIL_COALESCE_MS).
COALESCE_MS = 2_000
# A card still waiting this long with the conversation idle counts as a send in doubt
# (ORCHESTRATION_READINESS_TIMEOUT_MS).
READINESS_TIMEOUT_MS = 60_000
# Mail written by the Maestro itself (notices of the watch) carries this prefix, as Orca's `orca:`.
SYSTEM_SENDER_PREFIX = "maestro:"
# A conversation that looked idle but could not take the card yet (a send in flight, a turn the
# CLI is about to open) is looked at again after this long, a few times.
RETRY_SECONDS = 1.0
# Failed hand-overs (the conversation could not connect, the send raised) in a row before the
# delivery stops trying for that conversation. Counted across the idle events the failures
# themselves cause; only a real change starts the count again (a turn that worked, the person
# reopening the conversation, new mail), so a conversation that cannot start never spins.
RETRY_LIMIT = 3
# A hold that ends with no change of state (a send in flight, a turn the CLI is about to open,
# a terminal `claude` finishing its turn) is looked at again with this backoff, up to the ceiling.
POLL_SECONDS = 1.0
POLL_CEILING_SECONDS = 30.0


def is_fyi(message: dict) -> bool:
    """Status that asks nothing: normal priority, no thread, no reply, not a notice of the Maestro."""
    return (
        message["type"] == "status"
        and message["priority"] == "normal"
        and not message["thread_id"]
        and not message["reply_to"]
        and not message["from_address"].startswith(SYSTEM_SENDER_PREFIX)
    )


def report_hint(conn: sqlite3.Connection, message: dict) -> str | None:
    """What goes under the report of a worker: the item of a bot it was started for, as the item is
    now (RB C.5.3), and the follow-up it already works on; None for anything else. A failure to read
    the item never raises: a card without its hint is still a card. The card and `check --full` both
    put it under the report."""
    if message["type"] != "worker_done":
        return None
    parsed = addressing.parse(message["from_address"])
    if parsed is None or parsed[0] != "dispatch":
        return None
    lines = []
    try:
        from claudio_maestro.bots import items

        lines.append(items.report_hint(conn, parsed[1]))
    except Exception:
        logger.exception("Falha ao ler o item do relato %s", message["id"])
    lines.append(_continues_hint(conn, parsed[1]))
    return "\n".join(line for line in lines if line) or None


def _continues_hint(conn: sqlite3.Connection, dispatch_id: str) -> str | None:
    """That the worker which reported already works on its follow-up (mail it had not read, for
    one), so its coordinator does not send the same request again."""
    row = conn.execute(
        "SELECT d.id, d.task_id, t.task_title FROM orch_dispatches d JOIN orch_tasks t ON t.id = d.task_id"
        " WHERE d.follow_up_of_dispatch_id = ? AND d.status IN ('pending', 'dispatched')"
        " ORDER BY d.rowid DESC LIMIT 1",
        (dispatch_id,),
    ).fetchone()
    if row is None:
        return None
    return texts.REPORT_CONTINUES.format(
        dispatch_id=row["id"], task_id=row["task_id"], title=" ".join((row["task_title"] or "").split())
    )


def take_back(unit: "Unit", message_ids: list[str]) -> None:
    """Take back the cards of these messages, which will not be handed over. Mail to a worker that
    is over and that nobody read is not dropped in silence: whoever hears from the worker is told
    once (only the transaction that takes a card back tells of it)."""
    taken = retract_for_messages(unit.conn, message_ids)
    lost: dict[str, list[str]] = {}
    for row in taken:
        parsed = addressing.parse(row["mailbox"])
        if parsed and parsed[0] == "dispatch" and resolve_session(unit.conn, row["mailbox"]) is None:
            lost.setdefault(parsed[1], []).append(row["message_id"])
    for dispatch_id, ids in lost.items():
        _tell_unread(unit, dispatch_id, ids)


def take_back_worker_mail(unit: "Unit", dispatch_id: str) -> None:
    """In the transaction that ended a Dispatch with no report: the mail still waiting for its
    worker is taken back, not delivered late. It is told as in `take_back`, in one notice with the
    mail its Task carried, when the worker never started on it."""
    rows = unit.conn.execute(
        "SELECT message_id FROM orch_chat_sends WHERE mailbox = ? AND state IN ('queued', 'offered')",
        (addressing.dispatch_address(dispatch_id),),
    ).fetchall()
    taken = retract_for_messages(unit.conn, [row["message_id"] for row in rows])
    _tell_unread(
        unit, dispatch_id, [row["message_id"] for row in taken],
        carried=unstarted_mail(unit.conn, dispatch_id),
    )


def unread_lines(conn: sqlite3.Connection, unread: list[str], carried: list[str]) -> str:
    """One line for each of these messages, oldest first: the `unread` ones still so, and all of the
    `carried` ones (they count as read since a Task carries them)."""
    ids = [*unread, *carried]
    rows = conn.execute(
        f"SELECT * FROM orch_messages WHERE id IN ({', '.join('?' for _ in ids)}) ORDER BY sequence", ids
    ).fetchall()
    return "\n".join(
        texts.MAIL_NOT_READ_LINE.format(
            message_id=row["id"], type=row["type"], sender=row["from_address"],
            subject=" ".join(row["subject"].split()),
        )
        for row in rows if not row["read"] or row["id"] in carried
    )


def _tell_unread(
    unit: "Unit", dispatch_id: str, message_ids: list[str], *, carried: list[str] | None = None
) -> None:
    lines = unread_lines(unit.conn, message_ids, carried or [])
    dispatch = unit.conn.execute(
        "SELECT d.*, t.task_title FROM orch_dispatches d JOIN orch_tasks t ON t.id = d.task_id"
        " WHERE d.id = ?", (dispatch_id,),
    ).fetchone()
    if not lines or dispatch is None:
        return
    unit.wake.append(
        insert_message(
            unit.conn, run_id=dispatch["run_id"], from_address=f"{SYSTEM_SENDER_PREFIX}{dispatch_id}",
            to_address=addressing.report_mailbox(unit.conn, dict(dispatch)),
            subject=texts.SUBJECT_MAIL_NOT_READ,
            body=texts.MAIL_NOT_READ.format(
                dispatch_id=dispatch_id, run_id=dispatch["run_id"], messages=lines,
                task=texts.task_label(dispatch["task_title"], dispatch["task_id"]),
            ),
            type="status", priority="high", clock=unit.clock,
        )
    )


@dataclass
class _Entry:
    """One card waiting for a conversation."""

    operation_id: str
    mailbox: str
    state: str  # `queued` or `offered`
    message: dict
    held: bool = False  # queued behind a running turn: it leaves alone, as its own card
    images: list[dict] = field(default_factory=list)
    payload: str | None = None  # the message's payload without its images
    bot_request: bool = False  # a request between bots the Maestro recorded
    sender_name: str | None = None  # the bot whose chat sent it (`messages.sender_names`)
    hint: str | None = None  # under the report of a worker started for an item (`items.report_hint`)

    @property
    def solo(self) -> bool:
        return bool(self.images)

    @property
    def offered(self) -> bool:
        return self.state == "offered"


@dataclass
class _Burst:
    """FYI-only mail waiting for the rest of its burst."""

    fired: bool = False


def split_images(payload: str | None) -> tuple[list[dict], str | None]:
    """The images a message carries in `payload.images` (`{media_type, data}` in base64) and
    the payload without them. A payload whose images are not valid is left as it is."""
    if not payload:
        return [], payload
    try:
        data = json.loads(payload)
    except ValueError:
        return [], payload
    images = data.get("images") if isinstance(data, dict) else None
    if not isinstance(images, list) or not images or not all(isinstance(i, dict) for i in images):
        return [], payload
    # Imported here: the `maestro` command loads this package and must not pull in the sessions.
    from claudio_maestro.sessions import SessionError, validate_images

    try:
        validate_images(images)
    except SessionError:
        return [], payload
    rest = {key: value for key, value in data.items() if key != "images"}
    return images, json.dumps(rest, ensure_ascii=False) if rest else None


def resolve_session(conn: sqlite3.Connection, mailbox: str) -> str | None:
    """The conversation that reads `mailbox`, or None when nobody does (a Run with no coordinator,
    a Dispatch that is over, a conversation that does not exist)."""
    parsed = addressing.parse(mailbox)
    if parsed is None:
        return None
    kind, key = parsed
    if kind == "run":
        row = conn.execute(
            "SELECT coordinator_session_id AS session_id FROM orch_runs WHERE id = ?", (key,)
        ).fetchone()
    elif kind == "dispatch":
        row = conn.execute(
            "SELECT assignee_session_id AS session_id FROM orch_dispatches"
            " WHERE id = ? AND status IN ('pending', 'dispatched')",
            (key,),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT session_id FROM sessions WHERE session_id = ?", (key,)
        ).fetchone()
    return row["session_id"] if row else None


def _is_starting(conn: sqlite3.Connection, mailbox: str) -> bool:
    """Whether it is the mailbox of a worker whose briefing is still being handed over."""
    parsed = addressing.parse(mailbox)
    return parsed is not None and parsed[0] == "dispatch" and conn.execute(
        "SELECT 1 FROM orch_workers WHERE dispatch_id = ? AND state = 'starting'", (parsed[1],)
    ).fetchone() is not None


def queue_cards(conn: sqlite3.Connection, messages: list[dict]) -> dict[str, tuple[str, str]]:
    """Queue the card of each message for the conversation that reads its mailbox, in the
    transaction that wrote the messages. Returns message id -> (conversation, operation) for the
    ones that have a reader; heartbeats open no turn and have no card."""
    cards: dict[str, tuple[str, str]] = {}
    for message in messages:
        if message["type"] == "heartbeat":
            continue
        session_id = resolve_session(conn, message["to_address"])
        if session_id is not None:
            cards[message["id"]] = (
                session_id,
                queue_chat_send(conn, message["to_address"], message["id"], session_id),
            )
    return cards


class Delivery:
    def __init__(self, service: "OrchestrationService") -> None:
        self.service = service
        self.coalesce_seconds = COALESCE_MS / 1000
        self._locks: dict[str, asyncio.Lock] = {}
        self._tasks: set[asyncio.Task] = set()
        self._timers: dict[tuple[str, str], asyncio.TimerHandle] = {}
        # Conversations that may have cards waiting: an idle event of any other costs nothing.
        self._maybe: set[str] = set()
        # Operations queued while their conversation was busy, by conversation.
        self._held: dict[str, set[str]] = {}
        # When this runtime first saw an `offered` card with its conversation idle.
        self._offered_seen: dict[str, float] = {}
        self._bursts: dict[str, _Burst] = {}
        # Failed hand-overs in a row, by conversation.
        self._failures: dict[str, int] = {}
        self._polls: dict[str, int] = {}
        self.poll_seconds = POLL_SECONDS
        self.retry_seconds = RETRY_SECONDS

    # --- What wakes the delivery ------------------------------------------------------------

    def notify(self, message: dict, card: tuple[str, str] | None = None) -> None:
        """A message was written (after its commit): try to hand its card over. `card` is the one
        the writing transaction queued; a message written elsewhere has its card queued now."""
        if message["type"] == "heartbeat":
            return
        self._spawn(self._accept(message, card))

    def wake(self, session_id: str) -> None:
        """Cards were queued for this conversation with no message written now: look at it."""
        self._maybe.add(session_id)
        self._failures.pop(session_id, None)  # new mail: another try
        self._spawn(self.deliver(session_id))

    def on_real_idle(self, session_id: str) -> None:
        """A turn that worked ended or the person reopened the conversation: failures to hand
        over mail no longer count against it."""
        self._failures.pop(session_id, None)

    def on_idle(self, session_id: str) -> None:
        """A conversation became idle (or can take mail): it may take the next card."""
        if session_id in self._maybe:
            self._polls.pop(session_id, None)
            self._spawn(self.deliver(session_id))

    async def start(self) -> None:
        """After a restart: hand over the cards the queue kept."""
        def waiting(unit: "Unit") -> list[str]:
            rows = unit.conn.execute(
                "SELECT DISTINCT session_id FROM orch_chat_sends"
                " WHERE state IN ('queued', 'offered') AND session_id IS NOT NULL"
            ).fetchall()
            return [row["session_id"] for row in rows]

        for session_id in await self.service.read(waiting):
            self._maybe.add(session_id)
            self._spawn(self.deliver(session_id))

    async def settled(self) -> None:
        """Wait until no delivery step is in flight (timers do not count)."""
        while self._tasks:
            pending = [task for task in self._tasks if not task.done()]
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            else:
                # Finished, but the loop has not yet run the callback that forgets them: awaiting
                # a gather of finished tasks would not give it the chance.
                await asyncio.sleep(0)

    async def aclose(self) -> None:
        for handle in self._timers.values():
            handle.cancel()
        self._timers.clear()
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    # --- Queueing ---------------------------------------------------------------------------------

    async def _accept(self, message: dict, card: tuple[str, str] | None = None) -> None:
        if card is None:
            def queue(unit: "Unit") -> list[tuple[str, str]]:
                return list(queue_cards(unit.conn, [message]).values())

            queued = await self.service.run(queue)
            if not queued:
                return
            card = queued[0]
        session_id, operation_id = card
        self._maybe.add(session_id)
        self._failures.pop(session_id, None)  # new mail: another try
        if await self.service.sessions.mail_state(session_id) == "busy":
            # It waits behind work in progress, so it leaves as a card of its own.
            self._held.setdefault(session_id, set()).add(operation_id)
        await self.deliver(session_id)

    # --- Handing over -----------------------------------------------------------------------------

    async def deliver(self, session_id: str) -> None:
        """Hand the conversation its next card, if it is idle: one card, then it is the turn's."""
        self._maybe.add(session_id)
        async with self._locks.setdefault(session_id, asyncio.Lock()):
            for _ in range(3):
                if await self._pass(session_id) != "again":
                    return

    async def _pass(self, session_id: str) -> str:
        entries, stale, waits = await self.service.read(lambda unit: self._load(unit.conn, session_id))
        if stale:
            await self.service.run(lambda unit: take_back(unit, stale))
        held = self._held.get(session_id, set())
        for entry in entries:
            entry.held = entry.operation_id in held
        if held:
            held.intersection_update(entry.operation_id for entry in entries)
        if not entries:
            if not waits:
                self._maybe.discard(session_id)
            self._end_burst(session_id)
            return "done"
        state = await self.service.sessions.mail_state(session_id)
        if state != "idle":
            # Parked (the person has to reopen it) or busy (the change of state that makes it
            # ready brings it back); a short hold ends with no change, so look again later.
            self._end_burst(session_id)
            if state == "soon":
                self._poll(session_id)
            return "done"
        self._polls.pop(session_id, None)
        if self._failures.get(session_id, 0) >= RETRY_LIMIT:
            # Given up until something really changes: the idle events the failures cause do not count.
            return "done"
        if self._waiting(session_id, entries):
            return "done"
        members, text, images, whole = self._card(entries)
        self._end_burst(session_id)
        return await self._hand_over(session_id, members, text, images, whole)

    @staticmethod
    def _load(conn: sqlite3.Connection, session_id: str) -> tuple[list[_Entry], list[str], bool]:
        """The cards waiting for the conversation, oldest first, the messages whose card is
        obsolete (read another way, or for a mailbox the conversation no longer reads), and whether
        others wait for the worker they were written to: what says who it is and what its Task is
        goes in first, and the end of the start brings the delivery back."""
        rows = conn.execute(
            "SELECT s.operation_id AS op, s.mailbox AS box, s.state AS send_state, m.*"
            " FROM orch_chat_sends s JOIN orch_messages m ON m.id = s.message_id"
            " WHERE s.session_id = ? AND s.state IN ('queued', 'offered') ORDER BY m.sequence",
            (session_id,),
        ).fetchall()
        entries: list[_Entry] = []
        stale: list[str] = []
        waits = False
        requests = bot_request_ids(conn, [row["id"] for row in rows])
        names = sender_names(conn, [row["from_address"] for row in rows])
        for row in rows:
            message = {key: row[key] for key in row.keys() if key not in ("op", "box", "send_state")}
            if message["read"] or resolve_session(conn, row["box"]) != session_id:
                stale.append(message["id"])
                continue
            if _is_starting(conn, row["box"]):
                waits = True
                continue
            images, payload = split_images(message["payload"])
            entries.append(
                _Entry(
                    row["op"], row["box"], row["send_state"], message, images=images, payload=payload,
                    bot_request=message["id"] in requests,
                    sender_name=names.get(message["from_address"]),
                    hint=report_hint(conn, message),
                )
            )
        return entries, stale, waits

    def _waiting(self, session_id: str, entries: list[_Entry]) -> bool:
        """Whether the cards wait a moment for the rest of their burst (FYI-only mail for a
        coordinator that is idle). Mail that asks for action ends the wait."""
        fyi_only = all(
            not entry.held and not entry.offered and is_fyi(entry.message)
            and not entry.mailbox.startswith("dispatch:")
            for entry in entries
        )
        if not fyi_only:
            self._end_burst(session_id)
            return False
        burst = self._bursts.get(session_id)
        if burst is None:
            burst = self._bursts[session_id] = _Burst()

            def fire() -> None:
                burst.fired = True
                self._spawn(self.deliver(session_id))

            self._later(("burst", session_id), self.coalesce_seconds, fire)
            return True
        return not burst.fired

    def _end_burst(self, session_id: str) -> None:
        if self._bursts.pop(session_id, None) is not None:
            self._cancel_timer(("burst", session_id))

    def _card(self, entries: list[_Entry]) -> tuple[list[_Entry], str, list[dict], set[str]]:
        """The members of the next card, its text, its images and the operations whose message
        went whole (not as a pointer). The head always goes; the following ready messages fold
        into it when the card is one that opens a turn."""
        head = entries[0]
        if head.offered:
            # Offered whole in a send that is in doubt: only pointed at, never offered again.
            members = [head]
            for entry in entries[1:]:
                if not entry.offered:
                    break
                members.append(entry)
            return self._fitting(members, self._pointer)
        if head.held or head.solo:
            return self._fitting([head], self._banner)
        members = [head]
        for entry in entries[1:]:
            if entry.held or entry.solo or entry.offered:
                break
            members.append(entry)
        return self._fitting(members, self._banner)

    def _fitting(
        self, members: list[_Entry], render: Callable[[_Entry], str]
    ) -> tuple[list[_Entry], str, list[dict], set[str]]:
        """The longest start of `members` whose batch fits a card (the head alone at least:
        one that is too big becomes a pointer to `check`). The last item is the operations
        whose message went in whole: a pointer leaves its message unread."""
        texts = [render(members[0])]
        whole = set() if render == self._pointer else {members[0].operation_id}
        if not formatting.fits_card(texts[0]):
            texts = [self._pointer(members[0])]
            whole = set()
        taken = [members[0]]
        for entry in members[1:]:
            text = render(entry)
            if not formatting.fits_card(text) or not formatting.fits_card(
                formatting.batch([*texts, text])
            ):
                break
            texts.append(text)
            taken.append(entry)
            if render != self._pointer:
                whole.add(entry.operation_id)
        card = texts[0] if len(texts) == 1 else formatting.batch(texts)
        return taken, card, taken[0].images, whole

    def _banner(self, entry: _Entry) -> str:
        message = entry.message
        parsed = addressing.parse(message["from_address"])
        action_line = None
        if parsed is not None:
            if message["type"] == "worker_done" and parsed[0] == "dispatch":
                action_line = formatting.follow_up_line(parsed[1])
            else:
                action_line = formatting.reply_line(message["id"])
        return formatting.banner(
            {**message, "payload": entry.payload}, action_line=action_line,
            agent_mail=parsed is not None, bot_request=entry.bot_request,
            sender_name=entry.sender_name, hint=entry.hint,
        )

    @staticmethod
    def _pointer(entry: _Entry) -> str:
        run_id = entry.mailbox.removeprefix("run:") if entry.mailbox.startswith("run:") else None
        return formatting.pointer(entry.message["id"], run_id)

    async def _hand_over(
        self, session_id: str, members: list[_Entry], text: str, images: list[dict],
        whole: set[str],
    ) -> str:
        sessions = self.service.sessions
        now = self.service.clock()
        # Doubt: an offered card of a conversation that has been idle for less than the time a
        # handover takes is still maybe in flight; only the ones overdue go again, as pointers.
        head = members[0]
        if head.offered:
            seen = self._offered_seen.setdefault(head.operation_id, now)
            left = seen + READINESS_TIMEOUT_MS / 1000 - now
            if left > 0:
                self._later(("doubt", session_id), left, lambda: self._spawn(self.deliver(session_id)))
                return "done"

        # The hash of the text goes with the mark: the card is in the conversation once it is
        # sent, and its message is told apart from what the person types by that hash.
        offered = await self._mark(members, "offered", card_sha256=card_sha(text))
        if not offered:
            return "again"  # every card was taken back meanwhile
        members = offered
        operation = (
            members[0].operation_id
            if len(members) == 1
            else "batch_" + hashlib.sha256("\0".join(m.operation_id for m in members).encode()).hexdigest()[:24]
        )
        try:
            result = await sessions.send_mail(
                session_id, text, operation_id=operation, images=images or None
            )
        except Exception:
            # Whether it arrived is not known (the send raised, or the agent failed while taking
            # it): the cards stay `offered`, which makes them a send in doubt (they only come
            # back as pointers) and their messages stay unread.
            logger.exception("Falha ao entregar o correio à sessão %s", session_id)
            self._failed(session_id)
            return "done"
        if result == "started":
            # The chat took the card: the messages that went in whole are read (REF 4.3), the
            # one that became a pointer stays unread for `check`.
            await self._mark(members, "delivered", read={m.message["id"] for m in members if m.operation_id in whole})
            self._failures.pop(session_id, None)
            for member in members:
                self._offered_seen.pop(member.operation_id, None)
            self._held.get(session_id, set()).difference_update(m.operation_id for m in members)
            return "done"
        # Not sent: the cards that were only queued go back to that; the ones in doubt stay so.
        await self._mark(members, "queued", only_unoffered=True)
        if result == "queued":
            after = await sessions.mail_state(session_id)
            if after == "soon":
                self._poll(session_id)
            elif after == "idle":
                self._failed(session_id)
        return "done"

    async def _mark(
        self, members: list[_Entry], state: str, *, only_unoffered: bool = False,
        read: set[str] | None = None, card_sha256: str | None = None,
    ) -> list[_Entry]:
        """Move the cards to `state`. Returns the ones that moved (a card taken back by `check`
        in the meantime is final and left out). The messages in `read` are marked read in the
        same transaction as their card."""
        targets = [m for m in members if not (only_unoffered and m.offered)]

        def mark(unit: "Unit") -> list[str]:
            moved = []
            for member in targets:
                try:
                    mark_chat_send(unit.conn, member.operation_id, state, card_sha256=card_sha256)
                except OrchestrationError:
                    continue
                moved.append(member.operation_id)
                if read and member.message["id"] in read:
                    unit.conn.execute(
                        "UPDATE orch_messages SET read = 1 WHERE id = ?", (member.message["id"],)
                    )
            return moved

        moved = set(await self.service.run(mark))
        skipped = {m.operation_id for m in members} - {m.operation_id for m in targets}
        return [m for m in members if m.operation_id in moved | skipped]

    # --- Timers and tasks -------------------------------------------------------------------------

    def _failed(self, session_id: str) -> None:
        """A hand-over did not work though the conversation looked ready: try again soon, a few
        times, then leave it alone for a while."""
        failures = self._failures.get(session_id, 0) + 1
        self._failures[session_id] = failures
        if failures < RETRY_LIMIT:
            self._later(("retry", session_id), self.retry_seconds, lambda: self._spawn(self.deliver(session_id)))

    def _poll(self, session_id: str) -> None:
        attempts = self._polls.get(session_id, 0)
        self._polls[session_id] = attempts + 1
        delay = min(self.poll_seconds * 2 ** attempts, max(POLL_CEILING_SECONDS, self.poll_seconds))
        self._later(("poll", session_id), delay, lambda: self._spawn(self.deliver(session_id)))

    def _later(self, key: tuple[str, str], seconds: float, callback: Callable[[], Any]) -> None:
        self._cancel_timer(key)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        def run() -> None:
            self._timers.pop(key, None)
            callback()

        self._timers[key] = loop.call_later(seconds, run)

    def _cancel_timer(self, key: tuple[str, str]) -> None:
        handle = self._timers.pop(key, None)
        if handle is not None:
            handle.cancel()

    def _spawn(self, coroutine: Awaitable[None]) -> None:
        try:
            task = asyncio.ensure_future(coroutine)
        except RuntimeError:  # no running loop (a callback from synchronous code)
            if hasattr(coroutine, "close"):
                coroutine.close()
            return
        self._tasks.add(task)
        task.add_done_callback(self._finished)

    def _finished(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logger.error("Falha na entrega do correio", exc_info=task.exception())
