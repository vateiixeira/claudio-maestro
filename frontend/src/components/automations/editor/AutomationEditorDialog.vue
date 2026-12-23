<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'
import { useRouter } from 'vue-router'
import { createAutomation, updateAutomation } from '../../../api/automations'
import { ApiError } from '../../../api/http'
import { openBotChatWithDraft } from '../../../automations/drafts'
import {
  cronState, defaultSchedule, nextOccurrence, ruleToSchedule, sameSchedule, scheduleText, scheduleToRule, type EditorSchedule,
} from '../../../automations/schedule'
import { AGENT_SAME, BOT_TARGET, CANCEL, RESULTS_NONE, RUNS_IN_HOME, RUNS_IN_NEW, RUNS_IN_UNTITLED } from '../../../automations/texts'
import { CARD_EDIT_IN_CHAT } from '../../../automations/textsChat'
import {
  CRON_ENTER, CRON_INVALID, EDITOR_ADD_EVENTS_DRAFT, EDITOR_AGENT, EDITOR_AGENT_IN_CHAT, EDITOR_AGENT_IN_CHAT_HELP, EDITOR_CREATE,
  EDITOR_EDIT, EDITOR_EFFORT, EDITOR_EVENTS, EDITOR_EVENTS_EDIT_DRAFT, EDITOR_FOOTER, EDITOR_GRACE, EDITOR_GRACE_HELP, EDITOR_LET_REACT,
  EDITOR_LET_REACT_HELP, EDITOR_MODEL, EDITOR_NAME, EDITOR_NAME_MISSING, EDITOR_NAME_PLACEHOLDER, EDITOR_NEXT, EDITOR_NEXT_CRON,
  EDITOR_NEXT_PAUSED, EDITOR_ON_EVENTS_DRAFT, EDITOR_PRECHECK, EDITOR_PRECHECK_HELP, EDITOR_PRECHECK_PLACEHOLDER, EDITOR_PRECHECK_TIMEOUT, EDITOR_PROMPT_BOT, EDITOR_PROMPT_MISSING, EDITOR_PROMPT_PLACEHOLDER,
  EDITOR_PROMPT_PROJECT, EDITOR_RESULTS_TO, EDITOR_RUNS_IN, EDITOR_SAVE_CREATE, EDITOR_SAVE_EDIT, EDITOR_SAVE_FAILED, EDITOR_SAVING,
  EDITOR_SESSION, EDITOR_SESSION_FRESH, EDITOR_SESSION_HELP, EDITOR_SESSION_REUSE, EDITOR_WHEN, EDITOR_WHERE, EDITOR_WORKSPACE, GRACE_OPTIONS,
  PRECHECK_TIMEOUTS,
} from '../../../automations/textsEditor'
import { DETAIL_AGENT_DEFAULT } from '../../../automations/textsPage'
import { upcomingInline } from '../../../automations/when'
import { fill } from '../../../bots/texts'
import { useMinuteClock } from '../../../minuteClock'
import { ALL_EFFORTS, EFFORT_LABELS } from '../../../sessionOptions'
import { useBotsStore } from '../../../stores/bots'
import { useModelsStore } from '../../../stores/models'
import { useProjectsStore } from '../../../stores/projects'
import { useSessionsStore } from '../../../stores/sessions'
import type { Effort } from '../../../types/api'
import type { Automation, AutomationInput, BotInput } from '../../../types/automations'
import { worktreeLabel } from '../../../worktree'
import { BTN, BTN_PRIMARY, ERROR } from '../../ui/buttonStyles'
import ChoiceList, { type Choice } from '../../ui/ChoiceList.vue'
import GroupHeader from '../../ui/GroupHeader.vue'
import TextField from '../../ui/TextField.vue'
import ToggleSwitch from '../../ui/ToggleSwitch.vue'
import OptionMenu, { type MenuOption } from '../../session/OptionMenu.vue'
import { graceText } from '../page/display'
import AutomationSchedulePicker from './AutomationSchedulePicker.vue'
import AutomationTargetField, { type TargetOption } from './AutomationTargetField.vue'

