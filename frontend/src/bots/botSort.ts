import type { Bot, BotOverview } from '../types/api'

export type BotSortMode = 'manual' | 'activity' | 'recent' | 'name'

export const BOT_SORT_MODES: readonly BotSortMode[] = ['manual', 'activity', 'recent', 'name']

export interface BotSortOptions {
  /** Takes the paused bots out of the list. */
  hidePaused?: boolean
}

/**
 * The bots in the order the sidebar lists them.
 * - `manual`: those with a `sidebar_order` first, by it; then the newest.
 * - `activity`: those that need you first, then the latest activity (none last); a tie goes to the newest.
 * - `recent`: the newest first.
 * - `name`: alphabetical, in Portuguese.
 */
export function botSort<T extends Bot>(
  bots: T[],
  overview: Record<string, BotOverview>,
  mode: BotSortMode,
  options: BotSortOptions = {},
): T[] {
  const list = options.hidePaused ? bots.filter((bot) => !bot.paused) : [...bots]
  const newest = (a: Bot, b: Bot) => b.created_at - a.created_at
  const compare: (a: T, b: T) => number = {
    manual: (a: T, b: T) => {
      const left = a.sidebar_order
      const right = b.sidebar_order
      if (left != null && right != null && left !== right) return left - right
      if (left != null && right == null) return -1
      if (left == null && right != null) return 1
      return newest(a, b)
    },
    activity: (a: T, b: T) => {
      const asking = (bot: Bot) => ((overview[bot.id]?.needsYou ?? 0) > 0 ? 1 : 0)
      if (asking(a) !== asking(b)) return asking(b) - asking(a)
      const at = (bot: Bot) => overview[bot.id]?.lastActivityAt ?? -Infinity
      if (at(a) !== at(b)) return at(b) > at(a) ? 1 : -1
      return newest(a, b)
    },
    recent: newest,
    name: (a: T, b: T) => a.name.localeCompare(b.name, 'pt-BR', { sensitivity: 'base' }) || newest(a, b),
  }[mode]
  return list.sort(compare)
}
