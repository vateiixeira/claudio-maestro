// Mirrors the backend contract (backend/claudio_maestro/api). Timestamps are Unix seconds.

import type { LookAround, LookAroundPatch, TidyUpPatch, TidyUpSetting } from './botRoutines'
import type { PermissionPrompt } from './conversation'

export interface Project {
  id: number
  name: string
  path: string
  color: string
  position: number
  created_at: number
  available: boolean
  /** Sessions stopped for more than 3 days, left out of the menu. */
  hidden_sessions: number
  /** "scratch" is the built-in "Sem projeto" (conversations outside any project). */
  kind: 'regular' | 'scratch'
}

export interface ProjectCreate {
  name: string
  path: string
  color: string
}

export interface ProjectUpdate {
  name?: string
  color?: string
  position?: number
}

export interface DirEntry {
  name: string
  path: string
  git: boolean
  /** Branch name, short hash with a detached HEAD, or null. */
  branch?: string | null
  /** True when HEAD is detached; `branch` then holds the short hash. */
  detached?: boolean
}

/** A repository found under a folder (`GET /api/fs/repos`), same discovery as a project. */
export interface FoundRepo {
  name: string
  /** Relative to the folder; "." when the folder itself is the repository. */
  rel_path: string
  path: string
  branch: string | null
  detached: boolean
}

export interface FoundRepos {
  repos: FoundRepo[]
  /** More repositories than the limit (50); only the first ones are tracked. */
  limit_reached: boolean
}

export interface DirListing {
  path: string
  parent: string | null
  entries: DirEntry[]
}

export type SessionState =
  | 'closed'
  | 'connecting'
  | 'running'
  | 'awaiting_decision'
  | 'idle'
  | 'error'

/** What the user plans to do with a session. */
export type SessionMark = 'on_hold' | 'blocked' | 'review' | 'discarded'

/** One piece of a search snippet; `hit` marks the text that matched. */
export interface SearchMatchPart {
  text: string
  hit: boolean
}

/** Where the term was found inside the conversation: the snippet and when the message was written. */
export interface SearchMatch {
  parts: SearchMatchPart[]
  at: number | null
}

/** The run of an automation that opened a conversation. */
export interface SessionAutomationRun {
  automation_id: string
  run_id: string
  run_number: number
}

export interface Session {
  session_id: string
  project_id: number
  cwd: string
  title: string
  created_at: number
  last_activity_at: number
  state: SessionState
  error: string | null
  last_seen_at: number | null
  finished: boolean
  seq: number
  display_state: DisplayState
  unread: boolean
  awaiting_decision: boolean
  /** The run of an automation that opened this conversation; null (or absent) for any other. */
  automation_run?: SessionAutomationRun | null
  summary?: string | null
  first_prompt?: string | null
  model?: string | null
  model_resolved?: string | null
  model_switch?: ModelSwitch | null
  effort?: Effort | null
  permission_mode?: PermissionMode | null
  effort_pending?: boolean
  remote_control?: boolean
  remote_control_state?: RemoteControlState
  remote_control_url?: string | null
  remote_control_error?: string | null
  /** Context window use, updated at the end of each turn. */
  context?: ContextUsage | null
  /** Oldest tool permission request waiting (questions and plans are null). */
  pending_permission?: PendingPermission | null
  /** When the user finished the session (seconds); null when open or finished by inactivity. */
  finished_at?: number | null
  /** Last tool of the main conversation ("Edit sessions.py"); null after a backend restart. */
  last_action?: string | null
  /** A turn was running when the app restarted and its process did not survive. */
  interrupted?: boolean
  /** Kind of the oldest pending prompt. */
  pending_kind?: 'tool' | 'question' | 'plan' | null
  /** Progress of the plan file linked to the session; null when there is none. */
  plan?: PlanSummary | null
  /** True when the app has no client for the conversation but the CLI is mid-turn (subagents included). */
  cli_running?: boolean
  /** True when the app's client still runs a subagent or a Bash command (in the background) after the main turn ended. */
  subagents_running?: boolean
  /** `look` or `tidy` for the conversation of a Look around or a tidy-up of a bot: hidden from every list (the store ignores it). */
  background?: 'look' | 'tidy' | null
  /** Group of related sessions in the project; null (or absent) when loose. */
  group_id?: number | null
  /** Linked git worktree the session works in; null outside worktrees. */
  worktree_name?: string | null
  worktree_path?: string | null
  /** Newest git branch recorded in the session's transcript. */
  git_branch?: string | null
  /** Short sentence of the digest agent's summary; null before the first reading. */
  digest_short?: string | null
  /** The digest agent marked the linked plan as completed. */
  plan_done?: boolean
  /** Closure check verdict; null when never checked or stale. */
  closure_verdict?: ClosureVerdict | null
  /** What the user plans to do with the session; null when unmarked. */
  mark?: SessionMark | null
  /** Short note of a blocked session. */
  mark_note?: string | null
  /** When a session on hold wakes up (seconds); null without a date. */
  mark_until?: number | null
  /** Pinned above the others. */
  priority?: boolean
  /** Ids of the labels applied (`GET /api/labels`), ordered by id. */
  label_ids?: number[]
  /** Crons of the session (CronCreate, ScheduleWakeup, /loop) from the CLI's last Stop hook; null when not known. */
  crons?: SessionCron[] | null
  /** A cron was created after that hook: there is one, not yet listed. */
  cron_hint?: boolean
  /** The last turn ended with an error or an interruption. */
  last_turn_failed?: boolean
  /** What still runs after the main turn, oldest first (up to 5). */
  background_items?: BackgroundItem[]
  /** A foreground tool without a result for 10 min or more in the open turn. */
  long_tool?: { label: string; since: number } | null
  /** Epoch seconds of the last message when the model went quiet for 5 min after its tools answered. */
  stalled_since?: number | null
  /** What the conversation is in the orchestration; null when it takes no part in it. */
  orchestration_role?: 'worker' | 'coordinator' | null
  /** Agent provider, absent in old Claude records. */
  provider?: AgentProvider
  /** Native conversation identifier used by `codex resume`. */
  codex_thread_id?: string | null
  /** The bot the conversation belongs to; null (or absent) for a conversation that is no bot's. */
  bot?: SessionBot | null
  /** The bot a worker acts for (a worker the bot started); null for any other conversation, and never set together with `bot`. */
  acting_for_bot?: SessionActingBot | null
}

