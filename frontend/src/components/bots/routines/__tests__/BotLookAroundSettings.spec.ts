import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import BotLookAroundSettings from '../BotLookAroundSettings.vue'
import { useBotsStore } from '../../../../stores/bots'
import { useBotRoutinesStore } from '../../../../stores/botRoutines'
import { useNoticeStore } from '../../../../stores/notice'
import { jsonResponse, makeBot, makeSuggestion, makeUpNext, routeFetch } from '../../../../test/factories'
import type { Bot } from '../../../../types/api'
import type { UpNext } from '../../../../types/botRoutines'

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
    'POST /api/bots/b1/look-around/now': () => { posts.push('look-now'); return jsonResponse({ started: true }) },
    'GET /api/bots/b1/up-next': () => jsonResponse(null),
    'GET /api/bots/b1/tidy-up': () => jsonResponse({ tidyUp: { setting: { on: true, every: 'night' }, last: null, running: false, turnedOff: null, error: null } }),
  }))
}

async function mountSection(overrides: Partial<Bot> = {}, upNext: UpNext | null = makeUpNext()) {
  bot = makeBot({ id: 'b1', name: 'Ana', ...overrides })
  const bots = useBotsStore(pinia)
  bots.bots = [bot]
  bots.loaded = true
  const routines = useBotRoutinesStore(pinia)
  routines.upNext = { b1: bot.look_around.on ? upNext : null }
  const wrapper = mount(BotLookAroundSettings, { props: { botId: 'b1' }, global: { plugins: [pinia] }, attachTo: document.body })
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

const text = (wrapper: Wrapper) => wrapper.text()

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(NOW)
  document.body.innerHTML = ''
  patches = []
  posts = []
  patchAnswer = (body) => jsonResponse({ ...bot, look_around: { ...bot.look_around, ...(body.look_around as object) } })
  stubBackend()
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('BotLookAroundSettings: cabeçalho e desligado', () => {
  it('a seção tem o id, o nome e a linha curta', async () => {
    const { wrapper } = await mountSection({}, makeUpNext({ lastLookedAt: at(4, 8, 30) }))
    expect(wrapper.get('section').attributes('id')).toBe('look-around')
    expect(wrapper.get('[data-test="look-around-title"]').text()).toBe('Look around')
    expect(wrapper.get('[data-test="look-around-line"]').text()).toBe('A cada 4h · olhou 08:30')
    expect(wrapper.get('[data-test="look-around-on"]').attributes('aria-label')).toBe('Look around')
  })

  it('desligado mostra só a descrição', async () => {
    const { wrapper } = await mountSection({ look_around: { on: false, every: 'every-4h', weekdaysOnly: true, focus: '' } })
    expect(wrapper.get('[data-test="look-around-line"]').text()).toBe('Desligado')
    expect(text(wrapper)).toContain('Lê os seus projetos e o GitHub pelo gh para sugerir próximos passos. Só lê; não pode postar nem mudar arquivos.')
    expect(wrapper.find('[data-test="look-around-focus"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="look-around-now"]').exists()).toBe(false)
    expect(wrapper.find('button[aria-label="Com que frequência"]').exists()).toBe(false)
  })

  it('ligar manda só a chave', async () => {
    const { wrapper } = await mountSection({ look_around: { on: false, every: 'every-4h', weekdaysOnly: true, focus: '' } })
    await wrapper.get('[data-test="look-around-on"]').trigger('click')
    await flushPromises()
    expect(patches).toEqual([{ look_around: { on: true } }])
  })

})

describe('BotLookAroundSettings: ligado', () => {
  it('mostra frequência, nota do plano, dias úteis e o campo "Procurar por"', async () => {
    const { wrapper } = await mountSection({ look_around: { on: true, every: 'every-2h', weekdaysOnly: true, focus: 'PRs' } })
    expect(text(wrapper)).toContain('Com que frequência')
    expect(wrapper.get('button[aria-label="Com que frequência"]').text()).toContain('A cada 2 horas, das 8h às 20h')
    expect(text(wrapper)).toContain('Cada olhada usa o seu plano do Claude, como uma conversa curta.')
    expect(wrapper.get('[data-test="look-around-weekdays"]').attributes('aria-checked')).toBe('true')
    expect(wrapper.get('[data-test="look-around-weekdays"]').attributes('aria-label')).toBe('Só em dias úteis')
    const input = wrapper.get<HTMLInputElement>('[data-test="look-around-focus"]')
    expect(input.element.value).toBe('PRs')
    expect(input.attributes('maxlength')).toBe('500')
    expect(input.attributes('placeholder')).toBe('PRs esperando por mim, itens parados, issues desta semana')
    expect(text(wrapper)).toContain('Opcional. Deixe vazio para procurar qualquer coisa que espere por você.')
    expect(text(wrapper)).toContain('O Maestro precisa estar rodando neste computador.')
  })

  it('trocar a frequência manda só { every }', async () => {
    const { wrapper } = await mountSection()
    await pickFromMenu(wrapper, 'Com que frequência', 'Duas vezes por dia, às 8h e às 13h')
    expect(patches).toEqual([{ look_around: { every: 'twice-daily' } }])
  })

  it('a chave de dias úteis manda só { weekdaysOnly }', async () => {
    const { wrapper } = await mountSection()
    await wrapper.get('[data-test="look-around-weekdays"]').trigger('click')
    await flushPromises()
    expect(patches).toEqual([{ look_around: { weekdaysOnly: false } }])
  })

  it('a recusa volta o valor e mostra o aviso', async () => {
    patchAnswer = () => jsonResponse({ detail: { code: 'look_around_invalid', message: 'Não foi possível salvar.' } }, 422)
    const { wrapper } = await mountSection()
    await wrapper.get('[data-test="look-around-weekdays"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-test="look-around-weekdays"]').attributes('aria-checked')).toBe('true')
    expect(useNoticeStore(pinia).message).toBe('Não foi possível salvar.')
  })

  it('mostra o valor pedido enquanto a resposta não chega', async () => {
    let answer!: (response: Response) => void
    vi.stubGlobal('fetch', routeFetch({
      'PATCH /api/bots/b1': () => new Promise<Response>((resolve) => { answer = resolve }) as unknown as Response,
      'GET /api/bots/b1/up-next': () => jsonResponse(null),
      'GET /api/bots/b1/tidy-up': () => jsonResponse(null),
    }))
    const { wrapper } = await mountSection()
    await wrapper.get('[data-test="look-around-weekdays"]').trigger('click')
    expect(wrapper.get('[data-test="look-around-weekdays"]').attributes('aria-checked')).toBe('false')
    answer(jsonResponse({ ...bot, look_around: { ...bot.look_around, weekdaysOnly: false } }))
    await flushPromises()
    expect(wrapper.get('[data-test="look-around-weekdays"]').attributes('aria-checked')).toBe('false')
  })
})

