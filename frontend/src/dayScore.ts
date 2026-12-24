import { isDiscarded } from './conversation/marks'
import { waitsForYou } from './conversation/needsYou'
import { isWorking } from './sessionState'
import type { Delivery, Session } from './types/api'

/**
 * The score of a day: one line per conversation that moved today, on a clock. Only what the app knows is drawn: when the
 * conversation was opened, its last activity, and when something was delivered. The line does not claim that the agent
 * worked the whole time.
 */
export interface ScoreLine {
  session: Session
  /** Where the line starts; null when the conversation comes from before today (it enters from the left edge). */
  from: number | null
  /** Its last activity, or now while it runs. */
  to: number
  /** The hours of what it delivered today. */
  notes: number[]
  kind: 'needs-you' | 'working' | 'rest'
}

export interface DayScore {
  lines: ScoreLine[]
  start: number
  end: number
  /** The hours written on the clock. */
  ticks: number[]
}

const HOUR = 3600
const STEPS = [0.25, 0.5, 1, 2, 3, 4, 6].map((h) => h * HOUR)
const MAX_TICKS = 8

export function dayStart(now: number): number {
  const d = new Date(now * 1000)
  d.setHours(0, 0, 0, 0)
  return Math.floor(d.getTime() / 1000)
}

const RANK = { 'needs-you': 0, working: 1, rest: 2 }

export function dayScore(sessions: Session[], deliveries: Pick<Delivery, 'session_id' | 'finished_at'>[], now: number): DayScore {
  const midnight = dayStart(now)
  const notes = new Map<string, number[]>()
  for (const d of deliveries) {
    if (!d.session_id || d.finished_at < midnight) continue
    notes.set(d.session_id, [...(notes.get(d.session_id) ?? []), d.finished_at].sort((a, b) => a - b))
  }
  const lines: ScoreLine[] = sessions
    .filter((s) => !isDiscarded(s) && (s.last_activity_at >= midnight || isWorking(s) || notes.has(s.session_id)))
    .map((session) => {
      const working = isWorking(session)
      const own = notes.get(session.session_id) ?? []
      return {
        session,
        from: session.created_at >= midnight ? session.created_at : null,
        to: Math.min(now, working ? now : Math.max(session.last_activity_at, own.at(-1) ?? 0)),
        notes: own,
        kind: waitsForYou(session) ? 'needs-you' as const : working ? 'working' as const : 'rest' as const,
      }
    })
    .sort((a, b) => RANK[a.kind] - RANK[b.kind] || b.to - a.to)
  const earliest = Math.min(now, ...lines.flatMap((l) => [l.from ?? l.to, ...l.notes]))
  // At least an hour of clock, so a day that has just begun is not one point.
  const from = Math.max(midnight, Math.min(earliest, now - HOUR))
  const step = STEPS.find((s) => (now - from) / s <= MAX_TICKS) ?? STEPS.at(-1)!
  const start = midnight + Math.floor((from - midnight) / step) * step
  const ticks: number[] = []
  for (let t = start; t <= now; t += step) ticks.push(t)
  return { lines, start, end: now, ticks }
}

/** Place of a moment on the clock, from 0 to 100. */
export function placeOf(score: Pick<DayScore, 'start' | 'end'>, at: number): number {
  const span = Math.max(1, score.end - score.start)
  return Math.min(100, Math.max(0, ((at - score.start) / span) * 100))
}

/** What an hour ("12:00") or "agora" takes on the clock, and the least between two of them, in px. */
export const LABEL_WIDTH = 36
export const LABEL_GAP = 8

/** The hours a clock of `width` px has room to write: every hour, every other one, every fourth... and none under "agora". */
export function hoursThatFit(score: Pick<DayScore, 'start' | 'end' | 'ticks'>, width: number): number[] {
  // The first hour begins at the left edge; the others are centered on their mark.
  const left = (t: number) => (t > score.start ? (placeOf(score, t) / 100) * width - LABEL_WIDTH / 2 : 0)
  const free = score.ticks.filter((t) => left(t) + LABEL_WIDTH + LABEL_GAP <= width - LABEL_WIDTH)
  for (let every = 1; every < free.length; every *= 2) {
    const shown = free.filter((_, i) => i % every === 0)
    if (shown.every((t, i) => i === 0 || left(t) >= left(shown[i - 1]!) + LABEL_WIDTH + LABEL_GAP)) return shown
  }
  return free.slice(0, 1)
}
