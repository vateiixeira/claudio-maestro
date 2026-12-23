import { describe, expect, it } from 'vitest'
import { dockLabel, dockPill, dockState, dockTone, type DockState } from '../dockState'
import { makeDockRow as baseRow, makeSession } from '../../test/factories'

const NOW = 1_800_000_000_000
// A Dispatch made a minute before `NOW`, unless the case says otherwise.
const makeDockRow = (overrides: Parameters<typeof baseRow>[0] = {}) => baseRow({ dispatchedAt: NOW / 1000 - 60, ...overrides })
const worker = (overrides = {}) => makeSession({ session_id: 'w1', state: 'idle', created_at: NOW / 1000 - 60, ...overrides })

describe('dockState: uma linha por caso do mapa', () => {
  it('parando', () => {
    expect(dockState(makeDockRow({ workerState: 'stopping' }), worker(), NOW)).toBe('stopping')
  })

  it('falhou', () => {
    expect(dockState(makeDockRow({ dispatchStatus: 'failed', workerState: 'failed' }), worker(), NOW)).toBe('failed')
  })

  it('o circuito aberto conta como falha', () => {
    expect(dockState(makeDockRow({ dispatchStatus: 'circuit_broken', workerState: null }), undefined, NOW)).toBe('failed')
  })

  it('parou inesperadamente (abandonado), mesmo chegando como falha', () => {
    const row = makeDockRow({ dispatchStatus: 'failed', workerState: 'abandoned' })
    expect(dockState(row, worker(), NOW)).toBe('unexpected')
  })

  it('estado indisponível: início ou parada desconhecidos, sessão ausente, início há mais de 1 h', () => {
    expect(dockState(makeDockRow({ workerState: 'start_unknown' }), worker(), NOW)).toBe('unavailable')
    expect(dockState(makeDockRow({ workerState: 'stop_unknown' }), worker(), NOW)).toBe('unavailable')
    expect(dockState(makeDockRow({ workerState: 'ready', sessionId: 'w1' }), undefined, NOW)).toBe('unavailable')
    const row = makeDockRow({ dispatchStatus: 'dispatched', workerState: 'starting', dispatchedAt: NOW / 1000 - 3601 })
    expect(dockState(row, worker(), NOW)).toBe('unavailable')
  })

  it('um início recente ainda é iniciando', () => {
    const row = makeDockRow({ workerState: 'starting', dispatchedAt: NOW / 1000 - 3599 })
    expect(dockState(row, worker(), NOW)).toBe('starting')
  })

  it('a idade da conversa não conta: um follow-up pendente numa sessão antiga é iniciando', () => {
    const old = worker({ created_at: NOW / 1000 - 5 * 3600 })
    const pending = makeDockRow({ dispatchStatus: 'pending', workerState: null, dispatchedAt: NOW / 1000 - 10 })
    expect(dockState(pending, old, NOW)).toBe('starting')
    const starting = makeDockRow({ workerState: 'starting', dispatchedAt: NOW / 1000 - 10, progressUpdatedAt: NOW / 1000 - 5 * 3600 })
    expect(dockState(starting, old, NOW)).toBe('starting')
  })

  it('um Dispatch pendente ou iniciando há mais de 1 h é indisponível, mesmo numa sessão nova', () => {
    const fresh = worker({ created_at: NOW / 1000 - 10 })
    const starting = makeDockRow({ workerState: 'starting', dispatchedAt: NOW / 1000 - 3601 })
    expect(dockState(starting, fresh, NOW)).toBe('unavailable')
    const pending = makeDockRow({ dispatchStatus: 'pending', workerState: null, sessionId: null, dispatchedAt: NOW / 1000 - 3601 })
    expect(dockState(pending, undefined, NOW)).toBe('unavailable')
  })

  it('iniciando: Dispatch pendente (ainda sem conversa) ou worker iniciando', () => {
    expect(dockState(makeDockRow({ dispatchStatus: 'pending', workerState: null, sessionId: null }), undefined, NOW)).toBe('starting')
    expect(dockState(makeDockRow({ workerState: 'starting' }), worker(), NOW)).toBe('starting')
    expect(dockState(makeDockRow({ workerState: 'starting', sessionId: null }), undefined, NOW)).toBe('starting')
  })

  it('esperando você: pedido de ferramenta da conversa ou aprovação aberta', () => {
    expect(dockState(makeDockRow(), worker({ state: 'awaiting_decision', pending_kind: 'tool' }), NOW)).toBe('needs-you')
    expect(dockState(makeDockRow({ approvalsOpen: 1 }), worker(), NOW)).toBe('needs-you')
  })

  it('esperando o coordenador: pergunta aberta', () => {
    expect(dockState(makeDockRow({ questionOpen: true }), worker(), NOW)).toBe('coordinator')
  })

  it('no limite de uso: erro de limite na conversa', () => {
    const limited = worker({ state: 'error', error: 'Limite da assinatura atingido. Libera às 14:30.' })
    expect(dockState(makeDockRow(), limited, NOW)).toBe('waiting')
    expect(dockState(makeDockRow(), worker({ state: 'error', error: 'O Codex atingiu o limite de uso da conta.' }), NOW)).toBe('waiting')
    // Um erro qualquer não é limite de uso.
    expect(dockState(makeDockRow(), worker({ state: 'error', error: 'Falha de autenticação.' }), NOW)).toBe('idle')
  })

  it('rodando: conversa rodando ou conectando', () => {
    expect(dockState(makeDockRow(), worker({ state: 'running' }), NOW)).toBe('running')
    expect(dockState(makeDockRow(), worker({ state: 'connecting' }), NOW)).toBe('running')
  })

  it('ocioso: o resto', () => {
    expect(dockState(makeDockRow(), worker({ state: 'idle' }), NOW)).toBe('idle')
  })
})

