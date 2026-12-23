import { ref, watch } from 'vue'
import { hasRequest, isDiscarded } from './conversation/marks'
import { needsYou } from './conversation/needsYou'
import { fill } from './bots/texts'
import { NOTICE_ASKED_YOU } from './bots/textsItems'
import { notificationPrefs, type NotificationPrefs } from './notificationPrefs'
import { useBotsStore } from './stores/bots'
import type { Session } from './types/api'

/** Why the user is told: a request from Claude (permission, question, plan), the end of a turn, or a failed subagent. */
export type NotifyKind = 'permission' | 'question' | 'plan' | 'finished' | 'subagent'

/** The kinds that also play the beep: the ones that wait for an answer. */
const SOUND_KINDS: readonly NotifyKind[] = ['permission', 'question', 'plan']

const PREF_OF_KIND: Record<NotifyKind, keyof NotificationPrefs> = {
  permission: 'permission',
  question: 'question',
  plan: 'plan',
  finished: 'finished',
  subagent: 'subagentFailed',
}

const KIND_OF_PENDING: Record<string, NotifyKind> = { tool: 'permission', question: 'question', plan: 'plan' }

export type PermissionState = NotificationPermission | 'unsupported'

function readPermission(): PermissionState {
  return typeof Notification === 'undefined' ? 'unsupported' : Notification.permission
}

/** Browser permission, shared with the Preferences screen. */
export const notificationPermission = ref<PermissionState>(readPermission())

export function refreshNotificationPermission(): void {
  notificationPermission.value = readPermission()
}

/** Asks the browser for permission. Only call it from a click: the app never asks by itself. */
export async function requestNotificationPermission(): Promise<PermissionState> {
  if (typeof Notification === 'undefined') return 'unsupported'
  try {
    await Notification.requestPermission()
  } catch {
    // The permission stays as it was.
  }
  refreshNotificationPermission()
  return notificationPermission.value
}

/** What the notifier remembers of a session to tell what changed. */
export interface Snapshot {
  state: Session['state']
  /** Kind and prompt of the oldest pending decision; null until the backend says which it is. */
  pending: string | null
  hasRequest: boolean
  needsYou: boolean
  discarded: boolean
  /** The conversation is a worker of the orchestration: only a tool permission notifies. */
  worker: boolean
}

export function snapshotOf(session: Session): Snapshot {
  return {
    state: session.state,
    pending: session.pending_kind ? `${session.pending_kind}:${session.pending_permission?.prompt_id ?? ''}` : null,
    hasRequest: hasRequest(session),
    needsYou: needsYou(session),
    discarded: isDiscarded(session),
    worker: session.orchestration_role === 'worker',
  }
}

/** The notification a session change deserves, or null. Without a previous snapshot nothing is known to have changed. */
export function transitionKind(prev: Snapshot | undefined, next: Snapshot): NotifyKind | null {
  // A discarded session is hidden, so it does not notify (restoring it notifies nothing old).
  if (!prev || next.discarded) return null
  // A worker reports to its coordinator: only what just the person can answer (a tool permission) is worth a notice.
  if (next.worker) return next.pending && next.pending !== prev.pending && next.pending.startsWith('tool:') ? 'permission' : null
  if (next.pending && next.pending !== prev.pending) return KIND_OF_PENDING[next.pending.split(':', 1)[0]!] ?? null
  // An error calls the person, except that of a round of an automation (`needsYou`). `session.state` brings the error first:
  // that the person waits on the round may only come with the next summary.
  if (next.state === 'error' && next.needsYou && (prev.state !== 'error' || !prev.needsYou)) return 'finished'
  if (next.needsYou && !prev.needsYou && !next.hasRequest) return 'finished'
  return null
}

const MAX_TARGET = 100

function clip(text: string): string {
  return text.length > MAX_TARGET ? `${text.slice(0, MAX_TARGET - 1)}…` : text
}

/**
 * The reason in one sentence. For a tool, the backend's `pending_permission.summary` is the command, file, path or
 * URL the tool works on (whitespace collapsed, at most 200 characters) or, when the input has none of these, the
 * input as JSON. The JSON is not worth showing in a notification, so only the tool name is kept then.
 */
