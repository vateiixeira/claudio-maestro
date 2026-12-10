import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { EventSocket, type SocketLike } from '../../api/socket'
import { bindRealtime, loadEverything } from '../realtime'
import { useSessionsStore } from '../sessions'
import { useProjectsStore } from '../projects'
import { useGitStore } from '../git'
import { useModelsStore } from '../models'
import { useGroupsStore } from '../groups'
import { useLabelsStore } from '../labels'
import { useDigestStore } from '../digest'
import { useClosureStore } from '../closure'
import { useDeliveriesStore } from '../deliveries'
import { useClaudeCliStore } from '../claudeCli'
import { useOrchestrationStore } from '../orchestration'
import { useBotsStore } from '../bots'
import { useBotItemsStore } from '../botItems'
import { notificationPrefs, DEFAULT_NOTIFICATION_PREFS } from '../../notificationPrefs'
import { installFakeNotification } from '../../test/fakeNotification'
import { jsonResponse, makeBot, makeBotItem, makeBotItemGroups, makeGroup, makeLabel, makeProject, makeSession } from '../../test/factories'

class FakeSocket implements SocketLike {
  onopen: ((ev: unknown) => void) | null = null
  onclose: ((ev: unknown) => void) | null = null
  onerror: ((ev: unknown) => void) | null = null
  onmessage: ((ev: { data: unknown }) => void) | null = null
  close() {}
}

