import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { defineComponent, h, reactive } from 'vue'
import { routeLocationKey } from 'vue-router'
import BotSettings from '../BotSettings.vue'
import { COLORS } from '../../../bots/mascots'
import { useBotsStore } from '../../../stores/bots'
import { useProjectsStore } from '../../../stores/projects'
import { jsonResponse, makeBot, makeProject, routeFetch } from '../../../test/factories'
import type { Bot } from '../../../types/api'

enableAutoUnmount(afterEach)

const stub = (name: string) => defineComponent({
  name,
  props: ['botId', 'openHistory'],
  setup: (props: { botId: string; openHistory?: boolean }) => () => h('div', { 'data-test': name, 'data-bot': props.botId, 'data-open-history': String(props.openHistory ?? false) }),
})
const STUBS = { BotSoulEditor: stub('soul-stub'), BotMemoryPanel: stub('memory-stub'), BotSkillsList: stub('skills-stub') }

const MODELS = [
  { value: 'default', displayName: 'Padrão', description: '' },
  { value: 'sonnet', displayName: 'Sonnet 5', description: 'Rápido' },
  { value: 'opus', displayName: 'Opus 5', description: 'Capaz' },
]

const PROJECTS = [
  makeProject({ id: 1, name: 'loja-online', path: '/home/vi/dev/loja-online' }),
  makeProject({ id: 2, name: 'paebiruGroov', path: '/home/vi/dev/paebiruGroov' }),
  makeProject({ id: 3, name: 'Sem projeto', path: '/data/scratch', kind: 'scratch' }),
]

let pinia: Pinia
let bot: Bot
let patches: Array<Record<string, unknown>>
let patchAnswer: (body: Record<string, unknown>) => Response
let calls: string[]

function stubBackend() {
  vi.stubGlobal('fetch', routeFetch({
    'GET /api/models': () => jsonResponse(MODELS),
    'GET /api/projects': () => jsonResponse(PROJECTS),
    'PATCH /api/bots/b1': (init) => {
      const body = JSON.parse(String(init?.body)) as Record<string, unknown>
      patches.push(body)
      return patchAnswer(body)
    },
    'POST /api/bots/b1/pause': () => { calls.push('pause'); return jsonResponse({ ...bot, paused: true }) },
    'POST /api/bots/b1/resume': () => { calls.push('resume'); return jsonResponse({ ...bot, paused: false }) },
    'DELETE /api/bots/b1': () => { calls.push('delete'); return new Response(null, { status: 204 }) },
    'GET /api/bots': () => jsonResponse([]),
    'GET /api/bots/overview': () => jsonResponse([]),
    'GET /api/bots/settings': () => jsonResponse({ enabled: true, confirm_new_home: true }),
  }))
}

async function mountSettings(overrides: Partial<Bot> = {}) {
  bot = makeBot({ id: 'b1', name: 'Ana', ...overrides })
  const store = useBotsStore(pinia)
  store.bots = [bot]
  store.loaded = true
  const wrapper = mount(BotSettings, { props: { botId: 'b1' }, global: { plugins: [pinia], stubs: STUBS }, attachTo: document.body })
  await flushPromises()
  return { wrapper, store }
}

type Wrapper = Awaited<ReturnType<typeof mountSettings>>['wrapper']

async function pickFromMenu(wrapper: Wrapper, buttonName: string, optionText: string) {
  await wrapper.get(`button[aria-label="${buttonName}"]`).trigger('click')
  await flushPromises()
  const option = [...document.body.querySelectorAll<HTMLElement>('[role="menuitemradio"]')].find((el) => el.querySelector('[data-test="option-label"]')?.textContent?.trim() === optionText)
  if (!option) throw new Error(`Sem a opção "${optionText}"`)
  option.click()
  await flushPromises()
}

/** A list of options that are all on the screen (`ChoiceList`). */
const choices = (wrapper: Wrapper, test: string) => wrapper.findAll(`[data-test="${test}"]`)
const choice = (wrapper: Wrapper, test: string, value: string) => wrapper.get(`[data-test="${test}"][data-value="${value}"]`)
const chosen = (wrapper: Wrapper, test: string) => choices(wrapper, test).filter((option) => option.attributes('aria-checked') === 'true').map((option) => option.attributes('data-value'))

