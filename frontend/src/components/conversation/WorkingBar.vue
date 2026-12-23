<script setup lang="ts">
import { computed } from 'vue'
import IconFermata from '../icons/IconFermata.vue'
import IconPendulum from '../icons/IconPendulum.vue'
import BotAvatar from '../bots/BotAvatar.vue'
import KindMark from '../ui/KindMark.vue'
import { tokensLabel } from '../../conversation/liveTurn'
import { formatRunningTime } from '../../format'
import type { Identity } from '../../identity'
import { useSecondClock } from '../../secondClock'
import type { Bot } from '../../types/api'

// Who is working, on what and for how long, right above the field, beside "Parar" (the composer draws that button).
// While the agent waits for the person the pendulum gives way to the fermata, and the bar leads to the request.
const props = defineProps<{
  agent: Pick<Identity, 'emoji' | 'name' | 'color'>
  /** In the chat of a bot, its face takes the place of the agent's. */
  bot?: Pick<Bot, 'mascot' | 'color' | 'name'> | null
  activity: string
  /** The command that runs, when the activity has a description. */
  detail?: string
  /** When the turn began (Unix seconds); null when unknown. */
  startedAt: number | null
  tokens?: number
  waiting?: boolean
}>()
defineEmits<{ request: [] }>()

const now = useSecondClock(true)
const meta = computed(() => {
  const parts: string[] = []
  if (props.startedAt != null) parts.push(formatRunningTime(now.value / 1000 - props.startedAt))
  const tokens = tokensLabel(props.tokens)
  if (tokens) parts.push(tokens)
  return parts.join(', ')
})
</script>

<template>
  <div data-test="turn-live" class="flex min-w-0 grow items-center gap-2.5">
    <IconFermata v-if="waiting" :size="18" class="shrink-0 text-secondary" />
    <IconPendulum v-else :size="18" class="shrink-0 text-ok" />
    <div class="flex min-w-0 grow flex-col">
      <p class="m-0 flex min-w-0 items-center gap-2 text-sm">
        <BotAvatar v-if="bot" :bot="bot" :size="20" decorative /><KindMark v-else :identity="agent" :size="18" /><span class="shrink-0 font-semibold">{{ agent.name }}</span>
        <button v-if="waiting" type="button" data-test="turn-live-request" class="min-w-0 cursor-pointer truncate border-0 bg-transparent p-0 text-left font-medium text-secondary-soft underline decoration-secondary/40 underline-offset-4 hover:decoration-secondary focus-visible:outline-2 focus-visible:outline-primary" @click="$emit('request')"><span data-test="turn-live-activity">{{ activity }}</span></button>
        <span v-else data-test="turn-live-activity" class="min-w-0 truncate text-ok-soft">{{ activity }}</span>
      </p>
      <p v-if="detail || meta" class="m-0 flex min-w-0 items-baseline gap-3 text-xs text-fg-subtle">
        <span v-if="meta" data-test="turn-live-meta" class="shrink-0 tabular-nums">{{ meta }}</span>
        <span v-if="detail" data-test="turn-live-detail" class="min-w-0 truncate font-mono">{{ detail }}</span>
      </p>
    </div>
  </div>
</template>
