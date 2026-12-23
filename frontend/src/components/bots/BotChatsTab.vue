<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { createBotChat } from '../../api/bots'
import { errorMessage } from '../../api/http'
import { CHAT_KIND_AUTOMATION } from '../../automations/textsLinks'
import { asksPerson, useChatFailed, useChatRests } from '../../bots/botWaiting'
import { botRoute } from '../../bots/routes'
import { ROW_UNREAD, fill } from '../../bots/texts'
import {
  CHATS_CLOSED_ON, CHATS_CLOSED_TITLE, CHATS_EMPTY, CHATS_HIDE_CLOSED, CHATS_HOME, CHATS_KIND_SIDE, CHATS_LOADING, CHATS_NEW,
  CHATS_NO_MATCH, CHATS_READ_FAILED, CHATS_SEARCH, CHATS_SEARCH_RETRY, CHATS_SHOW_CLOSED, CHATS_SHOW_MORE_WORKERS_ONE,
  CHATS_SHOW_MORE_WORKERS_OTHER, CHATS_UNTITLED, CHATS_WORKERS, WORKER_FAILED, WORKER_FINISHED, WORKER_IDLE, WORKER_NEEDS_YOU,
  WORKER_OUT_OF_CONTACT, WORKER_STARTING, WORKER_STOPPED, WORKER_UNKNOWN, WORKER_WORKING,
} from '../../bots/textsPage'
import { formatElapsedShort } from '../../format'
import { useBotsStore } from '../../stores/bots'
import type { Bot, BotChat, BotChatWorker } from '../../types/api'
import AutomationCalendarIcon from '../automations/AutomationCalendarIcon.vue'
import DisplayStateIcon from '../DisplayStateIcon.vue'
import { BTN, BTN_PRIMARY, BTN_QUIET, ERROR, FILTER_FIELD } from '../ui/buttonStyles'
import GroupHeader from '../ui/GroupHeader.vue'

// The "Conversas" tab of the panel: the chats of the bot (the Home Chat first, then the side ones), each one with the workers it
// started under it. The search is on this screen, over titles already read. "Mostrar encerradas" reads the closed chats
// too, apart and only to look at.
const props = defineProps<{ bot: Bot }>()

const route = useRoute()
const router = useRouter()
const store = useBotsStore()

const WORKERS_SHOWN = 3

const query = ref('')
const showClosed = ref(false)
const loading = ref(false)
const loadError = ref(false)
const error = ref<string | null>(null)
const expanded = ref(new Set<string>())

const chats = computed<BotChat[] | undefined>(() => store.chats[props.bot.id])
const overview = computed(() => store.overview[props.bot.id] ?? null)
const activeChat = computed(() => {
  const chat = route.query.chat
  return typeof chat === 'string' && chat ? chat : props.bot.chat_session_id
})

async function read() {
  loading.value = true
  loadError.value = false
  try {
    await store.loadChats(props.bot.id, showClosed.value)
  } catch {
    loadError.value = true
  } finally {
    loading.value = false
  }
}

onMounted(read)
watch(() => props.bot.id, read)

async function toggleClosed() {
  showClosed.value = !showClosed.value
  await read()
}

// --- Search --------------------------------------------------------------------------------------------

const plain = (text: string) => text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase()
const needle = computed(() => plain(query.value.trim()))

// A chat a run of an automation opened carries that run.
const isRunChat = (chat: BotChat): boolean => !!chat.automation_run

function kindOf(chat: BotChat): string {
  if (isRunChat(chat)) return CHAT_KIND_AUTOMATION
  return chat.home ? CHATS_HOME : CHATS_KIND_SIDE
}

function titleOf(chat: BotChat): string {
  // The backend calls the main chat "Home Chat"; on the screen it has one name everywhere.
  return chat.home ? CHATS_HOME : chat.title || CHATS_UNTITLED
}

const rests = useChatRests()
const failed = useChatFailed()

interface Row {
  chat: BotChat
  workers: BotChatWorker[]
}

function matching(list: BotChat[]): Row[] {
  if (!needle.value) return list.map((chat) => ({ chat, workers: chat.workers }))
  const rows: Row[] = []
  for (const chat of list) {
    if (plain(titleOf(chat)).includes(needle.value)) {
      rows.push({ chat, workers: chat.workers })
      continue
    }
    const workers = chat.workers.filter((worker) => plain(worker.title).includes(needle.value))
    if (workers.length) rows.push({ chat, workers })
  }
  return rows
}

