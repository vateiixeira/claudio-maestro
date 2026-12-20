<script setup lang="ts">
import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getBot } from '../api/bots'
import { adoptBot, isBotGone } from '../bots/botActions'
import { confirmLeave } from '../bots/leaveGuard'
import { readPanelOpen, readPanelTab, writePanelOpen, writePanelTab, type BotPanelTab } from '../bots/botPanelPref'
import { botRoute } from '../bots/routes'
import { ERR_BOT_GONE } from '../bots/texts'
import { CHATS_SEARCH_RETRY, ERR_BOTS_DISABLED, ERR_GENERIC, ERR_HOME_DID_NOT_LOAD } from '../bots/textsPage'
import BotHeader from '../components/bots/BotHeader.vue'
import BotSettings from '../components/bots/BotSettings.vue'
import BotSidePanel from '../components/bots/BotSidePanel.vue'
import ConversationThread from '../components/conversation/ConversationThread.vue'
import MobileNavigationButton from '../components/ui/MobileNavigationButton.vue'
import { useBotsStore } from '../stores/bots'
import { useNoticeStore } from '../stores/notice'
import { useSessionsStore } from '../stores/sessions'
import { MOBILE_NAVIGATION_KEY } from '../mobileNavigation'
import { useMediaQuery } from '../useMediaQuery'

// The page of a bot: the conversation of the chat chosen (`?chat=<session id>`, the Home Chat by default) under the header with
// its tabs, and the side panel to the right. A bot that is no longer there (deleted from another tab or by the CLI) sends the
// person back to the start, with a notice.
const props = defineProps<{ id: string }>()

const route = useRoute()
const router = useRouter()
const store = useBotsStore()
const notice = useNoticeStore()
const sessions = useSessionsStore()
const compactNavigation = inject(MOBILE_NAVIGATION_KEY, null)?.enabled

const bot = computed(() => store.byId(props.id))
// With the bots switched off nothing of the page is drawn (it is on its way out).
const enabled = computed(() => store.settings.enabled)
const overview = computed(() => store.overview[props.id] ?? null)
const chats = computed(() => store.chats[props.id] ?? [])

const chatQuery = computed(() => (typeof route.query.chat === 'string' && route.query.chat ? route.query.chat : null))
// A `?chat=` that is a conversation the app knows and that is not this bot's (a project's, or another bot's) is ignored: the Home
// Chat opens instead. One the app does not know yet is left to the conversation, which says when it is not there.
const foreignChat = computed(() => {
  if (!chatQuery.value) return false
  const known = sessions.find(chatQuery.value)
  return !!known && known.bot?.id !== props.id
})
const chatId = computed(() => (foreignChat.value ? null : chatQuery.value) ?? bot.value?.chat_session_id ?? null)
watch(foreignChat, (foreign) => { if (foreign) void router.replace(botRoute(props.id)) }, { immediate: true })
const settingsOpen = computed(() => route.query.panel === 'settings')

// --- A bot that is gone --------------------------------------------------------------------------------

let leaving = false

function gone() {
  if (leaving) return
  leaving = true
  notice.show(ERR_BOT_GONE)
  void router.replace('/inicio')
}

// "Ativar bots" off hides every bot surface: the page goes back to the start with a notice, as a bot that is gone does.
function off() {
  if (leaving) return
  leaving = true
  notice.show(ERR_BOTS_DISABLED)
  void router.replace('/inicio')
}
watch(() => store.settings.enabled, (enabled) => { if (!enabled) off() })

// The bot could not be read and is not in the list either (the backend is out, not "gone"): the page says so and offers to retry.
const loadFailed = ref(false)
// Each reading is numbered: a late answer (the person already left the page or went to another bot) is dropped.
let attempt = 0

async function resolve() {
  const mine = ++attempt
  const id = props.id
  const current = () => mine === attempt && props.id === id
  leaving = false
  loadFailed.value = false
  try {
    await store.ensureLoaded()
  } catch {
    // The list did not load: the bot may still be readable alone, below.
  }
  if (!current()) return
  if (!store.settings.enabled) return off()
  if (bot.value) return
  try {
    const found = await getBot(id)
    if (current()) adoptBot(store, found)
  } catch (e) {
    if (!current()) return
    if (isBotGone(e)) gone()
    else loadFailed.value = true
  }
}

onBeforeUnmount(() => { attempt++ })

