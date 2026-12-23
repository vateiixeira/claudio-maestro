import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import StartView from '../StartView.vue'
import { createAppRouter } from '../../router'
import { localDay } from '../../deliveries'
import { clockNow } from '../../minuteClock'
import { useBotsStore } from '../../stores/bots'
import { useDeliveriesStore } from '../../stores/deliveries'
import { useProjectsStore } from '../../stores/projects'
import { useSessionsStore } from '../../stores/sessions'
import { jsonResponse, makeBotOverview, makeDelivery, makeProject, makeSession, routeFetch } from '../../test/factories'
import type { DeliveriesDay, Delivery } from '../../types/api'

enableAutoUnmount(afterEach)
let pinia: Pinia

const TODAY = localDay()
const DELIVERIES_URL = `GET /api/deliveries?date=${TODAY}`
const NOW = Math.floor(Date.now() / 1000)

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  const projects = useProjectsStore(pinia)
  projects.projects = [makeProject({ id: 2, name: 'Loja' }), makeProject({ id: 3, name: 'API', path: '/api' })]
  projects.loaded = true
})
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks() })

function day(deliveries: Delivery[] = [], overrides: Partial<DeliveriesDay> = {}): DeliveriesDay {
  return { date: TODAY, agent_enabled: false, deliveries, in_progress: [], prev_day: null, next_day: null, ...overrides }
}

function routes(extra: Record<string, (init?: RequestInit) => Response | Promise<Response>> = {}) {
  return routeFetch({
    [DELIVERIES_URL]: () => jsonResponse(day()),
    ...extra,
  })
}

async function mountStart(path = '/inicio') {
  const router = createAppRouter(createMemoryHistory())
  await router.push(path)
  const wrapper = mount(StartView, { global: { plugins: [pinia, router] } })
  await flushPromises()
  return { wrapper, router }
}

/** Today at hh:mm, local time, in seconds. */
function todayAt(hour: number, minute = 0): number {
  const d = new Date()
  return Math.floor(new Date(d.getFullYear(), d.getMonth(), d.getDate(), hour, minute).getTime() / 1000)
}

describe('cabeçalho', () => {
  it('não tem o formulário de objetivo para agente nem o atalho para tarefas', async () => {
    vi.stubGlobal('fetch', routes())
    const { wrapper } = await mountStart()
    expect(wrapper.get('h1').text()).toBe('Início')
    expect(wrapper.find('form').exists()).toBe(false)
    expect(wrapper.find('textarea').exists()).toBe(false)
    expect(wrapper.find('[data-test="goal-submit"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="goal-project"]').exists()).toBe(false)
    expect(wrapper.find('a[href="/tarefas"]').exists()).toBe(false)
  })

  it('não chama as APIs de tarefas, decisões, avisos nem agentes', async () => {
    const fetch = routes()
    vi.stubGlobal('fetch', fetch)
    await mountStart()
    const urls = fetch.mock.calls.map((c) => String(c[0]))
    expect(urls.filter((u) => /^\/api\/(tasks|decisions|agent-notices|agents|routines)/.test(u))).toEqual([])
  })
})

