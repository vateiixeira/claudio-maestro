import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import { createAppRouter } from '../../../router'
import { jsonResponse, makeProject, makeSnapshot, routeFetch } from '../../../test/factories'
import { useProjectsStore } from '../../../stores/projects'

vi.mock('../../../api/socket', () => ({
  useEventSocket: () => ({ onSession: () => () => {}, onReconnect: () => () => {}, onOpen: () => () => {} }),
}))

import ConversationThread from '../ConversationThread.vue'

enableAutoUnmount(afterEach)
let pinia: Pinia
beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  const projects = useProjectsStore(pinia)
  projects.projects = [makeProject({ id: 1, name: 'loja-online' })]
  projects.loaded = true
})
afterEach(() => vi.unstubAllGlobals())

const T0 = Math.floor(new Date(2026, 5, 10, 9, 0).getTime() / 1000)
type Extra = Record<string, unknown>
const user = (id: string, at: number, extra: Extra = {}) => ({ type: 'user', id, text: `pedido ${id}`, images: [], at, ...extra })
const text = (id: string, at: number) => ({ type: 'text', id, text: `resposta ${id}`, streaming: false, parent_tool_use_id: null, at })
const tool = (id: string, at: number, extra: Extra = {}) => ({
  type: 'tool', id, tool_use_id: `tu-${id}`, name: 'Bash', input: { command: 'ls' }, result: { content: 'ok', is_error: false, details: null }, streaming: false, parent_tool_use_id: null, at, ...extra,
})

async function open(items: unknown[], patch: Extra = {}) {
  vi.stubGlobal('fetch', routeFetch({ 'GET /api/sessions/s1': () => jsonResponse(makeSnapshot({ state: 'idle', seq: 1, items: items as never, ...patch })) }))
  const router = createAppRouter(createMemoryHistory())
  await router.push('/sessions/s1')
  const w = mount(ConversationThread, { props: { id: 's1', visible: true }, global: { plugins: [pinia, router] } })
  await flushPromises()
  return w
}
const cards = (w: Awaited<ReturnType<typeof open>>) => w.findAll('[data-test="user-message-card"]')
const turns = (w: Awaited<ReturnType<typeof open>>) => w.findAll('[data-test="turn"]')

describe('mensagens da pessoa', () => {
  it('seguidas, sem resposta entre elas, formam um grupo e não dizem "Concluído"', async () => {
    const w = await open([user('u1', T0), user('u2', T0 + 5), text('a', T0 + 9), user('u3', T0 + 60), text('b', T0 + 70)])
    expect(cards(w).map((card) => card.classes().includes('rounded-tr-sm'))).toEqual([false, true, false])
    expect(turns(w).map((turn) => turn.find('[data-test="turn-end"]').exists())).toEqual([false, true, true])
  })

  it('não se juntam quando o dia muda entre elas', async () => {
    const w = await open([user('u1', T0), user('u2', T0 + 86_400)])
    expect(cards(w)[1]!.classes()).not.toContain('rounded-tr-sm')
  })

  it('na fila, ficam depois do trabalho que continua rodando', async () => {
    const w = await open(
      [user('u1', T0), text('a', T0 + 2), tool('b', T0 + 5, { result: null }), user('q1', T0 + 9, { pending: true })],
      { state: 'running', turn_started_at: T0 },
    )
    // The turn that runs is the one before the queue: it has no end yet, and the bar says what it does.
    expect(w.find('[data-test="turn-end"]').exists()).toBe(false)
    expect(w.get('[data-test="turn-live-activity"]').text()).toContain('ls')
    expect(turns(w)[1]!.element.childElementCount).toBe(0)
  })

  it('só com imagem, a barra diz que é um pedido com anexo', async () => {
    const w = await open([user('u1', T0), text('a', T0 + 1), user('u2', T0 + 9, { text: '', images: [{ type: 'image', media_type: 'image/png', size: 10 }] })])
    expect(w.get('[data-test="turn-bar"]').text()).toContain('Pedido com anexo')
  })
})

describe('resposta do agente', () => {
  it('leva o nome e a hora; a primeira linha não repete a hora', async () => {
    const w = await open([user('u1', T0), text('a', T0 + 60), text('b', T0 + 180)])
    const head = w.get('[data-test="turn-head"]')
    expect(head.text()).toContain('Claude')
    expect(head.get('[data-test="turn-start"]').text()).toBe('09:01')
    expect(w.findAll('[data-test="entry-time"]').map((time) => time.text())).toEqual(['', '09:03'])
  })

  it('de um texto só é texto sob o nome, sem trilho', async () => {
    const w = await open([user('u1', T0), text('a', T0 + 60)])
    expect(w.find('[data-test="rail-line"]').exists()).toBe(false)
    expect(w.find('[data-test="rail-node"]').exists()).toBe(false)
    expect(w.find('[data-test="entry-time"]').exists()).toBe(false)
  })

  it('a pauta abre e fecha pelo cabeçalho, também enquanto roda', async () => {
    const items = [user('u1', T0), tool('a', T0 + 5), text('t', T0 + 8), tool('b', T0 + 20, { result: null })]
    for (const patch of [{ state: 'running', turn_started_at: T0 }, { state: 'idle' }]) {
      const w = await open(items, patch)
      const toggle = w.get('[data-test="score-toggle"]')
      expect(toggle.attributes('aria-expanded')).toBe('false')
      expect(toggle.attributes('aria-label')).toBe('Ver a linha do tempo')
      expect(w.find('[data-test="turn-score"]').exists()).toBe(false)
      await toggle.trigger('click')
      expect(w.findAll('[data-test="score-note"]')).toHaveLength(2)
      expect(toggle.attributes('aria-expanded')).toBe('true')
      await toggle.trigger('click')
      expect(w.find('[data-test="turn-score"]').exists()).toBe(false)
      w.unmount()
    }
  })

  it('o "Copiar" da resposta que o fim do pedido repete é o único marcado para sumir no toque', async () => {
    const w = await open([user('u1', T0), text('a', T0 + 5), tool('b', T0 + 8), text('c', T0 + 20)])
    const marked = w.findAll('.copied-below')
    expect(marked).toHaveLength(1)
    expect(marked[0]!.text()).toContain('resposta c')
  })
})
