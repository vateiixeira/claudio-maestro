<script setup lang="ts">
import { computed } from 'vue'
import { fill } from '../../../bots/texts'
import { formatSnoozeTime } from '../../../bots/itemSnooze'
import {
  ITEM_ROW_CANCEL, ITEM_ROW_DONE, ITEM_ROW_SELECT, ITEM_ROW_STALE, ITEM_ROW_UNSEEN, ITEM_STATUS_CANCELED, ITEM_STATUS_DONE,
  ITEM_STATUS_NEEDS_YOU, ITEM_STATUS_PLANNED, ITEM_STATUS_WAITING, ITEM_STATUS_WORKING, ITEM_ROW_WAITS_FOR, SNOOZE_ROW_UNTIL,
} from '../../../bots/textsItems'
import { formatElapsedShort } from '../../../format'
import type { BotItem, BotItemStatus } from '../../../types/api'
import BotItemSnoozeMenu from './BotItemSnoozeMenu.vue'
import BotItemStatusIcon from './BotItemStatusIcon.vue'

// One row of the board. First line: the title, the dot of what is new, the dot of a stale item and the age of the last activity
// (or "até …" while snoozed). Second line: `#N` and what the item says about its state, the question it makes or what it waits
// for. The glyph of the status is a check box on hover, on focus and while a selection is on (on touch, a tap on it selects).
// Only on open items: Done, Snooze and Cancel, on hover or focus; on touch Done and Snooze are always there, and Cancel is in the
// page of the item. The row is a button (Enter opens; the arrows move between rows, which the board handles through
// `data-item-row`); the buttons of the row sit beside it, never inside it.
const props = defineProps<{
  item: BotItem
  /** Something of someone else is newer than what the person had seen. */
  unseen: boolean
  /** The row is in the Stale group. */
  stale: boolean
  selected: boolean
  /** A selection is on (some row is checked): every row shows its box. */
  selecting: boolean
  /** The clock, in ms, for the age. */
  now: number
}>()
const emit = defineEmits<{
  open: []
  select: [shift: boolean]
  done: []
  cancel: []
  snooze: [at: number | null]
}>()

const NAMES: Record<BotItemStatus, string> = {
  planned: ITEM_STATUS_PLANNED,
  in_progress: ITEM_STATUS_WORKING,
  waiting: ITEM_STATUS_WAITING,
  needs_you: ITEM_STATUS_NEEDS_YOU,
  done: ITEM_STATUS_DONE,
  canceled: ITEM_STATUS_CANCELED,
}

const isOpen = computed(() => props.item.status !== 'done' && props.item.status !== 'canceled')
const boxShown = computed(() => props.selecting || props.selected)
const age = computed(() => {
  if (props.item.snoozed && props.item.snoozedUntil !== null) {
    return fill(SNOOZE_ROW_UNTIL, { when: formatSnoozeTime(props.item.snoozedUntil, props.now) })
  }
  return formatElapsedShort(props.item.lastActivityAt / 1000, props.now)
})
const since = computed(() => new Date(props.item.lastActivityAt).toLocaleString('pt-BR', { dateStyle: 'medium', timeStyle: 'short' }))
/** What the state is about: the question to the person or what the item waits for. */
const detail = computed(() => {
  const { status, question, wait } = props.item
  if (status === 'needs_you') return question?.gist ?? ''
  if (status === 'waiting' && wait) return fill(ITEM_ROW_WAITS_FOR, { what: wait.text })
  return ''
})

const ACTION = 'inline-flex size-7 cursor-pointer items-center justify-center rounded-md border-0 bg-transparent p-0 text-fg-subtle hover:bg-elevated hover:text-fg focus-visible:outline-2 focus-visible:outline-primary pointer-coarse:size-11'
</script>

