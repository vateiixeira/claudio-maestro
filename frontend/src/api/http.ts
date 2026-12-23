import type {
  AgentProvider,
  BranchList,
  BranchComparison,
  ComparisonDirection,
  ComparisonCommits,
  ComparisonFiles,
  ClaudeCliInfo,
  ClaudeCliUpdateResult,
  CodexCliInfo,
  CodexCliUpdateResult,
  CommandInfo,
  CommitDetail,
  ContextDetailsResponse,
  DeliveriesDay,
  Delivery,
  FileMatch,
  SuggestionScope,
  DigestConfig,
  DigestRun,
  DigestState,
  DigestStatus,
  DirListing,
  ChangesGroup,
  DisplayState,
  FileDiff,
  DiffScope,
  FoundRepos,
  GitOpAnswer,
  GitOpKind,
  GitRepo,
  ImageInput,
  Label,
  ModelInfo,
  FileLocation,
  MarkdownFile,
  PlanState,
  RepoLog,
  LogQuery,
  SearchResult,
  Project,
  ProjectCreate,
  ProjectGitDetails,
  ProjectPlan,
  ProjectUpdate,
  ProviderInfo,
  SendResult,
  Session,
  SessionClosure,
  SessionDigest,
  SessionGroup,
  SessionUpdate,
  UpdateJob,
  UpdateState,
  UsageSnapshot,
} from '../types/api'
import type { PromptDecision, PromptExtra, SessionSnapshot } from '../types/conversation'

/** HTTP error carrying the status and the backend `detail` (already in Portuguese). */
export class ApiError extends Error {
  readonly status: number
  readonly detail: string | null
  /** The raw `detail` when the backend sent an object (for example `{code, message}`); null otherwise. */
  readonly data: Record<string, unknown> | null
  /** The whole JSON body of the error (for example `{detail, field, line}`); null when there was none. */
  readonly body: Record<string, unknown> | null

  constructor(
    status: number,
    detail: string | null,
    fallback: string,
    data: Record<string, unknown> | null = null,
    body: Record<string, unknown> | null = null,
  ) {
    super(detail ?? fallback)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
    this.data = data
    this.body = body
  }
}

/** Message to show the user for any error thrown by an API call. */
export function errorMessage(error: unknown): string {
  if (error instanceof Error && error.message) return error.message
  return 'Algo deu errado. Tente de novo.'
}

type Method = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'

// FastAPI validation errors (422) come as a list of {loc, msg}; turn them into one line.
function detailText(detail: unknown): string | null {
  if (typeof detail === 'string' && detail) return detail
  if (isRecord(detail) && typeof detail.message === 'string' && detail.message) return detail.message
  if (Array.isArray(detail) && detail.length > 0) {
    return 'Dados inválidos: ' + detail
      .map((item) => {
        const loc = Array.isArray(item?.loc) ? item.loc.filter((p: unknown) => p !== 'body').join('.') : ''
        return loc ? `${loc} (${item?.msg ?? ''})` : String(item?.msg ?? '')
      })
      .join('; ')
  }
  return null
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

async function readDetail(
  response: Response,
): Promise<{ text: string | null; data: Record<string, unknown> | null; body: Record<string, unknown> | null }> {
  try {
    const raw = await response.text()
    if (!raw) return { text: null, data: null, body: null }
    const parsed = JSON.parse(raw)
    const detail = parsed?.detail
    return { text: detailText(detail), data: isRecord(detail) ? detail : null, body: isRecord(parsed) ? parsed : null }
  } catch {
    return { text: null, data: null, body: null }
  }
}

async function checkedFetch(method: Method, url: string, body?: unknown, signal?: AbortSignal): Promise<Response> {
  // Custom header required by the backend on every /api request (blocks cross-site reads).
  const headers: Record<string, string> = { 'X-Maestro': '1' }
  const init: RequestInit = { method, headers }
  if (signal) init.signal = signal
  if (body !== undefined) {
    headers['Content-Type'] = 'application/json'
    init.body = JSON.stringify(body)
  }

  let response: Response
  try {
    response = await fetch(url, init)
  } catch {
    throw new ApiError(0, null, 'Não foi possível falar com o servidor.')
  }

  if (!response.ok) {
    const { text, data, body: errorBody } = await readDetail(response)
    throw new ApiError(response.status, text, `O servidor respondeu com erro ${response.status}.`, data, errorBody)
  }
  return response
}

export async function request<T>(method: Method, url: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const response = await checkedFetch(method, url, body, signal)
  if (response.status === 204) return undefined as T
  const text = await response.text()
  return (text ? JSON.parse(text) : undefined) as T
}

/** Bytes of an image a tool returned (a `Read` of a PNG, a screenshot). `fetch`, not `<img src>`: the route needs `X-Maestro`. */
export async function fetchToolImage(sessionId: string, toolUseId: string, index: number): Promise<Blob> {
  const url = `/api/sessions/${encodeURIComponent(sessionId)}/tool-results/${encodeURIComponent(toolUseId)}/images/${index}`
  return (await checkedFetch('GET', url)).blob()
}

/** Bytes of any route of the API: `fetch`, not `<img src>`, because every `/api` route needs `X-Maestro`. */
export async function fetchBlob(url: string, signal?: AbortSignal): Promise<Blob> {
  return (await checkedFetch('GET', url, undefined, signal)).blob()
}

async function artifactKey(value: string): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(value))
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, '0')).join('')
}

