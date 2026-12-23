<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'
import BotItemView from '../bots/items/BotItemView.vue'
import { fill } from '../../bots/texts'
import { INBOX_OPEN_IN_BOT, INBOX_PANEL_ARIA, INBOX_PANEL_CLOSE } from '../../bots/textsItems'
import { useBotsStore } from '../../stores/bots'
import type { BotItem } from '../../types/api'

// The page of an item beside the Caixa, to answer it without leaving the list (`stepper` off: there is no previous or next here).
// It stays open until the person closes it, even when the item leaves Needs you (an answer moves it). Esc, the close button and the
// page's own "back" all close it; the Caixa then gives the focus back to the row.
const props = defineProps<{ item: BotItem }>()
const emit = defineEmits<{ close: [] }>()

const bots = useBotsStore()
const botName = computed(() => bots.byId(props.item.owner.botId)?.name ?? props.item.owner.name ?? '')
const label = computed(() => fill(INBOX_PANEL_ARIA, { number: props.item.number, bot: botName.value }))
const to = computed(() => ({ name: 'bot', params: { id: props.item.owner.botId }, query: { item: props.item.uid } }))

const root = ref<HTMLElement | null>(null)
onMounted(() => { void nextTick(() => root.value?.querySelector<HTMLElement>('[data-test="item-view"]')?.focus({ preventScroll: true })) })

// The page handles its own Esc (a field or a menu keeps it); here only what comes from the head of the panel.
function onKeydown(event: KeyboardEvent) {
  if (event.key !== 'Escape' || event.defaultPrevented || event.isComposing) return
  if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return
  if ((event.target as HTMLElement | null)?.closest?.('[data-test="item-view"]')) return
  event.preventDefault()
  emit('close')
}
</script>

<template>
  <aside
    ref="root"
    data-test="inbox-item-panel"
    role="dialog"
    :aria-label="label"
    class="fixed inset-y-0 right-0 z-40 flex w-[min(34rem,100vw)] flex-col border-l border-line-strong bg-surface shadow-xl"
    @keydown="onKeydown"
  >
    <div class="flex items-center gap-2 border-b border-line px-4 py-2">
      <RouterLink
        data-test="inbox-open-in-bot"
        :to="to"
        class="inline-flex items-center rounded-md px-2 py-1 text-sm font-medium text-info-soft no-underline hover:underline focus-visible:outline-2 focus-visible:outline-primary pointer-coarse:min-h-11"
      >{{ INBOX_OPEN_IN_BOT }}</RouterLink>
      <button
        type="button"
        data-test="inbox-panel-close"
        :aria-label="INBOX_PANEL_CLOSE"
        :title="INBOX_PANEL_CLOSE"
        class="ml-auto flex size-8 pointer-coarse:size-11 cursor-pointer items-center justify-center rounded-md border-0 bg-transparent p-0 text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
        @click="emit('close')"
      >
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" /></svg>
      </button>
    </div>
    <BotItemView :uid="item.uid" :bot-id="item.owner.botId" :stepper="false" :back-label="INBOX_PANEL_CLOSE" @back="emit('close')" />
  </aside>
</template>
