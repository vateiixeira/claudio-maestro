import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import { h } from 'vue'
vi.mock('../../terminal/TerminalPane.vue', () => ({
  __esModule: true,
  default: { name: 'TerminalPane', props: ['sessionId'], setup: (props: { sessionId: string }) => () => h('div', { 'data-test': 'terminal-pane', 'data-session': props.sessionId }) },
}))
import DetailsPanel from '../DetailsPanel.vue'
import { createAppRouter } from '../../../router'
import { useChangesPanelStore } from '../../../stores/changesPanel'
import { useConversationStore } from '../../../stores/conversation'
import { useGitStore } from '../../../stores/git'
import { useProjectsStore } from '../../../stores/projects'
import { useSessionsStore } from '../../../stores/sessions'
import { useTerminalStore } from '../../../stores/terminal'
import { jsonResponse, makeEvent, makeGitRepo, makeRepoDetails, makeProject, makeSession, makeSnapshot, routeFetch } from '../../../test/factories'

enableAutoUnmount(afterEach)
let pinia: Pinia

const changes = {
  repos: [{
    path: '/home/vi/dev/loja-online', rel_path: '.', branch: 'main', detached: false, head: 'abc',
    files: [{ path: '/home/vi/dev/loja-online/a.py', rel_path: 'a.py', added: 3, removed: 1, uncommitted: true }],
  }],
}

beforeEach(async () => {
  pinia = createPinia()
  setActivePinia(pinia)
  const projects = useProjectsStore(pinia)
  projects.projects = [makeProject({ id: 1, name: 'loja-online' })]
  projects.loaded = true
  useGitStore(pinia).set(1, [makeGitRepo({ branch: 'main' })])
  useSessionsStore(pinia).setForProject(1, [makeSession({
    session_id: 's1', created_at: 1_790_000_000, last_activity_at: 1_790_000_100,
    context: { used_tokens: 84_000, max_tokens: 200_000, percent: 42 },
    display_state: 'waiting', state: 'idle',
  })])
})
afterEach(() => vi.unstubAllGlobals())

const CONTEXT_RESPONSE = {
  available: true,
  context: { used_tokens: 84_000, max_tokens: 200_000, percent: 42 },
  breakdown: {
    model: 'claude-opus-5-5', total_tokens: 84_000, max_tokens: 200_000, percent: 42,
    categories: [
      { name: 'Messages', tokens: 50_000, kind: 'used' },
      { name: 'MCP tools', tokens: 9_000, kind: 'used' },
      { name: 'Free space', tokens: 116_000, kind: 'free' },
    ],
    mcp_tools: [{ name: 'smart_search', server: 'claude-mem', tokens: 1_900, loaded: true }],
    memory_files: [], agents: [], skills: [],
  },
}

async function mountPanel(fetchHandlers = {}, props: Record<string, unknown> = {}) {
  vi.stubGlobal('fetch', routeFetch({
    'GET /api/sessions/s1/changes': () => jsonResponse(changes),
    'GET /api/sessions/s1/digest': () => jsonResponse(null),
    'GET /api/sessions/s1/context': () => jsonResponse(CONTEXT_RESPONSE),
    'GET /api/sessions/s1/plan': () => jsonResponse({ link: 'auto', path: null, plan: null, tasks: [] }),
    'GET /api/sessions/s1': () => jsonResponse(makeSnapshot({ items: [
      { type: 'user', id: 'u1', text: 'um' }, { type: 'user', id: 'u2', text: 'dois' },
    ] })),
    ...fetchHandlers,
  }))
  await useConversationStore(pinia).load('s1')
  const router = createAppRouter(createMemoryHistory())
  const wrapper = mount(DetailsPanel, { props: { sessionId: 's1', ...props }, global: { plugins: [pinia, router] } })
  await flushPromises()
  return wrapper
}

