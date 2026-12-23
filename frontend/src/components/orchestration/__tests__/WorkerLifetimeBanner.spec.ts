import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import WorkerLifetimeBanner from '../WorkerLifetimeBanner.vue'
import { createAppRouter } from '../../../router'
import { useSessionsStore } from '../../../stores/sessions'
import { jsonResponse, makeSession, routeFetch } from '../../../test/factories'
import type { WorkerLifetime } from '../../../types/api'

enableAutoUnmount(afterEach)
let pinia: Pinia

const WORKER = 'GET /api/orchestration/sessions/w1/worker'
const KEEP = 'PUT /api/orchestration/dispatches/ctx_1/keep-open'

function lifetime(overrides: Partial<WorkerLifetime> = {}): WorkerLifetime {
  return {
    dispatchId: 'ctx_1',
    status: 'dispatched',
    coordinatorSessionId: 'c1',
    coordinatorTitle: 'Migrar o banco',
    releaseState: 'armed',
    autoReleaseAt: null,
    keptOpenBy: null,
    autoReleaseEnabled: true,
    ...overrides,
  }
}

function session(state: 'running' | 'idle') {
  useSessionsStore(pinia).byProject = { 1: [makeSession({ session_id: 'w1', state, orchestration_role: 'worker' })] }
}

async function mountBanner() {
  const router = createAppRouter(createMemoryHistory())
  await router.push('/sessions')
  await router.isReady()
  const wrapper = mount(WorkerLifetimeBanner, { props: { sessionId: 'w1' }, attachTo: document.body, global: { plugins: [pinia, router] } })
  await flushPromises()
  return { wrapper, router }
}

const banner = (w: ReturnType<typeof mount>) => w.find('[data-test="worker-lifetime-banner"]')

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(new Date('2026-12-09T12:00:00Z'))
  pinia = createPinia()
  setActivePinia(pinia)
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

const nowSeconds = () => Math.floor(Date.now() / 1000)