export async function fetchArtifact(path: string, signal: AbortSignal): Promise<Blob> {
  const keys = await Promise.all(path.split('/').map(artifactKey))
  const key = keys.join('.')
  return (await checkedFetch('GET', `/api/artifacts/${key}`, undefined, signal)).blob()
}

/** The first key is the full path of the entry of the scratchpad, and the next ones the names inside it. */
async function scratchpadKey(path: string): Promise<string> {
  const [, first, rest] = /^(.*?\/scratchpad\/[^/]+)\/(.+)$/.exec(path) ?? [null, path, '']
  const keys = await Promise.all([first!, ...rest!.split('/').filter(Boolean)].map(artifactKey))
  return keys.join('.')
}

export function locateFile(sessionId: string, path: string, signal?: AbortSignal): Promise<FileLocation> {
  return request('GET', `/api/sessions/${encodeURIComponent(sessionId)}/locate?${new URLSearchParams({ path })}`, undefined, signal)
}

export async function fetchSessionFile(
  sessionId: string, path: string, scratchpad: boolean, signal: AbortSignal,
): Promise<Blob> {
  const base = `/api/sessions/${encodeURIComponent(sessionId)}`
  const url = scratchpad
    ? `${base}/scratchpad/${await scratchpadKey(path)}`
    : `${base}/arquivo?${new URLSearchParams({ path })}`
  return (await checkedFetch('GET', url, undefined, signal)).blob()
}

// Health

export function getHealth(): Promise<{ status: string }> {
  return request('GET', '/api/health')
}

// Updates

export function getUpdates(): Promise<UpdateState> {
  return request('GET', '/api/updates')
}

export function applyUpdate(version: string, confirmSessionsDrop = false): Promise<{ job: UpdateJob | null }> {
  return request('POST', '/api/updates/apply', { version, confirm_sessions_drop: confirmSessionsDrop })
}

export function restartAgentd(): Promise<{ restarted: boolean }> {
  return request('POST', '/api/agentd/restart')
}

// Claude CLI

export function getClaudeCli(): Promise<ClaudeCliInfo> {
  return request('GET', '/api/claude-cli')
}

export function updateClaudeCli(): Promise<ClaudeCliUpdateResult> {
  return request('POST', '/api/claude-cli/update')
}

export function getCodexCli(): Promise<CodexCliInfo> {
  return request('GET', '/api/codex-cli')
}

export function refreshCodexCli(): Promise<CodexCliInfo> {
  return request('POST', '/api/codex-cli/refresh')
}

