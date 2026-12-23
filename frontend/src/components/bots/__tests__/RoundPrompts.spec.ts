import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import { createAppRouter } from '../../../router'
import { useSessionsStore } from '../../../stores/sessions'
import { jsonResponse, makeEvent, makeSession, routeFetch } from '../../../test/factories'
import type { BotRoundPrompts } from '../../../types/api'

const fake = vi.hoisted(() => ({
  on: new Map<string, Set<(e: unknown) => void>>(),
  open: new Set<() => void>(),
}))
vi.mock('../../../api/socket', () => ({
  useEventSocket: () => ({
    on: (type: string, handler: (e: unknown) => void) => {
      const set = fake.on.get(type) ?? new Set()
      fake.on.set(type, set.add(handler))
      return () => set.delete(handler)
    },
    onOpen: (handler: () => void) => { fake.open.add(handler); return () => fake.open.delete(handler) },
  }),
}))

import RoundPrompts from '../RoundPrompts.vue'

enableAutoUnmount(afterEach)

const READ = 'GET /api/bots/b1/round-prompts'
const DECIDE = (session: string, prompt: string) => `POST /api/sessions/${session}/prompts/${prompt}`
const COALESCE_MS = 200

const prompt = (id: string, command = 'ls') => ({ kind: 'tool' as const, prompt_id: id, tool_name: 'Bash', input: { command }, can_always: false })
const round = (sessionId: string, ids: string[], title = `Ronda de erros ${sessionId}`): BotRoundPrompts => ({
  sessionId, title, prompts: ids.map((id) => prompt(id, `echo ${id}`)),
})

let pinia: Pinia
/** What the server answers next; each read takes the value of the moment it was asked. */
let server: BotRoundPrompts[] = []
let reads = 0
let readsOfOther = 0
let decisions: Array<{ key: string; body: unknown }> = []
let decide: (session: string, id: string) => Response | Promise<Response>
let read: () => Response | Promise<Response>

function stubBackend() {
  const post = (session: string, id: string) => (init?: RequestInit) => {
    decisions.push({ key: `${session}/${id}`, body: JSON.parse(String(init?.body)) })
    return decide(session, id)
  }
  vi.stubGlobal('fetch', routeFetch({
    [READ]: () => { reads++; return read() },
    'GET /api/bots/b2/round-prompts': () => { readsOfOther++; return jsonResponse([]) },
    [DECIDE('run4', 'p1')]: post('run4', 'p1'),
    [DECIDE('run4', 'p2')]: post('run4', 'p2'),
    [DECIDE('run5', 'p3')]: post('run5', 'p3'),
  }))
}

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  fake.on.clear()
  fake.open.clear()
  server = []
  reads = 0
  readsOfOther = 0
  decisions = []
  read = () => jsonResponse(server)
  decide = () => jsonResponse({ prompt_id: 'x', decision: 'allow_once' })
  stubBackend()
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

async function mountRounds(botId = 'b1') {
  const router = createAppRouter(createMemoryHistory())
  await router.push('/')
  const w = mount(RoundPrompts, { props: { botId }, attachTo: document.body, global: { plugins: [pinia, router] } })
  await flushPromises()
  return w
}
const emit = (type: string, sessionId: string) => fake.on.get(type)?.forEach((h) => h(makeEvent(type, {}, 1, sessionId)))
const settle = async () => { await vi.advanceTimersByTimeAsync(COALESCE_MS); await flushPromises() }
const cards = (w: Awaited<ReturnType<typeof mountRounds>>) => w.findAll('[data-test="permission-card"]')

const ofBot = { id: 'b1', name: 'Ana', mascot: 'A1', color: '#b3dbf4', home: false }
function holdSession(fields: Parameters<typeof makeSession>[0]) {
  const session = makeSession({ bot: ofBot, automation_run: { automation_id: 'a1', run_id: 'r1', run_number: 4 }, ...fields })
  useSessionsStore(pinia).botSessions[session.session_id] = session
}