// The Home Chat first, then the side chats in the order the backend gave (the newest first).
const openRows = computed(() => {
  const open = (chats.value ?? []).filter((chat) => !chat.closed)
  return matching([...open.filter((chat) => chat.home), ...open.filter((chat) => !chat.home)])
})
const closedChats = computed(() => (chats.value ?? []).filter((chat) => chat.closed))
const hasSideChats = computed(() => (chats.value ?? []).some((chat) => !chat.home && !chat.closed))

// --- Rows ----------------------------------------------------------------------------------------------

function needsYou(worker: BotChatWorker): boolean {
  return !!worker.sessionId && !!overview.value?.pending.some((item) => asksPerson(item) && item.sessionId === worker.sessionId)
}

const WORKER_LABELS: Record<string, string> = {
  working: WORKER_WORKING,
  starting: WORKER_STARTING,
  start_unknown: WORKER_STARTING,
  idle: WORKER_IDLE,
  finished: WORKER_FINISHED,
  failed: WORKER_FAILED,
  stopped: WORKER_STOPPED,
  out_of_contact: WORKER_OUT_OF_CONTACT,
}

function workerLabel(worker: BotChatWorker): string {
  if (needsYou(worker)) return WORKER_NEEDS_YOU
  return WORKER_LABELS[worker.state] ?? WORKER_UNKNOWN
}

function visibleWorkers(row: Row): BotChatWorker[] {
  return expanded.value.has(row.chat.sessionId) ? row.workers : row.workers.slice(0, WORKERS_SHOWN)
}

function moreWorkers(row: Row): number {
  return expanded.value.has(row.chat.sessionId) ? 0 : Math.max(0, row.workers.length - WORKERS_SHOWN)
}

function expand(chat: BotChat) {
  expanded.value = new Set(expanded.value).add(chat.sessionId)
}

function closedOn(chat: BotChat): string {
  return fill(CHATS_CLOSED_ON, { date: new Date(chat.lastActivityAt * 1000).toLocaleDateString('pt-BR') })
}

async function createChat() {
  error.value = null
  try {
    const created = await createBotChat(props.bot.id)
    void store.reload({ botId: props.bot.id })
    await router.push(botRoute(props.bot.id, created.session_id))
  } catch (e) {
    error.value = errorMessage(e)
  }
}
</script>

