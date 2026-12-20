<script setup lang="ts">
import GitHubWontFire from '../GitHubWontFire.vue'
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { automationsRoute } from '../../../automations/routes'
import { isWait } from '../../../automations/rows'
import { ACTIVE, AGENT_SAME, DELETED_BOT, PAUSE, PAUSED, RESUME, RUN_NOW } from '../../../automations/texts'
import {
  DETAIL_ACTIONS, DETAIL_AGENT, DETAIL_AGENT_DEFAULT, DETAIL_COPIED, DETAIL_COPY_FAILED, DETAIL_COPY_PROMPT, DETAIL_DELETE, DETAIL_EDIT,
  DETAIL_EXECUTION, DETAIL_GO_BACK, DETAIL_GRACE, DETAIL_LAST_RUN, DETAIL_LAST_RUN_FAILED, DETAIL_NEXT_RUN, DETAIL_NOT_FOUND, DETAIL_NOT_RUN_YET,
  DETAIL_PRECHECK, DETAIL_PROMPT, DETAIL_REPEATS, DETAIL_SCHEDULE, DETAIL_SESSION, DETAIL_SESSION_FRESH, DETAIL_SESSION_REUSE, DETAIL_SHOW_LESS,
  DETAIL_SHOW_MORE, DETAIL_STARTING, DETAIL_TARGET_BOT, DETAIL_TARGET_PROJECT, PAGE_TITLE,
} from '../../../automations/textsPage'
import { useAutomationDelete } from '../../../automations/useAutomationDelete'
import { fill } from '../../../bots/texts'
import { useAutomationsStore } from '../../../stores/automations'
import { EFFORT_LABELS } from '../../../sessionOptions'
import { useBotsStore } from '../../../stores/bots'
import { useModelsStore } from '../../../stores/models'
import { useProjectsStore } from '../../../stores/projects'
import type { Automation } from '../../../types/automations'
import IconBack from '../../icons/IconBack.vue'
import IconPlay from '../../icons/IconPlay.vue'
import { BTN } from '../../ui/buttonStyles'
import MoreMenu from '../../ui/MoreMenu.vue'
import AutomationDeleteDialog from '../AutomationDeleteDialog.vue'
import { graceText, lastRunText, nextRunText, precheckText, scheduleLine, targetLabel } from './display'
import AutomationRecentRuns from './AutomationRecentRuns.vue'

// The detail of an automation on the global page (RA U 6.2 and 6.3). `automation` is null when it is gone: the screen says so.
// "Editar" is wired by whoever draws the page (`editable` and `edit`); without `editable` it is disabled. A wait (`once`) has none.
const props = defineProps<{ automation: Automation | null; now: number; editable?: boolean }>()
const emit = defineEmits<{ edit: []; deleted: [] }>()

const store = useAutomationsStore()
const bots = useBotsStore()
const projects = useProjectsStore()
const models = useModelsStore()
void models.ensureFor('claude')
const { ask, dialog, confirm, cancel } = useAutomationDelete()

const names = {
  bot: (id: string) => bots.byId(id)?.name,
  project: (id: number) => projects.byId(id)?.name,
}

// Deleting takes the automation out of the list before the page leaves: until it does, the last one known stays on screen,
// so "Esta automação não existe mais" never flashes. A refused delete puts the automation back and ends this.
const removing = ref(false)
const lastKnown = ref<Automation | null>(props.automation)
watch(() => props.automation, (found) => { if (found) lastKnown.value = found })
const shown = computed(() => props.automation ?? (removing.value ? lastKnown.value : null))

const failed = computed(() => shown.value?.lastRun?.status === 'dispatch_failed')
const failureText = computed(() => [DETAIL_LAST_RUN_FAILED, shown.value?.lastRun?.error].filter(Boolean).join(' '))
const mostLikelyLong = (prompt: string) => prompt.length > 480 || prompt.split('\n').length > 6

// --- the actions ---
const toggling = ref(false)
const starting = ref(false)

async function toggle(automation: Automation): Promise<void> {
  if (toggling.value) return
  toggling.value = true
  try {
    await store.setEnabled(automation.id, !automation.enabled)
  } finally {
    toggling.value = false
  }
}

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
const expanded = ref(false)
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
  return [name, level].filter(Boolean).join(' · ')
}

