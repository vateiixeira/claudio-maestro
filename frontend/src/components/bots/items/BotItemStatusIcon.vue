<script setup lang="ts">
import { computed } from 'vue'
import {
  ITEM_STATUS_CANCELED, ITEM_STATUS_DONE, ITEM_STATUS_NEEDS_YOU, ITEM_STATUS_PLANNED, ITEM_STATUS_WAITING, ITEM_STATUS_WORKING,
} from '../../../bots/textsItems'
import type { BotItemStatus } from '../../../types/api'

// The glyph of an item's status, one shape per status so it never depends on the color alone (the Orca's, in SVG):
// Planned a dashed ring, In progress a ring with its right half filled (still, so a list of open items does not spin),
// Waiting a ring with its lower half filled, Needs you the fermata of the app (amber: it waits on the person; grey once the
// item went stale), Done a ring with a check, Canceled a ring with a slash. Green is the work running and done; grey is
// everything that waits on something else.
const props = withDefaults(defineProps<{ status: BotItemStatus; size?: number; stale?: boolean }>(), { size: 10, stale: false })

const NAMES: Record<BotItemStatus, string> = {
  planned: ITEM_STATUS_PLANNED,
  in_progress: ITEM_STATUS_WORKING,
  waiting: ITEM_STATUS_WAITING,
  needs_you: ITEM_STATUS_NEEDS_YOU,
  done: ITEM_STATUS_DONE,
  canceled: ITEM_STATUS_CANCELED,
}

const name = computed(() => NAMES[props.status])
const color = computed(() => {
  switch (props.status) {
    case 'needs_you': return props.stale ? 'text-fg-subtle' : 'text-secondary'
    case 'in_progress':
    case 'done': return 'text-ok'
    default: return 'text-fg-subtle'
  }
})
</script>

<template>
  <!-- One 24 box and a 4.8 stroke: at 10 px that is the 2 px line of the Orca, the same on every glyph. -->
  <svg
    role="img"
    :aria-label="name"
    :width="size"
    :height="size"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    stroke-width="4.8"
    stroke-linecap="round"
    stroke-linejoin="round"
    class="shrink-0 overflow-visible"
    :class="color"
    :data-status="status"
  >
    <template v-if="status === 'needs_you'">
      <path d="M2 18.5a10 10 0 0 1 20 0" stroke-width="4" /><circle cx="12" cy="17" r="3.6" fill="currentColor" stroke="none" />
    </template>
    <template v-else-if="status === 'planned'">
      <circle cx="12" cy="12" r="10" stroke-dasharray="4.4 4.4" stroke-linecap="butt" />
    </template>
    <template v-else-if="status === 'in_progress'">
      <circle cx="12" cy="12" r="10" />
      <path d="M12 4.4a7.6 7.6 0 0 1 0 15.2z" fill="currentColor" stroke="none" />
    </template>
    <template v-else-if="status === 'waiting'">
      <circle cx="12" cy="12" r="10" />
      <path d="M4.4 12a7.6 7.6 0 0 0 15.2 0z" fill="currentColor" stroke="none" />
    </template>
    <template v-else-if="status === 'done'">
      <circle cx="12" cy="12" r="10" />
      <path d="m8 12.4 2.8 2.8L16 9.6" />
    </template>
    <template v-else>
      <circle cx="12" cy="12" r="10" />
      <path d="M9 15l6-6" />
    </template>
  </svg>
</template>
