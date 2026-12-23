import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import { createAppRouter } from '../../router'
import { jsonResponse, makeBotItem, routeFetch } from '../../test/factories'
import { onItemLinkClick } from '../itemRoute'

const item = makeBotItem({ uid: 'item_b', number: 2, owner: { botId: 'b1', name: 'Ana' } })

beforeEach(() => {
  setActivePinia(createPinia())
  vi.stubGlobal('fetch', routeFetch({
    'GET /api/bot-items/2': () => jsonResponse({ item, events: [], more_after: null }),
    'GET /api/bot-items/9': () => jsonResponse({ detail: { code: 'not_found', message: 'Não existe.' } }, 404),
  }))
})
afterEach(() => vi.unstubAllGlobals())

describe('endereço de um item pelo número', () => {
  it('abre o item na página do bot dono', async () => {
    const router = createAppRouter(createMemoryHistory())
    await router.push('/itens/2')
    expect(router.currentRoute.value).toMatchObject({ name: 'bot', params: { id: 'b1' }, query: { item: 'item_b' } })
  })

  it('na página do mesmo bot, mantém o chat aberto e sai das configurações', async () => {
    const router = createAppRouter(createMemoryHistory())
    await router.push('/bots/b1?chat=lateral&panel=settings&section=memory')
    await router.push('/itens/2')
    expect(router.currentRoute.value.path).toBe('/bots/b1')
    expect(router.currentRoute.value.query).toEqual({ chat: 'lateral', item: 'item_b' })
  })

  it('vindo de outro bot, não leva o chat dele', async () => {
    const router = createAppRouter(createMemoryHistory())
    await router.push('/bots/b2?chat=lateral')
    await router.push('/itens/2')
    expect(router.currentRoute.value.fullPath).toBe('/bots/b1?item=item_b')
  })

  it('item que não existe: na página do bot, o painel diz isso; fora dela, vai para o Início', async () => {
    const router = createAppRouter(createMemoryHistory())
    await router.push('/bots/b1?chat=lateral')
    await router.push('/itens/9')
    expect(router.currentRoute.value.fullPath).toBe('/bots/b1?chat=lateral&item=9')
    const other = createAppRouter(createMemoryHistory())
    await other.push('/itens/9')
    expect(other.currentRoute.value.path).toBe('/inicio')
  })
})

describe('clique num link de item', () => {
  function click(html: string, init: MouseEventInit = {}) {
    const root = document.createElement('div')
    root.innerHTML = html
    document.body.append(root)
    const push = vi.fn()
    const listener = (event: MouseEvent) => onItemLinkClick(event, push)
    root.addEventListener('click', listener)
    const event = new MouseEvent('click', { bubbles: true, cancelable: true, button: 0, ...init })
    root.querySelector('b')!.dispatchEvent(event)
    root.remove()
    return { push, event }
  }
  const LINK = '<a href="/itens/2" data-item-link><b>Busca</b></a>'

  it('navega dentro do app, sem recarregar', () => {
    const { push, event } = click(LINK)
    expect(push).toHaveBeenCalledWith('/itens/2')
    expect(event.defaultPrevented).toBe(true)
  })

  it('com Ctrl ou ⌘ deixa o navegador abrir outra aba', () => {
    for (const init of [{ ctrlKey: true }, { metaKey: true }, { shiftKey: true }]) {
      const { push, event } = click(LINK, init)
      expect(push).not.toHaveBeenCalled()
      expect(event.defaultPrevented).toBe(false)
    }
  })

  it('não toca nos outros links', () => {
    expect(click('<a href="https://exemplo.com"><b>x</b></a>').push).not.toHaveBeenCalled()
  })
})
