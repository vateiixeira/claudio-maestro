import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { jsonResponse, makeAutomation, routeFetch } from '../../../../test/factories'
import { useAutomationsStore } from '../../../../stores/automations'
import { emptyConversation, useConversationStore } from '../../../../stores/conversation'
import type { NoticeItem, UserItem } from '../../../../types/conversation'
import NoticeBlock from '../../../conversation/NoticeBlock.vue'
import UserMessage from '../../../conversation/UserMessage.vue'
import ConversationBlock from '../../../conversation/ConversationBlock.vue'
import { resetChatState } from '../chatState'
import { inChat, makeRouter, notStartedItem, NOW, resultItem, runItem, savedItem, waitEndedItem } from './support'

enableAutoUnmount(afterEach)

let pinia: Pinia

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  resetChatState()
  vi.stubGlobal('fetch', routeFetch({ 'GET /api/automations': () => jsonResponse({ automations: [makeAutomation()], firedWaits: [] }) }))
  const store = useAutomationsStore(pinia)
  store.automations = [makeAutomation()]
  store.loaded = true
})
afterEach(() => vi.unstubAllGlobals())

async function mountIt(component: unknown, item: NoticeItem | UserItem, chatItems: unknown[] = []) {
  useConversationStore(pinia).bySession.chat1 = { ...emptyConversation('chat1'), items: chatItems as never }
  const router = makeRouter()
  await router.push('/')
  const w = mount(component as never, { props: { item } as never, global: { plugins: [pinia, router], provide: inChat() } })
  await flushPromises()
  return w
}

const plain = (extra: Partial<NoticeItem> = {}): NoticeItem => ({ type: 'notice', id: 'n1', level: 'info', text: 'Uma linha comum', ...extra })

describe('NoticeBlock: linhas de automação', () => {
  it('um aviso sem presentation continua sendo o texto simples', async () => {
    const w = await mountIt(NoticeBlock, plain())
    expect(w.text()).toBe('Uma linha comum')
    expect(w.find('[data-test="automation-row"]').exists()).toBe(false)
  })

  it('uma apresentação desconhecida (backend mais novo) também fica no texto', async () => {
    const w = await mountIt(NoticeBlock, plain({ presentation: 'outra-coisa' as never, automation_card: { presentation: 'outra-coisa' } as never }))
    expect(w.text()).toBe('Uma linha comum')
  })

  it('automation-saved sem espera é o cartão de revisão', async () => {
    const w = await mountIt(NoticeBlock, savedItem())
    expect(w.get('[data-test="automation-row"]').attributes('data-kind')).toBe('saved')
  })

  it('automation-saved de uma espera é a linha de espera', async () => {
    const w = await mountIt(NoticeBlock, savedItem({ automation: { once: { by: NOW + 3_600_000 } } }))
    expect(w.get('[data-test="automation-row"]').attributes('data-kind')).toBe('wait')
  })

  it('automation-run-not-started é a linha "Não começou"', async () => {
    const w = await mountIt(NoticeBlock, notStartedItem())
    expect(w.get('[data-test="automation-row"]').attributes('data-state')).toBe('not-started')
  })

  it('automation-result é a nota de resultado', async () => {
    const w = await mountIt(NoticeBlock, resultItem())
    expect(w.get('[data-test="automation-row"]').attributes('data-kind')).toBe('result')
  })

  it('wait-ended com a linha da espera no chat não desenha nada', async () => {
    const wait = savedItem({ automation: { once: { by: NOW } } })
    const ended = waitEndedItem({ kind: 'deadline', at: NOW })
    const w = await mountIt(NoticeBlock, ended, [wait, ended])
    expect(w.find('[data-test="automation-row"]').exists()).toBe(false)
    expect(w.find('[data-test="wait-ended-covered"]').exists()).toBe(true)
  })

  it('wait-ended sem linha de espera no chat vira a linha "Espera encerrada"', async () => {
    const ended = waitEndedItem({ kind: 'deadline', at: NOW })
    const w = await mountIt(NoticeBlock, ended, [ended])
    expect(w.get('[data-test="automation-row-summary"]').text()).toBe('Espera encerrada · Resumo diário')
  })

  it('a linha de uma espera de outra automação não cobre o cartão', async () => {
    const wait = savedItem({ automation: { id: 'a2', once: { by: NOW } } })
    const ended = waitEndedItem({ kind: 'deadline', at: NOW })
    const w = await mountIt(NoticeBlock, ended, [wait, ended])
    expect(w.find('[data-test="automation-row"]').exists()).toBe(true)
  })

  it('o ConversationBlock escolhe o bloco de aviso para essas linhas', async () => {
    const w = await mountIt(ConversationBlock, savedItem())
    expect(w.get('[data-test="automation-row"]').attributes('data-kind')).toBe('saved')
  })
})

describe('UserMessage: mensagem de um run', () => {
  it('a origem automation_run vira a linha do run, não o balão', async () => {
    const w = await mountIt(UserMessage, runItem())
    expect(w.get('[data-test="automation-row"]').attributes('data-kind')).toBe('run')
    expect(w.find('[data-test="user-message-card"]').exists()).toBe(false)
    expect(w.find('[data-test="user-message"]').exists()).toBe(false)
  })

  it('o run na fila (pendente) mostra Na fila', async () => {
    const w = await mountIt(UserMessage, runItem({}, { pending: true }))
    expect(w.get('[data-test="automation-row-summary"]').text()).toContain('Na fila')
    expect(w.find('[data-test="queued-label"]').exists()).toBe(false)
  })

  it('a mensagem da pessoa continua sendo o balão', async () => {
    const w = await mountIt(UserMessage, { type: 'user', id: 'u1', text: 'Oi' })
    expect(w.find('[data-test="user-message-card"]').exists()).toBe(true)
    expect(w.find('[data-test="automation-row"]').exists()).toBe(false)
  })

  it('a origem da orquestração continua sendo o correio de agente', async () => {
    const w = await mountIt(UserMessage, { type: 'user', id: 'u2', text: 'Cartão', origin: { kind: 'orchestration', pointer: false, messages: [] } })
    expect(w.find('[data-test="agent-mail-row"]').exists()).toBe(true)
    expect(w.find('[data-test="automation-row"]').exists()).toBe(false)
  })
})
