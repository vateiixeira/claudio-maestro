import type { Session } from '../types/api'
import { hasRequest, isDiscarded } from './marks'

/** What decides whether a session wants the user: a pending decision, an error, or news not yet seen. */
export type NeedsYouFields = Pick<Session, 'unread' | 'state'> & {
  pending_kind?: string | null
  mark?: Session['mark']
  orchestration_role?: Session['orchestration_role']
  bot?: Session['bot']
  automation_run?: Session['automation_run']
}

/**
 * A round: a conversation a run of an automation of a bot opened. Its owner does not follow it: what matters of it goes to the
 * bot's Home Chat. The Home Chat itself is never one.
 */
export function isRound(s: Pick<Session, 'bot' | 'automation_run'>): boolean {
  return !!s.automation_run && !!s.bot && !s.bot.home
}

/**
 * The one rule behind the orange: a real request from Claude (a pending decision, even before `pending_kind`
 * arrives, or an error), or something unread on a session with no mark. A marked session only wants you with a request.
 *
 * A round does not call for having ended in error. It still calls for a request, and for something unread: the backend only
 * leaves it unread when the person wrote in it.
 *
 * The conversation of a worker of the orchestration reports to its coordinator, so it is never unread and an
 * error, a question or a plan do not call the person. Only a tool permission does (the stop on a decision whose
 * kind is not known yet counts as one).
 */
export function needsYou(s: NeedsYouFields): boolean {
  if (s.orchestration_role === 'worker') return s.pending_kind === 'tool' || (s.state === 'awaiting_decision' && !s.pending_kind)
  const request = isRound(s) ? Boolean(s.pending_kind) || s.state === 'awaiting_decision' : hasRequest(s)
  return request || (s.unread && !s.mark)
}

/** A round that ended in error and asks for nothing: it stays in the lists with the sign of the error, without calling. */
export function isFailedRound(s: NeedsYouFields): boolean {
  return s.state === 'error' && isRound(s) && !needsYou(s)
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
