import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import { ref } from 'vue'

const connection = vi.hoisted(() => ({ status: null as unknown as { value: string } }))
vi.mock('../api/socket', () => ({ useEventSocket: () => ({ status: (connection.status ??= ref('connected')), onSession: () => () => {}, onOpen: () => () => {}, onClose: () => () => {} }) }))
vi.mock('../stores/realtime', () => ({ loadEverything: vi.fn(() => Promise.resolve()) }))

import App from '../App.vue'
import AppSidebar from '../components/sidebar/AppSidebar.vue'
import { renderMarkdown } from '../conversation/markdown'
import { createAppRouter } from '../router'
import { useBotsStore } from '../stores/bots'
import { useNewBotStore } from '../stores/newBot'
import { useNewConversationStore } from '../stores/newConversation'
import { useSessionsStore } from '../stores/sessions'
import { jsonResponse, makeAutomation, makeBot, makeBotItem, makeSession, routeFetch } from '../test/factories'
import { loadEverything } from '../stores/realtime'

enableAutoUnmount(afterEach)
let pinia: ReturnType<typeof createPinia>
beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  vi.stubGlobal('fetch', routeFetch({ 'GET /api/layout': () => jsonResponse({}) }))
})
afterEach(() => vi.unstubAllGlobals())

describe('estrutura do app', () => {
  it('a área principal é o único scroller e ancora os elementos sr-only', async () => {
    const router = createAppRouter(createMemoryHistory())
    await router.push('/preferencias')
    const wrapper = mount(App, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    const main = wrapper.find('main')
    // `relative` gives absolutely positioned children (sr-only) a container inside the
    // scroller; without it they enlarge the whole document and the window scrolls too.
    expect(main.classes()).toEqual(expect.arrayContaining(['relative', 'overflow-y-auto']))
  })

  it('a raiz do app recorta o que transborda, para a janela nunca rolar', async () => {
    const router = createAppRouter(createMemoryHistory())
    await router.push('/preferencias')
    const wrapper = mount(App, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    // Em janelas baixas o menu lateral passa da altura; a raiz recorta em vez de esticar a página.
    expect(wrapper.element.classList).toContain('overflow-hidden')
  })

  it('o link de um item no texto abre o item na página do bot, sem recarregar', async () => {
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/layout': () => jsonResponse({}),
      'GET /api/bot-items/2': () => jsonResponse({ item: makeBotItem({ uid: 'item_b', number: 2, owner: { botId: 'b1', name: 'Ana' } }), events: [], more_after: null }),
    }))
    const router = createAppRouter(createMemoryHistory())
    await router.push('/preferencias')
    const wrapper = mount(App, { attachTo: document.body, global: { plugins: [pinia, router], stubs: { BotView: true } } })
    await flushPromises()
    wrapper.find('main').element.insertAdjacentHTML('beforeend', renderMarkdown('[Busca lenta](item:2)'))
    const link = wrapper.find('main').element.querySelector<HTMLAnchorElement>('a[data-item-link]')!
    link.click()
    await vi.waitFor(() => expect(router.currentRoute.value.fullPath).toBe('/bots/b1?item=item_b'))
  })

  it('o título da aba conta só as esperas que esperam você', async () => {
    useSessionsStore(pinia).setForProject(1, [
      makeSession({ session_id: 'a', display_state: 'waiting', unread: false }),
      makeSession({ session_id: 'b', display_state: 'waiting', unread: true }),
      makeSession({ session_id: 'c', display_state: 'waiting', pending_kind: 'tool' }),
    ])
    const router = createAppRouter(createMemoryHistory())
    await router.push('/preferencias')
    mount(App, { global: { plugins: [pinia, router] } })
    await flushPromises()
    expect(document.title).toBe('(2) Cláudio Maestro')
  })

  it('o título da aba conta também o bot que espera a pessoa, como o contador da Inbox', async () => {
    const sessions = useSessionsStore(pinia)
    sessions.setForProject(1, [makeSession({ session_id: 'a', display_state: 'waiting', unread: true })])
    sessions.upsert(makeSession({ session_id: 'bs1', project_id: 90, display_state: 'waiting', pending_kind: 'tool', bot: { id: 'b1', name: 'Ana', mascot: 'A1', color: '#b3dbf4', home: true } }))
    const router = createAppRouter(createMemoryHistory())
    await router.push('/preferencias')
    mount(App, { global: { plugins: [pinia, router] } })
    await flushPromises()
    expect(document.title).toBe('(2) Cláudio Maestro')
  })

  it('o título da aba ignora sessões descartadas', async () => {
    useSessionsStore(pinia).setForProject(1, [
      makeSession({ session_id: 'a', display_state: 'waiting', pending_kind: 'tool' }),
      makeSession({ session_id: 'd', display_state: 'waiting', pending_kind: 'tool', mark: 'discarded' }),
    ])
    const router = createAppRouter(createMemoryHistory())
    await router.push('/preferencias')
    mount(App, { global: { plugins: [pinia, router] } })
    await flushPromises()
    expect(document.title).toBe('(1) Cláudio Maestro')
  })

  it('o título da aba ignora a conversa marcada não lida', async () => {
    useSessionsStore(pinia).setForProject(1, [
      makeSession({ session_id: 'a', display_state: 'waiting', unread: true, mark: 'on_hold' }),
      makeSession({ session_id: 'b', display_state: 'waiting', unread: true }),
    ])
    const router = createAppRouter(createMemoryHistory())
    await router.push('/preferencias')
    mount(App, { global: { plugins: [pinia, router] } })
    await flushPromises()
    expect(document.title).toBe('(1) Cláudio Maestro')
  })

  it('o diálogo Novo bot monta quando a store abre e some quando fecha, e o atalho C não abre outro por cima', async () => {
    const router = createAppRouter(createMemoryHistory())
    await router.push('/preferencias')
    const wrapper = mount(App, { global: { plugins: [pinia, router] }, attachTo: document.body })
    await flushPromises()
    expect(wrapper.find('[data-test="new-bot-dialog"]').exists()).toBe(false)

    useNewBotStore(pinia).open()
    await flushPromises()
    expect(wrapper.find('[data-test="new-bot-dialog"]').exists()).toBe(true)

    document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'c', bubbles: true, cancelable: true }))
    expect(useNewConversationStore(pinia).isOpen).toBe(false)

    useNewBotStore(pinia).close()
    await flushPromises()
    expect(wrapper.find('[data-test="new-bot-dialog"]').exists()).toBe(false)
  })

  it('o atalho C numa conversa abre o modal no projeto e no agrupador dela', async () => {
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', project_id: 1, group_id: 4 })])
    const router = createAppRouter(createMemoryHistory())
    await router.push('/sessions/s1')
    mount(App, { global: { plugins: [pinia, router] }, attachTo: document.body })
    await flushPromises()

    document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'c', bubbles: true, cancelable: true }))
    const store = useNewConversationStore(pinia)
    expect(store.isOpen).toBe(true)
    expect(store.presetProjectId).toBe(1)
    expect(store.presetGroupId).toBe(4)
  })

  it('o atalho C numa conversa sem agrupador pede "Nenhum" (null), não "sem preferência"', async () => {
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', project_id: 1, group_id: null })])
    const router = createAppRouter(createMemoryHistory())
    await router.push('/sessions/s1')
    mount(App, { global: { plugins: [pinia, router] }, attachTo: document.body })
    await flushPromises()

    document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'c', bubbles: true, cancelable: true }))
    expect(useNewConversationStore(pinia).presetGroupId).toBeNull()
  })

  it('o atalho C fora de uma conversa não indica agrupador (undefined)', async () => {
    const router = createAppRouter(createMemoryHistory())
    await router.push('/inbox')
    mount(App, { global: { plugins: [pinia, router] }, attachTo: document.body })
    await flushPromises()

    document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'c', bubbles: true, cancelable: true }))
    const store = useNewConversationStore(pinia)
    expect(store.isOpen).toBe(true)
    expect(store.presetGroupId).toBeUndefined()
  })

  describe('atalho N', () => {
    function press(target: HTMLElement = document.body) {
      const event = new KeyboardEvent('keydown', { key: 'n', bubbles: true, cancelable: true })
      target.dispatchEvent(event)
      return event
    }
    async function mountAt(path: string) {
      useSessionsStore(pinia).setForProject(1, [
        makeSession({ session_id: 'cur', display_state: 'waiting', unread: true, last_activity_at: 30 }),
        makeSession({ session_id: 'next', display_state: 'waiting', unread: true, last_activity_at: 20 }),
        makeSession({ session_id: 'later', display_state: 'waiting', pending_kind: 'tool', last_activity_at: 10 }),
      ])
      const router = createAppRouter(createMemoryHistory())
      await router.push(path)
      mount(App, { global: { plugins: [pinia, router] }, attachTo: document.body })
      await flushPromises()
      return router
    }

    it('vai para a primeira que aguarda você, de qualquer tela', async () => {
      const router = await mountAt('/preferencias')
      const event = press()
      await flushPromises()
      expect(router.currentRoute.value.fullPath).toBe('/sessions/cur')
      expect(event.defaultPrevented).toBe(true)
    })

    it('numa conversa, pula a atual', async () => {
      const router = await mountAt('/sessions/cur')
      press()
      await flushPromises()
      expect(router.currentRoute.value.fullPath).toBe('/sessions/next')
    })

    it.each([['cur', 'next'], ['next', 'later'], ['later', 'cur']])('numa conversa, segue a fila em ordem: %s vai para %s', async (from, to) => {
      const router = await mountAt(`/sessions/${from}`)
      press()
      await flushPromises()
      expect(router.currentRoute.value.fullPath).toBe(`/sessions/${to}`)
    })

    it('na tela do projeto com conversa embutida, pula a aberta', async () => {
      const router = await mountAt('/projects/1?sessao=cur')
      press()
      await flushPromises()
      expect(router.currentRoute.value.fullPath).toBe('/sessions/next')
    })

    it('não faz nada em campo de texto, com modificador ou sem outra conversa', async () => {
      const router = await mountAt('/preferencias')
      const input = document.createElement('input')
      document.body.appendChild(input)
      press(input)
      document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'n', ctrlKey: true, bubbles: true, cancelable: true }))
      await flushPromises()
      expect(router.currentRoute.value.fullPath).toBe('/preferencias')
      input.remove()

      useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 'only', display_state: 'waiting', unread: true })])
      await router.push('/sessions/only')
      const event = press()
      await flushPromises()
      expect(router.currentRoute.value.fullPath).toBe('/sessions/only')
      expect(event.defaultPrevented).toBe(false)
    })
  })
})

