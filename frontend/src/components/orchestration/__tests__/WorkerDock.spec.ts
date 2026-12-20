import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { nextTick, ref } from 'vue'
import { createMemoryHistory } from 'vue-router'
import WorkerDock from '../WorkerDock.vue'
import * as minuteClock from '../../../minuteClock'
import { createAppRouter } from '../../../router'
import { useSessionsStore } from '../../../stores/sessions'
import { jsonResponse, makeDockRow, makeSession, routeFetch } from '../../../test/factories'
import type { CoordinatorDock, DockRow } from '../../../types/api'

enableAutoUnmount(afterEach)
let pinia: Pinia

const DOCK = 'GET /api/orchestration/sessions/c1/coordinator'
const dock = (rows: DockRow[]): CoordinatorDock => ({ rows, approvals: [], timeline: [] })

function workers(...sessions: Array<Partial<ReturnType<typeof makeSession>>>) {
  useSessionsStore(pinia).byProject = { 1: sessions.map((s) => makeSession(s)) }
}

function mountDock() {
  const router = createAppRouter(createMemoryHistory())
  return mount(WorkerDock, { props: { sessionId: 'c1' }, attachTo: document.body, global: { plugins: [pinia, router] } })
}

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

const running = (n: number) => Array.from({ length: n }, (_, i) => makeDockRow({ dispatchId: `d${i}`, sessionId: `w${i}`, title: `Task ${i}` }))
const runningSessions = (n: number) => Array.from({ length: n }, (_, i) => ({ session_id: `w${i}`, state: 'running' as const }))

describe('pílula dos workers', () => {
  it('sem linhas não mostra nada', async () => {
    vi.stubGlobal('fetch', routeFetch({ [DOCK]: () => jsonResponse(dock([])) }))
    const w = mountDock()
    await flushPromises()
    expect(w.find('[data-test="worker-dock"]').exists()).toBe(false)
    expect(w.find('[data-test="worker-dock-pill"]').exists()).toBe(false)
  })

  it('três rodando: "3 rodando"', async () => {
    workers(...runningSessions(3))
    vi.stubGlobal('fetch', routeFetch({ [DOCK]: () => jsonResponse(dock(running(3))) }))
    const w = mountDock()
    await flushPromises()
    const pill = w.get('[data-test="worker-dock-pill"]')
    expect(pill.text()).toContain('3 rodando')
    expect(pill.attributes('data-tone')).toBe('working')
  })

  it('um com pedido: "1 precisa de você" em vermelho', async () => {
    workers(...runningSessions(2))
    const rows = running(2)
    rows[1] = { ...rows[1]!, approvalsOpen: 1 }
    vi.stubGlobal('fetch', routeFetch({ [DOCK]: () => jsonResponse(dock(rows)) }))
    const w = mountDock()
    await flushPromises()
    const pill = w.get('[data-test="worker-dock-pill"]')
    expect(pill.text()).toContain('1 precisa de você')
    expect(pill.attributes('data-tone')).toBe('red')
  })

  it('404 (conversa apagada) não renderiza nada nem registra erro', async () => {
    const errors = vi.spyOn(console, 'error').mockImplementation(() => {})
    vi.stubGlobal('fetch', routeFetch({ [DOCK]: () => jsonResponse({ detail: 'Sessão não encontrada.' }, 404) }))
    const w = mountDock()
    await flushPromises()
    expect(w.find('[data-test="worker-dock"]').exists()).toBe(false)
    expect(errors).not.toHaveBeenCalled()
  })

  it('uma falha de rede mantém o que já estava na tela', async () => {
    workers(...runningSessions(1))
    let fail = false
    vi.stubGlobal('fetch', routeFetch({ [DOCK]: () => (fail ? jsonResponse({ detail: 'x' }, 500) : jsonResponse(dock(running(1)))) }))
    const w = mountDock()
    await flushPromises()
    fail = true
    await (await import('../../../stores/orchestration')).useOrchestrationStore(pinia).load('c1')
    await flushPromises()
    expect(w.find('[data-test="worker-dock-pill"]').exists()).toBe(true)
  })
})

