import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import { createAppRouter } from '../../router'
import { botRoute, botSettingsRoute } from '../routes'
import { useBotsStore } from '../../stores/bots'
import { useSessionsStore } from '../../stores/sessions'
import { jsonResponse, makeBot, makeBotChat, makeBotOverview, makeSession, routeFetch } from '../../test/factories'

const ana = makeBot({ id: 'b1', name: 'Ana', chat_session_id: 'home1', project_id: 90 })

beforeEach(() => setActivePinia(createPinia()))
afterEach(() => vi.unstubAllGlobals())

function backend(extra: Record<string, () => Response> = {}) {
  vi.stubGlobal('fetch', routeFetch({
    'GET /api/bots': () => jsonResponse([ana]),
    'GET /api/bots/overview': () => jsonResponse([makeBotOverview({ botId: 'b1' })]),
    'GET /api/bots/settings': () => jsonResponse({ enabled: true, confirm_new_home: true }),
    'GET /api/bots/b1/chats': () => jsonResponse([makeBotChat({ sessionId: 'home1' }), makeBotChat({ id: 'chat:side1', sessionId: 'side1', home: false })]),
    ...extra,
  }))
}

describe('botRoute', () => {
  it('monta o destino da página do bot, com o chat aberto quando há um', () => {
    expect(botRoute('b1')).toEqual({ name: 'bot', params: { id: 'b1' }, query: {} })
    expect(botRoute('b1', 's1')).toEqual({ name: 'bot', params: { id: 'b1' }, query: { chat: 's1' } })
    const router = createAppRouter(createMemoryHistory())
    expect(router.resolve(botRoute('b1', 's1')).fullPath).toBe('/bots/b1?chat=s1')
    expect(router.resolve(botRoute('b1')).fullPath).toBe('/bots/b1')
  })
})

describe('botSettingsRoute', () => {
  it('monta as configurações do bot, com a seção quando há uma', () => {
    const router = createAppRouter(createMemoryHistory())
    expect(router.resolve(botSettingsRoute('b1')).fullPath).toBe('/bots/b1?panel=settings')
    expect(router.resolve(botSettingsRoute('b1', 'memory')).fullPath).toBe('/bots/b1?panel=settings&section=memory')
    expect(router.resolve(botSettingsRoute('b1', 'memory-history')).fullPath).toBe('/bots/b1?panel=settings&section=memory-history')
  })
})

describe('rota /bots/:id', () => {
  it('existe, recebe o id como prop e fica antes do curinga', async () => {
    backend()
    const router = createAppRouter(createMemoryHistory())
    await router.push('/bots/b1?chat=s1')
    const route = router.currentRoute.value
    expect(route.name).toBe('bot')
    expect(route.params.id).toBe('b1')
    expect(route.matched[0]!.props.default).toBe(true)
    expect(route.meta.bare).toBeUndefined()
  })
})

describe('/sessions/:id de uma sessão de bot', () => {
  it('o Home Chat redireciona para a página do bot com o chat aberto', async () => {
    backend()
    const router = createAppRouter(createMemoryHistory())
    await router.push('/sessions/home1')
    expect(router.currentRoute.value.fullPath).toBe('/bots/b1?chat=home1')
  })

  it('um chat lateral já conhecido pelos chats do bot também', async () => {
    backend()
    const bots = useBotsStore()
    await bots.load()
    await bots.loadChats('b1')
    const router = createAppRouter(createMemoryHistory())
    await router.push('/sessions/side1')
    expect(router.currentRoute.value.fullPath).toBe('/bots/b1?chat=side1')
  })

  it('uma sessão que a lista de sessões marca como de um bot (um worker, por exemplo)', async () => {
    backend()
    useSessionsStore().upsert(makeSession({ session_id: 'w1', project_id: 90, bot: { id: 'b1', name: 'Ana', mascot: 'A1', color: '#b3dbf4', home: false } }))
    const router = createAppRouter(createMemoryHistory())
    await router.push('/sessions/w1')
    expect(router.currentRoute.value.fullPath).toBe('/bots/b1?chat=w1')
  })

  it('uma sessão desconhecida da tela é achada pelo projeto escondido do bot', async () => {
    backend({ 'GET /api/sessions/lateral9': () => jsonResponse({ session_id: 'lateral9', project_id: 90, title: 'x', cwd: '/', state: 'idle', error: null, seq: 0, items: [], prompts: [], init: null }) })
    const router = createAppRouter(createMemoryHistory())
    await router.push('/sessions/lateral9')
    expect(router.currentRoute.value.fullPath).toBe('/bots/b1?chat=lateral9')
  })

  it('trocar só o id dentro de /sessions/:id também redireciona (de uma conversa comum para a de um bot)', async () => {
    backend()
    useSessionsStore().upsert(makeSession({ session_id: 'a', project_id: 1 }))
    const router = createAppRouter(createMemoryHistory())
    await router.push('/sessions/a')
    expect(router.currentRoute.value.name).toBe('session')
    await router.push('/sessions/home1')
    expect(router.currentRoute.value.fullPath).toBe('/bots/b1?chat=home1')
  })

  it('uma conversa comum continua em /sessions/:id', async () => {
    backend({ 'GET /api/sessions/comum': () => jsonResponse({ session_id: 'comum', project_id: 1, title: 'x', cwd: '/', state: 'idle', error: null, seq: 0, items: [], prompts: [], init: null }) })
    const router = createAppRouter(createMemoryHistory())
    await router.push('/sessions/comum')
    expect(router.currentRoute.value.name).toBe('session')
    expect(router.currentRoute.value.params.id).toBe('comum')
  })

  it('sem bots, a conversa abre direto, sem buscar a sessão', async () => {
    const fetch = routeFetch({
      'GET /api/bots': () => jsonResponse([]),
      'GET /api/bots/overview': () => jsonResponse([]),
      'GET /api/bots/settings': () => jsonResponse({ enabled: true, confirm_new_home: true }),
    })
    vi.stubGlobal('fetch', fetch)
    const router = createAppRouter(createMemoryHistory())
    await router.push('/sessions/abc')
    expect(router.currentRoute.value.name).toBe('session')
    expect(fetch.mock.calls.map((c) => String(c[0]))).not.toContain('/api/sessions/abc')
  })

  it('se os bots não carregam, a conversa abre mesmo assim', async () => {
    vi.stubGlobal('fetch', routeFetch({}))
    const router = createAppRouter(createMemoryHistory())
    await router.push('/sessions/abc')
    expect(router.currentRoute.value.name).toBe('session')
  })

  it('as páginas de leitura e de arquivo da sessão não são redirecionadas', async () => {
    backend()
    const router = createAppRouter(createMemoryHistory())
    await router.push('/sessions/home1/ver?caminho=a.md')
    expect(router.currentRoute.value.name).toBe('markdown-view')
  })
})