describe('dockState: ordem de prioridade', () => {
  it('parando vence tudo', () => {
    const row = makeDockRow({ workerState: 'stopping', dispatchStatus: 'failed' })
    expect(dockState(row, worker(), NOW)).toBe('stopping')
  })

  it('o abandonado vem antes de falhou, e os dois antes de indisponível', () => {
    expect(dockState(makeDockRow({ workerState: 'abandoned', dispatchStatus: 'failed' }), undefined, NOW)).toBe('unexpected')
    expect(dockState(makeDockRow({ workerState: 'start_unknown', dispatchStatus: 'failed' }), undefined, NOW)).toBe('failed')
  })

  it('indisponível vence iniciando', () => {
    expect(dockState(makeDockRow({ workerState: 'start_unknown', dispatchStatus: 'pending' }), worker(), NOW)).toBe('unavailable')
  })

  it('iniciando vence esperando você', () => {
    expect(dockState(makeDockRow({ workerState: 'starting', approvalsOpen: 1 }), worker(), NOW)).toBe('starting')
  })

  it('esperando você vence a pergunta aberta, o limite e rodando', () => {
    const session = worker({ state: 'running', pending_kind: 'tool' })
    expect(dockState(makeDockRow({ questionOpen: true }), session, NOW)).toBe('needs-you')
  })

  it('a pergunta aberta vence o limite e rodando', () => {
    expect(dockState(makeDockRow({ questionOpen: true }), worker({ state: 'running' }), NOW)).toBe('coordinator')
  })

  it('o limite de uso vence rodando só no erro (rodando e erro não coexistem, mas o erro vem antes)', () => {
    const limited = worker({ state: 'error', error: 'Limite da assinatura atingido.' })
    expect(dockState(makeDockRow(), limited, NOW)).toBe('waiting')
  })
})

describe('rótulos e tons', () => {
  const cases: Array<[DockState, string, string]> = [
    ['starting', 'Iniciando', 'working'],
    ['running', 'Rodando', 'working'],
    ['idle', 'Parado', 'green'],
    ['coordinator', 'Esperando quem coordena', 'yellow'],
    ['waiting', 'No limite de uso', 'yellow'],
    ['needs-you', 'Esperando você', 'person'],
    ['failed', 'Falhou', 'red'],
    ['unexpected', 'Parou inesperadamente', 'red'],
    ['stopping', 'Parando…', 'working'],
    ['unavailable', 'Estado indisponível', 'gray'],
  ]
  it.each(cases)('%s: "%s", tom %s', (state, label, tone) => {
    expect(dockLabel(state)).toBe(label)
    expect(dockTone(state)).toBe(tone)
  })
})

describe('dockPill', () => {
  it('uma precisa de você; várias precisam', () => {
    expect(dockPill(['needs-you', 'running']).text).toBe('1 precisa de você')
    expect(dockPill(['needs-you', 'needs-you', 'idle']).text).toBe('2 precisam de você')
  })

  it('falharam: falha, circuito aberto e parada inesperada', () => {
    expect(dockPill(['failed', 'running']).text).toBe('1 falhou')
    expect(dockPill(['failed', 'unexpected', 'idle']).text).toBe('2 falharam')
  })

  it('precisar de você vem antes de falhar, e falhar antes de rodar', () => {
    expect(dockPill(['failed', 'needs-you']).text).toBe('1 precisa de você')
    expect(dockPill(['failed', 'running', 'running']).text).toBe('1 falhou')
  })

  it('rodando conta os que trabalham', () => {
    expect(dockPill(['running', 'running', 'running']).text).toBe('3 rodando')
    expect(dockPill(['running', 'starting', 'idle']).text).toBe('2 rodando')
  })

  it('o resto é a contagem de workers', () => {
    expect(dockPill(['idle']).text).toBe('1 ajudante')
    expect(dockPill(['idle', 'coordinator']).text).toBe('2 ajudantes')
  })

  it('o ponto leva o pior tom: person, red, yellow, working, green, gray', () => {
    expect(dockPill(['running', 'needs-you', 'idle']).tone).toBe('person')
    expect(dockPill(['running', 'failed', 'needs-you']).tone).toBe('person')
    expect(dockPill(['running', 'failed']).tone).toBe('red')
    expect(dockPill(['running', 'coordinator', 'idle']).tone).toBe('yellow')
    expect(dockPill(['running', 'idle']).tone).toBe('working')
    expect(dockPill(['idle', 'unavailable']).tone).toBe('green')
    expect(dockPill(['unavailable']).tone).toBe('gray')
  })
})
