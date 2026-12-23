<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { listItems } from '../../../api/botItems'
import { fill } from '../../../bots/texts'
import {
  ITEM_CHAT_FALLBACK, ITEM_STATUS_NEEDS_YOU, ITEM_STATUS_PLANNED, ITEM_STATUS_WAITING,
  ITEM_STATUS_WORKING, ITEMS_EMPTY_BODY, ITEMS_EMPTY_FILTERED, ITEMS_EMPTY_NEEDS_YOU, ITEMS_EMPTY_TITLE, ITEMS_FILTER_CLEAR, ITEMS_GROUP_CLOSED,
  ITEMS_GROUP_READ_MORE_FAILED, ITEMS_GROUP_SNOOZED, ITEMS_GROUP_STALE, ITEMS_LOADING, ITEMS_READ_FAILED, ITEMS_READ_FAILED_STALE,
  ITEMS_RETRY, ITEMS_STALE_CONFIRM_BODY_ONE, ITEMS_STALE_CONFIRM_BODY_OTHER, ITEMS_STALE_CONFIRM_ONE, ITEMS_STALE_CONFIRM_OTHER,
  ITEMS_STALE_CONFIRM_TITLE_ONE, ITEMS_STALE_CONFIRM_TITLE_OTHER, ITEMS_STALE_KEEP_ONE, ITEMS_STALE_KEEP_OTHER, ITEMS_STALE_REASON,
} from '../../../bots/textsItems'
import { CHATS_HOME, ITEMS_ALL_CLEAR } from '../../../bots/textsPage'
import { overlayOpen } from '../../../keyboardShortcutGuard'
import { useMinuteClock } from '../../../minuteClock'
import { GROUP_ORDER, useBotItemsStore } from '../../../stores/botItems'
import { useNoticeStore } from '../../../stores/notice'
import type { Bot, BotItem, BotItemGroupId, BotItemStatus } from '../../../types/api'
import { useUrlFilter } from '../../../urlFilter'
import ConfirmDialog from '../../ConfirmDialog.vue'
import IconFermata from '../../icons/IconFermata.vue'
import { BTN } from '../../ui/buttonStyles'
import BotItemSelectionPill from './BotItemSelectionPill.vue'
import BotItemsFilter from './BotItemsFilter.vue'
import BotItemsGroup from './BotItemsGroup.vue'
import BotItemWaitDialog from './BotItemWaitDialog.vue'
import { useItemActions } from './useItemActions'

// The items of the bot in the Start tab: the groups (Espera você, Em andamento, Aguardando, Planejado, Adiados, Parados and
// Fechados) in the order the server gives, the filter, the selection with "Mover para" and the reading states. The data and the
// timer that regroups it as time passes are the store's (`botItems`), as is the filter, which the address also carries
// (`?itens=espera&conversas=…`); the writes are `useItemActions`, done at once and with "Desfazer", except "Cancelar todos" of
// Parados, which asks first. A click on a row only
// puts `?item=<uid>` in the address: the page of the item is another screen's.
const props = defineProps<{
  bot: Bot
  /**
   * How many pendings (permissions and questions of the chats) the tab shows in the `pending` slot: "Nenhum item espera você" waits for none,
   * and with some the Needs you group has no header of its own (the slot's title names the section). `null` while the summary of the
   * bot was not read yet: the board does not say "nothing needs you" before it knows.
   */
  pendingCount: number | null
}>()

const route = useRoute()
const router = useRouter()
const store = useBotItemsStore()
const notice = useNoticeStore()
const clock = useMinuteClock()

const botId = computed(() => props.bot.id)
const actions = useItemActions(botId)

/** Rows a group shows before "Mostrar mais". */
const ROWS = 5
const CLOSED_STATUSES: BotItemStatus[] = ['done', 'canceled']

const NAMES: Record<BotItemGroupId, string> = {
  needs_you: ITEM_STATUS_NEEDS_YOU,
  working: ITEM_STATUS_WORKING,
  waiting: ITEM_STATUS_WAITING,
  planned: ITEM_STATUS_PLANNED,
  snoozed: ITEMS_GROUP_SNOOZED,
  stale: ITEMS_GROUP_STALE,
  closed: ITEMS_GROUP_CLOSED,
}

// --- Reading -------------------------------------------------------------------------------------------

