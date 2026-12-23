import { isFailedRound, isRestingWorker, needsYou } from './conversation/needsYou'
import type { DisplayState, Session, SessionState } from './types/api'

export const sessionStateLabels: Record<SessionState, string> = {
  closed: 'Fechada',
  connecting: 'Conectando',
  running: 'Rodando',
  awaiting_decision: 'Espera você',
  idle: 'Parada',
  error: 'Erro',
}

export const displayStateLabels: Record<DisplayState, string> = {
  running: 'Em execução',
  background: 'Em segundo plano',
  waiting: 'Espera você',
  finished: 'Finalizada',
}

/** Spoken/written label of a session's display state: one that needs the user is "Espera você", one that answered and was read "Já respondeu". */
export function displayStateLabel(
  session: Pick<Session, 'display_state' | 'unread' | 'state'> & { pending_kind?: string | null; interrupted?: boolean; mark?: Session['mark']; orchestration_role?: Session['orchestration_role']; bot?: Session['bot']; automation_run?: Session['automation_run'] },
): string {
  if (session.interrupted && !isWorking(session)) return 'Interrompida'
  if (isRestingWorker(session)) return 'Em repouso'
  if (session.display_state === 'waiting' && isFailedRound(session)) return 'Parou com erro'
  if (session.display_state === 'waiting' && !needsYou(session)) return 'Já respondeu'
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
): { display_state: DisplayState; awaiting_decision: boolean } {
  return deriveShown(state, finished, current, cliRunning, subagentsRunning, lastTurnFailed)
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
