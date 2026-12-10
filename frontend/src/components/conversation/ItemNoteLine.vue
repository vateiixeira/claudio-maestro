<script setup lang="ts">
import { computed, inject } from 'vue'
import { RouterLink } from 'vue-router'
import { SESSION_ID_KEY } from '../../stores/changesPanel'
import { useSessionsStore } from '../../stores/sessions'
import type { NoticeItem } from '../../types/conversation'

// The quiet line a chat shows when something happened to the items ("Você marcou #12 como feito"). The backend writes the
// line; each `#N` that names one of the items of the note becomes a chip. In the conversation of a bot (or of a worker that
// acts for one) the chip is a link to the item in the panel of the bot; the page of the item sends the person on to the bot
// that owns it when the item belongs to another one. Anywhere else it stays a plain chip.
const props = defineProps<{ item: NoticeItem }>()

type Piece = { text: string; title?: string; uid?: string }

// The bot of the conversation this line is in. Without the id of a conversation (the line shown alone) there is no bot, and
// the sessions store is not even touched.
const sessionId = inject(SESSION_ID_KEY, null)
const botId = computed(() => {
  if (!sessionId?.value) return null
  const session = useSessionsStore().find(sessionId.value)
  return (session?.bot ?? session?.acting_for_bot)?.id ?? null
})

const pieces = computed<Piece[]>(() => {
  const byNumber = new Map((props.item.item_note?.items ?? []).map((entry) => [entry.number, entry]))
  const out: Piece[] = []
  const text = props.item.text
  let from = 0
  // `\d+` takes the whole number, so "#1" never matches inside "#12".
  for (const found of text.matchAll(/#(\d+)/g)) {
    const entry = byNumber.get(Number(found[1]))
    if (entry === undefined) continue
    if (found.index > from) out.push({ text: text.slice(from, found.index) })
    out.push({ text: found[0], title: entry.title, uid: entry.uid })
    from = found.index + found[0].length
  }
  if (from < text.length) out.push({ text: text.slice(from) })
  return out
})
</script>

<template>
  <p data-test="item-note" :data-actor="item.item_note?.actor" class="m-0 py-[3px] text-[0.84375rem] leading-[1.6] text-fg-muted [overflow-wrap:anywhere]">
    <template v-for="(piece, index) in pieces" :key="index">
      <RouterLink
        v-if="piece.title !== undefined && piece.uid && botId"
        data-test="item-chip"
        :to="{ name: 'bot', params: { id: botId }, query: { item: piece.uid } }"
        :title="piece.title"
        class="mx-px inline-block rounded border border-line-strong bg-card px-1.5 font-mono text-xs leading-5 text-info-soft no-underline hover:border-info-soft focus-visible:outline-2 focus-visible:outline-primary"
      >{{ piece.text }}</RouterLink>
      <span
        v-else-if="piece.title !== undefined"
        data-test="item-chip"
        :title="piece.title"
        class="mx-px inline-block rounded border border-line-strong bg-card px-1.5 font-mono text-xs leading-5 text-fg"
      >{{ piece.text }}</span>
      <template v-else>{{ piece.text }}</template>
    </template>
  </p>
</template>