export function updateCodexCli(): Promise<CodexCliUpdateResult> {
  return request('POST', '/api/codex-cli/update')
}

// Usage

export function getUsage(): Promise<UsageSnapshot> {
  return request('GET', '/api/usage')
}

// Projects

export function listProjects(): Promise<Project[]> {
  return request('GET', '/api/projects')
}

export function createProject(input: ProjectCreate): Promise<Project> {
  return request('POST', '/api/projects', input)
}

export function updateProject(id: number, changes: ProjectUpdate): Promise<Project> {
  return request('PATCH', `/api/projects/${id}`, changes)
}

export function deleteProject(id: number): Promise<void> {
  return request('DELETE', `/api/projects/${id}`)
}

// Folder browser

export function listDirs(path?: string): Promise<DirListing> {
  const query = path ? '?' + new URLSearchParams({ path }).toString() : ''
  return request('GET', `/api/fs/dirs${query}`)
}

/** Opens the system folder picker; `path` is null when the user cancels. */
export function pickFolder(): Promise<{ path: string | null }> {
  return request('POST', '/api/fs/pick')
}

/** Repositories under a folder, found the way a project finds them. */
export function listRepos(path: string, signal?: AbortSignal): Promise<FoundRepos> {
  return request('GET', `/api/fs/repos?${new URLSearchParams({ path })}`, undefined, signal)
}

// Sessions

export function listSessions(projectId: number): Promise<Session[]> {
  return request('GET', `/api/projects/${projectId}/sessions`)
}

/** All sessions, optionally filtered by project and by what the user sees. */
export function listAllSessions(filter: { projectId?: number; state?: DisplayState } = {}): Promise<Session[]> {
  const params = new URLSearchParams()
  if (filter.projectId != null) params.set('project_id', String(filter.projectId))
  if (filter.state) params.set('state', filter.state)
  const query = params.toString()
  return request('GET', `/api/sessions${query ? '?' + query : ''}`)
}

/** Sessions of every project whose title, summary, first prompt or messages match, metadata first, newest first. */
export function searchSessions(q: string, limit = 50): Promise<SearchResult[]> {
  return request('GET', `/api/sessions/search?${new URLSearchParams({ q, limit: String(limit) })}`)
}

/** Rereads the CLI history of the project and returns its sessions. */
export function syncProject(projectId: number): Promise<Session[]> {
  return request('POST', `/api/projects/${projectId}/sync`)
}

export function createSession(
  projectId: number,
  groupId: number | null = null,
  provider: AgentProvider = 'claude',
): Promise<Session> {
  const body: Record<string, unknown> = {}
  if (groupId != null) body.group_id = groupId
  if (provider !== 'claude') body.provider = provider
  return request('POST', `/api/projects/${projectId}/sessions`, Object.keys(body).length ? body : undefined)
}

// Groups

export function listGroups(): Promise<SessionGroup[]> {
  return request('GET', '/api/groups')
}

export function createGroup(projectId: number, name: string): Promise<SessionGroup> {
  return request('POST', `/api/projects/${projectId}/groups`, { name })
}

export function renameGroup(id: number, name: string): Promise<SessionGroup> {
  return request('PATCH', `/api/groups/${id}`, { name })
}

export function deleteGroup(id: number): Promise<void> {
  return request('DELETE', `/api/groups/${id}`)
}

// Labels

export function listLabels(): Promise<Label[]> {
  return request('GET', '/api/labels')
}

export function createLabel(slug: string, color: string): Promise<Label> {
  return request('POST', '/api/labels', { slug, color })
}

export function updateLabel(id: number, changes: { slug?: string; color?: string }): Promise<Label> {
  return request('PATCH', `/api/labels/${id}`, changes)
}

export function deleteLabel(id: number): Promise<void> {
  return request('DELETE', `/api/labels/${id}`)
}

export function setSessionLabels(sessionId: string, labelIds: number[]): Promise<Session> {
  return request('PUT', `/api/sessions/${encodeURIComponent(sessionId)}/labels`, { label_ids: labelIds })
}

