import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import { defineComponent, h } from 'vue'

vi.mock('../../components/conversation/ConversationThread.vue', () => ({
  __esModule: true,
  default: defineComponent({
    name: 'ConversationThread',
    props: ['id', 'find'],
    emits: ['missing', 'find-done'],
    setup: (props: { id: string }) => () => h('div', { 'data-test': 'thread', 'data-id': props.id }),
  }),
}))

import BotView from '../BotView.vue'
import { createAppRouter } from '../../router'
import { useBotsStore } from '../../stores/bots'
import { useNoticeStore } from '../../stores/notice'
import { jsonResponse, makeBot, makeBotChat, makeBotOverview, routeFetch } from '../../test/factories'

enableAutoUnmount(afterEach)

let pinia: Pinia
let calls: Array<{ key: string; body: unknown }> = []
let settingsBody = { enabled: true, confirm_new_home: true }
let bot = makeBot({ id: 'b1', name: 'Ana', chat_session_id: 'home1' })
let overviewBody = [makeBotOverview({ botId: 'b1' })]
let chatsBody = [
  makeBotChat({ id: 'chat:home1', sessionId: 'home1', title: 'Home Chat' }),
  makeBotChat({ id: 'chat:side1', sessionId: 'side1', home: false, title: 'Lateral um' }),
  makeBotChat({ id: 'chat:side2', sessionId: 'side2', home: false, title: null }),
  makeBotChat({ id: 'chat:old', sessionId: 'old', home: false, title: 'Fechado', closed: true }),
]
let extra: Record<string, (init?: RequestInit) => Response> = {}

function stubMedia(wide: boolean) {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: wide, media: query, addEventListener() {}, removeEventListener() {},
  }))
}

function stubBackend() {
  const note = (key: string, make: (body: unknown) => Response) => (init?: RequestInit) => {
    const body = init?.body ? JSON.parse(String(init.body)) : undefined
    calls.push({ key, body })
    return make(body)
  }
  vi.stubGlobal('fetch', routeFetch({
    'GET /api/bots': note('bots', () => jsonResponse([bot])),
    'GET /api/bots/overview': note('overview', () => jsonResponse(overviewBody)),
    'GET /api/bots/settings': note('settings', () => jsonResponse(settingsBody)),
    'GET /api/bots/b1/chats': note('chats', () => jsonResponse(chatsBody)),
    'PUT /api/bots/settings': note('put-settings', (body) => jsonResponse({ ...settingsBody, ...(body as object) })),
    'POST /api/bots/b1/home-chat': note('home-chat', () => jsonResponse({ id: 'chat:home9', session_id: 'home9' }, 201)),
    'POST /api/bots/b1/chats': note('new-chat', () => jsonResponse({ id: 'chat:side9', session_id: 'side9' }, 201)),
    'POST /api/bots/b1/resume': note('resume', () => jsonResponse({ ...bot, paused: false })),
    'GET /api/bots/zz': note('get-zz', () => jsonResponse({ detail: { code: 'bot_not_found', message: 'Bot não encontrado.' } }, 404)),
    ...Object.fromEntries(Object.entries(extra).map(([key, handler]) => [key, note(key, () => handler())])),
  }))
}

async function open(path = '/bots/b1', preload = true) {
  const store = useBotsStore(pinia)
  if (preload) {
    store.bots = [bot]
    store.loaded = true
    store.overview = { b1: overviewBody[0]! }
    store.settings = { ...settingsBody }
  }
  const router = createAppRouter(createMemoryHistory())
  await router.push(path)
  await router.isReady()
  const wrapper = mount(BotView, { props: { id: String(router.currentRoute.value.params.id) }, global: { plugins: [pinia, router] } })
  await flushPromises()
  return { wrapper, router, store }
}

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  calls = []
  extra = {}
  settingsBody = { enabled: true, confirm_new_home: true }
  bot = makeBot({ id: 'b1', name: 'Ana', chat_session_id: 'home1' })
  overviewBody = [makeBotOverview({ botId: 'b1' })]
  chatsBody = [
    makeBotChat({ id: 'chat:home1', sessionId: 'home1', title: 'Home Chat' }),
    makeBotChat({ id: 'chat:side1', sessionId: 'side1', home: false, title: 'Lateral um' }),
    makeBotChat({ id: 'chat:side2', sessionId: 'side2', home: false, title: null }),
    makeBotChat({ id: 'chat:old', sessionId: 'old', home: false, title: 'Fechado', closed: true }),
  ]
  localStorage.clear()
  stubMedia(true)
  stubBackend()
})
afterEach(() => vi.unstubAllGlobals())

