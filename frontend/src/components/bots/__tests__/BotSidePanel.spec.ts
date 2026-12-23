import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import BotSidePanel from '../BotSidePanel.vue'
import { createAppRouter } from '../../../router'
import { useBotsStore } from '../../../stores/bots'
import { useSessionsStore } from '../../../stores/sessions'
import { jsonResponse, makeBot, makeBotItem, makeBotItemGroups, makeBotOverview, makeSession, routeFetch } from '../../../test/factories'
import type { BotOverview } from '../../../types/api'

enableAutoUnmount(afterEach)

let pinia: Pinia

async function mountPanel(overview: Partial<BotOverview> = {}, path = '/bots/b1', tab: 'home' | 'chats' = 'home', more: { drawer?: boolean; settings?: boolean } = {}) {
  const store = useBotsStore()
  store.bots = [makeBot({ id: 'b1', name: 'Ana' })]
  store.loaded = true
  store.overview = { b1: makeBotOverview({ botId: 'b1', ...overview }) }
  const router = createAppRouter(createMemoryHistory())
  await router.push(path)
  await router.isReady()
  const wrapper = mount(BotSidePanel, { props: { bot: store.bots[0]!, tab, ...more }, global: { plugins: [pinia, router] } })
  await flushPromises()
  return { wrapper, router }
}

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  localStorage.clear()
  vi.stubGlobal('fetch', routeFetch({
    'GET /api/bot-items/it1': () => jsonResponse({ item: makeBotItem({ uid: 'it1', title: 'Revisar o orçamento' }), events: [], more_after: null }),
    'GET /api/bots/b1/items': () => jsonResponse(makeBotItemGroups()),
    'GET /api/bots/b1/chats': () => jsonResponse([]),
  }))
})
afterEach(() => vi.unstubAllGlobals())

describe('painel do bot: o selo da aba Início', () => {
  it('soma as pendências e os itens que precisam da pessoa', async () => {
    const pending = [
      { sessionId: 's1', kind: 'permission', title: 'Rodar', chatId: 'c1', tool: 'Bash', createdAt: 1 },
      { sessionId: 's2', kind: 'question', title: 'Qual?', chatId: 'c2', createdAt: 2 },
    ] as unknown as BotOverview['pending']
    const { wrapper } = await mountPanel({ pending, needsYou: 3 })
    const badge = wrapper.get('[data-test="panel-tab-home"] [data-test="panel-tab-badge"]')
    expect(badge.text()).toBe('5')
    expect(wrapper.get('[data-test="panel-tab-home"]').text()).toContain('5 esperam você')
  })

  it('com um só, o texto de leitor de tela fica no singular', async () => {
    const { wrapper } = await mountPanel({ needsYou: 1 })
    expect(wrapper.get('[data-test="panel-tab-home"]').text()).toContain('1 espera você')
  })

  it('a contagem soma as conversas com resposta não lida, sem repetir a que já tem pedido', async () => {
    const { wrapper } = await mountPanel({ needsYou: 1, pending: [{ sessionId: 'home1', kind: 'permission', tool: 'Bash', plan: false, title: 'Home Chat', source: 'chat', chatId: 'home1' }] })
    const bot = { id: 'b1', name: 'Ana', mascot: 'A1', color: '#b3dbf4', home: false }
    const sessions = useSessionsStore()
    sessions.botSessions.home1 = makeSession({ session_id: 'home1', bot, unread: true })
    sessions.botSessions.run4 = makeSession({ session_id: 'run4', bot, unread: true })
    await flushPromises()
    expect(wrapper.get('[data-test="panel-tab-badge"]').text()).toBe('3')
  })

  it('sem nada esperando não há selo, e a aba Conversas nunca tem', async () => {
    const { wrapper } = await mountPanel({ needsYou: 0, pending: [] })
    expect(wrapper.find('[data-test="panel-tab-badge"]').exists()).toBe(false)
    const other = await mountPanel({ needsYou: 2 })
    expect(other.wrapper.find('[data-test="panel-tab-chats"] [data-test="panel-tab-badge"]').exists()).toBe(false)
  })

  it('o selo continua enquanto a página de um item está aberta', async () => {
    const { wrapper } = await mountPanel({ needsYou: 2 }, '/bots/b1?item=it1')
    expect(wrapper.find('[data-test="item-view"]').exists()).toBe(true)
    expect(wrapper.get('[data-test="panel-tab-badge"]').text()).toBe('2')
  })
})

