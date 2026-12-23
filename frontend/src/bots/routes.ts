import type { RouteLocationRaw } from 'vue-router'
import type { Session } from '../types/api'

/** The page of a bot, with one of its chats open (`?chat=<session id>`). */
export function botRoute(botId: string, chatId?: string | null): RouteLocationRaw {
  return { name: 'bot', params: { id: botId }, query: chatId ? { chat: chatId } : {} }
}

/** Where a conversation opens: a bot's on the page of the bot, any other on its own. */
export function sessionRoute(session: Pick<Session, 'session_id' | 'bot'>): RouteLocationRaw {
  return session.bot ? botRoute(session.bot.id, session.session_id) : { name: 'session', params: { id: session.session_id } }
}

/** The settings of a bot, optionally on one of its sections (`?panel=settings&section=look-around`, `tidy-up`, `memory` or `memory-history`, which also opens the History of the memory). */
export function botSettingsRoute(botId: string, section?: 'look-around' | 'tidy-up' | 'memory' | 'memory-history'): RouteLocationRaw {
  return { name: 'bot', params: { id: botId }, query: { panel: 'settings', ...(section ? { section } : {}) } }
}
