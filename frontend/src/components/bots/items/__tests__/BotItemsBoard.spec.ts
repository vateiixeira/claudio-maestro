import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import BotItemsBoard from '../BotItemsBoard.vue'
import { createAppRouter } from '../../../../router'
import { useBotItemsStore } from '../../../../stores/botItems'
import { useBotsStore } from '../../../../stores/bots'
import { useNoticeStore } from '../../../../stores/notice'
import { jsonResponse, makeBot, makeBotItem, makeBotItemGroups } from '../../../../test/factories'
import type { BotItem, BotItemGroupId, BotItemStatus } from '../../../../types/api'

enableAutoUnmount(afterEach)

const NOW = Date.now()

let pinia: Pinia
let bot = makeBot({ id: 'b1', name: 'Ana', items_seen: 5, items_stale: '5' })
let groups = makeBotItemGroups()
let closedTotal: number | null = null
let calls: Array<{ key: string; body?: unknown; url?: string }> = []
let answers: Record<string, () => Response> = {}
let listAnswer: (url: string) => Response = () => jsonResponse({ items: [], next_cursor: null })

function item(number: number, status: BotItemStatus = 'in_progress', extra: Partial<BotItem> = {}): BotItem {
  return makeBotItem({
    uid: `u${number}`, number, title: `Item ${number}`, status,
    lastEventId: `e${number}`, othersLastEventId: `e${number}`, lastActivityAt: NOW - number * 60_000, ...extra,
  })
}

function setGroups(items: Partial<Record<BotItemGroupId, BotItem[]>>) {
  groups = makeBotItemGroups(items)
  if (closedTotal !== null) groups.closed.count = closedTotal
}

