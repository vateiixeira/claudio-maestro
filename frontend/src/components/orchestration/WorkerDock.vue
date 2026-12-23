<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { ApiError } from '../../api/http'
import { useMinuteClock } from '../../minuteClock'
import { dockPill, dockState, type DockState } from '../../orchestration/dockState'
import { useOrchestrationStore } from '../../stores/orchestration'
import { useSessionsStore } from '../../stores/sessions'
import DockDot from './DockDot.vue'
import WorkerDockRow from './WorkerDockRow.vue'

// The workers a coordinator conversation started: a pill above the composer that opens a list. Nothing is shown
// while there is no worker (or the conversation has no dock).
const props = defineProps<{ sessionId: string }>()

const store = useOrchestrationStore()
const sessions = useSessionsStore()
const now = useMinuteClock()

let stopWatching: (() => void) | null = null
watch(
  () => props.sessionId,
  (id) => {
    stopWatching?.()
    stopWatching = store.watch(id)
  },
  { immediate: true },
)
onBeforeUnmount(() => stopWatching?.())

// A stop or a clear in flight, by Dispatch; the error of the last try, by Dispatch.
const busy = reactive(new Set<string>())
const stopping = reactive(new Set<string>())
const errors = reactive<Record<string, string>>({})
const listError = ref<string | null>(null)

const rows = computed(() => store.docks[props.sessionId]?.rows ?? [])
const entries = computed(() =>
  rows.value.map((row) => {
    const session = row.sessionId ? sessions.find(row.sessionId) : undefined
    // A stop the person asked for shows at once, before the backend says so.
    const state: DockState = stopping.has(row.dispatchId) ? 'stopping' : dockState(row, session, now.value)
    return { row, state }
  }),
)
const pill = computed(() => dockPill(entries.value.map((entry) => entry.state)))
const hasFailure = computed(() => entries.value.some((entry) => entry.state === 'failed' || entry.state === 'unexpected'))

const open = ref(false)
const root = ref<HTMLElement | null>(null)
const trigger = ref<HTMLButtonElement | null>(null)

function onOutside(event: Event) {
  if (!root.value?.contains(event.target as Node)) open.value = false
}
function onKey(event: KeyboardEvent) {
  if (event.key !== 'Escape' || event.defaultPrevented) return
  event.preventDefault()
  open.value = false
  trigger.value?.focus()
}
function listen(on: boolean) {
  if (on) {
    document.addEventListener('pointerdown', onOutside)
    // Capture, so a drawer around the conversation sees an Esc that this list already used.
    window.addEventListener('keydown', onKey, true)
  } else {
    document.removeEventListener('pointerdown', onOutside)
    window.removeEventListener('keydown', onKey, true)
  }
}
watch(open, listen)
onBeforeUnmount(() => listen(false))
// The last worker left: the list has nothing to show.
watch(() => rows.value.length, (length) => { if (length === 0) open.value = false })

async function stop(dispatchId: string) {
  if (busy.has(dispatchId)) return
  busy.add(dispatchId)
  stopping.add(dispatchId)
  delete errors[dispatchId]
  try {
    await store.stop(props.sessionId, dispatchId)
  } catch (e) {
    errors[dispatchId] = e instanceof ApiError && e.status === 409 ? 'Já parado' : 'Não dá para parar agora'
  } finally {
    stopping.delete(dispatchId)
    busy.delete(dispatchId)
  }
}

async function clear(dispatchId: string) {
  if (busy.has(dispatchId)) return
  busy.add(dispatchId)
  delete errors[dispatchId]
  try {
    await store.clear(props.sessionId, dispatchId)
  } catch {
    errors[dispatchId] = 'Não deu para limpar'
  } finally {
    busy.delete(dispatchId)
  }
}

const clearingAll = ref(false)
async function clearFailed() {
  if (clearingAll.value) return
  clearingAll.value = true
  listError.value = null
  try {
    await store.clearFailed(props.sessionId)
  } catch {
    listError.value = 'Não deu para limpar as falhas'
  } finally {
    clearingAll.value = false
  }
}
</script>

<template>
  <div v-if="rows.length" ref="root" data-test="worker-dock" class="relative">
    <button
      ref="trigger"
      type="button"
      data-test="worker-dock-pill"
      :data-tone="pill.tone"
      aria-haspopup="true"
      aria-controls="worker-dock-list"
      :aria-expanded="open"
      class="inline-flex min-h-8 cursor-pointer items-center gap-2 rounded-lg border border-line-strong bg-card px-3 text-[0.8125rem] pointer-coarse:min-h-11 font-medium text-fg hover:bg-elevated focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary aria-expanded:bg-elevated"
      @click="open = !open"
    >
      <DockDot :tone="pill.tone" />
      <span>{{ pill.text }}</span>
      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" class="text-fg-subtle transition-transform" :class="open ? '' : 'rotate-180'" aria-hidden="true"><path d="m6 9 6 6 6-6" /></svg>
    </button>
    <div
      v-if="open"
      id="worker-dock-list"
      data-test="worker-dock-list"
      role="region"
      aria-label="Ajudantes"
      class="absolute bottom-full left-0 z-30 mb-2 flex max-h-[50vh] w-full flex-col overflow-y-auto rounded-lg border border-line-strong bg-card shadow-lg"
    >
      <div class="flex items-center justify-between gap-2 border-b border-line px-3.5 py-2">
        <h2 class="m-0 text-sm font-semibold text-fg">Ajudantes</h2>
        <button
          v-if="hasFailure"
          type="button"
          data-test="worker-dock-clear-failed"
          class="inline-flex min-h-8 shrink-0 cursor-pointer items-center rounded-lg border border-line-strong bg-transparent px-3 text-[0.8125rem] font-medium text-fg hover:bg-elevated focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-60 pointer-coarse:min-h-11"
          :disabled="clearingAll"
          @click="clearFailed"
        >Limpar falhas</button>
      </div>
      <p v-if="listError" data-test="worker-dock-list-error" role="alert" class="m-0 px-3.5 pt-2 text-[0.8125rem] text-diff-del-fg">{{ listError }}</p>
      <ul class="m-0 flex list-none flex-col divide-y divide-line p-0">
        <WorkerDockRow
          v-for="entry in entries"
          :key="entry.row.dispatchId"
          :row="entry.row"
          :state="entry.state"
          :busy="busy.has(entry.row.dispatchId)"
          :error="errors[entry.row.dispatchId] ?? null"
          :now="now"
          @stop="stop(entry.row.dispatchId)"
          @clear="clear(entry.row.dispatchId)"
        />
      </ul>
    </div>
  </div>
</template>
