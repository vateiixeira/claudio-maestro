import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import NewConversationModal from '../NewConversationModal.vue'
import MessageComposer from '../conversation/MessageComposer.vue'
import { loadDraftImages, resetComposerDrafts } from '../../conversation/composerDrafts'
import { createAppRouter } from '../../router'
import { takePendingDraft } from '../../conversation/pendingDrafts'
import { useNewConversationStore } from '../../stores/newConversation'
import { useGroupsStore } from '../../stores/groups'
import { useProjectsStore } from '../../stores/projects'
import { useGitStore } from '../../stores/git'
import { FakeRecognition } from '../../test/fakeRecognition'
import { loadDraft } from '../../newConversationDraft'
import { jsonResponse, makeGitRepo, makeGroup, makeProject, makeSession, routeFetch } from '../../test/factories'
import { settleReads, trackFileReads } from '../../test/fileReader'

enableAutoUnmount(afterEach)
let pinia: Pinia

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  localStorage.clear()
  resetComposerDrafts()
  takePendingDraft('nova')
  const projects = useProjectsStore(pinia)
  projects.projects = [
    makeProject({ id: 1, name: 'a' }),
    makeProject({ id: 2, name: 'b', path: '/b' }),
    makeProject({ id: 3, name: 'sumiu', path: '/c', available: false }),
  ]
  projects.loaded = true
})
afterEach(() => vi.unstubAllGlobals())

function handlers(extra = {}) {
  return {
    'GET /api/models': () => jsonResponse([]),
    'POST /api/projects/2/sessions': () => jsonResponse(makeSession({ session_id: 'nova', project_id: 2 }), 201),
    'POST /api/sessions/nova/messages': () => jsonResponse({ state: 'running', external_activity: false }, 202),
    'PATCH /api/sessions/nova': () => jsonResponse(makeSession({ session_id: 'nova', project_id: 2 })),
    ...extra,
  }
}

async function openModal(preset: number | null = 2, extra = {}, presetGroup?: number | null) {
  const fetch = routeFetch(handlers(extra))
  vi.stubGlobal('fetch', fetch)
  const router = createAppRouter(createMemoryHistory())
  await router.push('/inbox')
  useNewConversationStore(pinia).open(preset, presetGroup)
  const wrapper = mount(NewConversationModal, { global: { plugins: [pinia, router] }, attachTo: document.body })
  await flushPromises()
  return { wrapper, router, fetch }
}

