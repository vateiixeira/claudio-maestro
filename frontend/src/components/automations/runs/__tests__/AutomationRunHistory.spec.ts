import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import AutomationRunHistory from '../AutomationRunHistory.vue'
import { createAppRouter } from '../../../../router'
import { useAutomationsStore } from '../../../../stores/automations'
import { jsonResponse, makeAutomation, makeAutomationRun, routeFetch } from '../../../../test/factories'
import type { AutomationRun } from '../../../../types/automations'

enableAutoUnmount(afterEach)
afterEach(() => vi.unstubAllGlobals())

const NOW = new Date(2026, 11, 16, 10, 0, 0).getTime()
const at = (day: number, hour: number, minute = 0) => new Date(2026, 11, day, hour, minute, 0).getTime()

let urls: string[]
beforeEach(() => {
  setActivePinia(createPinia())
  urls = []
})

const runs = (from: number, to: number): AutomationRun[] =>
  Array.from({ length: to - from + 1 }, (_, i) => makeAutomationRun({ id: `r${to - i}`, runNumber: to - i, title: `Resumo diário #${to - i}`, scheduledFor: at(16, 9) }))

type Pages = Record<string, { runs: AutomationRun[]; nextCursor: string | null }>

async function mountHistory(pages: Pages, options: { known?: boolean } = {}) {
  const store = useAutomationsStore()
  store.automations = options.known === false ? [] : [makeAutomation()]
  store.loaded = true
  const handlers: Record<string, () => Response> = {}
  for (const [query, page] of Object.entries(pages)) {
    handlers[`GET /api/automations/a1/runs?${query}`] = () => { urls.push(query); return jsonResponse(page) }
  }
  vi.stubGlobal('fetch', routeFetch(handlers))
  const router = createAppRouter(createMemoryHistory())
  await router.push('/')
  await router.push('/automacoes/a1/runs')
  const wrapper = mount(AutomationRunHistory, { props: { automationId: 'a1', now: NOW }, global: { plugins: [router] } })
  await flushPromises()
  return { wrapper, router }
}

