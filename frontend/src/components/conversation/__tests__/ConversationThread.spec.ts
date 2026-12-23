import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import { createAppRouter } from '../../../router'
import { resetFileReads, settleReads, trackFileReads } from '../../../test/fileReader'
import { jsonResponse, makeBot, makeBotItem, makeDockRow, makeEvent, makeProject, makeSession, makeSnapshot, routeFetch } from '../../../test/factories'
import { useBotItemsStore } from '../../../stores/botItems'
import { useBotsStore } from '../../../stores/bots'
import { useProjectsStore } from '../../../stores/projects'
import { useConversationStore } from '../../../stores/conversation'
import { useOrchestrationStore } from '../../../stores/orchestration'
import { useChangesPanelStore } from '../../../stores/changesPanel'
import { useSessionsStore } from '../../../stores/sessions'
import type { WsEvent } from '../../../types/events'

const fake = vi.hoisted(() => ({
  session: new Map<string, (e: unknown) => void>(),
  reconnect: new Set<() => void>(),
  on: new Map<string, (e: unknown) => void>(),
}))
vi.mock('../../../api/socket', () => ({
  useEventSocket: () => ({
    onSession: (id: string, h: (e: unknown) => void) => { fake.session.set(id, h); return () => fake.session.delete(id) },
    on: (type: string, h: (e: unknown) => void) => { fake.on.set(type, h); return () => fake.on.delete(type) },
    onReconnect: (h: () => void) => { fake.reconnect.add(h); return () => fake.reconnect.delete(h) },
    onOpen: (h: () => void) => { fake.reconnect.add(h); return () => fake.reconnect.delete(h) },
  }),
}))

import ConversationThread from '../ConversationThread.vue'

enableAutoUnmount(afterEach)
let pinia: Pinia

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  fake.session.clear()
  fake.reconnect.clear()
  fake.on.clear()
  const projects = useProjectsStore(pinia)
  projects.projects = [makeProject({ id: 1, name: 'loja-online' })]
  projects.loaded = true
})
afterEach(() => {
  vi.unstubAllGlobals()
  resetFileReads()
})

const text = (id: string, t: string) => ({ type: 'text', id, text: t, streaming: false, parent_tool_use_id: null })

// The actions of a work block start closed; opens every row.
async function openRows(w: { findAll: (selector: string) => { attributes: (name: string) => string | undefined; trigger: (event: string) => Promise<unknown> }[] }) {
  for (const block of w.findAll('[data-test="work-block-toggle"]')) {
    if (block.attributes('aria-expanded') === 'false') await block.trigger('click')
  }
  for (const row of w.findAll('[data-test="work-row"] [data-test="work-header"]')) {
    if (row.attributes('aria-expanded') === 'false') await row.trigger('click')
  }
}

async function mountView(props: Record<string, unknown> = {}, attach = false) {
  const router = createAppRouter(createMemoryHistory())
  await router.push('/sessions/s1')
  const w = mount(ConversationThread, { props: { id: 's1', visible: true, ...props }, global: { plugins: [pinia, router] }, ...(attach ? { attachTo: document.body } : {}) })
  await flushPromises()
  return w
}

