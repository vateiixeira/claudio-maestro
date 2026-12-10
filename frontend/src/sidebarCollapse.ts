import { ref } from 'vue'

const KEY = 'maestro:sidebar-collapsed'

type Kind = 'project' | 'group' | 'bot'
// Projects and groups have numeric ids; a bot's id is text.
type IdOf<K extends Kind> = K extends 'bot' ? string : number
type State = { project: number[]; group: number[]; bot: string[]; section: string[] }

function ids(value: unknown): number[] {
  return Array.isArray(value) ? value.filter((v): v is number => Number.isInteger(v)) : []
}

function names(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === 'string') : []
}

function read(): State {
  try {
    const raw = localStorage.getItem(KEY)
    const value = raw ? (JSON.parse(raw) as Partial<State>) : {}
    return { project: ids(value?.project), group: ids(value?.group), bot: names(value?.bot), section: names(value?.section) }
  } catch {
    return { project: [], group: [], bot: [], section: [] }
  }
}

/** Projects, groups and sections the user collapsed in the sidebar, and the bots the user unfolded. Everything else is as it starts. */
export const collapsed = ref<State>(read())

function save(): void {
  try {
    localStorage.setItem(KEY, JSON.stringify(collapsed.value))
  } catch {
    // Without storage the choice lasts while the page is open.
  }
}

export function isCollapsed<K extends Kind>(kind: K, id: IdOf<K>): boolean {
  return (collapsed.value[kind] as IdOf<K>[]).includes(id)
}

export function setCollapsed<K extends Kind>(kind: K, id: IdOf<K>, value: boolean): void {
  const rest = (collapsed.value[kind] as IdOf<K>[]).filter((v) => v !== id)
  collapsed.value = { ...collapsed.value, [kind]: value ? [...rest, id] : rest }
  save()
}

/** Unlike a project, a bot starts folded: the list of kind `bot` holds the ones the person unfolded. */
export function isBotUnfolded(botId: string): boolean {
  return isCollapsed('bot', botId)
}

export function setBotUnfolded(botId: string, value: boolean): void {
  setCollapsed('bot', botId, value)
}

/** A named sidebar section ("review", the "Para revisar" lane). */
export function isSectionCollapsed(name: string): boolean {
  return collapsed.value.section.includes(name)
}

export function setSectionCollapsed(name: string, value: boolean): void {
  const rest = collapsed.value.section.filter((v) => v !== name)
  collapsed.value = { ...collapsed.value, section: value ? [...rest, name] : rest }
  save()
}

/** Sections that start collapsed ("Depois", "Outros projetos") remember being opened, kept as "+name". */
export function isSectionOpened(name: string): boolean {
  return collapsed.value.section.includes(`+${name}`)
}

export function setSectionOpened(name: string, value: boolean): void {
  setSectionCollapsed(`+${name}`, value)
}
