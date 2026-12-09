import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import { createAppRouter } from '../../../router'
import { jsonResponse, makeDockRow, makeProject, makeSession, makeSnapshot, routeFetch } from '../../../test/factories'
import { useProjectsStore } from '../../../stores/projects'
import { useSessionsStore } from '../../../stores/sessions'
import { marksFor, NO_MARKS, placeTimeline, timelineText } from '../../../orchestration/timeline'
import { buildTurns } from '../../../conversation/turns'
import OrchestrationTimelineRow from '../OrchestrationTimelineRow.vue'
import type { DockTimelineEntry } from '../../../types/api'
import type { ConversationItem } from '../../../types/conversation'

const fake = vi.hoisted(() => ({ session: new Map<string, (e: unknown) => void>(), reconnect: new Set<() => void>() }))
vi.mock('../../../api/socket', () => ({
  useEventSocket: () => ({
    onSession: (id: string, h: (e: unknown) => void) => { fake.session.set(id, h); return () => fake.session.delete(id) },
    onReconnect: (h: () => void) => { fake.reconnect.add(h); return () => fake.reconnect.delete(h) },
    onOpen: (h: () => void) => { fake.reconnect.add(h); return () => fake.reconnect.delete(h) },
  }),
}))

import ConversationThread from '../../conversation/ConversationThread.vue'

enableAutoUnmount(afterEach)
let pinia: Pinia

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  fake.session.clear()
  fake.reconnect.clear()
  const projects = useProjectsStore(pinia)
  projects.projects = [makeProject({ id: 1, name: 'loja-online' })]
  projects.loaded = true
})
afterEach(() => { vi.unstubAllGlobals() })

const user = (id: string, at: number | null): ConversationItem => ({ type: 'user', id, text: `msg ${id}`, at })
const reply = (id: string, at: number | null): ConversationItem => ({ type: 'text', id, text: `resposta ${id}`, streaming: false, parent_tool_use_id: null, at })
const start = (at: number, extra: Partial<Extract<DockTimelineEntry, { kind: 'start' }>> = {}): DockTimelineEntry => ({
  kind: 'start', at, dispatchId: 'ctx_1', title: 'Migrar o banco', workerSessionId: 'w1', followUp: false, ...extra,
})
const approval = (at: number, extra: Partial<Extract<DockTimelineEntry, { kind: 'approval' }>> = {}): DockTimelineEntry => ({
  kind: 'approval', at, approvalId: 'a1', title: 'Permitir Bash?', taskTitle: 'Limpar a pasta', decision: 'allow', by: 'person', reason: null, ...extra,
})

