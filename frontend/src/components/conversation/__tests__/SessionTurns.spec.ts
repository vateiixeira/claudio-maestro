import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import { createAppRouter } from '../../../router'
import { jsonResponse, makeEvent, makeProject, makeSnapshot, routeFetch } from '../../../test/factories'
import { useProjectsStore } from '../../../stores/projects'
import { useGitStore } from '../../../stores/git'

const fake = vi.hoisted(() => ({ session: new Map<string, (e: unknown) => void>() }))
vi.mock('../../../api/socket', () => ({
  useEventSocket: () => ({
    onSession: (id: string, h: (e: unknown) => void) => { fake.session.set(id, h); return () => fake.session.delete(id) },
    onReconnect: () => () => {},
    onOpen: () => () => {},
  }),
}))

import ConversationThread from '../ConversationThread.vue'

enableAutoUnmount(afterEach)
let pinia: Pinia
beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  fake.session.clear()
  const projects = useProjectsStore(pinia)
  projects.projects = [makeProject({ id: 1 })]
  projects.loaded = true
  useGitStore(pinia).set(1, [])
})
afterEach(() => vi.unstubAllGlobals())

const user = (id: string, t = id) => ({ type: 'user', id, text: t })
const text = (id: string) => ({ type: 'text', id, text: `texto ${id}`, streaming: false, parent_tool_use_id: null })
const tool = (id: string, name: string, extra: Record<string, unknown> = {}) => ({
  type: 'tool', id, tool_use_id: `tu-${id}`, name, input: { file_path: `/p/${id}.py` },
  result: { content: 'ok', is_error: false, details: null }, streaming: false, parent_tool_use_id: null, ...extra,
})

async function mountWith(snapshot: Record<string, unknown>) {
  vi.stubGlobal('fetch', routeFetch({ 'GET /api/sessions/s1': () => jsonResponse(makeSnapshot({ seq: 1, ...snapshot })) }))
  const router = createAppRouter(createMemoryHistory())
  await router.push('/sessions/s1')
  const w = mount(ConversationThread, { props: { id: 's1', visible: true }, global: { plugins: [pinia, router] } })
  await flushPromises()
  return w
}