const read = computed(() => store.groups[botId.value] ?? null)
const failed = computed(() => store.failed[botId.value] === true)
const filter = computed(() => store.filter[botId.value] ?? { chatIds: [], needsYou: false })
const filtering = computed(() => store.hasFilter(botId.value))
const mark = computed(() => store.seenMark[botId.value] ?? props.bot.items_seen)

// --- Closed items beyond the first page ----------------------------------------------------------------

// The groups bring the newest 50 closed items and count them all. "Mostrar mais" reads the rest by `listItems`: the plain pages
// (no chat filter, continuing from the oldest item read) and, under a chat filter, the closed items of each chat.
const plainExtra = ref<BotItem[]>([])
const chatExtra = ref<BotItem[]>([])
const plainPage = ref<{ cursor: string | null; done: boolean } | null>(null)
const chatPages = reactive<Record<string, { cursor: string | null; done: boolean }>>({})
const reading = ref(false)
const readFailed = ref(false)

function resetBot() {
  selected.value = []
  anchor.value = null
  waitFor.value = null
  for (const id of GROUP_ORDER) delete shownRows[id]
  plainExtra.value = []
  chatExtra.value = []
  plainPage.value = null
  for (const key of Object.keys(chatPages)) delete chatPages[key]
  reading.value = false
  readFailed.value = false
}

function merge(...lists: BotItem[][]): BotItem[] {
  const seen = new Set<string>()
  return lists.flat().filter((item) => !seen.has(item.uid) && !!seen.add(item.uid))
}

/** The ids of the items the groups other than Closed hold: a closed item read before that is open again is among them. */
const openUids = computed(() => {
  const groups = read.value
  const uids = new Set<string>()
  if (groups) for (const id of GROUP_ORDER) if (id !== 'closed') for (const item of groups[id].items) uids.add(item.uid)
  return uids
})

/** Every closed item read so far, filter or not. */
const closedLoaded = computed(() => merge(
  read.value?.closed.items ?? [],
  plainExtra.value.filter((item) => !openUids.value.has(item.uid)),
  chatExtra.value.filter((item) => !openUids.value.has(item.uid)),
))

const keeps = (item: BotItem) =>
  (!filter.value.needsYou || item.status === 'needs_you')
  && (filter.value.chatIds.length === 0 || filter.value.chatIds.includes(item.chat.id))

/** Closed items still to read: the server counts them all. Under a "Só o que espera você" filter no closed item matches. */
const closedUnread = computed(() => {
  const total = read.value?.closed.count ?? 0
  if (filter.value.needsYou) return 0
  if (filtering.value) {
    const chats = filter.value.chatIds
    if (chats.length > 0 && chats.every((id) => chatPages[id]?.done)) return 0
  } else if (plainPage.value?.done) return 0
  return Math.max(0, total - closedLoaded.value.length)
})

function itemsOf(id: BotItemGroupId): BotItem[] {
  const groups = read.value
  if (!groups) return []
  if (id === 'closed') return filtering.value ? closedLoaded.value.filter(keeps) : closedLoaded.value
  return store.filtered(botId.value)[id].items
}

function countOf(id: BotItemGroupId): number {
  if (id === 'closed') return filtering.value ? itemsOf(id).length : (read.value?.closed.count ?? 0)
  return itemsOf(id).length
}

const shownRows = reactive<Partial<Record<BotItemGroupId, number>>>({})

function rowsOf(id: BotItemGroupId): BotItem[] {
  const items = itemsOf(id)
  return id === 'needs_you' ? items : items.slice(0, shownRows[id] ?? ROWS)
}

function moreCountOf(id: BotItemGroupId): number {
  if (id === 'needs_you') return 0
  const hidden = Math.max(0, itemsOf(id).length - (shownRows[id] ?? ROWS))
  return id === 'closed' ? hidden + closedUnread.value : hidden
}

const groupsShown = computed(() => GROUP_ORDER.filter((id) => itemsOf(id).length > 0 || (id === 'closed' && filtering.value && closedUnread.value > 0)))

