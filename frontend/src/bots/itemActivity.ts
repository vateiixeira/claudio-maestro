import type { BotItem, BotItemDispatchLink, BotItemEvent } from '../types/api'
import { parseLinkWords } from './itemLinks'
import { formatSnoozeTime } from './itemSnooze'
import { fill } from './texts'
import {
  DISPATCH_ACTIVITY_FINISHED, DISPATCH_ACTIVITY_STARTED, DISPATCH_ACTIVITY_STOPPED, ITEM_ACTIVITY_CANCELED,
  ITEM_ACTIVITY_CHANGED_DESCRIPTION, ITEM_ACTIVITY_CHANGED_DONE_MEANS, ITEM_ACTIVITY_CHANGED_TITLE, ITEM_ACTIVITY_DONE,
  ITEM_ACTIVITY_LINKED, ITEM_ACTIVITY_MADE, ITEM_ACTIVITY_MADE_NEEDS_YOU, ITEM_ACTIVITY_MAESTRO, ITEM_ACTIVITY_MOVED,
  ITEM_ACTIVITY_REOPENED, ITEM_ACTIVITY_SNOOZE_ENDED, ITEM_ACTIVITY_SNOOZED, ITEM_ACTIVITY_SNOOZED_BARE, ITEM_ACTIVITY_UNSNOOZED,
  ITEM_ACTIVITY_YOU, ITEM_NOTE_ANOTHER_AGENT, ITEM_STATUS_CANCELED, ITEM_STATUS_DONE, ITEM_STATUS_NEEDS_YOU,
  ITEM_STATUS_PLANNED, ITEM_STATUS_WAITING, ITEM_STATUS_WORKING,
} from './textsItems'

// The Activity of an item as rows: one line per event in the form "{who} {phrase}" (section 3.3 of the appendix), the comments
// with their text and images, and the lines of the workers (section 7.1), which come from the links of dispatch and not from an event.

export type ActivityRow =
  | { type: 'line'; key: string; at: number; text: string; note: string | null; change: { before: string | null; after: string | null } | null }
  | { type: 'comment'; key: string; at: number; who: string; eventId: string; text: string; images: number }
  | { type: 'worker'; key: string; at: number; text: string; extra: string | null }

const STATUS_NAMES: Record<string, string> = {
  planned: ITEM_STATUS_PLANNED,
  working: ITEM_STATUS_WORKING,
  in_progress: ITEM_STATUS_WORKING,
  waiting: ITEM_STATUS_WAITING,
  needs_you: ITEM_STATUS_NEEDS_YOU,
  done: ITEM_STATUS_DONE,
  canceled: ITEM_STATUS_CANCELED,
}
const CLOSED = ['done', 'canceled']

const FIELD_PHRASES: Record<string, string> = {
  title: ITEM_ACTIVITY_CHANGED_TITLE,
  description: ITEM_ACTIVITY_CHANGED_DESCRIPTION,
  doneMeans: ITEM_ACTIVITY_CHANGED_DONE_MEANS,
}

const text = (value: unknown): string | null => (typeof value === 'string' && value ? value : null)

/** The number inside `e41`. */
export const eventNumber = (id: string): number => Number(id.slice(1)) || 0

export function actorName(event: BotItemEvent, item: BotItem, nameOf: (botId: string) => string | null): string {
  const actor = event.actor
  if (actor.kind === 'owner') return ITEM_ACTIVITY_YOU
  if (actor.kind === 'maestro') return ITEM_ACTIVITY_MAESTRO
  if (actor.botId && actor.botId === item.owner.botId) return item.owner.name ?? nameOf(actor.botId) ?? ITEM_NOTE_ANOTHER_AGENT
  return (actor.botId ? nameOf(actor.botId) : null) ?? ITEM_NOTE_ANOTHER_AGENT
}

