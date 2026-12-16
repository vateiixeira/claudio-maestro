import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import BotLookAroundRow from '../BotLookAroundRow.vue'
import { createAppRouter } from '../../../router'
import { clockNow, useMinuteClock } from '../../../minuteClock'
import { useBotRoutinesStore } from '../../../stores/botRoutines'
import { useBotsStore } from '../../../stores/bots'
import { useNoticeStore } from '../../../stores/notice'
import { jsonResponse, makeBot, makeTidyUpView, makeUpNext, routeFetch } from '../../../test/factories'
import type { Bot } from '../../../types/api'
import type { UpNext } from '../../../types/botRoutines'

enableAutoUnmount(afterEach)

const NOW = new Date(2026, 11, 16, 10, 0, 0).getTime()
const HOUR = 3_600_000

let patches: Array<Record<string, unknown>>
let looks: number
let refuseLook: boolean

async function mountRow(botOverrides: Partial<Bot> = {}, upNext: UpNext | null | undefined = makeUpNext({ nextAt: NOW + 2 * HOUR })) {
  const pinia = createPinia()
  setActivePinia(pinia)
  const bot = makeBot({ id: 'b1', name: 'Ana', ...botOverrides })
  useBotsStore(pinia).bots = [bot]
  if (upNext !== undefined) useBotRoutinesStore(pinia).upNext = { b1: upNext }
  const router = createAppRouter(createMemoryHistory())
  await router.push('/bots/b1')
  await router.isReady()
  const wrapper = mount(BotLookAroundRow, { props: { bot, now: NOW }, global: { plugins: [pinia, router] } })
  return { wrapper, router, pinia }
}

beforeEach(() => {
  useMinuteClock()
  clockNow.value = NOW
  patches = []
  looks = 0
  refuseLook = false
  vi.stubGlobal('fetch', routeFetch({
    'PATCH /api/bots/b1': (init) => {
      patches.push(JSON.parse(String(init?.body)) as Record<string, unknown>)
      return jsonResponse(makeBot({ id: 'b1' }))
    },
    'POST /api/bots/b1/look-around/now': () => {
      looks++
      return refuseLook ? jsonResponse({ detail: { code: 'x', message: 'Já está olhando.' } }, 409) : jsonResponse({ started: true })
    },
    'GET /api/bots/b1/up-next': () => jsonResponse(makeUpNext({ nextAt: NOW + 2 * HOUR })),
    'GET /api/bots/b1/tidy-up': () => jsonResponse({ tidyUp: makeTidyUpView() }),
  }))
})
afterEach(() => vi.unstubAllGlobals())

