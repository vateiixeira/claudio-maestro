<script setup lang="ts">
import { computed } from 'vue'
import { CONTEXT_MEMORY, CONTEXT_SOUL } from '../../bots/textsChat'

// A discreet line above a message of a bot's chat: the notes the Maestro put before the person's words ("the soul changed",
// "the memory was edited elsewhere"). The agent read them; the person only learns that they were there.
const props = defineProps<{ kind: string }>()

const TEXTS: Record<string, string> = { soul: CONTEXT_SOUL, memory: CONTEXT_MEMORY }
const text = computed(() => TEXTS[props.kind] ?? null)
</script>

<template>
  <p v-if="text" data-test="bot-context-line" :data-kind="kind" class="m-0 flex items-center gap-2 text-xs text-fg-subtle">
    <span aria-hidden="true" class="h-px w-4 shrink-0 bg-line-strong" />
    {{ text }}
  </p>
</template>
