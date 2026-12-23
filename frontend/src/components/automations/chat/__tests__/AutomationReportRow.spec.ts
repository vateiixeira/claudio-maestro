import { afterEach, describe, expect, it } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createAppRouter } from '../../../../router'
import { createMemoryHistory } from 'vue-router'
import { useSessionsStore } from '../../../../stores/sessions'
import { makeSession } from '../../../../test/factories'
import type { AutomationResultOrigin, UserItem } from '../../../../types/conversation'
import AutomationReportRow from '../AutomationReportRow.vue'
import { inChat, NOW } from './support'

enableAutoUnmount(afterEach)

const report = (overrides: Partial<UserItem> = {}, origin: Partial<AutomationResultOrigin> = {}): UserItem => ({
  type: 'user', id: 'user-m9', at: Math.floor(new Date(2026, 11, 16, 15, 7).getTime() / 1000),
  text: 'Resultado de "Ronda de erros":\n\nA busca **parou** por 4 minutos.\n\n- às 14h50\n- sem memória',
  origin: {
    kind: 'automation_result', runId: 'r1', automationId: 'a1', name: 'Ronda de erros', trigger: 'scheduled', scheduledFor: NOW,
    dispatchedAt: NOW, ...origin,
  },
  ...overrides,
})

async function row(item: UserItem = report(), arrange: (pinia: Pinia) => void = () => {}) {
  const pinia = createPinia()
  setActivePinia(pinia)
  arrange(pinia)
  const router = createAppRouter(createMemoryHistory())
  await router.push('/')
  const w = mount(AutomationReportRow, { props: { item }, global: { plugins: [pinia, router], provide: inChat() }, attachTo: document.body })
  await flushPromises()
  return w
}
type Wrapper = Awaited<ReturnType<typeof row>>
const summary = (w: Wrapper) => w.get('[data-test="automation-row-summary"]').text()
const open = async (w: Wrapper) => { await w.get('[data-test="automation-row-toggle"]').trigger('click'); await flushPromises() }
const roundInStore = (pinia: Pinia) => {
  useSessionsStore(pinia).botSessions.run4 = makeSession({
    session_id: 'run4', bot: { id: 'b1', name: 'Ana', mascot: 'A1', color: '#b3dbf4', home: false },
    automation_run: { automation_id: 'a1', run_id: 'r1', run_number: 4 },
  })
}

describe('AutomationReportRow', () => {
  it('vem recolhida, com o nome da automação e a hora da mensagem', async () => {
    const w = await row()
    expect(summary(w)).toBe('Resultado de "Ronda de erros"')
    expect(w.get('[data-test="automation-row-time"]').text()).toBe('15:07')
    expect(w.find('[data-test="report-body"]').exists()).toBe(false)
    expect(w.text()).not.toContain('A busca')
    expect(w.get('[data-item-id]').attributes('data-item-id')).toBe('user-m9')
  })

  it('aberta mostra só o texto, em markdown, sem repetir o cabeçalho', async () => {
    const w = await row()
    await open(w)
    const body = w.get('[data-test="report-body"]')
    expect(body.find('strong').text()).toBe('parou')
    expect(body.findAll('li')).toHaveLength(2)
    expect(body.text()).not.toContain('Resultado de')
  })

  it('tira o cabeçalho mesmo que a automação tenha mudado de nome depois', async () => {
    const w = await row(report({}, { name: 'Ronda nova' }))
    expect(summary(w)).toBe('Resultado de "Ronda nova"')
    await open(w)
    expect(w.get('[data-test="report-body"]').text()).toContain('A busca')
    expect(w.get('[data-test="report-body"]').text()).not.toContain('Resultado de')
  })

  it('sem o cabeçalho esperado mostra a mensagem inteira', async () => {
    const w = await row(report({ text: 'Outra coisa:\n\nResultado de "x":\n\nfim' }))
    await open(w)
    const body = w.get('[data-test="report-body"]').text()
    expect(body).toContain('Outra coisa')
    expect(body).toContain('Resultado de')
  })

  it('HTML no texto não vira marcação', async () => {
    const w = await row(report({ text: 'Resultado de "Ronda de erros":\n\n<img src=x onerror=alert(1)> oi' }))
    await open(w)
    expect(w.get('[data-test="report-body"]').find('img').exists()).toBe(false)
  })

  it('leva à conversa da ronda quando ela está nas listas', async () => {
    const w = await row(report(), roundInStore)
    await open(w)
    expect(w.get('[data-test="report-open-chat"]').attributes('href')).toBe('/bots/b1?chat=run4')
    expect(w.find('[data-test="report-open-run"]').exists()).toBe(false)
  })

  it('sem a conversa da ronda leva à execução', async () => {
    const w = await row()
    await open(w)
    expect(w.get('[data-test="report-open-run"]').attributes('href')).toBe('/automacoes/runs/r1')
    expect(w.find('[data-test="report-open-chat"]').exists()).toBe(false)
  })

  it('esperando a conversa ficar livre diz "Na fila"', async () => {
    const w = await row(report({ pending: true }))
    expect(summary(w)).toBe('Resultado de "Ronda de erros", Na fila')
  })

  it('a marca segue o que abriu a execução', async () => {
    expect((await row(report({}, { trigger: 'event' }))).get('[data-test="automation-row"]').attributes('data-mark')).toBe('event')
    expect((await row(report({}, { trigger: 'manual' }))).get('[data-test="automation-row"]').attributes('data-mark')).toBe('manual')
  })
})
