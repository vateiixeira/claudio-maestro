<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import DisplayStateIcon from '../DisplayStateIcon.vue'
import BotAvatar from '../bots/BotAvatar.vue'
import IconNav from '../icons/IconNav.vue'
import LabelBadges from '../labels/LabelBadges.vue'
import KindMark from '../ui/KindMark.vue'
import ProjectMark from '../ui/ProjectMark.vue'
import { botRoute, sessionRoute } from '../../bots/routes'
import { isFailedRound, waitsForYou } from '../../conversation/needsYou'
import { errorMessage, searchSessions } from '../../api/http'
import { useCreations, type Creation } from '../../creations'
import { formatActivity } from '../../format'
import { nextNeedsYou } from '../../nextNeedsYou'
import { displayStateLabel } from '../../sessionState'
import { useShellNav } from '../../shellNav'
import { useBotsStore } from '../../stores/bots'
import { useLabelsStore } from '../../stores/labels'
import { useProjectsStore } from '../../stores/projects'
import { useSearchStore } from '../../stores/search'
import { useSessionsStore } from '../../stores/sessions'
import { sessionTitle } from '../../sessionTitle'
import type { Bot, Project, SearchResult } from '../../types/api'

// The general search (Ctrl K): screens, what can be created, projects and bots answer at once; the conversations come from
// the server, by title and by what was said in them. Before anything is typed it lists the screens and "Criar".
const DELAY = 250

const store = useSearchStore()
const projects = useProjectsStore()
const sessions = useSessionsStore()
const bots = useBotsStore()
const labels = useLabelsStore()
const creations = useCreations()
const { entries } = useShellNav()
const router = useRouter()
const route = useRoute()

const query = ref('')
const results = ref<SearchResult[]>([])
// The term the current results answer to.
const foundFor = ref('')
const searched = ref(false)
const error = ref<string | null>(null)
const input = ref<HTMLInputElement | null>(null)
const list = ref<HTMLElement | null>(null)
const cursor = ref(0)
let previous: HTMLElement | null = null

let timer: ReturnType<typeof setTimeout> | null = null
// Each query takes a ticket; only the answer to the newest one is shown.
let ticket = 0

// Enter came before the answer: it runs the choice when the conversations arrive.
let waitingEnter = false

function reset(): void {
  waitingEnter = false
  if (timer) clearTimeout(timer)
  timer = null
  ticket++
  error.value = null
}

watch(query, (value) => {
  reset()
  cursor.value = 0
  // What was found answers to the text before: Enter must not open it.
  results.value = []
  foundFor.value = ''
  searched.value = false
  const q = value.trim()
  if (!q) return
  timer = setTimeout(() => void run(q), DELAY)
})

async function run(q: string): Promise<void> {
  timer = null
  const mine = ++ticket
  try {
    const found = await searchSessions(q)
    if (mine !== ticket) return
    results.value = found
    foundFor.value = q
    error.value = null
  } catch (e) {
    if (mine !== ticket) return
    results.value = []
    error.value = errorMessage(e)
  }
  searched.value = true
  if (waitingEnter) current.value?.run()
}

const plain = (text: string) => text.normalize('NFD').replace(/\p{Diacritic}/gu, '').toLowerCase()
const matches = (text: string) => plain(text).includes(plain(query.value.trim()))
const typed = computed(() => query.value.trim() !== '')

type Option = { key: string; test: string; run: () => void } & (
  | { kind: 'screen'; id: string; label: string }
  | { kind: 'next'; label: string; hint: string }
  | { kind: 'create'; creation: Creation }
  | { kind: 'project'; project: Project }
  | { kind: 'bot'; bot: Bot }
  | { kind: 'session'; session: SearchResult }
)
interface Section { title: string; options: Option[] }

const PREFERENCES = { id: 'preferences', label: 'Preferências', to: '/preferencias' }

const sections = computed<Section[]>(() => {
  const all: Section[] = []
  const add = (title: string, options: Option[]) => { if (options.length) all.push({ title, options }) }
  const next = typed.value ? null : nextNeedsYou(sessions.withBots, null)
  if (next) add('Espera você', [{ kind: 'next', key: 'next', test: 'search-next', label: sessionTitle(next), hint: next.bot?.name ?? projects.byId(next.project_id)?.name ?? '', run: () => go(sessionRoute(next)) }])
  const screens = [...entries.value, PREFERENCES].filter((e) => !typed.value || matches(e.label))
  const create = creations.value.filter((c) => !typed.value || matches(c.name))
  if (typed.value) {
    add('Projetos', projects.regular.filter((p) => matches(p.name)).slice(0, 5).map((project) => ({ kind: 'project', key: `p${project.id}`, test: 'search-project-option', project, run: () => go({ name: 'project', params: { id: project.id } }) })))
    if (bots.settings.enabled) add('Bots', bots.bots.filter((b) => matches(b.name)).slice(0, 5).map((bot) => ({ kind: 'bot', key: `b${bot.id}`, test: 'search-bot-option', bot, run: () => go(botRoute(bot.id)) })))
    add('Conversas', results.value.map((session) => ({ kind: 'session', key: session.session_id, test: 'search-result', session, run: () => openSession(session) })))
  }
  add('Ir para', screens.map((e) => ({ kind: 'screen', key: `s${e.id}`, test: `search-screen-${e.id}`, id: e.id, label: e.label, run: () => go(e.to) })))
  add('Criar', create.map((creation) => ({ kind: 'create', key: `c${creation.id}`, test: `search-create-${creation.id}`, creation, run: () => { close(); creation.run(previous) } })))
  return all
})
const options = computed(() => sections.value.flatMap((s) => s.options))
const current = computed(() => options.value[Math.min(cursor.value, options.value.length - 1)])
const optionId = (key: string) => `search-option-${key}`
const indexOf = (option: Option) => options.value.indexOf(option)

