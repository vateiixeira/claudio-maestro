import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import { nextTick, ref } from 'vue'
import type { ConnectionStatus } from '../../../types/events'

const socketStatus = vi.hoisted(() => ({ current: null as unknown as { value: ConnectionStatus } }))
vi.mock('../../../api/socket', () => ({
  useEventSocket: () => ({ status: socketStatus.current }),
}))

import AppSidebar from '../AppSidebar.vue'
import { createAppRouter } from '../../../router'
import { useBotsStore } from '../../../stores/bots'
import { useGitStore } from '../../../stores/git'
import { useGroupsStore } from '../../../stores/groups'
import { useNewBotStore } from '../../../stores/newBot'
import { useNewConversationStore } from '../../../stores/newConversation'
import { useProjectsStore } from '../../../stores/projects'
import { useSessionsStore } from '../../../stores/sessions'
import { useClaudeCliStore } from '../../../stores/claudeCli'
import { useUpdatesStore } from '../../../stores/updates'
import { useUsageStore } from '../../../stores/usage'
import { setCollapsed, setSectionCollapsed, setSectionOpened } from '../../../sidebarCollapse'
import { sidebarFilter } from '../../../sidebarFilter'
import { sidebarWidth } from '../../../sidebarWidthPref'
import { makeBot, makeBotOverview, makeGitRepo, makeGroup, makeProject, makeSession } from '../../../test/factories'

enableAutoUnmount(afterEach)
let pinia: Pinia
beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  localStorage.removeItem('maestro:sidebar-width')
  setSectionOpened('others', false)
  setSectionCollapsed('review', false)
  setSectionOpened('later', false)
  sidebarWidth.value = 288
  sidebarFilter.value = null
  socketStatus.current = ref<ConnectionStatus>('connected')
})

// jsdom has no PointerEvent, so trigger() cannot set clientX: dispatch a MouseEvent with the pointer event name.
async function pointer(handle: { element: Element }, type: string, clientX: number) {
  handle.element.dispatchEvent(new MouseEvent(type, { clientX, bubbles: true, cancelable: true }))
  await nextTick()
}

function mountSidebar() {
  const router = createAppRouter(createMemoryHistory())
  return mount(AppSidebar, { global: { plugins: [pinia, router] } })
}