/** The bot of a conversation, as `session.bot` carries it (`SessionBotOut`). `home` is whether it is the Home Chat. */
export interface SessionBot {
  id: string
  name: string
  mascot: string
  color: string
  home: boolean
  /** The bot is still in its first run (the setup the kickoff starts). */
  first_run?: boolean
  paused?: boolean
  notifications?: BotNotifications
  /** The chat is closed (an earlier Home Chat, a side chat that ended or was discarded): it takes no message. */
  closed?: boolean
}

/** The bot a worker conversation acts for (`session.acting_for_bot`): enough to filter its notifications by the bot's switches. */
export interface SessionActingBot {
  id: string
  name: string
  mascot: string
  color: string
  notifications?: BotNotifications
}

/** A session found by the search; `match` is present when the term is in the text of its messages. */
export type SearchResult = Session & { match?: SearchMatch | null }

/** Group of related sessions inside a project (`GET /api/groups`). Only the app knows it. */
export interface SessionGroup {
  id: number
  project_id: number
  name: string
  created_at: number
}

/** Global label: slug + hex color (`GET /api/labels`). */
export interface Label {
  id: number
  slug: string
  color: string
  created_at: number
}

export interface PlanCurrent { number: number; title: string }
export interface PlanSummary { path: string; title: string; total: number; done: number; current: PlanCurrent | null }
export interface PlanTask { number: number; title: string; done: boolean }
export interface FileEntry { path: string; relative: string; type: 'file' | 'directory' }
/** Where a path that did not open is (`GET /api/sessions/{id}/locate`). `total` counts what was left out of the lists. */
export interface FileLocation {
  kind: 'file' | 'directory' | 'missing' | 'outside'
  path: string | null
  entries: FileEntry[]
  candidates: FileEntry[]
  total: number
}

/** A markdown file read for the reader page (`GET /api/sessions/{id}/markdown`). */
export interface MarkdownFile { path: string; content: string; mtime: number }
export interface PlanState { link: 'auto' | 'manual' | 'off'; path: string | null; plan: PlanSummary | null; tasks: PlanTask[] }
export interface ProjectPlan { path: string; title: string; total: number; done: number }

export interface ContextUsage {
  used_tokens: number
  max_tokens: number
  percent: number
}

/** How a category of the context breakdown counts: used window, free space, autocompact buffer or deferred (not loaded). */
export type ContextCategoryKind = 'used' | 'free' | 'buffer' | 'deferred'

/** Category names stay as the CLI sends them ("Messages", "System tools", "Free space"...). */
export interface ContextCategory {
  name: string
  tokens: number
  kind: ContextCategoryKind
}

export interface ContextMcpTool { name: string; server: string; tokens: number; loaded: boolean }
export interface ContextMemoryFile { path: string; tokens: number }
export interface ContextAgent { name: string; tokens: number }
export interface ContextSkill { name: string; tokens: number }

/** Breakdown of a session's context window (`GET /api/sessions/{id}/context`), normalized by the backend. */
export interface ContextBreakdown {
  model: string | null
  total_tokens: number
  max_tokens: number
  percent: number
  /** Without 0-token items, in display order: used (largest first), buffer, free, deferred (largest first). */
  categories: ContextCategory[]
  mcp_tools: ContextMcpTool[]
  memory_files: ContextMemoryFile[]
  agents: ContextAgent[]
  skills: ContextSkill[]
}

