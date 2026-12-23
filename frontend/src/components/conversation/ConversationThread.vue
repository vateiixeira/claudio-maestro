<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, provide, reactive, ref, shallowRef, watch } from 'vue'
import { SESSION_ID_KEY, useChangesPanelStore } from '../../stores/changesPanel'
import { ApiError, errorMessage, markSessionSeen } from '../../api/http'
import { useEventSocket } from '../../api/socket'
import DayMark from './DayMark.vue'
import MessageComposer from './MessageComposer.vue'
import PromptCards from './PromptCards.vue'
import TurnEntries from './TurnEntries.vue'
import SubagentStrip from './SubagentStrip.vue'
import StalledNotice from './StalledNotice.vue'
import WorkerApprovals from '../orchestration/WorkerApprovals.vue'
import WorkerDock from '../orchestration/WorkerDock.vue'
import TurnLiveLine from './TurnLiveLine.vue'
import TurnTasks from './TurnTasks.vue'
import UserMessage from './UserMessage.vue'
import { CLOSED_COMPOSER, PAUSED_COMPOSER } from '../../bots/textsChat'
import { chatQuestions } from '../../bots/chatQuestions'
import { useBotItemsStore } from '../../stores/botItems'
import { useBotsStore } from '../../stores/bots'
import { useSessionsStore } from '../../stores/sessions'
import BotChatEmpty from '../bots/BotChatEmpty.vue'
import BotFirstScreen from '../bots/BotFirstScreen.vue'
import BotChatQuestion from '../bots/items/BotChatQuestion.vue'
import { useOrchestrationStore } from '../../stores/orchestration'
import { hasMarks, marksFor, placeTimeline } from '../../orchestration/timeline'
import { dispatchTitles, mailTurnLabel } from '../../orchestration/mail'
import { findLastMessage, MESSAGE_FOCUS_KEY } from '../../conversation/find'
import { buildItemTree, deriveSubagents, stripSubagents, SUBAGENT_FOCUS_KEY, waitingText, type SubagentFocus } from '../../conversation/subagents'
import { buildTurns, summaryText, turnSummary, type Turn } from '../../conversation/turns'
import { NO_DAYS, placeDays } from '../../conversation/dayMarks'
import { waitingIdsOf } from '../../conversation/waiting'
import { hasUnrecoveredFailure } from '../../conversation/work'
import { liveActivity, liveDetail, showTurnTasks, turnTaskStates } from '../../conversation/liveTurn'
import { COLLAPSE_OPENING_KEY } from '../../conversation/collapseActivity'
import { isNearEnd, turnKeys } from '../../conversation/liveItems'
import SessionControls from '../session/SessionControls.vue'
import { useConversationStore } from '../../stores/conversation'
import { useProjectsStore } from '../../stores/projects'
import type { ToolItem } from '../../types/conversation'
import { isBareShortcut } from '../../keyboardShortcutGuard'

const props = withDefaults(defineProps<{ id: string; visible?: boolean; find?: string }>(), { visible: true })
const emit = defineEmits<{ missing: []; 'find-done': [] }>()

const conversations = useConversationStore()
const changesPanel = useChangesPanelStore()
const projects = useProjectsStore()
const sessionsStore = useSessionsStore()
// The session as the lists know it: what the backend says about it beyond the conversation (a stalled turn).
const listedSession = computed(() => sessionsStore.find(conv.value?.sessionId ?? props.id) ?? null)
const socket = useEventSocket()

const loadError = ref<string | null>(null)
// Something arrived while the user was reading above: 'prompt' (needs them) outranks 'news'.
const unseen = ref<'news' | 'prompt' | null>(null)
const conv = computed(() => conversations.get(props.id))
const project = computed(() => (conv.value?.projectId != null ? projects.byId(conv.value.projectId) : undefined))
// The project's folder was deleted or moved: nothing that runs in it can work.
const unavailableReason = computed(() =>
  project.value && !project.value.available
    ? 'A pasta do projeto não existe mais. Restaure a pasta para voltar a enviar mensagens.'
    : null,
)

// "Ver alterações" in an edit card opens the changes panel for this session.
provide(SESSION_ID_KEY, computed(() => props.id))

// Loads in flight; "Tentar de novo" is aria-disabled (it keeps keyboard focus) while any is out.
const reloads = ref(0)
const reloading = computed(() => reloads.value > 0)
let unmounted = false
onBeforeUnmount(() => { unmounted = true })

async function reload() {
  const id = props.id
  reloads.value++
  try {
    const loaded = await conversations.load(id)
    // Left the conversation while it loaded: the store dropped the answer, nothing to show or mark.
    if (unmounted || id !== props.id || !loaded) return
    loadError.value = null
    markSeenSoon()
    historyLoaded.value = true
    if (pendingFind.value !== null) void applyFind()
  } catch (e) {
    if (unmounted || id !== props.id) return
    if (e instanceof ApiError && e.status === 404) {
      emit('missing')
      return
    }
    loadError.value = errorMessage(e)
  } finally {
    reloads.value--
  }
}

