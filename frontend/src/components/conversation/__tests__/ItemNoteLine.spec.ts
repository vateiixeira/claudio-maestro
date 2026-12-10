import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { enableAutoUnmount, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { computed, defineComponent, h, type PropType } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import ItemNoteLine from '../ItemNoteLine.vue'
import { SESSION_ID_KEY } from '../../../stores/changesPanel'
import { useSessionsStore } from '../../../stores/sessions'
import { makeSession } from '../../../test/factories'
import type { NoticeItem } from '../../../types/conversation'

enableAutoUnmount(afterEach)

const item_note = {
  actor: 'owner' as const,
  words: 'marcou #12 como feito',
  items: [{ uid: 'u12', number: 12, title: 'Revisar o contrato' }],
}
const notice: NoticeItem = { type: 'notice', id: 'n1', level: 'info', text: 'Você marcou #12 como feito', item_note }

let pinia: Pinia
const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/bots/:id', name: 'bot', component: { render: () => null } }] })

// What the thread does: it provides the id of its conversation to everything under it.
function mountInThread(sessionId: string | null) {
  const Host = defineComponent({
    props: { item: { type: Object as PropType<NoticeItem>, required: true } },
    setup: (props) => () => h(ItemNoteLine, { item: props.item }),
  })
  return mount(Host, {
    props: { item: notice },
    global: { plugins: [pinia, router], provide: sessionId ? { [SESSION_ID_KEY as symbol]: computed(() => sessionId) } : {} },
  })
}

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
})

describe('ItemNoteLine: o chip do item', () => {
  it('numa conversa de bot, o chip é um link para o item no painel do bot', () => {
    useSessionsStore().botSessions = { s1: makeSession({ session_id: 's1', bot: { id: 'b1', name: 'Ana', mascot: 'A1', color: '#fff', home: true } }) }
    const chip = mountInThread('s1').get('[data-test="item-chip"]')
    expect(chip.element.tagName).toBe('A')
    expect(chip.attributes('href')).toBe('/bots/b1?item=u12')
    expect(chip.text()).toBe('#12')
    expect(chip.attributes('title')).toBe('Revisar o contrato')
  })

  it('numa conversa de worker, usa o bot para o qual ele trabalha', () => {
    useSessionsStore().botSessions = { w1: makeSession({ session_id: 'w1', acting_for_bot: { id: 'b2', name: 'Bia', mascot: 'B1', color: '#fff' } }) }
    expect(mountInThread('w1').get('[data-test="item-chip"]').attributes('href')).toBe('/bots/b2?item=u12')
  })

  it('numa conversa que não é de bot, continua um span sem link', () => {
    useSessionsStore().botSessions = { s9: makeSession({ session_id: 's9' }) }
    const chip = mountInThread('s9').get('[data-test="item-chip"]')
    expect(chip.element.tagName).toBe('SPAN')
    expect(chip.attributes('href')).toBeUndefined()
  })

  it('fora de uma conversa (sem id provido), continua um span', () => {
    const chip = mountInThread(null).get('[data-test="item-chip"]')
    expect(chip.element.tagName).toBe('SPAN')
  })

  it('mantém o data-test, o texto da linha e um chip por item', () => {
    useSessionsStore().botSessions = { s1: makeSession({ session_id: 's1', bot: { id: 'b1', name: 'Ana', mascot: 'A1', color: '#fff', home: true } }) }
    const line = mountInThread('s1').get('[data-test="item-note"]')
    expect(line.text()).toBe('Você marcou #12 como feito')
    expect(line.findAll('[data-test="item-chip"]')).toHaveLength(1)
  })
})
