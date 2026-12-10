import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import BotItemView from '../BotItemView.vue'
import InboxItemPanel from '../../../inbox/InboxItemPanel.vue'
import { resetHeld } from '../../../../bots/itemAsk'
import { createAppRouter } from '../../../../router'
import { useBotItemsStore } from '../../../../stores/botItems'
import { useBotsStore } from '../../../../stores/bots'
import { jsonResponse, makeBot, makeBotItem, makeBotItemGroups, routeFetch } from '../../../../test/factories'
import type { BotItem, BotItemEvent, BotItemQuestionView } from '../../../../types/api'

// The page and the question are the real ones here (the other specs stub one of them): what the person does through the whole
// path, from the pick to the comment the backend gets, and what the screen says afterwards.

enableAutoUnmount(afterEach)

const T = 1_790_000_000_000
const colors = { prompt: 'Qual cor?', options: [{ label: 'Azul' }, { label: 'Verde' }] }
const sizes = { prompt: 'Qual tamanho?', options: [{ label: 'P' }, { label: 'G' }] }
const other = { prompt: 'Outra coisa?', options: [{ label: 'Sim' }, { label: 'Não' }] }
const ask = (eventId: string, decisions = [colors]): BotItemQuestionView => ({
  eventId, text: decisions.map((d) => d.prompt).join('\n'), gist: decisions[0]!.prompt, decisions, open: decisions.map((_, i) => i),
})

type Show = { item: BotItem; events: BotItemEvent[]; more_after: string | null }
let current: Show
let posted: Array<Record<string, unknown>>

beforeEach(() => {
  setActivePinia(createPinia())
  resetHeld()
  useBotsStore().bots = [makeBot({ id: 'b1', name: 'Ana' })]
  posted = []
  current = { item: makeBotItem({ uid: 'it1', status: 'needs_you', question: ask('e5') }), events: [], more_after: null }
  vi.stubGlobal('fetch', routeFetch({
    'GET /api/bot-items/it1': () => jsonResponse(current),
    'GET /api/bots/b1/items': () => jsonResponse(makeBotItemGroups()),
    'GET /api/bots': () => jsonResponse([makeBot({ id: 'b1', name: 'Ana' })]),
    'POST /api/bot-items/it1/comments': (init) => {
      const body = JSON.parse(String(init!.body))
      posted.push(body)
      // The answer is taken: the item goes on and the question is closed.
      current = {
        item: makeBotItem({ uid: 'it1', status: 'in_progress', question: null }),
        events: [{ id: 'e6', kind: 'commented', actor: { kind: 'owner' }, data: { text: body.text, answers: body.answers }, at: T }],
        more_after: null,
      }
      return jsonResponse({ item: current.item, events: current.events, unchanged: false })
    },
  }))
})
afterEach(() => {
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

async function mountView(host: HTMLElement = document.body) {
  const router = createAppRouter(createMemoryHistory())
  await router.push('/bots/b1?item=it1')
  await router.isReady()
  const wrapper = mount(BotItemView, { props: { uid: 'it1', botId: 'b1', stepper: false }, attachTo: host, global: { plugins: [router] } })
  await flushPromises()
  return wrapper
}
const hasNotice = (wrapper: { find: (s: string) => { exists: () => boolean } }) => wrapper.find('[data-test="ask-replaced"]').exists()
const keydown = (target: Element, key: string) => target.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }))

