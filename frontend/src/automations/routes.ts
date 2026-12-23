import type { LocationQuery, RouteLocationRaw } from 'vue-router'

// The pages of the automations. The route records live in `router/index.ts` (they import the views, and the views import this).

/** `/automacoes`: every automation; `?bot=` filters by a bot and `?automation=` opens the detail of one. */
export const AUTOMATIONS_ROUTE = 'automations'
/** `/automacoes/:id/runs`: the runs of an automation. */
export const AUTOMATION_RUNS_ROUTE = 'automation-runs'
/** `/automacoes/runs/:runId`: one run. */
export const AUTOMATION_RUN_ROUTE = 'automation-run'

export const AUTOMATIONS_PATH = '/automacoes'
export const AUTOMATION_RUNS_PATH = '/automacoes/:id/runs'
export const AUTOMATION_RUN_PATH = '/automacoes/runs/:runId'

export function automationsRoute(options: { bot?: string | null; automation?: string | null } = {}): RouteLocationRaw {
  const query: Record<string, string> = {}
  if (options.bot) query.bot = options.bot
  if (options.automation) query.automation = options.automation
  return { name: AUTOMATIONS_ROUTE, query }
}

export function automationRunsRoute(automationId: string): RouteLocationRaw {
  return { name: AUTOMATION_RUNS_ROUTE, params: { id: automationId } }
}

export function automationRunRoute(runId: string): RouteLocationRaw {
  return { name: AUTOMATION_RUN_ROUTE, params: { runId } }
}

/** The same address with another automation (or none) open: the filters of the list stay. */
export function withAutomation(query: LocationQuery, automation: string | null): RouteLocationRaw {
  const next: LocationQuery = { ...query }
  delete next.nova
  delete next.automation
  if (automation) next.automation = automation
  return { name: AUTOMATIONS_ROUTE, query: next }
}