describe('página de leitura', () => {
  it('não monta a barra lateral nem liga o tempo real', async () => {
    vi.mocked(loadEverything).mockClear()
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/sessions/s1/markdown?path=docs%2Fa.md': () => jsonResponse({ path: '/p/docs/a.md', content: '# A', mtime: 1 }),
    }))
    const router = createAppRouter(createMemoryHistory())
    await router.push('/sessions/s1/ver?caminho=docs%2Fa.md')
    const wrapper = mount(App, { global: { plugins: [createPinia(), router] } })
    await flushPromises()
    expect(wrapper.findComponent(AppSidebar).exists()).toBe(false)
    expect(wrapper.find('main').exists()).toBe(false)
    expect(loadEverything).not.toHaveBeenCalled()
    expect(wrapper.find('[data-test="md-body"] h1').text()).toBe('A')
    expect(document.title).toBe('A - Cláudio Maestro')
  })
})

it('nas telas compactas a folha Mais devolve o foco ao fechar com Escape', async () => {
  const width = window.innerWidth
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: 375 })
  try {
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse([])))
    const router = createAppRouter(createMemoryHistory()); await router.push('/inicio')
    const wrapper = mount(App, { global: { plugins: [pinia, router] }, attachTo: document.body })
    await flushPromises()
    expect(wrapper.findComponent(AppSidebar).exists()).toBe(false)
    const toggle = wrapper.get('[data-test="nav-more"]')
    expect(toggle.attributes('aria-expanded')).toBe('false')
    await toggle.trigger('click'); await flushPromises()
    expect(wrapper.get('[data-test="more-sheet"]').attributes('role')).toBe('dialog')
    expect(wrapper.get('main').element.closest('[inert]')).not.toBeNull()
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    await flushPromises()
    expect(wrapper.find('[data-test="more-sheet"]').exists()).toBe(false)
    expect(document.activeElement).toBe(wrapper.get('[data-test="nav-more"]').element)
    await toggle.trigger('click')
    await wrapper.get('button[aria-label="Fechar navegação"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="more-sheet"]').exists()).toBe(false)
    expect(document.activeElement).toBe(toggle.element)
  } finally {
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: width })
  }
})

