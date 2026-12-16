import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import BotAutomationsGroup from '../BotAutomationsGroup.vue'
import { createAppRouter } from '../../../router'
import { loadDraftText, resetComposerDrafts } from '../../../conversation/composerDrafts'
import { clockNow, useMinuteClock } from '../../../minuteClock'
import { useAutomationsStore } from '../../../stores/automations'
import { useBotsStore } from '../../../stores/bots'
import { useNoticeStore } from '../../../stores/notice'
import { jsonResponse, makeAutomation, makeAutomationRun, makeBot, makeTidyUpView, makeUpNext, routeFetch } from '../../../test/factories'
import { useBotRoutinesStore } from '../../../stores/botRoutines'
import type { Bot } from '../../../types/api'
import type { Automation } from '../../../types/automations'

enableAutoUnmount(afterEach)

const NOW = new Date(2026, 11, 16, 10, 0, 0).getTime()
const HOUR = 3_600_000
const bot = makeBot({ id: 'b1', name: 'Ana', chat_session_id: 'home1' })

let pinia: Pinia
let calls: string[]
let patched: Record<string, unknown> | null
let runFails: boolean
let deleteFails: boolean

function automation(id: string, overrides: Partial<Automation> = {}): Automation {
  return makeAutomation({ id, name: `Auto ${id}`, createdAt: 1_790_000_000_000 + Number(id.replace(/\D/g, '') || 0), ...overrides })
}

/** The four of the order test: failed, running, two scheduled (the later one is the older) and a paused one. */
function mixed(): Automation[] {
  return [
    automation('1', { name: 'Pausada', enabled: false }),
    automation('2', { name: 'Tarde', nextRunAt: NOW + 5 * HOUR }),
    automation('3', { name: 'Cedo', nextRunAt: NOW + 2 * HOUR }),
    automation('4', { name: 'Rodando', lastRun: makeAutomationRun({ id: 'r4', automationId: '4', status: 'dispatched' }) }),
    automation('5', { name: 'Falhou', lastRun: makeAutomationRun({ id: 'r5', automationId: '5', status: 'dispatch_failed' }) }),
  ]
}

function wait(id: string, name: string, by?: number): Automation {
  return automation(id, { name, once: by === undefined ? {} : { by }, rrule: '', schedule: null, nextRunAt: null, createdAt: NOW })
}

async function mountGroup(list: Automation[], extra: { fold?: boolean; bot?: Bot } = {}) {
  const store = useAutomationsStore(pinia)
  const shown = extra.bot ?? bot
  store.automations = list
  store.loaded = true
  useBotsStore(pinia).bots = [shown]
  if (extra.fold) localStorage.setItem('maestro.bot-automations-fold.b1', '1')
  const router = createAppRouter(createMemoryHistory())
  await router.push('/bots/b1')
  await router.isReady()
  const wrapper = mount(BotAutomationsGroup, { props: { bot: shown }, attachTo: document.body, global: { plugins: [pinia, router] } })
  await flushPromises()
  return { wrapper, router, store }
}

const names = (wrapper: VueWrapper) => wrapper.findAll('[data-test="automation-name"]').map((node) => node.text())
const rowOf = (wrapper: VueWrapper, name: string) => wrapper.findAll('[data-test="automation-row"]').find((row) => row.text().includes(name))!

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  localStorage.clear()
  resetComposerDrafts()
  useMinuteClock()
  clockNow.value = NOW
  calls = []
  patched = null
  runFails = false
  deleteFails = false
  vi.stubGlobal('fetch', routeFetch({
    'PATCH /api/automations/2': (init) => {
      patched = JSON.parse(String(init?.body)) as Record<string, unknown>
      return jsonResponse({ automation: automation('2', { name: 'Tarde', nextRunAt: NOW + 5 * HOUR, ...patched }) })
    },
    'POST /api/automations/3/run': () => {
      calls.push('run 3')
      return runFails
        ? jsonResponse({ detail: { code: 'x', message: 'Não deu para rodar.' } }, 400)
        : jsonResponse({ run: makeAutomationRun({ automationId: '3' }) })
    },
    'DELETE /api/automations/3': () => {
      calls.push('delete 3')
      return deleteFails ? jsonResponse({ detail: { code: 'x', message: 'Sem permissão.' } }, 400) : jsonResponse(undefined, 204)
    },
    'DELETE /api/automations/w1': () => { calls.push('delete w1'); return jsonResponse(undefined, 204) },
    'GET /api/automations': () => jsonResponse({ automations: [], firedWaits: [] }),
  }))
})
afterEach(() => vi.unstubAllGlobals())

