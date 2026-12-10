import { BOT_SORT_MODES, type BotSortMode } from './botSort'

const KEY = 'maestro:sidebar-bots'
const SKIP_KEY = 'maestro:sidebar-bots-skip'

export interface BotsSidebarPrefs {
  sort: BotSortMode
  hidePaused: boolean
}

export const DEFAULT_BOTS_PREFS: BotsSidebarPrefs = { sort: 'manual', hidePaused: false }

/** The two choices of the options menu, as kept in the browser; anything unreadable falls back to the default. */
export function readBotsPrefs(): BotsSidebarPrefs {
  try {
    const value = JSON.parse(localStorage.getItem(KEY) ?? 'null') as Partial<BotsSidebarPrefs> | null
    const sort = BOT_SORT_MODES.find((mode) => mode === value?.sort) ?? DEFAULT_BOTS_PREFS.sort
    return { sort, hidePaused: value?.hidePaused === true }
  } catch {
    return { ...DEFAULT_BOTS_PREFS }
  }
}

export function writeBotsPrefs(prefs: BotsSidebarPrefs): void {
  try {
    localStorage.setItem(KEY, JSON.stringify(prefs))
  } catch {
    // Without storage the choice lasts while the page is open.
  }
}

/** Whether the person dismissed the invitation card of an empty section with "Pular". */
export function readEmptySkipped(): boolean {
  try {
    return localStorage.getItem(SKIP_KEY) === '1'
  } catch {
    return false
  }
}

export function writeEmptySkipped(value: boolean): void {
  try {
    if (value) localStorage.setItem(SKIP_KEY, '1')
    else localStorage.removeItem(SKIP_KEY)
  } catch {
    // Without storage the choice lasts while the page is open.
  }
}
