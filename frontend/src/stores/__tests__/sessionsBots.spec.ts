import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import { ref } from 'vue'
import type { ConnectionStatus } from '../../types/events'

vi.mock('../../api/socket', () => ({
  useEventSocket: () => ({ status: ref<ConnectionStatus>('connected') }),
}))

import StartView from '../../views/StartView.vue'
import InboxView from '../../views/InboxView.vue'
import AppSidebar from '../../components/sidebar/AppSidebar.vue'
import AppHeader from '../../components/shell/AppHeader.vue'
import SidebarLane from '../../components/sidebar/SidebarLane.vue'
import { createAppRouter } from '../../router'
import { localDay } from '../../deliveries'
import { useBotsStore } from '../bots'
import { useProjectsStore } from '../projects'
import { useSessionsStore } from '../sessions'
import { jsonResponse, makeBot, makeProject, makeSession, routeFetch } from '../../test/factories'
import type { Session } from '../../types/api'

enableAutoUnmount(afterEach)
let pinia: Pinia

const BOT = { id: 'b1', name: 'Ana', mascot: 'A1', color: '#b3dbf4', home: true }
const NOW = Math.floor(Date.now() / 1000)

function botSession(overrides: Partial<Session> = {}): Session {
  return makeSession({ session_id: 'bs1', project_id: 90, title: 'Home Chat', cwd: '/bots/ana', bot: BOT, last_activity_at: NOW, ...overrides })
}

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
})
afterEach(() => vi.unstubAllGlobals())

describe('sessões de bot no store (Review Focus 1)', () => {
  it('a carga inicial traz as sessões dos bots de GET /api/sessions, sem uma chamada por bot, e as guarda à parte', async () => {
    const fetch = routeFetch({
      'GET /api/projects/1/sessions': () => jsonResponse([makeSession({ session_id: 'a' })]),
      'GET /api/sessions': () => jsonResponse([makeSession({ session_id: 'a' }), botSession()]),
    })
    vi.stubGlobal('fetch', fetch)
    const store = useSessionsStore()
    await store.loadAll([1])
    expect(store.all.map((s) => s.session_id)).toEqual(['a'])
    expect(store.withBots.map((s) => s.session_id).sort()).toEqual(['a', 'bs1'])
    expect(store.botSessions.bs1?.bot?.name).toBe('Ana')
    expect(store.byProject[90]).toBeUndefined()
    expect(store.find('bs1')?.title).toBe('Home Chat')
    expect(fetch.mock.calls.map((c) => String(c[0])).filter((u) => u.includes('/api/sessions'))).toEqual(['/api/sessions'])
  })

  it('se a lista de todas as sessões falha, os projetos carregam do mesmo jeito', async () => {
    vi.stubGlobal('fetch', routeFetch({ 'GET /api/projects/1/sessions': () => jsonResponse([makeSession({ session_id: 'a' })]) }))
    const store = useSessionsStore()
    await store.loadAll([1])
    expect(store.all.map((s) => s.session_id)).toEqual(['a'])
    expect(store.loaded).toBe(true)
  })

  it('uma recarga tira a sessão de bot que sumiu da lista', async () => {
    let listed: Session[] = [botSession()]
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/projects/1/sessions': () => jsonResponse([]),
      'GET /api/sessions': () => jsonResponse(listed),
    }))
    const store = useSessionsStore()
    await store.loadAll([1])
    expect(store.withBots).toHaveLength(1)
    listed = []
    await store.loadAll([1])
    expect(store.withBots).toHaveLength(0)
  })

  it('session.updated de uma sessão de bot vai para botSessions, nunca para um projeto', () => {
    const store = useSessionsStore()
    store.applyEvent({ session_id: 'bs1', seq: 1, type: 'session.updated', data: botSession() })
    expect(store.all).toEqual([])
    expect(store.byProject[90]).toBeUndefined()
    expect(store.withBots.map((s) => s.session_id)).toEqual(['bs1'])
  })

  it('session.updated seguinte substitui a sessão, e session.state e session.title mexem nela', () => {
    const store = useSessionsStore()
    store.applyEvent({ session_id: 'bs1', seq: 1, type: 'session.updated', data: botSession() })
    store.applyEvent({ session_id: 'bs1', seq: 2, type: 'session.updated', data: botSession({ title: 'Outro', display_state: 'running' }) })
    store.applyEvent({ session_id: 'bs1', seq: 3, type: 'session.state', data: { state: 'running', error: null } })
    store.applyEvent({ session_id: 'bs1', seq: 4, type: 'session.title', data: { title: 'Título novo' } })
    expect(store.withBots).toHaveLength(1)
    expect(store.find('bs1')).toMatchObject({ title: 'Título novo', state: 'running' })
  })

  it('session.state de uma sessão de bot que a tela não conhecia busca a sessão e não abre um projeto', async () => {
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/sessions/bs1': () => jsonResponse({ session_id: 'bs1', project_id: 90, title: 'Home Chat', cwd: '/bots/ana', state: 'running', error: null, seq: 1, items: [], prompts: [], init: null }),
      'GET /api/projects/90/sessions': () => jsonResponse([botSession()]),
    }))
    const store = useSessionsStore()
    store.applyEvent({ session_id: 'bs1', seq: 1, type: 'session.state', data: { state: 'running', error: null } })
    await flushPromises()
    expect(store.byProject[90]).toBeUndefined()
    expect(store.all).toEqual([])
    expect(store.withBots.map((s) => s.session_id)).toEqual(['bs1'])
  })

  it('a recarga do projeto do bot tira a sessão encerrada ou removida, e mantém a que um evento acabou de anunciar', () => {
    const store = useSessionsStore()
    store.setForProject(90, [botSession(), botSession({ session_id: 'bs2', title: 'Lateral' })])
    expect(store.withBots).toHaveLength(2)
    store.setForProject(90, [botSession()])
    expect(store.withBots.map((s) => s.session_id)).toEqual(['bs1'])
    // Todas sumiram: a lista vem vazia e o projeto do bot continua sem entrada própria.
    store.setForProject(90, [])
    expect(store.withBots).toEqual([])
    expect(store.byProject[90]).toBeUndefined()
  })

  it('uma sessão anunciada por evento depois do pedido da lista não é tirada por ela', () => {
    const store = useSessionsStore()
    store.setForProject(90, [botSession()])
    store.applyEvent({ session_id: 'bs9', seq: 1, type: 'session.updated', data: botSession({ session_id: 'bs9', title: 'Nova' }) })
    store.setForProject(90, [botSession()], 0)
    expect(store.withBots.map((s) => s.session_id).sort()).toEqual(['bs1', 'bs9'])
  })

  it('uma sessão que passa a ser de bot sai do projeto onde estava', () => {
    const store = useSessionsStore()
    store.setForProject(90, [makeSession({ session_id: 'bs1', project_id: 90 })])
    store.upsert(botSession())
    expect(store.all).toEqual([])
    expect(store.withBots).toHaveLength(1)
  })
})