// Create or edit an automation (RA U 5, SPEC 4.12), in one step: what it does, for whom, when, and how it runs. `automation` null creates; an automation edits it and sends only what changed.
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
const panel = ref<HTMLElement | null>(null)
const nameField = ref<InstanceType<typeof TextField> | null>(null)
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
  // Born on: what is saved counts only for one the switch already applied to.
  letReact: first?.bot && savedRunsIn(first) === 'new' && first.bot.resultsTo !== 'none' ? !!first.bot.letBotReact : true,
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
watch(name, () => { nameError.value = null })
watch(prompt, () => { promptError.value = null })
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
    ? bots.bots.map((entry) => ({ value: `bot:${entry.id}`, label: fill(BOT_TARGET, { name: entry.name }), kind: 'bot' as const, bot: entry }))
    : []
  const projectOptions: TargetOption[] = projects.regular.map((entry) => ({ value: `project:${entry.id}`, label: entry.name, kind: 'project' as const, projectId: entry.id }))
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
const runsInOptions = computed<Choice<RunsIn>[]>(() => [
  { value: 'new', label: RUNS_IN_NEW },
  { value: 'home', label: fill(RUNS_IN_HOME, { name: botName.value }) },
  ...(savedChat.value ? [{ value: 'chat' as const, label: savedChat.value.title || RUNS_IN_UNTITLED }] : []),
])

const resultsOptions = computed<Choice<string>[]>(() => [
  { value: 'chat', label: fill(RUNS_IN_HOME, { name: botName.value }) },
  { value: 'none', label: RESULTS_NONE },
])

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

const sessionOptions: Choice<boolean>[] = [
  { value: false, label: EDITOR_SESSION_FRESH },
  { value: true, label: EDITOR_SESSION_REUSE },
]

const graceOptions = computed<MenuOption[]>(() => {
  const known = GRACE_MINUTES.map((minutes, index) => ({ value: String(minutes), label: GRACE_OPTIONS[index]! }))
  return GRACE_MINUTES.includes(grace.value) ? known : [...known, { value: String(grace.value), label: graceText(grace.value) }]
})
const graceLabel = computed(() => graceOptions.value.find((option) => option.value === String(grace.value))?.label ?? '')
const timeoutOptions = computed<Choice<number>[]>(() => {
  const known = TIMEOUT_SECONDS.map((seconds, index) => ({ value: seconds, label: PRECHECK_TIMEOUTS[index]! }))
  return TIMEOUT_SECONDS.includes(timeout.value) ? known : [...known, { value: timeout.value, label: `${timeout.value} s` }]
})

// --- when it runs next ---

const now = useMinuteClock()
/** The schedule in words and its next run, before saving. A cron is only read by the backend, and a paused one does not run. */
const nextText = computed(() => {
  const sentence = scheduleText(schedule.value)
  if (editing.value && !editing.value.enabled) return [sentence ? `${sentence}.` : '', EDITOR_NEXT_PAUSED].filter(Boolean).join(' ')
  const next = nextOccurrence(schedule.value, now.value)
  if (sentence && next !== null) return `${sentence}. ${fill(EDITOR_NEXT, { time: upcomingInline(next, now.value) })}`
  return schedule.value.cadence === 'cron' && cronState(schedule.value.cron) === 'ok' ? EDITOR_NEXT_CRON : ''
})

// --- the body of a save ---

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
      ...(showLetReact.value ? { letBotReact: letReact.value } : {}),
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
    if (!sameSetup(effectiveSetup.value, was.agentSetup ?? null)) changes.agentSetup = effectiveSetup.value
    // Absent means "on" to the server when the destination changes, so what the switch shows goes with any
    // change of the bot's part; alone, it goes when it was flipped.
    if (showLetReact.value && (letReact.value !== !!was.letBotReact || Object.keys(changes).length > 0)) changes.letBotReact = letReact.value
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
  if (event.ctrlKey || event.metaKey || nameField.value?.$el.contains(event.target as Node)) {
    event.preventDefault()
    void submit()
  }
}

onMounted(async () => {
  document.addEventListener('keydown', onDocumentKey)
  await nextTick()
  nameField.value?.focus()
})
onBeforeUnmount(() => {
  document.removeEventListener('keydown', onDocumentKey)
  if (requestedOpener?.isConnected) requestedOpener.focus()
})

const LABEL = 'text-sm font-medium text-fg'
const MENU = '[&_button[aria-haspopup]]:h-10 [&_button[aria-haspopup]]:w-full [&_button[aria-haspopup]]:justify-between [&_button[aria-haspopup]]:border-line-strong pointer-coarse:[&_button[aria-haspopup]]:h-11'
const HELP = 'm-0 text-[0.8125rem] text-fg-muted'
const GROUP = 'flex min-w-0 flex-col gap-1.5'
const PAIR = 'grid gap-4 @lg:grid-cols-2'
</script>

