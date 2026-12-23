<script setup lang="ts">
import { computed, inject, ref } from 'vue'
import { MESSAGE_FOCUS_KEY } from '../../conversation/find'
import { dispatchTitles, MAIL_ROWS, senderLabel, typeWord } from '../../orchestration/mail'
import { SESSION_ID_KEY } from '../../stores/changesPanel'
import { fill } from '../../bots/texts'
import {
  REQUEST_ASKED, REQUEST_BOTS_OFF, REQUEST_COULD_NOT_TAKE, REQUEST_HANDED_TO, REQUEST_MESSAGE_FROM, REQUEST_NOT_SENT_TO, REQUEST_PAUSED,
} from '../../bots/textsChat'
import { useBotsStore } from '../../stores/bots'
import { useOrchestrationStore } from '../../stores/orchestration'
import { useSessionsStore } from '../../stores/sessions'
import type { BotRequest, OriginMessage, UserItem } from '../../types/conversation'
import BotAvatar from '../bots/BotAvatar.vue'

defineOptions({ inheritAttrs: false })

// A card of the mail of agents that the orchestration handed to this conversation (a worker's report, a question of the
// coordinator): one compact row per message, with the arrow to read the whole card. It is not something the person
// typed, so it has no bubble on the right.
const props = defineProps<{ item: UserItem }>()

const store = useOrchestrationStore()
const sessionId = inject(SESSION_ID_KEY, null)
const focus = inject(MESSAGE_FOCUS_KEY, ref<string | null>(null))
const highlighted = computed(() => focus.value === props.item.id)

const messages = computed(() => props.item.origin?.messages ?? [])
const shown = computed(() => messages.value.slice(0, MAIL_ROWS))
const hidden = computed(() => Math.max(messages.value.length - MAIL_ROWS, 0))
const pointer = computed(() => props.item.origin?.pointer === true)

// The Task a worker worked on, by dispatch (also the ones already finished); only the dock of the coordinator conversation knows it.
const titles = computed(() => dispatchTitles(sessionId ? store.docks[sessionId.value] : null))
const bots = useBotsStore()
const sessions = useSessionsStore()
// The bot whose chat this is (null in a conversation that is no bot's).
const ownBotId = computed(() => (sessionId ? sessions.find(sessionId.value)?.bot?.id ?? null : null))
const botName = (key: string) => bots.byId(key)?.name ?? bots.bots.find((bot) => bot.name === key)?.name
function sender(message: OriginMessage): string {
  const named = message.bot_request?.fromBot?.name
  return named ?? senderLabel(message.from, (id) => titles.value.get(id), botName)
}

const VERBS: Record<BotRequest['verb'], string> = { asked: REQUEST_ASKED, handed_to: REQUEST_HANDED_TO, not_sent_to: REQUEST_NOT_SENT_TO }
const BOTS_OFF_REASONS = new Set(['bots_off', 'bots_disabled', 'disabled'])

/** The line of a request between bots: the other bot (the one asked, or the one that asked when this chat is the one asked) and the verb. */
function requestLine(request: BotRequest) {
  const received = ownBotId.value !== null && request.toBot?.id === ownBotId.value
  const bot = received ? request.fromBot : request.toBot
  // A bot that was deleted has only its name left, and one that is not known has nothing: no face to draw, maybe no name.
  const face = bot?.mascot && bot.color ? { name: bot.name, mascot: bot.mascot, color: bot.color } : null
  return { verb: received ? REQUEST_MESSAGE_FROM : VERBS[request.verb], name: bot?.name ?? '', face }
}

/** Why a request did not arrive, when it did not (dropped or failed); null while it is on its way or was answered. */
function requestReason(request: BotRequest): string | null {
  if (request.state !== 'dropped' && request.state !== 'failed') return null
  if (request.reason === 'paused') return fill(REQUEST_PAUSED, { bot: request.toBot?.name ?? '' })
  if (request.reason && BOTS_OFF_REASONS.has(request.reason)) return REQUEST_BOTS_OFF
  return fill(REQUEST_COULD_NOT_TAKE, { bot: request.toBot?.name ?? '' })
}

