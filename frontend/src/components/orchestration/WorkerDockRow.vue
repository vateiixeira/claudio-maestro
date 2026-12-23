<script setup lang="ts">
import { computed } from 'vue'
import { RouterLink } from 'vue-router'
import { dockLabel, dockTone, type DockState } from '../../orchestration/dockState'
import { formatActivity } from '../../format'
import { agentIdentity } from '../../identity'
import type { DockRow } from '../../types/api'
import KindMark from '../ui/KindMark.vue'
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

const agent = computed(() => agentIdentity(props.row.agent))
const tone = computed(() => dockTone(props.state))
// A failure leaves the dock by "Limpar"; a live worker is stopped by "Parar".
const failed = computed(() => props.state === 'failed' || props.state === 'unexpected')
const canStop = computed(() => !failed.value && props.state !== 'stopping')
const detail = computed(() => {
  const { progressNote, progressUpdatedAt } = props.row
  if (props.state !== 'running' || !progressNote) return dockLabel(props.state)
  return progressUpdatedAt == null ? progressNote : `${progressNote}, ${formatActivity(progressUpdatedAt, new Date(props.now))}`
})
</script>

<template>
  <li
    data-test="worker-dock-row"
    :data-state="state"
    :data-tone="tone"
    class="flex flex-col gap-0.5 px-3.5 py-2.5"
    :title="failed && row.lastFailure ? row.lastFailure : undefined"
  >
    <div class="flex items-center gap-2">
      <DockDot :tone="tone" />
      <RouterLink
        v-if="row.sessionId"
        :to="`/sessions/${row.sessionId}`"
        data-test="worker-dock-open"
        class="min-w-0 grow truncate text-sm font-medium text-fg no-underline hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary pointer-coarse:py-2.5"
      >{{ row.title }}</RouterLink>
      <span v-else class="min-w-0 grow truncate text-sm font-medium text-fg">{{ row.title }}</span>
      <button
        v-if="failed"
        type="button"
        data-test="worker-dock-clear"
        class="inline-flex min-h-8 shrink-0 cursor-pointer items-center rounded-lg border border-line-strong bg-transparent px-3 text-[0.8125rem] font-medium text-fg hover:bg-elevated focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-60 pointer-coarse:min-h-11"
        :disabled="busy"
        @click="emit('clear')"
      >Limpar</button>
      <button
        v-else-if="canStop"
        type="button"
        data-test="worker-dock-stop"
        class="inline-flex min-h-8 shrink-0 cursor-pointer items-center rounded-lg border border-line-strong bg-transparent px-3 text-[0.8125rem] font-medium text-fg hover:bg-elevated focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-60 pointer-coarse:min-h-11"
        :disabled="busy"
        @click="emit('stop')"
      >Parar</button>
    </div>
    <p class="m-0 flex min-w-0 items-center gap-1.5 pl-[1.375rem] text-[0.8125rem] text-fg-muted">
      <KindMark :identity="agent" :size="16" /><span class="shrink-0">{{ agent.name }}</span>
      <span data-test="worker-dock-detail" class="min-w-0 truncate pl-1.5" :class="state === 'needs-you' ? 'text-secondary-soft' : failed ? 'text-diff-del-fg' : 'text-fg-subtle'">{{ detail }}</span>
    </p>
    <p v-if="error" data-test="worker-dock-error" role="alert" class="m-0 pl-[1.375rem] text-[0.8125rem] text-diff-del-fg">{{ error }}</p>
  </li>
</template>