// Tells the backend the user has looked at this session: after loading, when the
// conversation gets focus and when new items arrive, but only while it is visible.
const SEEN_DELAY = 300
let seenTimer: ReturnType<typeof setTimeout> | null = null
const canSee = () => props.visible && document.visibilityState !== 'hidden'
function cancelSeen() {
  if (seenTimer) clearTimeout(seenTimer)
  seenTimer = null
}
function markSeenSoon() {
  if (!canSee()) return
  cancelSeen()
  const id = props.id
  seenTimer = setTimeout(() => {
    seenTimer = null
    if (!canSee() || id !== props.id) return
    markSessionSeen(id).catch(() => {
      // Not worth bothering the user; the next focus or item tries again.
    })
  }, SEEN_DELAY)
}
watch(() => conv.value?.items.length, (length, before) => {
  if (length !== undefined && before !== undefined && length > before) markSeenSoon()
})
// A turn can end by updating existing items only; its result still counts as news.
watch(() => conv.value?.lastResult, (result, before) => {
  if (result && result !== before) markSeenSoon()
})
watch(() => props.visible, (visible) => (visible ? markSeenSoon() : cancelSeen()))
onBeforeUnmount(cancelSeen)

// Leaving a conversation drops what the store kept of it: the next visit starts from
// its snapshot (no stale turn result or decision card), and its images and diff go.
function leave(id: string) {
  conversations.forget(id)
  if (changesPanel.sessionId === id) changesPanel.close()
}

let offs: Array<() => void> = []
watch(
  () => props.id,
  (id, previous) => {
    offs.forEach((off) => off())
    if (previous !== undefined && previous !== id) leave(previous)
    offs = [
      socket.onSession(id, (event) => conversations.receive(event)),
      // Every opening, the first included: events between the snapshot and it were lost.
      socket.onOpen(() => { void reload() }),
    ]
    loadError.value = null
    unseen.value = null
    void reload()
  },
  { immediate: true },
)
onBeforeUnmount(() => {
  offs.forEach((off) => off())
  leave(props.id)
})

