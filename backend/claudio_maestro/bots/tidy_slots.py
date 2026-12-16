"""The queue of the tidy-ups between bots (RA T 4): a few at a time on the whole machine, "now" first.

A bot has one run at a time: `hold` takes its place before anything is awaited and `release` gives it back at
the end, whatever happened. The run then asks for a slot (`acquire`) when it has read the chats and is about to
read the memory, so what it reads is not stale by the time it works. A tidy-up the person asked for ("Arrumar
agora") goes ahead of the scheduled ones, and `promote` turns one already waiting into that. `close` is the
backend shutting down: nobody gets a new slot.

Everything here runs on the loop of the backend; nothing blocks and nothing sleeps.
"""

import asyncio
import heapq
import itertools
from dataclasses import dataclass

CONCURRENCY = 2
NOW, SCHEDULED = 0, 1

CLOSED = "O Maestro está encerrando."
BUSY = "Este bot já tem uma arrumação esperando vaga ou rodando."
NOT_HELD = "A arrumação do bot precisa tomar o lugar (`hold`) antes de pedir a vaga."


class SlotsClosed(Exception):
    """The queue was closed: the backend is shutting down, so no tidy-up starts."""

    def __init__(self) -> None:
        super().__init__(CLOSED)


class SlotsBusy(Exception):
    """The bot already waits for a slot or has one: a bot has one run at a time."""

    def __init__(self) -> None:
        super().__init__(BUSY)


class SlotsNotHeld(Exception):
    """`acquire` came before `hold`: the place of the bot is the one `hold` takes."""

    def __init__(self) -> None:
        super().__init__(NOT_HELD)


@dataclass
class _Waiter:
    bot_id: str
    future: "asyncio.Future[None]"
    priority: int
    order: int


class TidySlots:
    def __init__(self, concurrency: int = CONCURRENCY) -> None:
        self._concurrency = concurrency
        self._held: set[str] = set()
        self._running: set[str] = set()
        self._waiting: dict[str, _Waiter] = {}
        # (priority, order, bot_id) of the waiters; an entry that no longer matches `_waiting` is stale.
        self._queue: list[tuple[int, int, str]] = []
        self._orders = itertools.count()
        self._closed = False

    def hold(self, bot_id: str) -> bool:
        """Take the place of the bot (one run per bot). False when it already has one."""
        if bot_id in self._held:
            return False
        self._held.add(bot_id)
        return True

    def holds(self, bot_id: str) -> bool:
        """Whether the bot has its place: a run that is waiting for a slot, or has one."""
        return bot_id in self._held

    def waiting(self, bot_id: str) -> bool:
        """Whether the bot waits for a slot, whoever asked for the run."""
        return bot_id in self._waiting

    def waiting_now(self, bot_id: str) -> bool:
        """Whether the bot waits for a slot with a tidy-up the person asked for (the screen shows it running)."""
        waiter = self._waiting.get(bot_id)
        return waiter is not None and waiter.priority == NOW

    def promote(self, bot_id: str) -> None:
        """A scheduled run that waits becomes a "now" run, and passes ahead of the scheduled ones."""
        waiter = self._waiting.get(bot_id)
        if waiter is None or waiter.priority == NOW:
            return
        waiter.priority = NOW
        heapq.heappush(self._queue, (NOW, waiter.order, bot_id))

    async def acquire(self, bot_id: str, *, now: bool) -> None:
        """Wait for a slot, after `hold`. Raises `SlotsClosed` when the queue is (or gets) closed, `SlotsNotHeld`
        without the place and `SlotsBusy` when the bot already waits or runs."""
        if self._closed:
            raise SlotsClosed
        if bot_id not in self._held:
            raise SlotsNotHeld
        if bot_id in self._waiting or bot_id in self._running:
            raise SlotsBusy
        waiter = _Waiter(
            bot_id, asyncio.get_running_loop().create_future(), NOW if now else SCHEDULED, next(self._orders)
        )
        self._waiting[bot_id] = waiter
        heapq.heappush(self._queue, (waiter.priority, waiter.order, bot_id))
        self._grant()
        try:
            await waiter.future
        except BaseException:
            if self._waiting.get(bot_id) is waiter:
                del self._waiting[bot_id]
            elif bot_id in self._running and waiter.future.done() and not waiter.future.cancelled():
                # The slot was handed over as the wait was cancelled: it goes to the next one.
                self._running.discard(bot_id)
                self._grant()
            raise

    def release(self, bot_id: str) -> None:
        """The run ended (or never got that far): give back the slot, if it had one, and the place."""
        self._held.discard(bot_id)
        waiter = self._waiting.pop(bot_id, None)
        if waiter is not None and not waiter.future.done():
            waiter.future.cancel()
        if bot_id in self._running:
            self._running.discard(bot_id)
            self._grant()

    def close(self) -> None:
        """The host shuts down: the waiting ones fail with `SlotsClosed`, and no slot is handed out again."""
        self._closed = True
        for waiter in self._waiting.values():
            if not waiter.future.done():
                waiter.future.set_exception(SlotsClosed())
        self._waiting.clear()
        self._queue.clear()

    def _grant(self) -> None:
        while not self._closed and len(self._running) < self._concurrency and self._queue:
            priority, order, bot_id = heapq.heappop(self._queue)
            waiter = self._waiting.get(bot_id)
            if waiter is None or waiter.priority != priority or waiter.order != order:
                continue  # taken back, or promoted (its entry for the new priority is in the queue)
            del self._waiting[bot_id]
            self._running.add(bot_id)
            waiter.future.set_result(None)
