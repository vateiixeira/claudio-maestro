import type { RouteLocationRaw } from 'vue-router'
import { automationRunRoute, automationsRoute } from '../../../automations/routes'

/** Where the links of the automation lines go. */
export const automationRoutes = {
  /** The page of the automations of a bot (every automation without one). */
  page: (botId: string | null): RouteLocationRaw => automationsRoute({ bot: botId }),
  /** The detail of one automation, on that page. */
  automation: (id: string): RouteLocationRaw => automationsRoute({ automation: id }),
  run: (runId: string): RouteLocationRaw => automationRunRoute(runId),
}
