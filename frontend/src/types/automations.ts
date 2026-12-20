// The automations as `/api/automations` answers (`automations/views.py`): camelCase, times in milliseconds of wall clock.

export type RunStatus =
  | 'pending'
  | 'dispatching'
  | 'dispatched'
  | 'completed'
  | 'skipped_precheck'
  | 'skipped_missed'
  | 'skipped_unavailable'
  | 'skipped_needs_interactive_auth'
  | 'dispatch_failed'

export type RunTrigger = 'scheduled' | 'manual' | 'event'

export interface GitHubRunPlace {
  kind: 'pr' | 'issue' | 'run'
  repo: string
  number: number
  url: string
}

/** One run of an automation (`run_view`). */
export interface AutomationRun {
  id: string
  automationId: string
  runNumber: number
  title: string | null
  scheduledFor: number | null
  status: RunStatus
  trigger: RunTrigger
  sessionId: string | null
  messageId: string | null
  outputSnapshot: string | null
  outputTruncated: boolean
  precheckResult: unknown
  error: string | null
  errorCode: string | null
  errorParams: Record<string, unknown> | null
  event: unknown
  place?: GitHubRunPlace | null
  occurrenceCount: number
  lastOccurrenceAt: number | null
  sentAgain: boolean
  startedAt: number | null
  dispatchedAt: number | null
  createdAt: number
}

/** Where a bot's automation runs and where its result goes (the `bot` of an automation). */
export interface BotTarget {
  botId: string
  runsIn: 'new' | 'chat'
  resultsTo: 'chat' | 'none'
  chat?: { sessionId: string; title?: string }
  letBotReact?: boolean
  agentSetup?: { model?: string; effort?: string }
}

/** An automation (`automation_view`). `lastRun` comes only with the list (`GET /api/automations`). */
export interface Automation {
  id: string
  name: string
  prompt: string
  precheck: unknown
  bot: BotTarget | null
  projectId: number | null
  workspacePath: string | null
  reuseSession: boolean
  model: string | null
  effort: string | null
  /** The event rules (`--on`); null when it starts only on its schedule. */
  on: unknown[] | null
  /** A wait: `{by?}` (the deadline in ms); null for any other automation. */
  once: { by?: number } | null
  /** The schedule as a sentence in Portuguese; null for an automation that only events or a wait start. */
  schedule: string | null
  rrule: string
  dtstart: number
  timezone: string
  timezoneExplicit: boolean
  enabled: boolean
  nextRunAt: number | null
  lastRunAt: number | null
  missedRunGraceMinutes: number
  cancelledWaitAt: number | null
  createdAt: number
  updatedAt: number
  lastRun?: AutomationRun | null
}

/** `GET /api/automations`. */
export interface AutomationList {
  automations: Automation[]
  /** The waits whose run has started: they go when it ends. */
  firedWaits: string[]
}

/** A page of the runs of an automation (`GET /api/automations/{id}/runs`). */
export interface RunsPage {
  runs: AutomationRun[]
  nextCursor: string | null
}

/** The bot target a save names (`bot` of the body): on an edit only the keys that change; `agentSetup: null` clears the agent. */
export interface BotInput {
  botId?: string
  runsIn?: 'new' | 'chat'
  resultsTo?: 'chat' | 'none'
  chat?: { sessionId: string } | null
  letBotReact?: boolean
  agentSetup?: { model?: string; effort?: string } | null
}

/** Body of `POST /api/automations` and `PATCH /api/automations/{id}`: the names of the runtime RPC (`automations/rpc.py`). */
export interface AutomationInput {
  name?: string
  prompt?: string
  precheck?: unknown
  bot?: BotInput | string
  /** A project automation: the registered project (`id:<n>`, `name:<name>`, a path) or one folder of it, a project or a worktree (`workspace`, absolute). One of the two. */
  repo?: string
  workspace?: string
  reuseSession?: boolean
  model?: string | null
  effort?: string | null
  on?: unknown[]
  once?: { by?: number }
  rrule?: string
  dtstart?: number
  timezone?: string
  timezoneExplicit?: boolean
  enabled?: boolean
  missedRunGraceMinutes?: number
}

/** What `POST /api/automations/runs/{id}/send-again` answers. */
export interface SendAgainResult {
  run_id: string
  session_id: string | null
  message_id: string | null
  queued: boolean
}