export function getSession(sessionId: string): Promise<SessionSnapshot> {
  return request('GET', `/api/sessions/${encodeURIComponent(sessionId)}`)
}

export function sendMessage(sessionId: string, text: string, images: ImageInput[] = []): Promise<SendResult> {
  const body = images.length ? { text, images } : { text }
  return request('POST', `/api/sessions/${encodeURIComponent(sessionId)}/messages`, body)
}

function scopeBase(scope: SuggestionScope): string {
  return 'sessionId' in scope
    ? `/api/sessions/${encodeURIComponent(scope.sessionId)}`
    : `/api/projects/${scope.projectId}`
}

/** Slash commands available in the session folder or in the project folder. */
export function listCommands(scope: SuggestionScope): Promise<CommandInfo[]> {
  return request('GET', `${scopeBase(scope)}/commands`)
}

/** Files and folders under the scope folder that match `q` (for `@` mentions). */
export function searchFiles(scope: SuggestionScope, q: string, signal?: AbortSignal): Promise<FileMatch[]> {
  return request('GET', `${scopeBase(scope)}/files?${new URLSearchParams({ q })}`, undefined, signal)
}

/** Models the agent offers (or a fixed list before the first connection). */
export function listModels(provider: AgentProvider = 'claude'): Promise<ModelInfo[]> {
  return request('GET', provider === 'claude' ? '/api/models' : `/api/models?provider=${provider}`)
}

/** The agent providers and whether each can be used on this machine. */
export function listProviders(): Promise<ProviderInfo[]> {
  return request('GET', '/api/providers')
}

export function interruptSession(sessionId: string): Promise<void> {
  return request('POST', `/api/sessions/${encodeURIComponent(sessionId)}/interrupt`)
}

/** Stops every running subagent of the session without interrupting its main turn. */
export function stopSubagents(sessionId: string): Promise<void> {
  return request('POST', `/api/sessions/${encodeURIComponent(sessionId)}/subagents/stop`)
}

export function answerPrompt(
  sessionId: string,
  promptId: string,
  decision: PromptDecision,
  extra: PromptExtra = {},
): Promise<void> {
  return request(
    'POST',
    `/api/sessions/${encodeURIComponent(sessionId)}/prompts/${encodeURIComponent(promptId)}`,
    { decision, ...extra },
  )
}

export function updateSession(sessionId: string, changes: SessionUpdate): Promise<Session> {
  return request('PATCH', `/api/sessions/${encodeURIComponent(sessionId)}`, changes)
}

export function markSessionSeen(sessionId: string): Promise<void> {
  return request('POST', `/api/sessions/${encodeURIComponent(sessionId)}/seen`)
}

/** Marks many sessions as seen at once; unknown ids are ignored. */
export function markSessionsSeen(sessionIds: string[]): Promise<{ updated: number }> {
  return request('POST', '/api/sessions/seen', { session_ids: sessionIds })
}

// App state (preferences)

export function getAppState(): Promise<Record<string, unknown>> {
  return request('GET', '/api/state')
}

export function putAppState(key: string, value: unknown): Promise<unknown> {
  return request('PUT', `/api/state/${encodeURIComponent(key)}`, value)
}

// Git

export function getProjectGit(projectId: number): Promise<{ repos: GitRepo[]; limit_reached?: boolean }> {
  return request('GET', `/api/projects/${projectId}/git`)
}

/** "Verificar agora": fetches the remotes of the project's repositories and returns them like GET /git. */
export function fetchProjectGit(projectId: number): Promise<{ repos: GitRepo[]; limit_reached?: boolean }> {
  return request('POST', `/api/projects/${projectId}/git/fetch`)
}

/** Files and latest commits of each repository of the project. */
export function getProjectGitDetails(projectId: number, signal?: AbortSignal): Promise<ProjectGitDetails> {
  return request('GET', `/api/projects/${projectId}/git/details`, undefined, signal)
}

