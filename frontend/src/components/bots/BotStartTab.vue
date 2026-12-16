<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import { pauseBot, resumeBot, updateBot } from '../../api/bots'
import { ApiError, errorMessage } from '../../api/http'
import { adoptBot } from '../../bots/botActions'
import { headerLine } from '../../automations/rows'
import { HEADER_IDLE, HEADER_IDLE_NEXT, HEADER_RUNNING } from '../../automations/textsPanel'
import { pageBadge } from '../../bots/pageBadge'
import { botRoute } from '../../bots/routes'
import { secondLine } from '../../bots/secondLine'
import { fill } from '../../bots/texts'
import {
  ERR_GENERIC, MENU_COPY_PATH, MENU_PATH_COPIED, MENU_PAUSE, MENU_RESUME, MENU_SETTINGS, NEEDS_ACTION_FOR,
  NEEDS_CHAT, NEEDS_OPEN, NEEDS_PERMISSION, NEEDS_PERMISSION_TOOL, NEEDS_TITLE, NEEDS_WAITING, NEEDS_WORKER, PANEL_MORE,
  PANEL_SETTINGS_TITLE, ROW_IDLE, ROW_RENAME_ARIA, SETTINGS_EDIT_PICTURE,
} from '../../bots/textsPage'
import { useMinuteClock } from '../../minuteClock'
import { useAutomationsStore } from '../../stores/automations'
import { useBotRoutinesStore } from '../../stores/botRoutines'
import { useBotsStore } from '../../stores/bots'
import type { Bot, BotPending } from '../../types/api'
import BotAutomationsGroup from '../automations/BotAutomationsGroup.vue'
import DisplayStateIcon from '../DisplayStateIcon.vue'
import MoreMenu from '../ui/MoreMenu.vue'
import BotAvatar from './BotAvatar.vue'
import BotItemsBoard from './items/BotItemsBoard.vue'
import MascotPicker from './MascotPicker.vue'
import BotSuggestions from './routines/BotSuggestions.vue'

// The "Início" tab of the panel: the bot (picture, name, state, settings, "Mais"), what needs the person (the pendings of the chats
// here, then the board of items with its Needs you group right under them).
const props = defineProps<{ bot: Bot }>()

const route = useRoute()
const store = useBotsStore()
const automations = useAutomationsStore()
const routines = useBotRoutinesStore()
const clock = useMinuteClock()

// What the screen knows of the bot now: a change the backend just confirmed shows before the next reading.
const current = computed(() => store.byId(props.bot.id) ?? props.bot)
const overview = computed(() => store.overview[props.bot.id] ?? null)
const badge = computed(() => pageBadge(current.value, overview.value))

const error = ref<string | null>(null)
const status = ref<string | null>(null)
let statusTimer: ReturnType<typeof setTimeout> | null = null
onBeforeUnmount(() => {
  if (statusTimer) clearTimeout(statusTimer)
  document.removeEventListener('pointerdown', onOutside)
})

function say(text: string) {
  status.value = text
  if (statusTimer) clearTimeout(statusTimer)
  statusTimer = setTimeout(() => { status.value = null }, 3000)
}

// --- State line ----------------------------------------------------------------------------------------

// The line of the panel is the state only: with nothing happening it says the bot is available, not its description. A bot with
// automations says what they are doing instead (RA U 2.12): "Rodando nome", or "Ocioso" with the next one that will start. Its Look
// around counts as one more of them. Paused and "needs you" still come first; the rest gives way to something that is running.

// The Suggestions are read once for the header; `bots.changed` keeps them up to date (`bindRealtime`).
watch(() => props.bot.id, (id) => { if (!(id in routines.upNext)) void routines.loadBot(id) }, { immediate: true })

// The Look around as the header sees it: only when it has something to say (it is running, or it has a next time).
const lookForHeader = computed(() => {
  const look = current.value.look_around
  const state = routines.upNext[props.bot.id]?.state
  const running = state?.running === true || routines.looking.has(props.bot.id)
  if (!look.on || (!running && state?.nextAt === undefined)) return undefined
  return { on: true, running, nextAt: state?.nextAt }
})

const stateLine = computed(() => {
  const line = secondLine({ paused: current.value.paused, description: null }, overview.value)
  const mine = automations.forBot(props.bot.id)
  const look = lookForHeader.value
  if ((mine.length === 0 && !look) || line.kind === 'paused' || line.kind === 'needs_you') return line.kind ? line : { kind: 'idle' as const, text: ROW_IDLE }
  const head = headerLine(mine, clock.value, look)
  if (head.kind === 'running') return { kind: 'automation' as const, text: fill(HEADER_RUNNING, { name: head.name }) }
  if (line.kind) return line
  if (head.kind === 'idleNext') return { kind: 'idle' as const, text: fill(HEADER_IDLE_NEXT, { name: head.name, when: head.when }) }
  return { kind: 'idle' as const, text: HEADER_IDLE }
})