const requests = computed(() => shown.value.flatMap((message) => {
  const request = message.bot_request
  const line = request ? requestLine(request) : null
  return request ? [{ id: message.id, state: request.state, reason: requestReason(request), ...line }] : []
}))

const open = ref(false)
const panelId = computed(() => `agent-mail-${props.item.id}`)
</script>

<template>
  <div
    v-bind="$attrs"
    data-test="agent-mail-row"
    :data-item-id="item.id"
    :data-highlighted="highlighted ? 'true' : undefined"
    tabindex="-1"
    class="flex w-full flex-col gap-1 rounded-lg border border-line bg-card/60 px-3 py-1.5 text-[0.8125rem] outline-none"
    :class="highlighted ? 'ring-2 ring-primary' : ''"
  >
    <span class="sr-only">Mensagem entre agentes:</span>
    <div v-for="(message, index) in shown" :key="message.id" data-test="agent-mail-message" class="flex min-h-6 items-center gap-2">
      <span data-test="agent-mail-sender" class="max-w-[14rem] shrink-0 truncate font-medium text-fg">{{ sender(message) }}</span>
      <span data-test="agent-mail-type" class="shrink-0 rounded border border-line-strong px-1.5 text-xs leading-4 text-fg-muted">{{ typeWord(message.type) }}</span>
      <span class="min-w-0 grow truncate text-fg-muted">
        <span data-test="agent-mail-subject" class="text-fg">{{ message.subject }}</span>
        <template v-if="message.first_line">{{ ', ' }}<span data-test="agent-mail-first-line">{{ message.first_line }}</span></template>
      </span>
      <button
        v-if="index === 0"
        type="button"
        data-test="agent-mail-toggle"
        :aria-expanded="open"
        :aria-controls="panelId"
        :aria-label="open ? 'Recolher a mensagem' : 'Ler a mensagem inteira'"
        :title="open ? 'Recolher a mensagem' : 'Ler a mensagem inteira'"
        class="flex size-7 pointer-coarse:size-11 shrink-0 cursor-pointer items-center justify-center rounded border-none bg-transparent text-fg-muted hover:bg-elevated hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
        @click="open = !open"
      >
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" class="transition-transform" :class="open ? 'rotate-180' : ''" aria-hidden="true"><path d="m6 9 6 6 6-6" /></svg>
      </button>
    </div>
    <div
      v-for="request in requests"
      :key="`request-${request.id}`"
      data-test="bot-request"
      :data-state="request.state ?? undefined"
      class="flex min-h-6 flex-wrap items-center gap-x-2 text-fg-muted"
    >
      <BotAvatar v-if="request.face" :bot="request.face" :size="16" />
      <span data-test="bot-request-verb">{{ request.verb }}</span>
      <span v-if="request.name" data-test="bot-request-name" class="font-medium text-fg">{{ request.name }}</span>
      <span v-if="request.reason" data-test="bot-request-reason" class="text-fg-subtle">{{ request.reason }}</span>
    </div>
    <p v-if="hidden" data-test="agent-mail-more" class="m-0 text-fg-subtle">Mais {{ hidden }}, {{ messages.length }} mensagens ao todo</p>
    <p v-if="pointer" data-test="agent-mail-pointer" class="m-0 text-fg-subtle">Mensagem grande demais para aparecer aqui: o agente lê inteira</p>
    <pre
      v-if="open"
      :id="panelId"
      data-test="agent-mail-text"
      class="m-0 max-h-72 overflow-auto rounded-md border border-line bg-bg px-3 py-2 font-mono text-xs leading-relaxed whitespace-pre-wrap break-words text-fg"
    >{{ item.text }}</pre>
  </div>
</template>
