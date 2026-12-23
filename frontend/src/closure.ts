import type { ClosureVerdict, Session } from './types/api'
import { isWorking } from './sessionState'

export type ShownVerdict = Exclude<ClosureVerdict, 'in_progress'>

// `user_action` is a step of the person's before closing (to install, to check by hand), not a conversation that waits for an
// answer: neither its name nor its color is the one of "Espera você".
export const CLOSURE_LABELS: Record<ShownVerdict, string> = {
  can_close: 'Pode fechar',
  user_action: 'Passo seu para fechar',
  incomplete: 'Entrega incompleta',
}

export const CLOSURE_BADGE_CLASS: Record<ShownVerdict, string> = {
  can_close: 'border-ok/40 text-ok-soft',
  user_action: 'border-line-strong text-fg-muted',
  incomplete: 'border-diff-del-fg/40 text-diff-del-fg',
}

export const CLOSURE_MARK_CLASS: Record<ShownVerdict, string> = {
  can_close: 'text-ok',
  user_action: 'text-fg-muted',
  incomplete: 'text-diff-del-fg',
}

/** Verdict worth a badge: none for finished or running sessions, open work or a stale check. */
export function shownVerdict(session: Pick<Session, 'display_state' | 'closure_verdict'>): ShownVerdict | null {
  if (session.display_state === 'finished' || isWorking(session)) return null
  const verdict = session.closure_verdict
  return verdict && verdict !== 'in_progress' ? verdict : null
}
