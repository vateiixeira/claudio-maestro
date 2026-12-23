import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { computed } from 'vue'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import { createAppRouter } from '../../../router'
import { jsonResponse, makeBot, makeBotChat, makeProject, makeSession, makeSnapshot, routeFetch } from '../../../test/factories'
import { clockNow } from '../../../minuteClock'
import { senderLabel } from '../../../orchestration/mail'
import { SESSION_ID_KEY } from '../../../stores/changesPanel'
import { useBotsStore } from '../../../stores/bots'
import { useProjectsStore } from '../../../stores/projects'
import { useSessionsStore } from '../../../stores/sessions'
import type { NoticeItem, OriginMessage, TextItem, UserItem } from '../../../types/conversation'
import type { WsEvent } from '../../../types/events'

const fake = vi.hoisted(() => ({
  session: new Map<string, (e: unknown) => void>(),
}))
vi.mock('../../../api/socket', () => ({
  useEventSocket: () => ({
    onSession: (id: string, h: (e: unknown) => void) => { fake.session.set(id, h); return () => fake.session.delete(id) },
    on: () => () => {},
    onReconnect: () => () => {},
    onOpen: () => () => {},
  }),
}))

import AgentMailRow from '../../orchestration/AgentMailRow.vue'
import ConversationThread from '../ConversationThread.vue'
import MessageComposer from '../MessageComposer.vue'
import NoticeBlock from '../NoticeBlock.vue'
import TextBlock from '../TextBlock.vue'
import UserMessage from '../UserMessage.vue'

enableAutoUnmount(afterEach)
let pinia: Pinia

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  fake.session.clear()
  const projects = useProjectsStore(pinia)
  projects.projects = [makeProject({ id: 1, name: 'loja-online' })]
  projects.loaded = true
})
afterEach(() => {
  vi.unstubAllGlobals()
})

const user = (extra: Partial<UserItem> = {}): UserItem => ({ type: 'user', id: 'u1', text: 'Oi', ...extra })
const notice = (extra: Partial<NoticeItem> = {}): NoticeItem => ({ type: 'notice', id: 'n1', level: 'info', text: 'aviso', ...extra })
const reply = (extra: Partial<TextItem> = {}): TextItem => ({ type: 'text', id: 't1', text: 'Resposta', streaming: false, parent_tool_use_id: null, ...extra })
const mountUser = (item: UserItem, props: Record<string, unknown> = {}) => mount(UserMessage, { props: { item, ...props }, global: { plugins: [pinia] } })

describe('kickoff', () => {
  it('não desenha a bolha: só a linha "Bot criado" no primeiro kickoff', () => {
    const w = mountUser(user({ text: 'Maestro: você acabou de ser criado.', kickoff: true }))
    expect(w.find('[data-test="user-message-card"]').exists()).toBe(false)
    expect(w.get('[data-test="kickoff-line"]').text()).toBe('Bot criado')
  })

  it('nos kickoffs seguintes a linha diz o nome do bot', () => {
    const w = mountUser(user({ kickoff: true }), { kickoffAgain: true, botName: 'Ana' })
    expect(w.get('[data-test="kickoff-line"]').text()).toBe('Ana começou a configuração de novo')
    expect(w.find('[data-test="user-message-card"]').exists()).toBe(false)
  })
})

