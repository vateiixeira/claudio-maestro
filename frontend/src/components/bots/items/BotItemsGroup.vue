<script setup lang="ts">
import { computed, ref, useId, watch } from 'vue'
import { fill } from '../../../bots/texts'
import {
  ITEMS_GROUP_NEW_ONE, ITEMS_GROUP_NEW_OTHER, ITEMS_GROUP_READ_FAILED, ITEMS_GROUP_SHOW_MORE, ITEMS_STALE_CANCEL_ALL,
  ITEMS_STALE_CONFIRM_ACTION, ITEMS_STALE_CONFIRM_ONE, ITEMS_STALE_CONFIRM_OTHER, ITEMS_STALE_CONFIRM_WHY, ITEMS_STALE_KEEP,
} from '../../../bots/textsItems'
import type { BotItem, BotItemGroupId } from '../../../types/api'
import BotItemRow from './BotItemRow.vue'

// One group of the board: its header (a button that folds it: name and count, and while folded how many of them are new), the
// rows the board decided to show, "Mostrar mais N" and, in Stale, "Cancelar todos" with its confirmation inline. The group
// decides nothing about the data: the board gives it the rows and hears what the person did.
const props = defineProps<{
  id: BotItemGroupId
  title: string
  /** How many items the group has (what the header says). */
  count: number
  /** The rows to draw. */
  rows: BotItem[]
  open: boolean
  /** How many rows "Mostrar mais" would bring; 0 hides the button. */
  moreCount: number
  /** A page of closed items is being read. */
  reading: boolean
  /** The last read of more closed items failed. */
  readFailed: boolean
  /** How many items the group has that are new for the person (the folded header says it). */
  unseenCount: number
  unseen: (item: BotItem) => boolean
  selected: ReadonlySet<string>
  selecting: boolean
  now: number
  /** The reason the bot is told when the stale items are canceled; only the Stale group uses it. */
  staleReason?: string
  /** How many stale items "Cancelar todos" cancels: all of the bot's, whatever the filter shows. */
  staleCount?: number
  /** No header of its own: the title above (the pendings of the tab) already names it, and the rows are always shown. */
  headless?: boolean
}>()
const emit = defineEmits<{
  toggle: []
  more: []
  open: [item: BotItem]
  select: [item: BotItem, shift: boolean]
  done: [item: BotItem]
  cancel: [item: BotItem]
  snooze: [item: BotItem, at: number | null]
  cancelStale: []
}>()

const titleId = useId()
const confirming = ref(false)

const summary = computed(() => {
  const fresh = props.unseenCount > 0 && !props.open
    ? ` · ${fill(props.unseenCount === 1 ? ITEMS_GROUP_NEW_ONE : ITEMS_GROUP_NEW_OTHER, { count: props.unseenCount })}`
    : ''
  return `${props.count}${fresh}`
})

// The confirmation is about the stale items the bot has; with none left there is nothing to confirm.
watch(() => props.staleCount, (now) => { if (!now) confirming.value = false })

function confirmCancel() {
  confirming.value = false
  emit('cancelStale')
}
</script>

<template>
  <section data-test="items-group" :data-group="id" :aria-labelledby="headless ? undefined : titleId" :aria-label="headless ? title : undefined" class="flex flex-col gap-0.5">
    <div v-if="!headless" class="flex h-8 items-center gap-1 border-b border-line">
      <h3 :id="titleId" class="m-0 min-w-0 grow">
        <button
          type="button"
          data-test="group-toggle"
          :aria-expanded="open"
          class="flex h-8 w-full min-w-0 cursor-pointer items-center gap-1.5 rounded-md border-0 bg-transparent px-1 text-left text-fg-muted hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
          @click="emit('toggle')"
        >
          <svg
            width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"
            class="shrink-0 transition-transform motion-reduce:transition-none" :class="open ? 'rotate-90' : ''"
          ><path d="m9 6 6 6-6 6" /></svg>
          <span class="truncate text-xs font-semibold tracking-wide uppercase">{{ title }}</span>{{ ' ' }}
          <span data-test="group-count" class="shrink-0 text-xs tabular-nums text-fg-subtle">{{ summary }}</span>
        </button>
      </h3>
      <button
        v-if="id === 'stale' && (staleCount ?? 0) > 0"
        type="button"
        data-test="stale-cancel-all"
        class="shrink-0 cursor-pointer rounded-md border-0 bg-transparent px-2 py-0.5 text-xs text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
        @click="confirming = true"
      >{{ ITEMS_STALE_CANCEL_ALL }}</button>
    </div>

    <div v-if="confirming && (staleCount ?? 0) > 0" data-test="stale-confirm" class="mx-1 my-1 flex flex-col gap-2 rounded-lg border border-line-strong bg-card p-2.5 text-xs">
      <span class="font-medium text-fg">{{ fill(staleCount === 1 ? ITEMS_STALE_CONFIRM_ONE : ITEMS_STALE_CONFIRM_OTHER, { count: staleCount ?? 0 }) }}</span>
      <span class="text-fg-muted">{{ fill(ITEMS_STALE_CONFIRM_WHY, { reason: staleReason ?? '' }) }}</span>
      <span class="flex justify-end gap-1">
        <button
          type="button"
          data-test="stale-keep"
          class="cursor-pointer rounded-md border-0 bg-transparent px-2.5 py-1 text-xs text-fg-muted hover:bg-elevated hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
          @click="confirming = false"
        >{{ ITEMS_STALE_KEEP }}</button>
        <button
          type="button"
          data-test="stale-confirm-action"
          class="cursor-pointer rounded-md border border-line-strong bg-elevated px-2.5 py-1 text-xs font-medium text-fg hover:bg-card focus-visible:outline-2 focus-visible:outline-primary"
          @click="confirmCancel"
        >{{ fill(ITEMS_STALE_CONFIRM_ACTION, { count: staleCount ?? 0 }) }}</button>
      </span>
    </div>

    <template v-if="open || headless">
      <ul v-if="rows.length > 0" class="m-0 flex list-none flex-col gap-px p-0">
        <BotItemRow
          v-for="row in rows"
          :key="row.uid"
          :item="row"
          :unseen="unseen(row)"
          :stale="id === 'stale'"
          :selected="selected.has(row.uid)"
          :selecting="selecting"
          :now="now"
          @open="emit('open', row)"
          @select="emit('select', row, $event)"
          @done="emit('done', row)"
          @cancel="emit('cancel', row)"
          @snooze="emit('snooze', row, $event)"
        />
      </ul>
      <p v-if="readFailed" data-test="group-read-failed" role="alert" class="m-0 px-2 py-1 text-xs text-diff-del-fg">{{ ITEMS_GROUP_READ_FAILED }}</p>
      <button
        v-if="moreCount > 0"
        type="button"
        data-test="group-more"
        :disabled="reading"
        :aria-busy="reading"
        class="mr-auto cursor-pointer rounded-md border-0 bg-transparent px-2 py-1 text-xs text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-60"
        @click="emit('more')"
      >{{ fill(ITEMS_GROUP_SHOW_MORE, { count: moreCount }) }}</button>
    </template>
  </section>
</template>