// Items with a parent tool are shown inside that tool's block (subagent card or indent); a subagent's
// file writes also show up as rows of the thread, with the subagent's name.
const tree = computed(() => buildItemTree(conv.value?.items ?? []))
const rows = computed(() => tree.value.top)
const sessionActive = computed(() => conv.value?.state === 'running' || conv.value?.state === 'awaiting_decision')
// Subagents and background commands still running, in conversation order. When the main turn
// is over, these are what the session is still waiting for.
const backgroundRunning = computed(() =>
  deriveSubagents(conv.value?.items ?? [], sessionActive.value).filter((entry) => entry.status === 'running'),
)
const waitingLabel = computed(() => waitingText(backgroundRunning.value))
// The numbers at the right of a turn's separator: what the turn did, or "em andamento" while it runs.
function turnStats(turn: Turn, done: boolean): string {
  const summary = turnSummary(turn, tree.value.childrenOf)
  if (done) return summary.actions ? summaryText(summary) : ''
  return summary.actions ? `em andamento · ${summaryText(summary)}` : 'em andamento'
}
// The lines the orchestration left in the conversation of a coordinator (a worker started, a request answered); only it
// has them. The dock of the conversation keeps the store reading.
const orchestration = useOrchestrationStore()
const isCoordinator = computed(() => listedSession.value?.orchestration_role === 'coordinator')
const timeline = computed(() => (isCoordinator.value ? orchestration.docks[props.id]?.timeline ?? [] : []))
const turns = computed(() => {
  const list = buildTurns(rows.value)
  const marks = placeTimeline(list, timeline.value)
  // The chat of a bot goes on for weeks: it says which day each stretch is from. An ordinary conversation does not.
  const days = chatBot.value ? placeDays(list) : []
  const taskStates = turnTaskStates(list)
  // A pending decision or a connecting session is still inside the turn.
  const running = sessionActive.value || conv.value?.state === 'connecting'
  return list.map((turn, index) => {
    const last = index === list.length - 1
    const done = !last || !running
    // Over for the main turn, but not for the background work it started.
    const waiting = done && last && backgroundRunning.value.length > 0
    const stats = turnStats(turn, done)
    // Duration and cost belong to the last turn only: the result is the session's last one.
    const summary = done && !waiting && last && resultParts.value.length ? resultParts.value.join(' · ') : ''
    const tasks = taskStates[index]!
    return {
      turn, done, last, waiting, summary, stats, failed: done && !waiting && last && resultFailed.value,
      tasks: tasks.tasks, showTasks: showTurnTasks(tasks, done), marks: marksFor(marks, index),
      days: days[index] ?? NO_DAYS,
    }
  })
})
const composerSession = computed(() => conv.value?.sessionId ?? props.id)
// The bot this chat belongs to, when it is a bot's: what the lists say of the session, kept fresh by what the bots store read.
const botsStore = useBotsStore()
// With "Ativar bots" off every bot surface is gone: the conversation is an ordinary one and nothing of the bot is drawn.
const chatBot = computed(() => {
  const ofSession = listedSession.value?.bot
  if (!ofSession || !botsStore.settings.enabled) return null
  const read = botsStore.byId(ofSession.id)
  return {
    name: read?.name ?? ofSession.name,
    mascot: read?.mascot ?? ofSession.mascot,
    color: read?.color ?? ofSession.color,
    paused: read?.paused ?? ofSession.paused ?? false,
    firstRun: read?.first_run ?? ofSession.first_run ?? false,
    description: read?.description ?? null,
  }
})
// What the bot asks the person on the items of this chat (Needs you), shown after the conversation like the requests of the Claude.
const botItems = useBotItemsStore()
const itemQuestions = computed(() => {
  const ofSession = listedSession.value?.bot
  if (!ofSession || !chatBot.value) return []
  const homeId = botsStore.byId(ofSession.id)?.chat_session_id ?? (ofSession.home ? composerSession.value : null)
  return chatQuestions(botItems.needsYouAll, { botId: ofSession.id, sessionId: composerSession.value, homeId })
})
// The socket keeps the list fresh, but nobody reads it when the app opens straight on a chat.
watch(() => (chatBot.value ? listedSession.value?.bot?.id : undefined), (botId) => { if (botId) void botItems.reloadNeedsYou() }, { immediate: true })
/** The requests on screen that wait for the person, of either kind. */
const requestCount = computed(() => (conv.value ? conv.value.prompts.length + itemQuestions.value.length : undefined))
// A closed chat of the bot (an earlier Home Chat, opened from the list of chats) takes no message: it is only to be read.
const chatClosed = computed(() => {
  const ofSession = listedSession.value?.bot
  if (!ofSession || !botsStore.settings.enabled) return false
  // The summary of the session says it (it covers a cold link and a list that hides the closed chats); the chats read are the fallback.
  if (typeof ofSession.closed === 'boolean') return ofSession.closed
  return !!botsStore.chats[ofSession.id]?.some((chat) => chat.sessionId === composerSession.value && chat.closed)
})
// The first screen stays until the bot says something (a quiet reply counts: the bot answered).
const botSpoke = computed(() => (conv.value?.items ?? []).some((item) => item.type === 'text'))
const showFirstScreen = computed(() => !!chatBot.value?.firstRun && !botSpoke.value)
const kickoffSent = computed(() => (conv.value?.items ?? []).some((item) => item.type === 'user' && item.kickoff))
// The first kickoff of the conversation is the creation; the ones after it restart the setup.
const kickoffAgain = computed(() => {
  const ids = (conv.value?.items ?? []).filter((item) => item.type === 'user' && item.kickoff).map((item) => item.id)
  return new Set(ids.slice(1))
})
const composerState = computed(() => conv.value?.state ?? 'idle')
// The line of the running turn: what it does now (a request waits, an action runs, a reply is written, or it thinks).
const liveText = computed(() => {
  const last = turns.value[turns.value.length - 1]
  if (!last || last.done) return ''
  return liveActivity(last.turn, sessionActive.value, waitingIds.value, (conv.value?.prompts.length ?? 0) > 0)
})
// The command under the live line, when the action that runs has a description.
const liveCommand = computed(() => {
  const last = turns.value[turns.value.length - 1]
  if (!last || last.done) return ''
  return liveDetail(last.turn, sessionActive.value, waitingIds.value)
})
// What was already there when the conversation opened (or was switched to) is history and appears
// at once; whatever shows up afterwards arrived live and enters with a motion. Rows that only
// change (streaming text, a result arriving, a work block growing) keep their key and never re-enter.
const historyKeys = shallowRef<ReadonlySet<string> | null>(null)
watch(
  () => (conv.value ? props.id : null),
  (id) => {
    historyKeys.value = id ? turnKeys(turns.value.map((t) => t.turn), conv.value?.prompts ?? []) : null
  },
  { immediate: true, flush: 'pre' },
)
const isLive = (key: string) => historyKeys.value !== null && !historyKeys.value.has(key)

// Last finished reply of the assistant, for the polite live region.
const announcement = computed(() => {
  const items = conv.value?.items ?? []
  for (let i = items.length - 1; i >= 0; i--) {
    const item = items[i]!
    if (item.type !== 'text') continue
    if (item.streaming || ('parent_tool_use_id' in item && item.parent_tool_use_id)) return ''
    return `Resposta concluída: ${item.text.slice(0, 300)}`
  }
  return ''
})
const taskList = computed(() => conversations.taskList(props.id))
const waitingIds = computed(() => waitingIdsOf(conv.value?.items ?? [], conv.value?.prompts ?? []))

