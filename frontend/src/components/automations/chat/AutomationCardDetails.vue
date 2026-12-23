<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { getAutomation, listRuns } from '../../../api/automations'
import { ApiError } from '../../../api/http'
import { fill } from '../../../bots/texts'
import { pushDraft } from '../../../conversation/composerDrafts'
import { automationRoutes } from './links'
import { RUN_STATUS, AGENT_SAME, OPEN_AUTOMATION, PAUSE_NAMED, RESULTS_CHAT, RESULTS_NONE, RESUME_NAMED, RUN_NOW, RUNS_IN_HOME, RUNS_IN_NEW, RUNS_IN_UNTITLED, RUNS_ON_EVENTS } from '../../../automations/texts'
import {
  CARD_AGENT, CARD_DELETED, CARD_EDIT_DRAFT, CARD_EDIT_IN_CHAT, CARD_LOAD_FAILED, CARD_LOADING, CARD_NO_RUNS, CARD_OPEN_PAGE, CARD_RECENT_RUNS,
  CARD_RESULTS, CARD_RESULTS_EACH_RUN, CARD_RUNS_IN, CARD_WHEN,
} from '../../../automations/textsChat'
import { ranText } from '../../../automations/when'
import { useAutomationsStore } from '../../../stores/automations'
import { useBotsStore } from '../../../stores/bots'
import type { Automation, AutomationRun } from '../../../types/automations'
import ToggleSwitch from '../../ui/ToggleSwitch.vue'
import { useChatItems } from './chatState'

// What is open inside an "Automação criada/alterada" card: the automation as it is now, read when the card opens and again
// whenever the list of automations changes (never on a timer), with its last three runs and what can be done to it.
const RECENT_RUNS = 3

const props = defineProps<{ automationId: string; /** The name the card remembers, for what is shown while nothing was read. */ name: string }>()

const store = useAutomationsStore()
const bots = useBotsStore()
const { sessionId } = useChatItems()
const links = automationRoutes

const automation = ref<Automation | null>(null)
const runs = ref<AutomationRun[]>([])
const state = ref<'loading' | 'ready' | 'deleted' | 'failed'>('loading')
const busy = ref(false)
let ticket = 0

async function read(): Promise<void> {
  const mine = ++ticket
  try {
    const [found, page] = await Promise.all([getAutomation(props.automationId), listRuns(props.automationId, { limit: RECENT_RUNS })])
    if (mine !== ticket) return
    automation.value = found
    runs.value = page.runs.slice(0, RECENT_RUNS)
    state.value = 'ready'
  } catch (failure) {
    if (mine !== ticket) return
    if (failure instanceof ApiError && failure.status === 404) {
      automation.value = null
      state.value = 'deleted'
    } else if (state.value !== 'ready') {
      state.value = 'failed'
    }
  }
}

onMounted(read)
watch(() => store.version, read)

const shownName = computed(() => automation.value?.name ?? props.name)
const when = computed(() => {
  const found = automation.value
  if (!found) return []
  const lines = found.schedule ? [found.schedule] : []
  if (found.on?.length && !found.schedule) lines.push(RUNS_ON_EVENTS)
  return lines
})
const runsIn = computed(() => {
  const target = automation.value?.bot
  if (!target) return ''
  if (target.runsIn !== 'chat') return RUNS_IN_NEW
  if (!target.chat) return fill(RUNS_IN_HOME, { name: bots.byId(target.botId)?.name ?? '' })
  return target.chat.title || RUNS_IN_UNTITLED
})
const results = computed(() => {
  const to = automation.value?.bot?.resultsTo
  return to === 'chat' ? RESULTS_CHAT : to === 'none' ? RESULTS_NONE : CARD_RESULTS_EACH_RUN
})
const agent = computed(() => {
  const target = automation.value?.bot
  return target?.agentSetup?.model || fill(AGENT_SAME, { name: bots.byId(target?.botId ?? '')?.name ?? '' })
})
const enabled = computed(() => automation.value?.enabled === true)
const botId = computed(() => automation.value?.bot?.botId ?? null)

const now = () => Date.now()
function runTitle(run: AutomationRun): string {
  return run.title || RUN_STATUS[run.status]
}
function runWhen(run: AutomationRun): string {
  return ranText(run.dispatchedAt ?? run.createdAt, now())
}

async function setEnabled(value: boolean): Promise<void> {
  const found = automation.value
  if (!found || busy.value) return
  busy.value = true
  try {
    // The switch goes first and returns to what was saved when the backend refuses.
    found.enabled = value
    if (!(await store.setEnabled(found.id, value))) found.enabled = !value
  } finally {
    busy.value = false
  }
}

async function runNow(): Promise<void> {
  if (busy.value) return
  busy.value = true
  try {
    await store.runNow(props.automationId)
  } finally {
    busy.value = false
  }
}

function editInChat(): void {
  if (sessionId.value) pushDraft(sessionId.value, fill(CARD_EDIT_DRAFT, { name: shownName.value }))
}
</script>

