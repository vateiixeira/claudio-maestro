import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { defineComponent, h } from 'vue'
import NewBotDialog from '../NewBotDialog.vue'
import { COLORS, PICKABLE_MASCOTS } from '../../../bots/mascots'
import { useNewBotStore } from '../../../stores/newBot'
import { useProjectsStore } from '../../../stores/projects'
import { jsonResponse, makeBot, makeProject, routeFetch } from '../../../test/factories'

enableAutoUnmount(afterEach)

const Blank = defineComponent({ render: () => h('div') })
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

function makeRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', name: 'home', component: Blank },
      { path: '/bots/:id', name: 'bot', component: Blank },
    ],
  })
}

let pinia: ReturnType<typeof createPinia>
let posted: Array<Record<string, unknown>>

function stubFetch(create: () => Response = () => jsonResponse(makeBot({ id: 'novo', name: 'Novo bot' }), 201)) {
  posted = []
  vi.stubGlobal('fetch', routeFetch({
    'GET /api/models': () => jsonResponse(MODELS),
    'GET /api/projects': () => jsonResponse(PROJECTS),
    'POST /api/bots': (init) => {
      posted.push(JSON.parse(String(init?.body)))
      return create()
    },
    'GET /api/bots': () => jsonResponse([]),
    'GET /api/bots/overview': () => jsonResponse([]),
    'GET /api/bots/settings': () => jsonResponse({ enabled: true, confirm_new_home: true }),
  }))
}

async function open() {
  const router = makeRouter()
  await router.push('/')
  useNewBotStore().open()
  const wrapper = mount(NewBotDialog, { global: { plugins: [pinia, router] }, attachTo: document.body })
  await flushPromises()
  return { wrapper, router }
}

type Wrapper = Awaited<ReturnType<typeof open>>['wrapper']
const name = (w: Wrapper) => w.find('[data-test="new-bot-name"]')
const identity = (w: Wrapper) => w.find('[data-test="new-bot-identity"]')
const create = (w: Wrapper) => w.find('[data-test="new-bot-create"]')
const cancel = (w: Wrapper) => w.find('[data-test="new-bot-cancel"]')
const pressed = (w: Wrapper, kind: 'mascot' | 'color') =>
  w.findAll(`[data-test="${kind}-option"]`).findIndex((b) => b.attributes('aria-pressed') === 'true')

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  stubFetch()
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  document.body.innerHTML = ''
})

describe('NewBotDialog: abrir e sortear', () => {
  it('abre como diálogo modal com o título, a imagem e os botões', async () => {
    const { wrapper } = await open()
    const dialog = wrapper.find('[role="dialog"]')
    expect(dialog.attributes('aria-modal')).toBe('true')
    expect(dialog.text()).toContain('Novo bot')
    expect(wrapper.findAll('[data-test="mascot-option"]')).toHaveLength(PICKABLE_MASCOTS.length)
    expect(create(wrapper).text()).toBe('Criar')
    expect(cancel(wrapper).text()).toBe('Cancelar')
    expect(wrapper.text()).toContain('Ctrl+Enter para criar')
  })

  it('sorteia o mascote e a cor entre os que se escolhem ao abrir', async () => {
    vi.spyOn(Math, 'random').mockReturnValueOnce(0.5).mockReturnValueOnce(0.99)
    const { wrapper } = await open()
    expect(pressed(wrapper, 'mascot')).toBe(Math.floor(0.5 * PICKABLE_MASCOTS.length))
    expect(pressed(wrapper, 'color')).toBe(COLORS.length - 1)
  })

  it('cada abertura sorteia de novo: o sorteio nunca cai no mascote aposentado', async () => {
    vi.spyOn(Math, 'random').mockReturnValue(0.999999)
    const { wrapper } = await open()
    expect(pressed(wrapper, 'mascot')).toBe(PICKABLE_MASCOTS.length - 1)
  })

  it('escolher outro mascote e outra cor muda a prévia e o que é enviado', async () => {
    const { wrapper } = await open()
    await wrapper.findAll('[data-test="mascot-option"]')[2]!.trigger('click')
    await wrapper.findAll('[data-test="color-option"]')[3]!.trigger('click')
    await create(wrapper).trigger('click')
    await flushPromises()
    expect(posted[0]).toMatchObject({ mascot: PICKABLE_MASCOTS[2], color: COLORS[3] })
  })

  it('leva o foco para o campo do nome', async () => {
    const { wrapper } = await open()
    expect(document.activeElement).toBe(name(wrapper).element)
  })
})

