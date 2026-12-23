<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink, type RouteLocationRaw } from 'vue-router'
import { pauseBot, resumeBot, updateBot } from '../../api/bots'
import { ApiError, errorMessage } from '../../api/http'
import { adoptBot } from '../../bots/botActions'
import { headerLine } from '../../automations/rows'
import { HEADER_IDLE, HEADER_IDLE_NEXT, HEADER_RUNNING } from '../../automations/textsPanel'
import { asksPerson, useBotOverview, useUnlistedConversations } from '../../bots/botWaiting'
import { pageBadge } from '../../bots/pageBadge'
import { botRoute, sessionRoute } from '../../bots/routes'
import { secondLine } from '../../bots/secondLine'
import { fill } from '../../bots/texts'
import {
  CHATS_HOME, CHATS_UNTITLED, ERR_GENERIC, MENU_COPY_PATH, MENU_PATH_COPIED, MENU_PAUSE, MENU_RESUME, NEEDS_ACTION_FOR,
  NEEDS_CHAT, NEEDS_ERROR, NEEDS_OPEN, NEEDS_PERMISSION, NEEDS_PERMISSION_TOOL, NEEDS_TITLE, NEEDS_UNREAD, NEEDS_WAITING, NEEDS_WORKER, PANEL_MORE,
  ROW_IDLE, ROW_RENAME_ARIA, SETTINGS_EDIT_PICTURE,
} from '../../bots/textsPage'
import { useMinuteClock } from '../../minuteClock'
import { useAutomationsStore } from '../../stores/automations'
import { useBotRoutinesStore } from '../../stores/botRoutines'
import { useBotsStore } from '../../stores/bots'
import type { Bot, BotPending, Session } from '../../types/api'
import BotAutomationsGroup from '../automations/BotAutomationsGroup.vue'
import DisplayStateIcon from '../DisplayStateIcon.vue'
import IconFermata from '../icons/IconFermata.vue'
import { BTN } from '../ui/buttonStyles'
import MoreMenu from '../ui/MoreMenu.vue'
import BotAvatar from './BotAvatar.vue'
import BotItemsBoard from './items/BotItemsBoard.vue'
import MascotPicker from './MascotPicker.vue'
import BotSuggestions from './routines/BotSuggestions.vue'

// The "Início" tab of the panel, in the order of the three questions of the page: who the bot is and what it is doing (picture, name,
// state, "Mais"), what it wants from the person (the pendings of the chats, then the items that wait), and what comes next (the
// other items, the automations and the suggestions).
const props = defineProps<{ bot: Bot }>()

const store = useBotsStore()
const automations = useAutomationsStore()
const routines = useBotRoutinesStore()
const clock = useMinuteClock()

// What the screen knows of the bot now: a change the backend just confirmed shows before the next reading.
const current = computed(() => store.byId(props.bot.id) ?? props.bot)
const overview = computed(() => store.overview[props.bot.id] ?? null)
// What is asked of the person here; the face and the line under the name count the whole bot, as the sidebar does.
const asked = computed(() => overview.value?.pending.filter(asksPerson) ?? [])
// The other conversations that count puts under the name: a reply not read yet, an error. Without a row here the count has no reason to show.
const unlistedOf = useUnlistedConversations()
const unlisted = computed(() => (overview.value ? unlistedOf(props.bot.id, overview.value) : []))
const overviewOf = useBotOverview()
const whole = computed(() => overviewOf(props.bot.id))
const badge = computed(() => pageBadge(current.value, whole.value))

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
// automations says what they are doing instead (RA U 2.12): "Rodando nome", or "Disponível" with the next one that will start. Its Look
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
  const line = secondLine({ paused: current.value.paused, description: null }, whole.value)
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

// --- "Mais" -------------------------------------------------------------------------------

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

/** One line of "Espera você": a prompt, or a conversation with news. */
interface NeedsRow {
  key: string
  what: string
  where: string
  to: RouteLocationRaw
  label: string
}

const openLabel = (title: string) => fill(NEEDS_ACTION_FOR, { action: NEEDS_OPEN, title })

