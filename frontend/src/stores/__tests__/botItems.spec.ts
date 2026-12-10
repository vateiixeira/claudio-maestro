import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { EventSocket, type SocketLike } from '../../api/socket'
import { bindRealtime } from '../realtime'
import { useBotItemsStore } from '../botItems'
import { useBotsStore } from '../bots'
import { jsonResponse, makeBot, makeBotItem, makeBotItemGroups, makeBotOverview, routeFetch } from '../../test/factories'
import type { BotItem, BotItemGroups } from '../../types/api'

const DAY = 86_400_000
// Wednesday 2026-12-09 12:00 local time; the fake clock starts here.
const NOW = new Date(2026, 11, 9, 12, 0, 0).getTime()

class FakeSocket implements SocketLike {
  onopen: ((ev: unknown) => void) | null = null
  onclose: ((ev: unknown) => void) | null = null
  onerror: ((ev: unknown) => void) | null = null
  onmessage: ((ev: { data: unknown }) => void) | null = null
  close() {}
}

function connect() {
  const sockets: FakeSocket[] = []
  const socket = new EventSocket({ url: 'ws://x/ws', createSocket: () => { const s = new FakeSocket(); sockets.push(s); return s }, initialDelay: 10 })
  bindRealtime(socket)
  socket.connect()
  sockets[0]!.onopen?.({})
  return (type: string, data: unknown) => sockets[0]!.onmessage?.({ data: JSON.stringify({ session_id: null, seq: 0, type, data }) })
}

let calls: string[] = []
let groupsBody: Record<string, BotItemGroups> = {}
let needsYouBody: BotItem[] = []
let overviewBody = [makeBotOverview({ botId: 'b1' })]
let openedCursor = 40
let bot = makeBot({ id: 'b1', items_stale: '7', items_seen: 10 })

function stubBackend() {
  calls = []
  const answer = (key: string, body: () => unknown) => () => { calls.push(key); return jsonResponse(body()) }
  vi.stubGlobal('fetch', routeFetch({
    'GET /api/bots': answer('bots', () => [bot]),
    'GET /api/bots/overview': answer('overview', () => overviewBody),
    'GET /api/bots/settings': answer('settings', () => ({ enabled: true, confirm_new_home: true })),
    'GET /api/bots/b1/items': answer('groups:b1', () => groupsBody.b1 ?? makeBotItemGroups()),
    'GET /api/bots/b2/items': answer('groups:b2', () => groupsBody.b2 ?? makeBotItemGroups()),
    'GET /api/bot-items/needs-you': answer('needs-you', () => needsYouBody),
    'POST /api/bots/b1/items/opened': answer('opened:b1', () => ({ cursor: openedCursor })),
  }))
}

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(NOW)
  setActivePinia(createPinia())
  groupsBody = {}
  needsYouBody = []
  overviewBody = [makeBotOverview({ botId: 'b1' })]
  openedCursor = 40
  bot = makeBot({ id: 'b1', items_stale: '7', items_seen: 10 })
  stubBackend()
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

const item = (uid: string, over: Partial<BotItem> = {}) => makeBotItem({ uid, number: Number(uid.replace(/\D/g, '')) || 1, ...over })
const chatA = { id: 'chat:a', kind: 'chat' as const, title: 'A' }
const chatB = { id: 'chat:b', kind: 'chat' as const, title: 'B' }

