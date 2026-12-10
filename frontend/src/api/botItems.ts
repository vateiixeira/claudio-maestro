import type { BotItem, BotItemGroups, BotItemShow, BotItemStatus, BotItemWrite } from '../types/api'
import { fetchBlob, request } from './http'

const at = (botId: string) => `/api/bots/${encodeURIComponent(botId)}`
const itemAt = (ref: string | number) => `/api/bot-items/${encodeURIComponent(String(ref))}`

// Every refusal is `detail: {code, message}`: the screen shows the message and decides by `ApiError.data.code`
// (`item_changed`, `item_closed`, `bots_disabled`, `bot_paused`, `not_found`, `bot_not_found`).
// `ref` is the number of an item or its uid.

/** The items of a bot in the groups of the Items tab (the summaries; `closed` holds the newest 50 and counts them all). */
export function getItemGroups(botId: string): Promise<BotItemGroups> {
  return request('GET', `${at(botId)}/items`)
}

export interface ListItemsQuery {
  status?: BotItemStatus[]
  /** Closed ones too. */
  all?: boolean
  /** Id of a chat of the bot (`chat:…`). */
  chat?: string
  limit?: number
  cursor?: string
}

/** A page of the bot's items, the latest change first. `next_cursor` is null at the end. */
export function listItems(botId: string, query: ListItemsQuery = {}): Promise<{ items: BotItem[]; next_cursor: string | null }> {
  const params = new URLSearchParams()
  for (const status of query.status ?? []) params.append('status', status)
  if (query.all !== undefined) params.set('all', String(query.all))
  if (query.chat) params.set('chat', query.chat)
  if (query.limit !== undefined) params.set('limit', String(query.limit))
  if (query.cursor) params.set('cursor', query.cursor)
  const text = params.toString()
  return request('GET', `${at(botId)}/items/list${text ? `?${text}` : ''}`)
}

/** The Needs you items of every bot, neither stale nor snoozed, the oldest first. */
export function getNeedsYouItems(): Promise<BotItem[]> {
  return request('GET', '/api/bot-items/needs-you')
}

/** One item in full and its events after `after` (`e41`), at most 50. */
export function showItem(ref: string | number, after?: string): Promise<BotItemShow> {
  return request('GET', `${itemAt(ref)}${after ? `?${new URLSearchParams({ after })}` : ''}`)
}

export interface CommentBody {
  text: string
  /** Base64 images, as in the messages of a conversation; up to 20, 50 MB each, 64 MB together. */
  images?: { media_type: string; data: string }[]
  /** A comment of its own that answers nothing. */
  plain?: boolean
  /** The event of the question the screen showed (`e41`): refused when the bot asked something newer. */
  answers?: string
  /** Question lines the answer leaves open. */
  skipped?: string[]
  /** The same id again gives back the comment already made. */
  request_id?: string
}

/** The person's comment on an item; while the bot asks, it is the answer (unless `plain`). */
export function commentItem(ref: string | number, body: CommentBody): Promise<BotItemWrite> {
  return request('POST', `${itemAt(ref)}/comments`, body)
}

export interface StatusBody {
  /** 1 to 200 item numbers. */
  numbers: number[]
  status: BotItemStatus
  /** What a Waiting item waits on: one line, up to 200 characters. */
  note?: string
  /** The close note of Done and Canceled. */
  reason?: string
  comment?: string
}

/** Moves items to a status from any status (a closed one is reopened). One answer per item. */
export function setItemsStatus(body: StatusBody): Promise<BotItemWrite[]> {
  return request('POST', '/api/bot-items/status', body)
}

/** Cancels the stale items of the bot, with the reason the bot is told. */
export function cancelStaleItems(botId: string): Promise<BotItemWrite[]> {
  return request('POST', '/api/bot-items/stale-cancel', { bot_id: botId })
}

/** Snoozes an item until `until` (ms epoch, at most 366 days ahead); `null` brings it back. `seen_event` is the newest event shown (required unless `until` is null). */
export function snoozeItem(ref: string | number, body: { until: number | null; seen_event?: string }): Promise<BotItemWrite> {
  return request('POST', `${itemAt(ref)}/snooze`, body)
}

/** The Items tab was opened: what the person has seen moves to the newest event. The cursor is the server's. */
export function markItemsOpened(botId: string): Promise<{ cursor: number }> {
  return request('POST', `${at(botId)}/items/opened`)
}

/** The path of a comment's image: the route needs `X-Maestro`, so it is read as a blob (`fetchCommentImage`), not put in an `<img src>`. */
export function commentImageUrl(ref: string | number, eventId: string, index: number): string {
  return `${itemAt(ref)}/events/${encodeURIComponent(eventId)}/images/${index}`
}

export function fetchCommentImage(ref: string | number, eventId: string, index: number, signal?: AbortSignal): Promise<Blob> {
  return fetchBlob(commentImageUrl(ref, eventId, index), signal)
}
