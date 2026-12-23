<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { commentItem, showItem } from '../../../api/botItems'
import { ApiError } from '../../../api/http'
import { type CommentDraft, type PendingComment, type SendResult, commentBodyOf, newRequestId } from '../../../bots/itemComments'
import { eventNumber } from '../../../bots/itemActivity'
import { dropHeld, noteQuestion } from '../../../bots/itemAsk'
import { botRoute } from '../../../bots/routes'
import { fill } from '../../../bots/texts'
import {
  ITEM_ASK_CHAT_TITLE, ITEM_CHAT_DELETED, ITEM_CHAT_FALLBACK, ITEM_FIELD_CHAT, ITEM_FIELD_DONE_MEANS, ITEM_VIEW_CANCELED_NOTE, ITEM_VIEW_DELETED,
  ITEM_VIEW_DONE_NOTE, ITEM_VIEW_FIRST, ITEM_VIEW_LAST, ITEM_VIEW_LOADING, ITEM_VIEW_LOADING_NEXT, ITEM_VIEW_SHOW_LESS,
  ITEM_VIEW_SHOW_MORE, ITEM_VIEW_SHOWN, ITEMS_READ_FAILED, ITEMS_RETRY,
} from '../../../bots/textsItems'
import { CHATS_HOME, PANEL_TAB_HOME } from '../../../bots/textsPage'
import { renderMarkdown } from '../../../conversation/markdown'
import { useBotItemsStore } from '../../../stores/botItems'
import { useBotsStore } from '../../../stores/bots'
import { splitParts } from '../../../textParts'
import IconFermata from '../../icons/IconFermata.vue'
import { BTN, BTN_QUIET, ERROR } from '../../ui/buttonStyles'
import TextParts from '../../ui/TextParts.vue'
import BotItemActivity from './BotItemActivity.vue'
import BotItemCommentBox from './BotItemCommentBox.vue'
import BotItemHeader from './BotItemHeader.vue'
import BotItemLinks from './BotItemLinks.vue'
import BotItemQuestion from './BotItemQuestion.vue'
import BotItemSnoozeChoices from './BotItemSnoozeChoices.vue'
import { useItemActions } from './useItemActions'

// The page of an item, inside the panel of its bot (`?item=<uid>` on the Start tab) or, with `stepper` off, wherever the Inbox
// puts it. It reads the item in full (`showItem`) and keeps reading it as the socket says the items of the bot changed.
//
// From the top: what it is and its state, what the bot asks, when to see it again, what it is about, what happened, and the box to
// answer, always in reach at the bottom.
//
// - A link to an item that is gone (a deleted bot, an item that does not exist) says so, without noise in the console; one that
//   belongs to another bot takes the route to that bot.
// - The keys of the page go first to the question (`handleKey`: 1 to 9 pick an answer); what it does not use, Esc outside a field
//   goes back.
// - The comment is sent from here, because the Activity keeps what did not go: a comment the backend did not receive waits there
//   as "Não enviado" and is sent again with the same `request_id`. A refusal (the question was replaced, the bot is paused) keeps
//   what the person wrote, shows the backend's message and reads the item again.
const props = defineProps<{ uid: string; botId: string; stepper: boolean; backLabel?: string }>()
const emit = defineEmits<{ back: [] }>()

const store = useBotItemsStore()
const bots = useBotsStore()
const router = useRouter()
const route = useRoute()

const root = ref<HTMLElement | null>(null)
const questionRef = ref<InstanceType<typeof BotItemQuestion> | null>(null)
const commentBox = ref<InstanceType<typeof BotItemCommentBox> | null>(null)

const shown = computed(() => store.open[props.uid] ?? null)
const item = computed(() => shown.value?.item ?? null)
const allEvents = computed(() => [...(shown.value?.events ?? [])].sort((a, b) => eventNumber(a.id) - eventNumber(b.id)))
const events = computed(() => allEvents.value.slice(-shownCount.value))
const hasEarlier = computed(() => allEvents.value.length > shownCount.value)
const botName = computed(() => item.value?.owner.name ?? bots.byId(item.value?.owner.botId ?? props.botId)?.name ?? '')

