import type { ConversationItem, ToolItem, UserItem } from '../types/conversation'
import { waitEndedIsCovered } from '../automations/waitState'
import { TASK_TOOLS } from './tasks'

export const EDIT_TOOLS = new Set(['Edit', 'Write', 'MultiEdit'])
export const SEARCH_TOOLS = new Set(['Grep', 'Glob', 'WebSearch', 'WebFetch'])
export const AGENT_TOOLS = new Set(['Agent', 'Task', 'Codex: subagente'])

export function isAgentTool(item: ToolItem): boolean {
  // Older Codex histories gave collaboration calls the same name as an agent.
  return AGENT_TOOLS.has(item.name)
    && !(item.name === 'Codex: subagente' && typeof item.input.tool === 'string')
}

/** An edit that went through: it has a result and the result is not an error. The one rule behind every "files changed" count. */
export const editSucceeded = (item: ToolItem): boolean => !item.streaming && item.result != null && !item.result.is_error

/**
 * One row of the assistant's rail: a single item (text, thinking, notice, question or
 * plan), or a group, the work block: everything Claude did between two statements. A group's id
 * is its first item's id, so it keeps its state while it grows.
 */
export type TurnEntry =
  | { kind: 'item'; item: ConversationItem }
  | { kind: 'group'; id: string; items: ToolItem[] }

/** Tools that ask the user something: they are shown by themselves, never inside a work block. */
const ASK_TOOLS = new Set(['AskUserQuestion', 'ExitPlanMode'])

/**
 * Work is any tool call (read, search, edit, command, other tool, subagent), failed or still
 * waiting for permission. Questions and plans are not: they stand on their own.
 */
function isWork(item: ConversationItem): item is ToolItem {
  return item.type === 'tool' && !ASK_TOOLS.has(item.name)
}

function isTaskCall(item: ConversationItem): item is ToolItem {
  return item.type === 'tool' && TASK_TOOLS.has(item.name)
}

/**
 * Tidies the thinking in a list of items: a finished thought with no text is dropped,
 * and consecutive thoughts become one (texts joined by a blank line, the first one's id
 * so the block keeps its state, `streaming` of the last). Never mutates the input.
 */
export function tidyThinking(items: ConversationItem[]): ConversationItem[] {
  const out: ConversationItem[] = []
  for (const item of items) {
    if (item.type !== 'thinking') {
      out.push(item)
      continue
    }
    if (!item.streaming && !item.text.trim()) continue
    const prev = out[out.length - 1]
    if (prev?.type === 'thinking') {
      const text = [prev.text, item.text].filter((t) => t.trim()).join('\n\n')
      out[out.length - 1] = { ...prev, text, streaming: item.streaming }
    } else out.push(item)
  }
  return out
}

function groupEntries(items: ConversationItem[]): TurnEntry[] {
  items = tidyThinking(items)
  const entries: TurnEntry[] = []
  let run: ToolItem[] = []
  const flush = () => {
    if (run.length) entries.push({ kind: 'group', id: run[0]!.id, items: run })
    run = []
  }
  for (const item of items) {
    if (isWork(item)) {
      run.push(item)
      continue
    }
    flush()
    entries.push({ kind: 'item', item })
  }
  flush()
  return entries
}

export interface Turn {
  /** 1-based position in the conversation. */
  number: number
  /** The message that opened the turn; null for items before the first message. */
  user: UserItem | null
  entries: TurnEntry[]
  /**
   * The task tool calls of the turn (TodoWrite, TaskCreate, TaskUpdate), in order. They are no
   * entries of the rail: the task list at the foot of the turn is their record.
   */
  taskCalls: ToolItem[]
}

/** Splits the top-level items into turns, each opened by a user message. */
export function buildTurns(items: ConversationItem[]): Turn[] {
  const turns: { number: number; user: UserItem | null; items: ConversationItem[]; taskCalls: ToolItem[] }[] = []
  let current: (typeof turns)[number] | null = null
  for (const item of items) {
    // The card that says a wait ended only updates the line of that wait: with the line in the chat it has no row of its own.
    if (item.type === 'notice' && item.automation_card?.presentation === 'wait-ended' && waitEndedIsCovered(items, item.automation_card)) continue
    if (item.type === 'user') {
      current = { number: turns.at(-1)?.user ? turns.at(-1)!.number + 1 : 1, user: item, items: [], taskCalls: [] }
      turns.push(current)
      continue
    }
    if (!current) {
      current = { number: 1, user: null, items: [], taskCalls: [] }
      turns.push(current)
    }
    if (isTaskCall(item)) current.taskCalls.push(item)
    else current.items.push(item)
  }
  return turns.map(({ number, user, items, taskCalls }) => ({ number, user, entries: groupEntries(items), taskCalls }))
}

