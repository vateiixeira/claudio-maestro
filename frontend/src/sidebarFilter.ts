import { ref } from 'vue'
import { waitsForYou } from './conversation/needsYou'
import type { Session } from './types/api'
import { isWorking } from './sessionState'

export type SidebarFilter = 'running' | 'waiting' | 'unread'

/** The filter of the sidebar's open conversations. Memory only: it lasts while the page is open. */
export const sidebarFilter = ref<SidebarFilter | null>(null)

/** Whether a conversation shows with the filter on; `null` (no filter) accepts everything. */
export function matchesSidebarFilter(s: Session, filter: SidebarFilter | null): boolean {
  if (filter === null) return true
  if (filter === 'running') return isWorking(s)
  if (filter === 'waiting') return waitsForYou(s)
  return s.unread
}

/** The chip text: the count and what it counts, in the singular or plural. What waits for you says what is counted: the items of the bots are not here. */
export function sidebarFilterLabel(filter: SidebarFilter, n: number): string {
  if (filter === 'running') return `${n} rodando`
  if (filter === 'waiting') return n === 1 ? '1 conversa aberta espera você' : `${n} conversas abertas esperam você`
  return `${n} ${n === 1 ? 'não lida' : 'não lidas'}`
}
