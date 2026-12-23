import type { BackgroundItem, Session } from '../types/api'
import { planVisible } from '../components/plan/planText'
import { waitingReason } from '../conversationList'
import { needsYou } from './needsYou'
import { toolLabel } from './tool'

export type ActivityKind =
  | 'waiting' | 'plan' | 'stalled' | 'long_tool' | 'command' | 'subagent' | 'action' | 'background' | 'summary'

export interface RowActivity {
  kind: ActivityKind
  text: string
  /** More about it, for the hover hint (the first thing running in the background). */
  title?: string
}

const minutesSince = (since: number, now: number) => Math.max(1, Math.floor((now - since) / 60))

function clockTime(epoch: number): string {
  const d = new Date(epoch * 1000)
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

const KIND_WORDS: Record<BackgroundItem['kind'], [string, string]> = {
  command: ['comando', 'comandos'],
  monitor: ['monitor', 'monitores'],
  subagent: ['ajudante', 'ajudantes'],
}

/** "2 comandos · 1 subagente · desde 14:02": what still runs after the turn, and since when. */
export function backgroundText(items: BackgroundItem[]): string {
  const counts = (['command', 'monitor', 'subagent'] as const)
    .map((kind) => [kind, items.filter((i) => i.kind === kind).length] as const)
    .filter(([, n]) => n > 0)
    .map(([kind, n]) => `${n} ${KIND_WORDS[kind][n === 1 ? 0 : 1]}`)
  const oldest = Math.min(...items.map((i) => i.since))
  return [...counts, `desde ${clockTime(oldest)}`].join(', ')
}

/**
 * What lasts long enough to need a look, while the session works: a model quiet after its tools answered, a
 * foreground command running for long, or what the turn left running in the background. Null otherwise.
 */
export function attentionActivity(session: Session, now = Date.now() / 1000): RowActivity | null {
  if (session.stalled_since != null) {
    return { kind: 'stalled', text: `Parece parada, ${minutesSince(session.stalled_since, now)} min` }
  }
  if (session.long_tool) {
    const { label, since } = session.long_tool
    return { kind: 'long_tool', text: `Comando há ${minutesSince(since, now)} min, ${label}` }
  }
  const items = session.background_items ?? []
  if (session.display_state === 'background' && items.length > 0) {
    return { kind: 'background', text: backgroundText(items), title: items[0]!.label }
  }
  return null
}

const COMMAND_PREFIX = 'Bash: '
const SUBAGENT_PREFIXES = ['Agent: ', 'Task: ']

/**
 * The one line a conversation row shows about what is going on: a request to the user, the plan task, a session
 * that looks stalled or a long command, the last action while running, what runs in the background, the short
 * summary, or nothing.
 */
export function sessionActivity(session: Session, now = Date.now() / 1000): RowActivity | null {
  if (session.display_state === 'waiting' && needsYou(session)) {
    const reason = waitingReason(session)
    if (reason) return { kind: 'waiting', text: reason }
  }
  if (planVisible(session) && session.plan?.current) return { kind: 'plan', text: session.plan.current.title }
  const attention = attentionActivity(session, now)
  if (attention && attention.kind !== 'background') return attention
  if (session.display_state === 'running' && session.last_action) {
    const action = session.last_action
    if (action.startsWith(COMMAND_PREFIX)) return { kind: 'command', text: action.slice(COMMAND_PREFIX.length) }
    const prefix = SUBAGENT_PREFIXES.find((p) => action.startsWith(p))
    if (prefix) return { kind: 'subagent', text: action.slice(prefix.length) }
    return { kind: 'action', text: toolLabel(action) }
  }
  if (attention) return attention
  if (session.digest_short) return { kind: 'summary', text: session.digest_short }
  return null
}