const actions = useItemActions(() => item.value?.owner.botId ?? props.botId)
const isOpen = computed(() => item.value?.status !== 'done' && item.value?.status !== 'canceled')
/** When the item got the status it has: the last event that moved it, or the one that made it. */
const since = computed(() => allEvents.value.filter((event) => event.kind === 'status').at(-1)?.at ?? item.value?.createdAt ?? 0)

// --- Reading --------------------------------------------------------------------------------------------

const deleted = ref(false)
const failed = ref(false)
// The backend gives the events oldest first, 50 a page, and `more_after` leads to newer ones. The page reads them all (up to
// `MAX_PAGES` pages) and shows the newest `PAGE`; "Mostrar anteriores" shows 50 older ones at a time, with no new request.
const PAGE = 50
const MAX_PAGES = 10
const shownCount = ref(PAGE)
let attempt = 0

const isGone = (error: unknown) =>
  error instanceof ApiError && (error.status === 404 || error.data?.code === 'not_found' || error.data?.code === 'bot_not_found')

/**
 * Reads the item and all its events. Nothing of the item on screen changes until the last page is in: the Activity does not jump
 * back to the first page on every reading.
 */
async function load() {
  const mine = ++attempt
  const uid = props.uid
  try {
    let result = await showItem(uid)
    const all = [...result.events]
    for (let read = 1; read < MAX_PAGES && result.more_after; read++) {
      if (mine !== attempt) return
      result = await showItem(uid, result.more_after)
      all.push(...result.events)
    }
    if (mine !== attempt) return
    store.open[uid] = { item: result.item, events: all, more_after: null }
    deleted.value = false
    failed.value = false
  } catch (error) {
    if (mine !== attempt) return
    if (isGone(error)) deleted.value = true
    // Without the item there is nothing to show but the failure; with it, a failed reading leaves what was there.
    else if (!store.open[uid]) failed.value = true
  }
}

function start() {
  shownCount.value = PAGE
  deleted.value = false
  failed.value = false
  sendError.value = null
  replying.value = false
  void load()
}

onMounted(() => {
  start()
  // The next and the previous come from the groups of the bot.
  if (props.stepper && !store.tracks(props.botId)) void store.load(props.botId)
})
watch(() => props.uid, start)
onBeforeUnmount(() => { attempt++ })

// The socket said the items of the bot changed: read this one again.
watch(() => (store.touched[props.botId] ?? 0) + (store.touched['*'] ?? 0), () => { if (!deleted.value) void load() })

// An item of another bot (a link from a conversation, the Inbox): the page of its owner.
watch(item, (current) => {
  if (!current || current.owner.botId === props.botId) return
  void router.replace({ name: 'bot', params: { id: current.owner.botId }, query: { ...route.query, item: current.uid } })
}, { immediate: true })

// --- The list: previous and next ------------------------------------------------------------------------

const ordered = computed(() => store.orderedUids(props.botId))
const position = computed(() => {
  const at = ordered.value.indexOf(props.uid)
  return at < 0 ? null : { index: at + 1, total: ordered.value.length }
})

// What a screen reader is told about the item the person stepped to.
const announcement = ref('')
let steppedTo: string | null = null

function step(delta: -1 | 1) {
  const list = ordered.value
  const at = list.indexOf(props.uid)
  if (at < 0) return
  const target = list[at + delta]
  if (!target) {
    announcement.value = delta < 0 ? ITEM_VIEW_FIRST : ITEM_VIEW_LAST
    return
  }
  steppedTo = target
  if (!store.open[target]) announcement.value = ITEM_VIEW_LOADING_NEXT
  void router.replace({ query: { ...route.query, item: target } })
}

watch(item, (current) => {
  if (!current || current.uid !== steppedTo || current.uid !== props.uid) return
  steppedTo = null
  if (position.value) announcement.value = fill(ITEM_VIEW_SHOWN, { index: position.value.index, total: position.value.total, title: current.title })
  void nextTick(() => root.value?.focus({ preventScroll: true }))
})

// --- Description and fields -----------------------------------------------------------------------------

