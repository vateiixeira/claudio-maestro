import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { jsonResponse, makeAutomation, routeFetch } from '../../../../test/factories'
import { useAutomationsStore } from '../../../../stores/automations'
import type { NoticeItem } from '../../../../types/conversation'
import AutomationSavedRow from '../AutomationSavedRow.vue'
import { resetChatState } from '../chatState'
import { inChat, makeRouter, NOW, savedItem } from './support'

enableAutoUnmount(afterEach)

let pinia: Pinia
let calls: string[]

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  resetChatState()
  calls = []
  const base = routeFetch({
    'GET /api/automations': () => jsonResponse({ automations: [], firedWaits: [] }),
    'GET /api/automations/a1': () => jsonResponse({ automation: makeAutomation() }),
    'GET /api/automations/a1/runs?limit=3': () => jsonResponse({ runs: [], nextCursor: null }),
  })
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    calls.push(`${init?.method ?? 'GET'} ${url}`)
    return base(url, init)
  }))
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(NOW)
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

async function row(item: NoticeItem, { listed = true, chat = 'chat1' }: { listed?: boolean; chat?: string } = {}) {
  const store = useAutomationsStore(pinia)
  if (listed) store.automations = [makeAutomation()]
  store.loaded = true
  const router = makeRouter()
  await router.push('/')
  const w = mount(AutomationSavedRow, { props: { item }, global: { plugins: [pinia, router], provide: inChat(chat) }, attachTo: document.body })
  await flushPromises()
  return w
}

const summary = (w: Awaited<ReturnType<typeof row>>) => w.get('[data-test="automation-row-summary"]').text()
const note = (w: Awaited<ReturnType<typeof row>>) => w.get('[data-test="automation-row-note"]').text()

describe('AutomationSavedRow', () => {
  it('automação criada: lead, nome e a agenda, com a hora do cartão', async () => {
    const w = await row(savedItem())
    expect(summary(w)).toBe('Automação criada, Resumo diário, Todo dia às 08:30')
    expect(w.get('[data-test="automation-row-time"]').text()).toBe('14h')
    expect(w.get('[data-test="automation-row"]').attributes('data-mark')).toBe('schedule')
  })

  it('automação alterada troca o lead', async () => {
    expect(summary(await row(savedItem({ kind: 'updated' })))).toBe('Automação alterada, Resumo diário, Todo dia às 08:30')
  })

  it('a nota fica sempre visível: agenda, resultados em cada execução', async () => {
    expect(note(await row(savedItem()))).toBe('Todo dia às 08:30, resultados em cada execução')
  })

  it('com agente próprio a nota diz "no <modelo>"', async () => {
    const store = useAutomationsStore(pinia)
    store.automations = [makeAutomation({ bot: { botId: 'b1', runsIn: 'new', resultsTo: 'chat', agentSetup: { model: 'Opus 4.5' } } })]
    const w = await row(savedItem(), { listed: false })
    expect(note(w)).toBe('Todo dia às 08:30, no Opus 4.5, resultados em cada execução')
  })

  it('pausada: o status vira Pausada e a nota termina em "pausada"', async () => {
    const w = await row(savedItem({ automation: { enabled: false } }), { listed: false })
    expect(summary(w)).toBe('Automação criada, Resumo diário, Pausada')
    expect(note(w)).toBe('resultados em cada execução, pausada')
  })

  it('a automação lida agora vale mais que a do cartão (a chave mudou)', async () => {
    const w = await row(savedItem({ automation: { enabled: true } }), { listed: false })
    useAutomationsStore(pinia).automations = [makeAutomation({ enabled: false })]
    await flushPromises()
    expect(summary(w)).toContain('Pausada')
    expect(note(w)).toContain('pausada')
  })

  it('sem a lista, a agenda vem da próxima execução do cartão', async () => {
    const w = await row(savedItem({ automation: { nextRunAt: NOW + 3_600_000 } }), { listed: false })
    expect(summary(w)).toBe('Automação criada, Resumo diário, Hoje às 15h')
  })

  it('só de eventos: a marca é a de evento e a agenda é "Quando algo acontece"', async () => {
    const w = await row(savedItem({ automation: { rrule: '', on: [{}] } }), { listed: false })
    expect(w.get('[data-test="automation-row"]').attributes('data-mark')).toBe('event')
    expect(summary(w)).toContain('Quando algo acontece')
  })

  it('lê as automações quando ainda ninguém leu', async () => {
    const store = useAutomationsStore(pinia)
    const router = makeRouter()
    await router.push('/')
    mount(AutomationSavedRow, { props: { item: savedItem() }, global: { plugins: [pinia, router], provide: inChat() } })
    await flushPromises()
    expect(calls).toContain('GET /api/automations')
    expect(store.loaded).toBe(true)
  })

  it('aberta mostra os detalhes vivos; fechada não lê nada', async () => {
    const w = await row(savedItem())
    expect(calls.filter((c) => c.startsWith('GET /api/automations/a1'))).toEqual([])
    await w.get('[data-test="automation-row-toggle"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-test="card-details"]').exists()).toBe(true)
    expect(calls).toContain('GET /api/automations/a1')
  })

  it('abrir um cartão fecha o outro do mesmo chat, mas não o de outro chat', async () => {
    const first = await row(savedItem({ id: 'automation-card:one' }))
    const second = await row(savedItem({ id: 'automation-card:two' }))
    const other = await row(savedItem({ id: 'automation-card:three' }), { chat: 'chat2' })
    await first.get('[data-test="automation-row-toggle"]').trigger('click')
    await other.get('[data-test="automation-row-toggle"]').trigger('click')
    expect(first.find('[data-test="card-details"]').exists()).toBe(true)
    await second.get('[data-test="automation-row-toggle"]').trigger('click')
    await flushPromises()
    expect(second.find('[data-test="card-details"]').exists()).toBe(true)
    expect(first.find('[data-test="card-details"]').exists()).toBe(false)
    expect(other.find('[data-test="card-details"]').exists()).toBe(true)
  })

  it('Esc fecha o cartão e devolve o foco ao botão', async () => {
    const w = await row(savedItem())
    await w.get('[data-test="automation-row-toggle"]').trigger('click')
    await flushPromises()
    const inner = w.get('[data-test="card-run-now"]')
    ;(inner.element as HTMLElement).focus()
    await inner.trigger('keydown', { key: 'Escape' })
    expect(w.find('[data-test="card-details"]').exists()).toBe(false)
    expect(document.activeElement).toBe(w.get('[data-test="automation-row-toggle"]').element)
  })
})
