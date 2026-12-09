import { needsYou } from './conversation/needsYou'
import type { DisplayState, Session, SessionState } from './types/api'

export const sessionStateLabels: Record<SessionState, string> = {
  closed: 'Fechada',
  connecting: 'Conectando',
  running: 'Rodando',
  awaiting_decision: 'Aguardando você',
  idle: 'Parada',
  error: 'Erro',
}

/** Shape shown next to a session: circle while it works, triangle when it needs the user. */
export type StateShape = 'circle' | 'triangle' | 'none'

export function stateShape(state: SessionState): StateShape {
  if (state === 'running' || state === 'connecting') return 'circle'
  if (state === 'awaiting_decision' || state === 'error') return 'triangle'
  return 'none'
}

export const displayStateLabels: Record<DisplayState, string> = {
  running: 'Em execução',
  background: 'Em segundo plano',
  waiting: 'Aguardando você',
  finished: 'Finalizada',
}

/** Spoken/written label of a session's display state: a plain wait is "Sua vez", one that needs the user "Aguardando você". */
export function displayStateLabel(
  session: Pick<Session, 'display_state' | 'unread' | 'state'> & { pending_kind?: string | null; interrupted?: boolean; mark?: Session['mark'] },
): string {
  if (session.interrupted && !isWorking(session)) return 'Interrompida'
  if (session.display_state === 'waiting' && !needsYou(session)) return 'Sua vez'
  return displayStateLabels[session.display_state]
}

/** Work is going on: the agent's turn, or what it left running in the background. */
export function isWorking(session: Pick<Session, 'display_state'>): boolean {
  return session.display_state === 'running' || session.display_state === 'background'
}

/**
 * What the user sees for a raw state. `session.state` events carry no
 * `display_state`, so the frontend derives it the same way the backend does.
 */
export function deriveDisplay(
  state: SessionState,
  finished: boolean,
  current?: DisplayState,
  cliRunning = false,
  subagentsRunning = false,
  lastTurnFailed = false,
  role: Session['orchestration_role'] = null,
  pendingKind: string | null = null,
): { display_state: DisplayState; awaiting_decision: boolean } {
  const derived = deriveShown(state, finished, current, cliRunning, subagentsRunning, lastTurnFailed)
  return { display_state: workerDisplayState(derived.display_state, role, state, pendingKind), awaiting_decision: derived.awaiting_decision }
}

/**
 * Mirrors the backend (`worker_display_state`): the conversation of a worker never waits for the person, it
 * reports to its coordinator, so "waiting" becomes "background". The exception is a tool permission, which only
 * the person answers; before `pending_kind` arrives (it comes in the next `session.updated`) a stop on a decision
 * is taken for one.
 */
function workerDisplayState(shown: DisplayState, role: Session['orchestration_role'], state: SessionState, pendingKind: string | null): DisplayState {
  if (role !== 'worker' || shown !== 'waiting') return shown
  if (state === 'awaiting_decision' && (pendingKind === null || pendingKind === 'tool')) return shown
  return 'background'
}

function deriveShown(
  state: SessionState,
  finished: boolean,
  current: DisplayState | undefined,
  cliRunning: boolean,
  subagentsRunning: boolean,
  lastTurnFailed: boolean,
): { display_state: DisplayState; awaiting_decision: boolean } {
  if (state === 'connecting' || state === 'running') return { display_state: 'running', awaiting_decision: false }
  if (state === 'awaiting_decision') return { display_state: 'waiting', awaiting_decision: true }
  // Mirrors the backend: no client in the app, but the CLI is mid-turn.
  if (state === 'closed' && cliRunning) return { display_state: 'running', awaiting_decision: false }
  // Mirrors the backend: the main turn ended, but a subagent or command of the client still works. After a failed
  // or interrupted turn the person decides what comes next.
  if (state === 'idle' && subagentsRunning && !lastTurnFailed) return { display_state: 'background', awaiting_decision: false }
  // A session the backend already shows as finished (marked, or idle for too long) stays so.
  const stays = finished || current === 'finished'
  return { display_state: stays ? 'finished' : 'waiting', awaiting_decision: false }
}
