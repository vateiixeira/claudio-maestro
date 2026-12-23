import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, mount } from '@vue/test-utils'
import BotItemSnoozeChoices from '../BotItemSnoozeChoices.vue'

enableAutoUnmount(afterEach)

// Wednesday 2026-12-09 10:00.
const NOW = new Date(2026, 11, 9, 10)

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(NOW)
})
afterEach(() => vi.useRealTimers())

const mountChoices = (snoozedUntil: number | null = null) => mount(BotItemSnoozeChoices, { props: { snoozedUntil }, attachTo: document.body })
const ids = (wrapper: ReturnType<typeof mountChoices>) => wrapper.findAll('[data-test="snooze-choice"]').map((choice) => choice.attributes('data-id'))

describe('BotItemSnoozeChoices', () => {
  it('mostra os horários comuns à vista e "Escolher horário…"', () => {
    const wrapper = mountChoices()
    expect(ids(wrapper)).toEqual(['later', 'tomorrow', 'monday', 'week'])
    expect(wrapper.get('[data-id="tomorrow"]').text()).toBe('Amanhã')
    expect(wrapper.get('[data-test="item-snooze"]').text()).toBe('Escolher horário…')
    expect(wrapper.get('[role="group"]').attributes('aria-label')).toBe('Adiar')
  })

  it('um clique adia, com a hora contada no clique e não na abertura da página', async () => {
    const wrapper = mountChoices()
    await wrapper.get('[data-id="tomorrow"]').trigger('click')
    expect(wrapper.emitted('snooze')).toEqual([[new Date(2026, 11, 10, 9).getTime()]])
    vi.setSystemTime(new Date(2026, 11, 10, 10))
    await wrapper.get('[data-id="tomorrow"]').trigger('click')
    expect(wrapper.emitted('snooze')![1]).toEqual([new Date(2026, 11, 11, 9).getTime()])
  })

  it('"Escolher horário…" abre o calendário, e cancelar não adia', async () => {
    const wrapper = mountChoices()
    await wrapper.get('[data-test="item-snooze"]').trigger('click')
    expect(wrapper.find('[role="dialog"]').exists()).toBe(true)
    await wrapper.get('[data-test="snooze-back"]').trigger('click')
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    expect(wrapper.emitted('snooze')).toBeUndefined()
  })

  it('adiado: diz até quando, traz de volta e ainda deixa escolher outro horário', async () => {
    const wrapper = mountChoices(new Date(2026, 11, 10, 9).getTime())
    expect(wrapper.get('[data-test="item-snoozed"]').text()).toMatch(/^Adiado até /)
    expect(ids(wrapper)).toEqual([])
    expect(wrapper.find('[data-test="item-snooze"]').exists()).toBe(true)
    await wrapper.get('[data-test="item-unsnooze"]').trigger('click')
    expect(wrapper.emitted('snooze')).toEqual([[null]])
  })
})
