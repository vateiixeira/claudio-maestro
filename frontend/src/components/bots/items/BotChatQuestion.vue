<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink, useRouter } from 'vue-router'
import { commentItem, showItem } from '../../../api/botItems'
import { ApiError, errorMessage } from '../../../api/http'
import { dropHeld } from '../../../bots/itemAsk'
import { newRequestId } from '../../../bots/itemComments'
import { fill } from '../../../bots/texts'
import {
  ITEM_ASK_CHAT_OPEN, ITEM_ASK_CHAT_PAUSED, ITEM_ASK_CHAT_TITLE, ITEM_ASK_OTHER_LABEL, ITEM_ASK_SENDING, ITEM_ASK_SEND_OTHER, ITEM_ASK_YOUR_ANSWER,
} from '../../../bots/textsItems'
import { renderMarkdown } from '../../../conversation/markdown'
import { useBotItemsStore } from '../../../stores/botItems'
import type { BotItem } from '../../../types/api'
import BotItemQuestion from './BotItemQuestion.vue'

// The question of an item in Needs you as a card at the end of the bot's chat, in the frame of the questions the Claude asks. It is
// the same question the page of the item shows (`BotItemQuestion`, with the same picks held), and the answer takes the same way: a
// comment on the item, which the bot gets in its item mail. It does not hold the conversation: the message field stays free.
const props = defineProps<{
  /** As the list of Needs you gives it. */
  item: BotItem
  botName: string
  paused: boolean
}>()

const store = useBotItemsStore()
const router = useRouter()

const eventId = computed(() => props.item.question?.eventId ?? '')
const link = computed(() => `/itens/${props.item.number}`)

// Which decisions still wait is only in the full view, and only matters with more than one.
const full = ref<BotItem | null>(null)
let alive = true
onBeforeUnmount(() => { alive = false })
watch([() => props.item.uid, eventId, () => props.item.version], async ([uid]) => {
  if ((props.item.question?.decisions?.length ?? 0) < 2) return
  try {
    const read = (await showItem(uid)).item
    if (alive && read.uid === props.item.uid) full.value = read
  } catch {
    // The summary is enough to answer: every decision shows as open.
  }
}, { immediate: true })
const shown = computed(() => (full.value?.uid === props.item.uid && full.value.question?.eventId === eventId.value ? full.value : props.item))

// Answered from here: the card goes at once, without waiting for the list to be read again.
const answered = ref<string | null>(null)
const sending = ref(false)
const error = ref<string | null>(null)
const draft = ref('')
watch([() => props.item.uid, eventId], () => {
  error.value = null
  draft.value = ''
})

// The same answer sent again keeps its id, so one that did arrive is never made twice.
let last: { key: string; requestId: string } | null = null

async function send(answer: { text: string; answers: string; skipped: string[] }) {
  if (sending.value || props.paused) return
  const uid = props.item.uid
  const key = JSON.stringify([uid, answer])
  if (last?.key !== key) last = { key, requestId: newRequestId() }
  sending.value = true
  error.value = null
  try {
    store.applyWrite(await commentItem(uid, {
      text: answer.text, answers: answer.answers, request_id: last.requestId, ...(answer.skipped.length ? { skipped: answer.skipped } : {}),
    }))
    dropHeld(uid, answer.answers)
    answered.value = answer.answers
  } catch (failure) {
    error.value = errorMessage(failure)
    // The question is not the one on screen any more (replaced, answered elsewhere, the item closed): the list says what is left.
    if (!(failure instanceof ApiError) || failure.status < 400 || failure.status >= 500) return
  } finally {
    sending.value = false
  }
  void store.reloadNeedsYou()
}

function sendDraft() {
  const text = draft.value.trim()
  if (text) void send({ text, answers: eventId.value, skipped: [] })
}

// 1 to 9 pick an answer while the focus is on the card.
const questionRef = ref<InstanceType<typeof BotItemQuestion> | null>(null)
function onKeydown(event: KeyboardEvent) {
  if (questionRef.value?.handleKey(event)) event.stopPropagation()
}
</script>

<template>
  <section
    v-if="item.question && answered !== eventId"
    data-test="chat-question"
    data-prompt-card
    tabindex="-1"
    :aria-label="fill(ITEM_ASK_CHAT_TITLE, { bot: botName })"
    class="flex flex-col gap-3 rounded-xl border border-secondary/50 bg-panel p-3.5 focus-visible:outline-2 focus-visible:outline-primary"
    @keydown="onKeydown"
  >
    <div class="flex items-start gap-2">
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" class="mt-0.5 shrink-0 text-secondary" aria-hidden="true"><circle cx="12" cy="12" r="10" /><path d="M9.1 9a3 3 0 0 1 5.8 1c0 2-3 3-3 3" /><line x1="12" y1="17" x2="12" y2="17.01" /></svg>
      <div class="min-w-0">
        <p class="m-0 font-semibold text-secondary-soft">{{ fill(ITEM_ASK_CHAT_TITLE, { bot: botName }) }}</p>
        <RouterLink
          data-test="chat-question-item"
          :to="link"
          :title="ITEM_ASK_CHAT_OPEN"
          class="text-sm text-fg-muted no-underline hover:text-fg hover:underline focus-visible:outline-2 focus-visible:outline-primary [overflow-wrap:anywhere]"
        ><span class="font-mono text-xs text-fg-subtle">#{{ item.number }}</span> {{ item.title }}</RouterLink>
      </div>
    </div>

    <BotItemQuestion
      v-if="item.question.decisions?.length"
      ref="questionRef"
      :item="shown"
      :bot-name="botName"
      :disabled="sending || paused"
      @answer="send"
      @to-box="router.push(link)"
    />
    <!-- No quick replies: the words of the bot, and the answer right here. -->
    <form v-else class="flex flex-col gap-2" @submit.prevent="sendDraft">
      <div class="markdown text-sm" v-html="renderMarkdown(item.question.text)" />
      <div class="flex items-center gap-2">
        <input
          v-model="draft"
          type="text"
          data-test="chat-question-text"
          :disabled="sending || paused"
          :placeholder="ITEM_ASK_YOUR_ANSWER"
          :aria-label="ITEM_ASK_OTHER_LABEL"
          class="h-9 min-w-0 flex-1 rounded-lg border border-line-strong bg-card px-2.5 text-sm text-fg placeholder:text-fg-subtle focus-visible:outline-2 focus-visible:outline-primary"
        >
        <button
          type="submit"
          data-test="chat-question-send"
          :disabled="sending || paused || !draft.trim()"
          class="h-9 shrink-0 cursor-pointer rounded-lg border-0 bg-primary px-3 text-sm font-medium text-primary-fg hover:opacity-90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-40"
        >{{ sending ? ITEM_ASK_SENDING : ITEM_ASK_SEND_OTHER }}</button>
      </div>
    </form>

    <p v-if="paused" role="status" class="m-0 text-xs text-fg-muted">{{ ITEM_ASK_CHAT_PAUSED }}</p>
    <p v-if="error" role="alert" class="m-0 text-sm text-diff-del-fg">{{ error }}</p>
  </section>
</template>