describe('BotLookAroundSettings: o campo "Procurar por"', () => {
  it('salva ao sair do campo', async () => {
    const { wrapper } = await mountSection()
    const input = wrapper.get<HTMLInputElement>('[data-test="look-around-focus"]')
    await input.setValue('issues desta semana')
    await input.trigger('blur')
    await flushPromises()
    expect(patches).toEqual([{ look_around: { focus: 'issues desta semana' } }])
  })

  it('Enter salva, e o blur que vem depois não salva de novo', async () => {
    const { wrapper } = await mountSection()
    const input = wrapper.get<HTMLInputElement>('[data-test="look-around-focus"]')
    await input.setValue('PRs parados')
    await input.trigger('keydown.enter')
    await input.trigger('blur')
    await flushPromises()
    expect(patches).toEqual([{ look_around: { focus: 'PRs parados' } }])
  })

  it('não salva um texto igual ao salvo', async () => {
    const { wrapper } = await mountSection({ look_around: { on: true, every: 'every-4h', weekdaysOnly: true, focus: 'PRs' } })
    const input = wrapper.get<HTMLInputElement>('[data-test="look-around-focus"]')
    await input.setValue('PRs ')
    await input.trigger('blur')
    await flushPromises()
    expect(patches).toEqual([])
  })

  it('apagar o texto limpa o foco', async () => {
    const { wrapper } = await mountSection({ look_around: { on: true, every: 'every-4h', weekdaysOnly: true, focus: 'PRs' } })
    const input = wrapper.get<HTMLInputElement>('[data-test="look-around-focus"]')
    await input.setValue('')
    await input.trigger('blur')
    await flushPromises()
    expect(patches).toEqual([{ look_around: { focus: null } }])
  })

  it('salva o que foi digitado ao desmontar', async () => {
    const { wrapper } = await mountSection()
    await wrapper.get<HTMLInputElement>('[data-test="look-around-focus"]').setValue('itens parados')
    wrapper.unmount()
    await flushPromises()
    expect(patches).toEqual([{ look_around: { focus: 'itens parados' } }])
  })

  it('acompanha a mudança feita pelo bot quando a pessoa não está digitando', async () => {
    const { wrapper, bots } = await mountSection()
    bots.bots = [{ ...bot, look_around: { ...bot.look_around, focus: 'o que o bot escreveu' } }]
    await flushPromises()
    expect(wrapper.get<HTMLInputElement>('[data-test="look-around-focus"]').element.value).toBe('o que o bot escreveu')
  })

  it('não troca o texto de quem está digitando', async () => {
    const { wrapper, bots } = await mountSection()
    const input = wrapper.get<HTMLInputElement>('[data-test="look-around-focus"]')
    await input.trigger('focus')
    await input.setValue('meu texto')
    bots.bots = [{ ...bot, look_around: { ...bot.look_around, focus: 'o que o bot escreveu' } }]
    await flushPromises()
    expect(input.element.value).toBe('meu texto')
  })

  it('a recusa devolve o texto salvo', async () => {
    patchAnswer = () => jsonResponse({ detail: { code: 'look_around_invalid', message: 'Texto longo demais.' } }, 422)
    const { wrapper } = await mountSection({ look_around: { on: true, every: 'every-4h', weekdaysOnly: true, focus: 'PRs' } })
    const input = wrapper.get<HTMLInputElement>('[data-test="look-around-focus"]')
    await input.setValue('outro')
    await input.trigger('blur')
    await flushPromises()
    expect(input.element.value).toBe('PRs')
    expect(useNoticeStore(pinia).message).toBe('Texto longo demais.')
  })
})

