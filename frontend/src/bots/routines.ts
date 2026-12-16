import { clockText, dayAndMonth, dayDistance, toMinute } from '../automations/when'
import type { LookAround, TidyEvery, TidySummary, TidyUpView, UpNext, UpNextState } from '../types/botRoutines'
import { fill } from './texts'
import {
  EVERY_TEXT, EVERY_WEEKDAYS, LOOK_EVERY_SHORT, LOOKED_AT, LOOKED_ON, LOOKED_YESTERDAY, ROUTINE_OFF, TIDY_LAST_SUFFIX, TIDY_LINE_NIGHT,
  TIDY_LINE_WEEK, TIDY_WHEN_TODAY, TIDY_WHEN_YESTERDAY,
} from './textsRoutines'
import { LOOK_LINE } from './textsRoutineSettings'

// What the screens of the routines of a bot (Look around and the memory tidy-up) say and the states their rows take. Functions
// that only read: the moment (`now`) comes from the caller, which asks for it again when the minute changes.

/** The steps of a look the Suggestions show before "mais". */
export const LOOK_STEPS_SHOWN = 8

export type RoutineRowState = 'paused' | 'running' | 'failed'

/** How often the bot looks: `dias úteis, das 8h às 20h, a cada 4 horas` (RA K 9.4). */
export function everyText(look: LookAround): string {
  const schedule = EVERY_TEXT[look.every]
  return look.weekdaysOnly ? fill(EVERY_WEEKDAYS, { schedule }) : schedule
}

/** When it last looked: `Olhou 08:30` today, `Olhou ontem 17:15`, `Olhou 24 nov` before. */
export function lookedText(ms: number, now: number): string {
  const days = dayDistance(ms, now)
  if (days === -1) return fill(LOOKED_YESTERDAY, { time: clockText(toMinute(ms)) })
  if (days >= 0) return fill(LOOKED_AT, { time: clockText(toMinute(ms)) })
  return fill(LOOKED_ON, { date: dayAndMonth(new Date(ms)) })
}

/** The fact of the row of the tidy-up and the line of its settings, without the last tidy-up. */
export function tidyRowFact(every: TidyEvery): string {
  return every === 'week' ? TIDY_LINE_WEEK : TIDY_LINE_NIGHT
}

/** The tidy-up in one line: `Desligado`, or when it runs followed by ` · última arrumação ontem`. */
export function tidyLine(view: TidyUpView, now: number): string {
  if (!view.setting.on) return ROUTINE_OFF
  const fact = tidyRowFact(view.setting.every)
  if (!view.last) return fact
  const days = dayDistance(view.last.at, now)
  const when = days === -1 ? TIDY_WHEN_YESTERDAY : days >= 0 ? TIDY_WHEN_TODAY : dayAndMonth(new Date(view.last.at))
  return fact + fill(TIDY_LAST_SUFFIX, { when })
}

/** The row of the Look around: off (and not running), running, or the last look did not finish. `upNext` is null while it is off. */
export function lookRowState(look: LookAround, upNext: UpNext | null): RoutineRowState | null {
  const running = upNext?.state.running === true
  if (!look.on && !running) return 'paused'
  if (running) return 'running'
  return upNext?.state.error ? 'failed' : null
}

/** The row of the tidy-up, by the same rule. */
export function tidyRowState(view: TidyUpView): RoutineRowState | null {
  if (!view.setting.on && !view.running) return 'paused'
  if (view.running) return 'running'
  return view.error ? 'failed' : null
}

/** A duration in minutes for a line (`levou 3 min`): rounded, and never less than 1. */
export function minutesOf(ms: number): number {
  return Math.max(1, Math.round(ms / 60_000))
}

/** The Look around in one line (the settings): `Desligado`, or the short label followed by ` · olhou 08:30` once it has looked. */
export function lookLine(look: LookAround, state: UpNextState | null | undefined, now: number): string {
  if (!look.on) return ROUTINE_OFF
  const every = LOOK_EVERY_SHORT[look.every]
  if (state?.lastLookedAt === undefined) return every
  return fill(LOOK_LINE, { every, when: lookedText(state.lastLookedAt, now).replace(/^Olhou /, '') })
}

/** How many changes a tidy-up made: what it learned, replaced, merged, filed and moved. */
export function tidyChanges(summary: TidySummary): number {
  return summary.learned.length + summary.replaced.length + summary.merged + summary.moved
    + summary.filed.reduce((total, entry) => total + entry.count, 0)
}