describe('Espera você', () => {
  it('worker em repouso não entra em nenhuma das duas listas', async () => {
    useSessionsStore(pinia).setForProject(2, [
      makeSession({ session_id: 'wr', project_id: 2, orchestration_role: 'worker', display_state: 'waiting', state: 'idle', unread: false }),
      makeSession({ session_id: 'a', project_id: 2, unread: true }),
    ])
    vi.stubGlobal('fetch', routes())
    const { wrapper } = await mountStart()
    expect(wrapper.get('[data-test="start-waiting-count"]').text()).toBe('1')
    expect(wrapper.find('[data-test="start-answered"]').exists()).toBe(false)
  })

  it('o título e a seção contam o mesmo: só o que pede algo ou tem novidade', async () => {
    useSessionsStore(pinia).setForProject(2, [
      makeSession({ session_id: 'a', project_id: 2, unread: true }),
      makeSession({ session_id: 'b', project_id: 2 }),
    ])
    useSessionsStore(pinia).loaded = true
    vi.stubGlobal('fetch', routes())
    const { wrapper } = await mountStart()
    expect(wrapper.get('[data-test="start-headline"]').text()).toBe('1 conversa espera você')
    const section = wrapper.get('[data-test="start-with-you"]')
    expect(section.get('h2').text()).toBe('Espera você')
    expect(section.get('[data-test="start-waiting-count"]').text()).toBe('1')
    expect(section.get('[data-test="start-row-reason"]').text()).toBe('Resposta nova')
  })

  it('as que só responderam ficam em "Já responderam", com a pausa e a contagem própria', async () => {
    useSessionsStore(pinia).setForProject(2, [
      makeSession({ session_id: 'quiet', project_id: 2, title: 'Só parou', last_activity_at: NOW - 60, closure_verdict: 'user_action' }),
      makeSession({ session_id: 'asks', project_id: 2, title: 'Pede você', last_activity_at: NOW - 3000, unread: true }),
      makeSession({ session_id: 'rev', project_id: 2, title: 'Para revisar', mark: 'review' }),
      makeSession({ session_id: 'hold', project_id: 2, title: 'Em espera', mark: 'on_hold' }),
      makeSession({ session_id: 'gone', project_id: 2, title: 'Descartada', mark: 'discarded' }),
      makeSession({ session_id: 'run', project_id: 2, title: 'Rodando', display_state: 'running', state: 'running' }),
    ])
    vi.stubGlobal('fetch', routes())
    const { wrapper } = await mountStart()
    expect(wrapper.findAll('[data-test="start-waiting"]').map((r) => r.attributes('href'))).toEqual(['/sessions/asks'])
    const answered = wrapper.get('[data-test="start-answered"]')
    expect(answered.get('h2').text()).toBe('Já responderam')
    expect(answered.get('[data-test="start-answered-count"]').text()).toBe('1')
    const rows = answered.findAll('[data-test="start-answered-row"]')
    expect(rows.map((r) => r.attributes('href'))).toEqual(['/sessions/quiet'])
    expect(rows[0]!.text()).toContain('Passo seu para fechar')
    expect(rows[0]!.get('[data-shape]').attributes('data-shape')).toBe('rest')
    expect(answered.find('.text-secondary, .text-secondary-soft').exists()).toBe(false)
  })

  it('conta os itens de bots no título e na seção, com um link para a Caixa', async () => {
    const bots = useBotsStore(pinia)
    bots.settings.enabled = true
    bots.overview = { b1: makeBotOverview({ botId: 'b1', needsYou: 1 }) }
    useSessionsStore(pinia).setForProject(2, [makeSession({ session_id: 'a', project_id: 2, unread: true }), makeSession({ session_id: 'b', project_id: 2, pending_kind: 'question', state: 'awaiting_decision' })])
    useSessionsStore(pinia).loaded = true
    vi.stubGlobal('fetch', routes())
    const { wrapper } = await mountStart()
    expect(wrapper.get('[data-test="start-headline"]').text()).toBe('2 conversas e 1 item esperam você')
    expect(wrapper.get('[data-test="start-waiting-count"]').text()).toBe('3')
    const items = wrapper.get('[data-test="start-waiting-items"]')
    expect(items.text()).toBe('1 item de bot para responder')
    expect(items.attributes('href')).toBe('/inbox?aba=pede-voce')
  })

  it('mostra no máximo 8 e leva à Caixa para o resto', async () => {
    useSessionsStore(pinia).setForProject(2, Array.from({ length: 10 }, (_, i) => makeSession({ session_id: `w${i}`, project_id: 2, unread: true, title: `Conversa ${i}`, last_activity_at: NOW - i * 60 })))
    vi.stubGlobal('fetch', routes())
    const { wrapper } = await mountStart()
    expect(wrapper.findAll('[data-test="start-waiting"]')).toHaveLength(8)
    const more = wrapper.get('[data-test="start-waiting-more"]')
    expect(more.text()).toBe('Mais 2 conversas')
    expect(more.attributes('href')).toBe('/inbox?aba=pede-voce')
  })

  it('"Já responderam" encolhe quando há o que responder e leva ao mesmo filtro em Conversas', async () => {
    const answered = Array.from({ length: 10 }, (_, i) => makeSession({ session_id: `q${i}`, project_id: 2, last_activity_at: NOW - i * 60 }))
    const asking = Array.from({ length: 6 }, (_, i) => makeSession({ session_id: `w${i}`, project_id: 2, unread: true, last_activity_at: NOW - i * 60 }))
    useSessionsStore(pinia).setForProject(2, [...answered, ...asking])
    vi.stubGlobal('fetch', routes())
    const { wrapper } = await mountStart()
    expect(wrapper.findAll('[data-test="start-answered-row"]')).toHaveLength(3)
    const more = wrapper.get('[data-test="start-answered-more"]')
    expect(more.text()).toBe('Mais 7 conversas')
    expect(more.attributes('href')).toBe('/sessions?estado=ja-responderam')
  })

  it('sem nada esperando, diz isso em vez de ficar vazia', async () => {
    vi.stubGlobal('fetch', routes())
    const { wrapper } = await mountStart()
    expect(wrapper.get('[data-test="start-with-you"]').text()).toContain('Nada espera você agora.')
  })
})

