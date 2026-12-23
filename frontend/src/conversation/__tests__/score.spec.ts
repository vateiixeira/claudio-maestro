import { describe, expect, it } from 'vitest'
import { buildTurns } from '../turns'
import { scoreOf } from '../score'
import type { ConversationItem } from '../../types/conversation'

const ok = { content: 'ok', is_error: false, details: null }
const user = (at: number | null) => ({ type: 'user', id: 'u', text: 'oi', at }) as ConversationItem
const text = (id: string, at: number) => ({ type: 'text', id, text: 'x', streaming: false, parent_tool_use_id: null, at }) as ConversationItem
const tool = (id: string, name: string, at: number | null, extra: object = {}) =>
  ({ type: 'tool', id, tool_use_id: `tu-${id}`, name, input: { file_path: `/p/${id}.ts` }, result: ok, streaming: false, parent_tool_use_id: null, at, ...extra }) as ConversationItem
const turn = (items: ConversationItem[]) => buildTurns(items).at(-1)!

describe('pauta de um pedido', () => {
  it('cada passo começa na hora real e vai até o que veio depois', () => {
    const score = scoreOf(turn([user(100), tool('a', 'Read', 110), tool('b', 'Bash', 130), text('t', 170)]), { sessionActive: false })!
    expect([score.start, score.end]).toEqual([100, 170])
    expect(score.notes.map((n) => [n.id, n.work, n.at, n.end])).toEqual([['a', 'read', 110, 130], ['b', 'command', 130, 170]])
  })

  it('o aviso que chega sozinho horas depois não estica o pedido', () => {
    const late = { type: 'notice', id: 'n', level: 'info', text: 'Agendada', at: 9000 } as ConversationItem
    const score = scoreOf(turn([user(100), tool('a', 'Read', 110), text('t', 170), late]), { sessionActive: false })!
    expect(score.end).toBe(170)
  })

  it('passos que começaram juntos terminam juntos', () => {
    const score = scoreOf(turn([user(100), tool('a', 'Read', 110), tool('b', 'Grep', 110), text('t', 150)]), { sessionActive: false })!
    expect(score.notes.map((n) => n.end)).toEqual([150, 150])
  })

  it('uma linha por tipo de trabalho, sempre na mesma ordem', () => {
    const score = scoreOf(turn([user(1), tool('a', 'Bash', 2), tool('b', 'Edit', 3), tool('c', 'Read', 4), tool('d', 'Bash', 5)]), { sessionActive: false, endedAt: 9 })!
    expect(score.lanes.map((l) => [l.work, l.notes.length])).toEqual([['read', 1], ['edit', 1], ['command', 2]])
    expect(score.end).toBe(9)
  })

  it('o que ainda roda vai até agora; o que falhou guarda a falha', () => {
    const items = [user(1), tool('a', 'Bash', 5, { result: { ...ok, is_error: true } }), tool('b', 'Bash', 10, { result: null, streaming: true })]
    const score = scoreOf(turn(items), { sessionActive: true, now: 60 })!
    expect(score.notes.map((n) => [n.status, n.end])).toEqual([['error', 10], ['running', 60]])
  })

  it('sem horários no histórico, ou sem passos, não há pauta', () => {
    expect(scoreOf(turn([user(null), tool('a', 'Read', null)]), { sessionActive: false })).toBeNull()
    expect(scoreOf(turn([user(1), text('t', 2)]), { sessionActive: false })).toBeNull()
  })
})
