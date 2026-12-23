import { shownVerdict } from './closure'
import { isDiscarded, markLane } from './conversation/marks'
import { hasAnswered, isRestingWorker, waitsForYou } from './conversation/needsYou'
import type { Session } from './types/api'
import { displayStateLabel, isWorking } from './sessionState'

/** Why a stopped session is stopped, or null when it is not: what it asks for, that there is a new answer, or that it answered. */
export function waitingReason(session: Session): string | null {
  if (session.display_state !== 'waiting' || isRestingWorker(session)) return null
  if (session.state === 'error') return 'Parou com erro'
  if (session.pending_kind === 'tool') return `Pede permissão: ${session.pending_permission?.tool_name ?? 'ferramenta'}`
  if (session.pending_kind === 'question') return 'Fez uma pergunta'
  if (session.pending_kind === 'plan') return 'Plano para aprovar'
  if (session.state === 'awaiting_decision') return 'Espera sua decisão'
  if (session.interrupted) return 'Interrompida'
  return waitsForYou(session) ? 'Resposta nova' : displayStateLabel(session)
}

export type InboxTab = 'pede-voce' | 'nao-lidas' | 'em-execucao' | 'para-revisar' | 'pode-fechar' | 'depois' | 'todas'

export const INBOX_TABS: { id: InboxTab; label: string }[] = [
  { id: 'pede-voce', label: 'Espera você' },
  { id: 'nao-lidas', label: 'Não lidas' },
  { id: 'em-execucao', label: 'Em execução' },
  { id: 'para-revisar', label: 'Para revisar' },
  { id: 'pode-fechar', label: 'Pode fechar' },
  { id: 'depois', label: 'Depois' },
  { id: 'todas', label: 'Todas' },
]

export function isInboxTab(value: unknown): value is InboxTab {
  return INBOX_TABS.some((tab) => tab.id === value)
}

/** Whether a session shows in a Inbox tab. Finished and discarded sessions never do. */
export function inInbox(session: Session, tab: InboxTab): boolean {
  if (isDiscarded(session)) return false
  const waiting = session.display_state === 'waiting' && !isRestingWorker(session)
  const running = isWorking(session)
  const open = session.display_state !== 'finished'
  const unread = session.unread && open
  const lane = markLane(session)
  if (tab === 'pede-voce') return waitsForYou(session)
  if (tab === 'nao-lidas') return unread && lane !== 'later'
  if (tab === 'em-execucao') return running
  if (tab === 'para-revisar') return open && lane === 'review'
  if (tab === 'pode-fechar') return shownVerdict(session) === 'can_close'
  if (tab === 'depois') return open && lane === 'later'
  return waiting || running || unread
}

export type ConversationsState =
  | 'todas' | 'em-execucao' | 'espera-voce' | 'ja-responderam' | 'nao-lidas' | 'finalizadas'
  | 'ativas' | 'em-espera' | 'bloqueadas' | 'para-revisar' | 'prioridade' | 'descartadas'

/** Whether a session shows in a state of the Conversas screen. Discarded ones only show in `descartadas`. */
export function matchesConversationsState(session: Session, state: ConversationsState): boolean {
  if (state === 'descartadas') return isDiscarded(session)
  if (isDiscarded(session)) return false
  const finished = session.display_state === 'finished'
  if (state === 'em-execucao') return isWorking(session)
  if (state === 'espera-voce') return waitsForYou(session)
  if (state === 'ja-responderam') return hasAnswered(session) && markLane(session) === 'now'
  if (state === 'nao-lidas') return session.unread && !finished
  if (state === 'finalizadas') return finished
  if (state === 'ativas') return !finished
  if (state === 'em-espera') return session.mark === 'on_hold'
  if (state === 'bloqueadas') return session.mark === 'blocked'
  if (state === 'para-revisar') return session.mark === 'review'
  if (state === 'prioridade') return Boolean(session.priority)
  return true
}

export type DateLabel = 'Hoje' | 'Ontem' | 'Esta semana' | 'Antes'

function dayStart(year: number, month: number, day: number): number {
  return new Date(year, month, day).getTime()
}

/** Group of a Unix timestamp (seconds) by the local day. "Esta semana" only when `withWeek`. */
export function dateLabel(seconds: number, now: Date, withWeek: boolean): DateLabel {
  const time = seconds * 1000
  const y = now.getFullYear()
  const m = now.getMonth()
  const d = now.getDate()
  if (time >= dayStart(y, m, d)) return 'Hoje'
  if (time >= dayStart(y, m, d - 1)) return 'Ontem'
  if (withWeek && time >= dayStart(y, m, d - 6)) return 'Esta semana'
  return 'Antes'
}

const ORDER: DateLabel[] = ['Hoje', 'Ontem', 'Esta semana', 'Antes']

/** Rows split by `dateLabel` of their time (`seconds` of each), keeping the list order. */
export function groupRowsByDate<T>(list: T[], seconds: (row: T) => number, now: Date, withWeek: boolean): { label: DateLabel; rows: T[] }[] {
  const groups = new Map<DateLabel, T[]>()
  for (const row of list) {
    const label = dateLabel(seconds(row), now, withWeek)
    const bucket = groups.get(label) ?? []
    bucket.push(row)
    groups.set(label, bucket)
  }
  return ORDER.filter((label) => groups.has(label)).map((label) => ({ label, rows: groups.get(label)! }))
}

/** Sessions split by `dateLabel` of their last activity, keeping the list order. */
export function groupByDate(list: Session[], now: Date, withWeek: boolean): { label: DateLabel; sessions: Session[] }[] {
  return groupRowsByDate(list, (session) => session.last_activity_at, now, withWeek).map(({ label, rows }) => ({ label, sessions: rows }))
}
