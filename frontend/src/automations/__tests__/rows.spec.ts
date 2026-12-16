import { describe, expect, it } from 'vitest'
import { makeAutomation, makeAutomationRun } from '../../test/factories'
import type { Automation } from '../../types/automations'
import { AUTOMATION_CARD_CAP, botUpcomingRows, headerLine, isWait, nextAt, rankAutomations, rowState } from '../rows'

// 4 Nov 2026, 10:00 in the local zone of the test.
const now = new Date(2026, 10, 4, 10, 0).getTime()
const at = (day: number, hour = 12, minute = 0) => new Date(2026, 10, day, hour, minute).getTime()
const ids = (list: Automation[]) => list.map((a) => a.id)

const failed = (id: string, extra: Partial<Automation> = {}) =>
  makeAutomation({ id, name: id, lastRun: makeAutomationRun({ automationId: id, status: 'dispatch_failed' }), ...extra })
const running = (id: string, extra: Partial<Automation> = {}) =>
  makeAutomation({ id, name: id, lastRun: makeAutomationRun({ automationId: id, status: 'dispatched' }), ...extra })
const scheduled = (id: string, nextRunAt: number | null, extra: Partial<Automation> = {}) =>
  makeAutomation({ id, name: id, nextRunAt, ...extra })
const paused = (id: string, extra: Partial<Automation> = {}) => makeAutomation({ id, name: id, enabled: false, ...extra })
const wait = (id: string, by: number | undefined, extra: Partial<Automation> = {}) =>
  makeAutomation({ id, name: id, once: by === undefined ? {} : { by }, rrule: '', schedule: null, ...extra })
const eventsOnly = (id: string, extra: Partial<Automation> = {}) =>
  makeAutomation({ id, name: id, rrule: '', schedule: null, dtstart: 253_370_764_800_000, on: [{}], ...extra })

describe('isWait', () => {
  it('é espera quando tem `once`, com ou sem prazo', () => {
    expect(isWait(wait('w', at(5)))).toBe(true)
    expect(isWait(wait('w', undefined))).toBe(true)
    expect(isWait(makeAutomation())).toBe(false)
  })
})

describe('nextAt', () => {
  it('é o próximo horário de uma automação ligada, só se for futuro', () => {
    expect(nextAt(scheduled('a', at(4, 18)), now)).toBe(at(4, 18))
    expect(nextAt(scheduled('a', at(4, 9)), now)).toBeNull()
    expect(nextAt(scheduled('a', now), now)).toBeNull()
    expect(nextAt(scheduled('a', null), now)).toBeNull()
  })

  it('nunca existe numa pausada nem numa que só roda em eventos', () => {
    expect(nextAt(paused('a', { nextRunAt: at(5) }), now)).toBeNull()
    expect(nextAt(eventsOnly('a', { nextRunAt: at(5) }), now)).toBeNull()
  })
})

describe('rowState', () => {
  it('pausada se está desligada e não roda', () => {
    expect(rowState(paused('a'))).toBe('paused')
    expect(rowState(paused('a', { lastRun: makeAutomationRun({ status: 'dispatch_failed' }) }))).toBe('paused')
  })

  it('desligada mas rodando continua "rodando"', () => {
    expect(rowState(paused('a', { lastRun: makeAutomationRun({ status: 'dispatching' }) }))).toBe('running')
  })

  it('falhou quando o último run deu dispatch_failed', () => {
    expect(rowState(failed('a'))).toBe('failed')
  })

  it.each(['pending', 'dispatching', 'dispatched'] as const)('rodando quando o último run está em %s', (status) => {
    expect(rowState(makeAutomation({ lastRun: makeAutomationRun({ status }) }))).toBe('running')
  })

  it('sem estado quando o último run terminou bem, foi pulado ou não existe', () => {
    expect(rowState(makeAutomation())).toBeNull()
    expect(rowState(makeAutomation({ lastRun: makeAutomationRun({ status: 'completed' }) }))).toBeNull()
    expect(rowState(makeAutomation({ lastRun: makeAutomationRun({ status: 'skipped_missed' }) }))).toBeNull()
  })
})