// --- Picture -------------------------------------------------------------------------------------------

const pickerOpen = ref(false)
const pictureRoot = ref<HTMLElement | null>(null)
const pictureButton = ref<HTMLButtonElement | null>(null)

function togglePicker() {
  pickerOpen.value = !pickerOpen.value
  if (pickerOpen.value) document.addEventListener('pointerdown', onOutside)
  else document.removeEventListener('pointerdown', onOutside)
}

function closePicker(returnFocus: boolean) {
  pickerOpen.value = false
  document.removeEventListener('pointerdown', onOutside)
  if (returnFocus) pictureButton.value?.focus()
}

function onOutside(event: Event) {
  if (!pictureRoot.value?.contains(event.target as Node)) closePicker(false)
}

function onPickerKey(event: KeyboardEvent) {
  if (event.key !== 'Escape') return
  event.preventDefault()
  event.stopPropagation()
  closePicker(true)
}

async function pickPicture(value: { mascot: string; color: string }) {
  error.value = null
  try {
    adoptBot(store, await updateBot(props.bot.id, value))
  } catch (e) {
    error.value = errorMessage(e)
  }
}

// --- Name ----------------------------------------------------------------------------------------------

const editing = ref(false)
const draft = ref('')
const nameInput = ref<HTMLInputElement | null>(null)
let saving = false

async function startEdit() {
  draft.value = current.value.name
  error.value = null
  editing.value = true
  await nextTick()
  nameInput.value?.focus()
  nameInput.value?.select()
}

async function saveName() {
  if (!editing.value || saving) return
  const name = draft.value.trim()
  if (!name || name === current.value.name) {
    editing.value = false
    return
  }
  saving = true
  try {
    adoptBot(store, await updateBot(props.bot.id, { name }))
    editing.value = false
  } catch (e) {
    // The field stays open with what was typed, and the message says why (a name already taken, for one).
    error.value = errorMessage(e)
  } finally {
    saving = false
  }
}

function cancelEdit() {
  editing.value = false
  error.value = null
}

// --- Settings and "Mais" -------------------------------------------------------------------------------

const settingsTo = computed(() => ({ query: { ...route.query, panel: 'settings' } }))

const menuItems = computed(() => [
  { id: 'pause', label: current.value.paused ? MENU_RESUME : MENU_PAUSE },
  { id: 'copy-path', label: MENU_COPY_PATH },
])

async function onMenu(id: string) {
  error.value = null
  try {
    if (id === 'pause') {
      adoptBot(store, await (current.value.paused ? resumeBot : pauseBot)(props.bot.id))
      void store.reload({ botId: props.bot.id })
    } else if (id === 'copy-path') {
      // Without the clipboard (a page the browser does not trust with it) there is nothing to copy with.
      if (!navigator.clipboard) throw new Error(ERR_GENERIC)
      await navigator.clipboard.writeText(current.value.home)
      say(MENU_PATH_COPIED)
    }
  } catch (e) {
    // The backend's refusals have their message; anything else (the browser's own errors are in English) is the generic one.
    error.value = e instanceof ApiError ? errorMessage(e) : ERR_GENERIC
  }
}

// --- What needs the person ----------------------------------------------------------------------------

function whatLine(item: BotPending): string {
  if (item.kind === 'question') return NEEDS_WAITING
  return item.tool ? fill(NEEDS_PERMISSION_TOOL, { tool: item.tool }) : NEEDS_PERMISSION
}

function whereLine(item: BotPending): string {
  return item.source === 'worker'
    ? fill(NEEDS_WORKER, { name: item.title || current.value.name })
    : fill(NEEDS_CHAT, { name: current.value.name })
}

function openTarget(item: BotPending) {
  return item.source === 'worker'
    ? { name: 'session', params: { id: item.sessionId } }
    : botRoute(props.bot.id, item.chatId)
}

function openLabel(item: BotPending): string {
  return fill(NEEDS_ACTION_FOR, { action: NEEDS_OPEN, title: item.title || current.value.name })
}
</script>

