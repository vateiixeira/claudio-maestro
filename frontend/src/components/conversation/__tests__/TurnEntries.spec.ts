import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import TurnEntries from '../TurnEntries.vue'
import WorkBlock from '../WorkBlock.vue'
import type { TurnEntry } from '../../../conversation/turns'
import type { TextItem, ToolItem } from '../../../types/conversation'

const done = { content: 'ok', is_error: false, details: null }
const tool = (id: string, at?: number): ToolItem => ({
  type: 'tool', id, tool_use_id: `tu-${id}`, name: 'Read', input: { file_path: '/p/a.md' }, result: done, streaming: false, parent_tool_use_id: null, ...(at != null ? { at } : {}),
})
const text = (id: string, at?: number): TextItem => ({ type: 'text', id, text: 'pronto', ...(at != null ? { at } : {}) } as TextItem)

function mountEntries(entries: TurnEntry[]) {
  return mount(TurnEntries, {
    props: {
      entries,
      sessionActive: false,
      waitingIds: new Set<string>(),
      childrenOf: () => [],
      taskList: null,
      isLive: () => false,
      isOpen: () => false,
    },
  })
}
const endAts = (w: ReturnType<typeof mountEntries>) => w.findAllComponents(WorkBlock).map((b) => b.props('endAt'))

describe('TurnEntries: fim do bloco de trabalho', () => {
  it('o grupo seguido de um texto recebe o horário do texto', () => {
    const w = mountEntries([
      { kind: 'group', id: 'a', items: [tool('a', 100)] },
      { kind: 'item', item: text('t', 138) },
    ])
    expect(endAts(w)).toEqual([138])
  })

  it('o último grupo do turno recebe null', () => {
    const w = mountEntries([
      { kind: 'group', id: 'a', items: [tool('a', 100)] },
      { kind: 'item', item: text('t', 138) },
      { kind: 'group', id: 'b', items: [tool('b', 140)] },
    ])
    expect(endAts(w)).toEqual([138, null])
  })

  it('a entrada seguinte sem horário dá null', () => {
    const w = mountEntries([
      { kind: 'group', id: 'a', items: [tool('a', 100)] },
      { kind: 'item', item: text('t') },
    ])
    expect(endAts(w)).toEqual([null])
  })

  it('um grupo seguido de outro grupo usa o horário do primeiro item do seguinte', () => {
    const w = mountEntries([
      { kind: 'group', id: 'a', items: [tool('a', 100)] },
      { kind: 'group', id: 'b', items: [tool('b', 150), tool('c', 160)] },
    ])
    expect(endAts(w)).toEqual([150, null])
  })
})

describe('TurnEntries: dia no meio do pedido', () => {
  const at = (day: number, hour: number) => new Date(2026, 11, day, hour).getTime() / 1000
  const entries: TurnEntry[] = [
    { kind: 'item', item: text('a', at(21, 9)) },
    { kind: 'group', id: 'g', items: [tool('g', at(22, 9))] },
    { kind: 'item', item: text('b', at(22, 10)) },
  ]
  const inSight = (w: ReturnType<typeof mountEntries>) =>
    w.findAll('[data-test="day-mark"] time').filter((mark) => !mark.element.closest('[data-test="turn-folded"]')).map((mark) => mark.attributes('datetime'))

  it('fica acima do que chegou em outro dia', () => {
    const w = mountEntries(entries)
    expect(inSight(w)).toEqual([])
    return w.setProps({ days: { 1: at(22, 9) } }).then(() => expect(inSight(w)).toEqual(['2026-12-22']))
  })

  it('o dia que começa nos passos recolhidos aparece acima da resposta', async () => {
    const w = mountEntries(entries)
    await w.setProps({ days: { 1: at(22, 9) }, foldUntil: 2 })
    expect(inSight(w)).toEqual(['2026-12-22'])
  })
})

it('a hora volta a aparecer depois de uma data, mesmo igual à da linha anterior', async () => {
  const eight = (day: number) => new Date(2026, 11, day, 8).getTime() / 1000
  const w = mountEntries([{ kind: 'item', item: text('a', eight(21)) }, { kind: 'item', item: text('b', eight(22)) }])
  await w.setProps({ days: { 1: eight(22) } })
  expect(w.findAll('[data-test="entry-time"]').map((time) => time.text())).toEqual(['08:00', '08:00'])
})
