import type { Bot, BotOverview } from '../types/api'
import { ROW_NEEDS_YOU_ONE, ROW_NEEDS_YOU_OTHER, ROW_PAUSED, ROW_REPLYING, ROW_WORKING, fill } from './texts'

export type SecondLineKind = 'paused' | 'needs_you' | 'replying' | 'working' | 'description'

export interface SecondLine {
  /** Null when there is nothing to say: the row has no second line. */
  kind: SecondLineKind | null
  text: string
}

/**
 * What the second line of a bot says, by a fixed priority: paused, needs you, replying, workers, the description of
 * the SOUL.md. With none of them the row has no second line.
 */
export function secondLine(bot: Pick<Bot, 'paused' | 'description'>, overview?: BotOverview | null): SecondLine {
  if (bot.paused) return { kind: 'paused', text: ROW_PAUSED }
  const needsYou = overview?.needsYou ?? 0
  if (needsYou > 0) {
    return { kind: 'needs_you', text: fill(needsYou === 1 ? ROW_NEEDS_YOU_ONE : ROW_NEEDS_YOU_OTHER, { count: needsYou }) }
  }
  if (overview?.replying) return { kind: 'replying', text: ROW_REPLYING }
  const working = overview?.working ?? 0
  if (working > 0) return { kind: 'working', text: fill(ROW_WORKING, { count: working }) }
  const description = bot.description?.trim()
  if (description) return { kind: 'description', text: description }
  return { kind: null, text: '' }
}
