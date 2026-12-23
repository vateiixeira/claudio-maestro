import { LINK_AUTOMATION, LINK_AUTOMATION_PAUSED } from '../automations/textsLinks'
import { fill } from './texts'
import { ITEM_LINK_PR } from './textsItems'

// How the non-worker links of an item (`url`, `pr`, `file`, `automation`) read in the chips and in the lines of the Activity.

export type PlainLinkKind = 'url' | 'pr' | 'file' | 'automation'

export interface LinkView {
  kind: PlainLinkKind
  ref: string
  /** What the chip shows. */
  label: string
  /** The address to open, only for `http(s)`; null for what is not a web address. */
  href: string | null
}

function webAddress(ref: string): URL | null {
  try {
    const url = new URL(ref)
    return url.protocol === 'http:' || url.protocol === 'https:' ? url : null
  } catch {
    return null
  }
}

/** The last name of a path, without a closing slash (`/home/a/projeto/notas.md` is `notas.md`). */
function lastName(path: string): string {
  const trimmed = path.replace(/[\\/]+$/, '')
  return trimmed.slice(Math.max(trimmed.lastIndexOf('/'), trimmed.lastIndexOf('\\')) + 1) || path
}

/** The chip of an automation: its name ("Automação" when it has none), and ", pausada" when it is off. */
export function automationLabel(name: string, active: boolean): string {
  const shown = name || LINK_AUTOMATION
  return active ? shown : fill(LINK_AUTOMATION_PAUSED, { name: shown })
}

/** `name` only matters for an automation (the link carries just its id); without one the label is "Automação". */
export function linkView(kind: PlainLinkKind, ref: string, name?: string | null): LinkView {
  if (kind === 'automation') return { kind, ref, label: name || LINK_AUTOMATION, href: null }
  const url = webAddress(ref)
  if (kind === 'url') return { kind, ref, label: url ? url.hostname.replace(/^www\./, '') : ref, href: url ? url.href : null }
  if (kind === 'pr') {
    // A PR is named by its address (`…/pull/12`), by `12` or by `dono/repo#12`: the number is what is left at the end.
    const number = /(\d+)\/?$/.exec(url ? url.pathname : ref)?.[1]
    return { kind, ref, label: number ? fill(ITEM_LINK_PR, { number }) : ref, href: url ? url.href : null }
  }
  return { kind, ref, label: lastName(ref), href: null }
}

/** `kind:ref` as the events of the item carry a link; null for a kind the chips do not draw (the workers, which have their own).
 *  `name` is the name the event kept of an automation. */
export function parseLinkWords(words: string, name?: string | null): LinkView | null {
  const colon = words.indexOf(':')
  if (colon < 1) return null
  const kind = words.slice(0, colon)
  const ref = words.slice(colon + 1)
  return kind === 'url' || kind === 'pr' || kind === 'file' || kind === 'automation' ? linkView(kind, ref, name) : null
}