async function readClosed(): Promise<void> {
  reading.value = true
  readFailed.value = false
  try {
    const chats = filter.value.chatIds
    if (filtering.value && chats.length > 0) {
      for (const chat of chats) {
        const page = chatPages[chat] ?? { cursor: null, done: false }
        if (page.done) continue
        const result = await listItems(botId.value, { status: CLOSED_STATUSES, chat, cursor: page.cursor ?? undefined })
        chatPages[chat] = { cursor: result.next_cursor, done: result.next_cursor === null }
        chatExtra.value = merge(chatExtra.value, result.items)
      }
    } else {
      // Continues from the oldest closed item of the plain pages (what the groups and the pages before gave).
      const base = merge(read.value?.closed.items ?? [], plainExtra.value)
      const oldest = base.reduce<BotItem | null>((found, item) =>
        !found || item.lastActivityAt < found.lastActivityAt || (item.lastActivityAt === found.lastActivityAt && item.number < found.number) ? item : found, null)
      const cursor = plainPage.value ? plainPage.value.cursor : (oldest ? `${oldest.lastActivityAt}:${oldest.number}` : null)
      const result = await listItems(botId.value, { status: CLOSED_STATUSES, cursor: cursor ?? undefined })
      plainPage.value = { cursor: result.next_cursor, done: result.next_cursor === null }
      plainExtra.value = merge(plainExtra.value, result.items)
    }
    shownRows.closed = itemsOf('closed').length
  } catch {
    // A refusal or a server that does not answer: the group says so, and what was read stays.
    readFailed.value = true
    notice.show(ITEMS_GROUP_READ_MORE_FAILED)
  } finally {
    reading.value = false
  }
}

async function showMore(id: BotItemGroupId): Promise<void> {
  const loaded = itemsOf(id).length
  if ((shownRows[id] ?? ROWS) < loaded) {
    shownRows[id] = loaded
    return
  }
  if (id === 'closed' && closedUnread.value > 0 && !reading.value) await readClosed()
}

// --- Fold of the groups, kept per bot -------------------------------------------------------------------

const foldKey = (id: string) => `maestro.botItems.groups.${id}`

function loadFold(id: string): void {
  try {
    const raw = localStorage.getItem(foldKey(id))
    if (!raw) return
    const parsed: unknown = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object') return
    const kept: Partial<Record<BotItemGroupId, boolean>> = {}
    for (const group of GROUP_ORDER) {
      const value = (parsed as Record<string, unknown>)[group]
      if (typeof value === 'boolean') kept[group] = value
    }
    store.groupsOpen[id] = kept
  } catch {
    // Storage that is blocked or holds something else: the defaults stay.
  }
}

function toggleGroup(id: BotItemGroupId): void {
  store.toggleGroup(botId.value, id)
  try {
    localStorage.setItem(foldKey(botId.value), JSON.stringify(store.groupsOpen[botId.value] ?? {}))
  } catch {
    // Not saved: the fold lasts until the tab closes.
  }
}

// --- Life of the board -----------------------------------------------------------------------------------

let alive = true

async function start(id: string): Promise<void> {
  // Opening the bot straight on an item does not count as seeing the list.
  const direct = !!route.query.item
  store.enter(id)
  await store.load(id)
  if (!alive || id !== botId.value || direct || store.failed[id]) return
  await store.captureSeen(id)
}

watch(botId, (id, old) => {
  if (old) {
    store.leave(old)
    resetBot()
  }
  loadFold(id)
  void start(id)
}, { immediate: true })

onBeforeUnmount(() => {
  alive = false
  store.leave(botId.value)
})

function retry(): void {
  void store.load(botId.value)
}

// --- Rows --------------------------------------------------------------------------------------------------

const isUnseen = (item: BotItem) => store.unseen(item, mark.value)

function unseenCount(id: BotItemGroupId): number {
  return itemsOf(id).filter(isUnseen).length
}

function openItem(item: BotItem): void {
  void router.push({ query: { ...route.query, item: item.uid } })
}

const root = ref<HTMLElement | null>(null)

/** Up and down move between the rows (the Tab stop stays on the one focused; Enter on the row button opens it). */
function onKey(event: KeyboardEvent): void {
  if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
  const target = event.target as HTMLElement | null
  if (!target?.closest('[data-item-row]')) return
  const rows = Array.from(root.value?.querySelectorAll<HTMLElement>('[data-item-row]') ?? [])
  const next = rows[rows.indexOf(target) + (event.key === 'ArrowDown' ? 1 : -1)]
  // At the first and the last row there is nowhere to go: the key stays the browser's (the panel scrolls).
  if (!next) return
  event.preventDefault()
  next.focus()
}

