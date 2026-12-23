import { dayDistance } from '../automations/when'
import { formatDayLong, localDay } from '../deliveries'
import type { Turn } from './turns'

/** Where a new day starts in a turn. Every value is the time (Unix seconds) of the first item of that day. */
export interface TurnDays {
  /** Set when the turn itself starts the day: the mark goes above it. */
  before: number | null
  /** Days that start inside the turn, by the entry they go before. */
  entries: Record<number, number>
}

/** No marks for a turn: one shared object for the conversations that show no dates. */
export const NO_DAYS: TurnDays = Object.freeze({ before: null, entries: Object.freeze({}) })

function nextDayStart(at: number): number {
  const date = new Date(at * 1000)
  return new Date(date.getFullYear(), date.getMonth(), date.getDate() + 1).getTime() / 1000
}

/**
 * The first item of each local calendar day of the conversation. A turn can hold more than one day: what a bot does on its own
 * (a notice, the result of a run) joins the last turn. A work block is never split, so its day is the one it started on. Items
 * with no time, or older than the last mark, start nothing.
 */
export function placeDays(turns: Turn[]): TurnDays[] {
  let next = -Infinity
  const starts = (at: number | null | undefined): at is number => {
    if (at == null || at < next) return false
    next = nextDayStart(at)
    return true
  }
  return turns.map((turn) => {
    const days: TurnDays = { before: null, entries: {} }
    if (starts(turn.user?.at)) days.before = turn.user!.at!
    turn.entries.forEach((entry, index) => {
      const at = entry.kind === 'group' ? entry.items[0]?.at : entry.item.at
      if (!starts(at)) return
      if (index === 0 && !turn.user) days.before = at
      else days.entries[index] = at
    })
    return days
  })
}

/** `Hoje`, `Ontem`, `Segunda-feira, 21 de dezembro`, and the year when it is not the current one. `at` in seconds, `now` in ms. */
export function dayLabel(at: number, now: number): string {
  const distance = dayDistance(at * 1000, now)
  if (distance === 0) return 'Hoje'
  if (distance === -1) return 'Ontem'
  const date = new Date(at * 1000)
  const day = formatDayLong(localDay(date))
  return date.getFullYear() === new Date(now).getFullYear() ? day : `${day} de ${date.getFullYear()}`
}
