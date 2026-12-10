import { afterEach, describe, expect, it } from 'vitest'
import { enableAutoUnmount, mount } from '@vue/test-utils'
import BotItemQuestion from '../BotItemQuestion.vue'
import { makeBotItem } from '../../../../test/factories'

enableAutoUnmount(afterEach)

const question = { eventId: 'e7', text: 'Posso **apagar** a pasta `tmp`?', gist: 'Apagar tmp?' }

describe('BotItemQuestion (esboço)', () => {
  it('mostra o texto da pergunta em markdown', () => {
    const wrapper = mount(BotItemQuestion, {
      props: { item: makeBotItem({ status: 'needs_you', question }), botName: 'Ana', disabled: false },
    })
    expect(wrapper.html()).toContain('<strong>apagar</strong>')
    expect(wrapper.html()).toContain('<code>tmp</code>')
  })

  it('não executa HTML que vem do bot', () => {
    const wrapper = mount(BotItemQuestion, {
      props: { item: makeBotItem({ question: { ...question, text: '<img src=x onerror=alert(1)>' } }), botName: 'Ana', disabled: false },
    })
    expect(wrapper.find('img').exists()).toBe(false)
  })

  it('sem pergunta não mostra nada', () => {
    const wrapper = mount(BotItemQuestion, { props: { item: makeBotItem({ question: null }), botName: 'Ana', disabled: false } })
    expect(wrapper.text()).toBe('')
  })

  it('handleKey devolve false e nada é emitido', () => {
    const wrapper = mount(BotItemQuestion, { props: { item: makeBotItem({ question }), botName: 'Ana', disabled: true } })
    const exposed = wrapper.vm as unknown as { handleKey: (event: KeyboardEvent) => boolean }
    expect(exposed.handleKey(new KeyboardEvent('keydown', { key: '1' }))).toBe(false)
    expect(wrapper.emitted()).toEqual({})
  })
})
