import { ref, toValue, type MaybeRefOrGetter, type Ref } from 'vue'
import { cancelStaleItems, setItemsStatus, snoozeItem } from '../../../api/botItems'
import { ApiError, errorMessage } from '../../../api/http'
import { formatSnoozeTime } from '../../../bots/itemSnooze'
import { fill } from '../../../bots/texts'
import {
  ITEM_NOTICE_BACK_ONE, ITEM_NOTICE_BACK_OTHER, ITEM_NOTICE_CANCELED_ONE, ITEM_NOTICE_CANCELED_OTHER, ITEM_NOTICE_DONE_ONE,
  ITEM_NOTICE_DONE_OTHER, ITEM_NOTICE_MOVED_ONE, ITEM_NOTICE_MOVED_OTHER, ITEM_NOTICE_QUESTION_IN_ACTIVITY, ITEM_NOTICE_SNOOZED_ONE,
  ITEM_NOTICE_SNOOZED_OTHER, ITEM_NOTICE_STALE_ONE, ITEM_NOTICE_STALE_OTHER, ITEM_NOTICE_UNDO, ITEM_STATUS_NEEDS_YOU,
  ITEM_STATUS_PLANNED, ITEM_STATUS_WAITING, ITEM_STATUS_WORKING,
} from '../../../bots/textsItems'
import { useBotItemsStore } from '../../../stores/botItems'
import { useNoticeStore } from '../../../stores/notice'
import type { BotItem, BotItemStatus, BotItemWrite } from '../../../types/api'

// The writes of the owner on the items of a bot, shared by the rows, the selection bar, the header of the item page and the
// Inbox: move to a status, snooze or unsnooze, cancel the stale ones. Each one resolves to `true` when the backend took it all.
//
// - A refusal (`item_changed`, `item_closed`, `bot_paused`, `bots_disabled`, a server that does not answer) never throws and
//   never reaches `console.error`: the `message` of the backend (already in Portuguese) shows as a notice and the list is read
//   again, so the screen shows the item as it is now, unchanged by this write.
// - A write that went through reads the list again too, and the item pages that are open take the answer at once.
// - The Waiting move needs the note (what it waits on): `BotItemWaitDialog` asks for it; here a missing note moves nothing.
//   The backend refuses more than 200 items in one move with its own message, so the count is not checked here.
// - Nothing asks before doing it: what went through shows a notice with "Desfazer", which puts each item back where it was (its
//   status, what it waited on, the snooze it had). An item that waited for the person comes back without the question open, because
//   the backend lets go of it as the item closes: the notice says the question is in the Activity.

/** What a move needs to know of an item: the number, and what it was, for the way back. */
type Moved = Pick<BotItem, 'number'> & Partial<Pick<BotItem, 'status' | 'wait'>>
type Snoozed = Pick<BotItem, 'number' | 'lastEventId'> & Partial<Pick<BotItem, 'uid' | 'snoozed' | 'snoozedUntil'>>

export interface ItemActions {
  /** Moves the items to `status` in one request (a closed item is reopened). Waiting needs `note`. */
  move: (items: readonly Moved[], status: BotItemStatus, note?: string) => Promise<boolean>
  /** Snoozes each item until `at` (ms), one request per item with the newest event this screen showed (the backend refuses a
   *  snooze over something newer); `null` brings them back. The items that go through stay snoozed even if another is refused. */
  snooze: (items: readonly Snoozed[], at: number | null) => Promise<boolean>
  /** Cancels the stale items of the bot, all of them, whatever the filter shows. */
  cancelStale: () => Promise<boolean>
  /** True while a write is in flight. */
  busy: Ref<boolean>
}

const STATUS_NAMES: Partial<Record<BotItemStatus, string>> = {
  planned: ITEM_STATUS_PLANNED, in_progress: ITEM_STATUS_WORKING, waiting: ITEM_STATUS_WAITING, needs_you: ITEM_STATUS_NEEDS_YOU,
}

const isItemChanged = (failure: unknown): boolean => failure instanceof ApiError && failure.data?.code === 'item_changed'

