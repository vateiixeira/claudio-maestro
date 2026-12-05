<script setup lang="ts">
import { computed, ref } from 'vue'
import { errorMessage, interruptSession } from '../../api/http'
import { useMinuteClock } from '../../minuteClock'
import type { Session } from '../../types/api'

// The turn is open, every tool answered, and the model has said nothing for minutes: say so, and offer the same
// "Interromper" as the composer. The app never interrupts by itself; the person decides. Not part of the history.
const props = defineProps<{ session: Pick<Session, 'session_id' | 'stalled_since'> }>()

const now = useMinuteClock()
const minutes = computed(() =>
  props.session.stalled_since == null ? 0 : Math.max(1, Math.floor((now.value / 1000 - props.session.stalled_since) / 60)),
)
const busy = ref(false)
const error = ref<string | null>(null)

async function interrupt() {
  if (busy.value) return
  busy.value = true
  error.value = null
  try {
    await interruptSession(props.session.session_id)
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div
    v-if="session.stalled_since != null"
    data-test="stalled-notice"
    role="status"
    class="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-md border border-line-strong bg-card px-3 py-2 text-xs"
  >
    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" class="shrink-0 text-warning-soft" aria-hidden="true">
      <circle cx="12" cy="12" r="9" /><path d="M10 9v6" /><path d="M14 9v6" />
    </svg>
    <span class="min-w-0 grow text-fg">Parece parada: o Claude não respondeu depois do último resultado, há {{ minutes }} min</span>
    <button
      type="button"
      data-test="stalled-interrupt"
      class="min-h-8 shrink-0 cursor-pointer rounded-md border border-line-strong bg-elevated px-2.5 font-medium text-fg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-60"
      :disabled="busy"
      @click="interrupt"
    >Interromper</button>
    <p v-if="error" data-test="stalled-error" role="alert" class="m-0 basis-full text-diff-del-fg">{{ error }}</p>
  </div>
</template>