async function readChats() {
  try {
    await store.loadChats(props.id)
  } catch {
    // The tabs stay as they were; the "Conversas" tab says why when it is opened.
  }
}

onMounted(() => {
  void resolve()
  void readChats()
})
watch(() => props.id, () => {
  void resolve()
  void readChats()
})
// The bot was there and is not any more (a reading of the list without it).
watch(() => [props.id, bot.value] as const, ([id, now], [before, previous]) => {
  if (id === before && previous && !now) gone()
})

// --- Side panel ----------------------------------------------------------------------------------------

// Wide screens: a panel beside the page, open or not as the person left it. Narrow: a drawer, closed at first.
const wideScreen = useMediaQuery('(min-width: 1200px)')
const sideOpen = ref(readPanelOpen())
const drawerOpen = ref(false)
const panelOpen = computed(() => (wideScreen.value ? sideOpen.value : drawerOpen.value))

const panelTab = ref<BotPanelTab>(readPanelTab(props.id))
watch(() => props.id, (id) => { panelTab.value = itemQuery.value || revealQuery.value ? 'home' : readPanelTab(id) })

// `persist: false` opens the panel without changing what the person chose to leave open. Closing it with the settings in view asks
// first: a soul that waits for a choice would be lost.
async function setPanel(open: boolean, persist = true) {
  if (!open && settingsOpen.value && !(await confirmLeave())) return
  if (wideScreen.value) {
    sideOpen.value = open
    if (persist) writePanelOpen(open)
  } else {
    drawerOpen.value = open
  }
}

async function chooseTab(tab: BotPanelTab) {
  // Picking a tab leaves the settings.
  if (settingsOpen.value && !(await confirmLeave())) return
  panelTab.value = tab
  writePanelTab(props.id, tab)
  if (settingsOpen.value) {
    const { panel: _panel, ...rest } = route.query
    void router.replace({ query: rest })
  }
}

// The pill opens the panel on "Início".
async function openStart() {
  await chooseTab('home')
  void setPanel(true)
}

// Leaving the settings by the address (another bot, another page, a chat of the page) asks too, as closing the panel does.
const removeLeaveGuard = router.beforeEach(async (to, from) => {
  if (from.name !== 'bot' || from.params.id !== props.id || from.query.panel !== 'settings') return true
  if (to.name === 'bot' && to.params.id === from.params.id && to.query.panel === 'settings') return true
  return (await confirmLeave()) ? true : false
})
onBeforeUnmount(removeLeaveGuard)

// The drawer takes focus when it opens; Esc closes it. The listener is on `window`, after the ones of menus and dialogs,
// which call `preventDefault()` on the Esc they consume.
const drawer = ref<HTMLElement | null>(null)
const page = ref<HTMLElement | null>(null)
// Who had the focus when the drawer opened (the pill or the panel button), to give it back on closing.
let opener: HTMLElement | null = null
function onDrawerKey(event: KeyboardEvent) {
  if (event.key !== 'Escape' || event.defaultPrevented) return
  event.preventDefault()
  void setPanel(false)
}
watch(drawerOpen, async (open) => {
  window.removeEventListener('keydown', onDrawerKey)
  if (!open) {
    // Without a focus to give back (a browser that does not focus buttons on click), the button that shows the panel.
    const back = opener?.isConnected ? opener : page.value?.querySelector<HTMLElement>('[data-test="panel-toggle"]')
    opener = null
    await nextTick()
    back?.focus()
    return
  }
  opener = document.activeElement instanceof HTMLElement && document.activeElement !== document.body ? document.activeElement : null
  window.addEventListener('keydown', onDrawerKey)
})
// The focus goes in when the drawer itself appears, not when it is asked for: on a cold load straight on `?panel=settings` the
// bot is not read yet and the drawer (and the settings inside it) only come later.
watch(drawer, (element) => {
  if (!element) return
  // The first control to use. With the settings in the body it is the first control of the settings (the tabs of the memory inside
  // them are not the panel's); else the tab in view (not the handle that resizes the panel, which comes first in the markup).
  const first = settingsOpen.value
    ? element.querySelector<HTMLElement>('[data-test="bot-settings"] :is(button, input, textarea, [tabindex="0"]):not([disabled])')
    : element.querySelector<HTMLElement>('[role="tab"][aria-selected="true"]')
  first?.focus()
}, { flush: 'post' })
onBeforeUnmount(() => window.removeEventListener('keydown', onDrawerKey))