describe('painel Detalhes', () => {
  it('copia o comando para retomar a conversa nativa do Codex', async () => {
    const id = '018f0000-0000-7000-8000-000000000000'
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', provider: 'codex', codex_thread_id: id })])
    const copy = vi.fn().mockResolvedValue(undefined)
    vi.stubGlobal('navigator', { userAgent: navigator.userAgent, clipboard: { writeText: copy } })
    const wrapper = await mountPanel()

    expect(wrapper.get('[data-test="prop-provider"]').text()).toBe('Codex')
    expect(wrapper.get('[data-test="codex-resume-command"] code').text()).toBe(`codex resume ${id}`)
    await wrapper.get('[data-test="codex-resume-copy"]').trigger('click')
    await flushPromises()
    expect(copy).toHaveBeenCalledWith(`codex resume ${id}`)
    expect(wrapper.get('[data-test="codex-resume-feedback"]').text()).toBe('Comando copiado')
  })

  it('separa o painel da conversa com a borda forte à esquerda', async () => {
    const wrapper = await mountPanel()

    const classes = wrapper.get('[data-test="details-panel"]').classes()
    expect(classes).toContain('border-l')
    expect(classes).toContain('border-line-strong')
    expect(classes).not.toContain('border-line')
  })

  it('a linha Plano saiu das propriedades: ficam Agrupador e Etiquetas por último e os botões do plano na seção Plano', async () => {
    const wrapper = await mountPanel()

    const props = wrapper.find('[data-test="details-properties"]')
    expect(props.find('[data-test="prop-plan"]').exists()).toBe(false)
    const labels = props.findAll('dt').map((dt) => dt.text())
    expect(labels).not.toContain('Plano')
    expect(labels.slice(-2)).toEqual(['Agrupador', 'Etiquetas'])
    expect(props.find('[data-test="prop-group"]').exists()).toBe(true)
    expect(props.find('[data-test="prop-labels"]').exists()).toBe(true)
  })

  it('divide as propriedades em sessão e ambiente, nessa ordem', async () => {
    const wrapper = await mountPanel()

    const groups = wrapper.find('[data-test="details-properties"]').findAll('dl')
    expect(groups).toHaveLength(2)
    expect(groups[0].findAll('dt').map((dt) => dt.text())).toEqual(['Estado', 'Provedor', 'Turnos', 'Início', 'Última atividade'])
    expect(groups[1].findAll('dt').map((dt) => dt.text())).toEqual(['Projeto', 'Branch', 'Contexto', 'Agrupador', 'Etiquetas'])
    expect(groups[0].find('[data-test="prop-state"]').exists()).toBe(true)
    expect(groups[1].find('[data-test="prop-group"]').exists()).toBe(true)
  })

  it('numa conversa sem projeto não mostra a linha Branch nem a seção Plano', async () => {
    const projects = useProjectsStore(pinia)
    projects.projects = [makeProject({ id: 1, name: 'Sem projeto', kind: 'scratch' })]
    const wrapper = await mountPanel()

    const labels = wrapper.find('[data-test="details-properties"]').findAll('dt').map((dt) => dt.text())
    expect(labels).toContain('Projeto')
    expect(labels).not.toContain('Branch')
    expect(wrapper.find('[data-test="prop-branch"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('sem repositório git')
    expect(wrapper.find('[data-test="details-plan"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="prop-plan"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Escolher plano')
  })

  it('num projeto comum mostra a linha Branch e o seletor de plano', async () => {
    const wrapper = await mountPanel()

    expect(wrapper.find('[data-test="prop-branch"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="details-plan"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('Escolher plano')
  })

  it('com worktree, a linha Worktree fica entre Branch e Contexto', async () => {
    useSessionsStore(pinia).setForProject(1, [makeSession({
      session_id: 's1', worktree_name: 'melhorias', worktree_path: '/p/.claude/worktrees/melhorias',
      display_state: 'waiting', state: 'idle',
    })])
    const wrapper = await mountPanel()

    const groups = wrapper.find('[data-test="details-properties"]').findAll('dl')
    expect(groups[1].findAll('dt').map((dt) => dt.text()).slice(0, 4)).toEqual(['Projeto', 'Branch', 'Worktree', 'Contexto'])
  })

  it('mostra a seção Plano com a posição no título e o menu Mais ações do plano no rodapé, ao lado de Abrir plano', async () => {
    const plan = { path: '/p/plan.md', title: 'Plano X', total: 8, done: 3, current: { number: 4, title: 'Quarta' } }
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', display_state: 'running', plan })])
    const wrapper = await mountPanel({
      'GET /api/sessions/s1/plan': () => jsonResponse({
        link: 'auto', path: plan.path, plan,
        tasks: [{ number: 1, title: 'Primeira', done: true }, { number: 4, title: 'Quarta', done: false }, { number: 5, title: 'Quinta', done: false }],
      }),
    })
    const section = wrapper.find('[data-test="details-plan"]')
    expect(section.exists()).toBe(true)
    expect(section.find('h3').text()).toBe('Plano')
    expect(section.find('[data-test="plan-position"]').text()).toBe('4 de 8')
    expect(section.find('[data-test="plan-name"]').text()).toBe('Plano X')
    expect(section.find('[data-test="plan-strip"]').text()).not.toContain('4 de 8')
    expect(section.findAll('[data-test="plan-task"]').map((t) => t.attributes('data-status'))).toEqual(['done', 'current', 'queued'])
    const footer = section.find('[data-test="plan-footer"]')
    expect(footer.find('[data-test="plan-open"]').text()).toBe('Abrir plano')
    expect(footer.find('[data-test="plan-more"]').attributes('aria-label')).toBe('Mais ações do plano: trocar ou desligar')
    expect(footer.findAll('button').map((b) => b.text())).not.toContain('Desligar')
    expect(wrapper.findAll('[data-test="prop-plan"]')).toHaveLength(1)
    expect(footer.find('[data-test="prop-plan"]').text()).not.toContain('Plano X')
  })

  it('a posição do plano acrescenta "· parado" quando nada roda a conversa e sai sem plano visível', async () => {
    const plan = { path: '/p/plan.md', title: 'Plano X', total: 8, done: 3, current: { number: 4, title: 'Quarta' } }
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', display_state: 'waiting', state: 'idle', cli_running: false, plan })])
    const stopped = await mountPanel()
    expect(stopped.find('[data-test="plan-position"]').text()).toBe('4 de 8 · parado')

    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', plan: null })])
    const none = await mountPanel()
    expect(none.find('[data-test="plan-position"]').exists()).toBe(false)
  })

  it('a ordem do painel é Plano, Resumo, Propriedades e Alterações', async () => {
    const plan = { path: '/p/plan.md', title: 'Plano X', total: 8, done: 3, current: { number: 4, title: 'Quarta' } }
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', display_state: 'running', plan })])
    const wrapper = await mountPanel()

    const body = wrapper.get('[data-test="details-body"]').element
    const order = Array.from(body.children).map((e) => e.getAttribute('data-test')).filter(Boolean)
    expect(order).toEqual(['details-plan', 'details-digest', 'details-properties', 'details-changes'])
  })

  // Content marked sr-only (position: absolute) inside the scrolling body must stay inside it;
  // otherwise it stretches the page and the whole window scrolls (seen on 1080p screens).
  it('o corpo rolável é o bloco de contenção do que tem posição absoluta', async () => {
    const wrapper = await mountPanel()

    const body = wrapper.find('[data-test="details-body"]')
    expect(body.classes()).toEqual(expect.arrayContaining(['overflow-y-auto', 'relative']))
  })

  it('sem plano visível, a seção Plano continua com o estado e o botão de escolher', async () => {
    const wrapper = await mountPanel()
    const section = wrapper.find('[data-test="details-plan"]')
    expect(section.exists()).toBe(true)
    expect(section.find('[data-test="plan-strip"]').exists()).toBe(false)
    expect(section.find('[data-test="prop-plan"]').text()).toContain('Nenhum')
    expect(section.text()).toContain('Escolher plano…')
  })

  it('mostra as propriedades da conversa', async () => {
    const wrapper = await mountPanel()

    expect(wrapper.find('[data-test="prop-state"]').text()).toContain('Sua vez')
    expect(wrapper.find('[data-test="prop-project"] a').attributes('href')).toBe('/projects/1')
    expect(wrapper.find('[data-test="prop-branch"]').text()).toContain('main')
    expect(wrapper.find('[data-test="prop-context"]').text()).toContain('42%')
    expect(wrapper.find('[data-test="prop-context"]').text()).toContain('84 mil')
    expect(wrapper.find('[data-test="prop-turns"]').text()).toContain('2')
  })

  it('a seção Contexto usa o ContextBreakdown no lugar da barra', async () => {
    const wrapper = await mountPanel()

    const section = wrapper.find('[data-test="prop-context"]')
    const breakdown = section.find('[data-test="ctx-root"]')
    expect(breakdown.exists()).toBe(true)
    expect(breakdown.attributes('data-variant')).toBe('panel')
    expect(section.find('[data-test="ctx-percent"]').text()).toBe('42% usado')
    expect(section.findAll('[data-test="ctx-row"]').map((r) => r.text()).join(' ')).toContain('Messages')
    // The breakdown takes the whole width, under the "Contexto" label, not the narrow value column.
    const label = wrapper.findAll('dt').find((dt) => dt.text() === 'Contexto')!
    expect(label.classes()).toContain('col-span-2')
    expect(section.classes()).toContain('col-span-2')
    expect(section.element.previousElementSibling).toBe(label.element)
    // The old bar and "N% · X de Y" line are gone.
    expect(section.find('span.bg-primary').exists()).toBe(false)
    // Detail lists start closed.
    expect(section.find('[data-test="ctx-toggle"]').attributes('aria-expanded')).toBe('false')
  })

  it('sem contexto a seção continua "Desconhecido" e não pede o detalhamento', async () => {
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', context: null, display_state: 'waiting', state: 'idle' })])
    const requested = vi.fn()
    const wrapper = await mountPanel({ 'GET /api/sessions/s1/context': () => { requested(); return jsonResponse(CONTEXT_RESPONSE) } })

    expect(wrapper.find('[data-test="prop-context"]').text()).toBe('Desconhecido')
    expect(wrapper.find('[data-test="ctx-root"]').exists()).toBe(false)
    expect(requested).not.toHaveBeenCalled()
  })

  it('Branch mostra o estado de sincronização de cada repositório, menos na worktree', async () => {
    useGitStore(pinia).set(1, [makeGitRepo({ behind: 3, upstream: 'origin/main' })])
    const wrapper = await mountPanel()
    expect(wrapper.find('[data-test="prop-branch"] [data-test="prop-branch-sync"]').text()).toContain('3 commits para baixar de origin/main')

    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', worktree_name: 'melhorias', git_branch: 'worktree-melhorias' })])
    const inWorktree = await mountPanel()
    expect(inWorktree.find('[data-test="prop-branch-sync"]').exists()).toBe(false)
  })

  describe('Branch com vários repositórios', () => {
    const repo = (rel: string, overrides = {}) => makeGitRepo({ path: `/home/vi/dev/loja-online/${rel}`, rel_path: rel, branch: `b-${rel}`, ...overrides })
    const three = () => useGitStore(pinia).set(1, [repo('api'), repo('web'), repo('docs')])

    it('com um repositório não mostra o botão de alternância', async () => {
      const wrapper = await mountPanel()

      expect(wrapper.find('[data-test="prop-branch-toggle"]').exists()).toBe(false)
      expect(wrapper.find('[data-test="prop-branch-more"]').exists()).toBe(false)
    })

    it('vem recolhido: só o primeiro repositório e o botão com a contagem dos demais', async () => {
      three()
      const wrapper = await mountPanel()

      const branch = wrapper.get('[data-test="prop-branch"]')
      expect(branch.text()).toContain('api · b-api')
      expect(branch.text()).not.toContain('web · b-web')
      expect(branch.text()).not.toContain('docs · b-docs')
      const toggle = wrapper.get('[data-test="prop-branch-toggle"]')
      expect(toggle.attributes('type')).toBe('button')
      expect(toggle.attributes('aria-expanded')).toBe('false')
      expect(toggle.text()).toContain('+ 2 repositórios')
      expect(wrapper.find('[data-test="prop-branch-more"]').exists()).toBe(false)
    })

    it('usa o singular com um repositório escondido', async () => {
      useGitStore(pinia).set(1, [repo('api'), repo('web')])
      const wrapper = await mountPanel()

      expect(wrapper.get('[data-test="prop-branch-toggle"]').text()).toContain('+ 1 repositório')
      expect(wrapper.get('[data-test="prop-branch-toggle"]').text()).not.toContain('repositórios')
    })

    it('clicar expande todos os repositórios e clicar de novo recolhe', async () => {
      three()
      const wrapper = await mountPanel()
      const toggle = wrapper.get('[data-test="prop-branch-toggle"]')

      await toggle.trigger('click')
      expect(toggle.attributes('aria-expanded')).toBe('true')
      expect(toggle.text()).toContain('menos')
      const more = wrapper.get('[data-test="prop-branch-more"]')
      expect(toggle.attributes('aria-controls')).toBe(more.attributes('id'))
      expect(more.text()).toContain('web · b-web')
      expect(more.text()).toContain('docs · b-docs')
      expect(wrapper.get('[data-test="prop-branch"]').text()).toContain('api · b-api')

      await toggle.trigger('click')
      expect(toggle.attributes('aria-expanded')).toBe('false')
      expect(toggle.text()).toContain('+ 2 repositórios')
      expect(wrapper.find('[data-test="prop-branch-more"]').exists()).toBe(false)
    })

    it('os repositórios escondidos também mostram a sincronização quando expandidos', async () => {
      useGitStore(pinia).set(1, [repo('api'), repo('web', { behind: 2, upstream: 'origin/main' })])
      const wrapper = await mountPanel()
      expect(wrapper.get('[data-test="prop-branch"]').text()).not.toContain('para baixar')

      await wrapper.get('[data-test="prop-branch-toggle"]').trigger('click')

      expect(wrapper.get('[data-test="prop-branch-more"] [data-test="prop-branch-sync"]').text()).toContain('2 commits para baixar de origin/main')
    })

    it('avisa no botão quando um repositório escondido precisa de atenção, mas não quando só o primeiro precisa', async () => {
      useGitStore(pinia).set(1, [repo('api', { behind: 1, upstream: 'origin/main' }), repo('web')])
      const quiet = await mountPanel()
      expect(quiet.find('[data-test="prop-branch-attention"]').exists()).toBe(false)

      useGitStore(pinia).set(1, [repo('api'), repo('web', { behind: 1, upstream: 'origin/main' })])
      const behind = await mountPanel()
      expect(behind.find('[data-test="prop-branch-attention"]').exists()).toBe(true)
      await behind.get('[data-test="prop-branch-toggle"]').trigger('click')
      expect(behind.find('[data-test="prop-branch-attention"]').exists()).toBe(false)

      useGitStore(pinia).set(1, [repo('api'), repo('web', { error: 'falhou' })])
      expect((await mountPanel()).find('[data-test="prop-branch-attention"]').exists()).toBe(true)
    })

    it('volta a recolher ao trocar de conversa', async () => {
      three()
      useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1' }), makeSession({ session_id: 's2' })])
      const wrapper = await mountPanel({
        'GET /api/sessions/s2/changes': () => jsonResponse(changes),
        'GET /api/sessions/s2/digest': () => jsonResponse(null),
        'GET /api/sessions/s2/plan': () => jsonResponse({ link: 'auto', path: null, plan: null, tasks: [] }),
      })
      await wrapper.get('[data-test="prop-branch-toggle"]').trigger('click')
      expect(wrapper.find('[data-test="prop-branch-more"]').exists()).toBe(true)

      await wrapper.setProps({ sessionId: 's2' })
      await flushPromises()

      expect(wrapper.get('[data-test="prop-branch-toggle"]').attributes('aria-expanded')).toBe('false')
      expect(wrapper.find('[data-test="prop-branch-more"]').exists()).toBe(false)
    })

    it('na worktree a linha não muda e não tem botão', async () => {
      three()
      useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', worktree_name: 'melhorias', git_branch: 'worktree-melhorias' })])
      const wrapper = await mountPanel()

      expect(wrapper.get('[data-test="prop-branch"]').text()).toContain('worktree-melhorias')
      expect(wrapper.find('[data-test="prop-branch-toggle"]').exists()).toBe(false)
    })
  })

  it('Detalhes mostra a linha Worktree com o caminho na dica e o branch da sessão', async () => {
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', worktree_name: 'melhorias', worktree_path: '/p/.claude/worktrees/melhorias', git_branch: 'worktree-melhorias' })])
    const wrapper = await mountPanel()

    const prop = wrapper.find('[data-test="prop-worktree"]')
    expect(prop.text()).toContain('melhorias')
    expect(prop.find('[title]').attributes('title')).toBe('/p/.claude/worktrees/melhorias')
    expect(wrapper.find('[data-test="prop-branch"]').text()).toContain('worktree-melhorias')
    expect(wrapper.find('[data-test="prop-branch"]').text()).not.toContain('main')
  })

  it('sem worktree, Detalhes não mostra a linha Worktree', async () => {
    const wrapper = await mountPanel()

    expect(wrapper.find('[data-test="prop-worktree"]').exists()).toBe(false)
  })

  it('lista os arquivos alterados e abre o diff de um deles', async () => {
    const wrapper = await mountPanel({
      'GET /api/projects/1/diff?repo=.&file=a.py': () => jsonResponse({ diff: '@@ -1 +1 @@\n-a\n+b\n', truncated: false }),
    })

    const file = wrapper.find('[data-test="changed-file"]')
    expect(file.text()).toContain('a.py')
    expect(file.text()).toContain('+3')
    await file.trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-test="details-properties"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="details-diff"]').text()).toContain('a.py')

    await wrapper.find('[data-test="diff-back"]').trigger('click')
    expect(wrapper.find('[data-test="details-properties"]').exists()).toBe(true)
  })

  it('abre o diff de uma edição pedida pela conversa', async () => {
    const wrapper = await mountPanel()
    useChangesPanelStore(pinia).open('s1', {
      type: 'tool', id: 't1', tool_use_id: 't1', name: 'Edit',
      input: { file_path: '/x/b.py', old_string: 'a', new_string: 'b' }, result: null,
    } as never)
    await flushPromises()

    expect(wrapper.find('[data-test="details-diff"]').text()).toContain('/x/b.py')
    await wrapper.find('[data-test="diff-back"]').trigger('click')
    expect(useChangesPanelStore(pinia).edit).toBeNull()
  })

  describe('abas Detalhes e Terminal', () => {
    it('mostra a lista de abas com Detalhes selecionada por padrão', async () => {
      const wrapper = await mountPanel()

      expect(wrapper.get('[role="tablist"]').findAll('[role="tab"]')).toHaveLength(3)
      const details = wrapper.get('[data-test="details-tab-details"]')
      const terminal = wrapper.get('[data-test="details-tab-terminal"]')
      expect(details.text()).toBe('Detalhes')
      expect(terminal.text()).toBe('Terminal')
      expect(details.attributes('aria-selected')).toBe('true')
      expect(terminal.attributes('aria-selected')).toBe('false')
      expect(wrapper.find('[data-test="details-properties"]').exists()).toBe(true)
      expect(wrapper.find('[data-test="terminal-pane"]').exists()).toBe(false)
    })

    it('trocar para Terminal mostra o terminal da sessão no lugar das propriedades e avisa quem usa o painel', async () => {
      const wrapper = await mountPanel()

      await wrapper.get('[data-test="details-tab-terminal"]').trigger('click')
      await flushPromises()

      expect(wrapper.emitted('update:tab')).toEqual([['terminal']])
      expect(wrapper.get('[data-test="details-tab-terminal"]').attributes('aria-selected')).toBe('true')
      expect(wrapper.find('[data-test="details-properties"]').exists()).toBe(false)
      expect(wrapper.find('[data-test="details-changes"]').exists()).toBe(false)
      expect(wrapper.get('[data-test="terminal-pane"]').attributes('data-session')).toBe('s1')

      await wrapper.get('[data-test="details-tab-details"]').trigger('click')
      expect(wrapper.emitted('update:tab')?.[1]).toEqual(['details'])
      expect(wrapper.find('[data-test="terminal-pane"]').exists()).toBe(false)
      expect(wrapper.find('[data-test="details-properties"]').exists()).toBe(true)
    })

    it('clicar na aba Terminal é um gesto que pede para abrir o shell; a aba lembrada não', async () => {
      const remembered = await mountPanel({}, { tab: 'terminal' })
      await flushPromises()
      expect(useTerminalStore(pinia).takeOpenRequest('s1')).toBe(false)
      remembered.unmount()

      const wrapper = await mountPanel()
      await wrapper.get('[data-test="details-tab-terminal"]').trigger('click')
      expect(useTerminalStore(pinia).takeOpenRequest('s1')).toBe(true)
    })

    it('trocar para Detalhes não pede o terminal', async () => {
      const wrapper = await mountPanel({}, { tab: 'terminal' })
      await wrapper.get('[data-test="details-tab-details"]').trigger('click')
      expect(useTerminalStore(pinia).takeOpenRequest('s1')).toBe(false)
    })

    it('abre direto na aba pedida pela prop tab e acompanha as mudanças dela', async () => {
      const wrapper = await mountPanel({}, { tab: 'terminal' })
      await flushPromises()
      expect(wrapper.find('[data-test="terminal-pane"]').exists()).toBe(true)

      await wrapper.setProps({ tab: 'details' })
      expect(wrapper.find('[data-test="terminal-pane"]').exists()).toBe(false)
      expect(wrapper.get('[data-test="details-tab-details"]').attributes('aria-selected')).toBe('true')
    })

    it('as setas movem a seleção entre as abas', async () => {
      const wrapper = await mountPanel()
      await wrapper.get('[data-test="details-tab-details"]').trigger('keydown', { key: 'ArrowRight' })
      await flushPromises()
      expect(wrapper.emitted('update:tab')).toEqual([['terminal']])
      await wrapper.get('[data-test="details-tab-terminal"]').trigger('keydown', { key: 'ArrowLeft' })
      expect(wrapper.emitted('update:tab')?.[1]).toEqual(['details'])
    })

    it('o modo diff fica escondido na aba Terminal e volta com Detalhes', async () => {
      const wrapper = await mountPanel({
        'GET /api/projects/1/diff?repo=.&file=a.py': () => jsonResponse({ diff: '', truncated: false }),
      })
      await wrapper.find('[data-test="changed-file"]').trigger('click')
      await flushPromises()
      expect(wrapper.find('[data-test="diff-back"]').exists()).toBe(true)
      expect(wrapper.find('[role="tablist"]').exists()).toBe(false)

      await wrapper.setProps({ tab: 'terminal' })
      await flushPromises()
      expect(wrapper.find('[data-test="diff-back"]').exists()).toBe(false)
      expect(wrapper.find('[data-test="diff-expand"]').exists()).toBe(false)
      expect(wrapper.find('[data-test="details-diff"]').exists()).toBe(false)
      expect(wrapper.find('[role="tablist"]').exists()).toBe(true)
      expect(wrapper.find('[data-test="terminal-pane"]').exists()).toBe(true)

      await wrapper.setProps({ tab: 'details' })
      expect(wrapper.find('[data-test="details-diff"]').exists()).toBe(true)
    })

    it('uma edição pedida pela conversa leva o painel de volta à aba Detalhes', async () => {
      const wrapper = await mountPanel({}, { tab: 'terminal' })
      await flushPromises()
      useChangesPanelStore(pinia).open('s1', {
        type: 'tool', id: 't1', tool_use_id: 't1', name: 'Edit',
        input: { file_path: '/x/b.py', old_string: 'a', new_string: 'b' }, result: null,
      } as never)
      await flushPromises()

      // Shows the diff without announcing a choice of tab (the owner would remember it).
      expect(wrapper.emitted('update:tab')).toBeUndefined()
      expect(wrapper.find('[data-test="terminal-pane"]').exists()).toBe(false)
      expect(wrapper.find('[data-test="details-diff"]').text()).toContain('/x/b.py')
    })
  })

  describe('aba Git', () => {
    const REPOS = [
      makeRepoDetails({ path: '/home/vi/dev/loja-online', rel_path: '.', branch: 'main' }),
      makeRepoDetails({ path: '/home/vi/dev/loja-online/.claude/worktrees/ajuste', rel_path: '.claude/worktrees/ajuste', branch: 'fix/ajuste' }),
    ]
    const details = (limit = false, repos = REPOS) => ({ 'GET /api/projects/1/git/details': () => jsonResponse({ repos, limit_reached: limit }) })
    const repoPaths = (wrapper: Awaited<ReturnType<typeof mountPanel>>) => wrapper.findAll('[data-test="scm-repo"]').map((r) => r.attributes('data-repo'))
    function inWorktree() {
      useSessionsStore(pinia).setForProject(1, [makeSession({
        session_id: 's1', worktree_name: 'ajuste', worktree_path: '/home/vi/dev/loja-online/.claude/worktrees/ajuste',
      })])
    }

    it('fica depois do Terminal e mostra o mesmo painel do projeto, com todos os repositórios', async () => {
      const wrapper = await mountPanel(details())
      const tabs = wrapper.get('[role="tablist"]').findAll('[role="tab"]')
      expect(tabs.map((t) => t.text())).toEqual(['Detalhes', 'Terminal', 'Git'])

      await wrapper.get('[data-test="details-tab-git"]').trigger('click')
      await flushPromises()
      expect(wrapper.emitted('update:tab')).toEqual([['git']])
      expect(wrapper.get('[data-test="details-tab-git"]').attributes('aria-selected')).toBe('true')
      expect(wrapper.find('[data-test="details-properties"]').exists()).toBe(false)
      expect(wrapper.find('[data-test="terminal-pane"]').exists()).toBe(false)
      expect(wrapper.find('[data-test="git-panel"]').exists()).toBe(true)
      expect(repoPaths(wrapper)).toHaveLength(2)
      expect(wrapper.find('[data-test="git-focus"]').exists()).toBe(false)
    })

    it('o painel aponta para a aba Git e as setas percorrem as três abas', async () => {
      const wrapper = await mountPanel(details(), { tab: 'git' })
      await flushPromises()
      const panel = wrapper.get('[role="tabpanel"]')
      expect(panel.attributes('aria-labelledby')).toBe('details-tab-git')
      expect(wrapper.get('#details-tab-git').attributes('aria-controls')).toBe(panel.attributes('id'))
      expect(wrapper.get('[data-test="details-tab-git"]').attributes('tabindex')).toBe('0')
      expect(wrapper.get('[data-test="details-tab-details"]').attributes('tabindex')).toBe('-1')

      await wrapper.get('[data-test="details-tab-git"]').trigger('keydown', { key: 'ArrowRight' })
      expect(wrapper.emitted('update:tab')).toEqual([['details']])
      await wrapper.setProps({ tab: 'terminal' })
      await wrapper.get('[data-test="details-tab-terminal"]').trigger('keydown', { key: 'ArrowRight' })
      expect(wrapper.emitted('update:tab')?.[1]).toEqual(['git'])
    })

    it('os painéis de Detalhes e Terminal seguem apontando para a própria aba', async () => {
      const wrapper = await mountPanel(details())
      expect(wrapper.get('[role="tabpanel"]').attributes('aria-labelledby')).toBe('details-tab-details')
      await wrapper.setProps({ tab: 'terminal' })
      expect(wrapper.get('[role="tabpanel"]').attributes('aria-labelledby')).toBe('details-tab-terminal')
    })

    it('numa conversa de worktree abre filtrada nela, com Ver todos', async () => {
      inWorktree()
      const wrapper = await mountPanel(details(), { tab: 'git' })
      await flushPromises()
      expect(repoPaths(wrapper)).toEqual(['/home/vi/dev/loja-online/.claude/worktrees/ajuste'])
      expect(wrapper.find('[data-test="git-focus"]').exists()).toBe(true)

      await wrapper.get('[data-test="git-focus-all"]').trigger('click')
      expect(repoPaths(wrapper)).toHaveLength(2)
    })

    it('ao trocar de conversa a aba volta a focar a worktree da nova', async () => {
      inWorktree()
      const wrapper = await mountPanel(details(), { tab: 'git' })
      await flushPromises()
      await wrapper.get('[data-test="git-focus-all"]').trigger('click')
      expect(repoPaths(wrapper)).toHaveLength(2)

      useSessionsStore(pinia).setForProject(1, [
        makeSession({ session_id: 's1', worktree_name: 'ajuste', worktree_path: '/home/vi/dev/loja-online/.claude/worktrees/ajuste' }),
        makeSession({ session_id: 's2' }),
      ])
      await wrapper.setProps({ sessionId: 's2' })
      await flushPromises()
      expect(repoPaths(wrapper)).toHaveLength(2)
      expect(wrapper.find('[data-test="git-focus"]').exists()).toBe(false)
    })

    it('avisa quando o projeto não tem repositório e quando passa do limite de 50', async () => {
      const empty = await mountPanel(details(false, []), { tab: 'git' })
      await flushPromises()
      expect(empty.text()).toContain('sem repositório git')
      expect(empty.find('[data-test="repo-limit"]').exists()).toBe(false)
      empty.unmount()

      const limited = await mountPanel(details(true), { tab: 'git' })
      await flushPromises()
      expect(limited.get('[data-test="repo-limit"]').text()).toContain('50')
    })

    it('abre e fecha o acompanhamento do projeto ao montar e desmontar a aba', async () => {
      const wrapper = await mountPanel(details(), { tab: 'git' })
      await flushPromises()
      const store = (await import('../../../stores/gitDetails')).useGitDetailsStore(pinia)
      const close = vi.spyOn(store, 'close')
      await wrapper.setProps({ tab: 'details' })
      expect(close).toHaveBeenCalledWith(1)
    })

    it('numa conversa de Sem projeto a aba não aparece, nem se for a lembrada', async () => {
      useProjectsStore(pinia).projects = [makeProject({ id: 1, name: 'Sem projeto', kind: 'scratch' })]
      const wrapper = await mountPanel(details(), { tab: 'git' })
      await flushPromises()
      expect(wrapper.find('[data-test="details-tab-git"]').exists()).toBe(false)
      expect(wrapper.findAll('[role="tab"]')).toHaveLength(2)
      expect(wrapper.get('[data-test="details-tab-details"]').attributes('aria-selected')).toBe('true')
      expect(wrapper.find('[data-test="git-panel"]').exists()).toBe(false)
      expect(wrapper.find('[data-test="details-properties"]').exists()).toBe(true)
      expect(wrapper.get('[role="tabpanel"]').attributes('aria-labelledby')).toBe('details-tab-details')
    })

    it('o diff de Detalhes não aparece na aba Git e volta com Detalhes', async () => {
      const wrapper = await mountPanel({
        ...details(),
        'GET /api/projects/1/diff?repo=.&file=a.py': () => jsonResponse({ diff: '', truncated: false }),
      })
      await wrapper.find('[data-test="changed-file"]').trigger('click')
      await flushPromises()
      expect(wrapper.find('[data-test="diff-back"]').exists()).toBe(true)

      await wrapper.setProps({ tab: 'git' })
      await flushPromises()
      expect(wrapper.find('[data-test="diff-back"]').exists()).toBe(false)
      expect(wrapper.find('[data-test="details-diff"]').exists()).toBe(false)
      expect(wrapper.find('[data-test="git-panel"]').exists()).toBe(true)

      await wrapper.setProps({ tab: 'details' })
      expect(wrapper.find('[data-test="details-diff"]').exists()).toBe(true)
    })

    it('uma edição pedida pela conversa leva o painel de Git de volta a Detalhes', async () => {
      const wrapper = await mountPanel(details(), { tab: 'git' })
      await flushPromises()
      useChangesPanelStore(pinia).open('s1', {
        type: 'tool', id: 't1', tool_use_id: 't1', name: 'Edit',
        input: { file_path: '/x/b.py', old_string: 'a', new_string: 'b' }, result: null,
      } as never)
      await flushPromises()
      expect(wrapper.emitted('update:tab')).toBeUndefined()
      expect(wrapper.find('[data-test="git-panel"]').exists()).toBe(false)
      expect(wrapper.find('[data-test="details-diff"]').text()).toContain('/x/b.py')
    })

    it('na aba Git o painel pode ser alargado, e voltar à largura normal ao sair da aba', async () => {
      const wrapper = await mountPanel(details(), { tab: 'git' })
      await flushPromises()
      const expand = wrapper.get('[data-test="git-expand"]')
      expect(expand.attributes('aria-pressed')).toBe('false')
      await expand.trigger('click')
      expect(wrapper.get('[data-test="details-panel"]').attributes('data-wide')).toBe('true')
      expect(wrapper.get('[data-test="git-expand"]').attributes('aria-pressed')).toBe('true')

      await wrapper.get('[data-test="details-tab-details"]').trigger('click')
      expect(wrapper.get('[data-test="details-panel"]').attributes('data-wide')).toBe('false')
      await wrapper.get('[data-test="details-tab-git"]').trigger('click')
      expect(wrapper.get('[data-test="details-panel"]').attributes('data-wide')).toBe('false')
    })

    it('no modo drawer a aba Git não oferece alargar (a gaveta já ocupa a largura)', async () => {
      const wrapper = await mountPanel(details(), { tab: 'git', drawer: true })
      await flushPromises()
      expect(wrapper.find('[data-test="git-expand"]').exists()).toBe(false)
      expect(wrapper.find('[data-test="git-panel"]').exists()).toBe(true)
    })

    it('não deixa o conteúdo estourar na horizontal', async () => {
      const wrapper = await mountPanel(details(), { tab: 'git' })
      await flushPromises()
      const body = wrapper.get('[data-test="details-body"]')
      expect(body.classes()).toContain('overflow-y-auto')
      expect(body.classes()).toContain('overflow-x-hidden')
    })
  })

  it('alarga e volta com o botão de expandir', async () => {
    const wrapper = await mountPanel({
      'GET /api/projects/1/diff?repo=.&file=a.py': () => jsonResponse({ diff: '', truncated: false }),
    })
    await wrapper.find('[data-test="changed-file"]').trigger('click')
    await flushPromises()

    const expand = wrapper.find('[data-test="diff-expand"]')
    expect(expand.find('svg').exists()).toBe(true)
    expect(expand.text()).toBe('')
    expect(wrapper.find('[data-test="diff-back"]').find('svg').exists()).toBe(true)
    expect(wrapper.find('[data-test="diff-back"]').text()).toBe('Voltar')
    await expand.trigger('click')
    expect(wrapper.find('[data-test="details-panel"]').attributes('data-wide')).toBe('true')
    await expand.trigger('click')
    expect(wrapper.find('[data-test="details-panel"]').attributes('data-wide')).toBe('false')
  })

  it('mostra o erro só na seção de alterações e tenta de novo', async () => {
    let calls = 0
    const wrapper = await mountPanel({
      'GET /api/sessions/s1/changes': () => (++calls === 1 ? jsonResponse({ detail: 'Falhou.' }, 500) : jsonResponse(changes)),
    })

    expect(wrapper.find('[data-test="changes-error"]').text()).toContain('Falhou.')
    expect(wrapper.find('[data-test="details-properties"]').exists()).toBe(true)
    await wrapper.find('[data-test="changes-retry"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="changed-file"]').exists()).toBe(true)
  })

  describe('lista de alterações da conversa', () => {
    const repo = (files: Array<{ rel: string; added: number | null; removed: number | null }>, rel_path = '.') => ({
      path: `/home/vi/dev/loja-online/${rel_path}`, rel_path, branch: 'main', detached: false, head: 'abc',
      files: files.map((f) => ({ path: `/home/vi/dev/loja-online/${f.rel}`, rel_path: f.rel, added: f.added, removed: f.removed, uncommitted: true })),
    })
    const turnResult = (seq: number) => makeEvent('turn.result', { subtype: 'success', is_error: false, duration_ms: 1, total_cost_usd: 0 }, seq)

    it('soma os arquivos de todos os repositórios no total "+N −N"', async () => {
      const wrapper = await mountPanel({
        'GET /api/sessions/s1/changes': () => jsonResponse({
          repos: [
            repo([{ rel: 'a.py', added: 3, removed: 1 }, { rel: 'b.py', added: 4, removed: 2 }]),
            repo([{ rel: 'c.py', added: null, removed: null }, { rel: 'd.py', added: 5, removed: 0 }], 'api'),
          ],
        }),
      })
      const total = wrapper.find('#changes-title').text()
      expect(total).toContain('+12')
      expect(total).toContain('−3')
    })

    it('busca a lista de novo quando um turno termina', async () => {
      let calls = 0
      const wrapper = await mountPanel({
        'GET /api/sessions/s1/changes': () => {
          calls += 1
          return jsonResponse({ repos: [repo(calls === 1 ? [{ rel: 'a.py', added: 1, removed: 0 }] : [{ rel: 'a.py', added: 1, removed: 0 }, { rel: 'novo.py', added: 7, removed: 2 }])] })
        },
      })
      expect(calls).toBe(1)
      expect(wrapper.findAll('[data-test="changed-file"]')).toHaveLength(1)

      useConversationStore(pinia).receive(turnResult(1))
      await flushPromises()
      expect(calls).toBe(2)
      expect(wrapper.findAll('[data-test="changed-file"]')).toHaveLength(2)
      expect(wrapper.find('#changes-title').text()).toContain('+8')
    })

    it('atualiza a lista depois de uma edição do Codex sem esperar o fim do turno', async () => {
      useSessionsStore(pinia).setForProject(1, [makeSession({ provider: 'codex' })])
      let calls = 0
      const wrapper = await mountPanel({
        'GET /api/sessions/s1/changes': () => {
          calls++
          return jsonResponse({ repos: calls === 1 ? [] : [repo([{ rel: 'novo.py', added: 2, removed: 0 }])] })
        },
      })
      const store = useConversationStore(pinia)
      const item = {
        id: 'codex-edit:0', type: 'tool', name: 'Codex: alterações em arquivos',
        tool_use_id: 'codex-edit', input: { changes: [{ path: 'novo.py' }] }, result: null,
      }
      store.receive(makeEvent('item.upsert', item, 1))
      await flushPromises()
      expect(calls).toBe(1)
      store.receive(makeEvent('item.upsert', { ...item, result: { is_error: false } }, 2))
      await vi.waitFor(() => expect(wrapper.find('[data-test="changed-file"]').text()).toContain('novo.py'))
      expect(calls).toBe(2)
    })

    it('ignora a resposta mais antiga que chega depois da mais nova', async () => {
      const resolvers: Array<(r: Response) => void> = []
      let calls = 0
      const wrapper = await mountPanel({
        'GET /api/sessions/s1/changes': () => {
          calls += 1
          if (calls === 1) return jsonResponse({ repos: [repo([{ rel: 'inicial.py', added: 1, removed: 0 }])] })
          return new Promise<Response>((resolve) => { resolvers.push(resolve) }) as unknown as Response
        },
      })
      const store = useConversationStore(pinia)
      store.receive(turnResult(1))
      await flushPromises()
      store.receive(turnResult(2))
      await flushPromises()
      expect(resolvers).toHaveLength(2)

      resolvers[1]!(jsonResponse({ repos: [repo([{ rel: 'novo.py', added: 9, removed: 0 }])] }))
      await flushPromises()
      resolvers[0]!(jsonResponse({ repos: [repo([{ rel: 'velho.py', added: 2, removed: 0 }])] }))
      await flushPromises()

      const names = wrapper.findAll('[data-test="changed-file"]').map((f) => f.text())
      expect(names).toHaveLength(1)
      expect(names[0]).toContain('novo.py')
      expect(wrapper.find('#changes-title').text()).toContain('+9')
    })
  })
})