// Strip above the message field: the current subagents while any of them runs.
const subagentEntries = computed(() => stripSubagents(deriveSubagents(conv.value?.items ?? [], sessionActive.value)))
// The card the user picked in the strip: opened, marked for a moment and scrolled to.
const HIGHLIGHT_MS = 2000
// A bit more than the opening transition (--motion-enter, 200ms).
const OPEN_WAIT_MS = 220
let focusRun = 0
// Counts the Collapse transitions that began; it only ever goes up, so an opening is seen even when another block closes at the same time.
let collapseOpenings = 0
provide(COLLAPSE_OPENING_KEY, () => { collapseOpenings++ })
const subagentFocus = ref<SubagentFocus | null>(null)
provide(SUBAGENT_FOCUS_KEY, subagentFocus)
let focusTimer: ReturnType<typeof setTimeout> | null = null
onBeforeUnmount(() => { if (focusTimer) clearTimeout(focusTimer) })
async function goToSubagent(id: string) {
  const items = conv.value?.items ?? []
  // The subagent cards it sits inside must open too.
  const byToolUse = new Map(items.flatMap((i) => (i.type === 'tool' ? [[i.tool_use_id, i] as const] : [])))
  const path: string[] = [id]
  for (let cur = items.find((i) => i.id === id); cur && 'parent_tool_use_id' in cur && cur.parent_tool_use_id; ) {
    const parent = byToolUse.get(cur.parent_tool_use_id)
    if (!parent || path.includes(parent.id)) break
    path.push(parent.id)
    cur = parent
  }
  if (focusTimer) clearTimeout(focusTimer)
  const run = ++focusRun
  subagentFocus.value = null
  await nextTick()
  // Blocks and rows open by growing (see Collapse): know whether this shortcut started any opening.
  const before = collapseOpenings
  subagentFocus.value = { id, path }
  await nextTick()
  const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  // The card has no height until the transition ends: scrolling now would aim at an empty spot.
  if (collapseOpenings > before && !reduce) {
    await new Promise<void>((resolve) => setTimeout(resolve, OPEN_WAIT_MS))
    if (unmounted || run !== focusRun) return
  }
  const card = Array.from(scroller.value?.querySelectorAll<HTMLElement>('[data-subagent-id]') ?? []).find((el) => el.dataset.subagentId === id)
  if (card) {
    card.scrollIntoView?.({ behavior: reduce ? 'auto' : 'smooth', block: 'center' })
    card.focus({ preventScroll: true })
  }
  focusTimer = setTimeout(() => { subagentFocus.value = null }, HIGHLIGHT_MS)
}
// A search result opens the conversation with the term: once the history is in, the last message of
// the main conversation that has it is scrolled to the middle and marked for a moment.
const messageFocus = ref<string | null>(null)
provide(MESSAGE_FOCUS_KEY, messageFocus)
const pendingFind = ref<string | null>(null)
const findMissed = ref(false)
const historyLoaded = ref(false)
let findTimer: ReturnType<typeof setTimeout> | null = null
// The jump starts a smooth scroll from the end: its first scroll events are still near the end and
// must not hand the thread back to the follow-the-end rules (see onScroll).
const FIND_WINDOW_MS = 1000
let findUntil = 0
onBeforeUnmount(() => { if (findTimer) clearTimeout(findTimer) })
watch(() => props.find, (term) => {
  if (!term) return
  pendingFind.value = term
  if (historyLoaded.value) void applyFind()
}, { immediate: true })
async function applyFind() {
  const term = pendingFind.value
  if (term === null) return
  pendingFind.value = null
  findMissed.value = false
  const id = findLastMessage(conv.value?.items ?? [], term)
  emit('find-done')
  if (id === null) { findMissed.value = true; return }
  await nextTick()
  if (unmounted) return
  const target = Array.from(scroller.value?.querySelectorAll<HTMLElement>('[data-item-id]') ?? []).find((el) => el.dataset.itemId === id)
  if (!target) { findMissed.value = true; return }
  // The thread stays where the message is: the follow-the-end rules must not pull it back.
  atBottom.value = false
  unseen.value = null
  findUntil = Date.now() + FIND_WINDOW_MS
  smoothUntil = 0
  const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  target.scrollIntoView?.({ behavior: reduce ? 'auto' : 'smooth', block: 'center' })
  target.focus({ preventScroll: true })
  messageFocus.value = id
  if (findTimer) clearTimeout(findTimer)
  findTimer = setTimeout(() => { messageFocus.value = null }, HIGHLIGHT_MS)
}
// Open/closed chosen by the user per work block (by id); unset follows `blockOpen`.
const groupChoice = reactive(new Map<string, boolean>())
// By default a block is folded into its header line, running turn or not (the orange line says what runs).
// Only a failure nobody tried again opens it automatically; a single action stays as quiet as a group.
function blockOpen(entry: { id: string; items: ToolItem[] }): boolean {
  return groupChoice.get(entry.id)
    ?? hasUnrecoveredFailure(entry.items, sessionActive.value, waitingIds.value)
}
function toggleBlock(entry: { id: string; items: ToolItem[] }) {
  groupChoice.set(entry.id, !blockOpen(entry))
}