<template>
  <div data-test="card-details" class="@container flex flex-col gap-3">
    <p v-if="state === 'loading'" data-test="card-loading" role="status" class="m-0 text-[0.8125rem] text-fg-muted">{{ CARD_LOADING }}</p>
    <p v-else-if="state === 'deleted'" data-test="card-deleted" class="m-0 text-[0.8125rem] text-fg-muted">{{ CARD_DELETED }}</p>
    <p v-else-if="state === 'failed'" data-test="card-load-failed" role="alert" class="m-0 text-xs text-diff-del-fg">{{ CARD_LOAD_FAILED }}</p>
    <template v-else-if="automation">
      <div class="grid grid-cols-1 gap-x-6 gap-y-3 @md:grid-cols-2">
        <dl data-test="card-facts" class="m-0 flex min-w-0 flex-col gap-1.5">
          <div data-test="card-when" class="flex flex-col">
            <dt class="cap text-fg-subtle">{{ CARD_WHEN }}</dt>
            <dd v-for="line in when" :key="line" class="m-0 [overflow-wrap:anywhere]">{{ line }}</dd>
          </div>
          <div data-test="card-runs-in" class="flex flex-col">
            <dt class="cap text-fg-subtle">{{ CARD_RUNS_IN }}</dt>
            <dd class="m-0 [overflow-wrap:anywhere]">{{ runsIn }}</dd>
          </div>
          <div data-test="card-results" class="flex flex-col">
            <dt class="cap text-fg-subtle">{{ CARD_RESULTS }}</dt>
            <dd class="m-0">{{ results }}</dd>
          </div>
          <div data-test="card-agent" class="flex flex-col">
            <dt class="cap text-fg-subtle">{{ CARD_AGENT }}</dt>
            <dd class="m-0 [overflow-wrap:anywhere]">{{ agent }}</dd>
          </div>
        </dl>
        <div class="flex min-w-0 flex-col gap-1">
          <h4 class="cap m-0 text-fg-subtle">{{ CARD_RECENT_RUNS }}</h4>
          <ul v-if="runs.length" data-test="card-runs" :aria-label="CARD_RECENT_RUNS" class="m-0 flex list-none flex-col gap-0.5 p-0">
            <li v-for="run in runs" :key="run.id">
              <RouterLink
                data-test="card-run"
                :to="links.run(run.id)"
                class="flex min-w-0 items-baseline gap-2 rounded text-fg no-underline hover:text-primary focus-visible:outline-2 focus-visible:outline-primary"
              >
                <span class="min-w-0 truncate">{{ runTitle(run) }}</span>
                <span class="shrink-0 text-[0.8125rem] text-fg-muted">{{ runWhen(run) }}</span>
              </RouterLink>
            </li>
          </ul>
          <p v-else data-test="card-no-runs" class="m-0 text-fg-subtle">{{ CARD_NO_RUNS }}</p>
        </div>
      </div>
      <div data-test="card-prompt" class="line-clamp-6 rounded-md border border-line bg-bg px-3 py-2 text-xs leading-relaxed whitespace-pre-wrap text-fg-muted [overflow-wrap:anywhere]">{{ automation.prompt }}</div>
      <div class="flex flex-wrap items-center gap-2">
        <button
          type="button"
          data-test="card-run-now"
          :disabled="busy"
          class="h-8 cursor-pointer rounded-md border border-line-strong bg-transparent px-2.5 text-[0.8125rem] text-fg pointer-coarse:h-11 hover:bg-elevated focus-visible:outline-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-50"
          @click="runNow"
        >{{ RUN_NOW }}</button>
        <button
          type="button"
          data-test="card-edit"
          class="h-8 cursor-pointer rounded-md border border-line-strong bg-transparent px-2.5 text-[0.8125rem] text-fg pointer-coarse:h-11 hover:bg-elevated focus-visible:outline-2 focus-visible:outline-primary"
          @click="editInChat"
        >{{ CARD_EDIT_IN_CHAT }}</button>
        <span class="grow" />
        <ToggleSwitch
          data-test="card-toggle"
          :model-value="enabled"
          :label="fill(enabled ? PAUSE_NAMED : RESUME_NAMED, { name: automation.name })"
          :disabled="busy"
          @update:model-value="setEnabled"
        />
      </div>
      <div class="flex flex-wrap items-center gap-x-4 gap-y-1 text-[0.8125rem]">
        <RouterLink data-test="card-open-page" :to="links.page(botId)" class="text-fg-muted underline hover:text-fg focus-visible:outline-2 focus-visible:outline-primary">{{ CARD_OPEN_PAGE }}</RouterLink>
        <RouterLink data-test="card-open-automation" :to="links.automation(automation.id)" class="text-fg-muted underline hover:text-fg focus-visible:outline-2 focus-visible:outline-primary">{{ OPEN_AUTOMATION }}</RouterLink>
      </div>
    </template>
  </div>
</template>
