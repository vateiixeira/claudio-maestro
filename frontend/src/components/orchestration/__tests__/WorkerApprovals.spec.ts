import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import WorkerApprovals from '../WorkerApprovals.vue'
import { useOrchestrationStore } from '../../../stores/orchestration'
import { jsonResponse, routeFetch } from '../../../test/factories'
import type { CoordinatorDock, DockApproval } from '../../../types/api'

enableAutoUnmount(afterEach)
let pinia: Pinia

const DOCK = 'GET /api/orchestration/sessions/c1/coordinator'
const ANSWER = (id: string) => `POST /api/orchestration/approvals/${id}`
const receipt = (id: string, decision: string) => jsonResponse({ approvalId: id, dispatchId: 'ctx_1', decision, option: decision === 'allow' ? 'allow_once' : 'deny', reasonMessageId: null })

const approval = (id: string, extra: Partial<DockApproval> = {}): DockApproval => ({
  approvalId: id, dispatchId: 'ctx_1', title: 'Permitir Bash?', detail: 'rm -rf build', reason: null, tool: 'Bash',
  taskTitle: 'Limpar a pasta', workerSessionId: 'w1', createdAt: 1, ...extra,
})
const dock = (approvals: DockApproval[]): CoordinatorDock => ({ rows: [], approvals, timeline: [] })

/** The dock of the conversation is read by `WorkerDock`; here the store is filled the same way. */
async function mountApprovals() {
  const store = useOrchestrationStore(pinia)
  await store.load('c1')
  const w = mount(WorkerApprovals, { props: { sessionId: 'c1' }, attachTo: document.body, global: { plugins: [pinia] } })
  await flushPromises()
  return w
}

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('cartão de aprovação', () => {
  it('sem aprovações abertas não mostra nada', async () => {
    vi.stubGlobal('fetch', routeFetch({ [DOCK]: () => jsonResponse(dock([])) }))
    const w = await mountApprovals()
    expect(w.find('[data-test="worker-approvals"]').exists()).toBe(false)
  })

  it('mostra título, tarefa, detalhe, motivo e a ferramenta', async () => {
    vi.stubGlobal('fetch', routeFetch({ [DOCK]: () => jsonResponse(dock([approval('a1', { reason: 'Apaga o build antigo' })])) }))
    const w = await mountApprovals()
    const card = w.get('[data-test="worker-approval-card"]')
    expect(card.text()).toContain('Permitir Bash?')
    expect(card.text()).toContain('Limpar a pasta')
    expect(card.text()).toContain('rm -rf build')
    expect(card.text()).toContain('Motivo: Apaga o build antigo')
    expect(card.text()).toContain('Bash')
    expect(card.text()).toContain('Permitir')
    expect(card.text()).toContain('Negar')
  })

  it('campos nulos não deixam buracos nem a palavra "null"', async () => {
    vi.stubGlobal('fetch', routeFetch({ [DOCK]: () => jsonResponse(dock([approval('a1', { title: null, detail: null, reason: null, tool: null, taskTitle: null })])) }))
    const w = await mountApprovals()
    const card = w.get('[data-test="worker-approval-card"]')
    expect(card.text()).not.toContain('null')
    expect(card.text()).not.toContain('Motivo')
    expect(card.find('[data-test="worker-approval-detail"]').exists()).toBe(false)
    expect(card.text()).toContain('Um ajudante pede permissão')
  })

  it('detalhe longo vem dobrado em 6 linhas com "Mostrar mais"', async () => {
    const long = Array.from({ length: 12 }, (_, i) => `linha ${i}`).join('\n')
    vi.stubGlobal('fetch', routeFetch({ [DOCK]: () => jsonResponse(dock([approval('a1', { detail: long })])) }))
    const w = await mountApprovals()
    const detail = w.get('[data-test="worker-approval-detail"]')
    expect(detail.classes()).toContain('line-clamp-6')
    const toggle = w.get('[data-test="worker-approval-detail-toggle"]')
    expect(toggle.text()).toBe('Mostrar mais')
    await toggle.trigger('click')
    expect(detail.classes()).not.toContain('line-clamp-6')
    expect(toggle.text()).toBe('Mostrar menos')
  })

  it('detalhe curto não tem o botão', async () => {
    vi.stubGlobal('fetch', routeFetch({ [DOCK]: () => jsonResponse(dock([approval('a1')])) }))
    const w = await mountApprovals()
    expect(w.find('[data-test="worker-approval-detail-toggle"]').exists()).toBe(false)
  })
})

