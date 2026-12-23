import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import { defineComponent, h } from 'vue'

// The question has its own tests: here it is a stub that records what the page does with it.
const question = vi.hoisted(() => ({ handleKey: vi.fn((_event: KeyboardEvent) => false) }))
vi.mock('../BotItemQuestion.vue', async () => {
  const { defineComponent, h } = await import('vue')
  return {
    default: defineComponent({
      name: 'BotItemQuestion',
      props: ['item', 'botName', 'disabled'],
      emits: ['answer', 'toBox'],
      setup(props: { disabled: boolean; botName: string }, { expose, emit }) {
        expose({ handleKey: (event: KeyboardEvent) => question.handleKey(event) })
        return () => h('div', { 'data-test': 'question-stub', 'data-disabled': String(props.disabled), 'data-bot': props.botName }, [
          h('button', { 'data-test': 'stub-answer', onClick: () => emit('answer', { text: 'Sim', answers: 'e5', skipped: ['linha dois'] }) }),
          h('button', { 'data-test': 'stub-to-box', onClick: () => emit('toBox') }),
        ])
      },
    }),
  }
})

import BotItemView from '../BotItemView.vue'
import { createAppRouter } from '../../../../router'
import { useBotItemsStore } from '../../../../stores/botItems'
import { useBotsStore } from '../../../../stores/bots'
import { useNoticeStore } from '../../../../stores/notice'
import { jsonResponse, makeBot, makeBotItem, makeBotItemGroups, routeFetch } from '../../../../test/factories'
import type { BotItem, BotItemEvent } from '../../../../types/api'

enableAutoUnmount(afterEach)

let pinia: Pinia
let calls: Array<{ key: string; body: unknown }> = []
let fetchMock: ReturnType<typeof routeFetch>
let items: Record<string, { item: BotItem; events: BotItemEvent[]; more_after: string | null }> = {}
let handlers: Record<string, (init?: RequestInit) => Response> = {}

const T = 1_790_000_000_000
const bot = { kind: 'bot' as const, botId: 'b1' }
const owner = { kind: 'owner' as const }
const ev = (n: number, kind: BotItemEvent['kind'], data: Record<string, unknown> = {}, actor: BotItemEvent['actor'] = bot): BotItemEvent =>
  ({ id: `e${n}`, kind, actor, data, at: T + n * 60_000 })
const item = (uid: string, overrides: Partial<BotItem> = {}) => makeBotItem({ uid, number: Number(uid.replace(/\D/g, '')) || 1, title: `Item ${uid}`, ...overrides })

function stub() {
  const note = (key: string, make: (body: unknown) => Response) => (init?: RequestInit) => {
    const body = init?.body ? JSON.parse(String(init.body)) : undefined
    calls.push({ key, body })
    return make(body)
  }
  const shows = Object.fromEntries(Object.entries(items).map(([uid, shown]) => [`GET /api/bot-items/${uid}`, note(`show:${uid}`, () => jsonResponse(shown))]))
  fetchMock = routeFetch({
    ...shows,
    'GET /api/bot-items/gone': note('show:gone', () => jsonResponse({ detail: { code: 'not_found', message: 'Item não encontrado.' } }, 404)),
    'GET /api/bots/b1/items': note('groups', () => jsonResponse(makeBotItemGroups())),
    'POST /api/bot-items/it1/comments': note('comment', (body) => jsonResponse({ item: items.it1!.item, events: [ev(9, 'commented', { text: (body as { text: string }).text }, owner)], unchanged: false })),
    'POST /api/bot-items/status': note('status', () => jsonResponse([{ item: items.it1!.item, events: [], unchanged: false }])),
    'POST /api/bot-items/1/snooze': note('snooze', () => jsonResponse({ item: items.it1!.item, events: [], unchanged: false })),
    ...Object.fromEntries(Object.entries(handlers).map(([key, handler]) => [key, note(key, () => handler())])),
  })
  vi.stubGlobal('fetch', fetchMock)
}

async function mountView(props: { uid?: string; botId?: string; stepper?: boolean; backLabel?: string } = {}, path = '/bots/b1?item=it1') {
  const router = createAppRouter(createMemoryHistory())
  await router.push(path)
  await router.isReady()
  const wrapper = mount(BotItemView, {
    props: { uid: 'it1', botId: 'b1', stepper: true, ...props },
    attachTo: document.body,
    global: { plugins: [pinia, router] },
  })
  await flushPromises()
  return { wrapper, router }
}

const keydown = (wrapper: Awaited<ReturnType<typeof mountView>>['wrapper'], key: string, target?: Element) =>
  (target ? target : wrapper.get('[data-test="item-view"]').element).dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }))

function seedGroups(uids: string[]) {
  const store = useBotItemsStore()
  store.groups.b1 = makeBotItemGroups({ working: uids.map((uid) => item(uid)) })
}

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  useBotsStore().bots = [makeBot({ id: 'b1', name: 'Ana' }), makeBot({ id: 'b2', name: 'Bia' })]
  calls = []
  handlers = {}
  items = {
    it1: { item: item('it1', { title: 'Revisar o orçamento', description: 'Texto da **descrição**' }), events: [ev(1, 'made', { status: 'planned' })], more_after: null },
    it2: { item: item('it2'), events: [], more_after: null },
    it3: { item: item('it3'), events: [], more_after: null },
    other: { item: item('other', { owner: { botId: 'b2', name: 'Bia' } }), events: [], more_after: null },
  }
  question.handleKey.mockReset()
  question.handleKey.mockReturnValue(false)
  stub()
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  document.body.innerHTML = ''
})