describe('AutomationRunHistory', () => {
  it('lista os runs com título, horário agendado e resultado, cada um levando à página do run', async () => {
    const { wrapper } = await mountHistory({
      'limit=25': {
        runs: [
          makeAutomationRun({ id: 'r2', runNumber: 2, title: 'Resumo diário #2', status: 'dispatch_failed', scheduledFor: at(16, 9) }),
          makeAutomationRun({ id: 'r1', title: 'Resumo diário #1', status: 'completed', scheduledFor: at(15, 17, 30) }),
        ],
        nextCursor: null,
      },
    })
    expect(wrapper.get('[data-test="history-columns"]').text()).toContain('Execução')
    expect(wrapper.get('[data-test="history-columns"]').text()).toContain('Resultado')
    const rows = wrapper.findAll('[data-test="history-run"]')
    expect(rows.map((r) => r.attributes('href'))).toEqual(['/automacoes/runs/r2', '/automacoes/runs/r1'])
    expect(rows[0]!.get('[data-test="history-run-title"]').text()).toBe('Execução 2')
    expect(rows[0]!.get('[data-test="history-run-time"]').text()).toBe('09h')
    expect(rows[0]!.get('[data-test="history-run-result"]').text()).toBe('Falhou')
    expect(rows[0]!.attributes('data-status')).toBe('dispatch_failed')
    expect(rows[1]!.get('[data-test="history-run-time"]').text()).toBe('15 dez, 17:30')
    expect(rows[1]!.get('[data-test="history-run-result"]').text()).toBe('Deu certo')
  })

  it('sem título, usa o número do run', async () => {
    const { wrapper } = await mountHistory({ 'limit=25': { runs: [makeAutomationRun({ id: 'r1', runNumber: 4, title: null })], nextCursor: null } })
    expect(wrapper.get('[data-test="history-run-title"]').text()).toBe('Execução 4')
  })

  it('o resumo conta os runs e os concluídos', async () => {
    const { wrapper } = await mountHistory({
      'limit=25': {
        runs: [
          makeAutomationRun({ id: 'r3', status: 'completed' }),
          makeAutomationRun({ id: 'r2', status: 'dispatch_failed' }),
          makeAutomationRun({ id: 'r1', status: 'completed' }),
        ],
        nextCursor: null,
      },
    })
    expect(wrapper.get('[data-test="history-summary"]').text()).toBe('3 execuções, 2 deram certo')
    expect(wrapper.find('[data-test="history-more"]').exists()).toBe(false)
    // How they ended, side by side, with the count written.
    expect(wrapper.findAll('[data-test="history-results"] [data-test="bar-row"]').map((r) => r.text())).toEqual(['Deu certo2', 'Falhou1'])
  })

  it('quando todas terminaram do mesmo jeito, não há o que comparar', async () => {
    const { wrapper } = await mountHistory({ 'limit=25': { runs: runs(1, 3), nextCursor: null } })
    expect(wrapper.find('[data-test="history-results"]').exists()).toBe(false)
  })

  it('pede 25 por página; "Carregar mais" segue o cursor e junta a página nova', async () => {
    const { wrapper } = await mountHistory({
      'limit=25': { runs: runs(6, 30), nextCursor: 'c1' },
      'limit=25&cursor=c1': { runs: runs(1, 5), nextCursor: null },
    })
    expect(wrapper.findAll('[data-test="history-run"]')).toHaveLength(25)
    expect(wrapper.get('[data-test="history-summary"]').text()).toBe('25+ execuções, 25 deram certo')
    const more = wrapper.get('[data-test="history-more"]')
    expect(more.text()).toBe('Carregar mais')
    await more.trigger('click')
    await flushPromises()
    expect(urls).toEqual(['limit=25', 'limit=25&cursor=c1'])
    expect(wrapper.findAll('[data-test="history-run"]')).toHaveLength(30)
    expect(wrapper.get('[data-test="history-summary"]').text()).toBe('30 execuções, 30 deram certo')
    expect(wrapper.find('[data-test="history-more"]').exists()).toBe(false)
  })

  it('sem runs, diz que ainda não há nenhum', async () => {
    const { wrapper } = await mountHistory({ 'limit=25': { runs: [], nextCursor: null } })
    expect(wrapper.get('[data-test="history-empty"]').text()).toBe('Nenhuma execução ainda. Use Rodar agora na automação para ver a primeira.')
    expect(wrapper.find('[data-test="history-summary"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="history-columns"]').exists()).toBe(false)
  })

  it('lê de novo quando a lista das automações muda, sem perder as páginas já abertas', async () => {
    const { wrapper } = await mountHistory({
      'limit=25': { runs: runs(6, 30), nextCursor: 'c1' },
      'limit=25&cursor=c1': { runs: runs(1, 5), nextCursor: null },
      'limit=30': { runs: [makeAutomationRun({ id: 'r31', runNumber: 31 }), ...runs(1, 30)], nextCursor: null },
    })
    await wrapper.get('[data-test="history-more"]').trigger('click')
    await flushPromises()
    useAutomationsStore().version++
    await flushPromises()
    expect(urls.at(-1)).toBe('limit=30')
    expect(wrapper.findAll('[data-test="history-run"]')).toHaveLength(31)
  })

  it('o nome da automação e o link para o detalhe', async () => {
    const { wrapper } = await mountHistory({ 'limit=25': { runs: [], nextCursor: null } })
    expect(wrapper.get('[data-test="history-name"]').text()).toBe('Resumo diário')
    const link = wrapper.get('[data-test="history-open-automation"]')
    expect(link.text()).toBe('Abrir automação')
    expect(link.attributes('href')).toBe('/automacoes?automation=a1')
  })

  it('automação que não existe mais: avisa e oferece voltar', async () => {
    const { wrapper } = await mountHistory({ 'limit=25': { runs: [], nextCursor: null } }, { known: false })
    expect(wrapper.get('[data-test="history-not-found"]').text()).toContain('Esta automação não existe mais')
    expect(wrapper.get('[data-test="history-go-back"]').attributes('href')).toBe('/automacoes')
  })

  it('falha ao ler: mostra o motivo', async () => {
    const store = useAutomationsStore()
    store.automations = [makeAutomation()]
    store.loaded = true
    vi.stubGlobal('fetch', routeFetch({ 'GET /api/automations/a1/runs?limit=25': () => jsonResponse({ detail: 'Banco indisponível' }, 500) }))
    const router = createAppRouter(createMemoryHistory())
    await router.push('/automacoes/a1/runs')
    const wrapper = mount(AutomationRunHistory, { props: { automationId: 'a1', now: NOW }, global: { plugins: [router] } })
    await flushPromises()
    expect(wrapper.get('[data-test="history-failed"]').text()).toContain('Banco indisponível')
    expect(wrapper.find('[data-test="history-empty"]').exists()).toBe(false)
  })

  it('Esc volta à página de onde veio; sem histórico, ao detalhe da automação', async () => {
    const first = await mountHistory({ 'limit=25': { runs: [], nextCursor: null } })
    // The memory history does not keep `back` as the browser's does: the state says there is a page behind.
    Object.defineProperty(first.router.options.history, 'state', { value: { back: '/inicio' } })
    const back = vi.spyOn(first.router, 'back').mockImplementation(() => {})
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }))
    await flushPromises()
    expect(back).toHaveBeenCalledOnce()
    expect(first.router.currentRoute.value.path).toBe('/automacoes/a1/runs')
    first.wrapper.unmount()

    vi.stubGlobal('fetch', routeFetch({ 'GET /api/automations/a1/runs?limit=25': () => jsonResponse({ runs: [], nextCursor: null }) }))
    const router = createAppRouter(createMemoryHistory())
    await router.push('/automacoes/a1/runs')
    mount(AutomationRunHistory, { props: { automationId: 'a1', now: NOW }, global: { plugins: [router] } })
    await flushPromises()
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }))
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/automacoes?automation=a1')
  })
})