describe('a pergunta nova de um item já respondido (M1)', () => {
  it('uma pergunta respondida e aceita não volta como "ainda não enviada" quando o bot pergunta de novo', async () => {
    const wrapper = await mountView()
    await wrapper.get('[data-test="ask-option"]').trigger('click')
    await flushPromises()
    expect(posted).toHaveLength(1)
    expect(wrapper.find('[data-test="item-question"]').exists()).toBe(false)

    // The bot asks again, and the socket says the items changed.
    current = { item: makeBotItem({ uid: 'it1', status: 'needs_you', question: ask('e9', [other]) }), events: [], more_after: null }
    useBotItemsStore().touch('b1')
    await flushPromises()

    expect(wrapper.find('[data-test="item-question"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('Outra coisa?')
    expect(hasNotice(wrapper)).toBe(false)
    expect(wrapper.find('[data-test="ask-replaced-old"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('ainda não enviada')
  })

  it('a pergunta que sai sem resposta do dono (fechada pelo bot) também não deixa escolhas guardadas', async () => {
    // One of two decisions picked, not sent.
    current = { item: makeBotItem({ uid: 'it1', status: 'needs_you', question: ask('e5', [colors, sizes]) }), events: [], more_after: null }
    const wrapper = await mountView()
    await wrapper.get('[data-test="ask-option"]').trigger('click')
    // The bot closes the question by itself.
    current = { item: makeBotItem({ uid: 'it1', status: 'in_progress', question: null }), events: [], more_after: null }
    useBotItemsStore().touch('b1')
    await flushPromises()
    expect(wrapper.find('[data-test="item-question"]').exists()).toBe(false)
    current = { item: makeBotItem({ uid: 'it1', status: 'needs_you', question: ask('e9', [other]) }), events: [], more_after: null }
    useBotItemsStore().touch('b1')
    await flushPromises()
    expect(hasNotice(wrapper)).toBe(false)
  })

  it('a pergunta trocada com escolhas ainda não enviadas continua avisando (a troca sem passar por "sem pergunta")', async () => {
    current = { item: makeBotItem({ uid: 'it1', status: 'needs_you', question: ask('e5', [colors, sizes]) }), events: [], more_after: null }
    const wrapper = await mountView()
    await wrapper.get('[data-test="ask-option"]').trigger('click')
    current = { item: makeBotItem({ uid: 'it1', status: 'needs_you', question: ask('e9', [other]) }), events: [], more_after: null }
    useBotItemsStore().touch('b1')
    await flushPromises()
    expect(hasNotice(wrapper)).toBe(true)
    expect(wrapper.get('[data-test="ask-replaced-old"]').text()).toContain('Qual cor? → Azul')
    expect(posted).toEqual([])
  })

  it('o 409 item_changed da resposta: o aviso aparece e a escolha continua guardada', async () => {
    const wrapper = await mountView()
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/bot-items/it1': () => jsonResponse(current),
      'GET /api/bots/b1/items': () => jsonResponse(makeBotItemGroups()),
      'POST /api/bot-items/it1/comments': () => {
        current = { item: makeBotItem({ uid: 'it1', status: 'needs_you', question: ask('e9', [other]) }), events: [], more_after: null }
        return jsonResponse({ detail: { code: 'item_changed', message: 'O bot fez uma pergunta nova.' } }, 409)
      },
    }))
    await wrapper.get('[data-test="ask-option"]').trigger('click')
    await flushPromises()
    expect(hasNotice(wrapper)).toBe(true)
    expect(wrapper.get('[data-test="ask-replaced-old"]').text()).toContain('Azul')
  })
})

describe('as teclas 1 a n na página dentro de um painel (M2)', () => {
  it('o painel da Inbox: a tecla 1 envia a resposta', async () => {
    const router = createAppRouter(createMemoryHistory())
    await router.push('/inbox')
    await router.isReady()
    const wrapper = mount(InboxItemPanel, { props: { item: current.item }, attachTo: document.body, global: { plugins: [router] } })
    await flushPromises()
    const view = wrapper.get('[data-test="item-view"]').element as HTMLElement
    view.focus()
    keydown(view, '1')
    await flushPromises()
    expect(posted).toHaveLength(1)
    expect(posted[0]).toMatchObject({ text: 'Azul', answers: 'e5' })
  })

  it('a gaveta do bot (role="dialog"): a tecla 2 envia a segunda resposta', async () => {
    const drawer = document.createElement('div')
    drawer.setAttribute('role', 'dialog')
    drawer.setAttribute('aria-modal', 'true')
    document.body.appendChild(drawer)
    const wrapper = await mountView(drawer)
    keydown(wrapper.get('[data-test="item-view"]').element, '2')
    await flushPromises()
    expect(posted).toHaveLength(1)
    expect(posted[0]).toMatchObject({ text: 'Verde', answers: 'e5' })
  })

  it('um menu aberto dentro da página continua bloqueando a tecla', async () => {
    const wrapper = await mountView()
    const menu = document.createElement('div')
    menu.setAttribute('role', 'menu')
    document.body.appendChild(menu)
    keydown(wrapper.get('[data-test="item-view"]').element, '1')
    await flushPromises()
    expect(posted).toEqual([])
  })
})

describe('o envio parcial fecha as decisões abertas (M3)', () => {
  it('"Enviar" com uma de duas decisões respondidas manda a outra em skipped', async () => {
    current = { item: makeBotItem({ uid: 'it1', status: 'needs_you', question: ask('e5', [colors, sizes]) }), events: [], more_after: null }
    const wrapper = await mountView()
    await wrapper.get('[data-test="ask-option"]').trigger('click')
    await wrapper.get('[data-test="ask-footer-send"]').trigger('click')
    await flushPromises()
    expect(posted).toHaveLength(1)
    expect(posted[0]).toMatchObject({ text: 'Qual cor? → Azul', answers: 'e5', skipped: ['Qual tamanho?'] })
  })
})
