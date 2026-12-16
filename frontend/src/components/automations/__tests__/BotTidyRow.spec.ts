import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import BotTidyRow from '../BotTidyRow.vue'
import { createAppRouter } from '../../../router'
import { useBotRoutinesStore } from '../../../stores/botRoutines'
import { useBotsStore } from '../../../stores/bots'
import { useNoticeStore } from '../../../stores/notice'
import { jsonResponse, makeBot, makeTidyUpView, routeFetch } from '../../../test/factories'
import type { Bot } from '../../../types/api'
import type { TidyUpView } from '../../../types/botRoutines'

enableAutoUnmount(afterEach)

let patches: Array<Record<string, unknown>>
let refuse: boolean

async function mountRow(botOverrides: Partial<Bot> = {}, view: TidyUpView | undefined = makeTidyUpView()) {
  const pinia = createPinia()
  setActivePinia(pinia)
  const bot = makeBot({ id: 'b1', name: 'Ana', ...botOverrides })
  useBotsStore(pinia).bots = [bot]
  if (view) useBotRoutinesStore(pinia).tidy = { b1: view }
  const router = createAppRouter(createMemoryHistory())
  await router.push('/bots/b1')
  await router.isReady()
  const wrapper = mount(BotTidyRow, { props: { bot }, global: { plugins: [pinia, router] } })
  return { wrapper, router, pinia }
}

beforeEach(() => {
  patches = []
  refuse = false
  vi.stubGlobal('fetch', routeFetch({
    'PATCH /api/bots/b1': (init) => {
      patches.push(JSON.parse(String(init?.body)) as Record<string, unknown>)
      return refuse
        ? jsonResponse({ detail: { code: 'x', message: 'Não deu para salvar.' } }, 400)
        : jsonResponse(makeBot({ id: 'b1', tidy_up: { on: false, every: 'night' } }))
    },
    'GET /api/bots/b1/up-next': () => jsonResponse(null),
    'GET /api/bots/b1/tidy-up': () => jsonResponse({ tidyUp: makeTidyUpView() }),
  }))
})
afterEach(() => vi.unstubAllGlobals())

describe('BotTidyRow', () => {
  it('mostra o nome, o ícone de lua e o fato da arrumação no title, sem horário no fim', async () => {
    const { wrapper } = await mountRow()
    expect(wrapper.get('[data-test="tidy-name"]').text()).toBe('Arrumar memória')
    expect(wrapper.get('[data-test="routine-icon"]').attributes('data-icon')).toBe('moon')
    expect(wrapper.attributes('title')).toBe('Toda noite depois das 3h, ou assim que este computador acordar')
    expect(wrapper.find('[data-test="routine-next"]').exists()).toBe(false)
    expect(wrapper.attributes('data-state')).toBeUndefined()
    expect(wrapper.classes()).not.toContain('opacity-60')
  })

  it('o fato da semana', async () => {
    const { wrapper } = await mountRow({ tidy_up: { on: true, every: 'week' } }, makeTidyUpView({ setting: { on: true, every: 'week' } }))
    expect(wrapper.attributes('title')).toBe('Uma vez por semana depois das 3h, ou assim que este computador acordar')
  })

  it('desligada fica esmaecida e diz "Pausada"', async () => {
    const { wrapper } = await mountRow({ tidy_up: { on: false, every: 'night' } }, makeTidyUpView({ setting: { on: false, every: 'night' } }))
    expect(wrapper.attributes('data-state')).toBe('paused')
    expect(wrapper.classes()).toContain('opacity-60')
    expect(wrapper.attributes('title')).toContain('Pausada')
    expect(wrapper.get('[data-test="routine-toggle"]').attributes('aria-label')).toBe('Retomar Arrumar memória')
  })

  it('arrumando mostra o spinner e diz "Arrumando…"', async () => {
    const { wrapper } = await mountRow({}, makeTidyUpView({ running: true }))
    expect(wrapper.attributes('data-state')).toBe('running')
    expect(wrapper.get('[data-test="routine-icon"]').attributes('data-icon')).toBe('running')
    expect(wrapper.attributes('title')).toContain('Arrumando…')
  })

  it('uma falha diz "Falhou" com o erro no title', async () => {
    const { wrapper } = await mountRow({}, makeTidyUpView({ error: 'O Claude não respondeu.' }))
    expect(wrapper.attributes('data-state')).toBe('failed')
    expect(wrapper.attributes('title')).toContain('Falhou')
    expect(wrapper.attributes('title')).toContain('O Claude não respondeu.')
  })

  it('Pausar desliga a arrumação', async () => {
    const { wrapper } = await mountRow()
    const toggle = wrapper.get('[data-test="routine-toggle"]')
    expect(toggle.attributes('aria-label')).toBe('Pausar Arrumar memória')
    await toggle.trigger('click')
    await flushPromises()
    expect(patches).toEqual([{ tidy_up: { on: false } }])
  })

  it('Retomar liga a arrumação', async () => {
    const { wrapper } = await mountRow({ tidy_up: { on: false, every: 'night' } }, makeTidyUpView({ setting: { on: false, every: 'night' } }))
    await wrapper.get('[data-test="routine-toggle"]').trigger('click')
    await flushPromises()
    expect(patches).toEqual([{ tidy_up: { on: true } }])
  })

  it('o botão fica desabilitado durante o pedido e a recusa vai para o aviso', async () => {
    refuse = true
    const { wrapper, pinia } = await mountRow()
    const toggle = wrapper.get('[data-test="routine-toggle"]')
    await toggle.trigger('click')
    expect(toggle.attributes('disabled')).toBeDefined()
    await flushPromises()
    expect(toggle.attributes('disabled')).toBeUndefined()
    expect(useNoticeStore(pinia).message).toBe('Não deu para salvar.')
  })

  it('o menu tem Pausar e as configurações da arrumação, que abrem a seção certa', async () => {
    const { wrapper, router } = await mountRow()
    await wrapper.get('[data-test="more-menu"]').trigger('click')
    const items = Array.from(document.body.querySelectorAll<HTMLElement>('[data-test="more-menu-item"]'))
    expect(items.map((node) => node.textContent?.trim())).toEqual(['Pausar', 'Configurações da arrumação'])
    items[1]!.click()
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/bots/b1?panel=settings&section=tidy-up')
  })

  it('clicar no nome abre as configurações na seção da arrumação', async () => {
    const { wrapper } = await mountRow()
    expect(wrapper.get('[data-test="tidy-name"]').attributes('href')).toBe('/bots/b1?panel=settings&section=tidy-up')
  })
})
