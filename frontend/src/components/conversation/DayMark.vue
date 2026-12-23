<script setup lang="ts">
import { computed } from 'vue'
import { dayLabel } from '../../conversation/dayMarks'
import { localDay } from '../../deliveries'
import { useMinuteClock } from '../../minuteClock'

/** The day a stretch of a long-lived chat is from, as in a messenger. `at` in Unix seconds. */
const props = defineProps<{ at: number }>()
const now = useMinuteClock()
const label = computed(() => dayLabel(props.at, now.value))
</script>

<template>
  <div data-test="day-mark" class="flex justify-center">
    <time :datetime="localDay(new Date(at * 1000))" class="rounded-full border border-line bg-card px-3 py-0.5 text-xs font-medium text-fg-muted">{{ label }}</time>
  </div>
</template>
