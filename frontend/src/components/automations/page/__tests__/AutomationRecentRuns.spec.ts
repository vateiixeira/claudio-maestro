import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import AutomationRecentRuns from '../AutomationRecentRuns.vue'
import { createAppRouter } from '../../../../router'
import { useAutomationsStore } from '../../../../stores/automations'
import { jsonResponse, makeAutomationRun, routeFetch } from '../../../../test/factories'

enableAutoUnmount(afterEach)
afterEach(() => vi.unstubAllGlobals())

const NOW = new Date(2026, 11, 16, 10, 0, 0).getTime()
let urls: string[]

async function mountRuns(runs: ReturnType<typeof makeAutomationRun>[], nextCursor: string | null = null) {
  urls = []
  vi.stubGlobal('fetch', routeFetch({
    'GET /api/automations/a1/runs?limit=8': () => { urls.push('runs'); return jsonResponse({ runs, nextCursor }) },
  }))
  const router = createAppRouter(createMemoryHistory())
  await router.push('/')
  const wrapper = mount(AutomationRecentRuns, { props: { automationId: 'a1', now: NOW }, global: { plugins: [router] } })
  await flushPromises()
  return wrapper
}

beforeEach(() => setActivePinia(createPinia()))

describe('AutomationRecentRuns', () => {
  it('lista os runs com status, gatilho e quando, cada um levando à página do run', async () => {
    const wrapper = await mountRuns([
      makeAutomationRun({ id: 'r2', status: 'dispatch_failed', trigger: 'manual', startedAt: NOW - 5 * 60_000 }),
      makeAutomationRun({ id: 'r1', status: 'completed', trigger: 'scheduled', startedAt: NOW - 2 * 3600_000 }),
    ])
    expect(wrapper.get('[data-test="recent-runs-title"]').text()).toBe('Execuções recentes')
    const rows = wrapper.findAll('[data-test="recent-run"]')
    expect(rows.map((r) => r.attributes('href'))).toEqual(['/automacoes/runs/r2', '/automacoes/runs/r1'])
    expect(rows[0]!.text()).toContain('Falhou')
    expect(rows[0]!.text()).toContain('A pedido')
    expect(rows[0]!.text()).toContain('há 5 min')
    expect(rows[1]!.text()).toContain('Deu certo')
    expect(rows[1]!.text()).toContain('Agendada')
  })

  it('pede só os 8 mais recentes', async () => {
    await mountRuns([makeAutomationRun()])
    expect(urls).toEqual(['runs'])
  })

  it('o link para todos os runs leva ao histórico, com a contagem', async () => {
    const wrapper = await mountRuns([makeAutomationRun({ id: 'r1' }), makeAutomationRun({ id: 'r2' })])
    const link = wrapper.get('[data-test="automation-all-runs"]')
    expect(link.text()).toBe('Todas as 2 execuções')
    expect(link.attributes('href')).toBe('/automacoes/a1/runs')
  })

  it('com um run só, o link fica no singular', async () => {
    const wrapper = await mountRuns([makeAutomationRun({ id: 'r1' })])
    expect(wrapper.get('[data-test="automation-all-runs"]').text()).toBe('Ver a execução')
  })

  it('com mais runs do que cabem, a contagem leva um mais', async () => {
    const runs = Array.from({ length: 8 }, (_, i) => makeAutomationRun({ id: `r${i}` }))
    const wrapper = await mountRuns(runs, 'next')
    expect(wrapper.get('[data-test="automation-all-runs"]').text()).toBe('Todas as 8+ execuções')
  })

  it('sem runs não desenha nada', async () => {
    const wrapper = await mountRuns([])
    expect(wrapper.find('[data-test="recent-runs"]').exists()).toBe(false)
  })

  it('lê de novo quando a lista de automações muda', async () => {
    const wrapper = await mountRuns([makeAutomationRun()])
    useAutomationsStore().version++
    await flushPromises()
    expect(urls).toHaveLength(2)
    expect(wrapper.find('[data-test="recent-runs"]').exists()).toBe(true)
  })
})
