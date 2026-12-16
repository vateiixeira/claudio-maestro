<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { listRuns } from '../../../api/automations'
import { errorMessage } from '../../../api/http'
import { automationRunRoute, automationsRoute } from '../../../automations/routes'
import { OPEN_AUTOMATION, RUN_STATUS } from '../../../automations/texts'
import { DETAIL_GO_BACK, DETAIL_NOT_FOUND } from '../../../automations/textsPage'
import { HISTORY_COL_RESULT, HISTORY_COL_RUN, HISTORY_EMPTY, HISTORY_MORE, HISTORY_SUMMARY } from '../../../automations/textsRuns'
import { fill } from '../../../bots/texts'
import { useAutomationsStore } from '../../../stores/automations'
import type { AutomationRun } from '../../../types/automations'
import IconBack from '../../icons/IconBack.vue'
import { BTN } from '../../ui/buttonStyles'
import { runMoment, runTime, runTitle } from './display'
import { useEscapeBack } from './useEscapeBack'

// Every run of an automation, newest first, 25 to a page (RA U 6.4). It reads again whenever the list of the automations does
// (`automations.changed` brings a new run), keeping as many runs as were on screen; a read that fails keeps what was there.
const PAGE_SIZE = 25
const COLUMNS = 'grid-cols-[minmax(0,1fr)_9rem]'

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

const summary = computed(() => fill(HISTORY_SUMMARY, {
  count: nextCursor.value === null ? runs.value.length : `${runs.value.length}+`,
  completed: runs.value.filter((run) => run.status === 'completed').length,
}))
</script>

<template>
  <div v-if="store.loaded && !automation" data-test="history-not-found" class="flex flex-col items-start gap-3 py-6">
    <p class="m-0 text-sm text-fg-muted">{{ DETAIL_NOT_FOUND }}</p>
    <RouterLink :to="automationsRoute()" data-test="history-go-back" :class="`${BTN} inline-flex items-center no-underline`">{{ DETAIL_GO_BACK }}</RouterLink>
  </div>

  <div v-else data-test="run-history" class="flex max-w-3xl flex-col gap-4">
    <RouterLink :to="automationsRoute({ automation: automationId })" data-test="history-open-automation" class="inline-flex w-fit items-center gap-1 text-xs text-fg-muted no-underline hover:text-fg focus-visible:outline-2 focus-visible:outline-primary">
      <IconBack :size="13" />{{ OPEN_AUTOMATION }}
    </RouterLink>

    <header class="flex min-w-0 flex-col gap-1">
      <h2 data-test="history-name" class="m-0 min-w-0 text-lg font-semibold text-fg [overflow-wrap:anywhere]">{{ automation?.name }}</h2>
      <p v-if="runs.length" data-test="history-summary" class="m-0 text-sm text-fg-muted">{{ summary }}</p>
    </header>

    <p v-if="failure" data-test="history-failed" role="alert" class="m-0 text-sm text-diff-del-fg">{{ failure }}</p>
    <p v-else-if="loaded && runs.length === 0" data-test="history-empty" role="status" class="m-0 py-8 text-center text-sm text-fg-muted">{{ HISTORY_EMPTY }}</p>

    <template v-if="runs.length">
      <div data-test="history-columns" :class="`grid gap-3 px-2 font-mono text-[0.65625rem] tracking-[0.08em] text-fg-subtle uppercase ${COLUMNS}`">
        <span>{{ HISTORY_COL_RUN }}</span><span>{{ HISTORY_COL_RESULT }}</span>
      </div>
      <ul class="m-0 flex list-none flex-col p-0">
        <li v-for="run in runs" :key="run.id">
          <RouterLink
            :to="automationRunRoute(run.id)"
            data-test="history-run"
            :data-status="run.status"
            :class="`grid items-center gap-3 border-b border-line px-2 py-2.5 text-sm no-underline hover:bg-card focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary ${COLUMNS}`"
          >
            <span class="flex min-w-0 flex-col">
              <span data-test="history-run-title" class="truncate text-fg">{{ run.title ?? runTitle(run, now) }}</span>
              <span data-test="history-run-time" class="text-xs text-fg-muted">{{ runTime(runMoment(run), now) }}</span>
            </span>
            <span data-test="history-run-result" :class="run.status === 'dispatch_failed' ? 'text-diff-del-fg' : 'text-fg'">{{ RUN_STATUS[run.status] }}</span>
          </RouterLink>
        </li>
      </ul>
      <button v-if="nextCursor !== null" type="button" data-test="history-more" :class="`${BTN} w-fit`" :disabled="loadingMore" @click="loadMore">{{ HISTORY_MORE }}</button>
    </template>
  </div>
</template>