describe('página do bot: a conversa', () => {
  it('abre o Home Chat quando não há ?chat=', async () => {
    const { wrapper } = await open('/bots/b1')
    expect(wrapper.get('[data-test="thread"]').attributes('data-id')).toBe('home1')
  })

  it('abre o chat do ?chat=', async () => {
    const { wrapper } = await open('/bots/b1?chat=side1')
    expect(wrapper.get('[data-test="thread"]').attributes('data-id')).toBe('side1')
  })

  it('troca a conversa quando ?chat= muda', async () => {
    const { wrapper, router } = await open('/bots/b1')
    await router.push('/bots/b1?chat=side2')
    await flushPromises()
    expect(wrapper.get('[data-test="thread"]').attributes('data-id')).toBe('side2')
  })
})

describe('página do bot: abas de chats', () => {
  it('mostra a Home e os chats laterais abertos, sem os fechados', async () => {
    const { wrapper } = await open('/bots/b1')
    const tabs = wrapper.findAll('[data-test="chat-tab"]')
    expect(tabs.map((tab) => tab.text())).toEqual(['Home', 'Lateral um', 'Novo chat'])
  })

  it('marca a aba do chat aberto e leva ao outro chat ao clicar', async () => {
    const { wrapper, router } = await open('/bots/b1?chat=side1')
    const tabs = wrapper.findAll('[data-test="chat-tab"]')
    expect(tabs.map((tab) => tab.attributes('aria-current'))).toEqual([undefined, 'page', undefined])
    await tabs[2]!.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query.chat).toBe('side2')
    await wrapper.findAll('[data-test="chat-tab"]')[0]!.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query.chat).toBeUndefined()
  })

  it('a aba Home fica marcada também quando ?chat= é a sessão do Home Chat', async () => {
    const { wrapper } = await open('/bots/b1?chat=home1')
    expect(wrapper.findAll('[data-test="chat-tab"]')[0]!.attributes('aria-current')).toBe('page')
  })
})

describe('página do bot: Novo Home Chat', () => {
  async function openPlus(wrapper: ReturnType<typeof mount>) {
    await wrapper.get('[data-test="plus-menu"]').trigger('click')
    await flushPromises()
  }

  it('pergunta antes quando a preferência está ligada, e só cria depois do ok', async () => {
    const { wrapper, router } = await open('/bots/b1')
    await openPlus(wrapper)
    await wrapper.get('[data-test="plus-new-home"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Começar um novo Home Chat?')
    expect(wrapper.text()).toContain('Ana mantém a alma e a memória, mas não esta conversa.')
    expect(calls.some((call) => call.key === 'home-chat')).toBe(false)
    await wrapper.get('[data-test="confirm-ok"]').trigger('click')
    await flushPromises()
    expect(calls.filter((call) => call.key === 'home-chat')).toHaveLength(1)
    expect(calls.some((call) => call.key === 'put-settings')).toBe(false)
    expect(router.currentRoute.value.query.chat).toBe('home9')
  })

  it('cancelar não cria nada', async () => {
    const { wrapper } = await open('/bots/b1')
    await openPlus(wrapper)
    await wrapper.get('[data-test="plus-new-home"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-test="confirm-cancel"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).not.toContain('Começar um novo Home Chat?')
    expect(calls.some((call) => call.key === 'home-chat')).toBe(false)
  })

  it('cria direto quando a preferência está desligada', async () => {
    settingsBody = { enabled: true, confirm_new_home: false }
    const { wrapper } = await open('/bots/b1')
    await openPlus(wrapper)
    await wrapper.get('[data-test="plus-new-home"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).not.toContain('Começar um novo Home Chat?')
    expect(calls.filter((call) => call.key === 'home-chat')).toHaveLength(1)
  })

  it('"Não perguntar de novo" grava confirm_new_home: false antes de criar', async () => {
    const { wrapper, store } = await open('/bots/b1')
    await openPlus(wrapper)
    await wrapper.get('[data-test="plus-new-home"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Não perguntar de novo')
    await wrapper.get('[data-test="dont-ask"]').setValue(true)
    await wrapper.get('[data-test="confirm-ok"]').trigger('click')
    await flushPromises()
    const keys = calls.map((call) => call.key).filter((key) => key === 'put-settings' || key === 'home-chat')
    expect(keys).toEqual(['put-settings', 'home-chat'])
    expect(calls.find((call) => call.key === 'put-settings')!.body).toEqual({ confirm_new_home: false })
    expect(store.settings.confirm_new_home).toBe(false)
  })

  it('mostra a mensagem do 409 de um bot pausado e a página continua inteira', async () => {
    settingsBody = { enabled: true, confirm_new_home: false }
    extra['POST /api/bots/b1/home-chat'] = () => jsonResponse({ detail: { code: 'bot_paused', message: 'Este bot está pausado.' } }, 409)
    stubBackend()
    const { wrapper } = await open('/bots/b1')
    await openPlus(wrapper)
    await wrapper.get('[data-test="plus-new-home"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-test="bot-header-error"]').text()).toBe('Este bot está pausado.')
    expect(wrapper.find('[data-test="thread"]').exists()).toBe(true)
  })
})

describe('página do bot: Novo chat com', () => {
  it('cria o chat e abre a aba dele', async () => {
    const { wrapper, router } = await open('/bots/b1')
    await wrapper.get('[data-test="plus-menu"]').trigger('click')
    expect(wrapper.get('[data-test="plus-new-chat"]').text()).toBe('Novo chat com Ana')
    await wrapper.get('[data-test="plus-new-chat"]').trigger('click')
    await flushPromises()
    expect(calls.filter((call) => call.key === 'new-chat')).toHaveLength(1)
    expect(router.currentRoute.value.query.chat).toBe('side9')
  })

  it('mostra a mensagem do 409 de bots desligados sem quebrar a página', async () => {
    extra['POST /api/bots/b1/chats'] = () => jsonResponse({ detail: { code: 'bots_disabled', message: 'Os bots estão desligados em Preferências › Bots.' } }, 409)
    stubBackend()
    const { wrapper, router } = await open('/bots/b1')
    await wrapper.get('[data-test="plus-menu"]').trigger('click')
    await wrapper.get('[data-test="plus-new-chat"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-test="bot-header-error"]').text()).toBe('Os bots estão desligados em Preferências › Bots.')
    expect(router.currentRoute.value.query.chat).toBeUndefined()
    expect(wrapper.find('[data-test="thread"]').exists()).toBe(true)
  })
})

