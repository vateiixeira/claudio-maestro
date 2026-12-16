<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId } from 'vue'
import { useRouter } from 'vue-router'
import { createAutomation, updateAutomation } from '../../../api/automations'
import { ApiError } from '../../../api/http'
import { openBotChatWithDraft } from '../../../automations/drafts'
import {
  cronState, defaultSchedule, ruleToSchedule, sameSchedule, scheduleToRule, type EditorSchedule,
} from '../../../automations/schedule'
import { AGENT_SAME, BOT_TARGET, CANCEL, RESULTS_NONE, RUNS_IN_HOME, RUNS_IN_NEW, RUNS_IN_UNTITLED } from '../../../automations/texts'
import { CARD_EDIT_IN_CHAT } from '../../../automations/textsChat'
import {
  CRON_ENTER, CRON_INVALID, EDITOR_ADD_EVENTS_DRAFT, EDITOR_AGENT, EDITOR_AGENT_IN_CHAT, EDITOR_AGENT_IN_CHAT_HELP, EDITOR_CREATE,
  EDITOR_EDIT, EDITOR_EFFORT, EDITOR_EVENTS, EDITOR_EVENTS_EDIT_DRAFT, EDITOR_FOOTER, EDITOR_GRACE, EDITOR_GRACE_HELP, EDITOR_LET_REACT,
  EDITOR_LET_REACT_HELP, EDITOR_MODEL, EDITOR_NAME, EDITOR_NAME_MISSING, EDITOR_NAME_PLACEHOLDER, EDITOR_ON_EVENTS_DRAFT, EDITOR_PRECHECK,
  EDITOR_PRECHECK_PLACEHOLDER, EDITOR_PRECHECK_TIMEOUT, EDITOR_PROMPT_BOT, EDITOR_PROMPT_MISSING, EDITOR_PROMPT_PLACEHOLDER,
  EDITOR_PROMPT_PROJECT, EDITOR_RESULTS_TO, EDITOR_RUNS_IN, EDITOR_SAVE_CREATE, EDITOR_SAVE_EDIT, EDITOR_SAVE_FAILED, EDITOR_SAVING,
  EDITOR_SESSION, EDITOR_SESSION_FRESH, EDITOR_SESSION_HELP, EDITOR_SESSION_REUSE, EDITOR_WHEN, EDITOR_WORKSPACE, GRACE_OPTIONS,
  PRECHECK_TIMEOUTS,
} from '../../../automations/textsEditor'
import { DETAIL_AGENT_DEFAULT } from '../../../automations/textsPage'
import { fill } from '../../../bots/texts'
import { ALL_EFFORTS, EFFORT_LABELS } from '../../../sessionOptions'
import { useBotsStore } from '../../../stores/bots'
import { useModelsStore } from '../../../stores/models'
import { useProjectsStore } from '../../../stores/projects'
import { useSessionsStore } from '../../../stores/sessions'
import type { Effort } from '../../../types/api'
import type { Automation, AutomationInput, BotInput } from '../../../types/automations'
import { worktreeLabel } from '../../../worktree'
import ToggleSwitch from '../../ui/ToggleSwitch.vue'
import { BTN } from '../../ui/buttonStyles'
import OptionMenu, { type MenuOption } from '../../session/OptionMenu.vue'
import { graceText } from '../page/display'
import AutomationSchedulePicker from './AutomationSchedulePicker.vue'
import AutomationTargetField, { type TargetOption } from './AutomationTargetField.vue'

// Create or edit an automation (RA U 5, SPEC 4.12). `automation` null creates; an automation edits it and sends only what changed.
// A bot automation never moves to another bot or to a project. Events are read here: they are edited in the chat of the bot.

const props = defineProps<{ automation?: Automation | null; botId?: string | null }>()
const emit = defineEmits<{ close: []; saved: [automation: Automation, created: boolean] }>()

type RunsIn = 'new' | 'home' | 'chat'

