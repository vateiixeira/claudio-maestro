import type { Automation } from '../types/automations'

// The grouping, the filters and the search of the automations list (RA U 6.1). Pure: the screen holds the state.

/** A search above this many characters does not filter; the screen says so. */
export const MAX_QUERY_LENGTH = 200

export type StateFilter = 'enabled' | 'paused'
export type LastRunFilter = 'failed' | 'succeeded' | 'never'
/** What the last run of an automation is, for the filter: `other` is a run that is on its way or was skipped. */
export type LastRunKind = LastRunFilter | 'other'

export interface AutomationFilters {
  query: string
  state: StateFilter | null
  lastRun: LastRunFilter | null
  /** Only the automations of this bot. */
  bot: string | null
  /** The name of the bot or the project an automation runs on, searched along with the name and the prompt. */
  targetName?: (automation: Automation) => string
}

export interface AutomationGroups {
  needsAttention: Automation[]
  active: Automation[]
  paused: Automation[]
}

export function queryTooLong(query: string): boolean {
  return query.length > MAX_QUERY_LENGTH
}

export function lastRunKind(automation: Automation): LastRunKind {
  const status = automation.lastRun?.status
  if (!status) return 'never'
  if (status === 'dispatch_failed') return 'failed'
  return status === 'completed' ? 'succeeded' : 'other'
}

/** Lower case with no accents, so "diario" finds "Diário". */
function plain(text: string): string {
  return text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase()
}

export function filterAutomations(list: Automation[], filters: AutomationFilters): Automation[] {
  const query = queryTooLong(filters.query) ? '' : plain(filters.query.trim())
  return list.filter((automation) => {
    if (filters.state === 'enabled' && !automation.enabled) return false
    if (filters.state === 'paused' && automation.enabled) return false
    if (filters.lastRun && lastRunKind(automation) !== filters.lastRun) return false
    if (filters.bot && automation.bot?.botId !== filters.bot) return false
    if (!query) return true
    const target = filters.targetName?.(automation) ?? ''
    return plain(`${automation.name}\n${target}\n${automation.prompt}`).includes(query)
  })
}

const byName = (a: Automation, b: Automation) =>
  a.name.localeCompare(b.name, 'pt-BR', { sensitivity: 'base' }) || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0)

/** The soonest next run first; the ones with none last. */
function byNextRun(a: Automation, b: Automation): number {
  if (a.nextRunAt === b.nextRunAt) return byName(a, b)
  if (a.nextRunAt === null) return 1
  if (b.nextRunAt === null) return -1
  return a.nextRunAt - b.nextRunAt || byName(a, b)
}

/** The three groups of the list: the last run failed (even if paused), then on, then paused. */
export function groupAutomations(list: Automation[]): AutomationGroups {
  const needsAttention: Automation[] = []
  const active: Automation[] = []
  const paused: Automation[] = []
  for (const automation of list) {
    if (lastRunKind(automation) === 'failed') needsAttention.push(automation)
    else if (automation.enabled) active.push(automation)
    else paused.push(automation)
  }
  return { needsAttention: needsAttention.sort(byName), active: active.sort(byNextRun), paused: paused.sort(byName) }
}
