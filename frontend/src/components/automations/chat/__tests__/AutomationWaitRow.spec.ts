import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { jsonResponse, makeAutomation, routeFetch } from '../../../../test/factories'
import { emptyConversation, useConversationStore } from '../../../../stores/conversation'
import { useAutomationsStore } from '../../../../stores/automations'
import type { Automation } from '../../../../types/automations'
import type { ConversationItem, NoticeItem } from '../../../../types/conversation'
import { clockText, formatWaitTime } from '../../../../automations/when'
import AutomationWaitRow from '../AutomationWaitRow.vue'
import { resetChatState } from '../chatState'
import { inChat, makeRouter, NOW, savedItem, waitEndedItem } from './support'

enableAutoUnmount(afterEach)

const HOUR = 3_600_000
let pinia: Pinia
let calls: string[]

const wait = (overrides: Partial<Automation> = {}) =>
  makeAutomation({ id: 'a1', name: 'Lembrar do PR', once: { by: NOW + 2 * HOUR }, rrule: '', schedule: null, ...overrides })

const waitItem = (once: { by?: number } | null = { by: NOW + 2 * HOUR }, on: unknown[] | null = null) =>
  savedItem({ automation: { name: 'Lembrar do PR', once, on, rrule: '' } })

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  resetChatState()
  calls = []
  const base = routeFetch({
    'DELETE /api/automations/a1': () => jsonResponse({}),
    'GET /api/automations': () => jsonResponse({ automations: [], firedWaits: [] }),
  })
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    calls.push(`${init?.method ?? 'GET'} ${url}`)
    return base(url, init)
  }))
  vi.useFakeTimers()
  vi.setSystemTime(NOW)
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

async function row(item: NoticeItem, { listed = [wait()], chatItems = [] as ConversationItem[] } = {}) {
  const store = useAutomationsStore(pinia)
  store.automations = listed
  store.loaded = true
  useConversationStore(pinia).bySession.chat1 = { ...emptyConversation('chat1'), items: chatItems }
  const router = makeRouter()
  await router.push('/')
  const w = mount(AutomationWaitRow, { props: { item }, global: { plugins: [pinia, router], provide: inChat() }, attachTo: document.body })
  await flushPromises()
  return w
}

const summary = (w: Awaited<ReturnType<typeof row>>) => w.get('[data-test="automation-row-summary"]').text()
const open = async (w: Awaited<ReturnType<typeof row>>) => {
  await w.get('[data-test="automation-row-toggle"]').trigger('click')
  await flushPromises()
}

describe('AutomationWaitRow: esperando', () => {
  it('com prazo: Esperando · nome · Até <prazo>, marca de prazo e a hora da criação', async () => {
    const w = await row(waitItem())
    expect(summary(w)).toBe(`Esperando · Lembrar do PR · Até ${formatWaitTime(NOW + 2 * HOUR, NOW)}`)
    expect(w.get('[data-test="automation-row"]').attributes('data-mark')).toBe('deadline')
    expect(w.get('[data-test="automation-row-time"]').text()).toBe(clockText(NOW))
  })

  it('sem prazo: Sem prazo', async () => {
    const w = await row(waitItem({}, [{}]), { listed: [wait({ once: {} })] })
    expect(summary(w)).toBe('Esperando · Lembrar do PR · Sem prazo')
  })

  it('aberta: Espera por, Depois (lembrete), Abrir automação e Cancelar', async () => {
    const w = await row(waitItem())
    await open(w)
    const body = w.get('[data-test="automation-row-body"]').text()
    expect(body).toContain('Espera por')
    expect(body).toContain(formatWaitTime(NOW + 2 * HOUR, NOW))
    expect(body).toContain('Depois')
    expect(body).toContain(`Roda uma vez às ${clockText(NOW + 2 * HOUR)}`)
    expect(w.get('[data-test="wait-open-automation"]').attributes('href')).toBe('/automacoes?automation=a1')
    expect(w.get('[data-test="wait-cancel"]').text()).toBe('Cancelar')
  })

  it('Depois: evento sem prazo e evento com prazo', async () => {
    const noDeadline = await row(waitItem({}, [{}]), { listed: [wait({ once: {}, on: [{}] })] })
    await open(noDeadline)
    expect(noDeadline.get('[data-test="wait-then"]').text()).toContain('Roda uma vez, quando acontecer')
    const both = await row(waitItem({ by: NOW + 2 * HOUR }, [{}]), { listed: [wait({ on: [{}] })] })
    await open(both)
    expect(both.get('[data-test="wait-then"]').text()).toContain(`Roda uma vez; às ${clockText(NOW + 2 * HOUR)} se nada chegou`)
  })

  it('Cancelar apaga a espera sem rodar e a linha vira Cancelada', async () => {
    const w = await row(waitItem())
    await open(w)
    await w.get('[data-test="wait-cancel"]').trigger('click')
    await flushPromises()
    expect(calls).toContain('DELETE /api/automations/a1')
    expect(summary(w)).toBe('Cancelada · Lembrar do PR')
    expect(w.find('[data-test="wait-cancel"]').exists()).toBe(false)
    expect(w.find('[data-test="wait-then"]').exists()).toBe(false)
  })

  it('uma falha ao cancelar deixa a espera esperando', async () => {
    vi.stubGlobal('fetch', routeFetch({ 'DELETE /api/automations/a1': () => jsonResponse({ detail: 'não deu' }, 500) }))
    const w = await row(waitItem())
    await open(w)
    await w.get('[data-test="wait-cancel"]').trigger('click')
    await flushPromises()
    expect(summary(w)).toContain('Esperando')
    expect(w.find('[data-test="wait-cancel"]').exists()).toBe(true)
  })
})

