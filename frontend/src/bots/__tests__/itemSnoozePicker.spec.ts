import { describe, expect, it } from 'vitest'
import { SNOOZE_MAX_MS } from '../itemSnooze'
import { DEFAULT_SNOOZE_MINUTES, snoozeAt, snoozeDayRange, snoozeSlotOn, snoozeSlots } from '../itemSnoozePicker'

// Local dates on purpose: the picker works in the time zone of the device. Wednesday 2026-12-09 12:00.
const local = (y: number, m: number, d: number, h = 0, min = 0) => new Date(y, m - 1, d, h, min)
const NOW = local(2026, 12, 9, 12, 0).getTime()
const day = (y: number, m: number, d: number) => local(y, m, d)

describe('snoozeAt', () => {
  it('conta os minutos a partir da meia-noite local do dia', () => {
    expect(snoozeAt(day(2026, 12, 10), 9 * 60 + 15)).toBe(local(2026, 12, 10, 9, 15).getTime())
    expect(DEFAULT_SNOOZE_MINUTES).toBe(9 * 60)
  })
})

describe('snoozeSlots', () => {
  it('hoje só tem horários depois de agora, de 15 em 15 minutos', () => {
    const slots = snoozeSlots(day(2026, 12, 9), NOW)
    expect(slots[0]).toBe(12 * 60 + 15)
    expect(slots.at(-1)).toBe(23 * 60 + 45)
    expect(slots.every((slot, index) => index === 0 || slot - slots[index - 1]! === 15)).toBe(true)
  })

  it('um dia depois de hoje tem os 96 horários', () => {
    expect(snoozeSlots(day(2026, 12, 10), NOW)).toHaveLength(96)
  })

  it('um dia passado não tem horário', () => {
    expect(snoozeSlots(day(2026, 12, 8), NOW)).toEqual([])
  })

  it('no último dia só vão até a hora de agora, 366 dias depois', () => {
    const last = new Date(NOW + SNOOZE_MAX_MS)
    const slots = snoozeSlots(day(last.getFullYear(), last.getMonth() + 1, last.getDate()), NOW)
    expect(slots.at(-1)).toBe(12 * 60)
    expect(slots[0]).toBe(0)
  })

  it('o dia seguinte ao limite não tem horário', () => {
    const past = new Date(NOW + SNOOZE_MAX_MS + 86_400_000)
    expect(snoozeSlots(day(past.getFullYear(), past.getMonth() + 1, past.getDate()), NOW)).toEqual([])
  })
})

describe('snoozeSlotOn', () => {
  it('devolve o horário pedido quando ainda está livre', () => {
    expect(snoozeSlotOn(day(2026, 12, 10), 9 * 60, NOW)).toBe(9 * 60)
  })

  it('um horário que já passou hoje vai para o próximo livre', () => {
    expect(snoozeSlotOn(day(2026, 12, 9), 9 * 60, NOW)).toBe(12 * 60 + 15)
  })

  it('depois do último horário do dia fica no último', () => {
    expect(snoozeSlotOn(day(2026, 12, 9), 23 * 60 + 59, NOW)).toBe(23 * 60 + 45)
  })

  it('um dia sem horário devolve null', () => {
    expect(snoozeSlotOn(day(2026, 12, 8), 9 * 60, NOW)).toBeNull()
  })
})

describe('snoozeDayRange', () => {
  it('começa hoje e termina no dia 366 depois, à meia-noite local', () => {
    const { first, last } = snoozeDayRange(NOW)
    expect(first.getTime()).toBe(day(2026, 12, 9).getTime())
    expect(last.getTime()).toBe(day(2027, 12, 10).getTime())
  })

  it('passando das 23h45 hoje não tem mais horário: começa amanhã', () => {
    const { first } = snoozeDayRange(local(2026, 12, 9, 23, 50).getTime())
    expect(first.getTime()).toBe(day(2026, 12, 10).getTime())
  })
})
