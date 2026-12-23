import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import BotAutomationRow from '../BotAutomationRow.vue'
import BotWaitRow from '../BotWaitRow.vue'
import { createAppRouter } from '../../../router'
import { useAutomationsStore } from '../../../stores/automations'
import { jsonResponse, makeAutomation, makeAutomationRun, routeFetch } from '../../../test/factories'
import type { Automation } from '../../../types/automations'

enableAutoUnmount(afterEach)

const NOW = new Date(2026, 11, 16, 10, 0, 0).getTime()

async function mountRow(automation: Automation, deleting = false) {
  const pinia = createPinia()
  setActivePinia(pinia)
  useAutomationsStore(pinia).automations = [automation]
  const router = createAppRouter(createMemoryHistory())
  await router.push('/bots/b1')
  await router.isReady()
  return mount(BotAutomationRow, { props: { automation, now: NOW, deleting }, global: { plugins: [pinia, router] } })
}

beforeEach(() => {
  vi.stubGlobal('fetch', routeFetch({
    'PATCH /api/automations/a1': () => jsonResponse({ automation: makeAutomation({ enabled: false }) }),
  }))
})
afterEach(() => vi.unstubAllGlobals())

describe('BotAutomationRow', () => {
  it('uma falha diz "Falhou" no title e leva ao run que falhou', async () => {
    const wrapper = await mountRow(makeAutomation({ lastRun: makeAutomationRun({ id: 'r9', status: 'dispatch_failed' }) }))
    expect(wrapper.attributes('title')).toContain('Falhou')
    expect(wrapper.get('[data-test="automation-name"]').attributes('href')).toBe('/automacoes/runs/r9')
    expect(wrapper.get('[data-test="automation-icon"]').attributes('data-icon')).toBe('failed')
  })

  it('rodando diz "Rodando" e tem o spinner no lugar do ícone de tipo', async () => {
    const wrapper = await mountRow(makeAutomation({ lastRun: makeAutomationRun({ status: 'pending' }) }))
    expect(wrapper.attributes('title')).toContain('Rodando')
    expect(wrapper.find('[data-shape="pendulum"]').exists()).toBe(true)
  })

  it('apagando troca o horário por "Apagando…" e desliga os botões', async () => {
    const wrapper = await mountRow(makeAutomation({ nextRunAt: NOW + 3 * 3_600_000 }), true)
    expect(wrapper.get('[data-test="automation-deleting"]').text()).toBe('Apagando…')
    expect(wrapper.find('[data-test="automation-next"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="automation-toggle"]').attributes('disabled')).toBeDefined()
  })

  it('o botão de pausar não dispara duas vezes durante o pedido', async () => {
    const wrapper = await mountRow(makeAutomation())
    const toggle = wrapper.get('[data-test="automation-toggle"]')
    await toggle.trigger('click')
    await toggle.trigger('click')
    await flushPromises()
    expect(vi.mocked(fetch).mock.calls.filter(([, init]) => init?.method === 'PATCH')).toHaveLength(1)
  })

  it('"Apagar" do menu pede a confirmação ao grupo', async () => {
    const wrapper = await mountRow(makeAutomation())
    await wrapper.get('[data-test="more-menu"]').trigger('click')
    await flushPromises()
    document.body.querySelector<HTMLElement>('[data-test="more-menu-item"][data-id="delete"]')!.click()
    await flushPromises()
    expect(wrapper.emitted('delete')).toHaveLength(1)
  })
})

describe('BotWaitRow', () => {
  it('mostra o nome e o prazo; sem prazo diz "Sem prazo"', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const wait = makeAutomation({ id: 'w1', name: 'Resposta', once: {}, rrule: '', schedule: null })
    const wrapper = mount(BotWaitRow, { props: { automation: wait, now: NOW }, global: { plugins: [pinia] } })
    expect(wrapper.get('[data-test="wait-name"]').text()).toBe('Resposta')
    expect(wrapper.attributes('title')).toBe('Sem prazo')
    const describedBy = wrapper.get('[data-test="wait-cancel"]').attributes('aria-describedby')!
    expect(wrapper.get(`[id="${describedBy}"]`).text()).toBe('Sem prazo')
    await wrapper.setProps({ automation: { ...wait, once: { by: new Date(2026, 11, 16, 17, 0, 0).getTime() } } })
    expect(wrapper.attributes('title')).toBe('Até qua 17h')
  })
})