const router = useRouter()
const bots = useBotsStore()
const projects = useProjectsStore()
const sessions = useSessionsStore()
const models = useModelsStore()
void models.ensureFor('claude')

const DEFAULT_GRACE = 720
const DEFAULT_TIMEOUT = 60
const GRACE_MINUTES = [0, 30, 60, 180, 720, 1440, 2880]
const TIMEOUT_SECONDS = [30, 60, 120, 300, 600]
const INHERIT = 'inherit'

const editing = computed(() => props.automation ?? null)
const titleId = useId()
const nameId = useId()
const promptId = useId()
const panel = ref<HTMLElement | null>(null)
const nameInput = ref<HTMLInputElement | null>(null)
const requestedOpener = document.activeElement instanceof HTMLElement ? document.activeElement : null

// --- the first values ---

function firstTarget(): string {
  const saved = props.automation
  if (saved) return saved.bot ? `bot:${saved.bot.botId}` : `project:${saved.projectId ?? ''}`
  if (props.botId && bots.byId(props.botId) && bots.settings.enabled) return `bot:${props.botId}`
  const bot = bots.settings.enabled ? bots.bots[0] : undefined
  if (bot) return `bot:${bot.id}`
  const project = projects.regular[0]
  return project ? `project:${project.id}` : ''
}

function savedPrecheck(value: unknown): { command: string; timeout: number } {
  const found = value as { command?: unknown; timeoutSeconds?: unknown } | null
  if (!found || typeof found.command !== 'string') return { command: '', timeout: DEFAULT_TIMEOUT }
  return { command: found.command, timeout: typeof found.timeoutSeconds === 'number' ? found.timeoutSeconds : DEFAULT_TIMEOUT }
}

function savedRunsIn(saved: Automation | null | undefined): RunsIn {
  const target = saved?.bot
  if (!target || target.runsIn === 'new') return 'new'
  return target.chat?.sessionId ? 'chat' : 'home'
}

function savedWorkspace(saved: Automation | null | undefined): string {
  if (!saved || saved.projectId === null) return ''
  return saved.workspacePath ?? projects.byId(saved.projectId)?.path ?? ''
}

const first = props.automation ?? null
const firstSchedule = first ? ruleToSchedule(first.rrule) : defaultSchedule()
const firstPrecheck = savedPrecheck(first?.precheck)
const initial = {
  name: first?.name ?? '',
  prompt: first?.prompt ?? '',
  runsIn: savedRunsIn(first),
  resultsTo: first?.bot?.resultsTo ?? 'chat',
  letReact: !!first?.bot?.letBotReact,
  model: (first?.bot ? first.bot.agentSetup?.model : first?.model) ?? null,
  effort: (first?.bot ? first.bot.agentSetup?.effort : first?.effort) ?? null,
  workspace: savedWorkspace(first),
  reuse: first?.reuseSession ?? false,
  grace: first?.missedRunGraceMinutes ?? DEFAULT_GRACE,
  command: firstPrecheck.command,
  timeout: firstPrecheck.timeout,
}

const target = ref(firstTarget())
const name = ref(initial.name)
const prompt = ref(initial.prompt)
const schedule = ref<EditorSchedule>({ ...firstSchedule })
const runsIn = ref<RunsIn>(initial.runsIn)
const resultsTo = ref<string>(initial.resultsTo)
const letReact = ref(initial.letReact)
const model = ref<string | null>(initial.model)
const effort = ref<string | null>(initial.effort)
const workspace = ref(initial.workspace || projects.byId(Number(target.value.split(':')[1]))?.path || '')
const reuse = ref(initial.reuse)
const grace = ref(initial.grace)
const command = ref(initial.command)
const timeout = ref(initial.timeout)

const nameError = ref<string | null>(null)
const promptError = ref<string | null>(null)
const error = ref<string | null>(null)
const saving = ref(false)

// --- the target ---