describe('grupo Automações: linhas', () => {
  it('ordena falhou, rodando, agendadas pelo horário e pausada por último', async () => {
    const { wrapper } = await mountGroup(mixed())
    expect(names(wrapper)).toEqual(['Falhou', 'Rodando', 'Cedo', 'Tarde', 'Pausada'])
  })

  it('mostra o ícone do estado e o horário curto só de quem tem próximo', async () => {
    const { wrapper } = await mountGroup(mixed())
    expect(rowOf(wrapper, 'Falhou').attributes('data-state')).toBe('failed')
    expect(rowOf(wrapper, 'Rodando').attributes('data-state')).toBe('running')
    expect(rowOf(wrapper, 'Pausada').attributes('data-state')).toBe('paused')
    expect(rowOf(wrapper, 'Pausada').classes()).toContain('opacity-60')
    expect(rowOf(wrapper, 'Cedo').attributes('data-state')).toBeUndefined()
    expect(rowOf(wrapper, 'Cedo').get('[data-test="automation-next"]').text()).toBe('12h')
    expect(rowOf(wrapper, 'Tarde').get('[data-test="automation-next"]').text()).toBe('15h')
    expect(rowOf(wrapper, 'Falhou').find('[data-test="automation-next"]').exists()).toBe(false)
    expect(rowOf(wrapper, 'Pausada').find('[data-test="automation-next"]').exists()).toBe(false)
  })

  it('o ícone de tipo distingue agenda de só eventos', async () => {
    const { wrapper } = await mountGroup([
      automation('1', { name: 'Agenda', nextRunAt: NOW + HOUR }),
      automation('2', { name: 'Eventos', rrule: '', schedule: null, on: [{}] }),
    ])
    expect(rowOf(wrapper, 'Agenda').get('[data-test="automation-icon"]').attributes('data-icon')).toBe('schedule')
    expect(rowOf(wrapper, 'Eventos').get('[data-test="automation-icon"]').attributes('data-icon')).toBe('events')
  })

  it('o title e a descrição acessível dizem estado, próximo e quando rodou', async () => {
    const ran = makeAutomationRun({ automationId: '3', status: 'completed', createdAt: NOW - HOUR, startedAt: new Date(2026, 11, 16, 9, 15, 0).getTime() })
    const { wrapper } = await mountGroup([
      automation('3', { name: 'Cedo', nextRunAt: new Date(2026, 11, 16, 18, 30, 0).getTime(), schedule: 'Todo dia às 18:30', lastRun: ran }),
      automation('1', { name: 'Pausada', enabled: false }),
    ])
    const row = rowOf(wrapper, 'Cedo')
    expect(row.attributes('title')).toBe('Próximo Hoje às 18:30 · Todo dia às 18:30. Rodou 09:15')
    expect(row.get('[data-test="automation-description"]').text()).toBe('Próximo Hoje às 18:30 · Todo dia às 18:30. Rodou 09:15')
    expect(row.get('[data-test="automation-name"]').attributes('aria-label')).toContain('próximo 18:30')
    expect(rowOf(wrapper, 'Pausada').attributes('title')).toContain('Pausada')
  })

  it('clicar no nome abre a página de automações; se falhou, o run que falhou', async () => {
    const { wrapper, router } = await mountGroup(mixed())
    await rowOf(wrapper, 'Cedo').get('[data-test="automation-name"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/automacoes')
    expect(router.currentRoute.value.query).toEqual({ automation: '3' })
    await router.push('/bots/b1')
    await rowOf(wrapper, 'Falhou').get('[data-test="automation-name"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/automacoes/runs/r5')
  })

  it('uma automação apagada no store some da lista', async () => {
    const { wrapper, store } = await mountGroup(mixed())
    store.automations = store.automations.filter((entry) => entry.id !== '3')
    await flushPromises()
    expect(names(wrapper)).toEqual(['Falhou', 'Rodando', 'Tarde', 'Pausada'])
  })

  it('sem automações mostra o texto de vazio com o nome do bot', async () => {
    const { wrapper } = await mountGroup([])
    expect(wrapper.get('[data-test="automations-empty"]').text()).toBe('Peça a Ana no chat para rodar algo numa agenda ou quando algo acontecer.')
  })

  it('só mostra as automações do bot', async () => {
    const other = automation('9', { name: 'De outro', bot: { botId: 'b2', runsIn: 'new', resultsTo: 'chat' } })
    const { wrapper } = await mountGroup([...mixed(), other])
    expect(names(wrapper)).not.toContain('De outro')
  })
})