describe('NewBotDialog: identidade, contador e limite', () => {
  it('só mostra o contador a partir de 800 caracteres', async () => {
    const { wrapper } = await open()
    await identity(wrapper).setValue('a'.repeat(799))
    expect(wrapper.find('[data-test="new-bot-counter"]').exists()).toBe(false)
    await identity(wrapper).setValue('a'.repeat(800))
    expect(wrapper.find('[data-test="new-bot-counter"]').text()).toBe('800/1000')
    expect(create(wrapper).attributes('disabled')).toBeUndefined()
  })

  it('acima de 1000 avisa "Longo demais" e desliga o Criar', async () => {
    const { wrapper } = await open()
    await identity(wrapper).setValue('a'.repeat(1000))
    expect(create(wrapper).attributes('disabled')).toBeUndefined()
    await identity(wrapper).setValue('a'.repeat(1001))
    expect(wrapper.find('[data-test="new-bot-counter"]').text()).toBe('Longo demais · 1001/1000')
    expect(create(wrapper).attributes('disabled')).toBeDefined()
    await create(wrapper).trigger('click')
    expect(posted).toHaveLength(0)
  })

  it('conta code points como o backend: 600 emojis são 600, não 1200', async () => {
    const { wrapper } = await open()
    await identity(wrapper).setValue('😀'.repeat(900))
    expect(wrapper.find('[data-test="new-bot-counter"]').text()).toBe('900/1000')
    expect(create(wrapper).attributes('disabled')).toBeUndefined()
    await identity(wrapper).setValue('😀'.repeat(1001))
    expect(wrapper.find('[data-test="new-bot-counter"]').text()).toBe('Longo demais · 1001/1000')
  })

  it('o campo do nome para em 64 caracteres, o limite do backend', async () => {
    const { wrapper } = await open()
    expect(name(wrapper).attributes('maxlength')).toBe('64')
  })

  it('o contador é anunciado a quem usa leitor de tela e ligado ao campo', async () => {
    const { wrapper } = await open()
    await identity(wrapper).setValue('a'.repeat(900))
    const counter = wrapper.find('[data-test="new-bot-counter"]')
    expect(identity(wrapper).attributes('aria-describedby')).toBe(counter.attributes('id'))
    expect(counter.attributes('aria-live')).toBe('polite')
  })
})