describe('leitura dos grupos', () => {
  it('load guarda os grupos e marca a leitura', async () => {
    groupsBody.b1 = makeBotItemGroups({ working: [item('i1')] })
    const store = useBotItemsStore()
    const reading = store.load('b1')
    expect(store.loading.b1).toBe(true)
    await reading
    expect(store.loading.b1).toBe(false)
    expect(store.failed.b1).toBe(false)
    expect(store.groups.b1?.working.items.map((i) => i.uid)).toEqual(['i1'])
  })

  it('reload junta as chamadas de 250 ms numa leitura só', async () => {
    const store = useBotItemsStore()
    for (let i = 0; i < 4; i++) { void store.reload('b1'); await vi.advanceTimersByTimeAsync(40) }
    expect(calls).toEqual([])
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()
    expect(calls.filter((c) => c === 'groups:b1')).toHaveLength(1)
  })

  it('uma falha deixa os grupos de antes e marca failed, sem lançar', async () => {
    const store = useBotItemsStore()
    groupsBody.b1 = makeBotItemGroups({ working: [item('i1')] })
    await store.load('b1')
    vi.stubGlobal('fetch', routeFetch({ 'GET /api/bots/b1/items': () => jsonResponse({ detail: 'x' }, 500) }))
    await expect(store.load('b1')).resolves.toBeUndefined()
    expect(store.failed.b1).toBe(true)
    expect(store.loading.b1).toBe(false)
    expect(store.groups.b1?.working.items).toHaveLength(1)
  })

  it('bot_not_found apaga o que havia do bot, sem marcar falha', async () => {
    const store = useBotItemsStore()
    groupsBody.b1 = makeBotItemGroups({ working: [item('i1')] })
    await store.load('b1')
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/bots/b1/items': () => jsonResponse({ detail: { code: 'bot_not_found', message: 'Bot não encontrado.' } }, 404),
    }))
    await store.load('b1')
    expect(store.groups.b1).toBeUndefined()
    expect(store.failed.b1).toBeFalsy()
  })

  it('uma leitura lenta e velha não sobrescreve a mais nova', async () => {
    const store = useBotItemsStore()
    let release!: () => void
    const slow = new Promise<void>((resolve) => { release = resolve })
    let n = 0
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/bots/b1/items': async () => {
        n += 1
        if (n === 1) { await slow; return jsonResponse(makeBotItemGroups({ working: [item('old')] })) }
        return jsonResponse(makeBotItemGroups({ working: [item('new')] }))
      },
    }))
    const first = store.load('b1')
    await store.load('b1')
    release()
    await first
    expect(store.groups.b1?.working.items.map((i) => i.uid)).toEqual(['new'])
  })

  it('reloadNeedsYou lê os Needs you de todos os bots', async () => {
    needsYouBody = [item('i1', { status: 'needs_you' }), item('i2', { status: 'needs_you', owner: { botId: 'b2', name: 'Beto' } })]
    const store = useBotItemsStore()
    const reading = store.reloadNeedsYou()
    await vi.advanceTimersByTimeAsync(250)
    await reading
    expect(store.needsYouAll.map((i) => i.uid)).toEqual(['i1', 'i2'])
  })
})

