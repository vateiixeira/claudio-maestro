import type { Automation } from '../types/automations'
import { clockText, dayDistance, formatWaitTime } from './when'
import { fill } from '../bots/texts'
import { LOOK_AROUND } from '../bots/textsRoutines'
import { WHEN_TOMORROW_SHORT } from './texts'

// The rows of the "Automações" group of a bot's panel and the quiet line of its header (RA U 2.2, 2.12). The functions only read:
// the order is the one of the moment (`now`), and the screen decides when to ask for it again.

/** The panel shows this many automations of a bot; the others are one link away. */
export const AUTOMATION_CARD_CAP = 5

/** `dtstart` of an automation that starts on events only (`schedule.EVENT_ONLY_DTSTART`). */
const EVENT_ONLY_DTSTART = 253_370_764_800_000
/** A wait without a deadline lapses 30 days after it was made (`waits.WAIT_EXPIRY_MS`). */
const WAIT_EXPIRY_MS = 30 * 24 * 60 * 60 * 1000

export type RowState = 'failed' | 'running' | 'paused'

const RUNNING_STATUSES = ['pending', 'dispatching', 'dispatched']

/** A wait is an automation that runs once, on its deadline or an event, and then goes. */
export function isWait(automation: Automation): boolean {
  return automation.once != null
}

/** The next time it will start, in ms: only in the future, and never for a paused one or one that starts on events only. */
export function nextAt(automation: Automation, now: number): number | null {
  if (!automation.enabled || automation.nextRunAt == null) return null
  if (!automation.rrule || automation.dtstart >= EVENT_ONLY_DTSTART) return null
  return automation.nextRunAt > now ? automation.nextRunAt : null
}

/** What the row says apart from the schedule: paused (off and not running), failed (the last run did not start) or running. */
export function rowState(automation: Automation): RowState | null {
  const status = automation.lastRun?.status
  const isRunning = status !== undefined && RUNNING_STATUSES.includes(status)
  if (!automation.enabled && !isRunning) return 'paused'
  if (status === 'dispatch_failed') return 'failed'
  return isRunning ? 'running' : null
}

/** The fixed order: oldest first, then by id. */
function fixedOrder(a: Automation, b: Automation): number {
  return a.createdAt - b.createdAt || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0)
}

/** Failed, running, on with a next time (the soonest first), on without one, paused; a tie keeps the fixed order. */
export function rankAutomations(list: Automation[], now: number): Automation[] {
  const rank = (automation: Automation): [number, number] => {
    const state = rowState(automation)
    if (state === 'failed') return [0, 0]
    if (state === 'running') return [1, 0]
    if (state === 'paused') return [4, 0]
    const next = nextAt(automation, now)
    return next === null ? [3, 0] : [2, next]
  }
  return list
    .map((automation) => ({ automation, key: rank(automation) }))
    .sort((a, b) => a.key[0] - b.key[0] || a.key[1] - b.key[1] || fixedOrder(a.automation, b.automation))
    .map((entry) => entry.automation)
}

/** When a wait is due: its deadline, or its lapse without one; the soonest first. */
function waitDue(wait: Automation): number {
  return wait.once?.by ?? wait.createdAt + WAIT_EXPIRY_MS
}

export interface BotUpcomingRows {
  /** The automations to draw, ranked and cut at `AUTOMATION_CARD_CAP`. */
  automations: Automation[]
  /** Every wait, the soonest first: they are never cut and never counted. */
  waits: Automation[]
  /** How many automations the cut left out. */
  hiddenCount: number
  /** How many automations (not waits) are paused. */
  pausedCount: number
  /** How many automations (not waits) the bot has: the "Todas as N automações" of the link. */
  total: number
}

/** The rows of a bot's panel, from the automations of that bot. */
export function botUpcomingRows(list: Automation[], now: number): BotUpcomingRows {
  const waits = list.filter(isWait).sort((a, b) => waitDue(a) - waitDue(b) || fixedOrder(a, b))
  const own = list.filter((automation) => !isWait(automation))
  const ranked = rankAutomations(own, now)
  return {
    automations: ranked.slice(0, AUTOMATION_CARD_CAP),
    waits,
    hiddenCount: Math.max(0, ranked.length - AUTOMATION_CARD_CAP),
    pausedCount: own.filter((automation) => rowState(automation) === 'paused').length,
    total: own.length,
  }
}

export type HeaderLine =
  | { kind: 'running'; name: string }
  | { kind: 'idle' }
  | { kind: 'idleNext'; name: string; when: string }

/** The time of the header: the hour today (`18:30`, `15h`), `amanhã 03h` tomorrow, then `sex 17h` or `14 nov, 17h`. */
function headerWhen(ms: number, now: number): string {
  const days = dayDistance(ms, now)
  if (days === 0) return clockText(ms)
  if (days === 1) return fill(WHEN_TOMORROW_SHORT, { time: clockText(ms) })
  return formatWaitTime(ms, now)
}

/** What the header knows of the Look around of the bot; the tidy-up never counts (RA U 2.12). */
export interface HeaderLook {
  on: boolean
  running: boolean
  /** The next look on the schedule, in ms. */
  nextAt?: number
}

/**
 * The quiet line of the header: something running, nothing to do, or the next one that will start (on, not failed, not running,
 * on a schedule). The waits count as running when their run is; they never are "the next". The Look around, when `look` says it is
 * on, is one more routine: it counts as running (after the automations) and as the next when its time comes before theirs.
 */
export function headerLine(list: Automation[], now: number, look?: HeaderLook): HeaderLine {
  const ranked = rankAutomations(list, now)
  const active = ranked.find((automation) => rowState(automation) === 'running')
  if (active) return { kind: 'running', name: active.name }
  if (look?.on && look.running) return { kind: 'running', name: LOOK_AROUND }
  const next = ranked.find((automation) => !isWait(automation) && rowState(automation) === null && nextAt(automation, now) !== null)
  const nextRun = next ? nextAt(next, now)! : null
  const nextLook = look?.on && look.nextAt !== undefined && look.nextAt > now ? look.nextAt : null
  if (nextLook !== null && (nextRun === null || nextLook < nextRun)) {
    return { kind: 'idleNext', name: LOOK_AROUND, when: headerWhen(nextLook, now) }
  }
  if (!next) return { kind: 'idle' }
  return { kind: 'idleNext', name: next.name, when: headerWhen(nextRun!, now) }
}