async function choose(wrapper: Wrapper, test: string, value: string) {
  await choice(wrapper, test, value).trigger('click')
  await flushPromises()
}

const optionLabels = () => [...document.body.querySelectorAll('[role="menuitemradio"] [data-test="option-label"]')].map((el) => el.textContent?.trim())

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  document.body.innerHTML = ''
  patches = []
  calls = []
  patchAnswer = (body) => jsonResponse({ ...bot, ...body })
  stubBackend()
})
afterEach(() => vi.unstubAllGlobals())

describe('BotSettings: cabeçalho', () => {
  it('mostra a imagem e o nome do bot', async () => {
    const { wrapper } = await mountSettings()
    expect(wrapper.get<HTMLInputElement>('[data-test="settings-name"]').element.value).toBe('Ana')
    expect(wrapper.get('[data-test="settings-picture"]').attributes('aria-label')).toBe('Trocar a imagem do bot')
    expect(wrapper.find('[data-test="mascot-option"]').exists()).toBe(false)
  })

  it('renomear grava só o nome, ao sair do campo, e não grava nada quando o nome não mudou', async () => {
    const { wrapper } = await mountSettings()
    const input = wrapper.get('[data-test="settings-name"]')
    await input.trigger('blur')
    await flushPromises()
    expect(patches).toEqual([])
    await input.setValue('  Beatriz  ')
    await input.trigger('blur')
    await flushPromises()
    expect(patches).toEqual([{ name: 'Beatriz' }])
  })

  it('o Enter grava o nome e o Esc desfaz a edição', async () => {
    const { wrapper } = await mountSettings()
    const input = wrapper.get('[data-test="settings-name"]')
    await input.setValue('Caio')
    await input.trigger('keydown', { key: 'Escape' })
    expect((input.element as HTMLInputElement).value).toBe('Ana')
    await input.setValue('Caio')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(patches).toEqual([{ name: 'Caio' }])
  })

  it('um nome vazio volta ao nome do bot sem gravar', async () => {
    const { wrapper } = await mountSettings()
    const input = wrapper.get('[data-test="settings-name"]')
    await input.setValue('   ')
    await input.trigger('blur')
    await flushPromises()
    expect(patches).toEqual([])
    expect((input.element as HTMLInputElement).value).toBe('Ana')
  })

  it('o nome recusado volta ao que estava e mostra o motivo', async () => {
    patchAnswer = () => jsonResponse({ detail: { code: 'bot_name_taken', message: 'Já existe outro bot com esse nome.' } }, 409)
    const { wrapper } = await mountSettings()
    const input = wrapper.get('[data-test="settings-name"]')
    await input.setValue('Caio')
    await input.trigger('blur')
    await flushPromises()
    expect((input.element as HTMLInputElement).value).toBe('Ana')
    expect(wrapper.get('[data-test="settings-error"]').text()).toBe('Já existe outro bot com esse nome.')
  })

  it('a imagem abre o seletor e cada escolha grava só a chave que mudou', async () => {
    const { wrapper, store } = await mountSettings({ mascot: 'A1', color: COLORS[0]! })
    await wrapper.get('[data-test="settings-picture"]').trigger('click')
    expect(wrapper.findAll('[data-test="mascot-option"]').length).toBeGreaterThan(1)
    await wrapper.findAll('[data-test="color-option"]')[3]!.trigger('click')
    await flushPromises()
    expect(patches).toEqual([{ color: COLORS[3] }])
    expect(store.byId('b1')!.color).toBe(COLORS[3])
    await wrapper.findAll('[data-test="mascot-option"]')[2]!.trigger('click')
    await flushPromises()
    expect(Object.keys(patches[1]!)).toEqual(['mascot'])
  })

  it('a cor recusada volta à anterior', async () => {
    patchAnswer = () => jsonResponse({ detail: { code: 'invalid_argument', message: 'Cor inválida.' } }, 400)
    const { wrapper, store } = await mountSettings({ color: COLORS[0]! })
    await wrapper.get('[data-test="settings-picture"]').trigger('click')
    await wrapper.findAll('[data-test="color-option"]')[3]!.trigger('click')
    await flushPromises()
    expect(store.byId('b1')!.color).toBe(COLORS[0])
    expect(wrapper.get('[data-test="settings-error"]').text()).toBe('Cor inválida.')
  })
})