describe('menu lateral', () => {
  it('separa o menu da conversa com a borda forte à direita', () => {
    const classes = mountSidebar().get('nav[aria-label="Navegação"]').classes()
    expect(classes).toContain('border-r')
    expect(classes).toContain('border-line-strong')
    expect(classes).not.toContain('border-line')
  })

  it('tem as entradas fixas', () => {
    const wrapper = mountSidebar()
    expect(wrapper.find('[data-test="nav-projects"]').attributes('href')).toBe('/projects')
    expect(wrapper.find('[data-test="nav-projects"]').element.closest('details')).toBeNull()
    expect(wrapper.find('[data-test="nav-dashboard"]').attributes('href')).toBe('/dashboard')
    expect(wrapper.find('[data-test="nav-dashboard"]').text()).toBe('Painel')
    expect(wrapper.find('[data-test="nav-inbox"]').attributes('href')).toBe('/inbox')
    expect(wrapper.find('[data-test="nav-conversations"]').attributes('href')).toBe('/sessions')
    expect(wrapper.find('[data-test="nav-deliveries"]').attributes('href')).toBe('/entregas')
    expect(wrapper.find('[data-test="nav-automations"]').attributes('href')).toBe('/automacoes')
    expect(wrapper.find('[data-test="nav-automations"]').text()).toBe('Automações')
    expect(wrapper.find('[data-test="preferences"]').attributes('href')).toBe('/preferencias')
    expect(wrapper.find('[data-test="new-project"]').attributes('href')).toBe('/projects/new')
  })

  it('a entrada Automações leva a /automacoes e acende nas páginas das automações', async () => {
    const router = createAppRouter(createMemoryHistory())
    const wrapper = mount(AppSidebar, { global: { plugins: [pinia, router] } })
    const entry = () => wrapper.get('[data-test="nav-automations"]')
    expect(entry().attributes('aria-current')).toBeUndefined()
    await entry().trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/automacoes')
    expect(entry().attributes('aria-current')).toBe('page')
    await router.push('/automacoes/a1/runs')
    expect(entry().attributes('aria-current')).toBe('page')
    await router.push('/entregas')
    expect(entry().attributes('aria-current')).toBeUndefined()
  })

  it('leva as páginas fixas para o trilho, ao lado da lista', () => {
    const wrapper = mountSidebar()
    const rail = wrapper.get('[data-test="navigation-rail"]')
    for (const id of ['nav-start', 'nav-projects', 'preferences']) {
      expect(rail.get(`[data-test="${id}"]`).attributes('title')).toBeTruthy()
    }
    expect(rail.find('[data-test="project-session"]').exists()).toBe(false)
  })

  it('Automações fica no trilho, fora de Mais ferramentas, com o nome na dica', () => {
    const wrapper = mountSidebar()
    const entry = wrapper.get('[data-test="navigation-rail"]').get('[data-test="nav-automations"]')
    expect(entry.element.closest('details')).toBeNull()
    expect(entry.attributes('title')).toBe('Automações')
    expect(entry.attributes('aria-label')).toBe('Automações')
  })

  it('Bots no trilho abre o primeiro bot e acende na página de um bot', async () => {
    const bots = useBotsStore(pinia)
    bots.loaded = true
    bots.settings = { ...bots.settings, enabled: true }
    bots.bots = [makeBot({ id: 'b1', name: 'Ada' }), makeBot({ id: 'b2', name: 'Bia' })]
    const router = createAppRouter(createMemoryHistory())
    const wrapper = mount(AppSidebar, { global: { plugins: [pinia, router] } })
    await flushPromises()
    const entry = () => wrapper.get('[data-test="navigation-rail"]').get('[data-test="nav-bots"]')
    expect(entry().attributes('title')).toBe('Bots')
    expect(entry().attributes('href')).toBe('/bots/b1')
    expect(entry().attributes('aria-current')).toBeUndefined()
    await router.push('/bots/b2')
    expect(entry().attributes('aria-current')).toBe('page')
  })

  it('Bots no trilho, sem nenhum bot, abre o diálogo Novo bot', async () => {
    const bots = useBotsStore(pinia)
    bots.loaded = true
    bots.settings = { ...bots.settings, enabled: true }
    bots.bots = []
    const wrapper = mountSidebar()
    await flushPromises()
    await wrapper.get('[data-test="navigation-rail"]').get('[data-test="nav-bots"]').trigger('click')
    expect(useNewBotStore(pinia).isOpen).toBe(true)
  })

  it('com os bots desligados, o trilho não mostra Bots', async () => {
    const bots = useBotsStore(pinia)
    bots.loaded = true
    bots.settings = { ...bots.settings, enabled: false }
    bots.bots = [makeBot({ id: 'b1' })]
    const wrapper = mountSidebar()
    await flushPromises()
    expect(wrapper.find('[data-test="nav-bots"]').exists()).toBe(false)
  })

  it('o menu não tem links para Agentes nem para Tarefas', () => {
    const wrapper = mountSidebar()
    const links = wrapper.findAll('[data-test^="nav-"]').map((l) => l.attributes('data-test'))
    expect(links.slice(links.indexOf('nav-start'), links.indexOf('nav-start') + 2)).toEqual(['nav-start', 'nav-projects'])
    for (const id of ['nav-agents', 'nav-tasks', 'nav-cto']) expect(wrapper.find(`[data-test="${id}"]`).exists(), id).toBe(false)
    expect(wrapper.find('[href="/agentes"]').exists()).toBe(false)
    expect(wrapper.find('[href="/tarefas"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="agents-count"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="sidebar-agents-toggle"]').exists()).toBe(false)
    for (const id of ['nav-inbox', 'nav-dashboard', 'nav-conversations', 'nav-deliveries']) {
      expect(wrapper.get(`[data-test="${id}"]`).element.closest('details'), id).not.toBeNull()
    }
    expect(wrapper.get('[data-test="nav-automations"]').element.closest('details')).toBeNull()
  })


  it('conta na Inbox as conversas que aguardam você', () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1 })]
    useSessionsStore(pinia).setForProject(1, [
      makeSession({ session_id: 'a', display_state: 'waiting', unread: true }),
      makeSession({ session_id: 'b', display_state: 'waiting', pending_kind: 'question' }),
      makeSession({ session_id: 'c', display_state: 'running' }),
      makeSession({ session_id: 'd', display_state: 'waiting', unread: false }),
    ])
    const wrapper = mountSidebar()
    expect(wrapper.find('[data-test="inbox-count"]').text()).toBe('2')
    expect(wrapper.find('[data-test="nav-inbox"] .sr-only').text()).toContain('aguardando você')
  })

  it('soma na Inbox os itens Needs you de todos os bots às conversas que aguardam você', () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1 })]
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 'a', display_state: 'waiting', unread: true })])
    useBotsStore(pinia).overview = {
      b1: makeBotOverview({ botId: 'b1', needsYou: 2 }),
      b2: makeBotOverview({ botId: 'b2', needsYou: 3 }),
      b3: makeBotOverview({ botId: 'b3', needsYou: 0 }),
    }
    const wrapper = mountSidebar()
    expect(wrapper.find('[data-test="inbox-count"]').text()).toBe('6')
    expect(wrapper.get('[data-test="nav-inbox"]').attributes('href')).toBe('/inbox?aba=pede-voce')
  })

  it('só itens Needs you também acendem o selo da Inbox', () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1 })]
    useBotsStore(pinia).overview = { b1: makeBotOverview({ botId: 'b1', needsYou: 1 }) }
    expect(mountSidebar().find('[data-test="inbox-count"]').text()).toBe('1')
  })

  it('com os bots desligados os itens não contam', () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1 })]
    const bots = useBotsStore(pinia)
    bots.overview = { b1: makeBotOverview({ botId: 'b1', needsYou: 4 }) }
    bots.settings = { ...bots.settings, enabled: false }
    expect(mountSidebar().find('[data-test="inbox-count"]').exists()).toBe(false)
  })

  it('com o selo de aguardando você, a Inbox abre direto nessa aba; sem selo, abre sem aba', async () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1 })]
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 'a', display_state: 'running' })])
    const wrapper = mountSidebar()
    expect(wrapper.get('[data-test="nav-inbox"]').attributes('href')).toBe('/inbox')
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 'b', display_state: 'waiting', pending_kind: 'question' })])
    await nextTick()
    expect(wrapper.find('[data-test="inbox-count"]').exists()).toBe(true)
    expect(wrapper.get('[data-test="nav-inbox"]').attributes('href')).toBe('/inbox?aba=pede-voce')
  })

  it('não conta na Inbox nem no projeto a espera comum, sem novidade', () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1 })]
    useSessionsStore(pinia).setForProject(1, [
      makeSession({ session_id: 'a', display_state: 'waiting', unread: false }),
      makeSession({ session_id: 'b', display_state: 'waiting', unread: false }),
    ])
    const wrapper = mountSidebar()
    expect(wrapper.find('[data-test="inbox-count"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="project-waiting"]').exists()).toBe(false)
  })

  it('não conta na Inbox nem no projeto a conversa marcada, mesmo não lida', () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1 })]
    useSessionsStore(pinia).setForProject(1, [
      makeSession({ session_id: 'a', display_state: 'waiting', unread: true, mark: 'on_hold' }),
      makeSession({ session_id: 'b', display_state: 'waiting', unread: true, mark: 'review' }),
    ])
    const wrapper = mountSidebar()
    expect(wrapper.find('[data-test="inbox-count"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="project-waiting"]').exists()).toBe(false)
  })

  it('conta a conversa marcada que tem pedido real do Claude', () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1 })]
    useSessionsStore(pinia).setForProject(1, [
      makeSession({ session_id: 'a', display_state: 'waiting', mark: 'blocked', pending_kind: 'question' }),
    ])
    const wrapper = mountSidebar()
    expect(wrapper.find('[data-test="inbox-count"]').text()).toBe('1')
    expect(wrapper.find('[data-test="project-waiting"]').text()).toContain('1')
  })

  it('lista projetos com cor, branch e aguardando', () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1, name: 'loja-online', color: '#B28CFF' })]
    useGitStore(pinia).set(1, [makeGitRepo({ branch: 'develop' })])
    useSessionsStore(pinia).setForProject(1, [makeSession({ display_state: 'waiting', unread: true })])

    const project = mountSidebar().find('[data-test="project"]')
    expect(project.attributes('href')).toBe('/projects/1')
    expect(project.find('[data-test="project-name"]').text()).toBe('loja-online')
    expect(project.find('[data-test="project-branch"]').text()).toContain('develop')
    expect(project.find('[data-test="project-waiting"]').text()).toContain('1')
    expect(project.find('[data-test="project-waiting"] .sr-only').text()).toContain('aguardando você')
  })

  it('o projeto embutido "Sem projeto" não mostra branch nem commits atrás', () => {
    useProjectsStore(pinia).projects = [
      makeProject({ id: 1, name: 'loja-online' }),
      makeProject({ id: 2, name: 'Sem projeto', kind: 'scratch' }),
    ]
    useSessionsStore(pinia).setForProject(2, [makeSession({ session_id: 'a', project_id: 2 })])
    const row = mountSidebar().findAll('[data-test="project"]').find((p) => p.text().includes('Sem projeto'))!
    expect(row.exists()).toBe(true)
    expect(row.find('[data-test="project-branch"]').exists()).toBe(false)
    expect(row.find('[data-test="project-behind"]').exists()).toBe(false)
  })

  it('o nome usa a largura disponível mesmo com branch', () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1, name: 'sem-git' }), makeProject({ id: 2, name: 'com-git' })]
    useGitStore(pinia).set(1, [])
    useGitStore(pinia).set(2, [makeGitRepo({ branch: 'develop' })])
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 'a', project_id: 1 })])
    useSessionsStore(pinia).setForProject(2, [makeSession({ session_id: 'b', project_id: 2 })])
    const [plain, withBranch] = mountSidebar().findAll('[data-test="project"]')
    const plainName = plain!.find('[data-test="project-name"]')
    expect(plain!.find('[data-test="project-branch"]').exists()).toBe(false)
    expect(plainName.classes()).toContain('truncate')
    expect(plainName.classes()).not.toContain('max-w-[60%]')
    expect(plainName.classes()).not.toContain('shrink-0')
    const branchName = withBranch!.find('[data-test="project-name"]')
    expect(withBranch!.find('[data-test="project-branch"]').exists()).toBe(true)
    expect(branchName.classes()).not.toContain('max-w-[60%]')
    expect(branchName.attributes('title')).toBe('com-git')
  })

  it('não repete as conversas numa lista Abertas: cada uma aparece uma vez, sob o projeto', () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1 })]
    useSessionsStore(pinia).setForProject(1, [
      makeSession({ session_id: 'a', project_id: 1, display_state: 'running' }),
      makeSession({ session_id: 'b', project_id: 1 }),
    ])
    const w = mountSidebar()
    expect(w.find('[data-test="sidebar-open"]').exists()).toBe(false)
    expect(w.find('[data-test="open"]').exists()).toBe(false)
    expect(w.text()).not.toContain('Abertas')
    expect(w.findAll('a[href="/sessions/a"]')).toHaveLength(1)
    expect(w.findAll('a[href="/sessions/b"]')).toHaveLength(1)
    expect(w.findAll('[data-test="project-session"]').map((r) => r.attributes('href'))).toEqual(['/sessions/a', '/sessions/b'])
  })

  it('a barra lateral começa com 288px', () => {
    expect(mountSidebar().find('nav').attributes('style')).toContain('width: 288px')
  })

  it('usa a largura salva', () => {
    sidebarWidth.value = 360
    expect(mountSidebar().find('nav').attributes('style')).toContain('width: 360px')
  })

  it('alça na borda direita redimensiona por arrasto e salva ao soltar', async () => {
    const w = mountSidebar()
    const handle = w.find('[data-test="sidebar-resize"]')
    expect(handle.attributes('role')).toBe('separator')
    expect(handle.attributes('aria-label')).toBe('Redimensionar menu lateral')
    await pointer(handle, 'pointerdown', 288)
    await pointer(handle, 'pointermove', 340)
    expect(w.find('nav').attributes('style')).toContain('width: 340px')
    expect(localStorage.getItem('maestro:sidebar-width')).toBeNull()
    await pointer(handle, 'pointerup', 340)
    expect(localStorage.getItem('maestro:sidebar-width')).toBe('340')
  })

  it('respeita os limites ao arrastar', async () => {
    const w = mountSidebar()
    const handle = w.find('[data-test="sidebar-resize"]')
    await pointer(handle, 'pointerdown', 288)
    await pointer(handle, 'pointermove', 2000)
    expect(w.find('nav').attributes('style')).toContain('width: 480px')
    await pointer(handle, 'pointermove', 0)
    expect(w.find('nav').attributes('style')).toContain('width: 240px')
  })

  it('setas do teclado ajustam de 16 em 16 e salvam; duplo clique volta ao padrão', async () => {
    const w = mountSidebar()
    const handle = w.find('[data-test="sidebar-resize"]')
    await handle.trigger('keydown', { key: 'ArrowRight' })
    expect(w.find('nav').attributes('style')).toContain('width: 304px')
    expect(localStorage.getItem('maestro:sidebar-width')).toBe('304')
    expect(handle.attributes('aria-valuenow')).toBe('304')
    await handle.trigger('keydown', { key: 'ArrowLeft' })
    await handle.trigger('keydown', { key: 'ArrowLeft' })
    expect(w.find('nav').attributes('style')).toContain('width: 272px')
    await handle.trigger('dblclick')
    expect(w.find('nav').attributes('style')).toContain('width: 288px')
    expect(localStorage.getItem('maestro:sidebar-width')).toBe('288')
  })

  it('Inbox, Dashboard, Conversas, Entregas, Automações e Preferências têm ícone', () => {
    const w = mountSidebar()
    for (const id of ['nav-inbox', 'nav-dashboard', 'nav-conversations', 'nav-deliveries', 'nav-automations', 'preferences']) {
      expect(w.find(`[data-test="${id}"] svg`).exists(), id).toBe(true)
    }
  })

  it('branch fica ao lado do nome do projeto, na mesma linha, e trunca primeiro', () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1, name: 'loja-online' })]
    useGitStore(pinia).set(1, [makeGitRepo({ branch: 'develop' })])
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 'a', project_id: 1 })])
    const project = mountSidebar().find('[data-test="project"]')
    const name = project.find('[data-test="project-name"]')
    const branch = project.find('[data-test="project-branch"]')
    expect(branch.text()).toContain('develop')
    expect(branch.element.parentElement).toBe(name.element.parentElement)
    expect(name.attributes('title')).toBe('loja-online')
    expect(branch.classes()).toContain('truncate')
    expect(name.classes()).toContain('truncate')
  })

  it('mostra o círculo de execução no projeto que tem conversa rodando', () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1 }), makeProject({ id: 2, name: 'parado' })]
    const sessions = useSessionsStore(pinia)
    sessions.setForProject(1, [makeSession({ session_id: 'a', project_id: 1, display_state: 'running' })])
    sessions.setForProject(2, [makeSession({ session_id: 'b', project_id: 2 })])
    const [running, idle] = mountSidebar().findAll('[data-test="project"]')
    expect(running!.find('[data-test="project-running"]').exists()).toBe(true)
    expect(running!.find('[data-test="project-running"]').text()).toContain('em execução')
    expect(running!.find('[data-test="project-running-count"]').text()).toBe('1')
    expect(idle!.find('[data-test="project-running"]').exists()).toBe(false)
  })

  it('contadores do projeto não encolhem com nome e branch longos', () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1, name: 'um-nome-de-projeto-bem-comprido-mesmo' })]
    useGitStore(pinia).set(1, [makeGitRepo({ branch: 'feat/uma-branch-com-nome-muito-longo' })])
    useSessionsStore(pinia).setForProject(1, [
      makeSession({ session_id: 'a', project_id: 1, display_state: 'running' }),
      makeSession({ session_id: 'b', project_id: 1, display_state: 'waiting', unread: true }),
    ])
    const project = mountSidebar().find('[data-test="project"]')
    expect(project.find('[data-test="project-name"]').classes()).toContain('truncate')
    expect(project.find('[data-test="project-waiting"]').classes()).toContain('shrink-0')
    expect(project.find('[data-test="project-running"]').classes()).toContain('shrink-0')
  })

  it('mostra "Conectado" no rodapé só com conexão', async () => {
    const wrapper = mountSidebar()
    expect(wrapper.find('[data-test="connection-ok"]').text()).toBe('Conectado')
    socketStatus.current.value = 'reconnecting'
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[data-test="connection-ok"]').exists()).toBe(false)
  })

  it('"Nova conversa" abre o modal', async () => {
    const wrapper = mountSidebar()
    await wrapper.find('[data-test="nav-new"]').trigger('click')
    expect(useNewConversationStore(pinia).isOpen).toBe(true)
  })

  it('"Nova conversa" numa conversa abre o modal no agrupador dela', async () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1 })]
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', project_id: 1, group_id: 4 })])
    const router = createAppRouter(createMemoryHistory())
    await router.push('/sessions/s1')
    const wrapper = mount(AppSidebar, { global: { plugins: [pinia, router] } })
    await wrapper.find('[data-test="nav-new"]').trigger('click')
    const store = useNewConversationStore(pinia)
    expect(store.presetProjectId).toBe(1)
    expect(store.presetGroupId).toBe(4)
  })

  it('"Nova conversa" numa conversa sem agrupador pede "Nenhum" (null)', async () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1 })]
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', project_id: 1, group_id: null })])
    const router = createAppRouter(createMemoryHistory())
    await router.push('/sessions/s1')
    const wrapper = mount(AppSidebar, { global: { plugins: [pinia, router] } })
    await wrapper.find('[data-test="nav-new"]').trigger('click')
    expect(useNewConversationStore(pinia).presetGroupId).toBeNull()
  })

  it('"Nova conversa" fora de uma conversa não indica agrupador (undefined)', async () => {
    const wrapper = mountSidebar()
    await wrapper.find('[data-test="nav-new"]').trigger('click')
    expect(useNewConversationStore(pinia).presetGroupId).toBeUndefined()
  })

  it('mostra o consumo sempre visível, sem bloco recolhido, quando há dados', async () => {
    const wrapper = mountSidebar()
    expect(wrapper.find('[data-test="usage-meter"]').exists()).toBe(false)
    useUsageStore().apply({
      enabled: true,
      limits: [{ kind: 'session', label: 'Sessão', percent: 14, severity: 'normal', resets_at: null }],
      fetched_at: 1, error: null, plan: null,
    })
    await nextTick()
    const limits = wrapper.get('[data-test="sidebar-usage"]')
    expect(limits.element.tagName).not.toBe('DETAILS')
    expect(limits.find('details').exists()).toBe(false)
    expect(limits.get('[data-test="usage-meter"]').text()).toContain('14%')
  })

  it('mostra o indicador de conexão no rodapé, abaixo de Preferências, só sem conexão', async () => {
    const wrapper = mountSidebar()
    expect(wrapper.find('[data-test="connection-lost"]').exists()).toBe(false)

    socketStatus.current.value = 'reconnecting'
    await wrapper.vm.$nextTick()
    const lost = wrapper.find('[data-test="connection-lost"]')
    expect(lost.text()).toContain('Sem conexão com o servidor')
    const preferences = wrapper.find('[data-test="preferences"]').element
    expect(preferences.compareDocumentPosition(lost.element) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(wrapper.element.contains(lost.element)).toBe(true)
  })
})

