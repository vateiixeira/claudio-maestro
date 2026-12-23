<script setup lang="ts">
import { computed, ref, useId } from 'vue'
import { fill } from '../../bots/texts'
import { CANCEL, WAIT_NO_DEADLINE, WAIT_UNTIL } from '../../automations/texts'
import { WAIT_CANCEL_NAMED } from '../../automations/textsPanel'
import { formatWaitTime } from '../../automations/when'
import { useAutomationsStore } from '../../stores/automations'
import type { Automation } from '../../types/automations'

// A wait in the "Automações" group (RA U 2.10): an hourglass, the name, no time at the end (the deadline is in the `title`) and one
// action, "Cancelar", which deletes the wait with no question: it only waits, nothing is lost.
const props = defineProps<{ automation: Automation; now: number }>()

const store = useAutomationsStore()
const busy = ref(false)
const descriptionId = useId()

const deadline = computed(() => {
  const by = props.automation.once?.by
  return by === undefined ? WAIT_NO_DEADLINE : fill(WAIT_UNTIL, { time: formatWaitTime(by, props.now) })
})

async function cancel(): Promise<void> {
  if (busy.value) return
  busy.value = true
  try {
    await store.remove(props.automation.id)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <li
    data-test="wait-row"
    :data-id="automation.id"
    :title="deadline"
    class="group relative flex min-h-8 items-center gap-2 rounded-md px-1.5 text-sm pointer-coarse:min-h-11 hover:bg-card focus-within:bg-card"
  >
    <span data-test="automation-icon" data-icon="wait" class="flex size-4 shrink-0 items-center justify-center text-fg-subtle" aria-hidden="true">
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 22h14M5 2h14M17 22v-4.172a2 2 0 0 0-.586-1.414L12 12l-4.414 4.414A2 2 0 0 0 7 17.828V22M7 2v4.172a2 2 0 0 0 .586 1.414L12 12l4.414-4.414A2 2 0 0 0 17 6.172V2" /></svg>
    </span>
    <span data-test="wait-name" class="min-w-0 grow truncate text-fg">{{ automation.name }}</span>
    <span :id="descriptionId" data-test="wait-description" class="sr-only">{{ deadline }}</span>
    <button
      type="button"
      data-test="wait-cancel"
      :disabled="busy"
      :aria-label="fill(WAIT_CANCEL_NAMED, { name: automation.name })"
      :aria-describedby="descriptionId"
      class="absolute top-1/2 right-1 -translate-y-1/2 cursor-pointer rounded-md border-0 bg-card px-2 py-0.5 text-[0.8125rem] text-fg-muted opacity-0 pointer-coarse:static pointer-coarse:h-11 pointer-coarse:translate-y-0 pointer-coarse:opacity-100 group-hover:opacity-100 group-focus-within:opacity-100 hover:bg-elevated hover:text-fg focus-visible:opacity-100 focus-visible:outline-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-50"
      @click="cancel"
    >{{ CANCEL }}</button>
  </li>
</template>
