import { fill } from '../bots/texts'
import { NEXT_AT_ARIA, RAN_AT, RAN_YESTERDAY, WHEN_IN_MINUTES, WHEN_TODAY_AT, WHEN_TOMORROW_AT } from './texts'

// Times of the automations in 24 h (TX 1.1). The API gives milliseconds of wall clock; the day a time falls on is the one of the
// browser's zone, counted in calendar days (a day of daylight saving time has 23 or 25 hours).

const WEEKDAYS = ['dom', 'seg', 'ter', 'qua', 'qui', 'sex', 'sáb']
const MONTHS = ['jan', 'fev', 'mar', 'abr', 'mai', 'jun', 'jul', 'ago', 'set', 'out', 'nov', 'dez']
const MINUTE_MS = 60_000
const WEEK_DAYS = 6

const pad = (n: number) => String(n).padStart(2, '0')

/** The calendar day of a date as a number, the same for every hour of the day. */
function dayNumber(date: Date): number {
  return Math.floor(Date.UTC(date.getFullYear(), date.getMonth(), date.getDate()) / 86_400_000)
}

/** How many calendar days `ms` is from `now` (0 today, 1 tomorrow, negative before). */
export function dayDistance(ms: number, now: number): number {
  return dayNumber(new Date(ms)) - dayNumber(new Date(now))
}

/** `18:30`, `15h` on the hour; the seconds only when there are some (`17:30:05`). */
export function clockText(ms: number): string {
  const date = new Date(ms)
  const [hour, minute, second] = [date.getHours(), date.getMinutes(), date.getSeconds()]
  if (second !== 0) return `${pad(hour)}:${pad(minute)}:${pad(second)}`
  return minute === 0 ? `${pad(hour)}h` : `${pad(hour)}:${pad(minute)}`
}

/** A moment cut to its minute: the seconds are for a deadline (`formatWaitTime`), not for a line that says when something happened. */
export const toMinute = (ms: number): number => ms - (ms % MINUTE_MS)

/** `24 nov`. */
export const dayAndMonth = (date: Date) => `${date.getDate()} ${MONTHS[date.getMonth()]}`

/** The short time of the end of a row: `em 12 min`, `18:30`, `qui 03h`, `sex`, `24 nov`. */
export function upcomingShort(ms: number, now: number): string {
  const ahead = ms - now
  if (ahead > 0 && ahead < 60 * MINUTE_MS) {
    return fill(WHEN_IN_MINUTES, { n: Math.min(59, Math.max(1, Math.ceil(ahead / MINUTE_MS))) })
  }
  const date = new Date(ms)
  const days = dayDistance(ms, now)
  if (days === 0) return clockText(ms)
  if (days === 1) return `${WEEKDAYS[date.getDay()]} ${clockText(ms)}`
  if (days > 1 && days <= WEEK_DAYS) return WEEKDAYS[date.getDay()]!
  return dayAndMonth(date)
}

/** A time after tomorrow, or a deadline: `sex 17h` up to six days ahead, then `14 nov, 17h`. */
export function formatWaitTime(ms: number, now: number): string {
  const date = new Date(ms)
  const days = dayDistance(ms, now)
  if (days >= 0 && days <= WEEK_DAYS) return `${WEEKDAYS[date.getDay()]} ${clockText(ms)}`
  return `${dayAndMonth(date)}, ${clockText(ms)}`
}

/** The time in full, for a tooltip: `Hoje às 18:30`, `Amanhã às 03h`, then `formatWaitTime`. */
export function upcomingAt(ms: number, now: number): string {
  const days = dayDistance(ms, now)
  if (days === 0) return fill(WHEN_TODAY_AT, { time: clockText(ms) })
  if (days === 1) return fill(WHEN_TOMORROW_AT, { time: clockText(ms) })
  return formatWaitTime(ms, now)
}

/** `upcomingAt` in the middle of a sentence: `hoje às 18:30`. */
export function upcomingInline(ms: number, now: number): string {
  const text = upcomingAt(ms, now)
  return text.charAt(0).toLowerCase() + text.slice(1)
}

/** When the last run ran: `Rodou 09:15` today (to the minute), `Rodou ontem`, `Rodou 11 nov` before. */
export function ranText(ms: number, now: number): string {
  const days = dayDistance(ms, now)
  if (days === -1) return RAN_YESTERDAY
  if (days === 0) return fill(RAN_AT, { time: clockText(toMinute(ms)) })
  return fill(RAN_AT, { time: dayAndMonth(new Date(ms)) })
}

/** The accessible form of a next time: `próximo 18:30`. */
export function nextAtAria(ms: number, now: number): string {
  return fill(NEXT_AT_ARIA, { time: upcomingShort(ms, now) })
}
