import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory, createRouter, type Router } from 'vue-router'
import BotTidyReview from '../BotTidyReview.vue'
import { useBotRoutinesStore } from '../../../../stores/botRoutines'
import { useNoticeStore } from '../../../../stores/notice'
import { jsonResponse, makeTidySummary, makeTidyUpView, routeFetch } from '../../../../test/factories'
import type { TidyUpView } from '../../../../types/botRoutines'

enableAutoUnmount(afterEach)

const at = (day: number, hour: number, minute = 0) => new Date(2026, 10, day, hour, minute).getTime()

// The example of the reference: what a tidy-up learned and did.
const EXAMPLE = makeTidySummary({
  at: at(4, 4, 10),
  tookMs: 180_000,
  chats: 3,
  rowId: 7,
  learned: ['Prefere respostas curtas', 'Usa o fuso de São Paulo'],
  merged: 4,
  replaced: ['O prazo do projeto agora é dezembro'],
  filed: [{ topic: 'projeto-loja', count: 6 }, { topic: 'contatos', count: 1 }],
  moved: 2,
})

let pinia: Pinia
let router: Router
let view: TidyUpView
let undoBody: unknown
let undoAnswer: () => Response
let reads: number

function stubBackend() {
  vi.stubGlobal('fetch', routeFetch({
    'GET /api/bots/b1/up-next': () => jsonResponse(null),
    'GET /api/bots/b1/tidy-up': () => { reads++; return jsonResponse({ tidyUp: view }) },
    'POST /api/bots/b1/tidy-up/undo': (init) => { undoBody = JSON.parse(String(init?.body)); return undoAnswer() },
  }))
}

async function mountReview(fromChat = false) {
  const wrapper = mount(BotTidyReview, { props: { botId: 'b1', fromChat }, global: { plugins: [pinia, router] }, attachTo: document.body })
  await flushPromises()
  return wrapper
}

const q = (selector: string) => document.body.querySelector<HTMLElement>(selector)
const qa = (selector: string) => [...document.body.querySelectorAll<HTMLElement>(selector)]
const texts = (selector: string) => qa(selector).map((el) => el.textContent?.trim())

beforeEach(async () => {
  pinia = createPinia()
  setActivePinia(pinia)
  router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/', component: { template: '<div />' } }, { path: '/bots/:id', name: 'bot', component: { template: '<div />' } }],
  })
  await router.push('/')
  document.body.innerHTML = ''
  view = makeTidyUpView({ last: EXAMPLE })
  undoBody = undefined
  undoAnswer = () => jsonResponse({ undone: true, tidyUp: makeTidyUpView({ last: { ...EXAMPLE, undone: true } }) })
  reads = 0
  stubBackend()
})
afterEach(() => vi.unstubAllGlobals())

