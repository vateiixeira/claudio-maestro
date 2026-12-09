import type { Session } from '../types/api'
import { hasRequest } from './marks'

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
