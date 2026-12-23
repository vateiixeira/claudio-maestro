import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import InboxView from '../InboxView.vue'
import { createAppRouter } from '../../router'
import { useBotItemsStore } from '../../stores/botItems'
import { useBotsStore } from '../../stores/bots'
import { useLabelsStore } from '../../stores/labels'
import { useProjectsStore } from '../../stores/projects'
import { useSessionsStore } from '../../stores/sessions'
import { jsonResponse, makeBot, makeBotItem, makeLabel, makeProject, makeSession, routeFetch } from '../../test/factories'

vi.mock('../../stores/realtime', () => ({ loadEverything: vi.fn(() => Promise.resolve()) }))
// The page of the item has its own tests: in the panel of the Caixa it is a stub with a field and a "back".
vi.mock('../../components/bots/items/BotItemView.vue', async () => {
  const { defineComponent, h } = await import('vue')
  return {
    default: defineComponent({
      name: 'BotItemView',
      props: ['uid', 'botId', 'stepper'],
      emits: ['back'],
      setup(props, { emit }) {
        return () => h('section', { 'data-test': 'item-view', tabindex: -1, 'data-uid': props.uid }, [
          h('button', { 'data-test': 'item-back', onClick: () => emit('back') }, 'voltar'),
        ])
      },
    }),
  }
})
import { loadEverything } from '../../stores/realtime'

enableAutoUnmount(afterEach)
let pinia: Pinia
const now = Date.now() / 1000

beforeEach(() => {
  vi.mocked(loadEverything).mockClear()
  pinia = createPinia()
  setActivePinia(pinia)
  const projects = useProjectsStore(pinia)
  projects.projects = [makeProject({ id: 1, name: 'a' }), makeProject({ id: 2, name: 'b', path: '/b' })]
  projects.loaded = true
  useSessionsStore(pinia).loaded = true
  useSessionsStore(pinia).setForProject(1, [
    makeSession({ session_id: 'w1', title: 'Espera 1', display_state: 'waiting', state: 'awaiting_decision', pending_kind: 'question', last_activity_at: now }),
    makeSession({ session_id: 'r1', title: 'Roda 1', display_state: 'running', unread: true, last_activity_at: now }),
  ])
  useSessionsStore(pinia).setForProject(2, [
    makeSession({ session_id: 'w2', project_id: 2, title: 'Espera 2', display_state: 'waiting', unread: true, last_activity_at: now - 3 * 86400 }),
    makeSession({ session_id: 'f2', project_id: 2, title: 'Feita', display_state: 'finished', unread: true, last_activity_at: now }),
  ])
  vi.stubGlobal('fetch', routeFetch({
    'GET /api/projects/1/git': () => jsonResponse({ repos: [] }),
    'GET /api/projects/2/git': () => jsonResponse({ repos: [] }),
  }))
})
afterEach(() => vi.unstubAllGlobals())

async function mountInbox(path = '/inbox') {
  const router = createAppRouter(createMemoryHistory())
  await router.push(path)
  const wrapper = mount(InboxView, { global: { plugins: [pinia, router] } })
  await flushPromises()
  return { wrapper, router }
}
const titles = (w: Awaited<ReturnType<typeof mountInbox>>['wrapper']) =>
  w.findAll('[data-test="row-link"]').map((r) => r.text())

