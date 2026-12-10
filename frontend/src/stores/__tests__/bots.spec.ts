import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { EventSocket, type SocketLike } from '../../api/socket'
import { bindRealtime } from '../realtime'
import { useBotsStore } from '../bots'
import { useSessionsStore } from '../sessions'
import { jsonResponse, makeBot, makeBotChat, makeBotOverview, makeSession, routeFetch } from '../../test/factories'

class FakeSocket implements SocketLike {
  onopen: ((ev: unknown) => void) | null = null
  onclose: ((ev: unknown) => void) | null = null
  onerror: ((ev: unknown) => void) | null = null
  onmessage: ((ev: { data: unknown }) => void) | null = null
  close() {}
}

const ana = makeBot({ id: 'b1', name: 'Ana', chat_session_id: 'home1', project_id: 90 })
const beto = makeBot({ id: 'b2', name: 'Beto', chat_session_id: 'home2', project_id: 91 })

let calls: string[] = []
let overviewBody = [makeBotOverview({ botId: 'b1' }), makeBotOverview({ botId: 'b2', needsYou: 2 })]
let settingsBody = { enabled: true, confirm_new_home: true }

function stubBackend() {
  calls = []
  const answer = (key: string, body: () => unknown) => () => { calls.push(key); return jsonResponse(body()) }
  vi.stubGlobal('fetch', routeFetch({
    'GET /api/bots': answer('bots', () => [ana, beto]),
    'GET /api/bots/overview': answer('overview', () => overviewBody),
    'GET /api/bots/settings': answer('settings', () => settingsBody),
    'GET /api/bots/b1/chats': answer('chats:b1', () => [makeBotChat({ sessionId: 'home1' }), makeBotChat({ id: 'chat:side1', sessionId: 'side1', home: false, title: 'Lateral' })]),
    'GET /api/bots/b2/chats': answer('chats:b2', () => [makeBotChat({ id: 'chat:home2', sessionId: 'home2' })]),
  }))
}

function connect() {
  const sockets: FakeSocket[] = []
  const socket = new EventSocket({ url: 'ws://x/ws', createSocket: () => { const s = new FakeSocket(); sockets.push(s); return s }, initialDelay: 10 })
  bindRealtime(socket)
  socket.connect()
  sockets[0]!.onopen?.({})
  const send = (type: string, data: unknown, session_id: string | null = null) =>
    sockets[0]!.onmessage?.({ data: JSON.stringify({ session_id, seq: 0, type, data }) })
  return { socket, sockets, send }
}