// Duration and cost of the last turn, shown in its end line; its error is shown apart, in red.
const resultParts = computed(() => {
  const result = conv.value?.lastResult
  if (!result) return []
  const parts: string[] = []
  if (result.duration_ms != null) {
    parts.push(`${(result.duration_ms / 1000).toLocaleString('pt-BR', { maximumFractionDigits: 1 })} s`)
  }
  if (result.total_cost_usd != null) {
    parts.push(`US$ ${result.total_cost_usd.toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 4 })}`)
  }
  return parts
})
const resultFailed = computed(() => conv.value?.lastResult?.is_error === true)

// Follows the end of the conversation only while the user is already there.
const scroller = ref<HTMLElement | null>(null)
const atBottom = ref(true)
// Set when the user sends a message from the composer: the user item that follows is their own, not news.
const OWN_SEND_WINDOW_MS = 5000
let ownSendAt = 0
const PROMPT_CARD = '[data-prompt-card]'
const jumpLabel = computed(() => (unseen.value === 'prompt' && (requestCount.value ?? 0) > 0 ? 'Pedido abaixo' : 'Novidades abaixo'))
// A smooth scroll to the end takes a while and passes through positions far from it: until it
// ends, moving down is the scroll following the end, not the user leaving it.
const SMOOTH_WINDOW_MS = 600
let smoothUntil = 0
let lastTop = 0
// Smooth, unless the system asks for less motion; while a smooth scroll runs, later follow-ups
// retarget it instead of cutting it short.
function scrollToEnd(el: HTMLElement, smooth: boolean) {
  if (!el.scrollTo) {
    el.scrollTop = el.scrollHeight
    return
  }
  const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  const glide = !reduce && (smooth || Date.now() < smoothUntil)
  if (glide) smoothUntil = Date.now() + SMOOTH_WINDOW_MS
  el.scrollTo({ top: el.scrollHeight, behavior: glide ? 'smooth' : 'auto' })
}
function jumpToEnd() {
  const el = scroller.value
  if (!el) return
  const toPrompt = jumpLabel.value === 'Pedido abaixo'
  unseen.value = null
  scrollToEnd(el, true)
  // Whoever jumped for a request is sent to it: keyboard and screen reader users land on the card.
  if (toPrompt) el.querySelector<HTMLElement>(PROMPT_CARD)?.focus({ preventScroll: true })
}
// A reply being written (or catching up) grows the page without any event from the store: while the
// user is pinned to the end, the end follows it. Opening a row of work says nothing here, so it never pulls.
function onReveal() {
  const el = scroller.value
  if (el && atBottom.value) scrollToEnd(el, false)
}
function onScroll() {
  const el = scroller.value
  if (!el) return
  const movedDown = el.scrollTop > lastTop
  lastTop = el.scrollTop
  atBottom.value = (isNearEnd(el) && Date.now() >= findUntil) || (Date.now() < smoothUntil && movedDown)
  if (atBottom.value) unseen.value = null
  scheduleTurnUpdate()
}

// Sticky turn bar: the current turn is the last one whose start is above the bar.
const TURN_BAR_HEIGHT = 36
const currentTurn = ref(0)
const turnAnchors = () => Array.from(scroller.value?.querySelectorAll<HTMLElement>('[data-turn-anchor]') ?? [])
let turnFrame: number | null = null
let turnPending = false
function scheduleTurnUpdate() {
  if (turnPending) return
  turnPending = true
  turnFrame = requestAnimationFrame(() => {
    turnPending = false
    turnFrame = null
    updateCurrentTurn()
  })
  if (!turnPending) turnFrame = null
}
onBeforeUnmount(() => { if (turnFrame !== null) cancelAnimationFrame(turnFrame) })
function updateCurrentTurn() {
  const el = scroller.value
  if (!el) return
  // At the end (same rule as the auto-scroll), the last turn is the current one.
  if (atBottom.value) {
    currentTurn.value = Math.max(turns.value.length - 1, 0)
    return
  }
  const top = el.scrollTop + TURN_BAR_HEIGHT + 1
  let index = 0
  turnAnchors().forEach((anchor, i) => { if (anchor.offsetTop <= top) index = i })
  currentTurn.value = index
}
watch(() => turns.value.length, async () => {
  await nextTick()
  updateCurrentTurn()
})
const dispatchTitleMap = computed(() => dispatchTitles(orchestration.docks[props.id]))
// A turn that starts with the mail of agents is not the card's raw text ("De: DISPATCH:CTX_..."): it is named as its compact row.
const currentTurnText = computed(() => {
  const user = turns.value[currentTurn.value]?.turn.user
  const mail = user?.origin?.kind === 'orchestration' ? mailTurnLabel(user.origin.messages, (id) => dispatchTitleMap.value.get(id)) : null
  return mail || user?.text || 'Início da sessão'
})
function goToTurn(index: number) {
  const anchor = turnAnchors()[index]
  if (!anchor) return
  const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  anchor.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'start' })
  anchor.focus({ preventScroll: true })
  currentTurn.value = index
}

