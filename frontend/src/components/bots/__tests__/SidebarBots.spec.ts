import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import SidebarBots from '../SidebarBots.vue'
import { createAppRouter } from '../../../router'
import { collapsed, setBotUnfolded } from '../../../sidebarCollapse'
import { useBotsStore } from '../../../stores/bots'
import { useNewBotStore } from '../../../stores/newBot'
import { useSessionsStore } from '../../../stores/sessions'
import { jsonResponse, makeBot, makeBotChat, makeBotOverview, makeSession, routeFetch } from '../../../test/factories'
import type { BotOverview, Session } from '../../../types/api'

enableAutoUnmount(afterEach)

let pinia: Pinia
beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  localStorage.clear()
  collapsed.value = { project: [], group: [], bot: [], section: [] }
  document.body.innerHTML = ''
})
afterEach(() => vi.unstubAllGlobals())

const NOW = Math.floor(Date.now() / 1000)

const ana = makeBot({ id: 'ana', name: 'Ana', description: 'Cuida das finanças', created_at: 300, mascot: 'A1', color: '#b3dbf4' })
const caio = makeBot({ id: 'caio', name: 'Caio', description: 'Revisa código', created_at: 200 })
const nina = makeBot({ id: 'nina', name: 'Nina', description: null, created_at: 100, paused: true })

type Fetch = ReturnType<typeof routeFetch>

function bodyOf(call: unknown[]): unknown {
  const init = call[1] as RequestInit | undefined
  return init?.body ? JSON.parse(String(init.body)) : undefined
}
function callsTo(fetchMock: Fetch, method: string, url: string) {
  return fetchMock.mock.calls.filter((call) => call[0] === url && ((call[1] as RequestInit | undefined)?.method ?? 'GET') === method)
}

async function mountBots(options: {
  bots?: ReturnType<typeof makeBot>[]
  overview?: (Partial<BotOverview> & { botId: string })[]
  chats?: Record<string, ReturnType<typeof makeBotChat>[]>
  handlers?: Record<string, (init?: RequestInit) => Response | Promise<Response>>
  at?: string
} = {}) {
  const fetchMock = routeFetch({
    'GET /api/bots/ana/chats': () => jsonResponse([makeBotChat({ sessionId: 'ana-home', title: 'Home Chat' })]),
    ...options.handlers,
  })
  vi.stubGlobal('fetch', fetchMock)
  const store = useBotsStore()
  store.bots = options.bots ?? [ana, caio]
  store.overview = Object.fromEntries((options.overview ?? []).map((o) => [o.botId, makeBotOverview(o)]))
  store.chats = options.chats ?? {}
  store.loaded = true
  const router = createAppRouter(createMemoryHistory())
  await router.push(options.at ?? '/inicio')
  await router.isReady()
  const wrapper = mount(SidebarBots, { attachTo: document.body, global: { plugins: [pinia, router] } })
  await flushPromises()
  return { wrapper, router, store, fetchMock }
}

const rows = (w: ReturnType<typeof mount>) => w.findAll('[data-test="bot-row"]')
const names = (w: ReturnType<typeof mount>) => w.findAll('[data-test="bot-name"]').map((n) => n.text())
function menuItem(id: string): HTMLElement | null {
  return document.querySelector(`[data-test="bot-menu-item"][data-id="${id}"]`)
}
function menuIds(): string[] {
  return [...document.querySelectorAll('[data-test="bot-menu-item"]')].map((el) => el.getAttribute('data-id') ?? '')
}
async function openMenu(w: ReturnType<typeof mount>, index = 0) {
  await rows(w)[index]!.get('[data-test="bot-menu-button"]').trigger('click')
  await flushPromises()
}
async function choose(id: string) {
  menuItem(id)!.click()
  await flushPromises()
}

