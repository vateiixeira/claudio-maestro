import { vi } from 'vitest'
import type { Automation, AutomationRun } from '../types/automations'
import type { Suggestion, TidySummary, TidyUpView, UpNext, UpNextState } from '../types/botRoutines'
import type { Bot, BotChat, BotItem, BotItemGroupId, BotItemGroups, BotOverview, Delivery, Label, Project, Session, SessionGroup } from '../types/api'

export function makeProject(overrides: Partial<Project> = {}): Project {
  return {
    id: 1,
    name: 'loja-online',
    path: '/home/vi/dev/loja-online',
    color: '#B28CFF',
    position: 0,
    created_at: 1_790_000_000,
    available: true,
    hidden_sessions: 0,
    kind: 'regular',
    ...overrides,
  }
}

export function makeSession(overrides: Partial<Session> = {}): Session {
  return {
    session_id: 's1',
    project_id: 1,
    cwd: '/home/vi/dev/loja-online',
    title: 'Nova sessão',
    created_at: 1_790_000_000,
    last_activity_at: 1_790_000_000,
    state: 'closed',
    error: null,
    last_seen_at: null,
    finished: false,
    seq: 0,
    display_state: 'waiting',
    unread: false,
    awaiting_decision: false,
    ...overrides,
  }
}

export function makeBot(overrides: Partial<Bot> = {}): Bot {
  return {
    id: 'b1',
    name: 'Ana',
    mascot: 'A1',
    color: '#b3dbf4',
    paused: false,
    model: null,
    effort: null,
    permission_mode: null,
    notifications: { needsPermission: true, taskComplete: true, couldNotFinish: true, muted: false },
    sidebar_order: null,
    chat_session_id: 'home1',
    first_run: false,
    items_stale: '7',
    items_seen: 0,
    look_around: { on: true, every: 'every-4h', weekdaysOnly: true, focus: '' },
    tidy_up: { on: true, every: 'night' },
    project_id: 90,
    linked_project_id: null,
    folder: 'ana-1a2b',
    home: '/home/vi/.local/share/claudio-maestro/bots/ana-1a2b',
    description: null,
    created_at: 1_790_000_000,
    updated_at: 1_790_000_000,
    ...overrides,
  }
}

export function makeSuggestion(overrides: Partial<Suggestion> = {}): Suggestion {
  return { id: 'sg1', title: 'Responder o PR 12', why: 'Está parado há 3 dias.', ask: 'Responda o PR 12.', createdAt: 1_790_000_000_000, ...overrides }
}

export function makeUpNext(state: Partial<UpNextState> = {}, items: Suggestion[] = []): UpNext {
  return { state: { running: false, dueNow: false, seenAt: 0, ...state }, items }
}

export function makeTidySummary(overrides: Partial<TidySummary> = {}): TidySummary {
  return { at: 1_790_000_000_000, tookMs: 120_000, chats: 3, rowId: 7, learned: [], replaced: [], filed: [], moved: 0, merged: 0, undone: false, ...overrides }
}

export function makeTidyUpView(overrides: Partial<TidyUpView> = {}): TidyUpView {
  return { setting: { on: true, every: 'night' }, last: null, running: false, turnedOff: null, error: null, ...overrides }
}

export function makeBotOverview(overrides: Partial<BotOverview> = {}): BotOverview {
  return {
    botId: 'b1',
    unread: false,
    lastActivityAt: null,
    replying: false,
    needsYou: 0,
    working: 0,
    pending: [],
    ...overrides,
  }
}

export function makeBotItem(overrides: Partial<BotItem> = {}): BotItem {
  return {
    uid: 'it1',
    number: 1,
    owner: { botId: 'b1', name: 'Ana' },
    title: 'Revisar o orçamento',
    description: null,
    doneMeans: null,
    status: 'in_progress',
    chat: { id: 'chat:home1', kind: 'home', title: null },
    madeBy: null,
    question: null,
    closeNote: null,
    wait: null,
    links: [],
    version: 1,
    lastEventId: 'e1',
    othersLastEventId: 'e1',
    snoozedUntil: null,
    snoozed: false,
    lastActivityAt: 1_790_000_000_000,
    createdAt: 1_790_000_000_000,
    updatedAt: 1_790_000_000_000,
    closedAt: null,
    ...overrides,
  }
}

