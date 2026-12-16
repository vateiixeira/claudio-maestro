// The routines of the bots (marco 51): the Look around with its Suggestions, and the memory tidy-up. The shapes are the ones of
// `api/bot_routines.py` and of the bot view (`bots/service.py:view`).

export type LookAroundEvery = 'every-4h' | 'every-2h' | 'twice-daily' | 'mornings'

/** The Look around of a bot, as the bot view carries it (`since` is the backend's own mark; the screen never writes it). */
export interface LookAround {
  on: boolean
  every: LookAroundEvery
  weekdaysOnly: boolean
  /** What the person wants the bot to look for; empty means anything that waits for them. */
  focus: string
  since?: number
}

/** What `PATCH /api/bots/{id}` takes for the Look around: only the fields that change (`null` clears the focus). */
export type LookAroundPatch = Partial<Pick<LookAround, 'on' | 'every' | 'weekdaysOnly'>> & { focus?: string | null }

export type TidyEvery = 'night' | 'week'

export interface TidyUpSetting {
  on: boolean
  every: TidyEvery
  since?: number
}

export type TidyUpPatch = Partial<Pick<TidyUpSetting, 'on' | 'every'>>

/** One suggestion of the Look around. `ask` is what the screen puts in the Home Chat as a draft. */
export interface Suggestion {
  id: string
  title: string
  why: string
  ask: string
  link?: string
  source?: string
  createdAt: number
}

/** The state of the Look around (`bots/suggestions.py:_state`). Times are ms of wall clock. */
export interface UpNextState {
  running: boolean
  runSessionId?: string
  lastLookedAt?: number
  tookMs?: number
  /** The next look on the schedule; absent when none is planned. */
  nextAt?: number
  dueNow: boolean
  lastSessionId?: string
  /** When the person last opened the Suggestions; what is newer counts as new. */
  seenAt: number
  /** Why the last look did not finish, in Portuguese. */
  error?: string
  failure?: { code: string }
}

/** `GET /api/bots/{id}/up-next`: `null` while the Look around is off. */
export interface UpNext {
  state: UpNextState
  items: Suggestion[]
}

/** The summary of the last tidy-up (`bots/tidy_runner.py`). `rowId` is the row of the History the Undo takes. */
export interface TidySummary {
  at: number
  tookMs: number
  chats: number
  rowId: number | null
  learned: string[]
  replaced: string[]
  filed: { topic: string; count: number }[]
  moved: number
  merged: number
  undone: boolean
}

/** `GET /api/bots/{id}/tidy-up` (`tidyUp`). `turnedOff` is the text of the failure that turned it off; null when it was not. */
export interface TidyUpView {
  setting: TidyUpSetting
  last: TidySummary | null
  running: boolean
  turnedOff: string | null
  turnedOffFailure?: string
  error: string | null
  failure?: string
}

/** The answer of the undo: `undone` is false (with `message`) when the memory changed since the tidy-up. */
export interface TidyUndoResult {
  undone: boolean
  tidyUp: TidyUpView
  message?: string
}