describe('página do item: carga', () => {
  it('mostra "Carregando o item…" enquanto lê e depois #N, o título e a descrição em markdown', async () => {
    const router = createAppRouter(createMemoryHistory())
    await router.push('/bots/b1?item=it1')
    let release: () => void = () => {}
    fetchMock.mockImplementationOnce(() => new Promise((resolve) => { release = () => resolve(jsonResponse(items.it1)) }))
    const wrapper = mount(BotItemView, { props: { uid: 'it1', botId: 'b1', stepper: false }, global: { plugins: [pinia, router] } })
    await flushPromises()
    expect(wrapper.get('[data-test="item-loading"]').text()).toBe('Carregando o item…')
    release()
    await flushPromises()
    expect(wrapper.find('[data-test="item-loading"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="item-title"]').text()).toBe('#1Revisar o orçamento')
    expect(wrapper.get('[data-test="item-description"] strong').text()).toBe('descrição')
  })

  it('o botão de voltar diz "Início" e a página pode dar outro rótulo', async () => {
    const { wrapper } = await mountView()
    expect(wrapper.get('[data-test="item-back"]').text()).toBe('Início')
    await wrapper.setProps({ backLabel: 'Fechar' })
    expect(wrapper.get('[data-test="item-back"]').text()).toBe('Fechar')
    await wrapper.get('[data-test="item-back"]').trigger('click')
    expect(wrapper.emitted('back')).toHaveLength(1)
  })

  it('um item que não existe (404) diz "Este item foi apagado.", sem console.error', async () => {
    const error = vi.spyOn(console, 'error').mockImplementation(() => {})
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    const { wrapper } = await mountView({ uid: 'gone' })
    expect(wrapper.get('[data-test="item-deleted"]').text()).toBe('Este item foi apagado.')
    expect(error).not.toHaveBeenCalled()
    expect(warn).not.toHaveBeenCalled()
    expect(wrapper.get('[data-test="item-back"]').text()).toBe('Início')
    await wrapper.setProps({ backLabel: 'Fechar' })
    expect(wrapper.get('[data-test="item-back"]').text()).toBe('Fechar')
    await wrapper.get('[data-test="item-back"]').trigger('click')
    expect(wrapper.emitted('back')).toHaveLength(1)
  })

  it('um item de outro bot leva a rota para o bot dono', async () => {
    const { router } = await mountView({ uid: 'other', botId: 'b1' }, '/bots/b1?item=other')
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/bots/b2?item=other')
  })

  it('uma falha de rede na leitura mostra o erro e "Tentar de novo" lê outra vez', async () => {
    fetchMock.mockImplementationOnce(async () => { throw new TypeError('rede') })
    const { wrapper } = await mountView()
    expect(wrapper.get('[data-test="item-failed"]').text()).toBe('Não foi possível ler os itens.')
    await wrapper.get('[data-test="item-retry"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-test="item-title"]').text()).toContain('Revisar o orçamento')
  })

  it('"bots.items_changed" do bot lê o item aberto outra vez', async () => {
    await mountView()
    expect(calls.filter((c) => c.key === 'show:it1')).toHaveLength(1)
    useBotItemsStore().touch('b1')
    await flushPromises()
    expect(calls.filter((c) => c.key === 'show:it1')).toHaveLength(2)
    useBotItemsStore().touch('b2')
    await flushPromises()
    expect(calls.filter((c) => c.key === 'show:it1')).toHaveLength(2)
  })

  it('o item apagado numa leitura posterior troca a página por "Este item foi apagado."', async () => {
    const { wrapper } = await mountView()
    handlers['GET /api/bot-items/it1'] = () => jsonResponse({ detail: { code: 'not_found', message: 'x' } }, 404)
    stub()
    useBotItemsStore().touch('b1')
    await flushPromises()
    expect(wrapper.find('[data-test="item-deleted"]').exists()).toBe(true)
  })
})