describe('RoundPrompts', () => {
  it('sem pedidos não ocupa espaço', async () => {
    const w = await mountRounds()
    expect(w.find('[data-test="round-prompts"]').exists()).toBe(false)
    expect(w.text()).toBe('')
    expect(w.emitted('count')!.at(-1)).toEqual([0])
  })

  it('diz de qual ronda veio e mostra o cartão de permissão, com o link para a conversa dela', async () => {
    server = [round('run4', ['p1'], 'Ronda de erros run 4'), round('run5', ['p3'], 'Outra ronda')]
    const w = await mountRounds()
    const blocks = w.findAll('[data-test="round-prompt"]')
    expect(blocks).toHaveLength(2)
    expect(blocks[0]!.get('[data-test="round-title"]').text()).toBe('Ronda de erros run 4')
    expect(blocks[0]!.text()).toContain('Da execução')
    expect(blocks[0]!.get('[data-test="round-title"]').attributes('href')).toBe('/bots/b1?chat=run4')
    expect(blocks[0]!.text()).toContain('echo p1')
    expect(blocks[1]!.text()).toContain('echo p3')
    expect(w.emitted('count')!.at(-1)).toEqual([2])
  })

  it('responde na conversa da ronda, o cartão some e a lista é relida', async () => {
    server = [round('run4', ['p1'])]
    const w = await mountRounds()
    decide = () => { server = []; return jsonResponse({}) }
    await w.get('[data-test="allow-once"]').trigger('click')
    await flushPromises()
    expect(decisions).toEqual([{ key: 'run4/p1', body: { decision: 'allow_once' } }])
    expect(cards(w)).toHaveLength(0)
    expect(reads).toBe(2)
    expect(w.find('[data-test="round-prompts"]').exists()).toBe(false)
  })

  it('Negar manda a recusa ao pedido certo entre vários', async () => {
    server = [round('run4', ['p1', 'p2']), round('run5', ['p3'])]
    const w = await mountRounds()
    decide = () => { server = [round('run4', ['p1']), round('run5', ['p3'])]; return jsonResponse({}) }
    await cards(w)[1]!.get('[data-test="deny"]').trigger('click')
    await flushPromises()
    expect(decisions).toEqual([{ key: 'run4/p2', body: { decision: 'deny' } }])
    expect(cards(w)).toHaveLength(2)
  })

  it('já respondido em outro lugar: diz "Já respondido" e o cartão some', async () => {
    vi.useFakeTimers()
    server = [round('run4', ['p1'])]
    const w = await mountRounds()
    decide = () => { server = []; return jsonResponse({ detail: 'Pedido não encontrado.' }, 409) }
    // The live region is there before it has anything to say: a screen reader only hears what changes inside it.
    const region = w.get('[data-test="round-prompts-notice"]')
    expect(region.attributes('role')).toBe('status')
    expect(region.text()).toBe('')
    await w.get('[data-test="allow-once"]').trigger('click')
    await flushPromises()
    expect(cards(w)).toHaveLength(0)
    expect(w.get('[data-test="round-prompts-notice"]').element).toBe(region.element)
    expect(region.text()).toBe('Já respondido')
    await vi.advanceTimersByTimeAsync(5000)
    expect(w.find('[data-test="round-prompts"]').exists()).toBe(false)
    expect(region.text()).toBe('')
  })

  it('uma leitura anterior à resposta não traz o cartão de volta', async () => {
    vi.useFakeTimers()
    server = [round('run4', ['p1'])]
    const w = await mountRounds()
    // A reread goes out while the request is still open, and only answers after the person did.
    let late!: (r: Response) => void
    read = () => new Promise<Response>((resolve) => { late = resolve })
    emit('prompt.request', 'run4')
    await settle()
    read = () => jsonResponse([])
    await w.get('[data-test="allow-once"]').trigger('click')
    await flushPromises()
    late(jsonResponse([round('run4', ['p1'])]))
    await flushPromises()
    expect(cards(w)).toHaveLength(0)
  })

  it('relê quando chega ou é respondido um pedido de uma ronda, juntando os eventos próximos', async () => {
    vi.useFakeTimers()
    holdSession({ session_id: 'run4' })
    await mountRounds()
    expect(reads).toBe(1)
    emit('prompt.request', 'run4')
    emit('prompt.request', 'run4')
    emit('prompt.resolved', 'run4')
    await settle()
    expect(reads).toBe(2)
    // A conversation no list knows yet may be a round just opened.
    emit('prompt.request', 'nova')
    await settle()
    expect(reads).toBe(3)
  })

  it('não relê pelos pedidos da principal, de outro bot ou de uma conversa sem bot', async () => {
    vi.useFakeTimers()
    holdSession({ session_id: 'home1', bot: { ...ofBot, home: true }, automation_run: null })
    holdSession({ session_id: 'other', bot: { ...ofBot, id: 'b2' } })
    holdSession({ session_id: 'plain', bot: null, automation_run: null })
    await mountRounds()
    for (const id of ['home1', 'other', 'plain']) emit('prompt.request', id)
    await settle()
    expect(reads).toBe(1)
  })

  // The history of an automation keeps the last runs only: an older round loses `automation_run` in the lists, not its requests.
  it('relê pelo pedido de uma ronda cuja execução saiu do histórico', async () => {
    vi.useFakeTimers()
    holdSession({ session_id: 'run4', automation_run: null })
    await mountRounds()
    emit('prompt.request', 'run4')
    await settle()
    expect(reads).toBe(2)
  })

  it('relê quando o pedido pendente de uma ronda muda no resumo, mesmo sem o tipo mudar', async () => {
    vi.useFakeTimers()
    const pending = (id: string) => ({ prompt_id: id, tool_name: 'Bash', summary: 'ls', can_allow_always: false })
    holdSession({ session_id: 'run4', pending_kind: 'tool', pending_permission: pending('p1') })
    await mountRounds()
    holdSession({ session_id: 'run4', pending_kind: 'tool', pending_permission: pending('p2') })
    await settle()
    expect(reads).toBe(2)
    // The process of the round went away: the summary drops the request without a `prompt.resolved`.
    holdSession({ session_id: 'run4', pending_kind: null, pending_permission: null })
    await settle()
    expect(reads).toBe(3)
  })

  it('relê quando o socket volta', async () => {
    vi.useFakeTimers()
    const w = await mountRounds()
    server = [round('run4', ['p1'])]
    fake.open.forEach((h) => h())
    await settle()
    expect(cards(w)).toHaveLength(1)
  })

  it('fica com a leitura mais nova quando as respostas chegam fora de ordem', async () => {
    vi.useFakeTimers()
    const waiting: Array<(r: Response) => void> = []
    read = () => new Promise<Response>((resolve) => { waiting.push(resolve) })
    const w = await mountRounds()
    fake.open.forEach((h) => h())
    await settle()
    waiting[1]!(jsonResponse([round('run4', ['p2'])]))
    await flushPromises()
    waiting[0]!(jsonResponse([round('run4', ['p1'])]))
    await flushPromises()
    expect(w.text()).toContain('echo p2')
    expect(w.text()).not.toContain('echo p1')
  })

  it('ao trocar de bot, descarta o que ainda chega do anterior', async () => {
    let late!: (r: Response) => void
    read = () => new Promise<Response>((resolve) => { late = resolve })
    const w = await mountRounds()
    await w.setProps({ botId: 'b2' })
    await flushPromises()
    late(jsonResponse([round('run4', ['p1'])]))
    await flushPromises()
    expect(w.find('[data-test="round-prompts"]').exists()).toBe(false)
  })

  it('uma falha ao reler mantém o que já estava na tela', async () => {
    vi.useFakeTimers()
    server = [round('run4', ['p1'])]
    const w = await mountRounds()
    read = () => jsonResponse({ detail: 'x' }, 500)
    fake.open.forEach((h) => h())
    await settle()
    expect(cards(w)).toHaveLength(1)
  })

  const failing = () => jsonResponse({ detail: 'x' }, 500)
  const wait = async (ms: number) => { await vi.advanceTimersByTimeAsync(ms); await flushPromises() }

  it('uma leitura que falha é tentada de novo depois de alguns segundos', async () => {
    vi.useFakeTimers()
    server = [round('run4', ['p1'])]
    read = failing
    const w = await mountRounds()
    expect(reads).toBe(1)
    read = () => jsonResponse(server)
    await wait(1000)
    expect(reads).toBe(1)
    await wait(2500)
    expect(reads).toBe(2)
    expect(cards(w)).toHaveLength(1)
    await wait(60_000)
    expect(reads).toBe(2)
  })

  it('desiste depois de três novas tentativas, e um aviso do socket começa outra contagem', async () => {
    vi.useFakeTimers()
    read = failing
    await mountRounds()
    await wait(60_000)
    expect(reads).toBe(4)
    fake.open.forEach((h) => h())
    await wait(60_000)
    expect(reads).toBe(8)
  })

  it('não tenta de novo um bot que não existe mais', async () => {
    vi.useFakeTimers()
    read = () => jsonResponse({ detail: 'x' }, 404)
    await mountRounds()
    await wait(60_000)
    expect(reads).toBe(1)
  })

  it('sair da tela ou trocar de bot cancela a nova tentativa', async () => {
    vi.useFakeTimers()
    read = failing
    const gone = await mountRounds()
    gone.unmount()
    await wait(60_000)
    expect(reads).toBe(1)

    const w = await mountRounds()
    await w.setProps({ botId: 'b2' })
    await wait(60_000)
    expect(reads).toBe(2)
    expect(readsOfOther).toBe(1)
  })

  it('só o pedido que chega depois entra com movimento', async () => {
    vi.useFakeTimers()
    server = [round('run4', ['p1'])]
    const w = await mountRounds()
    expect(cards(w)[0]!.classes()).not.toContain('animate-decision')
    server = [round('run4', ['p1', 'p2'])]
    emit('prompt.request', 'run4')
    await settle()
    expect(cards(w)[0]!.classes()).not.toContain('animate-decision')
    expect(cards(w)[1]!.classes()).toContain('animate-decision')
  })

  it('deixa de ouvir ao sair da tela', async () => {
    const w = await mountRounds()
    w.unmount()
    expect([...fake.on.values()].reduce((sum, set) => sum + set.size, 0)).toBe(0)
    expect(fake.open.size).toBe(0)
  })
})
