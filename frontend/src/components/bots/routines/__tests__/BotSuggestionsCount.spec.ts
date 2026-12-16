import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import BotSuggestionsCount from '../BotSuggestionsCount.vue'
import { createAppRouter } from '../../../../router'
import { useBotRoutinesStore } from '../../../../stores/botRoutines'
import { jsonResponse, routeFetch } from '../../../../test/factories'

enableAutoUnmount(afterEach)

let pinia: Pinia
beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  vi.stubGlobal('fetch', routeFetch({ 'GET /api/bots/up-next/unseen': () => jsonResponse({ unseen: { b1: 2 } }) }))
})
afterEach(() => vi.unstubAllGlobals())

async function mountCount(botId = 'b1') {
  const router = createAppRouter(createMemoryHistory())
  await router.push('/')
  await router.isReady()
  const wrapper = mount(BotSuggestionsCount, { props: { botId }, global: { plugins: [pinia, router] } })
  await flushPromises()
  return { wrapper, router }
}

describe('BotSuggestionsCount', () => {
  it('lê o contador ao montar e mostra o número com o rótulo no plural', async () => {
    const { wrapper } = await mountCount()
    const link = wrapper.get('[data-test="suggestions-count"]')
    expect(link.text()).toBe('2')
    expect(link.attributes('aria-label')).toBe('2 sugestões novas · clique para ver')
    expect(link.attributes('title')).toBe('2 sugestões novas · clique para ver')
  })

  it('no singular o rótulo é o de uma sugestão', async () => {
    useBotRoutinesStore(pinia).unseen = { b1: 1 }
    vi.stubGlobal('fetch', routeFetch({ 'GET /api/bots/up-next/unseen': () => jsonResponse({ unseen: { b1: 1 } }) }))
    const { wrapper } = await mountCount()
    expect(wrapper.get('[data-test="suggestions-count"]').attributes('aria-label')).toBe('1 sugestão nova · clique para ver')
  })

  it('some quando o bot não tem nenhuma nova', async () => {
    const { wrapper } = await mountCount('b2')
    expect(wrapper.find('[data-test="suggestions-count"]').exists()).toBe(false)
  })

  it('o clique leva à página do bot com ?reveal=suggestions', async () => {
    const { wrapper, router } = await mountCount()
    await wrapper.get('[data-test="suggestions-count"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.name).toBe('bot')
    expect(router.currentRoute.value.params.id).toBe('b1')
    expect(router.currentRoute.value.query.reveal).toBe('suggestions')
  })

  it('só lê o contador uma vez por app, por mais linhas que montem', async () => {
    const first = await mountCount('b1')
    const second = await mountCount('b2')
    expect(first.wrapper.exists() && second.wrapper.exists()).toBe(true)
    const reads = vi.mocked(fetch).mock.calls.filter(([url]) => String(url).endsWith('/up-next/unseen'))
    expect(reads).toHaveLength(1)
  })
})
