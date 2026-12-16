import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import type { WsEvent } from '../../../../types/events'

vi.mock('../../../../api/socket', () => ({
  useEventSocket: () => ({ onSession: (_id: string, _handler: (event: WsEvent) => void) => () => {}, onReconnect: () => () => {} }),
}))

import BotSuggestions from '../BotSuggestions.vue'
import { createAppRouter } from '../../../../router'
import { loadDraftText, resetComposerDrafts } from '../../../../conversation/composerDrafts'
import { clockNow, useMinuteClock } from '../../../../minuteClock'
import { useBotRoutinesStore } from '../../../../stores/botRoutines'
import { useNoticeStore } from '../../../../stores/notice'
import { jsonResponse, makeBot, makeSnapshot, makeSuggestion, makeUpNext, routeFetch } from '../../../../test/factories'
import type { Bot } from '../../../../types/api'
import type { Suggestion, UpNext } from '../../../../types/botRoutines'

enableAutoUnmount(afterEach)

const SEEN = 1_790_000_000_000
const bot = makeBot({ id: 'b1', name: 'Ana', chat_session_id: 'home1' })

let pinia: Pinia
let calls: string[]
let startAsk: string
let lookRefuses: boolean
/** What the backend answers when the panel reads the Suggestions again. */
let reading: UpNext | null

function sg(id: string, overrides: Partial<Suggestion> = {}): Suggestion {
  return makeSuggestion({ id, title: `Sugestão ${id}`, why: `Porque ${id}.`, ask: `Faça ${id}.`, createdAt: SEEN - 1000, ...overrides })
}

function threeWithOneNew(): UpNext {
  return makeUpNext({ seenAt: SEEN }, [sg('1'), sg('2'), sg('3', { createdAt: SEEN + 1000 })])
}

async function mountPanel(up: UpNext | null | undefined, options: { bot?: Bot; path?: string; folded?: boolean } = {}) {
  const store = useBotRoutinesStore(pinia)
  reading = up ?? null
  if (up !== undefined) store.upNext = { b1: up }
  if (options.folded) localStorage.setItem('maestro.bot-suggestions-fold.b1', '1')
  const router = createAppRouter(createMemoryHistory())
  await router.push(options.path ?? '/bots/b1')
  await router.isReady()
  const wrapper = mount(BotSuggestions, { props: { bot: options.bot ?? bot }, attachTo: document.body, global: { plugins: [pinia, router] } })
  await flushPromises()
  return { wrapper, router, store }
}

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  localStorage.clear()
  resetComposerDrafts()
  document.body.innerHTML = ''
  calls = []
  startAsk = 'Responda o PR 12.'
  lookRefuses = false
  clockNow.value = new Date(2026, 11, 16, 10, 0, 0).getTime()
  useMinuteClock()
  vi.stubGlobal('fetch', routeFetch({
    'POST /api/bots/b1/up-next/seen': () => { calls.push('seen'); return jsonResponse({}) },
    'POST /api/bots/b1/suggestions/1/start': () => { calls.push('start 1'); return jsonResponse({ ask: startAsk }) },
    'POST /api/bots/b1/suggestions/2/dismiss': () => { calls.push('dismiss 2'); return jsonResponse({}) },
    'POST /api/bots/b1/look-around/now': () => {
      calls.push('look')
      return lookRefuses ? jsonResponse({ detail: { code: 'paused', message: 'O bot está pausado.' } }, 409) : jsonResponse({})
    },
    'GET /api/bots/b1/up-next': () => jsonResponse(reading),
    'GET /api/bots/b1/tidy-up': () => jsonResponse({ tidyUp: { setting: { on: true, every: 'night' }, last: null, running: false, turnedOff: null, error: null } }),
    'GET /api/sessions/run1': () => jsonResponse(makeSnapshot({ session_id: 'run1', state: 'running' })),
  }))
})
afterEach(() => vi.unstubAllGlobals())

const section = (wrapper: ReturnType<typeof mount>) => wrapper.find('[data-test="bot-suggestions"]')

