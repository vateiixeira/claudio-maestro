import { describe, expect, it } from 'vitest'
import { formatSnoozeTime, SNOOZE_MAX_MS, SNOOZE_STEP_MS, snoozePresets } from '../itemSnooze'

// Local dates on purpose: the presets resolve in the time zone of the device.
const at = (y: number, m: number, d: number, h = 0, min = 0) => new Date(y, m - 1, d, h, min).getTime()
const byId = (now: Date) => Object.fromEntries(snoozePresets(now).map((preset) => [preset.id, preset]))

describe('snoozePresets', () => {
  // 2026-12-10 is a Thursday.
  it('às 10h: mais tarde hoje às 18h, amanhã, segunda e uma semana, às 9h', () => {
    const presets = snoozePresets(new Date(2026, 11, 10, 10, 0))
    expect(presets.map((preset) => preset.id)).toEqual(['later', 'tomorrow', 'monday', 'week'])
    expect(presets.map((preset) => preset.at)).toEqual([
      at(2026, 12, 10, 18), at(2026, 12, 11, 9), at(2026, 12, 14, 9), at(2026, 12, 17, 9),
    ])
    expect(presets.map((preset) => preset.label)).toEqual(['Mais tarde hoje', 'Amanhã', 'Segunda', 'Em uma semana'])
  })

  it('às 16h59 ainda é "mais tarde hoje"; às 17h vira "Em 3 horas"', () => {
    expect(byId(new Date(2026, 11, 10, 16, 59)).later).toMatchObject({ at: at(2026, 12, 10, 18), label: 'Mais tarde hoje' })
    expect(byId(new Date(2026, 11, 10, 17, 0)).later).toMatchObject({ at: at(2026, 12, 10, 20, 0), label: 'Em 3 horas' })
  })

  it('às 17h30: daqui a 3 horas, às 20h30', () => {
    expect(byId(new Date(2026, 11, 10, 17, 30)).later).toMatchObject({ at: at(2026, 12, 10, 20, 30), label: 'Em 3 horas' })
  })

  it('arredonda para cima em 15 minutos', () => {
    expect(byId(new Date(2026, 11, 10, 17, 7)).later?.at).toBe(at(2026, 12, 10, 20, 15))
    expect(byId(new Date(2026, 11, 10, 17, 46)).later?.at).toBe(at(2026, 12, 10, 21, 0))
    expect(byId(new Date(2026, 11, 10, 17, 15)).later?.at).toBe(at(2026, 12, 10, 20, 15))
  })

  it('segundos e milissegundos de uma hora cheia também sobem ao próximo passo', () => {
    expect(byId(new Date(2026, 11, 10, 17, 0, 30)).later?.at).toBe(at(2026, 12, 10, 20, 15))
  })

  it('às 22h o "mais tarde" cruza a meia-noite sem quebrar', () => {
    expect(byId(new Date(2026, 11, 10, 22, 10)).later?.at).toBe(at(2026, 12, 11, 1, 15))
  })

  it('num sábado a segunda cai dois dias depois; amanhã é o domingo', () => {
    const presets = byId(new Date(2026, 11, 12, 10, 0)) // Saturday
    expect(presets.tomorrow?.at).toBe(at(2026, 12, 13, 9))
    expect(presets.monday?.at).toBe(at(2026, 12, 14, 9))
    expect(presets.week?.at).toBe(at(2026, 12, 19, 9))
  })

  it('num domingo a segunda é amanhã: a opção "Segunda" some para não repetir o horário', () => {
    const presets = snoozePresets(new Date(2026, 11, 13, 10, 0)) // Sunday
    expect(presets.map((preset) => preset.id)).toEqual(['later', 'tomorrow', 'week'])
    expect(presets.find((preset) => preset.id === 'tomorrow')?.at).toBe(at(2026, 12, 14, 9))
  })

  it('numa segunda a segunda é a da semana que vem, igual a "em uma semana": fica só esta', () => {
    const presets = snoozePresets(new Date(2026, 11, 14, 10, 0)) // Monday
    expect(presets.map((preset) => preset.id)).toEqual(['later', 'tomorrow', 'week'])
    expect(presets.find((preset) => preset.id === 'week')?.at).toBe(at(2026, 12, 21, 9))
  })

  it('todo horário é futuro e cabe no máximo', () => {
    const now = new Date(2026, 11, 10, 23, 50)
    for (const preset of snoozePresets(now)) {
      expect(preset.at).toBeGreaterThan(now.getTime())
      expect(preset.at - now.getTime()).toBeLessThanOrEqual(SNOOZE_MAX_MS)
    }
  })
})

describe('formatSnoozeTime', () => {
  const now = new Date(2026, 11, 10, 10, 0).getTime()

  it('hoje, só a hora', () => {
    expect(formatSnoozeTime(at(2026, 12, 10, 18), now)).toBe('18:00')
  })

  it('em menos de 6 dias, o dia da semana e a hora', () => {
    const text = formatSnoozeTime(at(2026, 12, 11, 9), now)
    expect(text).toMatch(/^sex/i)
    expect(text).toContain('09:00')
  })

  it('em 6 dias ou mais, o dia, o mês e a hora', () => {
    const text = formatSnoozeTime(at(2026, 12, 17, 9), now)
    expect(text).toMatch(/17/)
    expect(text).toMatch(/dez/i)
    expect(text).toContain('09:00')
    expect(text).not.toMatch(/qui/i)
  })

  it('o limite é de 6 dias corridos: 5 dias e 23 horas ainda é dia da semana', () => {
    expect(formatSnoozeTime(now + 6 * 86_400_000 - 60_000, now)).toMatch(/^[a-zç]{3}/i)
    expect(formatSnoozeTime(now + 6 * 86_400_000, now)).toMatch(/dez/i)
  })

  it('outro dia, mesmo a poucas horas (depois da meia-noite), não é "hoje"', () => {
    const late = new Date(2026, 11, 10, 23, 0).getTime()
    expect(formatSnoozeTime(at(2026, 12, 11, 1), late)).toMatch(/^sex/i)
  })
})

describe('limites', () => {
  it('passo de 15 minutos e máximo de 366 dias', () => {
    expect(SNOOZE_STEP_MS).toBe(15 * 60_000)
    expect(SNOOZE_MAX_MS).toBe(366 * 86_400_000)
  })
})
