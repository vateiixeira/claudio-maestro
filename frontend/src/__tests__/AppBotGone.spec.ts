import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import { ref } from 'vue'

vi.mock('../api/socket', () => ({ useEventSocket: () => ({ status: ref('connected'), onSession: () => () => {}, onOpen: () => () => {}, onClose: () => () => {} }) }))
vi.mock('../stores/realtime', () => ({ loadEverything: vi.fn(() => Promise.resolve()) }))

import App from '../App.vue'
import { createAppRouter } from '../router'
import { jsonResponse, makeBot, routeFetch } from '../test/factories'

enableAutoUnmount(afterEach)

beforeEach(() => {
  setActivePinia(createPinia())
  vi.stubGlobal('fetch', routeFetch({
    'GET /api/layout': () => jsonResponse({}),
    'GET /api/bots': () => jsonResponse([makeBot({ id: 'b1' })]),
    'GET /api/bots/overview': () => jsonResponse([]),
    'GET /api/bots/settings': () => jsonResponse({ enabled: true, confirm_new_home: true }),
    'GET /api/bots/b1/chats': () => jsonResponse([]),
    'GET /api/bots/zz': () => jsonResponse({ detail: { code: 'bot_not_found', message: 'Bot não encontrado.' } }, 404),
  }))
})
afterEach(() => vi.unstubAllGlobals())

describe('app: bot apagado', () => {
  it('depois do redirecionamento para /inicio, o aviso "Este bot foi apagado." aparece na tela', async () => {
    const router = createAppRouter(createMemoryHistory())
    await router.push('/bots/zz')
    const wrapper = mount(App, { global: { plugins: [createPinia(), router] } })
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/inicio')
    expect(wrapper.get('[data-test="notice-text"]').text()).toBe('Este bot foi apagado.')
  })
})
