import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { enableAutoUnmount, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import InboxItemRow from '../InboxItemRow.vue'
import { useBotsStore } from '../../../stores/bots'
import { makeBot, makeBotItem } from '../../../test/factories'
import type { BotItem } from '../../../types/api'

enableAutoUnmount(afterEach)
let pinia: Pinia

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  useBotsStore(pinia).bots = [makeBot({ id: 'b1', name: 'Ana', mascot: 'A1', color: '#b3dbf4' })]
})

const asked = (overrides: Partial<BotItem> = {}) =>
  makeBotItem({
    uid: 'it7', number: 7, title: 'Publicar a versão', status: 'needs_you',
    question: { eventId: 'e5', text: 'Posso publicar agora?\nSe sim, qual tag?', gist: 'Posso publicar agora?' },
    lastActivityAt: Date.now() - 5 * 60_000,
    ...overrides,
  })
const mountRow = (props: Record<string, unknown> = {}) =>
  mount(InboxItemRow, { props: { item: asked(), ...props }, global: { plugins: [pinia] } })

describe('InboxItemRow', () => {
  it('mostra o mascote e o nome do bot, o título, o contexto com a pergunta e a hora', () => {
    const wrapper = mountRow()
    expect(wrapper.find('[data-test="bot-avatar"]').exists()).toBe(true)
    expect(wrapper.get('[data-test="inbox-item-bot"]').text()).toBe('Ana')
    expect(wrapper.get('[data-test="inbox-item-title"]').text()).toBe('Publicar a versão')
    expect(wrapper.get('[data-test="inbox-item-context"]').text()).toBe('#7 · Posso publicar agora?')
    expect(wrapper.get('[data-test="inbox-item-time"]').text()).toBe('há 5 min')
  })

  it('sem pergunta o contexto diz "Precisa de você"', () => {
    const wrapper = mountRow({ item: asked({ question: null }) })
    expect(wrapper.get('[data-test="inbox-item-context"]').text()).toBe('#7 · Precisa de você')
  })

  it('uma pergunta sem resumo também cai em "Precisa de você"', () => {
    const wrapper = mountRow({ item: asked({ question: { eventId: 'e5', text: '', gist: '' } }) })
    expect(wrapper.get('[data-test="inbox-item-context"]').text()).toBe('#7 · Precisa de você')
  })

  it('o botão tem o nome acessível "{bot}: item {número}, {título}"', () => {
    const wrapper = mountRow()
    expect(wrapper.get('[data-test="inbox-item-open"]').attributes('aria-label')).toBe('Ana: item 7, Publicar a versão')
  })

  it('o estado "precisa de você" tem forma própria no mascote, não só cor', () => {
    expect(mountRow().get('[data-test="bot-badge"]').attributes('data-shape')).toBe('triangle')
  })

  it('o clique pede para abrir o painel', async () => {
    const wrapper = mountRow()
    await wrapper.get('[data-test="inbox-item-open"]').trigger('click')
    expect(wrapper.emitted('open')).toHaveLength(1)
  })

  it('como opção da lista leva role, aria-selected e o foco do cursor', () => {
    const wrapper = mountRow({ option: true, focused: true })
    const row = wrapper.get('[data-test="inbox-item-row"]')
    expect(row.attributes('role')).toBe('option')
    expect(row.attributes('aria-selected')).toBe('true')
    expect(row.attributes('id')).toBe('inbox-option-item-it7')
    expect(row.attributes('data-focused')).toBe('true')
  })

  it('fora da lista de teclado não é uma opção', () => {
    const row = mountRow().get('[data-test="inbox-item-row"]')
    expect(row.attributes('role')).toBeUndefined()
    expect(row.attributes('aria-selected')).toBeUndefined()
  })

  it('focus() leva o foco ao botão da linha', () => {
    const wrapper = mount(InboxItemRow, { props: { item: asked() }, global: { plugins: [pinia] }, attachTo: document.body })
    ;(wrapper.vm as unknown as { focus: () => void }).focus()
    expect(document.activeElement).toBe(wrapper.get('[data-test="inbox-item-open"]').element)
  })

  it('usa o nome do dono do item quando o bot não está na lista', () => {
    useBotsStore(pinia).bots = []
    const wrapper = mountRow()
    expect(wrapper.get('[data-test="inbox-item-bot"]').text()).toBe('Ana')
    expect(wrapper.find('[data-test="bot-avatar"]').exists()).toBe(false)
  })
})
