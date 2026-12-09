import type { CoordinatorDock } from '../types/api'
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