describe('página do item: os eventos em várias páginas', () => {
  /** `count` events as the backend serves them: oldest first, 50 a page, `more_after` the last of the page when more follow. */
  function paged(count: number) {
    const all = Array.from({ length: count }, (_, i) => ev(i + 1, 'commented', { text: `comentário ${i + 1}` }, owner))
    const pages: string[] = []
    for (let from = 0; from < count; from += 50) {
      const events = all.slice(from, from + 50)
      const more = from + 50 < count ? events[events.length - 1]!.id : null
      const key = from === 0 ? 'GET /api/bot-items/it1' : `GET /api/bot-items/it1?after=${all[from - 1]!.id}`
      handlers[key] = () => jsonResponse({ item: items.it1!.item, events, more_after: more })
      pages.push(key)
    }
    stub()
    return pages
  }
  const shownComments = (wrapper: Awaited<ReturnType<typeof mountView>>['wrapper']) =>
    wrapper.findAll('[data-test="activity-comment"]').map((c) => c.text())

  it('lê as três páginas de 120 eventos e mostra só os 50 mais recentes', async () => {
    paged(120)
    const { wrapper } = await mountView()
    expect(calls.map((c) => c.key).filter((k) => k.startsWith('GET /api/bot-items/it1'))).toEqual([
      'GET /api/bot-items/it1', 'GET /api/bot-items/it1?after=e50', 'GET /api/bot-items/it1?after=e100',
    ])
    const comments = shownComments(wrapper)
    expect(comments).toHaveLength(50)
    expect(comments[0]).toContain('comentário 71')
    expect(comments[49]).toContain('comentário 120')
  })

  it('"Mostrar anteriores" mostra mais 50, sem nova requisição, e some quando acabam', async () => {
    paged(120)
    const { wrapper } = await mountView()
    const reads = calls.length
    await wrapper.get('[data-test="activity-more"]').trigger('click')
    expect(shownComments(wrapper)).toHaveLength(100)
    expect(shownComments(wrapper)[0]).toContain('comentário 21')
    await wrapper.get('[data-test="activity-more"]').trigger('click')
    expect(shownComments(wrapper)).toHaveLength(120)
    expect(wrapper.find('[data-test="activity-more"]').exists()).toBe(false)
    expect(calls.length).toBe(reads)
  })

  it('até 50 eventos não têm o botão', async () => {
    paged(50)
    const { wrapper } = await mountView()
    expect(shownComments(wrapper)).toHaveLength(50)
    expect(wrapper.find('[data-test="activity-more"]').exists()).toBe(false)
  })

  it('para em 10 páginas: 600 eventos geram 10 leituras', async () => {
    const all = (n: number) => Array.from({ length: 50 }, (_, i) => ev(n * 50 + i + 1, 'commented', { text: `c${n * 50 + i + 1}` }, owner))
    for (let n = 0; n < 12; n++) {
      const key = n === 0 ? 'GET /api/bot-items/it1' : `GET /api/bot-items/it1?after=e${n * 50}`
      handlers[key] = () => jsonResponse({ item: items.it1!.item, events: all(n), more_after: `e${(n + 1) * 50}` })
    }
    stub()
    await mountView()
    expect(calls.filter((c) => c.key.startsWith('GET /api/bot-items/it1')).length).toBe(10)
  })

  it('a releitura (items_changed) só troca o que se vê depois de ler tudo', async () => {
    paged(120)
    const { wrapper } = await mountView()
    await wrapper.get('[data-test="activity-more"]').trigger('click')
    expect(shownComments(wrapper)).toHaveLength(100)
    let releaseLast: () => void = () => {}
    fetchMock.mockImplementationOnce(async () => jsonResponse({ item: items.it1!.item, events: Array.from({ length: 50 }, (_, i) => ev(i + 1, 'commented', { text: `novo ${i + 1}` }, owner)), more_after: 'e50' }))
    fetchMock.mockImplementationOnce(() => new Promise((resolve) => { releaseLast = () => resolve(jsonResponse({ item: items.it1!.item, events: [ev(51, 'commented', { text: 'novo 51' }, owner)], more_after: null })) }))
    useBotItemsStore().touch('b1')
    await flushPromises()
    // A primeira página nova já chegou, a segunda não: nada mudou na tela.
    expect(shownComments(wrapper)).toHaveLength(100)
    expect(shownComments(wrapper)[99]).toContain('comentário 120')
    releaseLast()
    await flushPromises()
    expect(shownComments(wrapper).join(' ')).toContain('novo 51')
  })

  it('o que a pessoa já abriu continua aberto depois de uma releitura', async () => {
    paged(120)
    const { wrapper } = await mountView()
    await wrapper.get('[data-test="activity-more"]').trigger('click')
    useBotItemsStore().touch('b1')
    await flushPromises()
    expect(shownComments(wrapper)).toHaveLength(100)
  })

  it('ao trocar de item volta a mostrar só os 50 mais recentes', async () => {
    paged(120)
    items.it2 = { item: item('it2'), events: [], more_after: null }
    stub()
    const router = createAppRouter(createMemoryHistory())
    await router.push('/bots/b1?item=it1')
    const wrapper = mount(BotItemView, { props: { uid: 'it1', botId: 'b1', stepper: false }, global: { plugins: [pinia, router] } })
    await flushPromises()
    await wrapper.get('[data-test="activity-more"]').trigger('click')
    expect(shownComments(wrapper)).toHaveLength(100)
    await wrapper.setProps({ uid: 'it2' })
    await wrapper.setProps({ uid: 'it1' })
    await flushPromises()
    expect(shownComments(wrapper)).toHaveLength(50)
  })
})