describe('menu lateral em árvore', () => {
  beforeEach(() => { setCollapsed('project', 1, false); setCollapsed('project', 2, false) })

  it('não mostra a seta do projeto sem conversa nem agrupadores', () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1 })]
    expect(mountSidebar().find('[data-test="project-toggle"]').exists()).toBe(false)
  })

  it('a seta tem alvo de 24px e fica depois do link do projeto, no fim da linha', () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1 })]
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 'a', project_id: 1 })])
    const w = mountSidebar()
    const toggle = w.find('[data-test="project-toggle"]')
    expect(toggle.classes()).toContain('size-6')
    const link = w.find('[data-test="project"]').element
    expect(Boolean(link.compareDocumentPosition(toggle.element) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true)
    expect(link.parentElement!.lastElementChild).toBe(toggle.element)
  })

  it('mostra as conversas abertas do projeto logo abaixo dele, recuadas, com o que espera você primeiro', () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1, name: 'loja-online' }), makeProject({ id: 2, name: 'blog' })]
    const sessions = useSessionsStore(pinia)
    sessions.setForProject(1, [
      makeSession({ session_id: 'q', project_id: 1, title: 'Quieta', last_activity_at: 300 }),
      makeSession({ session_id: 'r', project_id: 1, title: 'Roda', display_state: 'running', last_activity_at: 200 }),
      makeSession({ session_id: 'p', project_id: 1, title: 'Pede', unread: true, last_activity_at: 100 }),
      makeSession({ session_id: 'f', project_id: 1, title: 'Fim', display_state: 'finished', finished: true }),
    ])
    sessions.setForProject(2, [makeSession({ session_id: 'b', project_id: 2, title: 'Do blog' })])
    const w = mountSidebar()
    const blocks = w.findAll('[data-test="project-sessions"]')
    expect(blocks).toHaveLength(2)
    expect(blocks[0]!.findAll('[data-test="project-session"]').map((r) => r.find('[data-test="row-title"]').text())).toEqual(['Pede', 'Roda', 'Quieta'])
    expect(blocks[0]!.classes()).toContain('border-l')
    expect(blocks[0]!.classes()).toContain('ml-[14px]')
    expect(blocks[0]!.findAll('[data-test="project-session"]').every((r) => r.classes().includes('min-h-7'))).toBe(true)
    const wrappers = w.findAll('[data-test="project"]').map((p) => p.element.parentElement!)
    expect(wrappers[0]!.classList.contains('mt-1.5')).toBe(false)
    expect(wrappers[1]!.classList.contains('mt-1.5')).toBe(true)
    expect(blocks[0]!.find('[data-test="row-project"]').exists()).toBe(false)
    expect(blocks[1]!.find('[data-test="row-title"]').text()).toBe('Do blog')
    const projects = w.findAll('[data-test="project"]')
    const after = (a: Element, b: Element) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING)
    expect(after(projects[0]!.element, blocks[0]!.element)).toBe(true)
    expect(after(blocks[0]!.element, projects[1]!.element)).toBe(true)
  })

  it('projeto só com conversas ganha a seta, e recolher esconde as conversas', async () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1, name: 'loja-online' })]
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 'a', project_id: 1 })])
    const w = mountSidebar()
    const toggle = w.find('[data-test="project-toggle"]')
    expect(toggle.attributes('aria-expanded')).toBe('true')
    await toggle.trigger('click')
    expect(w.find('[data-test="project-sessions"]').exists()).toBe(false)
    await toggle.trigger('click')
    expect(w.find('[data-test="project-sessions"]').exists()).toBe(true)
  })

  it('conversa de agrupador aparece só dentro do agrupador, não solta sob o projeto', () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1 })]
    useGroupsStore(pinia).groups = [makeGroup({ id: 1, project_id: 1 })]
    useSessionsStore(pinia).setForProject(1, [
      makeSession({ session_id: 'g', project_id: 1, group_id: 1, title: 'No grupo' }),
      makeSession({ session_id: 's', project_id: 1, group_id: null, title: 'Solta' }),
    ])
    const w = mountSidebar()
    expect(w.findAll('[data-test="project-session"]').map((r) => r.find('[data-test="row-title"]').text())).toEqual(['Solta'])
    expect(w.find('[data-test="sidebar-group"]').text()).toContain('No grupo')
    const block = w.find('[data-test="project-sessions"]').element
    const group = w.find('[data-test="sidebar-group"]').element
    expect(Boolean(block.compareDocumentPosition(group) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true)
  })

  it('agrupador criado em outro projeto aparece nos dois, com a conversa dentro dele e não solta', () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1, name: 'api' }), makeProject({ id: 2, name: 'web' })]
    useGroupsStore(pinia).groups = [makeGroup({ id: 3, project_id: 2 })]
    useSessionsStore(pinia).setForProject(1, [
      makeSession({ session_id: 'x', project_id: 1, group_id: 3, display_state: 'running', title: 'Backend' }),
    ])
    // an open conversation keeps project 2 in "Conversas abertas"; projects without one are only links under "Outros projetos"
    useSessionsStore(pinia).setForProject(2, [makeSession({ session_id: 'y', project_id: 2, group_id: null, title: 'Do web' })])
    const w = mountSidebar()
    expect(w.findAll('[data-test="sidebar-group"]')).toHaveLength(2)
    const projects = w.findAll('[data-test="project"]')
    const groups = w.findAll('[data-test="sidebar-group"]')
    const after = (a: Element, b: Element) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING)
    // one group under each project, in the order: api, its group, web, its group
    expect(after(projects[0]!.element, groups[0]!.element)).toBe(true)
    expect(after(groups[0]!.element, projects[1]!.element)).toBe(true)
    expect(after(projects[1]!.element, groups[1]!.element)).toBe(true)
    expect(groups[0]!.text()).toContain('Backend')
    const loose = w.findAll('[data-test="project-sessions"]')
    expect(loose.every((b) => !b.text().includes('Backend'))).toBe(true)
    expect(loose.map((b) => b.text()).join(' ')).toContain('Do web')
  })

  it('conversa que passa a esperar você sobe dentro do projeto', async () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1 })]
    const sessions = useSessionsStore(pinia)
    sessions.setForProject(1, [
      makeSession({ session_id: 'r', project_id: 1, title: 'Roda', display_state: 'running', last_activity_at: 200 }),
      makeSession({ session_id: 'c', project_id: 1, title: 'Cli', display_state: 'running', last_activity_at: 100 }),
    ])
    const w = mountSidebar()
    const c = sessions.find('c')!
    c.display_state = 'waiting'
    c.unread = true
    await flushPromises()
    expect(w.findAll('[data-test="project-session"]').map((r) => r.find('[data-test="row-title"]').text())).toEqual(['Cli', 'Roda'])
  })

  it('mostra os agrupadores do projeto e recolhe pela seta', async () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1, name: 'loja-online' })]
    useGroupsStore(pinia).groups = [makeGroup({ id: 1, project_id: 1 })]
    useSessionsStore(pinia).setForProject(1, [makeSession({ group_id: 1, display_state: 'running' })])
    const wrapper = mountSidebar()
    const toggle = wrapper.find('[data-test="project-toggle"]')
    expect(toggle.attributes('aria-expanded')).toBe('true')
    expect(toggle.attributes('aria-label')).toBe('Recolher loja-online')
    expect(wrapper.find('[data-test="sidebar-group"]').exists()).toBe(true)
    await toggle.trigger('click')
    expect(wrapper.find('[data-test="sidebar-group"]').exists()).toBe(false)
    expect(toggle.attributes('aria-label')).toBe('Expandir loja-online')
  })

  it('oculta o agrupador sem conversa ativa, e o projeto fica sem seta se não restou nada', () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1, name: 'loja-online' })]
    useGroupsStore(pinia).groups = [makeGroup({ id: 1, project_id: 1, name: 'Parado' })]
    useSessionsStore(pinia).setForProject(1, [makeSession({ group_id: 1, display_state: 'finished' })])
    const wrapper = mountSidebar()
    expect(wrapper.find('[data-test="sidebar-group"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="sidebar-group-idle"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Parado')
    expect(wrapper.find('[data-test="project-toggle"]').exists()).toBe(false)
  })

  it('o nome do projeto continua levando à tela do projeto', async () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1 })]
    useGroupsStore(pinia).groups = [makeGroup({ id: 1, project_id: 1 })]
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 'a', project_id: 1 })])
    const router = createAppRouter(createMemoryHistory())
    const wrapper = mount(AppSidebar, { global: { plugins: [pinia, router] } })
    await wrapper.find('[data-test="project"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/projects/1')
  })
})

