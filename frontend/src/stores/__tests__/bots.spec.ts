import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { EventSocket, type SocketLike } from '../../api/socket'
import { bindRealtime } from '../realtime'
import { useBotRoutinesStore } from '../botRoutines'
import { useBotsStore } from '../bots'
import { useSessionsStore } from '../sessions'
import { deleteBotAndForget } from '../../bots/botActions'
import { jsonResponse, makeBot, makeBotChat, makeBotOverview, makeSession, makeTidyUpView, makeUpNext, routeFetch } from '../../test/factories'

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
let settingsBody = { enabled: true, confirm_new_home: true, confirm_delete_automation: true }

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
  settingsBody = { enabled: true, confirm_new_home: true, confirm_delete_automation: true }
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
    expect(store.settings).toEqual({ enabled: true, confirm_new_home: true, confirm_delete_automation: true })
    expect(store.byId('b2')?.name).toBe('Beto')
    expect(store.byId('nada')).toBeUndefined()
  })

  it('as configurações começam ligadas até a leitura chegar', () => {
    expect(useBotsStore().settings).toEqual({ enabled: true, confirm_new_home: true, confirm_delete_automation: true })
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

  it('a reconexão do socket relê também os chats dos bots que já estavam carregados', async () => {
    const { sockets } = await ready()
    sockets[0]!.onclose?.({})
    await vi.advanceTimersByTimeAsync(2000)
    sockets[1]?.onopen?.({})
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()
    expect(calls).toContain('chats:b1')
    expect(calls).not.toContain('chats:b2')
  })
})

describe('store dos bots: bot que some da lista', () => {
  const botSession = (id: string, botId: string) =>
    makeSession({ session_id: id, project_id: botId === 'b1' ? 90 : 91, bot: { id: botId, name: botId, mascot: 'A1', color: '#b3dbf4', home: true } })

  async function withTwoBots() {
    const store = useBotsStore()
    await store.load()
    await store.loadChats('b1')
    await store.loadChats('b2')
    const sessions = useSessionsStore()
    sessions.upsert(botSession('home1', 'b1'))
    sessions.upsert(botSession('side1', 'b1'))
    sessions.upsert(botSession('home2', 'b2'))
    return { store, sessions }
  }

  it('ao sumir da lista, descarta os chats e o resumo dele e as sessões dele; o outro bot fica', async () => {
    const { store, sessions } = await withTwoBots()
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/bots': () => jsonResponse([beto]),
      'GET /api/bots/overview': () => jsonResponse([makeBotOverview({ botId: 'b2' })]),
      'GET /api/bots/settings': () => jsonResponse(settingsBody),
      'GET /api/bots/b2/chats': () => jsonResponse([makeBotChat({ sessionId: 'home2' })]),
    }))
    await store.load()
    expect(store.chats.b1).toBeUndefined()
    expect(store.overview.b1).toBeUndefined()
    expect(Object.keys(sessions.botSessions)).toEqual(['home2'])
    expect(sessions.withBots.map((s) => s.session_id)).toEqual(['home2'])
    expect(store.chats.b2).toHaveLength(1)
  })

  it('o evento bots.changed de fora faz o mesmo e não relê os chats do bot apagado', async () => {
    const { store, sessions } = await withTwoBots()
    const { send } = connect()
    const asked: string[] = []
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/bots': () => { asked.push('bots'); return jsonResponse([beto]) },
      'GET /api/bots/overview': () => jsonResponse([makeBotOverview({ botId: 'b2' })]),
      'GET /api/bots/settings': () => jsonResponse(settingsBody),
      'GET /api/bots/b1/chats': () => { asked.push('chats:b1'); return jsonResponse({ detail: { code: 'bot_not_found', message: 'x' } }, 404) },
      'GET /api/bots/b2/chats': () => { asked.push('chats:b2'); return jsonResponse([makeBotChat({ sessionId: 'home2' })]) },
    }))
    send('bots.changed', {})
    await vi.advanceTimersByTimeAsync(250)
    await flushPromises()
    expect(asked).toContain('chats:b2')
    expect(asked).not.toContain('chats:b1')
    expect(store.chats.b1).toBeUndefined()
    expect(sessions.withBots.map((s) => s.session_id)).toEqual(['home2'])
  })

  it('um evento de um bot apagado (items_changed) não relê os chats dele', async () => {
    const { store } = await withTwoBots()
    const { send } = connect()
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/bots': () => jsonResponse([beto]),
      'GET /api/bots/overview': () => jsonResponse([makeBotOverview({ botId: 'b2' })]),
      'GET /api/bots/settings': () => jsonResponse(settingsBody),
    }))
    await store.load()
    const fetchMock = vi.fn(async (_url: string) => jsonResponse([]))
    vi.stubGlobal('fetch', fetchMock)
    send('bots.items_changed', { botId: 'b1' })
    await vi.advanceTimersByTimeAsync(250)
    await flushPromises()
    expect(fetchMock.mock.calls.map((c) => String(c[0])).filter((url) => url.includes('/b1/'))).toEqual([])
  })

  it('um 404 de bot_not_found ao ler os chats não vira erro: o bot sai da store', async () => {
    const store = useBotsStore()
    await store.load()
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/bots/b1/chats': () => jsonResponse({ detail: { code: 'bot_not_found', message: 'Bot não encontrado.' } }, 404),
    }))
    await expect(store.loadChats('b1')).resolves.toBeUndefined()
    expect(store.chats.b1).toBeUndefined()
  })

  it('uma leitura de chats que volta depois de o bot sumir não o traz de volta', async () => {
    const store = useBotsStore()
    await store.load()
    let release!: () => void
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/bots/b1/chats': () => new Promise<Response>((resolve) => { release = () => resolve(jsonResponse([makeBotChat({ sessionId: 'home1' })])) }),
      'GET /api/bots': () => jsonResponse([beto]),
      'GET /api/bots/overview': () => jsonResponse([makeBotOverview({ botId: 'b2' })]),
      'GET /api/bots/settings': () => jsonResponse(settingsBody),
    }))
    const reading = store.loadChats('b1')
    await store.load()
    release()
    await reading
    expect(store.chats.b1).toBeUndefined()
  })
})