describe('BotSettings: agente', () => {
  it('mostra o aviso do modelo e o padrão dos chats quando o bot não escolheu', async () => {
    const { wrapper } = await mountSettings()
    expect(wrapper.text()).toContain('Vale para as conversas do bot. Um modelo novo vale para conversas novas; a conversa principal continua com o atual.')
    expect(wrapper.get('button[aria-label="Modelo"]').text()).toContain('Padrão das conversas')
    expect(chosen(wrapper, 'settings-effort')).toEqual(['chat-default'])
    expect(choice(wrapper, 'settings-effort', 'chat-default').text()).toBe('Padrão das conversas')
  })

  it('escolher o modelo grava só o modelo; voltar ao padrão grava null', async () => {
    const { wrapper } = await mountSettings()
    await pickFromMenu(wrapper, 'Modelo', 'Opus 5')
    expect(patches).toEqual([{ model: 'opus' }])
    expect(wrapper.get('button[aria-label="Modelo"]').text()).toContain('Opus 5')
    await pickFromMenu(wrapper, 'Modelo', 'Padrão das conversas')
    expect(patches[1]).toEqual({ model: null })
  })

  it('escolher o raciocínio grava só o raciocínio', async () => {
    const { wrapper } = await mountSettings()
    expect(choices(wrapper, 'settings-effort').map((option) => option.text())).toEqual(['Padrão das conversas', 'baixo', 'médio', 'alto', 'muito alto', 'máximo'])
    await choose(wrapper, 'settings-effort', 'high')
    expect(patches).toEqual([{ effort: 'high' }])
    expect(chosen(wrapper, 'settings-effort')).toEqual(['high'])
    await choose(wrapper, 'settings-effort', 'chat-default')
    expect(patches[1]).toEqual({ effort: null })
  })

  it('o modelo recusado volta ao que estava', async () => {
    patchAnswer = () => jsonResponse({ detail: { code: 'invalid_argument', message: 'Modelo desconhecido.' } }, 400)
    const { wrapper } = await mountSettings({ model: 'sonnet' })
    await pickFromMenu(wrapper, 'Modelo', 'Opus 5')
    expect(wrapper.get('button[aria-label="Modelo"]').text()).toContain('Sonnet 5')
    expect(wrapper.get('[data-test="settings-error"]').text()).toBe('Modelo desconhecido.')
  })
})

