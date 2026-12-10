import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  cancelStaleItems, commentImageUrl, commentItem, fetchCommentImage, getItemGroups, getNeedsYouItems, listItems, markItemsOpened,
  setItemsStatus, showItem, snoozeItem,
} from '../botItems'
import { jsonResponse } from '../../test/factories'

afterEach(() => vi.unstubAllGlobals())

function stub(body: unknown = {}, status = 200) {
  const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => jsonResponse(body, status))
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

/** The only call: its url, its method, its JSON body and whether `X-Maestro` went. */
function sent(fetchMock: ReturnType<typeof stub>) {
  expect(fetchMock).toHaveBeenCalledTimes(1)
  const [url, init] = fetchMock.mock.calls[0]!
  return {
    url,
    method: init?.method,
    body: init?.body ? JSON.parse(String(init.body)) : undefined,
    maestro: (init?.headers as Record<string, string>)['X-Maestro'],
  }
}

describe('API dos itens dos bots', () => {
  it('getItemGroups lê os grupos do bot', async () => {
    const fetchMock = stub()
    await getItemGroups('b 1')
    expect(sent(fetchMock)).toMatchObject({ url: '/api/bots/b%201/items', method: 'GET', maestro: '1' })
  })

  it('listItems monta a consulta só com o que veio', async () => {
    let fetchMock = stub({ items: [], next_cursor: null })
    await listItems('b1')
    expect(sent(fetchMock).url).toBe('/api/bots/b1/items/list')

    fetchMock = stub({ items: [], next_cursor: null })
    await listItems('b1', { status: ['done', 'canceled'], all: true, chat: 'chat:c1', limit: 20, cursor: '123:4' })
    const url = new URL(sent(fetchMock).url as string, 'http://x')
    expect(url.pathname).toBe('/api/bots/b1/items/list')
    expect(url.searchParams.getAll('status')).toEqual(['done', 'canceled'])
    expect(url.searchParams.get('all')).toBe('true')
    expect(url.searchParams.get('chat')).toBe('chat:c1')
    expect(url.searchParams.get('limit')).toBe('20')
    expect(url.searchParams.get('cursor')).toBe('123:4')
  })

  it('listItems com all=false e sem status não manda esses campos de mais', async () => {
    const fetchMock = stub({ items: [], next_cursor: null })
    await listItems('b1', { all: false, status: [] })
    const url = new URL(sent(fetchMock).url as string, 'http://x')
    expect(url.searchParams.get('all')).toBe('false')
    expect(url.searchParams.has('status')).toBe(false)
  })

  it('getNeedsYouItems lê a rota global', async () => {
    const fetchMock = stub([])
    await getNeedsYouItems()
    expect(sent(fetchMock)).toMatchObject({ url: '/api/bot-items/needs-you', method: 'GET', maestro: '1' })
  })

  it('showItem codifica a referência e leva o after', async () => {
    let fetchMock = stub({ item: {}, events: [], more_after: null })
    await showItem('abc/1')
    expect(sent(fetchMock).url).toBe('/api/bot-items/abc%2F1')
    fetchMock = stub({ item: {}, events: [], more_after: null })
    await showItem(41, 'e50')
    expect(sent(fetchMock).url).toBe('/api/bot-items/41?after=e50')
  })

  it('commentItem envia o corpo como está, por POST', async () => {
    const fetchMock = stub({ item: {}, events: [], unchanged: false })
    const body = {
      text: 'ok', images: [{ media_type: 'image/png', data: 'AAA=' }], plain: true, answers: 'e7', skipped: ['a'], request_id: 'r1',
    }
    await commentItem('u1', body)
    expect(sent(fetchMock)).toMatchObject({ url: '/api/bot-items/u1/comments', method: 'POST', body, maestro: '1' })
  })

  it('setItemsStatus', async () => {
    const fetchMock = stub([])
    await setItemsStatus({ numbers: [1, 2], status: 'waiting', note: 'a revisão' })
    expect(sent(fetchMock)).toMatchObject({
      url: '/api/bot-items/status', method: 'POST', body: { numbers: [1, 2], status: 'waiting', note: 'a revisão' }, maestro: '1',
    })
  })

  it('cancelStaleItems manda o bot', async () => {
    const fetchMock = stub([])
    await cancelStaleItems('b1')
    expect(sent(fetchMock)).toMatchObject({ url: '/api/bot-items/stale-cancel', method: 'POST', body: { bot_id: 'b1' } })
  })

  it('snoozeItem manda o horário e o último evento visto; null desadia', async () => {
    let fetchMock = stub({ item: {}, events: [], unchanged: false })
    await snoozeItem('u1', { until: 1_800_000_000_000, seen_event: 'e9' })
    expect(sent(fetchMock)).toMatchObject({
      url: '/api/bot-items/u1/snooze', method: 'POST', body: { until: 1_800_000_000_000, seen_event: 'e9' },
    })
    fetchMock = stub({ item: {}, events: [], unchanged: false })
    await snoozeItem('u1', { until: null })
    expect(sent(fetchMock).body).toEqual({ until: null })
  })

  it('markItemsOpened devolve o cursor do servidor, sem corpo', async () => {
    const fetchMock = stub({ cursor: 33 })
    await expect(markItemsOpened('b1')).resolves.toEqual({ cursor: 33 })
    const call = sent(fetchMock)
    expect(call).toMatchObject({ url: '/api/bots/b1/items/opened', method: 'POST', maestro: '1' })
    expect(call.body).toBeUndefined()
  })

  it('um erro com detail {code, message} chega como ApiError com o código', async () => {
    stub({ detail: { code: 'item_changed', message: 'O item mudou.' } }, 409)
    await expect(snoozeItem('u1', { until: 1, seen_event: 'e1' })).rejects.toMatchObject({
      status: 409, message: 'O item mudou.', data: { code: 'item_changed' },
    })
  })
})

describe('imagem de comentário', () => {
  it('commentImageUrl é só o caminho, codificado', () => {
    expect(commentImageUrl('u 1', 'e41', 0)).toBe('/api/bot-items/u%201/events/e41/images/0')
  })

  it('fetchCommentImage lê em blob, com X-Maestro (a rota o exige)', async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => new Response(new Blob(['png'], { type: 'image/png' }), { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)
    const blob = await fetchCommentImage('u1', 'e41', 2)
    expect(blob).toBeInstanceOf(Blob)
    const [url, init] = fetchMock.mock.calls[0]!
    expect(url).toBe('/api/bot-items/u1/events/e41/images/2')
    expect((init?.headers as Record<string, string>)['X-Maestro']).toBe('1')
  })

  it('imagem que não existe é um ApiError 404', async () => {
    stub({ detail: { code: 'not_found', message: 'Imagem não encontrada.' } }, 404)
    await expect(fetchCommentImage('u1', 'e41', 9)).rejects.toMatchObject({ status: 404 })
  })
})