describe('modal de nova conversa', () => {
  it('closes and opens the session before the first message is answered', async () => {
    const { wrapper, router, fetch } = await openModal(2, {
      'POST /api/sessions/nova/messages': () => new Promise<Response>(() => {}),
    })
    const push = vi.spyOn(router, 'push')
    await wrapper.find('[data-test="nc-prompt"]').setValue('oi')
    await wrapper.find('[data-test="nc-submit"]').trigger('click')
    await flushPromises()
    expect(fetch.mock.calls.some(([url]) => url === '/api/sessions/nova/messages')).toBe(true)
    expect(useNewConversationStore(pinia).isOpen).toBe(false)
    expect(push).toHaveBeenCalledWith({ name: 'session', params: { id: 'nova' } })
    expect(router.currentRoute.value.fullPath).toBe('/sessions/nova')
  })

  it('a late send failure becomes the composer draft', async () => {
    let fail!: (response: Response) => void
    const response = new Promise<Response>((resolve) => { fail = resolve })
    const { wrapper, router } = await openModal(2, {
      'POST /api/sessions/nova/messages': () => response,
    })
    trackFileReads()
    const prompt = wrapper.find('[data-test="nc-prompt"]')
    const image = new File([new Uint8Array(3).fill(65)], 'tela.png', { type: 'image/png' })
    await prompt.trigger('paste', { clipboardData: { files: [image] } })
    await settleReads()
    await prompt.setValue('Veja a tela')
    await wrapper.find('[data-test="nc-submit"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/sessions/nova')
    wrapper.unmount()
    fail(jsonResponse({ detail: 'sem rede' }, 503))
    await flushPromises()
    expect(takePendingDraft('nova')).toEqual({ text: 'Veja a tela', error: 'sem rede', images: [
      expect.objectContaining({ name: 'tela.png', mediaType: 'image/png', size: 3, url: 'data:image/png;base64,QUFB' }),
    ] })
  })

  it.each(['texto', 'imagens', 'ambos', 'vazio'])(
    'preserva %s ao voltar depois de falha do primeiro envio enquanto fora da conversa', async (draft) => {
      let fail!: (response: Response) => void
      const response = new Promise<Response>((resolve) => { fail = resolve })
      const { wrapper, router } = await openModal(2, {
        'POST /api/sessions/nova/messages': () => response,
      })
      trackFileReads()
      const originalImage = new File([new Uint8Array(3).fill(65)], 'original.png', { type: 'image/png' })
      const prompt = wrapper.find('[data-test="nc-prompt"]')
      await prompt.setValue('prompt original')
      await prompt.trigger('paste', { clipboardData: { files: [originalImage] } })
      await settleReads()
      await wrapper.find('[data-test="nc-submit"]').trigger('click')
      await flushPromises()
      const props = { sessionId: 'nova', state: 'idle' as const }
      const composer = mount(MessageComposer, { props })
      const hasText = draft === 'texto' || draft === 'ambos'
      const hasImages = draft === 'imagens' || draft === 'ambos'
      if (hasText) await composer.find('textarea').setValue('nova mensagem em preparação')
      if (hasImages) {
        const newImage = new File([new Uint8Array(3).fill(66)], 'nova.png', { type: 'image/png' })
        await composer.find('textarea').trigger('paste', { clipboardData: { files: [newImage] } })
        await settleReads()
      }
      await router.push('/inbox')
      composer.unmount()
      fail(jsonResponse({ detail: 'envio falhou' }, 503))
      await flushPromises()
      await router.push('/sessions/nova')
      const again = mount(MessageComposer, { props })
      await flushPromises()
      const expectedText = hasText ? 'nova mensagem em preparação' : draft === 'vazio' ? 'prompt original' : ''
      const expectedImages = hasImages ? ['nova.png'] : draft === 'vazio' ? ['original.png'] : []
      expect((again.find('textarea').element as HTMLTextAreaElement).value).toBe(expectedText)
      expect(again.find('[role="alert"]').text()).toBe('envio falhou')
      expect(again.findAll('[data-test="attachment-draft"]').map((chip) => chip.find('span').text())).toEqual(expectedImages)
      expect(localStorage.getItem('maestro:composer-draft:nova')).toBe(expectedText || null)
      expect(loadDraftImages('nova').map((image) => image.name)).toEqual(expectedImages)
      again.unmount()
      const persisted = mount(MessageComposer, { props })
      expect((persisted.find('textarea').element as HTMLTextAreaElement).value).toBe(expectedText)
      expect(persisted.findAll('[data-test="attachment-draft"]').map((chip) => chip.find('span').text())).toEqual(expectedImages)
    },
  )

  it('title and options are still applied before the first message', async () => {
    localStorage.setItem('maestro:new-conversation', JSON.stringify({
      projectId: 2, title: 'Login', prompt: 'Corrija', model: 'haiku', effort: 'high', permissionMode: 'plan',
    }))
    let apply!: (response: Response) => void
    const patchResponse = new Promise<Response>((resolve) => { apply = resolve })
    const { wrapper, fetch } = await openModal(2, {
      'PATCH /api/sessions/nova': () => patchResponse,
      'POST /api/sessions/nova/messages': () => new Promise<Response>(() => {}),
    })
    await wrapper.find('[data-test="nc-submit"]').trigger('click')
    await flushPromises()
    const patch = fetch.mock.calls.find(([, init]) => init?.method === 'PATCH')!
    expect(JSON.parse(patch[1]!.body as string)).toEqual({ title: 'Login', model: 'haiku', effort: 'high', permission_mode: 'plan' })
    expect(fetch.mock.calls.some(([url]) => url === '/api/sessions/nova/messages')).toBe(false)
    expect(useNewConversationStore(pinia).isOpen).toBe(true)
    apply(jsonResponse(makeSession({ session_id: 'nova', project_id: 2 })))
    await flushPromises()
    expect(fetch.mock.calls.some(([url]) => url === '/api/sessions/nova/messages')).toBe(true)
    expect(useNewConversationStore(pinia).isOpen).toBe(false)
  })

  it('começa no projeto pedido e só lista projetos disponíveis', async () => {
    const { wrapper } = await openModal(2)
    const select = wrapper.find('[data-test="nc-project"]')
    expect((select.element as HTMLSelectElement).value).toBe('2')
    expect(select.findAll('option').map((o) => o.text())).toEqual(['a', 'b'])
  })

  it('cria a sessão, envia o prompt e abre a conversa', async () => {
    const { wrapper, router, fetch } = await openModal(2)
    await wrapper.find('[data-test="nc-prompt"]').setValue('Corrija o login')
    await wrapper.find('[data-test="nc-submit"]').trigger('click')
    await flushPromises()

    const send = fetch.mock.calls.find(([url]) => url === '/api/sessions/nova/messages')!
    expect(JSON.parse(send[1]!.body as string)).toEqual({ text: 'Corrija o login' })
    expect(fetch.mock.calls.some(([, init]) => init?.method === 'PATCH')).toBe(false)
    expect(router.currentRoute.value.fullPath).toBe('/sessions/nova')
    expect(useNewConversationStore(pinia).isOpen).toBe(false)
    expect(localStorage.getItem('maestro:new-conversation')).toBeNull()
  })

  it('envia título quando preenchido', async () => {
    const { wrapper, fetch } = await openModal(2)
    await wrapper.find('[data-test="nc-title"]').setValue('Login')
    await wrapper.find('[data-test="nc-prompt"]').setValue('Corrija')
    await wrapper.find('[data-test="nc-submit"]').trigger('click')
    await flushPromises()

    const patch = fetch.mock.calls.find(([, init]) => init?.method === 'PATCH')!
    expect(JSON.parse(patch[1]!.body as string)).toEqual({ title: 'Login' })
  })

  it('Enter inicia e Ctrl+Enter quebra linha', async () => {
    const { wrapper, fetch } = await openModal(2)
    const prompt = wrapper.find('[data-test="nc-prompt"]')
    await prompt.setValue('linha 1')
    await prompt.trigger('keydown', { key: 'Enter', ctrlKey: true })
    expect((prompt.element as HTMLTextAreaElement).value).toBe('linha 1\n')
    await prompt.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(fetch.mock.calls.some(([url]) => url === '/api/projects/2/sessions')).toBe(true)
  })

  it('não cria duas sessões com dois envios seguidos', async () => {
    const { wrapper, fetch } = await openModal(2)
    await wrapper.find('[data-test="nc-prompt"]').setValue('oi')
    await wrapper.find('[data-test="nc-submit"]').trigger('click')
    await wrapper.find('[data-test="nc-prompt"]').trigger('keydown', { key: 'Enter' })
    await flushPromises()

    expect(fetch.mock.calls.filter(([url]) => url === '/api/projects/2/sessions')).toHaveLength(1)
  })

  it('mantém o rascunho quando a criação falha', async () => {
    const { wrapper } = await openModal(2, {
      'POST /api/projects/2/sessions': () => jsonResponse({ detail: 'Pasta indisponível.' }, 409),
    })
    await wrapper.find('[data-test="nc-prompt"]').setValue('oi')
    await wrapper.find('[data-test="nc-submit"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-test="nc-error"]').text()).toContain('Pasta indisponível.')
    expect((wrapper.find('[data-test="nc-prompt"]').element as HTMLTextAreaElement).value).toBe('oi')
    expect(useNewConversationStore(pinia).isOpen).toBe(true)
  })

  it('abre a conversa com o prompt no compositor quando o envio falha', async () => {
    const { wrapper, router } = await openModal(2, {
      'POST /api/sessions/nova/messages': () => jsonResponse({ detail: 'Sem conexão.' }, 503),
    })
    await wrapper.find('[data-test="nc-prompt"]').setValue('oi')
    await wrapper.find('[data-test="nc-submit"]').trigger('click')
    await flushPromises()

    expect(router.currentRoute.value.fullPath).toBe('/sessions/nova')
    expect(takePendingDraft('nova')).toEqual({ text: 'oi', error: 'Sem conexão.', images: [] })
  })

  it('guarda o rascunho ao fechar e restaura ao abrir', async () => {
    const first = await openModal(2)
    await first.wrapper.find('[data-test="nc-prompt"]').setValue('rascunho')
    await first.wrapper.find('[data-test="nc-close"]').trigger('click')
    first.wrapper.unmount()

    const second = await openModal(null)
    expect((second.wrapper.find('[data-test="nc-prompt"]').element as HTMLTextAreaElement).value).toBe('rascunho')
    expect((second.wrapper.find('[data-test="nc-project"]').element as HTMLSelectElement).value).toBe('2')
  })

  it('rascunho com projeto removido cai no projeto padrão', async () => {
    localStorage.setItem('maestro:new-conversation', JSON.stringify({ projectId: 99, title: '', prompt: 'x', model: null, effort: null, permissionMode: null }))
    const { wrapper } = await openModal(null)
    expect((wrapper.find('[data-test="nc-project"]').element as HTMLSelectElement).value).toBe('1')
  })

  it('descartar limpa o rascunho', async () => {
    const { wrapper } = await openModal(2)
    await wrapper.find('[data-test="nc-prompt"]').setValue('lixo')
    await wrapper.find('[data-test="nc-discard"]').trigger('click')
    expect(localStorage.getItem('maestro:new-conversation')).toBeNull()
    expect(useNewConversationStore(pinia).isOpen).toBe(false)
  })

  it('funciona sem localStorage', async () => {
    vi.stubGlobal('localStorage', { getItem() { throw new Error('x') }, setItem() { throw new Error('x') }, removeItem() { throw new Error('x') }, clear() {} })
    const { wrapper, router } = await openModal(2)
    await wrapper.find('[data-test="nc-prompt"]').setValue('oi')
    await wrapper.find('[data-test="nc-submit"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/sessions/nova')
  })

  it('sem projetos pede para cadastrar um', async () => {
    useProjectsStore(pinia).projects = []
    const { wrapper } = await openModal(null)
    expect(wrapper.find('[data-test="nc-no-projects"] a').attributes('href')).toBe('/projects/new')
  })
})