describe('grupo Automações: limite de cinco', () => {
  it('seis automações mostram cinco e a linha "Todas as 6 automações · 1 pausada"', async () => {
    const { wrapper, router } = await mountGroup([...mixed(), automation('6', { name: 'Sexta', enabled: false })])
    expect(names(wrapper)).toHaveLength(5)
    const all = wrapper.get('[data-test="automations-all"]')
    expect(all.text()).toBe('Todas as 6 automações · 2 pausadas')
    await all.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/automacoes')
    expect(router.currentRoute.value.query).toEqual({ bot: 'b1' })
  })

  it('com uma só pausada diz "1 pausada" e sem pausadas não diz nada', async () => {
    const six = [1, 2, 3, 4, 5, 6].map((n) => automation(String(n), { name: `N${n}`, nextRunAt: NOW + n * HOUR, enabled: n !== 6 }))
    const { wrapper } = await mountGroup(six)
    expect(wrapper.get('[data-test="automations-all"]').text()).toBe('Todas as 6 automações · 1 pausada')
    const none = await mountGroup(six.map((entry) => ({ ...entry, enabled: true })))
    expect(none.wrapper.get('[data-test="automations-all"]').text()).toBe('Todas as 6 automações')
  })

  it('com cinco ou menos não há a linha', async () => {
    const { wrapper } = await mountGroup(mixed())
    expect(wrapper.find('[data-test="automations-all"]').exists()).toBe(false)
  })

  it('as esperas não contam no limite nem no "Todas as N"', async () => {
    const { wrapper } = await mountGroup([...mixed(), wait('w1', 'Resposta da Nora', NOW + HOUR), wait('w2', 'Outra', NOW + 2 * HOUR)])
    expect(wrapper.find('[data-test="automations-all"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-test="wait-row"]')).toHaveLength(2)
  })
})