describe('menu lateral: Conversas abertas e Outros projetos', () => {
  const heads = (w: ReturnType<typeof mountSidebar>) => w.findAll('[data-test="section-title"]').map((e) => e.text())

  function twoProjects() {
    useProjectsStore(pinia).projects = [
      makeProject({ id: 1, name: 'loja-online' }),
      makeProject({ id: 2, name: 'blog', color: '#112233' }),
      makeProject({ id: 3, name: 'api' }),
    ]
    useGitStore(pinia).set(2, [makeGitRepo({ branch: 'develop' })])
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 'a', project_id: 1 })])
  }

  it('Conversas abertas tem só os projetos com conversa aberta; os demais ficam recolhidos em uma linha', () => {
    twoProjects()
    const w = mountSidebar()
    expect(heads(w)).toEqual(['Conversas abertas', 'Outros projetos'])
    expect(w.findAll('[data-test="project"]').map((p) => p.find('[data-test="project-name"]').text())).toEqual(['loja-online'])
    const toggle = w.get('[data-test="others-toggle"]')
    expect(toggle.text()).toContain('2 sem conversa aberta')
    expect(toggle.attributes('aria-expanded')).toBe('false')
    expect(toggle.classes()).toContain('text-fg-subtle')
    expect(w.findAll('[data-test="other-project"]')).toHaveLength(0)
  })

  it('aberta, mostra uma linha por projeto: quadradinho, nome mais claro e sem negrito, branch em mono; e guarda o estado', async () => {
    twoProjects()
    const w = mountSidebar()
    await w.get('[data-test="others-toggle"]').trigger('click')
    expect(w.get('[data-test="others-toggle"]').attributes('aria-expanded')).toBe('true')
    const rows = w.findAll('[data-test="other-project"]')
    expect(rows.map((r) => r.attributes('href'))).toEqual(['/projects/2', '/projects/3'])
    const blog = rows[0]!
    expect(blog.get('[data-test="project-color"]').attributes('style')).toContain('background-color')
    const name = blog.get('[data-test="other-project-name"]')
    expect(name.text()).toBe('blog')
    expect(name.classes()).toContain('text-fg-muted')
    expect(name.classes()).not.toContain('font-medium')
    const branch = blog.get('[data-test="other-project-branch"]')
    expect(branch.text()).toContain('develop')
    expect(branch.classes()).toContain('font-mono')
    expect(rows[1]!.find('[data-test="other-project-branch"]').exists()).toBe(false)
    expect(JSON.parse(localStorage.getItem('maestro:sidebar-collapsed')!).section).toContain('+others')
    await w.get('[data-test="others-toggle"]').trigger('click')
    expect(w.findAll('[data-test="other-project"]')).toHaveLength(0)
  })

  it('lembra de Outros projetos aberto', () => {
    twoProjects()
    setSectionOpened('others', true)
    expect(mountSidebar().findAll('[data-test="other-project"]')).toHaveLength(2)
  })

  it('o projeto sobe para Conversas abertas quando ganha conversa e desce quando ela termina', async () => {
    twoProjects()
    setSectionOpened('others', true)
    const w = mountSidebar()
    const sessions = useSessionsStore(pinia)
    expect(w.findAll('[data-test="other-project"]')).toHaveLength(2)
    sessions.setForProject(3, [makeSession({ session_id: 'n', project_id: 3, title: 'Nova' })])
    await flushPromises()
    expect(w.findAll('[data-test="project"]').map((p) => p.find('[data-test="project-name"]').text())).toEqual(['loja-online', 'api'])
    expect(w.findAll('[data-test="other-project"]').map((r) => r.get('[data-test="other-project-name"]').text())).toEqual(['blog'])
    sessions.find('n')!.display_state = 'finished'
    await flushPromises()
    expect(w.findAll('[data-test="project"]')).toHaveLength(1)
    expect(w.findAll('[data-test="other-project"]')).toHaveLength(2)
  })

  it('Outros projetos some quando todos têm conversa aberta', () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1 })]
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 'a', project_id: 1 })])
    const w = mountSidebar()
    expect(heads(w)).toEqual(['Conversas abertas'])
    expect(w.find('[data-test="others-toggle"]').exists()).toBe(false)
  })

  it('sem nenhuma conversa aberta, diz isso em Conversas abertas e deixa os projetos recolhidos', () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1 })]
    const w = mountSidebar()
    expect(w.get('[data-test="no-open"]').text()).toBe('Nenhuma conversa aberta')
    expect(w.get('[data-test="others-toggle"]').text()).toContain('1 sem conversa aberta')
  })

  it('mostra o projeto da tela atual mesmo recolhido em Outros projetos', async () => {
    twoProjects()
    const router = createAppRouter(createMemoryHistory())
    await router.push('/projects/3')
    const w = mount(AppSidebar, { global: { plugins: [pinia, router] } })
    await flushPromises()
    expect(w.findAll('[data-test="other-project"]')).toHaveLength(2)
    const current = w.get('[data-test="other-project"][href="/projects/3"]')
    expect(current.attributes('aria-current')).toBe('page')
    expect(w.get('[data-test="other-project"][href="/projects/2"]').attributes('aria-current')).toBeUndefined()
    expect(w.get('[data-test="others-toggle"]').attributes('aria-expanded')).toBe('true')
  })

  it('o projeto com pasta indisponível em Outros projetos continua marcado', () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1, name: 'sumiu', available: false })]
    setSectionOpened('others', true)
    const row = mountSidebar().get('[data-test="other-project"]')
    expect(row.attributes('data-available')).toBe('false')
    expect(row.text()).toContain('pasta indisponível')
  })

  it('com só o embutido cadastrado mostra "Nenhum projeto ainda."', () => {
    const projects = useProjectsStore(pinia)
    projects.projects = [makeProject({ id: 99, name: 'Sem projeto', path: '/home/vi/.local/share/claudio-maestro/scratch', kind: 'scratch', position: 99 })]
    projects.loaded = true
    const w = mountSidebar()
    expect(w.text()).toContain('Nenhum projeto ainda.')
  })

  it('as faixas Para revisar e Depois continuam, depois dos projetos', () => {
    twoProjects()
    useSessionsStore(pinia).setForProject(1, [
      makeSession({ session_id: 'a', project_id: 1 }),
      makeSession({ session_id: 'r', project_id: 1, mark: 'review' }),
      makeSession({ session_id: 'd', project_id: 1, mark: 'on_hold' }),
    ])
    const w = mountSidebar()
    expect(w.get('[data-test="lane-review"]').text()).toContain('Para revisar')
    expect(w.get('[data-test="lane-later"]').text()).toContain('Depois')
    expect(w.findAll('[data-test="lane-review-row"]').map((r) => r.attributes('href'))).toEqual(['/sessions/r'])
    const after = (a: Element, b: Element) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING)
    expect(after(w.get('[data-test="others-toggle"]').element, w.get('[data-test="lane-review"]').element)).toBe(true)
  })

  it('separa as seções com espaçamento compacto e sem borda', () => {
    twoProjects()
    const scroller = mountSidebar().get('[data-test="sidebar-sections"]')
    expect(scroller.classes()).toContain('gap-3')
    expect(scroller.classes().filter((c) => c.startsWith('border'))).toEqual([])
  })

  // Os `sr-only` (absolutos) das linhas tomam o ancestral posicionado mais próximo como
  // referência. Se não for a lista rolável, escapam do recorte e esticam a página inteira.
  it('a lista rolável é o bloco de contenção dos elementos absolutos dentro dela', () => {
    twoProjects()
    const scroller = mountSidebar().get('[data-test="sidebar-sections"]')
    expect(scroller.classes()).toContain('relative')
  })
})