// A description with headings opens by its parts; a plain one that is long starts folded.
const byParts = computed(() => splitParts(item.value?.description ?? '').length > 1)
const COLLAPSED_PX = 144
const descEl = ref<HTMLElement | null>(null)
const expanded = ref(false)
const overflowing = ref(false)
watch(() => props.uid, () => { expanded.value = false })
watch([descEl, () => item.value?.description], () => {
  void nextTick(() => { overflowing.value = (descEl.value?.scrollHeight ?? 0) > COLLAPSED_PX })
}, { flush: 'post' })

const chatTo = computed(() => {
  const current = item.value
  if (!current) return botRoute(props.botId)
  // A chat that is gone, or the Home Chat, opens the Home Chat of the bot.
  if (current.chat.kind === 'home' || current.chat.gone) return botRoute(current.owner.botId)
  return botRoute(current.owner.botId, current.chat.id.replace(/^chat:/, ''))
})
const chatName = computed(() => (item.value?.chat.kind === 'home' ? CHATS_HOME : (item.value?.chat.title ?? ITEM_CHAT_FALLBACK)))
const closeNoteLabel = computed(() => (item.value?.status === 'canceled' ? ITEM_VIEW_CANCELED_NOTE : ITEM_VIEW_DONE_NOTE))

// --- Sending comments -----------------------------------------------------------------------------------

const pendingBy = ref<Record<string, PendingComment[]>>({})
const pending = computed(() => pendingBy.value[props.uid] ?? [])
const sendError = ref<string | null>(null)
// The bot is paused or the bots are off: nothing is sent until that changes.
const blocked = ref<string | null>(null)
watch(() => bots.byId(props.botId)?.paused, () => { blocked.value = null })
const inFlight = ref(0)
const replying = ref(false)
watch(() => item.value?.question?.eventId, () => { replying.value = false })

function setPending(uid: string, list: PendingComment[]) {
  pendingBy.value = { ...pendingBy.value, [uid]: list }
}
const patchPending = (uid: string, requestId: string, changes: Partial<PendingComment>) =>
  setPending(uid, (pendingBy.value[uid] ?? []).map((entry) => (entry.requestId === requestId ? { ...entry, ...changes } : entry)))
const dropPending = (uid: string, requestId: string) =>
  setPending(uid, (pendingBy.value[uid] ?? []).filter((entry) => entry.requestId !== requestId))

/** Sends one comment: `sent`, `refused` (the backend said no, with its reason and `code`) or `lost` (the backend was not reached). */
async function deliver(uid: string, entry: PendingComment): Promise<{ kind: 'sent' | 'lost' } | { kind: 'refused'; code: string | null }> {
  sendError.value = null
  inFlight.value++
  try {
    store.applyWrite(await commentItem(uid, commentBodyOf(entry)))
    return { kind: 'sent' }
  } catch (error) {
    const code = error instanceof ApiError && typeof error.data?.code === 'string' ? error.data.code : null
    // No answer at all, or a server that failed: the comment may or may not have arrived, and sending it again is safe (same request_id).
    if (!(error instanceof ApiError) || (code === null && (error.status === 0 || error.status >= 500))) return { kind: 'lost' }
    if (isGone(error)) deleted.value = true
    sendError.value = error.message
    if (code === 'bot_paused' || code === 'bots_disabled') blocked.value = error.message
    // The item is not what the screen showed (a new question, closed meanwhile): read it again.
    if (code === 'item_changed' || code === 'item_closed') void load()
    return { kind: 'refused', code }
  } finally {
    inFlight.value--
  }
}

async function sendEntry(entry: PendingComment): Promise<SendResult> {
  const uid = props.uid
  const result = await deliver(uid, entry)
  if (result.kind === 'sent') return 'sent'
  if (result.kind === 'refused') return 'kept'
  setPending(uid, [...(pendingBy.value[uid] ?? []), entry])
  return 'queued'
}

const send = (draft: CommentDraft) =>
  sendEntry({ ...draft, skipped: [], at: Date.now(), sending: false })

