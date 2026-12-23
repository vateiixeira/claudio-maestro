import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import ProjectConversations from '../ProjectConversations.vue'
import { createAppRouter } from '../../../router'
import { useSessionsStore } from '../../../stores/sessions'
import { useGroupsStore } from '../../../stores/groups'
import { useProjectsStore } from '../../../stores/projects'
import { useNoticeStore } from '../../../stores/notice'
import { useNewConversationStore } from '../../../stores/newConversation'
import { makeGroup, makeProject, makeSession, jsonResponse, routeFetch } from '../../../test/factories'

enableAutoUnmount(afterEach)
beforeEach(() => {
  setActivePinia(createPinia())
  useProjectsStore().projects = [makeProject(), makeProject({ id: 2, name: 'API externa' })]
  useGroupsStore().loaded = true
  useGroupsStore().groups = [makeGroup({ id: 10 }), makeGroup({ id: 20, project_id: 2, name: 'Integração' })]
  useSessionsStore().setForProject(1, [
    makeSession({ session_id: 'need', title: 'Revisar cadastro', unread: true, group_id: 10, last_activity_at: 50 }),
    makeSession({ session_id: 'run', title: 'Ajustar agenda', display_state: 'running', state: 'running', group_id: 20, last_activity_at: 40 }),
    makeSession({ session_id: 'recent', title: 'Página de vendas', digest_short: 'Conferir preços do catálogo', last_activity_at: 30 }),
    makeSession({ session_id: 'done', title: 'Tarefa finalizada', display_state: 'finished', finished: true, last_activity_at: 20 }),
    makeSession({ session_id: 'discard', title: 'Descartada', mark: 'discarded' }),
  ])
  useSessionsStore().setForProject(2, [
    makeSession({ session_id: 'foreign', project_id: 2, title: 'Contrato externo', group_id: 20, last_activity_at: 35 }),
    makeSession({ session_id: 'other', project_id: 2, title: 'Não relacionada' }),
  ])
})
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks() })
const show = (extra: Record<string, unknown> = {}, router = createAppRouter(createMemoryHistory())) => mount(ProjectConversations, {
  props: { projectId: 1, available: true, ...extra },
  attachTo: document.body,
  global: { plugins: [router] },
})
async function at(address: string) {
  const router = createAppRouter(createMemoryHistory())
  await router.push(address)
  return router
}
const titles = (w: ReturnType<typeof show>) => w.findAll('[data-test="row-link"]').map(row => row.text())

