import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory, type Router } from 'vue-router'
import SearchPalette from '../SearchPalette.vue'
import { createAppRouter } from '../../../router'
import { useBotsStore } from '../../../stores/bots'
import { useLabelsStore } from '../../../stores/labels'
import { useProjectsStore } from '../../../stores/projects'
import { useSearchStore } from '../../../stores/search'
import { useSessionsStore } from '../../../stores/sessions'
import { jsonResponse, makeLabel, makeProject, makeSession } from '../../../test/factories'

enableAutoUnmount(afterEach)

let pinia: Pinia
let router: Router

beforeEach(async () => {
  pinia = createPinia()
  setActivePinia(pinia)
  vi.useFakeTimers()
  router = createAppRouter(createMemoryHistory())
  await router.push('/preferencias')
  const projects = useProjectsStore(pinia)
  projects.projects = [makeProject({ id: 1, name: 'loja-online', color: '#B28CFF' })]
  projects.loaded = true
  // The route guard of a conversation asks for the bots; with them read it does not call the (answer-everything) fake fetch.
  useBotsStore(pinia).loaded = true
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

function mountSearch() {
  useSearchStore(pinia).open()
  return mount(SearchPalette, { attachTo: document.body, global: { plugins: [pinia, router] } })
}

async function type(w: ReturnType<typeof mountSearch>, value: string) {
  await w.find('[data-test="search-input"]').setValue(value)
}

describe('busca geral: conversas', () => {
  it('espera ~250 ms antes de consultar e mostra título, projeto, estado e data', async () => {
    const fetchMock = vi.fn(async (url: string) => {
      expect(url).toContain('/api/sessions/search?')
      expect(url).toContain('q=cupom')
      return jsonResponse([makeSession({ session_id: 'x', title: 'Cupom expirado', display_state: 'finished' })])
    })
    vi.stubGlobal('fetch', fetchMock)
    const w = mountSearch()

    await type(w, 'cup')
    await vi.advanceTimersByTimeAsync(100)
    await type(w, 'cupom')
    await vi.advanceTimersByTimeAsync(200)
    expect(fetchMock).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(100)
    await flushPromises()

    expect(fetchMock).toHaveBeenCalledTimes(1)
    const result = w.find('[data-test="search-result"]')
    expect(result.text()).toContain('Cupom expirado')
    expect(result.text()).toContain('loja-online')
    expect(result.text()).toContain('Finalizada')
  })

  it('resultados em espera comum têm o arco discreto, e o que espera você o laranja', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse([
      makeSession({ session_id: 'a', title: 'Calma', display_state: 'waiting', unread: false }),
      makeSession({ session_id: 'b', title: 'Pede', display_state: 'waiting', unread: true }),
    ])))
    const w = mountSearch()
    await type(w, 'x')
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()
    const shapes = w.findAll('[data-test="search-result"]').map((r) => r.find('[data-shape]').attributes('data-shape'))
    expect(shapes).toEqual(['rest', 'fermata'])
  })

  it('o ícone de estado tem 11 px e o rótulo diferencia espera comum de espera que pede você', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse([
      makeSession({ session_id: 'a', title: 'Calma', display_state: 'waiting', state: 'idle', unread: false }),
      makeSession({ session_id: 'b', title: 'Pede', display_state: 'waiting', state: 'awaiting_decision', pending_kind: 'plan' }),
    ])))
    const w = mountSearch()
    await type(w, 'x')
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()
    const results = w.findAll('[data-test="search-result"]')
    expect(results[0]!.get('[data-shape] svg').attributes('width')).toBe('11')
    expect(results[0]!.text()).toContain('Já respondeu')
    expect(results[1]!.text()).toContain('Espera você')
  })

  it('cada resultado mostra as etiquetas da sessão', async () => {
    useLabelsStore(pinia).labels = [1, 2].map((id) => makeLabel({ id, slug: `et${id}` }))
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse([
      makeSession({ session_id: 'a', title: 'Com etiquetas', label_ids: [1, 2] }),
      makeSession({ session_id: 'b', title: 'Sem etiquetas', label_ids: [] }),
    ])))
    const w = mountSearch()
    await type(w, 'x')
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()
    const [first, second] = w.findAll('[data-test="search-result"]')
    const labels = first!.get('[data-test="search-labels"]')
    expect(labels.findAll('[data-test="label-badge"]').map((b) => b.text())).toEqual(['et1', 'et2'])
    // On its own line: after the title, before the project/state line.
    const html = first!.html()
    expect(html.indexOf('Com etiquetas')).toBeLessThan(html.indexOf('data-test="search-labels"'))
    expect(html.indexOf('data-test="search-labels"')).toBeLessThan(html.indexOf('loja-online'))
    expect(second!.find('[data-test="search-labels"]').exists()).toBe(false)
    expect(second!.find('[data-test="label-badges"]').exists()).toBe(false)
  })

  it('mostra todas as etiquetas, com o nome inteiro, na linha própria', async () => {
    useLabelsStore(pinia).labels = [1, 2, 3, 4].map((id) => makeLabel({ id, slug: id === 1 ? 'subir-e-acompanhar-deploy' : `et${id}` }))
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse([makeSession({ session_id: 'a', label_ids: [1, 2, 3, 4] })])))
    const w = mountSearch()
    await type(w, 'x')
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()
    const labels = w.get('[data-test="search-labels"]')
    expect(labels.findAll('[data-test="label-badge"]').map((b) => b.text())).toEqual(['subir-e-acompanhar-deploy', 'et2', 'et3', 'et4'])
    expect(labels.find('[data-test="label-more"]').exists()).toBe(false)
    expect(labels.classes()).not.toContain('overflow-hidden')
    expect(labels.get('[data-test="label-badge"]').classes()).not.toContain('truncate')
  })

  it('descarta respostas antigas', async () => {
    const pending: Record<string, (r: Response) => void> = {}
    vi.stubGlobal('fetch', vi.fn((url: string) => new Promise<Response>((resolve) => {
      pending[new URL(url, 'http://x').searchParams.get('q')!] = resolve
    })))
    const w = mountSearch()

    await type(w, 'velha')
    await vi.advanceTimersByTimeAsync(300)
    await type(w, 'nova')
    await vi.advanceTimersByTimeAsync(300)
    pending.nova!(jsonResponse([makeSession({ session_id: 'n', title: 'Resultado novo' })]))
    await flushPromises()
    pending.velha!(jsonResponse([makeSession({ session_id: 'v', title: 'Resultado velho' })]))
    await flushPromises()

    expect(w.text()).toContain('Resultado novo')
    expect(w.text()).not.toContain('Resultado velho')
  })

  it('sem nada em lugar nenhum, diz isso', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse([])))
    const w = mountSearch()
    await type(w, 'nada')
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()
    expect(w.text()).toContain('Nada encontrado para “nada”.')
  })

  it('o erro da busca usa a cor de erro', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse({ detail: 'Busca fora do ar.' }, 500)))
    const w = mountSearch()
    await type(w, 'x')
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()
    const alert = w.find('[role="alert"]')
    expect(alert.text()).toContain('Busca fora do ar.')
    expect(alert.classes()).toContain('text-diff-del-fg')
  })

  it('Ctrl+K e Cmd+K abrem a busca e focam o campo; Esc fecha e devolve o foco', async () => {
    const w = mount(SearchPalette, { attachTo: document.body, global: { plugins: [pinia, router] } })
    expect(w.find('[data-test="search-panel"]').exists()).toBe(false)
    const before = document.createElement('button')
    document.body.append(before)
    before.focus()
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true }))
    await flushPromises()
    expect(document.activeElement).toBe(w.get('[data-test="search-input"]').element)
    await w.get('[data-test="search-input"]').trigger('keydown', { key: 'Escape' })
    expect(w.find('[data-test="search-panel"]').exists()).toBe(false)
    expect(document.activeElement).toBe(before)
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', metaKey: true }))
    await flushPromises()
    expect(w.find('[data-test="search-panel"]').exists()).toBe(true)
    before.remove()
  })

  it('a conversa de um bot mostra o bot no lugar do projeto', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse([
      makeSession({ session_id: 'a', project_id: 999, title: 'Ronda de erros', bot: { id: 'b1', name: 'Vigia', mascot: 'penguin', color: '#abcdef', home: false } as never }),
    ])))
    const w = mountSearch()
    await type(w, 'erros')
    await vi.advanceTimersByTimeAsync(300)
    expect(w.get('[data-test="search-project"]').text()).toBe('Vigia')
  })

  it('Enter abre o primeiro resultado e clique abre o escolhido', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse([
      makeSession({ session_id: 'a', title: 'Primeira' }),
      makeSession({ session_id: 'b', title: 'Segunda' }),
    ])))
    const push = vi.spyOn(router, 'push')
    const w = mountSearch()
    await type(w, 'x')
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()

    await w.find('[data-test="search-input"]').trigger('keydown', { key: 'Enter' })
    expect(push).toHaveBeenLastCalledWith({ name: 'session', params: { id: 'a' } })

    await flushPromises()
    useSearchStore(pinia).open()
    await flushPromises()
    await type(w, 'x2')
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()
    await w.findAll('[data-test="search-result"]')[1]!.trigger('click')
    expect(push).toHaveBeenLastCalledWith({ name: 'session', params: { id: 'b' } })
  })

  const withMatch = (overrides = {}) => ({
    ...makeSession({ session_id: 'a', title: 'Criar tarefa em card parado', ...overrides }),
    match: {
      at: 1760474500,
      parts: [
        { text: '…o sistema cria uma ', hit: false },
        { text: 'tarefa <b>automaticamente</b>', hit: true },
        { text: ' para o responsável…', hit: false },
      ],
    },
  })

  it('mostra o trecho achado na conversa, com o termo em <mark> e sem interpretar HTML', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse([withMatch()])))
    const w = mountSearch()
    await type(w, 'tarefa')
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()

    const snippet = w.get('[data-test="search-snippet"]')
    expect(snippet.text()).toBe('…o sistema cria uma tarefa <b>automaticamente</b> para o responsável…')
    expect(snippet.findAll('mark').map((m) => m.text())).toEqual(['tarefa <b>automaticamente</b>'])
    expect(snippet.find('b').exists()).toBe(false)
    expect(snippet.classes()).toContain('line-clamp-2')
    // `block` would override the `display: -webkit-box` that line-clamp needs (jsdom cannot measure lines).
    expect(snippet.classes()).not.toContain('block')
  })

  it('resultado só por título não tem trecho', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse([makeSession({ session_id: 'a', title: 'Cupom expirado' })])))
    const w = mountSearch()
    await type(w, 'cupom')
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()

    expect(w.find('[data-test="search-snippet"]').exists()).toBe(false)
  })

  it('clicar ou apertar Enter num resultado com trecho leva o termo buscado para a conversa', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse([withMatch(), makeSession({ session_id: 'b', title: 'Outra' })])))
    const push = vi.spyOn(router, 'push')
    const w = mountSearch()
    await type(w, '  tarefa auto ')
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()

    await w.find('[data-test="search-input"]').trigger('keydown', { key: 'Enter' })
    expect(push).toHaveBeenLastCalledWith({ name: 'session', params: { id: 'a' }, query: { find: 'tarefa auto' } })

    await flushPromises()
    useSearchStore(pinia).open()
    await flushPromises()
    await w.findAll('[data-test="search-result"]')[0]!.trigger('click')
    expect(push).toHaveBeenLastCalledWith({ name: 'session', params: { id: 'a' }, query: { find: 'tarefa auto' } })

    await flushPromises()
    useSearchStore(pinia).open()
    await flushPromises()
    await w.findAll('[data-test="search-result"]')[1]!.trigger('click')
    expect(push).toHaveBeenLastCalledWith({ name: 'session', params: { id: 'b' } })
  })

  it('Esc limpa o campo e os resultados', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse([makeSession({ title: 'Achada' })])))
    const w = mountSearch()
    await type(w, 'x')
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()
    expect(w.text()).toContain('Achada')

    await w.find('[data-test="search-input"]').trigger('keydown', { key: 'Escape' })
    expect((w.find('[data-test="search-input"]').element as HTMLInputElement).value).toBe('')
    expect(w.text()).not.toContain('Achada')
  })
})

