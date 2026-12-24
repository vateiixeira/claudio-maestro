import { defineStore } from 'pinia'
import { ref } from 'vue'
import * as api from '../api/bots'
import { ApiError } from '../api/http'
import type { Bot, BotChat, BotOverview, BotsSettings } from '../types/api'
import { useBotRoutinesStore } from './botRoutines'
import { useSessionsStore } from './sessions'

/** Events that come close together become one reading. */
const COALESCE_MS = 250

/** What a coalesced reading has to read: everything, or the summary and the chats of the bots named. */
interface Pending {
  all: boolean
  overview: boolean
  chatsOf: Set<string>
}

export interface ReloadScope {
  /** Only the summary (`GET /api/bots/overview`). */
  overviewOnly?: boolean
  /** The summary and the chats of this bot (when they are loaded). */
  botId?: string
}

/**
 * The bots, what the sidebar and the panel show of each one (`overview`), the global switches and the chats already opened.
 * The socket keeps it up to date (`bindRealtime`): `reload` reads again, and readings that come within 250 ms are one.
 */
export const useBotsStore = defineStore('bots', () => {
  const bots = ref<Bot[]>([])
  const overview = ref<Record<string, BotOverview>>({})
  const settings = ref<BotsSettings>({ enabled: true, confirm_new_home: true, confirm_delete_automation: true })
  const chats = ref<Record<string, BotChat[]>>({})
  const loaded = ref(false)

  // A reading only writes if no newer one of the same thing started after it.
  let listTicket = 0
  let overviewTicket = 0
  const chatTicket = new Map<string, number>()
  // The bots whose chats were read with the closed ones, so a new reading keeps asking for them.
  const withClosed = new Set<string>()
  let loading: Promise<void> | null = null
  // The bots this screen just deleted: nothing of them is read again, even before the list says they are gone.
  const deleted = new Set<string>()

  function byId(id: string): Bot | undefined {
    return bots.value.find((bot) => bot.id === id)
  }

  /** The bot whose hidden project holds a conversation. */
  function byProject(projectId: number): Bot | undefined {
    return bots.value.find((bot) => bot.project_id === projectId)
  }

  /** The bot that owns a conversation: its Home Chat, one of its chats already read, or one the list of sessions marks as its. */
  function bySession(sessionId: string): Bot | undefined {
    const home = bots.value.find((bot) => bot.chat_session_id === sessionId)
    if (home) return home
    for (const [botId, list] of Object.entries(chats.value)) {
      if (list.some((chat) => chat.sessionId === sessionId)) return byId(botId)
    }
    const botId = useSessionsStore().find(sessionId)?.bot?.id
    return botId ? byId(botId) : undefined
  }

  /** A bot that left the list (deleted here, by another tab or by the CLI): nothing of it stays, not even a reading on its way. */
  function forget(botId: string): void {
    delete chats.value[botId]
    delete overview.value[botId]
    withClosed.delete(botId)
    chatTicket.set(botId, (chatTicket.get(botId) ?? 0) + 1)
    useSessionsStore().forgetBot(botId)
    useBotRoutinesStore().forget(botId)
  }

  /** A bot this screen just deleted: nothing of it stays and nothing of it is read again, without waiting for the next reading of the list. */
  function discard(botId: string): void {
    deleted.add(botId)
    forget(botId)
  }

  /** Reads the bots, their summary and the switches. The parts that arrive are kept even when another fails; the first failure is thrown. */
  function load(): Promise<void> {
    const reading = read().finally(() => { if (loading === reading) loading = null })
    loading = reading
    return reading
  }

  async function read(): Promise<void> {
    const mineList = ++listTicket
    const mineOverview = ++overviewTicket
    const [list, summary, switches] = await Promise.allSettled([api.listBots(), api.getBotsOverview(), api.getBotsSettings()])
    if (mineList === listTicket) {
      if (list.status === 'fulfilled') {
        const kept = new Set(list.value.map((bot) => bot.id))
        for (const gone of bots.value.filter((bot) => !kept.has(bot.id))) forget(gone.id)
        // Once the list no longer holds a deleted bot the list itself says it is gone.
        for (const id of [...deleted]) if (!kept.has(id)) deleted.delete(id)
        bots.value = list.value
        loaded.value = true
      }
      if (switches.status === 'fulfilled') settings.value = switches.value
    }
    if (mineOverview === overviewTicket && summary.status === 'fulfilled') overview.value = indexed(summary.value)
    const failure = [list, summary, switches].find((result) => result.status === 'rejected')
    if (failure) throw (failure as PromiseRejectedResult).reason
  }

  /** Waits for the bots to be read: joins the reading in progress, or starts one if they never were. */
  function ensureLoaded(): Promise<void> {
    if (loaded.value) return Promise.resolve()
    return loading ?? load()
  }

  function indexed(list: BotOverview[]): Record<string, BotOverview> {
    return Object.fromEntries(list.map((entry) => [entry.botId, entry]))
  }

  async function loadOverview(): Promise<void> {
    const mine = ++overviewTicket
    const list = await api.getBotsOverview()
    if (mine === overviewTicket) overview.value = indexed(list)
  }

  async function loadChats(botId: string, includeClosed = false): Promise<void> {
    if (deleted.has(botId)) return
    const mine = (chatTicket.get(botId) ?? 0) + 1
    chatTicket.set(botId, mine)
    if (includeClosed) withClosed.add(botId)
    else withClosed.delete(botId)
    try {
      const list = await api.listBotChats(botId, includeClosed)
      if (chatTicket.get(botId) === mine) chats.value[botId] = list
    } catch (failure) {
      // The bot is gone: that is not a failure of the screen, the next reading of the list drops it.
      if (failure instanceof ApiError && failure.status === 404 && failure.data?.code === 'bot_not_found') {
        if (chatTicket.get(botId) === mine) forget(botId)
        return
      }
      throw failure
    }
  }

  // --- Coalesced reading ---------------------------------------------------------------------------------

  let pending: Pending | null = null
  let timer: ReturnType<typeof setTimeout> | null = null
  let waiting: { promise: Promise<void>; resolve: () => void } | null = null

  /**
   * Reads again, after 250 ms; whatever asks during that time shares the reading. Without a scope it reads everything
   * (bots, summary, switches and the chats loaded); the scopes narrow it down to what an event changed.
   */
  function reload(scope: ReloadScope = {}): Promise<void> {
    pending ??= { all: false, overview: false, chatsOf: new Set() }
    // A bot that is not in the list (already read) or was just deleted has no chats to read: only the summary moves.
    const known = !scope.botId || (!deleted.has(scope.botId) && (!loaded.value || !!byId(scope.botId)))
    if (scope.botId && known) {
      pending.overview = true
      pending.chatsOf.add(scope.botId)
    } else if (scope.overviewOnly || scope.botId) {
      pending.overview = true
    } else {
      pending.all = true
    }
    if (!waiting) {
      let resolve!: () => void
      const promise = new Promise<void>((done) => { resolve = done })
      waiting = { promise, resolve }
    }
    timer ??= setTimeout(run, COALESCE_MS)
    return waiting.promise
  }

  async function run(): Promise<void> {
    const job = pending!
    const done = waiting!
    pending = null
    waiting = null
    timer = null
    try {
      const reads: Promise<unknown>[] = []
      // The list is read first: only the chats of the bots that are still there are read again.
      if (job.all) await load().catch(() => {})
      else if (job.overview) reads.push(loadOverview())
      const botIds = (job.all ? Object.keys(chats.value) : [...job.chatsOf]).filter((id) => id in chats.value && byId(id))
      for (const botId of botIds) reads.push(loadChats(botId, withClosed.has(botId)))
      await Promise.allSettled(reads)
    } finally {
      done.resolve()
    }
  }

  return { bots, overview, settings, chats, loaded, byId, byProject, bySession, discard, load, ensureLoaded, loadOverview, loadChats, reload }
})
