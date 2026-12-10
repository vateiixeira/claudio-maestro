<script setup lang="ts">
import { computed, ref } from 'vue'
import { fill } from '../../bots/texts'
import {
  MEMORY_CARD_ADDED, MEMORY_CARD_ADDED_ONE, MEMORY_CARD_ADDED_OTHER, MEMORY_CARD_CHANGES_ONE, MEMORY_CARD_CHANGES_OTHER,
  MEMORY_CARD_INDEX_CHANGED, MEMORY_CARD_NOTE_CHANGED, MEMORY_CARD_NOTES_ONE, MEMORY_CARD_NOTES_OTHER, MEMORY_CARD_REMOVED,
  MEMORY_CARD_REMOVED_ONE, MEMORY_CARD_REMOVED_OTHER, MEMORY_CARD_TITLE,
} from '../../bots/textsChat'
import type { NoticeItem } from '../../types/conversation'

// What a bot's turn changed in its memory: one line while closed, the facts and the files when opened.
const props = defineProps<{ memory: NonNullable<NoticeItem['memory']> }>()

const INDEX = 'MEMORY.md'

const added = computed(() => props.memory.added ?? [])
const removed = computed(() => props.memory.removed ?? [])
const files = computed(() => props.memory.files ?? [])
const notes = computed(() => files.value.filter((file) => file !== INDEX))
// The index changed with no fact added or removed: a change that is no fact (an edit by hand).
const indexOnly = computed(() => !added.value.length && !removed.value.length && files.value.includes(INDEX))

function counted(count: number, one: string, other: string): string {
  return fill(count === 1 ? one : other, { count })
}

/** "2 adicionados, 1 removido": up to two kinds are told one by one, three or more (or a change that is no fact) as a total. */
const summary = computed(() => {
  const parts = [
    added.value.length ? counted(added.value.length, MEMORY_CARD_ADDED_ONE, MEMORY_CARD_ADDED_OTHER) : '',
    removed.value.length ? counted(removed.value.length, MEMORY_CARD_REMOVED_ONE, MEMORY_CARD_REMOVED_OTHER) : '',
    notes.value.length ? counted(notes.value.length, MEMORY_CARD_NOTES_ONE, MEMORY_CARD_NOTES_OTHER) : '',
  ].filter(Boolean)
  if (parts.length <= 2 && !indexOnly.value) return parts.join(', ')
  const total = added.value.length + removed.value.length + notes.value.length + (indexOnly.value ? 1 : 0)
  return counted(total, MEMORY_CARD_CHANGES_ONE, MEMORY_CARD_CHANGES_OTHER)
})

const open = ref(false)
const bodyId = `memory-card-${Math.random().toString(36).slice(2, 8)}`
</script>

<template>
  <div data-test="memory-card" class="flex flex-col gap-1.5 rounded-lg border border-line bg-card/60 px-3 py-1.5 text-[0.84375rem]">
    <button
      type="button"
      data-test="memory-card-toggle"
      :aria-expanded="open"
      :aria-controls="bodyId"
      class="flex min-h-6 w-full cursor-pointer items-center gap-2 rounded border-none bg-transparent p-0 text-left text-fg-muted hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
      @click="open = !open"
    >
      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" class="shrink-0 transition-transform" :class="open ? 'rotate-90' : ''" aria-hidden="true"><path d="m9 6 6 6-6 6" /></svg>
      <span>{{ summary ? `${MEMORY_CARD_TITLE} · ${summary}` : MEMORY_CARD_TITLE }}</span>
    </button>
    <div v-if="open" :id="bodyId" data-test="memory-card-body" class="flex flex-col gap-2 border-t border-line pt-2 text-fg">
      <div v-if="added.length" data-test="memory-card-added">
        <p class="m-0 mb-0.5 text-xs font-medium text-fg-muted">{{ MEMORY_CARD_ADDED }}</p>
        <ul class="m-0 flex list-none flex-col gap-0.5 p-0">
          <li v-for="(fact, index) in added" :key="`a${index}`" class="flex gap-2 [overflow-wrap:anywhere]"><span aria-hidden="true" class="text-primary">+</span>{{ fact }}</li>
        </ul>
      </div>
      <div v-if="removed.length" data-test="memory-card-removed">
        <p class="m-0 mb-0.5 text-xs font-medium text-fg-muted">{{ MEMORY_CARD_REMOVED }}</p>
        <ul class="m-0 flex list-none flex-col gap-0.5 p-0">
          <li v-for="(fact, index) in removed" :key="`r${index}`" class="flex gap-2 text-fg-muted [overflow-wrap:anywhere]"><span aria-hidden="true" class="text-diff-del-fg">−</span><span class="line-through">{{ fact }}</span></li>
        </ul>
      </div>
      <div v-if="notes.length || indexOnly" data-test="memory-card-files">
        <p v-if="notes.length" class="m-0 mb-0.5 text-xs font-medium text-fg-muted">{{ MEMORY_CARD_NOTE_CHANGED }}</p>
        <ul class="m-0 flex list-none flex-col gap-0.5 p-0 font-mono text-xs">
          <li v-for="file in notes" :key="file" class="[overflow-wrap:anywhere]">{{ file }}</li>
          <li v-if="indexOnly" class="[overflow-wrap:anywhere]">{{ MEMORY_CARD_INDEX_CHANGED }}</li>
        </ul>
      </div>
    </div>
  </div>
</template>