describe('grupo Automações: a ordem fica quieta', () => {
  it('pausar não muda a ordem até o painel abrir de novo', async () => {
    const { wrapper } = await mountGroup(mixed())
    await rowOf(wrapper, 'Tarde').get('[data-test="automation-toggle"]').trigger('click')
    await flushPromises()
    expect(patched).toEqual({ enabled: false })
    expect(names(wrapper)).toEqual(['Falhou', 'Rodando', 'Cedo', 'Tarde', 'Pausada'])
    expect(rowOf(wrapper, 'Tarde').attributes('data-state')).toBe('paused')
    expect(rowOf(wrapper, 'Tarde').classes()).toContain('opacity-60')
    wrapper.unmount()
    const again = await mountGroup(useAutomationsStore(pinia).automations)
    expect(names(again.wrapper)).toEqual(['Falhou', 'Rodando', 'Cedo', 'Pausada', 'Tarde'])
  })

  it('retomar também não move a linha, mesmo com o próximo horário novo', async () => {
    const { wrapper, store } = await mountGroup(mixed())
    store.automations = store.automations.map((entry) => (entry.id === '1' ? { ...entry, enabled: true, nextRunAt: NOW + HOUR } : entry))
    await flushPromises()
    expect(names(wrapper)).toEqual(['Falhou', 'Rodando', 'Cedo', 'Tarde', 'Pausada'])
  })

  it('muda quando o último run muda de estado', async () => {
    const { wrapper, store } = await mountGroup(mixed())
    store.automations = store.automations.map((entry) => (entry.id === '2'
      ? { ...entry, lastRun: makeAutomationRun({ id: 'r2', automationId: '2', status: 'dispatch_failed' }) }
      : entry))
    await flushPromises()
    expect(names(wrapper)).toEqual(['Tarde', 'Falhou', 'Rodando', 'Cedo', 'Pausada'])
  })

  it('uma mudança que não conta, depois de uma ordem refeita, não refaz a ordem de novo', async () => {
    const { wrapper, store } = await mountGroup([
      automation('2', { name: 'Tarde', nextRunAt: NOW + 5 * HOUR }),
      automation('3', { name: 'Gatilho' }),
      automation('4', { name: 'Cedo', nextRunAt: NOW + 2 * HOUR }),
    ])
    expect(names(wrapper)).toEqual(['Cedo', 'Tarde', 'Gatilho'])
    // Tarde is turned off (and the backend moved its next time): nothing moves.
    store.automations = store.automations.map((entry) => (entry.id === '2' ? { ...entry, enabled: false, nextRunAt: NOW + 9 * HOUR } : entry))
    await flushPromises()
    expect(names(wrapper)).toEqual(['Cedo', 'Tarde', 'Gatilho'])
    // A run ends: the order is made again, with Tarde paused.
    store.automations = store.automations.map((entry) => (entry.id === '3'
      ? { ...entry, lastRun: makeAutomationRun({ id: 'r3', automationId: '3', status: 'completed' }) }
      : entry))
    await flushPromises()
    expect(names(wrapper)).toEqual(['Cedo', 'Gatilho', 'Tarde'])
    // Later Cedo's time has gone by; a new list that changes nothing the order reads leaves it where it is.
    clockNow.value = NOW + 3 * HOUR
    store.automations = store.automations.map((entry) => ({ ...entry }))
    await flushPromises()
    expect(names(wrapper)).toEqual(['Cedo', 'Gatilho', 'Tarde'])
  })

  it('muda quando entra uma linha', async () => {
    const { wrapper, store } = await mountGroup(mixed())
    store.automations = [...store.automations, automation('7', { name: 'Nova', nextRunAt: NOW + HOUR })]
    await flushPromises()
    expect(names(wrapper)).toEqual(['Falhou', 'Rodando', 'Nova', 'Cedo', 'Tarde'])
  })
})