describe('filtro', () => {
  const groups = () => makeBotItemGroups({
    needs_you: [item('n1', { status: 'needs_you', chat: chatA }), item('n2', { status: 'needs_you', chat: chatB })],
    working: [item('w1', { chat: chatA })],
    waiting: [item('t1', { status: 'waiting', chat: chatB })],
    stale: [item('s1', { status: 'needs_you', chat: chatA }), item('s2', { status: 'waiting', chat: chatA })],
    closed: [item('c1', { status: 'done', chat: chatB })],
  })

  async function ready() {
    groupsBody.b1 = groups()
    const store = useBotItemsStore()
    await store.load('b1')
    return store
  }

  it('sem filtro devolve os grupos como vieram', async () => {
    const store = await ready()
    expect(store.filtered('b1')).toEqual(groups())
  })

  it('por chat: só os itens daqueles chats, com a contagem refeita', async () => {
    const store = await ready()
    store.setFilter('b1', { chatIds: ['chat:a'] })
    const out = store.filtered('b1')
    expect(out.needs_you.items.map((i) => i.uid)).toEqual(['n1'])
    expect(out.working.count).toBe(1)
    expect(out.waiting).toEqual({ items: [], count: 0 })
    expect(out.stale.items.map((i) => i.uid)).toEqual(['s1', 's2'])
    expect(out.closed.count).toBe(0)
  })

  it('vários chats somam', async () => {
    const store = await ready()
    store.setFilter('b1', { chatIds: ['chat:a', 'chat:b'] })
    expect(store.filtered('b1').needs_you.count).toBe(2)
  })

  it('"Só precisa de você": só o status needs_you, mesmo dentro de Parados; os fechados somem', async () => {
    const store = await ready()
    store.setFilter('b1', { needsYou: true })
    const out = store.filtered('b1')
    expect(out.needs_you.count).toBe(2)
    expect(out.working.count).toBe(0)
    expect(out.waiting.count).toBe(0)
    expect(out.stale.items.map((i) => i.uid)).toEqual(['s1'])
    expect(out.closed).toEqual({ items: [], count: 0 })
  })

  it('os dois filtros juntos se somam (E)', async () => {
    const store = await ready()
    store.setFilter('b1', { chatIds: ['chat:b'], needsYou: true })
    const out = store.filtered('b1')
    expect(out.needs_you.items.map((i) => i.uid)).toEqual(['n2'])
    expect(out.stale.count).toBe(0)
  })

  it('o filtro é de cada bot e clearFilter o limpa', async () => {
    const store = await ready()
    store.setFilter('b1', { needsYou: true })
    expect(store.filter.b2).toBeUndefined()
    expect(store.hasFilter('b1')).toBe(true)
    expect(store.hasFilter('b2')).toBe(false)
    store.clearFilter('b1')
    expect(store.hasFilter('b1')).toBe(false)
    expect(store.filtered('b1').working.count).toBe(1)
  })

  it('num grupo cortado (os fechados vêm 50 de N), filtrar mostra só o que foi lido', async () => {
    groupsBody.b1 = { ...groups(), closed: { items: [item('c1', { status: 'done', chat: chatB }), item('c2', { status: 'done', chat: chatA })], count: 80 } }
    const store = useBotItemsStore()
    await store.load('b1')
    expect(store.filtered('b1').closed.count).toBe(80)
    store.setFilter('b1', { chatIds: ['chat:a'] })
    expect(store.filtered('b1').closed).toMatchObject({ count: 1 })
  })

  it('bot sem grupos lidos devolve grupos vazios', () => {
    const out = useBotItemsStore().filtered('nada')
    expect(Object.keys(out)).toEqual(['needs_you', 'working', 'waiting', 'planned', 'snoozed', 'stale', 'closed'])
    expect(out.working).toEqual({ items: [], count: 0 })
  })
})

describe('orderedUids', () => {
  it('os grupos abertos, na ordem do quadro; os dobrados ficam de fora', async () => {
    groupsBody.b1 = makeBotItemGroups({
      needs_you: [item('n1', { status: 'needs_you' })],
      working: [item('w1'), item('w2')],
      waiting: [item('t1', { status: 'waiting' })],
      planned: [item('p1', { status: 'planned' })],
      closed: [item('c1', { status: 'done' })],
    })
    const store = useBotItemsStore()
    await store.load('b1')
    expect(store.orderedUids('b1')).toEqual(['n1', 'w1', 'w2', 't1'])
    store.toggleGroup('b1', 'planned')
    store.toggleGroup('b1', 'working')
    expect(store.isGroupOpen('b1', 'planned')).toBe(true)
    expect(store.orderedUids('b1')).toEqual(['n1', 't1', 'p1'])
  })

  it('respeita o filtro', async () => {
    groupsBody.b1 = makeBotItemGroups({
      needs_you: [item('n1', { status: 'needs_you', chat: chatA })],
      working: [item('w1', { chat: chatB })],
    })
    const store = useBotItemsStore()
    await store.load('b1')
    store.setFilter('b1', { chatIds: ['chat:b'] })
    expect(store.orderedUids('b1')).toEqual(['w1'])
  })
})