// Only a known label gets the line, so no empty wrapper takes room.
function hasLabels(result: SearchResult): boolean {
  return (result.label_ids ?? []).some((id) => labels.byId(id) !== undefined)
}

function go(to: Parameters<typeof router.push>[0]): void {
  close()
  void router.push(to)
}
// A result found inside the conversation opens it at that message: the term goes along as `?find=`.
function openSession(result: SearchResult): void {
  const to = { name: 'session', params: { id: result.session_id } }
  go(result.match ? { ...to, query: { find: foundFor.value } } : to)
}

async function show(): Promise<void> {
  cursor.value = 0
  await nextTick()
  input.value?.focus()
  input.value?.select()
}
function close(restoreFocus = false): void {
  if (!store.isOpen) return
  store.close()
  if (restoreFocus && previous?.isConnected) previous.focus()
}
watch(() => store.isOpen, (open) => {
  if (!open) return
  previous = document.activeElement instanceof HTMLElement && document.activeElement !== document.body ? document.activeElement : null
  void show()
})

async function move(delta: number): Promise<void> {
  const total = options.value.length
  if (!total) return
  cursor.value = (Math.min(cursor.value, total - 1) + delta + total) % total
  await nextTick()
  list.value?.querySelector('[aria-selected="true"]')?.scrollIntoView?.({ block: 'nearest' })
}
function onKey(event: KeyboardEvent): void {
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault()
    void move(event.key === 'ArrowDown' ? 1 : -1)
  } else if (event.key === 'Enter') {
    event.preventDefault()
    // The conversations are still on their way: Enter waits for what was typed, not for the first screen that matches.
    if (typed.value && !searched.value && !error.value && !['project', 'bot'].includes(current.value?.kind ?? '')) {
      waitingEnter = true
      return
    }
    current.value?.run()
  } else if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    if (query.value) query.value = ''
    else close(true)
  } else if (event.key === 'Tab') {
    // The field is the only stop of the dialog: the arrows walk the answers.
    event.preventDefault()
  }
}

function onGlobalKey(event: KeyboardEvent): void {
  if (event.defaultPrevented || !(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== 'k') return
  const modal = document.activeElement?.closest('[aria-modal="true"]')
  if (modal && !modal.hasAttribute('data-search-allowed')) return
  event.preventDefault()
  if (store.isOpen) void show()
  else store.open()
}

watch(() => route.fullPath, () => close())
onMounted(() => window.addEventListener('keydown', onGlobalKey))
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onGlobalKey)
  if (timer) clearTimeout(timer)
})
</script>