export type ContextUnavailableReason = 'no_process' | 'timeout' | 'failed' | 'unsupported'

export type ContextDetailsResponse =
  // `live` false: the last breakdown kept in memory, answered with no process running; `measured_at` is Unix seconds.
  | { available: true; live: boolean; measured_at: number; context: ContextUsage | null; breakdown: ContextBreakdown }
  | { available: false; reason: ContextUnavailableReason; context: ContextUsage | null }

export interface PendingPermission {
  prompt_id: string
  tool_name: string
  summary: string
  can_allow_always: boolean
}

/** What the user sees: running, its turn over with work still in the background, waiting for them, or finished. */
export type DisplayState = 'running' | 'background' | 'waiting' | 'finished'

export interface SessionCron {
  id: string
  schedule: string
  recurring: boolean
  prompt: string
}

export interface BackgroundItem {
  kind: 'command' | 'monitor' | 'subagent'
  label: string
  since: number
}

export interface SendResult {
  send_started?: boolean
  state: SessionState
  external_activity: boolean
  queued?: boolean
  run_id?: number
}

export type Effort = 'none' | 'minimal' | 'low' | 'medium' | 'high' | 'xhigh' | 'max' | 'ultra'
export type PermissionMode = 'default' | 'acceptEdits' | 'plan' | 'bypassPermissions' | 'auto' | 'dontAsk'

/** What is true about the Remote Control of a session right now. `off` with the mark on means nothing holds the request yet. */
export type RemoteControlState = 'off' | 'connecting' | 'on' | 'failed' | 'elsewhere'

/** The CLI swapped the model of the session by itself (safety filter); `model` keeps the choice. */
export interface ModelSwitch {
  original_model: string
  fallback_model: string
}

/** Model, reasoning, permission mode and Remote Control of a session (`session.options`). */
export interface SessionOptions {
  /** Alias chosen by the user, or null for the account default. */
  model: string | null
  /** Model id actually in use; only for display. */
  model_resolved: string | null
  /** Set while the CLI answers with another model than the chosen one. */
  model_switch: ModelSwitch | null
  effort: Effort | null
  permission_mode: PermissionMode | null
  /** The new effort applies from the next turn. */
  effort_pending: boolean
  /** The request saved for the session (the mark). */
  remote_control: boolean
  remote_control_state: RemoteControlState
  /** claude.ai address of the session while connected. */
  remote_control_url: string | null
  /** Why it did not connect, when `failed`. */
  remote_control_error: string | null
}

export interface ModelInfo {
  value: string
  displayName: string
  description: string
  supportsEffort?: boolean
  supportedEffortLevels?: Effort[]
  isDefault?: boolean
  defaultEffort?: Effort | null
}

export type AgentProvider = 'claude' | 'kimi' | 'codex'

/** A provider as `GET /api/providers` lists it: whether it can be used here. */
export interface ProviderInfo {
  id: AgentProvider
  name: string
  enabled: boolean
  available: boolean
}

export interface SessionUpdate {
  finished?: boolean
  title?: string
  model?: string
  effort?: Effort | 'default'
  permission_mode?: PermissionMode
  confirm_bypass?: boolean
  remote_control?: boolean
  group_id?: number | null
  mark?: SessionMark | null
  mark_note?: string | null
  mark_until?: number | null
  priority?: boolean
}

/** Image sent with a message: base64 without the `data:` prefix. */
export interface ImageInput {
  media_type: string
  data: string
}

export interface GitRepo {
  path: string
  /** Relative to the project folder; "." when the folder itself is the repository. */
  rel_path: string
  branch: string | null
  detached: boolean
  head: string | null
  /** Digest of local and remote refs; absent on older backends. */
  refs_signature?: string | null
  changed: { staged: number; unstaged: number; untracked: number }
  /** Tracked remote branch ("origin/main"); null when the branch has none. */
  upstream: string | null
  /** Commits not pushed yet; null without upstream or when the upstream is gone. */
  ahead: number | null
  /** Commits to pull (as of the last fetch); null without upstream or when it is gone. */
  behind: number | null
  /** Unix seconds of the last successful fetch; null = never. Absent on an older backend. */
  fetched_at?: number | null
  /** Why the last fetch attempt failed; null after a success. Absent on an older backend. */
  fetch_error?: string | null
  /** A fetch is running right now. Absent on an older backend. */
  fetching?: boolean
  error: string | null
}

export type RepoFileStatus = 'staged' | 'unstaged' | 'untracked' | 'conflict'

/** Changed file of a repository; a file both staged and unstaged shows up twice. */
export interface RepoFile {
  /** Relative to the repository. */
  path: string
  status: RepoFileStatus
  /** Letter of the change; U for a conflict. Absent on an older backend. */
  kind?: 'M' | 'A' | 'D' | 'R' | 'U'
  /** Null for untracked and binary files. */
  added: number | null
  removed: number | null
}