describe('corpo da conversa', () => {
  it('carrega o retrato e mostra os itens e o compositor', async () => {
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/sessions/s1': () => jsonResponse(makeSnapshot({ state: 'idle', seq: 2, items: [text('a', 'Olá do retrato') as never] })),
    }))
    const w = await mountView()
    expect(w.text()).toContain('Olá do retrato')
    expect(w.find('textarea').exists()).toBe(true)
    expect(w.find('[data-test="interrupt"]').exists()).toBe(false)
  })

  it('o resultado que espera na fila é a linha "Na fila", depois do turno em andamento, e não um balão', async () => {
    const result = {
      type: 'user', id: 'user-queued-1', text: 'Resultado de "Ronda de erros":\n\nTudo certo.', images: [], pending: true,
      origin: { kind: 'automation_result', runId: 'r1', automationId: 'a1', name: 'Ronda de erros', trigger: 'scheduled', scheduledFor: null, dispatchedAt: null },
    }
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/sessions/s1': () => jsonResponse(makeSnapshot({
        state: 'running', items: [{ type: 'user', id: 'u1', text: 'Olhe isto', images: [] } as never, text('a', 'Olhando') as never, result as never],
      })),
    }))
    const w = await mountView()
    expect(w.findAll('[data-test="user-message-card"]')).toHaveLength(1)
    expect(w.get('[data-test="automation-row-summary"]').text()).toBe('Resultado de "Ronda de erros", Na fila')
    // The turn that runs is still the one before: only it has a head, and no turn has ended.
    expect(w.findAll('[data-test="turn-head"]')).toHaveLength(1)
    expect(w.find('[data-test="turn-end"]').exists()).toBe(false)
  })

  it('a pergunta de um item do bot aparece no fim do chat dela, antes dos pedidos do Claude', async () => {
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/sessions/s1': () => jsonResponse(makeSnapshot({ state: 'idle', items: [text('a', 'Preciso de você') as never] })),
    }))
    const bots = useBotsStore(pinia)
    bots.settings = { ...bots.settings, enabled: true }
    bots.bots = [makeBot({ id: 'b1', name: 'Ana', chat_session_id: 's1' })]
    useSessionsStore(pinia).byProject = { 1: [makeSession({ session_id: 's1', bot: { id: 'b1', name: 'Ana', mascot: 'A1', color: '#b3dbf4', home: true } })] }
    const question = { eventId: 'e7', text: '', gist: 'g', decisions: [{ prompt: 'Posso?', options: [{ label: 'Sim' }, { label: 'Não' }] }] }
    const items = useBotItemsStore(pinia)
    items.needsYouAll = [
      makeBotItem({ uid: 'i1', number: 1, status: 'needs_you', question, chat: { id: 's1', kind: 'home', title: null } }),
      makeBotItem({ uid: 'i2', number: 2, status: 'needs_you', question, chat: { id: 'outro', kind: 'chat', title: 'Outro' } }),
    ]
    const w = await mountView()
    // Who answers in the chat of a bot has the face of the bot.
    expect(w.findAll('[data-test="turn-head"] img, [data-test="turn-head"] [data-mascot]').length).toBe(w.findAll('[data-test="turn-head"]').length)
    expect(w.findAll('[data-test="chat-question"]')).toHaveLength(1)
    expect(w.get('[data-test="chat-question"]').text()).toContain('#1')
    // The last thing on screen: what only a screen reader gets (the live region of the rounds) takes no room.
    const onScreen = Array.from(w.get('[data-test="chat-body-column"]').element.children).filter((el) => !el.classList.contains('sr-only'))
    expect(onScreen.at(-1)).toBe(w.get('[data-test="chat-question"]').element)
    items.needsYouAll = []
    await flushPromises()
    expect(w.find('[data-test="chat-question"]').exists()).toBe(false)
  })

  it('ao abrir direto no chat de um bot, lê as perguntas que já esperavam', async () => {
    const question = { eventId: 'e7', text: 'Posso?', gist: 'Posso?' }
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/sessions/s1': () => jsonResponse(makeSnapshot({ state: 'idle' })),
      'GET /api/bot-items/needs-you': () => jsonResponse([makeBotItem({ status: 'needs_you', question, chat: { id: 's1', kind: 'home', title: null } })]),
    }))
    const bots = useBotsStore(pinia)
    bots.settings = { ...bots.settings, enabled: true }
    bots.bots = [makeBot({ id: 'b1', name: 'Ana', chat_session_id: 's1' })]
    useSessionsStore(pinia).byProject = { 1: [makeSession({ session_id: 's1', bot: { id: 'b1', name: 'Ana', mascot: 'A1', color: '#b3dbf4', home: true } })] }
    const w = await mountView()
    await vi.waitFor(() => expect(w.find('[data-test="chat-question"]').exists()).toBe(true))
  })

  it('o dock de workers só aparece na conversa de coordenador, acima do compositor', async () => {
    const dock = vi.fn(() => jsonResponse({ rows: [makeDockRow({ sessionId: null, dispatchStatus: 'pending', workerState: null })], approvals: [], timeline: [] }))
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/sessions/s1': () => jsonResponse(makeSnapshot({ state: 'idle' })),
      'GET /api/orchestration/sessions/s1/coordinator': dock,
    }))
    useSessionsStore(pinia).byProject = { 1: [makeSession({ session_id: 's1', orchestration_role: 'coordinator' })] }
    const w = await mountView()
    expect(w.get('[data-test="worker-dock-pill"]').text()).toContain('1 rodando')
    const column = w.get('[data-test="chat-composer-column"]').element
    const kids = Array.from(column.children)
    expect(kids.indexOf(w.get('[data-test="worker-dock"]').element)).toBeLessThan(kids.findIndex((el) => el.querySelector('textarea')))

    useSessionsStore(pinia).byProject = { 1: [makeSession({ session_id: 's1', orchestration_role: null })] }
    await flushPromises()
    expect(w.find('[data-test="worker-dock"]').exists()).toBe(false)
    expect(dock).toHaveBeenCalledTimes(1)
  })

  it('as aprovações dos workers ficam acima do dock, só no coordenador e só com pedido aberto', async () => {
    const approvals = [{ approvalId: 'a1', dispatchId: 'ctx_1', title: 'Permitir Bash?', detail: 'ls', reason: null, tool: 'Bash', taskTitle: 'Listar', workerSessionId: 'w1', createdAt: 1 }]
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/sessions/s1': () => jsonResponse(makeSnapshot({ state: 'idle' })),
      'GET /api/orchestration/sessions/s1/coordinator': () => jsonResponse({ rows: [makeDockRow({ sessionId: null, dispatchStatus: 'pending', workerState: null })], approvals, timeline: [] }),
    }))
    useSessionsStore(pinia).byProject = { 1: [makeSession({ session_id: 's1', orchestration_role: 'coordinator' })] }
    const w = await mountView()
    const kids = Array.from(w.get('[data-test="chat-composer-column"]').element.children)
    const block = kids.indexOf(w.get('[data-test="worker-approvals"]').element)
    expect(block).toBeGreaterThanOrEqual(0)
    expect(block).toBeLessThan(kids.indexOf(w.get('[data-test="worker-dock"]').element))

    useSessionsStore(pinia).byProject = { 1: [makeSession({ session_id: 's1', orchestration_role: null })] }
    await flushPromises()
    expect(w.find('[data-test="worker-approvals"]').exists()).toBe(false)
  })

  describe('o que vem das rondas do bot', () => {
    const approvals = [{ approvalId: 'a1', dispatchId: 'ctx_1', title: 'Permitir Bash?', detail: 'ls', reason: null, tool: 'Bash', taskTitle: 'Listar', workerSessionId: 'w1', createdAt: 1 }]
    const rounds = [{ sessionId: 'run4', title: 'Ronda de erros run 4', prompts: [{ kind: 'tool', prompt_id: 'r1', tool_name: 'Bash', input: { command: 'systemctl restart busca' }, can_always: false }] }]
    const ownPrompt = { prompt_id: 'own1', tool_name: 'Bash', input: { command: 'git status' }, can_always: false }

    function stub({ prompts = [] as unknown[], state = 'idle', round = () => rounds as unknown } = {}) {
      const dock = vi.fn(() => jsonResponse({ rows: [], approvals, timeline: [] }))
      const read = vi.fn(() => jsonResponse(round()))
      vi.stubGlobal('fetch', routeFetch({
        'GET /api/sessions/s1': () => jsonResponse(makeSnapshot({ state: state as never, prompts: prompts as never })),
        'GET /api/orchestration/sessions/s1/coordinator': dock,
        'GET /api/bots/b1/round-prompts': read,
      }))
      return { dock, read }
    }

    function chatOfBot({ home = true, enabled = true } = {}) {
      const bots = useBotsStore(pinia)
      bots.settings = { ...bots.settings, enabled }
      bots.bots = [makeBot({ id: 'b1', name: 'Ana', chat_session_id: home ? 's1' : 'home1' })]
      useSessionsStore(pinia).byProject = { 1: [makeSession({ session_id: 's1', bot: { id: 'b1', name: 'Ana', mascot: 'A1', color: '#b3dbf4', home } })] }
    }

    it('a principal mostra os pedidos das rondas na conversa e os dos ajudantes acima do campo, sem ser coordenadora', async () => {
      stub()
      chatOfBot()
      const w = await mountView()
      expect(w.get('[data-test="chat-body-column"] [data-test="round-prompts"]').text()).toContain('systemctl restart busca')
      expect(w.find('[data-test="chat-composer-column"] [data-test="worker-approvals"]').exists()).toBe(true)
      expect(w.find('[data-test="worker-dock"]').exists()).toBe(false)
    })

    it('uma lateral não mostra nem lê nada disso', async () => {
      const { dock, read } = stub()
      chatOfBot({ home: false })
      const w = await mountView()
      expect(w.find('[data-test="round-prompts"]').exists()).toBe(false)
      expect(w.find('[data-test="worker-approvals"]').exists()).toBe(false)
      expect(dock).not.toHaveBeenCalled()
      expect(read).not.toHaveBeenCalled()
    })

    it('com os bots desligados, também não', async () => {
      const { dock, read } = stub()
      chatOfBot({ enabled: false })
      await mountView()
      expect(dock).not.toHaveBeenCalled()
      expect(read).not.toHaveBeenCalled()
    })

    it('ao sair da principal deixa de reler o dock dela', async () => {
      const { dock } = stub()
      chatOfBot()
      const w = await mountView()
      useOrchestrationStore(pinia).reloadWatched()
      await flushPromises()
      expect(dock).toHaveBeenCalledTimes(2)
      w.unmount()
      useOrchestrationStore(pinia).reloadWatched()
      await flushPromises()
      expect(dock).toHaveBeenCalledTimes(2)
    })

    it('da principal de um bot direto para a de outro: deixa a primeira, lê a segunda e conta só o dela', async () => {
      let ofSecond: unknown = []
      const dockOf = vi.fn(() => jsonResponse({ rows: [], approvals: [], timeline: [] }))
      const dockOfSecond = vi.fn(() => jsonResponse({ rows: [], approvals: [], timeline: [] }))
      const readOf = vi.fn(() => jsonResponse(rounds))
      const readOfSecond = vi.fn(() => jsonResponse(ofSecond))
      vi.stubGlobal('fetch', routeFetch({
        'GET /api/sessions/s1': () => jsonResponse(makeSnapshot({ state: 'idle' })),
        'GET /api/sessions/s2': () => jsonResponse(makeSnapshot({ session_id: 's2', state: 'idle' })),
        'GET /api/orchestration/sessions/s1/coordinator': dockOf,
        'GET /api/orchestration/sessions/s2/coordinator': dockOfSecond,
        'GET /api/bots/b1/round-prompts': readOf,
        'GET /api/bots/b2/round-prompts': readOfSecond,
      }))
      const bots = useBotsStore(pinia)
      bots.settings = { ...bots.settings, enabled: true }
      bots.bots = [makeBot({ id: 'b1', name: 'Ana', chat_session_id: 's1' }), makeBot({ id: 'b2', name: 'Bia', chat_session_id: 's2' })]
      const homeOf = (session_id: string, id: string, name: string) => makeSession({ session_id, bot: { id, name, mascot: 'A1', color: '#b3dbf4', home: true } })
      useSessionsStore(pinia).byProject = { 1: [homeOf('s1', 'b1', 'Ana'), homeOf('s2', 'b2', 'Bia')] }
      const w = await mountView({}, true)
      expect(w.find('[data-test="round-prompts"]').exists()).toBe(true)

      await w.setProps({ id: 's2' })
      await flushPromises()
      expect(w.find('[data-test="round-prompts"]').exists()).toBe(false)
      useOrchestrationStore(pinia).reloadWatched()
      await flushPromises()
      expect([dockOf.mock.calls.length, dockOfSecond.mock.calls.length]).toEqual([1, 2])
      expect(readOf).toHaveBeenCalledTimes(1)

      // Had the count of the first bot stayed, one request of the second would not be news.
      const scroller = w.get('[data-test="conversation-scroller"]')
      Object.defineProperty(scroller.element, 'scrollHeight', { configurable: true, value: 2000 })
      Object.defineProperty(scroller.element, 'clientHeight', { configurable: true, value: 400 })
      scroller.element.scrollTop = 0
      await scroller.trigger('scroll')
      ofSecond = [{ sessionId: 'run9', title: 'Outra execução', prompts: rounds[0]!.prompts }]
      fake.on.get('prompt.request')!(makeEvent('prompt.request', {}, 1, 'run9'))
      await vi.waitFor(() => expect(w.get('[data-test="jump-to-end"]').text()).toContain('Pedido abaixo'))
    })

    it('o pedido de uma ronda que chega com a pessoa lendo acima conta como "Pedido abaixo"', async () => {
      let current: unknown = []
      stub({ round: () => current })
      chatOfBot()
      const w = await mountView({}, true)
      const scroller = w.get('[data-test="conversation-scroller"]')
      Object.defineProperty(scroller.element, 'scrollHeight', { configurable: true, value: 2000 })
      Object.defineProperty(scroller.element, 'clientHeight', { configurable: true, value: 400 })
      scroller.element.scrollTop = 0
      await scroller.trigger('scroll')
      current = rounds
      fake.on.get('prompt.request')!(makeEvent('prompt.request', {}, 1, 'run4'))
      await vi.waitFor(() => expect(w.get('[data-test="jump-to-end"]').text()).toContain('Pedido abaixo'))
      // Whoever is reading above is not pulled.
      expect(scroller.element.scrollTop).toBe(0)
    })

    it('o pedido da própria conversa vem depois dos das rondas, e é para ele que o "ver pedido" leva', async () => {
      stub({ prompts: [ownPrompt], state: 'awaiting_decision' })
      chatOfBot()
      const w = await mountView({}, true)
      const cards = w.findAll('[data-test="permission-card"]')
      expect(cards).toHaveLength(2)
      expect(cards[0]!.text()).toContain('systemctl restart busca')
      expect(cards[1]!.text()).toContain('git status')
      await w.get('[data-test="turn-live-request"]').trigger('click')
      expect(document.activeElement).toBe(cards[1]!.element)
    })
  })

  it('avisa quando a conversa não existe (404)', async () => {
    vi.stubGlobal('fetch', routeFetch({ 'GET /api/sessions/s1': () => jsonResponse({ detail: 'Sessão não encontrada.' }, 404) }))
    const w = await mountView()
    expect(w.emitted('missing')).toHaveLength(1)
  })

  it('aplica eventos do socket, mostra "Interromper" rodando e cartão de permissão', async () => {
    vi.stubGlobal('fetch', routeFetch({ 'GET /api/sessions/s1': () => jsonResponse(makeSnapshot({ seq: 1 })) }))
    const w = await mountView()
    const emit = (e: WsEvent) => fake.session.get('s1')!(e)
    emit(makeEvent('item.upsert', text('b', 'Novo texto'), 2))
    emit(makeEvent('session.state', { state: 'running', error: null }, 3))
    emit(makeEvent('prompt.request', { prompt_id: 'p1', tool_name: 'Bash', input: { command: 'ls' }, can_always: false }, 4))
    emit(makeEvent('turn.result', { subtype: 'success', is_error: false, duration_ms: 1500, total_cost_usd: 0.0123 }, 5))
    await flushPromises()
    expect(w.text()).toContain('Novo texto')
    expect(w.find('[data-test="interrupt"]').exists()).toBe(true)
    expect(w.find('[data-test="permission-card"]').exists()).toBe(true)
    emit(makeEvent('prompt.resolved', { prompt_id: 'p1', decision: 'allow_once' }, 6))
    await flushPromises()
    expect(w.find('[data-test="permission-card"]').exists()).toBe(false)
    emit(makeEvent('session.state', { state: 'idle', error: null }, 7))
    await flushPromises()
    expect(w.find('[data-test="turn-end"]').text()).toContain('1,5 s')
  })

  it('mostra o erro da sessão acima do campo', async () => {
    vi.stubGlobal('fetch', routeFetch({ 'GET /api/sessions/s1': () => jsonResponse(makeSnapshot({ state: 'error', error: 'O processo caiu.' })) }))
    const w = await mountView()
    expect(w.find('[data-test="session-error"]').text()).toContain('O processo caiu.')
  })

  it('recarrega o retrato ao reconectar', async () => {
    let calls = 0
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/sessions/s1': () => {
        calls++
        return jsonResponse(makeSnapshot({ seq: calls, items: calls > 1 ? [text('z', 'Depois da queda') as never] : [] }))
      },
    }))
    const w = await mountView()
    fake.reconnect.forEach((h) => h())
    await flushPromises()
    expect(calls).toBe(2)
    expect(w.text()).toContain('Depois da queda')
  })

  it('mostra o erro ao carregar', async () => {
    vi.stubGlobal('fetch', routeFetch({ 'GET /api/sessions/s1': () => jsonResponse({ detail: 'Servidor caiu.' }, 500) }))
    const w = await mountView()
    expect(w.find('[role="alert"]').text()).toContain('Servidor caiu.')
    expect(w.emitted('missing')).toBeUndefined()
  })

  it('depois de uma falha de carga oferece "Tentar de novo", que busca o retrato outra vez', async () => {
    let calls = 0
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/sessions/s1': () => {
        calls++
        return calls === 1 ? jsonResponse({ detail: 'Servidor caiu.' }, 500) : jsonResponse(makeSnapshot({ seq: 1, items: [text('a', 'Voltou') as never] }))
      },
    }))
    const w = await mountView()
    const retry = w.find('[data-test="retry-load"]')
    expect(retry.element.tagName).toBe('BUTTON')
    expect(retry.text()).toBe('Tentar de novo')
    await retry.trigger('click')
    await flushPromises()
    expect(calls).toBe(2)
    expect(w.find('[data-test="retry-load"]').exists()).toBe(false)
    expect(w.text()).toContain('Voltou')
  })

  it('"Tentar de novo" fica desabilitado enquanto recarrega e volta a habilitar se falhar de novo', async () => {
    const pending: Array<(r: Response) => void> = []
    let calls = 0
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/sessions/s1': () => {
        calls++
        if (calls === 1) return jsonResponse({ detail: 'Servidor caiu.' }, 500)
        return new Promise<Response>((resolve) => pending.push(resolve)) as never
      },
    }))
    const w = await mountView()
    const retry = () => w.find('[data-test="retry-load"]')
    expect(retry().attributes('aria-disabled')).toBe('false')
    await retry().trigger('click')
    await flushPromises()
    expect(calls).toBe(2)
    expect(retry().exists()).toBe(true)
    expect(retry().attributes('aria-disabled')).toBe('true')
    // A second click while reloading does not start another request.
    await retry().trigger('click')
    expect(calls).toBe(2)
    pending[0]!(jsonResponse({ detail: 'Ainda fora.' }, 500))
    await flushPromises()
    expect(w.find('[role="alert"]').text()).toContain('Ainda fora.')
    expect(retry().attributes('aria-disabled')).toBe('false')
  })

  it('"Tentar de novo" não perde o foco do teclado enquanto recarrega', async () => {
    const pending: Array<(r: Response) => void> = []
    let calls = 0
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/sessions/s1': () => {
        calls++
        if (calls === 1) return jsonResponse({ detail: 'Servidor caiu.' }, 500)
        return new Promise<Response>((resolve) => pending.push(resolve)) as never
      },
    }))
    const w = await mountView({}, true)
    const retry = () => w.find('[data-test="retry-load"]')
    ;(retry().element as HTMLElement).focus()
    expect(document.activeElement).toBe(retry().element)
    await retry().trigger('click')
    await flushPromises()
    expect(document.activeElement).toBe(retry().element)
    expect(retry().attributes('disabled')).toBeUndefined()
    pending[0]!(jsonResponse({ detail: 'Ainda fora.' }, 500))
    await flushPromises()
    expect(document.activeElement).toBe(retry().element)
  })

  it('sair da conversa antes do retrato chegar não a devolve ao store nem marca como vista', async () => {
    vi.useFakeTimers()
    try {
      const pending: Array<(r: Response) => void> = []
      const fetchMock = routeFetch({
        'GET /api/sessions/s1': () => new Promise<Response>((resolve) => pending.push(resolve)) as never,
        'POST /api/sessions/s1/seen': () => jsonResponse(undefined, 204),
      })
      vi.stubGlobal('fetch', fetchMock)
      const router = createAppRouter(createMemoryHistory())
      await router.push('/sessions/s1')
      const w = mount(ConversationThread, { props: { id: 's1', visible: true }, global: { plugins: [pinia, router] } })
      await flushPromises()
      w.unmount()
      pending[0]!(jsonResponse(makeSnapshot({ seq: 1 })))
      await flushPromises()
      await vi.advanceTimersByTimeAsync(1000)
      expect(useConversationStore(pinia).get('s1')).toBeUndefined()
      expect(fetchMock).not.toHaveBeenCalledWith('/api/sessions/s1/seen', expect.anything())
    } finally {
      vi.useRealTimers()
    }
  })

  it('marca como vista ao receber foco e ao chegar item novo, só se visível', async () => {
    vi.useFakeTimers()
    const fetchMock = routeFetch({
      'GET /api/sessions/s1': () => jsonResponse(makeSnapshot({ seq: 1 })),
      'POST /api/sessions/s1/seen': () => jsonResponse(undefined, 204),
    })
    vi.stubGlobal('fetch', fetchMock)
    const w = await mountView()
    const seen = () => fetchMock.mock.calls.filter(([url]) => url === '/api/sessions/s1/seen').length
    await vi.advanceTimersByTimeAsync(1000)
    const afterLoad = seen()
    expect(afterLoad).toBe(1)

    await w.find('[data-test="conversation-scroller"]').trigger('focusin')
    await vi.advanceTimersByTimeAsync(1000)
    expect(seen()).toBe(afterLoad + 1)

    fake.session.get('s1')!(makeEvent('item.upsert', text('n', 'novo'), 2))
    await vi.advanceTimersByTimeAsync(1000)
    expect(seen()).toBe(afterLoad + 2)

    await w.setProps({ visible: false })
    fake.session.get('s1')!(makeEvent('item.upsert', text('m', 'outro'), 3))
    await w.find('[data-test="conversation-scroller"]').trigger('focusin')
    await vi.advanceTimersByTimeAsync(1000)
    expect(seen()).toBe(afterLoad + 2)
    vi.useRealTimers()
  })

  it('cancela as assinaturas do socket ao trocar de sessão e no unmount', async () => {
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/sessions/s1': () => jsonResponse(makeSnapshot()),
      'GET /api/sessions/s2': () => jsonResponse(makeSnapshot({ session_id: 's2' })),
    }))
    const w = await mountView()
    expect([...fake.session.keys()]).toEqual(['s1'])
    expect(fake.reconnect.size).toBe(1)
    await w.setProps({ id: 's2' })
    await flushPromises()
    expect([...fake.session.keys()]).toEqual(['s2'])
    expect(fake.reconnect.size).toBe(1)
    w.unmount()
    expect(fake.session.size).toBe(0)
    expect(fake.reconnect.size).toBe(0)
  })

  it('o rascunho não vaza de uma sessão para outra', async () => {
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/sessions/s1': () => jsonResponse(makeSnapshot()),
      'GET /api/sessions/s2': () => jsonResponse(makeSnapshot({ session_id: 's2' })),
    }))
    const w = await mountView()
    await w.find('textarea').setValue('rascunho da A')
    await w.setProps({ id: 's2' })
    await flushPromises()
    expect((w.find('textarea').element as HTMLTextAreaElement).value).toBe('')
  })

  it('não marca como vista se a conversa deixa de estar visível antes do atraso', async () => {
    vi.useFakeTimers()
    const fetchMock = routeFetch({
      'GET /api/sessions/s1': () => jsonResponse(makeSnapshot()),
      'POST /api/sessions/s1/seen': () => jsonResponse(undefined, 204),
    })
    vi.stubGlobal('fetch', fetchMock)
    const seen = () => fetchMock.mock.calls.filter(([url]) => url === '/api/sessions/s1/seen').length
    const w = await mountView({ visible: false })
    await vi.advanceTimersByTimeAsync(1000)
    expect(seen()).toBe(0)
    await w.setProps({ visible: true })
    await w.setProps({ visible: false })
    await vi.advanceTimersByTimeAsync(1000)
    expect(seen()).toBe(0)
    vi.useRealTimers()
  })

  it('recheca a aba oculta quando o atraso termina', async () => {
    vi.useFakeTimers()
    const fetchMock = routeFetch({
      'GET /api/sessions/s1': () => jsonResponse(makeSnapshot()),
      'POST /api/sessions/s1/seen': () => jsonResponse(undefined, 204),
    })
    vi.stubGlobal('fetch', fetchMock)
    await mountView()
    const spy = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden')
    await vi.advanceTimersByTimeAsync(1000)
    spy.mockRestore()
    expect(fetchMock.mock.calls.filter(([url]) => url === '/api/sessions/s1/seen')).toHaveLength(0)
    vi.useRealTimers()
  })

  it('marca como vista quando o turno termina sem item novo', async () => {
    vi.useFakeTimers()
    const fetchMock = routeFetch({
      'GET /api/sessions/s1': () => jsonResponse(makeSnapshot({ seq: 1, items: [text('a', 'x') as never] })),
      'POST /api/sessions/s1/seen': () => jsonResponse(undefined, 204),
    })
    vi.stubGlobal('fetch', fetchMock)
    await mountView()
    const seen = () => fetchMock.mock.calls.filter(([url]) => url === '/api/sessions/s1/seen').length
    await vi.advanceTimersByTimeAsync(1000)
    const before = seen()
    fake.session.get('s1')!(makeEvent('item.upsert', text('a', 'x final'), 2))
    fake.session.get('s1')!(makeEvent('turn.result', { subtype: 'success', is_error: false, duration_ms: 1, total_cost_usd: 0 }, 3))
    await vi.advanceTimersByTimeAsync(1000)
    expect(seen()).toBe(before + 1)
    vi.useRealTimers()
  })

  it('mostra a faixa de histórico cortado', async () => {
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/sessions/s1': () => jsonResponse(makeSnapshot({ history_truncated: true, items: [text('a', 'x') as never] } as never)),
    }))
    const w = await mountView()
    expect(w.find('[data-test="history-truncated"]').text()).toBe('Mostrando só as mensagens mais recentes.')
  })

})