<template>
  <div data-test="bot-chats-tab" class="flex flex-col gap-4 px-4 pt-4 pb-8">
    <div class="flex items-center gap-2">
      <input
        v-model="query"
        data-test="chats-search"
        type="search"
        :placeholder="CHATS_SEARCH"
        :aria-label="CHATS_SEARCH"
        :class="[FILTER_FIELD, 'grow']"
      />
      <button
        type="button"
        data-test="chats-new"
        :class="BTN_PRIMARY"
        @click="createChat"
      >{{ CHATS_NEW }}</button>
    </div>

    <p v-if="error" data-test="chats-error" role="alert" :class="ERROR">{{ error }}</p>

    <p v-if="loading && !chats" data-test="chats-loading" class="m-0 text-sm text-fg-muted">{{ CHATS_LOADING }}</p>
    <div v-else-if="loadError && !chats" class="flex flex-col items-start gap-2" role="alert">
      <p :class="ERROR">{{ CHATS_READ_FAILED }}</p>
      <button
        type="button"
        data-test="chats-retry"
        :class="BTN"
        @click="read"
      >{{ CHATS_SEARCH_RETRY }}</button>
    </div>

    <template v-else>
      <ul class="m-0 flex list-none flex-col p-0">
        <li v-for="row in openRows" :key="row.chat.sessionId" data-test="chat-row" class="flex flex-col border-b border-line py-1">
          <RouterLink
            :to="botRoute(bot.id, row.chat.home && row.chat.sessionId === bot.chat_session_id ? null : row.chat.sessionId)"
            data-test="chat-open"
            :aria-current="activeChat === row.chat.sessionId ? 'true' : undefined"
            class="flex flex-col gap-0.5 rounded-lg px-2.5 py-2 text-fg no-underline hover:bg-panel focus-visible:outline-2 focus-visible:outline-primary"
            :class="activeChat === row.chat.sessionId ? 'bg-card' : ''"
          >
            <span class="flex items-center gap-1.5">
              <DisplayStateIcon v-if="row.chat.state" :display="row.chat.state" :quiet="rests(row.chat)" :failed="failed(row.chat)" :size="12" data-test="chat-state" />
              <span data-test="chat-title" class="min-w-0 grow truncate text-sm font-semibold">{{ titleOf(row.chat) }}</span>
              <span v-if="row.chat.unread" data-test="chat-unread" class="size-2 shrink-0 rounded-full bg-info" role="img" :aria-label="ROW_UNREAD" />
              <span class="shrink-0 text-xs text-fg-subtle tabular-nums">{{ formatElapsedShort(row.chat.lastActivityAt) }}</span>
            </span>
            <span class="flex items-center gap-1 text-[0.8125rem] text-fg-muted">
              <AutomationCalendarIcon v-if="isRunChat(row.chat)" data-test="chat-run-icon" :size="11" class="shrink-0" />
              <span data-test="chat-kind">{{ kindOf(row.chat) }}</span>
            </span>
            <span v-if="row.chat.lastSaid" data-test="chat-preview" class="line-clamp-2 text-[0.8125rem] text-fg-muted">{{ row.chat.lastSaid }}</span>
          </RouterLink>
          <ul v-if="row.workers.length" :aria-label="CHATS_WORKERS" class="m-0 mb-1.5 ml-4 flex list-none flex-col gap-0.5 border-l border-line-strong p-0 pl-3">
            <li v-for="worker in visibleWorkers(row)" :key="worker.dispatchId" data-test="worker-row" class="flex min-h-7 min-w-0 items-center gap-1.5 text-[0.8125rem] pointer-coarse:min-h-11">
              <DisplayStateIcon v-if="needsYou(worker)" display="waiting" :size="11" />
              <DisplayStateIcon v-else-if="worker.state === 'working'" display="running" :size="11" />
              <RouterLink
                v-if="worker.sessionId"
                :to="{ name: 'session', params: { id: worker.sessionId } }"
                class="min-w-0 grow truncate rounded text-fg no-underline hover:text-fg-muted focus-visible:outline-2 focus-visible:outline-primary"
              >{{ worker.title }}</RouterLink>
              <span v-else class="min-w-0 grow truncate text-fg">{{ worker.title }}</span>
              <span class="shrink-0" :class="needsYou(worker) ? 'text-secondary-soft' : worker.state === 'working' ? 'text-ok' : worker.state === 'failed' ? 'text-diff-del-fg' : 'text-fg-muted'">{{ workerLabel(worker) }}</span>
            </li>
            <li v-if="moreWorkers(row) > 0">
              <button
                type="button"
                data-test="workers-more"
                :class="[BTN_QUIET, '-ml-2.5']"
                @click="expand(row.chat)"
              >{{ fill(moreWorkers(row) === 1 ? CHATS_SHOW_MORE_WORKERS_ONE : CHATS_SHOW_MORE_WORKERS_OTHER, { count: moreWorkers(row) }) }}</button>
            </li>
          </ul>
        </li>
      </ul>
      <p v-if="needle && openRows.length === 0" data-test="chats-no-match" class="m-0 text-sm text-fg-muted">{{ CHATS_NO_MATCH }}</p>
      <p v-else-if="!needle && chats && !hasSideChats" data-test="chats-empty" class="m-0 text-sm text-fg-muted">{{ CHATS_EMPTY }}</p>

      <button
        type="button"
        data-test="chats-closed-toggle"
        :aria-pressed="showClosed"
        :class="[BTN_QUIET, '-ml-2.5 self-start']"
        @click="toggleClosed"
      >{{ showClosed ? CHATS_HIDE_CLOSED : CHATS_SHOW_CLOSED }}</button>

      <section v-if="showClosed && closedChats.length" :aria-label="CHATS_CLOSED_TITLE" class="flex flex-col">
        <GroupHeader :title="CHATS_CLOSED_TITLE" :count="closedChats.length" />
        <ul class="m-0 flex list-none flex-col p-0">
          <li v-for="chat in closedChats" :key="chat.sessionId" data-test="closed-row" class="border-b border-line py-1">
            <RouterLink
              :to="botRoute(bot.id, chat.sessionId)"
              data-test="chat-open"
              class="flex flex-col gap-0.5 rounded-lg px-2.5 py-2 text-fg-muted no-underline hover:bg-panel focus-visible:outline-2 focus-visible:outline-primary"
            >
              <span class="truncate text-sm font-medium">{{ titleOf(chat) }}</span>
              <span class="text-[0.8125rem]">{{ closedOn(chat) }}</span>
            </RouterLink>
          </li>
        </ul>
      </section>
    </template>
  </div>
</template>
