import { waitsForYou } from '../conversation/needsYou'
import { useBotsStore } from '../stores/bots'
import { useSessionsStore } from '../stores/sessions'
import type { BotChat, BotOverview, BotPending } from '../types/api'

/** Whether a prompt the backend listed asks for the person: a worker's question or plan goes to its coordinator, only its permission does. */
export function asksPerson(pending: Pick<BotPending, 'source' | 'kind' | 'plan'>): boolean {
  return pending.source !== 'worker' || (pending.kind === 'permission' && !pending.plan)
}

/** What the panel of the bot has for the person: the prompts it lists and the items. */
export function panelWaiting(overview?: BotOverview | null): number {
  return overview ? overview.pending.filter(asksPerson).length + overview.needsYou : 0
}

/**
 * The summary of a bot with `needsYou` as "Espera você" counts it everywhere: its items (all the server counts) plus its
 * chats and the conversations it started that wait for the person. The row of the sidebar and the page of the bot use it.
 */
export function useBotOverview(): (botId: string) => BotOverview | null {
  const bots = useBotsStore()
  const sessions = useSessionsStore()
  return (botId) => {
    const overview = bots.overview[botId]
    if (!overview) return null
    const conversations = sessions.withBots.filter((s) => (s.bot ?? s.acting_for_bot)?.id === botId && waitsForYou(s)).length
    return { ...overview, needsYou: overview.needsYou + conversations }
  }
}

/** Whether a chat of a bot, stopped, only answered: the fermata is for the one that asks something or has news. */
export function useChatRests(): (chat: Pick<BotChat, 'sessionId' | 'unread'>) => boolean {
  const sessions = useSessionsStore()
  return (chat) => {
    const session = sessions.find(chat.sessionId)
    return session ? !waitsForYou(session) : !chat.unread
  }
}
