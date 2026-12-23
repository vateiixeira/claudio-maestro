import type { Session } from '../types/api'

/**
 * Whether a bot started the conversation on its own: a worker it opened in a project, or the round of one of its
 * automations. The Home Chat and the side chats are the person's with the bot, so they are not.
 *
 * With the bots on, "Conversas abertas" leaves these out: the "Bots" section of the sidebar lists them.
 */
export function startedByBot(s: Pick<Session, 'bot' | 'acting_for_bot' | 'automation_run'>): boolean {
  return !!s.acting_for_bot || (!!s.bot && !!s.automation_run)
}

/** What "Conversas abertas" lists of `sessions`. With the bots off there is no "Bots" section, so nothing is left out. */
export function withoutBotStarted(sessions: Session[], botsEnabled: boolean): Session[] {
  return botsEnabled ? sessions.filter((s) => !startedByBot(s)) : sessions
}
