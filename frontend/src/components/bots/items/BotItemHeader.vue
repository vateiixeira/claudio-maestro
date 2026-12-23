<script setup lang="ts">
import { computed, ref } from 'vue'
import { fill } from '../../../bots/texts'
import {
  ITEM_CHAT_FALLBACK, ITEM_ROW_DONE, ITEM_STATUS_CANCELED, ITEM_STATUS_DONE, ITEM_STATUS_NEEDS_YOU, ITEM_STATUS_PLANNED, ITEM_STATUS_WAITING, ITEM_STATUS_WORKING,
  ITEM_VIEW_NAVIGATION, ITEM_VIEW_NEXT, ITEM_VIEW_PLACE_OF, ITEM_VIEW_PREVIOUS, ITEM_VIEW_SINCE, ITEM_VIEW_SUB_WHERE,
} from '../../../bots/textsItems'
import { CHATS_HOME, PANEL_TAB_HOME } from '../../../bots/textsPage'
import { formatElapsedShort } from '../../../format'
import type { BotItem, BotItemStatus } from '../../../types/api'
import IconChevron from '../../icons/IconChevron.vue'
import { BTN } from '../../ui/buttonStyles'
import BotItemStatusIcon from './BotItemStatusIcon.vue'
import BotItemStatusMenu from './BotItemStatusMenu.vue'
import BotItemWaitDialog from './BotItemWaitDialog.vue'
import { useItemActions } from './useItemActions'

// The head of the item page: back to the Start tab, the stepper (the previous and the next item of the list), the title, the
// status with how long the item has been in it, and "Marcar como feito", the one move that is worth a button of its own.
const props = defineProps<{
  item: BotItem
  /** The item has a previous and a next one in the list (the Start tab); the Inbox does not step. */
  stepper: boolean
  /** Where the item sits in that list (1-based), or null when it is not in the list (a closed item, a filter). */
  position: { index: number; total: number } | null
  /** When the item got the status it has (ms). */
  since: number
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
const age = computed(() => {
  const text = formatElapsedShort(props.since / 1000)
  return text === 'agora' ? text : fill(ITEM_VIEW_SINCE, { time: text })
})
const sinceFull = computed(() => new Date(props.since).toLocaleString('pt-BR', { dateStyle: 'medium', timeStyle: 'short' }))

const waitOpen = ref(false)
function onPick(status: BotItemStatus) {
  if (status === 'waiting') waitOpen.value = true
  else void actions.move([props.item], status)
}
function onWait(note: string) {
  waitOpen.value = false
  void actions.move([props.item], 'waiting', note)
}

const BUTTON = 'flex size-9 pointer-coarse:size-11 cursor-pointer items-center justify-center rounded-md border-0 bg-transparent p-0 text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary aria-disabled:cursor-default aria-disabled:opacity-40 aria-disabled:hover:bg-transparent'
</script>

<template>
  <header data-test="item-header" class="flex flex-col gap-2.5 px-4 pt-2 pb-4">
    <div class="flex items-center gap-2">
      <button
        type="button"
        data-test="item-back"
        class="-ml-1.5 flex h-9 cursor-pointer items-center gap-1 rounded-md border-0 bg-transparent pr-2.5 pl-1.5 text-sm font-medium pointer-coarse:h-11 text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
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
        <span v-if="position" data-test="item-place" class="min-w-10 text-center text-[0.8125rem] text-fg-muted tabular-nums">{{ fill(ITEM_VIEW_PLACE_OF, position) }}</span>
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
    <h2 data-test="item-title" class="m-0 text-[1.375rem] leading-[1.2] font-semibold tracking-[-0.02em] text-fg [font-stretch:92%] [overflow-wrap:anywhere]">
      <span class="mr-2 font-normal text-fg-subtle tabular-nums">#{{ item.number }}</span>{{ item.title }}
    </h2>
    <div class="flex flex-wrap items-center gap-x-3 gap-y-2 text-[0.8125rem] text-fg-muted">
      <BotItemStatusMenu :current="item.status" :count="1" data-test="item-status" class="-ml-1 h-9 px-2 pointer-coarse:h-11" @pick="onPick">
        <template #trigger>
          <span class="flex items-center gap-2 text-sm font-medium" :class="item.status === 'needs_you' ? 'text-secondary-soft' : 'text-fg'">
            <BotItemStatusIcon :status="item.status" aria-hidden="true" />{{ STATUS_NAMES[item.status] }}
            <IconChevron :size="12" open class="text-fg-subtle" />
          </span>
        </template>
      </BotItemStatusMenu>
      <span data-test="item-since" :title="sinceFull">{{ age }}</span>
      <span data-test="item-where" class="min-w-0 truncate text-fg-subtle">{{ fill(ITEM_VIEW_SUB_WHERE, { number: item.number, chat: chatName }) }}</span>
      <button v-if="open" type="button" data-test="item-finish" :class="[BTN, 'ml-auto']" @click="actions.move([item], 'done')">{{ ITEM_ROW_DONE }}</button>
    </div>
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