// --- Selection ---------------------------------------------------------------------------------------------

const selected = ref<string[]>([])
const anchor = ref<string | null>(null)
const selectedSet = computed(() => new Set(selected.value))

/** The rows on screen, in the order of the board (what a range with shift runs over). */
const visibleRows = computed(() => groupsShown.value.filter((id) => store.isGroupOpen(botId.value, id) || headless(id)).flatMap((id) => rowsOf(id)))
const everyItem = computed(() => merge(...GROUP_ORDER.map((id) => itemsOf(id))))
const selectedItems = computed(() => everyItem.value.filter((item) => selectedSet.value.has(item.uid)))

function selectRow(item: BotItem, shift: boolean): void {
  const rows = visibleRows.value.map((row) => row.uid)
  const from = anchor.value === null ? -1 : rows.indexOf(anchor.value)
  const to = rows.indexOf(item.uid)
  if (shift && from >= 0 && to >= 0) {
    const [first, last] = from < to ? [from, to] : [to, from]
    selected.value = [...new Set([...selected.value, ...rows.slice(first, last + 1)])]
  } else {
    selected.value = selectedSet.value.has(item.uid) ? selected.value.filter((uid) => uid !== item.uid) : [...selected.value, item.uid]
  }
  anchor.value = item.uid
}

function clearSelection(): void {
  selected.value = []
  anchor.value = null
}

// An item that left the lists (closed by someone else, or gone) leaves the selection too.
watch(everyItem, (items) => {
  if (selected.value.length === 0) return
  const uids = new Set(items.map((item) => item.uid))
  selected.value = selected.value.filter((uid) => uids.has(uid))
  if (anchor.value !== null && !uids.has(anchor.value)) anchor.value = null
})

const sharedStatus = computed<BotItemStatus | null>(() => {
  const statuses = new Set(selectedItems.value.map((item) => item.status))
  return statuses.size === 1 ? [...statuses][0]! : null
})
const sharedSnooze = computed<number | null>(() => {
  const times = new Set(selectedItems.value.map((item) => (item.snoozed ? item.snoozedUntil : null)))
  return times.size === 1 ? [...times][0]! : null
})

// Esc clears the selection, wherever the focus is, unless something else took the key (a menu, a dialog). The dialog the board sits
// in (the drawer of the bot on narrow screens) does not count: Esc clears the selection first and the drawer stays. It listens on the
// `document`, which comes before the `window` where the drawer listens, and takes the key (`preventDefault`) when it uses it.
function onEscape(event: KeyboardEvent): void {
  if (event.key !== 'Escape' || selected.value.length === 0 || event.defaultPrevented || waitFor.value) return
  if (overlayOpen(null, root.value)) return
  event.preventDefault()
  clearSelection()
}
onMounted(() => document.addEventListener('keydown', onEscape))
onBeforeUnmount(() => document.removeEventListener('keydown', onEscape))

/** With pendings above, the Needs you group is one section with them: no header, always shown. */
const headless = (id: BotItemGroupId) => id === 'needs_you' && (props.pendingCount ?? 0) > 0

// --- Writes ------------------------------------------------------------------------------------------------

/** The items Waiting is asking a note for (`BotItemStatusMenu` only says "waiting"; the note is asked here). */
const waitFor = ref<BotItem[] | null>(null)

async function moveSelected(status: BotItemStatus): Promise<void> {
  if (status === 'waiting') {
    waitFor.value = selectedItems.value
    return
  }
  if (await actions.move(selectedItems.value, status)) clearSelection()
}

async function confirmWait(note: string): Promise<void> {
  const items = waitFor.value ?? []
  waitFor.value = null
  if (await actions.move(items, 'waiting', note)) clearSelection()
}

async function snoozeSelected(at: number | null): Promise<void> {
  if (await actions.snooze(selectedItems.value, at)) clearSelection()
}

function staleReason(): string {
  const days = Number(props.bot.items_stale)
  return fill(ITEMS_STALE_REASON, { count: Number.isFinite(days) && days > 0 ? days : 5 })
}