const RELEASES = 'https://github.com/vateiixeira/claudio-maestro/releases'
function updateState(overrides = {}) {
  return {
    enabled: true,
    current: '0.1.0',
    available: false,
    latest: null,
    checked_at: 1791303600,
    releases_url: RELEASES,
    ...overrides,
  }
}

describe('versão no rodapé do menu', () => {
  beforeEach(() => localStorage.removeItem('maestro:update-dismissed'))

  it('esconde a linha antes de o backend responder', () => {
    expect(mountSidebar().find('[data-test="app-version"]').exists()).toBe(false)
  })

  it('mostra só a versão, com link para a release instalada', async () => {
    useUpdatesStore().apply(updateState())
    const wrapper = mountSidebar()
    await nextTick()
    const link = wrapper.get('[data-test="app-version"] a')
    expect(link.text()).toBe('v0.1.0')
    expect(link.attributes('href')).toBe(`${RELEASES}/tag/v0.1.0`)
    expect(link.attributes('target')).toBe('_blank')
    expect(wrapper.find('[data-test="update-notice"]').exists()).toBe(false)
  })

  it('avisa da versão nova e abre o modal', async () => {
    const updates = useUpdatesStore()
    updates.apply(updateState({ available: true, latest: { version: '0.2.0', url: `${RELEASES}/tag/v0.2.0`, notes: '', published_at: null } }))
    const wrapper = mountSidebar()
    await nextTick()
    const notice = wrapper.get('[data-test="update-notice"]')
    expect(notice.text()).toContain('v0.1.0')
    expect(notice.text()).toContain('0.2.0 disponível')
    await notice.trigger('click')
    expect(updates.modalOpen).toBe(true)
  })

  it('a linha da versão trunca em vez de quebrar', async () => {
    useUpdatesStore().apply(updateState())
    const wrapper = mountSidebar()
    await nextTick()
    expect(wrapper.get('[data-test="app-version"] a').classes()).toContain('truncate')
  })
})

