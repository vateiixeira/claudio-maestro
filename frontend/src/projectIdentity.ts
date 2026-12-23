import { ref } from 'vue'
import type { Project } from './types/api'

/**
 * The emoji of each project. The app suggests one from the name (or the next free one of the list, never repeated) and the
 * person can change it on the project screen; only a chosen emoji is stored, in this browser. The color is the project's own.
 */
const KEY = 'maestro:project-emoji'

const BY_NAME: [RegExp, string][] = [
  [/maestro|orquestra|vibing/i, '🪄'],
  [/music|m[úu]sica|groov|song|pick|audio/i, '🎸'],
  [/shop|store|loja|commerce|venda/i, '🛒'],
  [/live|stream|rtmp|broadcast/i, '📡'],
  [/whats|wuats|chat|mensag/i, '💬'],
  [/mail/i, '📮'],
  [/crm|client/i, '📇'],
  [/cam|foto|photo|image/i, '📸'],
  [/oferta|promo|cupom/i, '🏷️'],
  [/dash|painel|report|metric/i, '📊'],
  [/fit|gym|academia|pilates/i, '🏋️'],
  [/finan|bank|pluggy|money|fiscal|nota/i, '💰'],
  [/doc|wiki|note/i, '📄'],
  [/app|mobile|android|ios/i, '📱'],
  [/site|web|landing|front/i, '🖥️'],
  [/api|back|server|infra/i, '🗄️'],
]

/** What the picker offers, and where the suggestions without a hint in the name come from. */
export const PROJECT_EMOJIS = [
  '🪄', '🎸', '🛒', '📡', '💬', '📮', '📇', '📸', '🏷️', '📊', '🏋️', '💰', '📄', '📱', '🖥️', '🗄️',
  '🧭', '🏗️', '🌱', '🧪', '🛰️', '📚', '🧰', '🚲', '🪁', '🔭', '🧵', '🏝️', '🦉', '🐙', '🦊', '🍋', '🌵', '🪴',
]

function read(): Record<string, string> {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(KEY) ?? '{}')
    if (!value || typeof value !== 'object' || Array.isArray(value)) return {}
    return Object.fromEntries(Object.entries(value).filter((e): e is [string, string] => typeof e[1] === 'string' && e[1] !== ''))
  } catch {
    return {}
  }
}

const chosen = ref(read())

/** Emoji of every project of the list, by id: the chosen ones first, then a suggestion no other project uses. */
export function projectEmojis(projects: Pick<Project, 'id' | 'name'>[]): Map<number, string> {
  const map = new Map<number, string>()
  const used = new Set<string>()
  const ordered = [...projects].sort((a, b) => a.id - b.id)
  for (const p of ordered) {
    const own = chosen.value[p.id]
    if (own) { map.set(p.id, own); used.add(own) }
  }
  for (const p of ordered) {
    if (map.has(p.id)) continue
    const hint = BY_NAME.find(([pattern, emoji]) => pattern.test(p.name) && !used.has(emoji))?.[1]
    if (hint) { map.set(p.id, hint); used.add(hint) }
  }
  for (const p of ordered) {
    if (map.has(p.id)) continue
    // Starts at the end that names never hint at, so a new project does not take what a later name would ask for.
    const free = PROJECT_EMOJIS.slice(16).concat(PROJECT_EMOJIS.slice(0, 16)).find((emoji) => !used.has(emoji))
    const emoji = free ?? PROJECT_EMOJIS[p.id % PROJECT_EMOJIS.length]!
    map.set(p.id, emoji)
    used.add(emoji)
  }
  return map
}

/** Whether the person chose it (and so there is a suggestion to go back to). */
export const isChosenEmoji = (projectId: number): boolean => !!chosen.value[projectId]

/** Keeps the choice of the person; null goes back to the suggestion. */
export function setProjectEmoji(projectId: number, emoji: string | null): void {
  const next = { ...chosen.value }
  if (emoji) next[projectId] = emoji
  else delete next[projectId]
  chosen.value = next
  try {
    localStorage.setItem(KEY, JSON.stringify(next))
  } catch {
    // Without storage the choice lasts only for this page.
  }
}

/** For the tests: reads the storage again. */
export function reloadProjectEmojis(): void {
  chosen.value = read()
}