describe('BotLookAroundRow', () => {
  it('mostra o nome, o ícone de olho e o próximo horário curto no fim', async () => {
    const { wrapper } = await mountRow()
    expect(wrapper.get('[data-test="look-name"]').text()).toBe('Look around')
    expect(wrapper.get('[data-test="routine-icon"]').attributes('data-icon')).toBe('eye')
    expect(wrapper.get('[data-test="routine-next"]').text()).toBe('12h')
    expect(wrapper.attributes('data-state')).toBeUndefined()
  })

  it('o title diz o próximo e a frequência', async () => {
    const { wrapper } = await mountRow()
    expect(wrapper.attributes('title')).toBe('Próximo Hoje às 12h · dias úteis, das 8h às 20h, a cada 4 horas')
  })

  it('o title junta quando rodou da última vez', async () => {
    const { wrapper } = await mountRow({}, makeUpNext({ nextAt: NOW + 2 * HOUR, lastLookedAt: NOW - 2 * HOUR }))
    expect(wrapper.attributes('title')).toBe('Próximo Hoje às 12h · dias úteis, das 8h às 20h, a cada 4 horas. Rodou 08h')
  })

  it('sem próximo e já tendo olhado: "Roda ..."', async () => {
    const { wrapper } = await mountRow({}, makeUpNext({ lastLookedAt: NOW - 2 * HOUR }))
    expect(wrapper.attributes('title')).toBe('Roda dias úteis, das 8h às 20h, a cada 4 horas. Rodou 08h')
    expect(wrapper.find('[data-test="routine-next"]').exists()).toBe(false)
  })

  it('antes do primeiro look: "Depois da sua primeira conversa"', async () => {
    const { wrapper } = await mountRow({}, makeUpNext())
    expect(wrapper.attributes('title')).toBe('Depois da sua primeira conversa · depois, dias úteis, das 8h às 20h, a cada 4 horas')
  })

  it('na hora de olhar mostra "Na hora de olhar" no fim', async () => {
    const { wrapper } = await mountRow({}, makeUpNext({ dueNow: true, nextAt: NOW - 1000 }))
    expect(wrapper.get('[data-test="routine-next"]').text()).toBe('Na hora de olhar')
    expect(wrapper.attributes('title')).toContain('Na hora de olhar')
  })

  it('desligada fica esmaecida e diz "Pausada", sem horário', async () => {
    const { wrapper } = await mountRow({ look_around: { on: false, every: 'every-4h', weekdaysOnly: true, focus: '' } }, null)
    expect(wrapper.attributes('data-state')).toBe('paused')
    expect(wrapper.classes()).toContain('opacity-60')
    expect(wrapper.attributes('title')).toContain('Pausada')
    expect(wrapper.find('[data-test="routine-next"]').exists()).toBe(false)
  })

  it('olhando mostra o spinner e "Olhando…"', async () => {
    const { wrapper } = await mountRow({}, makeUpNext({ running: true }))
    expect(wrapper.attributes('data-state')).toBe('running')
    expect(wrapper.get('[data-test="routine-icon"]').attributes('data-icon')).toBe('running')
    expect(wrapper.attributes('title')).toContain('Olhando…')
  })

  it('uma falha diz "Falhou" com o texto da falha', async () => {
    const { wrapper } = await mountRow({}, makeUpNext({ error: 'Faltou permissão.' }))
    expect(wrapper.attributes('data-state')).toBe('failed')
    expect(wrapper.attributes('title')).toContain('Falhou')
    expect(wrapper.attributes('title')).toContain('Faltou permissão.')
  })

  it('ligada: o botão é "Olhar agora" e pede o look', async () => {
    const { wrapper, pinia } = await mountRow()
    const button = wrapper.get('[data-test="routine-primary"]')
    expect(button.attributes('aria-label')).toBe('Olhar agora')
    await button.trigger('click')
    expect(button.attributes('disabled')).toBeDefined()
    await flushPromises()
    expect(looks).toBe(1)
    expect(useBotRoutinesStore(pinia).looking.has('b1')).toBe(true)
  })

  it('olhando (pedido do clique), a linha mostra o spinner mesmo antes da leitura', async () => {
    const { wrapper, pinia } = await mountRow()
    useBotRoutinesStore(pinia).looking = new Set(['b1'])
    await flushPromises()
    expect(wrapper.attributes('data-state')).toBe('running')
    expect(wrapper.get('[data-test="routine-primary"]').attributes('disabled')).toBeDefined()
  })

  it('"Olhar agora" fica desabilitado com o bot pausado', async () => {
    const { wrapper } = await mountRow({ paused: true })
    expect(wrapper.get('[data-test="routine-primary"]').attributes('disabled')).toBeDefined()
  })

  it('a recusa do look vai para o aviso e o botão volta', async () => {
    refuseLook = true
    const { wrapper, pinia } = await mountRow()
    await wrapper.get('[data-test="routine-primary"]').trigger('click')
    await flushPromises()
    expect(useNoticeStore(pinia).message).toBe('Já está olhando.')
    expect(wrapper.get('[data-test="routine-primary"]').attributes('disabled')).toBeUndefined()
  })

  it('desligada: o botão é "Retomar" e liga o Look around', async () => {
    const { wrapper } = await mountRow({ look_around: { on: false, every: 'every-4h', weekdaysOnly: true, focus: '' } }, null)
    const button = wrapper.get('[data-test="routine-primary"]')
    expect(button.attributes('aria-label')).toBe('Retomar Look around')
    await button.trigger('click')
    await flushPromises()
    expect(patches).toEqual([{ look_around: { on: true } }])
  })

  it('o menu: Olhar agora, Pausar e as configurações; Pausar desliga', async () => {
    const { wrapper } = await mountRow()
    await wrapper.get('[data-test="more-menu"]').trigger('click')
    const items = Array.from(document.body.querySelectorAll<HTMLElement>('[data-test="more-menu-item"]'))
    expect(items.map((node) => node.textContent?.trim())).toEqual(['Olhar agora', 'Pausar', 'Configurações do Look around'])
    items[1]!.click()
    await flushPromises()
    expect(patches).toEqual([{ look_around: { on: false } }])
  })

  it('o menu com o bot pausado deixa "Olhar agora" desabilitado', async () => {
    const { wrapper } = await mountRow({ paused: true })
    await wrapper.get('[data-test="more-menu"]').trigger('click')
    const first = document.body.querySelector<HTMLElement>('[data-test="more-menu-item"][data-id="look"]')!
    expect(first.getAttribute('aria-disabled')).toBe('true')
  })

  it('as configurações do menu abrem a seção do Look around', async () => {
    const { wrapper, router } = await mountRow()
    await wrapper.get('[data-test="more-menu"]').trigger('click')
    document.body.querySelector<HTMLElement>('[data-test="more-menu-item"][data-id="settings"]')!.click()
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/bots/b1?panel=settings&section=look-around')
  })

  it('clicar no nome leva a ?panel=settings&section=look-around', async () => {
    const { wrapper } = await mountRow()
    expect(wrapper.get('[data-test="look-name"]').attributes('href')).toBe('/bots/b1?panel=settings&section=look-around')
  })
})