describe('AutomationWaitRow: o fim', () => {
  it('cancelada: o carimbo do store (cancelledWaitAt) basta', async () => {
    const w = await row(waitItem(), { listed: [wait({ cancelledWaitAt: NOW - 60_000 })] })
    expect(summary(w)).toBe('Cancelada · Lembrar do PR')
    expect(w.get('[data-test="automation-row-time"]').text()).toBe(clockText(NOW - 60_000))
  })

  it('cancelada: o cartão wait-ended do chat também basta (a espera já foi apagada, e é ele que volta ao recarregar)', async () => {
    const cancelled = waitEndedItem({ kind: 'cancelled', at: NOW - 60_000 })
    const w = await row(waitItem(), { listed: [], chatItems: [cancelled] })
    expect(summary(w)).toBe('Cancelada · Lembrar do PR')
    expect(w.get('[data-test="automation-row-time"]').text()).toBe(clockText(NOW - 60_000))
  })

  it('cancelada: o cartão sozinho (sem linha da espera no chat) vira a linha Cancelada', async () => {
    const cancelled = waitEndedItem({ kind: 'cancelled', at: NOW - 60_000 })
    const w = await row(cancelled, { listed: [], chatItems: [cancelled] })
    expect(summary(w)).toBe('Cancelada · Resumo diário')
  })

  it('terminou por prazo de um lembrete: Espera encerrada, sem status', async () => {
    const ended = waitEndedItem({ kind: 'deadline', at: NOW + 2 * HOUR })
    const w = await row(waitItem(), { listed: [], chatItems: [ended] })
    expect(summary(w)).toBe('Espera encerrada · Lembrar do PR')
    expect(w.get('[data-test="automation-row-time"]').text()).toBe(clockText(NOW + 2 * HOUR))
  })

  it('terminou por prazo de uma espera com evento: Nada até <hora>', async () => {
    const ended = waitEndedItem({ kind: 'deadline', at: NOW + 2 * HOUR }, { on: [{}] })
    const w = await row(waitItem(), { listed: [], chatItems: [ended] })
    expect(summary(w)).toBe(`Espera encerrada · Lembrar do PR · Nada até ${formatWaitTime(NOW + 2 * HOUR, NOW)}`)
  })

  it('terminou porque o evento aconteceu: Aconteceu', async () => {
    const ended = waitEndedItem({ kind: 'event', at: NOW + HOUR }, { on: [{}] })
    const w = await row(waitItem(), { listed: [], chatItems: [ended] })
    expect(summary(w)).toBe('Espera encerrada · Lembrar do PR · Aconteceu')
  })

  it('terminou depois de 30 dias: Depois de 30 dias', async () => {
    const ended = waitEndedItem({ kind: 'expired', at: NOW }, { once: {} })
    const w = await row(waitItem({}), { listed: [], chatItems: [ended] })
    expect(summary(w)).toBe('Espera encerrada · Lembrar do PR · Depois de 30 dias')
  })

  it('o cartão de outra automação não encerra esta linha', async () => {
    const other = waitEndedItem({ kind: 'event', at: NOW }, { id: 'a2' })
    const w = await row(waitItem(), { chatItems: [other] })
    expect(summary(w)).toContain('Esperando')
  })

  it('o prazo passou e a espera ainda está na lista: Espera encerrada, sem status', async () => {
    const w = await row(waitItem({ by: NOW - HOUR }), { listed: [wait({ once: { by: NOW - HOUR } })] })
    expect(summary(w)).toBe('Espera encerrada · Lembrar do PR')
    await open(w)
    expect(w.find('[data-test="wait-cancel"]').exists()).toBe(false)
  })

  it('a espera sumiu da lista (já rodou): Espera encerrada', async () => {
    const w = await row(waitItem(), { listed: [] })
    expect(summary(w)).toBe('Espera encerrada · Lembrar do PR')
  })

  it('enquanto o store não leu nada a linha não finge que a espera acabou', async () => {
    const store = useAutomationsStore(pinia)
    store.loaded = false
    const router = makeRouter()
    await router.push('/')
    const w = mount(AutomationWaitRow, { props: { item: waitItem() }, global: { plugins: [pinia, router], provide: inChat() } })
    expect(summary(w)).toContain('Esperando')
  })

  it('o cartão wait-ended sozinho (sem linha de espera no chat) vira a própria linha Espera encerrada', async () => {
    const ended = waitEndedItem({ kind: 'event', at: NOW }, { on: [{}] })
    const w = await row(ended, { listed: [], chatItems: [ended] })
    expect(summary(w)).toBe('Espera encerrada · Resumo diário · Aconteceu')
  })
})

describe('AutomationWaitRow: o relógio', () => {
  it('vira "Espera encerrada" sozinha quando o prazo passa, a cada minuto', async () => {
    const w = await row(waitItem({ by: NOW + 90_000 }), { listed: [wait({ once: { by: NOW + 90_000 } })] })
    expect(summary(w)).toContain('Esperando')
    await vi.advanceTimersByTimeAsync(60_000)
    expect(summary(w)).toContain('Esperando')
    await vi.advanceTimersByTimeAsync(60_000)
    expect(summary(w)).toBe('Espera encerrada · Lembrar do PR')
    expect(vi.getTimerCount()).toBe(0)
  })

  it('sem prazo futuro não há relógio', async () => {
    await row(waitItem({}, [{}]), { listed: [wait({ once: {} })] })
    expect(vi.getTimerCount()).toBe(0)
  })

  it('desmontar para o relógio', async () => {
    const w = await row(waitItem())
    expect(vi.getTimerCount()).toBeGreaterThan(0)
    w.unmount()
    expect(vi.getTimerCount()).toBe(0)
  })
})
