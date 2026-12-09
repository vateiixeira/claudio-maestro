import { defineStore } from 'pinia'
import { ref } from 'vue'
import * as api from '../api/orchestration'
import { ApiError } from '../api/http'
import type { CoordinatorDock, WorkerLifetime } from '../types/api'

/**
 * The docks of the coordinator conversations on screen. A conversation that has no dock (it does not
 * exist, or the read failed before the first answer) has no entry: the screen shows nothing for it. The same goes
 * for the strip of a worker conversation (`lifetimes`): no entry, nothing on screen.
 */
export const useOrchestrationStore = defineStore('orchestration', () => {
  const docks = ref<Record<string, CoordinatorDock>>({})
  // Who shows a dock now; only these are reread when the orchestration changes.
  const watching = new Map<string, number>()
  // Only the newest read of a conversation may write.
  const tickets = new Map<string, number>()
  let clock = 0

  const lifetimes = ref<Record<string, WorkerLifetime>>({})
  const watchingWorkers = new Map<string, number>()
  const workerTickets = new Map<string, number>()

  /** Reads the dock. It never throws: a conversation that is gone loses its dock, any other failure keeps the last one. */
  async function load(sessionId: string): Promise<void> {
    const ticket = ++clock
    tickets.set(sessionId, ticket)
    try {
      const dock = await api.getCoordinatorDock(sessionId)
      if (tickets.get(sessionId) === ticket) docks.value[sessionId] = dock
    } catch (e) {
      if (tickets.get(sessionId) === ticket && e instanceof ApiError && e.status === 404) delete docks.value[sessionId]
    }
  }

  /** A dock is on screen: reads it now and rereads it on every change. Returns what ends the watch. */
  function watch(sessionId: string): () => void {
    watching.set(sessionId, (watching.get(sessionId) ?? 0) + 1)
    void load(sessionId)
    let ended = false
    return () => {
      if (ended) return
      ended = true
      const left = (watching.get(sessionId) ?? 1) - 1
      if (left > 0) watching.set(sessionId, left)
      else watching.delete(sessionId)
    }
  }

  /**
   * Reads the strip of a worker conversation. It never throws: a conversation that is not a worker (the answer is
   * `null`) or is gone loses its strip, any other failure keeps the last one.
   */
  async function loadWorker(sessionId: string): Promise<void> {
    const ticket = ++clock
    workerTickets.set(sessionId, ticket)
    try {
      const lifetime = await api.getWorkerLifetime(sessionId)
      if (workerTickets.get(sessionId) !== ticket) return
      if (lifetime) lifetimes.value[sessionId] = lifetime
      else delete lifetimes.value[sessionId]
    } catch (e) {
      if (workerTickets.get(sessionId) === ticket && e instanceof ApiError && e.status === 404) delete lifetimes.value[sessionId]
    }
  }

  /** The strip of a worker is on screen: reads it now and rereads it on every change. Returns what ends the watch. */
  function watchWorker(sessionId: string): () => void {
    watchingWorkers.set(sessionId, (watchingWorkers.get(sessionId) ?? 0) + 1)
    void loadWorker(sessionId)
    let ended = false
    return () => {
      if (ended) return
      ended = true
      const left = (watchingWorkers.get(sessionId) ?? 1) - 1
      if (left > 0) watchingWorkers.set(sessionId, left)
      else watchingWorkers.delete(sessionId)
    }
  }

  /** `orchestration.changed` (or the socket coming back): only the docks and strips on screen are read again. */
  function reloadWatched(): void {
    for (const id of watching.keys()) void load(id)
    for (const id of watchingWorkers.keys()) void loadWorker(id)
  }

  /** The person keeps the worker open or lets it close by itself again. The strip is read again either way. */
  async function keepOpen(sessionId: string, dispatchId: string, keep: boolean): Promise<void> {
    try {
      await api.setKeepOpen(dispatchId, keep)
    } finally {
      await loadWorker(sessionId)
    }
  }

  async function stop(sessionId: string, dispatchId: string): Promise<void> {
    try {
      await api.stopDispatch(dispatchId)
    } finally {
      await load(sessionId)
    }
  }

  async function clear(sessionId: string, dispatchId: string): Promise<void> {
    try {
      await api.clearDispatch(dispatchId)
    } finally {
      await load(sessionId)
    }
  }

  /** The person answers a permission request. The dock is read again either way: a 409 means it is already closed. */
  async function answerApproval(sessionId: string, approvalId: string, decision: 'allow' | 'deny'): Promise<void> {
    try {
      await api.answerApproval(approvalId, decision)
    } finally {
      await load(sessionId)
    }
  }

  async function clearFailed(sessionId: string): Promise<void> {
    try {
      await api.clearFailedDispatches(sessionId)
    } finally {
      await load(sessionId)
    }
  }

  return { docks, lifetimes, load, watch, loadWorker, watchWorker, keepOpen, reloadWatched, stop, clear, clearFailed, answerApproval }
})
