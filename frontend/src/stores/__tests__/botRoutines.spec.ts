import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { jsonResponse, makeBot, makeSuggestion, makeTidySummary, makeTidyUpView, makeUpNext, routeFetch } from '../../test/factories'
import type { TidyUpView, UpNext } from '../../types/botRoutines'
import { useBotRoutinesStore } from '../botRoutines'
import { useBotsStore } from '../bots'
import { useNoticeStore } from '../notice'

let upNext: UpNext | null
let tidy: TidyUpView
let unseen: Record<string, number>
let reads: { upNext: number; tidy: number; unseen: number }
let handlers: Record<string, (init?: RequestInit) => Response | Promise<Response>>
let sent: Array<{ key: string; body: unknown }>

const refuse = (code: string, message: string, status = 409) => () => jsonResponse({ detail: { code, message } }, status)

function stub(extra: typeof handlers = {}) {
  const note = (key: string, make: (body: unknown) => Response | Promise<Response>) => (init?: RequestInit) => {
    const body = init?.body ? JSON.parse(String(init.body)) : undefined
    sent.push({ key, body })
    return make(body)
  }
  handlers = {
    'GET /api/bots/up-next/unseen': () => { reads.unseen++; return jsonResponse({ unseen }) },
    'GET /api/bots/b1/up-next': () => { reads.upNext++; return jsonResponse(upNext) },
    'GET /api/bots/b1/tidy-up': () => { reads.tidy++; return jsonResponse({ tidyUp: tidy }) },
    'POST /api/bots/b1/look-around/now': note('look', () => jsonResponse({ started: true })),
    'POST /api/bots/b1/tidy-up/now': note('tidy', () => jsonResponse({ started: true })),
    'POST /api/bots/b1/suggestions/sg1/start': note('start', () => jsonResponse({ ask: 'Responda o PR 12.' })),
    'POST /api/bots/b1/suggestions/sg1/dismiss': note('dismiss', () => jsonResponse({ dismissed: true })),
    'POST /api/bots/b1/up-next/seen': note('seen', () => jsonResponse({ seen: true })),
    ...extra,
  }
  vi.stubGlobal('fetch', routeFetch(handlers))
}