it.each([
  '/bots/b1',
  '/automacoes?bot=b1&automation=a1',
  '/automacoes/a1/runs',
  '/automacoes/runs/r1',
])('recolhe a navegação em %s a 390 px e a restaura no desktop', async (path) => {
  const width = window.innerWidth
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: 390 })
  try {
    const bot = makeBot({ id: 'b1', chat_session_id: 's1' })
    useBotsStore(pinia).bots = [bot]
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/layout': () => jsonResponse({}),
      'GET /api/bots': () => jsonResponse([bot]),
      'GET /api/bots/overview': () => jsonResponse([]),
      'GET /api/bots/b1/chats': () => jsonResponse([]),
      'GET /api/automations': () => jsonResponse({ automations: [makeAutomation()], firedWaits: [] }),
      'GET /api/automations/a1/runs?limit=8': () => jsonResponse({ runs: [], nextCursor: null }),
      'GET /api/automations/a1/runs?limit=25': () => jsonResponse({ runs: [], nextCursor: null }),
    }))
    const router = createAppRouter(createMemoryHistory())
    await router.push(path)
    const wrapper = mount(App, {
      global: { plugins: [pinia, router], stubs: { ConversationThread: true } },
      attachTo: document.body,
    })
    await flushPromises()

    expect(wrapper.findComponent(AppSidebar).exists()).toBe(false)
    const toggle = wrapper.get(path.startsWith('/bots') ? '[aria-label="Abrir navegação"]' : '[data-test="nav-more"]')
    expect(toggle.attributes('aria-expanded')).toBe('false')
    await toggle.trigger('click')
    await flushPromises()
    expect(wrapper.getComponent(AppSidebar).element.closest('[role="dialog"]')).not.toBeNull()
    expect(wrapper.get('main').element.closest('[inert]')).not.toBeNull()

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    await flushPromises()
    expect(toggle.attributes('aria-expanded')).toBe('false')
    expect(document.activeElement).toBe(toggle.element)
    expect(wrapper.get('main').element.closest('[inert]')).toBeNull()

    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1280 })
    window.dispatchEvent(new Event('resize'))
    await flushPromises()
    expect(wrapper.getComponent(AppSidebar).element.closest('[role="dialog"]')).toBeNull()
    expect(wrapper.find('[data-test="bottom-bar"]').exists()).toBe(false)
    expect(wrapper.find('[aria-label="Abrir navegação"]').exists()).toBe(false)
  } finally {
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: width })
  }
})

