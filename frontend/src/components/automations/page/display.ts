import type { Automation } from '../../../types/automations'
import { fill } from '../../../bots/texts'
import { formatActivity } from '../../../format'
import { formatWaitTime, upcomingAt } from '../../../automations/when'
import { isWait } from '../../../automations/rows'
import { BOT_TARGET, DELETED_BOT, PAUSED, RUN_STATUS, RUNS_ON_EVENTS, WAIT_NO_DEADLINE, WAIT_UNTIL } from '../../../automations/texts'
import { DETAIL_GRACE_HOUR, DETAIL_GRACE_HOURS, DETAIL_GRACE_MINUTES, DETAIL_GRACE_NONE, DETAIL_PRECHECK_NONE, DETAIL_PRECHECK_ON, LAST_RUN_DONE, LAST_RUN_FAILED } from '../../../automations/textsPage'

// The words of the list and the detail that come from the data of an automation. Pure.

const NONE = '—'
/** The precheck times out after this many seconds when the automation does not say (`precheck.DEFAULT_TIMEOUT_S`). */
const DEFAULT_PRECHECK_TIMEOUT_S = 60

function waitLine(automation: Automation, now: number): string {
  const by = automation.once?.by
  return by == null ? WAIT_NO_DEADLINE : fill(WAIT_UNTIL, { time: formatWaitTime(by, now) })
}

/** The line of the schedule: its sentence, `Roda em eventos` or the deadline of a wait. */
export function scheduleLine(automation: Automation, now: number): string {
  if (automation.schedule) return automation.schedule
  return isWait(automation) ? waitLine(automation, now) : RUNS_ON_EVENTS
}

/** The "Próximo run" cell: `Pausada`, the time, `Roda em eventos` (or the deadline of a wait) or a dash. */
export function nextRunText(automation: Automation, now: number): string {
  if (!automation.enabled) return PAUSED
  if (automation.schedule === null) return scheduleLine(automation, now)
  return automation.nextRunAt === null ? NONE : upcomingAt(automation.nextRunAt, now)
}

export interface TargetNames {
  bot: (id: string) => string | undefined
  project: (id: number) => string | undefined
}

/** What the automation runs on: `Bot · <name>`, `Bot apagado`, the name of the project or its folder. */
export function targetLabel(automation: Automation, names: TargetNames): string {
  if (automation.bot) {
    const name = names.bot(automation.bot.botId)
    return name === undefined ? DELETED_BOT : fill(BOT_TARGET, { name })
  }
  const project = automation.projectId === null ? undefined : names.project(automation.projectId)
  return project ?? automation.workspacePath ?? NONE
}

/** The tolerance for a missed run, in words. */
export function graceText(minutes: number): string {
  if (minutes <= 0) return DETAIL_GRACE_NONE
  if (minutes === 60) return DETAIL_GRACE_HOUR
  if (minutes % 60 === 0) return fill(DETAIL_GRACE_HOURS, { count: minutes / 60 })
  return fill(DETAIL_GRACE_MINUTES, { count: minutes })
}

function timeoutText(seconds: number): string {
  return seconds >= 60 && seconds % 60 === 0 ? `${seconds / 60} min` : `${seconds} s`
}

/** The precheck of the automation: `Nenhum`, or `Ligado, 30 s`. */
export function precheckText(precheck: unknown): string {
  const found = precheck as { command?: unknown; timeoutSeconds?: unknown } | null
  if (!found || typeof found.command !== 'string' || !found.command.trim()) return DETAIL_PRECHECK_NONE
  const seconds = typeof found.timeoutSeconds === 'number' ? found.timeoutSeconds : DEFAULT_PRECHECK_TIMEOUT_S
  return fill(DETAIL_PRECHECK_ON, { timeout: timeoutText(seconds) })
}

/** The "Último run" cell: `Concluído há 2 h`, `Falhou ontem`; another status (queued, skipped) says its own name; a dash for none. */
export function lastRunText(automation: Automation, now: number): string {
  const run = automation.lastRun
  if (!run) return NONE
  const relative = formatActivity((run.startedAt ?? run.createdAt) / 1000, new Date(now))
  if (run.status === 'dispatch_failed') return fill(LAST_RUN_FAILED, { relative })
  if (run.status === 'completed') return fill(LAST_RUN_DONE, { relative })
  return `${RUN_STATUS[run.status]} ${relative}`
}
