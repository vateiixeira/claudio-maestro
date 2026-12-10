import { SNOOZE_MAX_MS, SNOOZE_STEP_MS } from './itemSnooze'

// The times the snooze dialog offers: a day on the calendar and a quarter of an hour in it. Same rules as the Orca
// (`shared/bots/bot-item-snooze.ts`): nothing in the past (a time that has passed rolls to the next open one) and nothing
// more than 366 days ahead, which is what the backend accepts.

const STEP_MINUTES = SNOOZE_STEP_MS / 60_000

/** The time the picker starts on: nine in the morning. */
export const DEFAULT_SNOOZE_MINUTES = 9 * 60

/** `minutes` past local midnight of `day`'s date, in ms since the epoch. */
export function snoozeAt(day: Date, minutes: number): number {
  return new Date(day.getFullYear(), day.getMonth(), day.getDate(), 0, minutes).getTime()
}

/** The quarters of an hour on `day`, as minutes past midnight, that are still ahead of `now` and within the cap. A time a
 *  daylight saving gap skips has none. */
export function snoozeSlots(day: Date, now: number): number[] {
  const slots: number[] = []
  for (let minutes = 0; minutes < 24 * 60; minutes += STEP_MINUTES) {
    const until = snoozeAt(day, minutes)
    const wall = new Date(until)
    if (until > now && until <= now + SNOOZE_MAX_MS && wall.getHours() * 60 + wall.getMinutes() === minutes) {
      slots.push(minutes)
    }
  }
  return slots
}

/** `minutes` if that time is still open on `day`, else the next open one (or the last of the day); null when the day has none. */
export function snoozeSlotOn(day: Date, minutes: number, now: number): number | null {
  const slots = snoozeSlots(day, now)
  return slots.find((slot) => slot >= minutes) ?? slots.at(-1) ?? null
}

/** The first and the last day with an open time, at local midnight. */
export function snoozeDayRange(now: number): { first: Date; last: Date } {
  const first = new Date(now)
  first.setHours(0, 0, 0, 0)
  if (snoozeSlots(first, now).length === 0) first.setDate(first.getDate() + 1)
  const last = new Date(now + SNOOZE_MAX_MS)
  last.setHours(0, 0, 0, 0)
  return { first, last }
}
