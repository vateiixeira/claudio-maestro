import { afterEach, describe, expect, it } from 'vitest'
import { enableAutoUnmount, mount } from '@vue/test-utils'
import BotChatEmpty from '../BotChatEmpty.vue'

enableAutoUnmount(afterEach)
const bot = { name: 'Ana', mascot: 'A1', color: '#b3dbf4' }

describe('BotChatEmpty', () => {
  it('mostra o mascote em 96, o nome e a descrição do bot', () => {
    const w = mount(BotChatEmpty, { props: { bot, description: 'Cuida das finanças.' } })
    expect(w.get('[data-test="bot-avatar"]').attributes('style')).toContain('width: 96px')
    expect(w.get('[data-test="bot-chat-empty-name"]').text()).toBe('Ana')
    expect(w.get('[data-test="bot-chat-empty-text"]').text()).toBe('Cuida das finanças.')
  })

  it('sem descrição usa o subtítulo com o nome', () => {
    const w = mount(BotChatEmpty, { props: { bot, description: null } })
    expect(w.get('[data-test="bot-chat-empty-text"]').text()).toBe('Pergunte qualquer coisa a Ana. Ele lembra do que importa de uma conversa para outra.')
  })

  it('descrição só com espaços conta como sem descrição', () => {
    const w = mount(BotChatEmpty, { props: { bot, description: '   ' } })
    expect(w.get('[data-test="bot-chat-empty-text"]').text()).toContain('Pergunte qualquer coisa a Ana.')
  })
})