/** The groups of a bot: each one with the items given (and their count); the others empty. */
export function makeBotItemGroups(items: Partial<Record<BotItemGroupId, BotItem[]>> = {}): BotItemGroups {
  const ids: BotItemGroupId[] = ['needs_you', 'working', 'waiting', 'planned', 'snoozed', 'stale', 'closed']
  return Object.fromEntries(ids.map((id) => [id, { items: items[id] ?? [], count: (items[id] ?? []).length }])) as BotItemGroups
}

export function makeBotChat(overrides: Partial<BotChat> = {}): BotChat {
  return {
    id: 'chat:home1',
    sessionId: 'home1',
    title: 'Home Chat',
    lastActivityAt: 1_790_000_000,
    lastAsked: null,
    lastSaid: null,
    home: true,
    self: false,
    closed: false,
    reason: null,
    state: 'waiting',
    unread: false,
    workers: [],
    ...overrides,
  }
}

export function makeDelivery(overrides: Partial<Delivery> = {}): Delivery {
  return {
    id: 1,
    session_id: 's1',
    project_id: 1,
    project_name: 'Loja',
    title: 'Entrega',
    finished_at: 1794916800,
    status: 'done',
    summary_title: null,
    bullets: [],
    error: null,
    ...overrides,
  }
}

export function makeGroup(overrides: Partial<SessionGroup> = {}): SessionGroup {
  return { id: 1, project_id: 1, name: 'Checkout', created_at: 1_790_000_000, ...overrides }
}

export function makeLabel(overrides: Partial<Label> = {}): Label {
  return { id: 1, slug: 'urgente', color: '#ef4444', created_at: 1_790_000_000, ...overrides }
}

type Handler = (init: RequestInit | undefined) => Response | Promise<Response>

/**
 * Stubs `fetch` with handlers keyed by "METHOD url" (e.g. "GET /api/projects").
 * Unknown requests fail the test with a 599 so they are easy to spot.
 */