describe('grupo Automações: ações da linha', () => {
  it('o botão de pausar chama a store e vira Retomar; fica desabilitado durante o pedido', async () => {
    const { wrapper } = await mountGroup(mixed())
    const button = rowOf(wrapper, 'Tarde').get('[data-test="automation-toggle"]')
    expect(button.attributes('aria-label')).toBe('Pausar Tarde')
    await button.trigger('click')
    expect(button.attributes('disabled')).toBeDefined()
    await flushPromises()
    expect(button.attributes('disabled')).toBeUndefined()
    expect(button.attributes('aria-label')).toBe('Retomar Tarde')
  })

  async function pickMenu(wrapper: VueWrapper, name: string, id: string) {
    await rowOf(wrapper, name).get('[data-test="more-menu"]').trigger('click')
    await flushPromises()
    const item = document.body.querySelector<HTMLElement>(`[data-test="more-menu-item"][data-id="${id}"]`)!
    item.click()
    await flushPromises()
  }

  it('o menu Mais tem Rodar agora, Pausar, Abrir na página e Apagar', async () => {
    const { wrapper } = await mountGroup(mixed())
    const menu = rowOf(wrapper, 'Cedo').get('[data-test="more-menu"]')
    expect(menu.attributes('aria-label')).toBe('Mais')
    await menu.trigger('click')
    await flushPromises()
    const labels = Array.from(document.body.querySelectorAll('[data-test="more-menu-item"]')).map((node) => node.textContent)
    expect(labels).toEqual(['Rodar agora', 'Pausar', 'Abrir na página de automações', 'Apagar'])
  })

  it('Rodar agora mostra o aviso da fila', async () => {
    const { wrapper } = await mountGroup(mixed())
    await pickMenu(wrapper, 'Cedo', 'run')
    expect(calls).toEqual(['run 3'])
    expect(useNoticeStore().message).toBe('Run da automação na fila.')
  })

  it('um erro em Rodar agora mostra o aviso e reabilita o botão', async () => {
    runFails = true
    const { wrapper } = await mountGroup(mixed())
    await pickMenu(wrapper, 'Cedo', 'run')
    expect(useNoticeStore().message).toBe('Não deu para rodar.')
    expect(rowOf(wrapper, 'Cedo').get('[data-test="automation-toggle"]').attributes('disabled')).toBeUndefined()
    await rowOf(wrapper, 'Cedo').get('[data-test="more-menu"]').trigger('click')
    await flushPromises()
    expect(document.body.querySelector('[data-test="more-menu-item"][data-id="run"]')!.getAttribute('aria-disabled')).toBeNull()
  })

  it('Abrir na página leva à automação', async () => {
    const { wrapper, router } = await mountGroup(mixed())
    await pickMenu(wrapper, 'Cedo', 'open')
    expect(router.currentRoute.value.query).toEqual({ automation: '3' })
  })

  it('Apagar pergunta antes e só apaga com o sim', async () => {
    const { wrapper, store } = await mountGroup(mixed())
    await pickMenu(wrapper, 'Cedo', 'delete')
    expect(document.body.querySelector('[data-test="automation-delete-body"]')!.textContent).toBe('Apagar Cedo e o histórico de runs.')
    expect(calls).toEqual([])
    ;(document.body.querySelector('[data-test="confirm-cancel"]') as HTMLElement).click()
    await flushPromises()
    expect(calls).toEqual([])
    await pickMenu(wrapper, 'Cedo', 'delete')
    ;(document.body.querySelector('[data-test="confirm-ok"]') as HTMLElement).click()
    await flushPromises()
    expect(calls).toEqual(['delete 3'])
    expect(store.byId('3')).toBeUndefined()
    expect(names(wrapper)).not.toContain('Cedo')
  })

  it('sem a pergunta (preferência desligada) apaga na hora', async () => {
    const { wrapper } = await mountGroup(mixed())
    useBotsStore(pinia).settings = { enabled: true, confirm_new_home: true, confirm_delete_automation: false }
    await pickMenu(wrapper, 'Cedo', 'delete')
    expect(document.body.querySelector('[data-test="automation-delete-body"]')).toBeNull()
    expect(calls).toEqual(['delete 3'])
  })

  it('apagar com erro volta a linha ao normal e mostra o motivo', async () => {
    deleteFails = true
    const { wrapper } = await mountGroup(mixed())
    useBotsStore(pinia).settings = { enabled: true, confirm_new_home: true, confirm_delete_automation: false }
    await pickMenu(wrapper, 'Cedo', 'delete')
    expect(names(wrapper)).toContain('Cedo')
    expect(rowOf(wrapper, 'Cedo').find('[data-test="automation-deleting"]').exists()).toBe(false)
    expect(useNoticeStore().message).toContain('Sem permissão.')
  })
})