describe('seção Bots: estado vazio', () => {
  it('sem bots mostra o cartão com o convite, o botão e o Pular', async () => {
    const { wrapper } = await mountBots({ bots: [] })
    const card = wrapper.get('[data-test="bots-empty"]')
    expect(card.text()).toContain('Seu colega de IA')
    expect(card.get('[data-test="bots-empty-new"]').text()).toBe('Novo bot')
    expect(card.get('[data-test="bots-empty-skip"]').text()).toBe('Pular')
    expect(rows(wrapper)).toHaveLength(0)
  })

  it('"Novo bot" do cartão abre o diálogo', async () => {
    const { wrapper } = await mountBots({ bots: [] })
    await wrapper.get('[data-test="bots-empty-new"]').trigger('click')
    expect(useNewBotStore().isOpen).toBe(true)
  })

  it('"Pular" esconde o cartão, deixa só o cabeçalho e lembra da escolha', async () => {
    const first = await mountBots({ bots: [] })
    await first.wrapper.get('[data-test="bots-empty-skip"]').trigger('click')
    expect(first.wrapper.find('[data-test="bots-empty"]').exists()).toBe(false)
    expect(first.wrapper.get('[data-test="bots-title"]').text()).toBe('Bots')
    first.wrapper.unmount()
    const again = await mountBots({ bots: [] })
    expect(again.wrapper.find('[data-test="bots-empty"]').exists()).toBe(false)
    expect(again.wrapper.find('[data-test="bots-title"]').exists()).toBe(true)
  })

  it('o cartão não aparece enquanto os bots não foram lidos', async () => {
    const { wrapper, store } = await mountBots({ bots: [] })
    store.loaded = false
    await flushPromises()
    expect(wrapper.find('[data-test="bots-empty"]').exists()).toBe(false)
  })

  it('funciona com o localStorage quebrado', async () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('x') })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('x') })
    const { wrapper } = await mountBots({ bots: [] })
    await wrapper.get('[data-test="bots-empty-skip"]').trigger('click')
    expect(wrapper.find('[data-test="bots-empty"]').exists()).toBe(false)
    vi.restoreAllMocks()
  })
})

describe('seção Bots: linhas', () => {
  it('duplo clique no nome renomeia na linha', async () => {
    const { wrapper } = await mountBots()
    await rows(wrapper)[0]!.get('a').trigger('dblclick')
    expect(wrapper.find('[data-test="bot-rename-input"]').exists()).toBe(true)
  })

  it('cada linha traz o mascote, o nome, a hora da última atividade e a segunda linha', async () => {
    const { wrapper } = await mountBots({
      overview: [{ botId: 'ana', lastActivityAt: NOW - 5 * 60, needsYou: 2 }, { botId: 'caio' }],
    })
    const row = rows(wrapper)[0]!
    expect(row.get('[data-test="bot-name"]').text()).toBe('Ana')
    expect(row.get('[data-test="bot-avatar"]').attributes('style')).toContain('width: 32px')
    expect(row.get('[data-test="bot-time"]').text()).toBe('5 min')
    expect(row.get('[data-test="bot-second-line"]').text()).toBe('2 precisam de você')
    expect(rows(wrapper)[1]!.get('[data-test="bot-second-line"]').text()).toBe('Revisa código')
  })

  it('sem descrição e sem o que dizer, a linha não tem segunda linha', async () => {
    const { wrapper } = await mountBots({ bots: [makeBot({ id: 'x', name: 'Xis', description: null })] })
    expect(rows(wrapper)[0]!.find('[data-test="bot-second-line"]').exists()).toBe(false)
  })

  it('o selo segue a prioridade: precisa de você, respondendo, não lido, pausado', async () => {
    const { wrapper } = await mountBots({
      bots: [ana, caio, nina, makeBot({ id: 'dora', name: 'Dora', created_at: 50 })],
      overview: [
        { botId: 'ana', needsYou: 1, replying: true, unread: true },
        { botId: 'caio', replying: true, unread: true },
        { botId: 'nina', unread: true },
        { botId: 'dora' },
      ],
    })
    const badge = (id: string) => {
      const found = wrapper.get(`[data-bot-id="${id}"]`).find('[data-test="bot-badge"]')
      return found.exists() ? found.attributes('data-shape') : undefined
    }
    expect(badge('ana')).toBe('fermata')
    expect(badge('caio')).toBe('pendulum')
    expect(badge('nina')).toBe('dot')
    expect(badge('dora')).toBeUndefined()
    const paused = await mountBots({ bots: [nina] })
    expect(paused.wrapper.get('[data-test="bot-badge"]').attributes('data-shape')).toBe('bars')
  })

  it('o clique na linha leva à página do bot e a linha da página aberta fica ativa', async () => {
    const { wrapper, router } = await mountBots()
    const link = rows(wrapper)[0]!.get('a')
    expect(link.attributes('href')).toBe('/bots/ana')
    expect(link.attributes('aria-current')).toBeUndefined()
    await link.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/bots/ana')
    expect(rows(wrapper)[0]!.get('a').attributes('aria-current')).toBe('page')
    expect(rows(wrapper)[0]!.get('a').classes()).toContain('bg-card')
  })

  it('a ordem padrão é a manual: o mais novo primeiro', async () => {
    const { wrapper } = await mountBots({
      overview: [{ botId: 'ana', lastActivityAt: NOW - 10 }, { botId: 'caio', lastActivityAt: NOW - 1000, needsYou: 1 }],
    })
    expect(names(wrapper)).toEqual(['Ana', 'Caio'])
  })

  it('ordenando por atividade, quem precisa de você vem primeiro', async () => {
    localStorage.setItem('maestro:sidebar-bots', JSON.stringify({ sort: 'activity', hidePaused: false }))
    const { wrapper } = await mountBots({
      overview: [{ botId: 'ana', lastActivityAt: NOW - 10 }, { botId: 'caio', lastActivityAt: NOW - 1000, needsYou: 1 }],
    })
    expect(names(wrapper)).toEqual(['Caio', 'Ana'])
  })
})