describe('página do item: ao passar para outro item a imagem não fica', () => {
  it('o mesmo e5 de outro item busca a imagem do item novo', async () => {
    URL.createObjectURL = vi.fn((() => { let n = 0; return () => `blob:img${n++}` })())
    URL.revokeObjectURL = vi.fn()
    const withImage = (uid: string) => ({ item: item(uid), events: [ev(5, 'commented', { text: 'Olha', images: [{ path: '/x/a.png', name: 'a.png', bytes: 3 }] }, owner)], more_after: null })
    items.it1 = withImage('it1')
    items.it2 = withImage('it2')
    const image = () => new Response(new Blob(['x'], { type: 'image/png' }))
    handlers['GET /api/bot-items/it1/events/e5/images/0'] = image
    handlers['GET /api/bot-items/it2/events/e5/images/0'] = image
    stub()
    const { wrapper } = await mountView({ stepper: false })
    expect(wrapper.get('[data-test="comment-image"] img').attributes('src')).toBe('blob:img0')
    await wrapper.setProps({ uid: 'it2' })
    await flushPromises()
    expect(calls.map((c) => c.key)).toContain('GET /api/bot-items/it2/events/e5/images/0')
    expect(wrapper.get('[data-test="comment-image"] img').attributes('src')).toBe('blob:img1')
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:img0')
  })
})

