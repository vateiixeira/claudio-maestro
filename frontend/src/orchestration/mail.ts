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
 * Who sent it: the coordinator (`run:<id>`) or a worker (`dispatch:<id>`), named by the title of its Task when
 * `titleOf` knows the dispatch and by the id otherwise. Any other address shows as it came.
 */
export function senderLabel(from: string, titleOf: (dispatchId: string) => string | undefined): string {
  if (from.startsWith('run:')) return 'Coordenador'
  if (from.startsWith('dispatch:')) {
    const id = from.slice('dispatch:'.length)
    return titleOf(id) ?? id
  }
  return from
}