describe('seção Bots: opções', () => {
  it('a ordem escolhida vale na hora e fica guardada', async () => {
    const first = await mountBots({ bots: [caio, ana] })
    await first.wrapper.get('[data-test="bots-options"]').trigger('click')
    await first.wrapper.get('[data-test="bots-sort-name"]').trigger('click')
    expect(names(first.wrapper)).toEqual(['Ana', 'Caio'])
    expect(JSON.parse(localStorage.getItem('maestro:sidebar-bots')!).sort).toBe('name')
    first.wrapper.unmount()
    const again = await mountBots({ bots: [caio, ana] })
    expect(names(again.wrapper)).toEqual(['Ana', 'Caio'])
    await again.wrapper.get('[data-test="bots-options"]').trigger('click')
    expect(again.wrapper.get('[data-test="bots-sort-name"]').attributes('aria-checked')).toBe('true')
  })

  it('"Ocultar pausados" tira os pausados, guarda a escolha e avisa quando sobra nada', async () => {
    const { wrapper } = await mountBots({ bots: [ana, nina] })
    expect(names(wrapper)).toContain('Nina')
    await wrapper.get('[data-test="bots-options"]').trigger('click')
    await wrapper.get('[data-test="bots-hide-paused"]').trigger('click')
    expect(names(wrapper)).toEqual(['Ana'])
    expect(JSON.parse(localStorage.getItem('maestro:sidebar-bots')!).hidePaused).toBe(true)
    expect(wrapper.get('[data-test="bots-options"]').attributes('aria-label')).toBe('Opções dos bots (1 filtro ativo)')
    localStorage.clear()
    const only = await mountBots({ bots: [nina] })
    await only.wrapper.get('[data-test="bots-options"]').trigger('click')
    await only.wrapper.get('[data-test="bots-hide-paused"]').trigger('click')
    expect(only.wrapper.text()).toContain('Todos os bots estão pausados e ocultos.')
  })

  it('o menu fecha com Esc e devolve o foco ao botão', async () => {
    const { wrapper } = await mountBots()
    const button = wrapper.get('[data-test="bots-options"]')
    await button.trigger('click')
    expect(wrapper.find('[data-test="bots-options-menu"]').exists()).toBe(true)
    await wrapper.get('[data-test="bots-options-menu"]').trigger('keydown', { key: 'Escape' })
    expect(wrapper.find('[data-test="bots-options-menu"]').exists()).toBe(false)
    expect(document.activeElement).toBe(button.element)
  })

  it('o "+" abre um menu só com "Novo bot", que abre o diálogo', async () => {
    const { wrapper } = await mountBots()
    const plus = wrapper.get('[data-test="bots-new-menu"]')
    expect(plus.attributes('aria-label')).toBe('Novo bot')
    await plus.trigger('click')
    const items = wrapper.findAll('[data-test="bots-new-item"]')
    expect(items.map((i) => i.text())).toEqual(['Novo bot'])
    await items[0]!.trigger('click')
    expect(useNewBotStore().isOpen).toBe(true)
    expect(wrapper.find('[data-test="bots-new-item"]').exists()).toBe(false)
  })
})

describe('seção Bots: busca', () => {
  async function search(w: ReturnType<typeof mount>, text: string) {
    if (!w.find('[data-test="bots-search-input"]').exists()) await w.get('[data-test="bots-search-toggle"]').trigger('click')
    await w.get('[data-test="bots-search-input"]').setValue(text)
  }

  it('o ícone abre o campo e a busca filtra por nome e por descrição', async () => {
    const { wrapper } = await mountBots()
    expect(wrapper.find('[data-test="bots-search-input"]').exists()).toBe(false)
    await search(wrapper, 'finan')
    expect(names(wrapper)).toEqual(['Ana'])
    await search(wrapper, 'cai')
    expect(names(wrapper)).toEqual(['Caio'])
  })

  it('sem resultado diz "Nenhum resultado"; "Limpar" volta a lista toda e o Esc fecha o campo', async () => {
    const { wrapper } = await mountBots()
    await search(wrapper, 'zzz')
    expect(wrapper.get('[data-test="bots-search-empty"]').text()).toBe('Nenhum resultado')
    await wrapper.get('[data-test="bots-search-clear"]').trigger('click')
    expect(names(wrapper)).toHaveLength(2)
    await wrapper.get('[data-test="bots-search-input"]').trigger('keydown', { key: 'Escape' })
    expect(wrapper.find('[data-test="bots-search-input"]').exists()).toBe(false)
  })

  it('com os pausados ocultos, conta os que casam e oferece mostrá-los', async () => {
    const { wrapper } = await mountBots({ bots: [ana, nina] })
    await wrapper.get('[data-test="bots-options"]').trigger('click')
    await wrapper.get('[data-test="bots-hide-paused"]').trigger('click')
    await search(wrapper, 'nin')
    expect(names(wrapper)).toEqual([])
    expect(wrapper.get('[data-test="bots-search-paused"]').text()).toContain('1 resultado pausado')
    await wrapper.get('[data-test="bots-search-show-paused"]').trigger('click')
    expect(names(wrapper)).toEqual(['Nina'])
  })

  it('anuncia a quantidade de resultados a quem usa leitor de tela', async () => {
    const { wrapper } = await mountBots()
    await search(wrapper, 'a')
    expect(wrapper.get('[data-test="bots-search-status"]').attributes('aria-live')).toBe('polite')
    expect(wrapper.get('[data-test="bots-search-status"]').text()).toContain('resultado')
  })
})

