import { describe, expect, it } from 'vitest'
import { laneSessions, looseOpenSessions, openSessions } from '../openList'
import { makeSession } from '../../../test/factories'

const ids = (list: { session_id: string }[]) => list.map((s) => s.session_id)

describe('ordem das conversas abertas', () => {
  it('põe primeiro o que espera você, depois o que roda, depois o resto, mantendo a ordem de chegada em cada faixa', () => {
    const all = [
      makeSession({ session_id: 'quieta', display_state: 'waiting', unread: false }),
      makeSession({ session_id: 'roda1', display_state: 'running' }),
      makeSession({ session_id: 'pede1', display_state: 'waiting', unread: true }),
      makeSession({ session_id: 'roda2', display_state: 'running' }),
      makeSession({ session_id: 'pede2', display_state: 'waiting', pending_kind: 'tool' }),
    ]
    expect(ids(openSessions(all))).toEqual(['pede1', 'pede2', 'roda1', 'roda2', 'quieta'])
  })

  it('em segundo plano vem logo depois do que roda', () => {
    const all = [
      makeSession({ session_id: 'quieta', display_state: 'waiting', unread: false }),
      makeSession({ session_id: 'fundo', display_state: 'background' }),
      makeSession({ session_id: 'roda', display_state: 'running' }),
    ]
    expect(ids(openSessions(all))).toEqual(['roda', 'fundo', 'quieta'])
  })

  it('tira as finalizadas', () => {
    const all = [
      makeSession({ session_id: 'a' }),
      makeSession({ session_id: 'fim', display_state: 'finished', finished: true }),
    ]
    expect(ids(openSessions(all))).toEqual(['a'])
  })

  it('conversa com erro conta como "espera você"', () => {
    const all = [
      makeSession({ session_id: 'roda', display_state: 'running' }),
      makeSession({ session_id: 'erro', display_state: 'waiting', state: 'error' }),
    ]
    expect(ids(openSessions(all))).toEqual(['erro', 'roda'])
  })

  it('não altera a lista recebida', () => {
    const all = [makeSession({ session_id: 'a', display_state: 'running' }), makeSession({ session_id: 'b', display_state: 'waiting', unread: true })]
    openSessions(all)
    expect(ids(all)).toEqual(['a', 'b'])
  })
})

describe('abertas de um projeto fora dos agrupadores', () => {
  it('só do projeto, sem finalizadas, sem as de agrupador conhecido, na ordem das abertas', () => {
    const all = [
      makeSession({ session_id: 'quieta', project_id: 1 }),
      makeSession({ session_id: 'roda', project_id: 1, display_state: 'running' }),
      makeSession({ session_id: 'outro', project_id: 2, display_state: 'waiting', unread: true }),
      makeSession({ session_id: 'fim', project_id: 1, display_state: 'finished', finished: true }),
      makeSession({ session_id: 'agrupada', project_id: 1, group_id: 7, display_state: 'waiting', unread: true }),
      makeSession({ session_id: 'orfa', project_id: 1, group_id: 99 }),
      makeSession({ session_id: 'pede', project_id: 1, display_state: 'waiting', unread: true }),
    ]
    expect(ids(looseOpenSessions(all, 1, new Set([7])))).toEqual(['pede', 'roda', 'quieta', 'orfa'])
  })

  it('deixa de fora as sessões de agente, mas as faixas continuam com elas', () => {
    const all = [
      makeSession({ session_id: 'comum', project_id: 1 }),
      makeSession({ session_id: 'agente', project_id: 1, agent_id: 4 }),
      makeSession({ session_id: 'agente-rev', project_id: 1, agent_id: 4, mark: 'review' }),
    ]
    expect(ids(looseOpenSessions(all, 1, new Set()))).toEqual(['comum'])
    expect(ids(laneSessions(all, 'review'))).toEqual(['agente-rev'])
  })

  it('sem agrupadores, traz todas as abertas do projeto', () => {
    const all = [makeSession({ session_id: 'a', project_id: 3, group_id: 5 }), makeSession({ session_id: 'b', project_id: 3 })]
    expect(ids(looseOpenSessions(all, 3, new Set()))).toEqual(['a', 'b'])
  })
})

describe('marcações nas conversas abertas', () => {
  it('Prioridade vem depois do que pede você e antes do que roda', () => {
    const all = [
      makeSession({ session_id: 'roda', display_state: 'running' }),
      makeSession({ session_id: 'prio', priority: true }),
      makeSession({ session_id: 'pede', display_state: 'waiting', unread: true }),
    ]
    expect(ids(openSessions(all))).toEqual(['pede', 'prio', 'roda'])
  })
  it('laneSessions separa revisar e depois, com a conversa marcada que tem pedido ficando de fora', () => {
    const all = [
      makeSession({ session_id: 'a' }),
      makeSession({ session_id: 'rev', mark: 'review' }),
      makeSession({ session_id: 'esp', mark: 'on_hold' }),
      makeSession({ session_id: 'blq', mark: 'blocked' }),
      makeSession({ session_id: 'blq-pede', mark: 'blocked', pending_kind: 'tool' }),
    ]
    expect(ids(laneSessions(all, 'review'))).toEqual(['rev'])
    expect(ids(laneSessions(all, 'later'))).toEqual(['esp', 'blq'])
  })
  it('a árvore de projetos continua com as marcadas', () => {
    const all = [makeSession({ session_id: 'esp', project_id: 1, mark: 'on_hold' })]
    expect(ids(looseOpenSessions(all, 1, new Set()))).toEqual(['esp'])
  })
})

describe('sessões descartadas fora do menu lateral', () => {
  it('não aparecem nas abertas, nas faixas nem nas soltas do projeto', () => {
    const all = [
      makeSession({ session_id: 'a', project_id: 1 }),
      makeSession({ session_id: 'desc', project_id: 1, mark: 'discarded', display_state: 'waiting', unread: true, pending_kind: 'tool' }),
      makeSession({ session_id: 'desc-roda', project_id: 1, mark: 'discarded', display_state: 'running' }),
    ]
    expect(ids(openSessions(all))).toEqual(['a'])
    expect(ids(looseOpenSessions(all, 1, new Set()))).toEqual(['a'])
    expect(ids(laneSessions(all, 'later'))).toEqual([])
    expect(ids(laneSessions(all, 'review'))).toEqual([])
  })
})