const kind = computed(() => (target.value.startsWith('bot:') ? 'bot' : 'project'))
const targetId = computed(() => target.value.slice(target.value.indexOf(':') + 1))
const isBot = computed(() => kind.value === 'bot')
const bot = computed(() => (isBot.value ? bots.byId(targetId.value) : undefined))
const project = computed(() => (isBot.value ? undefined : projects.byId(Number(targetId.value))))
const botName = computed(() => bot.value?.name ?? '')

const targetOptions = computed<TargetOption[]>(() => {
  const botOptions: TargetOption[] = bots.settings.enabled || editing.value?.bot
    ? bots.bots.map((entry) => ({ value: `bot:${entry.id}`, label: fill(BOT_TARGET, { name: entry.name }), kind: 'bot' as const }))
    : []
  const projectOptions: TargetOption[] = projects.regular.map((entry) => ({ value: `project:${entry.id}`, label: entry.name, kind: 'project' as const }))
  // A bot cannot move to a project nor the other way: an edit sees only its own kind.
  if (editing.value) return editing.value.bot ? botOptions : projectOptions
  return [...botOptions, ...projectOptions]
})

function chooseTarget(value: string): void {
  target.value = value
  const chosen = projects.byId(Number(value.slice(value.indexOf(':') + 1)))
  if (value.startsWith('project:') && chosen) workspace.value = chosen.path
}

// --- what the sections offer ---

const hasEvents = computed(() => !!editing.value?.on?.length)
const eventLabels = computed(() => (editing.value?.on ?? []).map((rule) => {
  const found = rule as { source?: unknown; event?: unknown; id?: unknown }
  if (typeof found.source === 'string' && typeof found.event === 'string') return `${found.source}.${found.event}`
  return typeof found.id === 'string' ? found.id : JSON.stringify(rule)
}))

const savedChat = computed(() => editing.value?.bot?.chat)
const runsInOptions = computed<MenuOption[]>(() => [
  { value: 'new', label: RUNS_IN_NEW },
  { value: 'home', label: fill(RUNS_IN_HOME, { name: botName.value }) },
  ...(savedChat.value ? [{ value: 'chat', label: savedChat.value.title || RUNS_IN_UNTITLED }] : []),
])
const runsInText = computed(() => runsInOptions.value.find((option) => option.value === runsIn.value)?.label ?? RUNS_IN_NEW)

const resultsOptions = computed<MenuOption[]>(() => [
  { value: 'chat', label: fill(RUNS_IN_HOME, { name: botName.value }) },
  { value: 'none', label: RESULTS_NONE },
])
const resultsText = computed(() => resultsOptions.value.find((option) => option.value === resultsTo.value)?.label ?? resultsOptions.value[0]!.label)

const showLetReact = computed(() => isBot.value && resultsTo.value === 'chat' && runsIn.value === 'new')
const ownAgent = computed(() => !isBot.value || runsIn.value === 'new')
const unsetText = computed(() => (isBot.value ? fill(AGENT_SAME, { name: botName.value }) : DETAIL_AGENT_DEFAULT))

const modelOptions = computed<MenuOption[]>(() => {
  const listed = models.modelsFor('claude').filter((entry) => entry.value !== 'default')
  const known = listed.map((entry) => ({ value: entry.value, label: entry.displayName, description: entry.description }))
  const extra = model.value && !listed.some((entry) => entry.value === model.value) ? [{ value: model.value, label: model.value }] : []
  return [{ value: INHERIT, label: unsetText.value }, ...known, ...extra]
})
const modelText = computed(() => modelOptions.value.find((option) => option.value === (model.value ?? INHERIT))?.label ?? unsetText.value)
const effortOptions = computed<MenuOption[]>(() => [
  { value: INHERIT, label: unsetText.value },
  ...ALL_EFFORTS.map((value) => ({ value, label: EFFORT_LABELS[value] })),
  ...(effort.value && !ALL_EFFORTS.includes(effort.value as Effort) ? [{ value: effort.value, label: effort.value }] : []),
])
const effortText = computed(() => effortOptions.value.find((option) => option.value === (effort.value ?? INHERIT))?.label ?? unsetText.value)