describe('seção Bots: dobrada', () => {
  it('o botão de dobrar guarda a escolha e mostra a faixa de rostos por urgência', async () => {
    const bots = [ana, caio, nina, makeBot({ id: 'dora', name: 'Dora', created_at: 50 })]
    const { wrapper } = await mountBots({
      bots,
      overview: [{ botId: 'dora', unread: true }, { botId: 'caio', replying: true }, { botId: 'ana', needsYou: 1 }],
    })
    const toggle = wrapper.get('[data-test="bots-toggle"]')
    expect(toggle.attributes('aria-expanded')).toBe('true')
    await toggle.trigger('click')
    expect(wrapper.get('[data-test="bots-toggle"]').attributes('aria-expanded')).toBe('false')
    expect(rows(wrapper)).toHaveLength(0)
    const faces = wrapper.findAll('[data-test="bots-strip-face"]')
    expect(faces.map((f) => f.attributes('data-bot-id'))).toEqual(['ana', 'caio', 'dora', 'nina'])
    expect(faces[0]!.get('[data-test="bot-avatar"]').attributes('style')).toContain('width: 20px')
    expect(faces[0]!.attributes('href')).toBe('/bots/ana')
    expect(JSON.parse(localStorage.getItem('maestro:sidebar-collapsed')!).section).toContain('bots')
  })

  it('a dica de cada rosto junta nome, estado e "Não lido"', async () => {
    const { wrapper } = await mountBots({
      bots: [ana, caio, nina, makeBot({ id: 'dora', name: 'Dora', created_at: 50 })],
      overview: [{ botId: 'ana', needsYou: 1, unread: true }, { botId: 'caio', working: 2 }],
    })
    await wrapper.get('[data-test="bots-toggle"]').trigger('click')
    const tip = (id: string) => wrapper.get(`[data-test="bots-strip-face"][data-bot-id="${id}"]`).attributes('title')
    expect(tip('ana')).toBe('Ana, Precisa de você, Não lido')
    expect(tip('caio')).toBe('Caio, Trabalhando')
    expect(tip('nina')).toBe('Nina, Pausado')
    expect(tip('dora')).toBe('Dora, Disponível')
  })

  it('mostra até 8 rostos e o resto vira "+N", que desdobra a seção', async () => {
    const many = Array.from({ length: 11 }, (_, i) => makeBot({ id: `b${i}`, name: `Bot ${i}`, created_at: i }))
    const { wrapper } = await mountBots({ bots: many })
    await wrapper.get('[data-test="bots-toggle"]').trigger('click')
    expect(wrapper.findAll('[data-test="bots-strip-face"]')).toHaveLength(8)
    const more = wrapper.get('[data-test="bots-strip-more"]')
    expect(more.text()).toBe('+3')
    await more.trigger('click')
    expect(rows(wrapper)).toHaveLength(11)
  })

  it('o botão de dobrar descreve o resumo para o leitor de tela', async () => {
    const { wrapper } = await mountBots({ overview: [{ botId: 'ana', needsYou: 1 }, { botId: 'caio', unread: true, working: 1 }] })
    expect(wrapper.get('[data-test="bots-toggle"]').attributes('aria-label')).toBe('Dobrar Bots, 2 bots, 1 precisa de você, 1 não lido, 1 trabalhando')
  })
})