/** A write action of the Git panel. `body` carries `repo` and the action's fields. */
export function gitOp(projectId: number, kind: GitOpKind, body: Record<string, unknown>): Promise<GitOpAnswer> {
  return request('POST', `/api/projects/${projectId}/git/${kind}`, body)
}

/** `file` is relative to the repository; omitted scope keeps the combined diff against HEAD. */
export function getFileDiff(projectId: number, repo: string, file: string, signal?: AbortSignal, scope?: DiffScope): Promise<FileDiff> {
  const query = new URLSearchParams({ repo, file })
  if (scope) query.set('scope', scope)
  return request('GET', `/api/projects/${projectId}/diff?${query}`, undefined, signal)
}

/** History of a branch (null: HEAD), `limit` commits after `skip`. */
export function getRepoLog(
  projectId: number, repo: string, ref: string | null = null, skip = 0, limit?: number, signal?: AbortSignal,
  options?: LogQuery,
): Promise<RepoLog> {
  const query = new URLSearchParams({ repo, skip: String(skip) })
  if (ref) query.set('ref', ref)
  if (limit !== undefined) query.set('limit', String(limit))
  query.set('include_incoming', 'false')
  if (options?.direction && options.direction !== 'all') query.set('direction', options.direction)
  if (options?.snapshot) {
    query.set('snapshot_head', options.snapshot.head)
    query.set('snapshot_upstream', options.snapshot.upstream ?? '-')
  }
  return request('GET', `/api/projects/${projectId}/git/log?${query}`, undefined, signal)
}

export function getCommit(projectId: number, repo: string, sha: string): Promise<CommitDetail> {
  return request('GET', `/api/projects/${projectId}/git/commit?${new URLSearchParams({ repo, sha })}`)
}

/** Diff of one file of a commit against its first parent. */
export function getCommitDiff(projectId: number, repo: string, sha: string, file: string): Promise<FileDiff> {
  return request('GET', `/api/projects/${projectId}/git/commit/diff?${new URLSearchParams({ repo, sha, file })}`)
}

export function getBranches(projectId: number, repo: string): Promise<BranchList> {
  return request('GET', `/api/projects/${projectId}/git/branches?${new URLSearchParams({ repo })}`)
}

export function getBranchComparison(projectId: number, repo: string, base: string, ref: string | null, signal?: AbortSignal): Promise<BranchComparison> {
  const query = new URLSearchParams({ repo, base })
  if (ref) query.set('ref', ref)
  return request('GET', `/api/projects/${projectId}/git/comparison?${query}`, undefined, signal)
}

function comparisonQuery(repo: string, head: string, base: string, direction: ComparisonDirection): URLSearchParams {
  return new URLSearchParams({ repo, head_sha: head, base_sha: base, direction })
}

export function getComparisonCommits(projectId: number, repo: string, head: string, base: string, direction: ComparisonDirection, skip = 0, signal?: AbortSignal): Promise<ComparisonCommits> {
  const query = comparisonQuery(repo, head, base, direction)
  query.set('skip', String(skip))
  query.set('limit', '30')
  return request('GET', `/api/projects/${projectId}/git/comparison/commits?${query}`, undefined, signal)
}

export function getComparisonFiles(projectId: number, repo: string, head: string, base: string, direction: ComparisonDirection, signal?: AbortSignal): Promise<ComparisonFiles> {
  return request('GET', `/api/projects/${projectId}/git/comparison/files?${comparisonQuery(repo, head, base, direction)}`, undefined, signal)
}

export function getComparisonDiff(projectId: number, repo: string, head: string, base: string, direction: ComparisonDirection, file: string, signal?: AbortSignal): Promise<FileDiff> {
  const query = comparisonQuery(repo, head, base, direction)
  query.set('file', file)
  return request('GET', `/api/projects/${projectId}/git/comparison/diff?${query}`, undefined, signal)
}

