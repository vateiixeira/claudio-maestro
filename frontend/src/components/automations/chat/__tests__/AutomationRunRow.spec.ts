import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { jsonResponse, makeAutomation, routeFetch } from '../../../../test/factories'
import { useAutomationsStore } from '../../../../stores/automations'
import { useNoticeStore } from '../../../../stores/notice'
import type { NoticeItem, UserItem } from '../../../../types/conversation'
import AutomationRunRow from '../AutomationRunRow.vue'
import { resetChatState } from '../chatState'
import { inChat, makeRouter, notStartedItem, NOW, runItem } from './support'

enableAutoUnmount(afterEach)

const LONG = Array.from({ length: 12 }, (_, n) => `Linha ${n + 1} das instruções`).join('\n')
let pinia: Pinia
let calls: string[]
let writeText: ReturnType<typeof vi.fn>

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  resetChatState()
  calls = []
  const base = routeFetch({
    'POST /api/automations/runs/r1/send-again': () => jsonResponse({ run_id: 'r1', session_id: 'chat1', message_id: 'm2', queued: false }),
  })
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    calls.push(`${init?.method ?? 'GET'} ${url}`)
    return base(url, init)
  }))
  writeText = vi.fn(async () => {})
  Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
})
afterEach(() => vi.unstubAllGlobals())

async function row(item: UserItem | NoticeItem, { listed = [makeAutomation()], fired = [] as string[] } = {}) {
  const store = useAutomationsStore(pinia)
  store.automations = listed
  store.firedWaits = fired
  store.loaded = true
  const router = makeRouter()
  await router.push('/')
  const w = mount(AutomationRunRow, { props: { item }, global: { plugins: [pinia, router], provide: inChat() }, attachTo: document.body })
  await flushPromises()
  return w
}
type Wrapper = Awaited<ReturnType<typeof row>>
const summary = (w: Wrapper) => w.get('[data-test="automation-row-summary"]').text()
const toggle = (w: Wrapper) => w.get('[data-test="automation-row-toggle"]')
const open = async (w: Wrapper) => { await toggle(w).trigger('click'); await flushPromises() }

