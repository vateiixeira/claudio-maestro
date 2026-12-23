<script setup lang="ts">
import GitHubWontFire from '../GitHubWontFire.vue'
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import { updateAutomation } from '../../../api/automations'
import { AUTOMATIONS_ROUTE, automationsRoute, withAutomation } from '../../../automations/routes'
import { isWait } from '../../../automations/rows'
import { ACTIVE, AGENT_SAME, PAUSE, PAUSED, RESUME, RUN_NOW } from '../../../automations/texts'
import {
  DETAIL_ACTIONS, DETAIL_AGENT, DETAIL_AGENT_DEFAULT, DETAIL_COPIED, DETAIL_COPY_FAILED, DETAIL_COPY_PROMPT, DETAIL_DELETE, DETAIL_EDIT,
  DETAIL_EXECUTION, DETAIL_GO_BACK, DETAIL_GRACE, DETAIL_LAST_RUN, DETAIL_LAST_RUN_FAILED, DETAIL_NEXT_RUN, DETAIL_NOT_FOUND, DETAIL_NOT_RUN_YET,
  DETAIL_PRECHECK, DETAIL_PROMPT, DETAIL_REPEATS, DETAIL_SCHEDULE, DETAIL_SESSION, DETAIL_SESSION_FRESH, DETAIL_SESSION_REUSE, DETAIL_SHOW_LESS,
  DETAIL_SHOW_MORE, DETAIL_STARTING, DETAIL_TARGET_BOT, DETAIL_TARGET_PROJECT, PAGE_TITLE,
} from '../../../automations/textsPage'
import { useAutomationDelete } from '../../../automations/useAutomationDelete'
import { useAutomationToggle } from '../../../automations/useAutomationToggle'
import { fill } from '../../../bots/texts'
import { useAutomationsStore } from '../../../stores/automations'
import { EFFORT_LABELS } from '../../../sessionOptions'
import { useBotsStore } from '../../../stores/bots'
import { useModelsStore } from '../../../stores/models'
import { splitParts } from '../../../textParts'
import type { Automation } from '../../../types/automations'
import IconBack from '../../icons/IconBack.vue'
import IconPlay from '../../icons/IconPlay.vue'
import { BTN, BTN_PRIMARY, LINK } from '../../ui/buttonStyles'
import GroupHeader from '../../ui/GroupHeader.vue'
import MoreMenu from '../../ui/MoreMenu.vue'
import TextParts from '../../ui/TextParts.vue'
import AutomationDeleteDialog from '../AutomationDeleteDialog.vue'
import AutomationOwner from '../AutomationOwner.vue'
import RunResultIcon from '../RunResultIcon.vue'
import { graceText, lastRunText, nextRunText, precheckCommand, precheckText, scheduleLine } from './display'
import AutomationRecentRuns from './AutomationRecentRuns.vue'

// The detail of an automation on the global page (RA U 6.2 and 6.3). `automation` is null when it is gone: the screen says so.
// "Editar" is wired by whoever draws the page (`editable` and `edit`); without `editable` it is disabled. A wait (`once`) has none.
const props = defineProps<{ automation: Automation | null; now: number; editable?: boolean }>()
const emit = defineEmits<{ edit: []; deleted: [] }>()

const store = useAutomationsStore()
const bots = useBotsStore()
const models = useModelsStore()
void models.ensureFor('claude')
const { ask, dialog, confirm, cancel } = useAutomationDelete()

const route = useRoute()
/** Back to the list as it was: its search and filters stay in the address. */
const listRoute = computed(() => (route.name === AUTOMATIONS_ROUTE ? withAutomation(route.query, null) : automationsRoute()))

// Deleting takes the automation out of the list before the page leaves: until it does, the last one known stays on screen,
// so "Esta automação não existe mais" never flashes. A refused delete puts the automation back and ends this.
const removing = ref(false)
const lastKnown = ref<Automation | null>(props.automation)
watch(() => props.automation, (found) => { if (found) lastKnown.value = found })
const shown = computed(() => props.automation ?? (removing.value ? lastKnown.value : null))

const failed = computed(() => shown.value?.lastRun?.status === 'dispatch_failed')
const failureText = computed(() => [DETAIL_LAST_RUN_FAILED, shown.value?.lastRun?.error].filter(Boolean).join(' '))

// --- the actions ---
const { busy, toggle } = useAutomationToggle()
const starting = ref(false)

async function runNow(automation: Automation): Promise<void> {
  if (starting.value) return
  starting.value = true
  try {
    await store.runNow(automation.id)
  } finally {
    starting.value = false
  }
}

async function remove(automation: Automation): Promise<void> {
  if (!(await ask(automation))) return
  removing.value = true
  if (await store.remove(automation.id)) emit('deleted')
  else removing.value = false
}