describe('lista dos workers', () => {
  it('abre ao clicar na pílula e fecha com Esc', async () => {
    workers(...runningSessions(2))
    vi.stubGlobal('fetch', routeFetch({ [DOCK]: () => jsonResponse(dock(running(2))) }))
    const w = mountDock()
    await flushPromises()
    const pill = w.get('[data-test="worker-dock-pill"]')
    expect(pill.attributes('aria-expanded')).toBe('false')
    expect(w.find('[data-test="worker-dock-row"]').exists()).toBe(false)
    await pill.trigger('click')
    expect(pill.attributes('aria-expanded')).toBe('true')
    expect(w.findAll('[data-test="worker-dock-row"]')).toHaveLength(2)
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await flushPromises()
    expect(w.find('[data-test="worker-dock-row"]').exists()).toBe(false)
    expect(pill.attributes('aria-expanded')).toBe('false')
  })

  it('fecha com um clique fora, mas não com um clique dentro', async () => {
    workers(...runningSessions(1))
    vi.stubGlobal('fetch', routeFetch({ [DOCK]: () => jsonResponse(dock(running(1))) }))
    const w = mountDock()
    await flushPromises()
    await w.get('[data-test="worker-dock-pill"]').trigger('click')
    w.get('[data-test="worker-dock-row"]').element.dispatchEvent(new Event('pointerdown', { bubbles: true }))
    await flushPromises()
    expect(w.find('[data-test="worker-dock-row"]').exists()).toBe(true)
    document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }))
    await flushPromises()
    expect(w.find('[data-test="worker-dock-row"]').exists()).toBe(false)
  })

  it('a linha traz o título, o rótulo do estado e leva à conversa do worker', async () => {
    workers({ session_id: 'w0', state: 'idle' })
    vi.stubGlobal('fetch', routeFetch({ [DOCK]: () => jsonResponse(dock([makeDockRow({ sessionId: 'w0', title: 'Migrar o banco', agent: 'codex' })])) }))
    const w = mountDock()
    await flushPromises()
    await w.get('[data-test="worker-dock-pill"]').trigger('click')
    const row = w.get('[data-test="worker-dock-row"]')
    expect(row.text()).toContain('Migrar o banco')
    expect(row.text()).toContain('Ocioso')
    expect(row.attributes('data-state')).toBe('idle')
    expect(row.find('[aria-label="Codex"]').exists()).toBe(true)
    expect(row.get('a').attributes('href')).toBe('/sessions/w0')
  })

  it('rodando mostra a nota de progresso com a idade', async () => {
    workers({ session_id: 'w0', state: 'running' })
    const updatedAt = 1_800_000_000
    const threeMinutesLater = (updatedAt + 3 * 60) * 1000
    const now = ref(threeMinutesLater - 1)
    vi.spyOn(minuteClock, 'useMinuteClock').mockReturnValue(now)
    const note = makeDockRow({ sessionId: 'w0', progressNote: 'Rodando a suíte', progressUpdatedAt: updatedAt })
    vi.stubGlobal('fetch', routeFetch({ [DOCK]: () => jsonResponse(dock([note])) }))
    const w = mountDock()
    await flushPromises()
    await w.get('[data-test="worker-dock-pill"]').trigger('click')
    const row = w.get('[data-test="worker-dock-row"]')
    expect(row.text()).toContain('há 2 min')

    now.value = threeMinutesLater
    await nextTick()
    expect(row.text()).toContain('Rodando a suíte')
    expect(row.text()).toContain('há 3 min')
  })

  it('Parar chama a rota, mostra "Parando…" e relê o dock', async () => {
    workers({ session_id: 'w0', state: 'running' })
    let stopped = false
    let release: (() => void) | undefined
    const calls: string[] = []
    vi.stubGlobal('fetch', routeFetch({
      [DOCK]: () => jsonResponse(dock(stopped ? [] : [makeDockRow({ dispatchId: 'ctx_9', sessionId: 'w0' })])),
      'POST /api/orchestration/dispatches/ctx_9/stop': async () => {
        calls.push('stop')
        await new Promise<void>((resolve) => { release = resolve })
        stopped = true
        return jsonResponse({ dispatchId: 'ctx_9', state: 'stopped', alreadySettled: false })
      },
    }))
    const w = mountDock()
    await flushPromises()
    await w.get('[data-test="worker-dock-pill"]').trigger('click')
    await w.get('[data-test="worker-dock-stop"]').trigger('click')
    await flushPromises()
    expect(calls).toEqual(['stop'])
    expect(w.get('[data-test="worker-dock-row"]').text()).toContain('Parando…')
    expect(w.find('[data-test="worker-dock-stop"]').exists()).toBe(false)
    release!()
    await flushPromises()
    expect(w.find('[data-test="worker-dock"]').exists()).toBe(false)
  })

  it('Parar de um worker já parado (409) diz "Já parado"', async () => {
    workers({ session_id: 'w0', state: 'idle' })
    vi.stubGlobal('fetch', routeFetch({
      [DOCK]: () => jsonResponse(dock([makeDockRow({ dispatchId: 'ctx_9', sessionId: 'w0' })])),
      'POST /api/orchestration/dispatches/ctx_9/stop': () => jsonResponse({ detail: { code: 'dispatch_inactive', message: 'x' } }, 409),
    }))
    const w = mountDock()
    await flushPromises()
    await w.get('[data-test="worker-dock-pill"]').trigger('click')
    await w.get('[data-test="worker-dock-stop"]').trigger('click')
    await flushPromises()
    expect(w.get('[data-test="worker-dock-error"]').text()).toBe('Já parado')
    // A linha segue na lista e dá para tentar de novo.
    expect(w.find('[data-test="worker-dock-stop"]').exists()).toBe(true)
  })

  it('outro erro ao parar diz "Não dá para parar agora"', async () => {
    workers({ session_id: 'w0', state: 'idle' })
    vi.stubGlobal('fetch', routeFetch({
      [DOCK]: () => jsonResponse(dock([makeDockRow({ dispatchId: 'ctx_9', sessionId: 'w0' })])),
      'POST /api/orchestration/dispatches/ctx_9/stop': () => jsonResponse({ detail: 'Falhou' }, 500),
    }))
    const w = mountDock()
    await flushPromises()
    await w.get('[data-test="worker-dock-pill"]').trigger('click')
    await w.get('[data-test="worker-dock-stop"]').trigger('click')
    await flushPromises()
    expect(w.get('[data-test="worker-dock-error"]').text()).toBe('Não dá para parar agora')
  })
})