describe('menu lateral: commits para baixar', () => {
  const nowSec = () => Math.floor(Date.now() / 1000)

  it('mostra a seta depois da branch, com a dica, sem número visível', () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1, name: 'loja-online' })]
    useGitStore(pinia).set(1, [makeGitRepo({ branch: 'main', upstream: 'origin/main', behind: 3, fetched_at: nowSec() - 150 })])
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 'a', project_id: 1 })])
    const row = mountSidebar().get('[data-test="project"]')
    const arrow = row.get('[data-test="project-behind"]')
    expect(arrow.attributes('title')).toBe('3 commits para baixar de origin/main · verificado há 2 min')
    expect(arrow.classes()).toContain('text-secondary-soft')
    expect(arrow.get('.sr-only').text()).toBe('3 commits para baixar')
    expect(arrow.get('svg').attributes('width')).toBe('10')
    expect(arrow.text()).toBe('3 commits para baixar')
    const branch = row.get('[data-test="project-branch"]')
    expect(arrow.element.parentElement).toBe(branch.element.parentElement)
  })

  it('usa o singular e omite o "verificado" quando nunca verificou', () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1 })]
    useGitStore(pinia).set(1, [makeGitRepo({ upstream: 'origin/main', behind: 1 })])
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 'a', project_id: 1 })])
    expect(mountSidebar().get('[data-test="project-behind"]').attributes('title')).toBe('1 commit para baixar de origin/main')
  })

  it('não mostra a seta em dia, sem remota ou sem número', () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1 })]
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 'a', project_id: 1 })])
    for (const repo of [makeGitRepo({ behind: 0 }), makeGitRepo({ upstream: null, behind: null }), makeGitRepo({ behind: null })]) {
      useGitStore(pinia).set(1, [repo])
      expect(mountSidebar().find('[data-test="project-behind"]').exists()).toBe(false)
    }
  })

  it('também aparece nas linhas de Outros projetos', async () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1, name: 'loja-online' }), makeProject({ id: 2, name: 'blog' })]
    useGitStore(pinia).set(2, [makeGitRepo({ upstream: 'origin/develop', behind: 2 })])
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 'a', project_id: 1 })])
    const w = mountSidebar()
    await w.get('[data-test="others-toggle"]').trigger('click')
    const row = w.get('[data-test="other-project"]')
    expect(row.get('[data-test="project-behind"]').attributes('title')).toBe('2 commits para baixar de origin/develop')
  })
})

