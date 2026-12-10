import type { BotBadge } from '../components/bots/BotAvatar.vue'
import type { Bot, BotOverview } from '../types/api'

/** The state a bot shows on its face: what needs the person first, then replying, unread and paused. */
export function pageBadge(bot: Pick<Bot, 'paused'>, overview?: BotOverview | null): BotBadge | null {
  if ((overview?.needsYou ?? 0) > 0) return 'needs_you'
  if (overview?.replying) return 'replying'
  if (overview?.unread) return 'unread'
  if (bot.paused) return 'paused'
  return null
}