describe('contexto da mensagem (alma e memória)', () => {
  it('mensagem só com notas desenha só as linhas de contexto', () => {
    const w = mountUser(user({ text: '', bot_notes: ['soul', 'memory'] }))
    const lines = w.findAll('[data-test="bot-context-line"]')
    expect(lines.map((line) => line.text())).toEqual(['Alma atualizada aplicada', 'Memória editada fora desta conversa'])
    expect(w.find('[data-test="user-message-card"]').exists()).toBe(false)
  })

  it('com texto, as linhas ficam acima da bolha', () => {
    const w = mountUser(user({ text: 'Oi, tudo bem?', bot_notes: ['memory'] }))
    const html = w.html()
    expect(w.get('[data-test="bot-context-line"]').text()).toBe('Memória editada fora desta conversa')
    expect(w.get('[data-test="user-message"]').text()).toBe('Oi, tudo bem?')
    expect(html.indexOf('bot-context-line')).toBeLessThan(html.indexOf('user-message-card'))
  })

  it('uma nota de tipo desconhecido não desenha nada', () => {
    expect(mountUser(user({ bot_notes: ['coisa'] })).find('[data-test="bot-context-line"]').exists()).toBe(false)
  })

  it('só notas desconhecidas e sem texto não desenha nada', () => {
    const w = mountUser(user({ text: '', bot_notes: ['coisa'] }))
    expect(w.find('[data-test="bot-context-lines"]').exists()).toBe(false)
    expect(w.find('[data-test="user-message-card"]').exists()).toBe(false)
  })

  it('mensagem comum não ganha linha de contexto', () => {
    expect(mountUser(user()).find('[data-test="bot-context-line"]').exists()).toBe(false)
  })
})

describe('mensagem na fila', () => {
  it('a bolha leva o selo "Na fila" e fica só no contorno, sem o fundo de enviada', () => {
    const w = mountUser(user({ pending: true }))
    expect(w.get('[data-test="queued-label"]').text()).toBe('Na fila')
    expect(w.get('[data-test="user-message-card"]').classes()).toEqual(expect.arrayContaining(['border-dashed']))
    expect(w.get('[data-test="user-message-card"]').classes()).not.toContain('bg-own')
  })

  it('mensagem enviada não leva o selo', () => {
    const w = mountUser(user())
    expect(w.find('[data-test="queued-label"]').exists()).toBe(false)
    expect(w.get('[data-test="user-message-card"]').classes()).toContain('bg-own')
  })
})

describe('cartão "Memória atualizada"', () => {
  const memory = { added: ['Gosta de café', 'Mora em Recife'], removed: ['Usa Windows'], files: ['MEMORY.md', 'memory/viagens.md'] }

  it('recolhido mostra o título e o resumo (três categorias viram o total)', () => {
    const w = mount(NoticeBlock, { props: { item: notice({ text: '2 adicionadas', memory }) } })
    const card = w.get('[data-test="memory-card"]')
    expect(card.get('[data-test="memory-card-toggle"]').text()).toBe('Memória atualizada, 4 alterações')
    expect(card.find('[data-test="memory-card-body"]').exists()).toBe(false)
  })

  it('com até duas categorias junta os resumos por vírgula', () => {
    const w = mount(NoticeBlock, { props: { item: notice({ memory: { added: ['a', 'b'], removed: ['c'], files: ['MEMORY.md'] } }) } })
    expect(w.get('[data-test="memory-card-toggle"]').text()).toBe('Memória atualizada, 2 adicionados, 1 removido')
  })

  it('usa o singular com uma só linha e uma só nota', () => {
    const w = mount(NoticeBlock, { props: { item: notice({ memory: { added: ['a'], removed: [], files: ['MEMORY.md', 'memory/x.md'] } }) } })
    expect(w.get('[data-test="memory-card-toggle"]').text()).toBe('Memória atualizada, 1 adicionado, 1 nota alterada')
  })

  it('só o índice alterado vira uma alteração', () => {
    const w = mount(NoticeBlock, { props: { item: notice({ memory: { added: [], removed: [], files: ['MEMORY.md'] } }) } })
    expect(w.get('[data-test="memory-card-toggle"]').text()).toBe('Memória atualizada, 1 alteração')
  })

  it('aberto lista os fatos adicionados, os removidos e os arquivos', async () => {
    const w = mount(NoticeBlock, { props: { item: notice({ memory }) } })
    const toggle = w.get('[data-test="memory-card-toggle"]')
    expect(toggle.attributes('aria-expanded')).toBe('false')
    await toggle.trigger('click')
    expect(toggle.attributes('aria-expanded')).toBe('true')
    const body = w.get('[data-test="memory-card-body"]')
    expect(body.get('[data-test="memory-card-added"]').text()).toContain('Adicionado')
    expect(body.get('[data-test="memory-card-added"]').text()).toContain('Gosta de café')
    expect(body.get('[data-test="memory-card-added"]').text()).toContain('Mora em Recife')
    expect(body.get('[data-test="memory-card-removed"]').text()).toContain('Removido')
    expect(body.get('[data-test="memory-card-removed"]').text()).toContain('Usa Windows')
    expect(body.get('[data-test="memory-card-files"]').text()).toContain('Nota alterada')
    expect(body.get('[data-test="memory-card-files"]').text()).toContain('memory/viagens.md')
  })

  it('sem nada a resumir não deixa o ponto solto', () => {
    const w = mount(NoticeBlock, { props: { item: notice({ memory: { added: [], removed: [], files: [] } }) } })
    expect(w.get('[data-test="memory-card-toggle"]').text()).toBe('Memória atualizada')
  })

  it('só o texto do fato removido é riscado, não o sinal', async () => {
    const w = mount(NoticeBlock, { props: { item: notice({ memory: { added: [], removed: ['Usa Windows'], files: ['MEMORY.md'] } }) } })
    await w.get('[data-test="memory-card-toggle"]').trigger('click')
    const line = w.get('[data-test="memory-card-removed"] li')
    expect(line.classes()).not.toContain('line-through')
    expect(line.get('.line-through').text()).toBe('Usa Windows')
  })

  it('o aviso sem memória continua sendo só o texto', () => {
    const w = mount(NoticeBlock, { props: { item: notice({ text: 'Falha ao ler' }) } })
    expect(w.find('[data-test="memory-card"]').exists()).toBe(false)
    expect(w.text()).toBe('Falha ao ler')
  })
})