describe('Sugestões: quando aparece', () => {
  it('some com o up-next nulo (Look around desligado)', async () => {
    const { wrapper } = await mountPanel(null)
    expect(section(wrapper).exists()).toBe(false)
  })

  it('some enquanto o up-next não foi lido', async () => {
    const { wrapper } = await mountPanel(undefined)
    expect(section(wrapper).exists()).toBe(false)
  })

  it('some sem sugestões e sem look rodando, e não tem texto de vazio', async () => {
    const { wrapper } = await mountPanel(makeUpNext())
    expect(section(wrapper).exists()).toBe(false)
    expect(wrapper.text()).toBe('')
  })

  it('aparece sem sugestões enquanto o look roda', async () => {
    const { wrapper } = await mountPanel(makeUpNext({ running: true, runSessionId: 'run1' }))
    expect(section(wrapper).exists()).toBe(true)
    expect(wrapper.find('[data-test="suggestion-row"]').exists()).toBe(false)
  })

  it('aparece com sugestões e lista cada uma', async () => {
    const { wrapper } = await mountPanel(threeWithOneNew())
    expect(wrapper.get('[data-test="suggestions-title"]').text()).toBe('Sugestões')
    expect(wrapper.findAll('[data-test="suggestion-row"]')).toHaveLength(3)
  })
})

describe('Sugestões: dobrar', () => {
  it('dobrada mostra o total e as novas: 3 · 1 nova', async () => {
    const { wrapper } = await mountPanel(threeWithOneNew(), { folded: true })
    expect(wrapper.get('[data-test="suggestions-summary"]').text()).toBe('3 · 1 nova')
    expect(wrapper.find('[data-test="suggestion-row"]').exists()).toBe(false)
  })

  it('várias novas: 3 · 2 novas; nenhuma nova: só o total', async () => {
    const two = makeUpNext({ seenAt: SEEN }, [sg('1'), sg('2', { createdAt: SEEN + 1 }), sg('3', { createdAt: SEEN + 2 })])
    const first = await mountPanel(two, { folded: true })
    expect(first.wrapper.get('[data-test="suggestions-summary"]').text()).toBe('3 · 2 novas')
    first.wrapper.unmount()
    const none = await mountPanel(makeUpNext({ seenAt: SEEN }, [sg('1'), sg('2'), sg('3')]), { folded: true })
    expect(none.wrapper.get('[data-test="suggestions-summary"]').text()).toBe('3')
  })

  it('o botão do título troca de rótulo e lembra a escolha por bot', async () => {
    const { wrapper } = await mountPanel(threeWithOneNew())
    const toggle = wrapper.get('[data-test="suggestions-toggle"]')
    expect(toggle.attributes('aria-label')).toBe('Recolher Sugestões')
    expect(toggle.attributes('aria-expanded')).toBe('true')
    await toggle.trigger('click')
    expect(toggle.attributes('aria-label')).toBe('Expandir Sugestões')
    expect(toggle.attributes('aria-expanded')).toBe('false')
    expect(localStorage.getItem('maestro.bot-suggestions-fold.b1')).toBe('1')
    await toggle.trigger('click')
    expect(localStorage.getItem('maestro.bot-suggestions-fold.b1')).toBeNull()
  })
})

