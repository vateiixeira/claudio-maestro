const LONG = new Intl.DateTimeFormat('pt-BR', { weekday: 'long', day: 'numeric', month: 'long' })
const LONG_YEAR = new Intl.DateTimeFormat('pt-BR', { day: 'numeric', month: 'long', year: 'numeric' })
const TIME = new Intl.DateTimeFormat('pt-BR', { hour: '2-digit', minute: '2-digit' })
const TIME_SECONDS = new Intl.DateTimeFormat('pt-BR', { hour: '2-digit', minute: '2-digit', second: '2-digit' })

const dayOf = (date: Date) => new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime()

/** Whether two moments (Unix seconds) are on different days; unknown moments never are. */
export function isAnotherDay(before: number | null | undefined, at: number | null | undefined): boolean {
  if (at == null) return false
  return before == null || dayOf(new Date(before * 1000)) !== dayOf(new Date(at * 1000))
}

/** "Hoje", "Ontem", "Segunda-feira, 21 de dezembro" or, in another year, "21 de dezembro de 2025". */
export function dayLabel(seconds: number, now: Date = new Date()): string {
  const date = new Date(seconds * 1000)
  const days = Math.round((dayOf(now) - dayOf(date)) / 86_400_000)
  if (days === 0) return 'Hoje'
  if (days === 1) return 'Ontem'
  const text = (date.getFullYear() === now.getFullYear() ? LONG : LONG_YEAR).format(date)
  return text.charAt(0).toUpperCase() + text.slice(1)
}

export const clockTime = (seconds: number) => TIME.format(new Date(seconds * 1000))
export const clockTimeSeconds = (seconds: number) => TIME_SECONDS.format(new Date(seconds * 1000))