const workspaceOptions = computed<MenuOption[]>(() => {
  const found = project.value
  if (!found) return []
  const options: MenuOption[] = [{ value: found.path, label: found.name }]
  for (const session of sessions.forProject(found.id)) {
    const path = session.worktree_path
    if (path && !options.some((option) => option.value === path)) options.push({ value: path, label: worktreeLabel(session) ?? path })
  }
  if (workspace.value && !options.some((option) => option.value === workspace.value)) {
    options.push({ value: workspace.value, label: workspace.value.split('/').filter(Boolean).pop() ?? workspace.value })
  }
  return options
})
const workspaceText = computed(() => workspaceOptions.value.find((option) => option.value === workspace.value)?.label ?? project.value?.name ?? '')

const sessionOptions: MenuOption[] = [
  { value: 'reuse', label: EDITOR_SESSION_REUSE },
  { value: 'fresh', label: EDITOR_SESSION_FRESH },
]

const graceOptions = computed<MenuOption[]>(() => {
  const known = GRACE_MINUTES.map((minutes, index) => ({ value: String(minutes), label: GRACE_OPTIONS[index]! }))
  return GRACE_MINUTES.includes(grace.value) ? known : [...known, { value: String(grace.value), label: graceText(grace.value) }]
})
const graceLabel = computed(() => graceOptions.value.find((option) => option.value === String(grace.value))?.label ?? '')
const timeoutOptions = computed<MenuOption[]>(() => {
  const known = TIMEOUT_SECONDS.map((seconds, index) => ({ value: String(seconds), label: PRECHECK_TIMEOUTS[index]! }))
  return TIMEOUT_SECONDS.includes(timeout.value) ? known : [...known, { value: String(timeout.value), label: `${timeout.value} s` }]
})
const timeoutLabel = computed(() => timeoutOptions.value.find((option) => option.value === String(timeout.value))?.label ?? '')

// --- the body of a save ---

const effectiveLetReact = computed(() => showLetReact.value && letReact.value)
const effectiveSetup = computed(() => {
  if (!isBot.value || runsIn.value !== 'new' || (!model.value && !effort.value)) return null
  return { ...(model.value ? { model: model.value } : {}), ...(effort.value ? { effort: effort.value } : {}) }
})
const precheckValue = computed(() => (command.value.trim() ? { command: command.value.trim(), timeoutSeconds: timeout.value } : null))

function sameSetup(a: { model?: string; effort?: string } | null, b: { model?: string; effort?: string } | null): boolean {
  return (a?.model ?? null) === (b?.model ?? null) && (a?.effort ?? null) === (b?.effort ?? null)
}

function createBody(): AutomationInput {
  const body: AutomationInput = {
    name: name.value.trim(),
    prompt: prompt.value,
    rrule: scheduleToRule(schedule.value),
    dtstart: Date.now(),
    timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    enabled: true,
  }
  if (isBot.value) {
    body.bot = {
      botId: targetId.value,
      runsIn: runsIn.value === 'new' ? 'new' : 'chat',
      resultsTo: resultsTo.value === 'none' ? 'none' : 'chat',
      ...(effectiveLetReact.value ? { letBotReact: true } : {}),
      ...(effectiveSetup.value ? { agentSetup: effectiveSetup.value } : {}),
    }
    return body
  }
  body.workspace = workspace.value
  body.reuseSession = reuse.value
  if (model.value) body.model = model.value
  if (effort.value) body.effort = effort.value
  body.missedRunGraceMinutes = grace.value
  if (precheckValue.value) body.precheck = precheckValue.value
  return body
}