describe('modal de nova conversa: revisão', () => {
  it('clique no fundo mantém o modal e o texto preenchido', async () => {
    const { wrapper } = await openModal(2)
    await wrapper.get('[data-test="nc-prompt"]').setValue('Rascunho ainda não enviado')
    await wrapper.trigger('click')
    expect(useNewConversationStore(pinia).isOpen).toBe(true)
    expect(wrapper.get<HTMLTextAreaElement>('[data-test="nc-prompt"]').element.value).toBe('Rascunho ainda não enviado')
  })

  it('Esc num menu aberto fecha só o menu', async () => {
    const { wrapper } = await openModal(2)
    const trigger = wrapper.find('button[aria-label="Modelo"]')
    await trigger.trigger('click')
    await flushPromises()
    const menu = new DOMWrapper(document.body).find('[role="menu"]')
    expect(menu.exists()).toBe(true)
    await menu.trigger('keydown', { key: 'Escape' })
    await flushPromises()
    expect(new DOMWrapper(document.body).find('[role="menu"]').exists()).toBe(false)
    expect(useNewConversationStore(pinia).isOpen).toBe(true)
  })

  it('Esc fora dos menus fecha o modal', async () => {
    const { wrapper } = await openModal(2)
    await wrapper.find('[data-test="nc-prompt"]').trigger('keydown', { key: 'Escape' })
    expect(useNewConversationStore(pinia).isOpen).toBe(false)
  })

  it('devolve o foco a quem estava focado antes ao fechar', async () => {
    const opener = document.createElement('button')
    document.body.appendChild(opener)
    opener.focus()
    const { wrapper } = await openModal(2)
    expect(document.activeElement).not.toBe(opener)
    await wrapper.find('[data-test="nc-close"]').trigger('click')
    expect(document.activeElement).toBe(opener)
    opener.remove()
  })

  it('devolve o foco ao descartar', async () => {
    const opener = document.createElement('button')
    document.body.appendChild(opener)
    opener.focus()
    const { wrapper } = await openModal(2)
    await wrapper.find('[data-test="nc-discard"]').trigger('click')
    expect(document.activeElement).toBe(opener)
    opener.remove()
  })

  it('Tab no último foco volta ao primeiro e Shift+Tab no primeiro vai ao último', async () => {
    const { wrapper } = await openModal(2)
    const dialog = wrapper.find('[data-test="new-conversation-modal"]')
    const focusables = Array.from(dialog.element.querySelectorAll<HTMLElement>('button:not([disabled]), input, select, textarea, a[href]'))
    const first = focusables[0]!
    const last = focusables[focusables.length - 1]!
    // The submit button is disabled while the prompt is empty: fill it so it is the last one.
    await wrapper.find('[data-test="nc-prompt"]').setValue('oi')
    const list = Array.from(dialog.element.querySelectorAll<HTMLElement>('button:not([disabled]), input, select, textarea, a[href]'))
    expect(list[list.length - 1]).toBe(wrapper.find('[data-test="nc-submit"]').element)
    ;(list[list.length - 1] as HTMLElement).focus()
    await dialog.trigger('keydown', { key: 'Tab' })
    expect(document.activeElement).toBe(list[0])
    list[0]!.focus()
    await dialog.trigger('keydown', { key: 'Tab', shiftKey: true })
    expect(document.activeElement).toBe(list[list.length - 1])
    expect(first).toBeTruthy()
    expect(last).toBeTruthy()
  })

  it('reabre no último projeto usado depois de enviar', async () => {
    const first = await openModal(2)
    await first.wrapper.find('[data-test="nc-prompt"]').setValue('oi')
    await first.wrapper.find('[data-test="nc-submit"]').trigger('click')
    await flushPromises()
    expect(localStorage.getItem('maestro:new-conversation-last-project')).toBe('2')
    first.wrapper.unmount()

    const second = await openModal(null)
    expect((second.wrapper.find('[data-test="nc-project"]').element as HTMLSelectElement).value).toBe('2')
  })

  it('último projeto indisponível cai no primeiro disponível', async () => {
    localStorage.setItem('maestro:new-conversation-last-project', '3')
    const { wrapper } = await openModal(null)
    expect((wrapper.find('[data-test="nc-project"]').element as HTMLSelectElement).value).toBe('1')
  })

  it('Shift+Enter não envia e não bloqueia a quebra de linha', async () => {
    const { wrapper, fetch } = await openModal(2)
    const prompt = wrapper.find('[data-test="nc-prompt"]')
    await prompt.setValue('oi')
    const event = new KeyboardEvent('keydown', { key: 'Enter', shiftKey: true, cancelable: true, bubbles: true })
    prompt.element.dispatchEvent(event)
    await flushPromises()
    expect(event.defaultPrevented).toBe(false)
    expect(fetch.mock.calls.some(([url]) => url === '/api/projects/2/sessions')).toBe(false)
  })

  it('Enter durante composição de IME não envia', async () => {
    const { wrapper, fetch } = await openModal(2)
    const prompt = wrapper.find('[data-test="nc-prompt"]')
    await prompt.setValue('oi')
    await prompt.trigger('keydown', { key: 'Enter', keyCode: 229 })
    await flushPromises()
    expect(fetch.mock.calls.some(([url]) => url === '/api/projects/2/sessions')).toBe(false)
  })

  it('rascunho com valores inválidos vira nulo', async () => {
    localStorage.setItem('maestro:new-conversation', JSON.stringify({ projectId: 2, title: '', prompt: 'x', model: null, effort: 'enorme', permissionMode: 'bypassPermissions' }))
    const { wrapper, fetch } = await openModal(null)
    await wrapper.find('[data-test="nc-submit"]').trigger('click')
    await flushPromises()
    expect(fetch.mock.calls.some(([, init]) => init?.method === 'PATCH')).toBe(false)
  })
})

