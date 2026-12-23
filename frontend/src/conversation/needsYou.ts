import type { Session } from '../types/api'
import { hasRequest, isDiscarded } from './marks'

/** What decides whether a session wants the user: a pending decision, an error, or news not yet seen. */
export type NeedsYouFields = Pick<Session, 'unread' | 'state'> & { pending_kind?: string | null; mark?: Session['mark']; orchestration_role?: Session['orchestration_role'] }

/**
 * The one rule behind the orange: a real request from Claude (a pending decision, even before `pending_kind`
 * arrives, or an error), or something unread on a session with no mark. A marked session only wants you with a request.
 *
 * The conversation of a worker of the orchestration reports to its coordinator, so it is never unread and an
 * error, a question or a plan do not call the person. Only a tool permission does (the stop on a decision whose
 * kind is not known yet counts as one).
 */
export function needsYou(s: NeedsYouFields): boolean {
  if (s.orchestration_role === 'worker') return s.pending_kind === 'tool' || (s.state === 'awaiting_decision' && !s.pending_kind)
  return hasRequest(s) || (s.unread && !s.mark)
}

/**
 * "Espera você": the one count of the app. The conversation stopped, and it stopped for the person. The start screen, the
 * Inbox, the panel, the lists, the column and the title of the tab all count and draw (fermata, amber) with this. A
 * conversation that only answered and was read is not here: it is "Já respondeu", with the sign of a rest.
 */
export function waitsForYou(s: NeedsYouFields & { display_state: Session['display_state'] }): boolean {
  return s.display_state === 'waiting' && needsYou(s) && !isDiscarded(s)
}

/** It answered, was read and nobody asked for anything: stopped, and not one of the "Espera você". */
export function hasAnswered(s: NeedsYouFields & { display_state: Session['display_state'] }): boolean {
  return s.display_state === 'waiting' && !needsYou(s) && !isRestingWorker(s) && !isDiscarded(s)
}

/**
 * An idle worker of the orchestration: its display state is the plain `waiting` of any read conversation, but it does
 * not wait for the person (it reports to its coordinator), so no list counts it as "Já respondeu" and it is not work either.
 * Only a tool permission calls the person, and then `needsYou` is true.
 */
export function isRestingWorker(s: NeedsYouFields & { display_state: Session['display_state'] }): boolean {
  return s.orchestration_role === 'worker' && s.display_state === 'waiting' && !needsYou(s)
}