describe('ao sair da conversa', () => {
  const editItem = {
    type: 'tool', id: 'e1', tool_use_id: 'e1', name: 'Edit', input: { file_path: '/p/a.ts' },
    result: null, streaming: false, parent_tool_use_id: null,
  } as never
  const result = (ms: number, seq: number) => makeEvent('turn.result', { subtype: 'success', is_error: false, duration_ms: ms, total_cost_usd: 0 }, seq)

  it('esquece a conversa ao desmontar: a volta não herda o último resultado', async () => {
    vi.stubGlobal('fetch', routeFetch({ 'GET /api/sessions/s1': () => jsonResponse(makeSnapshot({ seq: 1 })) }))
    const conversations = useConversationStore(pinia)
    const first = await mountView()
    fake.session.get('s1')!(result(1500, 2))
    await flushPromises()
    expect(conversations.get('s1')?.lastResult?.duration_ms).toBe(1500)

    first.unmount()
    expect(conversations.get('s1')).toBeUndefined()
    expect(fake.session.has('s1')).toBe(false)

    const second = await mountView()
    expect(conversations.get('s1')?.lastResult).toBeNull()
    expect(second.text()).not.toContain('1,5 s')
  })

  it('fecha o painel de alterações que era desta conversa ao desmontar', async () => {
    vi.stubGlobal('fetch', routeFetch({ 'GET /api/sessions/s1': () => jsonResponse(makeSnapshot({ seq: 1 })) }))
    const panel = useChangesPanelStore(pinia)
    const w = await mountView()
    panel.open('s1', editItem)
    w.unmount()
    expect(panel.sessionId).toBeNull()
    expect(panel.edit).toBeNull()
  })

  it('deixa em paz o painel de outra conversa', async () => {
    vi.stubGlobal('fetch', routeFetch({ 'GET /api/sessions/s1': () => jsonResponse(makeSnapshot({ seq: 1 })) }))
    const panel = useChangesPanelStore(pinia)
    const w = await mountView()
    panel.open('outra', editItem)
    w.unmount()
    expect(panel.sessionId).toBe('outra')
  })

  it('ao trocar o id esquece a conversa anterior e fecha o painel dela', async () => {
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/sessions/s1': () => jsonResponse(makeSnapshot({ seq: 1 })),
      'GET /api/sessions/s2': () => jsonResponse(makeSnapshot({ session_id: 's2', seq: 1 })),
    }))
    const conversations = useConversationStore(pinia)
    const panel = useChangesPanelStore(pinia)
    const w = await mountView()
    panel.open('s1', editItem)
    await w.setProps({ id: 's2' })
    await flushPromises()

    expect(conversations.get('s1')).toBeUndefined()
    expect(conversations.get('s2')).toBeDefined()
    expect(panel.sessionId).toBeNull()
    expect(fake.session.has('s1')).toBe(false)
  })
})