describe('Caixa', () => {
  it('abre na aba Aguardando você, agrupada por data', async () => {
    const { wrapper } = await mountInbox()
    expect(titles(wrapper)).toEqual(['Espera 1', 'Espera 2'])
    expect(wrapper.findAll('[data-test="date-group"]').map((g) => g.text())).toEqual(['Hoje', 'Antes'])
  })

  it('a primeira aba chama-se "Aguardando você" e mantém o slug pede-voce na URL', async () => {
    const { wrapper } = await mountInbox()
    const first = wrapper.findAll('[data-test="inbox-tab"]')[0]!
    expect(first.text()).toContain('Aguardando você')
    expect(first.text()).not.toContain('Pede')
    expect(wrapper.text()).not.toContain('Pede você')
  })

  it('busca e filtro de projeto têm name e id, para o Chrome não avisar', async () => {
    const { wrapper } = await mountInbox()
    const search = wrapper.find('[data-test="inbox-search"]')
    const project = wrapper.find('[data-test="inbox-project"]')
    expect(search.attributes('name')).toBe('inbox-search')
    expect(search.attributes('id')).toBe('inbox-search')
    expect(project.attributes('name')).toBe('inbox-project')
    expect(project.attributes('id')).toBe('inbox-project')
  })

  it('troca de aba pela URL', async () => {
    const { wrapper, router } = await mountInbox()
    await wrapper.findAll('[data-test="inbox-tab"]')[2]!.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query.aba).toBe('em-execucao')
    expect(titles(wrapper)).toEqual(['Roda 1'])
  })

  it('a aba Pode fechar filtra pela rota', async () => {
    useSessionsStore(pinia).setForProject(2, [
      makeSession({ session_id: 'c2', project_id: 2, title: 'Entregue', display_state: 'waiting', closure_verdict: 'can_close', last_activity_at: now }),
      makeSession({ session_id: 'u2', project_id: 2, title: 'Falta algo', display_state: 'waiting', closure_verdict: 'user_action', last_activity_at: now }),
    ])
    const { wrapper } = await mountInbox('/inbox?aba=pode-fechar')
    expect(wrapper.findAll('[data-test="inbox-tab"]').map((t) => t.text())).toContainEqual(expect.stringContaining('Pode fechar'))
    expect(titles(wrapper)).toEqual(['Entregue'])
  })

  it('filtra por projeto e por texto', async () => {
    const { wrapper } = await mountInbox('/inbox?aba=todas')
    await wrapper.find('[data-test="inbox-project"]').setValue('2')
    expect(titles(wrapper)).toEqual(['Espera 2'])
    await wrapper.find('[data-test="inbox-project"]').setValue('')
    await wrapper.find('[data-test="inbox-search"]').setValue('roda')
    expect(titles(wrapper)).toEqual(['Roda 1'])
  })

  it('marca como lidas as conversas da aba filtrada', async () => {
    const fetch = routeFetch({
      'GET /api/projects/1/git': () => jsonResponse({ repos: [] }),
      'GET /api/projects/2/git': () => jsonResponse({ repos: [] }),
      'POST /api/sessions/seen': () => jsonResponse({ updated: 2 }),
    })
    vi.stubGlobal('fetch', fetch)
    const { wrapper } = await mountInbox('/inbox?aba=nao-lidas')

    await wrapper.find('[data-test="mark-all-read"]').trigger('click')
    await flushPromises()

    const call = fetch.mock.calls.find(([url]) => url === '/api/sessions/seen')!
    expect(JSON.parse(call[1]!.body as string)).toEqual({ session_ids: ['r1', 'w2'] })
  })

  it('mostra o erro de marcar todas sem mudar a lista', async () => {
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/projects/1/git': () => jsonResponse({ repos: [] }),
      'GET /api/projects/2/git': () => jsonResponse({ repos: [] }),
      'POST /api/sessions/seen': () => jsonResponse({ detail: 'Falhou.' }, 500),
    }))
    const { wrapper } = await mountInbox('/inbox?aba=nao-lidas')
    await wrapper.find('[data-test="mark-all-read"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-test="inbox-error"]').text()).toContain('Falhou.')
    expect(wrapper.find('[data-test="inbox-error"]').classes()).toContain('text-diff-del-fg')
    expect(titles(wrapper)).toEqual(['Roda 1', 'Espera 2'])
  })

  it('mostra o estado vazio de cada aba', async () => {
    useSessionsStore(pinia).setForProject(1, [])
    useSessionsStore(pinia).setForProject(2, [])
    const { wrapper } = await mountInbox()
    expect(wrapper.find('[data-test="empty"]').text()).toContain('Nada aguardando você agora.')
    await wrapper.get('[data-tab="depois"]').trigger('click')
    expect(wrapper.find('[data-test="empty"]').text()).toContain('Nada guardado para depois.')
  })

  it('cada aba traz a contagem do que mostraria com os filtros de agora; zero fica sem número', async () => {
    const { wrapper } = await mountInbox()
    const count = (tab: string) => {
      const found = wrapper.get(`[data-tab="${tab}"]`).find('[data-test="inbox-tab-count"]')
      return found.exists() ? found.text() : null
    }
    expect([count('pede-voce'), count('nao-lidas'), count('em-execucao'), count('depois')]).toEqual(['2', '2', '1', null])
    await wrapper.find('[data-test="inbox-project"]').setValue('2')
    expect([count('pede-voce'), count('em-execucao')]).toEqual(['1', null])
  })

  it('a busca e o projeto ficam no endereço, e abrir o endereço traz os filtros de volta', async () => {
    const { wrapper, router } = await mountInbox('/inbox?aba=todas')
    await wrapper.find('[data-test="inbox-project"]').setValue('2')
    await wrapper.find('[data-test="inbox-search"]').setValue('espera')
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ aba: 'todas', projeto: '2', busca: 'espera' })

    const again = await mountInbox('/inbox?aba=todas&projeto=1&busca=roda')
    expect(titles(again.wrapper)).toEqual(['Roda 1'])
    expect((again.wrapper.get('[data-test="inbox-search"]').element as HTMLInputElement).value).toBe('roda')
  })

  it('um projeto que não existe mais no endereço é ignorado', async () => {
    const { wrapper } = await mountInbox('/inbox?projeto=77')
    expect(titles(wrapper)).toEqual(['Espera 1', 'Espera 2'])
    expect(wrapper.find('[data-test="inbox-clear"]').exists()).toBe(false)
  })

  it('sem resultado com filtro, explica, e Limpar filtros traz tudo de volta', async () => {
    const { wrapper, router } = await mountInbox('/inbox?busca=nada+disso')
    expect(wrapper.get('[data-test="empty"]').text()).toContain('Nada encontrado com estes filtros.')
    await wrapper.get('[data-test="inbox-clear"]').trigger('click')
    await flushPromises()
    expect(titles(wrapper)).toEqual(['Espera 1', 'Espera 2'])
    expect(router.currentRoute.value.query).toEqual({})
  })

  it('Marcar todas como lidas só fica disponível quando há novidade na aba', async () => {
    const { wrapper } = await mountInbox()
    expect(wrapper.get('[data-test="mark-all-read"]').attributes('disabled')).toBeUndefined()
    await wrapper.find('[data-test="inbox-project"]').setValue('1')
    expect(wrapper.get('[data-test="mark-all-read"]').attributes('disabled')).toBeDefined()
  })

  it('sem projetos mostra os primeiros passos', async () => {
    useProjectsStore(pinia).projects = []
    const { wrapper } = await mountInbox()
    expect(wrapper.find('[data-test="first-steps"]').exists()).toBe(true)
  })

  it('com só o embutido cadastrado mostra os primeiros passos', async () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 99, name: 'Sem projeto', path: '/home/vi/.local/share/claudio-maestro/scratch', kind: 'scratch', position: 99 })]
    const { wrapper } = await mountInbox()
    expect(wrapper.find('[data-test="first-steps"]').exists()).toBe(true)
  })

  it('enquanto as conversas carregam mostra "Carregando…" e não o aviso de vazio', async () => {
    useSessionsStore(pinia).loaded = false
    useSessionsStore(pinia).setForProject(1, [])
    useSessionsStore(pinia).setForProject(2, [])
    const { wrapper } = await mountInbox()
    expect(wrapper.find('[data-test="load-loading"]').text()).toBe('Carregando…')
    expect(wrapper.find('[data-test="empty"]').exists()).toBe(false)
  })

  it('se os projetos falharam mostra o erro com "Tentar de novo", que recarrega tudo', async () => {
    useSessionsStore(pinia).loaded = false
    useSessionsStore(pinia).setForProject(1, [])
    useSessionsStore(pinia).setForProject(2, [])
    useProjectsStore(pinia).loadError = 'Servidor caiu.'
    const { wrapper } = await mountInbox()
    expect(wrapper.find('[data-test="load-error"]').text()).toContain('Servidor caiu.')
    expect(wrapper.find('[data-test="empty"]').exists()).toBe(false)
    await wrapper.find('[data-test="load-retry"]').trigger('click')
    expect(loadEverything).toHaveBeenCalledTimes(1)
  })
})

