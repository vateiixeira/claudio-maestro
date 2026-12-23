import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { jsonResponse, makeAutomation, makeAutomationRun, makeBot, routeFetch } from '../../../../test/factories'
import { onDraftPushed } from '../../../../conversation/composerDrafts'
import { CARD_DELETED, CARD_EDIT_DRAFT, CARD_LOAD_FAILED, CARD_LOADING, CARD_NO_RUNS } from '../../../../automations/textsChat'
import { PAUSE_NAMED, RESUME_NAMED, RUN_QUEUED } from '../../../../automations/texts'
import { useAutomationsStore } from '../../../../stores/automations'
import { useBotsStore } from '../../../../stores/bots'
import { useNoticeStore } from '../../../../stores/notice'
import AutomationCardDetails from '../AutomationCardDetails.vue'
import { inChat, makeRouter } from './support'

enableAutoUnmount(afterEach)

let pinia: Pinia
let automation = makeAutomation({ id: 'a1', name: 'Resumo diário', prompt: 'Resuma os PRs abertos.' })
let runs = [makeAutomationRun({ id: 'r3', title: 'PR 41 aberto', dispatchedAt: Date.now() - 7_200_000 })]
let handlers: Record<string, (init?: RequestInit) => Response | Promise<Response>>
let calls: string[]

function stub(extra: typeof handlers = {}) {
  handlers = {
    'GET /api/automations/a1': () => jsonResponse({ automation }),
    'GET /api/automations/a1/runs?limit=3': () => jsonResponse({ runs, nextCursor: null }),
    ...extra,
  }
  const base = routeFetch(handlers)
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    calls.push(`${init?.method ?? 'GET'} ${url}`)
    return base(url, init)
  }))
}

async function details(props: Record<string, unknown> = {}) {
  const router = makeRouter()
  await router.push('/')
  const w = mount(AutomationCardDetails, {
    props: { automationId: 'a1', name: 'Resumo diário', ...props },
    global: { plugins: [pinia, router], provide: inChat('chat1') },
  })
  await flushPromises()
  return w
}

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  automation = makeAutomation({ id: 'a1', name: 'Resumo diário', prompt: 'Resuma os PRs abertos.' })
  runs = [makeAutomationRun({ id: 'r3', title: 'PR 41 aberto', dispatchedAt: Date.now() - 7_200_000 })]
  calls = []
  stub()
})
afterEach(() => vi.unstubAllGlobals())