describe('placeTimeline', () => {
  const items = [user('u1', 100), reply('r1', 110), user('u2', 200), reply('r2', 210)]
  const turns = () => buildTurns(items)

  it('a entrada entre dois turnos cai no fim do turno anterior', () => {
    const entry = start(150)
    const placed = placeTimeline(turns(), [entry])
    expect(placed[0]).toEqual({ 0: [entry] })
    expect(placed[1]).toEqual({})
  })

  it('a entrada no meio do turno entra depois do último item que não é mais novo', () => {
    const mid = [user('u1', 100), reply('r1', 110), reply('r2', 130), reply('r3', 160)]
    const entry = start(135)
    expect(placeTimeline(buildTurns(mid), [entry])).toEqual([{ 1: [entry] }])
  })

  it('a entrada logo depois da mensagem da pessoa vai antes da primeira linha do turno', () => {
    const entry = start(105)
    expect(placeTimeline(turns(), [entry])[0]).toEqual({ [-1]: [entry] })
  })

  it('a entrada mais nova que tudo vai para o fim do último turno', () => {
    const entry = start(999)
    const placed = placeTimeline(turns(), [entry])
    expect(placed[1]).toEqual({ 0: [entry] })
  })

  it('a entrada com o mesmo instante de um item entra depois dele', () => {
    const entry = start(110)
    expect(placeTimeline(turns(), [entry])[0]).toEqual({ 0: [entry] })
  })

  it('a entrada mais antiga que tudo vai para depois da mensagem do primeiro turno', () => {
    const entry = start(1)
    expect(placeTimeline(turns(), [entry])[0]).toEqual({ [-1]: [entry] })
  })

  it('itens sem horário não servem de referência e a ordem da linha do tempo se mantém', () => {
    const mixed = [user('u1', 100), reply('r1', null), reply('r2', 120)]
    const a = start(110)
    const b = approval(110)
    expect(placeTimeline(buildTurns(mixed), [a, b])).toEqual([{ [-1]: [a, b] }])
  })

  it('sem entradas ou sem turnos não há nada a intercalar', () => {
    expect(placeTimeline(turns(), [])).toHaveLength(0)
    expect(marksFor(placeTimeline(turns(), []), 0)).toEqual({})
    expect(placeTimeline([], [start(1)])).toEqual([])
  })

  it('sem linha do tempo não aloca nada por turno: a mesma referência, a cada recálculo e para todo turno', () => {
    const first = placeTimeline(turns(), [])
    const again = placeTimeline(buildTurns([user('x', 1), reply('y', 2), user('z', 3)]), [])
    expect(again).toBe(first)
    expect(marksFor(first, 0)).toBe(NO_MARKS)
    expect(marksFor(first, 1)).toBe(NO_MARKS)
    expect(Object.isFrozen(NO_MARKS)).toBe(true)
    expect(Object.isFrozen(first)).toBe(true)
  })

  it('com linha do tempo, o turno sem entradas também recebe a marca vazia compartilhada', () => {
    const placed = placeTimeline(turns(), [start(150)])
    expect(marksFor(placed, 1)).toEqual({})
  })
})

describe('texto das entradas', () => {
  it('início e follow-up', () => {
    expect(timelineText(start(1)).text).toBe('Worker iniciado · Migrar o banco')
    expect(timelineText(start(1, { followUp: true })).text).toBe('Follow-up · Migrar o banco')
  })
  it('aprovação da pessoa', () => {
    expect(timelineText(approval(1)).text).toBe('Você permitiu Bash para Limpar a pasta')
    expect(timelineText(approval(1, { decision: 'deny' })).text).toBe('Você negou Bash para Limpar a pasta')
  })
  it('aprovação do coordenador, com o motivo', () => {
    const allowed = timelineText(approval(1, { by: 'coordinator', reason: 'É só leitura' }))
    expect(allowed.text).toBe('O coordenador permitiu Bash para Limpar a pasta')
    expect(allowed.detail).toBe('Motivo do coordenador: É só leitura')
    expect(timelineText(approval(1, { by: 'coordinator', decision: 'deny' })).text).toBe('O coordenador negou Bash para Limpar a pasta')
    expect(timelineText(approval(1, { by: 'coordinator' })).detail).toBeNull()
  })
  it('respondido no chat do worker e fechado porque o worker terminou', () => {
    expect(timelineText(approval(1, { by: 'worker_chat' })).text).toBe('Bash para Limpar a pasta respondido no chat do worker')
    expect(timelineText(approval(1, { by: 'worker_ended', decision: null })).text).toBe('Bash para Limpar a pasta fechado: o worker terminou')
  })
  it('sem título da tarefa ou do pedido, a frase continua inteira', () => {
    expect(timelineText(approval(1, { taskTitle: null })).text).toBe('Você permitiu Bash')
    expect(timelineText(approval(1, { title: null, taskTitle: null })).text).toBe('Você permitiu o pedido')
  })
})

