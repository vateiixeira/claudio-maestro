import { afterEach, describe, expect, it } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import type { AutomationResultNote } from '../../../../types/conversation'
import AutomationResultRow from '../AutomationResultRow.vue'
import { inChat, makeRouter, resultItem } from './support'

enableAutoUnmount(afterEach)

async function row(note: Partial<AutomationResultNote> = {}) {
  const pinia = createPinia()
  setActivePinia(pinia)
  const router = makeRouter()
  await router.push('/')
  const w = mount(AutomationResultRow, { props: { item: resultItem(note) }, global: { plugins: [pinia, router], provide: inChat() }, attachTo: document.body })
  await flushPromises()
  return w
}
type Wrapper = Awaited<ReturnType<typeof row>>
const summary = (w: Wrapper) => w.get('[data-test="automation-row-summary"]').text()
const open = async (w: Wrapper) => { await w.get('[data-test="automation-row-toggle"]').trigger('click'); await flushPromises() }

describe('AutomationResultRow', () => {
  it('agendada que terminou: Agendada · nome · Terminou', async () => {
    const w = await row()
    expect(summary(w)).toBe('Agendada · Resumo diário · Terminou')
    expect(w.get('[data-test="automation-row"]').attributes('data-mark')).toBe('schedule')
    expect(w.find('[data-test="automation-failed-mark"]').exists()).toBe(false)
  })

  it('evento: o lead é Evento', async () => {
    const w = await row({ trigger: 'event' })
    expect(summary(w)).toBe('Evento · Resumo diário · Terminou')
    expect(w.get('[data-test="automation-row"]').attributes('data-mark')).toBe('event')
  })

  it('não conseguiu terminar: o texto e a marca vermelha', async () => {
    const w = await row({ outcome: 'couldNotFinish' })
    expect(summary(w)).toBe('Agendada · Resumo diário · Não conseguiu terminar')
    expect(w.find('[data-test="automation-failed-mark"]').exists()).toBe(true)
  })

  it('a hora é a da nota, até o minuto', async () => {
    const w = await row({ at: new Date(2026, 11, 16, 9, 41, 37).getTime() })
    expect(w.get('[data-test="automation-row-time"]').text()).toBe('09:41')
  })

  it('aberta mostra o resultado em markdown', async () => {
    const w = await row({ result: 'Tudo **certo** hoje.\n\n- um\n- dois' })
    expect(w.find('[data-test="result-body"]').exists()).toBe(false)
    await open(w)
    const body = w.get('[data-test="result-body"]')
    expect(body.find('strong').text()).toBe('certo')
    expect(body.findAll('li')).toHaveLength(2)
  })

  it('HTML no resultado não vira marcação', async () => {
    const w = await row({ result: '<img src=x onerror=alert(1)> oi' })
    await open(w)
    expect(w.get('[data-test="result-body"]').find('img').exists()).toBe(false)
  })

  it('a nota diz que o bot ainda não leu, até a próxima mensagem', async () => {
    const w = await row()
    await open(w)
    expect(w.get('[data-test="result-read-note"]').text()).toBe('Zeca ainda não leu isto. Vai com a sua próxima mensagem.')
  })

  it('a nota diz que o bot leu quando há a mensagem que a levou', async () => {
    const w = await row({ readWith: 'm7' })
    await open(w)
    expect(w.get('[data-test="result-read-note"]').text()).toBe('Zeca leu isto com a sua próxima mensagem.')
  })

  it('a nota diz que chegou antes de o chat ser limpo', async () => {
    const w = await row({ cleared: true })
    await open(w)
    expect(w.get('[data-test="result-read-note"]').text()).toBe('Chegou antes de o chat ser limpo. Não vai para Zeca.')
  })

  it('Abrir run leva ao run', async () => {
    const w = await row()
    await open(w)
    const link = w.get('[data-test="result-open-run"]')
    expect(link.text()).toBe('Abrir run')
    expect(link.attributes('href')).toBe('/automacoes/runs/r1')
  })
})
