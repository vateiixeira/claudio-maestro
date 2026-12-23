<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { getRoundPrompts } from '../../api/bots'
import { ApiError } from '../../api/http'
import { useEventSocket } from '../../api/socket'
import { botRoute } from '../../bots/routes'
import { ROUND_ALREADY_ANSWERED, ROUND_PROMPT_FROM } from '../../bots/textsChat'
import { promptKey } from '../../conversation/liveItems'
import { useSessionsStore } from '../../stores/sessions'
import type { BotRoundPrompts, Session } from '../../types/api'
import type { WsEvent } from '../../types/events'
import AutomationCalendarIcon from '../automations/AutomationCalendarIcon.vue'
import PromptCards from '../conversation/PromptCards.vue'

// The permission requests the rounds of a bot wait on, shown in its Home Chat. Each is answered in the conversation of its
// round: nothing here touches the conversation on screen. Nothing shows while there is none.

const props = defineProps<{ botId: string }>()
const emit = defineEmits<{ count: [requests: number] }>()

const sessions = useSessionsStore()
const socket = useEventSocket()

const rounds = shallowRef<BotRoundPrompts[]>([])
const count = computed(() => rounds.value.reduce((sum, round) => sum + round.prompts.length, 0))
watch(count, (requests) => emit('count', requests), { immediate: true })

// What the first answer had was already waiting; only what shows up after it enters with a motion.
const history = shallowRef<ReadonlySet<string> | null>(null)
const isLive = (key: string) => history.value !== null && !history.value.has(key)

// A read that fails is tried again a few times: without it a request would stay out of sight until the next event.
const RETRY_MS = 3000
const RETRIES = 3
let retries = 0
let retryTimer: ReturnType<typeof setTimeout> | undefined

// Only the newest read may write: an older answer, one of before the person answered and one of another bot are dropped.
let ticket = 0
async function load() {
  const mine = ++ticket
  clearTimeout(retryTimer)
  try {
    const list = await getRoundPrompts(props.botId)
    if (mine !== ticket) return
    history.value ??= new Set(list.flatMap((round) => round.prompts.map((p) => promptKey(p.prompt_id))))
    rounds.value = list
    retries = 0
  } catch (e) {
    if (mine !== ticket) return
    // The bot is gone: nothing of it waits. Any other failure keeps what is on screen.
    if (e instanceof ApiError && e.status === 404) rounds.value = []
    else if (retries < RETRIES) {
      retries++
      retryTimer = setTimeout(() => void load(), RETRY_MS)
    }
  }
}

// Changes that come together are read once.
const COALESCE_MS = 150
let timer: ReturnType<typeof setTimeout> | null = null
function cancelScheduled() {
  if (timer) clearTimeout(timer)
  timer = null
  clearTimeout(retryTimer)
}
function reloadSoon() {
  timer ??= setTimeout(() => {
    timer = null
    retries = 0
    void load()
  }, COALESCE_MS)
}

watch(() => props.botId, () => {
  cancelScheduled()
  retries = 0
  rounds.value = []
  history.value = null
  void load()
}, { immediate: true })

// Any conversation of the bot but the Home Chat: the lists stop saying a round is one when its run leaves the history.
const mayBeRound = (session: Session) => session.bot?.id === props.botId && !session.bot.home

// Every request of a round, the second one of the same round included, is told by these events. A conversation no list knows
// yet may be a round just opened.
function onPrompt(event: WsEvent) {
  const id = event.session_id
  if (!id) return
  const session = sessions.find(id)
  if (!session || mayBeRound(session)) reloadSoon()
}

// The summaries of the rounds cover what has no event of its own, as a process that went away with a request open.
const pending = computed(() => sessions.withBots
  .filter((s) => mayBeRound(s) && (s.pending_permission || s.pending_kind))
  .map((s) => `${s.session_id}:${s.pending_permission?.prompt_id ?? ''}:${s.pending_kind ?? ''}`)
  .sort()
  .join('|'))
watch(pending, reloadSoon)

const offs = [
  socket.on('prompt.request', onPrompt),
  socket.on('prompt.resolved', onPrompt),
  // Events sent while the socket was down are lost.
  socket.onOpen(reloadSoon),
]

// "Já respondido" outlives the card, which would otherwise leave without a word.
const NOTICE_MS = 4000
const notice = ref<string | null>(null)
let noticeTimer: ReturnType<typeof setTimeout> | undefined

function resolved(sessionId: string, promptId: string, already?: boolean) {
  // A read on its way was asked before the answer and would bring the card back.
  ticket++
  rounds.value = rounds.value
    .map((round) => (round.sessionId === sessionId ? { ...round, prompts: round.prompts.filter((p) => p.prompt_id !== promptId) } : round))
    .filter((round) => round.prompts.length > 0)
  if (already) {
    notice.value = ROUND_ALREADY_ANSWERED
    clearTimeout(noticeTimer)
    noticeTimer = setTimeout(() => { notice.value = null }, NOTICE_MS)
  }
  cancelScheduled()
  retries = 0
  void load()
}

onBeforeUnmount(() => {
  ticket++
  cancelScheduled()
  clearTimeout(noticeTimer)
  offs.forEach((off) => off())
})
</script>

<template>
  <div v-if="rounds.length" data-test="round-prompts" class="flex min-w-0 flex-col gap-4">
    <div v-for="round in rounds" :key="round.sessionId" data-test="round-prompt" role="group" :aria-label="`${ROUND_PROMPT_FROM}: ${round.title}`" class="flex min-w-0 flex-col gap-2">
      <p class="m-0 flex min-w-0 items-center gap-1.5 text-[0.8125rem] text-fg-muted sm:ml-10">
        <AutomationCalendarIcon class="shrink-0" />
        <span class="shrink-0">{{ ROUND_PROMPT_FROM }}</span>
        <RouterLink
          data-test="round-title"
          :to="botRoute(botId, round.sessionId)"
          class="min-w-0 truncate rounded text-fg underline decoration-line-strong underline-offset-4 pointer-coarse:py-3 hover:decoration-fg focus-visible:outline-2 focus-visible:outline-primary"
        >{{ round.title }}</RouterLink>
      </p>
      <PromptCards
        :session-id="round.sessionId"
        :prompts="round.prompts"
        :is-live="isLive"
        @resolved="(promptId, already) => resolved(round.sessionId, promptId, already)"
      />
    </div>
  </div>
  <!-- Always here: a live region that comes into the page with its words is not announced by every screen reader. -->
  <p data-test="round-prompts-notice" role="status" class="m-0" :class="notice ? 'text-xs text-fg-muted sm:ml-10' : 'sr-only'">{{ notice }}</p>
</template>
