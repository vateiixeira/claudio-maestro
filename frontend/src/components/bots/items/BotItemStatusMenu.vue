<script setup lang="ts">
import { computed, ref, useId } from 'vue'
import { fill } from '../../../bots/texts'
import {
  ITEM_STATUS_CANCELED, ITEM_STATUS_DONE, ITEM_STATUS_NEEDS_YOU, ITEM_STATUS_PLANNED, ITEM_STATUS_WAITING, ITEM_STATUS_WORKING,
  ITEM_WAIT_MENU, ITEMS_SELECTION_MOVE_COUNT_ONE, ITEMS_SELECTION_MOVE_COUNT_OTHER, ITEMS_SELECTION_MOVE_TO,
} from '../../../bots/textsItems'
import type { BotItemStatus } from '../../../types/api'
import BotItemMenu, { type BotItemMenuEntry } from './BotItemMenu.vue'
import BotItemStatusIcon from './BotItemStatusIcon.vue'

// "Mover para": the six statuses, from any status (a closed item is reopened). The menu only says which one the person picked:
// Waiting asks what it waits on first (`BotItemWaitDialog`), and the move itself is `useItemActions().move`. The button is the
// caller's (the status chip of the header, "Mover para" of the selection bar, the glyph of a row) through the slot `trigger`;
// without it the button shows the glyph of `current`.
const props = defineProps<{
  /** The status of the item, or of the items when they all share one; `null` when they differ (no entry is checked). */
  current: BotItemStatus | null
  /** How many items the move is for; the title says so. */
  count: number
}>()
defineEmits<{ pick: [status: BotItemStatus] }>()

const NAMES: Record<BotItemStatus, string> = {
  planned: ITEM_STATUS_PLANNED,
  in_progress: ITEM_STATUS_WORKING,
  waiting: ITEM_WAIT_MENU,
  needs_you: ITEM_STATUS_NEEDS_YOU,
  done: ITEM_STATUS_DONE,
  canceled: ITEM_STATUS_CANCELED,
}
// What the status is called outside the menu (the entry of Waiting ends in an ellipsis because it asks a question).
const STATUS_NAME: Record<BotItemStatus, string> = { ...NAMES, waiting: ITEM_STATUS_WAITING }
const ORDER: BotItemStatus[] = ['planned', 'in_progress', 'waiting', 'needs_you', 'done', 'canceled']

const entries = computed<BotItemMenuEntry[]>(() => ORDER.map((status) => ({
  id: status,
  label: NAMES[status],
  checked: status === props.current,
  // Moving to the status it already has does nothing, except Waiting: again edits what it waits on.
  disabled: status === props.current && status !== 'waiting',
})))
const title = computed(() => fill(props.count === 1 ? ITEMS_SELECTION_MOVE_COUNT_ONE : ITEMS_SELECTION_MOVE_COUNT_OTHER, { count: props.count }))

// Without a trigger of the caller the button is named "Mover para" and described by the current status, which a name of its own
// would hide; the glyph inside the button is the one that says it, and a screen reader needs the words.
const statusId = useId()

const menu = ref<InstanceType<typeof BotItemMenu> | null>(null)
defineExpose({
  open: () => menu.value?.open(),
  close: () => menu.value?.close(),
})
</script>

<template>
  <BotItemMenu
    ref="menu"
    :label="ITEMS_SELECTION_MOVE_TO"
    :title="title"
    :entries="entries"
    kind="radio"
    :aria-describedby="!$slots.trigger && current ? statusId : undefined"
    @select="$emit('pick', $event as BotItemStatus)"
  >
    <template v-if="$slots.trigger" #trigger><slot name="trigger" /></template>
    <template v-else #trigger-icon>
      <template v-if="current">
        <BotItemStatusIcon :status="current" aria-hidden="true" />
        <span :id="statusId" class="sr-only">{{ STATUS_NAME[current] }}</span>
      </template>
      <template v-else>{{ ITEMS_SELECTION_MOVE_TO }}</template>
    </template>
    <template #icon="{ entry }"><BotItemStatusIcon :status="entry.id as BotItemStatus" /></template>
  </BotItemMenu>
</template>
