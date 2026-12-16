import type { RouteLocationRaw } from 'vue-router'
import { botRoute } from '../../../bots/routes'
import { clockText, dayDistance, formatWaitTime, toMinute } from '../../../automations/when'
import { fill } from '../../../bots/texts'
import { RUN_TITLE } from '../../../automations/textsRuns'
import type { Automation, AutomationRun, RunStatus } from '../../../types/automations'

// The words of the history and of the page of a run that come from the data of a run. Pure.

/** A run that starts this much later than it was due says so (the same limit as the run line of the chat). */
export const LATE_MS = 60_000
/** The statuses a run can be tried again from: it never started. */
const RERUN_STATUSES: ReadonlySet<RunStatus> = new Set(['dispatch_failed', 'skipped_unavailable', 'skipped_needs_interactive_auth'])
/** The lines of the output of a precheck that the page keeps (the end of it is what says why it failed). */
const PRECHECK_TAIL_LINES = 20

export const canRerun = (run: AutomationRun): boolean => RERUN_STATUSES.has(run.status)

/** The time a run was due, or the first one it has. */
export const runMoment = (run: AutomationRun): number => run.scheduledFor ?? run.startedAt ?? run.createdAt

/** `09:30` today, `qui 17h` within the next days, `14 nov, 17h` before; to the minute (a run carries its seconds). */
export function runTime(ms: number, now: number): string {
  const minute = toMinute(ms)
  return dayDistance(minute, now) === 0 ? clockText(minute) : formatWaitTime(minute, now)
}

/** `Run #3`, or the time the run was due when it has no number. */
export function runTitle(run: AutomationRun, now: number): string {
  return run.runNumber > 0 ? fill(RUN_TITLE, { number: run.runNumber }) : runTime(runMoment(run), now)
}

/** The run started more than `LATE_MS` after it was due. */
export const startedLate = (run: AutomationRun): boolean =>
  run.startedAt !== null && run.scheduledFor !== null && run.startedAt - run.scheduledFor > LATE_MS

export interface PrecheckFacts {
  exitCode: number | null
  error: string | null
  /** The end of what the command wrote (standard output, then errors); empty when it wrote nothing. */
  tail: string
}

/** What the precheck of a run left (`precheck.py`: `exitCode`, `error`, `stdout`, `stderr`); null when the run has none. */
export function precheckFacts(result: unknown): PrecheckFacts | null {
  if (result === null || typeof result !== 'object') return null
  const found = result as { exitCode?: unknown; error?: unknown; stdout?: unknown; stderr?: unknown }
  const text = (value: unknown) => (typeof value === 'string' ? value.trimEnd() : '')
  const lines = [text(found.stdout), text(found.stderr)].filter(Boolean).join('\n').split('\n')
  return {
    exitCode: typeof found.exitCode === 'number' ? found.exitCode : null,
    error: typeof found.error === 'string' && found.error !== '' ? found.error : null,
    tail: lines.slice(-PRECHECK_TAIL_LINES).join('\n').trim(),
  }
}

/** Where "Ver conversa" goes: the page of the bot with the chat open, or the session of the project. */
export function conversationRoute(run: AutomationRun, automation: Automation | undefined): RouteLocationRaw | null {
  if (run.sessionId === null) return null
  if (automation?.bot) return botRoute(automation.bot.botId, run.sessionId)
  return { name: 'session', params: { id: run.sessionId } }
}