describe('modal de nova conversa: "Sem perguntas"', () => {
  type Wrapper = Awaited<ReturnType<typeof openModal>>['wrapper']
  const modeButton = (w: Wrapper) => w.find('button[aria-label="Modo"]')
  async function chooseMode(w: Wrapper, label: string) {
    await modeButton(w).trigger('click')
    await flushPromises()
    const items = new DOMWrapper(document.body).findAll('[role="menuitemradio"]')
    const item = items.find((i) => i.text().startsWith(label))
    expect(item, `opção ${label}`).toBeDefined()
    await item!.trigger('click')
    await flushPromises()
  }
  const overlay = (w: Wrapper) => w.find('[data-test="bypass-overlay"]')
  const patchBody = (fetch: Awaited<ReturnType<typeof openModal>>['fetch']) => {
    const patch = fetch.mock.calls.find(([, init]) => init?.method === 'PATCH')
    return patch ? JSON.parse(patch[1]!.body as string) : null
  }

  it('o menu de modo oferece "Sem perguntas"', async () => {
    const { wrapper } = await openModal(2)
    await modeButton(wrapper).trigger('click')
    await flushPromises()
    const labels = new DOMWrapper(document.body).findAll('[role="menuitemradio"] > span:first-child').map((i) => i.text())
    expect(labels).toContain('Sem perguntas')
  })

  it('escolher abre o diálogo; cancelar mantém o modo', async () => {
    const { wrapper } = await openModal(2)
    await chooseMode(wrapper, 'Planejamento')
    await chooseMode(wrapper, 'Sem perguntas')
    expect(overlay(wrapper).exists()).toBe(true)
    await wrapper.find('[data-test="bypass-cancel"]').trigger('click')
    await flushPromises()
    expect(overlay(wrapper).exists()).toBe(false)
    expect(modeButton(wrapper).text()).toBe('Planejamento')
    expect(useNewConversationStore(pinia).isOpen).toBe(true)
  })

  it('confirmar destaca o botão e a criação envia confirm_bypass', async () => {
    const { wrapper, fetch } = await openModal(2)
    expect(modeButton(wrapper).classes()).not.toContain('text-warning-soft')
    await chooseMode(wrapper, 'Sem perguntas')
    await wrapper.find('[data-test="bypass-confirm"]').trigger('click')
    await flushPromises()
    expect(modeButton(wrapper).text()).toBe('Sem perguntas')
    expect(modeButton(wrapper).classes()).toContain('text-warning-soft')
    await wrapper.find('[data-test="nc-prompt"]').setValue('oi')
    await wrapper.find('[data-test="nc-submit"]').trigger('click')
    await flushPromises()
    expect(patchBody(fetch)).toEqual({ permission_mode: 'bypassPermissions', confirm_bypass: true })
  })

  it('outros modos não mandam confirm_bypass', async () => {
    const { wrapper, fetch } = await openModal(2)
    await chooseMode(wrapper, 'Planejamento')
    await wrapper.find('[data-test="nc-prompt"]').setValue('oi')
    await wrapper.find('[data-test="nc-submit"]').trigger('click')
    await flushPromises()
    expect(patchBody(fetch)).toEqual({ permission_mode: 'plan' })
  })

  it('Esc no diálogo fecha só o diálogo, não o modal', async () => {
    const { wrapper } = await openModal(2)
    await chooseMode(wrapper, 'Sem perguntas')
    await wrapper.find('[role="alertdialog"]').trigger('keydown', { key: 'Escape' })
    await flushPromises()
    expect(overlay(wrapper).exists()).toBe(false)
    expect(useNewConversationStore(pinia).isOpen).toBe(true)
    await wrapper.find('[data-test="nc-prompt"]').trigger('keydown', { key: 'Escape' })
    expect(useNewConversationStore(pinia).isOpen).toBe(false)
  })

  it('a preferência "Sem perguntas" aparece no botão e nada é enviado', async () => {
    const { wrapper, fetch } = await openModal(2, {
      'GET /api/state': () => jsonResponse({ preferences: { new_session_mode: 'bypassPermissions' } }),
    })
    expect(modeButton(wrapper).text()).toBe('Sem perguntas')
    expect(modeButton(wrapper).classes()).toContain('text-warning-soft')
    await wrapper.find('[data-test="nc-prompt"]').setValue('oi')
    await wrapper.find('[data-test="nc-submit"]').trigger('click')
    await flushPromises()
    expect(patchBody(fetch)).toBeNull()
  })

  describe('preferência "Sem perguntas" e um modo mais seguro escolhido na janela', () => {
    // As in the backend: the saved default makes the session start in bypass.
    const bornInBypass = { 'POST /api/projects/2/sessions': () => jsonResponse(makeSession({ session_id: 'nova', project_id: 2, permission_mode: 'bypassPermissions' }), 201) }
    const prefBypass = { 'GET /api/state': () => jsonResponse({ preferences: { new_session_mode: 'bypassPermissions' } }), ...bornInBypass }
    const patches = (fetch: Awaited<ReturnType<typeof openModal>>['fetch']) => fetch.mock.calls.filter(([, init]) => init?.method === 'PATCH')
    const sends = (fetch: Awaited<ReturnType<typeof openModal>>['fetch']) => fetch.mock.calls.filter(([url]) => url === '/api/sessions/nova/messages')

    it('tenta o PATCH de novo e, se der certo, segue e envia o prompt', async () => {
      let calls = 0
      const { wrapper, fetch } = await openModal(2, {
        ...prefBypass,
        'PATCH /api/sessions/nova': () => (++calls === 1 ? jsonResponse({ detail: 'Falhou.' }, 500) : jsonResponse(makeSession({ session_id: 'nova', project_id: 2 }))),
      })
      await chooseMode(wrapper, 'Planejamento')
      await wrapper.find('[data-test="nc-prompt"]').setValue('oi')
      await wrapper.find('[data-test="nc-submit"]').trigger('click')
      await flushPromises()
      expect(patches(fetch)).toHaveLength(2)
      expect(sends(fetch)).toHaveLength(1)
    })

    it('se o PATCH falha de novo, avisa que a conversa ficou em "Sem perguntas" e não envia o prompt', async () => {
      const { wrapper, fetch } = await openModal(2, {
        ...prefBypass,
        'PATCH /api/sessions/nova': () => jsonResponse({ detail: 'Falhou.' }, 500),
      })
      await chooseMode(wrapper, 'Planejamento')
      await wrapper.find('[data-test="nc-prompt"]').setValue('oi')
      await wrapper.find('[data-test="nc-submit"]').trigger('click')
      await flushPromises()
      expect(patches(fetch)).toHaveLength(2)
      expect(sends(fetch)).toHaveLength(0)
      expect(wrapper.find('[data-test="nc-error"]').text()).toContain('ficou no modo "Sem perguntas"')
      expect(useNewConversationStore(pinia).isOpen).toBe(true)
    })

    it('fechar depois da falha abre a conversa com o aviso do modo, sem o prompt enviado', async () => {
      const { wrapper, fetch, router } = await openModal(2, {
        ...prefBypass,
        'PATCH /api/sessions/nova': () => jsonResponse({ detail: 'Falhou.' }, 500),
      })
      await chooseMode(wrapper, 'Planejamento')
      await wrapper.find('[data-test="nc-prompt"]').setValue('oi')
      await wrapper.find('[data-test="nc-submit"]').trigger('click')
      await flushPromises()
      await wrapper.find('[data-test="nc-prompt"]').trigger('keydown', { key: 'Escape' })
      await flushPromises()
      expect(sends(fetch)).toHaveLength(0)
      expect(router.currentRoute.value.fullPath).toBe('/sessions/nova')
      const pending = takePendingDraft('nova')
      expect(pending?.text).toBe('oi')
      expect(pending?.error).toContain('ficou no modo "Sem perguntas"')
    })

    it('vale o modo em que a conversa nasceu, mesmo se a leitura das Preferências falhou', async () => {
      const { wrapper, fetch } = await openModal(2, {
        'GET /api/state': () => jsonResponse({ detail: 'Falhou.' }, 500),
        ...bornInBypass,
        'PATCH /api/sessions/nova': () => jsonResponse({ detail: 'Falhou.' }, 500),
      })
      await chooseMode(wrapper, 'Planejamento')
      await wrapper.find('[data-test="nc-prompt"]').setValue('oi')
      await wrapper.find('[data-test="nc-submit"]').trigger('click')
      await flushPromises()
      expect(patches(fetch)).toHaveLength(2)
      expect(sends(fetch)).toHaveLength(0)
      expect(wrapper.find('[data-test="nc-error"]').text()).toContain('ficou no modo "Sem perguntas"')
    })

    it('sem preferência "Sem perguntas", uma falha do PATCH não repete nem fala do modo', async () => {
      const { wrapper, fetch } = await openModal(2, { 'PATCH /api/sessions/nova': () => jsonResponse({ detail: 'Falhou.' }, 500) })
      await chooseMode(wrapper, 'Planejamento')
      await wrapper.find('[data-test="nc-prompt"]').setValue('oi')
      await wrapper.find('[data-test="nc-submit"]').trigger('click')
      await flushPromises()
      expect(patches(fetch)).toHaveLength(1)
      expect(wrapper.find('[data-test="nc-error"]').text()).not.toContain('Sem perguntas')
    })
  })

  it('Tab dentro do diálogo não chega ao controle de foco da janela', async () => {
    const { wrapper } = await openModal(2)
    await chooseMode(wrapper, 'Sem perguntas')
    const cancel = wrapper.find('[data-test="bypass-cancel"]').element
    const confirm = wrapper.find('[data-test="bypass-confirm"]').element
    expect(document.activeElement).toBe(cancel)
    const event = new KeyboardEvent('keydown', { key: 'Tab', cancelable: true, bubbles: true })
    const reached = vi.fn()
    // The modal's own handler is on the root element; a listener on `document` sees only what leaves it.
    document.addEventListener('keydown', reached)
    cancel.dispatchEvent(event)
    document.removeEventListener('keydown', reached)
    expect(reached).not.toHaveBeenCalled()
    expect(event.defaultPrevented).toBe(true)
    expect(document.activeElement).toBe(confirm)
  })

  it.each([['cancelar', 'bypass-cancel'], ['confirmar', 'bypass-confirm']])('ao %s o foco volta ao botão "Modo"', async (_, test) => {
    const { wrapper } = await openModal(2)
    await chooseMode(wrapper, 'Sem perguntas')
    await wrapper.find(`[data-test="${test}"]`).trigger('click')
    await flushPromises()
    expect(document.activeElement).toBe(modeButton(wrapper).element)
  })

  it('"Sem perguntas" não volta de um rascunho guardado', async () => {
    localStorage.setItem('maestro:new-conversation', JSON.stringify({ projectId: 2, title: '', prompt: 'x', model: null, effort: null, permissionMode: 'bypassPermissions' }))
    const { wrapper } = await openModal(null)
    expect(modeButton(wrapper).text()).toBe('Modo padrão')
  })
})