describe('grupo Automações: esperas', () => {
  it('a espera mostra a ampulheta, o nome, o prazo no title e nenhum horário no fim', async () => {
    const by = new Date(2026, 11, 18, 17, 0, 0).getTime()
    const { wrapper } = await mountGroup([wait('w1', 'Resposta da Nora', by), wait('w2', 'Sem prazo')])
    const rows = wrapper.findAll('[data-test="wait-row"]')
    expect(rows).toHaveLength(2)
    expect(rows[0]!.text()).toContain('Resposta da Nora')
    expect(rows[0]!.attributes('title')).toBe('Até sex 17h')
    expect(rows[1]!.attributes('title')).toBe('Sem prazo')
    expect(rows[0]!.find('[data-test="automation-next"]').exists()).toBe(false)
    expect(rows[0]!.get('[data-test="automation-icon"]').attributes('data-icon')).toBe('wait')
  })

  it('Cancelar apaga a espera sem perguntar', async () => {
    const { wrapper, store } = await mountGroup([wait('w1', 'Resposta da Nora', NOW + HOUR)])
    const cancel = wrapper.get('[data-test="wait-cancel"]')
    expect(cancel.text()).toBe('Cancelar')
    expect(cancel.attributes('aria-label')).toBe('Cancelar a espera por Resposta da Nora')
    await cancel.trigger('click')
    await flushPromises()
    expect(document.body.querySelector('[data-test="automation-delete-body"]')).toBeNull()
    expect(calls).toEqual(['delete w1'])
    expect(store.byId('w1')).toBeUndefined()
    expect(wrapper.find('[data-test="wait-row"]').exists()).toBe(false)
  })

  it('as esperas vêm depois das automações, pelo prazo', async () => {
    const { wrapper } = await mountGroup([wait('w1', 'Tarde', NOW + 5 * HOUR), automation('3', { name: 'Cedo', nextRunAt: NOW + HOUR }), wait('w2', 'Cedinho', NOW + HOUR)])
    const order = wrapper.findAll('[data-test="automation-row"], [data-test="wait-row"]').map((row) => row.text())
    expect(order[0]).toContain('Cedo')
    expect(order[1]).toContain('Cedinho')
    expect(order[2]).toContain('Tarde')
  })
})