describe('store dos bots: bot apagado por esta tela', () => {
  async function loaded() {
    const store = useBotsStore()
    await store.load()
    await store.loadChats('b1')
    return store
  }

  it('um evento do bot que acabou de ser apagado não relê nada dele, mesmo antes da próxima leitura da lista', async () => {
    const store = await loaded()
    const asked: string[] = []
    vi.stubGlobal('fetch', routeFetch({
      'DELETE /api/bots/b1': () => new Response(null, { status: 204 }),
      'GET /api/bots': () => { asked.push('bots'); return jsonResponse([beto]) },
      'GET /api/bots/overview': () => { asked.push('overview'); return jsonResponse([makeBotOverview({ botId: 'b2' })]) },
      'GET /api/bots/settings': () => jsonResponse(settingsBody),
      'GET /api/bots/b1/chats': () => { asked.push('chats:b1'); return jsonResponse({ detail: { code: 'bot_not_found', message: 'x' } }, 404) },
    }))
    await deleteBotAndForget(store, ana)
    expect(store.chats.b1).toBeUndefined()
    await expect(store.loadChats('b1')).resolves.toBeUndefined()
    void store.reload({ botId: 'b1' })
    await vi.advanceTimersByTimeAsync(250)
    await flushPromises()
    expect(asked).not.toContain('chats:b1')
    expect(asked).toContain('overview')
  })

  it('depois de apagado, os avisos atrasados não fazem ler a conversa nem as rotinas dele', async () => {
    const asked: string[] = []
    const note = (key: string, body: () => unknown, status = 200) => () => { asked.push(key); return jsonResponse(body(), status) }
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/bots': () => jsonResponse([beto]),
      'GET /api/bots/overview': () => jsonResponse([]),
      'GET /api/bots/settings': () => jsonResponse(settingsBody),
      'GET /api/bots/up-next/unseen': () => jsonResponse({ unseen: {} }),
      'GET /api/bots/b1/up-next': note('up-next:b1', () => makeUpNext()),
      'GET /api/bots/b1/tidy-up': note('tidy-up:b1', () => makeTidyUpView()),
      'GET /api/bots/b2/up-next': note('up-next:b2', () => makeUpNext()),
      'GET /api/bots/b2/tidy-up': note('tidy-up:b2', () => makeTidyUpView()),
      'DELETE /api/bots/b1': () => new Response(null, { status: 204 }),
      'GET /api/sessions/home1': note('session:home1', () => ({ detail: 'x' }), 404),
    }))
    const store = useBotsStore()
    store.bots = [ana, beto]
    store.loaded = true
    const routines = useBotRoutinesStore()
    await Promise.all([routines.loadBot('b1'), routines.loadBot('b2')])
    const { send } = connect()
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()
    send('session.updated', makeSession({ session_id: 'home1', project_id: 90, bot: { id: 'b1', name: 'Ana', mascot: 'A1', color: '#b3dbf4', home: true } }), 'home1')
    expect(useSessionsStore().find('home1')).toBeDefined()
    asked.length = 0

    // The backend says it closed the conversation and changed the bots; those events may come before or after the answer of the DELETE.
    send('bots.changed', {})
    await deleteBotAndForget(store, ana)
    expect(routines.upNext.b1).toBeUndefined()
    expect(routines.tidy.b1).toBeUndefined()
    send('session.state', { state: 'closed', error: null }, 'home1')
    send('bots.changed', {})
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()
    expect(asked.sort()).toEqual(['tidy-up:b2', 'up-next:b2'])
  })

  it('reload de um bot que não está na lista (já lida) só relê o resumo', async () => {
    const store = await loaded()
    store.bots = [beto]
    const asked: string[] = []
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/bots/overview': () => { asked.push('overview'); return jsonResponse([]) },
      'GET /api/bots/b1/chats': () => { asked.push('chats:b1'); return jsonResponse([]) },
    }))
    void store.reload({ botId: 'b1' })
    await vi.advanceTimersByTimeAsync(250)
    await flushPromises()
    expect(asked).toEqual(['overview'])
  })
})
