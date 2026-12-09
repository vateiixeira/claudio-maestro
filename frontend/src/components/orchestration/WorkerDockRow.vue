<script setup lang="ts">
import { computed } from 'vue'
import { RouterLink } from 'vue-router'
import { dockLabel, dockTone, type DockState } from '../../orchestration/dockState'
import { formatActivity } from '../../format'
import type { AgentProvider, DockRow } from '../../types/api'
import DockDot from './DockDot.vue'

const props = defineProps<{
  row: DockRow
  state: DockState
  /** The person's stop or clear is on its way. */
  busy: boolean
  error: string | null
  /** In ms. */
  now: number
}>()
const emit = defineEmits<{ stop: []; clear: [] }>()

const PROVIDERS: Record<AgentProvider, { name: string; mark: string }> = {
  claude: { name: 'Claude', mark: 'C' },
  codex: { name: 'Codex', mark: 'X' },
  kimi: { name: 'Kimi', mark: 'K' },
}
const provider = computed(() => PROVIDERS[props.row.agent] ?? PROVIDERS.claude)
const tone = computed(() => dockTone(props.state))
// A failure leaves the dock by "Limpar"; a live worker is stopped by "Parar".
const failed = computed(() => props.state === 'failed' || props.state === 'unexpected')
const canStop = computed(() => !failed.value && props.state !== 'stopping')
const detail = computed(() => {
  const { progressNote, progressUpdatedAt } = props.row
  if (props.state !== 'running' || !progressNote) return dockLabel(props.state)
  return progressUpdatedAt == null ? progressNote : `${progressNote} · ${formatActivity(progressUpdatedAt, new Date(props.now))}`
})
</script>

<template>
  <li
    data-test="worker-dock-row"
    :data-state="state"
    :data-tone="tone"
    class="flex flex-col gap-0.5 px-3 py-2"
    :title="failed && row.lastFailure ? row.lastFailure : undefined"
  >
    <div class="flex items-center gap-2">
      <span
        :aria-label="provider.name"
        :title="provider.name"
        role="img"
        class="inline-flex size-5 shrink-0 items-center justify-center rounded border border-line-strong text-[0.6875rem] font-semibold text-fg-muted"
      >{{ provider.mark }}</span>
      <DockDot :tone="tone" />
      <RouterLink
        v-if="row.sessionId"
        :to="`/sessions/${row.sessionId}`"
        data-test="worker-dock-open"
        class="min-w-0 grow truncate text-sm font-medium text-fg hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
      >{{ row.title }}</RouterLink>
      <span v-else class="min-w-0 grow truncate text-sm font-medium text-fg">{{ row.title }}</span>
      <button
        v-if="failed"
        type="button"
        data-test="worker-dock-clear"
        class="min-h-7 shrink-0 cursor-pointer rounded-md border border-line-strong bg-elevated px-2.5 text-xs font-medium text-fg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-60"
        :disabled="busy"
        @click="emit('clear')"
      >Limpar</button>
      <button
        v-else-if="canStop"
        type="button"
        data-test="worker-dock-stop"
        class="min-h-7 shrink-0 cursor-pointer rounded-md border border-line-strong bg-elevated px-2.5 text-xs font-medium text-fg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-60"
        :disabled="busy"
        @click="emit('stop')"
      >Parar</button>
    </div>
    <p data-test="worker-dock-detail" class="m-0 truncate pl-[3.25rem] text-xs text-fg-subtle">{{ detail }}</p>
    <p v-if="error" data-test="worker-dock-error" role="alert" class="m-0 pl-[3.25rem] text-xs text-diff-del-fg">{{ error }}</p>
  </li>
</template>
