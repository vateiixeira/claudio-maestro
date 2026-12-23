import type { RouteLocationNormalized, RouteLocationRaw } from 'vue-router'
import { showItem } from '../api/botItems'

// A bot points at an item with `[título](item:<n>)`. The number is all the text has, so the link goes to `/itens/<n>`, and that
// address finds the bot that owns the item and opens it there.

export const ITEM_PATH = '/itens/:number(\\d+)'

/** `item:12` is `/itens/12`; null for anything else. */
export function itemHref(href: string): string | null {
  const number = /^item:(\d{1,9})$/i.exec(href)?.[1]
  return number ? `/itens/${number}` : null
}

/** The page of the bot that owns the item. On that same page the open chat stays; the settings give their place to the item. */
export async function openItemByNumber(to: RouteLocationNormalized, from: RouteLocationNormalized): Promise<RouteLocationRaw> {
  const number = String(to.params.number)
  const { panel: _panel, section: _section, reveal: _reveal, ...kept } = from.query
  try {
    const { item } = await showItem(number)
    const query = from.name === 'bot' && from.params.id === item.owner.botId ? kept : {}
    return { name: 'bot', params: { id: item.owner.botId }, query: { ...query, item: item.uid } }
  } catch {
    // The panel of the bot reads the item again and says what went wrong (gone, or a failure with "try again").
    return from.name === 'bot' ? { name: 'bot', params: from.params, query: { ...kept, item: number } } : '/inicio'
  }
}

/** Delegated click handler: the links of `renderMarkdown` are plain HTML, and without this they would reload the app. */
export function onItemLinkClick(event: MouseEvent, push: (path: string) => unknown) {
  if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return
  const href = (event.target as Element | null)?.closest?.('a[data-item-link]')?.getAttribute('href')
  if (!href) return
  event.preventDefault()
  push(href)
}
