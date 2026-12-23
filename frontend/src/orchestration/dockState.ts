import type { DockRow, Session } from '../types/api'

/** What a worker of the dock is doing, from the person's point of view. */
export type DockState =
  | 'starting' | 'running' | 'idle' | 'coordinator' | 'waiting'
  | 'needs-you' | 'failed' | 'unexpected' | 'stopping' | 'unavailable'

export type DockTone = 'person' | 'red' | 'yellow' | 'working' | 'green' | 'gray'

/** A worker that has been "starting" for longer than this is no longer believed. */
const STARTING_MAX_MS = 60 * 60 * 1000

const LABELS: Record<DockState, string> = {
  starting: 'Iniciando',
  running: 'Rodando',
  idle: 'Parado',
  coordinator: 'Esperando quem coordena',
  waiting: 'No limite de uso',
  'needs-you': 'Esperando você',
  failed: 'Falhou',
  unexpected: 'Parou inesperadamente',
  stopping: 'Parando…',
  unavailable: 'Estado indisponível',
}

const TONES: Record<DockState, DockTone> = {
  starting: 'working',
  running: 'working',
  idle: 'green',
  coordinator: 'yellow',
  waiting: 'yellow',
  'needs-you': 'person',
  failed: 'red',
  unexpected: 'red',
  stopping: 'working',
  unavailable: 'gray',
}

export const dockLabel = (state: DockState): string => LABELS[state]
export const dockTone = (state: DockState): DockTone => TONES[state]

/** The session shows the usage limit of the account (the session store does not carry the error kind, only its text). */
function atUsageLimit(session: Session): boolean {
  return session.state === 'error' && /limite (de uso|da assinatura)/i.test(session.error ?? '')
}

/** The dispatch ended badly (a circuit-broken one is a failure that repeated). */
const failedDispatch = (row: DockRow) => row.dispatchStatus === 'failed' || row.dispatchStatus === 'circuit_broken'

/**
 * The state of a dock row, the first rule that matches. The abandoned worker comes before the
 * failed dispatch because it also arrives as a failed dispatch. `now` is in ms.
 */
export function dockState(row: DockRow, session: Session | undefined, now: number): DockState {
  if (row.workerState === 'stopping') return 'stopping'
  if (row.workerState === 'abandoned') return 'unexpected'
  if (failedDispatch(row)) return 'failed'
  const starting = row.dispatchStatus === 'pending' || row.workerState === 'starting'
  // Counted from the Dispatch: the conversation of a follow-up is older than the work that is starting in it.
  const since = starting ? row.dispatchedAt * 1000 : null
  if (
    row.workerState === 'start_unknown'
    || row.workerState === 'stop_unknown'
    || (row.sessionId != null && !session)
    || (since != null && now - since > STARTING_MAX_MS)
  ) return 'unavailable'
  if (starting) return 'starting'
  if (session?.pending_kind === 'tool' || row.approvalsOpen > 0) return 'needs-you'
  if (row.questionOpen) return 'coordinator'
  if (session && atUsageLimit(session)) return 'waiting'
  if (session && (session.state === 'running' || session.state === 'connecting')) return 'running'
  return 'idle'
}

const TONE_ORDER: DockTone[] = ['person', 'red', 'yellow', 'working', 'green', 'gray']

/** The text and the mark of the pill that closes the dock. */
export function dockPill(states: DockState[]): { text: string; tone: DockTone } {
  const count = (...wanted: DockState[]) => states.filter((state) => wanted.includes(state)).length
  const needs = count('needs-you')
  const failed = count('failed', 'unexpected')
  const running = count('running', 'starting')
  let text: string
  if (needs > 0) text = needs === 1 ? '1 precisa de você' : `${needs} precisam de você`
  else if (failed > 0) text = failed === 1 ? '1 falhou' : `${failed} falharam`
  else if (running > 0) text = `${running} rodando`
  else text = states.length === 1 ? '1 ajudante' : `${states.length} ajudantes`
  const tones = states.map(dockTone)
  const tone = TONE_ORDER.find((candidate) => tones.includes(candidate)) ?? 'gray'
  return { text, tone }
}
