import {
  createRouter,
  createWebHistory,
  type RouteLocationNormalized,
  type RouteLocationRaw,
  type RouteRecordRaw,
  type RouterHistory,
} from 'vue-router'
import {
  AUTOMATION_RUN_PATH, AUTOMATION_RUN_ROUTE, AUTOMATION_RUNS_PATH, AUTOMATION_RUNS_ROUTE, AUTOMATIONS_PATH, AUTOMATIONS_ROUTE,
} from '../automations/routes'
import { ITEM_PATH, openItemByNumber } from '../bots/itemRoute'
import { botRoute } from '../bots/routes'
import { useBotsStore } from '../stores/bots'
import { useSessionsStore } from '../stores/sessions'
import { getSession } from '../api/http'
import AutomationRunsView from '../views/AutomationRunsView.vue'
import AutomationRunView from '../views/AutomationRunView.vue'
import AutomationsView from '../views/AutomationsView.vue'
import BotView from '../views/BotView.vue'
import StartView from '../views/StartView.vue'
import ConversationView from '../views/ConversationView.vue'
import ConversationsView from '../views/ConversationsView.vue'
import DashboardView from '../views/DashboardView.vue'
import DeliveriesView from '../views/DeliveriesView.vue'
import InboxView from '../views/InboxView.vue'
import ArtifactView from '../views/ArtifactView.vue'
import MarkdownView from '../views/MarkdownView.vue'
import NewProjectView from '../views/NewProjectView.vue'
import PreferencesView from '../views/PreferencesView.vue'
import ProjectView from '../views/ProjectView.vue'
import ProjectsView from '../views/ProjectsView.vue'

/**
 * A bot's conversation opens on the bot's page, not on its own page. The bot is found by what the screen knows (the Home
 * Chat, the chats read, the list of sessions); a conversation it does not know is asked of the backend, and only when the
 * person has bots at all. Whatever fails, the conversation opens as it always did.
 */
async function openBotConversation(to: RouteLocationNormalized): Promise<RouteLocationRaw | true> {
  const sessionId = String(to.params.id)
  try {
    const bots = useBotsStore()
    await bots.ensureLoaded()
    // With "Ativar bots" off every bot surface is gone: the conversation opens as any other.
    if (!bots.settings.enabled) return true
    let owner = bots.bySession(sessionId)
    if (!owner && bots.bots.length && !useSessionsStore().find(sessionId)) {
      owner = bots.byProject((await getSession(sessionId)).project_id)
    }
    return owner ? botRoute(owner.id, sessionId) : true
  } catch {
    return true
  }
}

export const routes: RouteRecordRaw[] = [
  { path: '/', redirect: '/inicio' },
  { path: '/inicio', name: 'start', component: StartView },
  { path: '/inbox', name: 'inbox', component: InboxView },
  { path: '/dashboard', name: 'dashboard', component: DashboardView },
  { path: '/sessions', name: 'sessions', component: ConversationsView },
  { path: '/entregas', name: 'deliveries', component: DeliveriesView },
  { path: '/sessions/:id', name: 'session', component: ConversationView, props: true },
  // Reader page of a markdown file, opened in its own tab: no sidebar, no live connection.
  { path: '/sessions/:id/ver', name: 'markdown-view', component: MarkdownView, props: true, meta: { bare: true } },
  { path: '/sessions/:id/arquivo', name: 'session-file-view', component: ArtifactView, props: true, meta: { bare: true } },
  { path: '/artefatos', name: 'artifact-view', component: ArtifactView, meta: { bare: true } },
  { path: '/projects', name: 'projects', component: ProjectsView },
  { path: '/projects/new', name: 'project-new', component: NewProjectView },
  {
    path: '/projects/:id(\\d+)',
    name: 'project',
    component: ProjectView,
    // `?sessao=` is the conversation open beside the project; anything but a single string is ignored.
    props: (route) => {
      const session = route.query.sessao
      return { id: Number(route.params.id), session: typeof session === 'string' && session ? session : undefined }
    },
  },
  // `?chat=` is the conversation open on the page (the bot's Home Chat when absent).
  { path: '/bots/:id', name: 'bot', component: BotView, props: true },
  // Never shown: the guard always sends the person on.
  { path: ITEM_PATH, component: StartView, beforeEnter: openItemByNumber },
  // `?bot=` filters the list by a bot (this visit only) and `?automation=` opens the detail of one.
  { path: AUTOMATIONS_PATH, name: AUTOMATIONS_ROUTE, component: AutomationsView },
  { path: AUTOMATION_RUNS_PATH, name: AUTOMATION_RUNS_ROUTE, component: AutomationRunsView, props: true },
  { path: AUTOMATION_RUN_PATH, name: AUTOMATION_RUN_ROUTE, component: AutomationRunView, props: true },
  { path: '/preferencias', alias: '/settings', name: 'preferences', component: PreferencesView },
  { path: '/:pathMatch(.*)*', redirect: '/' },
]

export function createAppRouter(history: RouterHistory = createWebHistory()) {
  const router = createRouter({ history, routes })
  // A global guard, not `beforeEnter`: that one does not run when only the `:id` changes within /sessions/:id.
  router.beforeEach((to) => (to.name === 'session' ? openBotConversation(to) : true))
  return router
}