export function useItemActions(botId: MaybeRefOrGetter<string>): ItemActions {
  const store = useBotItemsStore()
  const notice = useNoticeStore()
  const busy = ref(false)
  let inFlight = 0

  /** Runs the writes; `ok` only when all of them went through, `done` with what the backend answered. */
  async function run(writes: (() => Promise<BotItemWrite[] | BotItemWrite>)[]): Promise<{ ok: boolean; done: BotItemWrite[] }> {
    inFlight++
    busy.value = true
    try {
      const results = await Promise.allSettled(writes.map((write) => write()))
      const done: BotItemWrite[] = []
      let failure: unknown
      let failed = false
      for (const result of results) {
        if (result.status === 'fulfilled') done.push(...(Array.isArray(result.value) ? result.value : [result.value]))
        else if (!failed) {
          failed = true
          failure = result.reason
        }
      }
      for (const write of done) store.applyWrite(write)
      // Whatever happened, the list is read again: a write that went through changed it, and a refusal means the screen was behind.
      if (failed) notice.show(errorMessage(failure))
      // The page of an item that is open was behind too (the refusal answers for the version it showed): it reads the item again.
      if (results.some((result) => result.status === 'rejected' && isItemChanged(result.reason))) store.touch(toValue(botId))
      void store.reload(toValue(botId))
      return { ok: !failed, done }
    } finally {
      inFlight--
      busy.value = inFlight > 0
    }
  }

  /** One text for one item (named by its number) and another for several. */
  const say = (items: readonly { number: number }[], one: string, other: string, values: Record<string, string> = {}) =>
    fill(items.length === 1 ? one : other, { number: items[0]!.number, count: items.length, ...values })

  /** Puts each item back in the status it had: one request per status (and per wait), since a request moves all to the same one. */
  async function restore(before: readonly { number: number; status: BotItemStatus; note?: string }[]): Promise<void> {
    const groups = new Map<string, { status: BotItemStatus; note?: string; numbers: number[] }>()
    for (const { number, status, note } of before) {
      const key = `${status}\n${note ?? ''}`
      const group = groups.get(key) ?? { status, note, numbers: [] }
      group.numbers.push(number)
      groups.set(key, group)
    }
    const { ok } = await run([...groups.values()].map(({ numbers, status, note }) => () => setItemsStatus({ numbers, status, ...(note ? { note } : {}) })))
    if (ok && before.some((item) => item.status === 'needs_you')) notice.show(ITEM_NOTICE_QUESTION_IN_ACTIVITY)
  }

  /** What the items were, or `null` when some of them cannot go back (its status, or what it waited on, is not known here). */
  function wayBack(items: readonly Moved[]): { number: number; status: BotItemStatus; note?: string }[] | null {
    const before: { number: number; status: BotItemStatus; note?: string }[] = []
    for (const { number, status, wait } of items) {
      if (!status || (status === 'waiting' && !wait?.text)) return null
      before.push({ number, status, ...(status === 'waiting' ? { note: wait!.text } : {}) })
    }
    return before
  }

  function offer(text: string, undo: (() => unknown) | null): void {
    notice.show(text, undo ? { label: ITEM_NOTICE_UNDO, run: undo } : null)
  }

  async function move(items: readonly Moved[], status: BotItemStatus, note?: string): Promise<boolean> {
    const line = note?.trim()
    if (items.length === 0 || (status === 'waiting' && !line)) return false
    const numbers = items.map((item) => item.number)
    // Read before the write: the items are of the store, and the answer changes them.
    const before = wayBack(items)
    const { ok } = await run([() => setItemsStatus({ numbers, status, ...(status === 'waiting' && line ? { note: line } : {}) })])
    if (!ok) return false
    const text = status === 'done'
      ? say(items, ITEM_NOTICE_DONE_ONE, ITEM_NOTICE_DONE_OTHER)
      : status === 'canceled'
        ? say(items, ITEM_NOTICE_CANCELED_ONE, ITEM_NOTICE_CANCELED_OTHER)
        : say(items, ITEM_NOTICE_MOVED_ONE, ITEM_NOTICE_MOVED_OTHER, { status: STATUS_NAMES[status] ?? '' })
    offer(text, before && (() => restore(before)))
    return true
  }

  async function snooze(items: readonly Snoozed[], at: number | null): Promise<boolean> {
    if (items.length === 0) return false
    const before = new Map(items.map((item) => [item.number, item.snoozed && item.snoozedUntil ? item.snoozedUntil : null]))
    const { ok, done } = await run(items.map((item) => () => snoozeItem(item.number, at === null ? { until: null } : { until: at, seen_event: item.lastEventId })))
    if (!ok) return false
    const text = at === null
      ? say(items, ITEM_NOTICE_BACK_ONE, ITEM_NOTICE_BACK_OTHER)
      : say(items, ITEM_NOTICE_SNOOZED_ONE, ITEM_NOTICE_SNOOZED_OTHER, { when: formatSnoozeTime(at, Date.now()) })
    offer(text, () => run(done.map(({ item }) => () => {
      const until = before.get(item.number) ?? null
      return snoozeItem(item.number, until !== null && until > Date.now() ? { until, seen_event: item.lastEventId } : { until: null })
    })))
    return true
  }

  async function cancelStale(): Promise<boolean> {
    const known = new Map((store.groups[toValue(botId)]?.stale.items ?? []).map((item) => [item.uid, item]))
    const { ok, done } = await run([() => cancelStaleItems(toValue(botId))])
    if (!ok) return false
    if (done.length === 0) return true
    const were = done.map(({ item }) => known.get(item.uid))
    const before = were.every((item) => item !== undefined) ? wayBack(were as BotItem[]) : null
    offer(say(done.map(({ item }) => item), ITEM_NOTICE_STALE_ONE, ITEM_NOTICE_STALE_OTHER), before && (() => restore(before)))
    return true
  }

  return { move, snooze, cancelStale, busy }
}