describe('página do item: anterior e próximo', () => {
  it('mostra "2 de 3" e os botões; no primeiro e no último o botão fica desligado', async () => {
    seedGroups(['it1', 'it2', 'it3'])
    const { wrapper } = await mountView({ uid: 'it2' }, '/bots/b1?item=it2')
    expect(wrapper.get('[data-test="item-place"]').text()).toBe('2 de 3')
    expect(wrapper.get('[data-test="item-prev"]').attributes('aria-disabled')).toBeUndefined()
    expect(wrapper.get('[data-test="item-next"]').attributes('aria-disabled')).toBeUndefined()
    const first = await mountView({ uid: 'it1' })
    expect(first.wrapper.get('[data-test="item-prev"]').attributes('aria-disabled')).toBe('true')
  })

  it('próximo troca o item da rota, e o leitor de tela ouve onde parou', async () => {
    seedGroups(['it1', 'it2', 'it3'])
    const router = createAppRouter(createMemoryHistory())
    await router.push('/bots/b1?item=it1')
    const Host = defineComponent({ setup: () => () => h(BotItemView, { uid: String(router.currentRoute.value.query.item), botId: 'b1', stepper: true }) })
    const wrapper = mount(Host, { global: { plugins: [pinia, router] } })
    await flushPromises()
    await wrapper.get('[data-test="item-next"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query.item).toBe('it2')
    expect(wrapper.get('[data-test="item-live"]').text()).toBe('Item 2 de 3: Item it2')
    expect(wrapper.get('[data-test="item-place"]').text()).toBe('2 de 3')
  })

  it('no último item, "próximo" anuncia "Último item"; no primeiro, "anterior" anuncia "Primeiro item"', async () => {
    seedGroups(['it1', 'it2'])
    const { wrapper, router } = await mountView({ uid: 'it2' }, '/bots/b1?item=it2')
    await wrapper.get('[data-test="item-next"]').trigger('click')
    expect(wrapper.get('[data-test="item-live"]').text()).toBe('Último item')
    expect(router.currentRoute.value.query.item).toBe('it2')
    const first = await mountView({ uid: 'it1' })
    await first.wrapper.get('[data-test="item-prev"]').trigger('click')
    expect(first.wrapper.get('[data-test="item-live"]').text()).toBe('Primeiro item')
  })

  it('com stepper desligado (o Inbox) não há botões nem posição', async () => {
    seedGroups(['it1', 'it2'])
    const { wrapper } = await mountView({ stepper: false })
    expect(wrapper.find('[data-test="item-prev"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="item-place"]').exists()).toBe(false)
  })

  it('com stepper e sem os grupos lidos, lê os grupos do bot', async () => {
    await mountView()
    expect(calls.map((c) => c.key)).toContain('groups')
  })
})

describe('página do item: o cabeçalho', () => {
  it('"Início" volta, e Esc fora de um campo também', async () => {
    const { wrapper } = await mountView()
    await wrapper.get('[data-test="item-back"]').trigger('click')
    expect(wrapper.emitted('back')).toHaveLength(1)
    keydown(wrapper, 'Escape')
    expect(wrapper.emitted('back')).toHaveLength(2)
  })

  it('Esc dentro do campo de comentário não volta', async () => {
    const { wrapper } = await mountView()
    keydown(wrapper, 'Escape', wrapper.get('textarea').element)
    expect(wrapper.emitted('back')).toBeUndefined()
  })

  it('mostra "Item 1, Conversa principal", o estado e a conversa como link', async () => {
    const { wrapper } = await mountView()
    expect(wrapper.get('[data-test="item-where"]').text()).toBe('Item 1, Conversa principal')
    expect(wrapper.get('[data-test="item-status"]').text()).toContain('Em andamento')
    expect(wrapper.get('[data-test="item-chat"]').text()).toBe('Conversa principal')
    expect(wrapper.get('[data-test="item-chat"]').attributes('href')).toBe('/bots/b1')
  })

  it('diz há quanto tempo o item está no estado: desde a última mudança, ou desde que foi criado', async () => {
    const hoursAgo = (count: number) => Date.now() - count * 3_600_000
    items.it1 = { item: item('it1', { createdAt: hoursAgo(50) }), events: [{ ...ev(1, 'made'), at: hoursAgo(50) }, { ...ev(2, 'status', { to: 'in_progress' }), at: hoursAgo(3) }, { ...ev(3, 'commented', { text: 'Oi' }), at: hoursAgo(1) }], more_after: null }
    stub()
    const { wrapper } = await mountView()
    expect(wrapper.get('[data-test="item-since"]').text()).toBe('há 3 h')
    items.it1.events = []
    stub()
    const made = await mountView()
    expect(made.wrapper.get('[data-test="item-since"]').text()).toBe('há 2 dias')
  })

  it('"Marcar como feito" fecha o item com um clique e oferece "Desfazer"; num item fechado não aparece', async () => {
    const { wrapper } = await mountView()
    await wrapper.get('[data-test="item-finish"]').trigger('click')
    await flushPromises()
    expect(calls.find((c) => c.key === 'status')?.body).toEqual({ numbers: [1], status: 'done' })
    expect(useNoticeStore().action?.label).toBe('Desfazer')
    items.it1!.item = item('it1', { status: 'done' })
    stub()
    const closed = await mountView()
    expect(closed.wrapper.find('[data-test="item-finish"]').exists()).toBe(false)
  })

  it('um chat lateral mostra o título e abre ?chat=', async () => {
    items.it1!.item = item('it1', { chat: { id: 'chat:side1', kind: 'chat', title: 'Lateral um' } })
    stub()
    const { wrapper } = await mountView()
    expect(wrapper.get('[data-test="item-where"]').text()).toBe('Item 1, Lateral um')
    expect(wrapper.get('[data-test="item-chat"]').text()).toBe('Lateral um')
    expect(wrapper.get('[data-test="item-chat"]').attributes('href')).toBe('/bots/b1?chat=side1')
  })

  it('uma conversa apagada diz que abre a conversa principal e leva a ela', async () => {
    items.it1!.item = item('it1', { chat: { id: 'chat:side1', kind: 'chat', title: null, gone: true } })
    stub()
    const { wrapper } = await mountView()
    expect(wrapper.get('[data-test="item-chat"]').text()).toBe('A conversa original foi apagada. Abrir a conversa principal.')
    expect(wrapper.get('[data-test="item-chat"]').attributes('href')).toBe('/bots/b1')
  })

  it('"Feito quando" só aparece com o campo', async () => {
    const { wrapper } = await mountView()
    expect(wrapper.find('[data-test="item-done-means"]').exists()).toBe(false)
    items.it1!.item = item('it1', { doneMeans: 'Testes verdes' })
    stub()
    const other = await mountView()
    expect(other.wrapper.get('[data-test="item-done-means"]').text()).toBe('Testes verdes')
  })

  it('a nota de fechamento leva "Feito:" ou "Cancelado:"', async () => {
    items.it1!.item = item('it1', { status: 'done', closeNote: 'Entregue' })
    stub()
    expect((await mountView()).wrapper.get('[data-test="item-close-note"]').text()).toBe('Feito: Entregue')
    items.it1!.item = item('it1', { status: 'canceled', closeNote: 'Não vale mais' })
    stub()
    expect((await mountView()).wrapper.get('[data-test="item-close-note"]').text()).toBe('Cancelado: Não vale mais')
  })

  it('mover para outro status escreve pelo mesmo caminho dos menus', async () => {
    const { wrapper } = await mountView()
    await wrapper.get('[data-test="item-status"]').trigger('click')
    await flushPromises()
    document.querySelector<HTMLElement>('[role^="menuitem"][data-id="done"]')!.click()
    await flushPromises()
    expect(calls.find((c) => c.key === 'status')?.body).toEqual({ numbers: [1], status: 'done' })
  })

  it('adiado: mostra "Adiado até …" e "Trazer de volta" tira o adiamento', async () => {
    items.it1!.item = item('it1', { snoozed: true, snoozedUntil: Date.now() + 5 * 3_600_000 })
    stub()
    const { wrapper } = await mountView()
    expect(wrapper.get('[data-test="item-snoozed"]').text()).toMatch(/^Adiado até /)
    await wrapper.get('[data-test="item-unsnooze"]').trigger('click')
    await flushPromises()
    expect(calls.find((c) => c.key === 'snooze')?.body).toEqual({ until: null })
  })

  it('adiar para amanhã é um clique, e "Escolher horário…" abre o calendário', async () => {
    const { wrapper } = await mountView()
    await wrapper.get('[data-test="snooze-choice"][data-id="tomorrow"]').trigger('click')
    await flushPromises()
    const sent = calls.find((c) => c.key === 'snooze')?.body as { until: number }
    expect(sent.until).toBeGreaterThan(Date.now())
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    await wrapper.get('[data-test="item-snooze"]').trigger('click')
    expect(wrapper.find('[role="dialog"]').exists()).toBe(true)
  })

  it('um item que não está adiado não mostra "Adiado até"', async () => {
    const { wrapper } = await mountView()
    expect(wrapper.find('[data-test="item-snoozed"]').exists()).toBe(false)
  })

  it('um item fechado não oferece adiar', async () => {
    items.it1!.item = item('it1', { status: 'done' })
    stub()
    const { wrapper } = await mountView()
    expect(wrapper.find('[data-test="item-snooze"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="snooze-choice"]').exists()).toBe(false)
  })
})

describe('página do item: descrição recolhida', () => {
  const real = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'scrollHeight')
  afterEach(() => {
    if (real) Object.defineProperty(HTMLElement.prototype, 'scrollHeight', real)
    else delete (HTMLElement.prototype as unknown as Record<string, unknown>).scrollHeight
  })

  it('uma descrição curta não tem botão', async () => {
    const { wrapper } = await mountView()
    expect(wrapper.find('[data-test="item-description-toggle"]').exists()).toBe(false)
  })

  it('uma descrição que passa de 144 px fica recolhida, e "Mostrar mais" a abre', async () => {
    Object.defineProperty(HTMLElement.prototype, 'scrollHeight', { configurable: true, get: () => 200 })
    const { wrapper } = await mountView()
    const description = wrapper.get('[data-test="item-description"]')
    expect(description.classes()).toContain('max-h-36')
    const toggle = wrapper.get('[data-test="item-description-toggle"]')
    expect(toggle.text()).toBe('Mostrar mais')
    await toggle.trigger('click')
    expect(description.classes()).not.toContain('max-h-36')
    expect(toggle.text()).toBe('Mostrar menos')
    expect(toggle.attributes('aria-expanded')).toBe('true')
  })

  it('uma descrição com títulos abre por trechos, sem o "Mostrar mais"', async () => {
    Object.defineProperty(HTMLElement.prototype, 'scrollHeight', { configurable: true, get: () => 900 })
    items.it1!.item = item('it1', { description: '## O pedido\n\nTrocar o banco.\n\n## Os passos\n\nPrimeiro o backup.' })
    stub()
    const { wrapper } = await mountView()
    const description = wrapper.get('[data-test="item-description"]')
    expect(description.text()).toContain('O pedido')
    expect(description.text()).toContain('Os passos')
    expect(wrapper.find('[data-test="item-description-toggle"]').exists()).toBe(false)
    // Só leitura: a descrição é do bot.
    expect(description.find('[data-test="part-edit"]').exists()).toBe(false)
  })
})

