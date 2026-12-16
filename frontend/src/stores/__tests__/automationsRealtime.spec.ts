import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { EventSocket, type SocketLike } from '../../api/socket'
import { DEFAULT_NOTIFICATION_PREFS, notificationPrefs } from '../../notificationPrefs'
import { installFakeNotification } from '../../test/fakeNotification'
import { jsonResponse, makeAutomation, routeFetch } from '../../test/factories'
import { useAutomationsStore } from '../automations'
import { bindRealtime } from '../realtime'

class FakeSocket implements SocketLike {
  onopen: ((ev: unknown) => void) | null = null
  onclose: ((ev: unknown) => void) | null = null
  onerror: ((ev: unknown) => void) | null = null
  onmessage: ((ev: { data: unknown }) => void) | null = null
  close() {}
}

let reads: number
let list: ReturnType<typeof makeAutomation>[]

function connect(options: Parameters<typeof bindRealtime>[1] = {}) {
  const sockets: FakeSocket[] = []
  const socket = new EventSocket({ url: 'ws://x/ws', createSocket: () => { const s = new FakeSocket(); sockets.push(s); return s }, initialDelay: 10 })
  bindRealtime(socket, options)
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
  reads = 0
  list = [makeAutomation({ id: 'a1' })]
  vi.stubGlobal('fetch', routeFetch({
    'GET /api/automations': () => { reads++; return jsonResponse({ automations: list, firedWaits: [] }) },
  }))
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  Object.defineProperty(document, 'hidden', { value: false, configurable: true })
})

describe('bindRealtime e as automações', () => {
  it('automations.changed lê a lista de novo, uma vez por rajada', async () => {
    const { send } = connect()
    send('automations.changed', {})
    send('automations.changed', {})
    send('automations.changed', {})
    await vi.advanceTimersByTimeAsync(300)
    expect(reads).toBe(1)
    expect(useAutomationsStore().automations.map((a) => a.id)).toEqual(['a1'])
  })

  it('ao reconectar lê a lista de novo, porque eventos se perdem com o socket fora', async () => {
    const { sockets } = connect()
    sockets[0]!.onclose?.({})
    await vi.advanceTimersByTimeAsync(20)
    sockets[1]!.onopen?.({})
    await vi.advanceTimersByTimeAsync(300)
    expect(reads).toBe(1)
  })

  it('bots.automation_notice mostra a notificação pronta e o clique abre a sessão', async () => {
    const fake = installFakeNotification('granted')
    vi.spyOn(window, 'focus').mockImplementation(() => {})
    const openSession = vi.fn()
    const { send } = connect({ openSession })
    send('bots.automation_notice', { id: 'n1', kind: 'run_failed', botId: 'b1', title: 'Ana: o run falhou', body: 'Não começou.', sessionId: 's9' })
    await flushPromises()
    expect(fake.instances.map((n) => [n.title, n.options.body])).toEqual([['Ana: o run falhou', 'Não começou.']])
    fake.instances[0]!.click()
    expect(openSession).toHaveBeenCalledWith('s9')
  })
})
