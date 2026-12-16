import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import BotTidyNoteLine from '../BotTidyNoteLine.vue'
import { jsonResponse, makeTidySummary, makeTidyUpView, routeFetch } from '../../../../test/factories'
import type { NoticeItem } from '../../../../types/conversation'

enableAutoUnmount(afterEach)

const note = (changes: number | null, text = 'Memória arrumada · 3 mudanças'): NoticeItem => ({
  type: 'notice',
  id: 'tidy-up:1',
  level: 'info',
  text,
  presentation: 'tidy-up',
  automation_card: changes == null ? null : { presentation: 'tidy-up', tidyUp: { botId: 'b1', changes } },
})

async function mountLine(item: NoticeItem) {
  const pinia = createPinia()
  setActivePinia(pinia)
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: { template: '<div />' } }] })
  await router.push('/')
  return mount(BotTidyNoteLine, { props: { item }, global: { plugins: [pinia, router] }, attachTo: document.body })
}

beforeEach(() => {
  document.body.innerHTML = ''
  vi.stubGlobal('fetch', routeFetch({
    'GET /api/bots/b1/tidy-up': () => jsonResponse({ tidyUp: makeTidyUpView({ last: makeTidySummary({ rowId: 7 }) }) }),
  }))
})
afterEach(() => vi.unstubAllGlobals())

describe('BotTidyNoteLine', () => {
  it('mostra o texto apagado e o botão com as mudanças', async () => {
    const wrapper = await mountLine(note(3))
    expect(wrapper.get('[data-test="tidy-note"]').text()).toBe('Memória arrumada · 3 mudanças')
    expect(wrapper.get('[data-test="tidy-note-lead"]').classes()).toContain('text-fg-muted')
    const button = wrapper.get('[data-test="tidy-note-review"]')
    expect(button.text()).toBe('3 mudanças')
    expect(button.attributes('aria-label')).toBe('Revisar 3 mudanças')
  })

  it('usa o singular com uma mudança', async () => {
    const wrapper = await mountLine(note(1, 'Memória arrumada · 1 mudança'))
    const button = wrapper.get('[data-test="tidy-note-review"]')
    expect(button.text()).toBe('1 mudança')
    expect(button.attributes('aria-label')).toBe('Revisar 1 mudança')
  })

  it('o botão abre a revisão a partir do chat e ela fecha', async () => {
    const wrapper = await mountLine(note(3))
    expect(document.body.querySelector('[data-test="tidy-review"]')).toBeNull()
    await wrapper.get('[data-test="tidy-note-review"]').trigger('click')
    await flushPromises()
    expect(document.body.querySelector('[data-test="tidy-review"]')).not.toBeNull()
    expect(document.body.querySelector('[data-test="review-open-history"]')).not.toBeNull()
    document.body.querySelector<HTMLElement>('[data-test="review-done"]')!.click()
    await flushPromises()
    expect(document.body.querySelector('[data-test="tidy-review"]')).toBeNull()
  })

  it('sem o cartão pinta o texto que veio, sem botão', async () => {
    const wrapper = await mountLine(note(null, 'Memória arrumada · 2 mudanças'))
    expect(wrapper.text()).toBe('Memória arrumada · 2 mudanças')
    expect(wrapper.find('[data-test="tidy-note-review"]').exists()).toBe(false)
  })
})
