<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import * as botsApi from '../../api/bots'
import { markSessionsSeen } from '../../api/http'
import { errorMessage } from '../../api/http'
import BotAvatar, { type BotBadge } from './BotAvatar.vue'
import BotContextMenu, { type BotMenuAction } from './BotContextMenu.vue'
import SidebarBotRow from './SidebarBotRow.vue'
import BotDeleteDialog from './BotDeleteDialog.vue'
import DisplayStateIcon from '../DisplayStateIcon.vue'
import IconCheck from '../icons/IconCheck.vue'
import IconChevron from '../icons/IconChevron.vue'
import IconPlus from '../icons/IconPlus.vue'
import SidebarSessionRow from '../sidebar/SidebarSessionRow.vue'
import { sidebarNestedItemClass } from '../sidebar/itemClass'
import { openSessions } from '../sidebar/openList'
import { deleteBotAndForget } from '../../bots/botActions'
import { botSearch } from '../../bots/botSearch'
import { BOT_SORT_MODES, botSort, type BotSortMode } from '../../bots/botSort'
import { useBotOverview, useChatFailed, useChatRests } from '../../bots/botWaiting'
import { botRoute } from '../../bots/routes'
import { startedByBot } from '../../bots/startedByBot'
import { readBotsPrefs, readEmptySkipped, writeBotsPrefs, writeEmptySkipped } from '../../bots/sidebarPrefs'
import { COLLAPSED_NEEDS_YOU, ROW_NEEDS_YOU_ONE, ROW_NEEDS_YOU_OTHER, ROW_PAUSED, ROW_UNREAD, ROW_WORKING, fill } from '../../bots/texts'
import {
  CHATS_HOME, CHATS_UNTITLED, COLLAPSED_MORE, COLLAPSED_WORKING, EMPTY_SKIP,
  EMPTY_TITLE, MENU_PATH_COPIED, NOTICE_CLOSE, OPTIONS_ACTIVE_FILTERS_ONE, OPTIONS_ALL_HIDDEN, OPTIONS_FILTERS, OPTIONS_HIDE_PAUSED,
  OPTIONS_SORT_ACTIVITY, OPTIONS_SORT_ACTIVITY_DESCRIPTION, OPTIONS_SORT_BY, OPTIONS_SORT_MANUAL, OPTIONS_SORT_NAME,
  OPTIONS_SORT_RECENT, OPTIONS_TITLE, ROW_CHATS, ROW_HIDE_OLDER, ROW_IDLE, ROW_SHOW_OLDER, SEARCH_ANNOUNCEMENT, SEARCH_CLEAR,
  SEARCH_LABEL, SEARCH_MATCH_COUNT_ONE, SEARCH_MATCH_COUNT_OTHER, SEARCH_NO_MATCHES, SEARCH_OPEN, SEARCH_PAUSED_MATCHES_ONE,
  SEARCH_PAUSED_MATCHES_OTHER, SEARCH_SHOW, SECTION_COLLAPSE, SECTION_EXPAND, SECTION_NEW_BOT, SECTION_NEW_MENU, SECTION_SUMMARY,
  SECTION_TITLE, SECTION_TOTAL_ONE, SECTION_TOTAL_OTHER, SECTION_UNREAD_ONE, SECTION_UNREAD_OTHER,
} from '../../bots/textsSidebar'
import { hasRequest } from '../../conversation/marks'
import { waitsForYou } from '../../conversation/needsYou'
import { formatElapsedShort } from '../../format'
import { useMinuteClock } from '../../minuteClock'
import { isBotUnfolded, isSectionCollapsed, setBotUnfolded, setSectionCollapsed } from '../../sidebarCollapse'
import { useBotsStore } from '../../stores/bots'
import { useNewBotStore } from '../../stores/newBot'
import { useSessionsStore } from '../../stores/sessions'
import type { Bot, BotChat, Session } from '../../types/api'

// The "Bots" section of the sidebar: the bots in the order and with the filters the person chose, a search, the menu of each
// bot and, unfolded, its chats and the workers they started. Folded, the section is a strip of faces ordered by urgency.
const bots = useBotsStore()
const newBot = useNewBotStore()
const sessions = useSessionsStore()
const route = useRoute()
const router = useRouter()
const now = useMinuteClock()

const STRIP_MAX = 8
const CHATS_SHOWN = 5