beforeEach(() => {
  setActivePinia(createPinia())
  vi.useFakeTimers()
  reads = { upNext: 0, tidy: 0, unseen: 0 }
  sent = []
  upNext = makeUpNext({}, [makeSuggestion({ id: 'sg1' }), makeSuggestion({ id: 'sg2' })])
  tidy = makeTidyUpView()
  unseen = { b1: 2 }
  stub()
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('useBotRoutinesStore: leituras', () => {
  it('loadBot lê as sugestões e a arrumação juntas', async () => {
    const store = useBotRoutinesStore()
    await store.loadBot('b1')
    expect(store.upNext.b1?.items.map((i) => i.id)).toEqual(['sg1', 'sg2'])
    expect(store.tidy.b1?.setting.on).toBe(true)
    expect(reads).toMatchObject({ upNext: 1, tidy: 1 })
  })

  it('Look around desligado: up-next é null', async () => {
    upNext = null
    const store = useBotRoutinesStore()
    await store.loadBot('b1')
    expect(store.upNext.b1).toBeNull()
  })

  it('loadUnseen lê a contagem de cada bot', async () => {
    const store = useBotRoutinesStore()
    await store.loadUnseen()
    expect(store.unseen).toEqual({ b1: 2 })
  })

  it('uma leitura que falha deixa o que havia, sem lançar nem avisar', async () => {
    const store = useBotRoutinesStore()
    await store.loadBot('b1')
    stub({ 'GET /api/bots/b1/up-next': () => jsonResponse({ detail: 'x' }, 500) })
    await expect(store.loadBot('b1')).resolves.toBeUndefined()
    expect(store.upNext.b1?.items).toHaveLength(2)
    expect(useNoticeStore().message).toBeNull()
  })

  it('reload três vezes em 100 ms faz uma leitura de cada', async () => {
    const store = useBotRoutinesStore()
    await store.loadBot('b1')
    reads = { upNext: 0, tidy: 0, unseen: 0 }
    const first = store.reload()
    vi.advanceTimersByTime(40)
    const second = store.reload()
    vi.advanceTimersByTime(40)
    const third = store.reload()
    vi.advanceTimersByTime(300)
    await Promise.all([first, second, third])
    expect(reads).toEqual({ upNext: 1, tidy: 1, unseen: 1 })
  })

  it('reload só relê os bots já carregados', async () => {
    const store = useBotRoutinesStore()
    const done = store.reload()
    vi.advanceTimersByTime(300)
    await done
    expect(reads).toEqual({ upNext: 0, tidy: 0, unseen: 1 })
  })

  it('uma resposta velha, que chega depois de uma nova, é descartada', async () => {
    const waiting: Array<(response: Response) => void> = []
    stub({
      'GET /api/bots/b1/up-next': () => new Promise<Response>((resolve) => { waiting.push(resolve) }),
    })
    const store = useBotRoutinesStore()
    const older = store.loadBot('b1')
    const newer = store.loadBot('b1')
    await flushPromises()
    expect(waiting).toHaveLength(2)
    waiting[1]!(jsonResponse(makeUpNext({}, [makeSuggestion({ id: 'novo' })])))
    await newer
    waiting[0]!(jsonResponse(makeUpNext({}, [makeSuggestion({ id: 'velho' })])))
    await older
    expect(store.upNext.b1?.items.map((i) => i.id)).toEqual(['novo'])
  })
})

describe('useBotRoutinesStore: bot apagado e leitura em andamento', () => {
  it('um 404 tira o bot de upNext, tidy e da lista do reload', async () => {
    const store = useBotRoutinesStore()
    await store.loadBot('b1')
    stub({
      'GET /api/bots/b1/up-next': () => { reads.upNext++; return jsonResponse({ detail: 'Bot não encontrado.' }, 404) },
      'GET /api/bots/b1/tidy-up': () => { reads.tidy++; return jsonResponse({ detail: 'Bot não encontrado.' }, 404) },
    })
    await store.loadBot('b1')
    expect(store.upNext.b1).toBeUndefined()
    expect(store.tidy.b1).toBeUndefined()
    reads = { upNext: 0, tidy: 0, unseen: 0 }
    const done = store.reload()
    vi.advanceTimersByTime(300)
    await done
    expect(reads).toEqual({ upNext: 0, tidy: 0, unseen: 1 })
  })

  it('um 500 não tira o bot da lista', async () => {
    const store = useBotRoutinesStore()
    await store.loadBot('b1')
    stub({ 'GET /api/bots/b1/up-next': () => jsonResponse({ detail: 'x' }, 500) })
    await store.loadBot('b1')
    reads = { upNext: 0, tidy: 0, unseen: 0 }
    stub()
    const done = store.reload()
    vi.advanceTimersByTime(300)
    await done
    expect(reads.upNext).toBe(1)
  })

  it('o reload que chega durante a primeira leitura de um bot também o lê', async () => {
    const waiting: Array<(response: Response) => void> = []
    stub({ 'GET /api/bots/b1/up-next': () => new Promise<Response>((resolve) => { waiting.push(resolve) }) })
    const store = useBotRoutinesStore()
    const first = store.loadBot('b1')
    await flushPromises()
    const done = store.reload()
    vi.advanceTimersByTime(300)
    await flushPromises()
    expect(waiting).toHaveLength(2)
    waiting.forEach((resolve) => resolve(jsonResponse(upNext)))
    await Promise.all([first, done])
    expect(store.upNext.b1?.items).toHaveLength(2)
  })
})

describe('useBotRoutinesStore: Olhar agora', () => {
  it('põe o bot em `looking` até a leitura trazer `running`', async () => {
    const store = useBotRoutinesStore()
    expect(await store.lookNow('b1')).toBe(true)
    expect(sent.map((s) => s.key)).toContain('look')
    expect(store.looking.has('b1')).toBe(true)
    // The read after the click still says it is not running: the wait goes on.
    await flushPromises()
    expect(store.looking.has('b1')).toBe(true)
    upNext = makeUpNext({ running: true })
    await store.loadBot('b1')
    expect(store.looking.has('b1')).toBe(false)
  })

  it('também sai de `looking` quando o look já terminou (a leitura traz um look novo)', async () => {
    upNext = makeUpNext({ lastLookedAt: 1000 })
    const store = useBotRoutinesStore()
    await store.loadBot('b1')
    await store.lookNow('b1')
    await flushPromises()
    expect(store.looking.has('b1')).toBe(true)
    upNext = makeUpNext({ lastLookedAt: 2000 })
    await store.loadBot('b1')
    expect(store.looking.has('b1')).toBe(false)
  })

  it('um look que nenhuma leitura mostra sai de `looking` pelo prazo de 15 s', async () => {
    const store = useBotRoutinesStore()
    await store.loadBot('b1')
    await store.lookNow('b1')
    await vi.advanceTimersByTimeAsync(14_000)
    expect(store.looking.has('b1')).toBe(true)
    await vi.advanceTimersByTimeAsync(1_500)
    expect(store.looking.has('b1')).toBe(false)
  })

  it('na recusa, tira o bot de `looking` e mostra a mensagem do backend', async () => {
    stub({ 'POST /api/bots/b1/look-around/now': refuse('look_now_running', 'Já está olhando.') })
    const store = useBotRoutinesStore()
    expect(await store.lookNow('b1')).toBe(false)
    expect(store.looking.has('b1')).toBe(false)
    expect(useNoticeStore().message).toBe('Já está olhando.')
  })
})

describe('useBotRoutinesStore: Arrumar agora', () => {
  it('põe o bot em `tidying` até a leitura trazer `running`', async () => {
    const store = useBotRoutinesStore()
    expect(await store.tidyNow('b1')).toBe(true)
    expect(store.tidying.has('b1')).toBe(true)
    await flushPromises()
    expect(store.tidying.has('b1')).toBe(true)
    tidy = makeTidyUpView({ running: true })
    await store.loadBot('b1')
    expect(store.tidying.has('b1')).toBe(false)
  })

  it('uma arrumação que termina sem mudar nada sai de `tidying` pelo prazo de 15 s', async () => {
    const store = useBotRoutinesStore()
    await store.loadBot('b1')
    await store.tidyNow('b1')
    await vi.advanceTimersByTimeAsync(14_000)
    expect(store.tidying.has('b1')).toBe(true)
    await vi.advanceTimersByTimeAsync(1_500)
    expect(store.tidying.has('b1')).toBe(false)
  })

  it('uma arrumação que falha sai de `tidying` quando o `error` muda', async () => {
    const store = useBotRoutinesStore()
    await store.loadBot('b1')
    await store.tidyNow('b1')
    await flushPromises()
    expect(store.tidying.has('b1')).toBe(true)
    tidy = makeTidyUpView({ error: 'Não terminou a tempo.', failure: 'timed_out' })
    await store.loadBot('b1')
    expect(store.tidying.has('b1')).toBe(false)
  })

  it('o `error` que já havia antes do clique não encerra a espera', async () => {
    tidy = makeTidyUpView({ error: 'Falhou ontem.', failure: 'timed_out' })
    const store = useBotRoutinesStore()
    await store.loadBot('b1')
    await store.tidyNow('b1')
    await flushPromises()
    expect(store.tidying.has('b1')).toBe(true)
  })

  it('na recusa, tira o bot de `tidying` e mostra a mensagem', async () => {
    stub({ 'POST /api/bots/b1/tidy-up/now': refuse('tidy_now_busy', 'Há uma conversa em andamento.') })
    const store = useBotRoutinesStore()
    expect(await store.tidyNow('b1')).toBe(false)
    expect(store.tidying.has('b1')).toBe(false)
    expect(useNoticeStore().message).toBe('Há uma conversa em andamento.')
  })
})

describe('useBotRoutinesStore: sugestões', () => {
  it('start devolve o ask e tira a sugestão da lista', async () => {
    const store = useBotRoutinesStore()
    await store.loadBot('b1')
    expect(await store.start('b1', 'sg1')).toBe('Responda o PR 12.')
    expect(store.upNext.b1?.items.map((i) => i.id)).toEqual(['sg2'])
  })

  it('start recusado: devolve null, avisa e lê a lista de novo', async () => {
    stub({ 'POST /api/bots/b1/suggestions/sg1/start': refuse('suggestion_gone', 'Essa sugestão não está mais na lista.', 400) })
    const store = useBotRoutinesStore()
    await store.loadBot('b1')
    reads.upNext = 0
    expect(await store.start('b1', 'sg1')).toBeNull()
    expect(useNoticeStore().message).toBe('Essa sugestão não está mais na lista.')
    await flushPromises()
    expect(reads.upNext).toBe(1)
  })

  it('dismiss tira a sugestão da lista', async () => {
    const store = useBotRoutinesStore()
    await store.loadBot('b1')
    expect(await store.dismiss('b1', 'sg1')).toBe(true)
    expect(store.upNext.b1?.items.map((i) => i.id)).toEqual(['sg2'])
  })

  it('markSeen zera a contagem do bot', async () => {
    const store = useBotRoutinesStore()
    await store.loadUnseen()
    expect(await store.markSeen('b1')).toBe(true)
    expect(store.unseen.b1).toBeUndefined()
    expect(sent.map((s) => s.key)).toContain('seen')
  })
})

describe('useBotRoutinesStore: desfazer a arrumação', () => {
  const undoUrl = 'POST /api/bots/b1/tidy-up/undo'

  it('desfeito: guarda a arrumação nova e devolve true', async () => {
    const after = makeTidyUpView({ last: makeTidySummary({ rowId: 7, undone: true }) })
    stub({ [undoUrl]: () => jsonResponse({ undone: true, tidyUp: after }) })
    const store = useBotRoutinesStore()
    expect(await store.undo('b1', 7)).toBe(true)
    expect(store.tidy.b1?.last?.undone).toBe(true)
    expect(useNoticeStore().message).toBeNull()
  })

  it('desfeito: a versão da memória do bot sobe; sem desfazer, não', async () => {
    const store = useBotRoutinesStore()
    expect(store.memoryVersion.b1 ?? 0).toBe(0)
    stub({ [undoUrl]: () => jsonResponse({ undone: false, tidyUp: tidy, message: 'A memória mudou depois da arrumação.' }) })
    await store.undo('b1', 7)
    expect(store.memoryVersion.b1 ?? 0).toBe(0)
    stub({ [undoUrl]: () => jsonResponse({ undone: true, tidyUp: tidy }) })
    await store.undo('b1', 7)
    expect(store.memoryVersion.b1).toBe(1)
  })

  it('manda o rowId no corpo', async () => {
    stub({ [undoUrl]: (init) => { sent.push({ key: 'undo', body: JSON.parse(String(init?.body)) }); return jsonResponse({ undone: true, tidyUp: tidy }) } })
    await useBotRoutinesStore().undo('b1', 7)
    expect(sent.find((s) => s.key === 'undo')?.body).toEqual({ rowId: 7 })
  })

  it('com `message`: mostra o aviso e devolve false', async () => {
    stub({ [undoUrl]: () => jsonResponse({ undone: false, tidyUp: tidy, message: 'A memória mudou depois da arrumação.' }) })
    const store = useBotRoutinesStore()
    expect(await store.undo('b1', 7)).toBe(false)
    expect(useNoticeStore().message).toBe('A memória mudou depois da arrumação.')
  })

  it('recusa: mostra o motivo e devolve false', async () => {
    stub({ [undoUrl]: refuse('tidy_up_stale', 'Uma arrumação mais nova tomou o lugar.') })
    const store = useBotRoutinesStore()
    expect(await store.undo('b1', 7)).toBe(false)
    expect(useNoticeStore().message).toBe('Uma arrumação mais nova tomou o lugar.')
  })
})

describe('useBotRoutinesStore: configurações', () => {
  it('setLookAround manda só o campo mudado e adota o bot que o backend devolveu', async () => {
    const bots = useBotsStore()
    bots.bots = [makeBot({ id: 'b1' })]
    stub({
      'PATCH /api/bots/b1': (init) => {
        const body = JSON.parse(String(init?.body))
        sent.push({ key: 'patch', body })
        return jsonResponse(makeBot({ id: 'b1', look_around: { on: true, every: 'mornings', weekdaysOnly: true, focus: '' } }))
      },
    })
    const store = useBotRoutinesStore()
    expect(await store.setLookAround('b1', { every: 'mornings' })).toBe(true)
    expect(sent.find((s) => s.key === 'patch')?.body).toEqual({ look_around: { every: 'mornings' } })
    expect(bots.byId('b1')?.look_around.every).toBe('mornings')
  })

  it('setTidyUp manda só o campo mudado', async () => {
    const bots = useBotsStore()
    bots.bots = [makeBot({ id: 'b1' })]
    stub({
      'PATCH /api/bots/b1': (init) => {
        sent.push({ key: 'patch', body: JSON.parse(String(init?.body)) })
        return jsonResponse(makeBot({ id: 'b1', tidy_up: { on: false, every: 'night' } }))
      },
    })
    const store = useBotRoutinesStore()
    expect(await store.setTidyUp('b1', { on: false })).toBe(true)
    expect(sent.find((s) => s.key === 'patch')?.body).toEqual({ tidy_up: { on: false } })
    expect(bots.byId('b1')?.tidy_up.on).toBe(false)
  })

  it('recusa: mostra a mensagem e devolve false', async () => {
    stub({ 'PATCH /api/bots/b1': refuse('look_every_invalid', 'Escolha uma das frequências da lista.', 400) })
    const store = useBotRoutinesStore()
    expect(await store.setLookAround('b1', { every: 'mornings' })).toBe(false)
    expect(useNoticeStore().message).toBe('Escolha uma das frequências da lista.')
  })
})
