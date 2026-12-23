import { describe, expect, it } from 'vitest'
import { cronState, defaultSchedule, ruleToSchedule, scheduleText, scheduleToRule, nextOccurrence, sameSchedule, type EditorSchedule } from '../schedule'

const base = defaultSchedule()
const with_ = (changes: Partial<EditorSchedule>): EditorSchedule => ({ ...base, ...changes })

describe('scheduleToRule', () => {
  it('escreve as RRULEs dos presets como o backend', () => {
    expect(scheduleToRule(with_({ cadence: 'hourly', minute: 15 }))).toBe('FREQ=HOURLY;BYMINUTE=15')
    expect(scheduleToRule(with_({ cadence: 'daily', time: '08:30' }))).toBe('FREQ=DAILY;BYHOUR=8;BYMINUTE=30')
    expect(scheduleToRule(with_({ cadence: 'weekdays', time: '18:05' }))).toBe('FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;BYHOUR=18;BYMINUTE=5')
    expect(scheduleToRule(with_({ cadence: 'weekly', time: '09:00', day: 0 }))).toBe('FREQ=WEEKLY;BYDAY=SU;BYHOUR=9;BYMINUTE=0')
    expect(scheduleToRule(with_({ cadence: 'weekly', time: '09:00', day: 6 }))).toBe('FREQ=WEEKLY;BYDAY=SA;BYHOUR=9;BYMINUTE=0')
  })

  it('um cron vai como está (sem as bordas) e sem agenda é a regra vazia', () => {
    expect(scheduleToRule(with_({ cadence: 'cron', cron: '  */5 9-17 * * 1-5 ' }))).toBe('*/5 9-17 * * 1-5')
    expect(scheduleToRule(with_({ cadence: 'none' }))).toBe('')
  })
})

describe('ruleToSchedule', () => {
  it('lê as quatro formas de RRULE', () => {
    expect(ruleToSchedule('FREQ=HOURLY;BYMINUTE=45')).toMatchObject({ cadence: 'hourly', minute: 45 })
    expect(ruleToSchedule('FREQ=DAILY;BYHOUR=8;BYMINUTE=30')).toMatchObject({ cadence: 'daily', time: '08:30' })
    expect(ruleToSchedule('FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;BYHOUR=7;BYMINUTE=0')).toMatchObject({ cadence: 'weekdays', time: '07:00' })
    expect(ruleToSchedule('FREQ=WEEKLY;BYDAY=WE;BYHOUR=21;BYMINUTE=5')).toMatchObject({ cadence: 'weekly', time: '21:05', day: 3 })
  })

  it('lê os crons equivalentes aos presets', () => {
    expect(ruleToSchedule('10 * * * *')).toMatchObject({ cadence: 'hourly', minute: 10 })
    expect(ruleToSchedule('30 8 * * *')).toMatchObject({ cadence: 'daily', time: '08:30' })
    expect(ruleToSchedule('0 9 * * 1-5')).toMatchObject({ cadence: 'weekdays', time: '09:00' })
    expect(ruleToSchedule('0 9 * * 0')).toMatchObject({ cadence: 'weekly', day: 0, time: '09:00' })
    expect(ruleToSchedule('15  6   * * 5')).toMatchObject({ cadence: 'weekly', day: 5, time: '06:15' })
  })

  it('o resto vira cron, guardando a regra como veio', () => {
    expect(ruleToSchedule('*/5 * * * *')).toMatchObject({ cadence: 'cron', cron: '*/5 * * * *' })
    expect(ruleToSchedule('0 9 1 * *')).toMatchObject({ cadence: 'cron', cron: '0 9 1 * *' })
    expect(ruleToSchedule('0 9 * * 1-3')).toMatchObject({ cadence: 'cron', cron: '0 9 * * 1-3' })
    expect(ruleToSchedule('61 * * * *').cadence).toBe('cron')
  })

  it('uma RRULE que o editor não representa é "custom", só de leitura, e guarda a regra como veio', () => {
    for (const rule of [
      'FREQ=WEEKLY;BYDAY=MO,WE,FR;BYHOUR=9;BYMINUTE=0', 'FREQ=WEEKLY;BYDAY=MO,TU;BYHOUR=9;BYMINUTE=0', 'FREQ=DAILY;BYHOUR=25;BYMINUTE=0',
      'FREQ=HOURLY', 'FREQ=WEEKLY;BYDAY=MO,MO,TU,WE,TH,FR;BYHOUR=9;BYMINUTE=0',
    ]) {
      expect(ruleToSchedule(rule), rule).toMatchObject({ cadence: 'custom', cron: rule })
      expect(scheduleToRule(ruleToSchedule(rule))).toBe(rule)
    }
  })

  it('os dias úteis em outra ordem são dias úteis, e voltam na ordem do preset', () => {
    const read = ruleToSchedule('FREQ=WEEKLY;BYDAY=FR,MO,WE,TU,TH;BYHOUR=7;BYMINUTE=15')
    expect(read).toMatchObject({ cadence: 'weekdays', time: '07:15' })
    expect(scheduleToRule(read)).toBe('FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;BYHOUR=7;BYMINUTE=15')
    expect(sameSchedule(read, ruleToSchedule('FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;BYHOUR=7;BYMINUTE=15'))).toBe(true)
  })

  it('a regra vazia é sem agenda', () => {
    expect(ruleToSchedule('').cadence).toBe('none')
  })

  it('ida e volta: cada preset volta ao mesmo texto, nas duas formas', () => {
    const rules = [
      'FREQ=HOURLY;BYMINUTE=0', 'FREQ=HOURLY;BYMINUTE=59', 'FREQ=DAILY;BYHOUR=0;BYMINUTE=0', 'FREQ=DAILY;BYHOUR=23;BYMINUTE=59',
      'FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;BYHOUR=8;BYMINUTE=30', 'FREQ=WEEKLY;BYDAY=SU;BYHOUR=12;BYMINUTE=0', 'FREQ=WEEKLY;BYDAY=SA;BYHOUR=1;BYMINUTE=1',
    ]
    for (const rule of rules) expect(scheduleToRule(ruleToSchedule(rule))).toBe(rule)
    for (const cron of ['5 * * * *', '30 8 * * *', '30 8 * * 1-5', '30 8 * * 3']) {
      const read = ruleToSchedule(cron)
      expect(read.cadence).not.toBe('cron')
      expect(ruleToSchedule(scheduleToRule(read))).toEqual(read)
    }
  })

  it('um cron qualquer volta igual', () => {
    for (const cron of ['*/15 8-18 * * 1-5', '0 0 1 1 *', '0,30 * * * *']) expect(scheduleToRule(ruleToSchedule(cron))).toBe(cron)
  })
})

