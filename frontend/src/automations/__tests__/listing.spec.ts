import { describe, expect, it } from 'vitest'
import { filterAutomations, groupAutomations, lastRunKind, MAX_QUERY_LENGTH, queryTooLong } from '../listing'
import { makeAutomation, makeAutomationRun } from '../../test/factories'

const failed = makeAutomationRun({ status: 'dispatch_failed' })
const done = makeAutomationRun({ status: 'completed' })

describe('groupAutomations', () => {
  it('separa precisa de atenção, ativas e pausadas', () => {
    const list = [
      makeAutomation({ id: 'ok', name: 'B ok' }),
      makeAutomation({ id: 'bad', name: 'A falhou', lastRun: failed }),
      makeAutomation({ id: 'off', name: 'C pausada', enabled: false }),
    ]
    const groups = groupAutomations(list)
    expect(groups.needsAttention.map((a) => a.id)).toEqual(['bad'])
    expect(groups.active.map((a) => a.id)).toEqual(['ok'])
    expect(groups.paused.map((a) => a.id)).toEqual(['off'])
  })

  it('uma pausada cujo último run falhou precisa de atenção', () => {
    const groups = groupAutomations([makeAutomation({ enabled: false, lastRun: failed })])
    expect(groups.needsAttention).toHaveLength(1)
    expect(groups.paused).toHaveLength(0)
  })

  it('as ativas vão pelo próximo run, e as sem horário por último; empate pelo nome', () => {
    const list = [
      makeAutomation({ id: 'none', name: 'Sem horário', nextRunAt: null }),
      makeAutomation({ id: 'late', name: 'Tarde', nextRunAt: 3000 }),
      makeAutomation({ id: 'soon', name: 'Cedo', nextRunAt: 1000 }),
      makeAutomation({ id: 'b', name: 'B', nextRunAt: 2000 }),
      makeAutomation({ id: 'a', name: 'A', nextRunAt: 2000 }),
    ]
    expect(groupAutomations(list).active.map((a) => a.id)).toEqual(['soon', 'a', 'b', 'late', 'none'])
  })

  it('as pausadas e as com falha vão pelo nome, sem ligar para acentos', () => {
    const list = [makeAutomation({ id: 'z', name: 'Zebra', enabled: false }), makeAutomation({ id: 'e', name: 'Écran', enabled: false }), makeAutomation({ id: 'a', name: 'Abelha', enabled: false })]
    expect(groupAutomations(list).paused.map((a) => a.id)).toEqual(['a', 'e', 'z'])
  })
})

describe('lastRunKind', () => {
  it('classifica o último run', () => {
    expect(lastRunKind(makeAutomation({ lastRun: null }))).toBe('never')
    expect(lastRunKind(makeAutomation({ lastRun: undefined }))).toBe('never')
    expect(lastRunKind(makeAutomation({ lastRun: failed }))).toBe('failed')
    expect(lastRunKind(makeAutomation({ lastRun: done }))).toBe('succeeded')
    expect(lastRunKind(makeAutomation({ lastRun: makeAutomationRun({ status: 'skipped_missed' }) }))).toBe('other')
    expect(lastRunKind(makeAutomation({ lastRun: makeAutomationRun({ status: 'dispatching' }) }))).toBe('other')
  })
})

describe('filterAutomations', () => {
  const botA = makeAutomation({ id: 'a1', name: 'Resumo diário', prompt: 'Liste os PRs', bot: { botId: 'b1', runsIn: 'new', resultsTo: 'chat' } })
  const botB = makeAutomation({ id: 'a2', name: 'Faxina', prompt: 'Limpe as branches', enabled: false, bot: { botId: 'b2', runsIn: 'new', resultsTo: 'chat' }, lastRun: failed })
  const project = makeAutomation({ id: 'a3', name: 'Auditoria', prompt: 'Revise', bot: null, projectId: 7, lastRun: done })
  const all = [botA, botB, project]
  const none = { query: '', state: null, lastRun: null, bot: null }
  const ids = (list: ReturnType<typeof filterAutomations>) => list.map((a) => a.id)

  it('sem filtro devolve tudo', () => {
    expect(ids(filterAutomations(all, none))).toEqual(['a1', 'a2', 'a3'])
  })

  it('busca no nome, sem ligar para caixa nem acento', () => {
    expect(ids(filterAutomations(all, { ...none, query: 'RESUMO' }))).toEqual(['a1'])
    expect(ids(filterAutomations(all, { ...none, query: 'diario' }))).toEqual(['a1'])
  })

  it('busca no prompt', () => {
    expect(ids(filterAutomations(all, { ...none, query: 'branches' }))).toEqual(['a2'])
  })

  it('busca no nome do bot ou do projeto, que quem chama informa', () => {
    const targetName = (a: typeof botA) => (a.bot ? (a.bot.botId === 'b1' ? 'Maestro' : 'Cozinha') : 'Loja')
    expect(ids(filterAutomations(all, { ...none, query: 'cozinha', targetName }))).toEqual(['a2'])
    expect(ids(filterAutomations(all, { ...none, query: 'loja', targetName }))).toEqual(['a3'])
  })

  it('filtra por estado', () => {
    expect(ids(filterAutomations(all, { ...none, state: 'enabled' }))).toEqual(['a1', 'a3'])
    expect(ids(filterAutomations(all, { ...none, state: 'paused' }))).toEqual(['a2'])
  })

  it('filtra pelo último run', () => {
    expect(ids(filterAutomations(all, { ...none, lastRun: 'failed' }))).toEqual(['a2'])
    expect(ids(filterAutomations(all, { ...none, lastRun: 'succeeded' }))).toEqual(['a3'])
    expect(ids(filterAutomations(all, { ...none, lastRun: 'never' }))).toEqual(['a1'])
  })

  it('filtra pelo bot', () => {
    expect(ids(filterAutomations(all, { ...none, bot: 'b2' }))).toEqual(['a2'])
    expect(ids(filterAutomations(all, { ...none, bot: 'nao-existe' }))).toEqual([])
  })

  it('combina os filtros', () => {
    expect(ids(filterAutomations(all, { query: 'a', state: 'enabled', lastRun: 'succeeded', bot: null }))).toEqual(['a3'])
    expect(ids(filterAutomations(all, { query: 'a', state: 'paused', lastRun: 'succeeded', bot: null }))).toEqual([])
  })

  it('uma busca longa demais não filtra', () => {
    const long = 'x'.repeat(MAX_QUERY_LENGTH + 1)
    expect(queryTooLong(long)).toBe(true)
    expect(queryTooLong('x'.repeat(MAX_QUERY_LENGTH))).toBe(false)
    expect(ids(filterAutomations(all, { ...none, query: long }))).toEqual(['a1', 'a2', 'a3'])
  })

  it('espaços nas pontas da busca não contam', () => {
    expect(ids(filterAutomations(all, { ...none, query: '  faxina  ' }))).toEqual(['a2'])
  })
})