describe('BotSettings: projeto', () => {
  const projectButton = (wrapper: Wrapper) => wrapper.get('button[aria-label="Projeto"]')
  const projectReads = () => vi.mocked(fetch).mock.calls.filter(([url]) => String(url) === '/api/projects').length

  it('é a primeira linha do grupo Agente, com o título, a descrição e o projeto atual', async () => {
    const { wrapper } = await mountSettings({ linked_project_id: 2 })
    const agent = wrapper.findAll('section').find((section) => section.find('h2').exists() && section.get('h2').text() === 'Agente')!
    const first = agent.element.children[1]!
    expect(first.textContent).toContain('Projeto')
    expect(first.textContent).toContain('Onde o bot trabalha quando você não diz outro projeto.')
    expect(first.querySelector('button[aria-label="Projeto"]')).not.toBeNull()
    expect(projectButton(wrapper).text()).toContain('paebiruGroov')
  })

  it('oferece Nenhum e os projetos comuns, sem o "Sem projeto"', async () => {
    const { wrapper } = await mountSettings()
    await projectButton(wrapper).trigger('click')
    await flushPromises()
    expect(optionLabels()).toEqual(['Nenhum (bot geral)', 'loja-online', 'paebiruGroov'])
  })

  it('trocar grava só linked_project_id; "Nenhum" grava null', async () => {
    const { wrapper, store } = await mountSettings({ linked_project_id: 1 })
    await pickFromMenu(wrapper, 'Projeto', 'paebiruGroov')
    expect(patches).toEqual([{ linked_project_id: 2 }])
    expect(store.byId('b1')!.linked_project_id).toBe(2)
    expect(projectButton(wrapper).text()).toContain('paebiruGroov')
    await pickFromMenu(wrapper, 'Projeto', 'Nenhum (bot geral)')
    expect(patches[1]).toEqual({ linked_project_id: null })
    expect(projectButton(wrapper).text()).toContain('Nenhum (bot geral)')
  })

  it('a troca recusada volta ao projeto anterior e mostra o motivo', async () => {
    patchAnswer = () => jsonResponse({ detail: { code: 'invalid_argument', message: 'Projeto não encontrado.' } }, 400)
    const { wrapper } = await mountSettings({ linked_project_id: 1 })
    await pickFromMenu(wrapper, 'Projeto', 'paebiruGroov')
    expect(projectButton(wrapper).text()).toContain('loja-online')
    expect(wrapper.get('[data-test="settings-error"]').text()).toBe('Projeto não encontrado.')
  })

  it('um id que a store não conhece aparece como "Nenhum (bot geral)"', async () => {
    const { wrapper } = await mountSettings({ linked_project_id: 99 })
    expect(projectButton(wrapper).text()).toContain('Nenhum (bot geral)')
  })

  it('com um id que a store não conhece, escolher Nenhum ainda limpa o projeto', async () => {
    const { wrapper } = await mountSettings({ linked_project_id: 99 })
    await pickFromMenu(wrapper, 'Projeto', 'Nenhum (bot geral)')
    expect(patches).toEqual([{ linked_project_id: null }])
  })

  it('pede os projetos à store quando ainda não vieram, e só então', async () => {
    await mountSettings()
    expect(projectReads()).toBe(1)
    await mountSettings()
    expect(projectReads()).toBe(1)
    expect(useProjectsStore().loaded).toBe(true)
  })
})

describe('BotSettings: permissões', () => {
  it('oferece "Igual às conversas" e os modos, sem o planejamento', async () => {
    const { wrapper } = await mountSettings()
    expect(wrapper.text()).toContain('Com o que as conversas novas começam. O que passar disso o bot pergunta na própria conversa.')
    expect(chosen(wrapper, 'settings-permission')).toEqual(['same-as-chats'])
    expect(choices(wrapper, 'settings-permission').map((option) => option.get('span > span').text())).toEqual(['Igual às conversas', 'Pede permissão', 'Aceita edições', 'Sem perguntas', 'Automático', 'Só o pré-aprovado'])
    expect(document.body.textContent).toContain('Começa como qualquer conversa nova, com a permissão que você usa no Maestro.')
  })

  it('escolher um modo grava só o modo; "Igual às conversas" grava null', async () => {
    const { wrapper } = await mountSettings()
    await choose(wrapper, 'settings-permission', 'acceptEdits')
    expect(patches).toEqual([{ permission_mode: 'acceptEdits' }])
    await choose(wrapper, 'settings-permission', 'same-as-chats')
    expect(patches[1]).toEqual({ permission_mode: null })
  })

  it('"Sem perguntas" pede confirmação e só grava depois dela', async () => {
    const { wrapper } = await mountSettings()
    await choose(wrapper, 'settings-permission', 'bypassPermissions')
    expect(document.body.querySelector('[data-test="bypass-overlay"]')).not.toBeNull()
    expect(patches).toEqual([])
    ;(document.body.querySelector('[data-test="bypass-cancel"]') as HTMLElement).click()
    await flushPromises()
    expect(patches).toEqual([])
    expect(chosen(wrapper, 'settings-permission')).toEqual(['same-as-chats'])
    await choose(wrapper, 'settings-permission', 'bypassPermissions')
    ;(document.body.querySelector('[data-test="bypass-confirm"]') as HTMLElement).click()
    await flushPromises()
    expect(patches).toEqual([{ permission_mode: 'bypassPermissions' }])
    expect(chosen(wrapper, 'settings-permission')).toEqual(['bypassPermissions'])
  })

  it('escolher de novo o modo que o bot já tem não grava nem pede confirmação', async () => {
    const { wrapper } = await mountSettings({ permission_mode: 'bypassPermissions' })
    await choose(wrapper, 'settings-permission', 'bypassPermissions')
    expect(document.body.querySelector('[data-test="bypass-overlay"]')).toBeNull()
    await choose(wrapper, 'settings-permission', 'bypassPermissions')
    expect(patches).toEqual([])
  })

  it('a permissão recusada volta à anterior', async () => {
    patchAnswer = () => jsonResponse({ detail: { code: 'invalid_argument', message: 'Modo inválido.' } }, 400)
    const { wrapper } = await mountSettings({ permission_mode: 'default' })
    await choose(wrapper, 'settings-permission', 'auto')
    expect(chosen(wrapper, 'settings-permission')).toEqual(['default'])
    expect(wrapper.get('[data-test="settings-error"]').text()).toBe('Modo inválido.')
  })
})

