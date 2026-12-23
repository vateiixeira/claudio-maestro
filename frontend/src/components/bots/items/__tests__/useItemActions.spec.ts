import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { useItemActions } from '../useItemActions'
import { useBotItemsStore } from '../../../../stores/botItems'
import { useNoticeStore } from '../../../../stores/notice'
import { jsonResponse, makeBot, makeBotItem, makeBotItemGroups, routeFetch } from '../../../../test/factories'
import type { BotItem, BotItemWrite } from '../../../../types/api'

const REFUSED = (code: string, message: string, status = 409) => jsonResponse({ detail: { code, message } }, status)
const write = (item: BotItem): BotItemWrite => ({ item, events: [], unchanged: false })

let posted: Array<{ url: string; body: Record<string, unknown> }>
let reads: string[]
let statusAnswer: () => Response
let snoozeAnswer: (number: string) => Response
let staleAnswer: () => Response
let consoleError: ReturnType<typeof vi.spyOn>

function stub() {
  posted = []
  reads = []
  vi.stubGlobal('fetch', routeFetch({
    'GET /api/bots/b1/items': () => { reads.push('groups'); return jsonResponse(makeBotItemGroups()) },
    'GET /api/bots': () => jsonResponse([makeBot({ id: 'b1' })]),
    'GET /api/bots/overview': () => jsonResponse([]),
    'POST /api/bot-items/status': (init) => { posted.push({ url: 'status', body: JSON.parse(String(init?.body)) }); return statusAnswer() },
    'POST /api/bot-items/stale-cancel': (init) => { posted.push({ url: 'stale', body: JSON.parse(String(init?.body)) }); return staleAnswer() },
    ...Object.fromEntries(['1', '2', '3'].map((number) => [`POST /api/bot-items/${number}/snooze`, (init?: RequestInit) => {
      posted.push({ url: `snooze:${number}`, body: JSON.parse(String(init?.body)) })
      return snoozeAnswer(number)
    }])),
  }))
}

beforeEach(() => {
  vi.useFakeTimers()
  setActivePinia(createPinia())
  consoleError = vi.spyOn(console, 'error').mockImplementation(() => {})
  statusAnswer = () => jsonResponse([])
  snoozeAnswer = (number) => jsonResponse(write(makeBotItem({ number: Number(number) })))
  staleAnswer = () => jsonResponse([])
  stub()
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  consoleError.mockRestore()
})

const settle = () => vi.advanceTimersByTimeAsync(400)
const items = [
  makeBotItem({ uid: 'u1', number: 1, lastEventId: 'e11' }),
  makeBotItem({ uid: 'u2', number: 2, lastEventId: 'e22' }),
  makeBotItem({ uid: 'u3', number: 3, lastEventId: 'e33' }),
]