describe('Sugestões: Olhar agora', () => {
  it('parado mostra o rótulo e, no title, quando olhou pela última vez', async () => {
    const at = new Date(2026, 11, 16, 8, 30, 0).getTime()
    const { wrapper } = await mountPanel(makeUpNext({ lastLookedAt: at }, [sg('1')]))
    const button = wrapper.get('[data-test="suggestions-look"]')
    expect(button.text()).toBe('Olhar agora')
    expect(button.attributes('title')).toBe('Olhar agora · Olhou 08:30')
    expect(button.attributes('disabled')).toBeUndefined()
  })

  it('olhando sem a conversa do look ainda, o title é só "Olhando…" (sem "Olhar agora · Olhou")', async () => {
    const at = new Date(2026, 11, 16, 8, 30, 0).getTime()
    const { wrapper } = await mountPanel(makeUpNext({ running: true, lastLookedAt: at }, [sg('1')]))
    const button = wrapper.get('[data-test="suggestions-look"]')
    expect(button.text()).toBe('Olhando…')
    expect(button.attributes('title')).toBe('Olhando…')
  })

  it('sem horário do último look o title é só o rótulo', async () => {
    const { wrapper } = await mountPanel(makeUpNext({}, [sg('1')]))
    expect(wrapper.get('[data-test="suggestions-look"]').attributes('title')).toBe('Olhar agora')
  })

  it('com o bot pausado fica desabilitado', async () => {
    const { wrapper } = await mountPanel(makeUpNext({}, [sg('1')]), { bot: makeBot({ id: 'b1', paused: true }) })
    expect(wrapper.get('[data-test="suggestions-look"]').attributes('disabled')).toBeDefined()
  })

  it('o clique pede o look e, durante o pedido, mostra Olhando… desabilitado', async () => {
    let release = () => {}
    vi.stubGlobal('fetch', routeFetch({
      'POST /api/bots/b1/look-around/now': () => { calls.push('look'); return new Promise<Response>((done) => { release = () => done(jsonResponse({})) }) as never },
      'GET /api/bots/b1/up-next': () => jsonResponse(makeUpNext({ running: true, runSessionId: 'run1' }, [sg('1')])),
      'GET /api/bots/b1/tidy-up': () => jsonResponse({ tidyUp: { setting: { on: true, every: 'night' }, last: null, running: false, turnedOff: null, error: null } }),
    }))
    const { wrapper } = await mountPanel(makeUpNext({}, [sg('1')]))
    await wrapper.get('[data-test="suggestions-look"]').trigger('click')
    await flushPromises()
    const during = wrapper.get('[data-test="suggestions-look"]')
    expect(calls).toEqual(['look'])
    expect(during.text()).toBe('Olhando…')
    expect(during.attributes('disabled')).toBeDefined()
    release()
    await flushPromises()
  })

  it('uma recusa do backend vai para o aviso global com a mensagem dele', async () => {
    lookRefuses = true
    const { wrapper } = await mountPanel(makeUpNext({}, [sg('1')]))
    await wrapper.get('[data-test="suggestions-look"]').trigger('click')
    await flushPromises()
    expect(useNoticeStore(pinia).message).toBe('O bot está pausado.')
    expect(wrapper.get('[data-test="suggestions-look"]').text()).toBe('Olhar agora')
  })

  it('olhando com a conversa do look, o botão abre e fecha os passos', async () => {
    const { wrapper } = await mountPanel(makeUpNext({ running: true, runSessionId: 'run1' }, [sg('1')]))
    const button = wrapper.get('[data-test="suggestions-look"]')
    expect(button.text()).toBe('Olhando…')
    expect(button.attributes('disabled')).toBeUndefined()
    expect(button.attributes('aria-label')).toBe('Mostrar os passos do Look around')
    expect(wrapper.find('[data-test="look-steps"]').exists()).toBe(false)
    await button.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="look-steps"]').exists()).toBe(true)
    expect(wrapper.get('[data-test="suggestions-look"]').attributes('aria-label')).toBe('Esconder os passos do Look around')
    await wrapper.get('[data-test="suggestions-look"]').trigger('click')
    expect(wrapper.find('[data-test="look-steps"]').exists()).toBe(false)
  })

  it('os passos somem quando o look termina', async () => {
    const { wrapper, store } = await mountPanel(makeUpNext({ running: true, runSessionId: 'run1' }, [sg('1')]))
    await wrapper.get('[data-test="suggestions-look"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="look-steps"]').exists()).toBe(true)
    store.upNext = { b1: makeUpNext({ running: false }, [sg('1')]) }
    await flushPromises()
    expect(wrapper.find('[data-test="look-steps"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="suggestions-look"]').text()).toBe('Olhar agora')
  })
})

describe('Sugestões: a linha', () => {
  it('com link do GitHub: ícone, título, aba nova e rótulo do link', async () => {
    const { wrapper } = await mountPanel(makeUpNext({ seenAt: SEEN }, [
      sg('1', { link: 'https://github.com/acme/loja/pull/12', source: 'github' }),
    ]))
    const row = wrapper.get('[data-test="suggestion-row"]')
    expect(row.find('[data-test="suggestion-github"]').exists()).toBe(true)
    expect(row.get('[data-test="suggestion-title"]').text()).toBe('Sugestão 1')
    const link = row.get('a')
    expect(link.attributes('href')).toBe('https://github.com/acme/loja/pull/12')
    expect(link.attributes('target')).toBe('_blank')
    expect(link.attributes('rel')).toBe('noopener noreferrer')
    expect(link.attributes('title')).toContain('Porque 1.')
    expect(link.attributes('title')).toContain('loja#12')
    const described = document.getElementById(link.attributes('aria-describedby')!)
    expect(described?.textContent).toContain('Porque 1.')
    expect(described?.textContent).toContain('loja#12')
  })

  it('sem link não há âncora; sem origem do GitHub há um espaço do mesmo tamanho', async () => {
    const { wrapper } = await mountPanel(makeUpNext({ seenAt: SEEN }, [sg('1')]))
    const row = wrapper.get('[data-test="suggestion-row"]')
    expect(row.find('a').exists()).toBe(false)
    expect(row.find('[data-test="suggestion-github"]').exists()).toBe(false)
    expect(row.find('[data-test="suggestion-source-gap"]').exists()).toBe(true)
  })

  it('um link que não é http não vira âncora', async () => {
    const { wrapper } = await mountPanel(makeUpNext({ seenAt: SEEN }, [sg('1', { link: 'javascript:alert(1)' })]))
    expect(wrapper.find('[data-test="suggestion-row"] a').exists()).toBe(false)
  })

  it('o ponto só aparece nas mais novas que o seenAt, com texto para leitor de tela', async () => {
    const { wrapper } = await mountPanel(threeWithOneNew())
    const rows = wrapper.findAll('[data-test="suggestion-row"]')
    expect(rows.map((row) => row.find('[data-test="suggestion-unseen"]').exists())).toEqual([false, false, true])
    expect(rows[2]!.get('[data-test="suggestion-unseen"]').text()).toBe('Nova')
  })

  it('os botões têm os rótulos com o título', async () => {
    const { wrapper } = await mountPanel(makeUpNext({ seenAt: SEEN }, [sg('1')]))
    const start = wrapper.get('[data-test="suggestion-start"]')
    const dismiss = wrapper.get('[data-test="suggestion-dismiss"]')
    expect(start.text()).toBe('Começar')
    expect(start.attributes('aria-label')).toBe('Começar “Sugestão 1”')
    expect(dismiss.attributes('aria-label')).toBe('Dispensar “Sugestão 1”')
    expect(dismiss.attributes('title')).toBe('Dispensar')
  })
})

