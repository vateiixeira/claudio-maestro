<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { editFact, forgetFact, getMemory, getMemoryHistory, rememberFact, undoMemory } from '../../api/bots'
import { ApiError, errorMessage, openInEditor } from '../../api/http'
import { fill } from '../../bots/texts'
import { CHATS_HOME } from '../../bots/textsPage'
import {
  HISTORY_ADDED, HISTORY_ADDED_MANY, HISTORY_AUTHOR_A_CHAT, HISTORY_AUTHOR_BOT, HISTORY_AUTHOR_CHAT, HISTORY_AUTHOR_OWNER, HISTORY_AUTHOR_TIDY_UP, HISTORY_CHANGED_MANY, HISTORY_EDITED, HISTORY_EMPTY,
  HISTORY_FORGOT, HISTORY_FORGOT_MANY, HISTORY_NOTHING_TO_UNDO, HISTORY_TODAY, HISTORY_UNDO, HISTORY_YESTERDAY, MEMORY_ADD, MEMORY_ADD_PLACEHOLDER,
  MEMORY_CANCEL, MEMORY_EDIT, MEMORY_EMPTY, MEMORY_FACT_LABEL, MEMORY_FORGET, MEMORY_LINES, MEMORY_NO_FACT, MEMORY_SAVE,
  MEMORY_SOURCE, MEMORY_TAB_FACTS, MEMORY_TAB_HISTORY, MEMORY_TOPIC_FILES, SOUL_OPEN_AS_FILE, SOUL_READING,
} from '../../bots/textsSoul'
import { useBotRoutinesStore } from '../../stores/botRoutines'
import { useBotsStore } from '../../stores/bots'
import type { BotMemory, BotMemoryChange, BotMemoryFact } from '../../types/api'

// The memory of a bot: what it knows (the facts of its MEMORY.md, which the person can add, edit and forget) and the history of
// the changes, which can be undone. Every refusal shows the message of the backend; a fact that is gone reads the list again.
// `openHistory` (from `?section=memory-history`) opens the panel on the History, also when it turns on with the panel already open.
const props = defineProps<{ botId: string; openHistory?: boolean }>()

const store = useBotsStore()
const routines = useBotRoutinesStore()

const tab = ref<'facts' | 'history'>('facts')
const memory = ref<BotMemory | null>(null)
const history = ref<BotMemoryChange[] | null>(null)
const newText = ref('')
const editingLine = ref<string | null>(null)
const editText = ref('')
const error = ref<string | null>(null)
const historyError = ref<string | null>(null)
const busy = ref(false)
const editInput = ref<HTMLTextAreaElement[] | HTMLTextAreaElement | null>(null)

async function loadMemory() {
  try {
    memory.value = await getMemory(props.botId)
  } catch (e) {
    error.value = errorMessage(e)
  }
}

onMounted(loadMemory)

async function loadHistory() {
  try {
    history.value = await getMemoryHistory(props.botId)
  } catch (e) {
    historyError.value = errorMessage(e)
  }
}

async function select(next: 'facts' | 'history') {
  tab.value = next
  if (next === 'history') {
    historyError.value = null
    await loadHistory()
  }
}

watch(() => props.openHistory, (open) => { if (open && tab.value !== 'history') void select('history') }, { immediate: true })

// The memory changed from outside this panel (an undone tidy-up): what is shown is read again, the History only if it was opened.
watch(() => routines.memoryVersion[props.botId], (version, before) => {
  if (version === before) return
  void loadMemory()
  if (history.value !== null || tab.value === 'history') void loadHistory()
})

/** Runs a change of the facts; the answer is the memory as it is now. False when it was refused (the message is on the screen). */
async function run(job: () => Promise<BotMemory>): Promise<boolean> {
  if (busy.value) return false
  busy.value = true
  error.value = null
  try {
    memory.value = await job()
    return true
  } catch (e) {
    error.value = errorMessage(e)
    if (e instanceof ApiError && e.data?.code === 'memory_fact_gone') {
      editingLine.value = null
      await loadMemory()
      // The reading above only writes its own failure; the message of the refusal stays.
      error.value = errorMessage(e)
    }
    return false
  } finally {
    busy.value = false
  }
}

const hasWords = computed(() => newText.value.trim() !== '')

async function remember(event?: KeyboardEvent) {
  if (event?.isComposing) return
  const text = newText.value.trim()
  if (!text) {
    error.value = MEMORY_NO_FACT
    return
  }
  if (await run(() => rememberFact(props.botId, text))) newText.value = ''
}