describe('chat em turnos', () => {
  it('rótulo VOCÊ, um separador por turno com mensagem e o resumo dos turnos terminados', async () => {
    const w = await mountWith({
      state: 'running',
      items: [user('u1', 'primeiro'), tool('e1', 'Edit'), tool('r1', 'Read'), text('a'), user('u2', 'segundo'), text('b')],
    })
    const turns = w.findAll('[data-test="turn"]')
    expect(turns).toHaveLength(2)
    expect(w.findAll('[data-test="user-message-card"]')[0]!.text()).toContain('Você')
    const seps = w.findAll('[data-test="turn-separator"]')
    expect(seps).toHaveLength(2)
    expect(seps.map((s) => s.find('[data-test="turn-number"]').text())).toEqual(['Pedido 1', 'Pedido 2'])
    expect(seps.every((s) => s.attributes('data-turn-anchor') !== undefined)).toBe(true)
    // The separator is the anchor, so the turn itself is not one.
    expect(turns.every((t) => t.attributes('data-turn-anchor') === undefined)).toBe(true)
    expect(w.findAll('[data-turn-anchor]')).toHaveLength(2)
    const ends = w.findAll('[data-test="turn-end"]')
    expect(ends).toHaveLength(1)
    expect(ends[0]!.text()).toContain('Concluído')
    expect(ends[0]!.text()).not.toContain('passos')
    expect(w.findAll('[data-test="turn"]')[0]!.find('[data-test="turn-stats"]').text()).toBe('2 passos, 1 arquivo alterado')
  })

  it('turno sem mensagem não tem separador, e o próprio turno é a âncora', async () => {
    const w = await mountWith({ state: 'idle', items: [text('a'), user('u2', 'segundo'), text('b')] })
    const turns = w.findAll('[data-test="turn"]')
    expect(turns).toHaveLength(2)
    expect(w.findAll('[data-test="turn-separator"]')).toHaveLength(1)
    expect(turns[0]!.attributes('data-turn-anchor')).toBeDefined()
    expect(turns[1]!.attributes('data-turn-anchor')).toBeUndefined()
    expect(w.findAll('[data-turn-anchor]')).toHaveLength(2)
  })

  it('o separador do turno em andamento diz "em andamento" com as ações e os arquivos', async () => {
    const items: Record<string, unknown>[] = [user('u1')]
    for (let i = 0; i < 15; i++) items.push(tool(`r${i}`, 'Read'))
    items.push(tool('e1', 'Edit'), tool('b1', 'Bash', { result: null }))
    const w = await mountWith({ state: 'running', items })
    expect(w.find('[data-test="turn-stats"]').text()).toBe('17 passos, 1 arquivo alterado')
  })

  it('pedido em andamento sem passos não mostra contagem', async () => {
    const w = await mountWith({ state: 'running', items: [user('u1')] })
    expect(w.find('[data-test="turn-stats"]').exists()).toBe(false)
  })

  it('turno concluído com ações e arquivos; sem ações, sem números', async () => {
    const w = await mountWith({
      state: 'idle',
      items: [user('u1'), tool('r1', 'Read'), tool('r2', 'Read'), tool('e1', 'Edit'), tool('e2', 'Write'), user('u2'), text('a')],
    })
    const seps = w.findAll('[data-test="turn"]')
    expect(seps[0]!.find('[data-test="turn-stats"]').text()).toBe('4 passos, 2 arquivos alterados')
    expect(seps[1]!.find('[data-test="turn-stats"]').exists()).toBe(false)
  })

  it('último turno termina quando a sessão para e junta o resultado', async () => {
    const w = await mountWith({ state: 'idle', items: [user('u1'), tool('r1', 'Read')] })
    fake.session.get('s1')!(makeEvent('turn.result', { subtype: 'success', is_error: false, duration_ms: 1500, total_cost_usd: null }, 2))
    await flushPromises()
    const end = w.find('[data-test="turn-end"]')
    expect(w.find('[data-test="turn-stats"]').text()).toBe('1 passo')
    expect(end.text()).not.toContain('passo')
    expect(end.find('[data-test="turn-end-summary"]').text()).toBe(', 1,5 s')
    expect(w.find('[data-test="turn-footer"]').exists()).toBe(false)
  })

  it('nós do trilho: rodando e com erro', async () => {
    const w = await mountWith({
      state: 'running',
      items: [user('u1'), tool('b1', 'Bash', { result: { content: 'x', is_error: true, details: null } }), text('a'), tool('b2', 'Bash', { result: null })],
    })
    const nodes = w.findAll('[data-test="turn-entry"] [data-test="rail-node"]')
    expect(nodes.map((n) => n.attributes('data-kind'))).toEqual(['error', 'text', 'running'])
    expect(nodes[0]!.attributes('aria-hidden')).toBe('true')
  })

  it('o bloco com um pedido de permissão em aberto espera o usuário, e os outros seguem o próprio estado', async () => {
    const w = await mountWith({
      state: 'awaiting_decision',
      items: [user('u1'), tool('r1', 'Read'), tool('b1', 'Bash', { result: null }), text('a'), tool('r2', 'Read', { result: null })],
      prompts: [{ prompt_id: 'p1', tool_name: 'Bash', input: { command: 'ls' }, can_always: false, tool_use_id: 'tu-b1' }],
    })
    expect(w.findAll('[data-test="turn-entry"] [data-test="rail-node"]').map((n) => n.attributes('data-kind'))).toEqual(['waiting', 'text', 'running'])
  })

  it('a linha da ferramenta que espera o usuário diz "esperando você", e o resumo do bloco também', async () => {
    const w = await mountWith({
      state: 'awaiting_decision',
      items: [user('u1'), tool('r1', 'Read'), tool('b1', 'Bash', { result: null })],
      prompts: [{ prompt_id: 'p1', tool_name: 'Bash', input: { command: 'ls' }, can_always: false, tool_use_id: 'tu-b1' }],
    })
    expect(w.find('[data-test="work-summary"]').text()).toBe('Esperando você')
    // The block is folded and the request is a card outside of it: the user still sees what to answer.
    expect(w.find('[data-test="work-block-toggle"]').attributes('aria-expanded')).toBe('false')
    expect(w.findAll('[data-test="permission-card"]')).toHaveLength(1)
    expect(w.find('[data-test="work-activity"]').exists()).toBe(false)
    await w.find('[data-test="work-block-toggle"]').trigger('click')
    const statuses = w.findAll('[data-test="work-row"] [data-test="work-status"]').map((n) => n.attributes('data-status'))
    expect(statuses).toEqual(['ok', 'waiting'])
  })

  it('nós de aviso e de subagente; filhos do subagente contam no resumo', async () => {
    const w = await mountWith({
      state: 'idle',
      items: [
        user('u1'),
        { type: 'notice', id: 'n1', level: 'warning', text: 'cuidado' },
        tool('ag', 'Agent', { input: { description: 'x', prompt: 'y' } }),
        tool('k1', 'Read', { parent_tool_use_id: 'tu-ag' }),
        tool('k2', 'Edit', { parent_tool_use_id: 'tu-ag' }),
      ],
    })
    const kinds = w.findAll('[data-test="rail-node"]').map((n) => n.attributes('data-kind'))
    expect(kinds).toEqual(['warning', 'agent'])
    expect(w.find('[data-test="turn-stats"]').text()).toBe('3 passos, 1 arquivo alterado')
  })

  it('turno sem mensagem mostra os itens sem cartão do usuário', async () => {
    const w = await mountWith({ state: 'idle', items: [text('a')] })
    expect(w.findAll('[data-test="turn"]')).toHaveLength(1)
    expect(w.find('[data-test="user-message-card"]').exists()).toBe(false)
    expect(w.text()).toContain('texto a')
  })
})