beforeEach(() => {
  setActivePinia(createPinia())
  vi.useFakeTimers()
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('bindRealtime', () => {
  it('leva session.digest e digest.status ao store do agente', () => {
    const sockets: FakeSocket[] = []
    const socket = new EventSocket({
      url: 'ws://x/ws',
      createSocket: () => {
        const s = new FakeSocket()
        sockets.push(s)
        return s
      },
      initialDelay: 10,
    })
    bindRealtime(socket)
    socket.connect()
    sockets[0]!.onopen?.({})
    const digest = { session_id: 's1', read_at: 1, short: 'Faz X', phases: [], plan_done: false, error: null, error_at: null }
    sockets[0]!.onmessage?.({
      data: JSON.stringify({ session_id: null, seq: 0, type: 'session.digest', data: { session_id: 's1', digest } }),
    })
    sockets[0]!.onmessage?.({
      data: JSON.stringify({ session_id: null, seq: 0, type: 'digest.status', data: { enabled: true, running: true, next_run_at: null, paused_until: null } }),
    })
    const store = useDigestStore()
    expect(store.digests.s1?.short).toBe('Faz X')
    expect(store.status?.running).toBe(true)
  })

  it('orchestration.changed relê só o dock em tela', () => {
    const sockets: FakeSocket[] = []
    const socket = new EventSocket({ url: 'ws://x/ws', createSocket: () => { const s = new FakeSocket(); sockets.push(s); return s }, initialDelay: 10 })
    const fetched: string[] = []
    vi.stubGlobal('fetch', vi.fn(async (url: string) => { fetched.push(url); return jsonResponse({ rows: [], approvals: [], timeline: [] }) }))
    bindRealtime(socket)
    socket.connect()
    sockets[0]!.onopen?.({})
    const store = useOrchestrationStore()
    const left = store.watch('on-screen')
    fetched.length = 0
    const event = { data: JSON.stringify({ session_id: null, seq: 0, type: 'orchestration.changed', data: {} }) }
    sockets[0]!.onmessage?.(event)
    expect(fetched).toEqual(['/api/orchestration/sessions/on-screen/coordinator'])
    left()
    fetched.length = 0
    sockets[0]!.onmessage?.(event)
    expect(fetched).toEqual([])
  })

  it('orchestration.changed relê também a faixa do worker em tela', () => {
    const sockets: FakeSocket[] = []
    const socket = new EventSocket({ url: 'ws://x/ws', createSocket: () => { const s = new FakeSocket(); sockets.push(s); return s }, initialDelay: 10 })
    const fetched: string[] = []
    vi.stubGlobal('fetch', vi.fn(async (url: string) => { fetched.push(url); return jsonResponse(null) }))
    bindRealtime(socket)
    socket.connect()
    sockets[0]!.onopen?.({})
    const store = useOrchestrationStore()
    const left = store.watchWorker('w-on-screen')
    fetched.length = 0
    const event = { data: JSON.stringify({ session_id: null, seq: 0, type: 'orchestration.changed', data: {} }) }
    sockets[0]!.onmessage?.(event)
    expect(fetched).toEqual(['/api/orchestration/sessions/w-on-screen/worker'])
    left()
    fetched.length = 0
    sockets[0]!.onmessage?.(event)
    expect(fetched).toEqual([])
  })

  it('leva session.closure ao store da verificação e o invalida ao reconectar', () => {
    const sockets: FakeSocket[] = []
    const socket = new EventSocket({ url: 'ws://x/ws', createSocket: () => { const s = new FakeSocket(); sockets.push(s); return s }, initialDelay: 10 })
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse([])))
    bindRealtime(socket)
    socket.connect()
    sockets[0]!.onopen?.({})
    const closure = { session_id: 's1', verdict: 'can_close', user_actions: [], missing: [], evidence: null, checked_at: 5, error: null, error_at: null }
    sockets[0]!.onmessage?.({
      data: JSON.stringify({ session_id: null, seq: 0, type: 'session.closure', data: { session_id: 's1', closure } }),
    })
    const store = useClosureStore()
    expect(store.closures.s1?.verdict).toBe('can_close')
    sockets[0]!.onclose?.({})
    vi.advanceTimersByTime(10)
    sockets[1]!.onopen?.({})
    expect(store.epoch).toBe(1)
    expect('s1' in store.closures).toBe(false)
  })

  it('leva delivery.updated ao store de entregas e recarrega o dia ao reconectar', async () => {
    const sockets: FakeSocket[] = []
    const socket = new EventSocket({ url: 'ws://x/ws', createSocket: () => { const s = new FakeSocket(); sockets.push(s); return s }, initialDelay: 10 })
    const fetchMock = vi.fn(async (url: string) =>
      url === '/api/deliveries?date=2026-10-07'
        ? jsonResponse({ date: '2026-10-07', agent_enabled: true, deliveries: [], in_progress: [] })
        : jsonResponse([]),
    )
    vi.stubGlobal('fetch', fetchMock)
    const store = useDeliveriesStore()
    store.day = {
      date: '2026-10-07', agent_enabled: true, in_progress: [], prev_day: null, next_day: null,
      deliveries: [{ id: 1, session_id: 's1', project_id: 1, project_name: 'app', title: 'T', finished_at: 5, status: 'pending', summary_title: null, bullets: [], error: null }],
    }
    store.date = '2026-10-07'
    bindRealtime(socket)
    socket.connect()
    sockets[0]!.onopen?.({})
    const updated = { id: 1, session_id: 's1', project_id: 1, project_name: 'app', title: 'T', finished_at: 5, status: 'done', summary_title: 'Feito', bullets: ['a'], error: null }
    sockets[0]!.onmessage?.({
      data: JSON.stringify({ session_id: null, seq: 0, type: 'delivery.updated', data: updated }),
    })
    expect(store.day?.deliveries[0]?.summary_title).toBe('Feito')
    sockets[0]!.onclose?.({})
    vi.advanceTimersByTime(10)
    sockets[1]!.onopen?.({})
    await flushPromises()
    expect(fetchMock).toHaveBeenCalledWith('/api/deliveries?date=2026-10-07', expect.anything())
    expect(store.day?.deliveries).toEqual([])
  })

  it('relê o estado do agente de resumos ao reconectar', async () => {
    const sockets: FakeSocket[] = []
    const socket = new EventSocket({ url: 'ws://x/ws', createSocket: () => { const s = new FakeSocket(); sockets.push(s); return s }, initialDelay: 10 })
    const status = { enabled: true, running: true, next_run_at: 50, paused_until: null }
    const fetchMock = vi.fn(async (url: string) =>
      url === '/api/digest/config' ? jsonResponse({ config: {}, status }) : jsonResponse([]),
    )
    vi.stubGlobal('fetch', fetchMock)
    const store = useDigestStore()
    store.applyStatus({ enabled: true, running: false, next_run_at: null, paused_until: null })
    bindRealtime(socket)
    socket.connect()
    sockets[0]!.onopen?.({})
    sockets[0]!.onclose?.({})
    vi.advanceTimersByTime(10)
    sockets[1]!.onopen?.({})
    await flushPromises()
    expect(fetchMock).toHaveBeenCalledWith('/api/digest/config', expect.anything())
    expect(store.status).toEqual(status)
  })

  it('ignora a falha ao reler o estado do agente ao reconectar', async () => {
    const sockets: FakeSocket[] = []
    const socket = new EventSocket({ url: 'ws://x/ws', createSocket: () => { const s = new FakeSocket(); sockets.push(s); return s }, initialDelay: 10 })
    vi.stubGlobal('fetch', vi.fn(async (url: string) =>
      url === '/api/digest/config' ? new Response('x', { status: 500 }) : jsonResponse([]),
    ))
    const store = useDigestStore()
    const before = { enabled: true, running: false, next_run_at: null, paused_until: null }
    store.applyStatus(before)
    bindRealtime(socket)
    socket.connect()
    sockets[0]!.onopen?.({})
    sockets[0]!.onclose?.({})
    vi.advanceTimersByTime(10)
    sockets[1]!.onopen?.({})
    await flushPromises()
    expect(store.status).toEqual(before)
  })

  it('leva session.state e session.title ao store e recarrega ao reconectar', async () => {
    const sockets: FakeSocket[] = []
    const socket = new EventSocket({
      url: 'ws://x/ws',
      createSocket: () => {
        const s = new FakeSocket()
        sockets.push(s)
        return s
      },
      initialDelay: 10,
    })
    const sessions = useSessionsStore()
    const projects = useProjectsStore()
    projects.projects = [makeProject({ id: 1 })]
    sessions.setForProject(1, [makeSession({ session_id: 'a' })])

    bindRealtime(socket)
    socket.connect()
    sockets[0]!.onopen?.({})

    sockets[0]!.onmessage?.({
      data: JSON.stringify({ session_id: 'a', seq: 1, type: 'session.state', data: { state: 'running', error: null } }),
    })
    sockets[0]!.onmessage?.({
      data: JSON.stringify({ session_id: 'a', seq: 2, type: 'session.title', data: { title: 'Olá' } }),
    })
    expect(sessions.find('a')).toMatchObject({ state: 'running', title: 'Olá' })

    const fetchMock = vi.fn(async (url: string) =>
      url === '/api/projects'
        ? jsonResponse([makeProject({ id: 1 })])
        : jsonResponse([makeSession({ session_id: 'a', state: 'idle', title: 'Olá' })]),
    )
    vi.stubGlobal('fetch', fetchMock)
    sockets[0]!.onclose?.({})
    vi.advanceTimersByTime(10)
    sockets[1]!.onopen?.({})
    await flushPromises()

    expect(fetchMock).toHaveBeenCalledWith('/api/projects', expect.anything())
    expect(fetchMock).toHaveBeenCalledWith('/api/projects/1/sessions', expect.anything())
    expect(sessions.find('a')?.state).toBe('idle')
    expect(fetchMock).toHaveBeenCalledWith('/api/models', expect.anything())
  })

  it('project.synced recarrega as sessões do projeto', async () => {
    const sockets: FakeSocket[] = []
    const socket = new EventSocket({ url: 'ws://x/ws', createSocket: () => { const s = new FakeSocket(); sockets.push(s); return s }, initialDelay: 10 })
    const sessions = useSessionsStore()
    sessions.setForProject(2, [])
    const fetchMock = vi.fn(async (url: string) =>
      url === '/api/projects'
        ? jsonResponse([makeProject({ id: 2, hidden_sessions: 4 })])
        : jsonResponse([makeSession({ session_id: 'z', project_id: 2, title: 'Sincronizada' })]),
    )
    vi.stubGlobal('fetch', fetchMock)
    bindRealtime(socket)
    socket.connect()
    sockets[0]!.onopen?.({})
    sockets[0]!.onmessage?.({ data: JSON.stringify({ session_id: null, seq: 0, type: 'project.synced', data: { project_id: 2 } }) })
    await flushPromises()
    expect(fetchMock).toHaveBeenCalledWith('/api/projects/2/sessions', expect.anything())
    expect(sessions.find('z')?.title).toBe('Sincronizada')
  })

  it('groups.changed recarrega os agrupadores', async () => {
    const sockets: FakeSocket[] = []
    const socket = new EventSocket({ url: 'ws://x/ws', createSocket: () => { const s = new FakeSocket(); sockets.push(s); return s }, initialDelay: 10 })
    const fetchMock = vi.fn(async () => jsonResponse([makeGroup({ id: 7, project_id: 2 })]))
    vi.stubGlobal('fetch', fetchMock)
    bindRealtime(socket)
    socket.connect()
    sockets[0]!.onopen?.({})
    sockets[0]!.onmessage?.({ data: JSON.stringify({ session_id: null, seq: 0, type: 'groups.changed', data: { project_id: 2 } }) })
    await flushPromises()
    expect(fetchMock).toHaveBeenCalledWith('/api/groups', expect.anything())
    expect(useGroupsStore().byId(7)?.project_id).toBe(2)
  })

  it('loadEverything também carrega os agrupadores', async () => {
    const fetchMock = vi.fn(async (url: string) => {
      if (url === '/api/projects') return jsonResponse([makeProject({ id: 1 })])
      if (url === '/api/groups') return jsonResponse([makeGroup({ id: 3 })])
      return jsonResponse([])
    })
    vi.stubGlobal('fetch', fetchMock)
    await loadEverything()
    await flushPromises()
    expect(fetchMock).toHaveBeenCalledWith('/api/groups', expect.anything())
    expect(useGroupsStore().byId(3)).toBeDefined()
  })

  it('labels.changed recarrega o catálogo de etiquetas', async () => {
    const sockets: FakeSocket[] = []
    const socket = new EventSocket({ url: 'ws://x/ws', createSocket: () => { const s = new FakeSocket(); sockets.push(s); return s }, initialDelay: 10 })
    const fetchMock = vi.fn(async () => jsonResponse([makeLabel({ id: 7, slug: 'urgente' })]))
    vi.stubGlobal('fetch', fetchMock)
    bindRealtime(socket)
    socket.connect()
    sockets[0]!.onopen?.({})
    sockets[0]!.onmessage?.({ data: JSON.stringify({ session_id: null, seq: 0, type: 'labels.changed', data: {} }) })
    await flushPromises()
    expect(fetchMock).toHaveBeenCalledWith('/api/labels', expect.anything())
    expect(useLabelsStore().byId(7)?.slug).toBe('urgente')
  })

  it('loadEverything também carrega as etiquetas', async () => {
    const fetchMock = vi.fn(async (url: string) => {
      if (url === '/api/projects') return jsonResponse([makeProject({ id: 1 })])
      if (url === '/api/labels') return jsonResponse([makeLabel({ id: 3 })])
      return jsonResponse([])
    })
    vi.stubGlobal('fetch', fetchMock)
    await loadEverything()
    await flushPromises()
    expect(fetchMock).toHaveBeenCalledWith('/api/labels', expect.anything())
    expect(useLabelsStore().byId(3)).toBeDefined()
  })

  it('loadEverything e a reconexão não pedem agentes, avisos nem decisões', async () => {
    const sockets: FakeSocket[] = []
    const socket = new EventSocket({ url: 'ws://x/ws', createSocket: () => { const s = new FakeSocket(); sockets.push(s); return s }, initialDelay: 10 })
    const fetchMock = vi.fn(async (url: string) => {
      if (url === '/api/projects') return jsonResponse([makeProject({ id: 1 })])
      return jsonResponse([])
    })
    vi.stubGlobal('fetch', fetchMock)
    await loadEverything()
    bindRealtime(socket)
    socket.connect()
    sockets[0]!.onopen?.({})
    sockets[0]!.onclose?.({})
    vi.advanceTimersByTime(10)
    sockets[1]!.onopen?.({})
    await flushPromises()
    const urls = fetchMock.mock.calls.map(([u]) => String(u))
    expect(urls.filter((u) => /^\/api\/(agents|agent-notices|decisions|tasks|routines)/.test(u))).toEqual([])
  })

  const CLAUDE_STATE = {
    in_use: { source: 'system', version: '2.1.294' },
    system: { path: '/opt/bin/claude', version: '2.1.294' },
    bundled: { version: '2.1.284' },
    forced_bundled: false,
    can_update: true,
    job: null,
    latest: { version: '2.1.296', channel: 'latest', checked_at: 5 },
    update_available: true,
  }

  it('claude_cli.state aplica o estado na store do Claude', () => {
    const sockets: FakeSocket[] = []
    const socket = new EventSocket({ url: 'ws://x/ws', createSocket: () => { const s = new FakeSocket(); sockets.push(s); return s }, initialDelay: 10 })
    bindRealtime(socket)
    socket.connect()
    sockets[0]!.onopen?.({})
    sockets[0]!.onmessage?.({ data: JSON.stringify({ session_id: null, seq: 0, type: 'claude_cli.state', data: CLAUDE_STATE }) })
    expect(useClaudeCliStore().info?.update_available).toBe(true)
    expect(useClaudeCliStore().info?.latest?.version).toBe('2.1.296')
  })

  it('loadEverything carrega o estado do Claude', async () => {
    const fetchMock = vi.fn(async (url: string) => {
      if (url === '/api/claude-cli') return jsonResponse(CLAUDE_STATE)
      if (url === '/api/projects') return jsonResponse([])
      return jsonResponse([])
    })
    vi.stubGlobal('fetch', fetchMock)
    await loadEverything()
    await flushPromises()
    expect(fetchMock).toHaveBeenCalledWith('/api/claude-cli', expect.anything())
    expect(useClaudeCliStore().info?.update_available).toBe(true)
  })

  it('leva project.git ao store git', () => {
    const sockets: FakeSocket[] = []
    const socket = new EventSocket({ url: 'ws://x/ws', createSocket: () => { const s = new FakeSocket(); sockets.push(s); return s } })
    bindRealtime(socket)
    socket.connect()
    sockets[0]!.onopen?.({})
    sockets[0]!.onmessage?.({
      data: JSON.stringify({ session_id: null, seq: 0, type: 'project.git', data: { project_id: 1, repos: [{ rel_path: '.', branch: 'dev' }] } }),
    })
    expect(useGitStore().reposFor(1)[0]?.branch).toBe('dev')
  })

  it('models.updated troca a lista de modelos', () => {
    const sockets: FakeSocket[] = []
    const socket = new EventSocket({ url: 'ws://x/ws', createSocket: () => { const s = new FakeSocket(); sockets.push(s); return s } })
    bindRealtime(socket)
    socket.connect()
    sockets[0]!.onopen?.({})
    const models = [{ value: 'x', displayName: 'X', description: 'd', supportsEffort: false, supportedEffortLevels: [] }]
    sockets[0]!.onmessage?.({ data: JSON.stringify({ session_id: null, seq: 0, type: 'models.updated', data: { models } }) })
    expect(useModelsStore().models.map((m) => m.value)).toEqual(['x'])
  })
  it('ignora os eventos que eram da organização de agentes (agent.*, task, decision)', async () => {
    const sockets: FakeSocket[] = []
    const socket = new EventSocket({ url: 'ws://x/ws', createSocket: () => { const s = new FakeSocket(); sockets.push(s); return s } })
    const fetchMock = vi.fn(async () => jsonResponse([]))
    vi.stubGlobal('fetch', fetchMock)
    bindRealtime(socket)
    socket.connect()
    sockets[0]!.onopen?.({})
    const send = (type: string, data: unknown) => sockets[0]!.onmessage?.({ data: JSON.stringify({ session_id: null, seq: 0, type, data }) })
    for (const type of ['agent.run', 'agent.notice', 'agent.changed', 'agent.announcement', 'decision', 'task']) {
      expect(() => send(type, { id: 1 })).not.toThrow()
    }
    await flushPromises()
    expect(fetchMock).not.toHaveBeenCalled()
  })
})