export interface RepoCommit {
  hash: string
  full_hash: string
  subject: string
  author: string
  /** ISO 8601. */
  date: string
  /** Null when the branch has no upstream. */
  pushed: boolean | null
}

/** What the app may do in a repository and what is going on in it. */
export interface RepoState {
  merging: boolean
  merge_head: string | null
  /** Branch being merged in ("feat/x"), or the short hash. */
  merge_branch: string | null
  /** Message git prepared for the merge commit, without comment lines. */
  merge_message: string | null
  conflicts: string[]
  /** The repository has hooks, which the app never runs. */
  has_hooks: boolean
  /** Why the app only shows this repository (LFS or another filter); null when it can write. */
  read_only: string | null
  /** Why merging and pulling stay with the terminal (a merge driver); null otherwise. */
  no_merge: string | null
  /** The git config asks for signed commits; the app's commits go out unsigned. */
  gpgsign: boolean
  user_email: string | null
  remotes: string[]
}

export interface LogCommit {
  hash: string
  full_hash: string
  parents: string[]
  subject: string
  body: string
  author: string
  email: string
  /** ISO 8601. */
  date: string
  /** Null without upstream. */
  pushed: boolean | null
}

export type LogDirection = 'all' | 'incoming' | 'outgoing'

export interface LogQuery {
  direction?: LogDirection
  snapshot?: { head: string; upstream: string | null }
}

export interface RepoLog {
  /** Full ref shown ("refs/heads/main"); null for a detached HEAD. */
  ref: string | null
  /** Short name shown ("main", "origin/feat"), or the short hash when detached. */
  branch: string | null
  upstream: string | null
  upstream_sha: string | null
  head_sha: string | null
  direction: LogDirection
  next_skip: number | null
  commits: LogCommit[]
  has_more: boolean
  /** Upstream commits the branch lacks (first page only, up to 100). */
  incoming: LogCommit[]
  incoming_has_more: boolean
  incoming_count: number | null
  outgoing_count: number | null
}

export type CommitFileStatus = 'A' | 'M' | 'D' | 'R' | 'C'

export interface CommitFile {
  path: string
  old_path: string | null
  status: CommitFileStatus
  added: number | null
  removed: number | null
}

export interface CommitDetail extends LogCommit {
  files: CommitFile[]
  files_truncated: boolean
}

export interface BranchRef {
  name: string
  ref: string
  sha: string
  date: string
  upstream: string | null
}

export interface BranchList {
  /** HEAD's ref; null when detached. */
  current: string | null
  local: BranchRef[]
  remote: BranchRef[]
}

export type ComparisonDirection = 'ahead' | 'behind'
export interface BranchComparison {
  head_ref: string | null
  base_ref: string
  head_sha: string
  base_sha: string
  merge_base: string | null
  ahead_count: number
  behind_count: number
  unrelated: boolean
  notice: string | null
}
export interface ComparisonCommits {
  commits: LogCommit[]
  has_more: boolean
  next_skip: number | null
}
export interface ComparisonFiles {
  files: CommitFile[]
  files_truncated: boolean
  base_sha: string
  target_sha: string
}

export interface RepoDetails extends GitRepo {
  files: RepoFile[]
  files_truncated: boolean
  commits: RepoCommit[]
  /** Full sha of HEAD; null without commits. Absent on an older backend. */
  head_sha?: string | null
  /** Null when the repository could not be read. Absent on an older backend. */
  state?: RepoState | null
}

export type GitOpKind =
  | 'stage' | 'unstage' | 'discard' | 'commit' | 'switch' | 'branch' | 'merge' | 'merge-abort'
  | 'merge-continue' | 'resolve' | 'pull' | 'push' | 'publish' | 'sync' | 'fetch-repo'

/** Answer of a Git action: the repository as it is now. */
export interface GitOpAnswer {
  mutation_id?: string
  repo: RepoDetails
  /** Merge, pull and sync: the merge stopped with conflicts. */
  conflicts?: boolean
  /** Publish: the remote the branch went to. */
  remote?: string
}

export interface ProjectGitDetails {
  repos: RepoDetails[]
  limit_reached: boolean
}

export type DiffScope = 'combined' | 'staged' | 'unstaged'

export interface ChangedFile {
  path: string
  rel_path: string
  added: number | null
  removed: number | null
  uncommitted: boolean
  /** Omitted for session changes, which compare the complete working copy to HEAD. */
  diff_scope?: DiffScope
}

/** Files changed in a session, per repository. The group without a repository has nulls. */
export interface ChangesGroup {
  path: string | null
  rel_path: string | null
  branch: string | null
  detached: boolean
  head: string | null
  /** Name of the git worktree this group belongs to; absent or null for a regular repository. */
  worktree?: string | null
  files: ChangedFile[]
}

