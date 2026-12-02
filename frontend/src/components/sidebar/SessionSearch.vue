<script setup lang="ts">
import { inject, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import DisplayStateIcon from '../DisplayStateIcon.vue'
import LabelBadges from '../labels/LabelBadges.vue'
import { needsYou } from '../../conversation/needsYou'
import { errorMessage, searchSessions } from '../../api/http'
import { formatActivity } from '../../format'
import { displayStateLabel } from '../../sessionState'
import { AGENTS_NAVIGATION_KEY } from '../../agentsNavigation'
import { useLabelsStore } from '../../stores/labels'
import { useProjectsStore } from '../../stores/projects'
import type { SearchResult } from '../../types/api'

const DELAY = 250

const projects = useProjectsStore()
const labels = useLabelsStore()
const router = useRouter()
const route = useRoute()
const compactNavigation = inject(AGENTS_NAVIGATION_KEY, null)

const query = ref('')
const results = ref<SearchResult[]>([])
// The term the current results answer to.
const foundFor = ref('')
const searched = ref(false)
const error = ref<string | null>(null)
const input = ref<HTMLInputElement | null>(null)
const root = ref<HTMLElement | null>(null)
const trigger = ref<HTMLButtonElement | null>(null)
const shown = ref(false)

let timer: ReturnType<typeof setTimeout> | null = null
// Each query takes a ticket; only the answer to the newest one is shown.
let ticket = 0

function reset(): void {
  if (timer) clearTimeout(timer)
  timer = null
  ticket++
  results.value = []
  foundFor.value = ''
  searched.value = false
  error.value = null
}

watch(query, (value) => {
  reset()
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
}

// Only a known label gets the line, so no empty wrapper takes room.
function hasLabels(result: SearchResult): boolean {
  return (result.label_ids ?? []).some((id) => labels.byId(id) !== undefined)
}

// A result found inside the conversation opens it at that message: the term goes along as `?find=`.
function open(result: SearchResult): void {
  const to = { name: 'session', params: { id: result.session_id } }
  void router.push(result.match ? { ...to, query: { find: foundFor.value } } : to)
  close()
}

function clear(): void {
  query.value = ''
  reset()
}

function onEnter(): void {
  const first = results.value[0]
  if (first) open(first)
}

async function show(): Promise<void> {
  if (compactNavigation?.enabled.value && !compactNavigation.open.value && trigger.value) {
    const focused = document.activeElement
    compactNavigation.toggle(focused instanceof HTMLElement && focused !== document.body ? focused : trigger.value)
  }
  shown.value = true
  await nextTick()
  input.value?.focus()
  input.value?.select()
}

function close(restoreFocus = false): void {
  if (!shown.value) return
  shown.value = false
  if (restoreFocus) trigger.value?.focus()
}

function onEscape(): void {
  if (query.value) clear()
  else close(true)
}

function onOutside(event: PointerEvent | FocusEvent): void {
  const next = event instanceof FocusEvent ? event.relatedTarget : event.target
  if (next instanceof Node && !root.value?.contains(next)) close()
}

function onGlobalKey(event: KeyboardEvent): void {
  if (!event.defaultPrevented && (event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
    const modal = document.activeElement?.closest('[aria-modal="true"]')
    if (modal && !modal.contains(root.value)) return
    event.preventDefault()
    void show()
  }
}

watch(() => route.fullPath, () => close())
watch(() => compactNavigation?.open.value, (open) => { if (!open) close() })
onMounted(() => {
  window.addEventListener('keydown', onGlobalKey)
  document.addEventListener('pointerdown', onOutside)
})
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onGlobalKey)
  document.removeEventListener('pointerdown', onOutside)
  if (timer) clearTimeout(timer)
})
</script>

