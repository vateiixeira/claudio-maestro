import { describe, expect, it } from 'vitest'
import { lookSteps } from '../lookSteps'
import type { ToolItem } from '../../types/conversation'

function tool(id: string, input: Record<string, unknown>, overrides: Partial<ToolItem> = {}): ToolItem {
  return {
    type: 'tool', id, tool_use_id: `u-${id}`, name: 'Bash', input, streaming: false, parent_tool_use_id: null,
    result: { content: 'ok', is_error: false, details: null }, ...overrides,
  }
}

describe('lookSteps', () => {
  it('10 ferramentas dão as 8 últimas', () => {
    const items = Array.from({ length: 10 }, (_, i) => tool(`t${i}`, { command: `echo ${i}` }))
    const steps = lookSteps(items)
    expect(steps).toHaveLength(8)
    expect(steps.map((step) => step.id)).toEqual(['t2', 't3', 't4', 't5', 't6', 't7', 't8', 't9'])
  })

  it('o limite pode ser outro', () => {
    const items = Array.from({ length: 5 }, (_, i) => tool(`t${i}`, { command: `echo ${i}` }))
    expect(lookSteps(items, 2).map((step) => step.id)).toEqual(['t3', 't4'])
  })

  it('só as ferramentas entram', () => {
    const items = [
      { type: 'text', id: 'x1', text: 'oi', role: 'assistant' },
      tool('t1', { command: 'ls' }),
    ] as never
    expect(lookSteps(items).map((step) => step.id)).toEqual(['t1'])
  })

  it('estados: rodando, feita e com falha', () => {
    const steps = lookSteps([
      tool('run', { command: 'sleep 1' }, { result: null }),
      tool('ok', { command: 'ls' }),
      tool('bad', { command: 'false' }, { result: { content: 'erro', is_error: true, details: null } }),
    ])
    expect(steps.map((step) => step.state)).toEqual(['running', 'done', 'failed'])
  })

  it('a linha é a do chat: a descrição do comando, senão o comando', () => {
    const steps = lookSteps([
      tool('a', { command: 'gh pr list', description: 'Listar os PRs abertos' }),
      tool('b', { command: 'ls -la' }),
    ])
    expect(steps.map((step) => step.label)).toEqual(['Listar os PRs abertos', 'ls -la'])
  })

  it('um comando que começa com gh é do GitHub', () => {
    const steps = lookSteps([
      tool('a', { command: 'gh pr list' }),
      tool('b', { command: 'cd /tmp/x && gh issue view 3' }),
      tool('c', { command: 'ghost run' }),
      tool('d', { command: 'echo gh pr' }),
    ])
    expect(steps.map((step) => step.github)).toEqual([true, true, false, false])
  })

  it('só o Bash é do GitHub', () => {
    expect(lookSteps([tool('a', { command: 'gh pr list' }, { name: 'Read' })])[0]!.github).toBe(false)
  })

  it('MAESTRO vira maestro na linha', () => {
    const [step] = lookSteps([tool('a', { command: 'MAESTRO bot item list' })])
    expect(step!.label).toBe('maestro bot item list')
  })

  it('a variável $MAESTRO também vira maestro', () => {
    const [step] = lookSteps([tool('a', { command: '$MAESTRO bot item list' })])
    expect(step!.label).toBe('maestro bot item list')
  })

  it('sem ferramentas não há passos', () => {
    expect(lookSteps([])).toEqual([])
  })
})
