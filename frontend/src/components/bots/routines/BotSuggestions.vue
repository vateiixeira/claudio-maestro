<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { openBotChatWithDraft } from '../../../automations/drafts'
import { fill } from '../../../bots/texts'
import { lookedText } from '../../../bots/routines'
import {
  LOOK_STEPS_HIDE, LOOK_STEPS_SHOW, SUGGESTIONS_FOLD, SUGGESTIONS_NEW_COUNT, SUGGESTIONS_NEW_COUNT_ONE, SUGGESTIONS_TITLE, SUGGESTIONS_UNFOLD,
} from '../../../bots/textsSuggestions'
import { LOOK_NOW, LOOKING } from '../../../bots/textsRoutines'
import { useMinuteClock } from '../../../minuteClock'
import { useBotRoutinesStore } from '../../../stores/botRoutines'
import type { Bot } from '../../../types/api'
import BotLookSteps from './BotLookSteps.vue'
import BotSuggestionRow from './BotSuggestionRow.vue'

// The "Sugestões" of the bot's panel (RA K 9.2): what the Look around found that waits for the person, with "Olhar agora" and, while
// it looks, its steps. It is not there while the Look around is off, nor when there is nothing to show (and no text for "nothing").
// The panel reads the Suggestions (`BotStartTab`); this one only shows them.
const props = defineProps<{ bot: Bot }>()

const router = useRouter()
const route = useRoute()
const store = useBotRoutinesStore()
const clock = useMinuteClock()

const up = computed(() => store.upNext[props.bot.id])
const items = computed(() => up.value?.items ?? [])
const looking = computed(() => up.value?.state.running === true || store.looking.has(props.bot.id))
const runSessionId = computed(() => up.value?.state.runSessionId)
const visible = computed(() => up.value != null && (items.value.length > 0 || looking.value))

// --- Fold: remembered per bot, open by default ---------------------------------------------------------

const foldKey = () => `maestro.bot-suggestions-fold.${props.bot.id}`
const readOpen = () => localStorage.getItem(foldKey()) !== '1'
const open = ref(readOpen())

function setOpen(value: boolean): void {
  open.value = value
  if (value) localStorage.removeItem(foldKey())
  else localStorage.setItem(foldKey(), '1')
}

/** What the folded title says: how many there are and how many of them are new. */
const summary = computed(() => {
  if (items.value.length === 0) return ''
  const seenAt = up.value?.state.seenAt ?? 0
  const fresh = items.value.filter((item) => item.createdAt > seenAt).length
  if (fresh === 0) return String(items.value.length)
  return `${items.value.length} · ${fresh === 1 ? SUGGESTIONS_NEW_COUNT_ONE : fill(SUGGESTIONS_NEW_COUNT, { count: fresh })}`
})

// --- New ones: the dots are drawn against what the person had seen when the panel opened ------------------

const shownSeenAt = ref<number | null>(null)
// The newest suggestion a `seen` was sent for while the section is open (a backend that does not move `seenAt` is not asked again
// for the same ones), and whether one is on its way.
let markedThrough = 0
let marking = false

function forgetOpening(): void {
  shownSeenAt.value = null
  markedThrough = 0
}

async function markSeen(through: number): Promise<void> {
  const botId = props.bot.id
  marking = true
  markedThrough = through
  try {
    if (await store.markSeen(botId)) void store.loadBot(botId)
    else markedThrough = 0
  } finally {
    marking = false
  }
}

// Open and with something the backend still counts as new (also what arrives while it is open): it stops counting as new. The one
// that arrives while a `seen` is on its way is marked by the reading that follows it.
watch([open, up, visible], () => {
  const state = up.value?.state
  if (!open.value) return forgetOpening()
  if (!visible.value || !state) return
  shownSeenAt.value ??= state.seenAt
  const newest = Math.max(0, ...items.value.map((item) => item.createdAt))
  if (!marking && newest > Math.max(state.seenAt, markedThrough)) void markSeen(newest)
}, { immediate: true })

const isNew = (createdAt: number): boolean => createdAt > (shownSeenAt.value ?? up.value?.state.seenAt ?? Infinity)

// The panel is reused when the person goes to another bot.
watch(() => props.bot.id, () => {
  open.value = readOpen()
  forgetOpening()
  stepsOpen.value = false
  busy.clear()
})

// --- Olhar agora and the steps -------------------------------------------------------------------------

const stepsOpen = ref(false)
watch(looking, (on) => { if (!on) stepsOpen.value = false })

const canShowSteps = computed(() => looking.value && !!runSessionId.value)
const lookDisabled = computed(() => (looking.value ? !runSessionId.value : props.bot.paused))
const lookLabel = computed(() => {
  if (canShowSteps.value) return stepsOpen.value ? LOOK_STEPS_HIDE : LOOK_STEPS_SHOW
  if (looking.value) return LOOKING
  const at = up.value?.state.lastLookedAt
  return at === undefined ? LOOK_NOW : `${LOOK_NOW} · ${lookedText(at, clock.value)}`
})

