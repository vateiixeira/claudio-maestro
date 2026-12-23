<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, provide, reactive, ref, shallowRef, watch } from 'vue'
import { SESSION_ID_KEY, useChangesPanelStore } from '../../stores/changesPanel'
import { ApiError, errorMessage, markSessionSeen } from '../../api/http'
import { useEventSocket } from '../../api/socket'
import DayMark from './DayMark.vue'
import MessageComposer from './MessageComposer.vue'
import IconAlert from '../icons/IconAlert.vue'
import IconPendulum from '../icons/IconPendulum.vue'
import PromptCards from './PromptCards.vue'
import TurnEntries from './TurnEntries.vue'
import SubagentStrip from './SubagentStrip.vue'
import StalledNotice from './StalledNotice.vue'
import WorkerApprovals from '../orchestration/WorkerApprovals.vue'
import WorkerDock from '../orchestration/WorkerDock.vue'
import ConversationStart from './ConversationStart.vue'
import TurnScore from './TurnScore.vue'
import WorkingBar from './WorkingBar.vue'
import TurnTasks from './TurnTasks.vue'
import UserMessage from './UserMessage.vue'
import { fill } from '../../bots/texts'
import { CLOSED_COMPOSER, PAUSED_COMPOSER, ROUND_REPORT } from '../../bots/textsChat'
import { chatQuestions } from '../../bots/chatQuestions'
import { useBotItemsStore } from '../../stores/botItems'
import { useBotsStore } from '../../stores/bots'
import { useSessionsStore } from '../../stores/sessions'
import BotChatEmpty from '../bots/BotChatEmpty.vue'
import RoundPrompts from '../bots/RoundPrompts.vue'
import BotFirstScreen from '../bots/BotFirstScreen.vue'
import BotChatQuestion from '../bots/items/BotChatQuestion.vue'
import { useOrchestrationStore } from '../../stores/orchestration'
import { hasMarks, marksFor, placeTimeline } from '../../orchestration/timeline'
import { dispatchTitles, mailTurnLabel } from '../../orchestration/mail'
import { findLastMessage, MESSAGE_FOCUS_KEY } from '../../conversation/find'
import { buildItemTree, deriveSubagents, stripSubagents, SUBAGENT_FOCUS_KEY, waitingText, type SubagentFocus } from '../../conversation/subagents'
import { buildTurns, isOwnMessage, summaryText, turnSummary, type Turn } from '../../conversation/turns'
import { placeDays } from '../../conversation/dayMarks'
import { waitingIdsOf } from '../../conversation/waiting'
import { hasUnrecoveredFailure } from '../../conversation/work'
import { clockTime } from '../../conversation/days'
import { scoreOf, type Score } from '../../conversation/score'
import { pushDraft } from '../../conversation/composerDrafts'
import { agentIdentity } from '../../identity'
import { useSecondClock } from '../../secondClock'
import BotAvatar from '../bots/BotAvatar.vue'
import KindMark from '../ui/KindMark.vue'
import IconChevron from '../icons/IconChevron.vue'
import { liveActivity, liveDetail, showTurnTasks, turnTaskStates } from '../../conversation/liveTurn'
import { COLLAPSE_OPENING_KEY } from '../../conversation/collapseActivity'
import { isNearEnd, turnKeys } from '../../conversation/liveItems'
import SessionControls from '../session/SessionControls.vue'
import { useConversationStore } from '../../stores/conversation'
import { useProjectsStore } from '../../stores/projects'
import { formatRunningTime } from '../../format'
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
// What the turn did, in numbers, beside the name of who did it.
function turnStats(turn: Turn): string {
  const summary = turnSummary(turn, tree.value.childrenOf)
  return summary.actions ? summaryText(summary) : ''
}
// The score of the turns that are over is worked out once: a conversation of a thousand steps rebuilds its turns at every
// word that arrives, and only the last one changes.
const scoreCache = new Map<string, { sign: string; score: Score | null }>()
watch(() => props.id, () => scoreCache.clear())
const turnKey = (turn: Turn) => turn.user?.id ?? 'before-first-message'
function finishedScore(turn: Turn, endedAt: number | null): Score | null {
  const steps = turn.entries.reduce((sum, entry) => sum + (entry.kind === 'group' ? entry.items.length : 1), 0)
  const sign = `${steps}:${endedAt}:${waitingIds.value.size}`
  const cached = scoreCache.get(turnKey(turn))
  if (cached?.sign === sign) return cached.score
  const score = scoreOf(turn, { sessionActive: false, waiting: waitingIds.value, endedAt })
  scoreCache.set(turnKey(turn), { sign, score })
  return score
}
/** The entry of the answer: the last text of the turn. What comes before it is how the agent got there. */
function answerIndex(turn: Turn): number {
  for (let i = turn.entries.length - 1; i >= 0; i--) {
    const entry = turn.entries[i]!
    if (entry.kind === 'item' && entry.item.type === 'text' && entry.item.text.trim()) return i
  }
  return -1
}
// Turns the person opened again after they folded (a turn folds when it is no longer the last).
const unfolded = reactive(new Set<string>())
// Turns whose whole score (a line per kind of work) the person opened; closed, one thin line at the top of the answer stands for it.
const scoreOpen = reactive(new Set<string>())
const toggleIn = (set: Set<string>, key: string) => { if (!set.delete(key)) set.add(key) }
// Turns that stopped being the last while the person read further up: folding one would pull the text from under their eyes,
// so it stays as it was until a turn arrives with the person at the end.
const heldOpen = reactive(new Set<string>())
watch(() => props.id, () => { unfolded.clear(); scoreOpen.clear(); heldOpen.clear() })
// The lines the orchestration left in the conversation of a coordinator (a worker started, a request answered); only it
// has them. The dock of the conversation keeps the store reading.
const orchestration = useOrchestrationStore()
const isCoordinator = computed(() => listedSession.value?.orchestration_role === 'coordinator')
const timeline = computed(() => (isCoordinator.value ? orchestration.docks[props.id]?.timeline ?? [] : []))
const turns = computed(() => {
  const list = buildTurns(rows.value)
  const marks = placeTimeline(list, timeline.value)
  // Every conversation says which day each stretch is from: a chat of a bot goes on for weeks, and the others are resumed days later.
  const days = placeDays(list)
  const taskStates = turnTaskStates(list)
  // A pending decision or a connecting session is still inside the turn.
  const running = sessionActive.value || conv.value?.state === 'connecting'
  // Messages on the queue come after the turn that runs: they are not the turn the agent is on.
  let current = list.length - 1
  while (current > 0 && list[current]!.user?.pending) current--
  return list.map((turn, index) => {
    const queued = index > current
    const last = index === current
    const done = !last || !running
    // Over for the main turn, but not for the background work it started.
    const waiting = done && last && backgroundRunning.value.length > 0
    const stats = turnStats(turn)
    // Duration and cost belong to the last turn only: the result is the session's last one.
    const summary = done && !waiting && last && resultParts.value.length ? resultParts.value.join(', ') : ''
    const tasks = taskStates[index]!
    const result = conv.value?.lastResult
    const endedAt = done && last && result?.duration_ms != null && turn.user?.at != null ? turn.user.at + result.duration_ms / 1000 : null
    const score = done ? finishedScore(turn, endedAt) : null
    const answer = answerIndex(turn)
    const past = done && !last && !heldOpen.has(turnKey(turn))
    const answerItem = answer >= 0 ? turn.entries[answer]! : null
    const seconds = score ? score.end - score.start : 0
    const first = turn.entries[0]
    const at = first ? (first.kind === 'group' ? first.items[0]?.at : first.item.at) : null
    const failed = done && !waiting && last && (resultFailed.value || conv.value?.state === 'error')
    const replied = turn.entries.some((entry) => entry.kind === 'group' || entry.item.type !== 'notice')
    // Two messages of the person in a row are one group: nothing between them, not even an end.
    const before = list[index - 1]
    const nothingIn = (i: number) => !list[i]!.entries.length && !hasMarks(marksFor(marks, i)) && !showTurnTasks(taskStates[i]!, true)
    const silent = nothingIn(index)
    return {
      queued, replied, startedAt: at != null ? clockTime(at) : '',
      ended: done && !queued && (!silent || waiting || failed || !!summary),
      joined: !!before && isOwnMessage(turn.user) && isOwnMessage(before.user) && nothingIn(index - 1) && days[index]!.before === null,
      key: turnKey(turn), score, past, foldable: past && answer > 0, answer,
      answerText: done && answerItem?.kind === 'item' && answerItem.item.type === 'text' ? answerItem.item.text : '',
      took: seconds >= 1 ? formatRunningTime(seconds) : '', endedAt: score?.end ?? null,
      turn, done, last, waiting, summary, stats, failed,
      tasks: tasks.tasks, showTasks: showTurnTasks(tasks, done), marks: marksFor(marks, index),
      days: days[index]!,
    }
  })
})
/** The turn the agent is on, or the last one it was: messages on the queue come after it. */
const currentWork = computed(() => turns.value.filter((t) => !t.queued).at(-1))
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
// The id of the Home Chat of the bot of this chat: what the bots store read, else what the session says of itself.
const homeId = computed(() => {
  const ofSession = listedSession.value?.bot
  if (!ofSession || !chatBot.value) return null
  return botsStore.byId(ofSession.id)?.chat_session_id ?? (ofSession.home ? composerSession.value : null)
})
// The Home Chat is where what the rounds of the bot wait on shows too: their own requests and those of the workers they started.
const homeBotId = computed(() => (homeId.value === composerSession.value ? listedSession.value?.bot?.id ?? null : null))
// The workers' requests come with the dock of the conversation, which `WorkerDock` only reads for a coordinator.
watch(
  () => (homeBotId.value && !isCoordinator.value ? composerSession.value : null),
  (sessionId, _, onCleanup) => { if (sessionId) onCleanup(orchestration.watch(sessionId)) },
  { immediate: true },
)
const roundRequests = ref(0)
watch(homeBotId, (id) => { if (!id) roundRequests.value = 0 })
// What the bot asks the person on the items of this chat (Needs you), shown after the conversation like the requests of the Claude.
const botItems = useBotItemsStore()
const itemQuestions = computed(() => {
  const ofSession = listedSession.value?.bot
  if (!ofSession || !chatBot.value) return []
  return chatQuestions(botItems.needsYouAll, { botId: ofSession.id, sessionId: composerSession.value, homeId: homeId.value })
})
// The socket keeps the list fresh, but nobody reads it when the app opens straight on a chat.
watch(() => (chatBot.value ? listedSession.value?.bot?.id : undefined), (botId) => { if (botId) void botItems.reloadNeedsYou() }, { immediate: true })
/** The requests on screen that wait for the person, of any kind. */
const requestCount = computed(() => (conv.value ? conv.value.prompts.length + itemQuestions.value.length + roundRequests.value : undefined))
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
  const last = currentWork.value
  if (!last || last.done) return ''
  return liveActivity(last.turn, sessionActive.value, waitingIds.value, (conv.value?.prompts.length ?? 0) > 0)
})
// The score of the turn that runs: it grows with the clock.
const second = useSecondClock(computed(() => currentWork.value?.done === false))
const liveScore = computed(() => {
  const last = currentWork.value
  if (!last || last.done) return null
  return scoreOf(last.turn, { sessionActive: sessionActive.value, waiting: waitingIds.value, now: Math.floor(second.value / 1000) })
})
/** Who answers here: the bot of the chat, or the agent of the conversation. */
const agent = computed(() => {
  const identity = agentIdentity(listedSession.value?.provider)
  return chatBot.value ? { ...identity, name: chatBot.value.name } : identity
})
const asking = computed(() => conv.value?.state === 'awaiting_decision' || (conv.value?.prompts.length ?? 0) > 0)
function goToRequest() {
  const card = requestCard()
  if (!card) return jumpToEnd()
  const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  card.scrollIntoView?.({ behavior: reduce ? 'auto' : 'smooth', block: 'center' })
  card.focus({ preventScroll: true })
}
/** A sent text goes back to the field, to be sent again or changed. */
const reuse = (text: string) => pushDraft(composerSession.value, text)
/** The words of the message the session failed on, when the person wrote them: never what an automation sent. */
const failedText = computed(() => {
  const user = conv.value?.state === 'error' ? currentWork.value?.turn.user ?? null : null
  return user && isOwnMessage(user) ? user.text : ''
})
const copied = ref<string | null>(null)
let copiedTimer: ReturnType<typeof setTimeout> | undefined
onBeforeUnmount(() => clearTimeout(copiedTimer))
async function copyText(key: string, text: string) {
  try {
    await navigator.clipboard.writeText(text)
    copied.value = key
  } catch {
    copied.value = `failed:${key}`
  }
  clearTimeout(copiedTimer)
  copiedTimer = setTimeout(() => { copied.value = null }, 1800)
}
const copyLabel = (key: string, idle: string) => (copied.value === key ? 'Copiado' : copied.value === `failed:${key}` ? 'Não foi possível copiar' : idle)
// The command under the live line, when the action that runs has a description.
const liveCommand = computed(() => {
  const last = currentWork.value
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
// A step is live when it is not in what the conversation had when it opened.
const historyItems = shallowRef<ReadonlySet<string> | null>(null)
watch(() => (conv.value ? props.id : null), (id) => { historyItems.value = id ? new Set(conv.value!.items.map((i) => i.id)) : null }, { immediate: true, flush: 'pre' })
/** The score of a turn, over or running, when it has more than one step to compare. */
function wholeScore(done: boolean, score: Score | null): Score | null {
  const it = done ? score : liveScore.value
  return it && it.notes.length > 1 ? it : null
}
const isLiveStep = (id: string) => historyItems.value !== null && !historyItems.value.has(id)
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
/** Opens the folded part of the turn that holds an item, so what is asked for can be seen. */
function unfoldFor(ids: string[]) {
  for (const { key, foldable, turn } of turns.value) {
    if (foldable && turn.entries.some((e) => (e.kind === 'group' ? e.items.some((i) => ids.includes(i.id)) : ids.includes(e.item.id)))) unfolded.add(key)
  }
}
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
  unfoldFor(path)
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
  // A subagent has a card; any other step is a row of its work block, or an entry of the turn (a thought).
  const card = Array.from(scroller.value?.querySelectorAll<HTMLElement>('[data-subagent-id], [data-row-id], [data-entry-id]') ?? [])
    .filter((el) => [el.dataset.subagentId, el.dataset.rowId, el.dataset.entryId].includes(id))
    .sort((a, b) => Number(!!b.dataset.subagentId) - Number(!!a.dataset.subagentId) || Number(!!b.dataset.rowId) - Number(!!a.dataset.rowId))[0]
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
  unfoldFor([id])
  await nextTick()
  if (unmounted) return
  const target = Array.from(scroller.value?.querySelectorAll<HTMLElement>('[data-item-id]') ?? []).find((el) => el.dataset.itemId === id)
  if (!target) { findMissed.value = true; return }
  // The thread stays where the message is: the follow-the-end rules must not pull it back.
  atBottom.value = false
  releasePickedTurn()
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
// The card a jump takes the person to: one of this conversation before those the rounds brought, which are not its own.
function requestCard(): HTMLElement | undefined {
  const cards = Array.from(scroller.value?.querySelectorAll<HTMLElement>(PROMPT_CARD) ?? [])
  return cards.find((el) => !el.closest('[data-test="round-prompts"]')) ?? cards[0]
}
// Always on the way back: what is new says so, and without news the button only leads to the end.
const jumpLabel = computed(() => (unseen.value === 'prompt' && (requestCount.value ?? 0) > 0 ? 'Pedido abaixo' : unseen.value ? 'Novidades abaixo' : 'Voltar ao fim'))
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
  atBottom.value = true
  releasePickedTurn()
  scrollToEnd(el, true)
  // Whoever jumped for a request is sent to it: keyboard and screen reader users land on the card.
  if (toPrompt) requestCard()?.focus({ preventScroll: true })
}
// The browser tells of a scroll only in the next frame: what arrives in between must not pull back
// whoever has just moved up.
function noticeMoveUp() {
  const el = scroller.value
  if (el && atBottom.value && el.scrollTop < lastTop && !isNearEnd(el)) atBottom.value = false
}
// A reply being written (or catching up) grows the page without any event from the store: while the
// user is pinned to the end, the end follows it. Opening a row of work says nothing here, so it never pulls.
function onReveal() {
  noticeMoveUp()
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
// The turn chosen in the bar stays the current one until the user scrolls: in a short conversation the
// scroll cannot reach its start, and between two quick clicks it has not got there yet.
let pickedTurn: number | null = null
const SCROLL_KEYS = new Set(['ArrowUp', 'ArrowDown', 'PageUp', 'PageDown', 'Home', 'End', ' '])
function releasePickedTurn(event?: Event) {
  if (event instanceof KeyboardEvent && !SCROLL_KEYS.has(event.key)) return
  // A press on the scroller itself is its scrollbar; on anything inside, it is a click.
  if (event?.type === 'pointerdown' && event.target !== scroller.value) return
  pickedTurn = null
}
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
  if (pickedTurn !== null && pickedTurn < turns.value.length) {
    currentTurn.value = pickedTurn
    return
  }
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
  releasePickedTurn()
  await nextTick()
  updateCurrentTurn()
})
const dispatchTitleMap = computed(() => dispatchTitles(orchestration.docks[props.id]))
// A turn that starts with the mail of agents is not the card's raw text ("De: DISPATCH:CTX_..."): it is named as its compact row.
const currentTurnText = computed(() => {
  const user = turns.value[currentTurn.value]?.turn.user
  const mail = user?.origin?.kind === 'orchestration' ? mailTurnLabel(user.origin.messages, (id) => dispatchTitleMap.value.get(id)) : null
  if (user?.origin?.kind === 'automation_result') return fill(ROUND_REPORT, { name: user.origin.name })
  if (mail || user?.text) return mail || user!.text
  if (user?.terminal_run) return user.terminal_run.command
  return user && isOwnMessage(user) ? (user.images?.length ? 'Pedido com anexo' : 'Trecho do terminal') : 'Início da conversa'
})
/** Only what the person asked counts: what came before the first message is not a request. */
const currentTurnPlace = computed(() => {
  const asked = turns.value.filter(({ turn }) => turn.user).length
  const turn = turns.value[currentTurn.value]?.turn
  return turn?.user ? `Pedido ${turn.number} de ${asked}` : `${asked} ${asked === 1 ? 'pedido' : 'pedidos'}`
})
function goToTurn(index: number) {
  const anchor = turnAnchors()[index]
  if (!anchor) return
  const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  anchor.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'start' })
  anchor.focus({ preventScroll: true })
  pickedTurn = index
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
const sendingOwn = () => Date.now() - ownSendAt < OWN_SEND_WINDOW_MS
watch(() => currentWork.value?.key, (_, before) => {
  noticeMoveUp()
  if (atBottom.value || sendingOwn()) heldOpen.clear()
  else if (before !== undefined) heldOpen.add(before)
})
watch(
  () => [conv.value?.seq, conv.value?.items.length, requestCount.value],
  async ([, items, prompts], [, itemsBefore, promptsBefore]) => {
    noticeMoveUp()
    const own = (items ?? 0) > (itemsBefore ?? 0)
      && sendingOwn()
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
      <div ref="scroller" data-test="conversation-scroller" class="relative min-h-0 grow overflow-y-auto" @scroll="onScroll" @wheel.passive="releasePickedTurn" @touchmove.passive="releasePickedTurn" @pointerdown="releasePickedTurn" @keydown="releasePickedTurn">
        <div
          v-if="turns.length >= 2"
          data-test="turn-bar"
          class="sticky top-0 z-10 border-b border-line bg-surface"
        >
          <div data-test="chat-bar-column" class="mx-auto flex min-h-9 w-full max-w-(--chat-width) items-center gap-2.5 px-4 sm:px-6">
            <span class="shrink-0 text-[0.8125rem] text-fg-subtle tabular-nums">{{ currentTurnPlace }}</span>
            <span class="min-w-0 grow truncate text-[0.8125rem] text-fg">{{ currentTurnText }}</span>
            <button
              type="button"
              aria-label="Pedido anterior"
              title="Pedido anterior ([)"
              aria-keyshortcuts="["
              class="flex size-[30px] shrink-0 cursor-pointer items-center justify-center rounded-[7px] pointer-coarse:size-11 bg-transparent text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-40 disabled:hover:bg-transparent disabled:hover:text-fg-muted"
              :disabled="currentTurn === 0"
              @click="goToTurn(currentTurn - 1)"
            >
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m18 15-6-6-6 6" /></svg>
            </button>
            <button
              type="button"
              aria-label="Próximo pedido"
              title="Próximo pedido (])"
              aria-keyshortcuts="]"
              class="flex size-[30px] shrink-0 cursor-pointer items-center justify-center rounded-[7px] pointer-coarse:size-11 bg-transparent text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-40 disabled:hover:bg-transparent disabled:hover:text-fg-muted"
              :disabled="currentTurn >= turns.length - 1"
              @click="goToTurn(currentTurn + 1)"
            >
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6" /></svg>
            </button>
          </div>
        </div>
        <div data-test="chat-body-column" class="mx-auto flex w-full max-w-(--chat-width) flex-col gap-8 px-4 pt-5 pb-8 sm:px-6">
          <p
            v-if="conv.historyTruncated"
            data-test="history-truncated"
            class="m-0 text-center text-[0.8125rem] text-fg-subtle"
          >Mostrando só as mensagens mais recentes.</p>
          <BotFirstScreen v-if="chatBot && showFirstScreen" :bot="chatBot" :started="kickoffSent" :failed="conv.state === 'error'" />
          <BotChatEmpty v-else-if="chatBot && rows.length === 0" :bot="chatBot" :description="chatBot.description" />
          <ConversationStart v-else-if="rows.length === 0" :project-id="conv.projectId ?? null" :agent="agent" @use="reuse" />
          <template v-for="({ key, turn, done, last, waiting, summary, stats, failed, tasks, showTasks, marks, score, past, foldable, answer, answerText, took, endedAt, days, replied, startedAt, ended, joined }) in turns" :key="key">
            <DayMark v-if="days.before !== null" :at="days.before" />
            <section :aria-label="turn.user ? `Pedido ${turn.number}` : 'Início da conversa'" class="flex min-w-0 flex-col gap-5" :class="{ '-mt-7': joined }">
              <div v-if="turn.user" data-test="turn-separator" data-turn-anchor tabindex="-1" class="flex min-w-0 scroll-mt-12 flex-col gap-1.5 rounded-sm focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-primary">
                <span data-test="turn-number" class="sr-only">Pedido {{ turn.number }}</span>
                <UserMessage
                  :item="turn.user"
                  :kickoff-again="kickoffAgain.has(turn.user.id)"
                  :bot-name="chatBot?.name"
                  :joined="joined"
                  :class="{ 'animate-sent': isLive(turn.user.id) }"
                  @reuse="reuse"
                />
              </div>
              <div
                data-test="turn"
                :data-turn-anchor="turn.user ? undefined : ''"
                :tabindex="turn.user ? undefined : -1"
                class="flex min-w-0 scroll-mt-12 flex-col gap-3 empty:hidden focus-visible:outline-2 focus-visible:outline-primary"
              >
                <!-- Who answers and when, over the thread of what was done. One thin line of the score stands for the steps until it is opened. -->
                <div v-if="replied || showTasks || !done" data-test="turn-head" class="flex min-w-0 items-center gap-3 text-[0.8125rem] text-fg-muted">
                  <span class="flex w-7 shrink-0 justify-center"><BotAvatar v-if="chatBot" :bot="chatBot" :size="28" decorative /><KindMark v-else :identity="agent" :size="28" /></span>
                  <span class="flex min-w-0 grow flex-wrap items-baseline gap-x-2.5">
                    <span class="text-sm font-semibold text-fg">{{ agent.name }}</span>
                    <time v-if="startedAt" data-test="turn-start" class="text-xs text-fg-subtle tabular-nums">{{ startedAt }}</time>
                    <span v-if="stats" data-test="turn-stats" class="text-xs text-fg-subtle tabular-nums">{{ stats }}</span>
                    <span v-if="took && !last" data-test="turn-took" class="text-xs text-fg-subtle tabular-nums">{{ took }}</span>
                  </span>
                  <button v-if="foldable" type="button" data-test="turn-fold" :aria-expanded="unfolded.has(key)" class="inline-flex h-8 shrink-0 cursor-pointer items-center gap-2 rounded-md border-0 bg-transparent px-2 text-[0.8125rem] font-medium text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary pointer-coarse:h-11" @click="toggleIn(unfolded, key)">
                    <TurnScore v-if="score && !unfolded.has(key)" compact :score="score" class="w-24 max-sm:hidden" />
                    <span v-if="unfolded.has(key)">Esconder<span class="max-sm:sr-only"> os passos</span></span><span v-else>Ver os passos</span><IconChevron :open="unfolded.has(key)" :size="13" />
                  </button>
                  <button v-else-if="wholeScore(done, score)" type="button" data-test="score-toggle" :aria-expanded="scoreOpen.has(key)" :aria-label="scoreOpen.has(key) ? 'Esconder a linha do tempo' : 'Ver a linha do tempo'" :title="scoreOpen.has(key) ? 'Esconder a linha do tempo' : 'Ver a linha do tempo'" class="inline-flex h-8 shrink-0 cursor-pointer items-center gap-2 rounded-md border-0 bg-transparent px-2 text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary pointer-coarse:h-11" @click="toggleIn(scoreOpen, key)">
                    <TurnScore compact :score="wholeScore(done, score)!" class="w-24 max-sm:w-14" /><IconChevron :open="scoreOpen.has(key)" :size="13" />
                  </button>
                </div>
                <TurnScore v-if="wholeScore(done, score) && (foldable ? unfolded : scoreOpen).has(key)" :score="wholeScore(done, score)!" :is-live="done ? undefined : isLiveStep" class="pl-10 max-sm:pl-0" @open="goToSubagent" />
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
                  :started-at="replied ? startedAt : ''"
                  :copied-below="ended && !waiting && answerText ? answer : undefined"
                  :fold-until="foldable && !unfolded.has(key) ? answer : 0"
                  :fold-text="past"
                  @toggle="toggleBlock"
                  @reveal="onReveal"
                  @unfold="unfolded.add(key)"
                />
                <div v-if="!done && showTasks" data-test="turn-progress" class="pl-10"><TurnTasks :tasks="tasks" /></div>
                <TurnTasks v-else-if="showTasks" :tasks="tasks" muted class="pl-10" />
                <div v-if="ended" data-test="turn-end" class="flex pl-10 flex-wrap items-center gap-x-1 gap-y-1 text-[0.8125rem] text-fg-subtle">
                  <button
                    v-if="waiting"
                    type="button"
                    data-test="turn-waiting"
                    class="flex min-h-8 pointer-coarse:min-h-11 cursor-pointer items-center gap-2 rounded border-none bg-transparent p-0 text-left text-[0.8125rem] text-fg-muted hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
                    title="Ir ao cartão"
                    @click="goToSubagent(backgroundRunning[0]!.id)"
                  >
                    <IconPendulum data-test="turn-waiting-dot" :size="14" class="text-ok" />
                    {{ waitingLabel }}
                  </button>
                  <template v-else>
                    <IconAlert v-if="failed" :size="14" class="mr-1 shrink-0 text-diff-del-fg" />
                    <svg v-else width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" class="mr-1 shrink-0" :class="last ? 'text-ok' : 'text-fg-subtle'" aria-hidden="true"><path d="M20 6 9 17l-5-5" /></svg>
                    <span><span data-test="turn-end-label" class="font-medium" :class="failed ? 'text-diff-del-fg' : last ? 'text-ok-soft' : 'text-fg-subtle'">{{ failed ? 'Parou com erro' : 'Concluído' }}</span><span v-if="endedAt" data-test="turn-end-time" class="tabular-nums">{{ ` às ${clockTime(endedAt)}` }}</span><span v-if="summary" data-test="turn-end-summary" class="tabular-nums">{{ `, ${summary}` }}</span></span>
                    <button v-if="answerText" type="button" data-test="copy-answer" class="ml-2 h-8 cursor-pointer rounded-md border-0 bg-transparent px-2 text-[0.8125rem] font-medium text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary pointer-coarse:h-11" @click="copyText(key, answerText)">{{ copyLabel(key, 'Copiar resposta') }}</button>
                  </template>
                </div>
              </div>
            </section>
          </template>
          <BotChatQuestion v-for="item in itemQuestions" class="sm:ml-10" :key="item.uid" :item="item" :bot-name="chatBot?.name ?? ''" :paused="chatBot?.paused ?? false" />
          <RoundPrompts v-if="homeBotId" :key="composerSession" :bot-id="homeBotId" @count="roundRequests = $event" />
          <PromptCards :session-id="conv.sessionId" :prompts="conv.prompts" :is-live="isLive" @resolved="resolvePrompt" />
        </div>
      </div>
      <Transition enter-active-class="transition-opacity duration-150" enter-from-class="opacity-0" leave-active-class="transition-opacity duration-150" leave-to-class="opacity-0">
        <button
          v-if="unseen || !atBottom"
          type="button"
          data-test="jump-to-end"
          class="absolute bottom-3 left-1/2 z-20 flex min-h-9 pointer-coarse:min-h-11 -translate-x-1/2 cursor-pointer items-center gap-1.5 rounded-full border px-3.5 text-[0.8125rem] font-medium shadow-lg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
          :class="jumpLabel === 'Pedido abaixo' ? 'border-secondary bg-secondary text-secondary-fg hover:bg-secondary-soft' : 'border-line-strong bg-card text-fg hover:bg-elevated'"
          @click="jumpToEnd"
        >
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 5v14" /><path d="m19 12-7 7-7-7" /></svg>
          {{ jumpLabel }}
        </button>
      </Transition>
      </div>

      <div class="shrink-0">
        <div data-test="chat-composer-column" class="mx-auto flex w-full max-w-(--chat-width) flex-col gap-2.5 px-3 pt-2.5 pb-[max(0.75rem,env(safe-area-inset-bottom))] sm:px-6 sm:pt-3">
          <p
            v-if="conv.state === 'error'"
            data-test="session-error"
            role="alert"
            class="m-0 rounded-md border border-diff-del-fg/40 bg-diff-del-bg px-3 py-2 text-sm text-diff-del-fg"
          >
            {{ conv.error || 'A conversa parou com erro.' }} Você pode enviar de novo.
            <button v-if="failedText" type="button" data-test="reuse-failed" class="ml-1 min-h-8 pointer-coarse:min-h-11 cursor-pointer border-0 bg-transparent p-0 font-semibold text-fg underline decoration-line-strong underline-offset-4 hover:decoration-fg focus-visible:outline-2 focus-visible:outline-primary" @click="reuse(failedText)">Usar o texto de novo</button>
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
          <WorkerApprovals v-if="isCoordinator || homeBotId" :session-id="composerSession" />
          <WorkerDock v-if="isCoordinator" :session-id="composerSession" />
          <!-- A paused bot does not take messages: the field is replaced by the reason, and the draft stays saved for when it returns. -->
          <p
            v-if="chatBot?.paused"
            data-test="composer-paused"
            role="status"
            class="m-0 flex min-h-[49px] items-center gap-2.5 rounded-2xl border border-line bg-panel px-3.5 text-sm text-fg-muted"
          >
            <svg width="14" height="14" viewBox="0 0 24 24" class="shrink-0 fill-current" aria-hidden="true"><rect x="6" y="5" width="4.2" height="14" rx="1" /><rect x="13.8" y="5" width="4.2" height="14" rx="1" /></svg>
            {{ PAUSED_COMPOSER }}
          </p>
          <p
            v-else-if="chatClosed"
            data-test="composer-closed"
            role="status"
            class="m-0 flex min-h-[49px] items-center gap-2.5 rounded-2xl border border-line bg-panel px-3.5 text-sm text-fg-muted"
          >{{ CLOSED_COMPOSER }}</p>
          <MessageComposer v-else ref="composer" :key="composerSession" :session-id="composerSession" :state="composerState" :blocked-reason="unavailableReason" @sending="ownSendAt = Date.now()">
            <template #working><WorkingBar :agent="agent" :bot="chatBot" :activity="liveText || (asking ? 'esperando você' : 'Começando')" :started-at="conv.runningSince" :tokens="conv.turnTokens" :detail="liveCommand" :waiting="asking" @request="goToRequest" /></template>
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
