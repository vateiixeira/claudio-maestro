import { computed, type ComputedRef } from 'vue'
import { useRoute, type RouteLocationRaw } from 'vue-router'
import { AUTOMATION_RUN_ROUTE, AUTOMATION_RUNS_ROUTE, AUTOMATIONS_ROUTE, automationsRoute } from './automations/routes'
import { NAV_AUTOMATIONS } from './automations/textsPage'
import { SECTION_TITLE as NAV_BOTS } from './bots/textsSidebar'
import { waitsForYou } from './conversation/needsYou'
import { useBotsStore } from './stores/bots'
import { useSessionsStore } from './stores/sessions'

/** A screen of the app as the header, the bar of the phone, the "Mais" sheet and the search write it. */
export interface NavEntry {
  id: string
  label: string
  to: RouteLocationRaw
  active: boolean
  /** How many things wait for the person there. */
  waiting: number
  /** In the bar of the phone; the others live in "Mais". */
  primary: boolean
}

/** The items of the bots that wait for you. With the bots off there are none. */
export function useWaitingItems(): ComputedRef<number> {
  const bots = useBotsStore()
  return computed(() => (bots.settings.enabled ? Object.values(bots.overview).reduce((sum, entry) => sum + entry.needsYou, 0) : 0))
}

/** Conversations and items that wait for you, wherever they are: the count of "Caixa", of the panel and of the title of the tab. */
export function useWaitingCount(): ComputedRef<number> {
  const sessions = useSessionsStore()
  const items = useWaitingItems()
  return computed(() => sessions.withBots.filter(waitsForYou).length + items.value)
}

const AUTOMATION_ROUTES = [AUTOMATIONS_ROUTE, AUTOMATION_RUNS_ROUTE, AUTOMATION_RUN_ROUTE]

export function useShellNav(): { entries: ComputedRef<NavEntry[]>; waiting: ComputedRef<number> } {
  const route = useRoute()
  const bots = useBotsStore()
  const waiting = useWaitingCount()
  const entries = computed<NavEntry[]>(() => {
    const at = String(route.name ?? '')
    const list: NavEntry[] = [
      { id: 'start', label: 'Início', to: '/inicio', active: at === 'start', waiting: 0, primary: true },
      { id: 'inbox', label: 'Caixa', to: waiting.value ? '/inbox?aba=pede-voce' : '/inbox', active: at === 'inbox', waiting: waiting.value, primary: true },
      { id: 'conversations', label: 'Conversas', to: '/sessions', active: at === 'sessions' || at === 'session', waiting: 0, primary: true },
      { id: 'projects', label: 'Projetos', to: '/projects', active: ['projects', 'project', 'project-new'].includes(at), waiting: 0, primary: true },
      { id: 'deliveries', label: 'Entregas', to: '/entregas', active: at === 'deliveries', waiting: 0, primary: false },
    ]
    // The first bot; the column has the rest. With none yet the "Criar" menu and the column offer a new one.
    const bot = bots.loaded && bots.settings.enabled ? bots.bots[0] : undefined
    if (bot) list.push({ id: 'bots', label: NAV_BOTS, to: { name: 'bot', params: { id: bot.id } }, active: at === 'bot', waiting: 0, primary: false })
    list.push(
      { id: 'automations', label: NAV_AUTOMATIONS, to: automationsRoute(), active: AUTOMATION_ROUTES.includes(at), waiting: 0, primary: false },
      { id: 'dashboard', label: 'Painel', to: '/dashboard', active: at === 'dashboard', waiting: 0, primary: false },
    )
    return list
  })
  return { entries, waiting }
}