describe('não visto', () => {
  it('unseen compara o othersLastEventId com a marca', () => {
    const store = useBotItemsStore()
    expect(store.unseen(item('a', { othersLastEventId: 'e41' }), 40)).toBe(true)
    expect(store.unseen(item('a', { othersLastEventId: 'e41' }), 41)).toBe(false)
    expect(store.unseen(item('a', { othersLastEventId: 'e7' }), 41)).toBe(false)
    expect(store.unseen(item('a', { othersLastEventId: 'e0' }), 0)).toBe(false)
    expect(store.unseen(item('a', { othersLastEventId: '' }), 0)).toBe(false)
  })

  it('captureSeen guarda o items_seen do bot e chama opened uma vez', async () => {
    const store = useBotItemsStore()
    await useBotsStore().load()
    calls = []
    await expect(store.captureSeen('b1')).resolves.toBe(10)
    expect(store.seenMark.b1).toBe(10)
    expect(calls.filter((c) => c === 'opened:b1')).toHaveLength(1)
    // The mark of this opening stays: the rows read as new until the person leaves.
    expect(store.seenMark.b1).toBe(10)
  })

  it('a abertura seguinte parte do cursor que o servidor devolveu', async () => {
    const store = useBotItemsStore()
    await useBotsStore().load()
    await store.captureSeen('b1')
    expect(useBotsStore().byId('b1')?.items_seen).toBe(40)
    await expect(store.captureSeen('b1')).resolves.toBe(40)
    expect(store.seenMark.b1).toBe(40)
  })

  it('se o opened falha, a marca fica e nada vira erro', async () => {
    const store = useBotItemsStore()
    await useBotsStore().load()
    vi.stubGlobal('fetch', routeFetch({ 'POST /api/bots/b1/items/opened': () => jsonResponse({ detail: 'x' }, 500) }))
    await expect(store.captureSeen('b1')).resolves.toBe(10)
    expect(store.seenMark.b1).toBe(10)
  })

  it('espera os bots serem lidos antes de capturar', async () => {
    const store = useBotItemsStore()
    await expect(store.captureSeen('b1')).resolves.toBe(10)
  })
})

