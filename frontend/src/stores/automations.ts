import { defineStore } from 'pinia'
import { ref } from 'vue'
import * as api from '../api/automations'
import { ApiError, errorMessage } from '../api/http'
import { fill } from '../bots/texts'
import { DELETE_FAILED, RUN_QUEUED } from '../automations/texts'
import type { Automation } from '../types/automations'
import { useNoticeStore } from './notice'

/** Events that come close together become one reading. */
const COALESCE_MS = 250

/**
 * The automations of every bot and project, each with its latest run (`lastRun`), and the waits whose run has started.
 * `bindRealtime` calls `reload` on `automations.changed`: readings that come within 250 ms are one, and a reading that
 * ends after a newer one started is dropped. `version` goes up on every reading that is kept, for what hangs on the data.
 */
export const useAutomationsStore = defineStore('automations', () => {
  const automations = ref<Automation[]>([])
  const firedWaits = ref<string[]>([])
  const loaded = ref(false)
  /** The last reading failed; the list is the one before it. */
  const failed = ref(false)
  const version = ref(0)

  // Counts the readings and the local changes: a reading only writes if nothing newer started or ended after it began.
  let ticket = 0
  let reading = 0

  function byId(id: string): Automation | undefined {
    return automations.value.find((automation) => automation.id === id)
  }

  function forBot(botId: string): Automation[] {
    return automations.value.filter((automation) => automation.bot?.botId === botId)
  }

  /** Reads the list. Never throws: a failure leaves the list as it was and sets `failed`. */
  async function load(): Promise<void> {
    const mine = ++ticket
    reading++
    try {
      const found = await api.listAutomations()
      if (mine !== ticket) return
      automations.value = found.automations
      firedWaits.value = found.firedWaits
      loaded.value = true
      failed.value = false
      version.value++
    } catch {
      if (mine === ticket) failed.value = true
    } finally {
      reading--
    }
  }

  /** A change made here ended: a reading that began before it would bring the list as it was, so it is dropped and read again. */
  function invalidate(): void {
    ticket++
    if (reading > 0) void reload()
  }

  let timer: ReturnType<typeof setTimeout> | null = null
  let waiting: { promise: Promise<void>; resolve: () => void } | null = null

  /** Reads again, after 250 ms; whatever asks during that time shares the reading. */
  function reload(): Promise<void> {
    if (!waiting) {
      let resolve!: () => void
      const promise = new Promise<void>((done) => { resolve = done })
      waiting = { promise, resolve }
    }
    timer ??= setTimeout(run, COALESCE_MS)
    return waiting.promise
  }

  async function run(): Promise<void> {
    const done = waiting!
    waiting = null
    timer = null
    try {
      await load()
    } finally {
      done.resolve()
    }
  }

  function replace(automation: Automation): void {
    const index = automations.value.findIndex((entry) => entry.id === automation.id)
    invalidate()
    // The list carries the latest run; the answer of a change does not.
    if (index >= 0) automations.value[index] = { ...automation, lastRun: automations.value[index]!.lastRun }
  }

  /** Puts a saved automation in the list (new, or in place of the one it changes, which keeps its latest run). */
  function upsert(automation: Automation): void {
    invalidate()
    const index = automations.value.findIndex((entry) => entry.id === automation.id)
    if (index >= 0) automations.value[index] = { ...automation, lastRun: automations.value[index]!.lastRun }
    else automations.value.push(automation)
  }

  /** Turns an automation on or off. A refusal goes to the notice bar and the list stays as it was. */
  async function setEnabled(id: string, enabled: boolean): Promise<boolean> {
    try {
      replace(await api.updateAutomation(id, { enabled }))
      return true
    } catch (failure) {
      useNoticeStore().show(errorMessage(failure))
      return false
    }
  }

  /** "Rodar agora": the run enters the queue and the notice says so. */
  async function runNow(id: string): Promise<boolean> {
    try {
      await api.runAutomationNow(id)
      useNoticeStore().show(RUN_QUEUED)
      return true
    } catch (failure) {
      useNoticeStore().show(errorMessage(failure))
      return false
    }
  }

  /** Deletes an automation and its history. One that is already gone (another tab, the CLI) counts as deleted. */
  async function remove(id: string): Promise<boolean> {
    const name = byId(id)?.name
    try {
      await api.deleteAutomation(id)
    } catch (failure) {
      if (!(failure instanceof ApiError && failure.status === 404)) {
        const reason = errorMessage(failure)
        useNoticeStore().show(name ? `${fill(DELETE_FAILED, { name })}: ${reason}` : reason)
        return false
      }
    }
    invalidate()
    automations.value = automations.value.filter((automation) => automation.id !== id)
    firedWaits.value = firedWaits.value.filter((waitId) => waitId !== id)
    return true
  }

  return { automations, firedWaits, loaded, failed, version, byId, forBot, load, reload, upsert, setEnabled, runNow, remove }
})
