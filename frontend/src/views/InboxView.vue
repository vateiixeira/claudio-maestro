<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import ConversationRow from '../components/conversation/ConversationRow.vue'
import FirstSteps from '../components/FirstSteps.vue'
import InboxItemPanel from '../components/inbox/InboxItemPanel.vue'
import InboxItemRow from '../components/inbox/InboxItemRow.vue'
import InboxTriageRow from '../components/inbox/InboxTriageRow.vue'
import LoadStatus from '../components/LoadStatus.vue'
import { errorMessage, markSessionsSeen } from '../api/http'
import { isBareShortcut, overlayOpen } from '../keyboardShortcutGuard'
import { useLoadState } from '../loadState'
import { INBOX_TABS, groupRowsByDate, inInbox, isInboxTab, type InboxTab } from '../conversationList'
import { useBotItemsStore } from '../stores/botItems'
import { useBotsStore } from '../stores/bots'
import { useGitStore } from '../stores/git'
import { useProjectsStore } from '../stores/projects'
import { useSessionsStore } from '../stores/sessions'
import type { BotItem, Session } from '../types/api'

const route = useRoute()
const router = useRouter()
const sessions = useSessionsStore()
const projects = useProjectsStore()
const git = useGitStore()
const bots = useBotsStore()
const botItems = useBotItemsStore()
const loadState = useLoadState()

// The tab comes from `?aba=`; without it (or with one that no longer exists) it opens on the conversations waiting for you.
const tab = computed<InboxTab>(() => {
  const aba = route.query.aba
  return isInboxTab(aba) ? aba : 'pede-voce'
})
function selectTab(id: InboxTab) {
  void router.replace({ query: { ...route.query, aba: id } })
}

const search = ref('')
const projectFilter = ref('')
const error = ref<string | null>(null)
const marking = ref(false)

const visible = computed(() => {
  const q = search.value.trim().toLocaleLowerCase('pt-BR')
  return sessions.withBots.filter((s) =>
    inInbox(s, tab.value)
    && (!projectFilter.value || s.project_id === Number(projectFilter.value))
    && (!q || s.title.toLocaleLowerCase('pt-BR').includes(q)),
  )
})

// A row of the list: a conversation or an item of a bot that waits for you. The items show in the tabs of what waits for you
// and in "Todas", and only while the bots are on.
type Row = { key: string; at: number; session?: Session; item?: BotItem }
const itemsShown = computed(() => bots.settings.enabled && (tab.value === 'pede-voce' || tab.value === 'todas'))
const visibleItems = computed(() => {
  if (!itemsShown.value) return []
  const q = search.value.trim().toLocaleLowerCase('pt-BR')
  return botItems.needsYouAll.filter((item) => {
    if (projectFilter.value && bots.byId(item.owner.botId)?.project_id !== Number(projectFilter.value)) return false
    if (!q) return true
    const botName = (bots.byId(item.owner.botId)?.name ?? item.owner.name ?? '').toLocaleLowerCase('pt-BR')
    return item.title.toLocaleLowerCase('pt-BR').includes(q) || botName.includes(q)
  })
})
// The items come in the same order by time as the conversations (the newest first; on a tie the conversation goes first).
const rows = computed<Row[]>(() => [
  ...visible.value.map((session): Row => ({ key: session.session_id, at: session.last_activity_at, session })),
  ...visibleItems.value.map((item): Row => ({ key: `item-${item.uid}`, at: item.lastActivityAt / 1000, item })),
].sort((a, b) => b.at - a.at))
const groups = computed(() => groupRowsByDate(rows.value, (row) => row.at, new Date(), false))
watch(() => projects.projects.map((p) => p.id), (ids) => ids.forEach((id) => git.ensure(id)), { immediate: true })