describe('bloco de trabalho', () => {
  type Wrapper = Awaited<ReturnType<typeof mountWith>>
  const block = (w: Wrapper) => w.find('[data-test="work-block"]')
  const header = (w: Wrapper) => w.find('[data-test="work-block-toggle"]')
  const rowHeaders = (w: Wrapper) => w.findAll('[data-test="work-row"] [data-test="work-header"]')
  const turnResult = () => fake.session.get('s1')!(makeEvent('turn.result', { subtype: 'success', is_error: false, duration_ms: 10, total_cost_usd: null }, 2))

  it('cabeçalho com contagem e resumo; recolhido também enquanto o turno roda', async () => {
    const w = await mountWith({
      state: 'running',
      items: [user('u1'), tool('r1', 'Read'), tool('r2', 'Read'), tool('b1', 'Bash', { input: { command: 'ls' }, result: null })],
    })
    expect(w.findAll('[data-test="work-block"]')).toHaveLength(1)
    expect(w.find('[data-test="work-count"]').text()).toBe('3 passos')
    expect(w.find('[data-test="work-summary"]').text()).toBe('Rodando ls')
    expect(header(w).attributes('aria-expanded')).toBe('false')
    expect(header(w).attributes('aria-label')).toContain('Ver')
    expect(header(w).find('svg[data-open="false"]').exists()).toBe(true)
    expect(rowHeaders(w)).toHaveLength(0)
    expect(w.find('[data-test="work-activity"]').exists()).toBe(false)
    expect(w.findAll('[data-test="turn-entry"] [data-test="rail-node"]').map((n) => n.attributes('data-kind'))).toEqual(['running'])
    await header(w).trigger('click')
    expect(header(w).attributes('aria-expanded')).toBe('true')
    expect(header(w).attributes('aria-label')).toContain('Recolher')
    expect(header(w).find('svg[data-open="true"]').exists()).toBe(true)
    expect(rowHeaders(w)).toHaveLength(3)
    expect(w.find('[data-test="work-activity"]').exists()).toBe(false)
  })

  it('com o turno rodando, o bloco de várias ações fica recolhido; uma ação só continua recolhida e uma falha abre', async () => {
    const w = await mountWith({
      state: 'running',
      items: [
        user('u1'),
        tool('r1', 'Read'), tool('r2', 'Read'), text('a'),
        tool('e1', 'Edit'), text('b'),
        tool('r3', 'Read'), tool('b1', 'Bash', { input: { command: 'make' }, result: { content: 'deu ruim', is_error: true, details: null } }),
      ],
    })
    const toggles = w.findAll('[data-test="work-block-toggle"]')
    expect(toggles.map((t) => t.attributes('aria-expanded'))).toEqual(['false', 'false', 'true'])
    const blocks = w.findAll('[data-test="work-block"]')
    expect(blocks[0]!.findAll('[data-test="work-row"]')).toHaveLength(0)
    expect(blocks[0]!.find('[data-test="work-summary"]').text()).toBe('Leu 2 arquivos')
    expect(blocks[1]!.findAll('[data-test="work-row"]')).toHaveLength(0)
    expect(blocks[2]!.findAll('[data-test="work-row"]')).toHaveLength(2)
    expect(blocks[2]!.find('[data-test="tool-error"]').text()).toContain('deu ruim')
  })

  it('com o turno rodando, o clique do usuário prevalece sobre a regra', async () => {
    const w = await mountWith({
      state: 'running',
      items: [user('u1'), tool('r1', 'Read'), text('a'), tool('e1', 'Edit'), tool('e2', 'Edit')],
    })
    const [single, multi] = w.findAll('[data-test="work-block-toggle"]')
    expect([single!.attributes('aria-expanded'), multi!.attributes('aria-expanded')]).toEqual(['false', 'false'])
    await single!.trigger('click')
    await multi!.trigger('click')
    expect([single!.attributes('aria-expanded'), multi!.attributes('aria-expanded')]).toEqual(['true', 'true'])
  })

  it('todo o trabalho entre duas falas cai numa caixa só, e cada trecho tem a sua', async () => {
    const w = await mountWith({
      state: 'idle',
      items: [
        user('u1'), tool('b1', 'Bash', { input: { command: 'ls' } }), tool('ag', 'Agent', { input: { description: 'x', prompt: 'y' } }),
        tool('b2', 'Bash', { input: { command: 'pwd' } }), text('a'), tool('e1', 'Edit'),
      ],
    })
    const blocks = w.findAll('[data-test="work-block"]')
    expect(blocks).toHaveLength(2)
    expect(blocks[0]!.find('[data-test="work-count"]').text()).toBe('3 passos')
    expect(blocks[1]!.find('[data-test="work-count"]').text()).toBe('1 passo')
  })

  it('recolhido depois que o turno termina', async () => {
    const w = await mountWith({ state: 'idle', items: [user('u1'), tool('r1', 'Read'), tool('r2', 'Read')] })
    expect(header(w).attributes('aria-expanded')).toBe('false')
    expect(header(w).attributes('aria-label')).toContain('Ver')
    expect(header(w).find('svg[data-open="false"]').exists()).toBe(true)
    expect(rowHeaders(w)).toHaveLength(0)
    expect(w.find('[data-test="work-summary"]').text()).toBe('Leu 2 arquivos')
    expect(w.findAll('[data-test="rail-node"]').map((n) => n.attributes('data-kind'))).toEqual(['read'])
  })

  it('um bloco de uma ação só continua recolhido depois do turno', async () => {
    const w = await mountWith({ state: 'idle', items: [user('u1'), tool('e1', 'Edit')] })
    expect(header(w).attributes('aria-expanded')).toBe('false')
    expect(rowHeaders(w)).toHaveLength(0)
  })

  it('a escolha manual prevalece quando o turno termina', async () => {
    const w = await mountWith({ state: 'running', items: [user('u1'), tool('r1', 'Read'), tool('r2', 'Read')] })
    expect(header(w).attributes('aria-expanded')).toBe('false')
    await header(w).trigger('click')
    expect(header(w).attributes('aria-expanded')).toBe('true')
    turnResult()
    await flushPromises()
    expect(header(w).attributes('aria-expanded')).toBe('true')
    await header(w).trigger('click')
    expect(header(w).attributes('aria-expanded')).toBe('false')
  })

  it('a linha abre o card da ferramenta, sem repetir o cabeçalho', async () => {
    const w = await mountWith({
      state: 'running',
      items: [user('u1'), tool('r1', 'Read', { result: { content: 'a\nb\n', is_error: false, details: null } }), tool('b1', 'Bash', { input: { command: 'ls -la' } })],
    })
    expect(rowHeaders(w)).toHaveLength(0)
    await header(w).trigger('click')
    const rows = rowHeaders(w)
    expect(w.find('[data-test="work-group-label"]').text()).toBe('Leituras')
    expect(rows[0]!.text()).toContain('/p/r1.py')
    expect(rows[0]!.text()).toContain('2 linhas')
    expect(rows[1]!.attributes('aria-expanded')).toBe('false')
    expect(block(w).find('[data-test="bash-command"]').exists()).toBe(false)
    await rows[1]!.trigger('click')
    expect(rows[1]!.attributes('aria-expanded')).toBe('true')
    expect(block(w).find('[data-test="bash-command"]').text()).toContain('ls -la')
    expect(block(w).find('[data-test="bash-header"]').exists()).toBe(false)
    await rows[1]!.trigger('click')
    expect(block(w).find('[data-test="bash-command"]').exists()).toBe(false)
  })

  it('a ação que falhou abre sozinha, e o bloco também depois do turno', async () => {
    const w = await mountWith({
      state: 'idle',
      items: [user('u1'), tool('r1', 'Read'), tool('b1', 'Bash', { input: { command: 'make' }, result: { content: 'deu ruim', is_error: true, details: null } }), tool('r2', 'Read')],
    })
    expect(header(w).attributes('aria-expanded')).toBe('true')
    expect(w.find('[data-test="work-summary"]').text()).toBe('Executou 1 comando, leu 2 arquivos')
    expect(w.find('[data-test="work-failed"]').text()).toBe('1 falhou')
    const rows = rowHeaders(w)
    expect(rows.map((r) => r.attributes('aria-expanded'))).toEqual(['false', 'true', 'false'])
    expect(w.findAll('[data-test="tool-error"]')).toHaveLength(1)
    expect(w.find('[data-test="tool-error"]').text()).toContain('deu ruim')
    expect(w.findAll('[data-test="rail-node"]').map((n) => n.attributes('data-kind'))).toEqual(['error'])
  })

  it('o bloco com falha refeita em seguida começa fechado', async () => {
    const failed = { content: 'deu ruim', is_error: true, details: null }
    const w = await mountWith({
      state: 'idle',
      items: [user('u1'), tool('b1', 'Bash', { input: { command: 'make' }, result: failed }), tool('b2', 'Bash', { input: { command: 'make -j2' } })],
    })
    expect(header(w).attributes('aria-expanded')).toBe('false')
    expect(w.findAll('[data-test="rail-node"]').map((n) => n.attributes('data-kind'))).toEqual(['bash'])
  })

  it('o bloco com falha sem nova tentativa começa aberto e com o nó vermelho', async () => {
    const failed = { content: 'deu ruim', is_error: true, details: null }
    const w = await mountWith({
      state: 'idle',
      items: [user('u1'), tool('b1', 'Bash', { input: { command: 'make' }, result: failed }), tool('r1', 'Read')],
    })
    expect(header(w).attributes('aria-expanded')).toBe('true')
    expect(w.findAll('[data-test="rail-node"]').map((n) => n.attributes('data-kind'))).toEqual(['error'])
  })

  it('a falha com nova tentativa em andamento não abre o bloco nem pinta o nó; só abre se a tentativa falhar', async () => {
    const failed = { content: 'deu ruim', is_error: true, details: null }
    const retry = (extra: Record<string, unknown>) => tool('b2', 'Bash', { input: { command: 'pytest -x' }, ...extra })
    const w = await mountWith({
      state: 'running',
      items: [user('u1'), tool('b1', 'Bash', { input: { command: 'pytest' }, result: failed }), retry({ result: null })],
    })
    const upsert = (item: unknown, seq: number) => fake.session.get('s1')!(makeEvent('item.upsert', item, seq))
    expect(header(w).attributes('aria-expanded')).toBe('false')
    expect(w.findAll('[data-test="turn-entry"] [data-test="rail-node"]').map((n) => n.attributes('data-kind'))).toEqual(['running'])
    expect(header(w).attributes('aria-label')).toContain('1 falhou')
    expect(header(w).attributes('aria-label')).not.toContain('refeita')
    upsert(retry({}), 2)
    await flushPromises()
    expect(header(w).attributes('aria-expanded')).toBe('false')
    expect(w.findAll('[data-test="turn-entry"] [data-test="rail-node"]').map((n) => n.attributes('data-kind'))).toEqual(['bash'])
    expect(header(w).attributes('aria-label')).toContain('1 falhou, refeita em seguida')
    upsert(retry({ result: failed }), 3)
    await flushPromises()
    expect(header(w).attributes('aria-expanded')).toBe('true')
    expect(w.findAll('[data-test="turn-entry"] [data-test="rail-node"]').map((n) => n.attributes('data-kind'))).toEqual(['error'])
  })

  it('fechado e rodando, mostra numa linha o que está acontecendo', async () => {
    const w = await mountWith({
      state: 'running',
      items: [user('u1'), tool('r1', 'Read'), tool('b1', 'Bash', { input: { command: 'pytest -q' }, result: null })],
    })
    const line = w.find('[data-test="work-summary"]')
    expect(line.text()).toBe('Rodando pytest -q')
    expect(line.classes()).toContain('text-ok-soft')
    await header(w).trigger('click')
    expect(w.find('[data-test="work-activity"]').exists()).toBe(false)
    turnResult()
    await flushPromises()
  })

  it('o comando fechado mostra a descrição e, embaixo, o próprio comando', async () => {
    const w = await mountWith({
      state: 'idle',
      items: [user('u1'), tool('b1', 'Bash', { input: { command: 'pytest -q', description: 'Roda os testes' } })],
    })
    await header(w).trigger('click')
    const row = rowHeaders(w)[0]!
    expect(row.text()).toContain('Roda os testes')
    const command = row.find('[data-test="work-command"]')
    expect(command.text()).toBe('pytest -q')
    expect(command.classes()).toEqual(expect.arrayContaining(['font-mono', 'text-fg-muted']))
    await row.trigger('click')
    expect(row.find('[data-test="work-command"]').exists()).toBe(false)
  })
})

