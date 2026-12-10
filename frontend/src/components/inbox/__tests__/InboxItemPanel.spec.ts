import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import { defineComponent, h } from 'vue'

// The page of the item has its own tests: here it is a stub that records its props and can ask to go back.
vi.mock('../../bots/items/BotItemView.vue', () => ({
  default: defineComponent({
    name: 'BotItemView',
    props: ['uid', 'botId', 'stepper', 'backLabel'],
    emits: ['back'],
    setup(props, { emit }) {
      return () => h('section', { 'data-test': 'item-view', tabindex: -1, 'data-uid': props.uid, 'data-bot': props.botId, 'data-stepper': String(props.stepper) }, [
        h('button', { 'data-test': 'item-back', onClick: () => emit('back') }, props.backLabel),
        h('input', { 'data-test': 'stub-field' }),
      ])
    },
  }),
}))

import InboxItemPanel from '../InboxItemPanel.vue'
import { createAppRouter } from '../../../router'
import { useBotsStore } from '../../../stores/bots'
import { makeBot, makeBotItem } from '../../../test/factories'

enableAutoUnmount(afterEach)
let pinia: Pinia

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  useBotsStore(pinia).bots = [makeBot({ id: 'b1', name: 'Ana' })]
})

const item = makeBotItem({ uid: 'it7', number: 7, title: 'Publicar a versão', status: 'needs_you' })
async function mountPanel() {
  const router = createAppRouter(createMemoryHistory())
  await router.push('/inbox')
  const wrapper = mount(InboxItemPanel, { props: { item }, global: { plugins: [pinia, router] }, attachTo: document.body })
  await flushPromises()
  return { wrapper, router }
}

describe('InboxItemPanel', () => {
  it('é um painel com o nome "Item {número} de {bot}"', async () => {
    const { wrapper } = await mountPanel()
    const panel = wrapper.get('[data-test="inbox-item-panel"]')
    expect(panel.attributes('role')).toBe('dialog')
    expect(panel.attributes('aria-label')).toBe('Item 7 de Ana')
  })

  it('mostra a página do item, sem os botões de anterior e próximo', async () => {
    const { wrapper } = await mountPanel()
    const view = wrapper.get('[data-test="item-view"]')
    expect(view.attributes('data-uid')).toBe('it7')
    expect(view.attributes('data-bot')).toBe('b1')
    expect(view.attributes('data-stepper')).toBe('false')
  })

  it('"Abrir no bot" leva à página do bot com o item aberto', async () => {
    const { wrapper } = await mountPanel()
    const link = wrapper.get('[data-test="inbox-open-in-bot"]')
    expect(link.text()).toBe('Abrir no bot')
    expect(link.attributes('href')).toBe('/bots/b1?item=it7')
  })

  it('o foco vai para a página do item ao abrir', async () => {
    const { wrapper } = await mountPanel()
    expect(document.activeElement).toBe(wrapper.get('[data-test="item-view"]').element)
  })

  it('o botão fechar pede para fechar', async () => {
    const { wrapper } = await mountPanel()
    const close = wrapper.get('[data-test="inbox-panel-close"]')
    expect(close.attributes('aria-label')).toBe('Fechar')
    await close.trigger('click')
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('o voltar da página do item se chama "Fechar", não "Início"', async () => {
    const { wrapper } = await mountPanel()
    expect(wrapper.get('[data-test="item-back"]').text()).toBe('Fechar')
  })

  it('o voltar da página do item também fecha', async () => {
    const { wrapper } = await mountPanel()
    await wrapper.get('[data-test="item-back"]').trigger('click')
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('Esc com o foco no cabeçalho fecha', async () => {
    const { wrapper } = await mountPanel()
    await wrapper.get('[data-test="inbox-open-in-bot"]').trigger('keydown', { key: 'Escape' })
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('Esc num campo da página do item não fecha o painel', async () => {
    const { wrapper } = await mountPanel()
    await wrapper.get('[data-test="stub-field"]').trigger('keydown', { key: 'Escape' })
    expect(wrapper.emitted('close')).toBeUndefined()
  })
})