<template>
  <div ref="root" class="shrink-0" @focusout="onOutside">
    <button
      ref="trigger"
      type="button"
      data-test="search-toggle"
      aria-label="Procurar sessões"
      aria-controls="sidebar-search-panel"
      aria-keyshortcuts="Control+K Meta+K"
      :aria-expanded="shown"
      title="Procurar sessões (Ctrl K)"
      class="grid size-7 cursor-pointer place-items-center rounded-md text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary aria-expanded:bg-card aria-expanded:text-fg"
      @click="shown ? close(true) : show()"
    >
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" class="shrink-0" aria-hidden="true">
        <circle cx="11" cy="11" r="7" /><path d="m16.5 16.5 4.5 4.5" />
      </svg>
    </button>
    <div
      v-show="shown"
      id="sidebar-search-panel"
      class="absolute inset-x-1 top-full z-30 mt-1 flex flex-col gap-1 rounded-lg border border-line-strong bg-panel p-1 shadow-lg"
      @keydown.esc.stop.prevent="onEscape"
    >
      <div class="flex h-9 items-center gap-2 rounded-lg border border-line bg-panel px-2.5 focus-within:border-fg-muted">
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="shrink-0 text-fg-muted" aria-hidden="true">
          <circle cx="11" cy="11" r="7" />
          <line x1="21" y1="21" x2="16.5" y2="16.5" />
        </svg>
        <label for="session-search" class="sr-only">Procurar sessões</label>
        <input
          id="session-search"
          ref="input"
          v-model="query"
          data-test="search-input"
          type="search"
          placeholder="Procurar sessões"
          autocomplete="off"
          class="h-8 min-w-0 grow border-none bg-transparent text-[0.84375rem] text-fg outline-none placeholder:text-fg-muted"
          @keydown.enter.prevent="onEnter"
        />
        <kbd class="shrink-0 whitespace-nowrap rounded border border-line-strong px-1.5 py-px font-mono text-xs text-fg-subtle">Ctrl K</kbd>
      </div>

      <div v-if="query.trim() && (searched || error)" class="flex max-h-[min(20rem,48vh)] flex-col gap-0.5 overflow-y-auto rounded-md bg-card p-1" role="list" aria-label="Resultados da busca">
        <p v-if="error" role="alert" class="m-0 px-2 py-2 text-xs text-diff-del-fg">{{ error }}</p>
        <p v-else-if="results.length === 0" class="m-0 px-2 py-2 text-xs text-fg-muted">Nenhuma sessão encontrada</p>
        <button
          v-for="session in results"
          :key="session.session_id"
          type="button"
          role="listitem"
          data-test="search-result"
          class="flex min-h-11 w-full shrink-0 cursor-pointer flex-col gap-0.5 rounded-md border-none bg-transparent px-2 py-1.5 text-left text-fg hover:bg-elevated focus-visible:outline-2 focus-visible:outline-primary"
          @click="open(session)"
        >
          <span class="w-full min-w-0 truncate text-[0.8125rem] font-medium">{{ session.title }}</span>
          <span v-if="hasLabels(session)" data-test="search-labels" class="flex w-full min-w-0">
            <LabelBadges :ids="session.label_ids" compact wrap />
          </span>
          <span class="flex w-full min-w-0 flex-wrap items-center gap-x-1.5 gap-y-0.5 text-xs text-fg-muted">
            <span class="inline-flex min-w-12 flex-1 items-center gap-1.5">
              <span
                class="size-2 shrink-0 rounded-[2px]"
                :style="{ backgroundColor: projects.byId(session.project_id)?.color }"
                aria-hidden="true"
              />
              <span data-test="search-project" class="min-w-0 truncate">{{ projects.byId(session.project_id)?.name ?? 'Projeto removido' }}</span>
            </span>
            <span class="inline-flex shrink-0 items-center gap-1.5">
              <DisplayStateIcon :display="session.display_state" :size="11" :quiet="!needsYou(session)" />
              {{ displayStateLabel(session) }}
            </span>
            <span class="ml-auto shrink-0 font-mono">{{ formatActivity(session.last_activity_at) }}</span>
          </span>
          <span v-if="session.match" data-test="search-snippet" class="w-full min-w-0 text-xs leading-snug break-words text-fg-muted line-clamp-2">
            <template v-for="(part, index) in session.match.parts" :key="index">
              <mark v-if="part.hit" class="rounded-[2px] bg-secondary/25 px-px text-fg">{{ part.text }}</mark>
              <template v-else>{{ part.text }}</template>
            </template>
          </span>
        </button>
      </div>
    </div>
  </div>
</template>
