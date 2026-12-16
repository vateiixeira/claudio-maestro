import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import BotTidyUpSettings from '../BotTidyUpSettings.vue'
import { useBotsStore } from '../../../../stores/bots'
import { useBotRoutinesStore } from '../../../../stores/botRoutines'
import { useNoticeStore } from '../../../../stores/notice'
import { jsonResponse, makeBot, makeTidySummary, makeTidyUpView, routeFetch } from '../../../../test/factories'
import type { Bot } from '../../../../types/api'
import type { TidyUpView } from '../../../../types/botRoutines'

enableAutoUnmount(afterEach)

// 4 Nov 2026, 10:00 in the local zone of the test.
const NOW = new Date(2026, 10, 4, 10, 0).getTime()
const at = (day: number, hour: number, minute = 0) => new Date(2026, 10, day, hour, minute).getTime()

let pinia: Pinia
let bot: Bot
let patches: Array<Record<string, unknown>>
let patchAnswer: (body: Record<string, unknown>) => Response
let posts: string[]

function stubBackend() {
  vi.stubGlobal('fetch', routeFetch({
    'PATCH /api/bots/b1': (init) => {
      const body = JSON.parse(String(init?.body)) as Record<string, unknown>
      patches.push(body)
      return patchAnswer(body)
    },
    'POST /api/bots/b1/tidy-up/now': () => { posts.push('tidy-now'); return jsonResponse({ started: true }) },
    'GET /api/bots/b1/up-next': () => jsonResponse(null),
    'GET /api/bots/b1/tidy-up': () => jsonResponse({ tidyUp: makeTidyUpView() }),
  }))
}

async function mountSection(overrides: Partial<Bot> = {}, view: TidyUpView = makeTidyUpView()) {
  bot = makeBot({ id: 'b1', name: 'Ana', ...overrides })
  const bots = useBotsStore(pinia)
  bots.bots = [bot]
  bots.loaded = true
  const routines = useBotRoutinesStore(pinia)
  routines.tidy = { b1: { ...view, setting: bot.tidy_up } }
  const wrapper = mount(BotTidyUpSettings, { props: { botId: 'b1' }, global: { plugins: [pinia] }, attachTo: document.body })
  await flushPromises()
  return { wrapper, bots, routines }
}

type Wrapper = Awaited<ReturnType<typeof mountSection>>['wrapper']

async function pickFromMenu(wrapper: Wrapper, buttonName: string, optionText: string) {
  await wrapper.get(`button[aria-label="${buttonName}"]`).trigger('click')
  await flushPromises()
  const option = [...document.body.querySelectorAll<HTMLElement>('[role="menuitemradio"]')].find((el) => el.querySelector('[data-test="option-label"]')?.textContent?.trim() === optionText)
  if (!option) throw new Error(`Sem a opção "${optionText}"`)
  option.click()
  await flushPromises()
}

const OFF = { on: false, every: 'night' as const }

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(NOW)
  document.body.innerHTML = ''
  patches = []
  posts = []
  patchAnswer = (body) => jsonResponse({ ...bot, tidy_up: { ...bot.tidy_up, ...(body.tidy_up as object) } })
  stubBackend()
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('BotTidyUpSettings: cabeçalho e desligada', () => {
  it('a seção tem o id, o nome e a linha da arrumação', async () => {
    const { wrapper } = await mountSection({}, makeTidyUpView({ last: makeTidySummary({ at: at(3, 3, 10) }) }))
    expect(wrapper.get('section').attributes('id')).toBe('tidy-up')
    expect(wrapper.get('[data-test="tidy-up-title"]').text()).toBe('Manutenção da memória')
    expect(wrapper.get('[data-test="tidy-up-line"]').text()).toBe('Toda noite depois das 3h, ou assim que este computador acordar · última arrumação ontem')
    expect(wrapper.get('[data-test="tidy-up-on"]').attributes('aria-label')).toBe('Manutenção da memória')
  })

  it('desligada mostra só a descrição', async () => {
    const { wrapper } = await mountSection({ tidy_up: OFF })
    expect(wrapper.get('[data-test="tidy-up-line"]').text()).toBe('Desligado')
    expect(wrapper.text()).toContain('Junta repetições, marca fatos que mudaram')
    expect(wrapper.find('[data-test="tidy-up-now"]').exists()).toBe(false)
    expect(wrapper.find('button[aria-label="Com que frequência"]').exists()).toBe(false)
  })

  it('desligada por falhas mostra a linha com o último erro', async () => {
    const { wrapper } = await mountSection({ tidy_up: OFF }, makeTidyUpView({ turnedOff: 'O MEMORY.md mudou no meio.' }))
    expect(wrapper.text()).toContain('Desligada depois de 10 arrumações seguidas com falha. Última: O MEMORY.md mudou no meio.')
    expect(wrapper.text()).not.toContain('Junta repetições')
    expect(wrapper.find('[data-test="tidy-up-error"]').exists()).toBe(false)
  })

  it('ligar e desligar mandam só a chave', async () => {
    const { wrapper } = await mountSection({ tidy_up: OFF })
    await wrapper.get('[data-test="tidy-up-on"]').trigger('click')
    await flushPromises()
    expect(patches).toEqual([{ tidy_up: { on: true } }])
  })

  it('a recusa volta a chave e mostra o aviso', async () => {
    patchAnswer = () => jsonResponse({ detail: { code: 'tidy_up_invalid', message: 'Não foi possível salvar.' } }, 422)
    const { wrapper } = await mountSection()
    await wrapper.get('[data-test="tidy-up-on"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-test="tidy-up-on"]').attributes('aria-checked')).toBe('true')
    expect(useNoticeStore(pinia).message).toBe('Não foi possível salvar.')
  })
})