// "[" and "]" step through the turns like the bar's buttons, but only while this
// conversation is on screen; the shared guard keeps them out of dialogs, menus and text fields.
function onTurnKey(event: KeyboardEvent) {
  if (!isBareShortcut(event, '[') && !isBareShortcut(event, ']')) return
  if (!props.visible || turns.value.length < 2) return
  const index = currentTurn.value + (event.key === ']' ? 1 : -1)
  if (index < 0 || index >= turns.value.length) return
  event.preventDefault()
  goToTurn(index)
}
onMounted(() => document.addEventListener('keydown', onTurnKey))
onBeforeUnmount(() => document.removeEventListener('keydown', onTurnKey))
watch(
  () => [conv.value?.seq, conv.value?.items.length, requestCount.value],
  async ([, items, prompts], [, itemsBefore, promptsBefore]) => {
    const own = (items ?? 0) > (itemsBefore ?? 0)
      && Date.now() - ownSendAt < OWN_SEND_WINDOW_MS
      && conv.value?.items[conv.value.items.length - 1]?.type === 'user'
    if (own) {
      ownSendAt = 0
      atBottom.value = true
      unseen.value = null
    }
    if (!atBottom.value) {
      if ((prompts ?? 0) > (promptsBefore ?? 0)) unseen.value = 'prompt'
      else if ((items ?? 0) > (itemsBefore ?? 0) && unseen.value === null) unseen.value = 'news'
      return
    }
    await nextTick()
    const el = scroller.value
    // New content (an item or a request) glides to the end; a streamed token only keeps up.
    // The first load (before is undefined) is not news: the history goes to the end at once.
    const arrived = itemsBefore !== undefined && promptsBefore !== undefined
      && ((items ?? 0) > itemsBefore || (prompts ?? 0) > promptsBefore)
    // A search result may have taken the thread elsewhere while this waited for the DOM.
    if (!el || !atBottom.value) return
    const last = conv.value?.items.at(-1)
    const promptArrived = (prompts ?? 0) > (promptsBefore ?? 0)
    if (last?.type === 'tool' && last.tool_use_id.startsWith('codex-') && !promptArrived) {
      // A burst of tool updates can keep restarting the same smooth scroll.
      // Follow the rendered work block immediately, including when a result expands it.
      smoothUntil = 0
      scrollToEnd(el, false)
    } else {
      scrollToEnd(el, arrived)
    }
  },
)

// Images dropped anywhere on the conversation go to the message field.
const composer = ref<InstanceType<typeof MessageComposer> | null>(null)
function onDrop(event: DragEvent) {
  const files = Array.from(event.dataTransfer?.files ?? [])
  if (!files.length || !composer.value) return
  event.preventDefault()
  void composer.value.addFiles(files)
}
function onDragOver(event: DragEvent) {
  if (event.dataTransfer?.types?.includes('Files')) event.preventDefault()
}

function resolvePrompt(promptId: string) {
  conversations.resolvePrompt(props.id, promptId)
}
</script>