describe('seção Bots: acessibilidade e foco', () => {
  it('o rótulo da seção usa o singular com um bot só', async () => {
    const { wrapper } = await mountBots({ bots: [ana], overview: [{ botId: 'ana', needsYou: 1, unread: true }] })
    expect(wrapper.get('[data-test="bots-toggle"]').attributes('aria-label')).toBe('Dobrar Bots, 1 bot, 1 precisa de você, 1 não lido, 0 trabalhando')
  })

  it('o mascote da linha é decorativo: o nome já está ao lado', async () => {
    const { wrapper } = await mountBots()
    expect(rows(wrapper)[0]!.get('img').attributes('alt')).toBe('')
    expect(rows(wrapper)[0]!.get('a').text()).not.toMatch(/Ana\s*Ana/)
    await wrapper.get('[data-test="bots-toggle"]').trigger('click')
    expect(wrapper.get('[data-test="bots-strip-face"] img').attributes('alt')).toBe('')
  })

  it('o diálogo Novo bot recebe o botão "+" como quem abriu, não o item do menu', async () => {
    const { wrapper } = await mountBots()
    const open = vi.spyOn(useNewBotStore(), 'open')
    const plus = wrapper.get('[data-test="bots-new-menu"]')
    await plus.trigger('click')
    await wrapper.get('[data-test="bots-new-item"]').trigger('click')
    expect(open).toHaveBeenCalledWith(plus.element)
  })
})

describe('seção Bots: desdobrada', () => {
  it('desdobrar um bot lê os chats e lista cada um, com os workers embaixo', async () => {
    const { wrapper, fetchMock } = await mountBots({
      handlers: {
        'GET /api/bots/ana/chats': () => jsonResponse([
          makeBotChat({ sessionId: 'ana-home', title: 'Home Chat', home: true, unread: true, lastActivityAt: NOW - 120, workers: [
            { dispatchId: 'd1', sessionId: 'w1', title: 'Conferir extratos', state: 'running' },
            { dispatchId: 'd2', sessionId: null, title: 'Ainda não começou', state: 'queued' },
          ] }),
          makeBotChat({ sessionId: 'ana-side', title: null, home: false, unread: false }),
          makeBotChat({ sessionId: 'ana-old', title: 'Velho', home: false, closed: true }),
        ]),
      },
    })
    expect(wrapper.findAll('[data-test="bot-chat"]')).toHaveLength(0)
    const toggle = rows(wrapper)[0]!.get('[data-test="bot-toggle"]')
    expect(toggle.attributes('aria-expanded')).toBe('false')
    expect(toggle.attributes('aria-label')).toBe('Desdobrar Ana')
    await toggle.trigger('click')
    await flushPromises()
    expect(callsTo(fetchMock, 'GET', '/api/bots/ana/chats')).toHaveLength(1)
    expect(wrapper.get('[data-bot-id="ana"] [data-test="bot-toggle"]').attributes('aria-label')).toBe('Dobrar Ana')
    const chats = wrapper.findAll('[data-test="bot-chat"]')
    expect(chats.map((c) => c.get('[data-test="bot-chat-title"]').text())).toEqual(['Conversa principal', 'Nova conversa'])
    expect(chats[0]!.attributes('href')).toBe('/bots/ana?chat=ana-home')
    expect(chats[0]!.text()).toContain('Não lido')
    const workers = wrapper.findAll('[data-test="bot-worker"]')
    expect(workers.map((w) => w.text())).toEqual(['Conferir extratos', 'Ainda não começou'])
    expect(workers[0]!.attributes('href')).toBe('/sessions/w1')
    expect(workers[1]!.element.tagName).not.toBe('A')
  })

  it('o desdobrado fica guardado e os chats vêm ao abrir a página', async () => {
    setBotUnfolded('ana', true)
    const { wrapper, fetchMock } = await mountBots({
      handlers: { 'GET /api/bots/ana/chats': () => jsonResponse([makeBotChat({ sessionId: 'ana-home', title: 'Home Chat' })]) },
    })
    expect(callsTo(fetchMock, 'GET', '/api/bots/ana/chats')).toHaveLength(1)
    expect(wrapper.findAll('[data-test="bot-chat"]')).toHaveLength(1)
  })

  it('o chat aberto na página fica ativo', async () => {
    setBotUnfolded('ana', true)
    const { wrapper } = await mountBots({
      at: '/bots/ana?chat=ana-side',
      chats: { ana: [makeBotChat({ sessionId: 'ana-home' }), makeBotChat({ sessionId: 'ana-side', home: false, title: 'Lateral' })] },
    })
    const chats = wrapper.findAll('[data-test="bot-chat"]')
    expect(chats[0]!.attributes('aria-current')).toBeUndefined()
    expect(chats[1]!.attributes('aria-current')).toBe('page')
  })

  it('mostra poucos chats e deixa "Mostrar N mais antigos" para o resto', async () => {
    setBotUnfolded('ana', true)
    const chats = Array.from({ length: 8 }, (_, i) => makeBotChat({ sessionId: `c${i}`, title: `Chat ${i}`, home: i === 0 }))
    const { wrapper } = await mountBots({ chats: { ana: chats } })
    expect(wrapper.findAll('[data-test="bot-chat"]')).toHaveLength(5)
    const older = wrapper.get('[data-test="bot-older"]')
    expect(older.text()).toBe('Mostrar 3 mais antigos')
    await older.trigger('click')
    expect(wrapper.findAll('[data-test="bot-chat"]')).toHaveLength(8)
    expect(wrapper.get('[data-test="bot-older"]').text()).toBe('Ocultar antigos')
  })
})