describe('BotTidyUpSettings: ligada', () => {
  it('mostra a frequência e a ajuda', async () => {
    const { wrapper } = await mountSection()
    expect(wrapper.get('button[aria-label="Com que frequência"]').text()).toContain('Toda noite, depois das 3h')
    expect(wrapper.text()).toContain('Se este computador estiver dormindo nessa hora, ela roda assim que ele acordar.')
    expect(wrapper.text()).toContain('O Maestro precisa estar rodando neste computador.')
  })

  it('trocar a frequência manda só { every }', async () => {
    const { wrapper } = await mountSection()
    await pickFromMenu(wrapper, 'Com que frequência', 'Uma vez por semana, depois das 3h')
    expect(patches).toEqual([{ tidy_up: { every: 'week' } }])
  })

  it('sem arrumação mostra "Ainda não"', async () => {
    const { wrapper } = await mountSection()
    expect(wrapper.get('[data-test="tidy-up-last"]').text()).toBe('Ainda não. A primeira vem depois de uma noite com conversas novas.')
    expect(wrapper.find('[data-test="tidy-up-review"]').exists()).toBe(false)
  })

  it('com arrumação mostra quando, quanto levou, as mudanças e o link Revisar', async () => {
    const summary = makeTidySummary({ at: at(4, 3, 10), tookMs: 180_000, learned: ['a'], merged: 2 })
    const { wrapper } = await mountSection({}, makeTidyUpView({ last: summary }))
    expect(wrapper.text()).toContain('Última arrumação')
    expect(wrapper.get('[data-test="tidy-up-last"]').text()).toMatch(/ · levou 3 min · 3 mudanças/)
    expect(wrapper.get('[data-test="tidy-up-review"]').text()).toBe('Revisar')
  })

  it('a hora vai até o minuto, sem segundos, hoje e em outro dia', async () => {
    const summary = makeTidySummary({ at: at(4, 3, 10) + 42_000, tookMs: 180_000, learned: ['a'], merged: 2 })
    const { wrapper, routines } = await mountSection({}, makeTidyUpView({ last: summary }))
    expect(wrapper.get('[data-test="tidy-up-last"]').text()).toBe('Hoje às 03:10 · levou 3 min · 3 mudanças')
    routines.tidy = { b1: makeTidyUpView({ last: { ...summary, at: at(3, 3, 10) + 42_000 } }) }
    await flushPromises()
    expect(wrapper.get('[data-test="tidy-up-last"]').text()).toBe('3 nov, 03:10 · levou 3 min · 3 mudanças')
  })

  it('uma mudança no singular', async () => {
    const { wrapper } = await mountSection({}, makeTidyUpView({ last: makeTidySummary({ at: at(4, 3, 10), tookMs: 1000, moved: 1 }) }))
    expect(wrapper.get('[data-test="tidy-up-last"]').text()).toMatch(/ · levou 1 min · 1 mudança/)
  })

  it('Revisar abre a revisão e Concluído fecha', async () => {
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/bots/b1/tidy-up': () => jsonResponse({ tidyUp: makeTidyUpView({ last: makeTidySummary({ at: at(4, 3, 10), learned: ['Prefere respostas curtas'] }) }) }),
    }))
    const { wrapper } = await mountSection({}, makeTidyUpView({ last: makeTidySummary({ at: at(4, 3, 10), learned: ['Prefere respostas curtas'] }) }))
    await wrapper.get('[data-test="tidy-up-review"]').trigger('click')
    await flushPromises()
    expect(document.body.querySelector('[data-test="tidy-review"]')).not.toBeNull()
    ;(document.body.querySelector('[data-test="review-done"]') as HTMLElement).click()
    await flushPromises()
    expect(document.body.querySelector('[data-test="tidy-review"]')).toBeNull()
  })

  it('mostra o erro da última arrumação quando não foi desligada', async () => {
    const { wrapper } = await mountSection({}, makeTidyUpView({ error: 'O MEMORY.md mudou no meio.' }))
    expect(wrapper.get('[data-test="tidy-up-error"]').text()).toBe('O MEMORY.md mudou no meio.')
  })
})

describe('BotTidyUpSettings: Arrumar agora', () => {
  it('pede a arrumação', async () => {
    const { wrapper } = await mountSection()
    expect(wrapper.get('[data-test="tidy-up-now"]').text()).toBe('Arrumar agora')
    await wrapper.get('[data-test="tidy-up-now"]').trigger('click')
    await flushPromises()
    expect(posts).toEqual(['tidy-now'])
  })

  it('durante o pedido diz "Arrumando…" e fica desabilitado', async () => {
    const { wrapper, routines } = await mountSection()
    routines.tidying = new Set(['b1'])
    await flushPromises()
    const button = wrapper.get('[data-test="tidy-up-now"]')
    expect(button.text()).toBe('Arrumando…')
    expect(button.attributes('disabled')).toBeDefined()
  })

  it('rodando (estado do backend) também desabilita', async () => {
    const { wrapper } = await mountSection({}, makeTidyUpView({ running: true }))
    expect(wrapper.get('[data-test="tidy-up-now"]').attributes('disabled')).toBeDefined()
  })

  it('com o bot pausado fica desabilitado', async () => {
    const { wrapper } = await mountSection({ paused: true })
    expect(wrapper.get('[data-test="tidy-up-now"]').attributes('disabled')).toBeDefined()
  })
})
