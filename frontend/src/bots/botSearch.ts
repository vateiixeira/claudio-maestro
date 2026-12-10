import type { Bot } from '../types/api'

/** Lower case, without accents, split into words. */
function words(text: string): string[] {
  return text
    .normalize('NFD')
    .replace(/\p{M}/gu, '')
    .toLowerCase()
    .split(/[^\p{L}\p{N}]+/u)
    .filter(Boolean)
}

/**
 * The bots a search finds: each word of the search starts some word of the name or of the description, in any order,
 * ignoring case and accents. An empty search finds them all.
 */
export function botSearch<T extends Pick<Bot, 'name' | 'description'>>(bots: T[], query: string): T[] {
  const wanted = words(query)
  if (wanted.length === 0) return bots
  return bots.filter((bot) => {
    const have = words(`${bot.name} ${bot.description ?? ''}`)
    return wanted.every((word) => have.some((candidate) => candidate.startsWith(word)))
  })
}