// What waits for you in each bot counts its items, its chats and what it started, the same as the page of the bot.
const overviewOf = useBotOverview()
const overviews = computed(() => Object.fromEntries(bots.bots.flatMap((bot) => { const own = overviewOf(bot.id); return own ? [[bot.id, own]] : [] })))

const prefs = ref(readBotsPrefs())
const emptySkipped = ref(readEmptySkipped())
const folded = computed(() => isSectionCollapsed('bots'))

// --- What the section lists ------------------------------------------------------------------------------

const query = ref('')
const searchOpen = ref(false)
// "Mostrar" on the paused matches of a search: for this search only.
const showPausedFound = ref(false)
const hidingPaused = computed(() => prefs.value.hidePaused && !showPausedFound.value)
const sorted = computed(() => botSort(bots.bots, overviews.value, prefs.value.sort, { hidePaused: hidingPaused.value }))
const shown = computed(() => botSearch(sorted.value, query.value))
const searching = computed(() => query.value.trim() !== '')
const pausedFound = computed(() =>
  searching.value && hidingPaused.value ? botSearch(bots.bots.filter((bot) => bot.paused), query.value).length : 0,
)
const allHidden = computed(() => !searching.value && prefs.value.hidePaused && bots.bots.length > 0 && shown.value.length === 0)
const matchesText = computed(() => {
  if (shown.value.length === 0) return SEARCH_NO_MATCHES
  return fill(shown.value.length === 1 ? SEARCH_MATCH_COUNT_ONE : SEARCH_MATCH_COUNT_OTHER, { count: shown.value.length })
})
const pausedText = computed(() =>
  fill(pausedFound.value === 1 ? SEARCH_PAUSED_MATCHES_ONE : SEARCH_PAUSED_MATCHES_OTHER, { count: pausedFound.value }),
)
const announcement = computed(() =>
  pausedFound.value ? fill(SEARCH_ANNOUNCEMENT, { matches: matchesText.value, paused: pausedText.value }) : matchesText.value,
)
const showEmptyCard = computed(() => bots.bots.length === 0 && !emptySkipped.value)

const summary = computed(() => {
  const overview = overviews.value
  const count = (test: (id: string) => boolean) => bots.bots.filter((bot) => test(bot.id)).length
  const many = (n: number, one: string, other: string) => fill(n === 1 ? one : other, { count: n })
  // What waits, not how many bots: the same number the rows below add up to.
  const attention = bots.bots.reduce((sum, bot) => sum + (overview[bot.id]?.needsYou ?? 0), 0)
  const unread = count((id) => overview[id]?.unread === true)
  return fill(SECTION_SUMMARY, {
    action: folded.value ? SECTION_EXPAND : SECTION_COLLAPSE,
    total: many(bots.bots.length, SECTION_TOTAL_ONE, SECTION_TOTAL_OTHER),
    attention: many(attention, ROW_NEEDS_YOU_ONE, ROW_NEEDS_YOU_OTHER),
    unread: many(unread, SECTION_UNREAD_ONE, SECTION_UNREAD_OTHER),
    working: fill(ROW_WORKING, { count: count((id) => (overview[id]?.working ?? 0) > 0 || overview[id]?.replying === true) }),
  })
})

function toggleSection() {
  setSectionCollapsed('bots', !folded.value)
}

// --- The folded strip ------------------------------------------------------------------------------------

function urgency(bot: Bot): number {
  const overview = overviews.value[bot.id]
  if ((overview?.needsYou ?? 0) > 0) return 0
  if (overview?.replying) return 1
  if (overview?.unread) return 2
  return 3
}
const strip = computed(() => {
  const ranked = [...sorted.value].sort((a, b) => urgency(a) - urgency(b))
  return { faces: ranked.slice(0, STRIP_MAX), more: Math.max(0, ranked.length - STRIP_MAX) }
})
function badgeOf(bot: Bot): BotBadge | null {
  const overview = overviews.value[bot.id]
  if ((overview?.needsYou ?? 0) > 0) return 'needs_you'
  if (overview?.replying) return 'replying'
  if (overview?.unread) return 'unread'
  return bot.paused ? 'paused' : null
}
function faceTip(bot: Bot): string {
  const overview = overviews.value[bot.id]
  const state = bot.paused
    ? ROW_PAUSED
    : (overview?.needsYou ?? 0) > 0
      ? COLLAPSED_NEEDS_YOU
      : overview?.replying || (overview?.working ?? 0) > 0
        ? COLLAPSED_WORKING
        : ROW_IDLE
  return [bot.name, state, overview?.unread ? ROW_UNREAD : null].filter(Boolean).join(', ')
}