describe('grupo Automações: cabeçalho e dobra', () => {
  it('o título e o botão de dobrar', async () => {
    const { wrapper } = await mountGroup(mixed())
    expect(wrapper.get('[data-test="automations-title"]').text()).toBe('Automações')
    const toggle = wrapper.get('[data-test="automations-toggle"]')
    expect(toggle.attributes('aria-label')).toBe('Recolher Automações')
    expect(toggle.attributes('aria-expanded')).toBe('true')
  })

  it('dobrado mostra só as falhas, lembra por bot e abre de novo', async () => {
    const { wrapper } = await mountGroup([...mixed(), wait('w1', 'Espera', NOW + HOUR)])
    await wrapper.get('[data-test="automations-toggle"]').trigger('click')
    expect(names(wrapper)).toEqual(['Falhou'])
    expect(wrapper.find('[data-test="wait-row"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="automations-toggle"]').attributes('aria-label')).toBe('Expandir Automações')
    expect(localStorage.getItem('maestro.bot-automations-fold.b1')).toBe('1')
    wrapper.unmount()
    const again = await mountGroup(useAutomationsStore(pinia).automations)
    expect(names(again.wrapper)).toEqual(['Falhou'])
    await again.wrapper.get('[data-test="automations-toggle"]').trigger('click')
    expect(names(again.wrapper)).toHaveLength(5)
    expect(localStorage.getItem('maestro.bot-automations-fold.b1')).toBeNull()
  })

  it('dobrado sem falhas não mostra linha nem o texto de vazio', async () => {
    const { wrapper } = await mountGroup([], { fold: true })
    expect(wrapper.find('[data-test="automation-row"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="automations-empty"]').exists()).toBe(false)
  })

  it('ao trocar de bot lê a dobra do novo bot, refaz a ordem e grava na chave dele', async () => {
    const other = makeBot({ id: 'b2', name: 'Beto', chat_session_id: 'home2' })
    const theirs = [
      automation('21', { name: 'Dele B', bot: { botId: 'b2', runsIn: 'new', resultsTo: 'chat' }, nextRunAt: NOW + HOUR }),
    ]
    const { wrapper, store } = await mountGroup(mixed(), { fold: true })
    store.automations = [...store.automations, ...theirs]
    expect(names(wrapper)).toEqual(['Falhou'])
    await wrapper.setProps({ bot: other })
    await flushPromises()
    expect(wrapper.get('[data-test="automations-toggle"]').attributes('aria-expanded')).toBe('true')
    expect(names(wrapper)).toEqual(['Dele B'])
    await wrapper.get('[data-test="automations-toggle"]').trigger('click')
    expect(localStorage.getItem('maestro.bot-automations-fold.b2')).toBe('1')
    expect(localStorage.getItem('maestro.bot-automations-fold.b1')).toBe('1')
    await wrapper.get('[data-test="automations-toggle"]').trigger('click')
    expect(localStorage.getItem('maestro.bot-automations-fold.b2')).toBeNull()
    expect(localStorage.getItem('maestro.bot-automations-fold.b1')).toBe('1')
    await wrapper.setProps({ bot })
    expect(wrapper.get('[data-test="automations-toggle"]').attributes('aria-expanded')).toBe('false')
    expect(names(wrapper)).toEqual(['Falhou'])
  })

  it('o "+" deixa o rascunho no Home Chat e abre a página do bot', async () => {
    const { wrapper, router } = await mountGroup(mixed())
    const add = wrapper.get('[data-test="automations-new"]')
    expect(add.attributes('aria-label')).toBe('Nova automação')
    await add.trigger('click')
    await flushPromises()
    expect(loadDraftText('home1')).toBe('Configure uma automação que ')
    expect(router.currentRoute.value.path).toBe('/bots/b1')
  })

  it('lê a lista se ainda não foi lida', async () => {
    const store = useAutomationsStore(pinia)
    store.loaded = false
    useBotsStore(pinia).bots = [bot]
    const router = createAppRouter(createMemoryHistory())
    await router.push('/bots/b1')
    await router.isReady()
    mount(BotAutomationsGroup, { props: { bot }, global: { plugins: [pinia, router] } })
    await flushPromises()
    expect(store.loaded).toBe(true)
  })
})

