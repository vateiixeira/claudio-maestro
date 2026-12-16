"""The queue of the tidy-ups between bots: two at a time, "now" first, one per bot (RA T 4)."""

import asyncio

import pytest

from claudio_maestro.bots import tidy_slots
from claudio_maestro.bots.tidy_slots import TidySlots

pytestmark = pytest.mark.anyio


async def settle() -> None:
    """Let every task that can move, move."""
    for _ in range(5):
        await asyncio.sleep(0)


def start(slots: TidySlots, bot_id: str, *, now: bool = False) -> asyncio.Task:
    assert slots.hold(bot_id)
    return asyncio.ensure_future(slots.acquire(bot_id, now=now))


async def test_the_default_is_two_at_a_time():
    slots = TidySlots()
    first, second, third = (start(slots, name) for name in ("a", "b", "c"))
    await settle()
    assert first.done() and second.done()
    assert not third.done()
    slots.release("a")
    await settle()
    assert third.done()
    for name in ("b", "c"):
        slots.release(name)


async def test_now_goes_ahead_of_the_scheduled_in_the_queue():
    slots = TidySlots(concurrency=2)
    a, b = start(slots, "a"), start(slots, "b")
    await settle()
    scheduled = start(slots, "c")  # asked first, scheduled
    await settle()
    asked_now = start(slots, "d", now=True)  # asked later, but now
    await settle()
    assert not scheduled.done() and not asked_now.done()
    assert slots.waiting_now("d") and not slots.waiting_now("c")
    slots.release("a")
    await settle()
    assert asked_now.done() and not scheduled.done()
    slots.release("b")
    await settle()
    assert scheduled.done()
    for name in ("c", "d"):
        slots.release(name)
    assert a.done() and b.done()


async def test_the_queue_keeps_the_order_of_the_ones_of_the_same_kind():
    slots = TidySlots(concurrency=1)
    first = start(slots, "a")
    await settle()
    waiting = [start(slots, name) for name in ("b", "c", "d")]
    await settle()
    order = []
    slots.release("a")
    for name, task in zip(("b", "c", "d"), waiting, strict=True):
        await settle()
        assert task.done(), name
        order.append(name)
        slots.release(name)
    assert order == ["b", "c", "d"]
    assert first.done()


async def test_promote_turns_a_waiting_scheduled_one_into_now_and_it_passes_ahead():
    slots = TidySlots(concurrency=1)
    start(slots, "a")
    await settle()
    c = start(slots, "c")
    b = start(slots, "b")
    await settle()
    assert not slots.waiting_now("b")
    slots.promote("b")
    assert slots.waiting_now("b")
    slots.release("a")
    await settle()
    assert b.done() and not c.done()
    slots.release("b")
    slots.release("c")  # c is still waiting: releasing it drops its place


async def test_promote_is_harmless_for_a_bot_that_waits_for_nothing():
    slots = TidySlots()
    slots.promote("nobody")
    assert not slots.waiting_now("nobody")
    slots.hold("a")
    slots.promote("a")  # held but not waiting
    assert not slots.waiting_now("a")


async def test_waiting_now_is_false_once_the_slot_is_taken():
    slots = TidySlots(concurrency=1)
    task = start(slots, "a", now=True)
    await settle()
    assert task.done()
    assert not slots.waiting_now("a")


async def test_hold_is_one_per_bot_until_the_release():
    slots = TidySlots()
    assert slots.hold("a")
    assert not slots.hold("a")
    assert slots.hold("b")
    slots.release("a")
    assert slots.hold("a")


async def test_release_without_a_slot_only_drops_the_hold():
    slots = TidySlots(concurrency=1)
    assert slots.hold("a")
    slots.release("a")  # it never took the slot (the run was withdrawn before)
    task = start(slots, "b")
    await settle()
    assert task.done()


async def test_a_cancelled_waiter_leaves_the_queue_and_never_takes_a_slot():
    slots = TidySlots(concurrency=1)
    start(slots, "a")
    await settle()
    waiting = start(slots, "b")
    after = start(slots, "c")
    await settle()
    waiting.cancel()
    await settle()
    slots.release("b")
    slots.release("a")
    await settle()
    assert after.done()  # the slot did not go to the cancelled one


async def test_a_waiter_cancelled_right_as_it_is_given_the_slot_gives_it_back():
    slots = TidySlots(concurrency=1)
    start(slots, "a")
    await settle()
    waiting = start(slots, "b")
    after = start(slots, "c")
    await settle()
    slots.release("a")  # b is handed the slot, but has not run yet
    waiting.cancel()
    await settle()
    slots.release("b")
    await settle()
    assert after.done()


async def test_close_refuses_new_slots_and_wakes_the_ones_waiting():
    slots = TidySlots(concurrency=1)
    running = start(slots, "a")
    await settle()
    waiting = start(slots, "b")
    await settle()
    slots.close()
    await settle()
    with pytest.raises(tidy_slots.SlotsClosed):
        waiting.result()
    assert running.done() and running.exception() is None  # the one that had its slot goes on
    assert slots.hold("c")
    with pytest.raises(tidy_slots.SlotsClosed):
        await slots.acquire("c", now=True)
    slots.release("a")
    slots.release("b")


async def test_a_bot_that_already_waits_or_runs_cannot_ask_again():
    slots = TidySlots(concurrency=1)
    start(slots, "a")
    await settle()
    with pytest.raises(tidy_slots.SlotsBusy):
        await slots.acquire("a", now=True)  # it runs
    waiting = start(slots, "b")
    await settle()
    with pytest.raises(tidy_slots.SlotsBusy):
        await slots.acquire("b", now=False)  # it waits
    assert not waiting.done()  # the first request was not disturbed
    slots.release("a")
    await settle()
    assert waiting.done() and waiting.exception() is None


async def test_acquire_needs_the_place_the_hold_gives():
    slots = TidySlots()
    with pytest.raises(tidy_slots.SlotsNotHeld):
        await slots.acquire("a", now=False)
    assert slots.hold("a")  # and the failed ask did not take the place for itself


async def test_holds_and_waits_say_where_a_bot_is():
    slots = TidySlots(concurrency=1)
    assert not slots.holds("a") and not slots.waiting("a")
    first = start(slots, "a")
    await settle()
    waiting = start(slots, "b")
    await settle()
    # `a` has a slot, `b` waits for one (scheduled), and both hold their place.
    assert slots.holds("a") and not slots.waiting("a")
    assert slots.holds("b") and slots.waiting("b") and not slots.waiting_now("b")
    slots.promote("b")
    assert slots.waiting_now("b")
    slots.release("a")
    await settle()
    assert first.done() and waiting.done() and not slots.waiting("b")
    slots.release("b")
    assert not slots.holds("a") and not slots.holds("b")
