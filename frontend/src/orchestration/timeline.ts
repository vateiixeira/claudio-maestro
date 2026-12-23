import type { Turn } from '../conversation/turns'
import type { DockTimelineEntry } from '../types/api'

/** Entries of the timeline that go after the item at `slot` of a turn (`-1`: right after the person's message). */
export type TurnMarks = Record<number, DockTimelineEntry[]>

/** No lines for a turn: one shared object, so a conversation with no timeline allocates nothing per turn. */
export const NO_MARKS: TurnMarks = Object.freeze({})
const NO_PLACES: readonly TurnMarks[] = Object.freeze([])

/** The marks of turn `index`; a turn `placeTimeline` left out has none. */
export const marksFor = (placed: readonly TurnMarks[], index: number): TurnMarks => placed[index] ?? NO_MARKS

/**
 * Where each entry of the timeline goes in the conversation: after the last item that is not newer than the entry
 * (`at` in Unix seconds on both sides). Returns the `TurnMarks` of the turns (read one with `marksFor`; with no timeline it is a shared empty list and nothing is built). Items with no time are no reference. An
 * entry older than every item goes right after the message that opens the first turn; one newer than everything, to the
 * end of the last turn. `timeline` is in the order of the backend (oldest first) and each slot keeps that order.
 */
export function placeTimeline(turns: Turn[], timeline: DockTimelineEntry[]): readonly TurnMarks[] {
  // The common case (any conversation that is not a coordinator): the `turns` of the thread recompute on every streamed item.
  if (!timeline.length || !turns.length) return NO_PLACES
  const placed: TurnMarks[] = turns.map(() => ({}))
  const refs: { at: number; turn: number; slot: number }[] = []
  turns.forEach((turn, t) => {
    if (turn.user?.at != null) refs.push({ at: turn.user.at, turn: t, slot: -1 })
    turn.entries.forEach((entry, slot) => {
      const times = entry.kind === 'group' ? entry.items.map((i) => i.at) : [entry.item.at]
      for (const at of times) if (at != null) refs.push({ at, turn: t, slot })
    })
  })
  const last = turns.length - 1
  for (const entry of timeline) {
    let where: { turn: number; slot: number }
    if (!refs.length) where = { turn: last, slot: turns[last]!.entries.length - 1 }
    else {
      let found: (typeof refs)[number] | undefined
      for (const ref of refs) if (ref.at <= entry.at) found = ref
      where = found ?? { turn: 0, slot: -1 }
    }
    const marks = placed[where.turn]!
    ;(marks[where.slot] ??= []).push(entry)
  }
  return placed
}

export function hasMarks(marks: TurnMarks | undefined): boolean {
  return !!marks && Object.keys(marks).length > 0
}

/** "Permitir Bash?" is the title of the request; the sentences of the timeline name only what was allowed ("Bash"). */
function subject(title: string | null): string {
  const bare = (title ?? '').replace(/^Permitir\s+/i, '').replace(/\?\s*$/, '').trim()
  return bare || 'o pedido'
}

const upper = (text: string) => text.charAt(0).toUpperCase() + text.slice(1)

/** The sentence of an entry and, when it has one, a second line. */
export function timelineText(entry: DockTimelineEntry): { text: string; detail: string | null } {
  if (entry.kind === 'start') {
    return { text: `${entry.followUp ? 'Novo pedido ao ajudante' : 'Ajudante começou'}, ${entry.title}`, detail: null }
  }
  const what = `${subject(entry.title)}${entry.taskTitle ? ` para ${entry.taskTitle}` : ''}`
  const verb = entry.decision === 'allow' ? 'permitiu' : entry.decision === 'deny' ? 'negou' : 'respondeu'
  switch (entry.by) {
    case 'person':
      return { text: `Você ${verb} ${what}`, detail: null }
    case 'coordinator':
      return { text: `Quem coordena ${verb} ${what}`, detail: entry.reason ? `Motivo: ${entry.reason}` : null }
    case 'worker_chat':
      return { text: `${upper(what)} respondido na conversa do ajudante`, detail: null }
    default:
      return { text: `${upper(what)} fechado: o ajudante terminou`, detail: null }
  }
}