describe('nota de item', () => {
  const item_note = {
    actor: 'owner' as const,
    words: 'marcou #12 como feito',
    items: [{ uid: 'i12', number: 12, title: 'Revisar o contrato' }],
  }

  it('desenha o texto com um chip #N por item, sem link', () => {
    const w = mount(NoticeBlock, { props: { item: notice({ text: 'Você marcou #12 como feito', item_note }) } })
    const line = w.get('[data-test="item-note"]')
    expect(line.text()).toBe('Você marcou #12 como feito')
    const chips = line.findAll('[data-test="item-chip"]')
    expect(chips).toHaveLength(1)
    expect(chips[0]!.text()).toBe('#12')
    expect(chips[0]!.element.tagName).not.toBe('A')
    expect(chips[0]!.attributes('title')).toBe('Revisar o contrato')
  })

  it('um chip por item, na ordem em que aparecem', () => {
    const w = mount(NoticeBlock, {
      props: {
        item: notice({
          text: 'Adicionou #3, #4',
          item_note: { actor: 'bot', words: 'Adicionou #3, #4', items: [{ uid: 'a', number: 3, title: 'A' }, { uid: 'b', number: 4, title: 'B' }] },
        }),
      },
    })
    expect(w.findAll('[data-test="item-chip"]').map((chip) => chip.text())).toEqual(['#3', '#4'])
  })
})