async function onLook(): Promise<void> {
  if (looking.value) {
    if (canShowSteps.value) stepsOpen.value = !stepsOpen.value
    return
  }
  // A refusal reaches the person through the notice bar (the store).
  await store.lookNow(props.bot.id)
}

// --- Rows ----------------------------------------------------------------------------------------------

const busy = reactive(new Set<string>())

async function startSuggestion(id: string): Promise<void> {
  if (busy.has(id)) return
  busy.add(id)
  try {
    const ask = await store.start(props.bot.id, id)
    // The text goes to the Home Chat as a draft: the person reads it, finishes it and sends it.
    if (ask !== null) await openBotChatWithDraft(router, props.bot, ask)
  } finally {
    busy.delete(id)
  }
}

async function dismissSuggestion(id: string): Promise<void> {
  if (busy.has(id)) return
  busy.add(id)
  try {
    await store.dismiss(props.bot.id, id)
  } finally {
    busy.delete(id)
  }
}

// --- ?reveal=suggestions: the counter of the sidebar sends the person here ---------------------------------

const REVEAL_MS = 1500
const root = ref<HTMLElement | null>(null)
const revealed = ref(false)
let revealTimer: ReturnType<typeof setTimeout> | null = null
onBeforeUnmount(() => { if (revealTimer) clearTimeout(revealTimer) })

async function reveal(): Promise<void> {
  setOpen(true)
  await nextTick()
  const reduced = typeof window.matchMedia === 'function' && window.matchMedia('(prefers-reduced-motion: reduce)').matches
  root.value?.scrollIntoView?.({ block: 'nearest', behavior: reduced ? 'auto' : 'smooth' })
  revealed.value = true
  if (revealTimer) clearTimeout(revealTimer)
  revealTimer = setTimeout(() => { revealed.value = false }, REVEAL_MS)
}

// It waits for the first reading; once the answer is there the request is spent, with or without Suggestions to show.
watch(() => [route.query.reveal, up.value !== undefined] as const, ([asked, read]) => {
  if (asked !== 'suggestions' || !read) return
  if (visible.value) void reveal()
  const { reveal: _spent, ...rest } = route.query
  void router.replace({ query: rest })
}, { immediate: true })
</script>

<template>
  <section
    v-if="visible"
    ref="root"
    data-test="bot-suggestions"
    :data-revealed="revealed"
    :aria-label="SUGGESTIONS_TITLE"
    class="flex flex-col gap-0.5 rounded-md transition-colors duration-500 motion-reduce:transition-none"
    :class="revealed ? 'bg-primary/10' : ''"
  >
    <div class="flex h-8 items-center gap-1 border-b border-line">
      <h3 class="m-0 min-w-0 grow">
        <button
          type="button"
          data-test="suggestions-toggle"
          :aria-expanded="open"
          :aria-label="open ? SUGGESTIONS_FOLD : SUGGESTIONS_UNFOLD"
          class="flex h-8 w-full min-w-0 cursor-pointer items-center gap-1.5 rounded-md border-0 bg-transparent px-1 text-left text-fg-muted hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
          @click="setOpen(!open)"
        >
          <svg
            width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"
            class="shrink-0 transition-transform motion-reduce:transition-none" :class="open ? 'rotate-90' : ''"
          ><path d="m9 6 6 6-6 6" /></svg>
          <span data-test="suggestions-title" class="truncate text-xs font-semibold tracking-wide uppercase">{{ SUGGESTIONS_TITLE }}</span>
          <span v-if="!open && summary" data-test="suggestions-summary" class="shrink-0 text-xs font-normal normal-case text-fg-subtle">{{ summary }}</span>
        </button>
      </h3>
      <button
        type="button"
        data-test="suggestions-look"
        :disabled="lookDisabled"
        :aria-label="canShowSteps ? lookLabel : undefined"
        :aria-expanded="canShowSteps ? stepsOpen : undefined"
        :title="lookLabel"
        class="inline-flex h-6 shrink-0 cursor-pointer items-center gap-1 rounded-md border-0 bg-transparent px-1.5 text-xs text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-50 disabled:hover:bg-transparent disabled:hover:text-fg-muted"
        @click="onLook"
      >
        <svg
          v-if="looking"
          width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round"
          class="shrink-0 text-primary motion-safe:animate-spin" aria-hidden="true"
        ><path d="M12 3a9 9 0 1 1-9 9" /></svg>
        <svg v-else width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8" /><path d="M21 3v5h-5" /><path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16" /><path d="M8 16H3v5" />
        </svg>
        <span>{{ looking ? LOOKING : LOOK_NOW }}</span>
      </button>
    </div>

    <template v-if="open">
      <BotLookSteps v-if="looking && stepsOpen && runSessionId" :session-id="runSessionId" />
      <ul v-if="items.length > 0" class="m-0 flex list-none flex-col gap-px p-0">
        <BotSuggestionRow
          v-for="item in items"
          :key="item.id"
          :suggestion="item"
          :unseen="isNew(item.createdAt)"
          :busy="busy.has(item.id)"
          @start="startSuggestion(item.id)"
          @dismiss="dismissSuggestion(item.id)"
        />
      </ul>
    </template>
  </section>
</template>
