<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { RouterLink } from 'vue-router'
import { fill } from '../../../bots/texts'
import { suggestionsRevealRoute } from '../../../bots/suggestionLink'
import { COUNT_LABEL, COUNT_LABEL_ONE } from '../../../bots/textsSuggestions'
import { useBotRoutinesStore } from '../../../stores/botRoutines'

// How many Suggestions are new for a bot, on its row of the sidebar: a bulb and the number, until the person opens them. The click
// goes to the bot's page and asks it to show its Suggestions.
const props = defineProps<{ botId: string }>()

const store = useBotRoutinesStore()
const count = computed(() => store.unseen[props.botId] ?? 0)
const label = computed(() => (count.value === 1 ? COUNT_LABEL_ONE : fill(COUNT_LABEL, { count: count.value })))

onMounted(() => {
  // One reading per app: every row of the sidebar asks, the first one reads. `bots.changed` keeps it up to date after that.
  if (asked.has(store)) return
  asked.add(store)
  void store.loadUnseen()
})
</script>

<script lang="ts">
const asked = new WeakSet<object>()
</script>

<template>
  <RouterLink
    v-if="count > 0"
    :to="suggestionsRevealRoute(botId)"
    data-test="suggestions-count"
    :aria-label="label"
    :title="label"
    class="flex h-6 shrink-0 items-center gap-0.5 rounded-md px-1 text-xs font-medium text-primary-soft no-underline tabular-nums hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
  >
    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
      <path d="M15 14c.2-1 .7-1.7 1.5-2.5 1-.9 1.5-2.2 1.5-3.5A6 6 0 0 0 6 8c0 1 .2 2.2 1.5 3.5.7.7 1.3 1.5 1.5 2.5" /><path d="M9 18h6" /><path d="M10 22h4" />
    </svg>
    <span>{{ count }}</span>
  </RouterLink>
</template>
