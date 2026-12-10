import { reactive } from 'vue'
import type { BotItemDecision, BotItemQuestionView } from '../types/api'

// The answers to an item's question. The bot asks one to five decisions; the person answers with a quick reply, in their own
// words, or by ticking several. What the backend matches is the text of the comment (`items_store.open_ask`): with one decision
// the label alone, with several one `<first line of the question> → <answer>` line per decision, so the rules here mirror it.

/** What the person picked for a decision: a label or their own words, or, for a `multi` decision, the labels (and their words). */
export type AskPick = string | string[]

/**
 * A question's first line with words, as plain words: how an answer line names it. The same algorithm as
 * `items_store.question_line`, which finds an answer by this name.
 */
export function questionLine(prompt: string): string {
  for (const line of prompt.split('\n')) {
    const plain = line
      .trim()
      .replace(/^(#{1,6}|>|[-*+]|\d+[.)])\s+/, '')
      .replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1')
      .replace(/(\*\*|__)(.+?)\1/g, '$2')
      .replace(/`([^`]*)`/g, '$1')
      .trim()
    if (plain) return plain
  }
  return ''
}

function pickWords(pick: AskPick | undefined): string {
  if (pick === undefined) return ''
  return typeof pick === 'string' ? pick.trim() : pick.map((word) => word.trim()).filter(Boolean).join(', ')
}

/** The words of one pick as they read in an answer (a `multi` pick joined with ", "); empty when there is none. */
export function pickText(pick: AskPick | undefined): string {
  return pickWords(pick)
}

/**
 * The text of the comment that answers. With one decision it is the answer itself; with several, one `<question> → <answer>`
 * line per decision that has one, in the order of the decisions (an open decision with no pick is left out).
 */
export function answerText(decisions: readonly BotItemDecision[], picks: ReadonlyMap<number, AskPick>): string {
  const lines: string[] = []
  decisions.forEach((decision, index) => {
    const words = pickWords(picks.get(index))
    if (!words) return
    lines.push(decisions.length === 1 ? words : `${questionLine(decision.prompt)} → ${words}`)
  })
  return lines.join('\n')
}

/** The question lines of the open decisions that stayed without an answer: the backend closes them with the answer. */
export function skippedLines(decisions: readonly BotItemDecision[], open: readonly number[], picks: ReadonlyMap<number, AskPick>): string[] {
  const lines: string[] = []
  for (const index of open) {
    const decision = decisions[index]
    if (decision && !pickWords(picks.get(index))) lines.push(questionLine(decision.prompt))
  }
  return lines
}

export interface AskOption {
  label: string
  detail?: string
  recommended: boolean
}

/** The options of a decision, the recommended one first and the others in the bot's order. */
export function orderedOptions(decision: BotItemDecision): AskOption[] {
  const options = decision.options.map((option, index): AskOption => ({
    label: option.label,
    ...(option.detail ? { detail: option.detail } : {}),
    recommended: decision.recommended === index,
  }))
  return [...options.filter((option) => option.recommended), ...options.filter((option) => !option.recommended)]
}

/**
 * What the bot wrote around its decisions. The `text` of the question is that context followed by every decision with its
 * options (`items_store.ask_text`), and the decisions are drawn as rows, so only what comes before the first one is text.
 */
export function questionContext(text: string, decisions: readonly BotItemDecision[]): string {
  const first = decisions[0]
  if (!first) return text.trim()
  const head = decisions.length > 1 ? `1. ${first.prompt}` : first.prompt
  const at = text.indexOf(head)
  return at < 0 ? '' : text.slice(0, at).trim()
}

// --- What the person picked and has not sent yet ---------------------------------------------------------

export interface HeldAnswers {
  /** Per index of the decision. */
  picks: Record<number, AskPick>
  /** The decisions the person chose to skip. */
  skips: number[]
}

// By `uid:eventId`: a new question of the item is another key, so the picks made for the one it replaced stay where they were
// and are never sent for the new one. Held in the module, not in the component, so they survive the screen reading the item again.
const held = reactive(new Map<string, HeldAnswers>())
const EMPTY: HeldAnswers = Object.freeze({ picks: Object.freeze({}), skips: Object.freeze([]) }) as unknown as HeldAnswers
const keyOf = (uid: string, eventId: string) => `${uid}:${eventId}`

export function heldOf(uid: string, eventId: string): HeldAnswers {
  return held.get(keyOf(uid, eventId)) ?? EMPTY
}

/** Keeps the pick of a decision (it is no longer skipped). */
export function holdPick(uid: string, eventId: string, index: number, pick: AskPick): void {
  const before = heldOf(uid, eventId)
  held.set(keyOf(uid, eventId), { picks: { ...before.picks, [index]: pick }, skips: before.skips.filter((skipped) => skipped !== index) })
}

/** Skips a decision (its pick, if any, is dropped). */
export function holdSkip(uid: string, eventId: string, index: number): void {
  const before = heldOf(uid, eventId)
  const { [index]: _dropped, ...picks } = before.picks
  held.set(keyOf(uid, eventId), { picks, skips: [...before.skips.filter((skipped) => skipped !== index), index] })
}

/** Forgets what was held for a question (it was answered, or the item went away). */
export function dropHeld(uid: string, eventId: string): void {
  held.delete(keyOf(uid, eventId))
}

export function heldPicks(answers: HeldAnswers, only?: readonly number[]): Map<number, AskPick> {
  const picks = new Map<number, AskPick>()
  for (const [key, pick] of Object.entries(answers.picks)) {
    const index = Number(key)
    if (!only || only.includes(index)) picks.set(index, pick)
  }
  return picks
}

// The question each item showed last, to tell that the bot asked another one meanwhile (not reactive: it is only read when the
// question changes).
const seen = new Map<string, BotItemQuestionView>()

/** Notes the question the item shows now; gives the one it showed before when the bot has replaced it with another. */
export function noteQuestion(uid: string, question: BotItemQuestionView | null): BotItemQuestionView | null {
  const before = seen.get(uid)
  if (!question) {
    seen.delete(uid)
    return null
  }
  seen.set(uid, question)
  return before && before.eventId !== question.eventId ? before : null
}

/** For the tests: forgets everything held and seen. */
export function resetHeld(): void {
  held.clear()
  seen.clear()
}