describe('NewBotDialog: modelo e raciocínio', () => {
  it('começa usando o padrão dos chats, sem os seletores, e envia modelo e raciocínio nulos', async () => {
    const { wrapper } = await open()
    expect(wrapper.text()).toContain('Usando o padrão dos seus chats.')
    expect(wrapper.find('button[aria-label="Modelo"]').exists()).toBe(false)
    await create(wrapper).trigger('click')
    await flushPromises()
    expect(posted[0]).toMatchObject({ model: null, effort: null })
  })

  it('desmarcar o padrão mostra o modelo e o raciocínio do provedor claude', async () => {
    const { wrapper } = await open()
    await wrapper.find('[data-test="new-bot-defaults"]').setValue(false)
    expect(wrapper.text()).not.toContain('Usando o padrão dos seus chats.')
    const model = wrapper.find('button[aria-label="Modelo"]')
    expect(model.text()).toContain('Padrão dos chats')
    await model.trigger('click')
    await flushPromises()
    const labels = [...document.body.querySelectorAll('[role="menuitemradio"]')].map((el) => el.textContent)
    expect(labels.join('|')).toContain('Sonnet 5')
    expect(labels.join('|')).toContain('Opus 5')
    expect(labels.some((label) => label?.trim() === 'Padrão')).toBe(false)
    const opus = [...document.body.querySelectorAll<HTMLElement>('[role="menuitemradio"]')].find((el) => el.textContent?.includes('Opus 5'))!
    opus.click()
    await flushPromises()
    await wrapper.find('button[aria-label="Raciocínio"]').trigger('click')
    await flushPromises()
    const high = [...document.body.querySelectorAll<HTMLElement>('[role="menuitemradio"]')].find((el) => el.textContent?.trim() === 'alto')!
    high.click()
    await flushPromises()
    await create(wrapper).trigger('click')
    await flushPromises()
    expect(posted[0]).toMatchObject({ model: 'opus', effort: 'high' })
  })
})

const projectButton = (w: Wrapper) => w.get('button[aria-label="Projeto"]')
const menuItems = () => [...document.body.querySelectorAll<HTMLElement>('[role="menuitemradio"]')]
const textOf = (item: HTMLElement, part: 'label' | 'description') => item.querySelector(`[data-test="option-${part}"]`)?.textContent?.trim()

async function pickProject(w: Wrapper, label: string) {
  await projectButton(w).trigger('click')
  await flushPromises()
  const option = menuItems().find((item) => textOf(item, 'label') === label)
  if (!option) throw new Error(`Sem a opção "${label}"`)
  option.click()
  await flushPromises()
}

const projectReads = () => vi.mocked(fetch).mock.calls.filter(([url]) => String(url) === '/api/projects').length

