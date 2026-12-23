<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { listRuns } from '../../../api/automations'
import { errorMessage } from '../../../api/http'
import { automationRunRoute, automationsRoute } from '../../../automations/routes'
import { OPEN_AUTOMATION, RUN_STATUS, TRIGGER_LABEL } from '../../../automations/texts'
import { DETAIL_GO_BACK, DETAIL_NOT_FOUND } from '../../../automations/textsPage'
import {
  HISTORY_COL_RESULT, HISTORY_COL_RUN, HISTORY_COL_WHEN, HISTORY_COL_WHY, HISTORY_EMPTY, HISTORY_MORE, HISTORY_OK, HISTORY_OK_NONE,
  HISTORY_OK_ONE, HISTORY_RESULTS, HISTORY_RUNS, HISTORY_RUNS_ONE,
} from '../../../automations/textsRuns'
import { fill } from '../../../bots/texts'
import { useAutomationsStore } from '../../../stores/automations'
import type { AutomationRun, RunStatus } from '../../../types/automations'
import IconBack from '../../icons/IconBack.vue'
import BarRows, { type BarRow } from '../../ui/BarRows.vue'
import { BTN, BTN_QUIET } from '../../ui/buttonStyles'
import AutomationOwner from '../AutomationOwner.vue'
import RunResultIcon from '../RunResultIcon.vue'
import { runMoment, runTime, runTitle } from './display'
import { useEscapeBack } from './useEscapeBack'

// Every run of an automation, newest first, 25 to a page (RA U 6.4). It reads again whenever the list of the automations does
// (`automations.changed` brings a new run), keeping as many runs as were on screen; a read that fails keeps what was there.
const PAGE_SIZE = 25
const COLUMNS = 'grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)] @xl:grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)_minmax(0,1fr)_7rem]'

const props = defineProps<{ automationId: string; now: number }>()
const store = useAutomationsStore()
const automation = computed(() => store.byId(props.automationId))

useEscapeBack(() => automationsRoute({ automation: props.automationId }))

const runs = ref<AutomationRun[]>([])
const nextCursor = ref<string | null>(null)
/** The first page arrived. */
const loaded = ref(false)
const failure = ref<string | null>(null)
const loadingMore = ref(false)
let ticket = 0

async function load(): Promise<void> {
  const mine = ++ticket
  try {
    const page = await listRuns(props.automationId, { limit: Math.max(PAGE_SIZE, runs.value.length) })
    if (mine !== ticket) return
    runs.value = page.runs
    nextCursor.value = page.nextCursor
    loaded.value = true
    failure.value = null
  } catch (e) {
    if (mine !== ticket) return
    failure.value = errorMessage(e)
  }
}

async function loadMore(): Promise<void> {
  const cursor = nextCursor.value
  if (cursor === null || loadingMore.value) return
  const mine = ++ticket
  loadingMore.value = true
  try {
    const page = await listRuns(props.automationId, { limit: PAGE_SIZE, cursor })
    if (mine !== ticket) return
    const known = new Set(runs.value.map((run) => run.id))
    runs.value = [...runs.value, ...page.runs.filter((run) => !known.has(run.id))]
    nextCursor.value = page.nextCursor
    failure.value = null
  } catch (e) {
    if (mine === ticket) failure.value = errorMessage(e)
  } finally {
    loadingMore.value = false
  }
}

watch(() => props.automationId, () => { ticket++; runs.value = []; nextCursor.value = null; loaded.value = false; failure.value = null; loadingMore.value = false })
watch([() => props.automationId, () => store.version], () => { void load() }, { immediate: true })

const summary = computed(() => {
  const ok = runs.value.filter((run) => run.status === 'completed').length
  const more = nextCursor.value !== null
  const count = runs.value.length === 1 && !more ? HISTORY_RUNS_ONE : fill(HISTORY_RUNS, { count: `${runs.value.length}${more ? '+' : ''}` })
  return `${count}, ${ok === 0 ? HISTORY_OK_NONE : ok === 1 ? HISTORY_OK_ONE : fill(HISTORY_OK, { count: ok })}`
})