describe('BotLookAroundSettings: última olhada', () => {
  it('mostra quando, quanto levou e quantas sugestões estão abertas', async () => {
    const items = [makeSuggestion({ id: 'a' }), makeSuggestion({ id: 'b' })]
    const { wrapper } = await mountSection({}, makeUpNext({ lastLookedAt: at(4, 8, 30), tookMs: 180_000 }, items))
    expect(text(wrapper)).toContain('Última olhada')
    expect(wrapper.get('[data-test="look-around-last"]').text()).toMatch(/ · levou 3 min · 2 sugestões$/)
  })

  it('a hora vai até o minuto, sem segundos, hoje e em outro dia', async () => {
    const items = [makeSuggestion({ id: 'a' }), makeSuggestion({ id: 'b' })]
    const { wrapper, routines } = await mountSection({}, makeUpNext({ lastLookedAt: at(4, 8, 30) + 42_000, tookMs: 180_000 }, items))
    expect(wrapper.get('[data-test="look-around-last"]').text()).toBe('Hoje às 08:30 · levou 3 min · 2 sugestões')
    routines.upNext = { b1: makeUpNext({ lastLookedAt: at(3, 23, 5) + 7_000, tookMs: 180_000 }, items) }
    await flushPromises()
    expect(wrapper.get('[data-test="look-around-last"]').text()).toBe('3 nov, 23:05 · levou 3 min · 2 sugestões')
  })

  it('uma sugestão no singular, e nunca menos de 1 min', async () => {
    const { wrapper } = await mountSection({}, makeUpNext({ lastLookedAt: at(4, 8, 30), tookMs: 5_000 }, [makeSuggestion()]))
    expect(wrapper.get('[data-test="look-around-last"]').text()).toMatch(/ · levou 1 min · 1 sugestão$/)
  })

  it('"Primeira olhada" quando já há uma marcada', async () => {
    const { wrapper } = await mountSection({}, makeUpNext({ nextAt: at(4, 13) }))
    expect(wrapper.get('[data-test="look-around-last"]').text()).toBe('Primeira olhada: Hoje às 13h')
  })

  it('"A primeira olhada vem…" quando ainda não há hora', async () => {
    const { wrapper } = await mountSection({}, makeUpNext())
    expect(wrapper.get('[data-test="look-around-last"]').text()).toBe('A primeira olhada vem algumas horas depois da sua primeira conversa.')
  })

  it('mostra o erro da última olhada', async () => {
    const { wrapper } = await mountSection({}, makeUpNext({ lastLookedAt: at(4, 8), error: 'O gh não está logado.' }))
    expect(wrapper.get('[data-test="look-around-error"]').text()).toBe('O gh não está logado.')
  })
})

describe('BotLookAroundSettings: Olhar agora', () => {
  it('pede o look', async () => {
    const { wrapper } = await mountSection()
    expect(wrapper.get('[data-test="look-around-now"]').text()).toBe('Olhar agora')
    await wrapper.get('[data-test="look-around-now"]').trigger('click')
    await flushPromises()
    expect(posts).toEqual(['look-now'])
  })

  it('durante o pedido diz "Olhando…" e fica desabilitado', async () => {
    const { wrapper, routines } = await mountSection()
    routines.looking = new Set(['b1'])
    await flushPromises()
    const button = wrapper.get('[data-test="look-around-now"]')
    expect(button.text()).toBe('Olhando…')
    expect(button.attributes('disabled')).toBeDefined()
  })

  it('olhando agora (estado do backend) também desabilita', async () => {
    const { wrapper } = await mountSection({}, makeUpNext({ running: true }))
    const button = wrapper.get('[data-test="look-around-now"]')
    expect(button.text()).toBe('Olhando…')
    expect(button.attributes('disabled')).toBeDefined()
  })

  it('com o bot pausado fica desabilitado', async () => {
    const { wrapper } = await mountSection({ paused: true })
    expect(wrapper.get('[data-test="look-around-now"]').attributes('disabled')).toBeDefined()
  })
})