describe('NewBotDialog: projeto', () => {
  it('o campo Projeto vem depois do nome e antes da identidade, com a dica', async () => {
    const { wrapper } = await open()
    const button = projectButton(wrapper).element
    expect(name(wrapper).element.compareDocumentPosition(button) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(button.compareDocumentPosition(identity(wrapper).element) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    const field = wrapper.get('[data-test="new-bot-project"]')
    expect(field.text()).toContain('Projeto')
    expect(field.text()).toContain('O bot começa sabendo onde trabalhar. Você pode trocar depois.')
  })

  it('o padrão é "Nenhum (bot genérico)" e envia linked_project_id nulo', async () => {
    const { wrapper } = await open()
    expect(projectButton(wrapper).text()).toContain('Nenhum (bot genérico)')
    await create(wrapper).trigger('click')
    await flushPromises()
    expect(posted[0]).toHaveProperty('linked_project_id', null)
  })

  it('oferece Nenhum e os projetos comuns, com o caminho, sem o "Sem projeto"', async () => {
    const { wrapper } = await open()
    await projectButton(wrapper).trigger('click')
    await flushPromises()
    expect(menuItems().map((item) => textOf(item, 'label'))).toEqual(['Nenhum (bot genérico)', 'loja-online', 'paebiruGroov'])
    expect(menuItems().map((item) => textOf(item, 'description'))).toEqual([undefined, '/home/vi/dev/loja-online', '/home/vi/dev/paebiruGroov'])
    expect(menuItems()[0]!.getAttribute('aria-checked')).toBe('true')
  })

  it('escolher um projeto envia o id', async () => {
    const { wrapper } = await open()
    await pickProject(wrapper, 'paebiruGroov')
    expect(projectButton(wrapper).text()).toContain('paebiruGroov')
    await create(wrapper).trigger('click')
    await flushPromises()
    expect(posted[0]).toHaveProperty('linked_project_id', 2)
  })

  it('voltar a Nenhum depois de escolher envia null', async () => {
    const { wrapper } = await open()
    await pickProject(wrapper, 'paebiruGroov')
    await pickProject(wrapper, 'Nenhum (bot genérico)')
    await create(wrapper).trigger('click')
    await flushPromises()
    expect(posted[0]).toHaveProperty('linked_project_id', null)
  })

  it('a recusa mantém nome, identidade e projeto, mesmo se o projeto saiu da lista', async () => {
    stubFetch(() => jsonResponse({ detail: { code: 'invalid_argument', message: 'Projeto não encontrado.' } }, 400))
    const { wrapper } = await open()
    await name(wrapper).setValue('Ana')
    await identity(wrapper).setValue('Cuida do Groov')
    await pickProject(wrapper, 'paebiruGroov')
    useProjectsStore().projects = PROJECTS.filter((project) => project.id !== 2)
    await create(wrapper).trigger('click')
    await flushPromises()
    expect(posted[0]).toHaveProperty('linked_project_id', 2)
    expect(wrapper.get('[data-test="new-bot-error"]').text()).toBe('Projeto não encontrado.')
    expect((name(wrapper).element as HTMLInputElement).value).toBe('Ana')
    expect((identity(wrapper).element as HTMLTextAreaElement).value).toBe('Cuida do Groov')
    expect(projectButton(wrapper).text()).toContain('paebiruGroov')
    // And the person can still give up the project that is gone.
    await pickProject(wrapper, 'Nenhum (bot genérico)')
    await create(wrapper).trigger('click')
    await flushPromises()
    expect(posted[1]).toHaveProperty('linked_project_id', null)
  })

  it('escolher um projeto limpa o erro', async () => {
    stubFetch(() => new Response('', { status: 500 }))
    const { wrapper } = await open()
    await create(wrapper).trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="new-bot-error"]').exists()).toBe(true)
    await pickProject(wrapper, 'loja-online')
    expect(wrapper.find('[data-test="new-bot-error"]').exists()).toBe(false)
  })

  it('pede os projetos à store quando ainda não vieram', async () => {
    await open()
    expect(projectReads()).toBe(1)
    expect(useProjectsStore().loaded).toBe(true)
  })

  it('não pede de novo os projetos já carregados', async () => {
    const projects = useProjectsStore()
    projects.projects = PROJECTS
    projects.loaded = true
    await open()
    expect(projectReads()).toBe(0)
  })
})

describe('NewBotDialog: criar e navegar', () => {
  it('cria com os campos e abre a página do bot criado', async () => {
    const { wrapper, router } = await open()
    await name(wrapper).setValue('  Ana  ')
    await identity(wrapper).setValue('  Cuida das finanças  ')
    await create(wrapper).trigger('click')
    await flushPromises()
    expect(posted).toHaveLength(1)
    expect(posted[0]).toMatchObject({ name: 'Ana', identity: 'Cuida das finanças' })
    expect(typeof posted[0]!.mascot).toBe('string')
    expect(typeof posted[0]!.color).toBe('string')
    expect(router.currentRoute.value.fullPath).toBe('/bots/novo')
    expect(useNewBotStore().isOpen).toBe(false)
  })

  it('o nome vazio é aceito: segue nulo e o backend dá o nome', async () => {
    const { wrapper } = await open()
    await create(wrapper).trigger('click')
    await flushPromises()
    expect(posted[0]).toMatchObject({ name: null, identity: null })
    expect(wrapper.find('[data-test="new-bot-error"]').exists()).toBe(false)
  })

  it('Ctrl+Enter cria; Enter sozinho na identidade só quebra a linha', async () => {
    const { wrapper } = await open()
    await identity(wrapper).trigger('keydown', { key: 'Enter' })
    expect(posted).toHaveLength(0)
    await identity(wrapper).trigger('keydown', { key: 'Enter', ctrlKey: true })
    await flushPromises()
    expect(posted).toHaveLength(1)
  })

  it('enquanto cria, desliga o Criar e não envia duas vezes', async () => {
    let release: (value: Response) => void = () => {}
    const pending = new Promise<Response>((resolve) => { release = resolve })
    posted = []
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/models': () => jsonResponse(MODELS),
      'GET /api/projects': () => jsonResponse(PROJECTS),
      'POST /api/bots': (init) => { posted.push(JSON.parse(String(init?.body))); return pending },
      'GET /api/bots': () => jsonResponse([]),
      'GET /api/bots/overview': () => jsonResponse([]),
      'GET /api/bots/settings': () => jsonResponse({ enabled: true, confirm_new_home: true }),
    }))
    const { wrapper } = await open()
    await create(wrapper).trigger('click')
    await create(wrapper).trigger('click')
    expect(posted).toHaveLength(1)
    expect(create(wrapper).attributes('disabled')).toBeDefined()
    release(jsonResponse(makeBot({ id: 'novo' }), 201))
    await flushPromises()
  })

  it('se o bot foi criado mas a página não abre, avisa e mantém o diálogo sem criar outro', async () => {
    const { wrapper, router } = await open()
    vi.spyOn(router, 'push').mockRejectedValueOnce(new Error('falhou'))
    await name(wrapper).setValue('Ana')
    await create(wrapper).trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="new-bot-error"]').text()).toBe('Novo bot foi criado, mas ainda não deu para abrir.')
    expect(create(wrapper).attributes('disabled')).toBeDefined()
    expect(posted).toHaveLength(1)
  })
})

