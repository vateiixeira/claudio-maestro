import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import BotChatsTab from '../BotChatsTab.vue'
import { createAppRouter } from '../../../router'
import { useBotsStore } from '../../../stores/bots'
import { useSessionsStore } from '../../../stores/sessions'
import { jsonResponse, makeBot, makeBotChat, makeBotOverview, makeSession, routeFetch } from '../../../test/factories'
import type { BotChat } from '../../../types/api'

enableAutoUnmount(afterEach)

let pinia: Pinia
const bot = makeBot({ id: 'b1', name: 'Ana', chat_session_id: 'home1' })
let calls: string[] = []
let chatsOpen: BotChat[] = []
let chatsAll: BotChat[] = []
let newChat: () => Response

function stubBackend() {
  vi.stubGlobal('fetch', routeFetch({
    'GET /api/bots/b1/chats': () => { calls.push('chats'); return jsonResponse(chatsOpen) },
    'GET /api/bots/b1/chats?include_closed=true': () => { calls.push('chats-closed'); return jsonResponse(chatsAll) },
    'POST /api/bots/b1/chats': () => { calls.push('new-chat'); return newChat() },
  }))
}

async function mountTab(overview = makeBotOverview({ botId: 'b1' }), path = '/bots/b1') {
  const store = useBotsStore(pinia)
  store.bots = [bot]
  store.loaded = true
  store.overview = { b1: overview }
  const router = createAppRouter(createMemoryHistory())
  await router.push(path)
  await router.isReady()
  const wrapper = mount(BotChatsTab, { props: { bot }, global: { plugins: [pinia, router] } })
  await flushPromises()
  return { wrapper, router, store }
}

const names = (wrapper: ReturnType<typeof mount>) => wrapper.findAll('[data-test="chat-row"]').map((row) => row.get('[data-test="chat-title"]').text())

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  calls = []
  chatsOpen = [
    makeBotChat({ id: 'chat:side1', sessionId: 'side1', home: false, title: 'Pedidos da loja', lastSaid: 'Fechei o pedido 12.', state: 'running' }),
    makeBotChat({ id: 'chat:home1', sessionId: 'home1', home: true, title: 'Home Chat', lastSaid: 'Bom dia!', state: 'waiting' }),
    makeBotChat({
      id: 'chat:side2', sessionId: 'side2', home: false, title: null,
      workers: [
        { dispatchId: 'd1', sessionId: 'w1', title: 'Corrigir login', state: 'working' },
        { dispatchId: 'd2', sessionId: 'w2', title: 'Revisar testes', state: 'idle' },
      ],
    }),
  ]
  chatsAll = [...chatsOpen, makeBotChat({ id: 'chat:old', sessionId: 'old', home: true, title: 'Home Chat', closed: true, lastActivityAt: 1_700_000_000 })]
  newChat = () => jsonResponse({ id: 'chat:side9', session_id: 'side9' }, 201)
  stubBackend()
})
afterEach(() => vi.unstubAllGlobals())

