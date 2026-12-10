import type { CommentBody } from '../api/botItems'
import { type DraftImage, base64Of } from '../conversation/images'

// A comment of the person on an item, from the moment it is sent. One that did not reach the backend stays in the Activity as
// "Não enviado" until it is sent again (the same `requestId`, so a comment that did go through is never made twice) or dropped.

export interface PendingComment {
  /** Sent with the comment: the backend gives back the comment it already made for the same id. */
  requestId: string
  text: string
  images: DraftImage[]
  /** The event of the question this comment answers (`e41`), or null for a comment of its own. */
  answers: string | null
  /** A comment that answers nothing, under a question that is still open. */
  plain: boolean
  /** Question lines the answer leaves open. */
  skipped: string[]
  /** When the person sent it (ms). */
  at: number
  /** A try is in flight. */
  sending: boolean
}

export function newRequestId(): string {
  return typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
    ? crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`
}

export function commentBodyOf(entry: PendingComment): CommentBody {
  return {
    text: entry.text,
    request_id: entry.requestId,
    ...(entry.images.length ? { images: entry.images.map((image) => ({ media_type: image.mediaType, data: base64Of(image) })) } : {}),
    ...(entry.plain ? { plain: true } : {}),
    ...(entry.answers ? { answers: entry.answers } : {}),
    ...(entry.skipped.length ? { skipped: entry.skipped } : {}),
  }
}

/** What the comment box hands to the page when the person sends. */
export interface CommentDraft {
  text: string
  images: DraftImage[]
  answers: string | null
  plain: boolean
  requestId: string
}

/**
 * What became of a send, which decides what the box does with the draft:
 * - `sent`: the backend took it, the box empties;
 * - `kept`: the backend refused (the question was replaced, the bot is paused...), the box keeps the text and the images;
 * - `queued`: the backend was not reached, the comment waits in the Activity as "Não enviado", the box empties.
 */
export type SendResult = 'sent' | 'kept' | 'queued'