describe('controles e imagens na conversa', () => {
  it('mostra os seletores e aceita imagem arrastada para a conversa', async () => {
    trackFileReads()
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/sessions/s1': () => jsonResponse({ ...makeSnapshot({ seq: 1 }), model: null, effort: null, permission_mode: 'default' }),
      'GET /api/models': () => jsonResponse([{ value: 'default', displayName: 'Padrão', description: '', supportsEffort: false }]),
    }))
    const w = await mountView()
    expect(w.find('button[aria-label="Modelo: Padrão"]').exists()).toBe(true)
    expect(w.find('button[aria-label="Permissões: pede permissão"]').exists()).toBe(true)
    const file = new File([new Uint8Array([65, 65, 65])], 'col.png', { type: 'image/png' })
    await w.find('[data-test="conversation-scroller"]').trigger('drop', { dataTransfer: { files: [file], types: ['Files'] } })
    await settleReads()
    expect(w.find('[data-test="attachment-draft"]').text()).toContain('col.png')
  })

  describe('prompts e árvore de itens', () => {
    const toolItem = (id: string, name: string, parent: string | null, extra: Record<string, unknown> = {}) => ({
      type: 'tool', id, tool_use_id: `tu-${id}`, name, input: { file_path: `/p/${id}.py`, description: `desc ${id}` },
      result: null, streaming: false, parent_tool_use_id: parent, ...extra,
    })
    const agent = (id: string, parent: string | null) => toolItem(id, 'Agent', parent, {
      subagent: { task_id: id, subagent_type: 'Explore', description: `agente ${id}`, status: 'running', last_activity: null, usage: null, summary: null },
    })
    const load = (items: unknown[], prompts: unknown[] = []) =>
      vi.stubGlobal('fetch', routeFetch({ 'GET /api/sessions/s1': () => jsonResponse(makeSnapshot({ seq: 1, state: 'running', items: items as never, prompts: prompts as never })) }))

    it('escolhe o cartão pelo kind', async () => {
      load([], [
        { prompt_id: 'q', kind: 'question', tool_name: 'AskUserQuestion', input: {}, can_always: false, questions: [{ question: 'Q?', options: [{ label: 'A' }] }] },
        { prompt_id: 'pl', kind: 'plan', tool_name: 'ExitPlanMode', input: {}, can_always: false, plan: '# P' },
        { prompt_id: 't', kind: 'tool', tool_name: 'Bash', input: { command: 'ls' }, can_always: false },
      ])
      const w = await mountView()
      expect(w.findAll('[data-test="question-card"]')).toHaveLength(1)
      expect(w.findAll('[data-test="plan-card"]')).toHaveLength(1)
      expect(w.findAll('[data-test="permission-card"]')).toHaveLength(1)
    })

    it('filho cujo pai não chegou aparece no topo', async () => {
      load([toolItem('orfao', 'Read', 'tu-ausente')])
      const w = await mountView()
      expect(w.text()).toContain('/p/orfao.py')
    })

    it('subagente dentro de subagente aninha os filhos nos cartões', async () => {
      load([agent('a1', null), agent('a2', 'tu-a1'), toolItem('r', 'Read', 'tu-a2')])
      const w = await mountView()
      await openRows(w)
      const outer = w.findAll('[data-test="subagent-card"]')
      expect(outer).toHaveLength(2)
      const inner = outer[0]!.find('[data-test="subagent-children"] [data-test="subagent-card"]')
      expect(inner.exists()).toBe(true)
      expect(inner.find('[data-test="subagent-children"]').text()).toContain('/p/r.py')
    })

    it('filho de ferramenta comum aparece recuado', async () => {
      load([toolItem('b', 'Bash', null), toolItem('c', 'Read', 'tu-b')])
      const w = await mountView()
      await openRows(w)
      const indent = w.find('[data-test="tool-children"]')
      expect(indent.text()).toContain('/p/c.py')
    })

    it('pedido de permissão de um subagente aparece', async () => {
      load([agent('a1', null)], [{ prompt_id: 'p', tool_name: 'Bash', input: { command: 'rm x' }, can_always: false, tool_use_id: 'tu-sub' }])
      const w = await mountView()
      expect(w.find('[data-test="permission-card"]').text()).toContain('rm x')
    })
  })
})