<template>
  <div class="flex min-h-0 grow flex-col" @focusin="markSeenSoon" @dragover="onDragOver" @drop="onDrop">
    <template v-if="conv">
      <!-- Screen readers hear finished replies only, never each streamed character. -->
      <div data-test="conversation-live" aria-live="polite" class="sr-only">{{ announcement }}</div>
      <div class="relative flex min-h-0 grow flex-col">
      <div ref="scroller" data-test="conversation-scroller" class="relative min-h-0 grow overflow-y-auto" @scroll="onScroll">
        <div
          v-if="turns.length >= 2"
          data-test="turn-bar"
          class="sticky top-0 z-10 border-b border-line bg-panel"
        >
          <div data-test="chat-bar-column" class="mx-auto flex h-9 w-full max-w-(--chat-width) items-center gap-2.5 px-4">
            <span class="cap shrink-0 text-fg-subtle">Turno {{ currentTurn + 1 }} de {{ turns.length }}</span>
            <span class="min-w-0 grow truncate text-[0.8125rem] text-fg">{{ currentTurnText }}</span>
            <button
              type="button"
              aria-label="Turno anterior"
              title="Turno anterior ([)"
              aria-keyshortcuts="["
              class="flex size-[26px] shrink-0 cursor-pointer items-center justify-center rounded-[7px] bg-transparent text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-40 disabled:hover:bg-transparent disabled:hover:text-fg-muted"
              :disabled="currentTurn === 0"
              @click="goToTurn(currentTurn - 1)"
            >
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m18 15-6-6-6 6" /></svg>
            </button>
            <button
              type="button"
              aria-label="Próximo turno"
              title="Próximo turno (])"
              aria-keyshortcuts="]"
              class="flex size-[26px] shrink-0 cursor-pointer items-center justify-center rounded-[7px] bg-transparent text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-40 disabled:hover:bg-transparent disabled:hover:text-fg-muted"
              :disabled="currentTurn >= turns.length - 1"
              @click="goToTurn(currentTurn + 1)"
            >
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6" /></svg>
            </button>
          </div>
        </div>
        <div data-test="chat-body-column" class="mx-auto flex w-full max-w-(--chat-width) flex-col gap-[18px] px-4 pt-5 pb-6">
          <p
            v-if="conv.historyTruncated"
            data-test="history-truncated"
            class="m-0 rounded-md border border-line bg-card px-3 py-1.5 text-center text-xs text-fg-muted"
          >Mostrando as mensagens mais recentes.</p>
          <BotFirstScreen v-if="chatBot && showFirstScreen" :bot="chatBot" :started="kickoffSent" :failed="conv.state === 'error'" />
          <BotChatEmpty v-else-if="chatBot && rows.length === 0" :bot="chatBot" :description="chatBot.description" />
          <p v-else-if="rows.length === 0" class="m-0 py-8 text-center text-sm text-fg-muted">
            Nenhuma mensagem ainda. Escreva abaixo para começar.
          </p>
          <template v-for="({ turn, done, last, waiting, summary, stats, failed, tasks, showTasks, marks, days }) in turns" :key="turn.user?.id ?? 'before-first-message'">
            <DayMark v-if="days.before !== null" :at="days.before" />
            <div v-if="turn.user" data-test="turn-separator" data-turn-anchor tabindex="-1" class="mt-1.5 flex scroll-mt-9 items-center gap-3 focus-visible:outline-2 focus-visible:outline-primary">
              <span data-test="turn-number" class="cap text-fg-subtle">Turno {{ turn.number }}</span>
              <span aria-hidden="true" class="h-px grow bg-line" />
              <span v-if="stats" data-test="turn-stats" class="shrink-0 font-mono text-xs text-fg-subtle">{{ stats }}</span>
            </div>
            <div
              data-test="turn"
              :data-turn-anchor="turn.user ? undefined : ''"
              :tabindex="turn.user ? undefined : -1"
              class="flex scroll-mt-9 flex-col gap-3.5 focus-visible:outline-2 focus-visible:outline-primary"
            >
              <UserMessage
                v-if="turn.user"
                :item="turn.user"
                :kickoff-again="kickoffAgain.has(turn.user.id)"
                :bot-name="chatBot?.name"
                :class="{ 'animate-enter': isLive(turn.user.id) }"
              />
              <TurnEntries
                v-if="turn.entries.length || hasMarks(marks)"
                :entries="turn.entries"
                :session-active="sessionActive"
                :waiting-ids="waitingIds"
                :children-of="tree.childrenOf"
                :origin-of="tree.originOf"
                :task-list="taskList"
                :is-live="isLive"
                :is-open="blockOpen"
                :marks="marks"
                :days="days.entries"
                @toggle="toggleBlock"
                @reveal="onReveal"
              />
              <div v-if="!done" data-test="turn-progress" class="flex flex-col gap-2.5">
                <TurnTasks v-if="showTasks" :tasks="tasks" />
                <TurnLiveLine :activity="liveText" :started-at="conv.runningSince" :tokens="conv.turnTokens" :detail="liveCommand" />
              </div>
              <TurnTasks v-else-if="showTasks" :tasks="tasks" muted />
              <div v-if="done" data-test="turn-end" class="flex flex-wrap items-center gap-y-0.5 text-xs text-fg-subtle">
                <button
                  v-if="waiting"
                  type="button"
                  data-test="turn-waiting"
                  class="flex min-h-6 cursor-pointer items-center gap-2 rounded border-none bg-transparent p-0 text-left text-xs text-fg-muted hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
                  title="Ir ao cartão"
                  @click="goToSubagent(backgroundRunning[0]!.id)"
                >
                  <span data-test="turn-waiting-dot" class="size-2 shrink-0 animate-pulse rounded-full bg-secondary motion-reduce:animate-none" aria-hidden="true" />
                  {{ waitingLabel }}
                </button>
                <template v-else>
                  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" class="mr-1.5 shrink-0" :class="last ? 'text-primary' : 'text-fg-subtle'" aria-hidden="true"><path d="M20 6 9 17l-5-5" /></svg>
                  <span data-test="turn-end-label" class="font-medium" :class="last ? 'text-primary-soft' : 'text-fg-subtle'">Concluído</span>
                  <span v-if="summary" data-test="turn-end-summary" class="text-fg-subtle">{{ ` · ${summary}` }}</span>
                  <template v-if="failed">
                    <span class="text-fg-subtle">{{ ' · ' }}</span>
                    <span data-test="turn-end-error" class="text-diff-del-fg">terminou com erro</span>
                  </template>
                </template>
              </div>
            </div>
          </template>
          <BotChatQuestion v-for="item in itemQuestions" :key="item.uid" :item="item" :bot-name="chatBot?.name ?? ''" :paused="chatBot?.paused ?? false" />
          <PromptCards :session-id="conv.sessionId" :prompts="conv.prompts" :is-live="isLive" @resolved="resolvePrompt" />
        </div>
      </div>
      <Transition enter-active-class="transition-opacity duration-150" enter-from-class="opacity-0" leave-active-class="transition-opacity duration-150" leave-to-class="opacity-0">
        <button
          v-if="unseen"
          type="button"
          data-test="jump-to-end"
          class="absolute bottom-3 left-1/2 z-20 flex min-h-8 -translate-x-1/2 cursor-pointer items-center gap-1.5 rounded-full border px-3.5 text-[0.8125rem] font-medium shadow-lg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
          :class="jumpLabel === 'Pedido abaixo' ? 'border-secondary bg-secondary text-secondary-fg hover:bg-secondary-soft' : 'border-line-strong bg-card text-fg hover:bg-elevated'"
          @click="jumpToEnd"
        >
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 5v14" /><path d="m19 12-7 7-7-7" /></svg>
          {{ jumpLabel }}
        </button>
      </Transition>
      </div>

      <div class="border-t border-line">
        <div data-test="chat-composer-column" class="mx-auto flex w-full max-w-(--chat-width) flex-col gap-2.5 px-4 pt-3 pb-3.5">
          <p
            v-if="conv.state === 'error'"
            data-test="session-error"
            role="alert"
            class="m-0 rounded-md border border-diff-del-fg/40 bg-diff-del-bg px-3 py-2 text-sm text-diff-del-fg"
          >
            {{ conv.error || 'A sessão parou com erro.' }} Você pode enviar de novo.
          </p>
          <!-- Outside the scroller: the thread is at its end by then, a notice at the top would go unseen. -->
          <p
            v-if="findMissed"
            data-test="find-missed"
            role="status"
            class="m-0 rounded-md border border-line bg-card px-3 py-1.5 text-center text-xs text-fg-muted"
          >A mensagem buscada não está no trecho carregado da conversa.</p>
          <p v-if="loadError" role="alert" class="m-0 rounded-md border border-diff-del-fg/40 bg-diff-del-bg px-3 py-2 text-sm text-diff-del-fg">{{ loadError }}</p>
          <StalledNotice v-if="listedSession" :session="listedSession" />
          <WorkerApprovals v-if="isCoordinator" :session-id="composerSession" />
          <WorkerDock v-if="isCoordinator" :session-id="composerSession" />
          <!-- A paused bot does not take messages: the field is replaced by the reason, and the draft stays saved for when it returns. -->
          <p
            v-if="chatBot?.paused"
            data-test="composer-paused"
            role="status"
            class="m-0 flex min-h-[49px] items-center gap-2.5 rounded-2xl border border-line bg-card/60 px-3.5 text-sm text-fg-muted"
          >
            <svg width="14" height="14" viewBox="0 0 24 24" class="shrink-0 fill-current" aria-hidden="true"><rect x="6" y="5" width="4.2" height="14" rx="1" /><rect x="13.8" y="5" width="4.2" height="14" rx="1" /></svg>
            {{ PAUSED_COMPOSER }}
          </p>
          <p
            v-else-if="chatClosed"
            data-test="composer-closed"
            role="status"
            class="m-0 flex min-h-[49px] items-center gap-2.5 rounded-2xl border border-line bg-card/60 px-3.5 text-sm text-fg-muted"
          >{{ CLOSED_COMPOSER }}</p>
          <MessageComposer v-else ref="composer" :key="composerSession" :session-id="composerSession" :state="composerState" :blocked-reason="unavailableReason" @sending="ownSendAt = Date.now()">
            <template #top><SubagentStrip :session-id="conv.sessionId" :entries="subagentEntries" @select="goToSubagent" /></template>
            <template #controls><SessionControls :session-id="composerSession" /></template>
          </MessageComposer>
        </div>
      </div>
    </template>
    <div v-else class="flex flex-col items-start gap-3 px-6 py-8">
      <p v-if="loadError" role="alert" class="m-0 rounded-md border border-diff-del-fg/40 bg-diff-del-bg px-3 py-2 text-diff-del-fg">{{ loadError }}</p>
      <div v-if="loadError" class="flex flex-wrap gap-2">
        <button
          type="button"
          data-test="retry-load"
          :aria-disabled="reloading"
          :aria-busy="reloading"
          class="min-h-9 cursor-pointer rounded-md border border-line-strong bg-elevated px-3 text-sm text-fg hover:bg-line-strong focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary aria-disabled:cursor-default aria-disabled:opacity-60 aria-disabled:hover:bg-elevated"
          @click="!reloading && reload()"
        >
          Tentar de novo
        </button>
      </div>
      <p v-else class="text-fg-muted">Carregando…</p>
    </div>
  </div>
</template>