describe('página do bot: pausado', () => {
  it('mostra a faixa e o botão Retomar, e some depois de retomar', async () => {
    bot = makeBot({ id: 'b1', name: 'Ana', chat_session_id: 'home1', paused: true })
    const { wrapper } = await open('/bots/b1')
    expect(wrapper.get('[data-test="paused-banner"]').text()).toContain('Pausado. Nada roda por você até você reativar.')
    await wrapper.get('[data-test="paused-resume"]').trigger('click')
    await flushPromises()
    expect(calls.filter((call) => call.key === 'resume')).toHaveLength(1)
    expect(wrapper.find('[data-test="paused-banner"]').exists()).toBe(false)
  })

  it('não mostra a faixa de um bot em atividade', async () => {
    const { wrapper } = await open('/bots/b1')
    expect(wrapper.find('[data-test="paused-banner"]').exists()).toBe(false)
  })
})

describe('página do bot: bot apagado', () => {
  it('leva a /inicio com o aviso quando o bot não existe (404 do getBot)', async () => {
    const { wrapper, router } = await open('/bots/zz', false)
    expect(router.currentRoute.value.path).toBe('/inicio')
    expect(useNoticeStore(pinia).message).toBe('Este bot foi apagado.')
    expect(wrapper.find('[data-test="thread"]').exists()).toBe(false)
  })

  it('leva a /inicio quando o bot some da lista com a página aberta', async () => {
    const { router, store } = await open('/bots/b1')
    store.bots = []
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/inicio')
    expect(useNoticeStore(pinia).message).toBe('Este bot foi apagado.')
  })

  it('um 404 tardio, depois de a pessoa sair da página, não redireciona nem avisa', async () => {
    let answer!: (response: Response) => void
    const late = new Promise<Response>((resolve) => { answer = resolve })
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/bots': () => jsonResponse([bot]),
      'GET /api/bots/overview': () => jsonResponse(overviewBody),
      'GET /api/bots/settings': () => jsonResponse(settingsBody),
      'GET /api/bots/zz/chats': () => jsonResponse([]),
      'GET /api/bots/zz': () => late,
    }))
    const router = createAppRouter(createMemoryHistory())
    await router.push('/bots/zz')
    await router.isReady()
    const wrapper = mount(BotView, { props: { id: 'zz' }, global: { plugins: [pinia, router] } })
    await flushPromises()
    await router.push('/preferencias')
    wrapper.unmount()
    // Unmounting the last app resets the router's current route, so what counts here is that nothing asks it to leave.
    const replace = vi.spyOn(router, 'replace')
    answer(jsonResponse({ detail: { code: 'bot_not_found', message: 'Bot não encontrado.' } }, 404))
    await flushPromises()
    expect(replace).not.toHaveBeenCalled()
    expect(useNoticeStore(pinia).message).toBeNull()
  })

  it('um 404 tardio de um bot que a pessoa já deixou para outro não redireciona', async () => {
    let answer!: (response: Response) => void
    const late = new Promise<Response>((resolve) => { answer = resolve })
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/bots': () => jsonResponse([bot]),
      'GET /api/bots/overview': () => jsonResponse(overviewBody),
      'GET /api/bots/settings': () => jsonResponse(settingsBody),
      'GET /api/bots/zz/chats': () => jsonResponse([]),
      'GET /api/bots/b1/chats': () => jsonResponse(chatsBody),
      'GET /api/bots/zz': () => late,
    }))
    const router = createAppRouter(createMemoryHistory())
    await router.push('/bots/zz')
    await router.isReady()
    const wrapper = mount(BotView, { props: { id: 'zz' }, global: { plugins: [pinia, router] } })
    await flushPromises()
    await router.push('/bots/b1')
    await wrapper.setProps({ id: 'b1' })
    await flushPromises()
    answer(jsonResponse({ detail: { code: 'bot_not_found', message: 'Bot não encontrado.' } }, 404))
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/bots/b1')
    expect(useNoticeStore(pinia).message).toBeNull()
  })

  it('falha que não é 404, com o bot fora da lista, mostra o erro e tenta de novo', async () => {
    let fails = true
    extra['GET /api/bots/zz'] = () => (fails ? jsonResponse({ detail: 'caiu' }, 500) : jsonResponse(makeBot({ id: 'zz', name: 'Zé', chat_session_id: 'homezz' })))
    extra['GET /api/bots/zz/chats'] = () => jsonResponse([])
    stubBackend()
    const { wrapper, router } = await open('/bots/zz', false)
    expect(wrapper.get('[data-test="bot-load-failed"]').text()).toContain('Algo deu errado. Tente de novo.')
    expect(router.currentRoute.value.path).toBe('/bots/zz')
    fails = false
    await wrapper.get('[data-test="bot-retry"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="bot-load-failed"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="thread"]').attributes('data-id')).toBe('homezz')
  })

  it('não mexe no console', async () => {
    const error = vi.spyOn(console, 'error').mockImplementation(() => {})
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    const { store } = await open('/bots/b1')
    store.bots = []
    await flushPromises()
    expect(error).not.toHaveBeenCalled()
    expect(warn).not.toHaveBeenCalled()
    error.mockRestore()
    warn.mockRestore()
  })
})

