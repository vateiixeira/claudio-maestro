// The schedule of an automation as the editor edits it, and its two readings: the rule the backend stores (`scheduleToRule`, `ruleToSchedule`).
// The RRULEs are the ones of `automations/schedule.py:preset_rrule`; a cron goes as it is. The last word on a rule is the backend's.

/** `custom` is a saved rule the editor cannot draw (an RRULE out of the presets): it is shown as it is and kept unless the person picks another cadence. */
export type Cadence = 'hourly' | 'daily' | 'weekdays' | 'weekly' | 'cron' | 'custom' | 'none'

export interface EditorSchedule {
  cadence: Cadence
  /** 0..59, for `hourly`. */
  minute: number
  /** `HH:MM`, for `daily`, `weekdays` and `weekly`. */
  time: string
  /** 0..6, Sunday first, for `weekly`. */
  day: number
  /** The text of a `cron` cadence, or the saved rule of a `custom` one. */
  cron: string
}

const DAY_CODES = ['SU', 'MO', 'TU', 'WE', 'TH', 'FR', 'SA']
const WEEKDAY_CODES = 'MO,TU,WE,TH,FR'

export const DEFAULT_TIME = '09:00'
export const DEFAULT_DAY = 1

export function defaultSchedule(cadence: Cadence = 'daily'): EditorSchedule {
  return { cadence, minute: 0, time: DEFAULT_TIME, day: DEFAULT_DAY, cron: '' }
}

function clock(hour: number, minute: number): string {
  return `${String(hour).padStart(2, '0')}:${String(minute).padStart(2, '0')}`
}

/** `HH:MM` as hour and minute; a time that is not one reads as the default. */
function parts(time: string): { hour: number; minute: number } {
  const found = /^(\d{1,2}):(\d{2})$/.exec(time)
  const hour = found ? Number(found[1]) : NaN
  const minute = found ? Number(found[2]) : NaN
  if (!(hour >= 0 && hour <= 23 && minute >= 0 && minute <= 59)) return { hour: 9, minute: 0 }
  return { hour, minute }
}

/** The rule to save. `none` (it runs only on events) is the empty rule. */
export function scheduleToRule(schedule: EditorSchedule): string {
  const { hour, minute } = parts(schedule.time)
  switch (schedule.cadence) {
    case 'hourly': return `FREQ=HOURLY;BYMINUTE=${schedule.minute}`
    case 'daily': return `FREQ=DAILY;BYHOUR=${hour};BYMINUTE=${minute}`
    case 'weekdays': return `FREQ=WEEKLY;BYDAY=${WEEKDAY_CODES};BYHOUR=${hour};BYMINUTE=${minute}`
    case 'weekly': return `FREQ=WEEKLY;BYDAY=${DAY_CODES[schedule.day] ?? DAY_CODES[DEFAULT_DAY]};BYHOUR=${hour};BYMINUTE=${minute}`
    case 'cron':
    case 'custom': return schedule.cron.trim()
    case 'none': return ''
  }
}

/** Whole number in a range, as the digits of a rule write it; anything else is null. */
function integer(text: string | undefined, min: number, max: number): number | null {
  if (text === undefined || !/^\d{1,2}$/.test(text)) return null
  const value = Number(text)
  return value >= min && value <= max ? value : null
}

/** `BYDAY` of Monday to Friday, in any order. */
function isWeekdays(days: string | undefined): boolean {
  const codes = (days ?? '').split(',')
  return codes.length === 5 && new Set(codes).size === 5 && codes.every((code) => WEEKDAY_CODES.split(',').includes(code))
}

function fromRrule(rule: string): EditorSchedule | null {
  const found = new Map<string, string>()
  for (const part of rule.split(';')) {
    const [key, value, ...rest] = part.split('=')
    if (!key || value === undefined || rest.length > 0 || found.has(key)) return null
    found.set(key, value)
  }
  const minute = integer(found.get('BYMINUTE'), 0, 59)
  const freq = found.get('FREQ')
  if (minute === null) return null
  const keys = (...names: string[]) => found.size === names.length && names.every((name) => found.has(name))
  if (freq === 'HOURLY' && keys('FREQ', 'BYMINUTE')) return { ...defaultSchedule('hourly'), minute }
  const hour = integer(found.get('BYHOUR'), 0, 23)
  if (hour === null) return null
  const time = clock(hour, minute)
  if (freq === 'DAILY' && keys('FREQ', 'BYHOUR', 'BYMINUTE')) return { ...defaultSchedule('daily'), time }
  if (freq === 'WEEKLY' && keys('FREQ', 'BYDAY', 'BYHOUR', 'BYMINUTE')) {
    const days = found.get('BYDAY')
    if (isWeekdays(days)) return { ...defaultSchedule('weekdays'), time }
    const day = DAY_CODES.indexOf(days ?? '')
    if (day >= 0) return { ...defaultSchedule('weekly'), time, day }
  }
  return null
}