<template>
  <div data-test="automation-editor-backdrop" class="dialog-overlay" @mousedown="onBackdropDown" @click="onBackdropClick">
    <section
      ref="panel"
      role="dialog"
      aria-modal="true"
      :aria-labelledby="titleId"
      data-test="automation-editor"
      class="dialog-panel flex max-h-full w-full max-w-[44rem] flex-col"
      @keydown="onPanelKey"
    >
      <h2 :id="titleId" data-test="editor-title" class="m-0 px-5 pt-5 pb-3 text-xl font-semibold tracking-[-0.015em]">{{ editing ? EDITOR_EDIT : EDITOR_CREATE }}</h2>
      <div class="scroll-thin @container flex min-h-0 grow flex-col gap-7 overflow-y-auto px-5 pt-1 pb-6">
        <div class="flex flex-col gap-5">
          <TextField ref="nameField" v-model="name" data-test="editor-name-field" test="editor-name" :label="EDITOR_NAME" :placeholder="EDITOR_NAME_PLACEHOLDER" :error="nameError" />
          <TextField v-model="prompt" data-test="editor-prompt-field" test="editor-prompt" multiline :rows="5" :max-rows="14" :label="isBot ? EDITOR_PROMPT_BOT : EDITOR_PROMPT_PROJECT" :placeholder="EDITOR_PROMPT_PLACEHOLDER" :error="promptError" />
          <AutomationTargetField :model-value="target" :options="targetOptions" :disabled="editing !== null && editing.bot !== null" @update:model-value="chooseTarget" />
        </div>

        <section class="flex flex-col gap-4">
          <GroupHeader :title="EDITOR_WHEN" />
          <AutomationSchedulePicker v-model="schedule" :is-bot="isBot" :has-events="hasEvents" @events="onEvents" />
          <p v-if="nextText" data-test="editor-next" role="status" class="m-0 text-[0.9375rem] text-fg">{{ nextText }}</p>
          <div v-if="editing && hasEvents && isBot" data-test="editor-events" :class="GROUP">
            <span :class="LABEL">{{ EDITOR_EVENTS }}</span>
            <ul class="m-0 flex list-none flex-col gap-0.5 p-0 text-sm text-fg">
              <li v-for="label in eventLabels" :key="label" data-test="editor-event" class="[overflow-wrap:anywhere]">{{ label }}</li>
            </ul>
            <button type="button" data-test="editor-events-edit" :class="`${BTN} w-fit`" @click="editEventsInChat">{{ CARD_EDIT_IN_CHAT }}</button>
          </div>
        </section>

        <section class="flex flex-col gap-5" data-test="editor-settings">
          <GroupHeader :title="EDITOR_WHERE" />
          <div v-if="isBot" data-test="editor-bot-fields" class="flex flex-col gap-5">
            <ChoiceList v-model="runsIn" data-test="editor-runs-in" test="editor-runs-in-option" :label="EDITOR_RUNS_IN" :options="runsInOptions" />
            <ChoiceList v-model="resultsTo" data-test="editor-results-to" test="editor-results-to-option" :label="EDITOR_RESULTS_TO" :options="resultsOptions" />
            <div v-if="showLetReact" class="flex items-center justify-between gap-4 border-y border-line py-3">
              <div class="flex min-w-0 flex-col gap-0.5">
                <span :class="LABEL">{{ fill(EDITOR_LET_REACT, { name: botName }) }}</span>
                <p data-test="editor-let-react-help" :class="HELP">{{ fill(EDITOR_LET_REACT_HELP, { name: botName }) }}</p>
              </div>
              <ToggleSwitch v-model="letReact" data-test="editor-let-react" :label="fill(EDITOR_LET_REACT, { name: botName })" />
            </div>
            <div :class="GROUP">
              <span :class="LABEL">{{ EDITOR_AGENT }}</span>
              <div v-if="ownAgent" :class="PAIR">
                <OptionMenu data-test="editor-model" :class="MENU" :name="EDITOR_MODEL" :prefix="`${EDITOR_MODEL}:`" :text="modelText" :options="modelOptions" :selected="model ?? INHERIT" @select="(value) => (model = value === INHERIT ? null : value)" />
                <OptionMenu data-test="editor-effort" :class="MENU" :name="EDITOR_EFFORT" :prefix="`${EDITOR_EFFORT}:`" :text="effortText" :options="effortOptions" :selected="effort ?? INHERIT" @select="(value) => (effort = value === INHERIT ? null : value)" />
              </div>
              <template v-else>
                <span data-test="editor-agent-in-chat" class="text-sm text-fg">{{ EDITOR_AGENT_IN_CHAT }}</span>
                <p data-test="editor-agent-in-chat-help" :class="HELP">{{ EDITOR_AGENT_IN_CHAT_HELP }}</p>
              </template>
            </div>
          </div>

          <div v-else data-test="editor-project-fields" class="flex flex-col gap-5">
            <!-- The folders belong to the project: before one is chosen there is nothing to pick. -->
            <div v-if="project" :class="GROUP">
              <span :class="LABEL">{{ EDITOR_WORKSPACE }}</span>
              <OptionMenu data-test="editor-workspace" :class="MENU" :name="EDITOR_WORKSPACE" :text="workspaceText" :options="workspaceOptions" :selected="workspace" @select="(value) => (workspace = value)" />
            </div>
            <div :class="GROUP">
              <ChoiceList v-model="reuse" data-test="editor-session" test="editor-session-option" :label="EDITOR_SESSION" :options="sessionOptions" />
              <p data-test="editor-session-help" :class="HELP">{{ EDITOR_SESSION_HELP }}</p>
            </div>
            <div :class="GROUP">
              <span :class="LABEL">{{ EDITOR_AGENT }}</span>
              <div :class="PAIR">
                <OptionMenu data-test="editor-model" :class="MENU" :name="EDITOR_MODEL" :prefix="`${EDITOR_MODEL}:`" :text="modelText" :options="modelOptions" :selected="model ?? INHERIT" @select="(value) => (model = value === INHERIT ? null : value)" />
                <OptionMenu data-test="editor-effort" :class="MENU" :name="EDITOR_EFFORT" :prefix="`${EDITOR_EFFORT}:`" :text="effortText" :options="effortOptions" :selected="effort ?? INHERIT" @select="(value) => (effort = value === INHERIT ? null : value)" />
              </div>
            </div>
            <div :class="GROUP">
              <span :class="LABEL">{{ EDITOR_GRACE }}</span>
              <OptionMenu data-test="editor-grace" class="max-w-xs" :class="MENU" :name="EDITOR_GRACE" :text="graceLabel" :options="graceOptions" :selected="String(grace)" @select="(value) => (grace = Number(value))" />
              <p data-test="editor-grace-help" :class="HELP">{{ EDITOR_GRACE_HELP }}</p>
            </div>
            <TextField v-model="command" mono test="editor-precheck" :label="EDITOR_PRECHECK" :hint="EDITOR_PRECHECK_HELP" :placeholder="EDITOR_PRECHECK_PLACEHOLDER" />
            <ChoiceList v-if="command.trim()" v-model="timeout" data-test="editor-precheck-timeout" test="editor-precheck-timeout-option" :label="EDITOR_PRECHECK_TIMEOUT" :options="timeoutOptions" />
          </div>
        </section>
      </div>
      <!-- Always in sight: the fields scroll above it. -->
      <div class="flex flex-col gap-3 border-t border-line px-5 pt-3 pb-4">
        <p v-if="error" data-test="editor-error" role="alert" :class="ERROR">{{ error }}</p>
        <div class="flex flex-wrap items-center gap-3">
          <p v-if="!editing" data-test="editor-footer" class="m-0 min-w-0 grow text-[0.8125rem] text-fg-muted">{{ EDITOR_FOOTER }}</p>
          <div class="dialog-actions ml-auto flex justify-end gap-2 max-sm:w-full">
            <button type="button" data-test="editor-cancel" :disabled="saving" :class="BTN" @click="close">{{ CANCEL }}</button>
            <button type="button" data-test="editor-save" :disabled="saving || target === ''" :class="BTN_PRIMARY" @click="submit">{{ saving ? EDITOR_SAVING : editing ? EDITOR_SAVE_EDIT : EDITOR_SAVE_CREATE }}</button>
          </div>
        </div>
      </div>
    </section>
  </div>
</template>