describe('seção Bots: menu de contexto', () => {
  it('o botão direito e o "⋯" abrem o mesmo menu', async () => {
    const { wrapper } = await mountBots()
    await rows(wrapper)[0]!.trigger('contextmenu', { clientX: 20, clientY: 30 })
    await flushPromises()
    expect(menuIds()).toEqual(['rename', 'settings', 'pause', 'copy-path', 'mark-unread', 'mute', 'delete'])
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await flushPromises()
    expect(menuIds()).toEqual([])
    await openMenu(wrapper)
    expect(menuIds()).toHaveLength(7)
  })

  it('os rótulos seguem o estado do bot: retomar, marcar como lido, reativar', async () => {
    const { wrapper } = await mountBots({
      bots: [makeBot({ id: 'ana', name: 'Ana', paused: true, notifications: { needsPermission: true, taskComplete: true, couldNotFinish: true, muted: true } })],
      overview: [{ botId: 'ana', unread: true }],
    })
    await openMenu(wrapper)
    expect(menuIds()).toEqual(['rename', 'settings', 'resume', 'copy-path', 'mark-read', 'unmute', 'delete'])
    expect(menuItem('resume')!.textContent).toBe('Retomar bot')
    expect(menuItem('mark-read')!.textContent).toBe('Marcar como lido')
    expect(menuItem('unmute')!.textContent).toBe('Reativar notificações')
  })

  it('"Configurações do bot…" abre o painel de configurações', async () => {
    const { wrapper, router } = await mountBots()
    await openMenu(wrapper)
    await choose('settings')
    expect(router.currentRoute.value.name).toBe('bot')
    expect(router.currentRoute.value.params.id).toBe('ana')
    expect(router.currentRoute.value.query.panel).toBe('settings')
  })

  it('"Pausar bot" e "Retomar bot" chamam a rota certa', async () => {
    const { wrapper, fetchMock } = await mountBots({
      handlers: {
        'POST /api/bots/ana/pause': () => jsonResponse({ ...ana, paused: true }),
        'POST /api/bots/ana/resume': () => jsonResponse(ana),
      },
    })
    await openMenu(wrapper)
    await choose('pause')
    expect(callsTo(fetchMock, 'POST', '/api/bots/ana/pause')).toHaveLength(1)
    wrapper.unmount()
    const paused = await mountBots({
      bots: [{ ...ana, paused: true }],
      handlers: { 'POST /api/bots/ana/resume': () => jsonResponse(ana) },
    })
    await openMenu(paused.wrapper)
    await choose('resume')
    expect(callsTo(paused.fetchMock, 'POST', '/api/bots/ana/resume')).toHaveLength(1)
  })

  it('"Copiar caminho" copia a pasta do bot e avisa', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } })
    const { wrapper } = await mountBots()
    await openMenu(wrapper)
    await choose('copy-path')
    expect(writeText).toHaveBeenCalledWith(ana.home)
    expect(wrapper.get('[data-test="bots-notice"]').text()).toBe('Caminho copiado')
  })

  it('"Marcar como lido" marca como vistos os chats não lidos do bot', async () => {
    const { wrapper, fetchMock } = await mountBots({
      overview: [{ botId: 'ana', unread: true }],
      handlers: {
        'GET /api/bots/ana/chats': () => jsonResponse([
          makeBotChat({ sessionId: 'a1', unread: true }),
          makeBotChat({ sessionId: 'a2', unread: false, home: false }),
          makeBotChat({ sessionId: 'a3', unread: true, home: false }),
        ]),
        'POST /api/sessions/seen': () => jsonResponse({ updated: 2 }),
      },
    })
    await openMenu(wrapper)
    await choose('mark-read')
    const calls = callsTo(fetchMock, 'POST', '/api/sessions/seen')
    expect(calls).toHaveLength(1)
    expect(bodyOf(calls[0]!)).toEqual({ session_ids: ['a1', 'a3'] })
  })

  it('"Marcar como não lido" chama a rota do bot', async () => {
    const { wrapper, fetchMock } = await mountBots({
      handlers: { 'POST /api/bots/ana/unread': () => jsonResponse({ id: 'chat:home1', session_id: 'home1', unread: true }) },
    })
    await openMenu(wrapper)
    await choose('mark-unread')
    expect(callsTo(fetchMock, 'POST', '/api/bots/ana/unread')).toHaveLength(1)
  })

  it('"Silenciar" e "Reativar" mudam só o muted das notificações', async () => {
    const { wrapper, fetchMock } = await mountBots({ handlers: { 'PATCH /api/bots/ana': () => jsonResponse(ana) } })
    await openMenu(wrapper)
    await choose('mute')
    expect(bodyOf(callsTo(fetchMock, 'PATCH', '/api/bots/ana')[0]!)).toEqual({
      notifications: { needsPermission: true, taskComplete: true, couldNotFinish: true, muted: true },
    })
  })

  it('"Apagar bot" pede confirmação e só apaga depois do ok', async () => {
    const { wrapper, fetchMock } = await mountBots({ handlers: { 'DELETE /api/bots/ana': () => new Response(null, { status: 204 }) } })
    await openMenu(wrapper)
    await choose('delete')
    const dialog = document.querySelector('[role="dialog"]')!
    expect(dialog.textContent).toContain('Apagar Ana?')
    expect(dialog.textContent).toContain(`A pasta continua em ${ana.home}, com a alma e a memória.`)
    expect(callsTo(fetchMock, 'DELETE', '/api/bots/ana')).toHaveLength(0)
    ;(document.querySelector('[data-test="confirm-cancel"]') as HTMLElement).click()
    await flushPromises()
    expect(callsTo(fetchMock, 'DELETE', '/api/bots/ana')).toHaveLength(0)
    await openMenu(wrapper)
    await choose('delete')
    expect(document.querySelector('[data-test="confirm-ok"]')!.textContent).toBe('Apagar bot')
    ;(document.querySelector('[data-test="confirm-ok"]') as HTMLElement).click()
    await flushPromises()
    expect(callsTo(fetchMock, 'DELETE', '/api/bots/ana')).toHaveLength(1)
    expect(wrapper.find('[data-test="confirm-ok"]').exists()).toBe(false)
  })

  it('apagar o bot da página aberta leva a /inicio; apagar outro deixa onde está', async () => {
    const open = await mountBots({ at: '/bots/ana', handlers: { 'DELETE /api/bots/ana': () => new Response(null, { status: 204 }) } })
    await openMenu(open.wrapper)
    await choose('delete')
    ;(document.querySelector('[data-test="confirm-ok"]') as HTMLElement).click()
    await flushPromises()
    expect(open.router.currentRoute.value.fullPath).toBe('/inicio')
    open.wrapper.unmount()
    const other = await mountBots({ at: '/bots/caio', handlers: { 'DELETE /api/bots/ana': () => new Response(null, { status: 204 }) } })
    await openMenu(other.wrapper)
    await choose('delete')
    ;(document.querySelector('[data-test="confirm-ok"]') as HTMLElement).click()
    await flushPromises()
    expect(other.router.currentRoute.value.fullPath).toBe('/bots/caio')
  })

  it('uma recusa do backend aparece como aviso e não derruba a seção', async () => {
    const { wrapper } = await mountBots({
      handlers: { 'POST /api/bots/ana/pause': () => jsonResponse({ detail: { code: 'bots_disabled', message: 'Os bots estão desligados.' } }, 409) },
    })
    await openMenu(wrapper)
    await choose('pause')
    expect(wrapper.get('[data-test="bots-error"]').text()).toContain('Os bots estão desligados.')
    expect(rows(wrapper)).toHaveLength(2)
  })
})