describe('responder', () => {
  it('Permitir envia allow e relê o dock, e o cartão some', async () => {
    let answered = false
    const bodies: unknown[] = []
    vi.stubGlobal('fetch', routeFetch({
      [DOCK]: () => jsonResponse(dock(answered ? [] : [approval('a1')])),
      [ANSWER('a1')]: (init) => { bodies.push(JSON.parse(String(init?.body))); answered = true; return receipt('a1', 'allow') },
    }))
    const w = await mountApprovals()
    await w.get('[data-test="worker-approval-allow"]').trigger('click')
    await flushPromises()
    expect(bodies).toEqual([{ decision: 'allow' }])
    expect(w.find('[data-test="worker-approval-card"]').exists()).toBe(false)
    expect(w.find('[data-test="worker-approvals"]').exists()).toBe(false)
  })

  it('Negar envia deny', async () => {
    const bodies: unknown[] = []
    vi.stubGlobal('fetch', routeFetch({
      [DOCK]: () => jsonResponse(dock([approval('a1')])),
      [ANSWER('a1')]: (init) => { bodies.push(JSON.parse(String(init?.body))); return receipt('a1', 'deny') },
    }))
    const w = await mountApprovals()
    await w.get('[data-test="worker-approval-deny"]').trigger('click')
    await flushPromises()
    expect(bodies).toEqual([{ decision: 'deny' }])
  })

  it('enquanto responde os dois botões ficam desligados e um segundo clique não envia de novo', async () => {
    let release!: () => void
    const answer = vi.fn(async () => { await new Promise<void>((resolve) => { release = resolve }); return receipt('a1', 'allow') })
    vi.stubGlobal('fetch', routeFetch({ [DOCK]: () => jsonResponse(dock([approval('a1')])), [ANSWER('a1')]: answer }))
    const w = await mountApprovals()
    await w.get('[data-test="worker-approval-allow"]').trigger('click')
    await flushPromises()
    expect(w.get('[data-test="worker-approval-allow"]').attributes('disabled')).toBeDefined()
    expect(w.get('[data-test="worker-approval-deny"]').attributes('disabled')).toBeDefined()
    await w.get('[data-test="worker-approval-deny"]').trigger('click')
    expect(answer).toHaveBeenCalledTimes(1)
    release()
    await flushPromises()
  })

  it('409 mostra "Já respondido" e o cartão some', async () => {
    let gone = false
    vi.stubGlobal('fetch', routeFetch({
      [DOCK]: () => jsonResponse(dock(gone ? [] : [approval('a1')])),
      [ANSWER('a1')]: () => { gone = true; return jsonResponse({ detail: { code: 'approval_not_open', message: 'x' } }, 409) },
    }))
    const w = await mountApprovals()
    await w.get('[data-test="worker-approval-allow"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-test="worker-approval-card"]').exists()).toBe(false)
    expect(w.get('[data-test="worker-approval-notice"]').text()).toBe('Já respondido')
  })

  it('dispatch_inactive também é "Já respondido"', async () => {
    vi.stubGlobal('fetch', routeFetch({
      [DOCK]: () => jsonResponse(dock([approval('a1')])),
      [ANSWER('a1')]: () => jsonResponse({ detail: { code: 'dispatch_inactive', message: 'x' } }, 409),
    }))
    const w = await mountApprovals()
    await w.get('[data-test="worker-approval-deny"]').trigger('click')
    await flushPromises()
    expect(w.get('[data-test="worker-approval-notice"]').text()).toBe('Já respondido')
  })

  it('o aviso "Já respondido" some sozinho', async () => {
    vi.useFakeTimers()
    vi.stubGlobal('fetch', routeFetch({
      [DOCK]: () => jsonResponse(dock([])),
      [ANSWER('a1')]: () => jsonResponse({ detail: { code: 'approval_not_open', message: 'x' } }, 409),
    }))
    const store = useOrchestrationStore(pinia)
    store.docks.c1 = dock([approval('a1')])
    const w = mount(WorkerApprovals, { props: { sessionId: 'c1' }, global: { plugins: [pinia] } })
    await w.get('[data-test="worker-approval-allow"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-test="worker-approval-notice"]').exists()).toBe(true)
    await vi.advanceTimersByTimeAsync(5000)
    expect(w.find('[data-test="worker-approval-notice"]').exists()).toBe(false)
    expect(w.find('[data-test="worker-approvals"]').exists()).toBe(false)
  })

  it('outro erro mantém o cartão, avisa e deixa tentar de novo', async () => {
    let status = 500
    vi.stubGlobal('fetch', routeFetch({
      [DOCK]: () => jsonResponse(dock([approval('a1')])),
      [ANSWER('a1')]: () => (status === 500 ? jsonResponse({ detail: 'Falhou' }, 500) : receipt('a1', 'allow')),
    }))
    const w = await mountApprovals()
    await w.get('[data-test="worker-approval-allow"]').trigger('click')
    await flushPromises()
    expect(w.get('[data-test="worker-approval-error"]').text()).toBe('Não deu para responder agora')
    expect(w.find('[data-test="worker-approval-card"]').exists()).toBe(true)
    expect(w.get('[data-test="worker-approval-allow"]').attributes('disabled')).toBeUndefined()
    status = 200
    await w.get('[data-test="worker-approval-allow"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-test="worker-approval-error"]').exists()).toBe(false)
  })
})