function sessionWhat(session: Session): string {
  if (session.pending_kind === 'question') return NEEDS_WAITING
  // The prompt arrived before the summary that names it.
  if (session.pending_kind || session.state === 'awaiting_decision') return NEEDS_PERMISSION
  return session.state === 'error' ? NEEDS_ERROR : NEEDS_UNREAD
}

const rows = computed<NeedsRow[]>(() => [
  ...asked.value.map((item, index) => ({
    key: `${item.sessionId}-${item.kind}-${index}`,
    what: whatLine(item),
    where: whereLine(item),
    to: openTarget(item),
    label: openLabel(item.title || current.value.name),
  })),
  ...unlisted.value.map((session) => {
    const title = session.bot?.home ? CHATS_HOME : session.title || CHATS_UNTITLED
    return { key: session.session_id, what: sessionWhat(session), where: title, to: sessionRoute(session), label: openLabel(title) }
  }),
])
</script>

<template>
  <div data-test="bot-start-tab" class="flex flex-col gap-7 px-4 pt-4 pb-8">
    <section class="flex items-center gap-3">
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
          <BotAvatar :bot="current" :size="52" :badge="badge" />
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
          class="h-9 w-full min-w-0 rounded-md border border-line-strong bg-bg px-2 text-[1.375rem] font-semibold tracking-[-0.02em] text-fg [font-stretch:92%] focus-visible:outline-2 focus-visible:outline-primary"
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
          class="h-9 w-full min-w-0 cursor-text truncate rounded-md border border-transparent bg-transparent px-2 text-left text-[1.375rem] font-semibold tracking-[-0.02em] text-fg [font-stretch:92%] pointer-coarse:h-11 hover:bg-card focus-visible:outline-2 focus-visible:outline-primary"
          @click="startEdit"
        >{{ current.name }}</button>
        <p data-test="bot-state-line" class="m-0 flex min-w-0 items-center gap-1.5 px-2 text-sm" :class="stateLine.kind === 'needs_you' ? 'text-secondary-soft' : ['replying', 'working', 'automation'].includes(stateLine.kind ?? '') ? 'text-ok' : 'text-fg-muted'">
          <DisplayStateIcon v-if="stateLine.kind === 'needs_you'" display="waiting" :size="12" />
          <DisplayStateIcon v-else-if="stateLine.kind === 'replying' || stateLine.kind === 'working' || stateLine.kind === 'automation'" display="running" :size="12" />
          <span class="min-w-0 truncate">{{ stateLine.text }}</span>
        </p>
      </div>

      <MoreMenu :label="PANEL_MORE" :items="menuItems" @select="onMenu" />
    </section>

    <p v-if="error" data-test="bot-start-error" role="alert" class="m-0 text-sm text-diff-del-fg">{{ error }}</p>
    <p v-if="status" data-test="bot-start-status" role="status" class="m-0 text-sm text-fg-muted">{{ status }}</p>

    <BotItemsBoard :bot="current" :pending-count="overview ? rows.length : null">
      <template #pending>
        <section v-if="rows.length > 0" aria-labelledby="bot-needs-title" class="flex flex-col">
          <div class="flex min-h-9 items-center gap-2 border-b border-line-strong px-1">
            <IconFermata :size="16" class="text-secondary" />
            <h3 id="bot-needs-title" class="m-0 text-[0.9375rem] font-semibold">{{ NEEDS_TITLE }}</h3>
          </div>
          <ul class="m-0 flex list-none flex-col p-0">
            <li
              v-for="row in rows"
              :key="row.key"
              data-test="needs-row"
              class="flex items-center gap-3 border-b border-line px-1 py-2.5"
            >
              <div class="flex min-w-0 grow flex-col">
                <span data-test="needs-what" class="text-sm font-medium text-fg">{{ row.what }}</span>
                <span data-test="needs-where" class="truncate text-[0.8125rem] text-fg-muted">{{ row.where }}</span>
              </div>
              <RouterLink
                :to="row.to"
                data-test="needs-open"
                :aria-label="row.label"
                :title="row.label"
                :class="BTN"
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