describe('página do bot: painel lateral', () => {
  it('abre no painel lateral a partir de 1200 px, na aba Início', async () => {
    const { wrapper } = await open('/bots/b1')
    expect(wrapper.find('[data-test="bot-panel"]').exists()).toBe(true)
    expect(wrapper.get('[data-test="panel-tab-home"]').attributes('aria-selected')).toBe('true')
    expect(wrapper.find('[data-test="bot-start-tab"]').exists()).toBe(true)
  })

  it('em tela estreita o painel é uma gaveta, fechada no início, e a pílula abre', async () => {
    stubMedia(false)
    const { wrapper } = await open('/bots/b1')
    expect(wrapper.find('[data-test="bot-panel"]').exists()).toBe(false)
    await wrapper.get('[data-test="bot-pill"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="bot-drawer"]').exists()).toBe(true)
    expect(wrapper.get('[data-test="panel-tab-home"]').attributes('aria-selected')).toBe('true')
  })

  it('a pílula abre o painel na aba Início mesmo se estava em Conversas', async () => {
    const { wrapper } = await open('/bots/b1')
    await wrapper.get('[data-test="panel-tab-chats"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="bot-chats-tab"]').exists()).toBe(true)
    await wrapper.get('[data-test="bot-pill"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-test="panel-tab-home"]').attributes('aria-selected')).toBe('true')
  })

  it('guarda a aba escolhida por bot', async () => {
    const { wrapper } = await open('/bots/b1')
    await wrapper.get('[data-test="panel-tab-chats"]').trigger('click')
    await flushPromises()
    expect(localStorage.getItem('maestro:bot-panel-tab:b1')).toBe('chats')
  })

  it('o botão do cabeçalho esconde e mostra o painel', async () => {
    const { wrapper } = await open('/bots/b1')
    await wrapper.get('[data-test="panel-toggle"]').trigger('click')
    expect(wrapper.find('[data-test="bot-panel"]').exists()).toBe(false)
    await wrapper.get('[data-test="panel-toggle"]').trigger('click')
    expect(wrapper.find('[data-test="bot-panel"]').exists()).toBe(true)
  })

  it('?panel=settings abre o painel sem gravar a preferência de painel aberto', async () => {
    localStorage.setItem('maestro:bot-panel-open', '0')
    const { wrapper } = await open('/bots/b1?panel=settings')
    expect(wrapper.find('[data-test="bot-panel"]').exists()).toBe(true)
    expect(localStorage.getItem('maestro:bot-panel-open')).toBe('0')
  })

  it('a gaveta é um diálogo modal e o Esc a fecha', async () => {
    stubMedia(false)
    const { wrapper } = await open('/bots/b1')
    await wrapper.get('[data-test="bot-pill"]').trigger('click')
    await flushPromises()
    const drawer = wrapper.get('[data-test="bot-drawer"]')
    expect(drawer.attributes('role')).toBe('dialog')
    expect(drawer.attributes('aria-modal')).toBe('true')
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }))
    await flushPromises()
    expect(wrapper.find('[data-test="bot-drawer"]').exists()).toBe(false)
  })

  it('na gaveta, o foco inicial vai para a aba em vista e Esc devolve o foco ao botão que abriu', async () => {
    stubMedia(false)
    const { wrapper } = await open('/bots/b1')
    const host = document.createElement('div')
    document.body.appendChild(host)
    wrapper.unmount()
    const router = createAppRouter(createMemoryHistory())
    await router.push('/bots/b1')
    const attached = mount(BotView, { props: { id: 'b1' }, global: { plugins: [pinia, router] }, attachTo: host })
    await flushPromises()
    const toggle = attached.get<HTMLButtonElement>('[data-test="panel-toggle"]')
    toggle.element.focus()
    await toggle.trigger('click')
    await flushPromises()
    expect(document.activeElement).toBe(attached.get('[data-test="panel-tab-home"]').element)
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }))
    await flushPromises()
    expect(attached.find('[data-test="bot-drawer"]').exists()).toBe(false)
    expect(document.activeElement).toBe(toggle.element)
    attached.unmount()
    host.remove()
  })

  it('o botão fechar da gaveta também devolve o foco, e a pílula que abriu o recebe de volta', async () => {
    stubMedia(false)
    const { wrapper: first } = await open('/bots/b1')
    first.unmount()
    const host = document.createElement('div')
    document.body.appendChild(host)
    const router = createAppRouter(createMemoryHistory())
    await router.push('/bots/b1')
    const attached = mount(BotView, { props: { id: 'b1' }, global: { plugins: [pinia, router] }, attachTo: host })
    await flushPromises()
    const pill = attached.get<HTMLButtonElement>('[data-test="bot-pill"]')
    pill.element.focus()
    await pill.trigger('click')
    await flushPromises()
    await attached.get('[data-test="bot-panel-close"]').trigger('click')
    await flushPromises()
    expect(document.activeElement).toBe(pill.element)
    attached.unmount()
    host.remove()
  })

  it('a página tem um h1 com o nome do bot', async () => {
    const { wrapper } = await open('/bots/b1')
    const headings = wrapper.findAll('h1')
    expect(headings).toHaveLength(1)
    expect(headings[0]!.text()).toBe('Ana')
  })

  it('as abas de chat são links de navegação, sem papel de aba', async () => {
    const { wrapper } = await open('/bots/b1')
    expect(wrapper.find('nav [data-test="chat-tab"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="chat-tab"]').attributes('role')).toBeUndefined()
  })

  it('?panel=settings abre o painel no espaço das configurações', async () => {
    const { wrapper } = await open('/bots/b1?panel=settings')
    expect(wrapper.find('[data-test="bot-settings-slot"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="bot-start-tab"]').exists()).toBe(false)
  })

  it('a largura do painel fica numa chave própria', async () => {
    const { wrapper } = await open('/bots/b1')
    const handle = wrapper.get('[data-test="bot-panel-resize"]')
    await handle.trigger('keydown', { key: 'ArrowLeft' })
    expect(localStorage.getItem('maestro:bot-panel-width')).not.toBeNull()
    expect(localStorage.getItem('maestro:details-width')).toBeNull()
  })

  it('mostra no botão do painel quantos precisam da pessoa', async () => {
    overviewBody = [makeBotOverview({ botId: 'b1', needsYou: 2 })]
    const { wrapper } = await open('/bots/b1')
    await wrapper.get('[data-test="panel-toggle"]').trigger('click')
    expect(wrapper.get('[data-test="panel-toggle"]').attributes('aria-label')).toBe('Mostrar painel · 2 precisam de você')
  })
})
