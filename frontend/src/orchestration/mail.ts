import type { CoordinatorDock } from '../types/api'
import type { OriginMessage } from '../types/conversation'

/** The word the row shows for the type of a message of the mail of agents; an unknown type shows as it came. */
const TYPE_WORDS: Record<string, string> = {
  worker_done: 'Relato',
  status: 'Status',
  escalation: 'Alerta',
  question: 'Pergunta',
  answer: 'Resposta',
  dispatch: 'Task',
  handoff: 'Repasse',
}

export const typeWord = (type: string): string => TYPE_WORDS[type] ?? type

/** Messages a card shows one by one; a bigger batch shows this many and "+n". */
export const MAIL_ROWS = 5

/**
 * Who sent it: the coordinator (`run:<id>`), a worker (`dispatch:<id>`), named by the title of its Task when
 * `titleOf` knows the dispatch and by the id otherwise, or a bot (`bot:<id>`) or the Maestro on a bot's behalf
 * (`maestro:<id>`), named by `botNameOf` and never by the address. Any other address shows as it came.
 */
export function senderLabel(
  from: string,
  titleOf: (dispatchId: string) => string | undefined,
  botNameOf: (ref: string) => string | undefined = () => undefined,
): string {
  if (from.startsWith('bot:')) return botNameOf(from.slice('bot:'.length)) ?? 'Bot'
  if (from.startsWith('maestro:')) return botNameOf(from.slice('maestro:'.length)) ?? 'Maestro'
  if (from.startsWith('run:')) return 'Quem coordena'
  if (from.startsWith('dispatch:')) {
    const id = from.slice('dispatch:'.length)
    return titleOf(id) ?? id
  }
  return from
}

/**
 * The title of the Task of each Dispatch of a coordinator conversation. The dock rows only carry the Dispatches still
 * open, and a worker's report settles its Dispatch in the same transaction as the message, so the `start` entries of the
 * timeline (one per worker of the Runs of the conversation) complete the map.
 */
export function dispatchTitles(dock: Pick<CoordinatorDock, 'rows' | 'timeline'> | null | undefined): Map<string, string> {
  const titles = new Map<string, string>()
  if (!dock) return titles
  for (const entry of dock.timeline) if (entry.kind === 'start') titles.set(entry.dispatchId, entry.title)
  for (const row of dock.rows) titles.set(row.dispatchId, row.title)
  return titles
}

/** What a turn that starts with a card of the mail of agents is called: sender, type word and subject of the first message. */
export function mailTurnLabel(messages: OriginMessage[], titleOf: (dispatchId: string) => string | undefined): string | null {
  const first = messages[0]
  if (!first) return null
  return [senderLabel(first.from, titleOf), typeWord(first.type), first.subject].filter(Boolean).join(', ')
}
