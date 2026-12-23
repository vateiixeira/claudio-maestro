import { describe, expect, it } from 'vitest'
import { dayLabel, placeDays } from '../dayMarks'
import { buildTurns } from '../turns'
import type { ConversationItem, ToolItem } from '../../types/conversation'

/** Unix seconds of a moment in the local zone of the test (December 2026). */
const at = (day: number, hour = 12, minute = 0) => new Date(2026, 11, day, hour, minute).getTime() / 1000
const user = (id: string, when: number | null): ConversationItem => ({ type: 'user', id, text: id, at: when })
const text = (id: string, when: number | null): ConversationItem => ({ type: 'text', id, text: id, streaming: false, parent_tool_use_id: null, at: when })
const tool = (id: string, when: number): ToolItem => ({
  type: 'tool', id, tool_use_id: `tu-${id}`, name: 'Bash', input: {}, result: null, streaming: false, parent_tool_use_id: null, at: when,
})
const place = (items: ConversationItem[]) => placeDays(buildTurns(items))

describe('placeDays', () => {
  it('marca o primeiro turno e cada turno que começa em outro dia', () => {
    expect(place([user('u1', at(21)), text('a', at(21, 13)), user('u2', at(21, 18)), user('u3', at(23))])).toEqual([
      { before: at(21), entries: {} },
      { before: null, entries: {} },
      { before: at(23), entries: {} },
    ])
  })

  it('o dia vira à meia-noite local, não 24 h depois', () => {
    const days = place([user('u1', at(21, 23, 59)), user('u2', at(22, 0, 0))])
    expect(days.map((d) => d.before)).toEqual([at(21, 23, 59), at(22, 0, 0)])
  })

  it('marca dentro do turno o que chegou em outro dia, uma vez só', () => {
    const days = place([user('u1', at(21)), text('a', at(21, 13)), text('b', at(22, 3)), text('c', at(22, 4)), user('u2', at(22, 9))])
    expect(days).toEqual([
      { before: at(21), entries: { 1: at(22, 3) } },
      { before: null, entries: {} },
    ])
  })

  it('um bloco de ações que atravessa a meia-noite não é partido: a marca vem depois dele', () => {
    const days = place([user('u1', at(21, 23)), tool('x', at(21, 23, 50)), tool('y', at(22, 0, 10)), text('a', at(22, 0, 11))])
    expect(days).toEqual([{ before: at(21, 23), entries: { 1: at(22, 0, 11) } }])
  })

  it('sem mensagem que abra o turno, a primeira marca fica acima dele', () => {
    expect(place([text('a', at(21)), text('b', at(22))])).toEqual([{ before: at(21), entries: { 1: at(22) } }])
  })

  it('itens sem horário ou fora de ordem não criam marca', () => {
    expect(place([user('u1', null), text('a', at(22)), text('b', at(21)), text('c', at(22, 13)), user('u2', null)])).toEqual([
      { before: null, entries: { 0: at(22) } },
      { before: null, entries: {} },
    ])
  })
})

describe('dayLabel', () => {
  const now = new Date(2026, 11, 23, 10).getTime()

  it.each([
    [at(23, 0, 1), 'Hoje'],
    [at(22, 23, 59), 'Ontem'],
    [at(21), 'Segunda-feira, 21 de dezembro'],
    [new Date(2025, 11, 31, 12).getTime() / 1000, 'Quarta-feira, 31 de dezembro de 2025'],
  ])('%s é "%s"', (when, label) => {
    expect(dayLabel(when, now)).toBe(label)
  })
})