describe('bots.item_asked', () => {
  function connect(options?: Parameters<typeof bindRealtime>[1]) {
    const sockets: FakeSocket[] = []
    const socket = new EventSocket({ url: 'ws://x/ws', createSocket: () => { const s = new FakeSocket(); sockets.push(s); return s }, initialDelay: 10 })
    bindRealtime(socket, options)
    socket.connect()
    sockets[0]!.onopen?.({})
    return (data: unknown) => sockets[0]!.onmessage?.({ data: JSON.stringify({ session_id: null, seq: 0, type: 'bots.item_asked', data }) })
  }
  const data = { botId: 'b1', uid: 'it7', number: 7, title: 'Publicar', question: 'Posso?', eventId: 'e1' }

  beforeEach(() => {
    notificationPrefs.value = { ...DEFAULT_NOTIFICATION_PREFS }
    Object.defineProperty(document, 'hidden', { value: true, configurable: true })
    useBotsStore().bots = [makeBot({ id: 'b1', name: 'Ana' })]
  })
  beforeEach(() => { vi.spyOn(window, 'focus').mockImplementation(() => {}) })
  afterEach(() => { vi.restoreAllMocks(); Object.defineProperty(document, 'hidden', { value: false, configurable: true }) })

  it('mostra o aviso do navegador e o clique abre o item do bot', () => {
    const fake = installFakeNotification('granted')
    const openItem = vi.fn()
    connect({ openItem })(data)
    expect(fake.instances.map((n) => [n.title, n.options.body])).toEqual([['Ana perguntou a você', '#7 Publicar · Posso?']])
    fake.instances[0]!.click()
    expect(openItem).toHaveBeenCalledWith('b1', 'it7')
  })

  it('sem quem abra o item, o aviso aparece e o clique só foca a janela', () => {
    const fake = installFakeNotification('granted')
    connect()(data)
    expect(fake.instances).toHaveLength(1)
    expect(() => fake.instances[0]!.click()).not.toThrow()
  })

  it('com os bots desligados não mostra nada', () => {
    const fake = installFakeNotification('granted')
    const bots = useBotsStore()
    bots.settings = { ...bots.settings, enabled: false }
    connect({ openItem: vi.fn() })(data)
    expect(fake.instances).toHaveLength(0)
  })
})