describe('modal de nova conversa: agrupador', () => {
  function seedGroups() {
    const groups = useGroupsStore(pinia)
    groups.groups = [makeGroup({ id: 2, project_id: 1, name: 'Checkout' }), makeGroup({ id: 5, project_id: 2, name: 'Outro' })]
    groups.loaded = true
    return groups
  }
  const groupValue = (wrapper: Awaited<ReturnType<typeof openModal>>['wrapper']) =>
    (wrapper.find('[data-test="nc-group"]').element as HTMLSelectElement).value

  const groupText = (wrapper: Awaited<ReturnType<typeof openModal>>['wrapper']) => {
    const select = wrapper.find('[data-test="nc-group"]').element as HTMLSelectElement
    return select.selectedOptions[0]?.textContent
  }

  it('começa no agrupador pedido quando ele é do projeto escolhido', async () => {
    seedGroups()
    const { wrapper } = await openModal(1, {}, 2)
    expect(groupValue(wrapper)).toBe('2')
    expect(wrapper.find('[data-test="nc-group"]').findAll('option').map((o) => o.text())).toEqual(['Nenhum', 'Checkout', 'Outro, b'])
  })

  it('aceita o agrupador pedido de outro projeto', async () => {
    seedGroups()
    const { wrapper } = await openModal(1, {}, 5)
    expect(groupValue(wrapper)).toBe('5')
    expect(groupText(wrapper)).toBe('Outro, b')
  })

  it('não mostra o seletor quando o projeto não tem agrupadores', async () => {
    const { wrapper } = await openModal(1, {}, null)
    expect(wrapper.find('[data-test="nc-group"]').exists()).toBe(false)
  })

  it('trocar o projeto volta o agrupador para Nenhum', async () => {
    seedGroups()
    const { wrapper } = await openModal(1, {}, 2)
    const project = wrapper.find('[data-test="nc-project"]')
    await project.setValue('2')
    await project.trigger('change')
    expect(groupText(wrapper)).toBe('Nenhum')
  })

  it('cria a sessão dentro do agrupador escolhido', async () => {
    seedGroups()
    const { wrapper, fetch } = await openModal(1, { 'POST /api/projects/1/sessions': () => jsonResponse(makeSession({ session_id: 'nova', project_id: 1 }), 201) }, 2)
    await wrapper.find('[data-test="nc-prompt"]').setValue('Corrija')
    await wrapper.find('[data-test="nc-submit"]').trigger('click')
    await flushPromises()
    const create = fetch.mock.calls.find(([url]) => url === '/api/projects/1/sessions')!
    expect(JSON.parse(create[1]!.body as string)).toEqual({ group_id: 2 })
  })

  it('o agrupador fica desabilitado depois de a sessão ser criada', async () => {
    seedGroups()
    const { wrapper } = await openModal(1, {
      'POST /api/projects/1/sessions': () => jsonResponse(makeSession({ session_id: 'nova', project_id: 1 }), 201),
      'PATCH /api/sessions/nova': () => jsonResponse({ detail: 'falhou' }, 500),
    }, 2)
    await wrapper.find('[data-test="nc-title"]').setValue('T')
    await wrapper.find('[data-test="nc-prompt"]').setValue('Corrija')
    await wrapper.find('[data-test="nc-submit"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="nc-group"]').attributes('disabled')).toBeDefined()
  })

  it('volta para Nenhum quando o agrupador escolhido é removido com o modal aberto', async () => {
    const groups = seedGroups()
    groups.groups.push(makeGroup({ id: 6, project_id: 1, name: 'Restante' }))
    const { wrapper } = await openModal(1, {}, 2)
    expect(groupValue(wrapper)).toBe('2')
    groups.groups = groups.groups.filter((g) => g.id !== 2)
    await flushPromises()
    expect(groupText(wrapper)).toBe('Nenhum')
    expect(JSON.parse(localStorage.getItem('maestro:new-conversation')!).groupId).toBeNull()
  })

  it('aberto antes de os agrupadores carregarem, guarda o pedido e o aplica quando chegam', async () => {
    const groups = useGroupsStore(pinia)
    groups.loaded = false
    const { wrapper } = await openModal(1, {}, 2)
    // The draft was not wiped while the groups were unknown.
    expect(JSON.parse(localStorage.getItem('maestro:new-conversation')!).groupId).toBe(2)

    groups.groups = [makeGroup({ id: 2, project_id: 1, name: 'Checkout' })]
    groups.loaded = true
    await flushPromises()
    expect(groupValue(wrapper)).toBe('2')
  })

  it('aberto antes da carga, o agrupador do rascunho também volta quando os agrupadores chegam', async () => {
    localStorage.setItem('maestro:new-conversation', JSON.stringify({ projectId: 1, groupId: 2, title: '', prompt: 'x', model: null, effort: null, permissionMode: null }))
    const groups = useGroupsStore(pinia)
    groups.loaded = false
    const { wrapper } = await openModal(null)
    groups.groups = [makeGroup({ id: 2, project_id: 1, name: 'Checkout' })]
    groups.loaded = true
    await flushPromises()
    expect(groupValue(wrapper)).toBe('2')
  })

  it('aberto de uma conversa sem agrupador (null), mostra Nenhum mesmo com rascunho', async () => {
    seedGroups()
    localStorage.setItem('maestro:new-conversation', JSON.stringify({ projectId: 1, groupId: 2, title: '', prompt: 'x', model: null, effort: null, permissionMode: null }))
    const { wrapper } = await openModal(1, {}, null)
    expect(groupText(wrapper)).toBe('Nenhum')
  })

  it('aberto sem preferência de agrupador (undefined), vale o rascunho', async () => {
    seedGroups()
    localStorage.setItem('maestro:new-conversation', JSON.stringify({ projectId: 1, groupId: 2, title: '', prompt: 'x', model: null, effort: null, permissionMode: null }))
    const { wrapper } = await openModal(1)
    expect(groupValue(wrapper)).toBe('2')
  })

  it('guarda o agrupador no rascunho e o restaura ao abrir', async () => {
    seedGroups()
    localStorage.setItem('maestro:new-conversation', JSON.stringify({ projectId: 1, groupId: 2, title: '', prompt: 'x', model: null, effort: null, permissionMode: null }))
    const { wrapper } = await openModal(null)
    expect(groupValue(wrapper)).toBe('2')
  })

  it('loadDraft aceita só número como agrupador', () => {
    localStorage.setItem('maestro:new-conversation', JSON.stringify({ groupId: 'x' }))
    expect(loadDraft().groupId).toBeNull()
    localStorage.setItem('maestro:new-conversation', JSON.stringify({ groupId: 3 }))
    expect(loadDraft().groupId).toBe(3)
    localStorage.clear()
    expect(loadDraft().groupId).toBeNull()
  })
})