export interface TurnSummary {
  /** Tool calls in the turn, including those inside subagents. */
  actions: number
  /** Distinct `file_path` of the edits that went through. */
  files: number
}

export function turnSummary(turn: Turn, childrenOf: (toolUseId: string) => ConversationItem[]): TurnSummary {
  let actions = 0
  const files = new Set<string>()
  // A subagent's file write is both a row of the turn and an action in the subagent's card.
  const seen = new Set<string>()
  const visit = (item: ConversationItem) => {
    if (item.type !== 'tool' || seen.has(item.id)) return
    seen.add(item.id)
    actions++
    const path = item.input.file_path
    if (EDIT_TOOLS.has(item.name) && editSucceeded(item) && typeof path === 'string' && path) files.add(path)
    childrenOf(item.tool_use_id).forEach(visit)
  }
  turn.entries.forEach((e) => (e.kind === 'group' ? e.items.forEach(visit) : visit(e.item)))
  return { actions, files: files.size }
}

/**
 * What a rail node draws. `text`, `task` (a card that stands alone: question, plan),
 * `info` and `warning` are a plain dot; `thinking` and the kinds of action get an icon; `running`,
 * `waiting` (needs the user) and `error` are states, and they win over the kind.
 */
export type NodeKind =
  | 'text' | 'thinking' | 'read' | 'search' | 'bash' | 'edit' | 'task' | 'tool' | 'agent'
  | 'running' | 'waiting' | 'error' | 'warning' | 'info'

export function toolRunning(item: ToolItem, sessionActive: boolean): boolean {
  if (item.subagent) return item.subagent.status === 'running'
  // A background command ran at launch; what matters is the task, not the launch result.
  if (item.background) return item.background.status === 'running'
  return item.streaming || (!item.result && !item.result_missing && sessionActive)
}

/**
 * Which rail node an item gets. `waiting` holds the `tool_use_id`s of the requests the user has
 * yet to answer; the item they belong to waits for the user, whatever it is doing.
 */
export function nodeKind(item: ConversationItem, sessionActive: boolean, waiting?: ReadonlySet<string>): NodeKind {
  switch (item.type) {
    case 'text':
      return 'text'
    case 'thinking':
      return 'thinking'
    case 'notice':
      return item.level
    case 'user':
      return 'text'
  }
  if (waiting?.has(item.tool_use_id)) return 'waiting'
  if (item.result?.is_error || item.subagent?.status === 'failed' || item.background?.status === 'failed') return 'error'
  if (toolRunning(item, sessionActive)) return 'running'
  if (isAgentTool(item)) return 'agent'
  if (item.name === 'Read') return 'read'
  if (SEARCH_TOOLS.has(item.name)) return 'search'
  if (item.name === 'Bash') return 'bash'
  if (EDIT_TOOLS.has(item.name)) return 'edit'
  if (ASK_TOOLS.has(item.name)) return 'task'
  return 'tool'
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`

/** "3 passos, 1 arquivo alterado" (files omitted when zero). */
export function summaryText(summary: TurnSummary): string {
  const parts = [plural(summary.actions, 'passo', 'passos')]
  if (summary.files) parts.push(plural(summary.files, 'arquivo alterado', 'arquivos alterados'))
  return parts.join(', ')
}

/** Whether the item is drawn as a bubble of the person: not what the Maestro wrote for it, nor a command run in the terminal. */
export function isOwnMessage(item: UserItem | null): boolean {
  if (!item || item.kickoff || item.terminal_run) return false
  if (item.origin?.kind === 'orchestration' || item.origin?.kind === 'automation_run' || item.origin?.kind === 'automation_result') return false
  return !!(item.text || item.images?.length || item.terminal_snippets?.length)
}
