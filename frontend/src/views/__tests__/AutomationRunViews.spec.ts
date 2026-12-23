import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import { createAppRouter } from '../../router'
import { jsonResponse, makeAutomation, makeAutomationRun, routeFetch } from '../../test/factories'

enableAutoUnmount(afterEach)
afterEach(() => vi.unstubAllGlobals())
beforeEach(() => setActivePinia(createPinia()))

async function open(path: string) {
  vi.stubGlobal('fetch', routeFetch({
    'GET /api/automations': () => jsonResponse({ automations: [makeAutomation()], firedWaits: [] }),
    'GET /api/automations/a1/runs?limit=25': () => jsonResponse({ runs: [makeAutomationRun({ id: 'r1', title: 'Resumo diário #1' })], nextCursor: null }),
    'GET /api/automations/runs/r1': () => jsonResponse({ run: makeAutomationRun({ id: 'r1', runNumber: 1, outputSnapshot: 'Pronto.' }) }),
  }))
  const router = createAppRouter(createMemoryHistory())
  await router.push(path)
  const wrapper = mount({ template: '<RouterView />' }, { global: { plugins: [router] } })
  await flushPromises()
  return wrapper
}

describe('telas dos runs', () => {
  it('o histórico lê a automação e lista os runs', async () => {
    const wrapper = await open('/automacoes/a1/runs')
    expect(wrapper.find('[data-test="automation-runs-page"]').exists()).toBe(true)
    expect(wrapper.get('[data-test="history-name"]').text()).toBe('Resumo diário')
    expect(wrapper.findAll('[data-test="history-run"]')).toHaveLength(1)
  })

  it('a página do run mostra o run', async () => {
    const wrapper = await open('/automacoes/runs/r1')
    expect(wrapper.find('[data-test="automation-run-page"]').exists()).toBe(true)
    expect(wrapper.get('[data-test="run-title"]').text()).toBe('Execução 1')
    expect(wrapper.get('[data-test="run-output-body"]').text()).toBe('Pronto.')
  })
})
