import { describe, expect, it } from 'vitest'
import { runTime } from '../display'

// Times are built in the zone of the test, so the day a time falls on is the one the person would see.
const local = (month: number, day: number, hour = 0, minute = 0, second = 0) =>
  new Date(2026, month - 1, day, hour, minute, second).getTime()

describe('runTime', () => {
  const now = local(11, 4, 10, 0)

  it('hoje é a hora, até o minuto: os segundos de um run não aparecem', () => {
    expect(runTime(local(11, 4, 9, 15, 37), now)).toBe('09:15')
    expect(runTime(local(11, 4, 8, 0, 59), now)).toBe('08h')
    expect(runTime(local(11, 4, 9, 30), now)).toBe('09:30')
  })

  it('em outro dia traz o dia e a hora, também até o minuto', () => {
    expect(runTime(local(11, 6, 17, 30, 12), now)).toBe('sex 17:30')
    expect(runTime(local(11, 2, 17, 0, 41), now)).toBe('2 nov, 17h')
  })
})