/** Commits of `ref` that HEAD does not have. */
export function compareBranch(projectId: number, repo: string, ref: string): Promise<{ incoming: number }> {
  return request('GET', `/api/projects/${projectId}/git/compare?${new URLSearchParams({ repo, ref })}`)
}

export function getSessionChanges(sessionId: string, signal?: AbortSignal): Promise<{ repos: ChangesGroup[] }> {
  return request('GET', `/api/sessions/${encodeURIComponent(sessionId)}/changes`, undefined, signal)
}

/** Context window breakdown of a session; the backend reads it from the live process (up to 10 s). */
export function getSessionContext(sessionId: string, signal?: AbortSignal): Promise<ContextDetailsResponse> {
  return request('GET', `/api/sessions/${encodeURIComponent(sessionId)}/context`, undefined, signal)
}

export function openInEditor(path: string): Promise<void> {
  return request('POST', '/api/open-in-editor', { path })
}

// Plans

export function getSessionMarkdown(id: string, path: string): Promise<MarkdownFile> {
  return request('GET', `/api/sessions/${encodeURIComponent(id)}/markdown?path=${encodeURIComponent(path)}`)
}

export function getSessionPlan(id: string): Promise<PlanState> {
  return request('GET', `/api/sessions/${encodeURIComponent(id)}/plan`)
}

export function linkSessionPlan(id: string, body: { path: string } | { auto: true }): Promise<PlanState> {
  return request('PUT', `/api/sessions/${encodeURIComponent(id)}/plan`, body)
}

export function unlinkSessionPlan(id: string): Promise<PlanState> {
  return request('DELETE', `/api/sessions/${encodeURIComponent(id)}/plan`)
}

export function listProjectPlans(projectId: number): Promise<ProjectPlan[]> {
  return request('GET', `/api/projects/${projectId}/plans`)
}

// Digest agent

export function getDigestConfig(): Promise<DigestState> {
  return request('GET', '/api/digest/config')
}

export function putDigestConfig(config: DigestConfig): Promise<DigestState> {
  return request('PUT', '/api/digest/config', config)
}

export function runDigest(): Promise<DigestStatus> {
  return request('POST', '/api/digest/run')
}

export function listDigestRuns(): Promise<DigestRun[]> {
  return request('GET', '/api/digest/runs')
}

export function getSessionDigest(id: string): Promise<SessionDigest | null> {
  return request('GET', `/api/sessions/${encodeURIComponent(id)}/digest`)
}

export function requestSessionDigest(id: string): Promise<{ queued: boolean }> {
  return request('POST', `/api/sessions/${encodeURIComponent(id)}/digest`)
}

export function getSessionClosure(id: string): Promise<SessionClosure | null> {
  return request('GET', `/api/sessions/${encodeURIComponent(id)}/closure`)
}

export function resolveClosureItem(id: string, item: string): Promise<SessionClosure> {
  return request('POST', `/api/sessions/${encodeURIComponent(id)}/closure/resolve`, { item })
}

/** Three title suggestions from the model; renames nothing. */
export function suggestSessionTitles(id: string): Promise<string[]> {
  return request<{ suggestions: string[] }>('POST', `/api/sessions/${encodeURIComponent(id)}/title-suggestions`).then((r) => r.suggestions)
}

// Deliveries

export function getDeliveries(date: string): Promise<DeliveriesDay> {
  return request('GET', `/api/deliveries?date=${encodeURIComponent(date)}`)
}

export function summarizeDelivery(id: number): Promise<Delivery> {
  return request('POST', `/api/deliveries/${id}/summarize`)
}

// Terminal

/** Types a command into the session's terminal. Only a click of the user may call this. */
export function runInTerminal(sessionId: string, command: string): Promise<{ run_id: string }> {
  return request('POST', `/api/sessions/${encodeURIComponent(sessionId)}/terminal/run`, { command })
}

/** Ends the session's terminal (the shell and whatever runs in it). */
export function closeTerminal(sessionId: string): Promise<void> {
  return request('DELETE', `/api/sessions/${encodeURIComponent(sessionId)}/terminal`)
}
