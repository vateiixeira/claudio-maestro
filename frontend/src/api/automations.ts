import type {
  Automation, AutomationInput, AutomationList, AutomationRun, RunsPage, SendAgainResult,
} from '../types/automations'
import { request } from './http'

const base = '/api/automations'
const at = (id: string) => `${base}/${encodeURIComponent(id)}`

// A refusal is `detail: {code, message}`, in Portuguese: the screen shows the message and decides by `ApiError.data.code`.

/** Every automation with its latest run, and the waits whose run has started; `botId` keeps only that bot's. */
export function listAutomations(botId?: string): Promise<AutomationList> {
  return request('GET', botId ? `${base}?bot=${encodeURIComponent(botId)}` : base)
}

export async function getAutomation(id: string): Promise<Automation> {
  return (await request<{ automation: Automation }>('GET', at(id))).automation
}

export async function createAutomation(body: AutomationInput): Promise<Automation> {
  return (await request<{ automation: Automation }>('POST', base, body)).automation
}

/** Changes only the fields named (`enabled`, `name`, `prompt`, the schedule...). */
export async function updateAutomation(id: string, changes: AutomationInput): Promise<Automation> {
  return (await request<{ automation: Automation }>('PATCH', at(id), changes)).automation
}

export async function deleteAutomation(id: string): Promise<void> {
  await request('DELETE', at(id))
}

/** "Rodar agora": a run at once, whatever the schedule or `enabled` say. */
export async function runAutomationNow(id: string): Promise<AutomationRun> {
  return (await request<{ run: AutomationRun }>('POST', `${at(id)}/run`)).run
}

/** The runs of an automation, newest first, a page at a time. */
export function listRuns(id: string, page: { limit?: number; cursor?: string | null } = {}): Promise<RunsPage> {
  const query = new URLSearchParams()
  if (page.limit !== undefined) query.set('limit', String(page.limit))
  if (page.cursor) query.set('cursor', page.cursor)
  const text = query.toString()
  return request('GET', `${at(id)}/runs${text ? `?${text}` : ''}`)
}

export async function getRun(runId: string): Promise<AutomationRun> {
  return (await request<{ run: AutomationRun }>('GET', `${base}/runs/${encodeURIComponent(runId)}`)).run
}

/** "Enviar de novo" of a run that did not start (once per card). */
export function sendRunAgain(runId: string): Promise<SendAgainResult> {
  return request('POST', `${base}/runs/${encodeURIComponent(runId)}/send-again`)
}

/** Cancels a run that is waiting or starting. */
export async function cancelRun(id: string, runId: string): Promise<AutomationRun> {
  return (await request<{ run: AutomationRun }>('POST', `${at(id)}/runs/${encodeURIComponent(runId)}/cancel`)).run
}