describe('página do item: a pergunta', () => {
  const asking = () => {
    items.it1!.item = item('it1', {
      status: 'needs_you', question: { eventId: 'e5', text: 'Posso?', gist: 'Posso?' },
    })
    stub()
  }

  it('só aparece com pergunta, com o nome do bot', async () => {
    expect((await mountView()).wrapper.find('[data-test="question-stub"]').exists()).toBe(false)
    asking()
    const { wrapper } = await mountView()
    expect(wrapper.get('[data-test="question-stub"]').attributes('data-bot')).toBe('Ana')
  })

  it('o keydown do painel passa primeiro pela pergunta (handleKey)', async () => {
    asking()
    const { wrapper } = await mountView()
    question.handleKey.mockReturnValue(true)
    const handled = !keydown(wrapper, 'Escape')
    expect(question.handleKey).toHaveBeenCalledTimes(1)
    expect(question.handleKey.mock.calls[0]![0].key).toBe('Escape')
    // Quem usou a tecla fica com ela: a página não volta.
    expect(handled).toBe(true)
    expect(wrapper.emitted('back')).toBeUndefined()
  })

  it('quando a pergunta devolve false, a tecla segue para a página (Esc volta)', async () => {
    asking()
    const { wrapper } = await mountView()
    question.handleKey.mockReturnValue(false)
    keydown(wrapper, 'Escape')
    expect(question.handleKey).toHaveBeenCalledTimes(1)
    expect(wrapper.emitted('back')).toHaveLength(1)
  })

  it('uma tecla "1" do corpo chega à pergunta mesmo vindo de um elemento dentro dela', async () => {
    asking()
    const { wrapper } = await mountView()
    keydown(wrapper, '1', wrapper.get('[data-test="question-stub"]').element)
    expect(question.handleKey.mock.calls[0]![0].key).toBe('1')
  })

  it('a resposta vira um comentário com answers, skipped e um request_id', async () => {
    asking()
    const { wrapper } = await mountView()
    await wrapper.get('[data-test="stub-answer"]').trigger('click')
    await flushPromises()
    const sent = calls.find((c) => c.key === 'comment')!.body as Record<string, unknown>
    expect(sent).toMatchObject({ text: 'Sim', answers: 'e5', skipped: ['linha dois'] })
    expect(sent.request_id).toEqual(expect.any(String))
    expect(sent).not.toHaveProperty('plain')
  })

  it('enquanto a resposta é enviada a pergunta fica desligada (disabled), e volta depois', async () => {
    asking()
    const { wrapper } = await mountView()
    expect(wrapper.get('[data-test="question-stub"]').attributes('data-disabled')).toBe('false')
    let release: () => void = () => {}
    handlers['POST /api/bot-items/it1/comments'] = () => jsonResponse({})
    stub()
    fetchMock.mockImplementationOnce(() => new Promise((resolve) => { release = () => resolve(jsonResponse({ item: items.it1!.item, events: [], unchanged: false })) }))
    await wrapper.get('[data-test="stub-answer"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-test="question-stub"]').attributes('data-disabled')).toBe('true')
    release()
    await flushPromises()
    expect(wrapper.get('[data-test="question-stub"]').attributes('data-disabled')).toBe('false')
  })

  it('"Outra…" na pergunta leva a caixa de comentário a "Responder a Ana…"', async () => {
    asking()
    const { wrapper } = await mountView()
    expect(wrapper.get('textarea').attributes('placeholder')).toBe('Responda ou escolha uma opção')
    await wrapper.get('[data-test="stub-to-box"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('textarea').attributes('placeholder')).toBe('Responder a Ana…')
    expect(document.activeElement).toBe(wrapper.get('textarea').element)
  })

  it('o 409 item_changed na resposta mostra a mensagem do servidor e lê o item de novo, sem console.error', async () => {
    const error = vi.spyOn(console, 'error').mockImplementation(() => {})
    asking()
    handlers['POST /api/bot-items/it1/comments'] = () => jsonResponse({ detail: { code: 'item_changed', message: 'O bot fez uma pergunta nova.' } }, 409)
    stub()
    const { wrapper } = await mountView()
    const before = calls.filter((c) => c.key === 'show:it1').length
    await wrapper.get('[data-test="stub-answer"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-test="comment-error"]').text()).toBe('O bot fez uma pergunta nova.')
    expect(calls.filter((c) => c.key === 'show:it1').length).toBe(before + 1)
    expect(wrapper.find('[data-test="question-stub"]').exists()).toBe(true)
    expect(error).not.toHaveBeenCalled()
  })
})