// "Cancelar todos" takes items the filter may hide and tells the bot at once, which nothing takes back: it asks before.
const askingStale = ref(false)
const staleCount = computed(() => read.value?.stale.count ?? 0)
const staleText = (one: string, other: string) => fill(staleCount.value === 1 ? one : other, { count: staleCount.value, reason: staleReason() })
watch([botId, staleCount], ([id, count], [before]) => { if (id !== before || count === 0) askingStale.value = false })
function confirmStale(): void {
  if (!askingStale.value) return
  askingStale.value = false
  void actions.cancelStale()
}

// --- Filter ------------------------------------------------------------------------------------------------

const rememberedChats = new Map<string, string>()

/** The chats the items come from, the main one first; a chat of the filter that no item has now keeps the name it had. */
const chatOptions = computed(() => {
  const options = new Map<string, { id: string; label: string; home: boolean }>()
  const groups = read.value
  if (groups) {
    for (const id of GROUP_ORDER) {
      for (const item of groups[id].items) {
        if (options.has(item.chat.id)) continue
        const home = item.chat.kind === 'home'
        const label = home ? CHATS_HOME : (item.chat.title || ITEM_CHAT_FALLBACK)
        options.set(item.chat.id, { id: item.chat.id, label, home })
        rememberedChats.set(item.chat.id, label)
      }
    }
  }
  for (const id of filter.value.chatIds) {
    if (!options.has(id)) options.set(id, { id, label: rememberedChats.get(id) ?? ITEM_CHAT_FALLBACK, home: false })
  }
  return [...options.values()].sort((a, b) => Number(b.home) - Number(a.home)).map(({ id, label }) => ({ id, label }))
})

// The filter in the address, so a reload, the back button and a copied link keep it. The store stays the one the rows read (the
// next and the previous of the page of an item follow it): a change of either side goes to the other.
const WAITING = 'espera'
const urlNeeds = useUrlFilter('itens', '', (value) => value === WAITING)
const urlChats = useUrlFilter('conversas')

function readAddress(id: string): void {
  const chatIds = urlChats.value.split(',').filter(Boolean)
  const needsYou = urlNeeds.value === WAITING
  const now = store.filter[id] ?? { chatIds: [], needsYou: false }
  if (now.needsYou === needsYou && now.chatIds.join() === chatIds.join()) return
  if (needsYou || chatIds.length > 0) store.setFilter(id, { chatIds, needsYou })
  else store.clearFilter(id)
}

function writeAddress(): void {
  urlNeeds.value = filter.value.needsYou ? WAITING : ''
  urlChats.value = filter.value.chatIds.join(',')
}

watch([botId, urlNeeds, urlChats], ([id], [before]) => {
  // A bot whose page opens with no filter in the address keeps the one it had.
  if (id !== before && !urlNeeds.value && !urlChats.value) writeAddress()
  else readAddress(id)
}, { immediate: true })
watch(filter, writeAddress)

// --- What the board says ------------------------------------------------------------------------------------

const total = computed(() => (read.value ? GROUP_ORDER.reduce((sum, id) => sum + read.value![id].count, 0) : 0))
const allClear = computed(() =>
  !!read.value && props.pendingCount === 0 && !filtering.value && read.value.needs_you.count === 0 && read.value.working.count === 0)
const noItems = computed(() => !!read.value && !filtering.value && total.value === 0)
const filteredEmpty = computed(() => !!read.value && filtering.value && groupsShown.value.length === 0)
const emptyFilteredText = computed(() =>
  filter.value.needsYou && filter.value.chatIds.length === 0 ? ITEMS_EMPTY_NEEDS_YOU : ITEMS_EMPTY_FILTERED)
</script>