describe('sessões de bot nas telas', () => {
  beforeEach(() => {
    const projects = useProjectsStore(pinia)
    projects.projects = [makeProject({ id: 1, name: 'Loja' })]
    projects.loaded = true
    const sessions = useSessionsStore(pinia)
    sessions.loaded = true
    sessions.setForProject(1, [makeSession({ session_id: 'c1', title: 'Conversa comum', unread: true, last_activity_at: NOW - 10 })])
    sessions.upsert(botSession({ unread: true, title: 'Home Chat' }))
    vi.stubGlobal('fetch', routeFetch({
      [`GET /api/deliveries?date=${localDay()}`]: () => jsonResponse({ date: localDay(), agent_enabled: false, deliveries: [], in_progress: [], prev_day: null, next_day: null }),
      'GET /api/projects/1/git': () => jsonResponse({ repos: [] }),
    }))
  })

  it('o Início lista a sessão do bot com o nome do bot, e ela abre a página do bot', async () => {
    const router = createAppRouter(createMemoryHistory())
    await router.push('/inicio')
    const wrapper = mount(StartView, { global: { plugins: [pinia, router] } })
    await flushPromises()
    const rows = wrapper.findAll('[data-test="start-waiting"]')
    expect(rows).toHaveLength(2)
    const row = rows.find((r) => r.text().includes('Conversa principal'))!
    expect(row.text()).toContain('Ana')
    expect(row.attributes('href')).toBe('/bots/b1?chat=bs1')
    expect(row.find('img[alt="Ana"]').exists()).toBe(true)
  })

  it('a Inbox lista a sessão do bot com o nome do bot no lugar do projeto', async () => {
    const router = createAppRouter(createMemoryHistory())
    await router.push('/inbox?aba=nao-lidas')
    const wrapper = mount(InboxView, { global: { plugins: [pinia, router] } })
    await flushPromises()
    const rows = wrapper.findAll('[data-test="conversation-row"]')
    expect(rows).toHaveLength(2)
    const row = rows.find((r) => r.text().includes('Conversa principal'))!
    expect(row.get('[data-test="row-project"]').text()).toContain('Ana')
    expect(row.get('[data-test="row-link"]').attributes('href')).toBe('/bots/b1?chat=bs1')
    expect(row.find('img[alt="Ana"]').exists()).toBe(true)
    expect(rows.find((r) => r.text().includes('Conversa comum'))!.find('img').exists()).toBe(false)
  })

  it('o contador da Caixa no cabeçalho soma as sessões dos bots', async () => {
    const router = createAppRouter(createMemoryHistory())
    await router.push('/inicio')
    const wrapper = mount(AppHeader, { global: { plugins: [pinia, router] } })
    await flushPromises()
    expect(wrapper.get('[data-test="inbox-count"]').text()).toBe('2')
  })

  it('"Para revisar" não mostra a sessão do bot, nem marcada para revisão', async () => {
    useSessionsStore(pinia).upsert(botSession({ mark: 'review' }))
    const router = createAppRouter(createMemoryHistory())
    await router.push('/inicio')
    const wrapper = mount(SidebarLane, { props: { lane: 'review', title: 'Para revisar' }, global: { plugins: [pinia, router] } })
    await flushPromises()
    expect(wrapper.find('[data-test="lane-review"]').exists()).toBe(false)
  })

  describe('com "Ativar bots" desligado', () => {
    beforeEach(() => {
      const bots = useBotsStore(pinia)
      bots.settings = { ...bots.settings, enabled: false }
    })

    it('withBots devolve só as conversas dos projetos, e volta com o interruptor', () => {
      const sessions = useSessionsStore(pinia)
      expect(sessions.withBots.map((s) => s.session_id)).toEqual(['c1'])
      const bots = useBotsStore(pinia)
      bots.settings = { ...bots.settings, enabled: true }
      expect(sessions.withBots.map((s) => s.session_id).sort()).toEqual(['bs1', 'c1'])
    })

    it('o Início não lista a sessão do bot', async () => {
      const router = createAppRouter(createMemoryHistory())
      await router.push('/inicio')
      const wrapper = mount(StartView, { global: { plugins: [pinia, router] } })
      await flushPromises()
      const rows = wrapper.findAll('[data-test="start-waiting"]')
      expect(rows).toHaveLength(1)
      expect(rows[0]!.text()).not.toContain('Home Chat')
    })

    it('a Inbox não lista a sessão do bot', async () => {
      const router = createAppRouter(createMemoryHistory())
      await router.push('/inbox?aba=nao-lidas')
      const wrapper = mount(InboxView, { global: { plugins: [pinia, router] } })
      await flushPromises()
      expect(wrapper.findAll('[data-test="conversation-row"]')).toHaveLength(1)
      expect(wrapper.text()).not.toContain('Home Chat')
    })

    it('o contador da Caixa no cabeçalho não soma as sessões dos bots', async () => {
      const router = createAppRouter(createMemoryHistory())
      await router.push('/inicio')
      const wrapper = mount(AppHeader, { global: { plugins: [pinia, router] } })
      await flushPromises()
      expect(wrapper.get('[data-test="inbox-count"]').text()).toBe('1')
    })

    it('a barra lateral não mostra a seção Bots nem os chats dos bots em "Conversas abertas"', async () => {
      const bots = useBotsStore(pinia)
      bots.bots = [makeBot({ id: 'b1', name: 'Ana', project_id: 90 })]
      bots.loaded = true
      const router = createAppRouter(createMemoryHistory())
      await router.push('/inicio')
      const wrapper = mount(AppSidebar, { global: { plugins: [pinia, router] } })
      await flushPromises()
      expect(wrapper.find('[data-test="bots-section"]').exists()).toBe(false)
      expect(wrapper.find('[data-test="bot-session-group"]').exists()).toBe(false)
      bots.settings = { ...bots.settings, enabled: true }
      await flushPromises()
      expect(wrapper.find('[data-test="bots-section"]').exists()).toBe(true)
      expect(wrapper.find('[data-test="bot-session-group"]').exists()).toBe(true)
    })
  })
})