// --- the prompt ---
/** Instructions with no headings to open one by one show their beginning until the person asks for the rest. */
const longText = (prompt: string) => (prompt.length > 900 || prompt.split('\n').length > 14) && splitParts(prompt).length === 1
const expanded = ref(false)
const editingPrompt = ref(false)
// A wait is not edited here, so its instructions are only read.
const savePrompt = computed(() => {
  const automation = shown.value
  if (!automation || !props.editable || isWait(automation)) return undefined
  return async (prompt: string) => { store.upsert(await updateAutomation(automation.id, { prompt })) }
})
const copied = ref<'idle' | 'done' | 'failed'>('idle')
const COPIED_MS = 2000
let copiedTimer: ReturnType<typeof setTimeout> | undefined

async function copyPrompt(prompt: string): Promise<void> {
  clearTimeout(copiedTimer)
  try {
    await navigator.clipboard.writeText(prompt)
    copied.value = 'done'
    copiedTimer = setTimeout(() => { copied.value = 'idle' }, COPIED_MS)
  } catch {
    copied.value = 'failed'
  }
}
onBeforeUnmount(() => clearTimeout(copiedTimer))

// --- what the sections say ---
/** The name the app gives a model (`Sonnet`), or the id as it was saved when the catalog does not know it. */
function modelName(id: string): string {
  const known = models.modelsFor('claude').find((entry) => entry.value === id)
  return known?.displayName ?? id
}

/** `Sonnet · raciocínio alto`: the model and the effort, in the words of the conversation settings. */
function agentLabel(model: string | undefined, effort: string | undefined): string {
  const name = model ? modelName(model) : null
  const level = effort ? `raciocínio ${EFFORT_LABELS[effort as keyof typeof EFFORT_LABELS] ?? effort}` : null
  return [name, level].filter(Boolean).join(', ')
}

function agentText(automation: Automation): string {
  const own = automation.bot ? automation.bot.agentSetup : { model: automation.model ?? undefined, effort: automation.effort ?? undefined }
  if (own?.model) return agentLabel(own.model, own.effort)
  if (!automation.bot) return DETAIL_AGENT_DEFAULT
  const name = bots.byId(automation.bot.botId)?.name
  return name === undefined ? DETAIL_AGENT_DEFAULT : fill(AGENT_SAME, { name })
}

const FACTS = 'm-0 flex flex-col'
const FACT = 'grid grid-cols-[minmax(7rem,12rem)_minmax(0,1fr)] gap-x-4 border-b border-line py-2.5 text-sm'
const TERM = 'text-fg-muted'
const VALUE = 'm-0 min-w-0 text-fg [overflow-wrap:anywhere]'
</script>

