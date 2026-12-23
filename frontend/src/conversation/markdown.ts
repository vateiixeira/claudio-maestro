import MarkdownIt from 'markdown-it'
import hljs from 'highlight.js/lib/core'
import bash from 'highlight.js/lib/languages/bash'
import css from 'highlight.js/lib/languages/css'
import diff from 'highlight.js/lib/languages/diff'
import javascript from 'highlight.js/lib/languages/javascript'
import json from 'highlight.js/lib/languages/json'
import markdown from 'highlight.js/lib/languages/markdown'
import python from 'highlight.js/lib/languages/python'
import sql from 'highlight.js/lib/languages/sql'
import typescript from 'highlight.js/lib/languages/typescript'
import xml from 'highlight.js/lib/languages/xml'
import yaml from 'highlight.js/lib/languages/yaml'
import { artifactHref, artifactImageType, artifactName, localArtifactName, visualizationArtifact } from './artifacts'
import { commandFromBlock } from './codeRun'
import { itemHref } from '../bots/itemRoute'

// Only a few common languages, to keep the bundle small.
const languages = { bash, css, diff, javascript, json, markdown, python, sql, typescript, xml, yaml }
for (const [name, lang] of Object.entries(languages)) hljs.registerLanguage(name, lang)
hljs.registerAliases(['sh', 'shell', 'zsh', 'console'], { languageName: 'bash' })
hljs.registerAliases(['js', 'jsx', 'mjs'], { languageName: 'javascript' })
hljs.registerAliases(['ts', 'tsx', 'vue'], { languageName: 'typescript' })
hljs.registerAliases(['py'], { languageName: 'python' })
hljs.registerAliases(['html', 'svg'], { languageName: 'xml' })
hljs.registerAliases(['yml'], { languageName: 'yaml' })
hljs.registerAliases(['md'], { languageName: 'markdown' })

// `html: false` is required: the text comes from the model and from command output.
function escapeHtml(text: string): string {
  return text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')
}

const md = new MarkdownIt({
  html: false,
  linkify: true,
  breaks: false,
  highlight(code, lang) {
    if (lang && hljs.getLanguage(lang)) {
      try {
        return `<pre class="hljs"><code>${hljs.highlight(code, { language: lang, ignoreIllegals: true }).value}</code></pre>`
      } catch {
        // falls through to plain escaped code
      }
    }
    return `<pre class="hljs"><code>${escapeHtml(code)}</code></pre>`
  },
})

// `file:` is refused by default. These addresses never reach the page: they become links to the reader or plain text.
const validateLink = md.validateLink
md.validateLink = (url) => /^file:\/\/(?:localhost)?\/(?!\/)/i.test(url) || validateLink(url)

export interface MarkdownRef { path: string; anchor: string | null }
export interface RenderOptions {
  /** Conversation whose folder relative paths start from; without it nothing links to the reader. */
  sessionId?: string
  /** Folder of the document being read: relative links inside it start here. */
  baseDir?: string
  /** On the reader page: headings get ids and reader links stay in the same tab. */
  reader?: boolean
  /** Shell blocks get a play button that runs them in the session's terminal (only the Claude's replies). */
  runnable?: boolean
  /** The conversation block loads authenticated image blobs after rendering. */
  inlineArtifacts?: boolean
}
interface Env extends RenderOptions { slugs?: Map<string, number> }

// Only real schemes: `plano.md:12` must not look like the scheme `plano.md:`.
const SCHEME = /^(?:\/\/|[a-z][a-z0-9+.-]*:\/\/|mailto:|tel:|javascript:|vbscript:|data:|file:|sandbox:)/i
// `:12`, `:12:4`, `:12-20`, `:12–20` and lists of them (`:3,7-9`).
const LINES = String.raw`:([1-9]\d*)(?::\d+|[-–]\d+)?(?:, ?\d+(?:[-–]\d+)?)*`
const MD_REF = new RegExp(String.raw`^(\S+?\.md)(?:#(\S*?))?(?:${LINES})?$`, 'i')

/** The `.md` file a piece of text points at, with its `#anchor`; `:line` is dropped. */
export function parseMarkdownRef(text: string): MarkdownRef | null {
  const value = text.trim()
  if (!value || value.startsWith('#') || SCHEME.test(value)) return null
  const match = MD_REF.exec(value)
  if (!match) return null
  return { path: match[1]!, anchor: match[2] ? match[2] : null }
}