describe('AutomationRunRow: run que rodou', () => {
  it('agendada: lead, nome e a agenda; a hora é a do envio', async () => {
    const w = await row(runItem())
    expect(summary(w)).toBe('Agendada, Resumo diário, Todo dia às 08:30')
    expect(w.get('[data-test="automation-row-time"]').text()).toBe('14h')
    expect(w.get('[data-test="automation-row"]').attributes('data-mark')).toBe('schedule')
  })

  it('atrasada mais de um minuto: prevista X, rodou Y', async () => {
    const w = await row(runItem({ dispatchedAt: NOW + 4 * 60_000 }))
    expect(summary(w)).toBe('Agendada, Resumo diário, prevista 14h, rodou 14:04')
  })

  it('com atraso de até um minuto vale a agenda', async () => {
    const w = await row(runItem({ dispatchedAt: NOW + 60_000 }))
    expect(summary(w)).toContain('Todo dia às 08:30')
  })

  it('sem a automação na lista a linha ainda diz o que sabe', async () => {
    const w = await row(runItem(), { listed: [] })
    expect(summary(w)).toBe('Agendada, Resumo diário')
  })

  it('manual: Rodar agora, marca de play, sem fatos', async () => {
    const w = await row(runItem({ trigger: 'manual', scheduledFor: null }))
    expect(summary(w)).toBe('Rodar agora, Resumo diário')
    expect(w.get('[data-test="automation-row"]').attributes('data-mark')).toBe('manual')
  })

  it('evento: Evento, marca de raio', async () => {
    const w = await row(runItem({ trigger: 'event', scheduledFor: null }))
    expect(summary(w)).toBe('Evento, Resumo diário')
    expect(w.get('[data-test="automation-row"]').attributes('data-mark')).toBe('event')
  })

  it('espera: Espera encerrada, Prazo atingido, hora, marca de prazo', async () => {
    const wait = makeAutomation({ once: { by: NOW }, schedule: null, rrule: '' })
    const w = await row(runItem(), { listed: [wait] })
    expect(summary(w)).toBe('Espera encerrada, Resumo diário, Prazo atingido, 14h')
    expect(w.get('[data-test="automation-row"]').attributes('data-mark')).toBe('deadline')
  })

  it('a espera que já disparou e saiu da lista continua sendo espera (firedWaits)', async () => {
    const w = await row(runItem(), { listed: [], fired: ['a1'] })
    expect(summary(w)).toContain('Espera encerrada')
  })

  it('na fila (item pendente): Na fila', async () => {
    const w = await row(runItem({}, { pending: true }))
    expect(summary(w)).toBe('Agendada, Resumo diário, Na fila')
  })

  it('o nome acessível diz o tipo, o nome e o motivo', async () => {
    const label = (w: Wrapper) => toggle(w).attributes('aria-label')
    expect(await label(await row(runItem()))).toBe('Execução de automação. Agendada: Resumo diário. Prevista 14h.')
    expect(await label(await row(runItem({}, { pending: true })))).toBe('Execução de automação. Agendada: Resumo diário. Na fila.')
    expect(await label(await row(runItem({ trigger: 'manual', scheduledFor: null })))).toBe('Execução de automação. Rodar agora: Resumo diário.')
    const wait = makeAutomation({ once: {} })
    expect(await label(await row(runItem(), { listed: [wait] }))).toBe('Execução de automação. Espera encerrada: Resumo diário. Prazo atingido.')
  })

  it('aberta mostra as instruções; curtas ficam inteiras, sem "Mostrar tudo"', async () => {
    const w = await row(runItem())
    await open(w)
    expect(w.get('[data-test="run-instructions-title"]').text()).toBe('Instruções')
    expect(w.get('[data-test="run-instructions"]').text()).toBe('Resuma os PRs abertos.\nSeja breve.')
    expect(w.find('[data-test="run-show-all"]').exists()).toBe(false)
  })

  it('instruções longas são cortadas e Mostrar tudo / Mostrar menos alternam', async () => {
    const w = await row(runItem({}, { text: LONG }))
    await open(w)
    const box = w.get('[data-test="run-instructions"]')
    expect(box.classes()).toContain('line-clamp-6')
    expect(w.get('[data-test="run-show-all"]').text()).toBe('Mostrar tudo')
    await w.get('[data-test="run-show-all"]').trigger('click')
    expect(w.get('[data-test="run-instructions"]').classes()).not.toContain('line-clamp-6')
    expect(w.get('[data-test="run-show-all"]').text()).toBe('Mostrar menos')
    expect(w.get('[data-test="run-instructions"]').text()).toBe(LONG)
  })

  it('Copiar instruções copia o texto inteiro', async () => {
    const w = await row(runItem({}, { text: LONG }))
    await open(w)
    await w.get('[data-test="run-copy"]').trigger('click')
    expect(writeText).toHaveBeenCalledWith(LONG)
  })

  it('a linha de run não oferece Enviar de novo nem Erro', async () => {
    const w = await row(runItem())
    await open(w)
    expect(w.find('[data-test="run-send-again"]').exists()).toBe(false)
    expect(w.find('[data-test="run-error"]').exists()).toBe(false)
  })
})