describe('Em andamento', () => {
  it('lista uma linha por conversa em execução, com a atividade, e leva ao Painel', async () => {
    useSessionsStore(pinia).setForProject(2, [
      makeSession({ session_id: 'r1', project_id: 2, title: 'Rodando um', display_state: 'running', state: 'running', last_action: 'Bash: npm test' }),
      makeSession({ session_id: 'r2', project_id: 2, title: 'Rodando dois', display_state: 'running', state: 'running', last_action: 'Edit: a.ts' }),
      makeSession({ session_id: 'w', project_id: 2, title: 'Esperando' }),
      makeSession({ session_id: 'gone', project_id: 2, title: 'Descartada rodando', display_state: 'running', state: 'running', mark: 'discarded' }),
    ])
    vi.stubGlobal('fetch', routes())
    const { wrapper } = await mountStart()
    const rows = wrapper.findAll('[data-test="start-running"]')
    expect(rows).toHaveLength(2)
    expect(rows.every((r) => r.find('[data-test="session-activity"]').exists())).toBe(true)
    expect(rows[0]!.attributes('href')).toMatch(/^\/sessions\/r[12]$/)
    const link = wrapper.findAll('a').find((a) => a.text() === 'Ver no Painel')
    expect(link?.attributes('href')).toBe('/dashboard')
    expect(wrapper.get('[data-test="start-running-section"]').text()).toContain('Em andamento')
  })

  it('mostra no máximo 8 e um link para o resto', async () => {
    useSessionsStore(pinia).setForProject(2, Array.from({ length: 9 }, (_, i) => makeSession({ session_id: `r${i}`, project_id: 2, display_state: 'running', state: 'running', last_action: 'Edit: a.ts' })))
    vi.stubGlobal('fetch', routes())
    const { wrapper } = await mountStart()
    expect(wrapper.findAll('[data-test="start-running"]')).toHaveLength(8)
    const more = wrapper.get('[data-test="start-running-more"]')
    expect(more.text()).toBe('Mais 1 em andamento')
    expect(more.attributes('href')).toBe('/dashboard')
  })

  it('sem nenhuma em execução, avisa', async () => {
    vi.stubGlobal('fetch', routes())
    const { wrapper } = await mountStart()
    expect(wrapper.get('[data-test="start-running-section"]').text()).toContain('Nenhuma conversa em execução.')
  })
})

