<script setup lang="ts">
import { computed, ref } from 'vue'
import { formatSnoozeTime } from '../../../bots/itemSnooze'
import { fill } from '../../../bots/texts'
import {
  ITEM_CHAT_FALLBACK, ITEM_STATUS_CANCELED, ITEM_STATUS_DONE, ITEM_STATUS_NEEDS_YOU, ITEM_STATUS_PLANNED, ITEM_STATUS_WAITING, ITEM_STATUS_WORKING,
  ITEM_VIEW_NAVIGATION, ITEM_VIEW_NEXT, ITEM_VIEW_PLACE_OF, ITEM_VIEW_PREVIOUS, ITEM_VIEW_SUB_WHERE, SNOOZE_UNSNOOZE, SNOOZE_UNTIL,
} from '../../../bots/textsItems'
import { CHATS_HOME, PANEL_TAB_HOME } from '../../../bots/textsPage'
import type { BotItem, BotItemStatus } from '../../../types/api'
import BotItemLinks from './BotItemLinks.vue'
import BotItemSnoozeMenu from './BotItemSnoozeMenu.vue'
import BotItemStatusIcon from './BotItemStatusIcon.vue'
import BotItemStatusMenu from './BotItemStatusMenu.vue'
import BotItemWaitDialog from './BotItemWaitDialog.vue'
import { useItemActions } from './useItemActions'

// The head of the item page: back to the Start tab, the stepper (the previous and the next item of the list), `#N` and the
// title, the status menu, the snooze (and "Desadiar" while it is snoozed) and the links of the item.
const props = defineProps<{
  item: BotItem
  /** The item has a previous and a next one in the list (the Start tab); the Inbox does not step. */
  stepper: boolean
  /** Where the item sits in that list (1-based), or null when it is not in the list (a closed item, a filter). */
  position: { index: number; total: number } | null
  /** What the back button says; "Início" (the tab it goes back to) unless the page sits somewhere else. */
  backLabel?: string
}>()
const emit = defineEmits<{ back: []; step: [delta: -1 | 1] }>()

const actions = useItemActions(() => props.item.owner.botId)

const STATUS_NAMES: Record<BotItemStatus, string> = {
  planned: ITEM_STATUS_PLANNED,
  in_progress: ITEM_STATUS_WORKING,
  waiting: ITEM_STATUS_WAITING,
  needs_you: ITEM_STATUS_NEEDS_YOU,
  done: ITEM_STATUS_DONE,
  canceled: ITEM_STATUS_CANCELED,
}

const chatName = computed(() => (props.item.chat.kind === 'home' ? CHATS_HOME : (props.item.chat.title ?? ITEM_CHAT_FALLBACK)))
const open = computed(() => props.item.status !== 'done' && props.item.status !== 'canceled')
const snoozedUntil = computed(() => (props.item.snoozed ? props.item.snoozedUntil : null))

const waitOpen = ref(false)
function onPick(status: BotItemStatus) {
  if (status === 'waiting') waitOpen.value = true
  else void actions.move([props.item], status)
}
function onWait(note: string) {
  waitOpen.value = false
  void actions.move([props.item], 'waiting', note)
}

const BUTTON = 'flex size-8 cursor-pointer items-center justify-center rounded-md border-0 bg-transparent p-0 text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary aria-disabled:cursor-default aria-disabled:opacity-40 aria-disabled:hover:bg-transparent'
</script>

<template>
  <header data-test="item-header" class="flex flex-col gap-2 border-b border-line px-4 py-3">
    <div class="flex items-center gap-2">
      <button
        type="button"
        data-test="item-back"
        class="flex h-8 cursor-pointer items-center gap-1 rounded-md border-0 bg-transparent pr-2 pl-1 text-sm font-medium text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
        @click="emit('back')"
      >
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="15 18 9 12 15 6" /></svg>
        {{ backLabel ?? PANEL_TAB_HOME }}
      </button>
      <div
        v-if="stepper"
        role="group"
        :aria-label="position ? fill(ITEM_VIEW_NAVIGATION, position) : undefined"
        class="ml-auto flex items-center gap-1"
      >
        <button
          type="button"
          data-test="item-prev"
          :aria-label="ITEM_VIEW_PREVIOUS"
          :title="ITEM_VIEW_PREVIOUS"
          :aria-disabled="!position || position.index <= 1 ? 'true' : undefined"
          :class="BUTTON"
          @click="position && emit('step', -1)"
        ><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="6 15 12 9 18 15" /></svg></button>
        <span v-if="position" data-test="item-place" class="min-w-10 text-center text-xs text-fg-muted">{{ fill(ITEM_VIEW_PLACE_OF, position) }}</span>
        <button
          type="button"
          data-test="item-next"
          :aria-label="ITEM_VIEW_NEXT"
          :title="ITEM_VIEW_NEXT"
          :aria-disabled="!position || position.index >= position.total ? 'true' : undefined"
          :class="BUTTON"
          @click="position && emit('step', 1)"
        ><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="6 9 12 15 18 9" /></svg></button>
      </div>
    </div>
    <h2 data-test="item-title" class="m-0 text-base leading-snug font-semibold text-fg [overflow-wrap:anywhere]">
      <span class="mr-1 font-mono text-sm font-normal text-fg-muted">#{{ item.number }}</span>{{ item.title }}
    </h2>
    <div class="flex flex-wrap items-center gap-x-3 gap-y-1.5 text-xs text-fg-muted">
      <BotItemStatusMenu :current="item.status" :count="1" data-test="item-status" @pick="onPick">
        <template #trigger>
          <span class="flex items-center gap-1.5 text-xs font-medium text-fg">
            <BotItemStatusIcon :status="item.status" aria-hidden="true" />{{ STATUS_NAMES[item.status] }}
          </span>
        </template>
      </BotItemStatusMenu>
      <span data-test="item-where">{{ fill(ITEM_VIEW_SUB_WHERE, { number: item.number, chat: chatName }) }}</span>
      <BotItemSnoozeMenu
        v-if="open"
        :snoozed-until="snoozedUntil"
        data-test="item-snooze"
        @snooze="(at) => actions.snooze([item], at)"
        @unsnooze="actions.snooze([item], null)"
      />
      <template v-if="snoozedUntil !== null">
        <span data-test="item-snoozed">{{ fill(SNOOZE_UNTIL, { when: formatSnoozeTime(snoozedUntil, Date.now()) }) }}</span>
        <button
          type="button"
          data-test="item-unsnooze"
          class="cursor-pointer rounded border-0 bg-transparent p-0 text-xs text-info-soft hover:underline focus-visible:outline-2 focus-visible:outline-primary"
          @click="actions.snooze([item], null)"
        >{{ SNOOZE_UNSNOOZE }}</button>
      </template>
    </div>
    <BotItemLinks :item="item" />
    <BotItemWaitDialog
      v-if="waitOpen"
      :title="item.title"
      :count="1"
      :initial="item.status === 'waiting' ? (item.wait?.text ?? undefined) : undefined"
      @confirm="onWait"
      @cancel="waitOpen = false"
    />
  </header>
</template>