describe('BotSettings: escolhas seguidas', () => {
  it('a resposta de uma escolha antiga não apaga a mais nova que repete o valor de outra', async () => {
    const releases: Array<() => void> = []
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/models': () => jsonResponse(MODELS),
      'GET /api/projects': () => jsonResponse(PROJECTS),
      'PATCH /api/bots/b1': (init) => {
        const body = JSON.parse(String(init?.body)) as Record<string, unknown>
        patches.push(body)
        return new Promise<Response>((resolve) => { releases.push(() => resolve(jsonResponse({ ...bot, ...body }))) }) as unknown as Response
      },
    }))
    const { wrapper } = await mountSettings({ items_stale: '7' })
    await choice(wrapper, 'settings-stale', '3').trigger('click')
    await choice(wrapper, 'settings-stale', '14').trigger('click')
    await choice(wrapper, 'settings-stale', '3').trigger('click')
    expect(patches).toEqual([{ items_stale: '3' }, { items_stale: '14' }, { items_stale: '3' }])
    // The first answer comes while the last choice (the same value) is still on its way.
    releases[0]!()
    await flushPromises()
    expect(chosen(wrapper, 'settings-stale')).toEqual(['3'])
    // The first answer is the bot of the store now, but the screen keeps showing what was asked for last.
    releases[1]!()
    await flushPromises()
    expect(chosen(wrapper, 'settings-stale')).toEqual(['3'])
    releases[2]!()
    await flushPromises()
    expect(chosen(wrapper, 'settings-stale')).toEqual(['3'])
  })
})