describe('conversas do projeto', () => {
  it('worker em repouso não entra em "Espera você", em "Já responderam" nem em "Em execução"', () => {
    useSessionsStore().setForProject(1, [
      makeSession({ session_id: 'wr', title: 'Worker parado', orchestration_role: 'worker', display_state: 'waiting', state: 'idle', unread: false, last_activity_at: 60 }),
    ])
    const w = show()
    const sections = w.findAll('[data-test="conversation-section"]')
    expect(sections.map(el => el.attributes('data-section'))).toEqual(['recent'])
  })

  it('mostra uma lista única por prioridade, incluindo membros dos grupos visíveis', () => {
    const w = show()
    expect(titles(w)).toEqual(['Revisar cadastro', 'Ajustar agenda', 'Contrato externo', 'Página de vendas'])
    expect(w.findAll('[data-test="conversation-section-title"]').map(el => el.text())).toEqual(['Espera você', 'Em execução', 'Já responderam'])
    expect(w.findAll('[data-test="conversation-section"]').map(el => el.attributes('data-section'))).toEqual(['waiting', 'running', 'answered'])
    expect(w.findAll('[data-test="row-details"] [data-test="project-tag"]').map(el => el.text())).toEqual(['API externa'])
  })

  it('agrupa em Espera você, Em execução, Já responderam e Recentes, com ícone e contagem', async () => {
    const w = show()
    await w.get('[data-test="filter-all"]').trigger('click')
    const sections = w.findAll('[data-test="conversation-section"]')
    expect(sections.map(el => el.attributes('data-section'))).toEqual(['waiting', 'running', 'answered', 'recent'])
    expect(sections.map(el => el.get('[data-test="conversation-section-title"]').text())).toEqual(['Espera você', 'Em execução', 'Já responderam', 'Recentes'])
    expect(sections.map(el => el.get('[data-test="conversation-section-count"]').text())).toEqual(['1', '1', '2', '1'])
    expect(sections.map(el => el.get('[data-test="conversation-section-title"] [data-shape]').attributes('data-shape'))).toEqual(['fermata', 'pendulum', 'rest', 'check'])
    expect(sections[0]!.findAll('[data-test="row-link"]').map(row => row.text())).toEqual(['Revisar cadastro'])
    expect(sections[2]!.findAll('[data-test="row-link"]').map(row => row.text())).toEqual(['Contrato externo', 'Página de vendas'])
    expect(sections[2]!.findAll('[data-test="conversation-row"]').every(row => row.find('[data-test="row-project"]').exists() === false)).toBe(true)
  })

  it('os filtros de estado são FilterChip e o Em aberto leva a contagem', async () => {
    const w = show()
    const open = w.get('[data-test="filter-open"]')
    expect(open.attributes('aria-pressed')).toBe('true')
    expect(open.get('[data-test="filter-chip-count"]').text()).toBe('4')
    expect(w.get('[data-test="filter-finished"]').attributes('aria-pressed')).toBe('false')
    expect(w.get('[data-test="filter-all"]').find('[data-test="filter-chip-count"]').exists()).toBe(false)
    await w.get('[data-test="filter-finished"]').trigger('click')
    expect(w.get('[data-test="filter-finished"]').attributes('aria-pressed')).toBe('true')
    expect(open.attributes('aria-pressed')).toBe('false')
  })

  it('a busca fica na linha dos chips, dentro do painel de conversas', () => {
    const w = show()
    const search = w.get('[data-test="conversation-search"]')
    expect(search.element.closest('[data-test="project-conversations"]')).not.toBeNull()
    expect(search.element.closest('[data-test="conversation-filters"]')).not.toBeNull()
    expect(w.get('[data-test="filter-open"]').element.closest('[data-test="conversation-filters"]')).toBe(search.element.closest('[data-test="conversation-filters"]'))
  })

  it('busca por título e resumo, ignorando maiúsculas e acentos', async () => {
    const w = show()
    await w.get('[data-test="conversation-search"]').setValue('PREÇOS')
    expect(titles(w)).toEqual(['Página de vendas'])
    await w.get('[data-test="conversation-search"]').setValue('revisar')
    expect(titles(w)).toEqual(['Revisar cadastro'])
  })

  it('filtra agrupador inclusive membros de outro projeto, sem grupo e estados', async () => {
    const w = show()
    await w.get('[data-test="conversation-group-filter"]').setValue('20')
    expect(titles(w)).toEqual(['Ajustar agenda', 'Contrato externo'])
    await w.get('[data-test="conversation-group-filter"]').setValue('none')
    expect(titles(w)).toEqual(['Página de vendas'])
    await w.get('[data-test="filter-finished"]').trigger('click')
    expect(titles(w)).toEqual(['Tarefa finalizada'])
    await w.get('[data-test="filter-all"]').trigger('click')
    expect(titles(w)).toEqual(['Página de vendas', 'Tarefa finalizada'])
  })

  it('preserva destino e destaque da conversa aberta', () => {
    const w = show({ activeId: 'need', rowTarget: (id: string) => `/projects/1?sessao=${id}` })
    const row = w.findAll('[data-test="conversation-row"]').find(item => item.text().includes('Revisar cadastro'))!
    expect(row.attributes('data-active')).toBe('true')
    expect(row.get('[data-test="row-link"]').attributes('href')).toBe('/projects/1?sessao=need')
  })

  it('abre nova conversa no agrupador selecionado e respeita pasta indisponível', async () => {
    const w = show()
    await w.get('[data-test="conversation-group-filter"]').setValue('20')
    await w.get('[data-test="group-new-session"]').trigger('click')
    expect(useNewConversationStore().presetProjectId).toBe(1)
    expect(useNewConversationStore().presetGroupId).toBe(20)
    await w.setProps({ available: false })
    expect(w.get('[data-test="group-new-session"]').attributes('disabled')).toBeDefined()
  })

  it('cria e renomeia agrupador inline, com envio único enquanto ocupado', async () => {
    const groups = useGroupsStore()
    let resolve!: (group: ReturnType<typeof makeGroup>) => void
    const create = vi.spyOn(groups, 'create').mockImplementation(() => new Promise(done => { resolve = done }))
    const w = show()
    await w.get('[data-test="group-new"]').trigger('click')
    await w.get('[data-test="group-name-input"]').setValue('Novo trabalho')
    await w.get('[data-test="group-name-form"]').trigger('submit')
    await w.get('[data-test="group-name-form"]').trigger('submit')
    expect(create).toHaveBeenCalledTimes(1)
    expect(create).toHaveBeenCalledWith(1, 'Novo trabalho')
    const created = makeGroup({ id: 30, name: 'Novo trabalho' })
    groups.groups.push(created)
    resolve(created)
    await flushPromises()
    expect((w.get('[data-test="conversation-group-filter"]').element as HTMLSelectElement).value).toBe('30')
    vi.spyOn(groups, 'rename').mockResolvedValue(created)
    await w.get('[data-test="group-rename"]').trigger('click')
    await w.get('[data-test="group-name-input"]').setValue('Nome melhor')
    await w.get('[data-test="group-name-form"]').trigger('submit')
    expect(groups.rename).toHaveBeenCalledWith(30, 'Nome melhor')
  })

  it('remover agrupador é na hora, com desfazer que recria e devolve as conversas', async () => {
    const groups = useGroupsStore()
    const sessions = useSessionsStore()
    vi.stubGlobal('fetch', routeFetch({ 'DELETE /api/groups/20': () => new Response(null, { status: 204 }) }))
    const w = show()
    await w.get('[data-test="conversation-group-filter"]').setValue('20')
    await w.get('[data-test="group-remove"]').trigger('click')
    await flushPromises()
    expect(groups.byId(20)).toBeUndefined()
    expect(sessions.all).toHaveLength(7)
    expect((w.get('[data-test="conversation-group-filter"]').element as HTMLSelectElement).value).toBe('all')
    expect(document.activeElement).toBe(w.get('[data-test="conversation-group-filter"]').element)
    const notice = useNoticeStore()
    expect(notice.message).toBe('Agrupador Integração removido. As 2 conversas dele continuam, soltas.')
    const create = vi.spyOn(groups, 'create').mockResolvedValue(makeGroup({ id: 21, project_id: 2, name: 'Integração' }))
    const setGroup = vi.spyOn(sessions, 'setGroup').mockResolvedValue()
    notice.runAction()
    await flushPromises()
    expect(create).toHaveBeenCalledWith(2, 'Integração')
    expect(setGroup.mock.calls.map(([id, group]) => [id, group]).sort()).toEqual([['foreign', 21], ['run', 21]])
  })

  it('erro ao remover aparece aqui e o agrupador continua escolhido', async () => {
    vi.stubGlobal('fetch', routeFetch({ 'DELETE /api/groups/20': () => jsonResponse({ detail: 'Sem conexão.' }, 500) }))
    const w = show()
    await w.get('[data-test="conversation-group-filter"]').setValue('20')
    await w.get('[data-test="group-remove"]').trigger('click')
    await flushPromises()
    expect(w.get('[role="alert"]').text()).toContain('Sem conexão.')
    expect((w.get('[data-test="conversation-group-filter"]').element as HTMLSelectElement).value).toBe('20')
    expect(useNoticeStore().message).toBeNull()
  })

  it('os filtros vêm do endereço, voltam para ele e "Limpar filtros" os tira', async () => {
    const router = await at('/projects/1?visao=conversas&busca=revisar&agrupador=10&estado=todas')
    const w = show({}, router)
    expect((w.get('[data-test="conversation-search"]').element as HTMLInputElement).value).toBe('revisar')
    expect((w.get('[data-test="conversation-group-filter"]').element as HTMLSelectElement).value).toBe('10')
    expect(w.get('[data-test="filter-all"]').attributes('aria-pressed')).toBe('true')
    expect(titles(w)).toEqual(['Revisar cadastro'])
    await w.get('[data-test="filter-finished"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ visao: 'conversas', busca: 'revisar', agrupador: '10', estado: 'finalizadas' })
    await w.get('[data-test="conversations-clear"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ visao: 'conversas', estado: 'finalizadas' })
    expect(titles(w)).toEqual(['Tarefa finalizada'])
  })

  it('agrupador do endereço que não existe mais sai do filtro só depois de a lista chegar', async () => {
    useGroupsStore().loaded = false
    const router = await at('/projects/1?agrupador=77')
    show({}, router)
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ agrupador: '77' })
    useGroupsStore().loaded = true
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({})
  })

  it('trocar projeto durante criação descarta erro tardio e limpa filtros', async () => {
    let reject!: (error: Error) => void
    vi.spyOn(useGroupsStore(), 'create').mockImplementation(() => new Promise((_done, fail) => { reject = fail }))
    const router = await at('/projects/1')
    const w = show({}, router)
    await w.get('[data-test="conversation-search"]').setValue('cadastro')
    await flushPromises()
    await w.get('[data-test="group-new"]').trigger('click')
    await w.get('[data-test="group-name-input"]').setValue('Grupo antigo')
    await w.get('[data-test="group-name-form"]').trigger('submit')
    await router.push('/projects/2')
    await w.setProps({ projectId: 2 })
    reject(new Error('Erro antigo'))
    await flushPromises()
    expect(w.text()).not.toContain('Erro antigo')
    expect(w.emitted('error')).toBeUndefined()
    expect((w.get('[data-test="conversation-search"]').element as HTMLInputElement).value).toBe('')
  })

  it('sucesso de criação anterior não seleciona grupo na nova página', async () => {
    let finish!: (group: ReturnType<typeof makeGroup>) => void
    vi.spyOn(useGroupsStore(), 'create').mockImplementation(() => new Promise(done => { finish = done }))
    const w = show()
    await w.get('[data-test="group-new"]').trigger('click')
    await w.get('[data-test="group-name-input"]').setValue('Grupo anterior')
    await w.get('[data-test="group-name-form"]').trigger('submit')
    await w.setProps({ projectId: 2 })
    finish(makeGroup({ id: 80, name: 'Grupo anterior' }))
    await flushPromises()
    expect((w.get('[data-test="conversation-group-filter"]').element as HTMLSelectElement).value).toBe('all')
    expect(w.find('[data-test="group-name-form"]').exists()).toBe(false)
  })

  it('grupo removido externamente volta ao filtro Todos e grupo desconhecido fica solto', async () => {
    const w = show()
    await w.get('[data-test="conversation-group-filter"]').setValue('20')
    useGroupsStore().groups = useGroupsStore().groups.filter(group => group.id !== 20)
    await flushPromises()
    expect((w.get('[data-test="conversation-group-filter"]').element as HTMLSelectElement).value).toBe('all')
    await w.get('[data-test="conversation-group-filter"]').setValue('none')
    expect(titles(w)).toEqual(['Ajustar agenda', 'Página de vendas'])
  })

  it('grupo vazio continua disponível e formulário sem nome não envia', async () => {
    useGroupsStore().groups.push(makeGroup({ id: 90, name: 'Ainda vazio' }))
    const create = vi.spyOn(useGroupsStore(), 'create')
    const w = show()
    expect(w.get('[data-test="conversation-group-filter"]').text()).toContain('Ainda vazio')
    await w.get('[data-test="group-new"]').trigger('click')
    await w.get('[data-test="group-name-form"]').trigger('submit')
    expect(create).not.toHaveBeenCalled()
    expect(w.get('[data-test="group-save"]').attributes('disabled')).toBeDefined()
  })

  it('cancelar edição devolve foco ao acionador; salvar foca o seletor', async () => {
    const w = show()
    await w.get('[data-test="group-new"]').trigger('click')
    await w.get('[data-test="group-name-form"]').trigger('keydown', { key: 'Escape' })
    expect(document.activeElement).toBe(w.get('[data-test="group-new"]').element)
    await w.get('[data-test="conversation-group-filter"]').setValue('20')
    await w.get('[data-test="group-rename"]').trigger('click')
    await w.get('[data-test="group-name-form"]').trigger('keydown', { key: 'Escape' })
    expect(document.activeElement).toBe(w.get('[data-test="group-rename"]').element)
    vi.spyOn(useGroupsStore(), 'rename').mockResolvedValue(makeGroup({ id: 20, project_id: 2 }))
    await w.get('[data-test="group-rename"]').trigger('click')
    await w.get('[data-test="group-name-form"]').trigger('submit')
    await flushPromises()
    expect(document.activeElement).toBe(w.get('[data-test="conversation-group-filter"]').element)
  })

  it('mostra erro de gestão e permite tentar novamente', async () => {
    vi.stubGlobal('fetch', routeFetch({ 'POST /api/projects/1/groups': () => jsonResponse({ detail: 'Nome inválido.' }, 400) }))
    const w = show()
    await w.get('[data-test="group-new"]').trigger('click')
    await w.get('[data-test="group-name-input"]').setValue('Duplicado')
    await w.get('[data-test="group-name-form"]').trigger('submit')
    await flushPromises()
    expect(w.get('[role="alert"]').text()).toContain('Nome inválido.')
    expect(w.emitted('error')).toBeUndefined()
    expect(w.get('[data-test="group-save"]').attributes('disabled')).toBeUndefined()
  })

  it('distingue carregamento, erro e busca vazia sem fazer outra carga', async () => {
    const fetchMock = routeFetch({})
    vi.stubGlobal('fetch', fetchMock)
    useSessionsStore().setForProject(1, [])
    useGroupsStore().groups = []
    const w = show({ loading: true })
    expect(w.get('[data-test="conversations-loading"]').text()).toContain('Carregando')
    await w.setProps({ loading: false, loadError: 'Falha nas conversas.' })
    await w.get('[data-test="conversations-retry"]').trigger('click')
    expect(w.emitted('retry')).toHaveLength(1)
    await w.setProps({ loadError: null })
    expect(w.get('[data-test="conversations-empty"]').text()).toContain('Nenhuma conversa em aberto')
    expect(fetchMock).not.toHaveBeenCalled()
  })
})
