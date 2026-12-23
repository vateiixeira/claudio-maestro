import { artifactImageType, artifactMediaType } from './artifacts'
import { dirname, joinPath } from './markdown'

/**
 * The HTML preview runs isolated: no network, no address of its own and, until the person asks, no
 * scripts. So the relative addresses of the page lead nowhere: the images, media, styles, fonts and
 * scripts it uses are read by the app and embedded, and its links to other files open in the reader.
 */
interface PreviewSource {
  /** Path of the HTML file, as the reader received it. */
  path: string
  /** Run the scripts of the page, still with no network. */
  scripts: boolean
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
const CSS_IMPORT = /@import\s+(?:url\(\s*(?:"([^"]*)"|'([^']*)'|([^'")\s]+))\s*\)|"([^"]*)"|'([^']*)')\s*([^;]*);/gi
const CSS_URL = /url\(\s*(?:"([^"]*)"|'([^']*)'|([^'")\s]+))\s*\)/gi
const XLINK = 'http://www.w3.org/1999/xlink'

function embeddedType(path: string): string | undefined {
  return artifactImageType(path) ?? artifactMediaType(path) ?? otherTypes.get(/\.([a-z0-9]+)$/i.exec(path)?.[1]?.toLowerCase() ?? '')
}

/** Path of the file `ref` points to, read from the file `from`; null when it is not a local file. */
export function localPath(ref: string, from: string): string | null {
  const value = ref.trim().replace(/^file:\/\/(?=\/(?!\/))/i, '')
  const raw = value.split(/[?#]/, 1)[0]!
  if (!raw || raw.startsWith('//') || /^[^/]*:/.test(raw)) return null
  let path = raw
  try {
    path = decodeURIComponent(raw)
  } catch { /* a stray % is part of the name */ }
  if (/[\u0000-\u001f\u007f]/.test(path)) return null
  if (/^[/~]/.test(path) || from.startsWith('/')) return joinPath(dirname(from), path)
  // From a relative path, `..` can go above where it starts.
  const parts: string[] = []
  for (const part of [...from.split('/').slice(0, -1), ...path.split('/')]) {
    if (!part || part === '.') continue
    if (part === '..' && parts.length && parts.at(-1) !== '..') parts.pop()
    else parts.push(part)
  }
  return parts.join('/')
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

const SCRIPT_TYPE = /^(?:|module|(?:text|application)\/(?:x-)?(?:java|ecma)script)$/i

function hasScripts(page: Document): boolean {
  return [...page.querySelectorAll('script')].some((script) => SCRIPT_TYPE.test(script.type.trim()))
    || [...page.querySelectorAll('*')].some((element) => element.getAttributeNames().some((name) => name.startsWith('on')))
}

const BASE_RULES = [
  "default-src 'none'", 'img-src data: blob:', 'media-src data: blob:', "style-src 'unsafe-inline'", 'font-src data:',
  "base-uri 'none'", "form-action 'none'",
]

function policy(rules: string[]): string {
  return `<meta http-equiv="Content-Security-Policy" content="${rules.join('; ')}">`
}

/**
 * How the scripts of the page run. The CSP keeps them from the network, but not from WebRTC, and taking
 * WebRTC away from the page is not enough: a frame created by it is born with everything back. So no
 * script starts by itself, in the page or in such a frame. Only this one does, by its hash, and then it
 * starts the others by hand, which `strict-dynamic` allows. A hash and not a nonce: the browser shows the
 * policy to the page when it blocks something, and there must be nothing in it to steal. A frame can carry
 * a copy of this script, so taking WebRTC away has to come first.
 *
 * What the page loses: `document.write` and inline scripts it creates later do not work.
 */
export const RUNNER = `(() => {
  for (const name of Object.getOwnPropertyNames(window)) if (/^(webkit)?RTC/.test(name)) delete window[name]
  // Without an origin the page has no storage, and reading it throws: one in memory lets the page run.
  for (const name of ['localStorage', 'sessionStorage']) {
    try { window[name] } catch {
      const items = new Map()
      Object.defineProperty(window, name, { value: {
        get length() { return items.size }, key: (i) => [...items.keys()][i] ?? null, clear: () => items.clear(),
        getItem: (k) => items.get(String(k)) ?? null, setItem: (k, v) => { items.set(String(k), String(v)) },
        removeItem: (k) => { items.delete(String(k)) },
      } })
    }
  }
  // Handlers written in the HTML count as inline scripts, and the key does not cover them.
  const bind = (root) => {
    if (root.nodeType !== 1) return
    for (const element of [root, ...root.querySelectorAll('*')]) {
      for (const { name, value } of [...element.attributes]) {
        if (!name.startsWith('on') || !(name in element)) continue
        element.removeAttribute(name) // first: removing it also drops the handler
        try { element[name] = new Function('event', 'with (document) { with (this) {' + value + '\\n} }') } catch (error) { console.error(error) }
      }
    }
  }
  const run = (pending) => new Promise((done) => {
    const script = document.createElement('script')
    if (pending.dataset.run === 'module') script.type = 'module'
    script.async = false
    script.onload = script.onerror = done
    script.src = 'data:text/javascript;charset=utf-8,' + encodeURIComponent(pending.textContent)
    pending.replaceWith(script)
  })
  window.addEventListener('load', async () => {
    bind(document.documentElement)
    new MutationObserver((records) => records.forEach((record) => record.addedNodes.forEach(bind)))
      .observe(document, { childList: true, subtree: true })
    const scripts = [...document.querySelectorAll('script[data-run]:not([src])')]
    for (const script of scripts.filter((item) => !item.dataset.run)) await run(script)
    for (const script of scripts.filter((item) => item.dataset.run)) await run(script)
    // Already gone when the scripts of the page start to listen.
    document.dispatchEvent(new Event('DOMContentLoaded', { bubbles: true }))
    window.dispatchEvent(new Event('load'))
  }, { once: true })
})()`

async function opening(scripts: boolean): Promise<string> {
  if (!scripts) return `<!doctype html>${policy(BASE_RULES)}`
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(RUNNER))
  const hash = btoa(String.fromCharCode(...new Uint8Array(digest)))
  return '<!doctype html>'
    + policy([...BASE_RULES, `script-src 'sha256-${hash}' 'strict-dynamic' 'unsafe-eval'`, 'worker-src blob:'])
    // Both policies apply: what `strict-dynamic` lets in still cannot come from the network.
    + policy(["script-src data: 'unsafe-inline' 'unsafe-eval'", 'worker-src blob:'])
    + `<script>${RUNNER}</script>`
}

export async function prepareHtmlPreview(html: string, source: PreviewSource): Promise<{ html: string; hasScripts: boolean }> {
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
      const text = await readCss(match.slice(1, 6).find((ref) => ref !== undefined)!, from, parents)
      if (text === null) return ''
      return match[6] ? `@media ${match[6]} {\n${text}\n}` : text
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

  const deferred = new Set(page.querySelectorAll('script[src][defer]:not([async])'))
  async function embedScript(script: HTMLScriptElement) {
    const path = localPath(script.getAttribute('src')!, source.path)
    const blob = path !== null && /\.m?js$/i.test(path) ? await load(path) : null
    if (!blob) return
    script.textContent = (await blob.text()).replace(/<\/(?=script)/gi, '<\\/')
    script.removeAttribute('src')
  }

  const work: Promise<unknown>[] = []
  for (const element of page.querySelectorAll('img[src], input[src], video[src], audio[src], source[src]')) work.push(embedAttribute(element, 'src'))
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
  if (source.scripts) {
    for (const script of page.querySelectorAll<HTMLScriptElement>('script[src]')) work.push(embedScript(script))
  }
  await Promise.all(work)

  for (const link of page.querySelectorAll('a, area')) prepareLink(link, source)
  const scripted = hasScripts(page)
  if (source.scripts) {
    for (const script of page.querySelectorAll('script')) {
      if (!SCRIPT_TYPE.test(script.type.trim())) continue
      script.dataset.run = script.type.trim().toLowerCase() === 'module' ? 'module' : deferred.has(script) ? 'defer' : ''
      script.type = 'text/plain'
    }
  }
  return { html: await opening(source.scripts) + page.documentElement.outerHTML, hasScripts: scripted }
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
