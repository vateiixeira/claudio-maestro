<script setup lang="ts">
import { computed, nextTick, onMounted, ref, useId, watch } from 'vue'
import { editFact, forgetFact, getMemory, getMemoryHistory, rememberFact, undoMemory } from '../../api/bots'
import { ApiError, errorMessage, openInEditor } from '../../api/http'
import { fill } from '../../bots/texts'
import { CHATS_HOME } from '../../bots/textsPage'
import {
  HISTORY_ADDED, HISTORY_ADDED_MANY, HISTORY_AUTHOR_A_CHAT, HISTORY_AUTHOR_BOT, HISTORY_AUTHOR_CHAT, HISTORY_AUTHOR_OWNER, HISTORY_AUTHOR_TIDY_UP, HISTORY_CHANGED_MANY, HISTORY_EDITED, HISTORY_EMPTY,
  HISTORY_FORGOT, HISTORY_FORGOT_MANY, HISTORY_NOTHING_TO_UNDO, HISTORY_TODAY, HISTORY_UNDO, HISTORY_YESTERDAY, MEMORY_ADD, MEMORY_ADD_PLACEHOLDER,
  MEMORY_CANCEL, MEMORY_EDIT, MEMORY_EMPTY, MEMORY_FACT_LABEL, MEMORY_FORGET, MEMORY_FORGOTTEN, MEMORY_LINES, MEMORY_NO_FACT, MEMORY_SAVE,
  MEMORY_SOURCE, MEMORY_TAB_FACTS, MEMORY_TAB_HISTORY, MEMORY_TOPIC_FILES, SOUL_OPEN_AS_FILE, SOUL_READING,
} from '../../bots/textsSoul'
import { useBotRoutinesStore } from '../../stores/botRoutines'
import { useBotsStore } from '../../stores/bots'
import { useNoticeStore } from '../../stores/notice'
import type { BotMemory, BotMemoryChange, BotMemoryFact } from '../../types/api'
import { BTN, BTN_PRIMARY, BTN_QUIET, ERROR } from '../ui/buttonStyles'

// The memory of a bot: what it knows (the facts of its MEMORY.md, which the person can add, edit and forget) and the history of
// the changes, which can be undone. Every refusal shows the message of the backend; a fact that is gone reads the list again.
// `openHistory` (from `?section=memory-history`) opens the panel on the History, also when it turns on with the panel already open.
const props = defineProps<{ botId: string; openHistory?: boolean }>()

const store = useBotsStore()
const routines = useBotRoutinesStore()
const notices = useNoticeStore()

const tab = ref<'facts' | 'history'>('facts')
const memory = ref<BotMemory | null>(null)
const history = ref<BotMemoryChange[] | null>(null)
const newText = ref('')
const addId = useId()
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

const TABS = [{ tab: 'facts', label: MEMORY_TAB_FACTS }, { tab: 'history', label: MEMORY_TAB_HISTORY }] as const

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
  const botId = props.botId
  if (!(await run(() => forgetFact(botId, fact.line)))) return
  notices.show(MEMORY_FORGOTTEN, { label: HISTORY_UNDO, run: () => bringBack(botId, fact) })
}

/**
 * Undoes the forgetting by its entry in the history, which puts the line back as it was. Without the entry (many changes after it)
 * the fact is written again. The panel may be closed by now, so whoever shows the memory reads it again by its version.
 */