describe('nota de item: números parecidos', () => {
  it('"#1" não casa dentro de "#12"', () => {
    const w = mount(NoticeBlock, {
      props: { item: notice({ text: 'Moveu #12 e #1', item_note: { actor: 'bot', words: '', items: [{ uid: 'a', number: 1, title: 'Um' }] } }) },
    })
    const chips = w.findAll('[data-test="item-chip"]')
    expect(chips.map((chip) => chip.text())).toEqual(['#1'])
    expect(w.get('[data-test="item-note"]').text()).toBe('Moveu #12 e #1')
    expect(w.get('[data-test="item-note"]').element.textContent).toMatch(/Moveu #12 e #1$/)
  })
})

describe('"Nada a relatar"', () => {
  const mountReply = (item: TextItem) => mount(TextBlock, { props: { item }, global: { plugins: [pinia] } })

  it('resposta quieta sem texto mostra a linha neutra', () => {
    const w = mountReply(reply({ text: '', quiet: true }))
    const line = w.get('[data-test="nothing-to-report"]')
    expect(line.text()).toBe('Nada a relatar')
    expect(line.classes()).toContain('text-fg-subtle')
  })

  it('resposta quieta com texto mostra o texto normal', () => {
    const w = mountReply(reply({ text: 'Só um aviso', quiet: true }))
    expect(w.find('[data-test="nothing-to-report"]').exists()).toBe(false)
    expect(w.text()).toContain('Só um aviso')
  })

  it('resposta comum vazia não ganha a linha', () => {
    expect(mountReply(reply({ text: '' })).find('[data-test="nothing-to-report"]').exists()).toBe(false)
  })
})

describe('cartão de pedido entre bots', () => {
  const ana = { id: 'b1', name: 'Ana', mascot: 'A1', color: '#b3dbf4' }
  const beto = { id: 'b2', name: 'Beto', mascot: 'B1', color: '#c9b8e8' }
  const message = (extra: Partial<OriginMessage> = {}): OriginMessage => ({
    id: 'm1', from: 'bot:b1', type: 'question', priority: 'normal', subject: 'Preciso do relatório', first_line: 'Pode mandar?',
    bot_request: { verb: 'asked', fromBot: ana, toBot: beto, state: 'open', reason: null },
    ...extra,
  })
  const card = (m: OriginMessage): UserItem => ({ type: 'user', id: 'u1', text: 'corpo', origin: { kind: 'orchestration', pointer: false, messages: [m] } })
  const mountCard = (m: OriginMessage, sessionId = 's1') =>
    mount(AgentMailRow, { props: { item: card(m) }, global: { plugins: [pinia], provide: { [SESSION_ID_KEY as symbol]: computed(() => sessionId) } } })

  it('mostra o mascote do outro bot, o verbo e o nome dele', () => {
    const w = mountCard(message())
    const request = w.get('[data-test="bot-request"]')
    expect(request.get('[data-test="bot-avatar"] img').attributes('src')).toMatch(/B1\.svg/)
    expect(request.get('[data-test="bot-request-verb"]').text()).toBe('Perguntou a')
    expect(request.get('[data-test="bot-request-name"]').text()).toBe('Beto')
  })

  it.each([
    ['handed_to', 'Entregou a'],
    ['not_sent_to', 'Não enviado a'],
  ] as const)('o verbo %s é "%s"', (verb, text) => {
    const w = mountCard(message({ bot_request: { verb, fromBot: ana, toBot: beto, state: 'open', reason: null } }))
    expect(w.get('[data-test="bot-request-verb"]').text()).toBe(text)
  })

  it('o remetente é o nome do bot, nunca o endereço cru', () => {
    const w = mountCard(message())
    expect(w.get('[data-test="agent-mail-sender"]').text()).toBe('Ana')
    expect(w.text()).not.toContain('bot:b1')
  })

  it('no chat do bot que recebe, mostra "Mensagem de" e o mascote de quem pediu', () => {
    useSessionsStore(pinia).byProject = { 90: [makeSession({ session_id: 's2', project_id: 90, bot: { id: 'b2', name: 'Beto', mascot: 'B1', color: '#c9b8e8', home: true } })] }
    const w = mountCard(message(), 's2')
    expect(w.get('[data-test="bot-request-verb"]').text()).toBe('Mensagem de')
    expect(w.get('[data-test="bot-request-name"]').text()).toBe('Ana')
    expect(w.get('[data-test="bot-request"] [data-test="bot-avatar"] img').attributes('src')).toMatch(/A1\.svg/)
  })

  it('pedido descartado porque o bot está pausado diz o motivo', () => {
    const w = mountCard(message({ bot_request: { verb: 'asked', fromBot: ana, toBot: beto, state: 'dropped', reason: 'paused' } }))
    const reason = w.get('[data-test="bot-request-reason"]')
    expect(reason.text()).toBe('Beto está pausado.')
    expect(w.get('[data-test="bot-request"]').attributes('data-state')).toBe('dropped')
  })

  it('pedido recusado com os bots desligados diz o motivo', () => {
    const w = mountCard(message({ bot_request: { verb: 'handed_to', fromBot: ana, toBot: beto, state: 'dropped', reason: 'bots_off' } }))
    expect(w.get('[data-test="bot-request-reason"]').text()).toBe('Os bots estão desligados.')
  })

  it('pedido que falhou por outro motivo diz que o bot não conseguiu receber', () => {
    const w = mountCard(message({ bot_request: { verb: 'asked', fromBot: ana, toBot: beto, state: 'failed', reason: 'deleted' } }))
    expect(w.get('[data-test="bot-request-reason"]').text()).toBe('Beto não conseguiu receber.')
  })

  it('pedido em andamento não tem motivo', () => {
    expect(mountCard(message()).find('[data-test="bot-request-reason"]').exists()).toBe(false)
  })

  it('sem o bot de destino o cartão continua, com o verbo e o motivo', () => {
    const w = mountCard(message({ bot_request: { verb: 'not_sent_to', fromBot: ana, toBot: null, state: 'dropped', reason: 'bots_off' } }))
    expect(w.get('[data-test="bot-request-verb"]').text()).toBe('Não enviado a')
    expect(w.find('[data-test="bot-request-name"]').exists()).toBe(false)
    expect(w.find('[data-test="bot-request"] [data-test="bot-avatar"]').exists()).toBe(false)
    expect(w.get('[data-test="bot-request-reason"]').text()).toBe('Os bots estão desligados.')
  })

  it('bot apagado: fica só o nome, sem mascote', () => {
    const gone = { id: null, name: 'Beto', mascot: null, color: null }
    const w = mountCard(message({ bot_request: { verb: 'asked', fromBot: ana, toBot: gone, state: 'dropped', reason: 'deleted' } }))
    expect(w.get('[data-test="bot-request-name"]').text()).toBe('Beto')
    expect(w.find('[data-test="bot-request"] [data-test="bot-avatar"]').exists()).toBe(false)
  })

  it('remetente apagado ou ausente não quebra', () => {
    const w = mountCard(message({ from: 'bot:b9', bot_request: { verb: 'asked', fromBot: null, toBot: beto, state: 'open', reason: null } }))
    expect(w.get('[data-test="agent-mail-sender"]').text()).toBe('Bot')
  })

  it('correio de orquestração comum não ganha o cartão de pedido', () => {
    const w = mountCard(message({ from: 'run:r1', bot_request: null }))
    expect(w.find('[data-test="bot-request"]').exists()).toBe(false)
    expect(w.get('[data-test="agent-mail-sender"]').text()).toBe('Quem coordena')
  })
})

describe('senderLabel', () => {
  const none = () => undefined
  it('mostra o nome do bot, nunca o endereço cru', () => {
    expect(senderLabel('bot:b1', none, (ref) => (ref === 'b1' ? 'Ana' : undefined))).toBe('Ana')
    expect(senderLabel('maestro:b1', none, (ref) => (ref === 'b1' ? 'Ana' : undefined))).toBe('Ana')
    expect(senderLabel('bot:b9', none)).toBe('Bot')
    expect(senderLabel('maestro:items', none)).toBe('Maestro')
  })

  it('os outros endereços seguem como antes', () => {
    expect(senderLabel('run:r1', none)).toBe('Quem coordena')
    expect(senderLabel('dispatch:d1', (id) => (id === 'd1' ? 'Migrar' : undefined))).toBe('Migrar')
    expect(senderLabel('algo:x', none)).toBe('algo:x')
  })
})

// --- Thread of a bot ----------------------------------------------------------------------------------

const botSession = (extra: Partial<NonNullable<ReturnType<typeof makeSession>['bot']>> = {}) =>
  makeSession({ session_id: 's1', project_id: 90, bot: { id: 'b1', name: 'Ana', mascot: 'A1', color: '#b3dbf4', home: true, ...extra } })

async function mountThread(items: unknown[], opts: { bot?: ReturnType<typeof botSession> | null; botRow?: Parameters<typeof makeBot>[0]; state?: 'idle' | 'running' } = {}) {
  vi.stubGlobal('fetch', routeFetch({
    'GET /api/sessions/s1': () => jsonResponse(makeSnapshot({ state: opts.state ?? 'idle', seq: 1, items: items as never })),
  }))
  const sessions = useSessionsStore(pinia)
  if (opts.bot !== null) sessions.botSessions = { s1: opts.bot ?? botSession() }
  else sessions.byProject = { 1: [makeSession({ session_id: 's1' })] }
  if (opts.botRow) useBotsStore(pinia).bots = [makeBot(opts.botRow)]
  const router = createAppRouter(createMemoryHistory())
  await router.push('/sessions/s1')
  const w = mount(ConversationThread, { props: { id: 's1', visible: true }, global: { plugins: [pinia, router] } })
  await flushPromises()
  return w
}

describe('marcas de data', () => {
  const NOW = new Date(2026, 11, 23, 10)
  const at = (day: number, hour = 9) => new Date(2026, 11, day, hour).getTime() / 1000
  const items = [
    user({ id: 'u1', at: at(21) }), reply({ id: 'r1', at: at(21, 10) }), notice({ id: 'n1', at: at(22, 3) }), user({ id: 'u2', at: at(23) }),
  ]
  const labels = (w: Awaited<ReturnType<typeof mountThread>>) => w.findAll('[data-test="day-mark"]').map((mark) => mark.text())
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'], now: NOW })
    clockNow.value = NOW.getTime()
  })
  afterEach(() => { vi.useRealTimers() })

  it('o chat do bot mostra o dia de cada trecho, também no meio de um turno', async () => {
    const w = await mountThread(items, { botRow: {} })
    expect(labels(w)).toEqual(['Segunda-feira, 21 de dezembro', 'Ontem', 'Hoje'])
    const html = w.html()
    expect(html.indexOf('Ontem')).toBeGreaterThan(html.indexOf('Resposta'))
    expect(html.indexOf('Ontem')).toBeLessThan(html.indexOf('aviso'))
  })

  it('"Hoje" vira "Ontem" quando o dia passa com o chat aberto', async () => {
    const w = await mountThread(items, { botRow: {} })
    clockNow.value = new Date(2026, 11, 24, 0, 1).getTime()
    await flushPromises()
    expect(labels(w)).toEqual(['Segunda-feira, 21 de dezembro', 'Terça-feira, 22 de dezembro', 'Ontem'])
  })

  it('a conversa comum também diz os dias', async () => {
    expect(labels(await mountThread(items, { bot: null }))).toEqual(['Segunda-feira, 21 de dezembro', 'Ontem', 'Hoje'])
  })
})