/** Only what changed. The start (`dtstart`) moves together with the schedule, and the time zone stays the one saved. */
function editBody(saved: Automation): AutomationInput {
  const body: AutomationInput = {}
  if (name.value.trim() !== saved.name) body.name = name.value.trim()
  if (prompt.value !== saved.prompt) body.prompt = prompt.value
  if (!sameSchedule(schedule.value, firstSchedule)) {
    body.rrule = scheduleToRule(schedule.value)
    body.dtstart = Date.now()
  }
  if (saved.bot) {
    const was = saved.bot
    const changes: BotInput = {}
    if (runsIn.value !== initial.runsIn) {
      changes.runsIn = runsIn.value === 'new' ? 'new' : 'chat'
      if (runsIn.value === 'chat' && was.chat) changes.chat = { sessionId: was.chat.sessionId }
    }
    if (resultsTo.value !== initial.resultsTo) changes.resultsTo = resultsTo.value === 'none' ? 'none' : 'chat'
    if (effectiveLetReact.value !== !!was.letBotReact) changes.letBotReact = effectiveLetReact.value
    if (!sameSetup(effectiveSetup.value, was.agentSetup ?? null)) changes.agentSetup = effectiveSetup.value
    if (Object.keys(changes).length > 0) body.bot = changes
    return body
  }
  if (workspace.value !== initial.workspace) body.workspace = workspace.value
  if (reuse.value !== initial.reuse) body.reuseSession = reuse.value
  if (model.value !== initial.model) body.model = model.value
  if (effort.value !== initial.effort) body.effort = effort.value
  if (grace.value !== initial.grace) body.missedRunGraceMinutes = grace.value
  if (command.value.trim() !== initial.command.trim() || (command.value.trim() && timeout.value !== initial.timeout)) body.precheck = precheckValue.value
  return body
}

async function submit(): Promise<void> {
  if (saving.value) return
  error.value = null
  nameError.value = name.value.trim() === '' ? EDITOR_NAME_MISSING : null
  promptError.value = prompt.value.trim() === '' ? EDITOR_PROMPT_MISSING : null
  if (nameError.value || promptError.value) return
  // A rule saved and left alone is the backend's to judge: only a cron the person changed is checked here.
  if (schedule.value.cadence === 'cron' && !sameSchedule(schedule.value, firstSchedule)) {
    const state = cronState(schedule.value.cron)
    if (state !== 'ok') {
      error.value = state === 'empty' ? CRON_ENTER : CRON_INVALID
      return
    }
  }
  const saved = editing.value
  const body = saved ? editBody(saved) : createBody()
  if (saved && Object.keys(body).length === 0) {
    emit('close')
    return
  }
  saving.value = true
  try {
    const result = saved ? await updateAutomation(saved.id, body) : await createAutomation(body)
    emit('saved', result, !saved)
  } catch (failure) {
    error.value = failure instanceof ApiError && failure.detail ? failure.detail : EDITOR_SAVE_FAILED
  } finally {
    saving.value = false
  }
}

// --- the events live in the chat of the bot ---

function leaveForChat(text: string): void {
  const found = bot.value
  emit('close')
  if (found) void openBotChatWithDraft(router, found, text)
}

function onEvents(): void {
  const saved = editing.value
  leaveForChat(saved ? fill(EDITOR_ADD_EVENTS_DRAFT, { name: saved.name }) : EDITOR_ON_EVENTS_DRAFT)
}

function editEventsInChat(): void {
  const saved = editing.value
  if (saved) leaveForChat(fill(EDITOR_EVENTS_EDIT_DRAFT, { name: saved.name }))
}

// --- the dialog ---

function close(): void {
  if (!saving.value) emit('close')
}

let downOnBackdrop = false
function onBackdropDown(event: MouseEvent): void {
  downOnBackdrop = event.target === event.currentTarget
}
function onBackdropClick(event: MouseEvent): void {
  if (event.target === event.currentTarget && downOnBackdrop) close()
  downOnBackdrop = false
}

const TABBABLE = 'button:not([disabled]):not([tabindex="-1"]), input:not([disabled]):not([tabindex="-1"]), textarea:not([disabled]):not([tabindex="-1"]), [tabindex]:not([tabindex="-1"]):not(button):not(input):not(textarea)'