// --- Menus of the header ---------------------------------------------------------------------------------

const head = ref<HTMLElement | null>(null)
const headMenu = ref<'new' | 'options' | null>(null)
const newButton = ref<HTMLButtonElement | null>(null)
const optionsButton = ref<HTMLButtonElement | null>(null)
const searchInput = ref<HTMLInputElement | null>(null)

function onOutside(event: Event) {
  if (event.target instanceof Node && head.value?.contains(event.target)) return
  closeHeadMenu(false)
}
async function openHeadMenu(which: 'new' | 'options') {
  if (headMenu.value === which) return closeHeadMenu(true)
  headMenu.value = which
  document.addEventListener('pointerdown', onOutside)
  await nextTick()
  head.value?.querySelector<HTMLElement>('[data-head-menu] [role^="menuitem"]')?.focus()
}
function closeHeadMenu(returnFocus: boolean) {
  const which = headMenu.value
  headMenu.value = null
  document.removeEventListener('pointerdown', onOutside)
  if (returnFocus) (which === 'new' ? newButton : optionsButton).value?.focus()
}
function onHeadMenuKey(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    closeHeadMenu(true)
    return
  }
  if (event.key === 'Tab') return closeHeadMenu(true)
  const list = [...(head.value?.querySelectorAll<HTMLElement>('[data-head-menu] [role^="menuitem"]') ?? [])]
  const current = list.indexOf(document.activeElement as HTMLElement)
  let next: number | null = null
  if (event.key === 'ArrowDown') next = (current + 1) % list.length
  else if (event.key === 'ArrowUp') next = (current - 1 + list.length) % list.length
  if (next === null) return
  event.preventDefault()
  list[next]?.focus()
}
onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', onOutside)
  if (noticeTimer) clearTimeout(noticeTimer)
})

function openNewBot() {
  closeHeadMenu(false)
  // The menu item goes away on click: the focus goes back to the "+" that opened the menu.
  newBot.open(newButton.value)
}

const SORTS: { mode: BotSortMode; label: string; description?: string }[] = [
  { mode: 'manual', label: OPTIONS_SORT_MANUAL },
  { mode: 'activity', label: OPTIONS_SORT_ACTIVITY, description: OPTIONS_SORT_ACTIVITY_DESCRIPTION },
  { mode: 'recent', label: OPTIONS_SORT_RECENT },
  { mode: 'name', label: OPTIONS_SORT_NAME },
]
const activeFilters = computed(() => (prefs.value.hidePaused ? 1 : 0))
const optionsLabel = computed(() => (activeFilters.value ? fill(OPTIONS_ACTIVE_FILTERS_ONE, { count: activeFilters.value }) : OPTIONS_TITLE))
function setSort(mode: BotSortMode) {
  if (!BOT_SORT_MODES.includes(mode)) return
  prefs.value = { ...prefs.value, sort: mode }
  writeBotsPrefs(prefs.value)
}
function toggleHidePaused() {
  prefs.value = { ...prefs.value, hidePaused: !prefs.value.hidePaused }
  showPausedFound.value = false
  writeBotsPrefs(prefs.value)
}

// --- Search ----------------------------------------------------------------------------------------------

async function toggleSearch() {
  if (searchOpen.value) return closeSearch()
  searchOpen.value = true
  await nextTick()
  searchInput.value?.focus()
}
function closeSearch() {
  searchOpen.value = false
  query.value = ''
}
async function clearSearch() {
  query.value = ''
  await nextTick()
  searchInput.value?.focus()
}
watch(query, (value) => {
  if (!value.trim()) showPausedFound.value = false
})

// --- Chats of the unfolded bots --------------------------------------------------------------------------

