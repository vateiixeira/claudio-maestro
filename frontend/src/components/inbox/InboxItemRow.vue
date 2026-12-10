<script setup lang="ts">
import { computed, ref } from 'vue'
import BotAvatar from '../bots/BotAvatar.vue'
import { fill } from '../../bots/texts'
import { INBOX_ITEM_ARIA, INBOX_ITEM_CONTEXT, INBOX_ITEM_NEEDS_YOU } from '../../bots/textsItems'
import { formatActivity } from '../../format'
import { useBotsStore } from '../../stores/bots'
import type { BotItem } from '../../types/api'

// A row of the Inbox for an item of a bot that waits for the person: the bot's face and name, the title of the item, `#N · the
// question` (or "Precisa de você") and the time of its last activity. The whole row is one button that opens the item's panel. In
// the list with a keyboard cursor it is an option of the listbox (`option`), the same way a conversation's row is.
const props = defineProps<{ item: BotItem; focused?: boolean; option?: boolean }>()
const emit = defineEmits<{ open: [] }>()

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
    class="relative rounded-md hover:bg-card focus-within:bg-card"
    :class="focused ? 'bg-card shadow-[inset_2px_0_0_var(--color-primary)]' : ''"
  >
    <button
      ref="button"
      type="button"
      data-test="inbox-item-open"
      :aria-label="label"
      class="grid min-h-[3.375rem] w-full cursor-pointer grid-cols-[1.25rem_minmax(0,1fr)_auto] items-center gap-x-4 gap-y-1 rounded-md border-0 bg-transparent px-2.5 py-2 text-left text-fg focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary"
      @click="emit('open')"
    >
      <BotAvatar v-if="bot" :bot="bot" :size="20" badge="needs_you" decorative />
      <span v-else class="size-5" aria-hidden="true" />
      <span class="flex min-w-0 flex-col gap-1">
        <span class="flex min-w-0 items-baseline gap-2">
          <span data-test="inbox-item-bot" class="shrink-0 text-sm font-medium">{{ botName }}</span>
          <span data-test="inbox-item-title" class="min-w-0 truncate text-sm text-fg-muted">{{ item.title }}</span>
        </span>
        <span data-test="inbox-item-context" class="min-w-0 truncate text-xs text-secondary-soft">{{ context }}</span>
      </span>
      <span data-test="inbox-item-time" class="whitespace-nowrap text-right text-xs text-fg-subtle">{{ formatActivity(item.lastActivityAt / 1000) }}</span>
    </button>
  </div>
</template>