<template>
  <div data-test="bot-start-tab" class="flex flex-col gap-5 p-4">
    <section class="flex items-start gap-3">
      <div ref="pictureRoot" class="relative shrink-0" @keydown="pickerOpen && onPickerKey($event)">
        <button
          ref="pictureButton"
          type="button"
          data-test="bot-picture"
          :aria-label="SETTINGS_EDIT_PICTURE"
          :title="SETTINGS_EDIT_PICTURE"
          aria-haspopup="dialog"
          :aria-expanded="pickerOpen"
          class="flex cursor-pointer rounded-xl border-0 bg-transparent p-0 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
          @click="togglePicker"
        >
          <BotAvatar :bot="current" :size="48" :badge="badge" />
        </button>
        <div
          v-if="pickerOpen"
          role="dialog"
          :aria-label="SETTINGS_EDIT_PICTURE"
          class="absolute top-full left-0 z-30 mt-2 rounded-xl border border-line-strong bg-card p-3 shadow-lg"
        >
          <MascotPicker :mascot="current.mascot" :color="current.color" @update="pickPicture" />
        </div>
      </div>

      <div class="flex min-w-0 grow flex-col gap-0.5">
        <input
          v-if="editing"
          ref="nameInput"
          v-model="draft"
          data-test="bot-name-input"
          type="text"
          maxlength="80"
          :aria-label="fill(ROW_RENAME_ARIA, { name: current.name })"
          class="h-8 w-full min-w-0 rounded-md border border-line-strong bg-bg px-2 text-base font-semibold text-fg focus-visible:outline-2 focus-visible:outline-primary"
          @keydown.enter.prevent="saveName"
          @keydown.esc.prevent.stop="cancelEdit"
          @blur="saveName"
        />
        <button
          v-else
          type="button"
          data-test="bot-name"
          :aria-label="fill(ROW_RENAME_ARIA, { name: current.name })"
          :title="fill(ROW_RENAME_ARIA, { name: current.name })"
          class="h-8 w-full min-w-0 cursor-text truncate rounded-md border-0 bg-transparent px-2 text-left text-base font-semibold text-fg hover:bg-card focus-visible:outline-2 focus-visible:outline-primary"
          @click="startEdit"
        >{{ current.name }}</button>
        <p data-test="bot-state-line" class="m-0 flex min-w-0 items-center gap-1.5 px-2 text-sm text-fg-muted">
          <DisplayStateIcon v-if="stateLine.kind === 'needs_you'" display="waiting" :size="12" />
          <DisplayStateIcon v-else-if="stateLine.kind === 'replying' || stateLine.kind === 'automation'" display="running" :size="12" />
          <span class="min-w-0 truncate">{{ stateLine.text }}</span>
        </p>
      </div>

      <RouterLink
        :to="settingsTo"
        data-test="bot-settings"
        :aria-label="PANEL_SETTINGS_TITLE"
        :title="MENU_SETTINGS"
        class="flex size-7 shrink-0 items-center justify-center rounded-lg text-fg-subtle no-underline hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
      >
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z" /><circle cx="12" cy="12" r="3" /></svg>
      </RouterLink>
      <MoreMenu :label="PANEL_MORE" :items="menuItems" @select="onMenu" />
    </section>

    <p v-if="error" data-test="bot-start-error" role="alert" class="m-0 text-sm text-diff-del-fg">{{ error }}</p>
    <p v-if="status" data-test="bot-start-status" role="status" class="m-0 text-sm text-fg-muted">{{ status }}</p>

    <BotItemsBoard :bot="current" :pending-count="overview ? overview.pending.length : null">
      <template #pending>
        <section v-if="overview && overview.pending.length > 0" aria-labelledby="bot-needs-title" class="flex flex-col gap-2">
          <h3 id="bot-needs-title" class="m-0 text-xs font-semibold tracking-wide text-fg-muted uppercase">{{ NEEDS_TITLE }}</h3>
          <ul class="m-0 flex list-none flex-col gap-1.5 p-0">
            <li
              v-for="(item, index) in overview.pending"
              :key="`${item.sessionId}-${item.kind}-${index}`"
              data-test="needs-row"
              class="flex items-center gap-2.5 rounded-lg border border-line bg-card px-3 py-2"
            >
              <DisplayStateIcon display="waiting" :size="14" />
              <div class="flex min-w-0 grow flex-col">
                <span data-test="needs-what" class="truncate text-sm font-medium text-fg">{{ whatLine(item) }}</span>
                <span data-test="needs-where" class="truncate text-xs text-fg-muted">{{ whereLine(item) }}</span>
              </div>
              <RouterLink
                :to="openTarget(item)"
                data-test="needs-open"
                :aria-label="openLabel(item)"
                :title="openLabel(item)"
                class="flex h-7 shrink-0 items-center rounded-md border border-line-strong px-2.5 text-sm font-medium text-fg no-underline hover:bg-elevated focus-visible:outline-2 focus-visible:outline-primary"
              >{{ NEEDS_OPEN }}</RouterLink>
            </li>
          </ul>
        </section>
      </template>
    </BotItemsBoard>

    <BotAutomationsGroup :bot="current" />

    <BotSuggestions :bot="current" />
  </div>
</template>