describe('aba Conversas', () => {
  it('põe a conversa principal primeiro e as outras depois, com a origem de cada um', async () => {
    const { wrapper } = await mountTab()
    expect(names(wrapper)).toEqual(['Conversa principal', 'Pedidos da loja', 'Nova conversa'])
    const kinds = wrapper.findAll('[data-test="chat-kind"]').map((el) => el.text())
    expect(kinds).toEqual(['Conversa principal', 'À parte', 'À parte'])
  })

  it('mostra a prévia de uma linha e o estado de cada chat', async () => {
    const { wrapper } = await mountTab()
    const rows = wrapper.findAll('[data-test="chat-row"]')
    expect(rows[0]!.get('[data-test="chat-preview"]').text()).toBe('Bom dia!')
    expect(rows[0]!.get('[data-test="chat-state"]').attributes('data-shape')).toBe('rest')
    expect(rows[1]!.get('[data-test="chat-state"]').attributes('data-shape')).toBe('pendulum')
  })

  it('a fermata é só do chat com novidade ou pedido; o que já respondeu fica com a pausa', async () => {
    chatsOpen = [
      makeBotChat({ id: 'chat:home1', sessionId: 'home1', home: true, state: 'waiting', unread: true }),
      makeBotChat({ id: 'chat:side1', sessionId: 'side1', home: false, title: 'Lida', state: 'waiting', unread: false }),
    ]
    const { wrapper } = await mountTab()
    expect(wrapper.findAll('[data-test="chat-state"]').map((el) => el.attributes('data-shape'))).toEqual(['fermata', 'rest'])
  })

  it('a ronda que parou com erro mostra o alerta, não a fermata nem a pausa', async () => {
    chatsOpen = [makeBotChat({ id: 'chat:run4', sessionId: 'run4', home: false, title: 'Ronda de erros run 4', state: 'waiting' })]
    useSessionsStore(pinia).botSessions.run4 = makeSession({
      session_id: 'run4', state: 'error', bot: { id: 'b1', name: 'Ana', mascot: 'A1', color: '#b3dbf4', home: false },
      automation_run: { automation_id: 'a1', run_id: 'r4', run_number: 4 },
    })
    const { wrapper } = await mountTab()
    expect(wrapper.get('[data-test="chat-state"]').attributes('data-shape')).toBe('error')
  })

  it('abre o chat na página do bot', async () => {
    const { wrapper, router } = await mountTab()
    await wrapper.findAll('[data-test="chat-open"]')[1]!.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/bots/b1')
    expect(router.currentRoute.value.query.chat).toBe('side1')
  })

  it('marca o chat aberto', async () => {
    const { wrapper } = await mountTab(makeBotOverview({ botId: 'b1' }), '/bots/b1?chat=side1')
    const current = wrapper.findAll('[data-test="chat-open"]').map((link) => link.attributes('aria-current'))
    expect(current).toEqual([undefined, 'true', undefined])
  })

  it('mostra os workers embaixo do chat, com título e estado, e leva à conversa do worker', async () => {
    const { wrapper, router } = await mountTab()
    const workers = wrapper.findAll('[data-test="worker-row"]')
    expect(workers.map((row) => row.text())).toEqual([
      expect.stringContaining('Corrigir login'),
      expect.stringContaining('Revisar testes'),
    ])
    expect(workers[0]!.text()).toContain('Trabalhando')
    expect(workers[1]!.text()).toContain('Parado')
    await workers[0]!.get('a').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/sessions/w1')
  })

  it('o worker que espera a pessoa diz "Espera você"', async () => {
    const { wrapper } = await mountTab(makeBotOverview({
      botId: 'b1', needsYou: 1,
      pending: [{ sessionId: 'w1', kind: 'permission', tool: 'Bash', plan: false, title: 'Corrigir login', source: 'worker', chatId: 'side2' }],
    }))
    expect(wrapper.findAll('[data-test="worker-row"]')[0]!.text()).toContain('Espera você')
  })

  it('a busca filtra pelo título do chat, sem distinguir maiúsculas nem acentos', async () => {
    const { wrapper } = await mountTab()
    await wrapper.get('[data-test="chats-search"]').setValue('PEDIDOS')
    expect(names(wrapper)).toEqual(['Pedidos da loja'])
    await wrapper.get('[data-test="chats-search"]').setValue('principal')
    expect(names(wrapper)).toEqual(['Conversa principal'])
  })

  it('a busca acha o chat pelo título de um worker e mostra só o worker que casou', async () => {
    const { wrapper } = await mountTab()
    await wrapper.get('[data-test="chats-search"]').setValue('revisar')
    expect(names(wrapper)).toEqual(['Nova conversa'])
    expect(wrapper.findAll('[data-test="worker-row"]')).toHaveLength(1)
    expect(wrapper.get('[data-test="worker-row"]').text()).toContain('Revisar testes')
  })

  it('sem resultado diz que nada foi encontrado', async () => {
    const { wrapper } = await mountTab()
    await wrapper.get('[data-test="chats-search"]').setValue('zzz')
    expect(wrapper.text()).toContain('Nenhuma conversa ou ajudante encontrado.')
  })

  it('"Mostrar encerradas" lê com include_closed e mostra as encerradas à parte, sem a busca', async () => {
    const { wrapper } = await mountTab()
    expect(wrapper.find('[data-test="closed-row"]').exists()).toBe(false)
    await wrapper.get('[data-test="chats-closed-toggle"]').trigger('click')
    await flushPromises()
    expect(calls).toContain('chats-closed')
    const closed = wrapper.findAll('[data-test="closed-row"]')
    expect(closed).toHaveLength(1)
    expect(closed[0]!.text()).toContain('encerrada em')
    expect(names(wrapper)).toEqual(['Conversa principal', 'Pedidos da loja', 'Nova conversa'])
    await closed[0]!.get('[data-test="chat-open"]').trigger('click')
    await flushPromises()
  })

  it('uma conversa principal antiga ganha o título da primeira mensagem da pessoa, ou "Nova conversa" quando vem sem título', async () => {
    chatsAll = [
      ...chatsOpen,
      makeBotChat({ id: 'chat:old1', sessionId: 'old1', home: false, title: 'Cuidar do estoque', closed: true, lastActivityAt: 1_700_000_100 }),
      makeBotChat({ id: 'chat:old2', sessionId: 'old2', home: false, title: null, closed: true, lastActivityAt: 1_700_000_000 }),
    ]
    const { wrapper } = await mountTab()
    await wrapper.get('[data-test="chats-closed-toggle"]').trigger('click')
    await flushPromises()
    const closed = wrapper.findAll('[data-test="closed-row"]')
    expect(closed.map((row) => row.get('[data-test="chat-open"] span').text())).toEqual(['Cuidar do estoque', 'Nova conversa'])
    expect(wrapper.text()).not.toContain('Home Chat anterior')
  })

  it('"Nova conversa" cria uma conversa à parte e a abre', async () => {
    const { wrapper, router } = await mountTab()
    await wrapper.get('[data-test="chats-new"]').trigger('click')
    await flushPromises()
    expect(calls).toContain('new-chat')
    expect(router.currentRoute.value.query.chat).toBe('side9')
  })

  it('"Nova conversa" mostra a mensagem do 409', async () => {
    newChat = () => jsonResponse({ detail: { code: 'bot_paused', message: 'Este bot está pausado.' } }, 409)
    const { wrapper, router } = await mountTab()
    await wrapper.get('[data-test="chats-new"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-test="chats-error"]').text()).toBe('Este bot está pausado.')
    expect(router.currentRoute.value.query.chat).toBeUndefined()
  })

  it('falha ao ler os chats mostra o erro e "Tentar de novo"', async () => {
    vi.stubGlobal('fetch', routeFetch({ 'GET /api/bots/b1/chats': () => jsonResponse({ detail: 'x' }, 500) }))
    const { wrapper } = await mountTab()
    expect(wrapper.text()).toContain('Não foi possível ler as conversas deste bot.')
    expect(wrapper.text()).toContain('Tentar de novo')
  })
})

describe('aba Conversas: execuções de automação', () => {
  const run = { automation_id: 'a1', run_id: 'r1', run_number: 3 }

  it('a conversa aberta por uma execução leva o ícone de agenda e o rótulo "Execução de automação"', async () => {
    chatsOpen = [
      makeBotChat({ id: 'chat:home1', sessionId: 'home1', home: true, title: 'Home Chat' }),
      makeBotChat({ id: 'chat:run1', sessionId: 'run1', home: false, title: 'Resumo da manhã', automation_run: run }),
      makeBotChat({ id: 'chat:side1', sessionId: 'side1', home: false, title: 'Pedidos da loja' }),
    ]
    const { wrapper } = await mountTab()
    const rows = wrapper.findAll('[data-test="chat-row"]')
    expect(rows.map((row) => row.get('[data-test="chat-kind"]').text())).toEqual(['Conversa principal', 'Execução de automação', 'À parte'])
    expect(rows.map((row) => row.find('[data-test="chat-run-icon"]').exists())).toEqual([false, true, false])
  })

  it('uma conversa comum continua "À parte", sem ícone', async () => {
    const { wrapper } = await mountTab()
    expect(wrapper.find('[data-test="chat-run-icon"]').exists()).toBe(false)
  })
})