describe('mais de uma aberta', () => {
  const three = () => [approval('a1', { title: 'Primeira' }), approval('a2', { title: 'Segunda' }), approval('a3', { title: 'Terceira' })]

  it('mostra só a primeira e "2 mais esperando você"', async () => {
    vi.stubGlobal('fetch', routeFetch({ [DOCK]: () => jsonResponse(dock(three())) }))
    const w = await mountApprovals()
    const cards = w.findAll('[data-test="worker-approval-card"]')
    expect(cards).toHaveLength(1)
    expect(cards[0]!.text()).toContain('Primeira')
    expect(w.get('[data-test="worker-approvals-more"]').text()).toContain('2 mais esperando você')
  })

  it('com duas, "1 mais esperando você"', async () => {
    vi.stubGlobal('fetch', routeFetch({ [DOCK]: () => jsonResponse(dock(three().slice(0, 2))) }))
    const w = await mountApprovals()
    expect(w.get('[data-test="worker-approvals-more"]').text()).toContain('1 mais esperando você')
  })

  it('"Mostrar" abre todas e "Ocultar" volta a uma', async () => {
    vi.stubGlobal('fetch', routeFetch({ [DOCK]: () => jsonResponse(dock(three())) }))
    const w = await mountApprovals()
    const toggle = w.get('[data-test="worker-approvals-toggle"]')
    expect(toggle.text()).toBe('Mostrar')
    await toggle.trigger('click')
    expect(w.findAll('[data-test="worker-approval-card"]')).toHaveLength(3)
    expect(toggle.text()).toBe('Ocultar')
    await toggle.trigger('click')
    expect(w.findAll('[data-test="worker-approval-card"]')).toHaveLength(1)
  })

  it('responder a primeira traz a próxima', async () => {
    let list = three().slice(0, 2)
    vi.stubGlobal('fetch', routeFetch({
      [DOCK]: () => jsonResponse(dock(list)),
      [ANSWER('a1')]: () => { list = list.slice(1); return receipt('a1', 'allow') },
    }))
    const w = await mountApprovals()
    await w.get('[data-test="worker-approval-allow"]').trigger('click')
    await flushPromises()
    expect(w.get('[data-test="worker-approval-card"]').text()).toContain('Segunda')
    expect(w.find('[data-test="worker-approvals-more"]').exists()).toBe(false)
  })
})
