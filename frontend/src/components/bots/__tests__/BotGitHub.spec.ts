import { afterEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount, RouterLinkStub } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { ref } from 'vue'
import { jsonResponse, makeBot, makeSession, routeFetch } from '../../../test/factories'
import { SESSION_ID_KEY } from '../../../stores/changesPanel'
import { useBotsStore } from '../../../stores/bots'
import { useSessionsStore } from '../../../stores/sessions'
import type { BotGitHubState } from '../../../types/api'
import NoticeBlock from '../../conversation/NoticeBlock.vue'
import BotGitHub from '../BotGitHub.vue'

enableAutoUnmount(afterEach)
afterEach(() => {
  vi.unstubAllGlobals()
  sessionStorage.clear()
})

const connected: BotGitHubState = { status: 'signed-in', login: 'ana', watching: { prs: 2, issues: 1, runs: 3, unknown: 4 } }
const disconnected: BotGitHubState = { ...connected, status: 'signed-out', login: null }
const button = (wrapper: Pick<ReturnType<typeof mount>, 'findAll'>, label: string) => wrapper.findAll('button').find((node) => node.text() === label)!

describe('GitHub do bot', () => {
  it('monta a oferta, copia, verifica sob demanda e envia ao mesmo chat uma única vez', async () => {
    const send = vi.fn((_init?: RequestInit) => jsonResponse({ queued: true }))
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/bots/b1/github': () => jsonResponse(disconnected),
      'GET /api/bots/b1/github?refresh=true': () => jsonResponse(connected),
      'POST /api/sessions/s1/messages': send,
    }))
    const writeText = vi.fn(async () => {})
    vi.stubGlobal('navigator', { userAgent: navigator.userAgent, clipboard: { writeText } })
    const pinia = createPinia()
    const sessions = useSessionsStore(pinia)
    sessions.botSessions.s1 = makeSession({ session_id: 's1', bot: { id: 'b1', name: 'Ana', color: '#000', mascot: 'owl', home: true } })
    const wrapper = mount(NoticeBlock, {
      props: { item: { type: 'notice', level: 'info', id: 'connector-offer:1', presentation: 'connector-offer', text: 'GitHub' } },
      global: { plugins: [pinia], provide: { [SESSION_ID_KEY as symbol]: ref('s1') } },
    })
    await flushPromises()
    expect(wrapper.text()).toContain('gh auth login')
    expect(wrapper.text()).not.toContain('Avisar o bot')
    await button(wrapper, 'Copiar comando').trigger('click')
    expect(writeText).toHaveBeenCalledExactlyOnceWith('gh auth login')
    await button(wrapper, 'Verificar de novo').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Conectado como @ana')
    await button(wrapper, 'Avisar o bot').trigger('click')
    await flushPromises()
    expect(JSON.parse(String(send.mock.calls[0]?.[0]?.body))).toMatchObject({ text: 'I signed in to GitHub (gh) now.' })
    expect(wrapper.text()).toContain('Bot avisado')
    expect(send).toHaveBeenCalledTimes(1)
  })

  it('abre conectada em um Home Chat conhecido pelos bots e mantém o texto de fallback fora dele', async () => {
    vi.stubGlobal('fetch', routeFetch({ 'GET /api/bots/b1/github': () => jsonResponse(connected) }))
    const pinia = createPinia()
    useBotsStore(pinia).bots = [makeBot({ id: 'b1', chat_session_id: 's1' })]
    const item = { type: 'notice', level: 'info', id: 'connector-offer:1', presentation: 'connector-offer', text: 'Oferta do GitHub' } as const
    const wrapper = mount(NoticeBlock, {
      props: { item },
      global: { plugins: [pinia], provide: { [SESSION_ID_KEY as symbol]: ref('s1') } },
    })
    await flushPromises()
    expect(wrapper.text()).toContain('Conectado como @ana')
    expect(wrapper.text()).not.toContain('Avisar o bot')
    expect(mount(NoticeBlock, { props: { item } }).text()).toBe('Oferta do GitHub')
  })

  it('avisa após login anterior à abertura e mantém a confirmação por cartão entre remontagens', async () => {
    let finishSend!: (response: Response) => void
    let finishCheck!: (response: Response) => void
    let finishMount!: (response: Response) => void
    let initialRead = true
    const send = vi.fn(() => new Promise<Response>((resolve) => { finishSend = resolve }))
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/bots/b1/github': () => initialRead
        ? jsonResponse(connected)
        : new Promise((resolve) => { finishMount = resolve }),
      'GET /api/bots/b1/github?refresh=true': () => new Promise((resolve) => { finishCheck = resolve }),
      'POST /api/sessions/s1/messages': send,
    }))
    const pinia = createPinia()
    const open = (id: string, connectedAtOffer = false, scope = pinia) => {
      useBotsStore(scope).bots = [makeBot({ id: 'b1', chat_session_id: 's1' })]
      return mount(NoticeBlock, {
        props: { item: {
          type: 'notice', level: 'info', id, text: 'GitHub', presentation: 'connector-offer',
          automation_card: { presentation: 'connector-offer', connectedAtOffer },
        } },
        global: { plugins: [scope], provide: { [SESSION_ID_KEY as symbol]: ref('s1') } },
      })
    }
    const wrapper = open('connector-offer:fora')
    await flushPromises()
    expect(button(wrapper, 'Avisar o bot').attributes('aria-disabled')).toBe('false')

    await button(wrapper, 'Verificar de novo').trigger('click')
    expect(button(wrapper, 'Avisar o bot').attributes('aria-disabled')).toBe('true')
    await button(wrapper, 'Avisar o bot').trigger('click')
    expect(send).not.toHaveBeenCalled()
    finishCheck(jsonResponse(connected))
    await flushPromises()

    initialRead = false
    wrapper.unmount()
    const next = open('connector-offer:fora')
    expect(button(next, 'Avisar o bot').attributes('aria-disabled')).toBe('true')
    await button(next, 'Avisar o bot').trigger('click')
    expect(send).not.toHaveBeenCalled()
    finishMount(jsonResponse(connected))
    await flushPromises()
    await button(next, 'Avisar o bot').trigger('click')
    expect(send).toHaveBeenCalledTimes(1)

    initialRead = true
    next.unmount()
    const duringSend = open('connector-offer:fora')
    await flushPromises()
    expect(button(duringSend, 'Avisar o bot').attributes('aria-disabled')).toBe('true')
    await button(duringSend, 'Avisar o bot').trigger('click')
    expect(send).toHaveBeenCalledTimes(1)
    finishSend(jsonResponse({ queued: true }))
    await flushPromises()
    expect(button(duringSend, 'Bot avisado').attributes('aria-disabled')).toBe('true')

    duringSend.unmount()
    const afterSend = open('connector-offer:fora', false, createPinia())
    const another = open('connector-offer:outra')
    const alreadyConnected = open('connector-offer:conectada', true)
    await flushPromises()
    expect(button(afterSend, 'Bot avisado').attributes('aria-disabled')).toBe('true')
    await button(afterSend, 'Bot avisado').trigger('click')
    expect(send).toHaveBeenCalledTimes(1)
    expect(button(another, 'Avisar o bot').attributes('aria-disabled')).toBe('false')
    expect(alreadyConnected.text()).not.toContain('Avisar o bot')
  })

  it('lembra uma oferta antiga aberta antes da conexão mesmo após recriar a store', async () => {
    let state: BotGitHubState = disconnected
    vi.stubGlobal('fetch', routeFetch({ 'GET /api/bots/b1/github': () => jsonResponse(state) }))
    const open = () => {
      const pinia = createPinia()
      useBotsStore(pinia).bots = [makeBot({ id: 'b1', chat_session_id: 's1' })]
      return mount(NoticeBlock, {
        props: { item: {
          type: 'notice', level: 'info', id: 'connector-offer:antiga', text: 'GitHub', presentation: 'connector-offer',
          automation_card: { presentation: 'connector-offer' },
        } },
        global: { plugins: [pinia], provide: { [SESSION_ID_KEY as symbol]: ref('s1') } },
      })
    }
    const beforeLogin = open()
    await flushPromises()
    expect(beforeLogin.text()).toContain('gh auth login')
    beforeLogin.unmount()
    state = connected
    const afterLogin = open()
    await flushPromises()
    expect(button(afterLogin, 'Avisar o bot').attributes('aria-disabled')).toBe('false')
  })

  it('trata a ausência da prop de origem como desconhecida em uma oferta aberta conectada', async () => {
    vi.stubGlobal('fetch', routeFetch({ 'GET /api/bots/b1/github': () => jsonResponse(connected) }))
    const wrapper = mount(BotGitHub, {
      props: { botId: 'b1', offerId: 'connector-offer:sem-origem', sessionId: 's1' },
      global: { plugins: [createPinia()] },
    })
    await flushPromises()
    expect(wrapper.text()).toContain('Conectado como @ana')
    expect(wrapper.text()).not.toContain('Avisar o bot')
  })

  it('oferece uma nova tentativa quando a consulta falha', async () => {
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/bots/b1/github': () => jsonResponse({}, 503),
      'GET /api/bots/b1/github?refresh=true': () => jsonResponse({ ...disconnected, status: 'unread' }),
    }))
    const wrapper = mount(BotGitHub, { props: { botId: 'b1' }, global: { plugins: [createPinia()], stubs: { RouterLink: RouterLinkStub } } })
    await flushPromises()
    expect(wrapper.text()).toContain('Não foi possível consultar a conexão com o GitHub.')
    await button(wrapper, 'Verificar de novo').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Confira o login no terminal com gh auth status.')
  })

  it('mostra as contagens, espera a primeira leitura e leva às automações do bot', async () => {
    vi.stubGlobal('fetch', routeFetch({ 'GET /api/bots/b1/github': () => jsonResponse(connected) }))
    const wrapper = mount(BotGitHub, { props: { botId: 'b1' }, global: { plugins: [createPinia()], stubs: { RouterLink: RouterLinkStub } } })
    await flushPromises()
    expect(wrapper.text()).toContain('2 PRs, 1 issue, 3 execuções')
    expect(wrapper.text()).toContain('4 PRs ou issues aguardam a primeira leitura')
    expect(wrapper.getComponent(RouterLinkStub).props('to')).toMatchObject({ query: { bot: 'b1' } })
    expect(wrapper.text()).not.toContain('Avisar o bot')
  })

  it('descarta a leitura antiga quando a verificação ou a troca de bot chega primeiro', async () => {
    let reply!: (response: Response) => void
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/bots/b1/github': () => new Promise((resolve) => { reply = resolve }),
      'GET /api/bots/b1/github?refresh=true': () => jsonResponse(connected),
    }))
    const wrapper = mount(BotGitHub, { props: { botId: 'b1' }, global: { plugins: [createPinia()], stubs: { RouterLink: RouterLinkStub } } })
    await button(wrapper, 'Verificar de novo').trigger('click')
    await flushPromises()
    reply(jsonResponse(disconnected))
    await flushPromises()
    expect(wrapper.text()).toContain('Conectado como @ana')
    let oldBot!: (response: Response) => void
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/bots/b1/github?refresh=true': () => new Promise((resolve) => { oldBot = resolve }),
      'GET /api/bots/b2/github': () => jsonResponse({ ...disconnected, status: 'missing' }),
    }))
    await button(wrapper, 'Verificar de novo').trigger('click')
    await wrapper.setProps({ botId: 'b2' })
    await flushPromises()
    oldBot(jsonResponse(connected))
    await flushPromises()
    expect(wrapper.text()).toContain('Instale o GitHub CLI')
    expect(wrapper.text()).not.toContain('@ana')
  })
})