describe('robustez da conversa', () => {
  it('envia mensagem durante um turno e com permissão pendente, e ela aparece na conversa', async () => {
    const bodies: string[] = []
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/sessions/s1': () => jsonResponse(makeSnapshot({ seq: 1, state: 'running' })),
      'POST /api/sessions/s1/messages': (init) => { bodies.push(init!.body as string); return jsonResponse({}, 202) },
    }))
    const w = await mountView()
    const emit = (e: WsEvent) => fake.session.get('s1')!(e)
    await w.find('textarea').setValue('primeira')
    expect(w.find('[data-test="send"]').attributes('disabled')).toBeUndefined()
    await w.find('[data-test="send"]').trigger('click')
    await flushPromises()
    emit(makeEvent('prompt.request', { prompt_id: 'p1', tool_name: 'Bash', input: { command: 'ls' }, can_always: false }, 2))
    emit(makeEvent('session.state', { state: 'awaiting_decision', error: null }, 3))
    await flushPromises()
    await w.find('textarea').setValue('segunda')
    await w.find('[data-test="send"]').trigger('click')
    await flushPromises()
    expect(bodies.map((b) => JSON.parse(b).text)).toEqual(['primeira', 'segunda'])
    emit(makeEvent('item.upsert', { type: 'user', id: 'u1', text: 'segunda', images: [], parent_tool_use_id: null }, 4))
    await flushPromises()
    expect(w.text()).toContain('segunda')
  })

  it('projeto com pasta apagada: aviso e envio desabilitado com explicação', async () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1, name: 'loja-online', available: false })]
    vi.stubGlobal('fetch', routeFetch({ 'GET /api/sessions/s1': () => jsonResponse(makeSnapshot({ seq: 1 })) }))
    const w = await mountView()
    // A single notice, the one tied to the send button.
    expect(w.text().match(/pasta do projeto/g)).toHaveLength(1)
    expect(w.find('[data-test="send"]').attributes('aria-describedby')).toBe('blocked-s1')
    await w.find('textarea').setValue('oi')
    expect(w.find('[data-test="send"]').attributes('disabled')).toBeDefined()
  })
})