const olderShown = ref<Record<string, boolean>>({})
const unfoldedIds = computed(() => bots.bots.filter((bot) => isBotUnfolded(bot.id)).map((bot) => bot.id))
// A bot unfolded (now, or in an earlier visit) reads its chats once; the socket keeps them current from then on.
watch(
  () => unfoldedIds.value.join(','),
  () => {
    for (const id of unfoldedIds.value) if (!(id in bots.chats)) void bots.loadChats(id).catch(() => {})
  },
  { immediate: true },
)
function chatsOf(bot: Bot): { shown: BotChat[]; older: number; all: boolean } {
  const open = (bots.chats[bot.id] ?? []).filter((chat) => !chat.closed)
  const all = olderShown.value[bot.id] === true
  return { shown: all ? open : open.slice(0, CHATS_SHOWN), older: Math.max(0, open.length - CHATS_SHOWN), all }
}
function chatTitle(chat: BotChat): string {
  // The backend calls the main chat "Home Chat"; on the screen it has one name everywhere.
  return chat.home ? CHATS_HOME : chat.title || CHATS_UNTITLED
}
const chatRests = useChatRests()
const chatFailed = useChatFailed()
function chatActive(bot: Bot, chat: BotChat): boolean {
  if (route.name !== 'bot' || route.params.id !== bot.id) return false
  const open = route.query.chat
  return open === chat.sessionId || (!open && chat.home)
}

// This section is the only place of the sidebar with what a bot started, so nothing open may be missing from it: the open
// workers no listed chat shows (kept open after their work ended, or of a chat out of the list), and what asks for the
// person even with the bot folded.
const startedOpen = computed(() => openSessions(sessions.withBots.filter(startedByBot)))
// A round that only has news is already in the count of its bot; one that asks for something gets its row.
const asksForYou = (s: Session) => waitsForYou(s) && (!s.bot || hasRequest(s))
function alsoStarted(bot: Bot): Session[] {
  const unfolded = isBotUnfolded(bot.id)
  const visible = new Set(unfolded ? chatsOf(bot).shown.flatMap((chat) => [chat.sessionId, ...chat.workers.map((w) => w.sessionId)]) : [])
  return startedOpen.value.filter(
    (s) => (s.bot ?? s.acting_for_bot)?.id === bot.id && !visible.has(s.session_id) && ((unfolded && !s.bot) || asksForYou(s)),
  )
}

// --- Actions of the menu ---------------------------------------------------------------------------------

const menu = ref<{ botId: string; x: number; y: number } | null>(null)
const menuBot = computed(() => (menu.value ? bots.byId(menu.value.botId) : undefined))
const renamingId = ref<string | null>(null)
const renameBusy = ref(false)
const deleting = ref<Bot | null>(null)
const error = ref<string | null>(null)
const notice = ref<string | null>(null)
let noticeTimer: ReturnType<typeof setTimeout> | null = null

function say(text: string) {
  notice.value = text
  if (noticeTimer) clearTimeout(noticeTimer)
  noticeTimer = setTimeout(() => { notice.value = null }, 2500)
}

/** Runs one action; a refusal of the backend becomes a notice in the section and the section carries on. */
async function attempt(action: () => Promise<unknown>): Promise<boolean> {
  error.value = null
  try {
    await action()
    return true
  } catch (failure) {
    error.value = errorMessage(failure)
    return false
  }
}

function openMenu(bot: Bot, point: { x: number; y: number }) {
  menu.value = { botId: bot.id, ...point }
}

async function copyPath(bot: Bot) {
  try {
    await navigator.clipboard.writeText(bot.home)
    say(MENU_PATH_COPIED)
  } catch {
    // Without clipboard access there is nothing to confirm.
  }
}

async function markRead(bot: Bot) {
  await attempt(async () => {
    // The chats are read first: the ones to mark are the ones the server says are unread now.
    await bots.loadChats(bot.id, bots.chats[bot.id]?.some((chat) => chat.closed) ?? false)
    let ids = (bots.chats[bot.id] ?? []).filter((chat) => chat.unread).map((chat) => chat.sessionId)
    if (ids.length === 0 && bot.chat_session_id) ids = [bot.chat_session_id]
    if (ids.length) await markSessionsSeen(ids)
    void bots.reload({ botId: bot.id })
  })
}

