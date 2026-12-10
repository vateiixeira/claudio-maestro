import { fill } from './texts'
import { ITEM_LINK_PR } from './textsItems'

// How the non-worker links of an item (`url`, `pr`, `file`) read in the chips and in the lines of the Activity.

export type PlainLinkKind = 'url' | 'pr' | 'file'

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

export function linkView(kind: PlainLinkKind, ref: string): LinkView {
  const url = webAddress(ref)
  if (kind === 'url') return { kind, ref, label: url ? url.hostname.replace(/^www\./, '') : ref, href: url ? url.href : null }
  if (kind === 'pr') {
    // A PR is named by its address (`…/pull/12`), by `12` or by `dono/repo#12`: the number is what is left at the end.
    const number = /(\d+)\/?$/.exec(url ? url.pathname : ref)?.[1]
    return { kind, ref, label: number ? fill(ITEM_LINK_PR, { number }) : ref, href: url ? url.href : null }
  }
  return { kind, ref, label: lastName(ref), href: null }
}

/** `kind:ref` as the events of the item carry a link; null for a kind the chips do not draw (the workers, which have their own). */
export function parseLinkWords(words: string): LinkView | null {
  const colon = words.indexOf(':')
  if (colon < 1) return null
  const kind = words.slice(0, colon)
  const ref = words.slice(colon + 1)
  return kind === 'url' || kind === 'pr' || kind === 'file' ? linkView(kind, ref) : null
}
