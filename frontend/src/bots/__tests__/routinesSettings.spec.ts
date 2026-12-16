import { describe, expect, it } from 'vitest'
import { makeTidySummary, makeUpNext } from '../../test/factories'
import type { LookAround } from '../../types/botRoutines'
import { lookLine, tidyChanges } from '../routines'

// 4 Nov 2026, 10:00 in the local zone of the test.
const now = new Date(2026, 10, 4, 10, 0).getTime()
const at = (day: number, hour: number, minute = 0) => new Date(2026, 10, day, hour, minute).getTime()
const look = (extra: Partial<LookAround> = {}): LookAround => ({ on: true, every: 'every-4h', weekdaysOnly: false, focus: '', ...extra })

describe('lookLine', () => {
  it('desligado', () => {
    expect(lookLine(look({ on: false }), makeUpNext().state, now)).toBe('Desligado')
  })

  it('ligado e sem olhada: só o rótulo curto', () => {
    expect(lookLine(look({ every: 'twice-daily' }), makeUpNext().state, now)).toBe('Duas vezes por dia')
    expect(lookLine(look({ every: 'mornings' }), null, now)).toBe('Manhãs')
  })

  it('com a última olhada: hoje, ontem e antes', () => {
    expect(lookLine(look(), makeUpNext({ lastLookedAt: at(4, 8, 30) }).state, now)).toBe('A cada 4h · olhou 08:30')
    expect(lookLine(look({ every: 'every-2h' }), makeUpNext({ lastLookedAt: at(3, 17, 15) }).state, now)).toBe('A cada 2h · olhou ontem 17:15')
    expect(lookLine(look(), makeUpNext({ lastLookedAt: at(1, 9) }).state, now)).toBe('A cada 4h · olhou 1 nov')
  })
})

describe('tidyChanges', () => {
  it('soma o que a arrumação mexeu no MEMORY.md', () => {
    const summary = makeTidySummary({
      learned: ['a', 'b'], replaced: ['c'], filed: [{ topic: 'x', count: 3 }, { topic: 'y', count: 2 }], moved: 4, merged: 5,
    })
    expect(tidyChanges(summary)).toBe(2 + 1 + 5 + 4 + 5)
    expect(tidyChanges(makeTidySummary())).toBe(0)
  })
})