describe('página do item: comentar', () => {
  const typeAndEnter = async (wrapper: Awaited<ReturnType<typeof mountView>>['wrapper'], value: string) => {
    await wrapper.get('textarea').setValue(value)
    await wrapper.get('textarea').trigger('keydown', { key: 'Enter' })
    await flushPromises()
  }

  it('Enter envia o comentário e ele entra na Atividade', async () => {
    const { wrapper } = await mountView()
    await typeAndEnter(wrapper, 'Pode seguir')
    const sent = calls.find((c) => c.key === 'comment')!.body as Record<string, unknown>
    expect(sent).toMatchObject({ text: 'Pode seguir' })
    expect(sent.request_id).toEqual(expect.any(String))
    expect(wrapper.findAll('[data-test="activity-comment"]').map((c) => c.text())).toEqual([expect.stringContaining('Pode seguir')])
    expect((wrapper.get('textarea').element as HTMLTextAreaElement).value).toBe('')
  })

  it('com a pergunta aberta o comentário leva answers = o evento da pergunta', async () => {
    items.it1!.item = item('it1', { status: 'needs_you', question: { eventId: 'e5', text: 'Posso?', gist: 'Posso?' } })
    stub()
    const { wrapper } = await mountView()
    await typeAndEnter(wrapper, 'Pode')
    expect(calls.find((c) => c.key === 'comment')!.body).toMatchObject({ text: 'Pode', answers: 'e5' })
  })

  it('falha de rede: o comentário fica na Atividade como "Não enviado." e a caixa esvazia', async () => {
    const { wrapper } = await mountView()
    fetchMock.mockImplementationOnce(async () => { throw new TypeError('rede') })
    await typeAndEnter(wrapper, 'Pode seguir')
    const row = wrapper.get('[data-test="activity-pending"]')
    expect(row.text()).toContain('Pode seguir')
    expect(row.text()).toContain('Não enviado.')
    expect((wrapper.get('textarea').element as HTMLTextAreaElement).value).toBe('')
  })

  it('"Tentar de novo" reenvia com o mesmo request_id e, enviado, a linha some', async () => {
    const { wrapper } = await mountView()
    fetchMock.mockImplementationOnce(async () => { throw new TypeError('rede') })
    await typeAndEnter(wrapper, 'Pode seguir')
    await wrapper.get('[data-test="pending-retry"]').trigger('click')
    await flushPromises()
    const comments = calls.filter((c) => c.key === 'comment').map((c) => c.body as { request_id: string })
    // A primeira tentativa nunca chegou ao roteador falso (a rede caiu antes), então só há a segunda.
    expect(comments).toHaveLength(1)
    expect(wrapper.find('[data-test="activity-pending"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-test="activity-comment"]')).toHaveLength(1)
  })

  it('o reenvio usa o mesmo request_id da primeira tentativa', async () => {
    const { wrapper } = await mountView()
    const bodies: string[] = []
    fetchMock.mockImplementationOnce(async (_url: string, init?: RequestInit) => { bodies.push(JSON.parse(String(init?.body)).request_id); throw new TypeError('rede') })
    await typeAndEnter(wrapper, 'Pode seguir')
    await wrapper.get('[data-test="pending-retry"]').trigger('click')
    await flushPromises()
    const retried = (calls.find((c) => c.key === 'comment')!.body as { request_id: string }).request_id
    expect(bodies).toHaveLength(1)
    expect(retried).toBe(bodies[0])
  })

  it('"Descartar" tira o comentário que não foi enviado', async () => {
    const { wrapper } = await mountView()
    fetchMock.mockImplementationOnce(async () => { throw new TypeError('rede') })
    await typeAndEnter(wrapper, 'Pode seguir')
    await wrapper.get('[data-test="pending-discard"]').trigger('click')
    expect(wrapper.find('[data-test="activity-pending"]').exists()).toBe(false)
  })

  it('o 409 item_changed mantém o texto, mostra a mensagem do servidor e lê o item de novo', async () => {
    const error = vi.spyOn(console, 'error').mockImplementation(() => {})
    handlers['POST /api/bot-items/it1/comments'] = () => jsonResponse({ detail: { code: 'item_changed', message: 'O bot fez uma pergunta nova.' } }, 409)
    stub()
    const { wrapper } = await mountView()
    const before = calls.filter((c) => c.key === 'show:it1').length
    await typeAndEnter(wrapper, 'Pode apagar')
    expect((wrapper.get('textarea').element as HTMLTextAreaElement).value).toBe('Pode apagar')
    expect(wrapper.get('[data-test="comment-error"]').text()).toBe('O bot fez uma pergunta nova.')
    expect(wrapper.find('[data-test="activity-pending"]').exists()).toBe(false)
    expect(calls.filter((c) => c.key === 'show:it1').length).toBe(before + 1)
    expect(error).not.toHaveBeenCalled()
  })

  it('um reenvio recusado porque a pergunta mudou vira comentário comum, com a mensagem à vista', async () => {
    const error = vi.spyOn(console, 'error').mockImplementation(() => {})
    items.it1!.item = item('it1', { status: 'needs_you', question: { eventId: 'e5', text: 'Posso?', gist: 'Posso?' } })
    stub()
    const { wrapper } = await mountView()
    fetchMock.mockImplementationOnce(async () => { throw new TypeError('rede') })
    await wrapper.get('[data-test="stub-answer"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="activity-pending"]').exists()).toBe(true)

    // O bot perguntou outra coisa enquanto isso: o reenvio com `answers: e5` é recusado.
    items.it1!.item = item('it1', { status: 'needs_you', question: { eventId: 'e9', text: 'E agora?', gist: 'E agora?' } })
    handlers['POST /api/bot-items/it1/comments'] = () => jsonResponse({ detail: { code: 'item_changed', message: 'O bot fez uma pergunta nova.' } }, 409)
    stub()
    const firstId = (await (async () => {
      await wrapper.get('[data-test="pending-retry"]').trigger('click')
      await flushPromises()
      return (calls.find((c) => c.key === 'POST /api/bot-items/it1/comments')!.body as { request_id: string; answers: string })
    })())
    expect(firstId.answers).toBe('e5')
    expect(wrapper.get('[data-test="comment-error"]').text()).toBe('O bot fez uma pergunta nova.')
    const row = wrapper.get('[data-test="activity-pending"]')
    expect(row.text()).toContain('Sim')
    expect(row.text()).toContain('Não enviado.')

    // "Tentar de novo" agora manda um comentário comum: sem `answers`, `plain`, outro request_id.
    calls = []
    handlers['POST /api/bot-items/it1/comments'] = () => jsonResponse({ item: items.it1!.item, events: [ev(11, 'commented', { text: 'Sim' }, owner)], unchanged: false })
    stub()
    await wrapper.get('[data-test="pending-retry"]').trigger('click')
    await flushPromises()
    const second = calls.find((c) => c.key === 'POST /api/bot-items/it1/comments')!.body as Record<string, unknown>
    expect(second).toMatchObject({ text: 'Sim', plain: true })
    expect(second).not.toHaveProperty('answers')
    expect(second).not.toHaveProperty('skipped')
    expect(second.request_id).not.toBe(firstId.request_id)
    expect(wrapper.find('[data-test="activity-pending"]').exists()).toBe(false)
    expect(error).not.toHaveBeenCalled()
  })

  it('um reenvio recusado com a mesma pergunta continua respondendo a ela', async () => {
    items.it1!.item = item('it1', { status: 'needs_you', question: { eventId: 'e5', text: 'Posso?', gist: 'Posso?' } })
    stub()
    const { wrapper } = await mountView()
    fetchMock.mockImplementationOnce(async () => { throw new TypeError('rede') })
    await wrapper.get('[data-test="stub-answer"]').trigger('click')
    await flushPromises()
    handlers['POST /api/bot-items/it1/comments'] = () => jsonResponse({ detail: { code: 'item_changed', message: 'Mudou.' } }, 409)
    stub()
    await wrapper.get('[data-test="pending-retry"]').trigger('click')
    await flushPromises()
    calls = []
    await wrapper.get('[data-test="pending-retry"]').trigger('click')
    await flushPromises()
    expect(calls.find((c) => c.key === 'POST /api/bot-items/it1/comments')!.body).toMatchObject({ answers: 'e5' })
  })

  it('bot pausado (409 bot_paused) desliga o envio e deixa a mensagem', async () => {
    handlers['POST /api/bot-items/it1/comments'] = () => jsonResponse({ detail: { code: 'bot_paused', message: 'O bot está pausado.' } }, 409)
    stub()
    const { wrapper } = await mountView()
    await typeAndEnter(wrapper, 'oi')
    expect(wrapper.get('[data-test="comment-blocked"]').text()).toBe('O bot está pausado.')
    expect(wrapper.get('[data-test="comment-submit"]').attributes('disabled')).toBeDefined()
    expect((wrapper.get('textarea').element as HTMLTextAreaElement).value).toBe('oi')
  })
})