describe('Entregue hoje', () => {
  const seven = () => Array.from({ length: 7 }, (_, i) => makeDelivery({
    id: i + 1,
    title: `Entrega ${i + 1}`,
    finished_at: todayAt(8 + i, 10),
    project_id: i % 2 ? 3 : 2,
    project_name: i % 2 ? 'API' : 'Loja',
    session_id: `s${i + 1}`,
  }))

  it('chama as entregas de hoje ao montar e solta o dia ao desmontar', async () => {
    const fetch = routes()
    vi.stubGlobal('fetch', fetch)
    const { wrapper } = await mountStart()
    expect(fetch.mock.calls.filter((c) => c[0] === `/api/deliveries?date=${TODAY}`)).toHaveLength(1)
    const store = useDeliveriesStore(pinia)
    expect(store.date).toBe(TODAY)
    wrapper.unmount()
    expect(store.date).toBeNull()
  })

  it('quando o dia vira com a tela aberta, recarrega as entregas do dia novo', async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    try {
      vi.setSystemTime(new Date(2026, 10, 17, 23, 59, 40))
      clockNow.value = Date.now()
      const urls: string[] = []
      const calls = { get value() { return urls.filter((u) => u.startsWith('/api/deliveries')) } }
      vi.stubGlobal('fetch', vi.fn((input: string) => {
        urls.push(input)
        if (!input.startsWith('/api/deliveries')) return Promise.resolve(jsonResponse([]))
        const date = new URL(input, 'http://x').searchParams.get('date')
        return Promise.resolve(jsonResponse(day([], { date: date ?? undefined })))
      }))
      const { wrapper } = await mountStart()
      expect(calls.value).toEqual(['/api/deliveries?date=2026-11-17'])
      vi.setSystemTime(new Date(2026, 10, 18, 0, 0, 10))
      clockNow.value = Date.now()
      await flushPromises()
      expect(calls.value).toEqual(['/api/deliveries?date=2026-11-17', '/api/deliveries?date=2026-11-18'])
      expect(useDeliveriesStore(pinia).date).toBe('2026-11-18')
      wrapper.unmount()
    } finally {
      vi.useRealTimers()
      clockNow.value = Date.now()
    }
  })

  it('mostra as quatro mais recentes em ordem de horário e o link para as demais', async () => {
    vi.stubGlobal('fetch', routes({ [DELIVERIES_URL]: () => jsonResponse(day(seven().reverse())) }))
    const { wrapper } = await mountStart()
    const rows = wrapper.findAll('[data-test="start-delivered"]')
    expect(rows.map((r) => r.text())).toEqual([
      expect.stringContaining('Entrega 4'), expect.stringContaining('Entrega 5'), expect.stringContaining('Entrega 6'), expect.stringContaining('Entrega 7'),
    ])
    expect(rows[0]!.text()).toContain('11:10')
    expect(rows[0]!.text()).toContain('API')
    expect(rows[0]!.attributes('href')).toBe('/sessions/s4')
    const more = wrapper.get('[data-test="start-delivered-more"]')
    expect(more.text()).toBe('Mais 3 entregas de hoje')
    expect(more.attributes('href')).toBe('/entregas')
    expect(wrapper.get('[data-test="start-delivered-section"]').text()).toContain('7 em 2 projetos')
  })

  it('usa o título do resumo quando existe', async () => {
    vi.stubGlobal('fetch', routes({ [DELIVERIES_URL]: () => jsonResponse(day([makeDelivery({ title: 'Original', summary_title: 'Título do resumo', finished_at: todayAt(9) })])) }))
    const { wrapper } = await mountStart()
    expect(wrapper.get('[data-test="start-delivered"]').text()).toContain('Título do resumo')
    expect(wrapper.find('[data-test="start-delivered-more"]').exists()).toBe(false)
  })

  it('sem entregas, diz que nada foi entregue', async () => {
    vi.stubGlobal('fetch', routes())
    const { wrapper } = await mountStart()
    expect(wrapper.get('[data-test="start-delivered-section"]').text()).toContain('Nada entregue hoje ainda.')
  })

  it('não mostra as entregas de outro dia que a tela Entregas deixou na loja', async () => {
    const store = useDeliveriesStore(pinia)
    store.day = day([makeDelivery({ title: 'Do dia errado' })], { date: '2020-01-01' })
    store.date = '2020-01-01'
    let release!: (r: Response) => void
    const pending = new Promise<Response>((resolve) => { release = resolve })
    vi.stubGlobal('fetch', routes({ [DELIVERIES_URL]: () => pending }))
    const { wrapper } = await mountStart()
    expect(wrapper.text()).not.toContain('Do dia errado')
    expect(wrapper.find('[data-test="start-delivered"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="start-delivered-section"] [role="status"]').exists()).toBe(true)
    release(jsonResponse(day([makeDelivery({ title: 'De hoje', finished_at: todayAt(9) })])))
    await flushPromises()
    expect(wrapper.text()).toContain('De hoje')
    expect(store.date).toBe(TODAY)
  })

  it('falha mostra o erro e deixa tentar de novo', async () => {
    let calls = 0
    const fetch = routes({
      [DELIVERIES_URL]: () => (++calls === 1 ? jsonResponse({ detail: 'Banco travado.' }, 500) : jsonResponse(day([makeDelivery({ title: 'Voltou', finished_at: todayAt(9) })]))),
    })
    vi.stubGlobal('fetch', fetch)
    const { wrapper } = await mountStart()
    expect(wrapper.get('[data-test="start-deliveries-error"]').text()).toContain('Banco travado.')
    expect(wrapper.find('[data-test="start-delivered"]').exists()).toBe(false)
    await wrapper.get('[data-test="start-deliveries-retry"]').trigger('click')
    await flushPromises()
    expect(fetch.mock.calls.filter((c) => c[0] === `/api/deliveries?date=${TODAY}`)).toHaveLength(2)
    expect(wrapper.find('[data-test="start-deliveries-error"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('Voltou')
  })
})
