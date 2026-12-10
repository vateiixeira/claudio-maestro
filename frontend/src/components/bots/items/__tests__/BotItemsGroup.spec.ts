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
  it('a confirmação de Parados fecha quando o grupo esvazia, e não volta sozinha', async () => {
    const wrapper = mountGroup()
    await wrapper.get('[data-test="stale-cancel-all"]').trigger('click')
    expect(wrapper.find('[data-test="stale-confirm"]').exists()).toBe(true)
    await wrapper.setProps({ staleCount: 0, count: 0, rows: [] })
    expect(wrapper.find('[data-test="stale-confirm"]').exists()).toBe(false)
    await wrapper.setProps({ staleCount: 2, count: 2 })
    expect(wrapper.find('[data-test="stale-confirm"]').exists()).toBe(false)
  })

  it('sem cabeçalho o grupo mostra as linhas sempre abertas e não tem botão de dobrar', () => {
    const wrapper = mountGroup({ id: 'needs_you', title: 'Precisa de você', headless: true, open: false })
    expect(wrapper.find('[data-test="group-toggle"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-test="item-row"]')).toHaveLength(1)
  })
})
