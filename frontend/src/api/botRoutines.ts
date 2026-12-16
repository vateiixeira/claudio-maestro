import type { TidyUndoResult, TidyUpView, UpNext } from '../types/botRoutines'
import { request } from './http'

const base = '/api/bots'
const at = (botId: string) => `${base}/${encodeURIComponent(botId)}`

// A refusal is `detail: {code, message}`, in Portuguese: the screen shows the message (`ApiError.message`).

/** The Suggestions of the bot with the state of its Look around; `null` while the Look around is off. */
export function getUpNext(botId: string): Promise<UpNext | null> {
  return request('GET', `${at(botId)}/up-next`)
}

/** Starts a suggestion: `ask` is the message the screen puts in the Home Chat as a draft. Nothing is sent. */
export function startSuggestion(botId: string, suggestionId: string): Promise<{ ask: string }> {
  return request('POST', `${at(botId)}/suggestions/${encodeURIComponent(suggestionId)}/start`)
}

export async function dismissSuggestion(botId: string, suggestionId: string): Promise<void> {
  await request('POST', `${at(botId)}/suggestions/${encodeURIComponent(suggestionId)}/dismiss`)
}

/** What is listed stops counting as new. */
export async function markUpNextSeen(botId: string): Promise<void> {
  await request('POST', `${at(botId)}/up-next/seen`)
}

/** How many new suggestions each bot has; only the bots with some are there. */
export async function getUnseen(): Promise<Record<string, number>> {
  return (await request<{ unseen: Record<string, number> }>('GET', `${base}/up-next/unseen`)).unseen
}

/** "Olhar agora": the look goes on in the background after the answer. */
export async function lookNow(botId: string): Promise<void> {
  await request('POST', `${at(botId)}/look-around/now`)
}

export async function getTidyUp(botId: string): Promise<TidyUpView> {
  return (await request<{ tidyUp: TidyUpView }>('GET', `${at(botId)}/tidy-up`)).tidyUp
}

/** "Arrumar agora": the tidy-up goes on in the background after the answer. */
export async function tidyNow(botId: string): Promise<void> {
  await request('POST', `${at(botId)}/tidy-up/now`)
}

/** Undoes the last tidy-up (`rowId` is the row of the History it was shown with). `undone: false` with `message` is not an error. */
export function undoTidyUp(botId: string, rowId: number): Promise<TidyUndoResult> {
  return request('POST', `${at(botId)}/tidy-up/undo`, { rowId })
}