describe('busca geral: telas, projetos e criação', () => {
  it('sem nada escrito, oferece a conversa que espera você, as telas e o que dá para criar', async () => {
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 'w', title: 'Revisar frete', display_state: 'waiting', unread: true })])
    const w = mountSearch()
    await flushPromises()
    expect(w.get('[data-test="search-next"]').text()).toContain('Revisar frete')
    expect(w.findAll('[role="group"]').map((g) => g.attributes('aria-label'))).toEqual(['Espera você', 'Ir para', 'Criar'])
    expect(w.find('[data-test="search-screen-dashboard"]').exists()).toBe(true)
    expect(w.find('[data-test="search-create-conversation"]').exists()).toBe(true)
  })

  it('acha a tela e o projeto sem acento e sem esperar o servidor, e as setas escolhem', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse([])))
    const push = vi.spyOn(router, 'push')
    const w = mountSearch()
    await type(w, 'automacoes')
    expect(w.find('[data-test="search-screen-automations"]').exists()).toBe(true)
    await type(w, 'loja')
    const option = w.get('[data-test="search-project-option"]')
    expect(option.attributes('aria-selected')).toBe('true')
    await w.get('[data-test="search-input"]').trigger('keydown', { key: 'Enter' })
    expect(push).toHaveBeenLastCalledWith({ name: 'project', params: { id: 1 } })
  })

  it('Enter antes da resposta espera por ela e então abre a escolha', async () => {
    let answer!: (r: Response) => void
    vi.stubGlobal('fetch', vi.fn(() => new Promise<Response>((resolve) => { answer = resolve })))
    const push = vi.spyOn(router, 'push').mockClear()
    const w = mountSearch()
    await type(w, 'entregas')
    await w.get('[data-test="search-input"]').trigger('keydown', { key: 'Enter' })
    await vi.advanceTimersByTimeAsync(300)
    expect(push).not.toHaveBeenCalled()
    answer(jsonResponse([]))
    await flushPromises()
    expect(push).toHaveBeenLastCalledWith('/entregas')
  })

  it('continuar digitando descarta o resultado anterior: Enter espera pelo novo', async () => {
    const answers: ((r: Response) => void)[] = []
    vi.stubGlobal('fetch', vi.fn(() => new Promise<Response>((resolve) => { answers.push(resolve) })))
    const push = vi.spyOn(router, 'push').mockClear()
    const w = mountSearch()
    await type(w, 'cupom')
    await vi.advanceTimersByTimeAsync(300)
    answers[0]!(jsonResponse([makeSession({ session_id: 'antiga', title: 'Cupom' })]))
    await flushPromises()
    expect(w.findAll('[data-test="search-result"]')).toHaveLength(1)
    await type(w, 'cupom novo')
    expect(w.findAll('[data-test="search-result"]')).toHaveLength(0)
    await w.get('[data-test="search-input"]').trigger('keydown', { key: 'Enter' })
    expect(push).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(300)
    answers[1]!(jsonResponse([makeSession({ session_id: 'nova', title: 'Cupom novo' })]))
    await flushPromises()
    expect(push).toHaveBeenLastCalledWith({ name: 'session', params: { id: 'nova' } })
  })

  it('a seta para baixo passa à opção seguinte e a volta é circular', async () => {
    const w = mountSearch()
    await flushPromises()
    const chosen = () => w.get('[aria-selected="true"]').attributes('data-test')
    expect(chosen()).toBe('search-screen-start')
    const input = w.get('[data-test="search-input"]')
    await input.trigger('keydown', { key: 'ArrowDown' })
    expect(chosen()).toBe('search-screen-inbox')
    await input.trigger('keydown', { key: 'ArrowUp' })
    await input.trigger('keydown', { key: 'ArrowUp' })
    expect(chosen()).toBe('search-create-project')
  })
})