describe('NewBotDialog: recusas', () => {
  it('nome repetido mostra a mensagem e mantém todos os campos', async () => {
    stubFetch(() => jsonResponse({ detail: { code: 'invalid_argument', message: 'Já existe outro bot com esse nome.' } }, 400))
    const { wrapper, router } = await open()
    await wrapper.findAll('[data-test="mascot-option"]')[4]!.trigger('click')
    await wrapper.findAll('[data-test="color-option"]')[5]!.trigger('click')
    await name(wrapper).setValue('Ana')
    await identity(wrapper).setValue('Cuida das finanças')
    await create(wrapper).trigger('click')
    await flushPromises()
    const error = wrapper.find('[data-test="new-bot-error"]')
    expect(error.text()).toBe('Já existe outro bot com esse nome.')
    expect(error.attributes('role')).toBe('alert')
    expect((name(wrapper).element as HTMLInputElement).value).toBe('Ana')
    expect((identity(wrapper).element as HTMLTextAreaElement).value).toBe('Cuida das finanças')
    expect(pressed(wrapper, 'mascot')).toBe(4)
    expect(pressed(wrapper, 'color')).toBe(5)
    expect(useNewBotStore().isOpen).toBe(true)
    expect(router.currentRoute.value.fullPath).toBe('/')
    expect(create(wrapper).attributes('disabled')).toBeUndefined()
  })

  it('bots desligados mostra a mensagem do backend e deixa tentar de novo', async () => {
    stubFetch(() => jsonResponse({ detail: { code: 'bots_disabled', message: 'Os bots estão desligados.' } }, 409))
    const { wrapper } = await open()
    await create(wrapper).trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="new-bot-error"]').text()).toBe('Os bots estão desligados.')
    expect(useNewBotStore().isOpen).toBe(true)
  })

  it('uma recusa sem texto cai na mensagem genérica; editar o nome limpa o erro', async () => {
    stubFetch(() => new Response('', { status: 500 }))
    const { wrapper } = await open()
    await create(wrapper).trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="new-bot-error"]').exists()).toBe(true)
    await name(wrapper).setValue('Outro')
    expect(wrapper.find('[data-test="new-bot-error"]').exists()).toBe(false)
  })
})