async function bringBack(botId: string, fact: BotMemoryFact) {
  try {
    const entry = (await getMemoryHistory(botId))
      .find((item) => !item.undone_at && !item.added.length && item.removed.length === 1 && item.removed[0]!.includes(fact.text))
    if (entry) await undoMemory(botId, entry.id)
    else await rememberFact(botId, fact.text)
    routines.memoryVersion = { ...routines.memoryVersion, [botId]: (routines.memoryVersion[botId] ?? 0) + 1 }
  } catch (e) {
    notices.show(e instanceof ApiError && e.data?.code === 'bot_memory_undo_stale' ? HISTORY_NOTHING_TO_UNDO : errorMessage(e))
  }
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

/** The chat of an entry: its title when the author has one (or the chat is still in the store), else "Uma conversa". */
function chatName(entry: BotMemoryChange): string {
  let title = entry.author.title
  const sessionId = entry.author.sessionId
  // The Home Chat is "Conversa principal": the title saved with the old entries is the text of the kickoff.
  if (entry.author.home === true || (typeof sessionId === 'string' && sessionId === store.byId(props.botId)?.chat_session_id)) {
    return CHATS_HOME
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
  <section data-test="memory-panel" class="flex flex-col gap-4">
    <div role="tablist" class="flex items-center gap-5 border-b border-line">
      <button
        v-for="option in TABS"
        :id="`bot-memory-tab-${option.tab}`"
        :key="option.tab"
        type="button"
        role="tab"
        :data-test="`memory-tab-${option.tab}`"
        :aria-selected="tab === option.tab"
        aria-controls="bot-memory-tabpanel"
        class="-mb-px h-10 cursor-pointer border-0 border-b-2 bg-transparent px-0 text-sm focus-visible:outline-2 focus-visible:outline-primary pointer-coarse:h-11"
        :class="tab === option.tab ? 'border-primary font-semibold text-fg' : 'border-transparent font-medium text-fg-muted hover:text-fg'"
        @click="select(option.tab)"
      >{{ option.label }}</button>
      <span v-if="memory && tab === 'facts'" data-test="memory-lines" class="ml-auto text-[0.8125rem] text-fg-muted tabular-nums">{{ fill(MEMORY_LINES, { count: memory.lines, cap: memory.cap }) }}</span>
    </div>

    <div id="bot-memory-tabpanel" role="tabpanel" :aria-labelledby="`bot-memory-tab-${tab}`" class="flex flex-col gap-4">
      <template v-if="tab === 'facts'">
        <div class="flex flex-col gap-1.5">
          <label :for="addId" class="text-sm font-medium text-fg">{{ MEMORY_ADD }}</label>
          <div class="flex items-center gap-2">
            <input
              :id="addId"
              v-model="newText"
              data-test="memory-add"
              type="text"
              autocomplete="off"
              :placeholder="MEMORY_ADD_PLACEHOLDER"
              class="field h-10 grow text-sm"
              @keydown.enter="remember"
            />
            <button v-if="hasWords" type="button" data-test="memory-add-save" :disabled="busy" :class="BTN_PRIMARY" @click="remember()">{{ MEMORY_SAVE }}</button>
          </div>
        </div>
        <p v-if="error" data-test="memory-error" role="alert" :class="ERROR">{{ error }}</p>

        <p v-if="!memory && !error" data-test="memory-loading" class="m-0 text-sm text-fg-muted">{{ fill(SOUL_READING, { file: 'MEMORY.md' }) }}</p>
        <template v-else-if="memory">
          <p v-if="memory.facts.length === 0" data-test="memory-empty" class="m-0 text-sm text-fg-muted">{{ MEMORY_EMPTY }}</p>
          <ul v-else :aria-label="MEMORY_FACT_LABEL" class="m-0 flex list-none flex-col border-t border-line p-0">
            <li v-for="fact in memory.facts" :key="fact.line" data-test="memory-fact" class="border-b border-line">
              <div v-if="editingLine === fact.line" class="flex flex-col gap-3 py-3">
                <textarea
                  ref="editInput"
                  v-model="editText"
                  data-test="memory-fact-input"
                  :readonly="busy"
                  :aria-label="MEMORY_FACT_LABEL"
                  class="field field-grow resize-y text-sm"
                  style="--rows: 2"
                  @keydown="onEditKey(fact, $event)"
                />
                <div class="flex justify-end gap-2">
                  <button type="button" data-test="memory-fact-cancel" :class="BTN" @click="cancelEdit">{{ MEMORY_CANCEL }}</button>
                  <button type="button" data-test="memory-fact-save" :disabled="busy || editText.trim() === ''" :class="BTN_PRIMARY" @click="saveEdit(fact)">{{ MEMORY_SAVE }}</button>
                </div>
              </div>
              <div v-else class="flex flex-wrap items-start gap-x-3 py-2">
                <div class="flex min-w-48 grow basis-0 flex-col gap-0.5 py-1.5">
                  <span data-test="memory-fact-text" class="text-sm leading-relaxed break-words text-fg">{{ fact.text }}</span>
                  <span v-if="fact.source" data-test="memory-fact-source" class="text-[0.8125rem] text-fg-muted">{{ fill(MEMORY_SOURCE, { source: fact.source }) }}</span>
                </div>
                <div class="-mr-2.5 ml-auto flex shrink-0">
                  <button type="button" data-test="memory-fact-edit" :class="BTN_QUIET" @click="startEdit(fact)">{{ MEMORY_EDIT }}</button>
                  <button type="button" data-test="memory-fact-forget" :class="BTN_QUIET" @click="forget(fact)">{{ MEMORY_FORGET }}</button>
                </div>
              </div>
            </li>
          </ul>

          <div v-if="memory.topics.length" data-test="memory-topics" class="flex flex-col">
            <h3 class="m-0 border-b border-line pb-2 text-sm font-semibold text-fg">{{ MEMORY_TOPIC_FILES }}</h3>
            <ul class="m-0 flex list-none flex-col p-0">
              <li v-for="topic in memory.topics" :key="topic.path" class="border-b border-line">
                <button
                  type="button"
                  data-test="memory-topic"
                  class="flex min-h-10 w-full cursor-pointer items-center border-0 bg-transparent px-0 text-left text-sm break-words text-fg hover:bg-panel focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary pointer-coarse:min-h-11"
                  @click="open(topic.path)"
                >{{ topic.name }}</button>
              </li>
            </ul>
          </div>
          <button type="button" data-test="memory-open-file" class="-ml-2.5 self-start" :class="BTN_QUIET" @click="open(memory.path)">{{ SOUL_OPEN_AS_FILE }}</button>
        </template>
      </template>

      <template v-else>
        <p v-if="historyError" data-test="history-error" role="alert" :class="ERROR">{{ historyError }}</p>
        <p v-if="history && history.length === 0" data-test="history-empty" class="m-0 text-sm text-fg-muted">{{ HISTORY_EMPTY }}</p>
        <section v-for="day in days" :key="day.key" data-test="history-day" class="flex flex-col">
          <h3 data-test="history-day-title" class="m-0 border-b border-line pb-2 text-sm font-semibold text-fg">{{ day.title }}</h3>
          <ul class="m-0 flex list-none flex-col p-0">
            <li v-for="entry in day.entries" :key="entry.id" data-test="history-entry" class="flex items-start gap-2 border-b border-line py-2">
              <div class="flex min-w-0 grow flex-col gap-0.5 py-1.5">
                <span data-test="history-what" class="text-sm leading-relaxed break-words" :class="entry.undone_at ? 'text-fg-subtle line-through' : 'text-fg'">{{ what(entry) }}</span>
                <span class="text-[0.8125rem] text-fg-muted">
                  <span data-test="history-author">{{ author(entry) }}</span>, {{ time(entry) }}
                </span>
              </div>
              <button v-if="!entry.undone_at" type="button" data-test="history-undo" :class="BTN_QUIET" @click="undo(entry)">{{ HISTORY_UNDO }}</button>
            </li>
          </ul>
        </section>
      </template>
    </div>
  </section>
</template>
