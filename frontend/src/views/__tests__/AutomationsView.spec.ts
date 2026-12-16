import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import AutomationsView from '../AutomationsView.vue'
import { createAppRouter } from '../../router'
import { useBotsStore } from '../../stores/bots'
import { jsonResponse, makeAutomation, makeBot, routeFetch } from '../../test/factories'
import type { Automation } from '../../types/automations'

vi.mock('../../stores/realtime', () => ({ loadEverything: vi.fn(() => Promise.resolve()) }))

enableAutoUnmount(afterEach)
afterEach(() => vi.unstubAllGlobals())

const listBody = (automations: Automation[]) => () => jsonResponse({ automations, firedWaits: [] })

async function mountAt(path: string, automations: Automation[] = [makeAutomation({ id: 'a1' }), makeAutomation({ id: 'a2', name: 'Faxina', bot: { botId: 'b2', runsIn: 'new', resultsTo: 'chat' } })], extra: Record<string, () => Response> = {}) {
  vi.stubGlobal('fetch', routeFetch({
    'GET /api/automations': listBody(automations),
    'GET /api/automations/a1/runs?limit=8': () => jsonResponse({ runs: [], nextCursor: null }),
    ...extra,
  }))
  const router = createAppRouter(createMemoryHistory())
  await router.push(path)
  const wrapper = mount(AutomationsView, { global: { plugins: [router] } })
  await flushPromises()
  return { wrapper, router }
}

beforeEach(() => {
  setActivePinia(createPinia())
  useBotsStore().bots = [makeBot({ id: 'b1', name: 'Ana' }), makeBot({ id: 'b2', name: 'Beto' })]
})

describe('AutomationsView', () => {
  it('mostra o título, o botão Nova automação (desabilitado até o editor) e a lista', async () => {
    const { wrapper } = await mountAt('/automacoes')
    expect(wrapper.get('h1').text()).toBe('Automações')
    expect(wrapper.get('[data-test="automation-new"]').text()).toBe('Nova automação')
    expect(wrapper.get('[data-test="automation-new"]').attributes('disabled')).toBeDefined()
    expect(wrapper.findAll('[data-test="automation-row"]')).toHaveLength(2)
  })

  it('abrir uma linha leva ao detalhe com ?automation=', async () => {
    const { wrapper, router } = await mountAt('/automacoes')
    await wrapper.get('[data-test="automation-row"][data-id="a1"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query.automation).toBe('a1')
    expect(wrapper.get('[data-test="automation-detail"] h2').text()).toBe('Resumo diário')
    expect(wrapper.find('[data-test="automation-list"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="automation-new"]').exists()).toBe(false)
  })

  it('o endereço com ?automation= abre direto o detalhe', async () => {
    const { wrapper } = await mountAt('/automacoes?automation=a1')
    expect(wrapper.find('[data-test="automation-detail"]').exists()).toBe(true)
  })

  it('uma automação que não existe mostra o aviso, depois de ler a lista', async () => {
    const { wrapper } = await mountAt('/automacoes?automation=nada')
    expect(wrapper.get('[data-test="automation-not-found"]').text()).toContain('Esta automação não existe mais')
  })

  it('voltar do detalhe leva à lista', async () => {
    const { wrapper, router } = await mountAt('/automacoes?automation=a1')
    await wrapper.get('[data-test="automation-back"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({})
    expect(wrapper.find('[data-test="automation-list"]').exists()).toBe(true)
  })

  it('apagar no detalhe volta para a lista', async () => {
    const { wrapper, router } = await mountAt('/automacoes?automation=a1', undefined, { 'DELETE /api/automations/a1': () => jsonResponse(undefined, 204) })
    useBotsStore().settings.confirm_delete_automation = false
    // The page must never say the automation is gone while it is being deleted.
    let sawNotFound = false
    const watcher = new MutationObserver(() => { if (wrapper.find('[data-test="automation-not-found"]').exists()) sawNotFound = true })
    watcher.observe(wrapper.element, { childList: true, subtree: true })
    await wrapper.get('[data-test="automation-actions"]').trigger('click')
    document.body.querySelector<HTMLElement>('[data-test="more-menu-item"][data-id="delete"]')!.click()
    await flushPromises()
    watcher.disconnect()
    expect(sawNotFound).toBe(false)
    expect(router.currentRoute.value.query.automation).toBeUndefined()
    expect(wrapper.findAll('[data-test="automation-row"]').map((r) => r.attributes('data-id'))).toEqual(['a2'])
  })

  it('?bot= filtra a lista, e a pílula removida tira o filtro e o endereço', async () => {
    const { wrapper, router } = await mountAt('/automacoes?bot=b2')
    expect(wrapper.findAll('[data-test="automation-row"]').map((r) => r.attributes('data-id'))).toEqual(['a2'])
    await wrapper.get('[data-test="filter-bot-remove"]').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('[data-test="automation-row"]')).toHaveLength(2)
    expect(router.currentRoute.value.query.bot).toBeUndefined()
  })

  it('chegar de novo com outro ?bot= troca o filtro', async () => {
    const { wrapper, router } = await mountAt('/automacoes?bot=b2')
    await router.push('/automacoes?bot=b1')
    await flushPromises()
    expect(wrapper.findAll('[data-test="automation-row"]').map((r) => r.attributes('data-id'))).toEqual(['a1'])
  })

  it('diz quando não deu para ler as automações', async () => {
    vi.stubGlobal('fetch', routeFetch({ 'GET /api/automations': () => jsonResponse({ detail: 'x' }, 500) }))
    const router = createAppRouter(createMemoryHistory())
    await router.push('/automacoes')
    const wrapper = mount(AutomationsView, { global: { plugins: [router] } })
    await flushPromises()
    expect(wrapper.get('[data-test="automations-load-failed"]').text()).toBe('Não deu para ler as automações.')
  })
})
