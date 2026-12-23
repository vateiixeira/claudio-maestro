import { describe, expect, it } from 'vitest'
import { dayLabel, isAnotherDay } from '../days'

const at = (y: number, m: number, d: number, h = 12) => new Date(y, m - 1, d, h).getTime() / 1000
const now = new Date(2026, 11, 23, 0, 30)

describe('datas da conversa', () => {
  it('diz hoje, ontem ou o dia', () => {
    expect(dayLabel(at(2026, 12, 23, 0), now)).toBe('Hoje')
    expect(dayLabel(at(2026, 12, 22, 23), now)).toBe('Ontem')
    expect(dayLabel(at(2026, 12, 21), now)).toBe('Segunda-feira, 21 de dezembro')
    expect(dayLabel(at(2025, 12, 21), now)).toBe('21 de dezembro de 2025')
  })

  it('só separa quando o dia muda e a hora é conhecida', () => {
    expect(isAnotherDay(null, at(2026, 12, 23))).toBe(true)
    expect(isAnotherDay(at(2026, 12, 22, 23), at(2026, 12, 23, 0))).toBe(true)
    expect(isAnotherDay(at(2026, 12, 23, 1), at(2026, 12, 23, 22))).toBe(false)
    expect(isAnotherDay(at(2026, 12, 22), null)).toBe(false)
  })
})
