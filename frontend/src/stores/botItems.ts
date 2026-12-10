import { defineStore } from 'pinia'
import { ref, watch } from 'vue'
import * as api from '../api/botItems'
import { ApiError } from '../api/http'
import type { Bot, BotItem, BotItemGroupId, BotItemGroups, BotItemShow, BotItemWrite } from '../types/api'
import { useBotsStore } from './bots'

/** Readings that come close together become one. */
const COALESCE_MS = 250
/** What the regrouping waits after the limit: the item is surely on the other side of it. */
const REGROUP_MARGIN_MS = 1_000
const REGROUP_MAX_MS = 24 * 3_600_000
const DAY_MS = 86_400_000
/** Planned stales after three times the days of the others (`PLANNED_STALE_FACTOR` of the backend). */
const PLANNED_STALE_FACTOR = 3

/** The groups in the order the board shows them. */
export const GROUP_ORDER: readonly BotItemGroupId[] = ['needs_you', 'working', 'waiting', 'planned', 'snoozed', 'stale', 'closed']
/** The groups that start open; the others start folded. */
export const DEFAULT_OPEN_GROUPS: readonly BotItemGroupId[] = ['needs_you', 'working', 'waiting']

export interface ItemFilter {
  /** Only items of these chats (`chat:…`); empty is every chat. */
  chatIds: string[]
  /** Only items whose status is Needs you (also inside Stale). */
  needsYou: boolean
}

const emptyGroups = (): BotItemGroups =>
  Object.fromEntries(GROUP_ORDER.map((id) => [id, { items: [], count: 0 }])) as unknown as BotItemGroups

/** The days of a bot's `items_stale`; null for `never`. */
function staleDays(period: Bot['items_stale'] | undefined): number | null {
  if (!period || period === 'never') return null
  const days = Number(period)
  return Number.isFinite(days) && days > 0 ? days : 5
}

/** The ms epoch of the next moment the grouping of the items can change by itself: a snooze that ends, an item that goes stale. */
function nextBoundary(groups: BotItemGroups, period: Bot['items_stale'] | undefined, now: number): number | null {
  let next: number | null = null
  const consider = (at: number) => { if (at > now && (next === null || at < next)) next = at }
  for (const item of groups.snoozed.items) if (item.snoozedUntil !== null) consider(item.snoozedUntil)
  const days = staleDays(period)
  if (days === null) return next
  for (const id of ['needs_you', 'working', 'waiting', 'planned'] as const) {
    const span = days * DAY_MS * (id === 'planned' ? PLANNED_STALE_FACTOR : 1)
    for (const item of groups[id].items) {
      // An item back from a snooze counts its idle time from the end of the snooze when that is later.
      const from = item.snoozedUntil !== null && item.snoozedUntil <= now ? Math.max(item.lastActivityAt, item.snoozedUntil) : item.lastActivityAt
      consider(from + span)
    }
  }
  return next
}

/**
 * The items of the bots: the groups of each bot, the Needs you of all of them, the items opened and what the person has not seen.
 * The socket keeps it up to date (`bindRealtime`). A screen that shows a bot's groups calls `enter` when it shows and `leave` when it goes away:
 * only a bot on screen regroups by timer; the socket still reads the groups of the bots read before, with no timer.
 */