describe('useItemActions.move', () => {
  it('manda os números ao backend, relê a lista e devolve true', async () => {
    statusAnswer = () => jsonResponse(items.slice(0, 2).map(write))
    const { move } = useItemActions('b1')
    const done = await move(items.slice(0, 2), 'done')
    expect(done).toBe(true)
    expect(posted).toEqual([{ url: 'status', body: { numbers: [1, 2], status: 'done' } }])
    await settle()
    expect(reads).toEqual(['groups'])
    expect(useNoticeStore().message).toBe('2 itens marcados como feitos.')
  })

  it('diz o que fez: feito, cancelado ou movido, com o número quando é um só', async () => {
    const { move } = useItemActions('b1')
    await move([items[0]!], 'done')
    expect(useNoticeStore().message).toBe('Item 1 marcado como feito.')
    await move([items[0]!], 'canceled')
    expect(useNoticeStore().message).toBe('Item 1 cancelado.')
    await move(items, 'planned')
    expect(useNoticeStore().message).toBe('3 itens movidos para Planejado.')
  })

  it('"Desfazer" devolve cada item ao estado que tinha, com o que ele aguardava', async () => {
    const mixed = [
      makeBotItem({ number: 1, status: 'in_progress' }), makeBotItem({ number: 2, status: 'in_progress' }),
      makeBotItem({ number: 3, status: 'waiting', wait: { text: 'a resposta do banco', at: 1 } }),
    ]
    await useItemActions('b1').move(mixed, 'done')
    expect(useNoticeStore().action?.label).toBe('Desfazer')
    posted = []
    useNoticeStore().runAction()
    await settle()
    expect(posted.map((entry) => entry.body)).toEqual([
      { numbers: [1, 2], status: 'in_progress' }, { numbers: [3], status: 'waiting', note: 'a resposta do banco' },
    ])
  })

  it('desfazer um item que esperava a pessoa avisa que a pergunta ficou na Atividade', async () => {
    await useItemActions('b1').move([makeBotItem({ number: 1, status: 'needs_you' })], 'done')
    useNoticeStore().runAction()
    await settle()
    expect(useNoticeStore().message).toBe('O item voltou a esperar você. A pergunta do bot está na Atividade.')
  })

  it('sem saber o estado de antes o aviso não oferece desfazer', async () => {
    await useItemActions('b1').move([{ number: 1 }], 'done')
    expect(useNoticeStore().message).toBe('Item 1 marcado como feito.')
    expect(useNoticeStore().action).toBeNull()
  })

  it('Aguardando exige a nota: sem ela não pede nada', async () => {
    const { move } = useItemActions('b1')
    expect(await move(items, 'waiting')).toBe(false)
    expect(await move(items, 'waiting', '   ')).toBe(false)
    expect(posted).toEqual([])
    expect(await move(items, 'waiting', 'o cliente responder')).toBe(true)
    expect(posted).toEqual([{ url: 'status', body: { numbers: [1, 2, 3], status: 'waiting', note: 'o cliente responder' } }])
  })

  it('uma recusa item_changed mostra a mensagem do backend e relê a lista, sem erro no console', async () => {
    statusAnswer = () => REFUSED('item_changed', 'O item mudou. Veja a versão nova.')
    const { move } = useItemActions('b1')
    expect(await move([items[0]!], 'done')).toBe(false)
    expect(useNoticeStore().message).toBe('O item mudou. Veja a versão nova.')
    await settle()
    expect(reads).toEqual(['groups'])
    expect(consoleError).not.toHaveBeenCalled()
  })

  it('uma recusa item_changed também avisa as páginas de item abertas do bot (touch), para relerem', async () => {
    statusAnswer = () => REFUSED('item_changed', 'O item mudou. Veja a versão nova.')
    const store = useBotItemsStore()
    const { move } = useItemActions('b1')
    await move([items[0]!], 'done')
    expect(store.touched.b1).toBe(1)
  })

  it('uma escrita que deu certo não faz touch', async () => {
    statusAnswer = () => jsonResponse([write(items[0]!)])
    const store = useBotItemsStore()
    await useItemActions('b1').move([items[0]!], 'done')
    expect(store.touched.b1).toBeUndefined()
  })

  it('uma recusa item_closed também mostra a mensagem e relê', async () => {
    statusAnswer = () => REFUSED('item_closed', 'O item já foi fechado.')
    const { move } = useItemActions('b1')
    expect(await move([items[0]!], 'in_progress')).toBe(false)
    expect(useNoticeStore().message).toBe('O item já foi fechado.')
    await settle()
    expect(reads).toEqual(['groups'])
  })

  it('o bot pausado ou desligado mostra a mensagem; o servidor fora do ar mostra a mensagem do cliente', async () => {
    statusAnswer = () => REFUSED('bot_paused', 'O bot está pausado.')
    const { move } = useItemActions('b1')
    await move([items[0]!], 'done')
    expect(useNoticeStore().message).toBe('O bot está pausado.')
    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('Failed to fetch') }))
    await move([items[0]!], 'done')
    expect(useNoticeStore().message).toBe('Não foi possível falar com o servidor.')
  })

  it('sem itens não pede nada', async () => {
    const { move } = useItemActions('b1')
    expect(await move([], 'done')).toBe(false)
    expect(posted).toEqual([])
  })

  it('um item aberto na página é atualizado com a resposta', async () => {
    const store = useBotItemsStore()
    const before = makeBotItem({ uid: 'u1', number: 1, status: 'in_progress', version: 1 })
    store.open.u1 = { item: before, events: [], more_after: null }
    const after = makeBotItem({ uid: 'u1', number: 1, status: 'done', version: 2 })
    statusAnswer = () => jsonResponse([write(after)])
    await useItemActions('b1').move([before], 'done')
    expect(store.open.u1?.item.status).toBe('done')
  })

  it('aceita o id do bot como função (a rota pode mudar)', async () => {
    let id = 'b1'
    const { move } = useItemActions(() => id)
    await move([items[0]!], 'done')
    await settle()
    expect(reads).toEqual(['groups'])
    id = 'b1'
  })
})

