import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { EventSocket, type SocketLike } from '../../api/socket'
import { DEFAULT_NOTIFICATION_PREFS, notificationPrefs } from '../../notificationPrefs'
import { jsonResponse, makeTidyUpView, makeUpNext, routeFetch } from '../../test/factories'
import { useBotRoutinesStore } from '../botRoutines'
import { bindRealtime } from '../realtime'

class FakeSocket implements SocketLike {
  onopen: ((ev: unknown) => void) | null = null
  onclose: ((ev: unknown) => void) | null = null
  onerror: ((ev: unknown) => void) | null = null
  onmessage: ((ev: { data: unknown }) => void) | null = null
  close() {}
}

let reads: { unseen: number; upNext: number }

function connect() {
  const sockets: FakeSocket[] = []
  const socket = new EventSocket({ url: 'ws://x/ws', createSocket: () => { const s = new FakeSocket(); sockets.push(s); return s }, initialDelay: 10 })
  bindRealtime(socket, {})
  socket.connect()
  sockets[0]!.onopen?.({})
  const send = (type: string, data: unknown) =>
    sockets.at(-1)!.onmessage?.({ data: JSON.stringify({ session_id: null, seq: 0, type, data }) })
  return { sockets, send }
}

beforeEach(() => {
  setActivePinia(createPinia())
  vi.useFakeTimers()
  localStorage.clear()
  notificationPrefs.value = { ...DEFAULT_NOTIFICATION_PREFS }
  Object.defineProperty(document, 'hidden', { value: true, configurable: true })
  reads = { unseen: 0, upNext: 0 }
  vi.stubGlobal('fetch', routeFetch({
    'GET /api/bots/up-next/unseen': () => { reads.unseen++; return jsonResponse({ unseen: {} }) },
    'GET /api/bots/b1/up-next': () => { reads.upNext++; return jsonResponse(makeUpNext()) },
    'GET /api/bots/b1/tidy-up': () => jsonResponse({ tidyUp: makeTidyUpView() }),
  }))
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  Object.defineProperty(document, 'hidden', { value: false, configurable: true })
})

describe('as rotinas dos bots no tempo real', () => {
  it('bots.changed lê as rotinas de novo, uma vez por rajada', async () => {
    const { send } = connect()
    await useBotRoutinesStore().loadBot('b1')
    reads = { unseen: 0, upNext: 0 }
    send('bots.changed', {})
    send('bots.changed', {})
    send('bots.changed', {})
    await vi.advanceTimersByTimeAsync(400)
    await flushPromises()
    expect(reads).toEqual({ unseen: 1, upNext: 1 })
  })

  it('ao religar o socket, as rotinas são lidas de novo', async () => {
    const { sockets } = connect()
    await useBotRoutinesStore().loadBot('b1')
    reads = { unseen: 0, upNext: 0 }
    sockets[0]!.onclose?.({})
    await vi.advanceTimersByTimeAsync(50)
    sockets.at(-1)!.onopen?.({})
    await vi.advanceTimersByTimeAsync(400)
    await flushPromises()
    expect(reads.unseen).toBeGreaterThanOrEqual(1)
    expect(reads.upNext).toBeGreaterThanOrEqual(1)
  })
})