describe('aviso de versão nova do Claude no rodapé', () => {
  const CLAUDE = {
    in_use: { source: 'system', version: '2.1.294' },
    system: { path: '/opt/bin/claude', version: '2.1.294' },
    bundled: { version: '2.1.284' },
    forced_bundled: false,
    can_update: true,
    job: null,
    latest: { version: '2.1.296', channel: 'latest', checked_at: 5 },
    update_available: true,
  }

  it('não aparece sem versão nova', async () => {
    useClaudeCliStore(pinia).apply({ ...CLAUDE, update_available: false })
    const wrapper = mountSidebar()
    await nextTick()
    expect(wrapper.find('[data-test="claude-update-notice"]').exists()).toBe(false)
  })

  it('aparece quando a store tem atualização, mesmo antes da versão do Maestro', async () => {
    useClaudeCliStore(pinia).apply(CLAUDE)
    const wrapper = mountSidebar()
    await nextTick()
    expect(wrapper.get('[data-test="claude-update-notice"]').text()).toBe('Claude 2.1.294 · 2.1.296 disponível')
  })

  it('o clique atualiza o Claude', async () => {
    const store = useClaudeCliStore(pinia)
    store.apply(CLAUDE)
    store.update = vi.fn(async () => {})
    const wrapper = mountSidebar()
    await nextTick()
    await wrapper.get('[data-test="claude-update-notice"]').trigger('click')
    expect(store.update).toHaveBeenCalledOnce()
  })
})

it('o início é a entrada principal do menu e as conversas aparecem na lista', () => {
  useProjectsStore(pinia).projects = [makeProject({ id: 1 })]
  useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 'manual-one' })])
  const wrapper = mountSidebar()
  expect(wrapper.get('[data-test="nav-start"]').attributes('href')).toBe('/inicio')
  expect(wrapper.find('[href="/sessions/manual-one"]').exists()).toBe(true)
})

