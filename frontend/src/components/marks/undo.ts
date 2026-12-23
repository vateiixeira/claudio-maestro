import { errorMessage } from '../../api/http'
import { useNoticeStore } from '../../stores/notice'
import { useSessionsStore } from '../../stores/sessions'
import type { Session, SessionMark } from '../../types/api'

export interface MarkExtra {
  mark_note?: string | null
  mark_until?: number | null
}

const DONE: Record<SessionMark, string> = {
  on_hold: 'Conversa guardada para depois.',
  blocked: 'Conversa marcada como bloqueada.',
  review: 'Conversa marcada para revisar.',
  discarded: 'Conversa descartada.',
}

/** The undo runs long after the click, when the row may be gone: its failure goes to the notice bar too. */
function offerUndo(text: string, undo: () => Promise<void>): void {
  const notice = useNoticeStore()
  notice.show(text, {
    label: 'Desfazer',
    run: async () => {
      try {
        await undo()
      } catch (e) {
        notice.show(`Não deu para desfazer. ${errorMessage(e)}`)
      }
    },
  })
}

/** Puts (or takes) a mark at once and offers "Desfazer", which gives back the mark that was there, with its note and date. */
export async function markWithUndo(session: Session, mark: SessionMark | null, extra?: MarkExtra): Promise<void> {
  const sessions = useSessionsStore()
  const id = session.session_id
  // Read now: the store replaces the session when the answer arrives.
  const before = { mark: session.mark ?? null, note: session.mark_note ?? null, until: session.mark_until ?? null }
  // Without `extra` the store is called with two arguments only.
  await (extra ? sessions.setMark(id, mark, extra) : sessions.setMark(id, mark))
  offerUndo(mark ? DONE[mark] : 'Marcação removida.', () => {
    if (!before.mark) return sessions.setMark(id, null)
    const back: MarkExtra = {}
    if (before.note) back.mark_note = before.note
    // The server refuses a date in the past: the mark comes back without it.
    if (before.until && before.until > Date.now() / 1000) back.mark_until = before.until
    return sessions.setMark(id, before.mark, back)
  })
}

/** Finishes or reopens a conversation at once and offers "Desfazer". */
export async function finishWithUndo(session: Session, finished: boolean): Promise<void> {
  const sessions = useSessionsStore()
  const id = session.session_id
  await sessions.setFinished(id, finished)
  offerUndo(finished ? 'Conversa finalizada.' : 'Conversa reaberta.', () => sessions.setFinished(id, !finished))
}
