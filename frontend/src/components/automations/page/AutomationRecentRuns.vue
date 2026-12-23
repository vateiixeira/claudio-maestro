<script setup lang="ts">
import { ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { listRuns } from '../../../api/automations'
import { automationRunRoute, automationRunsRoute } from '../../../automations/routes'
import { RUN_STATUS, TRIGGER_LABEL } from '../../../automations/texts'
import { DETAIL_ALL_RUNS, DETAIL_ONE_RUN, DETAIL_RECENT_RUNS } from '../../../automations/textsPage'
import { fill } from '../../../bots/texts'
import { formatActivity } from '../../../format'
import { useAutomationsStore } from '../../../stores/automations'
import type { AutomationRun } from '../../../types/automations'
import { LINK } from '../../ui/buttonStyles'
import RunResultIcon from '../RunResultIcon.vue'

// The last runs of an automation, in the detail (RA U 6.2: `RECENT_RUN_LIMIT = 8`). It reads again whenever the list of the
// automations does (`automations.changed` brings a new run); a failed reading keeps what was on screen.
const RECENT_RUN_LIMIT = 8

const props = defineProps<{ automationId: string; now: number }>()
const store = useAutomationsStore()

const runs = ref<AutomationRun[]>([])
/** There are runs beyond the ones shown. */
const hasMore = ref(false)
let ticket = 0

async function load(): Promise<void> {
  const mine = ++ticket
  const id = props.automationId
  try {
    const page = await listRuns(id, { limit: RECENT_RUN_LIMIT })
    if (mine !== ticket) return
    runs.value = page.runs
    hasMore.value = page.nextCursor !== null
  } catch {
    // The list stays as it was.
  }
}

watch(() => props.automationId, () => { runs.value = []; hasMore.value = false })
watch([() => props.automationId, () => store.version], () => { void load() }, { immediate: true })

const when = (run: AutomationRun) => formatActivity((run.startedAt ?? run.createdAt) / 1000, new Date(props.now))
</script>

<template>
  <section v-if="runs.length" data-test="recent-runs" class="flex flex-col">
    <div class="flex min-h-10 flex-wrap items-center justify-between gap-x-3 border-b border-line-strong pb-1">
      <h3 data-test="recent-runs-title" class="m-0 text-[0.9375rem] font-semibold text-fg">{{ DETAIL_RECENT_RUNS }}</h3>
      <RouterLink :to="automationRunsRoute(automationId)" data-test="automation-all-runs" :class="LINK">{{ runs.length === 1 && !hasMore ? DETAIL_ONE_RUN : fill(DETAIL_ALL_RUNS, { count: hasMore ? `${runs.length}+` : runs.length }) }}</RouterLink>
    </div>
    <ul class="m-0 flex list-none flex-col p-0">
      <li v-for="run in runs" :key="run.id">
        <RouterLink :to="automationRunRoute(run.id)" data-test="recent-run" :data-status="run.status" class="flex min-h-10 items-center gap-2.5 border-b border-line px-1 text-sm no-underline hover:bg-panel focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary pointer-coarse:min-h-11" :class="run.status === 'dispatch_failed' ? 'text-diff-del-fg' : 'text-fg'">
          <RunResultIcon :status="run.status" />
          <span class="min-w-0 grow truncate">{{ RUN_STATUS[run.status] }}</span>
          <span class="shrink-0 text-[0.8125rem] text-fg-muted">{{ TRIGGER_LABEL[run.trigger] }}</span>
          <span class="w-20 shrink-0 text-right text-[0.8125rem] text-fg-muted tabular-nums">{{ when(run) }}</span>
        </RouterLink>
      </li>
    </ul>
  </section>
</template>
