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
import { registerLeaveGuard } from '../../bots/leaveGuard'
import { useBotsStore } from '../../stores/bots'
import { useNoticeStore } from '../../stores/notice'
import { useSessionsStore } from '../../stores/sessions'
import { jsonResponse, makeBot, makeBotChat, makeBotItem, makeBotItemGroups, makeBotOverview, makeSession, routeFetch } from '../../test/factories'

enableAutoUnmount(afterEach)

let pinia: Pinia
let calls: Array<{ key: string; body: unknown }> = []
let settingsBody = { enabled: true, confirm_new_home: true, confirm_delete_automation: true }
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
  settingsBody = { enabled: true, confirm_new_home: true, confirm_delete_automation: true }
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

describe('página do bot: ?chat= de outra conversa', () => {
  it('uma sessão de um projeto comum não é desenhada sob o bot: abre o Home Chat', async () => {
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 'comum', project_id: 1 })])
    const { wrapper, router } = await open('/bots/b1?chat=comum')
    expect(wrapper.get('[data-test="thread"]').attributes('data-id')).toBe('home1')
    expect(router.currentRoute.value.fullPath).toBe('/bots/b1')
  })

  it('uma sessão de outro bot também não', async () => {
    useSessionsStore(pinia).upsert(makeSession({ session_id: 'do-outro', project_id: 91, bot: { id: 'b2', name: 'Beto', mascot: 'A1', color: '#fff', home: true } }))
    const { wrapper, router } = await open('/bots/b1?chat=do-outro')
    expect(wrapper.get('[data-test="thread"]').attributes('data-id')).toBe('home1')
    expect(router.currentRoute.value.fullPath).toBe('/bots/b1')
  })

  it('uma sessão do próprio bot, ou ainda desconhecida da lista, abre normalmente', async () => {
    useSessionsStore(pinia).upsert(makeSession({ session_id: 'side1', project_id: 90, bot: { id: 'b1', name: 'Ana', mascot: 'A1', color: '#fff', home: false } }))
    const mine = await open('/bots/b1?chat=side1')
    expect(mine.wrapper.get('[data-test="thread"]').attributes('data-id')).toBe('side1')
    const unknown = await open('/bots/b1?chat=fria')
    expect(unknown.wrapper.get('[data-test="thread"]').attributes('data-id')).toBe('fria')
  })
})

describe('página do bot: bots desligados', () => {
  it('leva a /inicio com o aviso, sem desenhar a conversa nem ler o bot', async () => {
    settingsBody = { enabled: false, confirm_new_home: true, confirm_delete_automation: true }
    stubBackend()
    const { wrapper, router } = await open('/bots/b1')
    expect(router.currentRoute.value.path).toBe('/inicio')
    expect(useNoticeStore(pinia).message).toBe('Os bots estão desligados em Preferências › Bots. Ative "Ativar bots" lá para criar ou usar um bot.')
    expect(wrapper.find('[data-test="thread"]').exists()).toBe(false)
  })

  it('numa carga fria, o aviso vem depois de as configurações chegarem', async () => {
    settingsBody = { enabled: false, confirm_new_home: true, confirm_delete_automation: true }
    stubBackend()
    const { router } = await open('/bots/b1', false)
    expect(router.currentRoute.value.path).toBe('/inicio')
    expect(useNoticeStore(pinia).message).toContain('desligados')
  })

  it('desligar com a página aberta também leva a /inicio', async () => {
    const { router, store } = await open('/bots/b1')
    expect(router.currentRoute.value.path).toBe('/bots/b1')
    store.settings = { ...store.settings, enabled: false }
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/inicio')
  })
})

describe('página do bot: a pílula do cabeçalho', () => {
  it('diz embaixo do nome o que o bot está fazendo, e "Disponível" quando não há nada', async () => {
    const { wrapper, store } = await open('/bots/b1')
    const state = () => wrapper.get('[data-test="bot-pill-state"]')
    expect(state().text()).toBe('Disponível')
    store.overview = { b1: makeBotOverview({ botId: 'b1', needsYou: 2 }) }
    await flushPromises()
    expect(state().text()).toBe('2 precisam de você')
    expect(wrapper.get('[data-test="bot-pill"]').attributes('aria-describedby')).toBe(state().attributes('id'))
  })
})