<template>
  <div ref="root" data-test="bot-items-board" class="flex flex-col gap-5" @keydown="onKey">
    <p v-if="!read && !failed" data-test="items-loading" role="status" class="m-0 text-sm text-fg-muted">{{ ITEMS_LOADING }}</p>
    <div v-else-if="!read" data-test="items-read-failed" role="alert" class="flex flex-wrap items-center gap-3 text-sm text-diff-del-fg">
      <span>{{ ITEMS_READ_FAILED }}</span>
      <button type="button" data-test="items-retry" :class="BTN" @click="retry">{{ ITEMS_RETRY }}</button>
    </div>
    <div v-else-if="failed" data-test="items-read-failed" role="alert" class="flex flex-wrap items-center gap-3 text-sm text-diff-del-fg">
      <span>{{ ITEMS_READ_FAILED_STALE }}</span>
      <button type="button" data-test="items-retry" :class="BTN" @click="retry">{{ ITEMS_RETRY }}</button>
    </div>

    <div v-if="read && (allClear || total > 0 || filtering)" class="flex flex-wrap items-center gap-x-3 gap-y-2">
      <p v-if="allClear" data-test="items-all-clear" class="m-0 flex min-h-9 items-center gap-2 text-sm text-fg-muted">
        <IconFermata open :size="15" class="text-fg-subtle" />{{ ITEMS_ALL_CLEAR }}
      </p>
      <BotItemsFilter
        v-if="total > 0 || filtering"
        :filter="filter"
        :chats="chatOptions"
        :class="allClear ? 'ml-auto' : ''"
        @update="store.setFilter(botId, $event)"
        @clear="store.clearFilter(botId)"
      />
    </div>

    <!-- The pendings of the tab: with them, the items that wait for the person are the same section (no header of their own). -->
    <slot name="pending" />

    <template v-if="read">
      <div v-if="noItems" data-test="items-empty" class="flex flex-col gap-1">
        <p class="m-0 text-[0.9375rem] font-semibold text-fg">{{ ITEMS_EMPTY_TITLE }}</p>
        <p class="m-0 text-sm text-fg-muted">{{ fill(ITEMS_EMPTY_BODY, { bot: bot.name }) }}</p>
      </div>
      <div v-if="filteredEmpty" data-test="items-empty-filtered" class="flex flex-wrap items-center gap-3 text-sm text-fg-muted">
        <span>{{ emptyFilteredText }}</span>
        <button type="button" data-test="filter-clear" :class="BTN" @click="store.clearFilter(botId)">{{ ITEMS_FILTER_CLEAR }}</button>
      </div>

      <BotItemsGroup
        v-for="id in groupsShown"
        :key="id"
        :id="id"
        :title="NAMES[id]"
        :count="countOf(id)"
        :rows="rowsOf(id)"
        :open="store.isGroupOpen(botId, id)"
        :more-count="moreCountOf(id)"
        :reading="id === 'closed' && reading"
        :read-failed="id === 'closed' && readFailed"
        :unseen-count="unseenCount(id)"
        :unseen="isUnseen"
        :selected="selectedSet"
        :selecting="selected.length > 0"
        :now="clock"
        :stale-count="staleCount"
        :headless="headless(id)"
        :class="headless(id) ? '-mt-5' : ''"
        @toggle="toggleGroup(id)"
        @more="showMore(id)"
        @open="openItem"
        @select="selectRow"
        @done="(item) => actions.move([item], 'done')"
        @cancel="(item) => actions.move([item], 'canceled')"
        @snooze="(item, at) => actions.snooze([item], at)"
        @cancel-stale="askingStale = true"
      />
    </template>

    <BotItemSelectionPill
      v-if="selected.length > 0"
      :count="selected.length"
      :current="sharedStatus"
      :snoozed-until="sharedSnooze"
      @move="moveSelected"
      @snooze="snoozeSelected"
      @clear="clearSelection"
    />

    <ConfirmDialog
      v-if="askingStale"
      :title="staleText(ITEMS_STALE_CONFIRM_TITLE_ONE, ITEMS_STALE_CONFIRM_TITLE_OTHER)"
      :confirm-label="staleText(ITEMS_STALE_CONFIRM_ONE, ITEMS_STALE_CONFIRM_OTHER)"
      :cancel-label="staleText(ITEMS_STALE_KEEP_ONE, ITEMS_STALE_KEEP_OTHER)"
      tone="danger"
      @confirm="confirmStale"
      @cancel="askingStale = false"
    >
      <p data-test="stale-confirm-body" class="m-0 text-[0.9375rem] text-fg-muted">{{ staleText(ITEMS_STALE_CONFIRM_BODY_ONE, ITEMS_STALE_CONFIRM_BODY_OTHER) }}</p>
    </ConfirmDialog>

    <BotItemWaitDialog
      v-if="waitFor"
      :title="waitFor.length === 1 ? waitFor[0]!.title : undefined"
      :count="waitFor.length"
      :initial="waitFor.length === 1 ? (waitFor[0]!.wait?.text ?? undefined) : undefined"
      @confirm="confirmWait"
      @cancel="waitFor = null"
    />
  </div>
</template>