describe('sameSchedule', () => {
  it('compara pela regra escrita, sem olhar campos que a cadência não usa', () => {
    expect(sameSchedule(with_({ cadence: 'daily', time: '08:30', minute: 3 }), with_({ cadence: 'daily', time: '08:30', minute: 40 }))).toBe(true)
    expect(sameSchedule(with_({ cadence: 'daily', time: '08:30' }), with_({ cadence: 'weekdays', time: '08:30' }))).toBe(false)
    expect(sameSchedule(ruleToSchedule('30 8 * * *'), ruleToSchedule('FREQ=DAILY;BYHOUR=8;BYMINUTE=30'))).toBe(true)
  })
})

describe('cronState', () => {
  it('cinco campos separados por espaço são válidos', () => {
    expect(cronState('*/5 * * * *')).toBe('ok')
    expect(cronState('  0   9 * *  1-5 ')).toBe('ok')
  })

  it('vazio pede um cron; campos a mais ou a menos são inválidos', () => {
    expect(cronState('')).toBe('empty')
    expect(cronState('   ')).toBe('empty')
    expect(cronState('* * * *')).toBe('invalid')
    expect(cronState('* * * * * *')).toBe('invalid')
    expect(cronState('FREQ=DAILY;BYHOUR=8;BYMINUTE=0')).toBe('invalid')
  })
})

describe('scheduleText', () => {
  it('escreve as agendas prontas como se fala', () => {
    const text = (rule: string) => scheduleText(ruleToSchedule(rule))
    expect(text('FREQ=HOURLY;BYMINUTE=0')).toBe('A cada hora')
    expect(text('FREQ=HOURLY;BYMINUTE=15')).toBe('A cada hora, no minuto 15')
    expect(text('FREQ=DAILY;BYHOUR=9;BYMINUTE=0')).toBe('Todo dia às 9h')
    expect(text('30 8 * * 1-5')).toBe('Dias úteis às 08:30')
    expect(text('FREQ=WEEKLY;BYDAY=SU;BYHOUR=22;BYMINUTE=0')).toBe('Todo domingo às 22h')
  })

  it('deixa as outras para o servidor', () => {
    expect(scheduleText(ruleToSchedule('0 9 1 * *'))).toBeNull()
    expect(scheduleText(ruleToSchedule('FREQ=WEEKLY;BYDAY=MO,WE;BYHOUR=9;BYMINUTE=0'))).toBeNull()
    expect(scheduleText(ruleToSchedule(''))).toBeNull()
  })
})

describe('nextOccurrence', () => {
  // Wednesday, December 16th, 10:00.
  const now = new Date(2026, 11, 16, 10, 0, 0).getTime()
  const at = (day: number, hour: number, minute = 0) => new Date(2026, 11, day, hour, minute, 0).getTime()

  it('a cada hora: ainda nesta, ou na seguinte', () => {
    expect(nextOccurrence(ruleToSchedule('FREQ=HOURLY;BYMINUTE=15'), now)).toBe(at(16, 10, 15))
    expect(nextOccurrence(ruleToSchedule('FREQ=HOURLY;BYMINUTE=0'), now)).toBe(at(16, 11))
  })

  it('todo dia: hoje se ainda não passou, senão amanhã', () => {
    expect(nextOccurrence(ruleToSchedule('FREQ=DAILY;BYHOUR=18;BYMINUTE=30'), now)).toBe(at(16, 18, 30))
    expect(nextOccurrence(ruleToSchedule('FREQ=DAILY;BYHOUR=9;BYMINUTE=0'), now)).toBe(at(17, 9))
  })

  it('dias úteis pula o fim de semana, e um dia da semana espera por ele', () => {
    const friday = new Date(2026, 11, 18, 12).getTime()
    expect(nextOccurrence(ruleToSchedule('0 9 * * 1-5'), friday)).toBe(at(21, 9))
    expect(nextOccurrence(ruleToSchedule('FREQ=WEEKLY;BYDAY=WE;BYHOUR=9;BYMINUTE=0'), now)).toBe(at(23, 9))
  })

  it('não adivinha um cron nem um evento', () => {
    expect(nextOccurrence(ruleToSchedule('0 9 1 * *'), now)).toBeNull()
    expect(nextOccurrence(ruleToSchedule(''), now)).toBeNull()
  })
})
