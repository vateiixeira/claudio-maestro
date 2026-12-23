import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import BotStartTab from '../BotStartTab.vue'
import { createAppRouter } from '../../../router'
import { clockNow, useMinuteClock } from '../../../minuteClock'
import { useAutomationsStore } from '../../../stores/automations'
import { useBotRoutinesStore } from '../../../stores/botRoutines'
import { useBotsStore } from '../../../stores/bots'
import { useSessionsStore } from '../../../stores/sessions'
import {
  jsonResponse, makeAutomation, makeAutomationRun, makeBot, makeBotItem, makeBotItemGroups, makeBotOverview, makeSession, makeUpNext, routeFetch,
} from '../../../test/factories'
import type { BotPending } from '../../../types/api'

enableAutoUnmount(afterEach)

let pinia: Pinia
let bot = makeBot({ id: 'b1', name: 'Ana' })
let calls: Array<{ key: string; body: unknown }> = []
let extra: Record<string, () => Response> = {}
let itemGroups = makeBotItemGroups()

function pending(overrides: Partial<BotPending>): BotPending {
  return { sessionId: 'home1', kind: 'permission', tool: 'Bash', plan: false, title: 'Home Chat', source: 'chat', chatId: 'home1', ...overrides }
}

function stubBackend() {
  const note = (key: string, make: (body: unknown) => Response) => (init?: RequestInit) => {
    const body = init?.body ? JSON.parse(String(init.body)) : undefined
    calls.push({ key, body })
    return make(body)
  }
  vi.stubGlobal('fetch', routeFetch({
    'PATCH /api/bots/b1': note('patch', (body) => jsonResponse({ ...bot, ...(body as object) })),
    'POST /api/bots/b1/pause': note('pause', () => jsonResponse({ ...bot, paused: true })),
    'POST /api/bots/b1/resume': note('resume', () => jsonResponse({ ...bot, paused: false })),
    'GET /api/bots/b1/items': () => jsonResponse(itemGroups),
    'POST /api/bots/b1/items/opened': () => jsonResponse({ cursor: 1 }),
    ...Object.fromEntries(Object.entries(extra).map(([key, make]) => [key, note(key, () => make())])),
  }))
}

async function mountTab(overview = makeBotOverview({ botId: 'b1' }), path = '/bots/b1') {
  const store = useBotsStore(pinia)
  store.bots = [bot]
  store.loaded = true
  store.overview = { b1: overview }
  const router = createAppRouter(createMemoryHistory())
  await router.push(path)
  await router.isReady()
  const wrapper = mount(BotStartTab, { props: { bot }, global: { plugins: [pinia, router] } })
  await flushPromises()
  return { wrapper, router, store }
}

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  bot = makeBot({ id: 'b1', name: 'Ana', mascot: 'A1', color: '#b3dbf4' })
  calls = []
  extra = {}
  itemGroups = makeBotItemGroups()
  localStorage.clear()
  stubBackend()
})
afterEach(() => vi.unstubAllGlobals())