describe('o tempo passa com a lista aberta (Review Focus 4)', () => {
  const groupReads = () => calls.filter((c) => c === 'groups:b1').length

  async function readWith(groups: BotItemGroups, stale: Parameters<typeof makeBot>[0] = {}) {
    bot = makeBot({ id: 'b1', items_stale: '7', items_seen: 10, ...stale })
    groupsBody.b1 = groups
    const store = useBotItemsStore()
    await useBotsStore().load()
    store.enter('b1')
    await store.load('b1')
    calls = []
    return store
  }

  it('relê quando o adiamento vence, um segundo depois, e os itens trocam de grupo', async () => {
    const wake = NOW + 2 * 3_600_000
    const store = await readWith(makeBotItemGroups({ snoozed: [item('z1', { snoozedUntil: wake, snoozed: true })] }))
    await vi.advanceTimersByTimeAsync(2 * 3_600_000 - 1)
    expect(groupReads()).toBe(0)
    groupsBody.b1 = makeBotItemGroups({ working: [item('z1', { snoozedUntil: wake })] })
    await vi.advanceTimersByTimeAsync(1_000 + 250 + 10)
    await flushPromises()
    expect(groupReads()).toBe(1)
    expect(store.groups.b1?.working.items.map((i) => i.uid)).toEqual(['z1'])
    expect(store.groups.b1?.snoozed.count).toBe(0)
  })

  it('usa o adiamento mais próximo', async () => {
    await readWith(makeBotItemGroups({
      snoozed: [item('z1', { snoozedUntil: NOW + 3 * 3_600_000 }), item('z2', { snoozedUntil: NOW + 3_600_000 })],
    }))
    await vi.advanceTimersByTimeAsync(3_600_000 + 1_300)
    await flushPromises()
    expect(groupReads()).toBe(1)
  })

  it('relê quando um item aberto passa do prazo e fica parado (7 dias)', async () => {
    const last = NOW - 6 * DAY
    await readWith(makeBotItemGroups({ working: [item('w1', { lastActivityAt: last })] }))
    await vi.advanceTimersByTimeAsync(DAY - 1_000)
    expect(groupReads()).toBe(0)
    await vi.advanceTimersByTimeAsync(2_000 + 250)
    await flushPromises()
    expect(groupReads()).toBe(1)
  })

  it('o Planejado tem prazo três vezes maior', async () => {
    await readWith(makeBotItemGroups({ planned: [item('p1', { status: 'planned', lastActivityAt: NOW - 20 * DAY })] }))
    // 7 days x 3 = 21 days since the last activity: one day from now.
    await vi.advanceTimersByTimeAsync(DAY - 1_000)
    expect(groupReads()).toBe(0)
    await vi.advanceTimersByTimeAsync(2_000 + 250)
    await flushPromises()
    expect(groupReads()).toBe(1)
  })

  it('o prazo do bot manda: com 3 dias o item de 2 dias e meio para daqui a meio dia', async () => {
    await readWith(makeBotItemGroups({ needs_you: [item('n1', { status: 'needs_you', lastActivityAt: NOW - 2.5 * DAY })] }), { items_stale: '3' })
    await vi.advanceTimersByTimeAsync(DAY / 2 - 1_000)
    expect(groupReads()).toBe(0)
    await vi.advanceTimersByTimeAsync(2_000 + 250)
    await flushPromises()
    expect(groupReads()).toBe(1)
  })

  it('"nunca" não agenda nada para os itens parados', async () => {
    await readWith(makeBotItemGroups({ working: [item('w1', { lastActivityAt: NOW - 6 * DAY })] }), { items_stale: 'never' })
    await vi.advanceTimersByTimeAsync(30 * DAY)
    await flushPromises()
    expect(groupReads()).toBe(0)
  })

  it('"nunca" não impede o adiamento de acordar', async () => {
    await readWith(makeBotItemGroups({ snoozed: [item('z1', { snoozedUntil: NOW + 60_000 })] }), { items_stale: 'never' })
    await vi.advanceTimersByTimeAsync(60_000 + 1_300)
    await flushPromises()
    expect(groupReads()).toBe(1)
  })

  it('o item que voltou do adiamento conta o tempo parado a partir da volta, não da última atividade', async () => {
    // The snooze ended 6.5 days ago over an activity 100 days old: stale in half a day (not already, not 100 days ago).
    await readWith(makeBotItemGroups({ working: [item('w1', { lastActivityAt: NOW - 100 * DAY, snoozedUntil: NOW - 6.5 * DAY })] }))
    await vi.advanceTimersByTimeAsync(DAY / 2 - 1_000)
    expect(groupReads()).toBe(0)
    await vi.advanceTimersByTimeAsync(2_000 + 250)
    await flushPromises()
    expect(groupReads()).toBe(1)
  })

  it('um prazo que já passou (item com worker vivo) não vira laço de leituras', async () => {
    await readWith(makeBotItemGroups({ working: [item('w1', { lastActivityAt: NOW - 30 * DAY })] }))
    await vi.advanceTimersByTimeAsync(5 * DAY)
    await flushPromises()
    expect(groupReads()).toBe(0)
  })

  it('o teto é de 24 horas', async () => {
    await readWith(makeBotItemGroups({ snoozed: [item('z1', { snoozedUntil: NOW + 30 * DAY })] }))
    await vi.advanceTimersByTimeAsync(DAY - 1_000)
    expect(groupReads()).toBe(0)
    await vi.advanceTimersByTimeAsync(1_000 + 1_000 + 250)
    await flushPromises()
    expect(groupReads()).toBe(1)
  })

  it('cada leitura troca o agendamento: depois de reler, o próximo limite vale', async () => {
    const store = await readWith(makeBotItemGroups({ snoozed: [item('z1', { snoozedUntil: NOW + 60_000 })] }))
    groupsBody.b1 = makeBotItemGroups({ snoozed: [item('z2', { snoozedUntil: NOW + 600_000 })] })
    await vi.advanceTimersByTimeAsync(60_000 + 1_300)
    await flushPromises()
    expect(groupReads()).toBe(1)
    await vi.advanceTimersByTimeAsync(540_000 + 1_300)
    await flushPromises()
    expect(groupReads()).toBe(2)
    expect(store.groups.b1).toBeDefined()
  })

  it('sair do bot cancela o agendamento', async () => {
    const store = await readWith(makeBotItemGroups({ snoozed: [item('z1', { snoozedUntil: NOW + 60_000 })] }))
    store.leave('b1')
    await vi.advanceTimersByTimeAsync(10 * 60_000)
    await flushPromises()
    expect(groupReads()).toBe(0)
  })

  it('depois de sair do bot, uma leitura (o socket, um reload) não agenda timer novo; ao voltar, agenda', async () => {
    const store = await readWith(makeBotItemGroups({ snoozed: [item('z1', { snoozedUntil: NOW + 60_000 })] }))
    store.leave('b1')
    void store.reload('b1')
    await vi.advanceTimersByTimeAsync(250)
    await flushPromises()
    expect(groupReads()).toBe(1)
    await vi.advanceTimersByTimeAsync(10 * 60_000)
    await flushPromises()
    expect(groupReads()).toBe(1)
    // Back on the screen: the groups already read get their timer at once.
    store.enter('b1')
    await vi.advanceTimersByTimeAsync(1_000 + 250)
    await flushPromises()
    expect(groupReads()).toBe(1)
    groupsBody.b1 = makeBotItemGroups({ snoozed: [item('z1', { snoozedUntil: NOW + 20 * 60_000 })] })
    void store.reload('b1')
    await vi.advanceTimersByTimeAsync(250)
    await flushPromises()
    expect(groupReads()).toBe(2)
    await vi.advanceTimersByTimeAsync(20 * 60_000)
    await flushPromises()
    expect(groupReads()).toBe(3)
  })

  it('entrar com os grupos já lidos agenda na hora', async () => {
    const store = useBotItemsStore()
    groupsBody.b1 = makeBotItemGroups({ snoozed: [item('z1', { snoozedUntil: NOW + 60_000 })] })
    await useBotsStore().load()
    await store.load('b1')
    calls = []
    // Nothing runs while it is off screen, even past the wake time of the snooze.
    await vi.advanceTimersByTimeAsync(30_000)
    expect(groupReads()).toBe(0)
    store.enter('b1')
    await vi.advanceTimersByTimeAsync(30_000 + 1_300)
    await flushPromises()
    expect(groupReads()).toBe(1)
  })

  it('sem nada a esperar não há agendamento', async () => {
    await readWith(makeBotItemGroups({ working: [item('w1')], closed: [item('c1', { status: 'done' })] }))
    await vi.advanceTimersByTimeAsync(30 * DAY)
    await flushPromises()
    expect(groupReads()).toBe(0)
  })
})

