import type { Session } from './types/api'

export const UNTITLED = 'Conversa sem título'
export const HOME_CHAT = 'Conversa principal'

/** The name of a conversation as the lists write it: the backend names the main chat of a bot in English. */
export function sessionTitle(session: Pick<Session, 'title' | 'bot'>): string {
  if (session.bot?.home && (!session.title || session.title === 'Home Chat')) return HOME_CHAT
  return session.title || UNTITLED
}
