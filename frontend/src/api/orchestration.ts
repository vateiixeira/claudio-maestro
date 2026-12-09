import type { CoordinatorDock, WorkerLifetime } from '../types/api'
import { request } from './http'

const base = '/api/orchestration'

/** The workers a coordinator conversation started. A conversation that coordinates nothing answers with empty lists. */
export function getCoordinatorDock(sessionId: string): Promise<CoordinatorDock> {
  return request('GET', `${base}/sessions/${encodeURIComponent(sessionId)}/coordinator`)
}

/** The person stops a worker; the answer is the receipt of the stop. */
export function stopDispatch(dispatchId: string): Promise<{ dispatchId: string; state: string; alreadySettled: boolean }> {
  return request('POST', `${base}/dispatches/${encodeURIComponent(dispatchId)}/stop`)
}

/** Takes a failed worker off the dock. */
export function clearDispatch(dispatchId: string): Promise<{ cleared: boolean }> {
  return request('POST', `${base}/dispatches/${encodeURIComponent(dispatchId)}/clear`)
}

/** Takes every failure off the dock of a coordinator. */
export function clearFailedDispatches(sessionId: string): Promise<{ cleared: number }> {
  return request('POST', `${base}/sessions/${encodeURIComponent(sessionId)}/clear-failed`)
}

/** What the backend says after the person answered a worker's permission request. */
export interface ApprovalReceipt {
  approvalId: string
  dispatchId: string
  decision: 'allow' | 'deny'
  option: string
  reasonMessageId: string | null
}

/** The person answers a permission request of a worker. A 409 means somebody (or the worker's end) answered first. */
export function answerApproval(approvalId: string, decision: 'allow' | 'deny'): Promise<ApprovalReceipt> {
  return request('POST', `${base}/approvals/${encodeURIComponent(approvalId)}`, { decision })
}

/** What the conversation of a worker shows about its automatic closing; `null` when the conversation is not a worker. */
export function getWorkerLifetime(sessionId: string): Promise<WorkerLifetime | null> {
  return request('GET', `${base}/sessions/${encodeURIComponent(sessionId)}/worker`)
}

/** What the backend says after "Manter aberta" / "Permitir fechar sozinha". */
export interface KeepOpenReceipt {
  dispatchId: string
  keptOpen: boolean
  keptOpenBy: 'user_kept' | 'user_requested' | null
  release: string | null
  autoReleaseAt: number | null
}

/** The person keeps a worker open (`keep: true`) or lets it close by itself again (`keep: false`). */
export function setKeepOpen(dispatchId: string, keep: boolean): Promise<KeepOpenReceipt> {
  return request('PUT', `${base}/dispatches/${encodeURIComponent(dispatchId)}/keep-open`, { keep })
}

/** The orchestration options the person can change; the keys are the backend's own (snake_case). */
export interface OrchestrationSettings {
  nested_worker_max_depth: number
  worker_auto_release: boolean
  coordinator_approvals: boolean
}

export function getOrchestrationSettings(): Promise<OrchestrationSettings> {
  return request('GET', `${base}/settings`)
}

/** Saves any subset of the options and answers with all three as stored. A 400 carries the reason in Portuguese. */
export function putOrchestrationSettings(changes: Partial<OrchestrationSettings>): Promise<OrchestrationSettings> {
  return request('PUT', `${base}/settings`, changes)
}

/** Whether the orchestration skill is in the Claude folder, where, and whether it matches the one the app ships. */
export interface OrchestrationSkill {
  installed: boolean
  path: string
  current: boolean
}

export function getOrchestrationSkill(): Promise<OrchestrationSkill> {
  return request('GET', `${base}/skill`)
}

/** Writes (or rewrites) the skill and answers with its new state. */
export function installOrchestrationSkill(): Promise<OrchestrationSkill> {
  return request('POST', `${base}/skill`)
}