function agentText(automation: Automation): string {
  const own = automation.bot ? automation.bot.agentSetup : { model: automation.model ?? undefined, effort: automation.effort ?? undefined }
  if (own?.model) return agentLabel(own.model, own.effort)
  if (!automation.bot) return DETAIL_AGENT_DEFAULT
  const name = names.bot(automation.bot.botId)
  return name === undefined ? DETAIL_AGENT_DEFAULT : fill(AGENT_SAME, { name })
}

function executionTarget(automation: Automation): string {
  if (!automation.bot) return targetLabel(automation, names)
  return names.bot(automation.bot.botId) ?? DELETED_BOT
}

const LABEL = 'text-xs text-fg-subtle'
const VALUE = 'min-w-0 text-sm text-fg'
const SECTION_TITLE = 'm-0 mb-1 font-mono text-[0.65625rem] font-semibold tracking-[0.08em] text-fg-subtle uppercase'
</script>

<template>
  <div v-if="shown === null" data-test="automation-not-found" class="flex flex-col items-start gap-3 py-6">
    <p class="m-0 text-sm text-fg-muted">{{ DETAIL_NOT_FOUND }}</p>
    <RouterLink :to="automationsRoute()" data-test="automation-go-back" :class="`${BTN} inline-flex items-center no-underline`">{{ DETAIL_GO_BACK }}</RouterLink>
  </div>

  <div v-else data-test="automation-detail" class="flex max-w-3xl flex-col gap-5">
    <RouterLink :to="automationsRoute()" data-test="automation-back" class="inline-flex w-fit items-center gap-1 text-xs text-fg-muted no-underline hover:text-fg focus-visible:outline-2 focus-visible:outline-primary">
      <IconBack :size="13" />{{ PAGE_TITLE }}
    </RouterLink>

    <header class="flex flex-wrap items-start gap-3">
      <div class="flex min-w-0 grow flex-col gap-1">
        <div class="flex min-w-0 flex-wrap items-center gap-2">
          <h2 class="m-0 min-w-0 text-lg font-semibold text-fg [overflow-wrap:anywhere]">{{ shown.name }}</h2>
          <span data-test="automation-detail-state" class="inline-flex items-center gap-1.5 rounded-full border border-line px-2 py-0.5 text-xs" :class="shown.enabled ? 'text-fg' : 'text-fg-muted'">
            <span v-if="shown.enabled" class="size-1.5 rounded-full bg-primary" aria-hidden="true" />{{ shown.enabled ? ACTIVE : PAUSED }}
          </span>
        </div>
        <p data-test="automation-detail-line" class="m-0 text-sm text-fg-muted">{{ scheduleLine(shown, now) }} · {{ targetLabel(shown, names) }}</p>
        <GitHubWontFire :automation="shown" />
      </div>
      <div class="flex shrink-0 flex-wrap items-center gap-2">
        <button type="button" data-test="automation-toggle" :class="BTN" :disabled="toggling" @click="toggle(shown)">{{ shown.enabled ? PAUSE : RESUME }}</button>
        <button v-if="!isWait(shown)" type="button" data-test="automation-edit" :class="BTN" :disabled="!editable" @click="emit('edit')">{{ DETAIL_EDIT }}</button>
        <button type="button" data-test="automation-run-now" class="inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-lg border-0 bg-primary px-3.5 text-sm font-semibold text-primary-fg hover:bg-primary-soft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-60 disabled:hover:bg-primary" :disabled="starting" @click="runNow(shown)">
          <IconPlay :size="13" />{{ starting ? DETAIL_STARTING : RUN_NOW }}
        </button>
        <MoreMenu data-test="automation-actions" :label="DETAIL_ACTIONS" :items="[{ id: 'delete', label: DETAIL_DELETE, danger: true }]" @select="remove(shown)" />
      </div>
    </header>

    <p v-if="failed" data-test="detail-failed" class="m-0 rounded-lg border border-diff-del-fg/40 bg-diff-del-bg px-3 py-2 text-sm text-diff-del-fg">{{ failureText }}</p>

    <dl class="m-0 grid grid-cols-2 gap-x-6 gap-y-1 rounded-lg border border-line px-3 py-2.5" data-test="detail-health">
      <div class="flex min-w-0 flex-col"><dt :class="LABEL">{{ DETAIL_LAST_RUN }}</dt><dd data-test="health-last" :class="`${VALUE} m-0`">{{ shown.lastRun ? lastRunText(shown, now) : DETAIL_NOT_RUN_YET }}</dd></div>
      <div class="flex min-w-0 flex-col"><dt :class="LABEL">{{ DETAIL_NEXT_RUN }}</dt><dd data-test="health-next" :class="`${VALUE} m-0`">{{ nextRunText(shown, now) }}</dd></div>
    </dl>

    <AutomationRecentRuns :automation-id="shown.id" :now="now" />

    <section class="flex flex-col gap-1.5" data-test="section-prompt">
      <div class="flex items-center justify-between gap-3">
        <h3 :class="SECTION_TITLE" class="!mb-0">{{ DETAIL_PROMPT }}</h3>
        <div class="flex items-center gap-2">
          <span data-test="prompt-copy-status" role="status" class="text-xs text-fg-muted">{{ copied === 'done' ? DETAIL_COPIED : copied === 'failed' ? DETAIL_COPY_FAILED : '' }}</span>
          <button type="button" data-test="prompt-copy" class="cursor-pointer border-0 bg-transparent p-0 text-xs text-fg-muted underline hover:text-fg focus-visible:outline-2 focus-visible:outline-primary" @click="copyPrompt(shown.prompt)">{{ DETAIL_COPY_PROMPT }}</button>
        </div>
      </div>
      <p data-test="detail-prompt" class="m-0 rounded-lg border border-line bg-card px-3 py-2 text-sm whitespace-pre-wrap text-fg [overflow-wrap:anywhere]" :class="mostLikelyLong(shown.prompt) && !expanded ? 'line-clamp-6' : ''">{{ shown.prompt }}</p>
      <button v-if="mostLikelyLong(shown.prompt)" type="button" data-test="prompt-toggle" :aria-expanded="expanded" class="w-fit cursor-pointer border-0 bg-transparent p-0 text-xs text-fg-muted underline hover:text-fg focus-visible:outline-2 focus-visible:outline-primary" @click="expanded = !expanded">{{ expanded ? DETAIL_SHOW_LESS : DETAIL_SHOW_MORE }}</button>
    </section>

    <section data-test="section-schedule" class="flex flex-col">
      <h3 :class="SECTION_TITLE">{{ DETAIL_SCHEDULE }}</h3>
      <dl class="m-0 grid grid-cols-[8rem_minmax(0,1fr)] gap-x-4 gap-y-1.5">
        <dt :class="LABEL">{{ DETAIL_REPEATS }}</dt><dd data-test="schedule-repeats" :class="`${VALUE} m-0`">{{ scheduleLine(shown, now) }}</dd>
        <dt :class="LABEL">{{ DETAIL_GRACE }}</dt><dd data-test="schedule-grace" :class="`${VALUE} m-0`">{{ graceText(shown.missedRunGraceMinutes) }}</dd>
        <dt :class="LABEL">{{ DETAIL_PRECHECK }}</dt><dd data-test="schedule-precheck" :class="`${VALUE} m-0`">{{ precheckText(shown.precheck) }}</dd>
      </dl>
    </section>

    <section data-test="section-execution" class="flex flex-col">
      <h3 :class="SECTION_TITLE">{{ DETAIL_EXECUTION }}</h3>
      <dl class="m-0 grid grid-cols-[8rem_minmax(0,1fr)] gap-x-4 gap-y-1.5">
        <dt :class="LABEL">{{ DETAIL_AGENT }}</dt><dd data-test="execution-agent" :class="`${VALUE} m-0`">{{ agentText(shown) }}</dd>
        <dt data-test="execution-target-label" :class="LABEL">{{ shown.bot ? DETAIL_TARGET_BOT : DETAIL_TARGET_PROJECT }}</dt><dd data-test="execution-target" :class="`${VALUE} m-0 [overflow-wrap:anywhere]`">{{ executionTarget(shown) }}</dd>
        <template v-if="!shown.bot">
          <dt :class="LABEL">{{ DETAIL_SESSION }}</dt><dd data-test="execution-session" :class="`${VALUE} m-0`">{{ shown.reuseSession ? DETAIL_SESSION_REUSE : DETAIL_SESSION_FRESH }}</dd>
        </template>
      </dl>
    </section>

    <AutomationDeleteDialog v-if="dialog" v-bind="dialog" @confirm="confirm" @cancel="cancel" />
  </div>
</template>