<template>
  <div v-if="store.isOpen" class="search-overlay fixed inset-0 z-[65] flex items-start justify-center bg-bg/70 sm:px-4 sm:pt-[11vh]" @mousedown.self="close(true)">
    <div role="dialog" aria-modal="true" data-search-allowed aria-label="Buscar" data-test="search-panel" class="search-panel flex max-h-dvh w-full max-w-[640px] flex-col overflow-hidden border-line-strong bg-panel max-sm:h-dvh sm:max-h-[72vh] sm:rounded-xl sm:border sm:shadow-2xl" @keydown="onKey">
      <div class="flex h-14 shrink-0 items-center gap-3 border-b border-line px-4">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" class="shrink-0 text-fg-muted" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="m16.500 16.500 4.500 4.500" /></svg>
        <label for="session-search" class="sr-only">Buscar conversas, projetos, bots e telas</label>
        <input
          id="session-search"
          ref="input"
          v-model="query"
          data-test="search-input"
          type="text"
          inputmode="search"
          role="combobox"
          aria-expanded="true"
          aria-controls="search-options"
          :aria-activedescendant="current ? optionId(current.key) : undefined"
          placeholder="Conversa, projeto, bot ou tela"
          autocomplete="off"
          spellcheck="false"
          class="h-12 min-w-0 grow border-none bg-transparent text-base text-fg outline-none placeholder:text-fg-subtle"
        />
        <button type="button" data-test="search-close" class="h-11 shrink-0 cursor-pointer rounded-md border-0 bg-transparent px-2 text-sm text-fg-muted hover:text-fg sm:hidden" tabindex="-1" @click="close(true)">Fechar</button>
        <kbd class="hidden shrink-0 rounded border border-line-strong px-1.5 font-sans text-xs text-fg-subtle sm:inline">Esc</kbd>
      </div>
      <div id="search-options" ref="list" role="listbox" aria-label="Respostas" class="min-h-0 flex-1 overflow-y-auto p-2" :aria-busy="typed && !searched">
        <p v-if="error" role="alert" class="m-0 px-2.5 py-2 text-sm text-diff-del-fg">{{ error }}</p>
        <p v-else-if="typed && searched && !options.length" data-test="search-empty" class="m-0 px-2.5 py-6 text-center text-sm text-fg-muted">Nada encontrado para “{{ query.trim() }}”.</p>
        <p v-else-if="typed && !searched && !options.length" class="m-0 px-2.5 py-6 text-center text-sm text-fg-muted">Procurando nas conversas…</p>
        <div v-for="section in sections" :key="section.title" role="group" :aria-label="section.title" class="mb-1.5">
          <h3 class="m-0 px-2.5 pt-2 pb-1 text-xs font-medium text-fg-subtle" aria-hidden="true">{{ section.title }}</h3>
          <!-- The pointer moves the choice too, so Enter always runs the line in evidence. -->
          <div
            v-for="option in section.options"
            :id="optionId(option.key)"
            :key="option.key"
            role="option"
            :data-test="option.test"
            :aria-selected="option === current"
            class="flex min-h-10 cursor-pointer items-center gap-3 rounded-lg px-2.5 py-1.5 text-sm pointer-coarse:min-h-12"
            :class="option === current ? 'bg-elevated text-fg' : 'text-fg'"
            @mousemove="cursor = indexOf(option)"
            @mousedown.prevent
            @click="option.run()"
          >
            <template v-if="option.kind === 'screen'"><span class="grid w-6 place-items-center text-fg-muted"><IconNav :id="option.id" :size="18" /></span>{{ option.label }}</template>
            <template v-else-if="option.kind === 'create'"><KindMark :identity="option.creation" /><span class="grow">{{ option.creation.name }}</span><kbd v-if="option.creation.shortcut" class="rounded border border-line-strong px-1.5 font-sans text-xs text-fg-subtle pointer-coarse:hidden">{{ option.creation.shortcut }}</kbd></template>
            <template v-else-if="option.kind === 'next'"><DisplayStateIcon display="waiting" :size="18" class="w-6!" /><span class="min-w-0 grow truncate font-medium">{{ option.label }}</span><span class="shrink-0 text-xs text-fg-muted">{{ option.hint }}</span></template>
            <template v-else-if="option.kind === 'project'"><ProjectMark :project-id="option.project.id" :size="24" /><span class="min-w-0 truncate">{{ option.project.name }}</span></template>
            <template v-else-if="option.kind === 'bot'"><BotAvatar :bot="option.bot" :size="24" decorative /><span class="min-w-0 truncate">{{ option.bot.name }}</span></template>
            <template v-else>
              <BotAvatar v-if="option.session.bot" :bot="option.session.bot" :size="24" decorative class="self-start" />
              <ProjectMark v-else :project-id="option.session.project_id" :size="24" class="self-start" />
              <span class="flex min-w-0 grow flex-col gap-0.5">
                <span data-test="search-title" class="flex min-w-0 items-baseline gap-3"><span class="min-w-0 grow truncate font-medium">{{ option.session.title }}</span><span class="shrink-0 text-xs text-fg-subtle tabular-nums">{{ formatActivity(option.session.last_activity_at) }}</span></span>
                <span v-if="hasLabels(option.session)" data-test="search-labels" class="flex w-full min-w-0"><LabelBadges :ids="option.session.label_ids" compact wrap /></span>
                <span data-test="search-meta" class="flex min-w-0 items-center gap-3 text-xs text-fg-muted">
                  <span data-test="search-project" class="min-w-0 truncate">{{ option.session.bot?.name ?? projects.byId(option.session.project_id)?.name ?? 'Projeto removido' }}</span>
                  <span class="inline-flex shrink-0 items-center gap-1.5"><DisplayStateIcon :display="option.session.display_state" :size="11" :quiet="!waitsForYou(option.session)" :failed="isFailedRound(option.session)" />{{ displayStateLabel(option.session) }}</span>
                </span>
                <span v-if="option.session.match" data-test="search-snippet" class="w-full min-w-0 text-xs leading-snug break-words text-fg-muted line-clamp-2">
                  <template v-for="(part, index) in option.session.match.parts" :key="index"><mark v-if="part.hit" class="rounded-[2px] bg-info/25 px-px text-fg">{{ part.text }}</mark><template v-else>{{ part.text }}</template></template>
                </span>
              </span>
            </template>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.search-panel { animation: maestro-enter 160ms var(--ease-maestro) both; }
</style>