describe('reconexão e os itens dos bots', () => {
  it('relê os itens que esperam você ao reconectar', async () => {
    const sockets: FakeSocket[] = []
    const socket = new EventSocket({ url: 'ws://x/ws', createSocket: () => { const s = new FakeSocket(); sockets.push(s); return s }, initialDelay: 10 })
    const needsYou = [makeBotItem({ uid: 'i1', status: 'needs_you' })]
    const fetchMock = vi.fn(async (url: string) => (url === '/api/bot-items/needs-you' ? jsonResponse(needsYou) : jsonResponse([])))
    vi.stubGlobal('fetch', fetchMock)
    bindRealtime(socket)
    socket.connect()
    sockets[0]!.onopen?.({})
    sockets[0]!.onclose?.({})
    vi.advanceTimersByTime(10)
    sockets[1]!.onopen?.({})
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()
    expect(fetchMock).toHaveBeenCalledWith('/api/bot-items/needs-you', expect.anything())
    expect(useBotItemsStore().needsYouAll.map((i) => i.uid)).toEqual(['i1'])
  })

  it('ao reconectar relê os grupos de cada bot lido e avisa as páginas de item abertas (touch sem bot)', async () => {
    const sockets: FakeSocket[] = []
    const socket = new EventSocket({ url: 'ws://x/ws', createSocket: () => { const s = new FakeSocket(); sockets.push(s); return s }, initialDelay: 10 })
    const fetchMock = vi.fn(async (url: string) => (url.startsWith('/api/bots/') && url.endsWith('/items') ? jsonResponse(makeBotItemGroups()) : jsonResponse([])))
    vi.stubGlobal('fetch', fetchMock)
    const items = useBotItemsStore()
    items.groups.b1 = makeBotItemGroups()
    items.groups.b2 = makeBotItemGroups()
    bindRealtime(socket)
    socket.connect()
    sockets[0]!.onopen?.({})
    expect(items.touched['*']).toBeUndefined()
    sockets[0]!.onclose?.({})
    vi.advanceTimersByTime(10)
    sockets[1]!.onopen?.({})
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()
    expect(fetchMock).toHaveBeenCalledWith('/api/bots/b1/items', expect.anything())
    expect(fetchMock).toHaveBeenCalledWith('/api/bots/b2/items', expect.anything())
    expect(items.touched['*']).toBe(1)
  })
})