beforeEach(() => {
  setActivePinia(createPinia())
  vi.useFakeTimers()
  overviewBody = [makeBotOverview({ botId: 'b1' }), makeBotOverview({ botId: 'b2', needsYou: 2 })]
  settingsBody = { enabled: true, confirm_new_home: true }
  stubBackend()
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('store dos bots: carga', () => {
  it('traz a lista, o resumo e as configurações', async () => {
    const store = useBotsStore()
    expect(store.loaded).toBe(false)
    await store.load()
    expect(store.loaded).toBe(true)
    expect(store.bots.map((b) => b.id)).toEqual(['b1', 'b2'])
    expect(store.overview.b2?.needsYou).toBe(2)
    expect(store.settings).toEqual({ enabled: true, confirm_new_home: true })
    expect(store.byId('b2')?.name).toBe('Beto')
    expect(store.byId('nada')).toBeUndefined()
  })

  it('as configurações começam ligadas até a leitura chegar', () => {
    expect(useBotsStore().settings).toEqual({ enabled: true, confirm_new_home: true })
  })

  it('loadChats guarda os chats do bot pelo id puro da sessão', async () => {
    const store = useBotsStore()
    await store.load()
    await store.loadChats('b1')
    expect(store.chats.b1?.map((c) => c.sessionId)).toEqual(['home1', 'side1'])
  })

  it('bySession acha o dono de um Home Chat, de um chat lateral e de uma sessão que a lista de sessões conhece', async () => {
    const store = useBotsStore()
    await store.load()
    expect(store.bySession('home2')?.id).toBe('b2')
    expect(store.bySession('side1')).toBeUndefined()
    await store.loadChats('b1')
    expect(store.bySession('side1')?.id).toBe('b1')
    useSessionsStore().upsert(makeSession({ session_id: 'worker9', project_id: 91, bot: { id: 'b2', name: 'Beto', mascot: 'A1', color: '#b3dbf4', home: false } }))
    expect(store.bySession('worker9')?.id).toBe('b2')
    expect(store.bySession('qualquer')).toBeUndefined()
  })

  it('uma carga que falha não derruba a tela: guarda o erro e mantém o que tinha', async () => {
    const store = useBotsStore()
    await store.load()
    vi.stubGlobal('fetch', routeFetch({}))
    await expect(store.load()).rejects.toBeTruthy()
    expect(store.bots).toHaveLength(2)
  })
})

describe('store dos bots: eventos do socket', () => {
  async function ready() {
    const store = useBotsStore()
    await store.load()
    await store.loadChats('b1')
    calls.length = 0
    return { store, ...connect() }
  }

  it('bots.changed relê a lista, o resumo, as configurações e os chats já carregados', async () => {
    const { store, send } = await ready()
    send('bots.changed', {})
    await vi.advanceTimersByTimeAsync(250)
    await flushPromises()
    expect(calls.sort()).toEqual(['bots', 'chats:b1', 'overview', 'settings'])
    expect(store.bots).toHaveLength(2)
  })

  it('bots.items_changed relê o resumo (as pendências e a contagem mudam)', async () => {
    const { store, send } = await ready()
    overviewBody = [makeBotOverview({ botId: 'b1', needsYou: 3 }), makeBotOverview({ botId: 'b2' })]
    send('bots.items_changed', { botId: 'b1' })
    await vi.advanceTimersByTimeAsync(250)
    await flushPromises()
    expect(calls).toContain('overview')
    expect(store.overview.b1?.needsYou).toBe(3)
  })

  it('orchestration.changed relê só o resumo', async () => {
    const { send } = await ready()
    send('orchestration.changed', {})
    await vi.advanceTimersByTimeAsync(250)
    await flushPromises()
    expect(calls).toEqual(['overview'])
  })

  it('session.state e session.updated de uma sessão de bot relêem o resumo e os chats daquele bot', async () => {
    const { send } = await ready()
    const session = makeSession({ session_id: 'side1', project_id: 90, bot: { id: 'b1', name: 'Ana', mascot: 'A1', color: '#b3dbf4', home: false } })
    send('session.updated', session, 'side1')
    await vi.advanceTimersByTimeAsync(250)
    await flushPromises()
    expect(calls.sort()).toEqual(['chats:b1', 'overview'])
    calls.length = 0
    send('session.state', { state: 'running', error: null }, 'side1')
    await vi.advanceTimersByTimeAsync(250)
    await flushPromises()
    expect(calls.sort()).toEqual(['chats:b1', 'overview'])
  })

  it('o evento de uma sessão que não é de bot não toca nos bots', async () => {
    const { send } = await ready()
    send('session.updated', makeSession({ session_id: 'comum' }), 'comum')
    await vi.advanceTimersByTimeAsync(500)
    await flushPromises()
    expect(calls).toEqual([])
  })

  it('vários eventos em 250 ms viram uma leitura só', async () => {
    const { send } = await ready()
    for (let i = 0; i < 5; i++) {
      send('bots.items_changed', { botId: 'b1' })
      send('orchestration.changed', {})
      await vi.advanceTimersByTimeAsync(40)
    }
    expect(calls).toEqual([])
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()
    expect(calls.filter((c) => c === 'overview')).toHaveLength(1)
    expect(calls).not.toContain('bots')
  })

  it('uma leitura completa absorve as parciais da mesma janela', async () => {
    const { send } = await ready()
    send('orchestration.changed', {})
    send('bots.changed', {})
    await vi.advanceTimersByTimeAsync(250)
    await flushPromises()
    expect(calls.sort()).toEqual(['bots', 'chats:b1', 'overview', 'settings'])
  })

  it('volta a ler quando um evento chega depois da janela', async () => {
    const { send } = await ready()
    send('orchestration.changed', {})
    await vi.advanceTimersByTimeAsync(250)
    await flushPromises()
    send('orchestration.changed', {})
    await vi.advanceTimersByTimeAsync(250)
    await flushPromises()
    expect(calls).toEqual(['overview', 'overview'])
  })

  it('a reconexão do socket relê tudo', async () => {
    const { sockets } = await ready()
    sockets[0]!.onclose?.({})
    await vi.advanceTimersByTimeAsync(2000)
    sockets[1]?.onopen?.({})
    await vi.advanceTimersByTimeAsync(0)
    await flushPromises()
    expect(calls).toContain('bots')
    expect(calls).toContain('overview')
    expect(calls).toContain('settings')
  })
})