describe('rankAutomations (RA U 2.2)', () => {
  it('falhou, rodando, ligadas com próximo (pelo horário), ligadas sem próximo, pausadas', () => {
    const list = [
      paused('p'),
      scheduled('semProximo', null),
      scheduled('tarde', at(4, 20)),
      running('rodando'),
      scheduled('cedo', at(4, 11)),
      failed('falhou'),
    ]
    expect(ids(rankAutomations(list, now))).toEqual(['falhou', 'rodando', 'cedo', 'tarde', 'semProximo', 'p'])
  })

  it('o empate segue a ordem fixa: createdAt e depois id', () => {
    const list = [
      scheduled('c', at(5), { createdAt: 300 }),
      scheduled('b', at(5), { createdAt: 100 }),
      scheduled('a', at(5), { createdAt: 100 }),
      scheduled('d', at(5), { createdAt: 200 }),
    ]
    expect(ids(rankAutomations(list, now))).toEqual(['a', 'b', 'd', 'c'])
  })

  it('não muda a lista que recebe', () => {
    const list = [paused('p'), scheduled('a', at(5))]
    rankAutomations(list, now)
    expect(ids(list)).toEqual(['p', 'a'])
  })

  it('uma pausada com `nextRunAt` ainda é pausada, e não passa à frente de uma ligada sem próximo', () => {
    const list = [paused('p', { nextRunAt: at(5) }), scheduled('a', null)]
    expect(ids(rankAutomations(list, now))).toEqual(['a', 'p'])
  })
})

describe('botUpcomingRows', () => {
  it(`mostra no máximo ${AUTOMATION_CARD_CAP} automações e conta as que ficaram de fora`, () => {
    const list = ['a', 'b', 'c', 'd', 'e', 'f'].map((id, i) => scheduled(id, at(5, 8 + i)))
    const rows = botUpcomingRows(list, now)
    expect(AUTOMATION_CARD_CAP).toBe(5)
    expect(ids(rows.automations)).toEqual(['a', 'b', 'c', 'd', 'e'])
    expect(rows.hiddenCount).toBe(1)
    expect(rows.total).toBe(6)
    expect(rows.waits).toEqual([])
  })

  it('com cinco ou menos, nada fica de fora', () => {
    const rows = botUpcomingRows([scheduled('a', at(5)), scheduled('b', at(6))], now)
    expect(rows.hiddenCount).toBe(0)
    expect(rows.total).toBe(2)
  })

  it('o corte vem depois do ranqueamento: a que falhou entra mesmo sendo a sexta', () => {
    const list = [...['a', 'b', 'c', 'd', 'e'].map((id, i) => scheduled(id, at(5, 8 + i))), failed('z')]
    const rows = botUpcomingRows(list, now)
    expect(ids(rows.automations)[0]).toBe('z')
    expect(rows.hiddenCount).toBe(1)
  })

  it('pausedCount conta só automações pausadas, com ou sem corte', () => {
    const list = [
      ...['a', 'b', 'c', 'd', 'e'].map((id, i) => scheduled(id, at(5, 8 + i))),
      paused('p1'),
      paused('p2'),
      wait('w', at(6), { enabled: false }),
    ]
    const rows = botUpcomingRows(list, now)
    expect(rows.pausedCount).toBe(2)
    expect(rows.hiddenCount).toBe(2)
  })

  it('as esperas sempre aparecem, não contam e vão pelo prazo, as sem prazo por último', () => {
    const list = [
      wait('semPrazo', undefined, { createdAt: now }),
      wait('tarde', at(9)),
      wait('cedo', at(5)),
      ...['a', 'b', 'c', 'd', 'e', 'f'].map((id, i) => scheduled(id, at(5, 8 + i))),
    ]
    const rows = botUpcomingRows(list, now)
    expect(ids(rows.waits)).toEqual(['cedo', 'tarde', 'semPrazo'])
    expect(rows.automations).toHaveLength(5)
    expect(rows.hiddenCount).toBe(1)
    expect(rows.total).toBe(6)
  })

  it('uma lista vazia dá linhas vazias', () => {
    expect(botUpcomingRows([], now)).toEqual({ automations: [], waits: [], hiddenCount: 0, pausedCount: 0, total: 0 })
  })
})

