import { artifactImageType } from './artifacts'
import { dirname, joinPath } from './markdown'

/**
 * The HTML preview runs isolated: no scripts, no network and no address of its own, so the relative
 * addresses of the page lead nowhere. The images, styles and fonts it uses are read by the app and
 * embedded, and its links to other files open in the app's reader.
 */
interface PreviewSource {
  /** Path of the HTML file, as the reader received it. */
  path: string
  read(path: string): Promise<Blob>
  /** Address of the reader for another file. */
  href(path: string): string
}

// What the page embeds, before base64. Files past the limit stay out, as if they were missing.
const MAX_EMBEDDED_BYTES = 100 * 1024 * 1024

const otherTypes = new Map([
  ['svg', 'image/svg+xml'], ['ico', 'image/x-icon'],
  ['woff2', 'font/woff2'], ['woff', 'font/woff'], ['ttf', 'font/ttf'], ['otf', 'font/otf'],
])
const CSS_IMPORT = /@import\s+(?:url\(\s*)?(?:"([^"]*)"|'([^']*)'|([^'")\s;]+))\s*\)?\s*([^;]*);/gi
const CSS_URL = /url\(\s*(?:"([^"]*)"|'([^']*)'|([^'")\s]+))\s*\)/gi
const XLINK = 'http://www.w3.org/1999/xlink'

function embeddedType(path: string): string | undefined {
  return artifactImageType(path) ?? otherTypes.get(/\.([a-z0-9]+)$/i.exec(path)?.[1]?.toLowerCase() ?? '')
}

/** Path of the file `ref` points to, read from the file `from`; null when it is not a local file. */
export function localPath(ref: string, from: string): string | null {
  const value = ref.trim().replace(/^file:\/\/(?=\/)/i, '')
  const raw = value.split(/[?#]/, 1)[0]!
  if (!raw || raw.startsWith('//') || /^[^/]*:/.test(raw)) return null
  let path = raw
  try {
    path = decodeURIComponent(raw)
  } catch { /* a stray % is part of the name */ }
  if (/[\u0000-\u001f\u007f]/.test(path)) return null
  const resolved = joinPath(dirname(from), path)
  return /^[/~]/.test(path) || from.startsWith('/') ? resolved : resolved.slice(1)
}

function toDataUrl(blob: Blob, type: string): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(reader.result as string)
    reader.onerror = () => reject(reader.error)
    reader.readAsDataURL(new Blob([blob], { type }))
  })
}

async function replaceAsync(text: string, pattern: RegExp, replace: (match: RegExpMatchArray) => Promise<string>): Promise<string> {
  const matches = [...text.matchAll(pattern)]
  const replaced = await Promise.all(matches.map(replace))
  let out = ''
  let at = 0
  matches.forEach((match, i) => {
    out += text.slice(at, match.index) + replaced[i]
    at = match.index! + match[0].length
  })
  return out + text.slice(at)
}

export async function prepareHtmlPreview(html: string, source: PreviewSource): Promise<string> {
  const page = new DOMParser().parseFromString(html, 'text/html')
  const files = new Map<string, Promise<string | null>>()
  let embedded = 0

  async function load(path: string): Promise<Blob | null> {
    if (embedded >= MAX_EMBEDDED_BYTES) return null
    try {
      const blob = await source.read(path)
      if (embedded + blob.size > MAX_EMBEDDED_BYTES) return null
      embedded += blob.size
      return blob
    } catch {
      return null // the rest of the page is still worth showing
    }
  }

  /** The file as a data URL, or null to leave the reference as it is. */
  function embed(ref: string, from: string): Promise<string | null> {
    const path = localPath(ref, from)
    const type = path === null ? undefined : embeddedType(path)
    if (path === null || !type) return Promise.resolve(null)
    let file = files.get(path)
    if (!file) {
      file = load(path).then((blob) => blob && toDataUrl(blob, type))
      files.set(path, file)
    }
    return file
  }

  async function embedCss(css: string, from: string, parents: string[] = []): Promise<string> {
    // `url()` first: the imported text already comes with its own addresses solved.
    const own = await replaceAsync(css, CSS_URL, async (match) => {
      const url = await embed(match[1] ?? match[2] ?? match[3]!, from)
      return url ? `url("${url}")` : match[0]
    })
    return replaceAsync(own, CSS_IMPORT, async (match) => {
      const text = await readCss(match[1] ?? match[2] ?? match[3]!, from, parents)
      if (text === null) return ''
      return match[4] ? `@media ${match[4]} {\n${text}\n}` : text
    })
  }

  async function readCss(ref: string, from: string, parents: string[]): Promise<string | null> {
    const path = localPath(ref, from)
    if (path === null || !/\.css$/i.test(path) || parents.includes(path)) return null
    const blob = await load(path)
    return blob && embedCss(await blob.text(), path, [...parents, path])
  }

  async function embedAttribute(element: Element, name: string) {
    const url = await embed(element.getAttribute(name)!, source.path)
    if (url) element.setAttribute(name, url)
  }

  const work: Promise<unknown>[] = []
  for (const element of page.querySelectorAll('img[src], input[src]')) work.push(embedAttribute(element, 'src'))
  for (const element of page.querySelectorAll('video[poster]')) work.push(embedAttribute(element, 'poster'))
  for (const element of page.querySelectorAll('image')) {
    for (const name of ['href', 'xlink:href']) if (element.hasAttribute(name)) work.push(embedAttribute(element, name))
  }
  for (const element of page.querySelectorAll('[srcset]')) {
    const srcset = element.getAttribute('srcset')!
    if (/data:/i.test(srcset)) continue
    work.push(replaceAsync(srcset, /(^|,)\s*([^\s,]+)/g, async (match) => {
      const url = await embed(match[2]!, source.path)
      return url ? `${match[1] ? ', ' : ''}${url}` : match[0]
    }).then((value) => element.setAttribute('srcset', value)))
  }
  for (const element of page.querySelectorAll('[style]')) {
    work.push(embedCss(element.getAttribute('style')!, source.path).then((css) => element.setAttribute('style', css)))
  }
  for (const element of page.querySelectorAll('style')) {
    work.push(embedCss(element.textContent ?? '', source.path).then((css) => { element.textContent = css }))
  }
  for (const link of page.querySelectorAll('link[rel~="stylesheet" i][href]')) {
    work.push(readCss(link.getAttribute('href')!, source.path, []).then((css) => {
      if (css === null) return
      const style = page.createElement('style')
      const media = link.getAttribute('media')
      if (media) style.setAttribute('media', media)
      style.textContent = css
      link.replaceWith(style)
    }))
  }
  await Promise.all(work)

  for (const link of page.querySelectorAll('a, area')) prepareLink(link, source)
  return page.documentElement.outerHTML
}

function prepareLink(link: Element, source: PreviewSource) {
  const ref = (link.getAttribute('href') ?? link.getAttribute('xlink:href'))?.trim()
  link.removeAttributeNS(XLINK, 'href')
  link.removeAttribute('xlink:href')
  link.removeAttribute('target')
  if (ref === undefined) return
  if (ref.startsWith('#')) {
    // The page inherits the reader's address, so a bare `#anchor` would load the app inside the preview.
    link.setAttribute('href', `about:srcdoc${ref}`)
    return
  }
  const path = localPath(ref, source.path)
  const href = path !== null ? source.href(path) : /^(?:https?:|mailto:)/i.test(ref) ? ref : null
  if (href === null) {
    link.removeAttribute('href')
    return
  }
  link.setAttribute('href', href)
  link.setAttribute('target', '_blank')
  link.setAttribute('rel', 'noopener noreferrer')
}