describe('bots.items_changed', () => {
  it('relê os grupos do bot (se já estavam lidos), os Needs you e o resumo', async () => {
    const send = connect()
    const store = useBotItemsStore()
    groupsBody.b1 = makeBotItemGroups({ working: [item('w1')] })
    await store.load('b1')
    calls = []
    groupsBody.b1 = makeBotItemGroups({ working: [item('w1'), item('w2')] })
    needsYouBody = [item('n1', { status: 'needs_you' })]
    send('bots.items_changed', { botId: 'b1' })
    await vi.advanceTimersByTimeAsync(250)
    await flushPromises()
    expect(calls).toContain('groups:b1')
    expect(calls).toContain('needs-you')
    expect(calls).toContain('overview')
    expect(store.groups.b1?.working.count).toBe(2)
    expect(store.needsYouAll.map((i) => i.uid)).toEqual(['n1'])
  })

  it('um bot cujos grupos nunca foram lidos não é lido de repente', async () => {
    const send = connect()
    useBotItemsStore()
    send('bots.items_changed', { botId: 'b2' })
    await vi.advanceTimersByTimeAsync(250)
    await flushPromises()
    expect(calls).not.toContain('groups:b2')
    expect(calls).toContain('needs-you')
  })

  it('vários eventos em 250 ms viram uma leitura de cada', async () => {
    const send = connect()
    const store = useBotItemsStore()
    await store.load('b1')
    calls = []
    for (let i = 0; i < 5; i++) { send('bots.items_changed', { botId: 'b1' }); await vi.advanceTimersByTimeAsync(40) }
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()
    expect(calls.filter((c) => c === 'groups:b1')).toHaveLength(1)
    expect(calls.filter((c) => c === 'needs-you')).toHaveLength(1)
    expect(calls.filter((c) => c === 'overview')).toHaveLength(1)
  })

  it('sem botId no evento só o resumo e os Needs you são relidos', async () => {
    const send = connect()
    const store = useBotItemsStore()
    await store.load('b1')
    calls = []
    send('bots.items_changed', {})
    await vi.advanceTimersByTimeAsync(250)
    await flushPromises()
    expect(calls).not.toContain('groups:b1')
    expect(calls).toContain('overview')
  })
})

