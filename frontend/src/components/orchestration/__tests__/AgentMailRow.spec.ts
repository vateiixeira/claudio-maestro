import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { enableAutoUnmount, mount } from '@vue/test-utils'
import { computed } from 'vue'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import AgentMailRow from '../AgentMailRow.vue'
import UserMessage from '../../conversation/UserMessage.vue'
import { SESSION_ID_KEY } from '../../../stores/changesPanel'
import { useOrchestrationStore } from '../../../stores/orchestration'
import { makeDockRow } from '../../../test/factories'
import type { CoordinatorDock } from '../../../types/api'
import type { OriginMessage, UserItem } from '../../../types/conversation'

enableAutoUnmount(afterEach)
let pinia: Pinia

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
})

const message = (n: number, extra: Partial<OriginMessage> = {}): OriginMessage => ({
  id: `m${n}`, from: 'dispatch:ctx_1', type: 'worker_done', priority: 'normal', subject: `Assunto ${n}`, first_line: `Primeira linha ${n}`, ...extra,
})
const mail = (messages: OriginMessage[], pointer = false, text = 'Texto inteiro do cartão'): UserItem => ({
  type: 'user', id: 'u1', text, origin: { kind: 'orchestration', pointer, messages },
})

function mountRow(item: UserItem, rows: ReturnType<typeof makeDockRow>[] = [], timeline: CoordinatorDock['timeline'] = []) {
  useOrchestrationStore(pinia).docks.c1 = { rows, approvals: [], timeline }
  return mount(AgentMailRow, { props: { item }, global: { plugins: [pinia], provide: { [SESSION_ID_KEY as symbol]: computed(() => 'c1') } } })
}

describe('correio de agente', () => {
  it('o item com origem vira linha compacta, não o balão', () => {
    const w = mount(UserMessage, { props: { item: mail([message(1)]) }, global: { plugins: [pinia] } })
    expect(w.find('[data-test="agent-mail-row"]').exists()).toBe(true)
    expect(w.find('[data-test="user-message-card"]').exists()).toBe(false)
    expect(w.find('[data-test="user-message"]').exists()).toBe(false)
  })

  it('o item sem origem continua sendo o balão', () => {
    const w = mount(UserMessage, { props: { item: { type: 'user', id: 'u2', text: 'Oi' } }, global: { plugins: [pinia] } })
    expect(w.find('[data-test="agent-mail-row"]').exists()).toBe(false)
    expect(w.find('[data-test="user-message-card"]').exists()).toBe(true)
  })

  it('mostra remetente, palavra do tipo, assunto e primeira linha', () => {
    const w = mountRow(mail([message(1, { from: 'run:r1', type: 'status', subject: 'Andamento', first_line: 'Metade pronta' })]))
    const row = w.get('[data-test="agent-mail-row"]')
    expect(row.text()).toContain('Quem coordena')
    expect(row.text()).toContain('Status')
    expect(row.text()).toContain('Andamento')
    expect(row.text()).toContain('Metade pronta')
  })

  it('o remetente dispatch mostra o título da Task que o dock conhece e, senão, o id', () => {
    const known = mountRow(mail([message(1, { from: 'dispatch:ctx_1' })]), [makeDockRow({ dispatchId: 'ctx_1', title: 'Migrar o banco' })])
    expect(known.text()).toContain('Migrar o banco')
    const unknown = mountRow(mail([message(1, { from: 'dispatch:ctx_zzz' })]), [makeDockRow({ dispatchId: 'ctx_1', title: 'Migrar o banco' })])
    expect(unknown.text()).toContain('ctx_zzz')
    expect(unknown.text()).not.toContain('Migrar o banco')
  })

  it('um Relato de um Dispatch já concluído (fora do dock) mostra o título da linha do tempo', () => {
    const start: CoordinatorDock['timeline'] = [{ kind: 'start', at: 1, dispatchId: 'ctx_done', title: 'Migrar o banco', workerSessionId: 'w9', followUp: false }]
    const w = mountRow(mail([message(1, { from: 'dispatch:ctx_done', type: 'worker_done' })]), [], start)
    expect(w.get('[data-test="agent-mail-sender"]').text()).toBe('Migrar o banco')
    expect(w.text()).not.toContain('ctx_done')
  })

  it.each([
    ['worker_done', 'Relato'], ['status', 'Status'], ['escalation', 'Alerta'], ['question', 'Pergunta'], ['answer', 'Resposta'],
    ['dispatch', 'Task'], ['handoff', 'Repasse'], ['coisa_nova', 'coisa_nova'],
  ])('a palavra do tipo %s é "%s"', (type, word) => {
    const w = mountRow(mail([message(1, { type })]))
    expect(w.get('[data-test="agent-mail-type"]').text()).toBe(word)
  })

  it('uma linha por mensagem e a seta expande o texto inteiro do cartão', async () => {
    const w = mountRow(mail([message(1), message(2)], false, 'Corpo completo do cartão'))
    expect(w.findAll('[data-test="agent-mail-message"]')).toHaveLength(2)
    expect(w.find('[data-test="agent-mail-text"]').exists()).toBe(false)
    const toggle = w.get('[data-test="agent-mail-toggle"]')
    expect(toggle.attributes('aria-expanded')).toBe('false')
    await toggle.trigger('click')
    expect(toggle.attributes('aria-expanded')).toBe('true')
    expect(w.get('[data-test="agent-mail-text"]').text()).toBe('Corpo completo do cartão')
    await toggle.trigger('click')
    expect(w.find('[data-test="agent-mail-text"]').exists()).toBe(false)
  })

  it('um lote de 7 mostra 5 linhas, "Mais 2" e "7 mensagens"', () => {
    const w = mountRow(mail(Array.from({ length: 7 }, (_, i) => message(i + 1))))
    expect(w.findAll('[data-test="agent-mail-message"]')).toHaveLength(5)
    expect(w.get('[data-test="agent-mail-more"]').text()).toContain('Mais 2')
    expect(w.get('[data-test="agent-mail-more"]').text()).toContain('7 mensagens')
  })

  it('um lote de 5 não mostra o resumo do lote', () => {
    const w = mountRow(mail(Array.from({ length: 5 }, (_, i) => message(i + 1))))
    expect(w.findAll('[data-test="agent-mail-message"]')).toHaveLength(5)
    expect(w.find('[data-test="agent-mail-more"]').exists()).toBe(false)
  })

  it('o cartão que só aponta diz que a mensagem é grande demais', () => {
    expect(mountRow(mail([message(1)], true)).text()).toContain('Mensagem grande demais para aparecer aqui: o agente lê inteira')
    expect(mountRow(mail([message(1)], false)).text()).not.toContain('Mensagem grande demais')
  })

  it('sem a conversa injetada (outra tela) ainda mostra o id da Task', () => {
    const w = mount(AgentMailRow, { props: { item: mail([message(1)]) }, global: { plugins: [pinia] } })
    expect(w.text()).toContain('ctx_1')
  })
})