/**
 * The `.md` file a tool's `file_path` points at. A tool path is always a path, never free text,
 * so spaces are fine: only the extension and the lack of a URL scheme are checked.
 */
export function markdownFileRef(path: string): MarkdownRef | null {
  const value = path.trim()
  if (!value || SCHEME.test(value) || !/\.md$/i.test(value)) return null
  return { path: value, anchor: null }
}

export function markdownViewHref(sessionId: string, ref: MarkdownRef): string {
  const hash = ref.anchor ? `#${encodeURIComponent(ref.anchor)}` : ''
  return `/sessions/${encodeURIComponent(sessionId)}/ver?caminho=${encodeURIComponent(ref.path)}${hash}`
}

/** Reader address of a file or folder of the conversation; markdown has a reader of its own. */
export function fileViewHref(sessionId: string, path: string, line?: string | null, scratchpad = false): string {
  if (!scratchpad && /\.md$/i.test(path)) return markdownViewHref(sessionId, { path, anchor: null })
  const query = `${scratchpad ? 'rascunho' : 'caminho'}=${encodeURIComponent(path)}${line ? `&linha=${line}` : ''}`
  return `/sessions/${encodeURIComponent(sessionId)}/arquivo?${query}`
}

export function dirname(path: string): string {
  const at = path.lastIndexOf('/')
  return at <= 0 ? '/' : path.slice(0, at)
}

/** `relative` read from `baseDir`, with `.` and `..` folded; absolute and `~` paths stay as they are. */
export function joinPath(baseDir: string, relative: string): string {
  if (relative.startsWith('/') || relative.startsWith('~')) return relative
  const parts: string[] = []
  for (const part of `${baseDir}/${relative}`.split('/')) {
    if (!part || part === '.') continue
    if (part === '..') parts.pop()
    else parts.push(part)
  }
  return `/${parts.join('/')}`
}

export function slugify(text: string): string {
  return text
    .toLowerCase()
    .normalize('NFD')
    .replace(/[̀-ͯ]/g, '')
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
}

function safeDecode(text: string): string {
  try {
    return decodeURIComponent(text)
  } catch {
    return text
  }
}

/**
 * Reader address for a path, or null when it is not a `.md` or there is no conversation.
 * `encoded` is for markdown link hrefs, whose spaces and accents arrive percent-encoded: the text
 * is parsed first (it has no spaces) and only the path and anchor are decoded afterwards.
 */
function viewHref(raw: string, env: Env, encoded = false): string | null {
  if (!env.sessionId || (!encoded && NOT_A_PATH.test(raw))) return null
  const ref = parseMarkdownRef(withoutFileScheme(raw))
  if (!ref) return null
  const found = encoded ? { path: safeDecode(ref.path), anchor: ref.anchor && safeDecode(ref.anchor) } : ref
  const path = env.baseDir ? joinPath(env.baseDir, found.path) : found.path
  return markdownViewHref(env.sessionId, { path, anchor: found.anchor })
}