describe('barra fixa do turno', () => {
  // jsdom has no layout: each turn anchor gets a fake offsetTop.
  function place(w: Awaited<ReturnType<typeof mountWith>>, tops: number[]) {
    const el = w.find('[data-test="conversation-scroller"]').element
    Object.defineProperty(el, 'scrollHeight', { configurable: true, value: 10000 })
    Object.defineProperty(el, 'clientHeight', { configurable: true, value: 400 })
    w.findAll('[data-turn-anchor]').forEach((a, i) => Object.defineProperty(a.element, 'offsetTop', { configurable: true, value: tops[i] }))
  }

  it('não aparece com um turno só', async () => {
    const w = await mountWith({ state: 'idle', items: [user('u1'), text('a')] })
    expect(w.find('[data-test="turn-bar"]').exists()).toBe(false)
  })

  it('no fim da rolagem o turno atual é o último', async () => {
    vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => { cb(0); return 1 })
    const w = await mountWith({ state: 'idle', items: [user('u1', 'um'), user('u2', 'dois'), user('u3', 'três')] })
    place(w, [0, 5000, 9000])
    const el = w.find('[data-test="conversation-scroller"]').element
    Object.defineProperty(el, 'scrollHeight', { configurable: true, value: 1000 })
    Object.defineProperty(el, 'clientHeight', { configurable: true, value: 400 })
    el.scrollTop = 600
    await w.find('[data-test="conversation-scroller"]').trigger('scroll')
    expect(w.find('[data-test="turn-bar"]').text()).toContain('Pedido 3 de 3')
    expect(w.find('[aria-label="Próximo pedido"]').attributes('disabled')).toBeDefined()
  })

  it('calcula no máximo uma vez por frame', async () => {
    const frames: FrameRequestCallback[] = []
    vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => frames.push(cb))
    vi.stubGlobal('cancelAnimationFrame', vi.fn())
    const w = await mountWith({ state: 'idle', items: [user('u1'), user('u2')] })
    frames.length = 0
    place(w, [0, 500])
    const scroller = w.find('[data-test="conversation-scroller"]')
    scroller.element.scrollTop = 0
    await scroller.trigger('scroll')
    frames.shift()!(0)
    await flushPromises()
    scroller.element.scrollTop = 600
    await scroller.trigger('scroll')
    await scroller.trigger('scroll')
    expect(frames).toHaveLength(1)
    expect(w.find('[data-test="turn-bar"]').text()).toContain('Pedido 1 de 2')
    frames[0]!(0)
    await flushPromises()
    expect(w.find('[data-test="turn-bar"]').text()).toContain('Pedido 2 de 2')
  })

  it('mostra número, texto e navega entre turnos', async () => {
    vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => { cb(0); return 1 })
    const w = await mountWith({ state: 'idle', items: [text('x'), user('u2', 'segundo pedido'), text('b'), user('u3', 'terceiro'), text('c')] })
    const bar = w.find('[data-test="turn-bar"]')
    expect(bar.exists()).toBe(true)
    place(w, [0, 500, 1000])
    const scroller = w.find('[data-test="conversation-scroller"]')
    scroller.element.scrollTop = 0
    await scroller.trigger('scroll')
    expect(bar.text()).toContain('2 pedidos')
    expect(bar.text()).toContain('Início da conversa')
    const prev = w.find('[aria-label="Pedido anterior"]')
    const next = w.find('[aria-label="Próximo pedido"]')
    expect(prev.attributes('disabled')).toBeDefined()
    expect(next.attributes('disabled')).toBeUndefined()

    scroller.element.scrollTop = 520
    await scroller.trigger('scroll')
    expect(bar.text()).toContain('Pedido 1 de 2')
    expect(bar.text()).toContain('segundo pedido')

    const scroll = vi.fn()
    Element.prototype.scrollIntoView = scroll
    await next.trigger('click')
    const anchors = w.findAll('[data-turn-anchor]')
    expect(scroll).toHaveBeenCalledTimes(1)
    expect(scroll.mock.contexts[0]).toBe(anchors[2]!.element)
    expect(document.activeElement === anchors[2]!.element || anchors[2]!.attributes('tabindex') === '-1').toBe(true)

    scroller.element.scrollTop = 1200
    await scroller.trigger('scroll')
    expect(bar.text()).toContain('Pedido 2 de 2')
    expect(next.attributes('disabled')).toBeDefined()
    await prev.trigger('click')
    expect(scroll.mock.contexts[1]).toBe(anchors[1]!.element)
  })
})