<template>
  <li
    data-test="item-row"
    :data-uid="item.uid"
    class="group/row flex items-center gap-1 border-b border-line px-1 last:border-b-0 hover:bg-panel focus-within:bg-panel"
    :class="selected ? 'bg-card' : ''"
  >
    <span class="relative flex size-6 shrink-0 items-center justify-center self-start mt-1.5 pointer-coarse:size-9 pointer-coarse:mt-1">
      <span :class="boxShown ? 'hidden' : 'group-hover/row:hidden group-focus-within/row:hidden pointer-coarse:flex'" class="flex">
        <BotItemStatusIcon :status="item.status" :size="15" :stale="stale" />
      </span>
      <button
        type="button"
        role="checkbox"
        data-test="item-select"
        :aria-checked="selected ? 'true' : 'false'"
        :aria-label="fill(ITEM_ROW_SELECT, { title: item.title })"
        class="size-6 cursor-pointer items-center justify-center rounded-md border-0 bg-transparent p-0 text-fg-muted hover:text-fg focus-visible:outline-2 focus-visible:outline-primary pointer-coarse:absolute pointer-coarse:inset-0 pointer-coarse:size-9"
        :class="boxShown ? 'flex' : 'hidden group-hover/row:flex group-focus-within/row:flex pointer-coarse:flex pointer-coarse:opacity-0'"
        @click="emit('select', $event.shiftKey)"
      >
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <rect x="3.5" y="3.5" width="17" height="17" rx="4" :fill="selected ? 'currentColor' : 'none'" />
          <path v-if="selected" d="m8 12.5 3 3 5-6" stroke="var(--color-bg)" />
        </svg>
      </button>
    </span>

    <button
      type="button"
      data-test="item-open"
      data-item-row
      class="flex min-w-0 grow cursor-pointer flex-col gap-0.5 rounded-md border-0 bg-transparent px-1 py-2 text-left focus-visible:outline-2 focus-visible:outline-primary pointer-coarse:py-2.5"
      @click="emit('open')"
    >
      <span class="flex w-full min-w-0 items-center gap-2">
        <span class="sr-only">{{ NAMES[item.status] }}</span>
        <span data-test="item-title" :title="item.title" class="min-w-0 truncate text-sm font-medium" :class="isOpen ? 'text-fg' : 'text-fg-muted'">{{ item.title }}</span>
        <span v-if="unseen" data-test="item-unseen" role="img" :aria-label="ITEM_ROW_UNSEEN" :title="ITEM_ROW_UNSEEN" class="size-1.5 shrink-0 rounded-full bg-info" />
        <span v-if="stale" data-test="item-stale" role="img" :aria-label="ITEM_ROW_STALE" :title="ITEM_ROW_STALE" class="size-1.5 shrink-0 rounded-full bg-fg-subtle" />
        <span data-test="item-age" :title="since" class="ml-auto shrink-0 pl-1 text-xs text-fg-subtle tabular-nums">{{ age }}</span>
      </span>
      <span class="flex w-full min-w-0 items-baseline gap-2 text-xs text-fg-subtle">
        <span data-test="item-number" class="shrink-0 tabular-nums">#{{ item.number }}</span>
        <span v-if="detail" data-test="item-detail" :title="detail" class="min-w-0 truncate" :class="item.status === 'needs_you' ? 'text-fg-muted' : ''">{{ detail }}</span>
      </span>
    </button>

    <span v-if="isOpen" class="hidden shrink-0 items-center group-hover/row:flex group-focus-within/row:flex pointer-coarse:flex">
      <button type="button" data-test="item-done" :aria-label="ITEM_ROW_DONE" :title="ITEM_ROW_DONE" :class="ACTION" @click="emit('done')">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="m8 12.5 3 3 5-6" /></svg>
      </button>
      <BotItemSnoozeMenu data-test="item-snooze" :class="ACTION" :snoozed-until="item.snoozed ? item.snoozedUntil : null" @snooze="emit('snooze', $event)" @unsnooze="emit('snooze', null)" />
      <button type="button" data-test="item-cancel" :aria-label="ITEM_ROW_CANCEL" :title="ITEM_ROW_CANCEL" class="pointer-coarse:hidden" :class="ACTION" @click="emit('cancel')">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18" /></svg>
      </button>
    </span>
  </li>
</template>
