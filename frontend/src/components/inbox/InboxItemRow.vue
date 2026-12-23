<script setup lang="ts">
import { computed, ref } from 'vue'
import BotAvatar from '../bots/BotAvatar.vue'
import { fill } from '../../bots/texts'
import { INBOX_ITEM_ARIA, INBOX_ITEM_CONTEXT, INBOX_ITEM_NEEDS_YOU } from '../../bots/textsItems'
import { formatActivity } from '../../format'
import { useBotsStore } from '../../stores/bots'
import type { BotItem } from '../../types/api'

// A row of the Caixa for an item of a bot that waits for the person: the bot's face and name, the title of the item, `#N · the
// question` (or "Precisa de você") and the time of its last activity. The whole row is one button that opens the item's panel. In
// the list with a keyboard cursor it is an option of the listbox (`option`), the same way a conversation's row is.
// Same columns as `ConversationRow`, with the bot in the place of the project; they follow the width of the row.
const props = defineProps<{ item: BotItem; focused?: boolean; option?: boolean }>()
const emit = defineEmits<{ open: [] }>()

const INBOX_ITEM_ANSWER = 'Responder'
const bots = useBotsStore()
const bot = computed(() => bots.byId(props.item.owner.botId))
const botName = computed(() => bot.value?.name ?? props.item.owner.name ?? '')
const context = computed(() => fill(INBOX_ITEM_CONTEXT, { number: props.item.number, text: props.item.question?.gist || INBOX_ITEM_NEEDS_YOU }))
const label = computed(() => fill(INBOX_ITEM_ARIA, { bot: botName.value, number: props.item.number, title: props.item.title }))

const button = ref<HTMLButtonElement | null>(null)
defineExpose({ focus: () => button.value?.focus({ preventScroll: true }) })
</script>

<template>
  <div
    :id="`inbox-option-item-${item.uid}`"
    data-test="inbox-item-row"
    :role="option ? 'option' : undefined"
    :aria-selected="option ? !!focused : undefined"
    :data-focused="focused ? 'true' : undefined"
    class="@container relative scroll-mb-12 border-b border-line hover:bg-card focus-within:bg-card"
    :class="focused ? 'bg-card shadow-[inset_2px_0_0_var(--color-primary)]' : ''"
  >
    <button
      ref="button"
      type="button"
      data-test="inbox-item-open"
      :aria-label="label"
      class="grid min-h-[3.375rem] w-full cursor-pointer grid-cols-[0.875rem_minmax(0,1fr)_auto] items-start gap-x-3 gap-y-2 border-0 bg-transparent px-2.5 py-2.5 text-left text-fg focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary @2xl:grid-cols-[0.875rem_minmax(0,1fr)_8.5rem_8.5rem_4.25rem] @2xl:items-center @2xl:py-2 @4xl:grid-cols-[0.875rem_minmax(0,1fr)_12rem_11rem_4.25rem] @4xl:gap-x-4"
      @click="emit('open')"
    >
      <BotAvatar v-if="bot" class="-mx-[3px]" :bot="bot" :size="20" badge="needs_you" decorative />
      <span v-else class="size-3.5" aria-hidden="true" />
      <span class="flex min-w-0 flex-col gap-1">
        <span data-test="inbox-item-title" class="line-clamp-2 text-sm font-medium @2xl:block @2xl:truncate">{{ item.title }}</span>
        <span data-test="inbox-item-context" class="line-clamp-2 text-xs text-secondary-soft">{{ context }}</span>
      </span>
      <span class="col-span-2 col-start-2 row-start-2 flex min-w-0 items-center justify-between gap-3 @2xl:contents">
        <!-- Only the look of a button: the whole row is one, and its name already says what opens. -->
        <span aria-hidden="true" class="order-last inline-flex h-8 shrink-0 items-center justify-self-start rounded-lg border border-line-strong px-3 text-[0.8125rem] font-medium @2xl:order-none">{{ INBOX_ITEM_ANSWER }}</span>
        <span data-test="inbox-item-bot" class="min-w-0 truncate text-xs text-fg-muted">{{ botName }}</span>
      </span>
      <span data-test="inbox-item-time" class="col-start-3 row-start-1 pt-0.5 text-right text-xs whitespace-nowrap text-fg-subtle tabular-nums @2xl:col-start-auto @2xl:row-start-auto @2xl:pt-0">{{ formatActivity(item.lastActivityAt / 1000) }}</span>
    </button>
  </div>
</template>