describe('painel Início: Espera você', () => {
  it('sem pendências nem itens mostra "Nenhum item espera você" e o quadro dos itens', async () => {
    const { wrapper } = await mountTab()
    expect(wrapper.text()).toContain('Nenhum item espera você')
    expect(wrapper.find('[data-test="needs-row"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="bot-items-slot"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="bot-items-board"]').exists()).toBe(true)
  })

  it('com pendências o título "Espera você" fica no topo e o "Nenhum item espera você" some', async () => {
    const { wrapper } = await mountTab(makeBotOverview({ botId: 'b1', needsYou: 1, pending: [pending({})] }))
    expect(wrapper.get('#bot-needs-title').text()).toBe('Espera você')
    expect(wrapper.find('[data-test="items-all-clear"]').exists()).toBe(false)
  })

  it('antes de o resumo do bot chegar não diz "Nenhum item espera você"', async () => {
    const { wrapper, store } = await mountTab()
    store.overview = {}
    await wrapper.vm.$nextTick()
    await flushPromises()
    expect(wrapper.find('[data-test="items-all-clear"]').exists()).toBe(false)
  })

  it('os itens Espera você vêm logo abaixo das pendências, no quadro', async () => {
    itemGroups = makeBotItemGroups({ needs_you: [makeBotItem({ uid: 'u1', number: 1, title: 'Decidir o preço', status: 'needs_you' })] })
    const { wrapper } = await mountTab(makeBotOverview({ botId: 'b1', needsYou: 1, pending: [pending({})] }))
    const html = wrapper.html()
    expect(html.indexOf('data-test="needs-row"')).toBeLessThan(html.indexOf('Decidir o preço'))
    expect(wrapper.get('[data-test="bot-items-board"]').text()).toContain('Decidir o preço')
    // One section: the title of the pendings, no second header for the items (the other heading is the Automações group).
    expect(wrapper.findAll('h3').map((heading) => heading.text())).toEqual(['Espera você', 'Automações'])
    expect(wrapper.findAll('[data-test="group-toggle"]')).toHaveLength(0)
    expect(wrapper.find('[data-test="items-all-clear"]').exists()).toBe(false)
  })

  it('monta a linha de uma permissão com a ferramenta, no chat do bot, e abre o chat', async () => {
    const { wrapper, router } = await mountTab(makeBotOverview({
      botId: 'b1', needsYou: 1, pending: [pending({ tool: 'Bash', chatId: 'side1', sessionId: 'side1' })],
    }))
    const row = wrapper.get('[data-test="needs-row"]')
    expect(row.text()).toContain('Pede permissão para Bash')
    expect(row.text()).toContain('Na sua conversa com Ana')
    expect(wrapper.text()).not.toContain('Nenhum item espera você')
    await row.get('[data-test="needs-open"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/bots/b1')
    expect(router.currentRoute.value.query.chat).toBe('side1')
  })

  describe('conversas que o cabeçalho conta', () => {
    const ofBot = { id: 'b1', name: 'Ana', mascot: 'A1', color: '#b3dbf4', home: false }
    function hold(...sessions: Array<Parameters<typeof makeSession>[0]>) {
      const store = useSessionsStore(pinia)
      for (const fields of sessions) {
        const session = makeSession({ bot: ofBot, ...fields })
        store.botSessions[session.session_id] = session
      }
    }

    it('uma conversa com resposta não lida ganha a linha dela, e abre', async () => {
      hold({ session_id: 'run4', title: 'Ronda de erros run 4', unread: true }, { session_id: 'run5', title: 'Ronda de erros run 5' })
      const { wrapper, router } = await mountTab()
      expect(wrapper.get('[data-test="bot-state-line"]').text()).toBe('1 espera você')
      const rows = wrapper.findAll('[data-test="needs-row"]')
      expect(rows).toHaveLength(1)
      expect(rows[0]!.text()).toContain('Tem uma resposta nova')
      expect(rows[0]!.text()).toContain('Ronda de erros run 4')
      expect(wrapper.find('[data-test="items-all-clear"]').exists()).toBe(false)
      await rows[0]!.get('[data-test="needs-open"]').trigger('click')
      await flushPromises()
      expect(router.currentRoute.value.query.chat).toBe('run4')
    })

    it('some quando a conversa é lida', async () => {
      hold({ session_id: 'run4', unread: true })
      const { wrapper } = await mountTab()
      hold({ session_id: 'run4', unread: false })
      await flushPromises()
      expect(wrapper.find('[data-test="needs-row"]').exists()).toBe(false)
      expect(wrapper.find('[data-test="items-all-clear"]').exists()).toBe(true)
    })

    it('a conversa que já aparece com um pedido não se repete', async () => {
      hold({ session_id: 'home1', unread: true, state: 'awaiting_decision', pending_kind: 'tool' })
      const { wrapper } = await mountTab(makeBotOverview({ botId: 'b1', pending: [pending({})] }))
      expect(wrapper.findAll('[data-test="needs-row"]')).toHaveLength(1)
      expect(wrapper.get('[data-test="needs-row"]').text()).toContain('Pede permissão para Bash')
    })

    it('uma ronda de automação que parou com erro não entra em "Espera você"; com um pedido, entra', async () => {
      const run = (number: number) => ({ automation_id: 'a1', run_id: `r${number}`, run_number: number })
      hold(
        { session_id: 'run4', title: 'Ronda de erros run 4', state: 'error', automation_run: run(4) },
        { session_id: 'run5', title: 'Ronda de erros run 5', state: 'awaiting_decision', pending_kind: 'tool', automation_run: run(5) },
      )
      const { wrapper } = await mountTab()
      const rows = wrapper.findAll('[data-test="needs-row"]')
      expect(rows).toHaveLength(1)
      expect(rows[0]!.text()).toContain('Ronda de erros run 5')
      expect(wrapper.get('[data-test="bot-state-line"]').text()).toBe('1 espera você')
    })

    it('a que parou com erro diz isso, e a principal leva o nome dela', async () => {
      hold({ session_id: 'home1', title: 'Home Chat', state: 'error', bot: { ...ofBot, home: true } })
      const { wrapper } = await mountTab()
      expect(wrapper.get('[data-test="needs-row"]').text()).toContain('Parou com erro')
      expect(wrapper.get('[data-test="needs-row"]').text()).toContain('Conversa principal')
    })
  })

  it('permissão sem ferramenta diz "Pede sua permissão"', async () => {
    const { wrapper } = await mountTab(makeBotOverview({
      botId: 'b1', needsYou: 1, pending: [pending({ tool: null, plan: true })],
    }))
    expect(wrapper.get('[data-test="needs-row"]').text()).toContain('Pede sua permissão')
  })

  it('pergunta diz "Tem uma pergunta para você"', async () => {
    const { wrapper } = await mountTab(makeBotOverview({
      botId: 'b1', needsYou: 1, pending: [pending({ kind: 'question', tool: null })],
    }))
    expect(wrapper.get('[data-test="needs-row"]').text()).toContain('Tem uma pergunta para você')
  })

  it('pendência de um worker nomeia o worker e abre a conversa dele', async () => {
    const { wrapper, router } = await mountTab(makeBotOverview({
      botId: 'b1', needsYou: 1,
      pending: [pending({ sessionId: 'w1', title: 'Corrigir login', source: 'worker', chatId: 'home1' })],
    }))
    const row = wrapper.get('[data-test="needs-row"]')
    expect(row.text()).toContain('Ajudante: Corrigir login')
    await row.get('[data-test="needs-open"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/sessions/w1')
  })

  it('duas permissões iguais da mesma sessão ficam em duas linhas, sem chave repetida', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    const { wrapper } = await mountTab(makeBotOverview({ botId: 'b1', needsYou: 2, pending: [pending({}), pending({})] }))
    expect(wrapper.findAll('[data-test="needs-row"]')).toHaveLength(2)
    expect(warn).not.toHaveBeenCalled()
    warn.mockRestore()
  })

  it('uma linha por pendência', async () => {
    const { wrapper } = await mountTab(makeBotOverview({
      botId: 'b1', needsYou: 2,
      pending: [pending({}), pending({ sessionId: 's2', kind: 'question', tool: null, chatId: 's2' })],
    }))
    expect(wrapper.findAll('[data-test="needs-row"]')).toHaveLength(2)
  })
})