describe('BotSettings: ativo e itens', () => {
  it('o interruptor Ativo pausa e retoma', async () => {
    const { wrapper, store } = await mountSettings()
    const toggle = wrapper.get('[data-test="settings-active"]')
    expect(toggle.attributes('aria-checked')).toBe('true')
    expect(toggle.attributes('aria-label')).toBe('Ativo')
    await toggle.trigger('click')
    await flushPromises()
    expect(calls).toEqual(['pause'])
    expect(store.byId('b1')!.paused).toBe(true)
    expect(wrapper.get('[data-test="settings-active"]').attributes('aria-checked')).toBe('false')
    await wrapper.get('[data-test="settings-active"]').trigger('click')
    await flushPromises()
    expect(calls).toEqual(['pause', 'resume'])
  })

  it('um bot pausado aparece desligado e a recusa volta o interruptor', async () => {
    vi.stubGlobal('fetch', routeFetch({
      'POST /api/bots/b1/resume': () => jsonResponse({ detail: { code: 'bots_disabled', message: 'Os bots estão desligados.' } }, 409),
    }))
    const { wrapper } = await mountSettings({ paused: true })
    expect(wrapper.get('[data-test="settings-active"]').attributes('aria-checked')).toBe('false')
    await wrapper.get('[data-test="settings-active"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-test="settings-active"]').attributes('aria-checked')).toBe('false')
    expect(wrapper.get('[data-test="settings-error"]').text()).toBe('Os bots estão desligados.')
  })

  it('"Marcar itens como parados depois de" oferece 3, 5, 7, 14 dias e Nunca, e grava só items_stale', async () => {
    const { wrapper } = await mountSettings({ items_stale: '7' })
    expect(wrapper.text()).toContain('Marcar itens como parados depois de')
    const options = choices(wrapper, 'settings-stale')
    expect(options.map((o) => o.text())).toEqual(['3 dias', '5 dias', '7 dias', '14 dias', 'Nunca'])
    expect(chosen(wrapper, 'settings-stale')).toEqual(['7'])
    await choice(wrapper, 'settings-stale', '14').trigger('click')
    await flushPromises()
    await choice(wrapper, 'settings-stale', 'never').trigger('click')
    await flushPromises()
    expect(patches).toEqual([{ items_stale: '14' }, { items_stale: 'never' }])
    expect(chosen(wrapper, 'settings-stale')).toEqual(['never'])
  })

  it('o prazo recusado volta ao anterior', async () => {
    patchAnswer = () => jsonResponse({ detail: { code: 'invalid_argument', message: 'Prazo inválido.' } }, 400)
    const { wrapper } = await mountSettings({ items_stale: '7' })
    await choice(wrapper, 'settings-stale', '3').trigger('click')
    await flushPromises()
    expect(chosen(wrapper, 'settings-stale')).toEqual(['7'])
    expect(chosen(wrapper, 'settings-stale')).not.toContain('3')
  })
})

describe('BotSettings: alma, memória e skills', () => {
  it('mostra os três blocos do bot', async () => {
    const { wrapper } = await mountSettings()
    expect(wrapper.get('[data-test="soul-stub"]').attributes('data-bot')).toBe('b1')
    expect(wrapper.get('[data-test="memory-stub"]').attributes('data-bot')).toBe('b1')
    expect(wrapper.get('[data-test="skills-stub"]').attributes('data-bot')).toBe('b1')
    const headings = wrapper.findAll('h2, h3').map((h) => h.text())
    expect(headings).toEqual(expect.arrayContaining(['Alma', 'Memória', 'Skills']))
    expect(wrapper.text()).toContain('Alma e memória')
  })
})