describe('falhas', () => {
  const failed = (id: string, extra: Partial<DockRow> = {}) =>
    makeDockRow({ dispatchId: id, sessionId: null, workerState: 'failed', dispatchStatus: 'failed', failedAt: 1, lastFailure: 'x', ...extra })

  it('a pílula conta as falhas e a lista oferece "Limpar" na linha, não "Parar"', async () => {
    vi.stubGlobal('fetch', routeFetch({ [DOCK]: () => jsonResponse(dock([failed('f1'), failed('f2', { dispatchStatus: 'circuit_broken', workerState: null })])) }))
    const w = mountDock()
    await flushPromises()
    const pill = w.get('[data-test="worker-dock-pill"]')
    expect(pill.text()).toContain('2 falharam')
    expect(pill.attributes('data-tone')).toBe('red')
    await pill.trigger('click')
    expect(w.findAll('[data-test="worker-dock-clear"]')).toHaveLength(2)
    expect(w.find('[data-test="worker-dock-stop"]').exists()).toBe(false)
  })

  it('Limpar tira a falha pela rota do Dispatch e relê', async () => {
    let cleared = false
    const calls: string[] = []
    vi.stubGlobal('fetch', routeFetch({
      [DOCK]: () => jsonResponse(dock(cleared ? [] : [failed('f1')])),
      'POST /api/orchestration/dispatches/f1/clear': () => { calls.push('clear'); cleared = true; return jsonResponse({ cleared: true }) },
    }))
    const w = mountDock()
    await flushPromises()
    await w.get('[data-test="worker-dock-pill"]').trigger('click')
    await w.get('[data-test="worker-dock-clear"]').trigger('click')
    await flushPromises()
    expect(calls).toEqual(['clear'])
    expect(w.find('[data-test="worker-dock"]').exists()).toBe(false)
  })

  it('"Limpar falhas" no cabeçalho só aparece com falha e usa a rota da conversa', async () => {
    workers({ session_id: 'w1', state: 'running' })
    let cleared = false
    const calls: string[] = []
    const live = makeDockRow({ dispatchId: 'live', sessionId: 'w1' })
    vi.stubGlobal('fetch', routeFetch({
      [DOCK]: () => jsonResponse(dock(cleared ? [live] : [live, failed('f1')])),
      'POST /api/orchestration/sessions/c1/clear-failed': () => { calls.push('clear-failed'); cleared = true; return jsonResponse({ cleared: 1 }) },
    }))
    const w = mountDock()
    await flushPromises()
    await w.get('[data-test="worker-dock-pill"]').trigger('click')
    expect(w.get('[data-test="worker-dock-list"]').text()).toContain('Workers')
    await w.get('[data-test="worker-dock-clear-failed"]').trigger('click')
    await flushPromises()
    expect(calls).toEqual(['clear-failed'])
    expect(w.find('[data-test="worker-dock-clear-failed"]').exists()).toBe(false)
    expect(w.findAll('[data-test="worker-dock-row"]')).toHaveLength(1)
  })

  it('sem falhas não há "Limpar falhas"', async () => {
    workers(...runningSessions(1))
    vi.stubGlobal('fetch', routeFetch({ [DOCK]: () => jsonResponse(dock(running(1))) }))
    const w = mountDock()
    await flushPromises()
    await w.get('[data-test="worker-dock-pill"]').trigger('click')
    expect(w.find('[data-test="worker-dock-clear-failed"]').exists()).toBe(false)
  })

  it('o abandonado vira "Parou inesperadamente" e também se limpa', async () => {
    vi.stubGlobal('fetch', routeFetch({ [DOCK]: () => jsonResponse(dock([failed('f1', { workerState: 'abandoned' })])) }))
    const w = mountDock()
    await flushPromises()
    await w.get('[data-test="worker-dock-pill"]').trigger('click')
    const row = w.get('[data-test="worker-dock-row"]')
    expect(row.text()).toContain('Parou inesperadamente')
    expect(row.attributes('data-tone')).toBe('red')
    expect(row.find('[data-test="worker-dock-clear"]').exists()).toBe(true)
  })
})
