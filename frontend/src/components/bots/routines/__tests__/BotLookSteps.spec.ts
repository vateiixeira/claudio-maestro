import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import type { WsEvent } from '../../../../types/events'

const fake = vi.hoisted(() => ({ handlers: new Map<string, Set<(event: WsEvent) => void>>() }))
vi.mock('../../../../api/socket', () => ({
  useEventSocket: () => ({
    onSession: (id: string, handler: (event: WsEvent) => void) => {
      const set = fake.handlers.get(id) ?? new Set()
      set.add(handler)
      fake.handlers.set(id, set)
      return () => set.delete(handler)
    },
    onReconnect: () => () => {},
  }),
}))

import BotLookSteps from '../BotLookSteps.vue'
import { jsonResponse, makeEvent, makeSnapshot, routeFetch } from '../../../../test/factories'
import type { ToolItem } from '../../../../types/conversation'

enableAutoUnmount(afterEach)

function tool(id: string, command: string, withResult = true): ToolItem {
  return {
    type: 'tool', id, tool_use_id: `u-${id}`, name: 'Bash', input: { command }, streaming: false, parent_tool_use_id: null,
    result: withResult ? { content: 'ok', is_error: false, details: null } : null,
  }
}

let calls: string[]
let items: ToolItem[]

beforeEach(() => {
  setActivePinia(createPinia())
  fake.handlers.clear()
  calls = []
  items = [tool('t1', 'gh pr list'), tool('t2', 'ls', false)]
  vi.stubGlobal('fetch', routeFetch({
    'GET /api/sessions/run1': () => { calls.push('GET /api/sessions/run1'); return jsonResponse(makeSnapshot({ session_id: 'run1', state: 'running', seq: 3, items })) },
    'POST /api/sessions/run1/seen': () => { calls.push('POST seen'); return jsonResponse({}) },
  }))
})
afterEach(() => vi.unstubAllGlobals())

describe('BotLookSteps', () => {
  it('lê a conversa do look e mostra os passos, com o ícone do GitHub e o que ainda roda', async () => {
    const wrapper = mount(BotLookSteps, { props: { sessionId: 'run1' } })
    await flushPromises()
    const rows = wrapper.findAll('[data-test="look-step"]')
    expect(rows.map((row) => row.text())).toEqual(['gh pr list', 'ls'])
    expect(rows[0]!.attributes('data-state')).toBe('done')
    expect(rows[1]!.attributes('data-state')).toBe('running')
    expect(rows[0]!.find('[data-test="look-step-github"]').exists()).toBe(true)
    expect(rows[1]!.find('[data-test="look-step-github"]').exists()).toBe(false)
  })

  it('aplica um item.upsert que chega pelo socket', async () => {
    const wrapper = mount(BotLookSteps, { props: { sessionId: 'run1' } })
    await flushPromises()
    for (const handler of fake.handlers.get('run1') ?? []) {
      handler(makeEvent('item.upsert', tool('t2', 'ls', true), 4, 'run1') as WsEvent)
      handler(makeEvent('item.upsert', tool('t3', 'MAESTRO bot item list', false), 5, 'run1') as WsEvent)
    }
    await flushPromises()
    const rows = wrapper.findAll('[data-test="look-step"]')
    expect(rows.map((row) => row.text())).toEqual(['gh pr list', 'ls', 'maestro bot item list'])
    expect(rows[1]!.attributes('data-state')).toBe('done')
    expect(rows[2]!.attributes('data-state')).toBe('running')
  })

  it('um evento que chega antes da conversa não se perde', async () => {
    const wrapper = mount(BotLookSteps, { props: { sessionId: 'run1' } })
    for (const handler of fake.handlers.get('run1') ?? []) handler(makeEvent('item.upsert', tool('t4', 'echo 4', false), 4, 'run1') as WsEvent)
    await flushPromises()
    expect(wrapper.findAll('[data-test="look-step"]').map((row) => row.text())).toContain('echo 4')
  })

  it('nunca marca a conversa do look como vista', async () => {
    mount(BotLookSteps, { props: { sessionId: 'run1' } })
    await flushPromises()
    for (const handler of fake.handlers.get('run1') ?? []) handler(makeEvent('item.upsert', tool('t5', 'echo 5'), 6, 'run1') as WsEvent)
    await flushPromises()
    expect(calls).not.toContain('POST seen')
    expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).endsWith('/seen'))).toBe(false)
  })

  it('para de seguir a conversa ao sair', async () => {
    const wrapper = mount(BotLookSteps, { props: { sessionId: 'run1' } })
    await flushPromises()
    wrapper.unmount()
    expect(fake.handlers.get('run1')?.size ?? 0).toBe(0)
  })

  it('sem ferramentas ainda não mostra lista', async () => {
    items = []
    const wrapper = mount(BotLookSteps, { props: { sessionId: 'run1' } })
    await flushPromises()
    expect(wrapper.find('[data-test="look-step"]').exists()).toBe(false)
  })
})
