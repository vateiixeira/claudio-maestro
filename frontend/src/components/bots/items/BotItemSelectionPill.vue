<script setup lang="ts">
import { computed } from 'vue'
import { fill } from '../../../bots/texts'
import { ITEMS_SELECTION_CLEAR, ITEMS_SELECTION_COUNT_ONE, ITEMS_SELECTION_COUNT_OTHER, ITEMS_SELECTION_MOVE_TO } from '../../../bots/textsItems'
import type { BotItemStatus } from '../../../types/api'
import BotItemSnoozeMenu from './BotItemSnoozeMenu.vue'
import BotItemStatusMenu from './BotItemStatusMenu.vue'

// The bar that floats at the bottom of the board while rows are checked: how many, "Mover para" (the status menu; Waiting asks for
// its note in the board), "Adiar" and "Limpar seleção". It only says what the person chose; the writes are the board's.
const props = defineProps<{
  count: number
  /** The status all the selected items share, or `null` when they differ. */
  current: BotItemStatus | null
  /** When all of them wake at the same moment (ms); `null` otherwise. */
  snoozedUntil: number | null
}>()
const emit = defineEmits<{ move: [status: BotItemStatus]; snooze: [at: number | null]; clear: [] }>()

const text = computed(() => fill(props.count === 1 ? ITEMS_SELECTION_COUNT_ONE : ITEMS_SELECTION_COUNT_OTHER, { count: props.count }))
</script>

<template>
  <div
    role="group"
    :aria-label="text"
    data-test="selection-pill"
    class="sticky bottom-3 z-20 flex items-center gap-1 self-center rounded-full border border-line-strong bg-card px-3 py-1 shadow-lg"
  >
    <span data-test="selection-count" class="pr-1 text-sm font-medium text-fg tabular-nums">{{ text }}</span>
    <BotItemStatusMenu data-test="selection-move" class="px-2 text-sm text-fg" :current="current" :count="count" @pick="emit('move', $event)">
      <template #trigger>{{ ITEMS_SELECTION_MOVE_TO }}</template>
    </BotItemStatusMenu>
    <BotItemSnoozeMenu data-test="selection-snooze" :snoozed-until="snoozedUntil" @snooze="emit('snooze', $event)" @unsnooze="emit('snooze', null)" />
    <button
      type="button"
      data-test="selection-clear"
      class="cursor-pointer rounded-md border-0 bg-transparent px-2 py-1 text-sm text-fg-muted hover:bg-elevated hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
      @click="emit('clear')"
    >{{ ITEMS_SELECTION_CLEAR }}</button>
  </div>
</template>