describe('linha da linha do tempo', () => {
  it('o início tem "Abrir" que leva à conversa do worker', async () => {
    const router = createAppRouter(createMemoryHistory())
    const w = mount(OrchestrationTimelineRow, { props: { entry: start(1) }, global: { plugins: [router] } })
    const open = w.get('[data-test="orchestration-timeline-open"]')
    expect(open.text()).toBe('Abrir')
    expect(open.attributes('href')).toBe('/sessions/w1')
  })
  it('o início sem conversa do worker não tem "Abrir"', () => {
    const router = createAppRouter(createMemoryHistory())
    const w = mount(OrchestrationTimelineRow, { props: { entry: start(1, { workerSessionId: null }) }, global: { plugins: [router] } })
    expect(w.find('[data-test="orchestration-timeline-open"]').exists()).toBe(false)
  })
  it('a aprovação mostra o motivo do coordenador', () => {
    const router = createAppRouter(createMemoryHistory())
    const w = mount(OrchestrationTimelineRow, { props: { entry: approval(1, { by: 'coordinator', reason: 'Seguro' }) }, global: { plugins: [router] } })
    expect(w.get('[data-test="orchestration-timeline-row"]').text()).toContain('Motivo do coordenador: Seguro')
  })
})

describe('na conversa do coordenador', () => {
  async function mountThread(role: 'coordinator' | null, items: ConversationItem[], timeline: DockTimelineEntry[]) {
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/sessions/s1': () => jsonResponse(makeSnapshot({ state: 'idle', seq: 1, items: items as never })),
      'GET /api/orchestration/sessions/s1/coordinator': () => jsonResponse({ rows: [makeDockRow({ sessionId: null })], approvals: [], timeline }),
    }))
    useSessionsStore(pinia).byProject = { 1: [makeSession({ session_id: 's1', orchestration_role: role })] }
    const router = createAppRouter(createMemoryHistory())
    const w = mount(ConversationThread, { props: { id: 's1', visible: true }, global: { plugins: [pinia, router] } })
    await flushPromises()
    return w
  }
  const rowsText = (w: Awaited<ReturnType<typeof mountThread>>) => w.findAll('[data-test="orchestration-timeline-row"]').map((r) => r.text())

  it('as entradas entram entre os turnos pelo horário', async () => {
    const items = [user('u1', 100), reply('r1', 110), user('u2', 200), reply('r2', 210)]
    const w = await mountThread('coordinator', items, [start(150, { title: 'Primeiro' }), start(999, { title: 'Ultimo' })])
    const turns = w.findAll('[data-test="turn"]')
    expect(turns).toHaveLength(2)
    expect(turns[0]!.findAll('[data-test="orchestration-timeline-row"]').map((r) => r.text())).toEqual([expect.stringContaining('Primeiro')])
    expect(turns[1]!.findAll('[data-test="orchestration-timeline-row"]').map((r) => r.text())).toEqual([expect.stringContaining('Ultimo')])
  })

  it('dentro do turno a linha fica depois do item que a precede', async () => {
    const items = [user('u1', 100), reply('r1', 110), reply('r2', 130)]
    const w = await mountThread('coordinator', items, [start(120)])
    const html = w.get('[data-test="turn"]').html()
    expect(html.indexOf('resposta r1')).toBeLessThan(html.indexOf('Worker iniciado'))
    expect(html.indexOf('Worker iniciado')).toBeLessThan(html.indexOf('resposta r2'))
  })

  it('a conversa que não é de coordenador não mostra a linha do tempo', async () => {
    const w = await mountThread(null, [user('u1', 100), reply('r1', 110)], [start(120)])
    expect(rowsText(w)).toEqual([])
  })

  it('o correio de agente aparece em qualquer conversa, mesmo sem coordenar', async () => {
    const mailItem = { ...user('u1', 100), text: 'cartão', origin: { kind: 'orchestration', pointer: false, messages: [{ id: 'm1', from: 'run:r1', type: 'question', priority: 'normal', subject: 'Posso?', first_line: 'Preciso saber' }] } } as ConversationItem
    const w = await mountThread(null, [mailItem, reply('r1', 110)], [])
    expect(w.get('[data-test="agent-mail-row"]').text()).toContain('Pergunta')
  })
})
