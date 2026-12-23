<script setup lang="ts">
import { computed } from 'vue'
import IconAlert from './icons/IconAlert.vue'
import IconFermata from './icons/IconFermata.vue'
import IconPendulum from './icons/IconPendulum.vue'
import IconRest from './icons/IconRest.vue'
import type { DisplayState } from '../types/api'

// Each state has a shape of its own, so nothing rests on color alone: the arm of a metronome swinging while it works, the
// same arm still when only the background goes on, a fermata when it waits for you, a check when finished.
// `quiet` is a conversation that only answered, nothing asked and nothing new: a rest, never the fermata. It says nothing of
// what runs, which always swings. `none` is the sign of a count of zero: the arm stops, the fermata loses its dot.
// `failed` is a conversation that stopped with an error and calls nobody (a round of an automation): the red alert.
const props = withDefaults(defineProps<{ display: DisplayState; size?: number; quiet?: boolean; none?: boolean; failed?: boolean }>(), { size: 12, quiet: false, none: false, failed: false })
const shape = computed(() => {
  if (props.display === 'running') return 'pendulum'
  if (props.display === 'background') return 'background'
  if (props.display === 'waiting' && props.failed) return 'error'
  if (props.display === 'waiting') return props.quiet ? 'rest' : props.none ? 'fermata-none' : 'fermata'
  return 'check'
})
const tone = computed(() => {
  if (props.display === 'running') return props.none ? 'text-fg-subtle' : 'text-ok'
  if (props.display === 'background') return 'text-ok'
  if (props.display === 'waiting' && props.failed) return 'text-diff-del-fg'
  if (props.display === 'waiting') return props.quiet || props.none ? 'text-fg-subtle' : 'text-secondary'
  return 'text-fg-muted'
})
</script>

<template>
  <span
    class="flex shrink-0 items-center justify-center"
    :class="tone"
    :style="{ width: `${size}px` }"
    :data-shape="shape"
    :data-quiet="display === 'running' && none ? 'true' : undefined"
    aria-hidden="true"
  >
    <IconPendulum v-if="display === 'running' || display === 'background'" :size="size" :still="display === 'background' || none" />
    <IconAlert v-else-if="display === 'waiting' && failed" :size="size" />
    <IconRest v-else-if="display === 'waiting' && quiet" :size="size" />
    <IconFermata v-else-if="display === 'waiting'" :size="size" :open="none" />
    <svg v-else :width="size" :height="size" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5 10 17 19 7" /></svg>
  </span>
</template>