export function reasonOf(kind: NotifyKind, session: Session): string {
  if (kind === 'permission') {
    const perm = session.pending_permission
    if (!perm) return 'Pede permissão'
    const target = perm.summary.trim()
    if (perm.tool_name === 'Bash' && target) return `Pede permissão para rodar \`${clip(target)}\``
    if (!target || target.startsWith('{') || target.startsWith('[')) return `Pede permissão: ${perm.tool_name}`
    return `Pede permissão: ${perm.tool_name} ${clip(target)}`
  }
  if (kind === 'question') return 'Fez uma pergunta'
  if (kind === 'plan') return 'Plano para aprovar'
  if (kind === 'subagent') return 'Um subagente falhou'
  return session.state === 'error' ? 'Parou com erro' : 'Concluiu o turno'
}

/** A short, low beep made with WebAudio (no audio file). Does nothing where WebAudio is missing or refuses. */
export function playAlertSound(): void {
  try {
    const Ctx = typeof AudioContext === 'undefined'
      ? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext
      : AudioContext
    if (!Ctx) return
    const ctx = new Ctx()
    void ctx.resume?.()?.catch?.(() => {})
    const osc = ctx.createOscillator()
    const gain = ctx.createGain()
    const t = ctx.currentTime
    osc.type = 'sine'
    osc.frequency.value = 523
    gain.gain.setValueAtTime(0.0001, t)
    gain.gain.exponentialRampToValueAtTime(0.08, t + 0.02)
    gain.gain.exponentialRampToValueAtTime(0.0001, t + 0.22)
    osc.connect(gain)
    gain.connect(ctx.destination)
    osc.onended = () => { void ctx.close?.()?.catch?.(() => {}) }
    osc.start(t)
    osc.stop(t + 0.24)
  } catch {
    // No sound is not worth failing for.
  }
}

function show(title: string, body: string, tag: string): Notification | null {
  if (readPermission() !== 'granted') return null
  try {
    // `silent`: the beep is ours and follows the "Tocar som" option.
    return new Notification(title, { body, tag, silent: true })
  } catch {
    return null
  }
}

/**
 * Whether a bot's own switches let the notice of a kind through (RB D.6, SPEC 4.11): a paused or muted bot says nothing; a
 * permission, a question or a plan to approve needs `needsPermission`; a failed turn (or worker) `couldNotFinish`; any other
 * end of a turn `taskComplete`. The switches the bots store read last win over the ones the session carried, because
 * `bots.changed` does not reissue the sessions. A conversation that is no bot's is not filtered.
 */
export function botAllows(kind: NotifyKind, session: Session): boolean {
  // A worker that acts for a bot answers to the bot's switches too (`acting_for_bot`); it never comes together with `bot`.
  const ofSession = session.bot ?? session.acting_for_bot
  if (!ofSession) return true
  const read = useBotsStore().byId(ofSession.id)
  if (read?.paused ?? ('paused' in ofSession ? ofSession.paused : false)) return false
  const switches = read?.notifications ?? ofSession.notifications
  if (!switches) return true
  if (switches.muted) return false
  if (kind === 'permission' || kind === 'question' || kind === 'plan') return switches.needsPermission !== false
  if (kind === 'subagent') return switches.couldNotFinish !== false
  return (session.state === 'error' ? switches.couldNotFinish : switches.taskComplete) !== false
}

/**
 * Shows the notification of a kind when the options and the browser allow it: permission granted, the kind
 * switched on and, with "só fora de foco", the app out of sight. Clicking it focuses the window and calls `open`.
 */
export function notifySession(kind: NotifyKind, session: Session, open: (sessionId: string) => void): boolean {
  const prefs = notificationPrefs.value
  if (!prefs[PREF_OF_KIND[kind]]) return false
  if (!botAllows(kind, session)) return false
  if (prefs.onlyWhenHidden && !document.hidden) return false
  const shown = show(session.title, reasonOf(kind, session), session.session_id)
  if (!shown) return false
  shown.onclick = () => {
    window.focus()
    shown.close()
    open(session.session_id)
  }
  if (prefs.sound && SOUND_KINDS.includes(kind)) playAlertSound()
  return true
}

/** What `bots.item_asked` carries: a bot moved its item to Needs you and asked something. */
interface ItemAsked {
  botId: string
  uid: string
  number: number
  title: string
  question: string
}

function asItemAsked(data: unknown): ItemAsked | null {
  if (!data || typeof data !== 'object') return null
  const { botId, uid, number, title, question } = data as Record<string, unknown>
  if (typeof botId !== 'string' || typeof uid !== 'string' || typeof number !== 'number' || typeof title !== 'string') return null
  return { botId, uid, number, title, question: typeof question === 'string' ? question : '' }
}