describe('faixa de vida do worker', () => {
  it('trabalhando com o fechamento automático ligado: "Fecha 2 min depois de terminar"', async () => {
    session('running')
    vi.stubGlobal('fetch', routeFetch({ [WORKER]: () => jsonResponse(lifetime()) }))
    const { wrapper } = await mountBanner()
    expect(banner(wrapper).exists()).toBe(true)
    expect(banner(wrapper).text()).toContain('Fecha 2 min depois de terminar')
    expect(banner(wrapper).attributes('data-state')).toBe('working')
    expect(wrapper.find('[data-test="worker-lifetime-keep"]').exists()).toBe(true)
  })

  it('armada em repouso: "Terminou, fecha em m:ss" e a contagem anda com o relógio', async () => {
    session('idle')
    vi.stubGlobal('fetch', routeFetch({ [WORKER]: () => jsonResponse(lifetime({ autoReleaseAt: nowSeconds() + 119 })) }))
    const { wrapper } = await mountBanner()
    expect(banner(wrapper).attributes('data-state')).toBe('armed')
    expect(banner(wrapper).text()).toContain('Terminou, fecha em 1:59')
    await vi.advanceTimersByTimeAsync(1000)
    expect(banner(wrapper).text()).toContain('fecha em 1:58')
    await vi.advanceTimersByTimeAsync(118_000)
    expect(banner(wrapper).text()).toContain('fecha em 0:00')
    // Passou da hora: nunca fica negativo, até o backend dizer que fechou.
    await vi.advanceTimersByTimeAsync(5000)
    expect(banner(wrapper).text()).toContain('fecha em 0:00')
  })

  it('a barra de progresso enche conforme o tempo passa', async () => {
    session('idle')
    vi.stubGlobal('fetch', routeFetch({ [WORKER]: () => jsonResponse(lifetime({ autoReleaseAt: nowSeconds() + 120 })) }))
    const { wrapper } = await mountBanner()
    const bar = () => wrapper.get('[data-test="worker-lifetime-progress"]')
    expect(bar().attributes('aria-valuenow')).toBe('0')
    await vi.advanceTimersByTimeAsync(60_000)
    expect(bar().attributes('aria-valuenow')).toBe('50')
    await vi.advanceTimersByTimeAsync(60_000)
    expect(bar().attributes('aria-valuenow')).toBe('100')
  })

  it('"Manter aberta" manda keep:true e passa a "Mantida aberta" com "Permitir fechar sozinha"', async () => {
    session('idle')
    let current = lifetime({ autoReleaseAt: nowSeconds() + 100 })
    const bodies: unknown[] = []
    vi.stubGlobal('fetch', routeFetch({
      [WORKER]: () => jsonResponse(current),
      [KEEP]: (init) => {
        bodies.push(JSON.parse(String(init?.body)))
        current = lifetime({ releaseState: 'retained', keptOpenBy: 'user_kept', autoReleaseAt: null })
        return jsonResponse({ dispatchId: 'ctx_1', keptOpen: true, keptOpenBy: 'user_kept', release: 'retained', autoReleaseAt: null })
      },
    }))
    const { wrapper } = await mountBanner()
    await wrapper.get('[data-test="worker-lifetime-keep"]').trigger('click')
    await flushPromises()
    expect(bodies).toEqual([{ keep: true }])
    expect(banner(wrapper).attributes('data-state')).toBe('kept')
    expect(banner(wrapper).text()).toContain('Mantida aberta')
    expect(wrapper.find('[data-test="worker-lifetime-keep"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="worker-lifetime-progress"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="worker-lifetime-allow"]').text()).toBe('Permitir fechar sozinha')
  })

  it('"Permitir fechar sozinha" manda keep:false', async () => {
    session('idle')
    let current = lifetime({ releaseState: 'retained', keptOpenBy: 'user_kept' })
    const bodies: unknown[] = []
    vi.stubGlobal('fetch', routeFetch({
      [WORKER]: () => jsonResponse(current),
      [KEEP]: (init) => {
        bodies.push(JSON.parse(String(init?.body)))
        current = lifetime({ autoReleaseAt: nowSeconds() + 120 })
        return jsonResponse({ dispatchId: 'ctx_1', keptOpen: false, keptOpenBy: null, release: 'armed', autoReleaseAt: nowSeconds() + 120 })
      },
    }))
    const { wrapper } = await mountBanner()
    await wrapper.get('[data-test="worker-lifetime-allow"]').trigger('click')
    await flushPromises()
    expect(bodies).toEqual([{ keep: false }])
    expect(banner(wrapper).attributes('data-state')).toBe('armed')
    expect(banner(wrapper).text()).toContain('fecha em 2:00')
  })

  it('mantida pelo coordenador: "Fica aberta", sem botões (a pessoa não desfaz o que o coordenador pediu)', async () => {
    session('idle')
    vi.stubGlobal('fetch', routeFetch({ [WORKER]: () => jsonResponse(lifetime({ releaseState: 'retained', keptOpenBy: 'user_requested' })) }))
    const { wrapper } = await mountBanner()
    expect(banner(wrapper).attributes('data-state')).toBe('stays')
    expect(banner(wrapper).text()).toContain('Fica aberta')
    expect(wrapper.find('[data-test="worker-lifetime-keep"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="worker-lifetime-allow"]').exists()).toBe(false)
  })

  it('nascida aberta (retida sem dono) e com o fechamento automático desligado: "Fica aberta"', async () => {
    session('idle')
    vi.stubGlobal('fetch', routeFetch({ [WORKER]: () => jsonResponse(lifetime({ releaseState: 'retained', keptOpenBy: null })) }))
    const born = await mountBanner()
    expect(banner(born.wrapper).text()).toContain('Fica aberta')
    vi.stubGlobal('fetch', routeFetch({ [WORKER]: () => jsonResponse(lifetime({ releaseState: null, autoReleaseEnabled: false })) }))
    pinia = createPinia()
    setActivePinia(pinia)
    session('idle')
    const off = await mountBanner()
    expect(banner(off.wrapper).text()).toContain('Fica aberta')
  })

  it('liberada (e fechando, ou sem saber) não mostra faixa', async () => {
    for (const releaseState of ['released', 'requested', 'release_unknown'] as const) {
      pinia = createPinia()
      setActivePinia(pinia)
      session('idle')
      vi.stubGlobal('fetch', routeFetch({ [WORKER]: () => jsonResponse(lifetime({ releaseState })) }))
      const { wrapper } = await mountBanner()
      expect(banner(wrapper).exists()).toBe(false)
    }
  })

  it('conversa que não é worker (resposta null) e falha de leitura não mostram nada', async () => {
    session('idle')
    vi.stubGlobal('fetch', routeFetch({ [WORKER]: () => jsonResponse(null) }))
    const { wrapper } = await mountBanner()
    expect(banner(wrapper).exists()).toBe(false)
    pinia = createPinia()
    setActivePinia(pinia)
    vi.stubGlobal('fetch', routeFetch({ [WORKER]: () => jsonResponse({ detail: 'x' }, 500) }))
    const failed = await mountBanner()
    expect(banner(failed.wrapper).exists()).toBe(false)
  })

  it('o selo mostra o coordenador, com link para a conversa dele', async () => {
    session('running')
    vi.stubGlobal('fetch', routeFetch({ [WORKER]: () => jsonResponse(lifetime()) }))
    const { wrapper, router } = await mountBanner()
    const link = wrapper.get('[data-test="worker-lifetime-coordinator"]')
    expect(link.text()).toBe('Ajudante de Migrar o banco')
    expect(link.element.tagName).toBe('A')
    await link.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.params.id).toBe('c1')
  })

  it('coordenador apagado: só "Worker", sem link', async () => {
    session('running')
    vi.stubGlobal('fetch', routeFetch({ [WORKER]: () => jsonResponse(lifetime({ coordinatorSessionId: null, coordinatorTitle: null })) }))
    const { wrapper } = await mountBanner()
    const seal = wrapper.get('[data-test="worker-lifetime-coordinator"]')
    expect(seal.text()).toBe('Ajudante')
    expect(seal.element.tagName).not.toBe('A')
    expect(wrapper.find('a').exists()).toBe(false)
  })

  it('o coordenador sem título mostra "Conversa sem título"', async () => {
    session('running')
    vi.stubGlobal('fetch', routeFetch({ [WORKER]: () => jsonResponse(lifetime({ coordinatorTitle: '' })) }))
    const { wrapper } = await mountBanner()
    expect(wrapper.get('[data-test="worker-lifetime-coordinator"]').text()).toBe('Ajudante de Conversa sem título')
  })

  it('o worker que volta a trabalhar troca a contagem pelo aviso do fim', async () => {
    session('idle')
    vi.stubGlobal('fetch', routeFetch({ [WORKER]: () => jsonResponse(lifetime({ autoReleaseAt: nowSeconds() + 90 })) }))
    const { wrapper } = await mountBanner()
    expect(banner(wrapper).attributes('data-state')).toBe('armed')
    useSessionsStore(pinia).find('w1')!.state = 'running'
    await flushPromises()
    expect(banner(wrapper).attributes('data-state')).toBe('working')
    expect(banner(wrapper).text()).toContain('Fecha 2 min depois de terminar')
  })

  it('"Manter aberta" que falha mostra o erro e mantém a faixa', async () => {
    session('idle')
    vi.stubGlobal('fetch', routeFetch({
      [WORKER]: () => jsonResponse(lifetime({ autoReleaseAt: nowSeconds() + 100 })),
      [KEEP]: () => jsonResponse({ detail: { code: 'dispatch_not_found', message: 'Dispatch não encontrado.' } }, 404),
    }))
    const { wrapper } = await mountBanner()
    await wrapper.get('[data-test="worker-lifetime-keep"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-test="worker-lifetime-error"]').text()).toContain('Dispatch não encontrado.')
    expect(banner(wrapper).attributes('data-state')).toBe('armed')
  })
})
