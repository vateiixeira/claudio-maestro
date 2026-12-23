<script setup lang="ts">
import { computed } from 'vue'
import { dayLabel } from '../../conversation/dayMarks'
import { localDay } from '../../deliveries'
import { useMinuteClock } from '../../minuteClock'

/** The day a stretch of the conversation is from, as in a messenger. `at` in Unix seconds. */
const props = defineProps<{ at: number }>()
const now = useMinuteClock()
const label = computed(() => dayLabel(props.at, now.value))
</script>

<template>
  <div data-test="day-mark" class="flex justify-center text-xs font-medium text-fg-muted">
    <time :datetime="localDay(new Date(at * 1000))" class="rounded-full bg-card px-3 py-1">{{ label }}</time>
  </div>
</template>
