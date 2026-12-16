import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { formatWaitTime, ranText, upcomingAt, upcomingShort } from '../when'

// Every time is built in the local zone of the test, and the zone is fixed per block (`process.env.TZ`), so the day a time falls on
// is the one the person would see.
const originalTz = process.env.TZ

function local(month: number, day: number, hour = 0, minute = 0, second = 0): number {
  return new Date(2026, month - 1, day, hour, minute, second).getTime()
}

describe('horários, num dia comum (quarta, 4 de novembro de 2026, 10:00)', () => {
  const now = local(11, 4, 10, 0)

  it('upcomingShort: menos de uma hora é "em N min"', () => {
    expect(upcomingShort(now + 12 * 60_000, now)).toBe('em 12 min')
    expect(upcomingShort(now + 30_000, now)).toBe('em 1 min')
    expect(upcomingShort(now + 59 * 60_000, now)).toBe('em 59 min')
  })

  it('upcomingShort: hoje é a hora, ou "15h" na hora cheia', () => {
    expect(upcomingShort(local(11, 4, 18, 30), now)).toBe('18:30')
    expect(upcomingShort(local(11, 4, 15, 0), now)).toBe('15h')
    expect(upcomingShort(local(11, 4, 11, 0), now)).toBe('11h')
  })

  it('upcomingShort: amanhã é o dia da semana e a hora', () => {
    expect(upcomingShort(local(11, 5, 3, 0), now)).toBe('qui 03h')
    expect(upcomingShort(local(11, 5, 17, 30), now)).toBe('qui 17:30')
  })

  it('upcomingShort: até seis dias é o dia da semana; depois, o dia e o mês', () => {
    expect(upcomingShort(local(11, 6, 9, 0), now)).toBe('sex')
    expect(upcomingShort(local(11, 8, 9, 0), now)).toBe('dom')
    expect(upcomingShort(local(11, 10, 9, 0), now)).toBe('ter')
    expect(upcomingShort(local(11, 11, 9, 0), now)).toBe('11 nov')
    expect(upcomingShort(local(11, 24, 9, 0), now)).toBe('24 nov')
    expect(upcomingShort(local(12, 2, 9, 0), now)).toBe('2 dez')
  })

  it('upcomingShort: o sábado tem acento', () => {
    expect(upcomingShort(local(11, 7, 9, 0), now)).toBe('sáb')
  })

  it('upcomingAt: hoje, amanhã e depois', () => {
    expect(upcomingAt(local(11, 4, 18, 30), now)).toBe('Hoje às 18:30')
    expect(upcomingAt(local(11, 4, 15, 0), now)).toBe('Hoje às 15h')
    expect(upcomingAt(local(11, 5, 3, 0), now)).toBe('Amanhã às 03h')
    expect(upcomingAt(local(11, 6, 17, 0), now)).toBe('sex 17h')
    expect(upcomingAt(local(11, 14, 17, 0), now)).toBe('14 nov, 17h')
  })

  it('formatWaitTime: até seis dias é "sex 17h" ou "sex 17:30"; depois, "14 nov, 17h"', () => {
    expect(formatWaitTime(local(11, 6, 17, 0), now)).toBe('sex 17h')
    expect(formatWaitTime(local(11, 6, 17, 30), now)).toBe('sex 17:30')
    expect(formatWaitTime(local(11, 14, 17, 0), now)).toBe('14 nov, 17h')
    expect(formatWaitTime(local(11, 14, 17, 30), now)).toBe('14 nov, 17:30')
  })

  it('formatWaitTime: os segundos só aparecem quando o horário os tem', () => {
    expect(formatWaitTime(local(11, 6, 17, 30, 5), now)).toBe('sex 17:30:05')
    expect(formatWaitTime(local(11, 6, 17, 0, 5), now)).toBe('sex 17:00:05')
    expect(formatWaitTime(local(11, 6, 17, 30, 0), now)).toBe('sex 17:30')
  })

  it('ranText: hoje é a hora; ontem, "ontem"; antes, o dia e o mês', () => {
    expect(ranText(local(11, 4, 9, 15), now)).toBe('Rodou 09:15')
    expect(ranText(local(11, 4, 8, 0), now)).toBe('Rodou 08h')
    expect(ranText(local(11, 3, 23, 40), now)).toBe('Rodou ontem')
    expect(ranText(local(11, 2, 9, 0), now)).toBe('Rodou 2 nov')
    expect(ranText(local(10, 11, 9, 0), now)).toBe('Rodou 11 out')
  })

  it('ranText: o horário vai até o minuto, mesmo com segundos', () => {
    expect(ranText(local(11, 4, 9, 15, 37), now)).toBe('Rodou 09:15')
    expect(ranText(local(11, 4, 8, 0, 59), now)).toBe('Rodou 08h')
    expect(ranText(local(11, 4, 0, 0, 5), now)).toBe('Rodou 00h')
  })

  it('formatWaitTime continua mostrando os segundos do prazo', () => {
    expect(formatWaitTime(local(11, 6, 17, 30, 5), now)).toBe('sex 17:30:05')
  })

  it('um horário que já passou não vira "em N min"', () => {
    expect(upcomingShort(now - 5 * 60_000, now)).toBe('09:55')
  })
})