describe('página do bot: abas de chats', () => {
  it('mostra a conversa principal e as à parte abertas, sem as encerradas', async () => {
    const { wrapper } = await open('/bots/b1')
    const tabs = wrapper.findAll('[data-test="chat-tab"]')
    expect(tabs.map((tab) => tab.text())).toEqual(['Conversa principal', 'Lateral um', 'Nova conversa'])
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

describe('página do bot: Nova conversa principal', () => {
  async function openPlus(wrapper: ReturnType<typeof mount>) {
    await wrapper.get('[data-test="plus-menu"]').trigger('click')
    await flushPromises()
  }

  it('pergunta antes quando a preferência está ligada, e só cria depois do ok', async () => {
    const { wrapper, router } = await open('/bots/b1')
    await openPlus(wrapper)
    await wrapper.get('[data-test="plus-new-home"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Começar uma nova conversa principal?')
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
    expect(wrapper.text()).not.toContain('Começar uma nova conversa principal?')
    expect(calls.some((call) => call.key === 'home-chat')).toBe(false)
  })

  it('cria direto quando a preferência está desligada', async () => {
    settingsBody = { enabled: true, confirm_new_home: false, confirm_delete_automation: true }
    const { wrapper } = await open('/bots/b1')
    await openPlus(wrapper)
    await wrapper.get('[data-test="plus-new-home"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).not.toContain('Começar uma nova conversa principal?')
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
    settingsBody = { enabled: true, confirm_new_home: false, confirm_delete_automation: true }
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

describe('página do bot: Nova conversa à parte', () => {
  it('cria o chat e abre a aba dele', async () => {
    const { wrapper, router } = await open('/bots/b1')
    await wrapper.get('[data-test="plus-menu"]').trigger('click')
    expect(wrapper.get('[data-test="plus-new-chat"]').text()).toBe('Nova conversa à parte')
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
    expect(wrapper.get('[data-test="paused-banner"]').text()).toContain('Pausado. Nada roda por você até você retomar.')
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

  it('depois de o bots.changed vir sem o bot, nada dele é lido de novo (o painel das configurações aberto)', async () => {
    const { store, router } = await open('/bots/b1?panel=settings')
    // Readings of the stores of earlier tests (250 ms coalescing) must not land in the count below.
    await new Promise((done) => setTimeout(done, 300))
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/bots': () => jsonResponse([]),
      'GET /api/bots/overview': () => jsonResponse([]),
      'GET /api/bots/settings': () => jsonResponse(settingsBody),
    }))
    const later = vi.mocked(globalThis.fetch)
    await store.reload()
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/inicio')
    const urls = later.mock.calls.map((call) => String(call[0]))
    expect(urls.filter((url) => url.includes('/b1'))).toEqual([])
    // Events of the bot that arrive after it left the list read nothing of it either.
    later.mockClear()
    await store.reload({ botId: 'b1' })
    await flushPromises()
    expect(later.mock.calls.map((call) => String(call[0])).filter((url) => url.includes('/b1'))).toEqual([])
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

  async function attachedAt(path: string, preload = true) {
    const host = document.createElement('div')
    document.body.appendChild(host)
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
    const attached = mount(BotView, { props: { id: 'b1' }, global: { plugins: [pinia, router] }, attachTo: host })
    await flushPromises()
    return { attached, router, host }
  }

  it('na gaveta, abrir direto em ?panel=settings leva o foco para dentro, e Esc fecha e devolve o foco ao botão do painel', async () => {
    stubMedia(false)
    const { attached, host } = await attachedAt('/bots/b1?panel=settings')
    const drawer = attached.get('[data-test="bot-drawer"]')
    expect(drawer.element.contains(document.activeElement)).toBe(true)
    expect(document.activeElement).not.toBe(document.body)
    expect(drawer.find('[data-test="bot-settings"]').element.contains(document.activeElement)).toBe(true)
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }))
    await flushPromises()
    expect(attached.find('[data-test="bot-drawer"]').exists()).toBe(false)
    expect(document.activeElement).toBe(attached.get('[data-test="panel-toggle"]').element)
    attached.unmount()
    host.remove()
  })

  it('na gaveta, entrar em ?panel=settings pela rota (o menu da barra lateral) também leva o foco para dentro', async () => {
    stubMedia(false)
    const { attached, router, host } = await attachedAt('/bots/b1')
    expect(attached.find('[data-test="bot-drawer"]').exists()).toBe(false)
    await router.push('/bots/b1?panel=settings')
    await flushPromises()
    const drawer = attached.get('[data-test="bot-drawer"]')
    expect(drawer.element.contains(document.activeElement)).toBe(true)
    expect(document.activeElement).not.toBe(document.body)
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }))
    await flushPromises()
    expect(attached.find('[data-test="bot-drawer"]').exists()).toBe(false)
    attached.unmount()
    host.remove()
  })

  function stubMemory() {
    extra['GET /api/bots/b1/memory'] = () => jsonResponse({ facts: [], lines: 0, cap: 200, topics: [] })
    extra['GET /api/bots/b1/soul'] = () => jsonResponse({ text: 'Alma da Ana', version: 'va' })
    extra['GET /api/bots/b1/skills'] = () => jsonResponse([])
    stubBackend()
  }

  it('na gaveta, o foco inicial é o primeiro controle das configurações, não a aba da memória', async () => {
    stubMedia(false)
    stubMemory()
    const { attached, router, host } = await attachedAt('/bots/b1')
    await router.push('/bots/b1?panel=settings')
    await flushPromises()
    expect(attached.find('[data-test="memory-tab-facts"]').attributes('aria-selected')).toBe('true')
    expect(document.activeElement).toBe(attached.get('[data-test="settings-picture"]').element)
    attached.unmount()
    host.remove()
  })

  it('na carga fria em ?panel=settings, com a loja vazia, o foco entra na gaveta quando o bot chega', async () => {
    stubMedia(false)
    stubMemory()
    const { attached, host } = await attachedAt('/bots/b1?panel=settings', false)
    const drawer = attached.get('[data-test="bot-drawer"]')
    expect(drawer.element.contains(document.activeElement)).toBe(true)
    expect(document.activeElement).toBe(attached.get('[data-test="settings-picture"]').element)
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }))
    await flushPromises()
    expect(attached.find('[data-test="bot-drawer"]').exists()).toBe(false)
    expect(document.activeElement).toBe(attached.get('[data-test="panel-toggle"]').element)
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
    const labelled = wrapper.get('[role="tabpanel"]').attributes('aria-labelledby')!
    expect(wrapper.get(`#${labelled}`).text()).toBe('Configurações')
    expect(wrapper.find('[data-test="bot-settings"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="bot-start-tab"]').exists()).toBe(false)
  })

  describe('sair das configurações com algo por decidir', () => {
    let off: () => void
    afterEach(() => off?.())

    it('esconder o painel pede licença à guarda e fica quando ela nega', async () => {
      off = registerLeaveGuard(async () => false)
      const { wrapper } = await open('/bots/b1?panel=settings')
      await wrapper.get('[data-test="panel-toggle"]').trigger('click')
      await flushPromises()
      expect(wrapper.find('[data-test="bot-panel"]').exists()).toBe(true)
      off()
      await wrapper.get('[data-test="panel-toggle"]').trigger('click')
      await flushPromises()
      expect(wrapper.find('[data-test="bot-panel"]').exists()).toBe(false)
    })

    it('trocar de aba do painel fica nas configurações quando a guarda nega', async () => {
      off = registerLeaveGuard(async () => false)
      const { wrapper, router } = await open('/bots/b1?panel=settings')
      await wrapper.get('[data-test="panel-tab-chats"]').trigger('click')
      await flushPromises()
      expect(router.currentRoute.value.query.panel).toBe('settings')
      expect(wrapper.find('[data-test="bot-settings"]').exists()).toBe(true)
      off()
      await wrapper.get('[data-test="panel-tab-chats"]').trigger('click')
      await flushPromises()
      expect(router.currentRoute.value.query.panel).toBeUndefined()
      expect(wrapper.find('[data-test="bot-settings"]').exists()).toBe(false)
    })

    it('mudar de rota também pergunta; sem as configurações abertas não pergunta', async () => {
      let asked = 0
      off = registerLeaveGuard(async () => { asked++; return false })
      const { wrapper, router } = await open('/bots/b1?panel=settings')
      await router.push('/inicio').catch(() => {})
      await flushPromises()
      expect(router.currentRoute.value.path).toBe('/bots/b1')
      expect(asked).toBe(1)
      // Same bot, still on the settings: nothing to ask.
      await router.push('/bots/b1?panel=settings&chat=side1').catch(() => {})
      await flushPromises()
      expect(asked).toBe(1)
      wrapper.unmount()
    })

    it('a gaveta fecha com o Esc só se a guarda deixar', async () => {
      stubMedia(false)
      off = registerLeaveGuard(async () => false)
      const { wrapper } = await open('/bots/b1?panel=settings')
      expect(wrapper.find('[data-test="bot-drawer"]').exists()).toBe(true)
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }))
      await flushPromises()
      expect(wrapper.find('[data-test="bot-drawer"]').exists()).toBe(true)
      await wrapper.get('[data-test="bot-panel-close"]').trigger('click')
      await flushPromises()
      expect(wrapper.find('[data-test="bot-drawer"]').exists()).toBe(true)
      off()
      await wrapper.get('[data-test="bot-panel-close"]').trigger('click')
      await flushPromises()
      expect(wrapper.find('[data-test="bot-drawer"]').exists()).toBe(false)
    })
  })

  describe('trocar de bot com as configurações abertas', () => {
    const b2 = makeBot({ id: 'b2', name: 'Beto', chat_session_id: 'home2', home: '/data/bots/beto' })
    let soulPuts: Array<{ botId: string; text: string }>

    function stubSouls() {
      soulPuts = []
      extra['GET /api/bots/b1/soul'] = () => jsonResponse({ text: 'Alma da Ana', version: 'va' })
      extra['GET /api/bots/b2/soul'] = () => jsonResponse({ text: 'Alma do Beto', version: 'vb' })
      for (const id of ['b1', 'b2']) {
        extra[`GET /api/bots/${id}/memory`] = () => jsonResponse({ facts: [], lines: 0, cap: 200, topics: [] })
        extra[`GET /api/bots/${id}/skills`] = () => jsonResponse([])
      }
      stubBackend()
      const base = globalThis.fetch as unknown as (url: string, init?: RequestInit) => Promise<Response>
      vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
        const match = /^\/api\/bots\/(b\d)\/soul$/.exec(url)
        if (match && init?.method === 'PUT') {
          soulPuts.push({ botId: match[1]!, text: JSON.parse(String(init.body)).text })
          return jsonResponse({ text: JSON.parse(String(init.body)).text, version: 'vn' })
        }
        if (url === '/api/bots/b2') return jsonResponse(b2)
        return base(url, init)
      })
    }

    it('lê a alma do outro bot e não grava o texto de um na alma do outro', async () => {
      stubSouls()
      const { wrapper, router, store } = await open('/bots/b1?panel=settings')
      store.bots = [bot, b2]
      await flushPromises()
      expect(wrapper.get('[data-test="soul-read"]').text()).toContain('Alma da Ana')
      // The edit of Ana's soul is unsaved but there is no conflict: the soul saves when the editor closes, for Ana only.
      await wrapper.get('[data-test="soul-mode-edit"]').trigger('click')
      await wrapper.get('[data-test="soul-textarea"]').setValue('Edição da Ana')
      await router.push('/bots/b2?panel=settings')
      await flushPromises()
      await wrapper.setProps({ id: 'b2' })
      await flushPromises()
      expect(wrapper.get('[data-test="soul-read"]').text()).toContain('Alma do Beto')
      expect(wrapper.get<HTMLInputElement>('[data-test="settings-name"]').element.value).toBe('Beto')
      expect(soulPuts.filter((put) => put.botId === 'b2')).toEqual([])
      expect(soulPuts).toEqual([{ botId: 'b1', text: 'Edição da Ana' }])
    })

    it('com um conflito da alma aberto, trocar de bot pergunta antes', async () => {
      stubSouls()
      const { wrapper, router, store } = await open('/bots/b1?panel=settings')
      store.bots = [bot, b2]
      await flushPromises()
      const base = globalThis.fetch as unknown as (url: string, init?: RequestInit) => Promise<Response>
      vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => (
        url === '/api/bots/b1/soul' && init?.method === 'PUT'
          ? jsonResponse({ detail: { code: 'soul_conflict', message: 'x', disk: { text: 'disco', version: 'v9' } } }, 409)
          : base(url, init)
      ))
      await wrapper.get('[data-test="soul-mode-edit"]').trigger('click')
      const area = wrapper.get('[data-test="soul-textarea"]')
      await area.setValue('Edição da Ana')
      await area.trigger('blur')
      await flushPromises()
      expect(wrapper.find('[data-test="soul-conflict"]').exists()).toBe(true)
      const moving = router.push('/bots/b2?panel=settings').catch(() => {})
      await flushPromises()
      expect(wrapper.find('[data-test="soul-leave-dialog"]').exists()).toBe(true)
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true, bubbles: true }))
      await moving
      await flushPromises()
      expect(router.currentRoute.value.path).toBe('/bots/b1')
    })
  })

  it('apagar o bot nas configurações leva a /inicio', async () => {
    extra['DELETE /api/bots/b1'] = () => new Response(null, { status: 204 })
    stubBackend()
    const { wrapper, router } = await open('/bots/b1?panel=settings')
    await wrapper.get('[data-test="settings-delete"]').trigger('click')
    await wrapper.get('[data-test="confirm-ok"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/inicio')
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
    expect(wrapper.get('[data-test="panel-toggle"]').attributes('aria-label')).toBe('Mostrar painel, 2 precisam de você')
  })
})