/** How the runs on screen ended, side by side; nothing to compare when they all ended the same way. */
const results = computed<BarRow[]>(() => {
  const counts = new Map<RunStatus, number>()
  for (const run of runs.value) counts.set(run.status, (counts.get(run.status) ?? 0) + 1)
  if (counts.size < 2) return []
  const color = (status: RunStatus) => (status === 'completed' ? 'var(--color-ok)' : status === 'dispatch_failed' ? 'var(--color-diff-del-fg)' : undefined)
  return [...counts].sort((x, y) => y[1] - x[1]).map(([status, value]) => ({ key: status, label: RUN_STATUS[status], value, color: color(status) }))
})
</script>

<template>
  <div v-if="store.loaded && !automation" data-test="history-not-found" class="flex flex-col items-start gap-3 py-6">
    <p class="m-0 text-[0.9375rem] text-fg-muted">{{ DETAIL_NOT_FOUND }}</p>
    <RouterLink :to="automationsRoute()" data-test="history-go-back" :class="BTN">{{ DETAIL_GO_BACK }}</RouterLink>
  </div>

  <div v-else data-test="run-history" class="@container flex max-w-4xl flex-col gap-6">
    <header class="flex min-w-0 flex-col gap-2">
      <RouterLink :to="automationsRoute({ automation: automationId })" data-test="history-open-automation" :class="`${BTN_QUIET} -ml-2.5 w-fit`"><IconBack :size="14" />{{ OPEN_AUTOMATION }}</RouterLink>
      <h2 data-test="history-name" class="m-0 min-w-0 text-[1.375rem] leading-tight font-semibold tracking-[-0.02em] text-fg [overflow-wrap:anywhere]">{{ automation?.name }}</h2>
      <div class="flex flex-wrap items-center gap-x-4 gap-y-1 text-[0.9375rem] text-fg-muted">
        <AutomationOwner v-if="automation" :automation="automation" />
        <p v-if="runs.length" data-test="history-summary" class="m-0">{{ summary }}</p>
      </div>
    </header>

    <p v-if="failure" data-test="history-failed" role="alert" class="m-0 text-sm text-diff-del-fg">{{ failure }}</p>
    <p v-else-if="loaded && runs.length === 0" data-test="history-empty" role="status" class="m-0 border-t border-line py-8 text-[0.9375rem] text-fg-muted">{{ HISTORY_EMPTY }}</p>
    <div v-else-if="!loaded" class="page-skeleton" aria-hidden="true"><span /><span /><span /></div>

    <BarRows v-if="results.length" data-test="history-results" class="max-w-xl" :rows="results" :max="runs.length" :label="HISTORY_RESULTS" />

    <div v-if="runs.length" class="flex flex-col">
      <div data-test="history-columns" :class="`grid gap-3 border-b border-line-strong px-2 pb-2 text-[0.8125rem] text-fg-muted ${COLUMNS}`">
        <span>{{ HISTORY_COL_WHEN }}</span><span>{{ HISTORY_COL_RESULT }}</span><span class="hidden @xl:block">{{ HISTORY_COL_WHY }}</span><span class="hidden text-right @xl:block">{{ HISTORY_COL_RUN }}</span>
      </div>
      <ul class="m-0 flex list-none flex-col p-0">
        <li v-for="run in runs" :key="run.id">
          <RouterLink
            :to="automationRunRoute(run.id)"
            data-test="history-run"
            :data-status="run.status"
            :class="`grid min-h-11 items-center gap-3 border-b border-line px-2 py-1.5 text-sm text-fg-muted no-underline hover:bg-panel focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary ${COLUMNS}`"
          >
            <span data-test="history-run-time" class="truncate font-medium text-fg tabular-nums">{{ runTime(runMoment(run), now) }}</span>
            <span class="flex min-w-0 items-center gap-2" :class="run.status === 'dispatch_failed' ? 'text-diff-del-fg' : 'text-fg'"><RunResultIcon :status="run.status" /><span data-test="history-run-result" class="truncate">{{ RUN_STATUS[run.status] }}</span></span>
            <span class="hidden truncate @xl:block">{{ TRIGGER_LABEL[run.trigger] }}</span>
            <span data-test="history-run-title" class="hidden truncate text-right tabular-nums @xl:block">{{ runTitle(run, now) }}</span>
          </RouterLink>
        </li>
      </ul>
      <button v-if="nextCursor !== null" type="button" data-test="history-more" :class="`${BTN} mt-4 w-fit`" :disabled="loadingMore" @click="loadMore">{{ HISTORY_MORE }}</button>
    </div>
  </div>
</template>