/** The cron forms of the presets: `m * * * *`, `m h * * *`, `m h * * 1-5` and `m h * * d`. */
function fromCron(rule: string): EditorSchedule | null {
  const fields = rule.trim().split(/\s+/)
  if (fields.length !== 5 || fields[2] !== '*' || fields[3] !== '*') return null
  const [minuteText, hourText, , , weekday] = fields
  const minute = integer(minuteText, 0, 59)
  if (minute === null) return null
  if (hourText === '*') return weekday === '*' ? { ...defaultSchedule('hourly'), minute } : null
  const hour = integer(hourText, 0, 23)
  if (hour === null) return null
  const time = clock(hour, minute)
  if (weekday === '*') return { ...defaultSchedule('daily'), time }
  if (weekday === '1-5') return { ...defaultSchedule('weekdays'), time }
  const day = integer(weekday, 0, 6)
  return day === null ? null : { ...defaultSchedule('weekly'), time, day }
}

/** What the editor shows for a saved rule: a preset when the rule is one (as an RRULE or as the equal cron), `custom` for an RRULE
 * out of the presets, else the cron text. */
export function ruleToSchedule(rule: string): EditorSchedule {
  if (rule.trim() === '') return defaultSchedule('none')
  const preset = fromRrule(rule) ?? fromCron(rule)
  if (preset) return preset
  return { ...defaultSchedule(rule.includes('=') ? 'custom' : 'cron'), cron: rule }
}

/** Whether two schedules write the same rule (a field the cadence does not use does not count). */
export function sameSchedule(a: EditorSchedule, b: EditorSchedule): boolean {
  return scheduleToRule(a) === scheduleToRule(b)
}

/** The local check of a cron: five fields apart by spaces. Whether they mean something is the backend's to say. */
export function cronState(cron: string): 'empty' | 'invalid' | 'ok' {
  const text = cron.trim()
  if (text === '') return 'empty'
  return text.split(/\s+/).length === 5 ? 'ok' : 'invalid'
}

/** `às 9h`, `às 08:30`: the hour as a person says it. */
function atTime(time: string): string {
  const { hour, minute } = parts(time)
  return minute === 0 ? `às ${hour}h` : `às ${clock(hour, minute)}`
}

const WEEKDAY_SENTENCES = ['Todo domingo', 'Toda segunda', 'Toda terça', 'Toda quarta', 'Toda quinta', 'Toda sexta', 'Todo sábado']

/** The schedule as a sentence ("Todo dia às 9h"), for the presets; null for any other rule (the backend writes that one). */
export function scheduleText(schedule: EditorSchedule): string | null {
  switch (schedule.cadence) {
    case 'hourly': return schedule.minute === 0 ? 'A cada hora' : `A cada hora, no minuto ${schedule.minute}`
    case 'daily': return `Todo dia ${atTime(schedule.time)}`
    case 'weekdays': return `Dias úteis ${atTime(schedule.time)}`
    case 'weekly': return `${WEEKDAY_SENTENCES[schedule.day] ?? WEEKDAY_SENTENCES[DEFAULT_DAY]} ${atTime(schedule.time)}`
    default: return null
  }
}

/** When a preset would run next, in the time zone of this browser; null for what only the backend can tell (a cron, an event). */
export function nextOccurrence(schedule: EditorSchedule, now: number): number | null {
  const next = new Date(now)
  next.setSeconds(0, 0)
  if (schedule.cadence === 'hourly') {
    next.setMinutes(schedule.minute)
    if (next.getTime() <= now) next.setHours(next.getHours() + 1)
    return next.getTime()
  }
  const { hour, minute } = parts(schedule.time)
  const runsOn = (day: number) => {
    if (schedule.cadence === 'daily') return true
    if (schedule.cadence === 'weekdays') return day >= 1 && day <= 5
    return schedule.cadence === 'weekly' && day === schedule.day
  }
  next.setHours(hour, minute)
  for (let i = 0; i <= 7; i++) {
    if (next.getTime() > now && runsOn(next.getDay())) return next.getTime()
    next.setDate(next.getDate() + 1)
    next.setHours(hour, minute)
  }
  return null
}