// Keyboard triage of "Aguardando você": a listbox with a cursor (`focusedId`) that j/k and the arrows move.
// Nothing is under the cursor until the first move, so a stray `a` never answers a row nobody looked at.
const triage = computed(() => tab.value === 'pede-voce')
const flat = computed(() => groups.value.flatMap((g) => g.rows))
const focusedId = ref<string | null>(null)
const listEl = ref<HTMLElement | null>(null)
const rowRefs = new Map<string, InstanceType<typeof InboxTriageRow>>()
const itemRefs = new Map<string, InstanceType<typeof InboxItemRow>>()
const announcement = ref('')
const kbdClass = 'rounded-sm border border-line-strong px-1.5 py-0.5 font-mono text-[0.6875rem] text-fg-muted'
let focusedIndex = -1
// After the cursor moves by itself (a decision, or its row leaving the list) `a` and `d` wait a moment, so a key
// already on its way, or a double tap, cannot answer the row that just came under the cursor.
const DECIDE_LOCK_MS = 300
let decideLockedUntil = 0
const lockDeciding = () => { decideLockedUntil = Date.now() + DECIDE_LOCK_MS }

function setRow(id: string, el: unknown) {
  if (el) rowRefs.set(id, el as InstanceType<typeof InboxTriageRow>)
  else rowRefs.delete(id)
}
function setItemRow(uid: string, el: unknown) {
  if (el) itemRefs.set(uid, el as InstanceType<typeof InboxItemRow>)
  else itemRefs.delete(uid)
}

function focusRow(id: string | null) {
  focusedId.value = id
  if (!id) return
  void nextTick(() => document.getElementById(`inbox-option-${id}`)?.scrollIntoView?.({ block: 'nearest' }))
}

function move(step: 1 | -1) {
  const rows = flat.value
  if (!rows.length) return
  if (listEl.value && !listEl.value.contains(document.activeElement)) listEl.value.focus({ preventScroll: true })
  const current = focusedId.value ? rows.findIndex((r) => r.key === focusedId.value) : -1
  const next = current === -1 ? 0 : Math.min(rows.length - 1, Math.max(0, current + step))
  focusRow(rows[next]!.key)
}

// The row under the cursor left the list (answered, marked, filtered): the cursor stays at the same place.
watch(flat, (rows) => {
  if (!focusedId.value) return
  const index = rows.findIndex((r) => r.key === focusedId.value)
  if (index !== -1) focusedIndex = index
  else {
    lockDeciding()
    focusRow(rows.length ? rows[Math.min(Math.max(focusedIndex, 0), rows.length - 1)]!.key : null)
  }
})
watch(focusedId, (id) => { focusedIndex = id ? flat.value.findIndex((r) => r.key === id) : -1 })

async function decideFocused(choice: 'allow_once' | 'deny') {
  if (Date.now() < decideLockedUntil) return
  // An item has nothing to allow or deny here: its answers are in its panel.
  const session = flat.value.find((r) => r.key === focusedId.value)?.session
  if (!session) return
  if (session.pending_kind === 'question' || session.pending_kind === 'plan') {
    announcement.value = `${session.pending_kind === 'question' ? 'Pergunta' : 'Plano'} em ${session.title}: abra a conversa para responder.`
    return
  }
  const row = rowRefs.get(session.session_id)
  if (!row || !(await row.decide(choice))) return
  announcement.value = `${choice === 'allow_once' ? 'Permitido uma vez' : 'Negado'}: ${session.title}`
  const rows = flat.value
  const at = rows.findIndex((r) => r.key === session.session_id)
  if (at !== -1 && at < rows.length - 1) {
    lockDeciding()
    focusRow(rows[at + 1]!.key)
  }
}

// The arrows scroll the page, so they only move the cursor while the focus is in the list.
const inList = (event: KeyboardEvent) => event.target instanceof Node && !!listEl.value?.contains(event.target)