describe('menu lateral: filtros e contagens', () => {
  beforeEach(() => {
    for (const id of [1, 2, 3]) setCollapsed('project', id, false)
    for (const id of [1, 2]) setCollapsed('group', id, false)
  })

  // 2 rodando, 1 aguardando você, 3 não lidas (a aguardando e duas marcadas, que não pedem você)
  function seed() {
    useProjectsStore(pinia).projects = [makeProject({ id: 1, name: 'alfa' }), makeProject({ id: 2, name: 'beta' }), makeProject({ id: 3, name: 'gama' })]
    const sessions = useSessionsStore(pinia)
    sessions.setForProject(1, [
      makeSession({ session_id: 'r1', project_id: 1, title: 'Roda um', display_state: 'running', last_activity_at: 40 }),
      makeSession({ session_id: 'r2', project_id: 1, title: 'Roda dois', display_state: 'running', last_activity_at: 30 }),
      makeSession({ session_id: 'q1', project_id: 1, title: 'Quieta', display_state: 'waiting', unread: false, last_activity_at: 20 }),
    ])
    sessions.setForProject(2, [makeSession({ session_id: 'w1', project_id: 2, title: 'Pede você', display_state: 'waiting', unread: true })])
    sessions.setForProject(3, [
      makeSession({ session_id: 'm1', project_id: 3, title: 'Marcada um', display_state: 'waiting', unread: true, mark: 'review' }),
      makeSession({ session_id: 'm2', project_id: 3, title: 'Marcada dois', display_state: 'waiting', unread: true, mark: 'review' }),
    ])
  }
  const chips = (w: ReturnType<typeof mountSidebar>) => w.findAll('[data-test="sidebar-filter"]')
  const chip = (w: ReturnType<typeof mountSidebar>, f: string) => w.get(`[data-test="sidebar-filter"][data-filter="${f}"]`)
  const titles = (w: ReturnType<typeof mountSidebar>) => w.findAll('[data-test="project-session"]').map((r) => r.get('[data-test="row-title"]').text())
  const projectNames = (w: ReturnType<typeof mountSidebar>) => w.findAll('[data-test="project-name"]').map((n) => n.text())

  it('mostra um chip por filtro, com a contagem, acima dos projetos', () => {
    seed()
    const w = mountSidebar()
    expect(chips(w).map((c) => c.attributes('aria-label'))).toEqual(['2 rodando', '1 aguardando você', '3 não lidas'])
    expect(chips(w).every((c) => c.attributes('aria-pressed') === 'false')).toBe(true)
    const box = w.get('[data-test="sidebar-filters"]').element
    expect(Boolean(box.compareDocumentPosition(w.get('[data-test="project"]').element) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true)
  })

  it('o chip de contagem zero não aparece, e sem nenhum o contêiner some', () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1 })]
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 'r', display_state: 'running' })])
    const w = mountSidebar()
    expect(chips(w).map((c) => c.attributes('aria-label'))).toEqual(['1 rodando'])
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 'q', display_state: 'waiting', unread: false })])
    return nextTick().then(() => {
      expect(w.find('[data-test="sidebar-filters"]').exists()).toBe(false)
      expect(chips(w)).toHaveLength(0)
    })
  })

  it('as contagens deixam de fora sessões descartadas e terminadas', () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1 })]
    useSessionsStore(pinia).setForProject(1, [
      makeSession({ session_id: 'a', display_state: 'running' }),
      makeSession({ session_id: 'd', display_state: 'running', mark: 'discarded' }),
      makeSession({ session_id: 'f', display_state: 'finished', unread: true }),
    ])
    const w = mountSidebar()
    expect(chips(w).map((c) => c.attributes('aria-label'))).toEqual(['1 rodando'])
  })

  it('ligar "aguardando você" mostra só as que esperam e esconde os projetos sem nenhuma', async () => {
    seed()
    const w = mountSidebar()
    await chip(w, 'waiting').trigger('click')
    expect(chip(w, 'waiting').attributes('aria-pressed')).toBe('true')
    expect(titles(w)).toEqual(['Pede você'])
    expect(projectNames(w)).toEqual(['beta'])
    await chip(w, 'waiting').trigger('click')
    expect(chip(w, 'waiting').attributes('aria-pressed')).toBe('false')
    expect(titles(w)).toHaveLength(6)
    expect(projectNames(w)).toEqual(['alfa', 'beta', 'gama'])
  })

  it('ligar outro filtro desliga o anterior', async () => {
    seed()
    const w = mountSidebar()
    await chip(w, 'waiting').trigger('click')
    await chip(w, 'running').trigger('click')
    expect(chip(w, 'running').attributes('aria-pressed')).toBe('true')
    expect(chip(w, 'waiting').attributes('aria-pressed')).toBe('false')
    expect(titles(w)).toEqual(['Roda um', 'Roda dois'])
    expect(sidebarFilter.value).toBe('running')
  })

  it('o filtro de não lidas conta também as marcadas', async () => {
    seed()
    const w = mountSidebar()
    await chip(w, 'unread').trigger('click')
    expect(titles(w).sort()).toEqual(['Marcada dois', 'Marcada um', 'Pede você'])
  })

  it('quando a contagem do filtro ligado cai a zero, o filtro desliga e a lista volta inteira', async () => {
    seed()
    const w = mountSidebar()
    await chip(w, 'waiting').trigger('click')
    expect(titles(w)).toEqual(['Pede você'])
    const answered = useSessionsStore(pinia).find('w1')!
    answered.display_state = 'running'
    answered.unread = false
    await flushPromises()
    expect(sidebarFilter.value).toBeNull()
    expect(w.find('[data-test="sidebar-filter"][data-filter="waiting"]').exists()).toBe(false)
    expect(projectNames(w)).toEqual(['alfa', 'beta', 'gama'])
    expect(titles(w)).toHaveLength(6)
  })

  it('a lista não fica vazia nem por um instante quando a contagem cai a zero', async () => {
    seed()
    const w = mountSidebar()
    await chip(w, 'waiting').trigger('click')
    const answered = useSessionsStore(pinia).find('w1')!
    answered.display_state = 'running'
    answered.unread = false
    // one render, before any watcher cleanup could matter: the list is already whole
    await nextTick()
    expect(projectNames(w)).toEqual(['alfa', 'beta', 'gama'])
  })

  it('o projeto da tela atual continua na lista, sem conversas, quando nenhuma bate', async () => {
    seed()
    const router = createAppRouter(createMemoryHistory())
    await router.push('/projects/1')
    const w = mount(AppSidebar, { global: { plugins: [pinia, router] } })
    await chip(w, 'waiting').trigger('click')
    expect(projectNames(w)).toEqual(['alfa', 'beta'])
    expect(w.get('[data-test="project"][href="/projects/1"]').attributes('aria-current')).toBe('page')
    expect(titles(w)).toEqual(['Pede você'])
    expect(w.findAll('[data-test="project-toggle"]')).toHaveLength(1)
  })

  it('a conversa de agrupador que não bate some; o agrupador sem nenhuma que bate também', async () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1, name: 'alfa' })]
    useGroupsStore(pinia).groups = [makeGroup({ id: 1, project_id: 1, name: 'Mistura' }), makeGroup({ id: 2, project_id: 1, name: 'Só roda' })]
    useSessionsStore(pinia).setForProject(1, [
      makeSession({ session_id: 'g1', group_id: 1, title: 'Roda no grupo', display_state: 'running' }),
      makeSession({ session_id: 'g2', group_id: 1, title: 'Quieta no grupo', display_state: 'waiting', unread: false }),
      makeSession({ session_id: 'g3', group_id: 2, title: 'Outra roda', display_state: 'running' }),
      makeSession({ session_id: 'w', group_id: null, title: 'Solta aguarda', display_state: 'waiting', unread: true }),
    ])
    const w = mountSidebar()
    await chip(w, 'waiting').trigger('click')
    expect(w.findAll('[data-test="sidebar-group"]')).toHaveLength(0)
    expect(titles(w)).toEqual(['Solta aguarda'])
    await chip(w, 'running').trigger('click')
    expect(w.findAll('[data-test="sidebar-group"]')).toHaveLength(2)
    const mixed = w.findAll('[data-test="sidebar-group"]')[0]!
    expect(mixed.findAll('[data-test="sidebar-session"]').map((r) => r.get('[data-test="row-title"]').text())).not.toContain('Quieta no grupo')
    expect(w.text()).not.toContain('Quieta no grupo')
    expect(w.text()).not.toContain('Solta aguarda')
  })

  it('com um filtro ligado, o projeto recolhido mostra as conversas que batem', async () => {
    seed()
    setCollapsed('project', 2, true)
    const w = mountSidebar()
    expect(titles(w)).not.toContain('Pede você')
    await chip(w, 'waiting').trigger('click')
    expect(titles(w)).toEqual(['Pede você'])
    // The arrow has no effect while a filter is on: it stays (the row keeps its shape) but disabled and open.
    expect(w.get('[data-test="project-toggle"]').attributes('aria-expanded')).toBe('true')
    expect(w.get('[data-test="project-toggle"]').attributes('disabled')).toBeDefined()
    await chip(w, 'waiting').trigger('click')
    expect(w.findAll('[data-test="project-toggle"]')[1]!.attributes('disabled')).toBeUndefined()
    expect(titles(w)).not.toContain('Pede você')
    expect(w.findAll('[data-test="project-toggle"]')[1]!.attributes('aria-expanded')).toBe('false')
    setCollapsed('project', 2, false)
  })

  it('o projeto fica quando só o agrupador dele tem conversa que bate', async () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1, name: 'alfa' }), makeProject({ id: 2, name: 'beta' })]
    useGroupsStore(pinia).groups = [makeGroup({ id: 1, project_id: 1, name: 'Grupo' })]
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 'g1', project_id: 1, group_id: 1, title: 'No grupo', display_state: 'running' })])
    useSessionsStore(pinia).setForProject(2, [makeSession({ session_id: 'b1', project_id: 2, title: 'Quieta', display_state: 'waiting', unread: false })])
    const w = mountSidebar()
    await chip(w, 'running').trigger('click')
    expect(projectNames(w)).toEqual(['alfa'])
    expect(w.findAll('[data-test="sidebar-session"]')).toHaveLength(1)
  })

  it('com o filtro ligado, Outros projetos e as faixas não mudam', async () => {
    seed()
    useProjectsStore(pinia).projects.push(makeProject({ id: 9, name: 'parado' }))
    const w = mountSidebar()
    await chip(w, 'running').trigger('click')
    expect(w.get('[data-test="others-toggle"]').text()).toContain('1 sem conversa aberta')
    expect(w.findAll('[data-test="lane-review-row"]')).toHaveLength(2)
  })

  it('o filtro vale entre montagens (fica em memória), mas não é guardado', async () => {
    seed()
    const w = mountSidebar()
    await chip(w, 'running').trigger('click')
    expect(localStorage.getItem('maestro:sidebar-filter')).toBeNull()
    w.unmount()
    expect(titles(mountSidebar())).toEqual(['Roda um', 'Roda dois'])
  })

  it('o projeto mostra o selo laranja das que esperam você e o verde das que rodam, com o número', () => {
    seed()
    const [alfa, beta] = mountSidebar().findAll('[data-test="project"]')
    expect(alfa!.get('[data-test="project-running-count"]').text()).toBe('2')
    expect(alfa!.find('[data-test="project-waiting"]').exists()).toBe(false)
    expect(beta!.get('[data-test="project-waiting"]').text()).toContain('1')
    expect(beta!.find('[data-test="project-running"]').exists()).toBe(false)
  })

  it('a seta de recolher segue no fim da linha do projeto com o filtro ligado', async () => {
    seed()
    const w = mountSidebar()
    await chip(w, 'running').trigger('click')
    const link = w.get('[data-test="project"]').element
    expect(link.parentElement!.lastElementChild).toBe(w.get('[data-test="project-toggle"]').element)
  })
})