export const useBotItemsStore = defineStore('botItems', () => {
  const groups = ref<Record<string, BotItemGroups>>({})
  const loading = ref<Record<string, boolean>>({})
  const failed = ref<Record<string, boolean>>({})
  const filter = ref<Record<string, ItemFilter>>({})
  const needsYouAll = ref<BotItem[]>([])
  /** The items opened, by uid: the full view and the events read so far. */
  const open = ref<Record<string, BotItemShow>>({})
  /** The id of the newest event the person had seen when the Start tab of the bot opened; what is newer reads as new. */
  const seenMark = ref<Record<string, number>>({})
  /** The groups the person opened or folded, against the defaults. */
  const groupsOpen = ref<Record<string, Partial<Record<BotItemGroupId, boolean>>>>({})
  /** How many times the socket said the items of a bot changed (`*` for an event that did not name the bot): the page of an item
   *  that is open watches its bot's count and reads the item again. */
  const touched = ref<Record<string, number>>({})

  function touch(botId?: string): void {
    const key = botId ?? '*'
    touched.value[key] = (touched.value[key] ?? 0) + 1
  }

  // A reading only writes if no newer one of the same bot started after it.
  const tickets = new Map<string, number>()
  const regroup = new Map<string, ReturnType<typeof setTimeout>>()
  // The bots on screen (`enter`/`leave`): only they keep a regrouping timer.
  const onScreen = new Set<string>()
  // The cursor `opened` gave, so the next opening of the tab does not start from a stale `items_seen`.
  const openedCursor = new Map<string, number>()

  function forget(botId: string): void {
    tickets.set(botId, (tickets.get(botId) ?? 0) + 1)
    cancelRegroup(botId)
    onScreen.delete(botId)
    delete groups.value[botId]
    delete loading.value[botId]
    delete failed.value[botId]
    delete filter.value[botId]
    delete seenMark.value[botId]
    delete groupsOpen.value[botId]
    openedCursor.delete(botId)
  }

  function cancelRegroup(botId: string): void {
    const timer = regroup.get(botId)
    if (timer !== undefined) clearTimeout(timer)
    regroup.delete(botId)
  }

  /** The items change groups by themselves as time passes: reads again at the next limit (a snooze ends, an item goes stale). */
  function scheduleRegroup(botId: string): void {
    cancelRegroup(botId)
    const read = groups.value[botId]
    if (!read || !onScreen.has(botId)) return
    const now = Date.now()
    const boundary = nextBoundary(read, useBotsStore().byId(botId)?.items_stale, now)
    if (boundary === null) return
    const delay = Math.min(boundary - now + REGROUP_MARGIN_MS, REGROUP_MAX_MS)
    regroup.set(botId, setTimeout(() => { regroup.delete(botId); void reload(botId) }, delay))
  }

  /** Reads the groups of a bot now. A failure keeps what was read before and marks `failed`; it never throws. */
  async function load(botId: string): Promise<void> {
    const mine = (tickets.get(botId) ?? 0) + 1
    tickets.set(botId, mine)
    loading.value[botId] = true
    try {
      const read = await api.getItemGroups(botId)
      if (tickets.get(botId) !== mine) return
      groups.value[botId] = read
      failed.value[botId] = false
      scheduleRegroup(botId)
    } catch (failure) {
      if (tickets.get(botId) !== mine) return
      // The bot is gone: nothing of it stays. The next reading of the bots drops it from the screens.
      if (failure instanceof ApiError && failure.status === 404 && failure.data?.code === 'bot_not_found') {
        forget(botId)
        return
      }
      failed.value[botId] = true
      // The groups read before keep the screen, and whatever was due to regroup still is.
      scheduleRegroup(botId)
    } finally {
      if (tickets.get(botId) === mine && botId in loading.value) loading.value[botId] = false
    }
  }

  // --- Coalesced readings --------------------------------------------------------------------------------

  const pendingBots = new Set<string>()
  let botsTimer: ReturnType<typeof setTimeout> | null = null
  let botsWaiting: { promise: Promise<void>; resolve: () => void } | null = null
  let needsYouTimer: ReturnType<typeof setTimeout> | null = null
  let needsYouWaiting: { promise: Promise<void>; resolve: () => void } | null = null

  function waiting(): { promise: Promise<void>; resolve: () => void } {
    let resolve!: () => void
    const promise = new Promise<void>((done) => { resolve = done })
    return { promise, resolve }
  }

  /** Reads the groups of the bot again, after 250 ms; whatever asks during that time shares the reading. */
  function reload(botId: string): Promise<void> {
    pendingBots.add(botId)
    botsWaiting ??= waiting()
    const promise = botsWaiting.promise
    botsTimer ??= setTimeout(async () => {
      const done = botsWaiting!
      const ids = [...pendingBots]
      pendingBots.clear()
      botsWaiting = null
      botsTimer = null
      try {
        await Promise.all(ids.map((id) => load(id)))
      } finally {
        done.resolve()
      }
    }, COALESCE_MS)
    return promise
  }

  let needsYouTicket = 0

  /** Reads the Needs you items of every bot again (after 250 ms, shared like `reload`). A failure keeps the last list. */
  function reloadNeedsYou(): Promise<void> {
    needsYouWaiting ??= waiting()
    const promise = needsYouWaiting.promise
    needsYouTimer ??= setTimeout(async () => {
      const done = needsYouWaiting!
      needsYouWaiting = null
      needsYouTimer = null
      const mine = ++needsYouTicket
      try {
        const list = await api.getNeedsYouItems()
        if (mine === needsYouTicket) needsYouAll.value = list
      } catch {
        // The list on screen stays; the next change reads again.
      } finally {
        done.resolve()
      }
    }, COALESCE_MS)
    return promise
  }

  /** The bot is on screen: from now on its groups regroup by themselves as time passes. Call when the Start tab shows. */
  function enter(botId: string): void {
    onScreen.add(botId)
    scheduleRegroup(botId)
  }

  /** The bot left the screen: its regrouping timer stops and no reading starts another. What was read stays for the way back. */
  function leave(botId: string): void {
    onScreen.delete(botId)
    cancelRegroup(botId)
  }

  /** Whether the groups of the bot were read, or are being read: the socket only keeps those up to date. */
  function tracks(botId: string): boolean {
    return botId in groups.value || !!loading.value[botId]
  }

  // --- Filter and order ----------------------------------------------------------------------------------

  function setFilter(botId: string, changes: Partial<ItemFilter>): void {
    const now = filter.value[botId] ?? { chatIds: [], needsYou: false }
    filter.value[botId] = { chatIds: changes.chatIds ?? now.chatIds, needsYou: changes.needsYou ?? now.needsYou }
  }

  function clearFilter(botId: string): void {
    delete filter.value[botId]
  }

  function hasFilter(botId: string): boolean {
    const current = filter.value[botId]
    return !!current && (current.needsYou || current.chatIds.length > 0)
  }

  /** The groups of the bot with the filter applied on the client. A group's `count` becomes what is left of what was read. */
  function filtered(botId: string): BotItemGroups {
    const read = groups.value[botId]
    if (!read) return emptyGroups()
    if (!hasFilter(botId)) return read
    const { chatIds, needsYou } = filter.value[botId]!
    const keeps = (item: BotItem) =>
      (!needsYou || item.status === 'needs_you') && (chatIds.length === 0 || chatIds.includes(item.chat.id))
    return Object.fromEntries(GROUP_ORDER.map((id) => {
      const items = read[id].items.filter(keeps)
      return [id, { items, count: items.length }]
    })) as unknown as BotItemGroups
  }

  function isGroupOpen(botId: string, groupId: BotItemGroupId): boolean {
    return groupsOpen.value[botId]?.[groupId] ?? DEFAULT_OPEN_GROUPS.includes(groupId)
  }

  function toggleGroup(botId: string, groupId: BotItemGroupId): void {
    groupsOpen.value[botId] = { ...groupsOpen.value[botId], [groupId]: !isGroupOpen(botId, groupId) }
  }

  /** The uids of the open groups in the order the board shows them (the previous and next item of the page follow it). */
  function orderedUids(botId: string): string[] {
    const shown = filtered(botId)
    return GROUP_ORDER.filter((id) => isGroupOpen(botId, id)).flatMap((id) => shown[id].items.map((item) => item.uid))
  }

  // --- What the person has not seen ----------------------------------------------------------------------

  /** Whether the newest change of someone else on the item is newer than what the person had seen. */
  function unseen(item: BotItem, mark: number): boolean {
    return Number(item.othersLastEventId.slice(1)) > mark
  }

  /**
   * The Start tab of the bot opened: keeps the `items_seen` the bot had (so the rows that came after read as new while the tab is
   * open) and tells the backend the person saw everything. Call once per opening. Gives the mark.
   */
  async function captureSeen(botId: string): Promise<number> {
    const bots = useBotsStore()
    await bots.ensureLoaded().catch(() => {})
    const bot = bots.byId(botId)
    const mark = Math.max(bot?.items_seen ?? 0, openedCursor.get(botId) ?? 0)
    seenMark.value[botId] = mark
    try {
      const { cursor } = await api.markItemsOpened(botId)
      openedCursor.set(botId, cursor)
      // The bot in the store keeps up with the server, so the next opening starts from here.
      if (bot) bot.items_seen = Math.max(bot.items_seen, cursor)
    } catch {
      // Not marking is no harm: the rows stay new for the next opening.
    }
    return mark
  }

  // --- Items opened --------------------------------------------------------------------------------------

  /** Reads an item in full (by number or uid) and keeps it in `open`. Throws what the API throws. */
  async function readItem(ref: string | number, after?: string): Promise<BotItemShow> {
    const shown = await api.showItem(ref, after)
    open.value[shown.item.uid] = shown
    return shown
  }

  /** What a write answered goes into the item opened (its view, and the events it did not have yet). */
  function applyWrite(write: BotItemWrite): void {
    const current = open.value[write.item.uid]
    if (!current) return
    const known = new Set(current.events.map((event) => event.id))
    open.value[write.item.uid] = {
      ...current,
      item: write.item,
      events: [...current.events, ...write.events.filter((event) => !known.has(event.id))],
    }
  }

  // "Parado depois de" of a bot changed (it comes with `bots.changed`, not with an item event): which items are Stale changes with it,
  // so the groups of the bots already read are read again. A bot that shows up with the period it has, or never read, is not.
  const botsStore = useBotsStore()
  let periods = new Map<string, Bot['items_stale']>()
  watch(() => botsStore.bots.map((bot) => `${bot.id}\u0000${bot.items_stale}`).join('\u0001'), () => {
    const now = new Map(botsStore.bots.map((bot) => [bot.id, bot.items_stale]))
    for (const [id, period] of now) if (periods.has(id) && periods.get(id) !== period && tracks(id)) void reload(id)
    periods = now
  }, { immediate: true })

  return {
    groups, loading, failed, filter, needsYouAll, open, seenMark, groupsOpen, touched,
    touch, load, reload, reloadNeedsYou, enter, leave, tracks,
    setFilter, clearFilter, hasFilter, filtered, isGroupOpen, toggleGroup, orderedUids,
    unseen, captureSeen, readItem, applyWrite,
  }
})