describe('headerLine (RA U 2.12)', () => {
  it('rodando: o nome da que roda, mesmo havendo uma que falhou', () => {
    expect(headerLine([failed('f'), running('r', { name: 'Resumo' }), scheduled('a', at(5))], now)).toEqual({ kind: 'running', name: 'Resumo' })
  })

  it('sem nada para rodar, está ociosa', () => {
    expect(headerLine([], now)).toEqual({ kind: 'idle' })
    expect(headerLine([paused('p', { nextRunAt: at(5) }), scheduled('a', null), eventsOnly('e')], now)).toEqual({ kind: 'idle' })
  })

  it('com próximo: a mais cedo, com a hora de hoje', () => {
    const list = [scheduled('b', at(4, 20), { name: 'Tarde' }), scheduled('a', at(4, 18, 30), { name: 'Cedo' })]
    expect(headerLine(list, now)).toEqual({ kind: 'idleNext', name: 'Cedo', when: '18:30' })
  })

  it('na hora cheia usa o "h"', () => {
    expect(headerLine([scheduled('a', at(4, 15), { name: 'Cedo' })], now)).toEqual({ kind: 'idleNext', name: 'Cedo', when: '15h' })
  })

  it('amanhã: "amanhã 03h"; depois: o dia e a hora', () => {
    expect(headerLine([scheduled('a', at(5, 3), { name: 'N' })], now)).toEqual({ kind: 'idleNext', name: 'N', when: 'amanhã 03h' })
    expect(headerLine([scheduled('a', at(7, 17), { name: 'N' })], now)).toEqual({ kind: 'idleNext', name: 'N', when: 'sáb 17h' })
    expect(headerLine([scheduled('a', at(20, 17), { name: 'N' })], now)).toEqual({ kind: 'idleNext', name: 'N', when: '20 nov, 17h' })
  })

  it('a que falhou não conta como a próxima, e a espera também não', () => {
    const list = [failed('f', { nextRunAt: at(4, 11) }), wait('w', at(4, 12)), scheduled('a', at(4, 18), { name: 'Ok' })]
    expect(headerLine(list, now)).toEqual({ kind: 'idleNext', name: 'Ok', when: '18h' })
  })
})

describe('headerLine com o Look around (RA U 2.12)', () => {
  it('o look rodando é "Rodando Look around", mesmo sem automações', () => {
    expect(headerLine([], now, { on: true, running: true })).toEqual({ kind: 'running', name: 'Look around' })
  })

  it('uma automação rodando vem antes do look rodando', () => {
    expect(headerLine([running('r', { name: 'Resumo' })], now, { on: true, running: true })).toEqual({ kind: 'running', name: 'Resumo' })
  })

  it('o próximo look antes do próximo run de automação é o próximo', () => {
    const list = [scheduled('a', at(4, 18), { name: 'Resumo' })]
    expect(headerLine(list, now, { on: true, running: false, nextAt: at(4, 12) })).toEqual({ kind: 'idleNext', name: 'Look around', when: '12h' })
  })

  it('o próximo look depois do próximo run de automação: continua a automação', () => {
    const list = [scheduled('a', at(4, 18), { name: 'Resumo' })]
    expect(headerLine(list, now, { on: true, running: false, nextAt: at(5, 8) })).toEqual({ kind: 'idleNext', name: 'Resumo', when: '18h' })
  })

  it('sem automações, o próximo look sozinho; amanhã vem com "amanhã"', () => {
    expect(headerLine([], now, { on: true, running: false, nextAt: at(5, 8) })).toEqual({ kind: 'idleNext', name: 'Look around', when: 'amanhã 08h' })
  })

  it('um próximo look que já passou não conta', () => {
    expect(headerLine([], now, { on: true, running: false, nextAt: at(4, 9) })).toEqual({ kind: 'idle' })
  })

  it('com o Look around desligado, nada dele conta', () => {
    const list = [scheduled('a', at(4, 18), { name: 'Resumo' })]
    expect(headerLine(list, now, { on: false, running: true, nextAt: at(4, 12) })).toEqual({ kind: 'idleNext', name: 'Resumo', when: '18h' })
    expect(headerLine([], now, { on: false, running: false })).toEqual({ kind: 'idle' })
  })

  it('a automação que falhou não impede o look de ser o próximo', () => {
    expect(headerLine([failed('f')], now, { on: true, running: false, nextAt: at(4, 12) })).toEqual({ kind: 'idleNext', name: 'Look around', when: '12h' })
  })
})