describe('BotSettings: notificações', () => {
  const key = (name: string) => `[data-test="settings-notify-${name}"]`

  it('mostra o silenciar e os três interruptores com a descrição de cada um', async () => {
    const { wrapper } = await mountSettings()
    expect(wrapper.get('[data-test="settings-mute"]').attributes('aria-label')).toBe('Silenciar notificações')
    expect(wrapper.text()).toContain('Para de enviar avisos do sistema. A marca de não lido continua.')
    expect(wrapper.get(key('needsPermission')).attributes('aria-label')).toBe('Precisa de permissão')
    expect(wrapper.get(key('taskComplete')).attributes('aria-label')).toBe('Tarefa concluída')
    expect(wrapper.get(key('couldNotFinish')).attributes('aria-label')).toBe('Não conseguiu terminar')
    expect(wrapper.text()).toContain('Quando o bot ou um ajudante pede sua aprovação.')
    expect(wrapper.text()).toContain('Quando uma conversa, uma automação ou um ajudante termina.')
    expect(wrapper.text()).toContain('Quando uma execução de automação ou um ajudante falha.')
  })

  it('cada interruptor grava as notificações com só a chave dele trocada', async () => {
    const { wrapper } = await mountSettings()
    await wrapper.get(key('taskComplete')).trigger('click')
    await flushPromises()
    expect(patches).toEqual([{ notifications: { needsPermission: true, taskComplete: false, couldNotFinish: true, muted: false } }])
    expect(wrapper.get(key('taskComplete')).attributes('aria-checked')).toBe('false')
    await wrapper.get(key('couldNotFinish')).trigger('click')
    await flushPromises()
    expect(patches[1]).toEqual({ notifications: { needsPermission: true, taskComplete: false, couldNotFinish: false, muted: false } })
  })

  it('"Silenciar" liga o muted, mostra os três desligados e os deixa inativos', async () => {
    const { wrapper } = await mountSettings()
    await wrapper.get('[data-test="settings-mute"]').trigger('click')
    await flushPromises()
    expect(patches).toEqual([{ notifications: { needsPermission: true, taskComplete: true, couldNotFinish: true, muted: true } }])
    for (const name of ['needsPermission', 'taskComplete', 'couldNotFinish']) {
      expect(wrapper.get(key(name)).attributes('aria-checked')).toBe('false')
      expect(wrapper.get(key(name)).attributes('disabled')).toBeDefined()
    }
    await wrapper.get(key('taskComplete')).trigger('click')
    await flushPromises()
    expect(patches).toHaveLength(1)
  })

  it('tirar o silêncio devolve os três como estavam', async () => {
    const { wrapper } = await mountSettings({ notifications: { needsPermission: true, taskComplete: false, couldNotFinish: true, muted: true } })
    expect(wrapper.get(key('taskComplete')).attributes('aria-checked')).toBe('false')
    expect(wrapper.get(key('needsPermission')).attributes('aria-checked')).toBe('false')
    await wrapper.get('[data-test="settings-mute"]').trigger('click')
    await flushPromises()
    expect(patches).toEqual([{ notifications: { needsPermission: true, taskComplete: false, couldNotFinish: true, muted: false } }])
    expect(wrapper.get(key('needsPermission')).attributes('aria-checked')).toBe('true')
    expect(wrapper.get(key('taskComplete')).attributes('aria-checked')).toBe('false')
  })

  it('o interruptor recusado volta ao que estava', async () => {
    patchAnswer = () => jsonResponse({ detail: { code: 'invalid_argument', message: 'Recusado.' } }, 400)
    const { wrapper } = await mountSettings()
    await wrapper.get(key('needsPermission')).trigger('click')
    await flushPromises()
    expect(wrapper.get(key('needsPermission')).attributes('aria-checked')).toBe('true')
    expect(wrapper.get('[data-test="settings-error"]').text()).toBe('Recusado.')
  })
})

describe('BotSettings: apagar', () => {
  it('pede a mesma confirmação do menu e só apaga depois do ok', async () => {
    const { wrapper } = await mountSettings()
    expect(wrapper.get('[data-test="settings-delete"]').text()).toBe('Apagar bot…')
    await wrapper.get('[data-test="settings-delete"]').trigger('click')
    const dialog = document.body.querySelector('[role="dialog"]')!
    expect(dialog.textContent).toContain('Apagar Ana?')
    expect(dialog.textContent).toContain(`A pasta continua em ${bot.home}, com a alma e a memória.`)
    expect(calls).toEqual([])
    ;(document.body.querySelector('[data-test="confirm-cancel"]') as HTMLElement).click()
    await flushPromises()
    expect(calls).toEqual([])
    expect(wrapper.emitted('deleted')).toBeUndefined()
    await wrapper.get('[data-test="settings-delete"]').trigger('click')
    ;(document.body.querySelector('[data-test="confirm-ok"]') as HTMLElement).click()
    await flushPromises()
    expect(calls).toEqual(['delete'])
    expect(wrapper.emitted('deleted')).toHaveLength(1)
  })

  it('uma recusa do backend aparece e o bot continua', async () => {
    vi.stubGlobal('fetch', routeFetch({
      'DELETE /api/bots/b1': () => jsonResponse({ detail: { code: 'bot_unsaved_drafts', message: 'A pasta tem alterações não salvas no editor.' } }, 409),
    }))
    const { wrapper } = await mountSettings()
    await wrapper.get('[data-test="settings-delete"]').trigger('click')
    ;(document.body.querySelector('[data-test="confirm-ok"]') as HTMLElement).click()
    await flushPromises()
    expect(wrapper.get('[data-test="settings-error"]').text()).toBe('A pasta tem alterações não salvas no editor.')
    expect(wrapper.emitted('deleted')).toBeUndefined()
    expect(document.body.querySelector('[role="dialog"]')).toBeNull()
  })
})

