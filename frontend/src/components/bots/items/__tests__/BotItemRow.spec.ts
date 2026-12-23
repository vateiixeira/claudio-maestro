import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { enableAutoUnmount, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import BotItemRow from '../BotItemRow.vue'
import { makeBotItem } from '../../../../test/factories'
import type { BotItem } from '../../../../types/api'

enableAutoUnmount(afterEach)

const NOW = 1_800_000_000_000

beforeEach(() => setActivePinia(createPinia()))

function mountRow(item: Partial<BotItem> = {}, props: Record<string, unknown> = {}) {
  return mount(BotItemRow, {
    props: {
      item: makeBotItem({ uid: 'u7', number: 7, title: 'Pagar o boleto', lastActivityAt: NOW - 3 * 3_600_000, ...item }),
      unseen: false, stale: false, selected: false, selecting: false, now: NOW, ...props,
    },
    attachTo: document.body,
  })
}

describe('BotItemRow', () => {
  it('mostra o número, o título e a idade curta da última atividade', () => {
    const wrapper = mountRow()
    const open = wrapper.get('[data-test="item-open"]')
    expect(open.text()).toContain('#7')
    expect(open.text()).toContain('Pagar o boleto')
    expect(wrapper.get('[data-test="item-age"]').text()).toBe('3 h')
  })

  it('o glifo e a linha dizem o status por escrito', () => {
    const wrapper = mountRow({ status: 'waiting' })
    expect(wrapper.get('[data-test="item-open"]').text()).toContain('Aguardando')
  })

  it('a segunda linha diz o que o bot pergunta ou o que o item aguarda; nos outros estados, só o número', () => {
    const asking = mountRow({ status: 'needs_you', question: { eventId: 'e5', text: 'Pago hoje ou amanhã?\nO valor é o mesmo.', gist: 'Pago hoje ou amanhã?' } })
    expect(asking.get('[data-test="item-detail"]').text()).toBe('Pago hoje ou amanhã?')
    const waiting = mountRow({ status: 'waiting', wait: { text: 'a resposta do banco', at: NOW } })
    expect(waiting.get('[data-test="item-detail"]').text()).toBe('Espera a resposta do banco')
    const working = mountRow()
    expect(working.find('[data-test="item-detail"]').exists()).toBe(false)
    expect(working.get('[data-test="item-number"]').text()).toBe('#7')
  })

  it('o título longo fica truncado, com o texto inteiro na dica', () => {
    const wrapper = mountRow({ title: 'Um título muito comprido '.repeat(10) })
    const title = wrapper.get('[data-test="item-title"]')
    expect(title.classes()).toContain('truncate')
    expect(title.attributes('title')).toContain('Um título muito comprido')
  })

  it('o ponto de não visto tem nome acessível e só aparece quando não visto', async () => {
    const wrapper = mountRow()
    expect(wrapper.find('[data-test="item-unseen"]').exists()).toBe(false)
    await wrapper.setProps({ unseen: true })
    expect(wrapper.get('[data-test="item-unseen"]').attributes('aria-label')).toBe('Novidade ainda não vista')
  })

  it('no grupo Parados mostra o ponto "Parado"', async () => {
    const wrapper = mountRow({ status: 'needs_you' }, { stale: true })
    expect(wrapper.get('[data-test="item-stale"]').attributes('aria-label')).toBe('Parado')
    await wrapper.setProps({ stale: false })
    expect(wrapper.find('[data-test="item-stale"]').exists()).toBe(false)
  })

  it('item adiado mostra "até …" no lugar da idade', () => {
    const wrapper = mountRow({ snoozed: true, snoozedUntil: NOW + 2 * 3_600_000 })
    expect(wrapper.get('[data-test="item-age"]').text()).toMatch(/^até /)
  })

  it('clicar na linha pede para abrir; Enter também, por ser um botão', async () => {
    const wrapper = mountRow()
    await wrapper.get('[data-test="item-open"]').trigger('click')
    expect(wrapper.emitted('open')).toHaveLength(1)
    expect(wrapper.get('[data-test="item-open"]').element.tagName).toBe('BUTTON')
  })

  it('a caixa de seleção é um checkbox com o título no nome e avisa se veio com shift', async () => {
    const wrapper = mountRow()
    const box = wrapper.get('[data-test="item-select"]')
    expect(box.attributes('role')).toBe('checkbox')
    expect(box.attributes('aria-label')).toBe('Selecionar Pagar o boleto')
    expect(box.attributes('aria-checked')).toBe('false')
    await box.trigger('click')
    await box.trigger('click', { shiftKey: true })
    expect(wrapper.emitted('select')).toEqual([[false], [true]])
    await wrapper.setProps({ selected: true })
    expect(wrapper.get('[data-test="item-select"]').attributes('aria-checked')).toBe('true')
  })

  it('com seleção ativa a caixa fica à mostra no lugar do glifo', async () => {
    const wrapper = mountRow()
    expect(wrapper.get('[data-test="item-select"]').classes()).not.toContain('flex')
    await wrapper.setProps({ selecting: true })
    expect(wrapper.get('[data-test="item-select"]').classes()).toContain('flex')
  })

  it('Feito e Cancelar pedem a mudança; só nos itens abertos', async () => {
    const wrapper = mountRow()
    await wrapper.get('[data-test="item-done"]').trigger('click')
    await wrapper.get('[data-test="item-cancel"]').trigger('click')
    expect(wrapper.emitted('done')).toHaveLength(1)
    expect(wrapper.emitted('cancel')).toHaveLength(1)
    expect(wrapper.get('[data-test="item-done"]').attributes('aria-label')).toBe('Marcar como feito')
    expect(wrapper.get('[data-test="item-cancel"]').attributes('aria-label')).toBe('Cancelar item')
    expect(wrapper.get('[data-test="item-snooze"]').attributes('aria-label')).toBe('Adiar')

    for (const status of ['done', 'canceled'] as const) {
      const closed = mountRow({ status })
      expect(closed.find('[data-test="item-done"]').exists()).toBe(false)
      expect(closed.find('[data-test="item-cancel"]').exists()).toBe(false)
      expect(closed.find('[data-test="item-snooze"]').exists()).toBe(false)
    }
  })

  it('escolher um horário no adiar sobe o instante', async () => {
    const wrapper = mountRow()
    await wrapper.get('[data-test="item-snooze"]').trigger('click')
    const entries = document.querySelectorAll<HTMLElement>('[data-test="item-menu-entry"]')
    expect(entries.length).toBeGreaterThan(2)
    entries[0]!.click()
    expect(wrapper.emitted('snooze')).toHaveLength(1)
    expect(typeof wrapper.emitted('snooze')![0]![0]).toBe('number')
  })
})