async function onMenuSelect(action: BotMenuAction) {
  const target = menuBot.value
  menu.value = null
  if (!target) return
  const id = target.id
  switch (action) {
    case 'rename':
      startRename(target)
      break
    case 'settings':
      await router.push({ name: 'bot', params: { id }, query: { panel: 'settings' } })
      break
    case 'pause':
      if (await attempt(() => botsApi.pauseBot(id))) void bots.reload()
      break
    case 'resume':
      if (await attempt(() => botsApi.resumeBot(id))) void bots.reload()
      break
    case 'copy-path':
      await copyPath(target)
      break
    case 'mark-read':
      await markRead(target)
      break
    case 'mark-unread':
      if (await attempt(() => botsApi.markBotUnread(id))) void bots.reload({ botId: id })
      break
    case 'mute':
    case 'unmute': {
      const muted = action === 'mute'
      if (await attempt(() => botsApi.updateBot(id, { notifications: { ...target.notifications, muted } }))) void bots.reload()
      break
    }
    case 'delete':
      error.value = null
      deleting.value = target
      break
  }
}

function startRename(bot: Bot) {
  error.value = null
  renamingId.value = bot.id
}

async function commitRename(bot: Bot, text: string) {
  const name = text.trim()
  if (!name || name === bot.name) {
    renamingId.value = null
    return
  }
  renameBusy.value = true
  const done = await attempt(() => botsApi.updateBot(bot.id, { name }))
  renameBusy.value = false
  if (!done) return
  renamingId.value = null
  void bots.reload()
}
function cancelRename() {
  if (!renameBusy.value) renamingId.value = null
}

async function confirmDelete() {
  const bot = deleting.value
  if (!bot) return
  if (!(await attempt(() => deleteBotAndForget(bots, bot)))) {
    deleting.value = null
    return
  }
  deleting.value = null
  if (route.name === 'bot' && route.params.id === bot.id) await router.push('/inicio')
}

function skipEmpty() {
  emptySkipped.value = true
  writeEmptySkipped(true)
}
</script>