describe('Sugestões: ações', () => {
  it('Começar põe o texto no rascunho do Home Chat e não envia', async () => {
    const { wrapper, router } = await mountPanel(makeUpNext({ seenAt: SEEN }, [sg('1'), sg('2')]))
    await wrapper.findAll('[data-test="suggestion-start"]')[0]!.trigger('click')
    await flushPromises()
    expect(calls).toContain('start 1')
    expect(loadDraftText('home1')).toBe('Responda o PR 12.')
    expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes('/api/sessions/home1'))).toBe(false)
    expect(router.currentRoute.value.name).toBe('bot')
    expect(wrapper.findAll('[data-test="suggestion-row"]')).toHaveLength(1)
  })

  it('Começar de uma sugestão que saiu da lista não deixa rascunho', async () => {
    vi.stubGlobal('fetch', routeFetch({
      'POST /api/bots/b1/suggestions/1/start': () => jsonResponse({ detail: { code: 'gone', message: 'Essa sugestão não está mais na lista.' } }, 404),
      'GET /api/bots/b1/up-next': () => jsonResponse(makeUpNext({ seenAt: SEEN }, [])),
      'GET /api/bots/b1/tidy-up': () => jsonResponse({ tidyUp: { setting: { on: true, every: 'night' }, last: null, running: false, turnedOff: null, error: null } }),
    }))
    const { wrapper } = await mountPanel(makeUpNext({ seenAt: SEEN }, [sg('1')]))
    await wrapper.get('[data-test="suggestion-start"]').trigger('click')
    await flushPromises()
    expect(loadDraftText('home1')).toBe('')
    expect(useNoticeStore(pinia).message).toBe('Essa sugestão não está mais na lista.')
  })

  it('Dispensar chama o backend e a linha sai', async () => {
    const { wrapper } = await mountPanel(makeUpNext({ seenAt: SEEN }, [sg('1'), sg('2')]))
    await wrapper.findAll('[data-test="suggestion-dismiss"]')[1]!.trigger('click')
    await flushPromises()
    expect(calls).toContain('dismiss 2')
    expect(wrapper.findAll('[data-test="suggestion-title"]').map((node) => node.text())).toEqual(['Sugestão 1'])
  })

  it('os botões da linha ficam desabilitados durante o pedido', async () => {
    let release = () => {}
    vi.stubGlobal('fetch', routeFetch({
      'POST /api/bots/b1/suggestions/1/dismiss': () => new Promise<Response>((done) => { release = () => done(jsonResponse({})) }) as never,
    }))
    const { wrapper } = await mountPanel(makeUpNext({ seenAt: SEEN }, [sg('1')]))
    await wrapper.get('[data-test="suggestion-dismiss"]').trigger('click')
    expect(wrapper.get('[data-test="suggestion-dismiss"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-test="suggestion-start"]').attributes('disabled')).toBeDefined()
    release()
    await flushPromises()
    expect(wrapper.find('[data-test="suggestion-row"]').exists()).toBe(false)
  })
})

