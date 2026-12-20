<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref } from 'vue'
import { RouterLink, useRouter } from 'vue-router'
import { createBotChat, newHomeChat, putBotsSettings, resumeBot } from '../../api/bots'
import { errorMessage } from '../../api/http'
import { adoptBot } from '../../bots/botActions'
import { pageBadge } from '../../bots/pageBadge'
import { botRoute } from '../../bots/routes'
import {
  CHATS_UNTITLED, NEW_HOME_CHAT_CONFIRM, NEW_HOME_CHAT_DESCRIPTION, NEW_HOME_CHAT_DONT_ASK, NEW_HOME_CHAT_TITLE, PANEL_HIDE,
  PANEL_SHOW, PANEL_SHOW_NEEDS_YOU_ONE, PANEL_SHOW_NEEDS_YOU_OTHER, PANEL_TAB_CHATS, PAUSED_BANNER, PAUSED_RESUME, PILL_ARIA,
  PLUS_NEW_CHAT_WITH, PLUS_NEW_HOME_CHAT, PLUS_NEW_HOME_CHAT_HINT, PLUS_SIDE_CHATS_WITH, TAB_HOME, TAB_HOME_DETAIL, TAB_SIDE_DETAIL,
} from '../../bots/textsPage'
import { fill } from '../../bots/texts'
import { useBotsStore } from '../../stores/bots'
import type { Bot, BotChat, BotOverview } from '../../types/api'
import ConfirmDialog from '../ConfirmDialog.vue'
import DisplayStateIcon from '../DisplayStateIcon.vue'
import BotAvatar from './BotAvatar.vue'

// The top of the bot's page: the pill with its face (opens the panel on "Início"), the tabs of the open chats (Home and the side
// chats), the "+" menu and the button of the panel; under them, the strip of a paused bot. What the backend refuses (a paused bot, the
// bots turned off: 409) shows as a line under the tabs and never breaks the page.
const props = defineProps<{
  bot: Bot
  overview?: BotOverview | null
  chats: BotChat[]
  /** Session id of the chat on the page. */
  activeChat: string | null
  panelOpen: boolean
  reserveNavigationSpace?: boolean
}>()
const emit = defineEmits<{ 'open-panel': []; 'toggle-panel': [] }>()

const router = useRouter()
const store = useBotsStore()

const error = ref<string | null>(null)
const sideChats = computed(() => props.chats.filter((chat) => !chat.home && !chat.closed))
const homeActive = computed(() => props.activeChat === props.bot.chat_session_id)
const needsYou = computed(() => props.overview?.needsYou ?? 0)
const badge = computed(() => pageBadge(props.bot, props.overview))

const toggleLabel = computed(() => {
  if (props.panelOpen) return PANEL_HIDE
  if (needsYou.value > 0) return fill(needsYou.value === 1 ? PANEL_SHOW_NEEDS_YOU_ONE : PANEL_SHOW_NEEDS_YOU_OTHER, { count: needsYou.value })
  return PANEL_SHOW
})

function stateOf(chat: BotChat) {
  return chat.state && chat.state !== 'finished' ? chat.state : null
}

// --- "+" menu ------------------------------------------------------------------------------------------

const menuOpen = ref(false)
const plusRoot = ref<HTMLElement | null>(null)
const plusButton = ref<HTMLButtonElement | null>(null)
const menu = ref<HTMLElement | null>(null)

const entries = () => Array.from(menu.value?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? [])

async function openMenu() {
  menuOpen.value = true
  document.addEventListener('pointerdown', onOutside)
  await nextTick()
  entries()[0]?.focus()
}

function closeMenu(returnFocus = true) {
  menuOpen.value = false
  document.removeEventListener('pointerdown', onOutside)
  if (returnFocus) plusButton.value?.focus()
}

function onOutside(event: Event) {
  if (!plusRoot.value?.contains(event.target as Node)) closeMenu(false)
}

onBeforeUnmount(() => document.removeEventListener('pointerdown', onOutside))

function onMenuKey(event: KeyboardEvent) {
  const list = entries()
  const current = list.indexOf(document.activeElement as HTMLElement)
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    closeMenu()
  } else if (event.key === 'Tab') {
    closeMenu()
  } else if (list.length && ['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
    event.preventDefault()
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? list.length - 1
      : (current + (event.key === 'ArrowDown' ? 1 : -1) + list.length) % list.length
    list[next]?.focus()
  }
}

// --- New Home Chat -------------------------------------------------------------------------------------

const confirming = ref(false)
const dontAsk = ref(false)

function askNewHome() {
  closeMenu()
  error.value = null
  if (store.settings.confirm_new_home) {
    dontAsk.value = false
    confirming.value = true
  } else {
    void startHomeChat()
  }
}

