import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { useSessionsStore } from '../sessions'
import { jsonResponse, makeSession, routeFetch } from '../../test/factories'
import type { Session } from '../../types/api'

beforeEach(() => setActivePinia(createPinia()))
afterEach(() => vi.unstubAllGlobals())

const BOT = { id: 'b1', name: 'Ana', mascot: 'A1', color: '#b3dbf4', home: false }

// A Look around or a tidy-up of a bot: it lives in the bot's folder and is hidden from every list.
function hidden(overrides: Partial<Session> = {}): Session {
  return makeSession({ session_id: 'bg1', project_id: 90, bot: BOT, background: 'look', ...overrides })
}

describe('conversas de fundo no store de sessões', () => {
  it('session.updated de uma conversa de fundo não a põe em nenhuma lista', () => {
    const store = useSessionsStore()
    store.applyEvent({ session_id: 'bg1', seq: 1, type: 'session.updated', data: hidden() })
    expect(store.find('bg1')).toBeUndefined()
    expect(store.botSessions.bg1).toBeUndefined()
    expect(store.withBots.map((s) => s.session_id)).toEqual([])
    expect(store.all).toEqual([])
  })

  it('uma conversa de fundo comum de projeto também fica de fora, e a de verdade continua entrando', () => {
    const store = useSessionsStore()
    store.upsert(makeSession({ session_id: 'bg2', project_id: 1, background: 'tidy' }))
    store.upsert(makeSession({ session_id: 'ok', project_id: 1 }))
    expect(store.forProject(1).map((s) => s.session_id)).toEqual(['ok'])
  })

  it('o que um PATCH ou a criação devolvem com a marca também não entra', () => {
    const store = useSessionsStore()
    store.upsert(hidden())
    expect(store.find('bg1')).toBeUndefined()
  })

  it('uma listagem que traga a marca (defesa) não a guarda', () => {
    const store = useSessionsStore()
    store.setForProject(1, [makeSession({ session_id: 'a' }), makeSession({ session_id: 'bg3', background: 'look' })])
    expect(store.forProject(1).map((s) => s.session_id)).toEqual(['a'])
  })

  it('evento de estado ou de título de uma conversa de fundo desconhecida não recarrega nenhum projeto', async () => {
    const fetch = routeFetch({
      'GET /api/sessions/bg1': () => jsonResponse({ ...hidden(), items: [], prompts: [] }),
    })
    vi.stubGlobal('fetch', fetch)
    const store = useSessionsStore()
    store.applyEvent({ session_id: 'bg1', seq: 1, type: 'session.state', data: { state: 'running', error: null } })
    await flushPromises()
    store.applyEvent({ session_id: 'bg1', seq: 2, type: 'session.title', data: { title: 'x' } })
    await flushPromises()
    expect(fetch.mock.calls.map((c) => String(c[0]))).toEqual(['/api/sessions/bg1'])
    expect(store.find('bg1')).toBeUndefined()
  })
})