describe('painel Início: cabeçalho', () => {
  it('troca o mascote e a cor pelo updateBot', async () => {
    const { wrapper } = await mountTab()
    expect(wrapper.find('[data-test="mascot-option"]').exists()).toBe(false)
    await wrapper.get('[data-test="bot-picture"]').trigger('click')
    await flushPromises()
    await wrapper.findAll('[data-test="mascot-option"]')[2]!.trigger('click')
    await flushPromises()
    expect(calls.find((call) => call.key === 'patch')!.body).toEqual({ mascot: 'D1', color: '#b3dbf4' })
    await wrapper.findAll('[data-test="color-option"]')[2]!.trigger('click')
    await flushPromises()
    expect(calls.filter((call) => call.key === 'patch')[1]!.body).toEqual({ mascot: 'D1', color: '#c9b8e8' })
  })

  it('o nome grava com Enter e Esc cancela', async () => {
    const { wrapper, store } = await mountTab()
    await wrapper.get('[data-test="bot-name"]').trigger('click')
    const input = wrapper.get('[data-test="bot-name-input"]')
    await input.setValue('Bia')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(calls.find((call) => call.key === 'patch')!.body).toEqual({ name: 'Bia' })
    expect(store.byId('b1')!.name).toBe('Bia')
    expect(wrapper.find('[data-test="bot-name-input"]').exists()).toBe(false)

    calls = []
    await wrapper.get('[data-test="bot-name"]').trigger('click')
    const second = wrapper.get('[data-test="bot-name-input"]')
    await second.setValue('Outro')
    await second.trigger('keydown', { key: 'Escape' })
    await flushPromises()
    expect(calls).toHaveLength(0)
    expect(wrapper.find('[data-test="bot-name-input"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="bot-name"]').text()).toBe('Bia')
  })

  it('nome repetido mostra a mensagem do backend e mantém o campo aberto', async () => {
    extra['PATCH /api/bots/b1'] = () => jsonResponse({ detail: { code: 'invalid_argument', message: 'Já existe outro bot com esse nome.' } }, 400)
    stubBackend()
    const { wrapper } = await mountTab()
    await wrapper.get('[data-test="bot-name"]').trigger('click')
    const input = wrapper.get('[data-test="bot-name-input"]')
    await input.setValue('Beto')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(wrapper.get('[data-test="bot-start-error"]').text()).toBe('Já existe outro bot com esse nome.')
    expect(wrapper.find('[data-test="bot-name-input"]').exists()).toBe(true)
  })

  it('a linha de estado segue a prioridade: pausado, espera você, respondendo, trabalhando, disponível', async () => {
    const lineOf = async (overview: ReturnType<typeof makeBotOverview>, paused = false) => {
      bot = makeBot({ id: 'b1', name: 'Ana', paused, description: 'Cuida da loja.' })
      const { wrapper } = await mountTab(overview)
      return wrapper.get('[data-test="bot-state-line"]').text()
    }
    expect(await lineOf(makeBotOverview({ botId: 'b1', needsYou: 3 }), true)).toBe('Pausado')
    expect(await lineOf(makeBotOverview({ botId: 'b1', needsYou: 3 }))).toBe('3 esperam você')
    expect(await lineOf(makeBotOverview({ botId: 'b1', replying: true }))).toBe('Respondendo')
    expect(await lineOf(makeBotOverview({ botId: 'b1', working: 2 }))).toBe('2 trabalhando')
    expect(await lineOf(makeBotOverview({ botId: 'b1' }))).toBe('Disponível')
  })

  describe('linha de estado com automações', () => {
    const NOW = new Date(2026, 11, 16, 10, 0, 0).getTime()

    async function lineWith(automations: ReturnType<typeof makeAutomation>[], overview = makeBotOverview({ botId: 'b1' }), paused = false) {
      bot = makeBot({ id: 'b1', name: 'Ana', paused })
      useMinuteClock()
      clockNow.value = NOW
      const automationsStore = useAutomationsStore(pinia)
      automationsStore.automations = automations
      automationsStore.loaded = true
      const { wrapper } = await mountTab(overview)
      return wrapper.get('[data-test="bot-state-line"]').text()
    }

    it('com uma automação rodando diz "Rodando nome", mesmo trabalhando', async () => {
      const running = makeAutomation({ name: 'Resumo', lastRun: makeAutomationRun({ status: 'dispatched' }) })
      expect(await lineWith([running], makeBotOverview({ botId: 'b1', working: 1 }))).toBe('Rodando Resumo')
    })

    it('ocioso com a próxima automação do dia', async () => {
      const next = makeAutomation({ name: 'Resumo', nextRunAt: new Date(2026, 11, 16, 18, 30, 0).getTime() })
      expect(await lineWith([next])).toBe('Disponível, próximo 18:30, Resumo')
    })

    it('ocioso sem horário à vista', async () => {
      expect(await lineWith([makeAutomation({ enabled: false })])).toBe('Disponível')
    })

    describe('com a ronda', () => {
      async function lineWithLook(state: Parameters<typeof makeUpNext>[0], automations: ReturnType<typeof makeAutomation>[] = []) {
        useBotRoutinesStore(pinia).upNext = { b1: makeUpNext(state) }
        return lineWith(automations)
      }

      it('rodando diz "Rodando Ronda", sem nenhuma automação', async () => {
        expect(await lineWithLook({ running: true })).toBe('Rodando Ronda')
      })

      it('ocioso com o próximo look, quando vem antes da próxima automação', async () => {
        const next = makeAutomation({ name: 'Resumo', nextRunAt: new Date(2026, 11, 16, 18, 30, 0).getTime() })
        expect(await lineWithLook({ nextAt: new Date(2026, 11, 16, 12, 0, 0).getTime() }, [next])).toBe('Disponível, próximo 12h, Ronda')
      })

      it('sem horário nem rodando, a linha continua a de antes', async () => {
        expect(await lineWithLook({})).toBe('Disponível')
      })
    })

    it('sem automações a linha continua a de antes', async () => {
      expect(await lineWith([makeAutomation({ bot: { botId: 'b2', runsIn: 'new', resultsTo: 'chat' } })])).toBe('Disponível')
    })

    it('pausado e "espera você" continuam na frente', async () => {
      const running = makeAutomation({ lastRun: makeAutomationRun({ status: 'dispatched' }) })
      expect(await lineWith([running], makeBotOverview({ botId: 'b1' }), true)).toBe('Pausado')
      expect(await lineWith([running], makeBotOverview({ botId: 'b1', needsYou: 2 }))).toBe('2 esperam você')
    })

    it('o grupo Automações aparece depois do quadro dos itens', async () => {
      const { wrapper } = await mountTab()
      const html = wrapper.html()
      expect(html.indexOf('data-test="bot-automations"')).toBeGreaterThan(html.indexOf('data-test="bot-items-board"'))
    })
  })

  it('as configurações não têm mais botão aqui: elas são uma aba do painel', async () => {
    const { wrapper } = await mountTab()
    expect(wrapper.find('[data-test="bot-settings"]').exists()).toBe(false)
  })

  it('a linha de estado traz a fermata quando espera a pessoa e o pêndulo quando trabalha', async () => {
    const { wrapper, store } = await mountTab(makeBotOverview({ botId: 'b1', needsYou: 1 }))
    const line = () => wrapper.get('[data-test="bot-state-line"]')
    expect(line().find('[data-shape="fermata"]').exists()).toBe(true)
    store.overview = { b1: makeBotOverview({ botId: 'b1', working: 1 }) }
    await flushPromises()
    expect(line().find('[data-shape="pendulum"]').exists()).toBe(true)
  })

  it('o menu Mais pausa o bot e depois o retoma', async () => {
    const { wrapper, store } = await mountTab()
    await wrapper.get('[data-test="more-menu"]').trigger('click')
    await flushPromises()
    const items = () => Array.from(document.querySelectorAll<HTMLElement>('[data-test="more-menu-item"]'))
    expect(items().map((item) => item.textContent)).toEqual(['Pausar bot', 'Copiar caminho'])
    items()[0]!.click()
    await flushPromises()
    expect(calls.filter((call) => call.key === 'pause')).toHaveLength(1)
    expect(store.byId('b1')!.paused).toBe(true)
    await wrapper.setProps({ bot: store.byId('b1')! })
    await wrapper.get('[data-test="more-menu"]').trigger('click')
    await flushPromises()
    expect(items().map((item) => item.textContent)).toEqual(['Retomar bot', 'Copiar caminho'])
    items()[0]!.click()
    await flushPromises()
    expect(calls.filter((call) => call.key === 'resume')).toHaveLength(1)
  })

  it('copiar caminho copia a pasta do bot e avisa', async () => {
    const writeText = vi.fn(async () => {})
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } })
    const { wrapper } = await mountTab()
    await wrapper.get('[data-test="more-menu"]').trigger('click')
    await flushPromises()
    document.querySelectorAll<HTMLElement>('[data-test="more-menu-item"]')[1]!.click()
    await flushPromises()
    expect(writeText).toHaveBeenCalledWith(bot.home)
    expect(wrapper.get('[data-test="bot-start-status"]').text()).toBe('Caminho copiado')
  })

  it('copiar caminho sem a área de transferência mostra o texto genérico em português', async () => {
    vi.stubGlobal('navigator', { ...navigator, clipboard: undefined })
    const { wrapper } = await mountTab()
    await wrapper.get('[data-test="more-menu"]').trigger('click')
    await flushPromises()
    document.querySelectorAll<HTMLElement>('[data-test="more-menu-item"]')[1]!.click()
    await flushPromises()
    expect(wrapper.get('[data-test="bot-start-error"]').text()).toBe('Algo deu errado. Tente de novo.')
  })
})