<template>
  <div v-if="shown === null" data-test="automation-not-found" class="flex flex-col items-start gap-3 py-6">
    <p class="m-0 text-[0.9375rem] text-fg-muted">{{ DETAIL_NOT_FOUND }}</p>
    <RouterLink :to="listRoute" data-test="automation-go-back" :class="BTN">{{ DETAIL_GO_BACK }}</RouterLink>
  </div>

  <article v-else data-test="automation-detail" class="flex max-w-3xl flex-col gap-7 pb-6">
    <header class="flex flex-col gap-4">
      <RouterLink :to="listRoute" data-test="automation-back" class="inline-flex w-fit items-center gap-1 text-[0.8125rem] text-fg-muted no-underline hover:text-fg focus-visible:outline-2 focus-visible:outline-primary pointer-coarse:min-h-11">
        <IconBack :size="14" />{{ PAGE_TITLE }}
      </RouterLink>
      <div class="flex min-w-0 flex-col gap-1.5">
        <h2 class="m-0 min-w-0 text-[1.375rem] leading-tight font-semibold tracking-[-0.02em] text-fg [overflow-wrap:anywhere]">{{ shown.name }}</h2>
        <p data-test="automation-detail-line" class="m-0 flex flex-wrap items-center gap-x-4 gap-y-1 text-[0.9375rem] text-fg-muted">
          <span class="text-fg">{{ scheduleLine(shown, now) }}</span>
          <AutomationOwner :automation="shown" />
          <span data-test="automation-detail-state" :class="shown.enabled ? 'text-ok' : 'text-fg-muted'">{{ shown.enabled ? ACTIVE : PAUSED }}</span>
        </p>
        <GitHubWontFire :automation="shown" />
      </div>
      <div class="flex flex-wrap items-center gap-2">
        <button type="button" data-test="automation-run-now" :class="BTN_PRIMARY" :disabled="starting" @click="runNow(shown)"><IconPlay :size="13" />{{ starting ? DETAIL_STARTING : RUN_NOW }}</button>
        <button type="button" data-test="automation-toggle" :class="BTN" :disabled="busy.has(shown.id)" @click="toggle(shown)">{{ shown.enabled ? PAUSE : RESUME }}</button>
        <button v-if="!isWait(shown)" type="button" data-test="automation-edit" :class="BTN" :disabled="!editable" @click="emit('edit')">{{ DETAIL_EDIT }}</button>
        <MoreMenu data-test="automation-actions" :label="DETAIL_ACTIONS" :items="[{ id: 'delete', label: DETAIL_DELETE, danger: true }]" @select="remove(shown)" />
      </div>
    </header>

    <p v-if="failed" data-test="detail-failed" class="m-0 rounded-lg bg-diff-del-bg px-3.5 py-3 text-sm text-diff-del-fg [overflow-wrap:anywhere]">{{ failureText }}</p>

    <!-- The two questions the page answers: when is the next one, and did the last one work. -->
    <dl class="m-0 grid grid-cols-2 border-y border-line-strong" data-test="detail-health">
      <div class="flex min-w-0 flex-col gap-1 py-3.5 pr-4">
        <dt class="text-[0.8125rem] text-fg-muted">{{ DETAIL_NEXT_RUN }}</dt>
        <dd data-test="health-next" class="m-0 text-lg leading-snug font-semibold tabular-nums">{{ nextRunText(shown, now) }}</dd>
      </div>
      <div class="flex min-w-0 flex-col gap-1 border-l border-line py-3.5 pl-4">
        <dt class="text-[0.8125rem] text-fg-muted">{{ DETAIL_LAST_RUN }}</dt>
        <dd class="m-0 flex min-w-0 items-center gap-2 text-lg leading-snug font-semibold" :class="{ 'text-diff-del-fg': failed }"><RunResultIcon v-if="shown.lastRun" :status="shown.lastRun.status" :size="16" /><span data-test="health-last">{{ shown.lastRun ? lastRunText(shown, now) : DETAIL_NOT_RUN_YET }}</span></dd>
      </div>
    </dl>

    <AutomationRecentRuns :automation-id="shown.id" :now="now" />

    <section class="flex flex-col" data-test="section-prompt">
      <GroupHeader :title="DETAIL_PROMPT">
        <span data-test="prompt-copy-status" role="status" class="text-[0.8125rem] text-fg-muted">{{ copied === 'done' ? DETAIL_COPIED : copied === 'failed' ? DETAIL_COPY_FAILED : '' }}</span>
        <button type="button" data-test="prompt-copy" :class="`${LINK} cursor-pointer border-0 bg-transparent p-0 pointer-coarse:min-h-11`" @click="copyPrompt(shown.prompt)">{{ DETAIL_COPY_PROMPT }}</button>
      </GroupHeader>
      <div data-test="detail-prompt" :data-cut="longText(shown.prompt) && !expanded && !editingPrompt" :class="{ 'max-h-72 overflow-hidden': longText(shown.prompt) && !expanded && !editingPrompt }">
        <TextParts :text="shown.prompt" :save="savePrompt" @editing="editingPrompt = $event" />
      </div>
      <button v-if="longText(shown.prompt) && !editingPrompt" type="button" data-test="prompt-toggle" :aria-expanded="expanded" :class="`${LINK} mt-2 w-fit cursor-pointer border-0 bg-transparent p-0 pointer-coarse:min-h-11`" @click="expanded = !expanded">{{ expanded ? DETAIL_SHOW_LESS : DETAIL_SHOW_MORE }}</button>
    </section>

    <section data-test="section-schedule" class="flex flex-col">
      <GroupHeader :title="DETAIL_SCHEDULE" />
      <dl :class="FACTS">
        <div :class="FACT"><dt :class="TERM">{{ DETAIL_REPEATS }}</dt><dd data-test="schedule-repeats" :class="VALUE">{{ scheduleLine(shown, now) }}</dd></div>
        <div :class="FACT"><dt :class="TERM">{{ DETAIL_GRACE }}</dt><dd data-test="schedule-grace" :class="VALUE">{{ graceText(shown.missedRunGraceMinutes) }}</dd></div>
        <div :class="FACT">
          <dt :class="TERM">{{ DETAIL_PRECHECK }}</dt>
          <dd :class="VALUE"><span data-test="schedule-precheck">{{ precheckText(shown.precheck) }}</span><code v-if="precheckCommand(shown.precheck)" data-test="schedule-precheck-command" class="mt-1 block font-mono text-[0.8125rem] text-fg-muted">{{ precheckCommand(shown.precheck) }}</code></dd>
        </div>
      </dl>
    </section>

    <section data-test="section-execution" class="flex flex-col">
      <GroupHeader :title="DETAIL_EXECUTION" />
      <dl :class="FACTS">
        <div :class="FACT"><dt :class="TERM">{{ DETAIL_AGENT }}</dt><dd data-test="execution-agent" :class="VALUE">{{ agentText(shown) }}</dd></div>
        <div :class="FACT"><dt data-test="execution-target-label" :class="TERM">{{ shown.bot ? DETAIL_TARGET_BOT : DETAIL_TARGET_PROJECT }}</dt><dd :class="VALUE"><AutomationOwner data-test="execution-target" :automation="shown" /></dd></div>
        <div v-if="!shown.bot" :class="FACT"><dt :class="TERM">{{ DETAIL_SESSION }}</dt><dd data-test="execution-session" :class="VALUE">{{ shown.reuseSession ? DETAIL_SESSION_REUSE : DETAIL_SESSION_FRESH }}</dd></div>
      </dl>
    </section>

    <!-- To <body>: the page is a size container, which would make it the frame of a fixed dialog. -->
    <Teleport to="body">
      <AutomationDeleteDialog v-if="dialog" v-bind="dialog" @confirm="confirm" @cancel="cancel" />
    </Teleport>
  </article>
</template>