describe('BotSettings: bot que sumiu', () => {
  it('não mostra nada quando o bot não está mais na lista', async () => {
    const { wrapper, store } = await mountSettings()
    store.bots = []
    await flushPromises()
    expect(wrapper.find('[data-test="bot-settings"]').exists()).toBe(false)
  })
})

describe('BotSettings: grupo Agenda', () => {
  const groupTitles = (wrapper: Wrapper) => wrapper.findAll('h2').map((h) => h.text())

  it('vem depois do grupo do agente, com a ronda e a Arrumação da memória', async () => {
    const { wrapper } = await mountSettings()
    const titles = groupTitles(wrapper)
    expect(titles.indexOf('Agenda')).toBe(titles.indexOf('Agente') + 1)
    expect(wrapper.find('#look-around').exists()).toBe(true)
    expect(wrapper.find('#tidy-up').exists()).toBe(true)
    expect(wrapper.get('#look-around').text()).toContain('Ronda')
    expect(wrapper.get('#tidy-up').text()).toContain('Arrumação da memória')
  })

  it('lê as rotinas do bot ao abrir', async () => {
    await mountSettings()
    expect(vi.mocked(fetch).mock.calls.map(([url]) => String(url))).toEqual(expect.arrayContaining(['/api/bots/b1/up-next', '/api/bots/b1/tidy-up']))
  })

  describe('?section=', () => {
    let scrolled: string[]

    beforeEach(() => {
      scrolled = []
      Element.prototype.scrollIntoView = function scrollIntoView(this: Element) { scrolled.push(this.id) }
    })
    afterEach(() => { delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView })

    async function mountAt(section: string | undefined) {
      bot = makeBot({ id: 'b1', name: 'Ana' })
      const store = useBotsStore(pinia)
      store.bots = [bot]
      store.loaded = true
      const route = reactive({ query: section ? { panel: 'settings', section } : { panel: 'settings' } })
      const wrapper = mount(BotSettings, {
        props: { botId: 'b1' },
        global: { plugins: [pinia], stubs: STUBS, provide: { [routeLocationKey as symbol]: route } },
        attachTo: document.body,
      })
      await flushPromises()
      return { wrapper, route }
    }

    it('rola até a arrumação e põe o foco no cabeçalho dela', async () => {
      await mountAt('tidy-up')
      expect(scrolled).toEqual(['tidy-up'])
      expect(document.activeElement?.getAttribute('data-test')).toBe('tidy-up-title')
    })

    it('rola até a ronda', async () => {
      await mountAt('look-around')
      expect(scrolled).toEqual(['look-around'])
      expect(document.activeElement?.getAttribute('data-test')).toBe('look-around-title')
    })

    it('rola até a Memória', async () => {
      await mountAt('memory')
      expect(scrolled).toEqual(['memory'])
    })

    it('memory-history rola até a Memória e manda o painel abrir o Histórico', async () => {
      const { wrapper } = await mountAt('memory-history')
      expect(scrolled).toEqual(['memory'])
      expect(wrapper.get('[data-test="memory-stub"]').attributes('data-open-history')).toBe('true')
    })

    it('memory, sozinha, não pede o Histórico', async () => {
      const { wrapper } = await mountAt('memory')
      expect(wrapper.get('[data-test="memory-stub"]').attributes('data-open-history')).toBe('false')
    })

    it('segue a seção quando ela muda com o painel já aberto', async () => {
      const { route } = await mountAt('look-around')
      route.query = { panel: 'settings', section: 'tidy-up' }
      await flushPromises()
      expect(scrolled).toEqual(['look-around', 'tidy-up'])
    })

    it('sem seção, ou com uma que não existe, não rola', async () => {
      await mountAt(undefined)
      await mountAt('nada')
      expect(scrolled).toEqual([])
    })
  })
})