describe('trocar "Parado depois de" reagrupa o quadro (m5)', () => {
  async function tracked() {
    const send = connect()
    groupsBody.b1 = makeBotItemGroups({ working: [item('w1', { lastActivityAt: NOW - 4 * DAY })] })
    const store = useBotItemsStore()
    await useBotsStore().load()
    await store.load('b1')
    calls = []
    return { send, store }
  }

  it('o bots.changed que traz outro items_stale relê os grupos do bot', async () => {
    const { send, store } = await tracked()
    bot = makeBot({ id: 'b1', items_stale: '3', items_seen: 10 })
    groupsBody.b1 = makeBotItemGroups({ stale: [item('w1', { lastActivityAt: NOW - 4 * DAY })] })
    send('bots.changed', {})
    await vi.advanceTimersByTimeAsync(700)
    await flushPromises()
    expect(calls).toContain('groups:b1')
    expect(store.groups.b1?.stale.items.map((i) => i.uid)).toEqual(['w1'])
  })

  it('um bots.changed sem mudança no items_stale não relê os grupos', async () => {
    const { send } = await tracked()
    bot = makeBot({ id: 'b1', items_stale: '7', items_seen: 10, name: 'Outro nome' })
    send('bots.changed', {})
    await vi.advanceTimersByTimeAsync(700)
    await flushPromises()
    expect(calls).not.toContain('groups:b1')
  })

  it('um bot cujos grupos nunca foram lidos não é lido', async () => {
    const send = connect()
    await useBotsStore().load()
    useBotItemsStore()
    calls = []
    bot = makeBot({ id: 'b1', items_stale: '3', items_seen: 10 })
    send('bots.changed', {})
    await vi.advanceTimersByTimeAsync(700)
    await flushPromises()
    expect(calls).not.toContain('groups:b1')
  })
})

describe('bots.items_changed: a contagem que a página do item observa', () => {
  it('cada evento soma um ao bot citado, e um evento sem botId soma ao "*"', () => {
    const send = connect()
    const store = useBotItemsStore()
    send('bots.items_changed', { botId: 'b1' })
    send('bots.items_changed', { botId: 'b1' })
    send('bots.items_changed', { botId: 'b2' })
    send('bots.items_changed', {})
    expect(store.touched).toEqual({ b1: 2, b2: 1, '*': 1 })
  })
})

describe('item aberto', () => {
  it('readItem guarda a visão cheia pelo uid, e applyWrite a atualiza', async () => {
    const full = item('u1', { description: 'Texto', version: 3 })
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/bot-items/7': () => jsonResponse({ item: full, events: [{ id: 'e1', kind: 'made', actor: { kind: 'bot' }, data: {}, at: 1 }], more_after: null }),
    }))
    const store = useBotItemsStore()
    const shown = await store.readItem(7)
    expect(shown.item.uid).toBe('u1')
    expect(store.open.u1?.item.description).toBe('Texto')
    store.applyWrite({
      item: { ...full, version: 4 },
      events: [
        { id: 'e1', kind: 'made', actor: { kind: 'bot' }, data: {}, at: 1 },
        { id: 'e2', kind: 'commented', actor: { kind: 'owner' }, data: { text: 'oi' }, at: 2 },
      ],
      unchanged: false,
    })
    expect(store.open.u1?.item.version).toBe(4)
    expect(store.open.u1?.events.map((e) => e.id)).toEqual(['e1', 'e2'])
  })

  it('applyWrite de um item que não está aberto não cria nada', () => {
    const store = useBotItemsStore()
    store.applyWrite({ item: item('u9'), events: [], unchanged: true })
    expect(store.open.u9).toBeUndefined()
  })
})