// On the document, not on the panel: a click on the text sends the focus to the body, and Esc and Tab must still work.
// A menu of an option field lives in <body> and handles its own Esc and Tab.
function onDocumentKey(event: KeyboardEvent): void {
  if ((event.target as Element | null)?.closest?.('[role="menu"]')) return
  if (event.key === 'Escape') {
    event.preventDefault()
    close()
    return
  }
  if (event.key !== 'Tab' || !panel.value) return
  const items = [...panel.value.querySelectorAll<HTMLElement>(TABBABLE)]
  const firstItem = items[0]
  const last = items[items.length - 1]
  if (!firstItem || !last) return
  const active = document.activeElement
  if (!panel.value.contains(active)) {
    event.preventDefault()
    ;(event.shiftKey ? last : firstItem).focus()
  } else if (event.shiftKey && active === firstItem) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && active === last) {
    event.preventDefault()
    firstItem.focus()
  }
}

// Ctrl+Enter (or Cmd+Enter) saves from anywhere; Enter alone saves from the name and breaks the line in the prompt.
function onPanelKey(event: KeyboardEvent): void {
  if (event.key !== 'Enter' || event.isComposing || event.keyCode === 229) return
  if (event.ctrlKey || event.metaKey || event.target === nameInput.value) {
    event.preventDefault()
    void submit()
  }
}

onMounted(async () => {
  document.addEventListener('keydown', onDocumentKey)
  await nextTick()
  nameInput.value?.focus()
})
onBeforeUnmount(() => {
  document.removeEventListener('keydown', onDocumentKey)
  if (requestedOpener?.isConnected) requestedOpener.focus()
})

const LABEL = 'text-xs text-fg-subtle'
const FIELD = 'w-full rounded-md border border-line-strong bg-elevated px-2.5 text-sm text-fg placeholder:text-fg-subtle focus-visible:outline-2 focus-visible:outline-primary'
const MENU = '[&_button[aria-haspopup]]:w-full [&_button[aria-haspopup]]:justify-between'
const HELP = 'm-0 text-xs text-fg-subtle'
const GROUP = 'flex flex-col gap-1'
</script>

