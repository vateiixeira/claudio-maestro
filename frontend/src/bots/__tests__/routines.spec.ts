import { describe, expect, it } from 'vitest'
import { makeTidySummary, makeTidyUpView, makeUpNext } from '../../test/factories'
import type { LookAround } from '../../types/botRoutines'
import {
  LOOK_STEPS_SHOWN, everyText, lookRowState, lookedText, minutesOf, tidyLine, tidyRowFact, tidyRowState,
} from '../routines'

// 4 Nov 2026, 10:00 in the local zone of the test.
const now = new Date(2026, 10, 4, 10, 0).getTime()
const at = (day: number, hour: number, minute = 0, second = 0) => new Date(2026, 10, day, hour, minute, second).getTime()

const look = (extra: Partial<LookAround> = {}): LookAround => ({ on: true, every: 'every-4h', weekdaysOnly: false, focus: '', ...extra })

describe('LOOK_STEPS_SHOWN', () => {
  it('são oito passos', () => expect(LOOK_STEPS_SHOWN).toBe(8))
})

describe('everyText (RA K 9.4)', () => {
  it('cada preset, sem dias úteis', () => {
    expect(everyText(look({ every: 'every-4h' }))).toBe('das 8h às 20h, a cada 4 horas')
    expect(everyText(look({ every: 'every-2h' }))).toBe('das 8h às 20h, a cada 2 horas')
    expect(everyText(look({ every: 'twice-daily' }))).toBe('duas vezes por dia, às 8h e às 13h')
    expect(everyText(look({ every: 'mornings' }))).toBe('toda manhã, às 8h')
  })

  it('com dias úteis, o prefixo vem antes', () => {
    expect(everyText(look({ every: 'every-4h', weekdaysOnly: true }))).toBe('dias úteis, das 8h às 20h, a cada 4 horas')
    expect(everyText(look({ every: 'mornings', weekdaysOnly: true }))).toBe('dias úteis, toda manhã, às 8h')
  })
})

describe('lookedText', () => {
  it('hoje: a hora, cortada no minuto', () => {
    expect(lookedText(at(4, 8, 30, 45), now)).toBe('Olhou 08:30')
    expect(lookedText(at(4, 8), now)).toBe('Olhou 08h')
  })

  it('ontem: "ontem" com a hora', () => {
    expect(lookedText(at(3, 17, 15), now)).toBe('Olhou ontem 17:15')
  })

  it('antes de ontem: o dia e o mês', () => {
    expect(lookedText(at(1, 9), now)).toBe('Olhou 1 nov')
    expect(lookedText(at(20, 9) - 365 * 86_400_000, now)).toMatch(/^Olhou \d+ [a-z]{3}$/)
  })
})

describe('tidyRowFact', () => {
  it('a frase de cada frequência', () => {
    expect(tidyRowFact('night')).toBe('Toda noite depois das 3h, ou assim que este computador acordar')
    expect(tidyRowFact('week')).toBe('Uma vez por semana depois das 3h, ou assim que este computador acordar')
  })
})

describe('tidyLine', () => {
  it('desligada', () => {
    expect(tidyLine(makeTidyUpView({ setting: { on: false, every: 'night' } }), now)).toBe('Desligado')
  })

  it('toda noite, sem última arrumação', () => {
    expect(tidyLine(makeTidyUpView(), now)).toBe('Toda noite depois das 3h, ou assim que este computador acordar')
  })

  it('toda semana, com a última arrumação ontem', () => {
    const view = makeTidyUpView({ setting: { on: true, every: 'week' }, last: makeTidySummary({ at: at(3, 3, 10) }) })
    expect(tidyLine(view, now)).toBe('Uma vez por semana depois das 3h, ou assim que este computador acordar · última arrumação ontem')
  })

  it('a última arrumação hoje e antes de ontem', () => {
    expect(tidyLine(makeTidyUpView({ last: makeTidySummary({ at: at(4, 3, 5) }) }), now)).toMatch(/ · última arrumação hoje$/)
    expect(tidyLine(makeTidyUpView({ last: makeTidySummary({ at: at(1, 3, 5) }) }), now)).toMatch(/ · última arrumação 1 nov$/)
  })
})

describe('lookRowState', () => {
  it('desligado e sem rodar: pausado', () => {
    expect(lookRowState(look({ on: false }), null)).toBe('paused')
  })

  it('rodando', () => {
    expect(lookRowState(look(), makeUpNext({ running: true }))).toBe('running')
  })

  it('o último look falhou', () => {
    expect(lookRowState(look(), makeUpNext({ error: 'Não terminou.' }))).toBe('failed')
  })

  it('rodando de novo depois de uma falha conta como rodando', () => {
    expect(lookRowState(look(), makeUpNext({ running: true, error: 'x' }))).toBe('running')
  })

  it('ligado e quieto: nada', () => {
    expect(lookRowState(look(), makeUpNext())).toBeNull()
    expect(lookRowState(look(), null)).toBeNull()
  })
})

describe('tidyRowState', () => {
  it('desligada e sem rodar: pausada', () => {
    expect(tidyRowState(makeTidyUpView({ setting: { on: false, every: 'night' } }))).toBe('paused')
  })

  it('rodando', () => {
    expect(tidyRowState(makeTidyUpView({ running: true }))).toBe('running')
    expect(tidyRowState(makeTidyUpView({ running: true, setting: { on: false, every: 'night' } }))).toBe('running')
  })

  it('a última falhou', () => {
    expect(tidyRowState(makeTidyUpView({ error: 'Não terminou.' }))).toBe('failed')
  })

  it('ligada e quieta: nada', () => {
    expect(tidyRowState(makeTidyUpView())).toBeNull()
  })
})

describe('minutesOf', () => {
  it('arredonda para minutos, com o mínimo de 1', () => {
    expect(minutesOf(20_000)).toBe(1)
    expect(minutesOf(0)).toBe(1)
    expect(minutesOf(180_000)).toBe(3)
    expect(minutesOf(200_000)).toBe(3)
  })
})