// The settings (`?panel=settings`) open the panel on "Início". After the watcher of the drawer, so that a page that opens
// straight on the settings goes through the same path as the button: initial focus inside, Esc closes, the focus goes back.
watch(settingsOpen, (open) => {
  if (!open) return
  panelTab.value = 'home'
  void setPanel(true, false)
}, { immediate: true })

// An item to open (`?item=<uid>`: the chip of a conversation, a step of the list, a link) shows on "Início", in the panel beside the
// page or in the drawer, without changing what the person left open on wide screens.
const itemQuery = computed(() => (typeof route.query.item === 'string' && route.query.item ? route.query.item : null))
watch(itemQuery, (item) => {
  if (!item) return
  panelTab.value = 'home'
  void setPanel(true, false)
}, { immediate: true })

// The counter of the sidebar (`?reveal=suggestions`) asks for the Suggestions, which are on "Início": the panel opens there, the same
// way, whatever its state was (collapsed, a drawer that is closed, another tab). The Suggestions take the request off the address.
const revealQuery = computed(() => route.query.reveal === 'suggestions')
watch(revealQuery, (asked) => {
  if (!asked) return
  panelTab.value = 'home'
  void setPanel(true, false)
}, { immediate: true })

// The bot was deleted from its own settings: back to the start, with no notice (the person just asked for it).
function onDeleted() {
  leaving = true
  void router.push('/inicio')
}

// --- The conversation ----------------------------------------------------------------------------------

const chatMissing = ref(false)
watch(chatId, () => { chatMissing.value = false })

// A side chat that is gone goes back to the Home Chat; a Home Chat that is gone is said.
function onMissing() {
  if (chatQuery.value && chatQuery.value !== bot.value?.chat_session_id) void router.replace(botRoute(props.id))
  else chatMissing.value = true
}
</script>

<template>
  <div ref="page" data-test="bot-page" class="relative flex h-full min-w-0 overflow-hidden">
    <MobileNavigationButton data-test="bot-mobile-menu" class="absolute top-1.5 left-3 z-10" />
    <div v-if="bot && enabled" class="flex min-w-0 grow flex-col">
      <BotHeader
        :key="bot.id"
        :bot="bot"
        :overview="overview"
        :chats="chats"
        :active-chat="chatId"
        :panel-open="panelOpen"
        :reserve-navigation-space="compactNavigation"
        @open-panel="openStart"
        @toggle-panel="setPanel(!panelOpen)"
      />
      <p v-if="!chatId || chatMissing" data-test="bot-home-missing" role="alert" class="m-0 px-6 py-8 text-sm text-fg-muted">{{ ERR_HOME_DID_NOT_LOAD }}</p>
      <ConversationThread v-else :key="chatId" :id="chatId" @missing="onMissing" />
    </div>
    <div v-else-if="loadFailed" data-test="bot-load-failed" role="alert" class="flex grow flex-col items-start gap-3 px-6 pb-8" :class="compactNavigation ? 'pt-14' : 'pt-8'">
      <p class="m-0 text-sm text-fg-muted">{{ ERR_GENERIC }}</p>
      <button
        type="button"
        data-test="bot-retry"
        class="h-8 cursor-pointer rounded-lg border border-line-strong bg-transparent px-3 text-sm font-medium text-fg hover:bg-card focus-visible:outline-2 focus-visible:outline-primary"
        @click="resolve"
      >{{ CHATS_SEARCH_RETRY }}</button>
    </div>
    <BotSidePanel
      v-if="bot && enabled && wideScreen && sideOpen"
      :bot="bot"
      :tab="panelTab"
      :settings="settingsOpen"
      @update:tab="chooseTab"
    >
      <template #settings><BotSettings :key="bot.id" :bot-id="bot.id" @deleted="onDeleted" /></template>
    </BotSidePanel>
    <div v-if="bot && enabled && !wideScreen && drawerOpen" ref="drawer" data-test="bot-drawer" role="dialog" aria-modal="true" :aria-label="bot.name" class="absolute inset-y-0 right-0 z-30 flex max-w-full shadow-2xl">
      <BotSidePanel :bot="bot" :tab="panelTab" :settings="settingsOpen" drawer @close="setPanel(false)" @update:tab="chooseTab">
        <template #settings><BotSettings :key="bot.id" :bot-id="bot.id" @deleted="onDeleted" /></template>
      </BotSidePanel>
    </div>
  </div>
</template>
