/**
 * A long markdown text cut by its headings, so a screen can show titles and previews instead of the whole of it, and save
 * the edit of one part without touching the others. `joinParts(splitParts(text)) === text`, always.
 */
export interface TextPart {
  /** The heading as written, without the `#`; empty for what comes before the first heading. */
  title: string
  /** 1 to 6; 0 without a heading. */
  level: number
  /** The exact text of the part, heading and line breaks included. */
  source: string
  /** The first words of the body, without markdown. */
  preview: string
}

const HEADING = /^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$/
const FENCE = /^ {0,3}(`{3,}|~{3,})/

export function splitParts(text: string): TextPart[] {
  const chunks: string[][] = [[]]
  let fence: string | null = null
  // Keeps each line break with its line, so nothing is lost when the parts are joined again.
  for (const line of text.match(/[^\n]*\n|[^\n]+$/g) ?? []) {
    const mark = FENCE.exec(line)?.[1]
    if (mark && (!fence || (mark[0] === fence[0] && mark.length >= fence.length))) fence = fence ? null : mark
    if (!fence && !mark && HEADING.test(line.replace(/\r?\n$/, ''))) chunks.push([])
    chunks.at(-1)!.push(line)
  }
  const sources = chunks.map((lines) => lines.join(''))
  // Blank lines before the first heading are not a part of their own: they stay at the top of the first one.
  if (sources.length > 1 && sources[0]!.trim() === '') sources.splice(0, 2, sources[0]! + sources[1]!)
  return sources.filter((source) => source !== '').map(part)
}

export function joinParts(parts: Pick<TextPart, 'source'>[]): string {
  return parts.map((p) => p.source).join('')
}

/** The text with one part changed. Keeps the parts apart: a part that lost its last line break gets it back. */
export function replacePart(text: string, index: number, source: string): string {
  const parts = splitParts(text)
  if (!parts[index]) return text
  const last = index === parts.length - 1
  const tail = /\n*$/.exec(parts[index].source)![0]
  const body = source.replace(/\s+$/, '')
  parts[index] = part(body === '' ? '' : body + (last ? tail : tail || '\n'))
  return joinParts(parts)
}

function part(source: string): TextPart {
  const text = source.trimStart()
  const first = text.split('\n', 1)[0]!.replace(/\r$/, '')
  const heading = HEADING.exec(first)
  const body = heading ? text.slice(first.length) : text
  return { title: heading ? plain(heading[2]!) : '', level: heading ? heading[1]!.length : 0, source, preview: plain(body).slice(0, 180) }
}

/** Markdown marks off, one line. */
function plain(text: string): string {
  return text
    .replace(/<!--[\s\S]*?-->/g, ' ')
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/^\s*(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?/gm, '')
    .replace(/^\s*>\s?/gm, '')
    .replace(/[`*_#|]+/g, '')
    .replace(/\s+/g, ' ')
    .trim()
}