export interface FileDiff {
  diff: string
  truncated: boolean
  notice?: string | null
}

export type DigestPhaseKind = 'plan' | 'spec' | 'feature' | 'adjustments' | 'investigation' | 'other'
export interface DigestPhase {
  title: string
  kind: DigestPhaseKind
  status: 'open' | 'done'
  done: string[]
  pending: string[]
  ref: string | null
}
/** Summary kept by the digest agent (`GET /api/sessions/{id}/digest`). */
export interface SessionDigest {
  session_id: string
  read_at: number | null
  short: string | null
  phases: DigestPhase[]
  plan_done: boolean
  error: string | null
  error_at: number | null
}
export type ClosureVerdict = 'can_close' | 'user_action' | 'incomplete' | 'in_progress'
/** Closure check of a session (`GET /api/sessions/{id}/closure`). */
export interface SessionClosure {
  session_id: string
  verdict: ClosureVerdict | null
  user_actions: string[]
  missing: string[]
  evidence: string | null
  checked_at: number | null
  error: string | null
  error_at: number | null
}
export interface DigestConfig {
  enabled: boolean
  model: string
  effort: Effort
  extra_instructions: string
  interval_minutes: number
  min_new_messages: number
  open_turn_minutes: number
  window_days: number
  closure_auto: boolean
}
export interface DigestStatus { enabled: boolean; running: boolean; next_run_at: number | null; paused_until: number | null }
export interface DigestState { config: DigestConfig; status: DigestStatus }
export interface DigestRunError { session_id: string; title: string; message: string }
export interface DigestRun {
  id: number
  started_at: number
  finished_at: number | null
  trigger: 'auto' | 'auto_closure' | 'manual_all' | 'manual_session'
  read_count: number
  skipped_count: number
  errors: DigestRunError[]
  stopped: string | null
}

/** A slash command the agent offers (from the catalog endpoint). */
export interface CommandInfo { name: string; description: string; argument_hint: string; provider?: AgentProvider }
/** A file or folder matched by the `@` mention search. */
export interface FileMatch { path: string; name: string; type: 'file' | 'directory' }
/** Where the suggestion endpoints read from: an existing session or a project folder. */
export type SuggestionScope = { sessionId: string } | { projectId: number }

// Updates (GET /api/updates and the `app.update` event)

export interface ReleaseInfo {
  version: string
  url: string
  notes: string
  published_at: number | null
}

export type RunModeKind = 'service-systemd' | 'service-launchd' | 'terminal' | 'systemd' | 'launchd' | 'unknown'

export interface RunModeInfo {
  kind: RunModeKind
  unit: string | null
  kill_mode: string | null
}

export type UpdateStep = 'check' | 'fetch' | 'python' | 'frontend-deps' | 'build' | 'restart'
export type UpdateJobState = 'running' | 'failed' | 'rolled-back-failed' | 'up-to-date' | 'restarting'

export interface UpdateJob {
  state: UpdateJobState
  step: UpdateStep | null
  /** The step that broke; `step` moves on while the rollback runs the tools again. */
  failed_step?: UpdateStep | null
  rolling_back: boolean
  lines: string[]
  error: string | null
  log_path: string
}

export interface UpdateResult {
  from: string
  to: string
  agentd_changed: boolean
  at: number
}

export interface SelfUpdateInfo {
  can: boolean
  reason: string | null
  mode: 'pull' | 'tag' | null
}

export interface UpdateState {
  enabled: boolean
  current: string
  available: boolean
  latest: ReleaseInfo | null
  checked_at: number | null
  releases_url: string
  // Only in GET /api/updates (the `app.update` event carries the fields above): merged, never replaced.
  run_mode?: RunModeInfo
  self_update?: SelfUpdateInfo
  job?: UpdateJob | null
  last_result?: UpdateResult | null
  agentd?: { enabled: boolean; live_children: number | null }
  live_sessions?: number
  /** The port the backend listens on. */
  port?: number
}

// Subscription usage (GET /api/usage and the `app.usage` event)

export type UsageKind = 'session' | 'weekly_all' | 'weekly_scoped'
export type UsageSeverity = 'normal' | 'warning' | 'critical'

export interface UsageLimit {
  kind: UsageKind
  label: string
  percent: number
  severity: UsageSeverity
  resets_at: number | null
}

export interface UsageSnapshot {
  enabled: boolean
  limits: UsageLimit[]
  fetched_at: number | null
  error: string | null
  plan: string | null
}

// Deliveries (GET /api/deliveries and the `delivery.updated` event)

export type DeliveryStatus = 'pending' | 'done' | 'title_only' | 'error'

export interface Delivery {
  id: number
  session_id: string | null
  project_id: number | null
  project_name: string
  title: string
  finished_at: number
  status: DeliveryStatus
  summary_title: string | null
  bullets: string[]
  error: string | null
}

