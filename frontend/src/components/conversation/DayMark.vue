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
  <div data-test="day-mark" class="flex items-center gap-3 text-[0.8125rem] font-medium text-fg-muted">
    <span aria-hidden="true" class="h-px grow bg-line" /><time :datetime="localDay(new Date(at * 1000))">{{ label }}</time><span aria-hidden="true" class="h-px grow bg-line" />
  </div>
</template>
