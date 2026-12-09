import { describe, expect, it } from 'vitest'
import { needsYou } from '../needsYou'
import { isQuietSession } from '../../components/sidebar/itemClass'
import { makeSession } from '../../test/factories'

describe('needsYou', () => {
  it('is false for a plain wait with nothing new', () => {
    expect(needsYou(makeSession({ display_state: 'waiting', unread: false, state: 'idle' }))).toBe(false)
  })

  it('is true for unread, a pending decision or an error', () => {
    expect(needsYou(makeSession({ unread: true }))).toBe(true)
    for (const kind of ['tool', 'question', 'plan'] as const) {
      expect(needsYou(makeSession({ pending_kind: kind }))).toBe(true)
    }
    expect(needsYou(makeSession({ state: 'error' }))).toBe(true)
  })

  it('a sessão bloqueada numa decisão pede você mesmo antes de pending_kind chegar', () => {
    expect(needsYou(makeSession({ state: 'awaiting_decision', pending_kind: null, unread: false }))).toBe(true)
  })

  it('uma sessão marcada só pede você com pedido real, não por estar não lida', () => {
    expect(needsYou(makeSession({ unread: true, mark: 'on_hold' }))).toBe(false)
    expect(needsYou(makeSession({ unread: true, mark: 'blocked' }))).toBe(false)
    expect(needsYou(makeSession({ unread: true, mark: 'review' }))).toBe(false)
    expect(needsYou(makeSession({ unread: true, mark: null }))).toBe(true)
    expect(needsYou(makeSession({ unread: true }))).toBe(true)
    expect(needsYou(makeSession({ unread: false, mark: 'on_hold', pending_kind: 'tool' }))).toBe(true)
    expect(needsYou(makeSession({ unread: false, mark: 'blocked', state: 'error' }))).toBe(true)
    expect(needsYou(makeSession({ unread: false, mark: 'review', state: 'awaiting_decision' }))).toBe(true)
  })

  it('worker não é "não lido" nem pede você por erro, pergunta ou plano', () => {
    const worker = { orchestration_role: 'worker' as const }
    expect(needsYou(makeSession({ ...worker, display_state: 'background', unread: true, state: 'idle' }))).toBe(false)
    expect(needsYou(makeSession({ ...worker, state: 'error', unread: false }))).toBe(false)
    for (const kind of ['question', 'plan'] as const) {
      expect(needsYou(makeSession({ ...worker, state: 'awaiting_decision', pending_kind: kind }))).toBe(false)
    }
  })

  it('worker parado num pedido de ferramenta pede você, mesmo antes de pending_kind chegar', () => {
    const worker = { orchestration_role: 'worker' as const }
    expect(needsYou(makeSession({ ...worker, state: 'awaiting_decision', pending_kind: 'tool' }))).toBe(true)
    expect(needsYou(makeSession({ ...worker, state: 'awaiting_decision', pending_kind: null }))).toBe(true)
    expect(needsYou(makeSession({ ...worker, state: 'idle', pending_kind: 'tool' }))).toBe(true)
  })

  it('coordenador e conversa comum seguem a regra de sempre', () => {
    expect(needsYou(makeSession({ orchestration_role: 'coordinator', unread: true }))).toBe(true)
    expect(needsYou(makeSession({ orchestration_role: null, state: 'error' }))).toBe(true)
  })

  it('isQuietSession is its negation', () => {
    for (const s of [makeSession(), makeSession({ unread: true }), makeSession({ state: 'error' }), makeSession({ pending_kind: 'plan' }), makeSession({ unread: true, mark: 'on_hold' }), makeSession({ orchestration_role: 'worker', unread: true }), makeSession({ orchestration_role: 'worker', pending_kind: 'tool' })]) {
      expect(isQuietSession(s)).toBe(!needsYou(s))
    }
  })
})