<template>
  <div data-test="automation-editor-backdrop" class="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4" @mousedown="onBackdropDown" @click="onBackdropClick">
    <section
      ref="panel"
      role="dialog"
      aria-modal="true"
      :aria-labelledby="titleId"
      data-test="automation-editor"
      class="flex max-h-full w-full max-w-[52rem] flex-col rounded-2xl border border-line-strong bg-panel shadow-2xl"
      @keydown="onPanelKey"
    >
      <h2 :id="titleId" data-test="editor-title" class="m-0 px-5 pt-4 pb-2 text-lg font-semibold tracking-[-0.015em]">{{ editing ? EDITOR_EDIT : EDITOR_CREATE }}</h2>
      <div class="@container min-h-0 grow overflow-y-auto px-5 py-3">
        <div class="flex flex-col gap-5 @[35rem]:flex-row">
          <div class="flex min-w-0 grow flex-col gap-3">
            <div :class="GROUP">
              <input
                :id="nameId"
                ref="nameInput"
                v-model="name"
                type="text"
                data-test="editor-name"
                :aria-label="EDITOR_NAME"
                :aria-invalid="nameError !== null"
                :placeholder="EDITOR_NAME_PLACEHOLDER"
                autocomplete="off"
                class="h-9"
                :class="FIELD"
                @input="nameError = null"
              />
              <p v-if="nameError" data-test="editor-name-error" role="alert" class="m-0 text-xs text-diff-del-fg">{{ nameError }}</p>
            </div>
            <div class="flex grow flex-col gap-1">
              <label :for="promptId" :class="LABEL">{{ isBot ? EDITOR_PROMPT_BOT : EDITOR_PROMPT_PROJECT }}</label>
              <textarea
                :id="promptId"
                v-model="prompt"
                data-test="editor-prompt"
                rows="9"
                :aria-invalid="promptError !== null"
                :placeholder="EDITOR_PROMPT_PLACEHOLDER"
                class="min-h-40 grow resize-y py-2"
                :class="FIELD"
                @input="promptError = null"
              />
              <p v-if="promptError" data-test="editor-prompt-error" role="alert" class="m-0 text-xs text-diff-del-fg">{{ promptError }}</p>
            </div>
          </div>

          <div class="flex w-full shrink-0 flex-col gap-4 @[35rem]:w-64" data-test="editor-settings">
            <AutomationTargetField :model-value="target" :options="targetOptions" :disabled="editing !== null && editing.bot !== null" @update:model-value="chooseTarget" />

            <div :class="GROUP">
              <span :class="LABEL">{{ EDITOR_WHEN }}</span>
              <AutomationSchedulePicker v-model="schedule" :is-bot="isBot" :has-events="hasEvents" @events="onEvents" />
            </div>

            <div v-if="editing && hasEvents && isBot" data-test="editor-events" :class="GROUP">
              <span :class="LABEL">{{ EDITOR_EVENTS }}</span>
              <ul class="m-0 flex list-none flex-col gap-0.5 p-0 text-sm text-fg">
                <li v-for="label in eventLabels" :key="label" data-test="editor-event" class="[overflow-wrap:anywhere]">{{ label }}</li>
              </ul>
              <button type="button" data-test="editor-events-edit" :class="`${BTN} w-fit`" @click="editEventsInChat">{{ CARD_EDIT_IN_CHAT }}</button>
            </div>

            <div v-if="isBot" data-test="editor-bot-fields" class="flex flex-col gap-4">
              <div :class="GROUP">
                <span :class="LABEL">{{ EDITOR_RUNS_IN }}</span>
                <OptionMenu data-test="editor-runs-in" :class="MENU" :name="EDITOR_RUNS_IN" :text="runsInText" :options="runsInOptions" :selected="runsIn" @select="(value) => (runsIn = value as RunsIn)" />
              </div>
              <div :class="GROUP">
                <span :class="LABEL">{{ EDITOR_RESULTS_TO }}</span>
                <OptionMenu data-test="editor-results-to" :class="MENU" :name="EDITOR_RESULTS_TO" :text="resultsText" :options="resultsOptions" :selected="resultsTo" @select="(value) => (resultsTo = value)" />
              </div>
              <div v-if="showLetReact" :class="GROUP">
                <div class="flex items-center justify-between gap-3">
                  <span class="text-sm text-fg">{{ fill(EDITOR_LET_REACT, { name: botName }) }}</span>
                  <ToggleSwitch v-model="letReact" data-test="editor-let-react" :label="fill(EDITOR_LET_REACT, { name: botName })" />
                </div>
                <p data-test="editor-let-react-help" :class="HELP">{{ fill(EDITOR_LET_REACT_HELP, { name: botName }) }}</p>
              </div>
              <div :class="GROUP">
                <span :class="LABEL">{{ EDITOR_AGENT }}</span>
                <template v-if="ownAgent">
                  <OptionMenu data-test="editor-model" :class="MENU" :name="EDITOR_MODEL" :prefix="`${EDITOR_MODEL}:`" :text="modelText" :options="modelOptions" :selected="model ?? INHERIT" @select="(value) => (model = value === INHERIT ? null : value)" />
                  <OptionMenu data-test="editor-effort" :class="MENU" :name="EDITOR_EFFORT" :prefix="`${EDITOR_EFFORT}:`" :text="effortText" :options="effortOptions" :selected="effort ?? INHERIT" @select="(value) => (effort = value === INHERIT ? null : value)" />
                </template>
                <template v-else>
                  <span data-test="editor-agent-in-chat" class="inline-flex h-9 items-center rounded-md border border-line-strong px-2.5 text-sm text-fg-muted opacity-60">{{ EDITOR_AGENT_IN_CHAT }}</span>
                  <p data-test="editor-agent-in-chat-help" :class="HELP">{{ EDITOR_AGENT_IN_CHAT_HELP }}</p>
                </template>
              </div>
            </div>

            <div v-else data-test="editor-project-fields" class="flex flex-col gap-4">
              <div :class="GROUP">
                <span :class="LABEL">{{ EDITOR_WORKSPACE }}</span>
                <OptionMenu data-test="editor-workspace" :class="MENU" :name="EDITOR_WORKSPACE" :text="workspaceText" :options="workspaceOptions" :selected="workspace" @select="(value) => (workspace = value)" />
              </div>
              <div :class="GROUP">
                <span :class="LABEL">{{ EDITOR_SESSION }}</span>
                <OptionMenu data-test="editor-session" :class="MENU" :name="EDITOR_SESSION" :text="reuse ? EDITOR_SESSION_REUSE : EDITOR_SESSION_FRESH" :options="sessionOptions" :selected="reuse ? 'reuse' : 'fresh'" @select="(value) => (reuse = value === 'reuse')" />
                <p data-test="editor-session-help" :class="HELP">{{ EDITOR_SESSION_HELP }}</p>
              </div>
              <div :class="GROUP">
                <OptionMenu data-test="editor-model" :class="MENU" :name="EDITOR_MODEL" :prefix="`${EDITOR_MODEL}:`" :text="modelText" :options="modelOptions" :selected="model ?? INHERIT" @select="(value) => (model = value === INHERIT ? null : value)" />
                <OptionMenu data-test="editor-effort" :class="MENU" :name="EDITOR_EFFORT" :prefix="`${EDITOR_EFFORT}:`" :text="effortText" :options="effortOptions" :selected="effort ?? INHERIT" @select="(value) => (effort = value === INHERIT ? null : value)" />
              </div>
              <div :class="GROUP">
                <span :class="LABEL">{{ EDITOR_GRACE }}</span>
                <OptionMenu data-test="editor-grace" :class="MENU" :name="EDITOR_GRACE" :text="graceLabel" :options="graceOptions" :selected="String(grace)" @select="(value) => (grace = Number(value))" />
                <p data-test="editor-grace-help" :class="HELP">{{ EDITOR_GRACE_HELP }}</p>
              </div>
              <div :class="GROUP">
                <label for="automation-precheck" :class="LABEL">{{ EDITOR_PRECHECK }}</label>
                <input id="automation-precheck" v-model="command" type="text" data-test="editor-precheck" :placeholder="EDITOR_PRECHECK_PLACEHOLDER" autocomplete="off" spellcheck="false" class="h-9 font-mono" :class="FIELD" />
                <div v-if="command.trim()" :class="GROUP">
                  <span :class="LABEL">{{ EDITOR_PRECHECK_TIMEOUT }}</span>
                  <OptionMenu data-test="editor-precheck-timeout" :class="MENU" :name="EDITOR_PRECHECK_TIMEOUT" :text="timeoutLabel" :options="timeoutOptions" :selected="String(timeout)" @select="(value) => (timeout = Number(value))" />
                </div>
              </div>
            </div>
          </div>
        </div>
        <p v-if="error" data-test="editor-error" role="alert" class="m-0 mt-3 text-sm text-diff-del-fg">{{ error }}</p>
      </div>
      <div class="flex flex-wrap items-center gap-2 px-5 pt-2 pb-4">
        <span data-test="editor-footer" class="grow text-xs text-fg-subtle">{{ EDITOR_FOOTER }}</span>
        <button type="button" data-test="editor-cancel" :disabled="saving" :class="BTN" @click="close">{{ CANCEL }}</button>
        <button
          type="button"
          data-test="editor-save"
          :disabled="saving || target === ''"
          class="h-9 cursor-pointer rounded-lg border-0 bg-primary px-3.5 text-sm font-semibold text-primary-fg hover:bg-primary-soft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-50"
          @click="submit"
        >{{ saving ? EDITOR_SAVING : editing ? EDITOR_SAVE_EDIT : EDITOR_SAVE_CREATE }}</button>
      </div>
    </section>
  </div>
</template>
