import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { enableAutoUnmount, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import BotItemsGroup from '../BotItemsGroup.vue'
import { makeBotItem } from '../../../../test/factories'

enableAutoUnmount(afterEach)
beforeEach(() => setActivePinia(createPinia()))

function mountGroup(props: Record<string, unknown> = {}) {
  return mount(BotItemsGroup, {
    props: {
      id: 'stale', title: 'Parados', count: 2, rows: [makeBotItem({ uid: 'u1' })], open: true, moreCount: 0, reading: false, readFailed: false,
      unseenCount: 0, unseen: () => false, selected: new Set<string>(), selecting: false, now: Date.now(), staleReason: 'Sem atividade há 5 dias.', staleCount: 2,
      ...props,
    },
  })
}

describe('BotItemsGroup', () => {
  it('"Cancelar todos" avisa na hora, sem confirmação, e some quando não há parados', async () => {
    const wrapper = mountGroup()
    const button = wrapper.get('[data-test="stale-cancel-all"]')
    expect(button.text()).toBe('Cancelar todos (2)')
    await button.trigger('click')
    expect(wrapper.emitted('cancelStale')).toHaveLength(1)
    await wrapper.setProps({ staleCount: 0, count: 0, rows: [] })
    expect(wrapper.find('[data-test="stale-cancel-all"]').exists()).toBe(false)
  })

  it('só o grupo que espera a pessoa leva a fermata', () => {
    expect(mountGroup({ id: 'needs_you', title: 'Espera você' }).get('[data-test="group-toggle"]').find('.text-secondary').exists()).toBe(true)
    expect(mountGroup({ id: 'working', title: 'Em andamento' }).get('[data-test="group-toggle"]').find('.text-secondary').exists()).toBe(false)
  })

  it('sem cabeçalho o grupo mostra as linhas sempre abertas e não tem botão de dobrar', () => {
    const wrapper = mountGroup({ id: 'needs_you', title: 'Espera você', headless: true, open: false })
    expect(wrapper.find('[data-test="group-toggle"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-test="item-row"]')).toHaveLength(1)
  })
})