async function startEdit(fact: BotMemoryFact) {
  editingLine.value = fact.line
  editText.value = fact.text
  error.value = null
  await nextTick()
  const input = Array.isArray(editInput.value) ? editInput.value[0] : editInput.value
  input?.focus()
}

function cancelEdit() {
  editingLine.value = null
}

// Enter saves (Shift+Enter breaks the line) and Esc cancels, as in the Orca.
function onEditKey(fact: BotMemoryFact, event: KeyboardEvent) {
  if (event.isComposing) return
  if (event.key === 'Enter' && !event.shiftKey) {
    event.preventDefault()
    void saveEdit(fact)
  } else if (event.key === 'Escape') {
    cancelEdit()
  }
}

async function saveEdit(fact: BotMemoryFact) {
  const text = editText.value.trim()
  if (!text) {
    error.value = MEMORY_NO_FACT
    return
  }
  if (text === fact.text) {
    cancelEdit()
    return
  }
  if (await run(() => editFact(props.botId, fact.line, text))) cancelEdit()
}

async function forget(fact: BotMemoryFact) {
  await run(() => forgetFact(props.botId, fact.line))
}

async function open(path: string) {
  error.value = null
  try {
    await openInEditor(path)
  } catch (e) {
    error.value = errorMessage(e)
  }
}

// --- History -------------------------------------------------------------------------------------------

function dayKey(date: Date): string {
  return `${date.getFullYear()}-${date.getMonth()}-${date.getDate()}`
}

function dayTitle(date: Date): string {
  const now = new Date()
  if (dayKey(date) === dayKey(now)) return HISTORY_TODAY
  const yesterday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1)
  if (dayKey(date) === dayKey(yesterday)) return HISTORY_YESTERDAY
  return date.toLocaleDateString('pt-BR', { day: 'numeric', month: 'long', ...(date.getFullYear() === now.getFullYear() ? {} : { year: 'numeric' }) })
}

const days = computed(() => {
  const groups: { key: string; title: string; entries: BotMemoryChange[] }[] = []
  for (const entry of history.value ?? []) {
    const date = new Date(entry.at)
    const key = dayKey(date)
    let group = groups.find((item) => item.key === key)
    if (!group) {
      group = { key, title: dayTitle(date), entries: [] }
      groups.push(group)
    }
    group.entries.push(entry)
  }
  return groups
})

function what(entry: BotMemoryChange): string {
  const added = entry.added.length
  const removed = entry.removed.length
  if (added === 1 && removed === 1) return fill(HISTORY_EDITED, { fact: entry.added[0] })
  if (added === 1 && removed === 0) return fill(HISTORY_ADDED, { fact: entry.added[0] })
  if (added === 0 && removed === 1) return fill(HISTORY_FORGOT, { fact: entry.removed[0] })
  if (added > 1 && removed === 0) return fill(HISTORY_ADDED_MANY, { count: added })
  if (added === 0 && removed > 1) return fill(HISTORY_FORGOT_MANY, { count: removed })
  if (added || removed) return fill(HISTORY_CHANGED_MANY, { count: Math.max(added, removed) })
  // Only files of topics changed: name them.
  return entry.files.join(', ')
}

/** The chat of an entry: its title when the author has one (or the chat is still in the store), else "Um chat". */
function chatName(entry: BotMemoryChange): string {
  let title = entry.author.title
  const sessionId = entry.author.sessionId
  // The Home Chat is "Home Chat": the title saved with the old entries is the text of the kickoff.
  if (entry.author.home === true || (typeof sessionId === 'string' && sessionId === store.byId(props.botId)?.chat_session_id)) {
    return fill(HISTORY_AUTHOR_CHAT, { title: CHATS_HOME })
  }
  if (!(typeof title === 'string' && title) && typeof sessionId === 'string') {
    title = store.chats[props.botId]?.find((chat) => chat.sessionId === sessionId)?.title ?? null
  }
  return typeof title === 'string' && title ? fill(HISTORY_AUTHOR_CHAT, { title }) : HISTORY_AUTHOR_A_CHAT
}

function author(entry: BotMemoryChange): string {
  switch (entry.author.kind) {
    case 'person': return HISTORY_AUTHOR_OWNER
    case 'bot': return fill(HISTORY_AUTHOR_BOT, { chat: chatName(entry) })
    case 'tidy-up': return HISTORY_AUTHOR_TIDY_UP
    default: return chatName(entry)
  }
}

const time = (entry: BotMemoryChange) => new Date(entry.at).toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' })