describe('layout da nova conversa', () => {
  it('o pedido vem antes do título no DOM', async () => {
    const { wrapper } = await openModal(2)
    const prompt = wrapper.find('[data-test="nc-prompt"]').element
    const title = wrapper.find('[data-test="nc-title"]').element
    expect(prompt.compareDocumentPosition(title) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('o hover dos botões de menu da barra usa card, não elevated (contraste do texto discreto)', async () => {
    const { wrapper } = await openModal(2)
    const classes = wrapper.find('[data-test="nc-toolbar"]').classes().join(' ')
    expect(classes).toContain(':hover]:bg-card')
    expect(classes).not.toContain(':hover]:bg-elevated')
  })

  it('imagem e ditado ficam na barra dentro da moldura do pedido', async () => {
    const { wrapper } = await openModal(2)
    const toolbar = wrapper.find('[data-test="nc-toolbar"]')
    expect(toolbar.exists()).toBe(true)
    expect(toolbar.find('[data-test="nc-attach"]').exists()).toBe(true)
    const frame = wrapper.find('[data-test="nc-prompt"]').element.closest('[data-test="nc-frame"]')
    expect(frame).not.toBeNull()
    expect(frame!.contains(toolbar.element)).toBe(true)
  })

  it('o ditado, quando o navegador suporta, também fica na barra', async () => {
    vi.stubGlobal('SpeechRecognition', FakeRecognition)
    const { wrapper } = await openModal(2)
    const dictate = wrapper.find('[data-test="nc-dictate"]')
    expect(dictate.exists()).toBe(true)
    expect(wrapper.find('[data-test="nc-toolbar"]').element.contains(dictate.element)).toBe(true)
  })

  it('mostra o branch do projeto escolhido e o troca com o projeto', async () => {
    const git = useGitStore(pinia)
    git.set(1, [makeGitRepo({ branch: 'develop' })])
    git.set(2, [makeGitRepo({ branch: 'feat/x' })])
    const { wrapper } = await openModal(2)
    expect(wrapper.find('[data-test="nc-branch"]').text()).toBe('feat/x')
    await wrapper.find('[data-test="nc-project"]').setValue('1')
    expect(wrapper.find('[data-test="nc-branch"]').text()).toBe('develop')
  })

  it('não mostra o branch quando o projeto não tem repositório', async () => {
    const git = useGitStore(pinia)
    git.set(2, [])
    const { wrapper } = await openModal(2)
    expect(wrapper.find('[data-test="nc-branch"]').exists()).toBe(false)
  })

  it('com o campo vazio, um exemplo só escreve o pedido e devolve o foco ao campo', async () => {
    const { wrapper, fetch } = await openModal(2)
    const examples = wrapper.findAll('[data-test="nc-example"]')
    expect(examples).toHaveLength(4)
    const before = fetch.mock.calls.length
    await examples[1]!.trigger('click')
    await flushPromises()
    const prompt = wrapper.find<HTMLTextAreaElement>('[data-test="nc-prompt"]')
    expect(prompt.element.value).toBe('Encontre a causa deste erro e me diga antes de corrigir: ')
    expect(document.activeElement).toBe(prompt.element)
    expect(fetch.mock.calls.slice(before).some(([, init]) => init?.method === 'POST')).toBe(false)
    expect(wrapper.find('[data-test="nc-examples"]').exists()).toBe(false)
    await prompt.setValue('')
    expect(wrapper.find('[data-test="nc-examples"]').exists()).toBe(true)
  })

  it('o título e o agrupador ficam em "Mais opções", que abre pelo botão', async () => {
    const { wrapper } = await openModal(2)
    const more = wrapper.find('[data-test="nc-more"]')
    const panel = wrapper.find<HTMLElement>('#nc-more-options')
    expect(more.attributes('aria-expanded')).toBe('false')
    expect(panel.element.style.display).toBe('none')
    await more.trigger('click')
    expect(more.attributes('aria-expanded')).toBe('true')
    expect(panel.element.style.display).toBe('')
  })

  it('um rascunho com título já abre "Mais opções"', async () => {
    localStorage.setItem('maestro:new-conversation', JSON.stringify({ title: 'Login' }))
    const { wrapper } = await openModal(2)
    expect(wrapper.find('[data-test="nc-more"]').attributes('aria-expanded')).toBe('true')
  })

  it('o projeto e o agente aparecem com a marca e o nome', async () => {
    const { wrapper } = await openModal(2)
    expect(wrapper.find('[data-test="project-mark"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="nc-agent"], [data-test="nc-provider"]').exists()).toBe(true)
  })

  it('a dica do atalho diz o que o teclado faz', async () => {
    const { wrapper } = await openModal(2)
    expect(wrapper.find('[data-test="nc-hint"]').text()).toBe('Enter envia, Ctrl+Enter quebra linha')
  })

  it('o foco abre no pedido', async () => {
    const { wrapper } = await openModal(2)
    expect(document.activeElement).toBe(wrapper.find('[data-test="nc-prompt"]').element)
  })

  it('a barra mantém o destaque do modo sem perguntas', async () => {
    // The saved default is "Sem perguntas": the Modo button is highlighted as a warning.
    const { wrapper } = await openModal(2, { 'GET /api/state': () => jsonResponse({ preferences: { new_session_mode: 'bypassPermissions' } }) })
    const toolbar = wrapper.find('[data-test="nc-toolbar"]')
    const mode = toolbar.find('button[aria-label="Modo"]').element
    const model = toolbar.find('button[aria-label="Modelo"]').element
    expect(mode.className).toContain('text-warning-soft')
    // The toolbar strips the border through a descendant variant: it must leave the highlighted button out.
    const selector = '[aria-haspopup=menu]:not(.text-warning-soft)'
    expect(toolbar.classes().some((c) => c.includes(`[&_${selector}]:border-transparent`))).toBe(true)
    expect(mode.matches(selector)).toBe(false)
    expect(model.matches(selector)).toBe(true)
  })
})
