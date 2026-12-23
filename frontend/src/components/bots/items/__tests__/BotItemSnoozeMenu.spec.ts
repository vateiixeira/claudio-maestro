import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import BotItemSnoozeMenu from '../BotItemSnoozeMenu.vue'
import { formatSnoozeTime, snoozePresets } from '../../../../bots/itemSnooze'

enableAutoUnmount(afterEach)

const local = (y: number, m: number, d: number, h = 0, min = 0) => new Date(y, m - 1, d, h, min)
const entries = () => [...document.querySelectorAll<HTMLElement>('[role="menuitem"]')]
const labels = () => entries().map((entry) => entry.querySelector('[data-label]')?.textContent?.trim() ?? entry.textContent?.trim())

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
})
afterEach(() => {
  vi.useRealTimers()
  document.body.innerHTML = ''
})

async function open(now: Date, snoozedUntil: number | null = null) {
  vi.setSystemTime(now)
  const wrapper = mount(BotItemSnoozeMenu, { props: { snoozedUntil }, attachTo: document.body })
  await wrapper.get('button').trigger('click')
  await flushPromises()
  return wrapper
}

describe('BotItemSnoozeMenu', () => {
  it('o botão se chama Adiar', () => {
    const wrapper = mount(BotItemSnoozeMenu, { props: { snoozedUntil: null }, attachTo: document.body })
    expect(wrapper.get('button').attributes('aria-label')).toBe('Adiar')
    expect(wrapper.get('button').attributes('aria-haspopup')).toBe('menu')
  })

  it('numa quarta às 12h mostra os quatro presets e "Escolher horário…", cada um com o horário', async () => {
    const now = local(2026, 12, 9, 12)
    await open(now)
    expect(labels()).toEqual(['Mais tarde hoje', 'Amanhã', 'Segunda', 'Em uma semana', 'Escolher horário…'])
    const first = entries()[0]!
    expect(first.textContent).toContain(formatSnoozeTime(snoozePresets(now)[0]!.at, now.getTime()))
  })

  it('num domingo "Segunda" some e o menu funciona com três presets', async () => {
    const wrapper = await open(local(2026, 12, 13, 10))
    expect(labels()).toEqual(['Mais tarde hoje', 'Amanhã', 'Em uma semana', 'Escolher horário…'])
    entries()[1]!.click()
    expect(wrapper.emitted('snooze')).toEqual([[local(2026, 12, 14, 9).getTime()]])
  })

  it('numa segunda "Segunda" também some (cairia na semana que vem)', async () => {
    await open(local(2026, 12, 14, 10))
    expect(labels()).toEqual(['Mais tarde hoje', 'Amanhã', 'Em uma semana', 'Escolher horário…'])
  })

  it('depois das 17h o primeiro preset vira "Em 3 horas"', async () => {
    await open(local(2026, 12, 9, 17, 30))
    expect(labels()[0]).toBe('Em 3 horas')
  })

  it('escolher um preset emite snooze com o horário e fecha o menu', async () => {
    const now = local(2026, 12, 9, 12)
    const wrapper = await open(now)
    entries()[1]!.click()
    await flushPromises()
    expect(wrapper.emitted('snooze')).toEqual([[local(2026, 12, 10, 9).getTime()]])
    expect(document.querySelector('[role="menu"]')).toBeNull()
  })

  it('sem adiamento não oferece Trazer de volta nem título', async () => {
    await open(local(2026, 12, 9, 12))
    expect(labels()).not.toContain('Trazer de volta')
    expect(document.querySelector('[role="menu"]')?.textContent).not.toContain('Adiado até')
  })

  it('adiado: o título diz até quando e Trazer de volta emite unsnooze', async () => {
    const now = local(2026, 12, 9, 12)
    const until = local(2026, 12, 11, 9).getTime()
    const wrapper = await open(now, until)
    expect(document.querySelector('[role="menu"]')?.textContent).toContain(`Adiado até ${formatSnoozeTime(until, now.getTime())}`)
    const unsnooze = entries().find((entry) => entry.textContent?.includes('Trazer de volta'))!
    unsnooze.click()
    expect(wrapper.emitted('unsnooze')).toHaveLength(1)
    expect(wrapper.emitted('snooze')).toBeUndefined()
  })

  it('"Escolher horário…" abre o diálogo; o horário escolhido sai como snooze e o diálogo fecha', async () => {
    const wrapper = await open(local(2026, 12, 9, 12))
    entries().find((entry) => entry.textContent?.includes('Escolher horário…'))!.click()
    await flushPromises()
    const dialog = document.querySelector('[role="dialog"]')
    expect(dialog?.textContent).toContain('Adiar até')
    ;(dialog!.querySelector('[data-test="snooze-confirm"]') as HTMLElement).click()
    await flushPromises()
    expect(wrapper.emitted('snooze')).toEqual([[local(2026, 12, 10, 9).getTime()]])
    expect(document.querySelector('[role="dialog"]')).toBeNull()
  })

  it('"Voltar" fecha o diálogo sem adiar e devolve o foco ao botão', async () => {
    const wrapper = await open(local(2026, 12, 9, 12))
    entries().find((entry) => entry.textContent?.includes('Escolher horário…'))!.click()
    await flushPromises()
    ;(document.querySelector('[data-test="snooze-back"]') as HTMLElement).click()
    await flushPromises()
    expect(document.querySelector('[role="dialog"]')).toBeNull()
    expect(wrapper.emitted('snooze')).toBeUndefined()
    expect(document.activeElement).toBe(wrapper.get('button').element)
  })
})