// Review Focus 4: near midnight and at the change of daylight saving time.
describe.each(['America/Sao_Paulo', 'America/New_York'])('perto da meia-noite e da virada do horário de verão (%s)', (zone) => {
  beforeAll(() => { process.env.TZ = zone })
  afterAll(() => {
    if (originalTz === undefined) delete process.env.TZ
    else process.env.TZ = originalTz
  })

  it('a zona do teste é a pedida', () => {
    // On 1 November the clocks of New York are back to standard time (UTC-5); São Paulo is at UTC-3 all year.
    expect(new Date(2026, 10, 1, 12).getTimezoneOffset()).toBe(zone === 'America/New_York' ? 300 : 180)
    expect(new Date(2026, 9, 31, 12).getTimezoneOffset()).toBe(zone === 'America/New_York' ? 240 : 180)
  })

  it('às 23:50, 00:10 é "em 20 min" e 01:30 do dia seguinte é "amanhã"', () => {
    const now = local(11, 4, 23, 50)
    expect(upcomingShort(local(11, 5, 0, 10), now)).toBe('em 20 min')
    expect(upcomingShort(local(11, 5, 1, 30), now)).toBe('qui 01:30')
    expect(upcomingAt(local(11, 5, 1, 30), now)).toBe('Amanhã às 01:30')
    expect(upcomingShort(local(11, 4, 23, 55), now)).toBe('em 5 min')
  })

  it('às 23:50, cinco minutos depois da meia-noite de depois de amanhã já é outro dia: "sex"', () => {
    const now = local(11, 4, 23, 50)
    expect(upcomingShort(local(11, 6, 0, 5), now)).toBe('sex')
    expect(ranText(local(11, 4, 0, 5), now)).toBe('Rodou 00:05')
    expect(ranText(local(11, 3, 23, 55), now)).toBe('Rodou ontem')
  })

  it('no domingo 1 de novembro, o dia tem 24 ou 25 horas e ainda assim hoje é hoje e amanhã é amanhã', () => {
    const now = local(11, 1, 12, 0)
    expect(upcomingAt(local(11, 1, 23, 30), now)).toBe('Hoje às 23:30')
    expect(upcomingShort(local(11, 1, 23, 30), now)).toBe('23:30')
    expect(upcomingAt(local(11, 2, 0, 30), now)).toBe('Amanhã às 00:30')
    expect(upcomingShort(local(11, 2, 8, 0), now)).toBe('seg 08h')
    expect(upcomingShort(local(11, 7, 8, 0), now)).toBe('sáb')
    expect(upcomingShort(local(11, 8, 8, 0), now)).toBe('8 nov')
  })

  it('na véspera da virada, o dia seguinte continua sendo amanhã', () => {
    const now = local(10, 31, 22, 0)
    expect(upcomingAt(local(11, 1, 8, 0), now)).toBe('Amanhã às 08h')
    expect(upcomingAt(local(11, 2, 8, 0), now)).toBe('seg 08h')
    expect(ranText(local(10, 31, 7, 0), local(11, 1, 9, 0))).toBe('Rodou ontem')
  })
})
