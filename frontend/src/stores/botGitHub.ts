import { defineStore } from 'pinia'
import { reactive } from 'vue'
import { sendMessage } from '../api/http'
import { useConversationStore } from './conversation'
import { getBotGitHub } from '../api/bots'
import type { BotGitHubState } from '../types/api'

interface Entry {
  state: BotGitHubState | null
  busy: boolean
  refreshing: boolean
  failed: boolean
}

type OfferState = 'eligible' | 'sending' | 'sent'
const offerKey = (id: string) => `maestro:github-offer:${id}`

export const useBotGitHubStore = defineStore('botGitHub', () => {
  const offers = reactive(new Map<string, OfferState>())
  const entries = reactive(new Map<string, Entry>())
  const pending = new Map<string, symbol>()

  async function load(id: string, refresh = false): Promise<void> {
    if (pending.has(id) && (!refresh || entries.get(id)?.refreshing)) return
    const ticket = Symbol()
    pending.set(id, ticket)
    entries.set(id, { state: entries.get(id)?.state ?? null, busy: true, refreshing: refresh, failed: false })
    try {
      const state = await getBotGitHub(id, refresh)
      if (pending.get(id) === ticket) entries.set(id, { state, busy: false, refreshing: false, failed: false })
    } catch {
      if (pending.get(id) === ticket) entries.set(id, { state: null, busy: false, refreshing: false, failed: true })
    } finally {
      if (pending.get(id) === ticket) pending.delete(id)
    }
  }

  function saveOffer(id: string, state: 'eligible' | 'sent') {
    offers.set(id, state)
    try {
      sessionStorage.setItem(offerKey(id), state)
    } catch {
      // Memory still covers navigation when storage is unavailable.
    }
  }

  function rememberOffer(id: string, eligible: boolean) {
    if (offers.has(id)) return
    try {
      const saved = sessionStorage.getItem(offerKey(id))
      if (saved === 'eligible' || saved === 'sent') {
        offers.set(id, saved)
        return
      }
    } catch {
      // A fresh offer can still be tracked in memory.
    }
    if (eligible) saveOffer(id, 'eligible')
  }

  async function notify(offerId: string, botId: string, sessionId: string): Promise<void> {
    const entry = entries.get(botId)
    if (!entry || entry.busy || entry.refreshing || entry.state?.status !== 'signed-in' || offers.get(offerId) !== 'eligible') return
    offers.set(offerId, 'sending')
    const conversations = useConversationStore()
    const result = await sendMessage(sessionId, 'I signed in to GitHub (gh) now.').catch((error: unknown) => {
      offers.set(offerId, 'eligible')
      throw error
    })
    saveOffer(offerId, 'sent')
    if (result?.external_activity) conversations.noteExternalActivity(sessionId)
  }

  return { entries, load, offers, rememberOffer, notify }
})