// Esc closes the panel of an item wherever the focus is, unless a dialog or a menu is open (it closes with its own Esc). What happens
// inside the panel is the panel's: its head and its page take their own Esc (a field or a menu of the page keeps it).
function onEscape(event: KeyboardEvent) {
  if (event.defaultPrevented || event.isComposing || event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return
  const panel = document.querySelector('[data-test="inbox-item-panel"]')
  if (!panel || (event.target instanceof Node && panel.contains(event.target)) || overlayOpen(panel)) return
  event.preventDefault()
  void closePanel()
}

function onKey(event: KeyboardEvent) {
  if (event.key === 'Escape' && panelItem.value) return onEscape(event)
  if (!triage.value) return
  if (event.key === 'Enter') {
    // Only from the list itself: on a link or a button, Enter already does its own thing.
    if (event.target !== listEl.value || !isBareShortcut(event, 'Enter') || !focusedId.value) return
    event.preventDefault()
    const focused = flat.value.find((r) => r.key === focusedId.value)
    if (focused?.item) openPanel(focused.item)
    else void router.push({ name: 'session', params: { id: focusedId.value } })
  } else if (isBareShortcut(event, 'j') || (inList(event) && isBareShortcut(event, 'ArrowDown'))) {
    event.preventDefault()
    move(1)
  } else if (isBareShortcut(event, 'k') || (inList(event) && isBareShortcut(event, 'ArrowUp'))) {
    event.preventDefault()
    move(-1)
  } else if (event.target !== listEl.value || event.repeat) {
    // Deciding needs the list itself to hold the focus (a link or button inside it, or a click elsewhere, leaves the
    // cursor and the focus on different rows), and a held key must not answer row after row.
    return
  } else if (isBareShortcut(event, 'a')) {
    event.preventDefault()
    void decideFocused('allow_once')
  } else if (isBareShortcut(event, 'd')) {
    event.preventDefault()
    void decideFocused('deny')
  }
}
onMounted(() => document.addEventListener('keydown', onKey))
onBeforeUnmount(() => document.removeEventListener('keydown', onKey))
watch(tab, () => { focusedId.value = null })

// --- The panel of an item ---------------------------------------------------------------------------
// It keeps the item it was opened with, so it stays open when the answer moves the item out of Needs you and the row goes away.
const panelItem = ref<BotItem | null>(null)

function openPanel(item: BotItem) {
  panelItem.value = item
  // The cursor goes to the row the person opened, so closing the panel comes back to it.
  if (triage.value) focusRow(`item-${item.uid}`)
}

async function closePanel() {
  const item = panelItem.value
  panelItem.value = null
  if (!item) return
  await nextTick()
  const row = itemRefs.get(item.uid)
  if (row) row.focus()
  // The row left the list (the item was answered): the focus stays in the list, where the cursor already moved on.
  else if (triage.value) listEl.value?.focus({ preventScroll: true })
}

// The items are read when the Inbox opens (the socket keeps them after that) and again when the bots come back on.
watch(() => bots.settings.enabled, (enabled) => {
  if (enabled) void botItems.reloadNeedsYou()
  else panelItem.value = null
}, { immediate: true })

async function markAll() {
  const ids = visible.value.filter((s) => s.unread).map((s) => s.session_id)
  if (!ids.length || marking.value) return
  marking.value = true
  error.value = null
  try {
    await markSessionsSeen(ids)
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    marking.value = false
  }
}
</script>

<template>
  <div class="mx-auto flex w-full max-w-5xl flex-col gap-4 px-6 py-6">
    <div class="flex items-center gap-3.5">
      <h1 class="m-0 font-mono text-sm tracking-[0.08em] text-fg uppercase">Inbox</h1>
    </div>
    <FirstSteps v-if="projects.loaded && !projects.loadError && projects.regular.length === 0" />
    <template v-else>
      <div class="flex flex-wrap items-center gap-3">
        <div role="tablist" aria-label="Filtro da Inbox" class="flex gap-1">
          <button
            v-for="t in INBOX_TABS"
            :key="t.id"
            type="button"
            role="tab"
            data-test="inbox-tab"
            :aria-selected="tab === t.id"
            class="h-9 border-b-2 px-3 text-sm"
            :class="tab === t.id ? 'border-fg text-fg' : 'border-transparent text-fg-muted hover:text-fg'"
            @click="selectTab(t.id)"
          >{{ t.label }}</button>
        </div>
        <span class="grow" />
        <input id="inbox-search" v-model="search" name="inbox-search" data-test="inbox-search" type="search" placeholder="Buscar na Inbox…" aria-label="Buscar na Inbox" class="h-9 w-56 rounded-md border border-line-strong bg-elevated px-3 text-sm text-fg outline-none focus:border-fg-muted" />
        <select id="inbox-project" v-model="projectFilter" name="inbox-project" data-test="inbox-project" aria-label="Projeto" class="h-9 rounded-md border border-line-strong bg-elevated px-2 text-sm text-fg">
          <option value="">Todos os projetos</option>
          <option v-for="p in projects.projects" :key="p.id" :value="String(p.id)">{{ p.name }}</option>
        </select>
        <button type="button" data-test="mark-all-read" class="h-9 rounded-md border border-line-strong px-3 text-sm text-fg hover:bg-card disabled:opacity-40" :disabled="marking" @click="markAll">Marcar todas como lidas</button>
      </div>
      <p v-if="error" data-test="inbox-error" role="alert" class="m-0 text-sm text-diff-del-fg">{{ error }}</p>
      <LoadStatus v-if="loadState !== 'ready'" :state="loadState" />
      <p v-else-if="groups.length === 0" data-test="empty" class="m-0 py-10 text-center text-fg-muted">{{ tab === 'pede-voce' ? 'Nada aguardando você agora.' : 'Nenhuma conversa aqui.' }}</p>
      <template v-else>
        <div
          ref="listEl"
          :role="triage ? 'listbox' : undefined"
          :tabindex="triage ? 0 : undefined"
          :aria-label="triage ? 'Conversas aguardando você' : undefined"
          :aria-activedescendant="triage && focusedId ? `inbox-option-${focusedId}` : undefined"
          class="group/list flex flex-col gap-4 rounded-md outline-none"
        >
          <section v-for="group in groups" :key="group.label" :role="triage ? 'group' : undefined" :aria-label="group.label" class="flex flex-col">
            <div class="flex items-center gap-3 py-2">
              <span class="h-px grow bg-line" /><span data-test="date-group" class="font-mono text-[0.6875rem] tracking-[0.08em] text-fg-subtle uppercase">{{ group.label }}</span><span class="h-px grow bg-line" />
            </div>
            <template v-for="row in group.rows" :key="row.key">
              <InboxItemRow
                v-if="row.item"
                :ref="(el) => setItemRow(row.item!.uid, el)"
                :item="row.item"
                :option="triage"
                :focused="triage && row.key === focusedId"
                @open="openPanel(row.item!)"
              />
              <InboxTriageRow
                v-else-if="triage"
                :ref="(el) => setRow(row.key, el)"
                :session="row.session!"
                :focused="row.key === focusedId"
                @error="error = $event"
              />
              <ConversationRow v-else :session="row.session!" variant="inbox" @error="error = $event" />
            </template>
          </section>
        </div>
        <p v-if="triage" data-test="inbox-keys" class="m-0 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-fg-subtle">
          <span><kbd :class="kbdClass">j</kbd> <kbd :class="kbdClass">k</kbd> mover</span>
          <span><kbd :class="kbdClass">Enter</kbd> abrir</span>
          <span><kbd :class="kbdClass">a</kbd> permitir uma vez</span>
          <span><kbd :class="kbdClass">d</kbd> negar</span>
        </p>
      </template>
    </template>
    <InboxItemPanel v-if="panelItem" :item="panelItem" @close="closePanel" />
    <p data-test="inbox-announce" role="status" class="sr-only">{{ announcement }}</p>
  </div>
</template>
