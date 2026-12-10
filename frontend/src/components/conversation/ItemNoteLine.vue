<script setup lang="ts">
import { computed } from 'vue'
import type { NoticeItem } from '../../types/conversation'

// The quiet line a chat shows when something happened to the items ("Você marcou #12 como feito"). The backend writes the
// line; each `#N` that names one of the items of the note becomes a chip. The chip is not a link yet: the page of an item
// comes with the items.
const props = defineProps<{ item: NoticeItem }>()

type Piece = { text: string; title?: string }

const pieces = computed<Piece[]>(() => {
  const byNumber = new Map((props.item.item_note?.items ?? []).map((entry) => [entry.number, entry.title]))
  const out: Piece[] = []
  const text = props.item.text
  let from = 0
  // `\d+` takes the whole number, so "#1" never matches inside "#12".
  for (const found of text.matchAll(/#(\d+)/g)) {
    const title = byNumber.get(Number(found[1]))
    if (title === undefined) continue
    if (found.index > from) out.push({ text: text.slice(from, found.index) })
    out.push({ text: found[0], title })
    from = found.index + found[0].length
  }
  if (from < text.length) out.push({ text: text.slice(from) })
  return out
})
</script>

<template>
  <p data-test="item-note" :data-actor="item.item_note?.actor" class="m-0 py-[3px] text-[0.84375rem] leading-[1.6] text-fg-muted [overflow-wrap:anywhere]">
    <template v-for="(piece, index) in pieces" :key="index">
      <span
        v-if="piece.title !== undefined"
        data-test="item-chip"
        :title="piece.title"
        class="mx-px inline-block rounded border border-line-strong bg-card px-1.5 font-mono text-xs leading-5 text-fg"
      >{{ piece.text }}</span>
      <template v-else>{{ piece.text }}</template>
    </template>
  </p>
</template>