/**
 * The notice of a bot that asked the person something on an item (SPEC 4.11): "{bot} perguntou a você", with `#N title · question`.
 * It follows the category and the preference of the permission notices (and its beep). The backend already left out the paused
 * and muted bots, so no switch of the bot is read here; with the bots off nothing is shown. Clicking it focuses the window and
 * calls `open` with the bot and the item. A bot that is not in the list yet (it was just made, and the list is still on its way)
 * is looked up once more: the bots are read again and the notice comes right after, with its name. A bot that is still missing
 * then is gone, and says nothing.
 */
export function notifyItemAsked(data: unknown, open: (botId: string, uid: string) => void, reread = false): boolean {
  const asked = asItemAsked(data)
  if (!asked) return false
  const bots = useBotsStore()
  if (!bots.settings.enabled) return false
  const bot = bots.byId(asked.botId)
  if (!bot) {
    if (!reread) void bots.reload().then(() => notifyItemAsked(data, open, true)).catch(() => {})
    return false
  }
  const prefs = notificationPrefs.value
  if (!prefs.permission) return false
  if (prefs.onlyWhenHidden && !document.hidden) return false
  const body = `#${asked.number} ${asked.title}${asked.question ? `, ${asked.question}` : ''}`
  const shown = show(fill(NOTICE_ASKED_YOU, { bot: bot.name }), body, `bot-item:${asked.uid}`)
  if (!shown) return false
  shown.onclick = () => {
    window.focus()
    shown.close()
    open(asked.botId, asked.uid)
  }
  if (prefs.sound) playAlertSound()
  return true
}

/** What `bots.automation_notice` carries: the title and the body come ready, in Portuguese, from the backend. */
interface AutomationNotice {
  id: string
  title: string
  body: string
  sessionId: string | null
}

function asAutomationNotice(data: unknown): AutomationNotice | null {
  if (!data || typeof data !== 'object') return null
  const { id, title, body, sessionId } = data as Record<string, unknown>
  if (typeof title !== 'string' || !title || typeof body !== 'string') return null
  return { id: typeof id === 'string' ? id : title, title, body, sessionId: typeof sessionId === 'string' && sessionId ? sessionId : null }
}

/**
 * The notice of an automation of a bot (a run that did not start, a result, a wait that ended). The backend already left out the
 * paused and muted bots and wrote the title and the body; here only the options of the browser apply (permission granted, "só fora
 * de foco", the beep). Clicking it focuses the window and calls `open` with the conversation, when there is one.
 */
export function notifyAutomation(data: unknown, open: (sessionId: string) => void): boolean {
  const found = asAutomationNotice(data)
  if (!found) return false
  if (!useBotsStore().settings.enabled) return false
  const prefs = notificationPrefs.value
  if (!prefs.permission) return false
  if (prefs.onlyWhenHidden && !document.hidden) return false
  const shown = show(found.title, found.body, `automation-notice:${found.id}`)
  if (!shown) return false
  shown.onclick = () => {
    window.focus()
    shown.close()
    if (found.sessionId) open(found.sessionId)
  }
  if (prefs.sound) playAlertSound()
  return true
}

/** The "Testar" button: shows right away, whatever the options. */
export function sendTestNotification(): boolean {
  return show('Cláudio Maestro', 'As notificações estão funcionando.', 'maestro-test') !== null
}

/**
 * Watches the sessions and notifies when one enters "needs you" or ends a turn. What was already there when the
 * list loaded is only remembered. Returns the function that stops it.
 */
export function bindNotifications(
  sessions: { loaded: boolean; withBots: Session[] },
  open: (sessionId: string) => void,
): () => void {
  let known: Map<string, Snapshot> | null = null
  return watch(
    () => (sessions.loaded ? sessions.withBots.map((s) => [s, snapshotOf(s)] as const) : null),
    (entries) => {
      if (!entries) return
      const previous = known
      known = new Map(entries.map(([s, snapshot]) => [s.session_id, snapshot]))
      if (!previous) return
      for (const [session, snapshot] of entries) {
        const kind = transitionKind(previous.get(session.session_id), snapshot)
        if (kind) notifySession(kind, session, open)
      }
    },
    { immediate: true },
  )
}