async function onAnswer(answer: { text: string; answers: string; skipped: string[] }) {
  const uid = props.uid
  const result = await sendEntry({
    requestId: newRequestId(), text: answer.text, images: [], answers: answer.answers, plain: false,
    skipped: answer.skipped, at: Date.now(), sending: false,
  })
  // The answer is taken: what was picked for that question is no longer waiting to be sent, so a later question of the item (the
  // bot asking again) never shows it as "not sent yet". A refused or queued answer keeps the picks, to be sent again.
  if (result === 'sent') dropHeld(uid, answer.answers)
}

// The question went away from the item (answered, closed, the item moved on): nothing is held for it nor remembered as the last
// one seen. The component of the question is gone by then (`v-if`), so it cannot do this itself. A question swapped for another
// one with no pause in between is not this: the component sees it and shows the notice if there were unsent picks.
watch([() => props.uid, () => item.value?.question?.eventId], ([uid, now], [before, was]) => {
  if (now || !was || uid !== before) return
  noteQuestion(uid, null)
  dropHeld(uid, was)
})

// A comment that waits to be sent again can be answering a question the bot has since replaced: the backend refuses it
// (`item_changed`) every time. The item is read again, and if its question is no longer the one the comment answered, the comment
// becomes a plain comment (no `answers`, a new `request_id`, since it is no longer the same request) that the person sends with the
// next "Tentar de novo". The message of the backend stays on screen, so nothing answers the new question without the person seeing it.
async function retry(requestId: string) {
  const uid = props.uid
  const entry = (pendingBy.value[uid] ?? []).find((candidate) => candidate.requestId === requestId)
  if (!entry || entry.sending) return
  patchPending(uid, requestId, { sending: true })
  const result = await deliver(uid, entry)
  if (result.kind === 'sent') {
    dropPending(uid, requestId)
    return
  }
  if (result.kind === 'refused' && result.code === 'item_changed' && entry.answers) {
    await load()
    if (store.open[uid]?.item.question?.eventId !== entry.answers) {
      patchPending(uid, requestId, { sending: false, answers: null, plain: true, skipped: [], requestId: newRequestId() })
      return
    }
  }
  patchPending(uid, requestId, { sending: false })
}

function toBox() {
  replying.value = true
  void nextTick(() => commentBox.value?.focus())
}

// --- Keys -----------------------------------------------------------------------------------------------

function inField(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null
  if (!el || !el.tagName) return false
  if (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.tagName === 'SELECT') return true
  if (el.closest?.('[role="textbox"]')) return true
  const editable = el.closest?.('[contenteditable]')
  return !!editable && editable.getAttribute('contenteditable') !== 'false'
}

function onKeydown(event: KeyboardEvent) {
  // The question first: 1 to 9 pick an answer.
  if (questionRef.value?.handleKey(event)) {
    event.preventDefault()
    return
  }
  if (event.key !== 'Escape' || event.defaultPrevented || event.isComposing) return
  if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return
  if (inField(event.target)) return
  // A menu or a dialog of the page closes with its own Esc.
  const overlay = (event.target as HTMLElement | null)?.closest?.('[role="menu"], [role="dialog"], [role="alertdialog"]')
  if (overlay && root.value?.contains(overlay)) return
  event.preventDefault()
  emit('back')
}
</script>