describe('Sugestões: marcar como vistas', () => {
  it('com a seção aberta e alguma nova, marca uma vez só', async () => {
    const { wrapper, store } = await mountPanel(threeWithOneNew())
    expect(calls.filter((call) => call === 'seen')).toHaveLength(1)
    // A new reading with the same news does not mark again, and the dot stays until the panel is closed.
    store.upNext = { b1: threeWithOneNew() }
    await flushPromises()
    expect(calls.filter((call) => call === 'seen')).toHaveLength(1)
    expect(wrapper.findAll('[data-test="suggestion-unseen"]')).toHaveLength(1)
  })

  it('uma sugestão nova que chega com a seção aberta também é marcada (um segundo seen)', async () => {
    const { wrapper, store } = await mountPanel(threeWithOneNew())
    expect(calls.filter((call) => call === 'seen')).toHaveLength(1)
    const arrived = makeUpNext({ seenAt: SEEN + 5000 }, [sg('1'), sg('2'), sg('3', { createdAt: SEEN + 1000 }), sg('4', { createdAt: SEEN + 9000 })])
    reading = arrived
    store.upNext = { b1: arrived }
    await flushPromises()
    expect(calls.filter((call) => call === 'seen')).toHaveLength(2)
    // The dots are still drawn against what was seen when the section opened.
    expect(wrapper.findAll('[data-test="suggestion-unseen"]')).toHaveLength(2)
  })

  it('uma nova que chega com o pedido anterior ainda em andamento espera por ele e é marcada depois', async () => {
    const releases: Array<() => void> = []
    vi.stubGlobal('fetch', routeFetch({
      'POST /api/bots/b1/up-next/seen': () => { calls.push('seen'); return new Promise<Response>((done) => { releases.push(() => done(jsonResponse({}))) }) as never },
      'GET /api/bots/b1/up-next': () => jsonResponse(reading),
      'GET /api/bots/b1/tidy-up': () => jsonResponse({ tidyUp: { setting: { on: true, every: 'night' }, last: null, running: false, turnedOff: null, error: null } }),
    }))
    const { store } = await mountPanel(threeWithOneNew())
    expect(calls).toEqual(['seen'])
    const arrived = makeUpNext({ seenAt: SEEN }, [sg('1'), sg('3', { createdAt: SEEN + 1000 }), sg('4', { createdAt: SEEN + 9000 })])
    reading = arrived
    store.upNext = { b1: arrived }
    await flushPromises()
    expect(calls).toEqual(['seen'])
    releases[0]!()
    await flushPromises()
    expect(calls).toEqual(['seen', 'seen'])
  })

  it('dobrada não marca; ao abrir, marca', async () => {
    const { wrapper } = await mountPanel(threeWithOneNew(), { folded: true })
    expect(calls).not.toContain('seen')
    await wrapper.get('[data-test="suggestions-toggle"]').trigger('click')
    await flushPromises()
    expect(calls.filter((call) => call === 'seen')).toHaveLength(1)
  })

  it('sem nenhuma nova não marca', async () => {
    await mountPanel(makeUpNext({ seenAt: SEEN }, [sg('1'), sg('2')]))
    expect(calls).not.toContain('seen')
  })

  it('o contador da barra lateral baixa', async () => {
    const store = useBotRoutinesStore(pinia)
    store.unseen = { b1: 1 }
    await mountPanel(threeWithOneNew())
    expect(store.unseen.b1).toBeUndefined()
  })
})

describe('Sugestões: ?reveal=suggestions', () => {
  it('abre a seção dobrada, rola até ela, destaca por 1,5 s e tira o reveal da URL', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    try {
      const scroll = vi.fn()
      Element.prototype.scrollIntoView = scroll
      const { wrapper, router } = await mountPanel(threeWithOneNew(), { folded: true, path: '/bots/b1?reveal=suggestions' })
      await flushPromises()
      expect(wrapper.findAll('[data-test="suggestion-row"]')).toHaveLength(3)
      expect(scroll).toHaveBeenCalled()
      expect(section(wrapper).attributes('data-revealed')).toBe('true')
      expect(router.currentRoute.value.query.reveal).toBeUndefined()
      await vi.advanceTimersByTimeAsync(1500)
      expect(section(wrapper).attributes('data-revealed')).toBe('false')
    } finally {
      vi.useRealTimers()
      delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView
    }
  })

  it('o destaque não anima com movimento reduzido', async () => {
    const { wrapper } = await mountPanel(threeWithOneNew(), { path: '/bots/b1?reveal=suggestions' })
    expect(section(wrapper).classes().join(' ')).toContain('motion-reduce:')
  })

  it('sem sugestões para mostrar, só tira o reveal da URL', async () => {
    const { wrapper, router } = await mountPanel(null, { path: '/bots/b1?reveal=suggestions' })
    expect(section(wrapper).exists()).toBe(false)
    expect(router.currentRoute.value.query.reveal).toBeUndefined()
  })
})
