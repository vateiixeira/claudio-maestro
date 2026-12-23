import { describe, expect, it } from 'vitest'
import { graceText, lastRunText, nextRunText, precheckCommand, precheckText, scheduleLine } from '../display'
import { makeAutomation, makeAutomationRun } from '../../../../test/factories'

const NOW = new Date(2026, 11, 16, 10, 0, 0).getTime()
const at = (day: number, hour: number, minute = 0) => new Date(2026, 11, day, hour, minute, 0).getTime()

describe('nextRunText', () => {
  it('pausada diz Pausada', () => {
    expect(nextRunText(makeAutomation({ enabled: false, nextRunAt: at(16, 18) }), NOW)).toBe('Pausada')
  })
  it('com agenda mostra o horário', () => {
    expect(nextRunText(makeAutomation({ nextRunAt: at(16, 18, 30) }), NOW)).toBe('Hoje às 18:30')
    expect(nextRunText(makeAutomation({ nextRunAt: at(17, 9) }), NOW)).toBe('Amanhã às 09h')
  })
  it('só eventos diz Roda em eventos', () => {
    expect(nextRunText(makeAutomation({ schedule: null, nextRunAt: null, on: [{}] }), NOW)).toBe('Quando algo acontece')
  })
  it('uma espera mostra o prazo ou diz Sem prazo', () => {
    expect(nextRunText(makeAutomation({ schedule: null, once: { by: at(18, 17) } }), NOW)).toBe('Até sex 17h')
    expect(nextRunText(makeAutomation({ schedule: null, once: {} }), NOW)).toBe('Sem prazo')
  })
  it('sem horário previsto diz que não há previsão', () => {
    expect(nextRunText(makeAutomation({ nextRunAt: null }), NOW)).toBe('Sem previsão')
  })
})

describe('scheduleLine', () => {
  it('escreve por extenso as agendas conhecidas e usa a frase do servidor nas outras', () => {
    expect(scheduleLine(makeAutomation(), NOW)).toBe('Todo dia às 08:30')
    expect(scheduleLine(makeAutomation({ rrule: 'FREQ=HOURLY;BYMINUTE=0', schedule: 'De hora em hora, aos :00' }), NOW)).toBe('A cada hora')
    expect(scheduleLine(makeAutomation({ rrule: '0 9 1 * *', schedule: 'Cron 0 9 1 * *' }), NOW)).toBe('Cron 0 9 1 * *')
  })
  it('sem agenda diz Roda em eventos, e a espera diz o prazo', () => {
    expect(scheduleLine(makeAutomation({ schedule: null }), NOW)).toBe('Quando algo acontece')
    expect(scheduleLine(makeAutomation({ schedule: null, once: { by: at(18, 17) } }), NOW)).toBe('Até sex 17h')
  })
})

describe('graceText', () => {
  it('sem tolerância, minutos, 1 hora e horas', () => {
    expect(graceText(0)).toBe('Sem tolerância')
    expect(graceText(30)).toBe('30 minutos')
    expect(graceText(60)).toBe('1 hora')
    expect(graceText(180)).toBe('3 horas')
    expect(graceText(90)).toBe('90 minutos')
  })
})

describe('precheckText', () => {
  it('nenhum, ou ligado com o tempo', () => {
    expect(precheckText(null)).toBe('Nenhum')
    expect(precheckText({ command: '' })).toBe('Nenhum')
    expect(precheckText({ command: 'true', timeoutSeconds: 30 })).toBe('Ligado, 30 s')
    expect(precheckText({ command: 'true', timeoutSeconds: 120 })).toBe('Ligado, 2 min')
    expect(precheckText({ command: 'true' })).toBe('Ligado, 1 min')
  })
})

describe('precheckCommand', () => {
  it('traz o comando, e nada quando não há', () => {
    expect(precheckCommand({ command: 'test -f pronto' })).toBe('test -f pronto')
    expect(precheckCommand({ command: ' ' })).toBeNull()
    expect(precheckCommand(null)).toBeNull()
  })
})

describe('lastRunText', () => {
  const run = (status: Parameters<typeof makeAutomationRun>[0] = {}) => makeAutomation({ lastRun: makeAutomationRun({ startedAt: NOW - 2 * 3600_000, ...status }) })
  it('concluído, falhou, outro status e nunca rodou', () => {
    expect(lastRunText(run({ status: 'completed' }), NOW)).toBe('Deu certo há 2 h')
    expect(lastRunText(run({ status: 'dispatch_failed' }), NOW)).toBe('Falhou há 2 h')
    expect(lastRunText(run({ status: 'skipped_missed' }), NOW)).toBe('Pulada há 2 h')
    expect(lastRunText(makeAutomation({ lastRun: null }), NOW)).toBe('Ainda não rodou')
  })
})