export interface DeliveryInProgress {
  session_id: string
  project_id: number
  project_name: string
  title: string
  short: string | null
}

export interface DeliveriesDay {
  date: string
  agent_enabled: boolean
  deliveries: Delivery[]
  in_progress: DeliveryInProgress[]
  /** The closest earlier / later day with at least one record. */
  prev_day: string | null
  next_day: string | null
}

export interface ClaudeCliInUse {
  source: 'system' | 'bundled'
  version: string
}

export interface ClaudeCliUpdateResult {
  ok: boolean
  before: string
  after: string | null
  in_use: ClaudeCliInUse
  models_refreshed: boolean
  output: string
  message: string
}

export type ClaudeCliJob = { state: 'running' } | ({ state: 'done' | 'failed' } & ClaudeCliUpdateResult)

export interface ClaudeCliInfo {
  in_use: ClaudeCliInUse
  system: { path: string; version: string } | null
  bundled: { version: string }
  forced_bundled: boolean
  can_update: boolean
  job: ClaudeCliJob | null
  /** Newest version published for the update channel; null until the backend has checked. */
  latest: { version: string; channel: string; checked_at: number } | null
  update_available: boolean
}

export interface CodexCliInfo {
  installed: boolean
  version: string | null
  latest: string | null
  can_update: boolean
  update_available: boolean
  auth: string | null
  requires_auth: boolean | null
  default_model: string | null
  default_effort: Effort | null
  usage: UsageSnapshot | null
  models_refreshed: boolean
  error: string | null
}

export interface CodexCliUpdateResult extends CodexCliInfo {
  ok: boolean
  message: string
}

// Orchestration: what a coordinator conversation shows about its workers (`GET /api/orchestration/sessions/{id}/coordinator`).

export type DispatchStatus = 'pending' | 'dispatched' | 'failed' | 'circuit_broken'
export type WorkerState =
  | 'starting' | 'start_unknown' | 'ready' | 'stopping' | 'stop_unknown'
  | 'succeeded' | 'failed' | 'stopped' | 'abandoned'

/** One worker of the dock: a Dispatch the coordinator made, with what is known about the conversation that runs it. */
export interface DockRow {
  dispatchId: string
  taskId: string
  /** Title of the Task. */
  title: string
  dispatchStatus: DispatchStatus
  workerState: WorkerState | null
  presence: 'working' | 'resting' | 'prompt' | 'gone' | null
  sessionId: string | null
  agent: AgentProvider
  progressNote: string | null
  /** Unix seconds. */
  progressUpdatedAt: number | null
  /** When the Dispatch was made (Unix seconds); a follow-up reuses the conversation, so this is the start of the work. */
  dispatchedAt: number
  questionOpen: boolean
  approvalsOpen: number
  failedAt: number | null
  lastFailure: string | null
}

export interface DockApproval {
  approvalId: string
  dispatchId: string
  title: string | null
  detail: string | null
  reason: string | null
  tool: string | null
  taskTitle: string | null
  workerSessionId: string | null
  createdAt: number
}

export type DockTimelineEntry =
  | { kind: 'start'; at: number; dispatchId: string; title: string; workerSessionId: string | null; followUp: boolean }
  | {
      kind: 'approval'; at: number; approvalId: string; title: string | null; taskTitle: string | null
      decision: 'allow' | 'deny' | null; by: 'person' | 'coordinator' | 'worker_chat' | 'worker_ended'; reason: string | null
    }

export interface CoordinatorDock {
  rows: DockRow[]
  approvals: DockApproval[]
  timeline: DockTimelineEntry[]
}

/** Where the automatic closing of a worker stands. `null` is a worker that was not armed yet (or never will be). */
export type WorkerReleaseState = 'armed' | 'retained' | 'requested' | 'released' | 'release_unknown'

/** What the conversation of a worker shows about its life (`GET /api/orchestration/sessions/{id}/worker`); the answer is `null` for a conversation that is not a worker. */
export interface WorkerLifetime {
  dispatchId: string
  /** Status of the Dispatch, not the state of the worker: whether it works comes from the conversation. */
  status: DispatchStatus | 'completed'
  /** `null` when the coordinator conversation was deleted. */
  coordinatorSessionId: string | null
  coordinatorTitle: string | null
  releaseState: WorkerReleaseState | null
  /** Unix seconds; only while the worker rests and is armed. */
  autoReleaseAt: number | null
  /** `user_kept` is the person's choice (the person undoes it); `user_requested` is the coordinator's. */
  keptOpenBy: 'user_kept' | 'user_requested' | null
  autoReleaseEnabled: boolean
}

/** What the person wants to hear from a bot (`PATCH /api/bots/{id}`, key `notifications`). */
export interface BotNotifications {
  needsPermission: boolean
  taskComplete: boolean
  couldNotFinish: boolean
  muted: boolean
}