describe('Caixa: triagem pelo teclado', () => {
  const prompt = (id: string, tool = 'Bash') => ({ prompt_id: id, tool_name: tool, summary: 'ls', can_allow_always: true })
  let fetch: ReturnType<typeof routeFetch>

  beforeEach(() => {
    useSessionsStore(pinia).setForProject(1, [
      makeSession({ session_id: 't1', title: 'Ferramenta 1', display_state: 'waiting', pending_kind: 'tool', pending_permission: prompt('p1'), last_activity_at: now }),
      makeSession({ session_id: 'q1', title: 'Pergunta 1', display_state: 'waiting', pending_kind: 'question', last_activity_at: now - 10 }),
      makeSession({ session_id: 't2', title: 'Ferramenta 2', display_state: 'waiting', pending_kind: 'tool', pending_permission: prompt('p2', 'Edit'), last_activity_at: now - 20 }),
      makeSession({ session_id: 'r1', title: 'Roda 1', display_state: 'running', last_activity_at: now }),
    ])
    useSessionsStore(pinia).setForProject(2, [])
    fetch = routeFetch({
      'GET /api/projects/1/git': () => jsonResponse({ repos: [] }),
      'GET /api/projects/2/git': () => jsonResponse({ repos: [] }),
      'POST /api/sessions/t1/prompts/p1': () => jsonResponse({}),
      'POST /api/sessions/t2/prompts/p2': () => jsonResponse({}),
      'POST /api/sessions/q1/prompts/p3': () => jsonResponse({}),
    })
    vi.stubGlobal('fetch', fetch)
  })

  async function mountAttached(path = '/inbox') {
    const router = createAppRouter(createMemoryHistory())
    await router.push(path)
    const wrapper = mount(InboxView, { attachTo: document.body, global: { plugins: [pinia, router] } })
    await flushPromises()
    return { wrapper, router }
  }
  const listbox = (w: Awaited<ReturnType<typeof mountAttached>>['wrapper']) => w.get('[role="listbox"]')
  const key = async (w: Awaited<ReturnType<typeof mountAttached>>['wrapper'], k: string) => {
    await listbox(w).trigger('keydown', { key: k })
    await flushPromises()
  }
  const focusedTitle = (w: Awaited<ReturnType<typeof mountAttached>>['wrapper']) =>
    w.find('[data-focused="true"] [data-test="row-link"]').exists()
      ? w.get('[data-focused="true"] [data-test="row-link"]').text()
      : undefined
  const posts = () => fetch.mock.calls.filter(([, init]) => init?.method === 'POST')

  it('a lista da aba Aguardando você é um listbox focável com uma opção por conversa', async () => {
    const { wrapper } = await mountAttached()
    const box = listbox(wrapper)
    expect(box.attributes('tabindex')).toBe('0')
    expect(box.attributes('aria-label')).toBeTruthy()
    expect(box.findAll('[role="option"]')).toHaveLength(3)
    expect(box.find('[aria-selected="true"]').exists()).toBe(false)
  })

  it('as outras abas continuam sem listbox e sem atalhos', async () => {
    const { wrapper } = await mountAttached('/inbox?aba=todas')
    expect(wrapper.find('[role="listbox"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="inbox-keys"]').exists()).toBe(false)
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'a', bubbles: true }))
    await flushPromises()
    expect(posts()).toHaveLength(0)
  })

  it('j e k (e as setas) movem o foco; a primeira tecla vai para a primeira linha', async () => {
    const { wrapper } = await mountAttached()
    expect(focusedTitle(wrapper)).toBeUndefined()
    await key(wrapper, 'j')
    expect(focusedTitle(wrapper)).toBe('Ferramenta 1')
    await key(wrapper, 'j')
    expect(focusedTitle(wrapper)).toBe('Pergunta 1')
    await key(wrapper, 'ArrowDown')
    expect(focusedTitle(wrapper)).toBe('Ferramenta 2')
    await key(wrapper, 'j')
    expect(focusedTitle(wrapper)).toBe('Ferramenta 2')
    await key(wrapper, 'k')
    expect(focusedTitle(wrapper)).toBe('Pergunta 1')
    await key(wrapper, 'ArrowUp')
    expect(focusedTitle(wrapper)).toBe('Ferramenta 1')
    await key(wrapper, 'k')
    expect(focusedTitle(wrapper)).toBe('Ferramenta 1')
    expect(listbox(wrapper).attributes('aria-activedescendant')).toBe('inbox-option-t1')
    expect(wrapper.get('[data-focused="true"]').attributes('aria-selected')).toBe('true')
  })

  it('a primeira tecla de seta ou k também começa na primeira linha e leva o foco para a lista', async () => {
    const { wrapper } = await mountAttached()
    await key(wrapper, 'k')
    expect(focusedTitle(wrapper)).toBe('Ferramenta 1')
    expect(document.activeElement).toBe(listbox(wrapper).element)
  })

  it('Enter abre a conversa em foco', async () => {
    const { wrapper, router } = await mountAttached()
    await key(wrapper, 'Enter')
    expect(router.currentRoute.value.name).toBe('inbox')
    await key(wrapper, 'j')
    await key(wrapper, 'j')
    await key(wrapper, 'Enter')
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/sessions/q1')
  })

  it('a e d não agem quando o foco saiu da lista', async () => {
    const { wrapper } = await mountAttached()
    await key(wrapper, 'j')
    const outside = document.createElement('button')
    document.body.appendChild(outside)
    outside.focus()
    outside.dispatchEvent(new KeyboardEvent('keydown', { key: 'a', bubbles: true }))
    outside.dispatchEvent(new KeyboardEvent('keydown', { key: 'd', bubbles: true }))
    await flushPromises()
    expect(posts()).toHaveLength(0)
    outside.remove()
  })

  it('a permite uma vez a ferramenta em foco, mostra "Permitido uma vez", anuncia e desce o foco', async () => {
    const { wrapper } = await mountAttached()
    await key(wrapper, 'j')
    await key(wrapper, 'a')

    expect(posts()).toHaveLength(1)
    expect(posts()[0]![0]).toBe('/api/sessions/t1/prompts/p1')
    expect(JSON.parse(posts()[0]![1]!.body as string).decision).toBe('allow_once')
    const row = wrapper.get('#inbox-option-t1')
    expect(row.get('[data-test="row-decided"]').text()).toBe('Permitido uma vez')
    expect(row.get('[data-test="row-decided"]').classes()).toContain('text-fg-muted')
    expect(row.find('[data-test="inbox-allow"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="inbox-announce"]').attributes('role')).toBe('status')
    expect(wrapper.get('[data-test="inbox-announce"]').text()).toContain('Permitido uma vez')
    expect(wrapper.get('[data-test="inbox-announce"]').text()).toContain('Ferramenta 1')
    expect(focusedTitle(wrapper)).toBe('Pergunta 1')
  })

  it('d nega a ferramenta em foco e mostra "Negado"', async () => {
    const { wrapper } = await mountAttached()
    await key(wrapper, 'j')
    await key(wrapper, 'j')
    await key(wrapper, 'j')
    await key(wrapper, 'd')

    expect(posts()[0]![0]).toBe('/api/sessions/t2/prompts/p2')
    expect(JSON.parse(posts()[0]![1]!.body as string).decision).toBe('deny')
    expect(wrapper.get('#inbox-option-t2').get('[data-test="row-decided"]').text()).toBe('Negado')
    expect(wrapper.get('[data-test="inbox-announce"]').text()).toContain('Negado')
    expect(focusedTitle(wrapper)).toBe('Ferramenta 2')
  })

  it('a e d numa pergunta não respondem: pedem para abrir a conversa', async () => {
    const { wrapper } = await mountAttached()
    await key(wrapper, 'j')
    await key(wrapper, 'j')
    await key(wrapper, 'a')
    await key(wrapper, 'd')

    expect(posts()).toHaveLength(0)
    expect(wrapper.get('#inbox-option-q1').find('[data-test="inbox-allow"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="inbox-announce"]').text()).toContain('abra a conversa')
    expect(focusedTitle(wrapper)).toBe('Pergunta 1')
  })

  it('a e d sem linha em foco não fazem nada', async () => {
    const { wrapper } = await mountAttached()
    await key(wrapper, 'a')
    await key(wrapper, 'd')
    expect(posts()).toHaveLength(0)
  })

  it('com o foco num campo de texto, as letras não disparam atalho', async () => {
    const { wrapper } = await mountAttached()
    await key(wrapper, 'j')
    const search = wrapper.get('[data-test="inbox-search"]')
    await search.trigger('keydown', { key: 'a' })
    await search.trigger('keydown', { key: 'j' })
    await flushPromises()
    expect(posts()).toHaveLength(0)
    expect(focusedTitle(wrapper)).toBe('Ferramenta 1')
  })

  it('com um diálogo aberto, os atalhos não disparam', async () => {
    const { wrapper } = await mountAttached()
    await key(wrapper, 'j')
    const dialog = document.createElement('div')
    dialog.setAttribute('role', 'dialog')
    document.body.appendChild(dialog)
    await key(wrapper, 'a')
    dialog.remove()
    expect(posts()).toHaveLength(0)
  })

  it('Permitir e Negar aparecem só nas conversas que pedem ferramenta e funcionam com o clique', async () => {
    const { wrapper } = await mountAttached()
    expect(wrapper.findAll('[data-test="inbox-allow"]')).toHaveLength(2)
    expect(wrapper.findAll('[data-test="inbox-deny"]')).toHaveLength(2)
    const allow = wrapper.get('#inbox-option-t2').get('[data-test="inbox-allow"]')
    expect(allow.classes()).toContain('h-9')
    // Amber is only for the sign of who waits: answering is a common button.
    expect(allow.classes().join(' ')).not.toContain('bg-secondary')
    expect(allow.attributes('aria-label')).toBe('Permitir Edit em Ferramenta 2')
    await allow.trigger('click')
    await flushPromises()
    expect(posts()[0]![0]).toBe('/api/sessions/t2/prompts/p2')
    expect(wrapper.get('#inbox-option-t2').get('[data-test="row-decided"]').text()).toBe('Permitido uma vez')
  })

  it('pergunta e plano levam à conversa por um botão à vista', async () => {
    useSessionsStore(pinia).setForProject(1, [
      makeSession({ session_id: 'q1', title: 'Pergunta 1', display_state: 'waiting', pending_kind: 'question', last_activity_at: now }),
      makeSession({ session_id: 'pl1', title: 'Plano 1', display_state: 'waiting', pending_kind: 'plan', last_activity_at: now - 10 }),
    ])
    const { wrapper } = await mountAttached()
    const links = wrapper.findAll('[data-test="inbox-open"]')
    expect(links.map((l) => [l.text(), l.attributes('href')])).toEqual([['Responder', '/sessions/q1'], ['Ver o plano', '/sessions/pl1']])
    expect(links[0]!.attributes('aria-label')).toBe('Responder a pergunta em Pergunta 1')
  })

  it('mostra o erro quando a resposta falha e não desce o foco', async () => {
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/projects/1/git': () => jsonResponse({ repos: [] }),
      'GET /api/projects/2/git': () => jsonResponse({ repos: [] }),
      'POST /api/sessions/t1/prompts/p1': () => jsonResponse({ detail: 'Falhou.' }, 500),
    }))
    const { wrapper } = await mountAttached()
    await key(wrapper, 'j')
    await key(wrapper, 'a')
    expect(wrapper.get('[data-test="inbox-error"]').text()).toContain('Falhou.')
    expect(wrapper.find('[data-test="row-decided"]').exists()).toBe(false)
    expect(focusedTitle(wrapper)).toBe('Ferramenta 1')
  })

  it('tem uma legenda de teclas no rodapé', async () => {
    const { wrapper } = await mountAttached()
    const keys = wrapper.get('[data-test="inbox-keys"]')
    expect(keys.findAll('kbd').map((k) => k.text())).toEqual(['j', 'k', 'Enter', 'a', 'd'])
    expect(keys.get('kbd').classes()).toContain('border-line-strong')
  })

  describe('segurança das teclas a e d', () => {
    const twoTools = () => useSessionsStore(pinia).setForProject(1, [
      makeSession({ session_id: 't1', title: 'Ferramenta 1', display_state: 'waiting', pending_kind: 'tool', pending_permission: prompt('p1'), last_activity_at: now }),
      makeSession({ session_id: 't2', title: 'Ferramenta 2', display_state: 'waiting', pending_kind: 'tool', pending_permission: prompt('p2', 'Edit'), last_activity_at: now - 20 }),
    ])
    afterEach(() => vi.useRealTimers())

    it('a tecla repetida (segurar a ou d) não decide nada', async () => {
      const { wrapper } = await mountAttached()
      await key(wrapper, 'j')
      await listbox(wrapper).trigger('keydown', { key: 'a', repeat: true })
      await listbox(wrapper).trigger('keydown', { key: 'd', repeat: true })
      await flushPromises()
      expect(posts()).toHaveLength(0)
    })

    it('logo depois de o cursor descer sozinho, a e d não decidem; passado o intervalo, voltam a valer', async () => {
      vi.useFakeTimers({ toFake: ['Date'] })
      twoTools()
      const { wrapper } = await mountAttached()
      await key(wrapper, 'j')
      await key(wrapper, 'a')
      expect(posts()).toHaveLength(1)
      expect(focusedTitle(wrapper)).toBe('Ferramenta 2')

      await key(wrapper, 'a')
      await key(wrapper, 'd')
      expect(posts()).toHaveLength(1)

      vi.setSystemTime(Date.now() + 400)
      await key(wrapper, 'a')
      expect(posts()).toHaveLength(2)
      expect(posts()[1]![0]).toBe('/api/sessions/t2/prompts/p2')
    })

    it('o mesmo vale quando a linha em foco some da lista e o cursor passa para a vizinha', async () => {
      vi.useFakeTimers({ toFake: ['Date'] })
      twoTools()
      const { wrapper } = await mountAttached()
      await key(wrapper, 'j')
      useSessionsStore(pinia).setForProject(1, [
        makeSession({ session_id: 't2', title: 'Ferramenta 2', display_state: 'waiting', pending_kind: 'tool', pending_permission: prompt('p2', 'Edit'), last_activity_at: now - 20 }),
      ])
      await flushPromises()
      expect(focusedTitle(wrapper)).toBe('Ferramenta 2')

      await key(wrapper, 'a')
      expect(posts()).toHaveLength(0)

      vi.setSystemTime(Date.now() + 400)
      await key(wrapper, 'a')
      expect(posts()).toHaveLength(1)
    })

    it('com o foco num link de outra linha, a e d não decidem a linha do cursor', async () => {
      const { wrapper } = await mountAttached()
      await key(wrapper, 'j')
      const link = wrapper.get('#inbox-option-t2').get('[data-test="row-link"]')
      ;(link.element as HTMLElement).focus()
      await link.trigger('keydown', { key: 'a' })
      await link.trigger('keydown', { key: 'd' })
      await flushPromises()
      expect(posts()).toHaveLength(0)
    })
  })

  it('a linha de uma ferramenta mostra o comando, em mono, logo acima de Permitir e Negar (até 3 linhas) e com o texto inteiro no title', async () => {
    const command = 'rm -rf /tmp/build && ' + 'x'.repeat(150)
    useSessionsStore(pinia).setForProject(1, [
      makeSession({ session_id: 't1', title: 'Ferramenta 1', display_state: 'waiting', pending_kind: 'tool', pending_permission: { ...prompt('p1'), summary: command }, last_activity_at: now }),
      makeSession({ session_id: 'q1', title: 'Pergunta 1', display_state: 'waiting', pending_kind: 'question', last_activity_at: now - 10 }),
    ])
    const { wrapper } = await mountAttached()
    const summary = wrapper.get('#inbox-option-t1').get('[data-test="row-pending-summary"]')
    expect(summary.text()).toBe(command)
    expect(summary.attributes('title')).toBe(command)
    expect(summary.classes()).toEqual(expect.arrayContaining(['font-mono', 'line-clamp-3', 'break-all']))
    expect(summary.classes()).not.toContain('truncate')
    const answer = wrapper.get('#inbox-option-t1').get('[data-test="row-answer"]')
    expect(answer.find('[data-test="row-pending-summary"]').exists()).toBe(true)
    expect(answer.find('[data-test="inbox-allow"]').exists()).toBe(true)
    expect(wrapper.get('#inbox-option-t1').get('[data-test="waiting-reason"]').text()).toContain('Bash')
    expect(wrapper.get('#inbox-option-q1').find('[data-test="row-pending-summary"]').exists()).toBe(false)
  })

  it('se a conversa em foco sai da lista, o foco fica na vizinha', async () => {
    const { wrapper } = await mountAttached()
    await key(wrapper, 'j')
    await key(wrapper, 'j')
    useSessionsStore(pinia).setForProject(1, [
      makeSession({ session_id: 't1', title: 'Ferramenta 1', display_state: 'waiting', pending_kind: 'tool', pending_permission: prompt('p1'), last_activity_at: now }),
      makeSession({ session_id: 't2', title: 'Ferramenta 2', display_state: 'waiting', pending_kind: 'tool', pending_permission: prompt('p2', 'Edit'), last_activity_at: now - 20 }),
    ])
    await flushPromises()
    expect(focusedTitle(wrapper)).toBe('Ferramenta 2')
  })
})

