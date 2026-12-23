import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import { resetHeld } from '../../../../bots/itemAsk'
import { createAppRouter } from '../../../../router'
import { jsonResponse, makeBotItem, routeFetch } from '../../../../test/factories'
import type { BotItem, BotItemDecision } from '../../../../types/api'
import BotChatQuestion from '../BotChatQuestion.vue'

enableAutoUnmount(afterEach)
beforeEach(() => {
  resetHeld()
  setActivePinia(createPinia())
})
afterEach(() => vi.unstubAllGlobals())

const may: BotItemDecision = { prompt: 'Posso investigar o servidor?', options: [{ label: 'Pode, só leitura' }, { label: 'Não' }], recommended: 0 }
const when: BotItemDecision = { prompt: 'Quando?', options: [{ label: 'Hoje' }, { label: 'Amanhã' }] }

function asked(decisions: BotItemDecision[] = [may], extra: Partial<BotItem> = {}): BotItem {
  return makeBotItem({
    uid: 'it2', number: 2, title: 'Busca lenta', status: 'needs_you',
    question: { eventId: 'e7', text: 'A busca falhou 13 vezes.', gist: 'g', ...(decisions.length ? { decisions } : {}) }, ...extra,
  })
}
const answered = (item: BotItem) => ({ item: { ...item, status: 'in_progress', question: null }, events: [] })

type Sent = Record<string, unknown>
function mountCard(item: BotItem, respond: (body: Sent) => Response | Promise<Response>, paused = false) {
  const sent: Sent[] = []
  vi.stubGlobal('fetch', routeFetch({
    'POST /api/bot-items/it2/comments': (init?: RequestInit) => {
      const body = JSON.parse(String(init?.body)) as Sent
      sent.push(body)
      return respond(body)
    },
    'GET /api/bot-items/it2': () => jsonResponse({ item: { ...item, question: { ...item.question!, open: [1] } }, events: [], more_after: null }),
    'GET /api/bot-items/needs-you': () => jsonResponse([]),
  }))
  const router = createAppRouter(createMemoryHistory())
  const wrapper = mount(BotChatQuestion, { props: { item, botName: 'Ana', paused }, global: { plugins: [router] }, attachTo: document.body })
  return { wrapper, sent, router }
}

describe('a pergunta de um item no chat', () => {
  it('diz quem pergunta, leva ao item e mostra o contexto e as opções', () => {
    const { wrapper } = mountCard(asked(), () => jsonResponse({}))
    expect(wrapper.text()).toContain('Pergunta de Ana')
    const link = wrapper.get('[data-test="chat-question-item"]')
    expect(link.text()).toContain('#2')
    expect(link.text()).toContain('Busca lenta')
    expect(link.attributes('href')).toBe('/itens/2')
    expect(wrapper.findAll('[data-test="ask-option"]').map((row) => row.text())[0]).toContain('Pode, só leitura')
  })

  it('escolher uma opção responde à pergunta do item e o cartão sai', async () => {
    const item = asked()
    const { wrapper, sent } = mountCard(item, () => jsonResponse(answered(item)))
    await wrapper.findAll('[data-test="ask-option"]')[0]!.trigger('click')
    await flushPromises()
    expect(sent).toHaveLength(1)
    expect(sent[0]).toMatchObject({ text: 'Pode, só leitura', answers: 'e7' })
    expect(sent[0]!.request_id).toBeTruthy()
    expect(wrapper.find('[data-test="chat-question"]').exists()).toBe(false)
  })

  it('uma pergunta nova do mesmo item volta a mostrar o cartão', async () => {
    const item = asked()
    const { wrapper } = mountCard(item, () => jsonResponse(answered(item)))
    await wrapper.findAll('[data-test="ask-option"]')[0]!.trigger('click')
    await flushPromises()
    await wrapper.setProps({ item: { ...item, question: { ...item.question!, eventId: 'e9' } } })
    expect(wrapper.find('[data-test="chat-question"]').exists()).toBe(true)
  })

  it('a falha aparece no cartão, que fica, e a nova tentativa usa o mesmo request_id', async () => {
    const item = asked()
    let tries = 0
    const { wrapper, sent } = mountCard(item, () => (++tries === 1 ? jsonResponse({ detail: 'Falhou' }, 500) : jsonResponse(answered(item))))
    await wrapper.findAll('[data-test="ask-option"]')[0]!.trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).not.toBe('')
    await wrapper.findAll('[data-test="ask-option"]')[0]!.trigger('click')
    await flushPromises()
    expect(sent[1]!.request_id).toBe(sent[0]!.request_id)
    expect(wrapper.find('[data-test="chat-question"]').exists()).toBe(false)
  })

  it('com várias decisões, só mostra as que ainda esperam resposta', async () => {
    const { wrapper } = mountCard(asked([may, when]), () => jsonResponse({}))
    await flushPromises()
    expect(wrapper.get('[data-test="ask-decision"]').attributes('aria-label')).toBe('Quando?')
  })

  it('sem opções, responde com as próprias palavras ali mesmo', async () => {
    const item = asked([])
    const { wrapper, sent } = mountCard(item, () => jsonResponse(answered(item)))
    expect(wrapper.text()).toContain('A busca falhou 13 vezes.')
    expect(wrapper.get('[data-test="chat-question-send"]').attributes('disabled')).toBeDefined()
    await wrapper.get('[data-test="chat-question-text"]').setValue('  Pode seguir ')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(sent[0]).toMatchObject({ text: 'Pode seguir', answers: 'e7' })
    expect(wrapper.find('[data-test="chat-question"]').exists()).toBe(false)
  })

  it('com o bot pausado não responde e diz por quê', async () => {
    const { wrapper } = mountCard(asked(), () => jsonResponse({}), true)
    expect(wrapper.findAll('[data-test="ask-option"]')[0]!.attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('pausado')
  })
})