describe('seção Bots: renomear', () => {
  it('"Renomear" troca o nome por um campo, Enter grava', async () => {
    const { wrapper, fetchMock } = await mountBots({ handlers: { 'PATCH /api/bots/ana': () => jsonResponse({ ...ana, name: 'Ana Lima' }) } })
    await openMenu(wrapper)
    await choose('rename')
    const input = wrapper.get('[data-test="bot-rename-input"]')
    expect((input.element as HTMLInputElement).value).toBe('Ana')
    expect(input.attributes('aria-label')).toBe('Novo nome de Ana')
    expect(document.activeElement).toBe(input.element)
    await input.setValue('Ana Lima')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(bodyOf(callsTo(fetchMock, 'PATCH', '/api/bots/ana')[0]!)).toEqual({ name: 'Ana Lima' })
    expect(wrapper.find('[data-test="bot-rename-input"]').exists()).toBe(false)
  })

  it('Esc cancela sem gravar', async () => {
    const { wrapper, fetchMock } = await mountBots()
    await openMenu(wrapper)
    await choose('rename')
    const input = wrapper.get('[data-test="bot-rename-input"]')
    await input.setValue('Outro')
    await input.trigger('keydown', { key: 'Escape' })
    await flushPromises()
    expect(wrapper.find('[data-test="bot-rename-input"]').exists()).toBe(false)
    expect(names(wrapper)).toContain('Ana')
    expect(callsTo(fetchMock, 'PATCH', '/api/bots/ana')).toHaveLength(0)
  })

  it('nome igual ou vazio não grava', async () => {
    const { wrapper, fetchMock } = await mountBots()
    await openMenu(wrapper)
    await choose('rename')
    await wrapper.get('[data-test="bot-rename-input"]').trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(callsTo(fetchMock, 'PATCH', '/api/bots/ana')).toHaveLength(0)
    expect(wrapper.find('[data-test="bot-rename-input"]').exists()).toBe(false)
  })

  it('nome repetido mostra a recusa e mantém o campo aberto', async () => {
    const { wrapper } = await mountBots({
      handlers: { 'PATCH /api/bots/ana': () => jsonResponse({ detail: { code: 'invalid_argument', message: 'Já existe outro bot com esse nome.' } }, 400) },
    })
    await openMenu(wrapper)
    await choose('rename')
    const input = wrapper.get('[data-test="bot-rename-input"]')
    await input.setValue('Caio')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(wrapper.get('[data-test="bots-error"]').text()).toContain('Já existe outro bot com esse nome.')
    expect(wrapper.find('[data-test="bot-rename-input"]').exists()).toBe(true)
  })
})

