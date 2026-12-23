<script setup lang="ts">
import { computed, useId } from 'vue'
import { fill } from '../../../bots/texts'
import {
  ITEMS_GROUP_NEW_ONE, ITEMS_GROUP_NEW_OTHER, ITEMS_GROUP_READ_FAILED, ITEMS_GROUP_SHOW_MORE, ITEMS_STALE_CANCEL_ALL,
  ITEMS_STALE_CANCEL_HINT,
} from '../../../bots/textsItems'
import type { BotItem, BotItemGroupId } from '../../../types/api'
import IconChevron from '../../icons/IconChevron.vue'
import IconFermata from '../../icons/IconFermata.vue'
import { BTN_QUIET } from '../../ui/buttonStyles'
import BotItemRow from './BotItemRow.vue'

// One group of the board: its header (a button that folds it: name and count, and while folded how many of them are new), the
// rows the board decided to show, "Mostrar mais N" and, in Stale, "Cancelar todos" (done at once: the notice offers "Desfazer").
// The group decides nothing about the data: the board gives it the rows and hears what the person did.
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

const summary = computed(() => {
  const fresh = props.unseenCount > 0 && !props.open
    ? `, ${fill(props.unseenCount === 1 ? ITEMS_GROUP_NEW_ONE : ITEMS_GROUP_NEW_OTHER, { count: props.unseenCount })}`
    : ''
  return `${props.count}${fresh}`
})
</script>

<template>
  <section data-test="items-group" :data-group="id" :aria-labelledby="headless ? undefined : titleId" :aria-label="headless ? title : undefined" class="flex flex-col">
    <div v-if="!headless" class="flex min-h-9 items-center gap-1 border-b border-line-strong">
      <h3 :id="titleId" class="m-0 min-w-0 grow">
        <button
          type="button"
          data-test="group-toggle"
          :aria-expanded="open"
          class="flex min-h-9 w-full min-w-0 cursor-pointer items-center gap-2 rounded-md border-0 bg-transparent px-1 text-left text-fg-muted hover:text-fg focus-visible:outline-2 focus-visible:outline-primary pointer-coarse:min-h-11"
          @click="emit('toggle')"
        >
          <IconFermata v-if="id === 'needs_you'" :size="16" class="text-secondary" />
          <span class="truncate text-[0.9375rem] font-semibold text-fg">{{ title }}</span>{{ ' ' }}
          <span data-test="group-count" class="shrink-0 text-[0.8125rem] tabular-nums text-fg-subtle">{{ summary }}</span>
          <IconChevron :open="open" class="ml-auto text-fg-subtle" />
        </button>
      </h3>
      <button
        v-if="id === 'stale' && (staleCount ?? 0) > 0"
        type="button"
        data-test="stale-cancel-all"
        :title="fill(ITEMS_STALE_CANCEL_HINT, { reason: staleReason ?? '' })"
        :class="BTN_QUIET"
        @click="emit('cancelStale')"
      >{{ fill(ITEMS_STALE_CANCEL_ALL, { count: staleCount ?? 0 }) }}</button>
    </div>

    <template v-if="open || headless">
      <ul v-if="rows.length > 0" class="m-0 flex list-none flex-col p-0">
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
      <p v-if="readFailed" data-test="group-read-failed" role="alert" class="m-0 px-1 py-1.5 text-[0.8125rem] text-diff-del-fg">{{ ITEMS_GROUP_READ_FAILED }}</p>
      <button
        v-if="moreCount > 0"
        type="button"
        data-test="group-more"
        :disabled="reading"
        :aria-busy="reading"
        class="mr-auto" :class="BTN_QUIET"
        @click="emit('more')"
      >{{ fill(ITEMS_GROUP_SHOW_MORE, { count: moreCount }) }}</button>
    </template>
  </section>
</template>
