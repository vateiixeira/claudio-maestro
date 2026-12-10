import type { useBotsStore } from '../stores/bots'
import { deleteBot } from '../api/bots'
import { ApiError } from '../api/http'
import { setBotUnfolded } from '../sidebarCollapse'
import type { Bot } from '../types/api'

type BotsStore = ReturnType<typeof useBotsStore>

/** Puts the bot the backend just answered in the store, without waiting for the next reading (adds it when the store does not have it yet). */
export function adoptBot(store: BotsStore, bot: Bot): void {
  store.bots = store.byId(bot.id)
    ? store.bots.map((entry) => (entry.id === bot.id ? bot : entry))
    : [...store.bots, bot]
}

/** The bot is gone: the backend says `bot_not_found` (404). */
export function isBotGone(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404 && (error.data?.code === undefined || error.data.code === 'bot_not_found')
}

/** Deletes the bot (its folder stays), leaves it folded in the sidebar for the next one with the same id and reads the list again. */
export async function deleteBotAndForget(store: BotsStore, bot: Pick<Bot, 'id'>): Promise<void> {
  await deleteBot(bot.id)
  store.discard(bot.id)
  setBotUnfolded(bot.id, false)
  void store.reload()
}