const FILE_LINE = new RegExp(String.raw`(?:#L([1-9]\d*)(?:[-–]L?\d+)?|${LINES})$`, 'i')
// Files known by the whole name; other names without an extension could be anything.
const NAMED_FILE = /(?:^|\/)(?:Dockerfile|Caddyfile|Makefile|Procfile|Justfile|Gemfile|Rakefile|Jenkinsfile|Vagrantfile|LICENSE)$/
// Outside an explicit link, what only looks like a path: patterns, assignments and elided names…
const NOT_A_PATH = /[{}*=^<>…]|\/\.\.\.\//
// …versions, models and addresses (`okhttp/4.12.0`, `127.0.0.1:80`), and hosts with a port.
const VERSION_OR_HOST = /^(?![/~]|\.{1,2}\/)(?:.*\.\d[^/.]*|\d{1,3}(?:\.\d{1,3}){3}\/.*|[^/]+\.(?:com|net|org|br|io|app|dev|local|localhost))$/i
const FILE_EXT = /\.[^\s./#]+$/u
const SCRATCHPAD = /^\/(?:[^/]+\/)*claude-\d+\/[^/]+\/([\da-f-]{36})\/scratchpad\//i
// In prose require an absolute path and leave the surrounding punctuation out of the link.
const PATH_IN_TEXT = /(^|[\s([{<"'“‘])((?:~\/|\/(?!\/))[\p{L}\p{M}\p{N}_./%+@~-]+?(?::\d+(?::\d+|[-–]\d+)?(?:,\d+(?:[-–]\d+)?)*|#L\d+(?:[-–]L?\d+)?)?)(?=$|[\s)\]}>,'"”’!?;]|[.:](?=\s|$))/giu

function withoutFileScheme(value: string): string {
  return value.trim().replace(/^file:\/\/(?:localhost)?(?=\/(?!\/))/i, '')
}

/** The address of a link or image is a file (well formed or not), and not another site or an anchor. */
function isLocal(href: string): boolean {
  const value = withoutFileScheme(href)
  return !value.startsWith('#') && !SCHEME.test(value)
}

/** `encoded`: the target of an explicit link, which is a path whatever it looks like. */
function localFileHref(raw: string, env: Env, encoded = false): string | null {
  let value = withoutFileScheme(raw)
  if (!env.sessionId || !value || !isLocal(value)) return null
  if (encoded) value = value.replace(/\?[^#]*/, '')
  let line = FILE_LINE.exec(value)
  if (encoded && !line) {
    const decoded = safeDecode(value) // the dash of a range arrives encoded
    line = FILE_LINE.exec(decoded)
    if (line) value = decoded
  }
  const rawPath = line ? value.slice(0, line.index) : encoded ? value.replace(/#.*$/, '') : value
  const path = encoded ? safeDecode(rawPath) : rawPath
  if (!path || /[\u0000-\u001f\u007f<>"|?:\\]/u.test(path) || SCHEME.test(path)) return null
  if (!encoded) {
    if (!(FILE_EXT.test(path) || NAMED_FILE.test(path)) || NOT_A_PATH.test(path) || VERSION_OR_HOST.test(path)) return null
    if (!/^(?:\/|~\/|\.{1,2}\/)/.test(path) && /\s/.test(path)) return null
  }

  if (path.startsWith('/mnt/data/')) {
    const name = localArtifactName(path)
    return name ? artifactHref(name) : null
  }
  const scratch = SCRATCHPAD.exec(path)
  if (scratch && scratch[1] !== env.sessionId) return null
  // Ordinary Markdown files keep using the document reader and its heading anchors.
  if (!scratch && /\.md$/i.test(path)) return null
  const resolved = env.baseDir ? joinPath(env.baseDir, path) : path
  return fileViewHref(env.sessionId, resolved, line?.[1] ?? line?.[2], !!scratch)
}

function newTab(token: { attrSet(name: string, value: string): void }) {
  token.attrSet('target', '_blank')
  token.attrSet('rel', 'noopener noreferrer')
}

// Links open outside the app, except the items of the bots and links to the reader (and `#anchors` on the reader page).
type Rule = NonNullable<typeof md.renderer.rules.link_open>
const defaultLinkOpen: Rule =
  md.renderer.rules.link_open ?? ((tokens, idx, options, _env, self) => self.renderToken(tokens, idx, options))
md.renderer.rules.link_open = (...args: Parameters<Rule>) => {
  const [tokens, idx, , env] = args
  const token = tokens[idx]!
  const href = String(token.attrGet('href') ?? '')
  if (/^sandbox:/i.test(href)) {
    const artifact = (env as Env).sessionId ? artifactName(href) : null
    if (artifact) {
      token.attrSet('href', artifactHref(artifact))
      newTab(token)
    } else {
      token.attrs = token.attrs?.filter(([name]) => name !== 'href') ?? null
    }
    return defaultLinkOpen(...args)
  }
  const item = itemHref(href)
  if (item) {
    token.attrSet('href', item)
    // The reader is a tab of its own, without the app around it.
    if ((env as Env).reader) newTab(token)
    else token.attrSet('data-item-link', '')
    return defaultLinkOpen(...args)
  }
  const file = localFileHref(href, env as Env, true)
  if (file) {
    token.attrSet('href', file)
    newTab(token)
    return defaultLinkOpen(...args)
  }
  const view = viewHref(href, env as Env, true)
  if (view) {
    token.attrSet('href', view)
    token.attrSet('data-md-view', '')
    if (!(env as Env).reader) newTab(token)
  } else if (!href || isLocal(href)) {
    // Not a file of this conversation: left as it is, the browser would look for it in the app's own address.
    token.attrs = token.attrs?.filter(([name]) => name !== 'href') ?? null
  } else if (!((env as Env).reader && href.startsWith('#'))) {
    newTab(token)
  }
  return defaultLinkOpen(...args)
}

function insideLink(tokens: { type: string }[], idx: number): boolean {
  for (let i = idx - 1; i >= 0; i--) {
    if (tokens[i]!.type === 'link_close') return false
    if (tokens[i]!.type === 'link_open') return true
  }
  return false
}

const defaultImage = md.renderer.rules.image!
md.renderer.rules.image = (tokens, idx, options, env, self) => {
  const token = tokens[idx]!
  const src = String(token.attrGet('src') ?? '')
  const e = env as Env
  if (!/^sandbox:/i.test(src) && !src.startsWith('/mnt/data/')) {
    if (!isLocal(src)) return defaultImage(tokens, idx, options, env, self)
    const file = localFileHref(src, e, true)
    const alt = self.renderInlineAsText(token.children ?? [], options, env)
    const content = escapeHtml(alt || 'Imagem')
    return !file || insideLink(tokens, idx) ? content : fileLink(file, content)
  }
  const artifact = e.sessionId ? artifactName(src.startsWith('/') ? `sandbox:${src}` : src) : null
  const alt = self.renderInlineAsText(token.children ?? [], options, env)
  let content = escapeHtml(alt || artifact || 'Imagem')
  if (artifact && e.inlineArtifacts && artifactImageType(artifact)) {
    token.attrs = token.attrs?.filter(([name]) => name !== 'src') ?? null
    token.attrSet('data-artifact-image', artifact)
    content = defaultImage(tokens, idx, options, env, self)
  }
  if (!artifact || insideLink(tokens, idx)) return content
  return fileLink(artifactHref(artifact), content)
}

function fileLink(href: string, escapedLabel: string, inlineCode = false): string {
  const style = inlineCode ? ' class="md-view-link"' : ''
  return `<a href="${escapeHtml(href)}"${style} target="_blank" rel="noopener noreferrer">${escapedLabel}</a>`
}

// A stored Codex visualization is a reference on its own line. Fenced blocks remain literal.
md.block.ruler.before('paragraph', 'visualization', (state, start, _end, silent) => {
  if (!(state.env as Env).sessionId) return false
  const line = state.src.slice(state.bMarks[start]! + state.tShift[start]!, state.eMarks[start]!).trimEnd()
  const artifact = visualizationArtifact(line)
  const href = artifact && localFileHref(artifact.path, state.env as Env)
  if (!artifact || !href) return false
  if (!silent) {
    const token = state.push('visualization', '', 0)
    token.meta = { href, title: artifact.title }
    token.map = [start, start + 1]
    state.line = start + 1
  }
  return true
}, { alt: ['paragraph'] })

md.renderer.rules.visualization = (tokens, idx) => {
  const { href, title } = tokens[idx]!.meta as { href: string; title: string }
  return `<p>${fileLink(href, escapeHtml(title))}</p>\n`
}

md.renderer.rules.text = (tokens, idx, _options, env) => {
  const content = tokens[idx]!.content
  const e = env as Env
  if (!e.sessionId || !content.includes('/') || insideLink(tokens, idx)) return escapeHtml(content)
  let html = ''
  let cursor = 0
  for (const match of content.matchAll(PATH_IN_TEXT)) {
    const path = match[2]!
    const start = match.index + match[1]!.length
    const href = localFileHref(path, e) ?? viewHref(path, e)
    if (!href) continue
    html += escapeHtml(content.slice(cursor, start)) + fileLink(href, escapeHtml(path))
    cursor = start + path.length
  }
  return html + escapeHtml(content.slice(cursor))
}

// Inline paths in a reply can be opened without copying them first.
const defaultCodeInline = md.renderer.rules.code_inline!
md.renderer.rules.code_inline = (tokens, idx, options, env, self) => {
  const code = defaultCodeInline(tokens, idx, options, env, self)
  if (insideLink(tokens, idx)) return code
  const path = tokens[idx]!.content
  // Dotted identifiers in inline code also look like filenames, so require a path or line reference.
  const file = path.includes('/') || FILE_LINE.test(path) ? localFileHref(path, env as Env) : null
  if (file) return fileLink(file, code, true)
  const view = viewHref(path, env as Env)
  if (!view) return code
  const target = (env as Env).reader ? '' : ' target="_blank" rel="noopener noreferrer"'
  return `<a href="${escapeHtml(view)}" class="md-view-link" data-md-view${target}>${code}</a>`
}

/** Prefix of heading ids on the reader page, so none collides with the app's own ids (`#app`). */
export const HEADING_ID_PREFIX = 'md-'

// Reader page: headings get ids, so `#anchor` links can scroll to them.
const defaultHeadingOpen: Rule =
  md.renderer.rules.heading_open ?? ((tokens, idx, options, _env, self) => self.renderToken(tokens, idx, options))
md.renderer.rules.heading_open = (...args: Parameters<Rule>) => {
  const [tokens, idx, , env] = args
  const e = env as Env
  if (e.reader) {
    const slug = slugify(tokens[idx + 1]?.content ?? '') || 'secao'
    e.slugs ??= new Map()
    const seen = (e.slugs.get(slug) ?? 0) + 1
    e.slugs.set(slug, seen)
    tokens[idx]!.attrSet('id', `${HEADING_ID_PREFIX}${seen === 1 ? slug : `${slug}-${seen}`}`)
  }
  return defaultHeadingOpen(...args)
}

// `- [ ]` and `- [x]` items show a disabled box. After text_join, so `[ ] a` is one text token.
md.core.ruler.push('task_checkbox', (state) => {
  const tokens = state.tokens
  for (let i = 2; i < tokens.length; i++) {
    const inline = tokens[i]!
    if (inline.type !== 'inline' || tokens[i - 1]!.type !== 'paragraph_open' || tokens[i - 2]!.type !== 'list_item_open') continue
    const first = inline.children?.[0]
    const match = first?.type === 'text' ? /^\[([ xX])\]\s+/.exec(first.content) : null
    if (!first || !match) continue
    first.content = first.content.slice(match[0].length)
    const box = new state.Token('task_checkbox', '', 0)
    box.meta = { checked: match[1] !== ' ' }
    inline.children!.unshift(box)
    tokens[i - 2]!.attrJoin('class', 'task-item')
  }
})
md.renderer.rules.task_checkbox = (tokens, idx) =>
  `<input type="checkbox" class="task-checkbox" disabled${tokens[idx]!.meta?.checked ? ' checked' : ''}> `

// Fenced blocks get a copy button (handled by `onCodeCopyClick`) and, in the Claude's replies, a play button for
// commands (handled by `onCodeRunClick`). The wrapper is added here and not in `highlight`, because markdown-it
// only skips its own <pre> wrapper when the result starts with `<pre`.
const PLAY_ICON =
  '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M7 4v16l13-8z"/></svg>'
const defaultFence = md.renderer.rules.fence!
md.renderer.rules.fence = (tokens, idx, options, env, self) => {
  const token = tokens[idx]!
  const lang = token.info.trim().split(/\s+/)[0] ?? ''
  const runnable = (env as Env | undefined)?.runnable === true && commandFromBlock(lang, token.content) !== null
  const attrs = runnable ? ` data-lang="${escapeHtml(lang)}"` : ''
  const play = runnable
    ? `<button type="button" class="code-run" data-code-run aria-label="Rodar no terminal">${PLAY_ICON}<span>Rodar</span></button>`
    : ''
  const copy = '<button type="button" class="code-copy" data-code-copy aria-label="Copiar código">Copiar</button>'
  return `<div class="code-block"${attrs}><div class="code-actions">${play}${copy}</div>${defaultFence(tokens, idx, options, env, self)}</div>`
}

export function renderMarkdown(text: string, options: RenderOptions = {}): string {
  const env: Env = { ...options }
  return md.render(text, env as Record<string, unknown>)
}