describe('pedidos anteriores', () => {
  const at = Math.floor(new Date(2026, 5, 10, 9, 0).getTime() / 1000)
  const items = [
    { ...user('u1', 'primeiro'), at },
    { ...tool('r1', 'Read'), at: at + 5 }, { ...text('p1'), at: at + 9 }, { ...tool('b1', 'Bash'), at: at + 20 }, { ...text('a1'), at: at + 40 },
    { ...user('u2', 'segundo'), at: at + 86_400 }, { ...text('a2'), at: at + 86_410 },
  ]

  it('dobram: ficam a resposta e a pauta numa linha, e "Ver os passos" abre', async () => {
    const w = await mountWith({ state: 'idle', items })
    const first = w.findAll('[data-test="turn"]')[0]!
    expect(first.get('[data-test="turn-folded"]').attributes('hidden')).toBeDefined()
    expect(first.find('[data-test="turn-score-compact"]').exists()).toBe(true)
    expect(first.text()).toContain('texto a1')
    await first.get('[data-test="turn-fold"]').trigger('click')
    expect(first.find('[data-test="turn-folded"]').exists()).toBe(false)
    expect(first.find('[data-test="turn-score"]').exists()).toBe(true)
    expect(first.get('[data-test="turn-fold"]').attributes('aria-expanded')).toBe('true')
  })

  it('cada dia ganha uma data', async () => {
    const w = await mountWith({ state: 'idle', items })
    expect(w.findAll('time[datetime]')).toHaveLength(2)
  })

  it('"Copiar resposta" leva a última resposta do pedido', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } })
    const w = await mountWith({ state: 'idle', items })
    await w.findAll('[data-test="copy-answer"]')[0]!.trigger('click')
    await flushPromises()
    expect(writeText).toHaveBeenCalledWith('texto a1')
  })

  it('"Usar de novo" e, depois de um erro, "Usar o texto de novo" devolvem o texto ao campo', async () => {
    const w = await mountWith({ state: 'error', error: 'caiu', items })
    await w.findAll('[data-test="reuse-message"]')[0]!.trigger('click')
    await flushPromises()
    expect(w.get<HTMLTextAreaElement>('textarea').element.value).toBe('primeiro')
    await w.get('[data-test="reuse-failed"]').trigger('click')
    await flushPromises()
    expect(w.get<HTMLTextAreaElement>('textarea').element.value).toContain('segundo')
    expect(w.findAll('[data-test="turn-end-label"]').at(-1)!.text()).toBe('Parou com erro')
  })

  it.each(['automation_result', 'automation_run'])('um erro no turno aberto por %s não põe o texto da automação no campo', async (kind) => {
    const origin = { kind, runId: 'r1', automationId: 'a1', name: 'Ronda de erros', trigger: 'scheduled', scheduledFor: null, dispatchedAt: null }
    const w = await mountWith({ state: 'error', error: 'caiu', items: [user('u1', 'meu pedido'), { ...user('u2', 'texto da automação'), origin }] })
    expect(w.find('[data-test="session-error"]').exists()).toBe(true)
    expect(w.find('[data-test="reuse-failed"]').exists()).toBe(false)
  })
})