describe('BotTidyReview: conteúdo', () => {
  it('lê a última arrumação ao abrir', async () => {
    await mountReview()
    expect(reads).toBe(1)
    expect(q('[role="dialog"]')).not.toBeNull()
  })

  it('título "desta noite" às 04:10 e "Última" às 10:00', async () => {
    await mountReview()
    expect(q('[data-test="review-title"]')?.textContent).toBe('Arrumação desta noite')
    document.body.innerHTML = ''
    view = makeTidyUpView({ last: { ...EXAMPLE, at: at(4, 10, 0) } })
    await mountReview()
    expect(q('[data-test="review-title"]')?.textContent).toBe('Última arrumação')
  })

  it('subtítulo com a data, as conversas e os minutos', async () => {
    await mountReview()
    expect(q('[data-test="review-subtitle"]')?.textContent).toBe('4 nov · leu 3 conversas · levou 3 min')
    document.body.innerHTML = ''
    view = makeTidyUpView({ last: { ...EXAMPLE, chats: 1, tookMs: 1000 } })
    await mountReview()
    expect(q('[data-test="review-subtitle"]')?.textContent).toBe('4 nov · leu 1 conversa · levou 1 min')
  })

  it('o grupo "Aprendido nas conversas" tem um fato por linha', async () => {
    await mountReview()
    expect(q('[data-test="review-learned-title"]')?.textContent).toBe('Aprendido nas conversas')
    expect(texts('[data-test="review-learned"] li')).toEqual(['Prefere respostas curtas', 'Usa o fuso de São Paulo'])
  })

  it('o grupo "Arrumado" tem juntou, substituído, guardou por tópico e moveu', async () => {
    await mountReview()
    expect(q('[data-test="review-tidied-title"]')?.textContent).toBe('Arrumado')
    expect(texts('[data-test="review-tidied"] li')).toEqual([
      'Juntou 4 linhas repetidas',
      'Marcou como substituído: O prazo do projeto agora é dezembro',
      'Guardou 6 linhas em memory/projeto-loja.md',
      'Guardou 1 linha em memory/contatos.md',
      'Moveu 2 linhas antigas para memory/archive.md',
    ])
  })

  it('o singular de juntou e moveu', async () => {
    view = makeTidyUpView({ last: { ...EXAMPLE, merged: 1, moved: 1, replaced: [], filed: [] } })
    await mountReview()
    expect(texts('[data-test="review-tidied"] li')).toEqual(['Juntou 1 linha repetida', 'Moveu 1 linha antiga para memory/archive.md'])
  })

  it('grupos vazios não aparecem', async () => {
    view = makeTidyUpView({ last: makeTidySummary({ at: at(4, 4, 10), learned: ['Só isto'] }) })
    await mountReview()
    expect(q('[data-test="review-learned"]')).not.toBeNull()
    expect(q('[data-test="review-tidied"]')).toBeNull()
    expect(q('[data-test="review-tidied-title"]')).toBeNull()
    view = makeTidyUpView({ last: makeTidySummary({ at: at(4, 4, 10), merged: 2 }) })
    document.body.innerHTML = ''
    await mountReview()
    expect(q('[data-test="review-learned"]')).toBeNull()
    expect(q('[data-test="review-learned-title"]')).toBeNull()
  })
})