describe('NewBotDialog: cancelar, Esc, clique fora e foco', () => {
  it('Cancelar fecha sem criar nada', async () => {
    const { wrapper } = await open()
    await cancel(wrapper).trigger('click')
    expect(useNewBotStore().isOpen).toBe(false)
    expect(posted).toHaveLength(0)
  })

  it('Esc fecha', async () => {
    await open()
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    expect(useNewBotStore().isOpen).toBe(false)
  })

  it('Esc dentro do menu de modelo fecha só o menu, não o diálogo', async () => {
    const { wrapper } = await open()
    await wrapper.find('[data-test="new-bot-defaults"]').setValue(false)
    await wrapper.find('button[aria-label="Modelo"]').trigger('click')
    await flushPromises()
    const item = document.body.querySelector<HTMLElement>('[role="menuitemradio"]')!
    item.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    await flushPromises()
    expect(document.body.querySelector('[role="menu"]')).toBeNull()
    expect(useNewBotStore().isOpen).toBe(true)
  })

  it('o clique no fundo fecha; o clique dentro do painel não', async () => {
    const { wrapper } = await open()
    const backdrop = wrapper.find('[data-test="new-bot-backdrop"]')
    await wrapper.find('[role="dialog"]').trigger('mousedown')
    await wrapper.find('[role="dialog"]').trigger('click')
    expect(useNewBotStore().isOpen).toBe(true)
    await backdrop.trigger('mousedown')
    await backdrop.trigger('click')
    expect(useNewBotStore().isOpen).toBe(false)
  })

  it('arrastar de dentro do painel e soltar no fundo não fecha', async () => {
    const { wrapper } = await open()
    await wrapper.find('[role="dialog"]').trigger('mousedown')
    await wrapper.find('[data-test="new-bot-backdrop"]').trigger('click')
    expect(useNewBotStore().isOpen).toBe(true)
  })

  it('Tab no último controle volta ao primeiro e Shift+Tab no primeiro vai ao último', async () => {
    const { wrapper } = await open()
    const dialog = wrapper.find('[role="dialog"]').element as HTMLElement
    const items = [...dialog.querySelectorAll<HTMLElement>('button:not([disabled]):not([tabindex="-1"]), input, textarea')]
    const first = items[0]!
    const last = items[items.length - 1]!
    last.focus()
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true }))
    expect(document.activeElement).toBe(first)
    first.focus()
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', shiftKey: true, bubbles: true, cancelable: true }))
    expect(document.activeElement).toBe(last)
  })

  it('o foco volta ao elemento passado a open() quando ele ainda está no documento', async () => {
    const focused = document.createElement('button')
    const asked = document.createElement('button')
    document.body.append(focused, asked)
    focused.focus()
    const router = makeRouter()
    await router.push('/')
    useNewBotStore().open(asked)
    const wrapper = mount(NewBotDialog, { global: { plugins: [pinia, router] }, attachTo: document.body })
    await flushPromises()
    await cancel(wrapper).trigger('click')
    expect(useNewBotStore().isOpen).toBe(false)
    wrapper.unmount()
    expect(document.activeElement).toBe(asked)
  })

  it('se o elemento passado a open() sumiu (item de menu), o foco volta a quem o tinha ao abrir', async () => {
    const focused = document.createElement('button')
    const item = document.createElement('button')
    document.body.append(focused, item)
    focused.focus()
    const router = makeRouter()
    await router.push('/')
    useNewBotStore().open(item)
    item.remove()
    const wrapper = mount(NewBotDialog, { global: { plugins: [pinia, router] }, attachTo: document.body })
    await flushPromises()
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    wrapper.unmount()
    expect(document.activeElement).toBe(focused)
  })

  it('o foco volta para quem abriu o diálogo', async () => {
    const opener = document.createElement('button')
    document.body.appendChild(opener)
    opener.focus()
    const { wrapper } = await open()
    expect(document.activeElement).not.toBe(opener)
    wrapper.unmount()
    expect(document.activeElement).toBe(opener)
  })
})