function eventRows(event: BotItemEvent, who: string, now: number): ActivityRow[] {
  const data = event.data
  const base = { type: 'line' as const, at: event.at, change: null }
  const line = (suffix: string, words: string, note: string | null = null, change: { before: string | null; after: string | null } | null = null): ActivityRow =>
    ({ ...base, key: `${event.id}${suffix}`, text: `${who} ${words}`, note, change })
  switch (event.kind) {
    case 'made':
      return [line('', data.status === 'needs_you' ? ITEM_ACTIVITY_MADE_NEEDS_YOU : ITEM_ACTIVITY_MADE)]
    case 'status': {
      const to = text(data.to) ?? ''
      const note = text(data.note)
      if (to === 'done') return [line('', ITEM_ACTIVITY_DONE, note)]
      if (to === 'canceled') return [line('', ITEM_ACTIVITY_CANCELED, note)]
      if (CLOSED.includes(text(data.from) ?? '')) return [line('', ITEM_ACTIVITY_REOPENED, note)]
      return [line('', fill(ITEM_ACTIVITY_MOVED, { status: STATUS_NAMES[to] ?? to }), note)]
    }
    case 'edited': {
      const fields = data.fields && typeof data.fields === 'object' ? (data.fields as Record<string, { from?: unknown; to?: unknown }>) : {}
      const rows = Object.keys(fields).filter((key) => key in FIELD_PHRASES).map((key, index) =>
        line(`:${key}`, FIELD_PHRASES[key]!, index === 0 ? text(data.note) : null, { before: text(fields[key]?.from), after: text(fields[key]?.to) }))
      return rows
    }
    case 'linked': {
      // The event keeps the facts of the automations it linked, in the order of their links: the names come from there.
      const facts = Array.isArray(data.automations) ? (data.automations as Array<{ name?: unknown } | null>) : []
      let automations = 0
      const links = (Array.isArray(data.links) ? data.links : [])
        .map((words) => {
          if (typeof words !== 'string') return null
          const name = words.startsWith('automation:') ? text(facts[automations++]?.name) : null
          return parseLinkWords(words, name)
        })
        .filter((view) => view !== null)
      // The workers have lines of their own: an event that only linked workers adds nothing here.
      return links.length ? [line('', fill(ITEM_ACTIVITY_LINKED, { links: links.map((view) => view.label).join(', ') }))] : []
    }
    case 'wait_ended':
      // The backend words it as a whole sentence ("A wait X acordou ..."): no author in front, and nothing when it is not readable.
      return event.words ? [{ ...base, key: event.id, text: event.words, note: null }] : []
    case 'snoozed':
      return [typeof data.until === 'number'
        ? line('', fill(ITEM_ACTIVITY_SNOOZED, { when: formatSnoozeTime(data.until, now) }))
        : line('', ITEM_ACTIVITY_SNOOZED_BARE)]
    case 'unsnoozed':
      // A snooze that ends early has no author worth naming: the question, the close or the move of the person ended it.
      return data.early ? [{ ...base, key: event.id, text: ITEM_ACTIVITY_SNOOZE_ENDED, note: null }] : [line('', ITEM_ACTIVITY_UNSNOOZED)]
    default:
      return []
  }
}

function workerRows(link: BotItemDispatchLink): ActivityRow[] {
  const name = link.title ?? `dispatch:${link.latest ?? link.ref}`
  const rows: ActivityRow[] = []
  if (link.startedAt !== null) {
    rows.push({ type: 'worker', key: `w:${link.ref}:start`, at: link.startedAt, text: `${DISPATCH_ACTIVITY_STARTED} ${name}`, extra: null })
  }
  if (link.settledAt === null) return rows
  if (link.state === 'completed') {
    rows.push({ type: 'worker', key: `w:${link.ref}:end`, at: link.settledAt, text: `${DISPATCH_ACTIVITY_FINISHED} ${name}`, extra: link.report?.subject ?? null })
  } else if (link.state === 'failed' || link.state === 'stopped') {
    rows.push({
      type: 'worker', key: `w:${link.ref}:end`, at: link.settledAt,
      text: `${DISPATCH_ACTIVITY_STOPPED} ${name}${link.reason ? ` - ${link.reason}` : ''}`, extra: null,
    })
  }
  return rows
}

/** The rows of the Activity, oldest first: the events by their number, the lines of the workers by their time. */
export function buildActivity(
  item: BotItem,
  events: readonly BotItemEvent[],
  nameOf: (botId: string) => string | null,
  now: number,
): ActivityRow[] {
  const rows: ActivityRow[] = []
  for (const event of [...events].sort((a, b) => eventNumber(a.id) - eventNumber(b.id))) {
    if (event.kind === 'commented') {
      const images = Array.isArray(event.data.images) ? event.data.images.length : 0
      rows.push({ type: 'comment', key: event.id, at: event.at, who: actorName(event, item, nameOf), eventId: event.id, text: text(event.data.text) ?? '', images })
    } else {
      rows.push(...eventRows(event, actorName(event, item, nameOf), now))
    }
  }
  for (const link of item.links) if (link.kind === 'dispatch') rows.push(...workerRows(link))
  // A stable sort: rows of the same moment keep the order they were made in.
  return rows.map((row, order) => ({ row, order })).sort((a, b) => a.row.at - b.row.at || a.order - b.order).map(({ row }) => row)
}
