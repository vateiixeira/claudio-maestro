import { fill } from './texts'
import { SNOOZE_IN_HOURS, SNOOZE_LATER, SNOOZE_MONDAY, SNOOZE_TOMORROW, SNOOZE_WEEK } from './textsItems'

// Snoozing an item: the person hides it until a time and it keeps its status. The presets resolve in the time zone of the
// device; the backend stores the instant. The rules are the Orca's (`shared/bots/bot-item-snooze.ts`), except that the
// "later today" after 17h counts three hours from now rounded up to the quarter of an hour.

/** The step of the times the person can pick. */
export const SNOOZE_STEP_MS = 15 * 60_000
/** The furthest a snooze may reach (the backend refuses more), so a typo does not hide an item for years. */
export const SNOOZE_MAX_MS = 366 * 86_400_000

export type SnoozePresetId = 'later' | 'tomorrow' | 'monday' | 'week'

export interface SnoozePreset {
  id: SnoozePresetId
  /** The wake time, in ms since the epoch. */
  at: number
  label: string
}

const MORNING_HOUR = 9
const EVENING_HOUR = 18
// From this hour on, 18h is too close to be "later": it becomes three hours from now.
const LATER_CUTOFF_HOUR = 17
const LATER_HOURS = 3

function atHour(day: Date, hour: number): number {
  const time = new Date(day)
  time.setHours(hour, 0, 0, 0)
  return time.getTime()
}

/**
 * The quick choices of the snooze menu, from `now` in local time: later today (18h; from 17h on, three hours from now in
 * steps of 15 minutes), tomorrow at 9h, the next Monday at 9h and a week from now at 9h. A choice that lands on the same
 * time as an earlier or a later one is left out: on a Sunday "Segunda" is "Amanhã", and on a Monday it is "Em uma semana".
 */
export function snoozePresets(now: Date): SnoozePreset[] {
  const later: SnoozePreset = now.getHours() < LATER_CUTOFF_HOUR
    ? { id: 'later', at: atHour(now, EVENING_HOUR), label: SNOOZE_LATER }
    : {
        id: 'later',
        at: Math.ceil((now.getTime() + LATER_HOURS * 3_600_000) / SNOOZE_STEP_MS) * SNOOZE_STEP_MS,
        label: fill(SNOOZE_IN_HOURS, { count: LATER_HOURS }),
      }
  const tomorrow = new Date(now)
  tomorrow.setDate(now.getDate() + 1)
  const monday = new Date(now)
  // The next Monday; on a Monday, the one a week away.
  monday.setDate(now.getDate() + ((8 - now.getDay()) % 7 || 7))
  const week = new Date(now)
  week.setDate(now.getDate() + 7)
  const tomorrowAt = atHour(tomorrow, MORNING_HOUR)
  const mondayAt = atHour(monday, MORNING_HOUR)
  const weekAt = atHour(week, MORNING_HOUR)
  const presets: SnoozePreset[] = [
    later,
    { id: 'tomorrow', at: tomorrowAt, label: SNOOZE_TOMORROW },
  ]
  if (mondayAt !== tomorrowAt && mondayAt !== weekAt) presets.push({ id: 'monday', at: mondayAt, label: SNOOZE_MONDAY })
  presets.push({ id: 'week', at: weekAt, label: SNOOZE_WEEK })
  return presets
}

const timeOnly = new Intl.DateTimeFormat('pt-BR', { hour: '2-digit', minute: '2-digit' })
const weekdayAndTime = new Intl.DateTimeFormat('pt-BR', { weekday: 'short', hour: '2-digit', minute: '2-digit' })
const dayAndTime = new Intl.DateTimeFormat('pt-BR', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })

/** How a wake time reads in rows and menus: "18:00" today, "sex., 09:00" within six days, else "17 de dez., 09:00". */
export function formatSnoozeTime(at: number, now: number): string {
  if (new Date(at).toDateString() === new Date(now).toDateString()) return timeOnly.format(at)
  return (at - now < 6 * 86_400_000 ? weekdayAndTime : dayAndTime).format(at)
}
