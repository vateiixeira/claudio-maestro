import { workOf, type WorkId } from '../identity'
import type { ConversationItem, ToolItem } from '../types/conversation'
import { workRow, workStatus, type WorkStatus } from './work'
import type { Turn } from './turns'

// The score of a turn: one line per kind of work and one note per step, at the time it began and as long as it lasted.

export interface ScoreNote {
  /** The item it stands for. */
  id: string
  work: WorkId
  /** Unix seconds. The history says when each step began; it ends when the next thing of the turn begins. */
  at: number
  end: number
  status: WorkStatus
  /** What the step did, in one line; code when `mono`. */
  text: string
  mono: boolean
}

export interface ScoreLane {
  work: WorkId
  notes: ScoreNote[]
}

export interface Score {
  start: number
  end: number
  lanes: ScoreLane[]
  /** Every note in the order it began: the order of the arrow keys. */
  notes: ScoreNote[]
}

const CODEX_WORK: Record<string, WorkId> = {
  'Codex: alterações em arquivos': 'edit', 'Codex: subagente': 'agent', 'Codex: colaboração': 'agent',
}
export const stepWork = (item: ToolItem): WorkId => CODEX_WORK[item.name] ?? workOf(item.name)

const LANES: WorkId[] = ['think', 'read', 'search', 'web', 'edit', 'command', 'agent', 'connector', 'tasks', 'other']

function itemsOf(turn: Turn): ConversationItem[] {
  return turn.entries.flatMap((entry) => (entry.kind === 'group' ? entry.items : [entry.item]))
}

/**
 * The score of a turn, or null when the history does not say when its steps began (or it had none). `now` is the end of a
 * turn that still runs; `endedAt` the end of one that is over, when known.
 */
export function scoreOf(turn: Turn, options: { sessionActive: boolean; waiting?: ReadonlySet<string>; now?: number; endedAt?: number | null }): Score | null {
  const items = itemsOf(turn)
  const times = items.map((item) => item.at).filter((at): at is number => at != null)
  const steps = items.filter((item): item is ToolItem | Extract<ConversationItem, { type: 'text' | 'thinking' }> =>
    item.at != null && (item.type === 'tool' || (item.type === 'thinking' && item.text.trim() !== '')))
  if (!steps.length) return null
  const start = Math.min(turn.user?.at ?? Infinity, ...times)
  // A notice is not work of the agent: in the chat of a bot, what arrives by itself hours later still joins the last turn.
  const worked = items.filter((item) => item.type !== 'notice').map((item) => item.at).filter((at): at is number => at != null)
  const end = Math.max(...worked, options.endedAt ?? 0, options.now ?? 0)
  // Steps that began together (a batch) end together: at the first thing that began after them.
  const starts = [...new Set(times)].sort((a, b) => a - b)
  const next = new Map(starts.map((time, index) => [time, starts[index + 1] ?? end]))
  const after = (at: number) => next.get(at) ?? end
  const notes = steps.map((item): ScoreNote => {
    const at = item.at!
    if (item.type !== 'tool') return { id: item.id, work: 'think', at, end: after(at), status: 'ok', text: item.text.trim().split('\n', 1)[0]!, mono: false }
    const row = workRow(item, options.sessionActive, options.waiting)
    const status = workStatus(item, options.sessionActive, options.waiting)
    const live = status === 'running' || status === 'waiting'
    const until = live ? end : item.subagent?.usage?.duration_ms ? at + item.subagent.usage.duration_ms / 1000 : after(at)
    return { id: item.id, work: stepWork(item), at, end: Math.min(Math.max(at, until), end), status, text: row.desc, mono: row.mono }
  }).sort((a, b) => a.at - b.at)
  const lanes = LANES.map((work) => ({ work, notes: notes.filter((note) => note.work === work) })).filter((lane) => lane.notes.length > 0)
  return { start, end, lanes, notes }
}
