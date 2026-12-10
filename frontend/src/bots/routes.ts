import type { RouteLocationRaw } from 'vue-router'

/** The page of a bot, with one of its chats open (`?chat=<session id>`). */
export function botRoute(botId: string, chatId?: string | null): RouteLocationRaw {
  return { name: 'bot', params: { id: botId }, query: chatId ? { chat: chatId } : {} }
}
