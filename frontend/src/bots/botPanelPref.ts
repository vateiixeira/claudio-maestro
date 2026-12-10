import { DETAILS_DEFAULT_WIDTH } from '../detailsWidthPref'

// What the side panel of a bot remembers: whether it is open (wide screens), the tab of each bot and the width.
// Keys of its own, apart from the details panel of a conversation. Storage can throw (a private window): every use is guarded.

const OPEN_KEY = 'maestro:bot-panel-open'
const WIDTH_KEY = 'maestro:bot-panel-width'
const tabKey = (botId: string) => `maestro:bot-panel-tab:${botId}`

export type BotPanelTab = 'home' | 'chats'

export function readPanelOpen(): boolean {
  try {
    return localStorage.getItem(OPEN_KEY) !== '0'
  } catch {
    return true
  }
}

export function writePanelOpen(open: boolean): void {
  try {
    localStorage.setItem(OPEN_KEY, open ? '1' : '0')
  } catch {
    // Without storage the choice lasts only for this page.
  }
}

export function readPanelTab(botId: string): BotPanelTab {
  try {
    return localStorage.getItem(tabKey(botId)) === 'chats' ? 'chats' : 'home'
  } catch {
    return 'home'
  }
}

export function writePanelTab(botId: string, tab: BotPanelTab): void {
  try {
    localStorage.setItem(tabKey(botId), tab)
  } catch {
    // Without storage the choice lasts only for this page.
  }
}

/** Width chosen by the person (default 360). The limits are applied where it is shown. */
export function readPanelWidth(): number {
  try {
    const value = Number.parseInt(localStorage.getItem(WIDTH_KEY) ?? '', 10)
    return Number.isFinite(value) && value > 0 ? value : DETAILS_DEFAULT_WIDTH
  } catch {
    return DETAILS_DEFAULT_WIDTH
  }
}

export function writePanelWidth(width: number): void {
  try {
    localStorage.setItem(WIDTH_KEY, String(Math.round(width)))
  } catch {
    // Without storage the width lasts only for this page.
  }
}