describe('acessibilidade da conversa', () => {
  it('anuncia só mensagens concluídas, não o texto em streaming', async () => {
    vi.stubGlobal('fetch', routeFetch({ 'GET /api/sessions/s1': () => jsonResponse(makeSnapshot({ seq: 1, state: 'running' })) }))
    const w = await mountView()
    const live = () => w.find('[data-test="conversation-live"]')
    expect(live().attributes('aria-live')).toBe('polite')
    const emit = (e: WsEvent) => fake.session.get('s1')!(e)
    emit(makeEvent('item.upsert', { type: 'text', id: 't1', text: 'Parcial', streaming: true, parent_tool_use_id: null }, 2))
    await flushPromises()
    expect(live().text()).toBe('')
    emit(makeEvent('item.upsert', { type: 'text', id: 't1', text: 'Resposta pronta', streaming: false, parent_tool_use_id: null }, 3))
    await flushPromises()
    expect(live().text()).toContain('Resposta pronta')
  })

  it('a área da conversa não é uma região viva (evita anunciar cada caractere)', async () => {
    vi.stubGlobal('fetch', routeFetch({ 'GET /api/sessions/s1': () => jsonResponse(makeSnapshot({ seq: 1 })) }))
    const w = await mountView()
    expect(w.find('[data-test="conversation-scroller"]').attributes('aria-live')).toBeUndefined()
  })
})

describe('sem a organização de agentes', () => {
  it('a conversa não pede execuções nem rotinas, nem mostra entrada de execução, nota de tarefa ou alvo de resposta', async () => {
    const fetchMock = routeFetch({
      'GET /api/sessions/s1': () => jsonResponse(makeSnapshot({ session_id: 's1' })),
      'GET /api/models': () => jsonResponse([]),
    })
    vi.stubGlobal('fetch', fetchMock)
    const w = await mountView()
    expect(fetchMock.mock.calls.filter(([url]) => String(url).startsWith('/api/agents') || String(url).startsWith('/api/routines'))).toHaveLength(0)
    for (const id of ['agent-run', 'task-run-note', 'reply-target', 'runs-error']) expect(w.find(`[data-test="${id}"]`).exists(), id).toBe(false)
  })
})
