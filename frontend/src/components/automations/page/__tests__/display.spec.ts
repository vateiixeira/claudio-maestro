import { describe, expect, it } from 'vitest'
import { graceText, lastRunText, nextRunText, precheckText, scheduleLine, targetLabel } from '../display'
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
    expect(nextRunText(makeAutomation({ schedule: null, nextRunAt: null, on: [{}] }), NOW)).toBe('Roda em eventos')
  })
  it('uma espera mostra o prazo ou diz Sem prazo', () => {
    expect(nextRunText(makeAutomation({ schedule: null, once: { by: at(18, 17) } }), NOW)).toBe('Até sex 17h')
    expect(nextRunText(makeAutomation({ schedule: null, once: {} }), NOW)).toBe('Sem prazo')
  })
  it('sem horário previsto mostra um traço', () => {
    expect(nextRunText(makeAutomation({ nextRunAt: null }), NOW)).toBe('—')
  })
})

describe('scheduleLine', () => {
  it('usa a frase da agenda', () => {
    expect(scheduleLine(makeAutomation({ schedule: 'Todo dia às 08:30' }), NOW)).toBe('Todo dia às 08:30')
  })
  it('sem agenda diz Roda em eventos, e a espera diz o prazo', () => {
    expect(scheduleLine(makeAutomation({ schedule: null }), NOW)).toBe('Roda em eventos')
    expect(scheduleLine(makeAutomation({ schedule: null, once: { by: at(18, 17) } }), NOW)).toBe('Até sex 17h')
  })
})

describe('targetLabel', () => {
  const names = { bot: (id: string) => (id === 'b1' ? 'Maestro' : undefined), project: (id: number) => (id === 7 ? 'Loja' : undefined) }
  it('bot com nome, bot apagado e projeto', () => {
    expect(targetLabel(makeAutomation(), names)).toBe('Bot · Maestro')
    expect(targetLabel(makeAutomation({ bot: { botId: 'x', runsIn: 'new', resultsTo: 'chat' } }), names)).toBe('Bot apagado')
    expect(targetLabel(makeAutomation({ bot: null, projectId: 7 }), names)).toBe('Loja')
  })
  it('projeto desconhecido cai para a pasta', () => {
    expect(targetLabel(makeAutomation({ bot: null, projectId: 9, workspacePath: '/tmp/loja' }), names)).toBe('/tmp/loja')
    expect(targetLabel(makeAutomation({ bot: null, projectId: null, workspacePath: null }), names)).toBe('—')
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

describe('lastRunText', () => {
  const run = (status: Parameters<typeof makeAutomationRun>[0] = {}) => makeAutomation({ lastRun: makeAutomationRun({ startedAt: NOW - 2 * 3600_000, ...status }) })
  it('concluído, falhou, outro status e nunca rodou', () => {
    expect(lastRunText(run({ status: 'completed' }), NOW)).toBe('Concluído há 2 h')
    expect(lastRunText(run({ status: 'dispatch_failed' }), NOW)).toBe('Falhou há 2 h')
    expect(lastRunText(run({ status: 'skipped_missed' }), NOW)).toBe('Pulado há 2 h')
    expect(lastRunText(makeAutomation({ lastRun: null }), NOW)).toBe('—')
  })
})
