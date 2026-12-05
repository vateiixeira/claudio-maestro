<script setup lang="ts">
import { computed } from 'vue'
import type { Session } from '../types/api'

// Crons of the session (CronCreate, ScheduleWakeup, /loop) that will wake it: they keep it from being closed for
// idleness, so the lists say so. Never changes the state shown. `compact`: the clock only (sidebar).
const props = defineProps<{ session: Pick<Session, 'crons' | 'cron_hint'>; compact?: boolean }>()

const PROMPT_HINT = 80
const clip = (text: string) => (text.length > PROMPT_HINT ? `${text.slice(0, PROMPT_HINT)}…` : text)

const count = computed(() => props.session.crons?.length ?? 0)
const shown = computed(() => count.value > 0 || props.session.cron_hint === true)
const text = computed(() => (count.value === 0 ? 'agendamento' : `${count.value} ${count.value === 1 ? 'agendamento' : 'agendamentos'}`))
const label = computed(() => (count.value === 0 ? 'Tem agendamento' : text.value))
const hint = computed(() =>
  count.value === 0
    ? 'Agendamento criado nesta sessão'
    : props.session.crons!.map((cron) => `${cron.schedule} · ${clip(cron.prompt)}`).join('\n'),
)
</script>

<template>
  <span
    v-if="shown"
    data-test="cron-badge"
    :role="compact ? 'img' : undefined"
    :title="hint"
    :aria-label="label"
    class="flex shrink-0 items-center gap-1 text-fg-muted"
    :class="compact ? '' : 'rounded-full border border-line-strong px-1.5 font-mono text-[0.6875rem]'"
  >
    <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
      <circle cx="12" cy="13" r="8" /><path d="M12 9v4l2.5 2.5" /><path d="M5 3 2 6" /><path d="m22 6-3-3" />
    </svg>
    <span v-if="!compact">{{ text }}</span>
  </span>
</template>