describe('etiquetas na Caixa', () => {
  it('a linha de triagem mostra as etiquetas da conversa', async () => {
    useLabelsStore(pinia).labels = [makeLabel({ id: 7, slug: 'urgente' })]
    useSessionsStore(pinia).setForProject(1, [
      makeSession({ session_id: 'w1', title: 'Espera 1', display_state: 'waiting', state: 'awaiting_decision', pending_kind: 'question', last_activity_at: now, label_ids: [7] }),
    ])
    const { wrapper } = await mountInbox()
    expect(wrapper.findAll('[data-test="label-badge"]').map((b) => b.text())).toEqual(['urgente'])
  })
})

describe('Caixa: só conversas', () => {
  it('abre na aba Aguardando você, sem a navegação de Novidades nem o feed de avisos', async () => {
    const { wrapper } = await mountInbox()
    expect(titles(wrapper)).toEqual(['Espera 1', 'Espera 2'])
    expect(wrapper.find('nav[aria-label="Seções da Inbox"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="inbox-view-novidades"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="inbox-view-conversas"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="notice-feed"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="inbox-unread"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="inbox-decisions"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="decision-card"]').exists()).toBe(false)
  })

  it('?aba=novidades já não existe: cai na aba Aguardando você', async () => {
    const { wrapper } = await mountInbox('/inbox?aba=novidades')
    expect(titles(wrapper)).toEqual(['Espera 1', 'Espera 2'])
    const tabs = wrapper.findAll('[data-test="inbox-tab"]')
    expect(tabs.find((t) => t.attributes('aria-selected') === 'true')?.text()).toContain('Aguardando você')
  })

  it('não chama os endpoints de avisos nem de decisões de agente', async () => {
    const fetch = routeFetch({
      'GET /api/projects/1/git': () => jsonResponse({ repos: [] }),
      'GET /api/projects/2/git': () => jsonResponse({ repos: [] }),
    })
    vi.stubGlobal('fetch', fetch)
    await mountInbox()
    const urls = fetch.mock.calls.map((c) => String(c[0]))
    expect(urls.filter((u) => u.startsWith('/api/agent-notices') || u.startsWith('/api/decisions') || u.startsWith('/api/agents'))).toEqual([])
  })

  it('com a carga de projetos falha, mostra o erro das conversas em vez de ficar em Carregando', async () => {
    // A cold load that failed: no projects, the store is marked loaded and holds the error.
    useProjectsStore(pinia).projects = []
    useSessionsStore(pinia).loaded = false
    useProjectsStore(pinia).loadError = 'Falha de rede'
    const { wrapper } = await mountInbox()
    expect(wrapper.find('[data-test="load-loading"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Criar o primeiro projeto')
    expect(wrapper.get('[data-test="load-error"]').text()).toContain('Falha de rede')
    expect(wrapper.find('[data-test="load-retry"]').exists()).toBe(true)
  })
})


describe('Caixa: itens dos bots que esperam você', () => {
  const asking = (uid: string, number: number, title: string, minutesAgo: number, extra = {}) =>
    makeBotItem({
      uid, number, title, status: 'needs_you',
      question: { eventId: 'e5', text: 'Posso publicar?', gist: 'Posso publicar?' },
      lastActivityAt: Date.now() - minutesAgo * 60_000,
      ...extra,
    })
  let needsYou: ReturnType<typeof makeBotItem>[]
  let fetch: ReturnType<typeof routeFetch>

  beforeEach(() => {
    needsYou = [asking('i1', 1, 'Publicar a versão', 5), asking('i2', 2, 'Revisar o orçamento', 90, { owner: { botId: 'b2', name: 'Caio' }, question: null })]
    useBotsStore(pinia).bots = [makeBot({ id: 'b1', name: 'Ana', project_id: 90 }), makeBot({ id: 'b2', name: 'Caio', mascot: 'A2', project_id: 91 })]
    useBotsStore(pinia).loaded = true
    useBotItemsStore(pinia).needsYouAll = needsYou
    useSessionsStore(pinia).setForProject(1, [])
    useSessionsStore(pinia).setForProject(2, [])
    fetch = routeFetch({
      'GET /api/projects/1/git': () => jsonResponse({ repos: [] }),
      'GET /api/projects/2/git': () => jsonResponse({ repos: [] }),
      'GET /api/bot-items/needs-you': () => jsonResponse(needsYou),
    })
    vi.stubGlobal('fetch', fetch)
  })

  async function mountAttached(path = '/inbox') {
    const router = createAppRouter(createMemoryHistory())
    await router.push(path)
    const wrapper = mount(InboxView, { attachTo: document.body, global: { plugins: [pinia, router] } })
    await flushPromises()
    return { wrapper, router }
  }
  type Mounted = Awaited<ReturnType<typeof mountAttached>>['wrapper']
  const itemRows = (w: Mounted) => w.findAll('[data-test="inbox-item-row"]')
  const itemTitles = (w: Mounted) => w.findAll('[data-test="inbox-item-title"]').map((t) => t.text())
  const listbox = (w: Mounted) => w.get('[role="listbox"]')
  const key = async (w: Mounted, k: string) => {
    await listbox(w).trigger('keydown', { key: k })
    await flushPromises()
  }
  const focusedRow = (w: Mounted) => (w.find('[data-focused="true"]').exists() ? w.get('[data-focused="true"]').attributes('id') : undefined)

  it('mostra uma linha por item Needs you nas abas Aguardando você e Todas, e em nenhuma outra', async () => {
    for (const aba of ['pede-voce', 'todas']) {
      const { wrapper } = await mountAttached(`/inbox?aba=${aba}`)
      expect(itemTitles(wrapper)).toEqual(['Publicar a versão', 'Revisar o orçamento'])
      wrapper.unmount()
    }
    for (const aba of ['nao-lidas', 'em-execucao', 'para-revisar', 'pode-fechar', 'depois']) {
      const { wrapper } = await mountAttached(`/inbox?aba=${aba}`)
      expect(itemRows(wrapper)).toHaveLength(0)
      wrapper.unmount()
    }
  })

  it('a linha tem o bot, o título, o contexto com a pergunta ou "Precisa de você" e a hora', async () => {
    const { wrapper } = await mountAttached()
    const [first, second] = itemRows(wrapper)
    expect(first!.get('[data-test="inbox-item-bot"]').text()).toBe('Ana')
    expect(first!.get('[data-test="inbox-item-context"]').text()).toBe('#1, Posso publicar?')
    expect(first!.get('[data-test="inbox-item-time"]').text()).toBe('há 5 min')
    expect(second!.get('[data-test="inbox-item-bot"]').text()).toBe('Caio')
    expect(second!.get('[data-test="inbox-item-context"]').text()).toBe('#2, Precisa de você')
    expect(first!.get('[data-test="inbox-item-open"]').attributes('aria-label')).toBe('Ana: item 1, Publicar a versão')
  })

  it('lê os itens que esperam você ao abrir', async () => {
    useBotItemsStore(pinia).needsYouAll = []
    const { wrapper } = await mountAttached()
    await vi.waitFor(() => expect(itemRows(wrapper)).toHaveLength(2))
    expect(fetch.mock.calls.some(([url]) => url === '/api/bot-items/needs-you')).toBe(true)
  })

  it('entram na ordem por hora das conversas, no grupo do dia', async () => {
    useSessionsStore(pinia).setForProject(1, [
      makeSession({ session_id: 'w1', title: 'Espera 1', display_state: 'waiting', pending_kind: 'question', last_activity_at: now - 60 * 60 }),
      makeSession({ session_id: 'w2', title: 'Espera 2', display_state: 'waiting', pending_kind: 'question', last_activity_at: now - 3 * 3600 }),
    ])
    const { wrapper } = await mountAttached()
    const order = wrapper.findAll('[data-test="row-link"], [data-test="inbox-item-title"]').map((r) => r.text())
    expect(order).toEqual(['Publicar a versão', 'Espera 1', 'Revisar o orçamento', 'Espera 2'])
  })

  it('um item velho cai no grupo "Antes"', async () => {
    needsYou = [asking('i3', 3, 'Antigo', 4 * 24 * 60)]
    useBotItemsStore(pinia).needsYouAll = needsYou
    const { wrapper } = await mountAttached()
    expect(wrapper.findAll('[data-test="date-group"]').map((g) => g.text())).toContain('Antes')
  })

  it('só itens, sem conversas, não mostra o aviso de vazio', async () => {
    useSessionsStore(pinia).setForProject(1, [])
    useSessionsStore(pinia).setForProject(2, [])
    const { wrapper } = await mountAttached()
    expect(wrapper.find('[data-test="empty"]').exists()).toBe(false)
    expect(itemRows(wrapper)).toHaveLength(2)
  })

  it('a busca e o filtro de projeto valem para os itens', async () => {
    const { wrapper } = await mountAttached('/inbox?aba=todas')
    await wrapper.find('[data-test="inbox-search"]').setValue('orçamento')
    expect(itemTitles(wrapper)).toEqual(['Revisar o orçamento'])
    await wrapper.find('[data-test="inbox-search"]').setValue('ana')
    expect(itemTitles(wrapper)).toEqual(['Publicar a versão'])
    await wrapper.find('[data-test="inbox-search"]').setValue('')
    await wrapper.find('[data-test="inbox-project"]').setValue('1')
    expect(itemRows(wrapper)).toHaveLength(0)
  })

  it('com os bots desligados não há linha de item nem leitura deles', async () => {
    const bots = useBotsStore(pinia)
    bots.settings = { ...bots.settings, enabled: false }
    useBotItemsStore(pinia).needsYouAll = []
    const { wrapper } = await mountAttached()
    expect(itemRows(wrapper)).toHaveLength(0)
    expect(fetch.mock.calls.some(([url]) => url === '/api/bot-items/needs-you')).toBe(false)
    // O que já estava lido também some.
    useBotItemsStore(pinia).needsYouAll = needsYou
    await flushPromises()
    expect(itemRows(wrapper)).toHaveLength(0)
  })

  it('j e k passam pelas linhas de item, junto das conversas', async () => {
    useSessionsStore(pinia).setForProject(1, [
      makeSession({ session_id: 'w1', title: 'Espera 1', display_state: 'waiting', pending_kind: 'question', last_activity_at: now - 60 * 60 }),
    ])
    const { wrapper } = await mountAttached()
    expect(focusedRow(wrapper)).toBeUndefined()
    await key(wrapper, 'j')
    expect(focusedRow(wrapper)).toBe('inbox-option-item-i1')
    expect(listbox(wrapper).attributes('aria-activedescendant')).toBe('inbox-option-item-i1')
    expect(wrapper.get('#inbox-option-item-i1').attributes('aria-selected')).toBe('true')
    await key(wrapper, 'j')
    expect(focusedRow(wrapper)).toBe('inbox-option-w1')
    await key(wrapper, 'j')
    expect(focusedRow(wrapper)).toBe('inbox-option-item-i2')
    await key(wrapper, 'k')
    expect(focusedRow(wrapper)).toBe('inbox-option-w1')
  })

  it('Enter na linha de item abre o painel com a página do item e "Abrir no bot"', async () => {
    const { wrapper, router } = await mountAttached()
    await key(wrapper, 'j')
    await key(wrapper, 'Enter')
    const panel = wrapper.get('[data-test="inbox-item-panel"]')
    expect(panel.attributes('aria-label')).toBe('Item 1 de Ana')
    expect(panel.get('[data-test="item-view"]').attributes('data-uid')).toBe('i1')
    expect(panel.get('[data-test="inbox-open-in-bot"]').attributes('href')).toBe('/bots/b1?item=i1')
    expect(router.currentRoute.value.name).toBe('inbox')
  })

  it('o clique também abre o painel, e o cursor passa para essa linha', async () => {
    const { wrapper } = await mountAttached()
    await wrapper.findAll('[data-test="inbox-item-open"]')[1]!.trigger('click')
    expect(wrapper.get('[data-test="inbox-item-panel"]').attributes('aria-label')).toBe('Item 2 de Caio')
    expect(focusedRow(wrapper)).toBe('inbox-option-item-i2')
  })

  it('a e d não fazem nada numa linha de item', async () => {
    const { wrapper } = await mountAttached()
    await key(wrapper, 'j')
    await key(wrapper, 'a')
    await key(wrapper, 'd')
    expect(fetch.mock.calls.filter(([, init]) => init?.method === 'POST')).toHaveLength(0)
    expect(wrapper.get('[data-test="inbox-announce"]').text()).toBe('')
    expect(focusedRow(wrapper)).toBe('inbox-option-item-i1')
  })

  it('na aba Todas o clique abre o painel, sem listbox', async () => {
    const { wrapper } = await mountAttached('/inbox?aba=todas')
    await wrapper.get('[data-test="inbox-item-open"]').trigger('click')
    expect(wrapper.find('[data-test="inbox-item-panel"]').exists()).toBe(true)
  })

  it('Esc fecha o painel e devolve o foco à linha', async () => {
    const { wrapper } = await mountAttached()
    await key(wrapper, 'j')
    await key(wrapper, 'Enter')
    expect(wrapper.find('[data-test="inbox-item-panel"]').exists()).toBe(true)
    await wrapper.get('[data-test="inbox-open-in-bot"]').trigger('keydown', { key: 'Escape' })
    await flushPromises()
    expect(wrapper.find('[data-test="inbox-item-panel"]').exists()).toBe(false)
    expect(document.activeElement).toBe(wrapper.get('#inbox-option-item-i1 [data-test="inbox-item-open"]').element)
  })

  it('o botão fechar e o voltar da página também devolvem o foco à linha', async () => {
    const { wrapper } = await mountAttached()
    await wrapper.findAll('[data-test="inbox-item-open"]')[1]!.trigger('click')
    await wrapper.get('[data-test="inbox-panel-close"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="inbox-item-panel"]').exists()).toBe(false)
    expect(document.activeElement).toBe(wrapper.get('#inbox-option-item-i2 [data-test="inbox-item-open"]').element)
    await wrapper.findAll('[data-test="inbox-item-open"]')[0]!.trigger('click')
    await wrapper.get('[data-test="item-back"]').trigger('click')
    await flushPromises()
    expect(document.activeElement).toBe(wrapper.get('#inbox-option-item-i1 [data-test="inbox-item-open"]').element)
  })

  it('com o painel aberto, j e k não mexem na lista', async () => {
    const { wrapper } = await mountAttached()
    await key(wrapper, 'j')
    await key(wrapper, 'Enter')
    document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'j', bubbles: true }))
    await flushPromises()
    expect(focusedRow(wrapper)).toBe('inbox-option-item-i1')
  })

  describe('Esc com o foco fora do painel', () => {
    const escape = async (target: Element = document.body) => {
      target.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
      await flushPromises()
    }
    const open = async (w: Mounted) => {
      await w.findAll('[data-test="inbox-item-open"]')[0]!.trigger('click')
      ;(document.activeElement as HTMLElement | null)?.blur()
    }

    it('fecha o painel e devolve o foco à linha', async () => {
      const { wrapper } = await mountAttached()
      await open(wrapper)
      await escape()
      expect(wrapper.find('[data-test="inbox-item-panel"]').exists()).toBe(false)
      expect(document.activeElement).toBe(wrapper.get('#inbox-option-item-i1 [data-test="inbox-item-open"]').element)
    })

    it('fecha também com o foco num campo da própria Inbox', async () => {
      const { wrapper } = await mountAttached()
      await open(wrapper)
      await escape(wrapper.get('[data-test="inbox-search"]').element)
      expect(wrapper.find('[data-test="inbox-item-panel"]').exists()).toBe(false)
    })

    it('não fecha com um menu aberto', async () => {
      const { wrapper } = await mountAttached()
      await open(wrapper)
      const menu = document.createElement('div')
      menu.setAttribute('role', 'menu')
      document.body.appendChild(menu)
      await escape()
      expect(wrapper.find('[data-test="inbox-item-panel"]').exists()).toBe(true)
      menu.remove()
      await escape()
      expect(wrapper.find('[data-test="inbox-item-panel"]').exists()).toBe(false)
    })

    it('não fecha com outro diálogo aberto, dentro ou fora do painel', async () => {
      const { wrapper } = await mountAttached()
      await open(wrapper)
      const outside = document.createElement('div')
      outside.setAttribute('role', 'dialog')
      document.body.appendChild(outside)
      await escape()
      expect(wrapper.find('[data-test="inbox-item-panel"]').exists()).toBe(true)
      outside.remove()
      const inside = document.createElement('div')
      inside.setAttribute('role', 'alertdialog')
      wrapper.get('[data-test="inbox-item-panel"]').element.appendChild(inside)
      await escape()
      expect(wrapper.find('[data-test="inbox-item-panel"]').exists()).toBe(true)
    })

    it('um Esc já tratado, com modificador ou sem painel aberto não faz nada', async () => {
      const { wrapper } = await mountAttached()
      await escape()
      expect(wrapper.find('[data-test="inbox-item-panel"]').exists()).toBe(false)
      await open(wrapper)
      document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', shiftKey: true, bubbles: true }))
      const handled = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })
      handled.preventDefault()
      document.body.dispatchEvent(handled)
      await flushPromises()
      expect(wrapper.find('[data-test="inbox-item-panel"]').exists()).toBe(true)
    })
  })

  it('o item respondido sai da lista na próxima leitura e o painel continua aberto', async () => {
    const { wrapper } = await mountAttached()
    await wrapper.findAll('[data-test="inbox-item-open"]')[0]!.trigger('click')
    useBotItemsStore(pinia).needsYouAll = [needsYou[1]!]
    await flushPromises()
    expect(itemTitles(wrapper)).toEqual(['Revisar o orçamento'])
    expect(wrapper.get('[data-test="inbox-item-panel"]').get('[data-test="item-view"]').attributes('data-uid')).toBe('i1')
    // Ao fechar, o foco não fica perdido: vai para a lista.
    await wrapper.get('[data-test="inbox-panel-close"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="inbox-item-panel"]').exists()).toBe(false)
    expect(document.activeElement).toBe(listbox(wrapper).element)
  })

  it('desligar os bots com o painel aberto fecha o painel', async () => {
    const { wrapper } = await mountAttached()
    await wrapper.findAll('[data-test="inbox-item-open"]')[0]!.trigger('click')
    const bots = useBotsStore(pinia)
    bots.settings = { ...bots.settings, enabled: false }
    await flushPromises()
    expect(wrapper.find('[data-test="inbox-item-panel"]').exists()).toBe(false)
  })
})
