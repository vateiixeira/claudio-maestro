import type { Router } from 'vue-router'
import { botRoute } from '../bots/routes'
import { pushDraft } from '../conversation/composerDrafts'
import type { Bot } from '../types/api'

/**
 * Leaves `text` as the draft of a chat (a composer already open takes it and gets the focus) of the bot (the Home Chat when `chatId` is missing) and opens the bot's page on it, so the
 * person finishes the sentence ("Monte uma automação que ...") and sends it. A bot with no Home Chat yet only opens its page.
 */
export function openBotChatWithDraft(router: Pick<Router, 'push'>, bot: Bot, text: string, chatId?: string | null) {
  const target = chatId ?? bot.chat_session_id
  if (target) pushDraft(target, text)
  return router.push(botRoute(bot.id, chatId))
}