<template>
  <section v-if="bots.loaded && bots.settings.enabled" data-test="bots-section" aria-labelledby="sidebar-bots-title" class="flex flex-col gap-px">
    <div ref="head" class="relative flex min-h-8 items-center gap-0.5 px-0.5">
      <h2 id="sidebar-bots-title" data-test="bots-title" class="m-0 min-w-0 grow text-[0.8125rem] font-semibold text-fg">
        <button
          type="button"
          data-test="bots-toggle"
          :aria-expanded="!folded"
          :aria-label="summary"
          class="flex h-6 max-w-full cursor-pointer items-center gap-1 rounded border-0 bg-transparent px-1 text-[0.8125rem] font-semibold text-fg hover:bg-card focus-visible:outline-2 focus-visible:outline-primary"
          @click="toggleSection"
        >
          <span class="text-fg-subtle"><IconChevron :open="!folded" :size="12" /></span>
          <span class="truncate">{{ SECTION_TITLE }}</span>
        </button>
      </h2>
      <template v-if="!folded">
        <button
          type="button"
          data-test="bots-search-toggle"
          :aria-label="SEARCH_OPEN"
          :title="SEARCH_OPEN"
          :aria-pressed="searchOpen"
          class="grid h-6 w-6 shrink-0 cursor-pointer place-items-center rounded border-0 bg-transparent text-fg-subtle hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary aria-pressed:bg-card aria-pressed:text-fg"
          @click="toggleSearch"
        >
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" /></svg>
        </button>
        <button
          ref="newButton"
          type="button"
          data-test="bots-new-menu"
          aria-haspopup="menu"
          :aria-expanded="headMenu === 'new'"
          :aria-label="SECTION_NEW_MENU"
          :title="SECTION_NEW_MENU"
          class="grid h-6 w-6 shrink-0 cursor-pointer place-items-center rounded border-0 bg-transparent text-fg-subtle hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary aria-expanded:bg-card aria-expanded:text-fg"
          @click="openHeadMenu('new')"
        ><IconPlus :size="12" /></button>
        <button
          ref="optionsButton"
          type="button"
          data-test="bots-options"
          aria-haspopup="menu"
          :aria-expanded="headMenu === 'options'"
          :aria-label="optionsLabel"
          :title="optionsLabel"
          class="relative grid h-6 w-6 shrink-0 cursor-pointer place-items-center rounded border-0 bg-transparent text-fg-subtle hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary aria-expanded:bg-card aria-expanded:text-fg"
          @click="openHeadMenu('options')"
        >
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M4 7h10M18 7h2M4 17h2M10 17h10" /><circle cx="16" cy="7" r="2" /><circle cx="8" cy="17" r="2" /></svg>
          <span v-if="activeFilters" class="absolute right-0.5 top-0.5 size-1.5 rounded-full bg-fg" aria-hidden="true" />
        </button>
        <div
          v-if="headMenu === 'new'"
          data-head-menu
          data-test="bots-new-list"
          role="menu"
          :aria-label="SECTION_NEW_MENU"
          class="absolute right-0 top-full z-30 mt-1 flex w-48 flex-col rounded-lg border border-line-strong bg-card p-1 shadow-lg"
          @keydown="onHeadMenuKey"
        >
          <button
            type="button"
            role="menuitem"
            data-test="bots-new-item"
            tabindex="-1"
            class="cursor-pointer rounded-md border-0 bg-transparent px-2.5 py-1.5 text-left text-sm text-fg hover:bg-elevated focus:bg-elevated focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-fg-muted"
            @click="openNewBot"
          >{{ SECTION_NEW_BOT }}</button>
        </div>
        <div
          v-if="headMenu === 'options'"
          data-head-menu data-test="bots-options-menu"
          role="menu"
          :aria-label="OPTIONS_TITLE"
          class="absolute right-0 top-full z-30 mt-1 flex w-60 flex-col rounded-lg border border-line-strong bg-card p-1 shadow-lg"
          @keydown="onHeadMenuKey"
        >
          <p class="m-0 px-2.5 pt-1 pb-0.5 text-[0.6875rem] text-fg-subtle" aria-hidden="true">{{ OPTIONS_SORT_BY }}</p>
          <div role="group" :aria-label="OPTIONS_SORT_BY" class="flex flex-col">
          <button
            v-for="sort in SORTS"
            :key="sort.mode"
            type="button"
            role="menuitemradio"
            :data-test="`bots-sort-${sort.mode}`"
            :aria-checked="prefs.sort === sort.mode"
            tabindex="-1"
            class="flex cursor-pointer items-start gap-2 rounded-md border-0 bg-transparent px-2.5 py-1.5 text-left text-sm text-fg hover:bg-elevated focus:bg-elevated focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-fg-muted"
            @click="setSort(sort.mode)"
          >
            <span class="mt-0.5 flex w-3 shrink-0 justify-center"><IconCheck v-if="prefs.sort === sort.mode" :size="12" /></span>
            <span class="flex min-w-0 flex-col">
              <span>{{ sort.label }}</span>
              <span v-if="sort.description" class="text-xs text-fg-subtle">{{ sort.description }}</span>
            </span>
          </button>
          </div>
          <p class="m-0 mt-1 border-t border-line px-2.5 pt-2 pb-0.5 text-[0.6875rem] text-fg-subtle" aria-hidden="true">{{ OPTIONS_FILTERS }}</p>
          <div role="group" :aria-label="OPTIONS_FILTERS" class="flex flex-col">
          <button
            type="button"
            role="menuitemcheckbox"
            data-test="bots-hide-paused"
            :aria-checked="prefs.hidePaused"
            tabindex="-1"
            class="flex cursor-pointer items-center gap-2 rounded-md border-0 bg-transparent px-2.5 py-1.5 text-left text-sm text-fg hover:bg-elevated focus:bg-elevated focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-fg-muted"
            @click="toggleHidePaused"
          >
            <span class="flex w-3 shrink-0 justify-center"><IconCheck v-if="prefs.hidePaused" :size="12" /></span>
            <span>{{ OPTIONS_HIDE_PAUSED }}</span>
          </button>
          </div>
        </div>
      </template>
    </div>

    <!-- Folded: the faces, the ones that ask for you first. -->
    <div v-if="folded && bots.bots.length" data-test="bots-strip" class="flex flex-wrap items-center gap-1.5 px-2.5 py-1">
      <RouterLink
        v-for="bot in strip.faces"
        :key="bot.id"
        data-test="bots-strip-face"
        :data-bot-id="bot.id"
        :to="botRoute(bot.id)"
        :title="faceTip(bot)"
        :aria-label="faceTip(bot)"
        class="inline-flex rounded-md focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
      ><BotAvatar :bot="bot" :size="20" :badge="badgeOf(bot)" decorative /></RouterLink>
      <button
        v-if="strip.more"
        type="button"
        data-test="bots-strip-more"
        :aria-label="fill(COLLAPSED_MORE, { count: strip.more })"
        :title="fill(COLLAPSED_MORE, { count: strip.more })"
        class="h-5 cursor-pointer rounded-md border-0 bg-transparent px-1 font-mono text-[0.6875rem] text-fg-subtle hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
        @click="toggleSection"
      >+{{ strip.more }}</button>
    </div>

    <template v-if="!folded">
      <div v-if="searchOpen" class="flex items-center gap-1 px-1 pb-1">
        <input
          ref="searchInput"
          v-model="query"
          data-test="bots-search-input"
          type="search"
          autocomplete="off"
          :aria-label="SEARCH_LABEL"
          :placeholder="SEARCH_LABEL"
          class="h-7 min-w-0 grow rounded-md border border-line-strong bg-surface px-2 text-xs text-fg placeholder:text-fg-subtle focus-visible:outline-2 focus-visible:outline-primary"
          @keydown.esc.prevent.stop="closeSearch"
        />
        <button
          v-if="query"
          type="button"
          data-test="bots-search-clear"
          :aria-label="SEARCH_CLEAR"
          :title="SEARCH_CLEAR"
          class="grid h-6 w-6 shrink-0 cursor-pointer place-items-center rounded border-0 bg-transparent text-fg-subtle hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
          @click="clearSearch"
        >
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18" /></svg>
        </button>
      </div>
      <p v-if="searching" data-test="bots-search-status" role="status" aria-live="polite" class="sr-only">{{ announcement }}</p>
      <p v-if="searching && shown.length === 0" data-test="bots-search-empty" class="m-0 px-2.5 py-1 text-xs text-fg-subtle">{{ SEARCH_NO_MATCHES }}</p>
      <p v-if="pausedFound" data-test="bots-search-paused" class="m-0 flex items-center gap-2 px-2.5 py-1 text-xs text-fg-subtle">
        <span>{{ pausedText }}</span>
        <button
          type="button"
          data-test="bots-search-show-paused"
          class="cursor-pointer rounded border-0 bg-transparent p-0 text-xs text-info-soft underline hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
          @click="showPausedFound = true"
        >{{ SEARCH_SHOW }}</button>
      </p>
      <p v-if="allHidden" data-test="bots-all-hidden" class="m-0 px-2.5 py-1 text-xs text-fg-subtle">{{ OPTIONS_ALL_HIDDEN }}</p>

      <p v-if="notice" data-test="bots-notice" role="status" class="m-0 px-2.5 py-1 text-xs text-fg-muted">{{ notice }}</p>
      <p v-if="error" data-test="bots-error" role="alert" class="m-0 flex items-start gap-1 px-2.5 py-1 text-xs text-diff-del-fg">
        <span class="min-w-0 grow">{{ error }}</span>
        <button
          type="button"
          data-test="bots-error-close"
          :aria-label="NOTICE_CLOSE"
          :title="NOTICE_CLOSE"
          class="shrink-0 cursor-pointer rounded border-0 bg-transparent p-0 text-diff-del-fg hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
          @click="error = null"
        >
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18" /></svg>
        </button>
      </p>

      <div v-if="showEmptyCard" data-test="bots-empty" class="mx-1 mt-1 flex flex-col gap-2 rounded-lg border border-line bg-panel p-3">
        <p class="m-0 text-sm font-medium text-fg">{{ EMPTY_TITLE }}</p>
        <div class="flex items-center gap-2">
          <button
            type="button"
            data-test="bots-empty-new"
            class="inline-flex h-8 cursor-pointer items-center gap-1 rounded-lg border-0 bg-primary px-3 text-sm font-semibold text-primary-fg hover:bg-primary-soft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
            @click="newBot.open($event.currentTarget as HTMLElement)"
          ><IconPlus :size="13" />{{ SECTION_NEW_BOT }}</button>
          <button
            type="button"
            data-test="bots-empty-skip"
            class="h-8 cursor-pointer rounded-lg border-0 bg-transparent px-2 text-sm text-fg-muted hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
            @click="skipEmpty"
          >{{ EMPTY_SKIP }}</button>
        </div>
      </div>

      <template v-for="bot in shown" :key="bot.id">
        <SidebarBotRow
          :bot="bot"
          :overview="overviews[bot.id]"
          :active="route.name === 'bot' && route.params.id === bot.id"
          :unfolded="isBotUnfolded(bot.id)"
          :renaming="renamingId === bot.id"
          @toggle="setBotUnfolded(bot.id, !isBotUnfolded(bot.id))"
          @menu="openMenu(bot, $event)"
          @rename="startRename(bot)"
          @rename-commit="commitRename(bot, $event)"
          @rename-cancel="cancelRename"
        />
        <div
          v-if="(isBotUnfolded(bot.id) && chatsOf(bot).shown.length) || alsoStarted(bot).length"
          role="group"
          :aria-label="fill(ROW_CHATS, { name: bot.name })"
          class="ml-[14px] flex flex-col gap-px border-l border-line pl-2"
        >
          <template v-for="chat in isBotUnfolded(bot.id) ? chatsOf(bot).shown : []" :key="chat.sessionId">
            <RouterLink
              data-test="bot-chat"
              :to="botRoute(bot.id, chat.sessionId)"
              :class="[sidebarNestedItemClass(chatActive(bot, chat), chat.unread || chat.state === 'running'), 'min-w-0 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary']"
              :aria-current="chatActive(bot, chat) ? 'page' : undefined"
            >
              <span v-if="chat.state" class="flex h-5 shrink-0 items-center"><DisplayStateIcon :display="chat.state" :size="10" :quiet="chatRests(chat)" :failed="chatFailed(chat)" /></span>
              <span
                data-test="bot-chat-title"
                :title="chatTitle(chat)"
                class="min-w-0 grow truncate text-[0.78125rem]"
                :class="chat.unread ? 'font-medium text-fg' : ''"
              >{{ chatTitle(chat) }}</span>
              <span v-if="chat.unread" class="size-[6px] shrink-0 rounded-full bg-info-soft" aria-hidden="true" />
              <span v-if="chat.unread" class="sr-only">{{ ROW_UNREAD }}</span>
              <span class="shrink-0 text-[0.6875rem] text-fg-subtle tabular-nums">{{ formatElapsedShort(chat.lastActivityAt, now) }}</span>
            </RouterLink>
            <template v-for="worker in chat.workers" :key="worker.dispatchId">
              <SidebarSessionRow
                v-if="worker.sessionId && sessions.find(worker.sessionId)"
                data-test="bot-worker"
                class="ml-3"
                :session="sessions.find(worker.sessionId)!"
                hide-project
                nested
              />
              <RouterLink
                v-else-if="worker.sessionId"
                data-test="bot-worker"
                :to="{ name: 'session', params: { id: worker.sessionId } }"
                :title="`${worker.title}, ${worker.state}`"
                class="ml-3 min-h-6 truncate rounded-md px-1.5 py-0.5 text-xs text-fg-subtle no-underline hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary"
              >{{ worker.title }}</RouterLink>
              <span
                v-else
                data-test="bot-worker"
                :title="`${worker.title}, ${worker.state}`"
                class="ml-3 min-h-6 truncate px-1.5 py-0.5 text-xs text-fg-subtle"
              >{{ worker.title }}</span>
            </template>
          </template>
          <SidebarSessionRow
            v-for="s in alsoStarted(bot)"
            :key="s.session_id"
            :data-test="s.bot ? 'bot-round' : 'bot-worker'"
            :session="s"
            :bot-id="s.bot ? bot.id : undefined"
            :automation-run="!!s.automation_run"
            hide-project
            nested
          />
          <button
            v-if="isBotUnfolded(bot.id) && chatsOf(bot).older"
            type="button"
            data-test="bot-older"
            class="cursor-pointer rounded-md border-0 bg-transparent px-1.5 py-1 text-left text-xs text-fg-subtle hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
            @click="olderShown[bot.id] = !chatsOf(bot).all"
          >{{ chatsOf(bot).all ? ROW_HIDE_OLDER : fill(ROW_SHOW_OLDER, { count: chatsOf(bot).older }) }}</button>
        </div>
      </template>
    </template>

    <BotContextMenu
      v-if="menu && menuBot"
      :bot="menuBot"
      :unread="bots.overview[menuBot.id]?.unread === true"
      :x="menu.x"
      :y="menu.y"
      @select="onMenuSelect"
      @close="menu = null"
    />
    <BotDeleteDialog v-if="deleting" :bot="deleting" @confirm="confirmDelete" @cancel="deleting = null" />
  </section>
</template>