<template>
  <section ref="root" data-test="item-view" tabindex="-1" class="flex h-full min-h-0 grow flex-col outline-none" @keydown="onKeydown">
    <div data-test="item-live" role="status" aria-live="polite" class="sr-only">{{ announcement }}</div>
    <template v-if="item && !deleted">
      <div class="min-h-0 grow overflow-y-auto">
        <BotItemHeader :item="item" :stepper="stepper" :position="position" :since="since" :back-label="backLabel" @back="emit('back')" @step="step" />
        <div class="flex flex-col gap-6 px-4 pb-6">
          <section v-if="item.question" class="flex flex-col gap-3 rounded-xl border border-secondary/50 bg-panel p-4">
            <h3 class="m-0 flex items-center gap-2 text-sm font-semibold text-secondary-soft"><IconFermata :size="15" />{{ fill(ITEM_ASK_CHAT_TITLE, { bot: botName }) }}</h3>
            <BotItemQuestion
              ref="questionRef"
              :item="item"
              :bot-name="botName"
              :disabled="inFlight > 0 || blocked !== null"
              @answer="onAnswer"
              @to-box="toBox"
            />
          </section>
          <BotItemSnoozeChoices v-if="isOpen" :snoozed-until="item.snoozed ? item.snoozedUntil : null" @snooze="(at) => actions.snooze([item!], at)" />
          <p v-if="item.closeNote" data-test="item-close-note" class="m-0 max-w-[72ch] text-sm text-fg-muted [overflow-wrap:anywhere]">
            <span class="font-medium text-fg">{{ closeNoteLabel }}</span> {{ item.closeNote }}
          </p>
          <div v-if="item.description && byParts" data-test="item-description">
            <TextParts :key="item.uid" :text="item.description" />
          </div>
          <div v-else-if="item.description">
            <!-- eslint-disable-next-line vue/no-v-html -- `renderMarkdown` never lets raw HTML through (`html: false`). -->
            <div ref="descEl" data-test="item-description" class="markdown max-w-[72ch] overflow-hidden" :class="expanded ? '' : 'max-h-36'" v-html="renderMarkdown(item.description)" />
            <button
              v-if="overflowing || expanded"
              type="button"
              data-test="item-description-toggle"
              :aria-expanded="expanded"
              :class="[BTN_QUIET, '-ml-2.5 mt-1']"
              @click="expanded = !expanded"
            >{{ expanded ? ITEM_VIEW_SHOW_LESS : ITEM_VIEW_SHOW_MORE }}</button>
          </div>
          <dl class="m-0 grid grid-cols-[auto_1fr] gap-x-5 gap-y-2 text-sm">
            <template v-if="item.doneMeans">
              <dt class="text-fg-muted">{{ ITEM_FIELD_DONE_MEANS }}</dt>
              <dd data-test="item-done-means" class="m-0 text-fg [overflow-wrap:anywhere]">{{ item.doneMeans }}</dd>
            </template>
            <dt class="text-fg-muted">{{ ITEM_FIELD_CHAT }}</dt>
            <dd class="m-0 min-w-0">
              <RouterLink data-test="item-chat" :to="chatTo" class="rounded text-fg underline decoration-line-strong underline-offset-4 hover:decoration-fg focus-visible:outline-2 focus-visible:outline-primary [overflow-wrap:anywhere]">{{ item.chat.gone ? ITEM_CHAT_DELETED : chatName }}</RouterLink>
            </dd>
          </dl>
          <BotItemLinks :item="item" />
          <BotItemActivity
            :item="item"
            :events="events"
            :pending="pending"
            :has-earlier="hasEarlier"
            @more="shownCount += PAGE"
            @retry="retry"
            @discard="(requestId) => dropPending(uid, requestId)"
          />
        </div>
      </div>
      <footer class="shrink-0 border-t border-line bg-bg px-4 pt-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]">
        <p v-if="sendError" data-test="comment-error" role="alert" :class="[ERROR, 'mb-2']">{{ sendError }}</p>
        <BotItemCommentBox
          ref="commentBox"
          :key="item.uid"
          :item="item"
          :bot-name="botName"
          :replying="replying"
          :blocked="blocked"
          :send="send"
        />
      </footer>
    </template>
    <div v-else class="flex flex-col items-start gap-3 px-4 py-4">
      <button
        type="button"
        data-test="item-back"
        :class="[BTN_QUIET, '-ml-2.5']"
        @click="emit('back')"
      >{{ backLabel ?? PANEL_TAB_HOME }}</button>
      <p v-if="deleted" data-test="item-deleted" role="status" class="m-0 text-sm text-fg-muted">{{ ITEM_VIEW_DELETED }}</p>
      <template v-else-if="failed">
        <p data-test="item-failed" role="alert" class="m-0 text-sm text-fg-muted">{{ ITEMS_READ_FAILED }}</p>
        <button
          type="button"
          data-test="item-retry"
          :class="BTN"
          @click="start"
        >{{ ITEMS_RETRY }}</button>
      </template>
      <p v-else data-test="item-loading" role="status" class="m-0 text-sm text-fg-muted">{{ ITEM_VIEW_LOADING }}</p>
    </div>
  </section>
</template>