export function routeFetch(handlers: Record<string, Handler>) {
  return vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${init?.method ?? 'GET'} ${url}`
    const handler = handlers[key]
    if (!handler) return jsonResponse({ detail: `Sem resposta falsa para ${key}` }, 599)
    return handler(init)
  })
}

export function jsonResponse(body: unknown, status = 200): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

export function makeSnapshot(overrides: Partial<import('../types/conversation').SessionSnapshot> = {}) {
  return {
    session_id: 's1',
    project_id: 1,
    title: 'Nova sessão',
    cwd: '/home/vi/dev/loja-online',
    state: 'idle' as const,
    error: null,
    seq: 0,
    items: [],
    prompts: [],
    init: null,
    ...overrides,
  }
}

export function makeEvent(type: string, data: unknown, seq: number, session_id = 's1') {
  return { session_id, seq, type, data }
}

export function makeGitRepo(overrides: Partial<import('../types/api').GitRepo> = {}): import('../types/api').GitRepo {
  return {
    path: '/home/vi/dev/loja-online',
    rel_path: '.',
    branch: 'main',
    detached: false,
    head: 'abc1234',
    changed: { staged: 0, unstaged: 0, untracked: 0 },
    upstream: 'origin/main',
    ahead: 0,
    behind: 0,
    error: null,
    ...overrides,
  }
}

export function makeRepoDetails(
  overrides: Partial<import('../types/api').RepoDetails> = {},
): import('../types/api').RepoDetails {
  return {
    ...makeGitRepo(), files: [], files_truncated: false, commits: [],
    head_sha: 'abc1234abc1234abc1234abc1234abc1234abc12', state: makeRepoState(),
    ...overrides,
  }
}

export function makeRepoCommit(
  overrides: Partial<import('../types/api').RepoCommit> = {},
): import('../types/api').RepoCommit {
  return {
    hash: 'abc1234',
    full_hash: 'abc1234abc1234abc1234abc1234abc1234abc12',
    subject: 'Ajustar o carrinho',
    author: 'Fulano',
    date: '2026-09-30T12:00:00-03:00',
    pushed: true,
    ...overrides,
  }
}

export function makeRepoState(overrides: Partial<import('../types/api').RepoState> = {}): import('../types/api').RepoState {
  return {
    merging: false, merge_head: null, merge_branch: null, merge_message: null, conflicts: [],
    has_hooks: false, read_only: null, no_merge: null, gpgsign: false,
    user_email: 'eu@example.com', remotes: ['origin'],
    ...overrides,
  }
}

export function makeLogCommit(overrides: Partial<import('../types/api').LogCommit> = {}): import('../types/api').LogCommit {
  const full = overrides.full_hash ?? 'abc1234abc1234abc1234abc1234abc1234abc12'
  return {
    hash: full.slice(0, 7), full_hash: full, parents: ['0000000000000000000000000000000000000000'],
    subject: 'Ajustar o carrinho', body: '', author: 'Fulano', email: 'fulano@example.com',
    date: '2026-09-30T12:00:00-03:00', pushed: true,
    ...overrides,
  }
}

export function makeRepoLog(overrides: Partial<import('../types/api').RepoLog> = {}): import('../types/api').RepoLog {
  return {
    ref: 'refs/heads/main', branch: 'main', upstream: 'origin/main', upstream_sha: null,
    head_sha: null, direction: 'all', next_skip: null, incoming_has_more: false,
    commits: [], has_more: false, incoming: [], incoming_count: 0, outgoing_count: 0,
    ...overrides,
  }
}

export function makeBranchList(overrides: Partial<import('../types/api').BranchList> = {}): import('../types/api').BranchList {
  return {
    current: 'refs/heads/main',
    local: [
      { name: 'main', ref: 'refs/heads/main', sha: 'abc1234', date: '2026-09-30T12:00:00-03:00', upstream: 'origin/main' },
      { name: 'feat/relatorios', ref: 'refs/heads/feat/relatorios', sha: 'def5678', date: '2026-09-29T12:00:00-03:00', upstream: null },
    ],
    remote: [
      { name: 'origin/main', ref: 'refs/remotes/origin/main', sha: 'abc1234', date: '2026-09-30T12:00:00-03:00', upstream: null },
    ],
    ...overrides,
  }
}

/** Key of `routeFetch` for GET /git/log, in the order `getRepoLog` builds the query. */
export function logUrl(projectId: number, repo: string, skip = 0, ref: string | null = null, limit?: number): string {
  const query = new URLSearchParams({ repo, skip: String(skip) })
  if (ref) query.set('ref', ref)
  if (limit !== undefined) query.set('limit', String(limit))
  query.set('include_incoming', 'false')
  return `GET /api/projects/${projectId}/git/log?${query}`
}

export function makeDockRow(overrides: Partial<import('../types/api').DockRow> = {}): import('../types/api').DockRow {
  return {
    dispatchId: 'ctx_1',
    taskId: 'task_1',
    title: 'Escrever o teste',
    dispatchStatus: 'dispatched',
    workerState: 'ready',
    presence: 'resting',
    sessionId: 'w1',
    agent: 'claude',
    progressNote: null,
    progressUpdatedAt: null,
    dispatchedAt: Math.floor(Date.now() / 1000),
    questionOpen: false,
    approvalsOpen: 0,
    failedAt: null,
    lastFailure: null,
    ...overrides,
  }
}

export function makeAutomationRun(overrides: Partial<AutomationRun> = {}): AutomationRun {
  return {
    id: 'run1',
    automationId: 'a1',
    runNumber: 1,
    title: null,
    scheduledFor: null,
    status: 'completed',
    trigger: 'scheduled',
    sessionId: null,
    messageId: null,
    outputSnapshot: null,
    outputTruncated: false,
    precheckResult: null,
    error: null,
    errorCode: null,
    errorParams: null,
    event: null,
    occurrenceCount: 1,
    lastOccurrenceAt: null,
    sentAgain: false,
    startedAt: null,
    dispatchedAt: null,
    createdAt: 1_790_000_000_000,
    ...overrides,
  }
}

/** An automation of the bot `b1` that runs every day at 08:30 (the next run is not set: pass `nextRunAt`). */
export function makeAutomation(overrides: Partial<Automation> = {}): Automation {
  return {
    id: 'a1',
    name: 'Resumo diário',
    prompt: 'Resuma os PRs abertos.',
    precheck: null,
    bot: { botId: 'b1', runsIn: 'new', resultsTo: 'chat' },
    projectId: null,
    workspacePath: null,
    reuseSession: false,
    model: null,
    effort: null,
    on: null,
    once: null,
    schedule: 'Todo dia às 08:30',
    rrule: 'FREQ=DAILY;BYHOUR=8;BYMINUTE=30',
    dtstart: 1_790_000_000_000,
    timezone: 'America/Sao_Paulo',
    timezoneExplicit: false,
    enabled: true,
    nextRunAt: null,
    lastRunAt: null,
    missedRunGraceMinutes: 15,
    cancelledWaitAt: null,
    createdAt: 1_790_000_000_000,
    updatedAt: 1_790_000_000_000,
    lastRun: null,
    ...overrides,
  }
}