describe('AutomationRunRow: não começou', () => {
  it('Não começou, nome, com a marca vermelha', async () => {
    const w = await row(notStartedItem())
    expect(summary(w)).toBe('Não começou, Resumo diário')
    expect(w.find('[data-test="automation-failed-mark"]').exists()).toBe(true)
    expect(toggle(w).attributes('aria-label')).toBe('Execução de automação. Não começou: Resumo diário. Não começou.')
  })

  it('aberta mostra o erro e as instruções que iam ser enviadas', async () => {
    const w = await row(notStartedItem({ error: 'O bot está pausado.', text: 'Confira os PRs abertos.' }))
    await open(w)
    expect(w.get('[data-test="run-error-title"]').text()).toBe('Erro')
    expect(w.get('[data-test="run-error"]').text()).toBe('O bot está pausado.')
    expect(w.get('[data-test="run-instructions"]').text()).toBe('Confira os PRs abertos.')
    expect(w.get('[data-test="run-open-automation"]').attributes('href')).toBe('/automacoes?automation=a1')
  })

  it('a automação apagada não tem Abrir automação', async () => {
    const w = await row(notStartedItem(), { listed: [] })
    await open(w)
    expect(w.find('[data-test="run-open-automation"]').exists()).toBe(false)
  })

  it('Enviar de novo (run de espera): chama o backend uma vez e vira "Enviado de novo"', async () => {
    const w = await row(notStartedItem())
    const send = w.get('[data-test="run-send-again"]')
    expect(send.text()).toBe('Enviar de novo')
    await send.trigger('click')
    await send.trigger('click')
    await flushPromises()
    expect(calls.filter((c) => c === 'POST /api/automations/runs/r1/send-again')).toHaveLength(1)
    expect(w.find('[data-test="run-send-again"]').exists()).toBe(false)
    expect(w.get('[data-test="run-sent-again"]').text()).toBe('Enviado de novo')
  })

  it('o "Enviado de novo" sobrevive a montar a linha outra vez', async () => {
    const first = await row(notStartedItem())
    await first.get('[data-test="run-send-again"]').trigger('click')
    await flushPromises()
    first.unmount()
    const again = await row(notStartedItem())
    expect(again.find('[data-test="run-send-again"]').exists()).toBe(false)
    expect(again.find('[data-test="run-sent-again"]').exists()).toBe(true)
  })

  it('sem prazo de espera (run comum) não há Enviar de novo', async () => {
    const w = await row(notStartedItem({ automation: { once: null } }))
    expect(w.find('[data-test="run-send-again"]').exists()).toBe(false)
  })

  it('um erro do backend vai ao aviso e o botão continua', async () => {
    vi.stubGlobal('fetch', routeFetch({ 'POST /api/automations/runs/r1/send-again': () => jsonResponse({ detail: { code: 'bot_paused', message: 'O bot está pausado.' } }, 409) }))
    const w = await row(notStartedItem())
    await w.get('[data-test="run-send-again"]').trigger('click')
    await flushPromises()
    expect(useNoticeStore(pinia).message).toBe('O bot está pausado.')
    expect(w.find('[data-test="run-send-again"]').exists()).toBe(true)
  })

  it('"já enviado" (outra aba, outra visita) vira "Enviado de novo"', async () => {
    vi.stubGlobal('fetch', routeFetch({ 'POST /api/automations/runs/r1/send-again': () => jsonResponse({ detail: { code: 'already_sent', message: 'Já foi enviado.' } }, 409) }))
    const w = await row(notStartedItem())
    await w.get('[data-test="run-send-again"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-test="run-sent-again"]').exists()).toBe(true)
  })
})

it('vincula o lugar do evento ao GitHub e deixa URL inválida como texto', async () => {
  const place = { kind: 'pr' as const, repo: 'acme/loja', number: 12, url: 'https://github.com/acme/loja/pull/12' }
  const w = await row(runItem({ trigger: 'event', place }))
  const link = w.get('a[data-test="run-place"]')
  expect(link.text()).toBe('PR acme/loja#12')
  expect(link.attributes()).toMatchObject({ href: place.url, target: '_blank', rel: 'noopener noreferrer' })
  await w.setProps({ item: runItem({ trigger: 'event', place: { ...place, url: 'https://github.com@evil.test/acme/loja/pull/12' } }) })
  expect(w.find('a[data-test="run-place"]').exists()).toBe(false)
  expect(w.get('[data-test="run-place"]').text()).toBe('PR acme/loja#12')
})