describe('BotTidyReview: rodapé e botões', () => {
  it('mostra a nota do Desfazer, com o foco inicial em Concluído', async () => {
    await mountReview()
    expect(q('[data-test="review-note"]')?.textContent).toBe('Desfazer devolve o MEMORY.md ao que era antes desta arrumação, tudo de uma vez. As cópias nos arquivos de tópico e no arquivo morto ficam.')
    expect(q('[data-test="review-undo"]')?.textContent).toBe('Desfazer arrumação')
    expect(document.activeElement).toBe(q('[data-test="review-done"]'))
    expect(q('[data-test="review-done"]')?.textContent).toBe('Concluído')
  })

  it('"Abrir o histórico" só aparece com fromChat e leva às configurações, na Memória com o Histórico aberto', async () => {
    await mountReview(false)
    expect(q('[data-test="review-open-history"]')).toBeNull()
    document.body.innerHTML = ''
    const wrapper = await mountReview(true)
    expect(q('[data-test="review-open-history"]')?.textContent).toBe('Abrir o histórico')
    q('[data-test="review-open-history"]')!.click()
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/bots/b1?panel=settings&section=memory-history')
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('Concluído e Esc fecham', async () => {
    const wrapper = await mountReview()
    q('[data-test="review-done"]')!.click()
    expect(wrapper.emitted('close')).toHaveLength(1)
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    expect(wrapper.emitted('close')).toHaveLength(2)
  })
})

describe('BotTidyReview: Desfazer', () => {
  it('desfaz pela linha do Histórico e o rodapé vira "Desfeito"', async () => {
    const wrapper = await mountReview()
    q('[data-test="review-undo"]')!.click()
    await flushPromises()
    expect(undoBody).toEqual({ rowId: 7 })
    expect(q('[data-test="review-note"]')?.textContent).toBe('Desfeito: o MEMORY.md voltou ao que era antes desta arrumação.')
    expect(q('[data-test="review-undo"]')?.hasAttribute('disabled')).toBe(true)
    expect(wrapper.emitted('close')).toBeUndefined()
  })

  it('já desfeito ou sem linha do Histórico: desabilitado', async () => {
    view = makeTidyUpView({ last: { ...EXAMPLE, undone: true } })
    await mountReview()
    expect(q('[data-test="review-undo"]')?.hasAttribute('disabled')).toBe(true)
    expect(q('[data-test="review-note"]')?.textContent).toBe('Desfeito: o MEMORY.md voltou ao que era antes desta arrumação.')
    document.body.innerHTML = ''
    view = makeTidyUpView({ last: { ...EXAMPLE, rowId: null } })
    await mountReview()
    expect(q('[data-test="review-undo"]')?.hasAttribute('disabled')).toBe(true)
  })

  it('durante o pedido fica desabilitado', async () => {
    let answer!: (response: Response) => void
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/bots/b1/up-next': () => jsonResponse(null),
      'GET /api/bots/b1/tidy-up': () => jsonResponse({ tidyUp: view }),
      'POST /api/bots/b1/tidy-up/undo': () => new Promise<Response>((resolve) => { answer = resolve }) as unknown as Response,
    }))
    await mountReview()
    q('[data-test="review-undo"]')!.click()
    await flushPromises()
    expect(q('[data-test="review-undo"]')?.hasAttribute('disabled')).toBe(true)
    answer(jsonResponse({ undone: false, tidyUp: view, message: 'O MEMORY.md mudou depois da arrumação.' }))
    await flushPromises()
    expect(q('[data-test="review-undo"]')?.hasAttribute('disabled')).toBe(false)
  })

  it('o message do backend vai para o aviso e o diálogo continua aberto', async () => {
    undoAnswer = () => jsonResponse({ undone: false, tidyUp: view, message: 'O MEMORY.md mudou depois da arrumação.' })
    const wrapper = await mountReview()
    q('[data-test="review-undo"]')!.click()
    await flushPromises()
    expect(useNoticeStore(pinia).message).toBe('O MEMORY.md mudou depois da arrumação.')
    expect(q('[role="dialog"]')).not.toBeNull()
    expect(wrapper.emitted('close')).toBeUndefined()
    expect(q('[data-test="review-note"]')?.textContent).toContain('Desfazer devolve')
  })

  it('recusa sem texto usa "Não foi possível desfazer a arrumação."', async () => {
    undoAnswer = () => jsonResponse({ undone: false, tidyUp: view })
    await mountReview()
    q('[data-test="review-undo"]')!.click()
    await flushPromises()
    expect(useNoticeStore(pinia).message).toBe('Não foi possível desfazer a arrumação.')
  })

  it('erro do pedido vai para o aviso', async () => {
    undoAnswer = () => jsonResponse({ detail: { code: 'bot_memory_undo_stale', message: 'Uma arrumação mais nova ocupou o lugar.' } }, 409)
    await mountReview()
    q('[data-test="review-undo"]')!.click()
    await flushPromises()
    expect(useNoticeStore(pinia).message).toBe('Uma arrumação mais nova ocupou o lugar.')
    expect(q('[role="dialog"]')).not.toBeNull()
  })

  it('a leitura do início, que chega depois do Desfazer, não desfaz o "Desfeito"', async () => {
    const slow: Array<() => void> = []
    const old = view
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/bots/b1/up-next': () => new Promise<Response>((resolve) => { slow.push(() => resolve(jsonResponse(null))) }) as unknown as Response,
      'GET /api/bots/b1/tidy-up': () => new Promise<Response>((resolve) => { slow.push(() => resolve(jsonResponse({ tidyUp: old }))) }) as unknown as Response,
      'POST /api/bots/b1/tidy-up/undo': () => jsonResponse({ undone: true, tidyUp: makeTidyUpView({ last: { ...EXAMPLE, undone: true } }) }),
    }))
    useBotRoutinesStore(pinia).tidy = { b1: old }
    await mountReview()
    expect(slow).toHaveLength(2)
    q('[data-test="review-undo"]')!.click()
    await flushPromises()
    expect(q('[data-test="review-note"]')?.textContent).toContain('Desfeito')
    slow.forEach((release) => release())
    await flushPromises()
    expect(q('[data-test="review-note"]')?.textContent).toContain('Desfeito')
    expect(q('[data-test="review-undo"]')?.hasAttribute('disabled')).toBe(true)
  })

  it('segue o resumo que o store guarda depois de desfazer', async () => {
    await mountReview()
    useBotRoutinesStore(pinia).tidy = { b1: makeTidyUpView({ last: { ...EXAMPLE, undone: true } }) }
    await flushPromises()
    expect(q('[data-test="review-note"]')?.textContent).toContain('Desfeito')
  })
})