it('abre a navegação durante a leitura inicial do bot e preserva o retorno do foco', async () => {
  const width = window.innerWidth
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: 390 })
  try {
    let resolveBots!: (response: Response) => void
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/layout': () => jsonResponse({}),
      'GET /api/bots/settings': () => jsonResponse({ enabled: true }),
      'GET /api/bots': () => new Promise((resolve) => { resolveBots = resolve }),
      'GET /api/bots/overview': () => jsonResponse([]),
      'GET /api/bots/b1/chats': () => jsonResponse([]),
    }))
    const router = createAppRouter(createMemoryHistory())
    await router.push('/bots/b1')
    const wrapper = mount(App, {
      global: { plugins: [pinia, router], stubs: { ConversationThread: true } },
      attachTo: document.body,
    })
    await flushPromises()
    expect(wrapper.find('[data-test="bot-header"]').exists()).toBe(false)
    const toggle = wrapper.get('[aria-label="Abrir navegação"]')
    await toggle.trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-test="more-sheet"]').attributes('role')).toBe('dialog')

    resolveBots(jsonResponse([makeBot({ id: 'b1', chat_session_id: 's1' })]))
    await flushPromises()
    expect(wrapper.find('[data-test="bot-header"]').exists()).toBe(true)
    expect(wrapper.get('[aria-label="Abrir navegação"]').element).toBe(toggle.element)
    expect(toggle.attributes('aria-expanded')).toBe('true')

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    await flushPromises()
    expect(toggle.attributes('aria-expanded')).toBe('false')
    expect(document.activeElement).toBe(toggle.element)
  } finally {
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: width })
  }
})

it('fecha Nova conversa com Escape sem fechar a navegação compacta do bot', async () => {
  const width = window.innerWidth
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: 390 })
  try {
    const bot = makeBot({ id: 'b1', chat_session_id: 's1' })
    useBotsStore(pinia).bots = [bot]
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/layout': () => jsonResponse({}),
      'GET /api/bots/settings': () => jsonResponse({ enabled: true }),
      'GET /api/bots': () => jsonResponse([bot]),
      'GET /api/bots/overview': () => jsonResponse([]),
      'GET /api/bots/b1/chats': () => jsonResponse([]),
    }))
    const router = createAppRouter(createMemoryHistory())
    await router.push('/bots/b1')
    const wrapper = mount(App, {
      global: { plugins: [pinia, router], stubs: { ConversationThread: true } },
      attachTo: document.body,
    })
    await flushPromises()
    const toggle = wrapper.get('[aria-label="Abrir navegação"]')
    await toggle.trigger('click')
    useNewConversationStore(pinia).open()
    await flushPromises()

    wrapper.get('[data-test="new-conversation-modal"]').element.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }),
    )
    await flushPromises()
    expect(wrapper.find('[data-test="new-conversation-modal"]').exists()).toBe(false)
    expect(toggle.attributes('aria-expanded')).toBe('true')
  } finally {
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: width })
  }
})

it.each([[390, 1], [1280, 1]])('sem conexão, o aviso aparece uma vez em %i px, sem abrir "Mais"', async (size, times) => {
  const width = window.innerWidth
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: size })
  const router = createAppRouter(createMemoryHistory())
  await router.push('/preferencias')
  const wrapper = mount(App, { global: { plugins: [pinia, router] } })
  try {
    await flushPromises()
    expect(wrapper.findAll('[data-test="connection-lost"]')).toHaveLength(0)
    connection.status.value = 'reconnecting'
    await flushPromises()
    expect(wrapper.findAll('[data-test="connection-lost"]')).toHaveLength(times)
  } finally {
    connection.status.value = 'connected'
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: width })
  }
})
