<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref } from 'vue'
import { fill } from '../../../bots/texts'
import {
  ITEM_CHAT_FALLBACK, ITEM_STATUS_NEEDS_YOU, ITEMS_FILTER_CLEAR, ITEMS_FILTER_LABEL, ITEMS_FILTER_NEEDS_YOU, ITEMS_FILTER_REMOVE,
} from '../../../bots/textsItems'
import type { ItemFilter } from '../../../stores/botItems'

// "Filtrar itens": a button that opens a list with "Só precisa de você" and the chats the items come from, a chip for each filter
// that is on (with its own remove button) and "Limpar filtros". The list stays open while the person ticks, so two chats are two
// clicks. What the filter does to the rows is the store's (`filtered`); this only says what was chosen.
const props = defineProps<{
  filter: ItemFilter
  /** The chats that show in the items (`id` is the `chat:…` of the items). */
  chats: { id: string; label: string }[]
}>()
const emit = defineEmits<{ update: [changes: Partial<ItemFilter>]; clear: [] }>()

const open = ref(false)
const root = ref<HTMLElement | null>(null)
const toggle = ref<HTMLButtonElement | null>(null)
const menu = ref<HTMLElement | null>(null)

const chips = computed(() => [
  ...(props.filter.needsYou ? [{ key: 'needs-you', name: ITEM_STATUS_NEEDS_YOU, remove: () => emit('update', { needsYou: false }) }] : []),
  ...props.filter.chatIds.map((id) => ({
    key: id,
    name: props.chats.find((chat) => chat.id === id)?.label ?? ITEM_CHAT_FALLBACK,
    remove: () => emit('update', { chatIds: props.filter.chatIds.filter((other) => other !== id) }),
  })),
])

function toggleChat(id: string) {
  const on = props.filter.chatIds.includes(id)
  emit('update', { chatIds: on ? props.filter.chatIds.filter((other) => other !== id) : [...props.filter.chatIds, id] })
}

const entries = () => Array.from(menu.value?.querySelectorAll<HTMLElement>('[role="menuitemcheckbox"]') ?? [])

async function show() {
  open.value = true
  document.addEventListener('pointerdown', onOutside)
  await nextTick()
  entries()[0]?.focus()
}

function hide(returnFocus: boolean) {
  open.value = false
  document.removeEventListener('pointerdown', onOutside)
  if (returnFocus) toggle.value?.focus()
}

function onOutside(event: Event) {
  if (!root.value?.contains(event.target as Node)) hide(false)
}

function onMenuKey(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    hide(true)
    return
  }
  const list = entries()
  const at = list.indexOf(document.activeElement as HTMLElement)
  if (event.key === 'ArrowDown') list[(at + 1) % list.length]?.focus()
  else if (event.key === 'ArrowUp') list[(at - 1 + list.length) % list.length]?.focus()
  else if (event.key === 'Home') list[0]?.focus()
  else if (event.key === 'End') list[list.length - 1]?.focus()
  else if (event.key === 'Tab') hide(false)
  else return
  if (event.key !== 'Tab') event.preventDefault()
}

onBeforeUnmount(() => document.removeEventListener('pointerdown', onOutside))

const itemClass = 'flex w-full cursor-pointer items-center gap-2 rounded-md border-0 bg-transparent px-2.5 py-1.5 text-left text-sm text-fg hover:bg-elevated focus:bg-elevated focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-fg-muted'
</script>

<template>
  <div ref="root" class="flex flex-wrap items-center gap-1.5">
    <div class="relative">
      <button
        ref="toggle"
        type="button"
        data-test="filter-toggle"
        :aria-label="ITEMS_FILTER_LABEL"
        :title="ITEMS_FILTER_LABEL"
        aria-haspopup="menu"
        :aria-expanded="open"
        class="inline-flex size-7 cursor-pointer items-center justify-center rounded-md border-0 bg-transparent text-fg-subtle hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary aria-expanded:bg-card aria-expanded:text-fg"
        @click="open ? hide(false) : show()"
      >
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 5h18l-7 8v6l-4 2v-8z" /></svg>
      </button>
      <div
        v-if="open"
        ref="menu"
        role="menu"
        data-test="filter-menu"
        :aria-label="ITEMS_FILTER_LABEL"
        class="absolute top-full left-0 z-30 mt-1 flex min-w-52 flex-col rounded-lg border border-line-strong bg-card p-1 shadow-lg"
        @keydown="onMenuKey"
      >
        <button
          type="button"
          role="menuitemcheckbox"
          data-test="filter-needs-you"
          :aria-checked="filter.needsYou ? 'true' : 'false'"
          :class="itemClass"
          @click="emit('update', { needsYou: !filter.needsYou })"
        >
          <span class="flex-1">{{ ITEMS_FILTER_NEEDS_YOU }}</span>
          <svg v-if="filter.needsYou" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m5 12.5 4.5 4.5L19 7.5" /></svg>
        </button>
        <hr v-if="chats.length > 0" class="mx-1 my-1 border-0 border-t border-line" />
        <button
          v-for="chat in chats"
          :key="chat.id"
          type="button"
          role="menuitemcheckbox"
          data-test="filter-chat"
          :data-id="chat.id"
          :aria-checked="filter.chatIds.includes(chat.id) ? 'true' : 'false'"
          :class="itemClass"
          @click="toggleChat(chat.id)"
        >
          <span class="min-w-0 flex-1 truncate">{{ chat.label }}</span>
          <svg v-if="filter.chatIds.includes(chat.id)" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m5 12.5 4.5 4.5L19 7.5" /></svg>
        </button>
      </div>
    </div>

    <span
      v-for="chip in chips"
      :key="chip.key"
      data-test="filter-chip"
      class="inline-flex h-6 items-center gap-1 rounded-full border border-line-strong pr-1 pl-2.5 text-xs text-fg"
    >
      {{ chip.name }}
      <button
        type="button"
        data-test="filter-chip-remove"
        :aria-label="fill(ITEMS_FILTER_REMOVE, { name: chip.name })"
        :title="fill(ITEMS_FILTER_REMOVE, { name: chip.name })"
        class="inline-flex size-4 cursor-pointer items-center justify-center rounded-full border-0 bg-transparent p-0 text-fg-muted hover:bg-elevated hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
        @click="chip.remove()"
      >
        <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18" /></svg>
      </button>
    </span>

    <button
      v-if="chips.length > 0"
      type="button"
      data-test="filter-clear"
      class="cursor-pointer rounded-md border-0 bg-transparent px-1.5 py-0.5 text-xs text-fg-muted hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
      @click="emit('clear')"
    >{{ ITEMS_FILTER_CLEAR }}</button>
  </div>
</template>
