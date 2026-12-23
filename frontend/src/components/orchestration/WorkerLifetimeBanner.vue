<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { errorMessage } from '../../api/http'
import { useSecondClock } from '../../secondClock'
import { useOrchestrationStore } from '../../stores/orchestration'
import { useSessionsStore } from '../../stores/sessions'

// The strip on top of a worker conversation: who the coordinator is and when the worker closes by itself.
// Nothing is shown for a conversation that is not a worker, or once the worker is (being) closed.
const props = defineProps<{ sessionId: string }>()

/** The wait between the end of the work and the automatic closing, in seconds (same as the backend's). */
const GRACE_SECONDS = 120

const store = useOrchestrationStore()
const sessions = useSessionsStore()

let stopWatching: (() => void) | null = null
watch(
  () => props.sessionId,
  (id) => {
    stopWatching?.()
    stopWatching = store.watchWorker(id)
  },
  { immediate: true },
)
onBeforeUnmount(() => stopWatching?.())

const lifetime = computed(() => store.lifetimes[props.sessionId] ?? null)
const working = computed(() => {
  const state = sessions.find(props.sessionId)?.state
  return state === 'running' || state === 'connecting'
})

/**
 * `working`: it will close 2 min after it finishes (also a worker that rests with no deadline yet); `armed`:
 * it finished and the count is on; `kept`: the person keeps it open; `stays`: it stays open (the coordinator asked
 * for it, it was born open or the automatic closing is off). A worker that is closing or closed shows nothing.
 */
const strip = computed<'working' | 'armed' | 'kept' | 'stays' | null>(() => {
  const l = lifetime.value
  if (!l) return null
  const release = l.releaseState
  if (release === 'released' || release === 'requested' || release === 'release_unknown') return null
  if (release === 'retained') return l.keptOpenBy === 'user_kept' ? 'kept' : 'stays'
  if (release === null && !l.autoReleaseEnabled) return 'stays'
  return !working.value && l.autoReleaseAt != null ? 'armed' : 'working'
})

// The count only ticks while it is on screen.
const now = useSecondClock(() => strip.value === 'armed')
const remaining = computed(() => Math.max(0, Math.ceil((lifetime.value?.autoReleaseAt ?? 0) - now.value / 1000)))
const countdown = computed(() => `${Math.floor(remaining.value / 60)}:${String(remaining.value % 60).padStart(2, '0')}`)
const progress = computed(() => Math.min(100, Math.max(0, Math.round(((GRACE_SECONDS - remaining.value) / GRACE_SECONDS) * 100))))

const busy = ref(false)
const error = ref<string | null>(null)
async function keepOpen(keep: boolean) {
  const l = lifetime.value
  if (!l || busy.value) return
  busy.value = true
  error.value = null
  try {
    await store.keepOpen(props.sessionId, l.dispatchId, keep)
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    busy.value = false
  }
}

const buttonClass =
  'inline-flex min-h-8 shrink-0 cursor-pointer items-center rounded-lg border border-line-strong bg-transparent px-3 text-[0.8125rem] font-medium text-fg hover:bg-card focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-60 pointer-coarse:min-h-11'
</script>

<template>
  <section
    v-if="lifetime && strip"
    data-test="worker-lifetime-banner"
    :data-state="strip"
    aria-label="Quando esta conversa fecha"
    class="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1 border-b border-line bg-panel px-4 py-1.5 text-[0.8125rem] text-fg-muted"
  >
    <RouterLink
      v-if="lifetime.coordinatorSessionId"
      :to="{ name: 'session', params: { id: lifetime.coordinatorSessionId } }"
      data-test="worker-lifetime-coordinator"
      class="max-w-full truncate font-medium text-fg hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
    >Ajudante de {{ lifetime.coordinatorTitle || 'Conversa sem título' }}</RouterLink>
    <span v-else data-test="worker-lifetime-coordinator" class="font-medium text-fg">Ajudante</span>

    <span data-test="worker-lifetime-text" class="min-w-0 grow">
      <template v-if="strip === 'working'">Fecha 2 min depois de terminar</template>
      <template v-else-if="strip === 'armed'">Terminou, fecha em <span class="tabular-nums">{{ countdown }}</span></template>
      <template v-else-if="strip === 'kept'">Mantida aberta</template>
      <template v-else>Fica aberta</template>
    </span>

    <div
      v-if="strip === 'armed'"
      data-test="worker-lifetime-progress"
      role="progressbar"
      aria-label="Tempo até fechar"
      aria-valuemin="0"
      aria-valuemax="100"
      :aria-valuenow="progress"
      class="h-1 w-24 shrink-0 overflow-hidden rounded-full bg-card"
    >
      <div class="h-full bg-ok" :style="{ width: `${progress}%` }" />
    </div>

    <button
      v-if="strip === 'working' || strip === 'armed'"
      type="button"
      data-test="worker-lifetime-keep"
      :disabled="busy"
      :class="buttonClass"
      @click="keepOpen(true)"
    >Manter aberta</button>
    <button
      v-else-if="strip === 'kept'"
      type="button"
      data-test="worker-lifetime-allow"
      :disabled="busy"
      :class="buttonClass"
      @click="keepOpen(false)"
    >Permitir fechar sozinha</button>
    <p v-if="error" data-test="worker-lifetime-error" role="alert" class="m-0 w-full text-diff-del-fg">{{ error }}</p>
  </section>
</template>