function stub() {
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${init?.method ?? 'GET'} ${url}`
    const body = init?.body ? JSON.parse(String(init.body)) : undefined
    calls.push({ key, body, url })
    if (key in answers) return answers[key]!()
    if (key === 'GET /api/bots/b1/items') return jsonResponse(groups)
    if (key === 'GET /api/bots') return jsonResponse([bot])
    if (key === 'GET /api/bots/overview') return jsonResponse([])
    if (key === 'POST /api/bots/b1/items/opened') return jsonResponse({ cursor: 40 })
    if (key === 'POST /api/bot-items/status') return jsonResponse([])
    if (key === 'POST /api/bot-items/stale-cancel') return jsonResponse([])
    if (url.startsWith('/api/bots/b1/items/list')) return listAnswer(url)
    return jsonResponse({ detail: `Sem resposta falsa para ${key}` }, 599)
  }))
}

const called = (key: string) => calls.filter((call) => call.key === key)

async function mountBoard(props: { pendingCount?: number | null } = {}, path = '/bots/b1', slots: Record<string, string> = {}) {
  const bots = useBotsStore(pinia)
  bots.bots = [bot]
  bots.loaded = true
  const router = createAppRouter(createMemoryHistory())
  await router.push(path)
  await router.isReady()
  const wrapper = mount(BotItemsBoard, {
    props: { bot, pendingCount: 0, ...props },
    slots,
    global: { plugins: [pinia, router] },
    attachTo: document.body,
  })
  await flushPromises()
  return { wrapper, router, store: useBotItemsStore(pinia) }
}

const groupTitles = (wrapper: ReturnType<typeof mount>) =>
  wrapper.findAll('[data-test="group-toggle"]').map((toggle) => toggle.text().replace(/\s+/g, ' ').trim())
const rowsOf = (wrapper: ReturnType<typeof mount>, group: string) =>
  wrapper.findAll(`[data-test="items-group"][data-group="${group}"] [data-test="item-row"]`)
const group = (wrapper: ReturnType<typeof mount>, id: string) => wrapper.get(`[data-test="items-group"][data-group="${id}"]`)

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  bot = makeBot({ id: 'b1', name: 'Ana', items_seen: 5, items_stale: '5' })
  closedTotal = null
  setGroups({})
  calls = []
  answers = {}
  listAnswer = () => jsonResponse({ items: [], next_cursor: null })
  localStorage.clear()
  stub()
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  document.body.innerHTML = ''
})

describe('quadro: grupos', () => {
  it('mostra só os grupos com itens, na ordem do servidor, com o nome e a contagem', async () => {
    setGroups({ needs_you: [item(1, 'needs_you')], working: [item(2), item(3)], planned: [item(4, 'planned')], closed: [item(5, 'done')] })
    const { wrapper } = await mountBoard()
    expect(groupTitles(wrapper)).toEqual(['Espera você 1', 'Em andamento 2', 'Planejado 1', 'Fechados 1'])
    expect(wrapper.find('[data-test="items-group"][data-group="waiting"]').exists()).toBe(false)
  })

  it('abertos por padrão: Espera você, Em andamento e Aguardando; o resto começa dobrado', async () => {
    setGroups({
      needs_you: [item(1, 'needs_you')], working: [item(2)], waiting: [item(3, 'waiting')],
      planned: [item(4, 'planned')], snoozed: [item(5, 'planned', { snoozed: true, snoozedUntil: NOW + 3_600_000 })],
      stale: [item(6)], closed: [item(7, 'done')],
    })
    const { wrapper } = await mountBoard()
    const state = (id: string) => group(wrapper, id).get('[data-test="group-toggle"]').attributes('aria-expanded')
    expect(['needs_you', 'working', 'waiting'].map(state)).toEqual(['true', 'true', 'true'])
    expect(['planned', 'snoozed', 'stale', 'closed'].map(state)).toEqual(['false', 'false', 'false', 'false'])
    expect(rowsOf(wrapper, 'planned')).toHaveLength(0)
    expect(rowsOf(wrapper, 'working')).toHaveLength(1)
  })

  it('dobrar e desdobrar um grupo fica guardado por bot e volta na próxima montagem', async () => {
    setGroups({ working: [item(1)], planned: [item(2, 'planned')] })
    const first = await mountBoard()
    await group(first.wrapper, 'planned').get('[data-test="group-toggle"]').trigger('click')
    await group(first.wrapper, 'working').get('[data-test="group-toggle"]').trigger('click')
    expect(rowsOf(first.wrapper, 'planned')).toHaveLength(1)
    expect(rowsOf(first.wrapper, 'working')).toHaveLength(0)
    expect(JSON.parse(localStorage.getItem('maestro.botItems.groups.b1')!)).toEqual({ planned: true, working: false })
    first.wrapper.unmount()

    pinia = createPinia()
    setActivePinia(pinia)
    const again = await mountBoard()
    expect(rowsOf(again.wrapper, 'planned')).toHaveLength(1)
    expect(rowsOf(again.wrapper, 'working')).toHaveLength(0)
  })

  it('sem localStorage (ou com ele quebrado) o quadro funciona com os padrões', async () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('bloqueado') })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('bloqueado') })
    setGroups({ working: [item(1)], planned: [item(2, 'planned')] })
    const { wrapper } = await mountBoard()
    expect(rowsOf(wrapper, 'working')).toHaveLength(1)
    await group(wrapper, 'planned').get('[data-test="group-toggle"]').trigger('click')
    expect(rowsOf(wrapper, 'planned')).toHaveLength(1)
  })

  it('o que está guardado e não é um grupo conhecido é ignorado', async () => {
    localStorage.setItem('maestro.botItems.groups.b1', JSON.stringify({ planned: 'sim', lixo: true, closed: true }))
    setGroups({ planned: [item(1, 'planned')], closed: [item(2, 'done')] })
    const { wrapper } = await mountBoard()
    expect(rowsOf(wrapper, 'planned')).toHaveLength(0)
    expect(rowsOf(wrapper, 'closed')).toHaveLength(1)
  })

  it('cinco linhas por grupo e "Mostrar mais N" mostra o resto; Espera você mostra todas', async () => {
    setGroups({
      working: Array.from({ length: 8 }, (_, index) => item(index + 1)),
      needs_you: Array.from({ length: 8 }, (_, index) => item(index + 20, 'needs_you')),
    })
    const { wrapper } = await mountBoard()
    expect(rowsOf(wrapper, 'working')).toHaveLength(5)
    expect(rowsOf(wrapper, 'needs_you')).toHaveLength(8)
    expect(group(wrapper, 'needs_you').find('[data-test="group-more"]').exists()).toBe(false)
    const more = group(wrapper, 'working').get('[data-test="group-more"]')
    expect(more.text()).toBe('Mostrar mais 3')
    await more.trigger('click')
    expect(rowsOf(wrapper, 'working')).toHaveLength(8)
    expect(group(wrapper, 'working').find('[data-test="group-more"]').exists()).toBe(false)
  })

  it('grupo dobrado mostra "N novos" depois da contagem, pela marca capturada', async () => {
    setGroups({
      planned: [item(1, 'planned', { othersLastEventId: 'e10' }), item(2, 'planned', { othersLastEventId: 'e11' }), item(3, 'planned')],
      snoozed: [item(4, 'planned', { othersLastEventId: 'e12', snoozed: true, snoozedUntil: NOW + 3_600_000 }), item(5, 'planned', { snoozed: true, snoozedUntil: NOW + 3_600_000 })],
    })
    const { wrapper } = await mountBoard()
    const summary = (id: string) => group(wrapper, id).get('[data-test="group-toggle"]').text().replace(/\s+/g, ' ')
    expect(summary('planned')).toContain('3, 2 novos')
    expect(summary('snoozed')).toContain('2, 1 novo')
    await group(wrapper, 'planned').get('[data-test="group-toggle"]').trigger('click')
    expect(summary('planned')).not.toContain('novos')
  })

  it('o ponto de não visto vem da marca capturada na abertura, não do que o servidor leu depois', async () => {
    setGroups({ working: [item(1, 'in_progress', { othersLastEventId: 'e10' }), item(2, 'in_progress', { othersLastEventId: 'e3' })] })
    const { wrapper } = await mountBoard()
    const rows = rowsOf(wrapper, 'working')
    expect(rows[0]!.find('[data-test="item-unseen"]').exists()).toBe(true)
    expect(rows[1]!.find('[data-test="item-unseen"]').exists()).toBe(false)
    // The tab told the backend it saw everything (the cursor 40), and the dots stay for this opening.
    expect(called('POST /api/bots/b1/items/opened')).toHaveLength(1)
    expect(bot.items_seen).toBe(40)
    expect(rowsOf(wrapper, 'working')[0]!.find('[data-test="item-unseen"]').exists()).toBe(true)
  })

  it('abrir o bot direto num item (?item= na carga) não marca como visto', async () => {
    setGroups({ working: [item(1)] })
    await mountBoard({}, '/bots/b1?item=u1')
    expect(called('GET /api/bots/b1/items')).toHaveLength(1)
    expect(called('POST /api/bots/b1/items/opened')).toHaveLength(0)
  })

  it('desmontado durante a leitura, o quadro não marca nada como visto', async () => {
    setGroups({ working: [item(1)] })
    let release: () => void = () => {}
    const inner = vi.mocked(fetch)
    const original = inner.getMockImplementation()!
    vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
      if (`${init?.method ?? 'GET'} ${url}` === 'GET /api/bots/b1/items') return new Promise<Response>((done) => { release = () => done(jsonResponse(groups)) })
      return original(url, init)
    }))
    const { wrapper } = await mountBoard()
    wrapper.unmount()
    release()
    await flushPromises()
    expect(called('POST /api/bots/b1/items/opened')).toHaveLength(0)
  })

  it('o relógio liga o reagrupamento ao montar e desliga ao desmontar', async () => {
    setGroups({ working: [item(1)] })
    const store = useBotItemsStore(pinia)
    const enter = vi.spyOn(store, 'enter')
    const leave = vi.spyOn(store, 'leave')
    const { wrapper } = await mountBoard()
    expect(enter).toHaveBeenCalledWith('b1')
    wrapper.unmount()
    expect(leave).toHaveBeenCalledWith('b1')
  })
})

describe('quadro: seção Espera você', () => {
  it('com pendência o grupo Espera você não ganha cabeçalho: as pendências (slot) e os itens são uma seção só', async () => {
    setGroups({ needs_you: [item(1, 'needs_you')], working: [item(2)] })
    const { wrapper } = await mountBoard({ pendingCount: 1 }, '/bots/b1', { pending: '<p data-test="pending-slot">Permissão</p>' })
    expect(wrapper.find('[data-test="pending-slot"]').exists()).toBe(true)
    expect(groupTitles(wrapper)).toEqual(['Em andamento 1'])
    expect(rowsOf(wrapper, 'needs_you')).toHaveLength(1)
    const html = wrapper.html()
    expect(html.indexOf('pending-slot')).toBeLessThan(html.indexOf('data-group="needs_you"'))
    expect(html.indexOf('data-group="needs_you"')).toBeLessThan(html.indexOf('data-group="working"'))
  })

  it('sem pendência o grupo Espera você tem o próprio cabeçalho', async () => {
    setGroups({ needs_you: [item(1, 'needs_you')] })
    const { wrapper } = await mountBoard({ pendingCount: 0 })
    expect(groupTitles(wrapper)).toEqual(['Espera você 1'])
  })

  it('"Nenhum item espera você" espera o resumo do bot: sem ele (pendingCount nulo) não aparece', async () => {
    setGroups({})
    const unknown = await mountBoard({ pendingCount: null })
    expect(unknown.wrapper.find('[data-test="items-all-clear"]').exists()).toBe(false)
    unknown.wrapper.unmount()
    const known = await mountBoard({ pendingCount: 0 })
    expect(known.wrapper.find('[data-test="items-all-clear"]').exists()).toBe(true)
  })
})

describe('quadro: vazios e leitura', () => {
  it('enquanto lê mostra "Carregando itens…"', async () => {
    let release: () => void = () => {}
    vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
      if (`${init?.method ?? 'GET'} ${url}` === 'GET /api/bots/b1/items') return new Promise<Response>((done) => { release = () => done(jsonResponse(groups)) })
      return Promise.resolve(jsonResponse([]))
    }))
    const { wrapper } = await mountBoard()
    expect(wrapper.text()).toContain('Carregando itens…')
    release()
    await flushPromises()
    expect(wrapper.text()).not.toContain('Carregando itens…')
  })

  it('falha na primeira leitura mostra a mensagem e "Tentar de novo" lê outra vez', async () => {
    answers['GET /api/bots/b1/items'] = () => jsonResponse({ detail: { code: 'x', message: 'quebrou' } }, 500)
    const { wrapper } = await mountBoard()
    expect(wrapper.get('[data-test="items-read-failed"]').text()).toContain('Não foi possível ler os itens.')
    delete answers['GET /api/bots/b1/items']
    setGroups({ working: [item(1)] })
    await wrapper.get('[data-test="items-retry"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="items-read-failed"]').exists()).toBe(false)
    expect(rowsOf(wrapper, 'working')).toHaveLength(1)
  })

  it('falha numa releitura mantém a lista e avisa que é a última leitura', async () => {
    setGroups({ working: [item(1)] })
    const { wrapper, store } = await mountBoard()
    answers['GET /api/bots/b1/items'] = () => jsonResponse({ detail: { code: 'x', message: 'quebrou' } }, 500)
    await store.load('b1')
    await flushPromises()
    expect(rowsOf(wrapper, 'working')).toHaveLength(1)
    expect(wrapper.get('[data-test="items-read-failed"]').text()).toContain('Mostrando a última leitura.')
  })

  it('sem nenhum item diz "Nenhum item espera você" e explica o que vai aparecer', async () => {
    const { wrapper } = await mountBoard()
    expect(wrapper.get('[data-test="items-all-clear"]').text()).toBe('Nenhum item espera você')
    expect(wrapper.get('[data-test="items-empty"]').text()).toContain('Nenhum item ainda')
    expect(wrapper.get('[data-test="items-empty"]').text()).toContain('Quando Ana assumir algo por você')
  })

  it('"Nenhum item espera você" só aparece sem pendência, sem Espera você e sem Em andamento', async () => {
    setGroups({ planned: [item(1, 'planned')] })
    const planned = await mountBoard()
    expect(planned.wrapper.find('[data-test="items-all-clear"]').exists()).toBe(true)
    expect(planned.wrapper.find('[data-test="items-empty"]').exists()).toBe(false)
    planned.wrapper.unmount()

    setGroups({ working: [item(1)] })
    const working = await mountBoard()
    expect(working.wrapper.find('[data-test="items-all-clear"]').exists()).toBe(false)
    working.wrapper.unmount()

    setGroups({ needs_you: [item(1, 'needs_you')] })
    const needs = await mountBoard()
    expect(needs.wrapper.find('[data-test="items-all-clear"]').exists()).toBe(false)
    needs.wrapper.unmount()

    setGroups({})
    const pending = await mountBoard({ pendingCount: 1 })
    expect(pending.wrapper.find('[data-test="items-all-clear"]').exists()).toBe(false)
  })
})

describe('quadro: linhas', () => {
  it('clicar numa linha abre ?item=<uid> na mesma rota, mantendo o resto do endereço', async () => {
    setGroups({ working: [item(1), item(2)] })
    const { wrapper, router } = await mountBoard({}, '/bots/b1?chat=side1')
    await rowsOf(wrapper, 'working')[1]!.get('[data-test="item-open"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/bots/b1')
    expect(router.currentRoute.value.query).toEqual({ chat: 'side1', item: 'u2' })
  })

  it('setas andam entre as linhas e Enter abre', async () => {
    setGroups({ needs_you: [item(1, 'needs_you')], working: [item(2), item(3)] })
    const { wrapper, router } = await mountBoard()
    const buttons = wrapper.findAll('[data-test="item-open"]').map((button) => button.element as HTMLElement)
    expect(buttons).toHaveLength(3)
    buttons[0]!.focus()
    await buttons[0]!.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }))
    expect(document.activeElement).toBe(buttons[1])
    await buttons[1]!.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }))
    expect(document.activeElement).toBe(buttons[2])
    await buttons[2]!.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }))
    expect(document.activeElement).toBe(buttons[2])
    await buttons[2]!.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', bubbles: true }))
    expect(document.activeElement).toBe(buttons[1])
    await wrapper.findAll('[data-test="item-open"]')[1]!.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query.item).toBe('u2')
  })

  it('seta para cima na primeira linha e para baixo na última não prendem a tecla', async () => {
    setGroups({ working: [item(1), item(2)] })
    const { wrapper } = await mountBoard()
    const buttons = wrapper.findAll('[data-test="item-open"]').map((button) => button.element as HTMLElement)
    const press = (target: HTMLElement, key: string) => {
      const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true })
      target.dispatchEvent(event)
      return event.defaultPrevented
    }
    buttons[0]!.focus()
    expect(press(buttons[0]!, 'ArrowUp')).toBe(false)
    expect(press(buttons[0]!, 'ArrowDown')).toBe(true)
    expect(press(buttons[1]!, 'ArrowDown')).toBe(false)
    expect(press(buttons[1]!, 'ArrowUp')).toBe(true)
  })

  it('Feito na linha move o item e relê a lista', async () => {
    setGroups({ working: [item(1), item(2)] })
    const { wrapper } = await mountBoard()
    await rowsOf(wrapper, 'working')[1]!.get('[data-test="item-done"]').trigger('click')
    await flushPromises()
    expect(called('POST /api/bot-items/status')[0]!.body).toEqual({ numbers: [2], status: 'done' })
    await vi.waitFor(() => expect(called('GET /api/bots/b1/items').length).toBeGreaterThan(1))
  })
})

describe('quadro: seleção', () => {
  const select = (wrapper: ReturnType<typeof mount>, index: number, shiftKey = false) =>
    wrapper.findAll('[data-test="item-select"]')[index]!.trigger('click', { shiftKey })

  it('shift seleciona o intervalo, a pílula conta e Esc limpa', async () => {
    setGroups({ working: [item(1), item(2), item(3), item(4)] })
    const { wrapper } = await mountBoard()
    expect(wrapper.find('[data-test="selection-pill"]').exists()).toBe(false)
    await select(wrapper, 0)
    expect(wrapper.get('[data-test="selection-count"]').text()).toBe('1 selecionado')
    await select(wrapper, 2, true)
    expect(wrapper.get('[data-test="selection-count"]').text()).toBe('3 selecionados')
    expect(wrapper.findAll('[data-test="item-select"]').map((box) => box.attributes('aria-checked'))).toEqual(['true', 'true', 'true', 'false'])
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await flushPromises()
    expect(wrapper.find('[data-test="selection-pill"]').exists()).toBe(false)
  })

  describe('dentro de uma gaveta (role="dialog" que contém o quadro)', () => {
    const closeDrawer = vi.fn()
    // The drawer of `BotView` listens on `window` and closes unless someone took the key, like this.
    const drawerKey = (event: KeyboardEvent) => { if (event.key === 'Escape' && !event.defaultPrevented) closeDrawer() }
    let drawer: HTMLElement

    async function mountInDrawer() {
      drawer = document.createElement('div')
      drawer.setAttribute('role', 'dialog')
      drawer.setAttribute('aria-modal', 'true')
      document.body.appendChild(drawer)
      window.addEventListener('keydown', drawerKey)
      setGroups({ working: [item(1), item(2)] })
      const bots = useBotsStore(pinia)
      bots.bots = [bot]
      bots.loaded = true
      const router = createAppRouter(createMemoryHistory())
      await router.push('/bots/b1')
      await router.isReady()
      const wrapper = mount(BotItemsBoard, { props: { bot, pendingCount: 0 }, global: { plugins: [pinia, router] }, attachTo: drawer })
      await flushPromises()
      await select(wrapper, 0)
      return wrapper
    }
    afterEach(() => {
      window.removeEventListener('keydown', drawerKey)
      closeDrawer.mockClear()
      drawer?.remove()
    })

    it('Esc limpa a seleção e não fecha a gaveta', async () => {
      const wrapper = await mountInDrawer()
      expect(wrapper.find('[data-test="selection-pill"]').exists()).toBe(true)
      wrapper.get('[data-test="item-row"]').element.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
      await flushPromises()
      expect(wrapper.find('[data-test="selection-pill"]').exists()).toBe(false)
      expect(closeDrawer).not.toHaveBeenCalled()
    })

    it('sem seleção o Esc segue para a gaveta, que fecha', async () => {
      const wrapper = await mountInDrawer()
      await wrapper.get('[data-test="selection-clear"]').trigger('click')
      wrapper.get('[data-test="item-row"]').element.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
      expect(closeDrawer).toHaveBeenCalledTimes(1)
    })

    it('um menu aberto dentro do quadro fica com o Esc: a seleção continua', async () => {
      const wrapper = await mountInDrawer()
      const menu = document.createElement('div')
      menu.setAttribute('role', 'menu')
      drawer.appendChild(menu)
      menu.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
      await flushPromises()
      expect(wrapper.find('[data-test="selection-pill"]').exists()).toBe(true)
    })

    it('outro diálogo aberto por cima fica com o Esc: a seleção continua', async () => {
      const wrapper = await mountInDrawer()
      const other = document.createElement('div')
      other.setAttribute('role', 'dialog')
      document.body.appendChild(other)
      other.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
      await flushPromises()
      other.remove()
      expect(wrapper.find('[data-test="selection-pill"]').exists()).toBe(true)
    })
  })

  it('"Limpar seleção" tira a seleção', async () => {
    setGroups({ working: [item(1), item(2)] })
    const { wrapper } = await mountBoard()
    await select(wrapper, 1)
    await wrapper.get('[data-test="selection-clear"]').trigger('click')
    expect(wrapper.find('[data-test="selection-pill"]').exists()).toBe(false)
  })

  it('o intervalo atravessa os grupos abertos, na ordem do quadro', async () => {
    setGroups({ needs_you: [item(1, 'needs_you')], working: [item(2), item(3)] })
    const { wrapper } = await mountBoard()
    await select(wrapper, 0)
    await select(wrapper, 2, true)
    expect(wrapper.get('[data-test="selection-count"]').text()).toBe('3 selecionados')
  })

  async function pick(status: string) {
    const trigger = document.querySelector<HTMLElement>('[data-test="selection-move"]')!
    trigger.click()
    await flushPromises()
    document.querySelector<HTMLElement>(`[data-test="item-menu-entry"][data-id="${status}"]`)!.click()
    await flushPromises()
  }

  it('mover para Feito manda os números numa requisição e limpa a seleção', async () => {
    setGroups({ working: [item(1), item(2), item(3)] })
    const { wrapper } = await mountBoard()
    await select(wrapper, 0)
    await select(wrapper, 2, true)
    await pick('done')
    expect(called('POST /api/bot-items/status')[0]!.body).toEqual({ numbers: [1, 2, 3], status: 'done' })
    expect(wrapper.find('[data-test="selection-pill"]').exists()).toBe(false)
  })

  it('mover três para Aguardando pede a nota antes de mandar', async () => {
    setGroups({ working: [item(1), item(2), item(3)] })
    const { wrapper } = await mountBoard()
    await select(wrapper, 0)
    await select(wrapper, 2, true)
    await pick('waiting')
    expect(called('POST /api/bot-items/status')).toHaveLength(0)
    const dialog = document.querySelector('[role="dialog"], [role="alertdialog"]')!
    expect(dialog.textContent).toContain('O que 3 itens estão esperando?')
    const field = dialog.querySelector<HTMLInputElement>('input[type="text"]')!
    field.value = 'a resposta do banco'
    field.dispatchEvent(new Event('input', { bubbles: true }))
    await flushPromises()
    Array.from(dialog.querySelectorAll<HTMLButtonElement>('button')).find((button) => button.textContent!.includes('Mover para Aguardando'))!.click()
    await flushPromises()
    expect(called('POST /api/bot-items/status')[0]!.body).toEqual({ numbers: [1, 2, 3], status: 'waiting', note: 'a resposta do banco' })
    expect(wrapper.find('[data-test="selection-pill"]').exists()).toBe(false)
  })

  it('cancelar o pedido da nota não move nada e mantém a seleção', async () => {
    setGroups({ working: [item(1), item(2)] })
    const { wrapper } = await mountBoard()
    await select(wrapper, 0)
    await pick('waiting')
    const dialog = document.querySelector('[role="dialog"], [role="alertdialog"]')!
    Array.from(dialog.querySelectorAll<HTMLButtonElement>('button')).find((button) => button.textContent!.trim() === 'Cancelar')!.click()
    await flushPromises()
    expect(document.querySelector('[role="dialog"], [role="alertdialog"]')).toBeNull()
    expect(called('POST /api/bot-items/status')).toHaveLength(0)
    expect(wrapper.get('[data-test="selection-count"]').text()).toBe('1 selecionado')
  })

  it('recusa item_changed ao mover mostra a mensagem do backend e relê a lista, sem mudar o item', async () => {
    setGroups({ working: [item(1), item(2)] })
    answers['POST /api/bot-items/status'] = () => jsonResponse({ detail: { code: 'item_changed', message: 'O item mudou desde que você o viu.' } }, 409)
    const { wrapper } = await mountBoard()
    const error = vi.spyOn(console, 'error')
    await select(wrapper, 0)
    await pick('done')
    expect(useNoticeStore(pinia).message).toBe('O item mudou desde que você o viu.')
    await vi.waitFor(() => expect(called('GET /api/bots/b1/items').length).toBeGreaterThan(1))
    expect(rowsOf(wrapper, 'working')).toHaveLength(2)
    expect(error).not.toHaveBeenCalled()
    // The move went nowhere, so the selection stays for another try.
    expect(wrapper.get('[data-test="selection-count"]').text()).toBe('1 selecionado')
  })

  it('adiar a seleção manda um adiamento por item, cada um com o seu seen_event', async () => {
    setGroups({ working: [item(1), item(2)] })
    answers['POST /api/bot-items/1/snooze'] = () => jsonResponse({ item: item(1), events: [], unchanged: false })
    answers['POST /api/bot-items/2/snooze'] = () => jsonResponse({ item: item(2), events: [], unchanged: false })
    const { wrapper } = await mountBoard()
    await select(wrapper, 0)
    await select(wrapper, 1, true)
    document.querySelector<HTMLElement>('[data-test="selection-snooze"]')!.click()
    await flushPromises()
    document.querySelector<HTMLElement>('[data-test="item-menu-entry"]')!.click()
    await flushPromises()
    expect(called('POST /api/bot-items/1/snooze')[0]!.body).toMatchObject({ seen_event: 'e1' })
    expect(called('POST /api/bot-items/2/snooze')[0]!.body).toMatchObject({ seen_event: 'e2' })
  })

  it('a seleção perde o item que sumiu na releitura', async () => {
    setGroups({ working: [item(1), item(2)] })
    const { wrapper, store } = await mountBoard()
    await select(wrapper, 0)
    await select(wrapper, 1, true)
    setGroups({ working: [item(2)] })
    await store.load('b1')
    await flushPromises()
    expect(wrapper.get('[data-test="selection-count"]').text()).toBe('1 selecionado')
  })
})

describe('quadro: Parados', () => {
  const canceled = () => jsonResponse([1, 2].map((number) => ({ item: item(number, 'canceled'), events: [], unchanged: false })))

  it('"Cancelar todos" pergunta antes: diz quantos e que o bot é avisado, e nada é enviado sem confirmar', async () => {
    setGroups({ stale: [item(1), item(2)] })
    answers['POST /api/bot-items/stale-cancel'] = canceled
    const { wrapper } = await mountBoard()
    const button = group(wrapper, 'stale').get('[data-test="stale-cancel-all"]')
    expect(button.text()).toBe('Cancelar todos (2)')
    await button.trigger('click')
    await flushPromises()
    const dialog = wrapper.get('[role="dialog"]')
    expect(dialog.get('h2').text()).toBe('Cancelar 2 itens parados?')
    expect(dialog.get('[data-test="stale-confirm-body"]').text()).toBe('O bot é avisado na hora, com o motivo “Sem atividade há 5 dias.” Os itens vão para Fechados.')
    expect(dialog.get('[data-test="confirm-ok"]').text()).toBe('Cancelar 2 itens')
    expect(dialog.get('[data-test="confirm-cancel"]').text()).toBe('Manter itens')

    await dialog.get('[data-test="confirm-cancel"]').trigger('click')
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    await button.trigger('click')
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await flushPromises()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    expect(called('POST /api/bot-items/stale-cancel')).toHaveLength(0)
  })

  it('confirmar cancela uma vez só, mesmo com dois cliques, e não oferece "Desfazer": o aviso ao bot não volta', async () => {
    setGroups({ stale: [item(1), item(2)] })
    answers['POST /api/bot-items/stale-cancel'] = canceled
    const { wrapper } = await mountBoard()
    await group(wrapper, 'stale').get('[data-test="stale-cancel-all"]').trigger('click')
    const confirm = wrapper.get<HTMLButtonElement>('[data-test="confirm-ok"]').element
    confirm.click()
    confirm.click()
    await flushPromises()
    expect(called('POST /api/bot-items/stale-cancel').map((call) => call.body)).toEqual([{ bot_id: 'b1' }])
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    expect(useNoticeStore(pinia).message).toBe('2 itens parados cancelados. O bot foi avisado.')
    expect(useNoticeStore(pinia).action).toBeNull()
  })

  it('com um item só o diálogo fala no singular', async () => {
    setGroups({ stale: [item(1)] })
    const { wrapper } = await mountBoard()
    await group(wrapper, 'stale').get('[data-test="stale-cancel-all"]').trigger('click')
    expect(wrapper.get('[role="dialog"] h2').text()).toBe('Cancelar 1 item parado?')
    expect(wrapper.get('[data-test="stale-confirm-body"]').text()).toContain('O item vai para Fechados.')
    expect(wrapper.get('[data-test="confirm-ok"]').text()).toBe('Cancelar 1 item')
    expect(wrapper.get('[data-test="confirm-cancel"]').text()).toBe('Manter item')
  })

  it('com filtro ligado o botão conta todos os parados do bot, que é o que o backend cancela', async () => {
    const chatA = { id: 'chat:home1', kind: 'home' as const, title: null }
    const chatB = { id: 'chat:s2', kind: 'chat' as const, title: 'Loja' }
    setGroups({ stale: [item(1, 'in_progress', { chat: chatA }), item(2, 'in_progress', { chat: chatB }), item(3, 'in_progress', { chat: chatB })] })
    const { wrapper, store } = await mountBoard()
    store.setFilter('b1', { chatIds: ['chat:home1'] })
    await flushPromises()
    await group(wrapper, 'stale').get('[data-test="group-toggle"]').trigger('click')
    expect(rowsOf(wrapper, 'stale')).toHaveLength(1)
    expect(group(wrapper, 'stale').get('[data-test="stale-cancel-all"]').text()).toBe('Cancelar todos (3)')
  })

  it('"Cancelar todos" só existe no grupo Parados', async () => {
    setGroups({ stale: [item(1)], working: [item(2)] })
    const { wrapper } = await mountBoard()
    expect(wrapper.findAll('[data-test="stale-cancel-all"]')).toHaveLength(1)
  })
})

describe('quadro: Fechados', () => {
  const closedItems = (from: number, to: number) => Array.from({ length: to - from + 1 }, (_, index) => item(from + index, 'done'))

  it('mostrar mais primeiro mostra o que já foi lido e depois lê a página seguinte', async () => {
    closedTotal = 120
    setGroups({ closed: closedItems(1, 50) })
    listAnswer = () => jsonResponse({ items: closedItems(51, 100), next_cursor: 'c2' })
    const { wrapper } = await mountBoard()
    await group(wrapper, 'closed').get('[data-test="group-toggle"]').trigger('click')
    expect(rowsOf(wrapper, 'closed')).toHaveLength(5)
    const more = () => group(wrapper, 'closed').get('[data-test="group-more"]')
    expect(more().text()).toBe('Mostrar mais 115')
    await more().trigger('click')
    expect(rowsOf(wrapper, 'closed')).toHaveLength(50)
    expect(calls.some((call) => call.url?.startsWith('/api/bots/b1/items/list'))).toBe(false)
    expect(more().text()).toBe('Mostrar mais 70')

    await more().trigger('click')
    await flushPromises()
    const read = calls.find((call) => call.url?.startsWith('/api/bots/b1/items/list'))!
    const query = new URLSearchParams(read.url!.split('?')[1])
    expect(query.getAll('status')).toEqual(['done', 'canceled'])
    expect(query.get('cursor')).toBe(`${NOW - 50 * 60_000}:50`)
    expect(rowsOf(wrapper, 'closed')).toHaveLength(100)
    expect(more().text()).toBe('Mostrar mais 20')
  })

  it('falha na leitura mostra o aviso no grupo e o passageiro, sem console.error', async () => {
    closedTotal = 60
    setGroups({ closed: closedItems(1, 50) })
    listAnswer = () => jsonResponse({ detail: { code: 'x', message: 'quebrou' } }, 500)
    const error = vi.spyOn(console, 'error')
    const { wrapper } = await mountBoard()
    await group(wrapper, 'closed').get('[data-test="group-toggle"]').trigger('click')
    await group(wrapper, 'closed').get('[data-test="group-more"]').trigger('click')
    await group(wrapper, 'closed').get('[data-test="group-more"]').trigger('click')
    await flushPromises()
    expect(group(wrapper, 'closed').get('[data-test="group-read-failed"]').text()).toBe('Não foi possível ler mais itens fechados.')
    expect(useNoticeStore(pinia).message).toBe('Falha ao ler mais itens fechados')
    expect(rowsOf(wrapper, 'closed')).toHaveLength(50)
    expect(error).not.toHaveBeenCalled()
  })

  it('com filtro de chat, mostrar mais lê os fechados daquele chat', async () => {
    closedTotal = 80
    setGroups({
      working: [item(100, 'in_progress', { chat: { id: 'chat:s2', kind: 'chat', title: 'Loja' } })],
      closed: [...closedItems(1, 3), item(4, 'done', { chat: { id: 'chat:s2', kind: 'chat', title: 'Loja' } })],
    })
    listAnswer = () => jsonResponse({ items: [item(60, 'done', { chat: { id: 'chat:s2', kind: 'chat', title: 'Loja' } })], next_cursor: null })
    const { wrapper, store } = await mountBoard()
    store.setFilter('b1', { chatIds: ['chat:s2'] })
    await flushPromises()
    await group(wrapper, 'closed').get('[data-test="group-toggle"]').trigger('click')
    expect(rowsOf(wrapper, 'closed')).toHaveLength(1)
    await group(wrapper, 'closed').get('[data-test="group-more"]').trigger('click')
    await flushPromises()
    const read = calls.find((call) => call.url?.startsWith('/api/bots/b1/items/list'))!
    const query = new URLSearchParams(read.url!.split('?')[1])
    expect(query.getAll('status')).toEqual(['done', 'canceled'])
    expect(query.get('chat')).toBe('chat:s2')
    expect(query.get('cursor')).toBeNull()
    expect(rowsOf(wrapper, 'closed')).toHaveLength(2)
  })
})

describe('quadro: filtro', () => {
  const chatA = { id: 'chat:home1', kind: 'home' as const, title: null }
  const chatB = { id: 'chat:s2', kind: 'chat' as const, title: 'Conversa da loja' }
  const chatC = { id: 'chat:s3', kind: 'chat' as const, title: null }

  it('lista as conversas que aparecem nos itens: a principal, o título ou "Conversa"', async () => {
    setGroups({ working: [item(1, 'in_progress', { chat: chatA }), item(2, 'in_progress', { chat: chatB }), item(3, 'in_progress', { chat: chatC }), item(4, 'in_progress', { chat: chatB })] })
    const { wrapper } = await mountBoard()
    await wrapper.get('[data-test="filter-toggle"]').trigger('click')
    expect(wrapper.findAll('[data-test="filter-chat"]').map((entry) => entry.text())).toEqual(['Conversa principal', 'Conversa da loja', 'Conversa'])
  })

  it('o filtro por chat deixa só as linhas daquele chat, com chip e contagem do que sobrou', async () => {
    setGroups({
      working: [item(1, 'in_progress', { chat: chatA }), item(2, 'in_progress', { chat: chatB })],
      planned: [item(3, 'planned', { chat: chatB })],
    })
    const { wrapper } = await mountBoard()
    await wrapper.get('[data-test="filter-toggle"]').trigger('click')
    await wrapper.findAll('[data-test="filter-chat"]')[1]!.trigger('click')
    expect(rowsOf(wrapper, 'working').map((row) => row.text())).toEqual([expect.stringContaining('Item 2')])
    expect(groupTitles(wrapper)).toEqual(['Em andamento 1', 'Planejado 1'])
    expect(wrapper.get('[data-test="filter-chip"]').text()).toBe('Conversa da loja')
    await wrapper.get('[data-test="filter-clear"]').trigger('click')
    expect(rowsOf(wrapper, 'working')).toHaveLength(2)
    expect(wrapper.find('[data-test="filter-chip"]').exists()).toBe(false)
  })

  it('"Só o que espera você" deixa só os itens Espera você', async () => {
    setGroups({ needs_you: [item(1, 'needs_you')], working: [item(2)] })
    const { wrapper } = await mountBoard()
    await wrapper.get('[data-test="filter-toggle"]').trigger('click')
    await wrapper.get('[data-test="filter-needs-you"]').trigger('click')
    expect(groupTitles(wrapper)).toEqual(['Espera você 1'])
  })

  it('com filtro e a lista vazia mostra o vazio filtrado e o botão de limpar', async () => {
    setGroups({ working: [item(2)] })
    const { wrapper } = await mountBoard()
    await wrapper.get('[data-test="filter-toggle"]').trigger('click')
    await wrapper.get('[data-test="filter-needs-you"]').trigger('click')
    expect(wrapper.get('[data-test="items-empty-filtered"]').text()).toContain('Nenhum item espera você.')
    expect(wrapper.find('[data-test="items-all-clear"]').exists()).toBe(false)
    await wrapper.get('[data-test="items-empty-filtered"] [data-test="filter-clear"]').trigger('click')
    expect(rowsOf(wrapper, 'working')).toHaveLength(1)

    useBotItemsStore(pinia).setFilter('b1', { chatIds: ['chat:other'] })
    await flushPromises()
    expect(wrapper.get('[data-test="items-empty-filtered"]').text()).toContain('Nenhum item com esses filtros.')
  })

  it('o filtro fica no endereço, e limpar o tira de lá', async () => {
    setGroups({ needs_you: [item(1, 'needs_you', { chat: chatB })], working: [item(2, 'in_progress', { chat: chatA })] })
    const { wrapper, router } = await mountBoard({}, '/bots/b1?chat=side1')
    await wrapper.get('[data-test="filter-toggle"]').trigger('click')
    await wrapper.get('[data-test="filter-needs-you"]').trigger('click')
    await wrapper.findAll('[data-test="filter-chat"]')[1]!.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ chat: 'side1', itens: 'espera', conversas: 'chat:s2' })
    await wrapper.get('[data-test="filter-clear"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ chat: 'side1' })
  })

  it('abrir o endereço com o filtro já mostra a lista filtrada', async () => {
    setGroups({ needs_you: [item(1, 'needs_you')], working: [item(2)] })
    const { wrapper, store } = await mountBoard({}, '/bots/b1?itens=espera')
    expect(store.hasFilter('b1')).toBe(true)
    expect(groupTitles(wrapper)).toEqual(['Espera você 1'])
  })
})