/** How long an open item may rest before the bot counts it as stale. */
export type BotItemsStale = '3' | '5' | '7' | '14' | 'never'

/** A bot as `GET /api/bots` lists it (`BotService.view`). */
export interface Bot {
  id: string
  name: string
  mascot: string
  color: string
  paused: boolean
  model: string | null
  effort: Effort | null
  permission_mode: PermissionMode | null
  notifications: BotNotifications
  sidebar_order: number | null
  /** Session id of the Home Chat; null while the bot has none. */
  chat_session_id: string | null
  first_run: boolean
  items_stale: BotItemsStale
  /** Id of the newest item event the person has seen (`bots.items_seen`); what is newer reads as new. */
  items_seen: number
  /** The Look around of the bot: its saved fields over the defaults. */
  look_around: LookAround
  /** The memory tidy-up of the bot: its saved fields over the defaults. */
  tidy_up: TidyUpSetting
  /** The hidden project of the bot itself, where its conversations live. */
  project_id: number
  /** The project of the person the bot works on; null for a generic bot. */
  linked_project_id: number | null
  folder: string
  /** Absolute path of the bot's folder. */
  home: string
  /** First paragraph of the SOUL.md; null for the initial template. */
  description: string | null
  created_at: number
  updated_at: number
}

// --- Items of the bots (`/api/bots/{id}/items`, `/api/bot-items`) ---------------------------------------

/** The status of an item on the wire: `in_progress` is the stored `working`. */
export type BotItemStatus = 'planned' | 'in_progress' | 'waiting' | 'needs_you' | 'done' | 'canceled'

/** The groups of the Items tab, in the order the screen shows them. Snoozed and stale are derived, never a status. */
export type BotItemGroupId = 'needs_you' | 'working' | 'waiting' | 'planned' | 'snoozed' | 'stale' | 'closed'

/** One decision of a question the bot asked (`question.decisions`). `recommended` is an index into `options`. */
export interface BotItemDecision {
  prompt: string
  options: { label: string; detail?: string }[]
  recommended?: number
  multi?: true
}

/** The question an item in Needs you waits on. Not `BotItemQuestion`: that is the component. */
export interface BotItemQuestionView {
  eventId: string
  text: string
  /** First line of `text`. */
  gist: string
  decisions?: BotItemDecision[]
  /** Indices of the decisions with no answer yet; only the full view (`showItem`) has it. */
  open?: number[]
}

export type BotItemDispatchState = 'working' | 'completed' | 'failed' | 'stopped' | 'unknown' | 'missing'

/** A link to a worker. One per chain of follow-ups: `latest` is the newest of the chain when it is not `ref`. */
export interface BotItemDispatchLink {
  kind: 'dispatch'
  ref: string
  latest: string | null
  title: string | null
  state: BotItemDispatchState
  /** Session of the worker; null when it has none (yet). */
  sessionId: string | null
  startedAt: number | null
  settledAt: number | null
  report: { subject: string; body: string | null } | null
  reason: string | null
}

export interface BotItemPlainLink {
  kind: 'pr' | 'url' | 'file'
  ref: string
}

/** A link to an automation. `name` is null when the automation is gone; `active` is whether it is on (it wakes the item). */
export interface BotItemAutomationLink {
  kind: 'automation'
  ref: string
  name: string | null
  active: boolean
}

export type BotItemLink = BotItemPlainLink | BotItemDispatchLink | BotItemAutomationLink

/** An item as the lists show it (`description`, `doneMeans` and `closeNote` are null in the summaries). Times are in milliseconds. */
export interface BotItem {
  uid: string
  number: number
  owner: { botId: string; name: string | null }
  title: string
  description: string | null
  doneMeans: string | null
  status: BotItemStatus
  chat: { id: string; kind: 'home' | 'chat'; title: string | null; gone?: true }
  madeBy: { botId: string; name: string | null; chatId: string } | null
  question: BotItemQuestionView | null
  closeNote: string | null
  wait: { text: string; at: number } | null
  links: BotItemLink[]
  version: number
  /** `e41`: the id of the newest event, and of the newest one that is not the person's. */
  lastEventId: string
  othersLastEventId: string
  snoozedUntil: number | null
  snoozed: boolean
  lastActivityAt: number
  createdAt: number
  updatedAt: number
  closedAt: number | null
}

export type BotItemEventKind = 'made' | 'edited' | 'status' | 'commented' | 'linked' | 'snoozed' | 'unsnoozed' | 'wait_ended'

export interface BotItemActor {
  kind: 'bot' | 'owner' | 'maestro'
  botId?: string
  chatId?: string
  sessionId?: string
  why?: string
}