describe('chat de um bot', () => {
  it('chat vazio mostra a tela vazia do bot, com a descrição da alma', async () => {
    const w = await mountThread([], { botRow: { description: 'Cuida das finanças da casa.' } })
    const empty = w.get('[data-test="bot-chat-empty"]')
    expect(empty.text()).toContain('Ana')
    expect(empty.text()).toContain('Cuida das finanças da casa.')
    expect(w.text()).not.toContain('Nenhuma mensagem ainda')
  })

  it('sem descrição usa o subtítulo padrão', async () => {
    const w = await mountThread([], { botRow: { description: null } })
    expect(w.get('[data-test="bot-chat-empty"]').text()).toContain('Pergunte qualquer coisa a Ana. Ele lembra do que importa de uma conversa para outra.')
  })

  it('conversa que não é de bot mantém a tela vazia de sempre', async () => {
    const w = await mountThread([], { bot: null })
    expect(w.find('[data-test="bot-chat-empty"]').exists()).toBe(false)
    expect(w.text()).toContain('O que vamos fazer?')
  })

  it('o primeiro kickoff é "Bot criado" e os seguintes dizem o nome do bot', async () => {
    const items = [
      user({ id: 'k1', text: 'Maestro: comece', kickoff: true }),
      reply({ id: 'r1', text: 'Oi!' }),
      user({ id: 'k2', text: 'Maestro: comece', kickoff: true }),
    ]
    const w = await mountThread(items, { botRow: {} })
    const lines = w.findAll('[data-test="kickoff-line"]').map((line) => line.text())
    expect(lines).toEqual(['Bot criado', 'Ana começou a configuração de novo'])
  })

  it('bot pausado desliga o compositor e mostra o aviso', async () => {
    const w = await mountThread([reply()], { botRow: { paused: true } })
    expect(w.get('[data-test="composer-paused"]').text()).toBe('Retome o bot para escrever.')
    expect(w.find('textarea').exists()).toBe(false)
  })

  it('sem a loja de bots lida, o estado pausado vem da sessão', async () => {
    const w = await mountThread([reply()], { bot: botSession({ paused: true }) })
    expect(w.find('[data-test="composer-paused"]').exists()).toBe(true)
  })

  it('um chat fechado, aberto pela lista de Conversas, fica só para leitura', async () => {
    const w0 = await mountThread([reply()], { botRow: { id: 'b1', paused: false } })
    expect(w0.find('textarea').exists()).toBe(true)
    useBotsStore(pinia).chats = { b1: [makeBotChat({ id: 'chat:s1', sessionId: 's1', home: false, closed: true })] }
    await flushPromises()
    expect(w0.get('[data-test="composer-closed"]').text()).toBe('Conversa encerrada. Ela não recebe mais mensagens.')
    expect(w0.find('textarea').exists()).toBe(false)
    expect(w0.text()).toContain('Resposta')
  })

  it('o "só leitura" vem de session.bot.closed, sem a lista de chats ter lido os fechados (link frio)', async () => {
    const w = await mountThread([reply()], { bot: botSession({ home: false, closed: true }), botRow: { id: 'b1' } })
    expect(useBotsStore(pinia).chats).toEqual({})
    expect(w.get('[data-test="composer-closed"]').text()).toBe('Conversa encerrada. Ela não recebe mais mensagens.')
    expect(w.find('textarea').exists()).toBe(false)
  })

  it('session.bot.closed falso mantém o compositor', async () => {
    const w = await mountThread([reply()], { bot: botSession({ closed: false }), botRow: { id: 'b1' } })
    expect(w.find('[data-test="composer-closed"]').exists()).toBe(false)
    expect(w.find('textarea').exists()).toBe(true)
  })

  it('o fechado vale mesmo que a lista de chats não o traga (ela oculta os fechados)', async () => {
    const w = await mountThread([reply()], { bot: botSession({ closed: true }), botRow: { id: 'b1' } })
    useBotsStore(pinia).chats = { b1: [] }
    await flushPromises()
    expect(w.find('[data-test="composer-closed"]').exists()).toBe(true)
  })

  it('com "Ativar bots" desligado o fechado do bot não aparece', async () => {
    const w = await mountThread([reply()], { bot: botSession({ closed: true }), botRow: { id: 'b1' } })
    const bots = useBotsStore(pinia)
    bots.settings = { ...bots.settings, enabled: false }
    await flushPromises()
    expect(w.find('[data-test="composer-closed"]').exists()).toBe(false)
    expect(w.find('textarea').exists()).toBe(true)
  })

  it('um chat aberto da lista mantém o compositor', async () => {
    const w = await mountThread([reply()], { botRow: { id: 'b1' } })
    useBotsStore(pinia).chats = { b1: [makeBotChat({ id: 'chat:s1', sessionId: 's1', home: false, closed: false })] }
    await flushPromises()
    expect(w.find('[data-test="composer-closed"]').exists()).toBe(false)
    expect(w.find('textarea').exists()).toBe(true)
  })

  it('com "Ativar bots" desligado a conversa é comum: nada do bot é desenhado', async () => {
    // Bot pausado, primeira execução e chat fechado: nenhuma das três marcas aparece.
    const w = await mountThread([reply()], { botRow: { id: 'b1', paused: true, first_run: true } })
    expect(w.find('[data-test="composer-paused"]').exists()).toBe(true)
    const bots = useBotsStore(pinia)
    bots.chats = { b1: [makeBotChat({ id: 'chat:s1', sessionId: 's1', home: false, closed: true })] }
    bots.settings = { ...bots.settings, enabled: false }
    await flushPromises()
    expect(w.find('[data-test="composer-paused"]').exists()).toBe(false)
    expect(w.find('[data-test="composer-closed"]').exists()).toBe(false)
    expect(w.find('[data-test="bot-first-screen"]').exists()).toBe(false)
    expect(w.find('textarea').exists()).toBe(true)
  })

  it('com "Ativar bots" desligado a conversa vazia mostra a tela vazia comum', async () => {
    const w = await mountThread([], { botRow: { description: 'Cuida das finanças.' } })
    expect(w.find('[data-test="bot-chat-empty"]').exists()).toBe(true)
    const bots = useBotsStore(pinia)
    bots.settings = { ...bots.settings, enabled: false }
    await flushPromises()
    expect(w.find('[data-test="bot-chat-empty"]').exists()).toBe(false)
    expect(w.text()).toContain('O que vamos fazer?')
  })

  it('bot ativo mantém o compositor', async () => {
    const w = await mountThread([reply()], { botRow: { paused: false } })
    expect(w.find('[data-test="composer-paused"]').exists()).toBe(false)
    expect(w.find('textarea').exists()).toBe(true)
  })

  it('a primeira tela aparece com first_run e some quando o bot responde', async () => {
    const w = await mountThread([user({ id: 'k1', kickoff: true })], { botRow: { first_run: true }, state: 'running' })
    expect(w.find('[data-test="bot-first-screen"]').exists()).toBe(true)
    fake.session.get('s1')!({ session_id: 's1', seq: 2, type: 'item.upsert', data: reply({ id: 'r1', text: 'Oi, sou a Ana.' }) } as WsEvent)
    await flushPromises()
    expect(w.find('[data-test="bot-first-screen"]').exists()).toBe(false)
    expect(w.text()).toContain('Oi, sou a Ana.')
  })

  it('sem first_run não há primeira tela', async () => {
    const w = await mountThread([user({ id: 'k1', kickoff: true })], { botRow: { first_run: false } })
    expect(w.find('[data-test="bot-first-screen"]').exists()).toBe(false)
  })
})

describe('compositor: envio recusado', () => {
  it.each([
    ['bot_paused', 'Este bot está pausado. Retome-o para enviar.'],
    ['bots_disabled', 'Os bots estão desligados em Preferências › Bots.'],
  ])('o 409 %s mostra a mensagem do backend e mantém o texto digitado', async (code, message) => {
    vi.stubGlobal('fetch', routeFetch({
      'POST /api/sessions/s1/messages': () => jsonResponse({ detail: { code, message } }, 409),
    }))
    const w = mount(MessageComposer, { props: { sessionId: 's1', state: 'idle' }, global: { plugins: [pinia] } })
    const area = w.get('textarea')
    await area.setValue('Minha pergunta')
    await area.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(w.get('[role="alert"]').text()).toBe(message)
    expect((w.get('textarea').element as HTMLTextAreaElement).value).toBe('Minha pergunta')
  })
})