describe('página do bot: um item na URL (?item=)', () => {
  function stubItem() {
    extra['GET /api/bot-items/it1'] = () => jsonResponse({ item: makeBotItem({ uid: 'it1', title: 'Revisar o orçamento' }), events: [], more_after: null })
    extra['GET /api/bots/b1/items'] = () => jsonResponse(makeBotItemGroups())
    stubBackend()
  }

  it('mostra a página do item no painel, no lugar do Início', async () => {
    stubItem()
    const { wrapper } = await open('/bots/b1?item=it1')
    expect(wrapper.get('[data-test="item-view"]').text()).toContain('Revisar o orçamento')
    expect(wrapper.find('[data-test="bot-start-tab"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="panel-tab-home"]').attributes('aria-selected')).toBe('true')
  })

  it('abre o painel no Início mesmo que ele estivesse fechado e na aba Conversas', async () => {
    stubItem()
    localStorage.setItem('maestro:bot-panel-open', '0')
    localStorage.setItem('maestro:bot-panel-tab:b1', 'chats')
    const { wrapper } = await open('/bots/b1?item=it1')
    expect(wrapper.find('[data-test="bot-panel"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="item-view"]').exists()).toBe(true)
    // A escolha da pessoa para as próximas visitas não muda.
    expect(localStorage.getItem('maestro:bot-panel-open')).toBe('0')
    expect(localStorage.getItem('maestro:bot-panel-tab:b1')).toBe('chats')
  })

  it('na tela estreita abre a gaveta com o item', async () => {
    stubItem()
    stubMedia(false)
    const { wrapper } = await open('/bots/b1?item=it1')
    expect(wrapper.get('[data-test="bot-drawer"] [data-test="item-view"]').text()).toContain('Revisar o orçamento')
  })

  it('"Início" tira o item da URL e mostra de novo o Início', async () => {
    stubItem()
    const { wrapper, router } = await open('/bots/b1?item=it1&chat=side1')
    await wrapper.get('[data-test="item-back"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ chat: 'side1' })
    expect(wrapper.find('[data-test="item-view"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="bot-start-tab"]').exists()).toBe(true)
  })

  it('trocar o item pela URL troca a página, e o painel continua aberto', async () => {
    stubItem()
    extra['GET /api/bot-items/it2'] = () => jsonResponse({ item: makeBotItem({ uid: 'it2', number: 2, title: 'Outro item' }), events: [], more_after: null })
    stubBackend()
    const { wrapper, router } = await open('/bots/b1?item=it1')
    await router.push('/bots/b1?item=it2')
    await flushPromises()
    expect(wrapper.get('[data-test="item-view"]').text()).toContain('Outro item')
  })
})

describe('página do bot: ?reveal=suggestions (o contador da barra lateral)', () => {
  it('na tela estreita, abre a gaveta no Início', async () => {
    stubMedia(false)
    localStorage.setItem('maestro:bot-panel-tab:b1', 'chats')
    const { wrapper } = await open('/bots/b1?reveal=suggestions')
    expect(wrapper.find('[data-test="bot-drawer"]').exists()).toBe(true)
    expect(wrapper.get('[data-test="bot-drawer"] [data-test="panel-tab-home"]').attributes('aria-selected')).toBe('true')
  })

  it('na tela larga com o painel recolhido e na aba Conversas, abre o painel no Início sem mudar a escolha da pessoa', async () => {
    localStorage.setItem('maestro:bot-panel-open', '0')
    localStorage.setItem('maestro:bot-panel-tab:b1', 'chats')
    const { wrapper } = await open('/bots/b1?reveal=suggestions')
    expect(wrapper.find('[data-test="bot-panel"]').exists()).toBe(true)
    expect(wrapper.get('[data-test="panel-tab-home"]').attributes('aria-selected')).toBe('true')
    expect(localStorage.getItem('maestro:bot-panel-open')).toBe('0')
    expect(localStorage.getItem('maestro:bot-panel-tab:b1')).toBe('chats')
  })

  it('sem ?reveal= a gaveta continua fechada', async () => {
    stubMedia(false)
    const { wrapper } = await open('/bots/b1')
    expect(wrapper.find('[data-test="bot-drawer"]').exists()).toBe(false)
  })
})