describe('useItemActions.snooze', () => {
  it('adiar em lote faz uma requisição por item, cada uma com o seu seen_event', async () => {
    const { snooze } = useItemActions('b1')
    const until = Date.now() + 3_600_000
    expect(await snooze(items, until)).toBe(true)
    expect(posted.map((entry) => entry.url).sort()).toEqual(['snooze:1', 'snooze:2', 'snooze:3'])
    expect(Object.fromEntries(posted.map((entry) => [entry.url, entry.body]))).toEqual({
      'snooze:1': { until, seen_event: 'e11' },
      'snooze:2': { until, seen_event: 'e22' },
      'snooze:3': { until, seen_event: 'e33' },
    })
    await settle()
    expect(reads).toEqual(['groups'])
  })

  it('desadiar manda until null, sem seen_event', async () => {
    const { snooze } = useItemActions('b1')
    await snooze([items[0]!], null)
    expect(posted).toEqual([{ url: 'snooze:1', body: { until: null } }])
  })

  it('desfazer um adiamento traz de volta; desfazer o "Trazer de volta" adia para a mesma hora', async () => {
    const { snooze } = useItemActions('b1')
    await snooze([items[0]!], Date.now() + 3_600_000)
    expect(useNoticeStore().message).toMatch(/^Item 1 adiado até /)
    posted = []
    useNoticeStore().runAction()
    await settle()
    expect(posted).toEqual([{ url: 'snooze:1', body: { until: null } }])

    const until = Date.now() + 7_200_000
    snoozeAnswer = () => jsonResponse(write(makeBotItem({ number: 1, lastEventId: 'e50' })))
    await snooze([makeBotItem({ number: 1, snoozed: true, snoozedUntil: until })], null)
    expect(useNoticeStore().message).toBe('Item 1 de volta à lista.')
    posted = []
    useNoticeStore().runAction()
    await settle()
    expect(posted).toEqual([{ url: 'snooze:1', body: { until, seen_event: 'e50' } }])
  })

  it('um item que mudou (seen_event velho) mostra a mensagem, relê e deixa os outros adiados', async () => {
    snoozeAnswer = (number) => number === '2'
      ? REFUSED('item_changed', 'O bot fez algo novo neste item. Veja e adie de novo.')
      : jsonResponse(write(makeBotItem({ number: Number(number) })))
    const { snooze } = useItemActions('b1')
    expect(await snooze(items, Date.now() + 3_600_000)).toBe(false)
    expect(posted).toHaveLength(3)
    expect(useNoticeStore().message).toBe('O bot fez algo novo neste item. Veja e adie de novo.')
    await settle()
    expect(reads).toEqual(['groups'])
    expect(consoleError).not.toHaveBeenCalled()
  })

  it('sem itens não pede nada', async () => {
    expect(await useItemActions('b1').snooze([], Date.now() + 1000)).toBe(false)
    expect(posted).toEqual([])
  })
})

describe('useItemActions.cancelStale', () => {
  it('cancela os parados do bot e relê', async () => {
    staleAnswer = () => jsonResponse(items.map(write))
    const { cancelStale } = useItemActions('b1')
    expect(await cancelStale()).toBe(true)
    expect(posted).toEqual([{ url: 'stale', body: { bot_id: 'b1' } }])
    await settle()
    expect(reads).toEqual(['groups'])
  })

  it('uma recusa mostra a mensagem e relê', async () => {
    staleAnswer = () => REFUSED('bots_disabled', 'Os bots estão desligados.')
    const { cancelStale } = useItemActions('b1')
    expect(await cancelStale()).toBe(false)
    expect(useNoticeStore().message).toBe('Os bots estão desligados.')
    await settle()
    expect(reads).toEqual(['groups'])
  })
})

describe('useItemActions.busy', () => {
  it('fica ligado enquanto a escrita está em andamento', async () => {
    let release: (value: Response) => void = () => {}
    statusAnswer = () => new Promise<Response>((resolve) => { release = resolve }) as unknown as Response
    const actions = useItemActions('b1')
    const pending = actions.move([items[0]!], 'done')
    await vi.advanceTimersByTimeAsync(0)
    expect(actions.busy.value).toBe(true)
    release(jsonResponse([]))
    await pending
    expect(actions.busy.value).toBe(false)
  })
})