async function undo(entry: BotMemoryChange) {
  if (busy.value) return
  busy.value = true
  historyError.value = null
  try {
    memory.value = await undoMemory(props.botId, entry.id)
    await loadHistory()
  } catch (e) {
    historyError.value = e instanceof ApiError && e.data?.code === 'bot_memory_undo_stale' ? HISTORY_NOTHING_TO_UNDO : errorMessage(e)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section data-test="memory-panel" class="flex flex-col gap-3">
    <div role="tablist" class="flex items-center gap-1">
      <button
        id="bot-memory-tab-facts"
        type="button"
        role="tab"
        data-test="memory-tab-facts"
        :aria-selected="tab === 'facts'"
        aria-controls="bot-memory-tabpanel"
        class="h-8 cursor-pointer rounded-md border-0 bg-transparent px-2.5 text-sm font-semibold focus-visible:outline-2 focus-visible:outline-primary"
        :class="tab === 'facts' ? 'text-fg' : 'font-medium text-fg-muted hover:bg-card hover:text-fg'"
        @click="select('facts')"
      >{{ MEMORY_TAB_FACTS }}</button>
      <button
        id="bot-memory-tab-history"
        type="button"
        role="tab"
        data-test="memory-tab-history"
        :aria-selected="tab === 'history'"
        aria-controls="bot-memory-tabpanel"
        class="h-8 cursor-pointer rounded-md border-0 bg-transparent px-2.5 text-sm font-semibold focus-visible:outline-2 focus-visible:outline-primary"
        :class="tab === 'history' ? 'text-fg' : 'font-medium text-fg-muted hover:bg-card hover:text-fg'"
        @click="select('history')"
      >{{ MEMORY_TAB_HISTORY }}</button>
      <span v-if="memory && tab === 'facts'" data-test="memory-lines" class="ml-auto text-xs text-fg-muted">{{ fill(MEMORY_LINES, { count: memory.lines, cap: memory.cap }) }}</span>
    </div>

    <div id="bot-memory-tabpanel" role="tabpanel" :aria-labelledby="`bot-memory-tab-${tab}`" class="flex flex-col gap-3">
      <template v-if="tab === 'facts'">
        <div class="flex items-center gap-2">
          <input
            v-model="newText"
            data-test="memory-add"
            type="text"
            :placeholder="MEMORY_ADD_PLACEHOLDER"
            :aria-label="MEMORY_ADD"
            class="h-8 min-w-0 grow rounded-md border border-line-strong bg-bg px-2.5 text-sm text-fg placeholder:text-fg-muted focus-visible:outline-2 focus-visible:outline-primary"
            @keydown.enter="remember"
          />
          <button
            v-if="hasWords"
            type="button"
            data-test="memory-add-save"
            :disabled="busy"
            class="h-8 shrink-0 cursor-pointer rounded-lg border-0 bg-primary px-3 text-sm font-semibold text-primary-fg hover:bg-primary-soft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-60"
            @click="remember()"
          >{{ MEMORY_SAVE }}</button>
        </div>
        <p v-if="error" data-test="memory-error" role="alert" class="m-0 text-sm text-diff-del-fg">{{ error }}</p>

        <p v-if="!memory && !error" data-test="memory-loading" class="m-0 text-sm text-fg-muted">{{ fill(SOUL_READING, { file: 'MEMORY.md' }) }}</p>
        <template v-else-if="memory">
          <p v-if="memory.facts.length === 0" data-test="memory-empty" class="m-0 text-sm text-fg-muted">{{ MEMORY_EMPTY }}</p>
          <ul v-else :aria-label="MEMORY_FACT_LABEL" class="m-0 flex list-none flex-col gap-1.5 p-0">
            <li v-for="fact in memory.facts" :key="fact.line" data-test="memory-fact" class="flex flex-col gap-1 rounded-lg border border-line px-3 py-2">
              <div v-if="editingLine === fact.line" class="flex flex-col gap-2">
                <textarea
                  ref="editInput"
                  v-model="editText"
                  data-test="memory-fact-input"
                  rows="2"
                  :readonly="busy"
                  :aria-label="MEMORY_FACT_LABEL"
                  class="w-full resize-y rounded-md border border-line-strong bg-bg px-2.5 py-1.5 text-sm leading-relaxed text-fg focus-visible:outline-2 focus-visible:outline-primary"
                  @keydown="onEditKey(fact, $event)"
                />
                <div class="flex gap-2">
                  <button
                    type="button"
                    data-test="memory-fact-save"
                    :disabled="busy || editText.trim() === ''"
                    class="h-7 cursor-pointer rounded-md border-0 bg-primary px-2.5 text-xs font-semibold text-primary-fg hover:bg-primary-soft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-60"
                    @click="saveEdit(fact)"
                  >{{ MEMORY_SAVE }}</button>
                  <button
                    type="button"
                    data-test="memory-fact-cancel"
                    class="h-7 cursor-pointer rounded-md border border-line-strong bg-transparent px-2.5 text-xs font-medium text-fg hover:bg-card focus-visible:outline-2 focus-visible:outline-primary"
                    @click="cancelEdit"
                  >{{ MEMORY_CANCEL }}</button>
                </div>
              </div>
              <template v-else>
                <span data-test="memory-fact-text" class="text-sm leading-relaxed text-fg">{{ fact.text }}</span>
                <span v-if="fact.source" data-test="memory-fact-source" class="text-xs text-fg-muted">{{ fill(MEMORY_SOURCE, { source: fact.source }) }}</span>
                <div class="flex gap-3">
                  <button
                    type="button"
                    data-test="memory-fact-edit"
                    class="cursor-pointer rounded border-0 bg-transparent p-0 text-xs text-info-soft hover:underline focus-visible:outline-2 focus-visible:outline-primary"
                    @click="startEdit(fact)"
                  >{{ MEMORY_EDIT }}</button>
                  <button
                    type="button"
                    data-test="memory-fact-forget"
                    class="cursor-pointer rounded border-0 bg-transparent p-0 text-xs text-info-soft hover:underline focus-visible:outline-2 focus-visible:outline-primary"
                    @click="forget(fact)"
                  >{{ MEMORY_FORGET }}</button>
                </div>
              </template>
            </li>
          </ul>

          <div v-if="memory.topics.length" data-test="memory-topics" class="flex flex-col gap-1">
            <h3 class="m-0 text-xs font-semibold text-fg-muted">{{ MEMORY_TOPIC_FILES }}</h3>
            <ul class="m-0 flex list-none flex-col gap-0.5 p-0">
              <li v-for="topic in memory.topics" :key="topic.path">
                <button
                  type="button"
                  data-test="memory-topic"
                  class="cursor-pointer rounded border-0 bg-transparent p-0 text-sm text-info-soft hover:underline focus-visible:outline-2 focus-visible:outline-primary"
                  @click="open(topic.path)"
                >{{ topic.name }}</button>
              </li>
            </ul>
          </div>
          <button
            type="button"
            data-test="memory-open-file"
            class="h-7 cursor-pointer self-start rounded-md border border-line-strong bg-transparent px-2.5 text-xs font-medium text-fg hover:bg-card focus-visible:outline-2 focus-visible:outline-primary"
            @click="open(memory.path)"
          >{{ SOUL_OPEN_AS_FILE }}</button>
        </template>
      </template>

      <template v-else>
        <p v-if="historyError" data-test="history-error" role="alert" class="m-0 text-sm text-diff-del-fg">{{ historyError }}</p>
        <p v-if="history && history.length === 0" data-test="history-empty" class="m-0 text-sm text-fg-muted">{{ HISTORY_EMPTY }}</p>
        <section v-for="day in days" :key="day.key" data-test="history-day" class="flex flex-col gap-1.5">
          <h3 data-test="history-day-title" class="m-0 text-xs font-semibold text-fg-muted">{{ day.title }}</h3>
          <ul class="m-0 flex list-none flex-col gap-1.5 p-0">
            <li
              v-for="entry in day.entries"
              :key="entry.id"
              data-test="history-entry"
              class="flex items-start gap-2 rounded-lg border border-line px-3 py-2"
              :class="entry.undone_at ? 'opacity-60' : ''"
            >
              <div class="flex min-w-0 grow flex-col gap-0.5">
                <span data-test="history-what" class="text-sm leading-relaxed text-fg">{{ what(entry) }}</span>
                <span class="text-xs text-fg-muted">
                  <span data-test="history-author">{{ author(entry) }}</span> · {{ time(entry) }}
                </span>
              </div>
              <button
                v-if="!entry.undone_at"
                type="button"
                data-test="history-undo"
                class="h-7 shrink-0 cursor-pointer rounded-md border border-line-strong bg-transparent px-2.5 text-xs font-medium text-fg hover:bg-card focus-visible:outline-2 focus-visible:outline-primary"
                @click="undo(entry)"
              >{{ HISTORY_UNDO }}</button>
            </li>
          </ul>
        </section>
      </template>
    </div>
  </section>
</template>