async function confirmNewHome() {
  confirming.value = false
  if (dontAsk.value) {
    try {
      store.settings = await putBotsSettings({ confirm_new_home: false })
    } catch (e) {
      error.value = errorMessage(e)
      return
    }
  }
  await startHomeChat()
}

async function startHomeChat() {
  try {
    const created = await newHomeChat(props.bot.id)
    void store.reload()
    await router.push(botRoute(props.bot.id, created.session_id))
  } catch (e) {
    error.value = errorMessage(e)
  }
}

// --- New side chat -------------------------------------------------------------------------------------

async function startSideChat() {
  closeMenu()
  error.value = null
  try {
    const created = await createBotChat(props.bot.id)
    void store.reload({ botId: props.bot.id })
    await router.push(botRoute(props.bot.id, created.session_id))
  } catch (e) {
    error.value = errorMessage(e)
  }
}

// --- Paused strip --------------------------------------------------------------------------------------

async function resume() {
  error.value = null
  try {
    adoptBot(store, await resumeBot(props.bot.id))
    void store.reload({ botId: props.bot.id })
  } catch (e) {
    error.value = errorMessage(e)
  }
}
</script>

<template>
  <header data-test="bot-header" class="flex shrink-0 flex-col border-b border-line">
    <div
      class="flex min-h-12 items-center gap-1.5 max-lg:relative"
      :class="reserveNavigationSpace ? 'pr-3 pl-[3.125rem]' : 'px-3'"
    >
      <!-- The heading of the page: the pill that follows is a button, so the name is said once here and stays out of sight. -->
      <h1 data-test="bot-heading" class="sr-only">{{ bot.name }}</h1>
      <button
        type="button"
        data-test="bot-pill"
        :aria-label="fill(PILL_ARIA, { name: bot.name })"
        :title="fill(PILL_ARIA, { name: bot.name })"
        class="flex h-9 max-w-[220px] shrink-0 max-lg:max-w-[45%] cursor-pointer items-center gap-2 rounded-full border border-line-strong bg-card py-0 pr-3 pl-1.5 text-sm font-medium text-fg hover:bg-elevated focus-visible:outline-2 focus-visible:outline-primary"
        @click="emit('open-panel')"
      >
        <BotAvatar :bot="bot" :size="24" :badge="badge" />
        <span data-test="bot-pill-name" class="min-w-0 truncate">{{ bot.name }}</span>
      </button>

      <nav :aria-label="PANEL_TAB_CHATS" class="flex min-w-0 items-center gap-0.5 overflow-x-auto px-1">
        <RouterLink
          :to="botRoute(bot.id)"
          data-test="chat-tab"
          :aria-current="homeActive ? 'page' : undefined"
          :title="TAB_HOME_DETAIL"
          class="flex h-8 shrink-0 items-center rounded-md px-2.5 text-sm no-underline focus-visible:outline-2 focus-visible:outline-primary"
          :class="homeActive ? 'bg-card font-semibold text-fg' : 'font-medium text-fg-muted hover:bg-card hover:text-fg'"
        >{{ TAB_HOME }}</RouterLink>
        <RouterLink
          v-for="chat in sideChats"
          :key="chat.sessionId"
          :to="botRoute(bot.id, chat.sessionId)"
          data-test="chat-tab"
          :aria-current="activeChat === chat.sessionId ? 'page' : undefined"
          :title="TAB_SIDE_DETAIL"
          class="flex h-8 max-w-[200px] shrink-0 items-center gap-1.5 rounded-md px-2.5 text-sm no-underline focus-visible:outline-2 focus-visible:outline-primary"
          :class="activeChat === chat.sessionId ? 'bg-card font-semibold text-fg' : 'font-medium text-fg-muted hover:bg-card hover:text-fg'"
        >
          <DisplayStateIcon v-if="stateOf(chat)" :display="stateOf(chat)!" :size="11" data-test="chat-tab-state" />
          <span class="min-w-0 truncate">{{ chat.title || CHATS_UNTITLED }}</span>
        </RouterLink>
      </nav>

      <div ref="plusRoot" class="shrink-0 lg:relative">
        <button
          ref="plusButton"
          type="button"
          data-test="plus-menu"
          :aria-label="fill(PLUS_SIDE_CHATS_WITH, { name: bot.name })"
          :title="fill(PLUS_SIDE_CHATS_WITH, { name: bot.name })"
          aria-haspopup="menu"
          :aria-expanded="menuOpen"
          class="flex size-8 cursor-pointer items-center justify-center rounded-md border-0 bg-transparent p-0 text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary aria-expanded:bg-card aria-expanded:text-fg"
          @click="menuOpen ? closeMenu() : openMenu()"
          @keydown.enter.prevent="menuOpen ? closeMenu() : openMenu()"
          @keydown.down.prevent="menuOpen || openMenu()"
        >
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><line x1="12" y1="5" x2="12" y2="19" /><line x1="5" y1="12" x2="19" y2="12" /></svg>
        </button>
        <div
          v-if="menuOpen"
          ref="menu"
          role="menu"
          :aria-label="fill(PLUS_SIDE_CHATS_WITH, { name: bot.name })"
          class="absolute left-0 top-full z-40 mt-1 flex w-64 flex-col rounded-lg border border-line-strong bg-card p-1 shadow-lg max-lg:left-3 max-lg:max-w-[calc(100%_-_1.5rem)]"
          @keydown="onMenuKey"
        >
          <button
            type="button"
            role="menuitem"
            data-test="plus-new-home"
            class="flex cursor-pointer flex-col items-start rounded-md border-0 bg-transparent px-2.5 py-1.5 text-left text-sm text-fg hover:bg-elevated focus:bg-elevated focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-fg-muted"
            @click="askNewHome"
          >
            <span>{{ PLUS_NEW_HOME_CHAT }}</span>
            <span class="text-xs text-fg-muted">{{ PLUS_NEW_HOME_CHAT_HINT }}</span>
          </button>
          <div role="separator" class="my-1 border-t border-line" />
          <p class="m-0 px-2.5 pt-0.5 pb-1 text-xs font-medium text-fg-muted">{{ fill(PLUS_SIDE_CHATS_WITH, { name: bot.name }) }}</p>
          <button
            type="button"
            role="menuitem"
            data-test="plus-new-chat"
            class="cursor-pointer rounded-md border-0 bg-transparent px-2.5 py-1.5 text-left text-sm text-fg hover:bg-elevated focus:bg-elevated focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-fg-muted"
            @click="startSideChat"
          >{{ fill(PLUS_NEW_CHAT_WITH, { name: bot.name }) }}</button>
        </div>
      </div>

      <span class="grow" />

      <button
        type="button"
        data-test="panel-toggle"
        :aria-pressed="panelOpen"
        :aria-label="toggleLabel"
        :title="toggleLabel"
        class="relative flex size-8 shrink-0 cursor-pointer items-center justify-center rounded-md border-0 p-0 hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
        :class="panelOpen ? 'bg-card text-fg' : 'bg-transparent text-fg-muted'"
        @click="emit('toggle-panel')"
      >
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2" /><line x1="15" y1="4" x2="15" y2="20" /></svg>
        <span v-if="needsYou > 0 && !panelOpen" data-test="panel-toggle-needs" class="absolute -top-0.5 -right-0.5 flex rounded-full bg-bg">
          <DisplayStateIcon display="waiting" :size="11" />
        </span>
      </button>
    </div>

    <p v-if="error" data-test="bot-header-error" role="alert" class="m-0 border-t border-line px-4 py-2 text-sm text-diff-del-fg">{{ error }}</p>

    <div
      v-if="bot.paused"
      data-test="paused-banner"
      class="flex items-center gap-3 border-t border-line bg-card px-4 py-2 text-sm text-fg"
    >
      <svg width="14" height="14" viewBox="0 0 24 24" class="shrink-0 fill-fg-muted" aria-hidden="true"><rect x="6" y="5" width="4.2" height="14" rx="1" /><rect x="13.8" y="5" width="4.2" height="14" rx="1" /></svg>
      <span class="min-w-0 grow">{{ PAUSED_BANNER }}</span>
      <button
        type="button"
        data-test="paused-resume"
        class="h-8 shrink-0 cursor-pointer rounded-lg border-0 bg-primary px-3 text-sm font-semibold text-primary-fg hover:bg-primary-soft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
        @click="resume"
      >{{ PAUSED_RESUME }}</button>
    </div>

    <ConfirmDialog
      v-if="confirming"
      :title="NEW_HOME_CHAT_TITLE"
      :confirm-label="NEW_HOME_CHAT_CONFIRM"
      tone="primary"
      @confirm="confirmNewHome"
      @cancel="confirming = false"
    >
      <p class="m-0 text-sm text-fg-muted">{{ fill(NEW_HOME_CHAT_DESCRIPTION, { name: bot.name }) }}</p>
      <label class="flex cursor-pointer items-center gap-2 text-sm text-fg">
        <input v-model="dontAsk" type="checkbox" data-test="dont-ask" class="size-4 accent-primary" />
        {{ NEW_HOME_CHAT_DONT_ASK }}
      </label>
    </ConfirmDialog>
  </header>
</template>
