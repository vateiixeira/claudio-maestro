import { isFailedRound, waitsForYou } from '../conversation/needsYou'
import { useBotsStore } from '../stores/bots'
import { useSessionsStore } from '../stores/sessions'
import type { BotChat, BotOverview, BotPending, Session } from '../types/api'

/** Whether a prompt the backend listed asks for the person: a worker's question or plan goes to its coordinator, only its permission does. */
export function asksPerson(pending: Pick<BotPending, 'source' | 'kind' | 'plan'>): boolean {
  return pending.source !== 'worker' || (pending.kind === 'permission' && !pending.plan)
}

const isOfBot = (session: Session, botId: string) => (session.bot ?? session.acting_for_bot)?.id === botId

/**
 * The conversations of a bot that wait for the person and that no prompt of `overview.pending` already shows: a reply not read
 * yet or an error. `useBotOverview` counts them, so the panel lists them too.
 */
export function useUnlistedConversations(): (botId: string, overview?: BotOverview | null) => Session[] {
  const sessions = useSessionsStore()
  return (botId, overview) => {
    const listed = new Set(overview?.pending.filter(asksPerson).map((item) => item.sessionId))
    return sessions.withBots.filter((s) => isOfBot(s, botId) && waitsForYou(s) && !listed.has(s.session_id))
  }
}

/** How many things the Início tab of the panel lists for the person: the prompts, the other conversations that wait and the items. */
export function usePanelWaiting(): (botId: string, overview?: BotOverview | null) => number {
  const unlisted = useUnlistedConversations()
  return (botId, overview) =>
    overview ? overview.pending.filter(asksPerson).length + unlisted(botId, overview).length + overview.needsYou : 0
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
    const conversations = sessions.withBots.filter((s) => isOfBot(s, botId) && waitsForYou(s)).length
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

/** Whether a chat of a bot is a round that stopped with an error: it shows the error and calls nobody. */
export function useChatFailed(): (chat: Pick<BotChat, 'sessionId'>) => boolean {
  const sessions = useSessionsStore()
  return (chat) => {
    const session = sessions.find(chat.sessionId)
    return !!session && isFailedRound(session)
  }
}