describe('seção Bots: o que o bot iniciou', () => {
  const byAna = { id: 'ana', name: 'Ana', mascot: 'A1', color: '#b3dbf4' }
  const worker = (overrides: Partial<Session> = {}) =>
    makeSession({ session_id: 'w1', title: 'Conferir extratos', display_state: 'running', acting_for_bot: byAna, ...overrides })
  const home = (workers: { dispatchId: string; sessionId: string | null; title: string; state: string }[] = []) =>
    ({ ana: [makeBotChat({ sessionId: 'ana-home', title: 'Home Chat', home: true, workers })] })
  const listed = { dispatchId: 'd1', sessionId: 'w1', title: 'Conferir extratos', state: 'working' }
  const workers = (w: ReturnType<typeof mount>) => w.findAll('[data-test="bot-worker"]')

  it('o worker mostra o estado da conversa e fica marcado quando está aberto', async () => {
    useSessionsStore().setForProject(1, [worker()])
    setBotUnfolded('ana', true)
    const { wrapper } = await mountBots({ chats: home([listed]), at: '/sessions/w1' })
    expect(workers(wrapper)).toHaveLength(1)
    const row = workers(wrapper)[0]!
    expect(row.get('[data-test="row-title"]').text()).toBe('Conferir extratos')
    expect(row.get('[data-test="row-status"]').text()).toBe('Rodando')
    expect(row.attributes('href')).toBe('/sessions/w1')
    expect(row.attributes('aria-current')).toBe('page')
  })

  it('o worker aberto que nenhum chat da lista mostra aparece no fim; os encerrados e os de outro bot não', async () => {
    useSessionsStore().setForProject(1, [
      worker({ session_id: 'w2', title: 'Mantido aberto', display_state: 'waiting' }),
      worker({ session_id: 'w3', title: 'Encerrado', display_state: 'finished' }),
      worker({ session_id: 'w4', title: 'Do Caio', acting_for_bot: { ...byAna, id: 'caio', name: 'Caio' } }),
      makeSession({ session_id: 'm1', title: 'Da pessoa', display_state: 'running' }),
    ])
    setBotUnfolded('ana', true)
    const { wrapper } = await mountBots({ chats: home() })
    expect(workers(wrapper).map((r) => r.get('[data-test="row-title"]').text())).toEqual(['Mantido aberto'])
  })

  it('com o bot dobrado, só aparece o worker que precisa de você', async () => {
    useSessionsStore().setForProject(1, [
      worker(),
      worker({ session_id: 'w2', title: 'Pede permissão', display_state: 'waiting', pending_kind: 'tool', orchestration_role: 'worker' }),
    ])
    const { wrapper } = await mountBots({ chats: home([listed]) })
    expect(workers(wrapper).map((r) => r.get('[data-test="row-title"]').text())).toEqual(['Pede permissão'])
    expect(wrapper.findAll('[data-test="bot-chat"]')).toHaveLength(0)
  })
  it('com o bot dobrado, a ronda que pede algo aparece e abre na página do bot; a que só tem novidade não', async () => {
    const run = { automation_id: 'a1', run_id: 'run1', run_number: 2 }
    const bot = { ...byAna, home: false }
    useSessionsStore().setForProject(90, [
      makeSession({ session_id: 'r1', title: 'Ronda com pergunta', project_id: 90, bot, automation_run: run, pending_kind: 'question', state: 'awaiting_decision' }),
      makeSession({ session_id: 'r2', title: 'Ronda lida depois', project_id: 90, bot, automation_run: run, unread: true }),
    ])
    const { wrapper } = await mountBots({ chats: home() })
    const rounds = wrapper.findAll('[data-test="bot-round"]')
    expect(rounds.map((r) => r.get('[data-test="row-title"]').text())).toEqual(['Ronda com pergunta'])
    expect(rounds[0]!.attributes('href')).toBe('/bots/ana?chat=r1')
  })
})