describe('painel do bot: a página do item', () => {
  it('com ?item= no Início mostra a página do item no lugar do Início', async () => {
    const { wrapper } = await mountPanel({}, '/bots/b1?item=it1')
    expect(wrapper.get('[data-test="item-view"]').text()).toContain('Revisar o orçamento')
    expect(wrapper.find('[data-test="bot-start-tab"]').exists()).toBe(false)
  })

  it('sem ?item= mostra o Início', async () => {
    const { wrapper } = await mountPanel({}, '/bots/b1')
    expect(wrapper.find('[data-test="item-view"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="bot-start-tab"]').exists()).toBe(true)
  })

  it('na aba Conversas o item da URL não aparece', async () => {
    const { wrapper } = await mountPanel({}, '/bots/b1?item=it1', 'chats')
    expect(wrapper.find('[data-test="item-view"]').exists()).toBe(false)
  })

  it('"Início" da página tira só o item da URL', async () => {
    const { wrapper, router } = await mountPanel({}, '/bots/b1?item=it1&chat=side1')
    await wrapper.get('[data-test="item-back"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ chat: 'side1' })
  })
})

describe('painel do bot: a aba Configurações', () => {
  it('fica ao lado de Início e Conversas e põe ?panel=settings no endereço, sem perder o resto', async () => {
    const { wrapper, router } = await mountPanel({}, '/bots/b1?chat=side1')
    expect(wrapper.findAll('[role="tab"]').map((tab) => tab.text())).toEqual(['Início', 'Conversas', 'Configurações'])
    await wrapper.get('[data-test="panel-tab-settings"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ chat: 'side1', panel: 'settings' })
    expect(wrapper.emitted('update:tab')).toBeUndefined()
  })

  it('com as configurações abertas ela é a aba em vista, e as outras pedem a troca à página', async () => {
    const { wrapper } = await mountPanel({}, '/bots/b1?panel=settings', 'home', { settings: true })
    expect(wrapper.get('[data-test="panel-tab-settings"]').attributes('aria-selected')).toBe('true')
    expect(wrapper.get('[data-test="panel-tab-home"]').attributes('aria-selected')).toBe('false')
    expect(wrapper.find('[data-test="bot-settings-slot"]').exists()).toBe(true)
    await wrapper.get('[data-test="panel-tab-chats"]').trigger('click')
    expect(wrapper.emitted('update:tab')).toEqual([['chats']])
  })
})

describe('painel do bot: no celular', () => {
  const before = window.innerWidth
  afterEach(() => { window.innerWidth = before })

  it('a gaveta toma a tela inteira, sem a alça, e volta por "Ver a conversa"', async () => {
    window.innerWidth = 390
    const { wrapper } = await mountPanel({}, '/bots/b1', 'home', { drawer: true })
    expect(wrapper.get('[data-test="bot-panel"]').classes()).toContain('w-screen')
    expect(wrapper.find('[data-test="bot-panel-resize"]').exists()).toBe(false)
    const back = wrapper.get('[data-test="bot-panel-close"]')
    expect(back.text()).toBe('Ver a conversa')
    await back.trigger('click')
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('num tablet a gaveta continua com largura e alça', async () => {
    window.innerWidth = 900
    const { wrapper } = await mountPanel({}, '/bots/b1', 'home', { drawer: true })
    expect(wrapper.get('[data-test="bot-panel"]').classes()).not.toContain('w-screen')
    expect(wrapper.find('[data-test="bot-panel-resize"]').exists()).toBe(true)
    expect(wrapper.get('[data-test="bot-panel-close"]').attributes('aria-label')).toBe('Esconder painel')
  })
})
