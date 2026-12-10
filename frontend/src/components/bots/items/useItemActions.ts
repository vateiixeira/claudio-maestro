import { ref, toValue, type MaybeRefOrGetter, type Ref } from 'vue'
import { cancelStaleItems, setItemsStatus, snoozeItem } from '../../../api/botItems'
import { ApiError, errorMessage } from '../../../api/http'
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

export interface ItemActions {
  /** Moves the items to `status` in one request (a closed item is reopened). Waiting needs `note`. */
  move: (items: readonly Pick<BotItem, 'number'>[], status: BotItemStatus, note?: string) => Promise<boolean>
  /** Snoozes each item until `at` (ms), one request per item with the newest event this screen showed (the backend refuses a
   *  snooze over something newer); `null` brings them back. The items that go through stay snoozed even if another is refused. */
  snooze: (items: readonly Pick<BotItem, 'number' | 'lastEventId'>[], at: number | null) => Promise<boolean>
  /** Cancels the stale items of the bot. */
  cancelStale: () => Promise<boolean>
  /** True while a write is in flight. */
  busy: Ref<boolean>
}

const isItemChanged = (failure: unknown): boolean => failure instanceof ApiError && failure.data?.code === 'item_changed'

export function useItemActions(botId: MaybeRefOrGetter<string>): ItemActions {
  const store = useBotItemsStore()
  const notice = useNoticeStore()
  const busy = ref(false)
  let inFlight = 0

  /** Runs the writes; `true` only when all of them went through. */
  async function run(writes: (() => Promise<BotItemWrite[] | BotItemWrite>)[]): Promise<boolean> {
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
      return !failed
    } finally {
      inFlight--
      busy.value = inFlight > 0
    }
  }

  function move(items: readonly Pick<BotItem, 'number'>[], status: BotItemStatus, note?: string): Promise<boolean> {
    const line = note?.trim()
    if (items.length === 0 || (status === 'waiting' && !line)) return Promise.resolve(false)
    const numbers = items.map((item) => item.number)
    return run([() => setItemsStatus({ numbers, status, ...(status === 'waiting' && line ? { note: line } : {}) })])
  }

  function snooze(items: readonly Pick<BotItem, 'number' | 'lastEventId'>[], at: number | null): Promise<boolean> {
    if (items.length === 0) return Promise.resolve(false)
    return run(items.map((item) => () => snoozeItem(item.number, at === null ? { until: null } : { until: at, seen_event: item.lastEventId })))
  }

  function cancelStale(): Promise<boolean> {
    return run([() => cancelStaleItems(toValue(botId))])
  }

  return { move, snooze, cancelStale, busy }
}