/** One line of the activity of an item. `id` is `e41`; `data` depends on `kind` (a comment has `text`, `images`, `ask`...). */
export interface BotItemEvent {
  id: string
  kind: BotItemEventKind
  actor: BotItemActor
  data: Record<string, unknown>
  at: number
  /** Only a `wait_ended`: how the end of the wait reads ("" when it is not readable). */
  words?: string
}

export type BotItemGroups = Record<BotItemGroupId, { items: BotItem[]; count: number }>

/** `GET /api/bot-items/{ref}`: the full item and its events (at most 50); `more_after` is the last one shown when more follow. */
export interface BotItemShow {
  item: BotItem
  events: BotItemEvent[]
  more_after: string | null
}

/** What a write answers: `unchanged` is true when the write changed nothing. */
export interface BotItemWrite {
  item: BotItem
  events: BotItemEvent[]
  unchanged: boolean
}

/** What a bot waits on from the person (`BotOverview.pending`). */
export interface BotPending {
  /** Session of the chat or of the worker that asks. */
  sessionId: string
  kind: 'permission' | 'question'
  /** Tool of an approval; null for a question and for a plan. */
  tool: string | null
  plan: boolean
  title: string
  source: 'chat' | 'worker'
  /** Plain id of the session of the bot's chat it belongs to. */
  chatId: string
}

/** What the sidebar and the panel show of a bot (`GET /api/bots/overview`). `lastActivityAt` is in seconds. */
export interface BotOverview {
  botId: string
  unread: boolean
  lastActivityAt: number | null
  replying: boolean
  needsYou: number
  working: number
  pending: BotPending[]
}

/** A worker a chat of the bot started. */
export interface BotChatWorker {
  dispatchId: string
  sessionId: string | null
  title: string
  state: string
}

/** One chat of a bot (`GET /api/bots/{id}/chats`). `id` has the `chat:` prefix (for the CLI); `sessionId` is the plain id the screen uses. */
export interface BotChat {
  id: string
  sessionId: string
  title: string | null
  lastActivityAt: number
  lastAsked: string | null
  lastSaid: string | null
  home: boolean
  self: boolean
  closed: boolean
  reason: string | null
  state: DisplayState | null
  unread: boolean
  workers: BotChatWorker[]
  /** The run of an automation that opened the chat, when the backend says so; else the screen asks the list of sessions. */
  automation_run?: SessionAutomationRun | null
}

/**
 * The permission requests a round of the bot waits on (`GET /api/bots/{id}/round-prompts`), for the Home Chat to show. A round
 * is a conversation a run of an automation opened; each request is answered in that conversation.
 */
export interface BotRoundPrompts {
  sessionId: string
  title: string
  prompts: PermissionPrompt[]
}

/** The global switches of the section (`GET/PUT /api/bots/settings`). */
export interface BotsSettings {
  enabled: boolean
  confirm_new_home: boolean
  /** Ask before deleting an automation ("Não perguntar de novo" turns it off). */
  confirm_delete_automation: boolean
}

/** Fields of `POST /api/bots`. */
export interface BotCreate {
  name?: string | null
  identity?: string | null
  mascot?: string | null
  color?: string | null
  model?: string | null
  effort?: Effort | null
  linked_project_id?: number | null
}

/** Fields of `PATCH /api/bots/{id}`; a key set to null clears the choice. */
export interface BotUpdate {
  name?: string
  mascot?: string
  color?: string
  model?: string | null
  effort?: Effort | null
  permission_mode?: PermissionMode | null
  linked_project_id?: number | null
  notifications?: BotNotifications
  items_stale?: BotItemsStale
  sidebar_order?: number | null
  /** Only the fields that change. */
  look_around?: LookAroundPatch
  tidy_up?: TidyUpPatch
}

/** The SOUL.md and the version to send back when saving it. */
export interface BotSoul {
  text: string
  version: string
}

export interface BotMemoryFact {
  /** The line as written in the MEMORY.md; it names the fact when editing or forgetting. */
  line: string
  text: string
  source: string | null
}

export interface BotMemory {
  facts: BotMemoryFact[]
  /** Lines the sessions load, against `cap`. */
  lines: number
  cap: number
  topics: { name: string; path: string }[]
  path: string
}

/** One change of the memory (`GET .../memory/history`), newest first. `author` is the object the history keeps (the chat, the person...). */
export interface BotMemoryChange {
  id: number
  bot_id: string
  session_id: string | null
  author: Record<string, unknown>
  added: string[]
  removed: string[]
  files: string[]
  /** Seconds; null while the change stands. */
  undone_at: number | null
  /** Seconds. */
  created_at: number
  /** Milliseconds. */
  at: number
}

export interface BotSkill {
  name: string
  description: string
  path: string
}

export interface BotGitHubState {
  status: 'signed-in' | 'signed-out' | 'missing' | 'unread'
  login: string | null
  watching: { prs: number; issues: number; runs: number; unknown: number }
}