describe('AutomationCardDetails', () => {
  it('mostra Carregando até a leitura chegar', async () => {
    const router = makeRouter()
    await router.push('/')
    const w = mount(AutomationCardDetails, { props: { automationId: 'a1', name: 'Resumo' }, global: { plugins: [pinia, router], provide: inChat() } })
    expect(w.get('[data-test="card-loading"]').text()).toBe(CARD_LOADING)
    await flushPromises()
    expect(w.find('[data-test="card-loading"]').exists()).toBe(false)
  })

  it('lê a automação e os três últimos runs', async () => {
    await details()
    expect(calls).toContain('GET /api/automations/a1')
    expect(calls).toContain('GET /api/automations/a1/runs?limit=3')
  })

  it('mostra os fatos Quando, Roda em, Resultados e Agente', async () => {
    useBotsStore(pinia).bots = [makeBot({ id: 'b1', name: 'Zeca' })]
    const w = await details()
    const facts = w.get('[data-test="card-facts"]').text()
    expect(facts).toContain('Quando')
    expect(facts).toContain('Todo dia às 08:30')
    expect(facts).toContain('Roda em')
    expect(facts).toContain('Uma conversa nova a cada vez')
    expect(facts).toContain('Resultados')
    expect(facts).toContain('Chat')
    expect(facts).toContain('Agente')
    expect(facts).toContain('Igual a Zeca')
  })

  it('Roda em: o Chat do bot, o chat lateral pelo título e o chat sem título', async () => {
    useBotsStore(pinia).bots = [makeBot({ id: 'b1', name: 'Zeca' })]
    automation = makeAutomation({ bot: { botId: 'b1', runsIn: 'chat', resultsTo: 'chat' } })
    expect((await details()).get('[data-test="card-runs-in"]').text()).toContain('Chat de Zeca')
    automation = makeAutomation({ bot: { botId: 'b1', runsIn: 'chat', resultsTo: 'chat', chat: { sessionId: 's2', title: 'Planejamento' } } })
    expect((await details()).get('[data-test="card-runs-in"]').text()).toContain('Planejamento')
    automation = makeAutomation({ bot: { botId: 'b1', runsIn: 'chat', resultsTo: 'chat', chat: { sessionId: 's2' } } })
    expect((await details()).get('[data-test="card-runs-in"]').text()).toContain('Uma conversa sem título')
  })

  it('Resultados: Nenhum lugar quando não vai a lugar nenhum; Em cada execução quando não diz', async () => {
    automation = makeAutomation({ bot: { botId: 'b1', runsIn: 'new', resultsTo: 'none' } })
    expect((await details()).get('[data-test="card-results"]').text()).toContain('Nenhum lugar')
    automation = makeAutomation({ bot: { botId: 'b1', runsIn: 'new' } as never })
    expect((await details()).get('[data-test="card-results"]').text()).toContain('Em cada execução')
  })

  it('Agente: o modelo próprio no lugar de "Igual a"', async () => {
    automation = makeAutomation({ bot: { botId: 'b1', runsIn: 'new', resultsTo: 'chat', agentSetup: { model: 'Opus 4.5' } } })
    const text = (await details()).get('[data-test="card-agent"]').text()
    expect(text).toContain('Opus 4.5')
    expect(text).not.toContain('Igual a')
  })

  it('Quando de uma automação só de eventos diz que roda em eventos', async () => {
    automation = makeAutomation({ schedule: null, on: [{ source: 'x' }] })
    expect((await details()).get('[data-test="card-when"]').text()).toContain('Quando algo acontece')
  })

  it('o prompt fica numa caixa de até 6 linhas', async () => {
    const w = await details()
    const prompt = w.get('[data-test="card-prompt"]')
    expect(prompt.text()).toBe('Resuma os PRs abertos.')
    expect(prompt.classes()).toContain('line-clamp-6')
  })

  it('lista até 3 runs recentes, cada um abre o run', async () => {
    runs = [1, 2, 3, 4].map((n) => makeAutomationRun({ id: `r${n}`, title: `Run ${n}`, dispatchedAt: Date.now() - n * 3_600_000 }))
    const w = await details()
    const links = w.findAll('[data-test="card-run"]')
    expect(links).toHaveLength(3)
    expect(links[0]!.attributes('href')).toBe('/automacoes/runs/r1')
    expect(links[0]!.text()).toContain('Run 1')
  })

  it('sem runs diz Nenhuma execução ainda', async () => {
    runs = []
    const w = await details()
    expect(w.get('[data-test="card-no-runs"]').text()).toBe(CARD_NO_RUNS)
  })

  it('automação apagada (404) mostra a nota e some com as ações', async () => {
    stub({ 'GET /api/automations/a1': () => jsonResponse({ detail: 'não existe' }, 404), 'GET /api/automations/a1/runs?limit=3': () => jsonResponse({ detail: 'não existe' }, 404) })
    const w = await details()
    expect(w.get('[data-test="card-deleted"]').text()).toBe(CARD_DELETED)
    expect(w.find('[data-test="card-run-now"]').exists()).toBe(false)
    expect(w.find('[data-test="card-toggle"]').exists()).toBe(false)
  })

  it('outra falha mostra que não deu para ler', async () => {
    stub({ 'GET /api/automations/a1': () => jsonResponse({ detail: 'quebrou' }, 500) })
    const w = await details()
    expect(w.get('[data-test="card-load-failed"]').text()).toBe(CARD_LOAD_FAILED)
  })

  it('a chave desliga pelo store e leva o nome acessível Pausar/Retomar', async () => {
    stub({ 'PATCH /api/automations/a1': () => jsonResponse({ automation: { ...automation, enabled: false } }) })
    const store = useAutomationsStore(pinia)
    store.automations = [automation]
    const w = await details()
    const toggle = w.get('[data-test="card-toggle"]')
    expect(toggle.attributes('aria-label')).toBe(PAUSE_NAMED.replace('{name}', 'Resumo diário'))
    expect(toggle.attributes('aria-checked')).toBe('true')
    await toggle.trigger('click')
    await flushPromises()
    expect(calls).toContain('PATCH /api/automations/a1')
    expect(store.byId('a1')?.enabled).toBe(false)
    expect(w.get('[data-test="card-toggle"]').attributes('aria-checked')).toBe('false')
    expect(w.get('[data-test="card-toggle"]').attributes('aria-label')).toBe(RESUME_NAMED.replace('{name}', 'Resumo diário'))
  })

  it('a chave volta ao valor salvo quando o backend recusa', async () => {
    stub({ 'PATCH /api/automations/a1': () => jsonResponse({ detail: 'recusou' }, 400) })
    const store = useAutomationsStore(pinia)
    store.automations = [automation]
    const w = await details()
    await w.get('[data-test="card-toggle"]').trigger('click')
    await flushPromises()
    expect(w.get('[data-test="card-toggle"]').attributes('aria-checked')).toBe('true')
    expect(useNoticeStore(pinia).message).toBe('recusou')
  })

  it('Rodar agora pede o run e o aviso diz que entrou na fila', async () => {
    stub({ 'POST /api/automations/a1/run': () => jsonResponse({ run: makeAutomationRun() }) })
    const w = await details()
    await w.get('[data-test="card-run-now"]').trigger('click')
    await flushPromises()
    expect(calls).toContain('POST /api/automations/a1/run')
    expect(useNoticeStore(pinia).message).toBe(RUN_QUEUED)
  })

  it('Editar no chat grava o rascunho no composer do chat atual', async () => {
    const got: string[] = []
    const stop = onDraftPushed('chat1', (text) => got.push(text))
    const w = await details()
    await w.get('[data-test="card-edit"]').trigger('click')
    stop()
    expect(got).toEqual([CARD_EDIT_DRAFT.replace('{name}', 'Resumo diário')])
  })

  it('Abrir página e Abrir automação levam à página das automações', async () => {
    const w = await details()
    expect(w.get('[data-test="card-open-page"]').attributes('href')).toBe('/automacoes?bot=b1')
    expect(w.get('[data-test="card-open-automation"]').attributes('href')).toBe('/automacoes?automation=a1')
  })

  it('relê quando a versão do store muda e não faz polling', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'setTimeout'] })
    const w = await details()
    const before = calls.length
    await vi.advanceTimersByTimeAsync(600_000)
    expect(calls.length).toBe(before)
    useAutomationsStore(pinia).version++
    await flushPromises()
    expect(calls.length).toBeGreaterThan(before)
    expect(w.find('[data-test="card-loading"]').exists()).toBe(false)
    vi.useRealTimers()
  })
})