describe('grupo Automações: rotinas do bot', () => {
  const OFF_LOOK = { on: false, every: 'every-4h' as const, weekdaysOnly: true, focus: '' }
  const OFF_TIDY = { on: false, every: 'night' as const }
  const routineRows = (wrapper: VueWrapper) =>
    wrapper.findAll('[data-test="tidy-row"], [data-test="look-row"], [data-test="automation-row"], [data-test="wait-row"]')
      .map((node) => node.attributes('data-test'))

  it('Arrumar memória e Look around vêm antes das automações e das esperas', async () => {
    const { wrapper } = await mountGroup([...mixed(), wait('w1', 'Esperar o PR')])
    expect(routineRows(wrapper)).toEqual([
      'tidy-row', 'look-row', 'automation-row', 'automation-row', 'automation-row', 'automation-row', 'automation-row', 'wait-row',
    ])
    expect(wrapper.get('[data-test="tidy-name"]').text()).toBe('Arrumar memória')
    expect(wrapper.get('[data-test="look-name"]').text()).toBe('Look around')
  })

  it('aparecem mesmo sem nenhuma automação, e o texto de vazio vem depois delas', async () => {
    const { wrapper } = await mountGroup([])
    expect(wrapper.find('[data-test="tidy-row"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="look-row"]').exists()).toBe(true)
    const html = wrapper.html()
    expect(html.indexOf('data-test="look-row"')).toBeLessThan(html.indexOf('data-test="automations-empty"'))
  })

  it('desligadas continuam na lista, esmaecidas e "Pausada"', async () => {
    const { wrapper } = await mountGroup([], { bot: makeBot({ id: 'b1', name: 'Ana', look_around: OFF_LOOK, tidy_up: OFF_TIDY }) })
    for (const test of ['tidy-row', 'look-row']) {
      const row = wrapper.get(`[data-test="${test}"]`)
      expect(row.classes()).toContain('opacity-60')
      expect(row.attributes('title')).toContain('Pausada')
    }
  })

  it('não entram na conta de "Todas as N automações" nem nas pausadas', async () => {
    const list = [1, 2, 3, 4, 5, 6].map((n) => automation(String(n), { nextRunAt: NOW + n * HOUR }))
    const { wrapper } = await mountGroup(list, { bot: makeBot({ id: 'b1', name: 'Ana', look_around: OFF_LOOK, tidy_up: OFF_TIDY }) })
    expect(wrapper.get('[data-test="automations-all"]').text()).toBe('Todas as 6 automações')
  })

  it('só as rotinas não bastam para o "Todas as N"', async () => {
    const { wrapper } = await mountGroup([])
    expect(wrapper.find('[data-test="automations-all"]').exists()).toBe(false)
  })

  it('dobrado o grupo, as rotinas somem se estão bem', async () => {
    const { wrapper } = await mountGroup(mixed(), { fold: true })
    expect(wrapper.find('[data-test="tidy-row"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="look-row"]').exists()).toBe(false)
  })

  it('dobrado o grupo, fica só a rotina que falhou', async () => {
    useBotRoutinesStore(pinia).upNext = { b1: makeUpNext({ error: 'Faltou permissão.' }) }
    useBotRoutinesStore(pinia).tidy = { b1: makeTidyUpView() }
    const { wrapper } = await mountGroup(mixed(), { fold: true })
    expect(wrapper.find('[data-test="look-row"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="tidy-row"]').exists()).toBe(false)
    useBotRoutinesStore(pinia).tidy = { b1: makeTidyUpView({ error: 'Sem resposta.' }) }
    await flushPromises()
    expect(wrapper.find('[data-test="tidy-row"]').exists()).toBe(true)
  })

  it('lê as rotinas do bot se ainda não foram lidas, e não lê de novo se já foram', async () => {
    const reads: string[] = []
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/bots/b1/up-next': () => { reads.push('up-next'); return jsonResponse(null) },
      'GET /api/bots/b1/tidy-up': () => { reads.push('tidy-up'); return jsonResponse({ tidyUp: makeTidyUpView() }) },
      'GET /api/automations': () => jsonResponse({ automations: [], firedWaits: [] }),
    }))
    await mountGroup([])
    expect(reads.sort()).toEqual(['tidy-up', 'up-next'])
    reads.length = 0
    useBotRoutinesStore(pinia).upNext = { b1: null }
    useBotRoutinesStore(pinia).tidy = { b1: makeTidyUpView() }
    await mountGroup([])
    expect(reads).toEqual([])
  })

  it('o nome leva às configurações da seção da rotina', async () => {
    const { wrapper, router } = await mountGroup([])
    await wrapper.get('[data-test="look-name"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/bots/b1?panel=settings&section=look-around')
    await wrapper.get('[data-test="tidy-name"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/bots/b1?panel=settings&section=tidy-up')
  })
})
