import type { BotItem } from '../types/api'

/**
 * The questions of a bot's items that a chat of the bot shows, out of the items in Needs you. Each one shows in the chat its item
 * belongs to; the Home Chat of today also takes those of an earlier Home Chat and of a chat that is gone (as the link to the
 * chat on the page of the item does). An item in Needs you with no question only asks for a look: it is not here.
 */
export function chatQuestions(items: readonly BotItem[], chat: { botId: string; sessionId: string; homeId: string | null }): BotItem[] {
  return items.filter((item) => {
    if (!item.question || item.owner.botId !== chat.botId) return false
    const place = item.chat.kind === 'home' || item.chat.gone ? chat.homeId : item.chat.id.replace(/^chat:/, '')
    return place === chat.sessionId
  })
}
