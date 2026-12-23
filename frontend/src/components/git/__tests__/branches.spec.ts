import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import { createAppRouter } from '../../../router'
import { jsonResponse, makeGitRepo, makeProject, makeRepoDetails, makeSession, routeFetch } from '../../../test/factories'
import { useProjectsStore } from '../../../stores/projects'
import { useSessionsStore } from '../../../stores/sessions'
import { useGitStore } from '../../../stores/git'
import { setSectionOpened } from '../../../sidebarCollapse'

vi.mock('../../../api/socket', () => ({
  useEventSocket: () => ({ status: { value: 'connected' }, onSession: () => () => {}, onReconnect: () => () => {}, onOpen: () => () => {} }),
}))

import AppSidebar from '../../sidebar/AppSidebar.vue'
import ConversationHeader from '../../conversation/ConversationHeader.vue'
import ProjectView from '../../../views/ProjectView.vue'
import NewProjectView from '../../../views/NewProjectView.vue'

enableAutoUnmount(afterEach)
let pinia: Pinia
beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  const projects = useProjectsStore(pinia)
  projects.projects = [
    makeProject({ id: 1, name: 'loja' }),
    makeProject({ id: 2, name: 'solta', path: '/p2' }),
    makeProject({ id: 3, name: 'nada', path: '/p3' }),
  ]
  projects.loaded = true
  const git = useGitStore(pinia)
  git.set(1, [makeGitRepo({ rel_path: '.', branch: 'main' }), makeGitRepo({ rel_path: 'api', branch: 'feat/x' }), makeGitRepo({ rel_path: 'web', branch: null, error: 'x' })])
  git.set(2, [makeGitRepo({ branch: null, detached: true, head: 'abc1234' })])
  git.set(3, [])
})
afterEach(() => vi.unstubAllGlobals())

describe('branches no menu lateral', () => {
  it('mostra a branch do primeiro repositório, HEAD solto e projeto sem git', () => {
    // "loja" has an open conversation (listed under "Em andamento"); the others sit in "Outros projetos", opened here.
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', project_id: 1 })])
    setSectionOpened('others', true)
    const w = mount(AppSidebar, { global: { plugins: [pinia, createAppRouter(createMemoryHistory())] } })
    expect(w.get('[data-test="project"] [data-test="project-branch"]').text()).toBe('main')
    const [solta, nada] = w.findAll('[data-test="other-project"]')
    expect(solta!.find('[data-test="other-project-branch"]').text()).toBe('HEAD solto, abc1234')
    expect(nada!.find('[data-test="other-project-branch"]').exists()).toBe(false)
    setSectionOpened('others', false)
  })
})

describe('branches no cabeçalho da conversa', () => {
  it('mostra uma branch por repositório', async () => {
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1' })])
    const router = createAppRouter(createMemoryHistory())
    await router.push('/sessions/s1')
    const w = mount(ConversationHeader, { props: { id: 's1' }, global: { plugins: [pinia, router] } })
    await flushPromises()
    expect(w.find('header').text()).toContain('main')
    expect(w.find('header').text()).toContain('api, feat/x')
    expect(w.get('[data-test="header-more-repos"]').attributes('title')).toBe('web, branch indisponível')
  })

  it('mostra a worktree no lugar do branch do projeto', async () => {
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', worktree_name: 'melhorias', worktree_path: '/p/.claude/worktrees/melhorias', git_branch: 'worktree-melhorias' })])
    const router = createAppRouter(createMemoryHistory())
    await router.push('/sessions/s1')
    const w = mount(ConversationHeader, { props: { id: 's1' }, global: { plugins: [pinia, router] } })
    await flushPromises()
    const header = w.find('[data-test="header-worktree"]')
    expect(header.text()).toBe('worktree melhorias, worktree-melhorias')
    expect(header.attributes('title')).toBe('/p/.claude/worktrees/melhorias')
    expect(w.text()).not.toContain('main') // the project's repo branch is not shown
    expect(w.text()).not.toContain('feat/x')
  })

  it('sem worktree, o cabeçalho não mostra a linha de worktree', async () => {
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1' })])
    const router = createAppRouter(createMemoryHistory())
    await router.push('/sessions/s1')
    const w = mount(ConversationHeader, { props: { id: 's1' }, global: { plugins: [pinia, router] } })
    await flushPromises()
    expect(w.find('[data-test="header-worktree"]').exists()).toBe(false)
  })
})

describe('tela do projeto', () => {
  async function mountProject(id: number, extra: Record<string, (init?: RequestInit) => Response> = {}) {
    vi.stubGlobal('fetch', routeFetch({
      [`GET /api/projects/${id}/sessions`]: () => jsonResponse([]),
      [`GET /api/projects/${id}/git/details`]: () => jsonResponse({
        repos: useGitStore(pinia).reposFor(id).map(repo => makeRepoDetails(repo)), limit_reached: false,
      }),
      ...extra,
    }))
    const router = createAppRouter(createMemoryHistory())
    await router.push(`/projects/${id}?visao=git`)
    const w = mount(ProjectView, { props: { id }, global: { plugins: [pinia, router] } })
    await flushPromises()
    return w
  }

  it('lista repositórios com branch e resumo', async () => {
    useGitStore(pinia).set(1, [
      makeGitRepo({ rel_path: '.', branch: 'main', changed: { staged: 1, unstaged: 1, untracked: 0 } }),
      makeGitRepo({ rel_path: 'api', branch: null, detached: true, head: 'abc1234' }),
    ])
    const w = await mountProject(1, {
      'GET /api/projects/1/git/details': () => jsonResponse({
        repos: [
          makeRepoDetails({
            rel_path: '.',
            branch: 'main',
            files: [
              { path: 'a.py', status: 'staged', added: 1, removed: 0 },
              { path: 'b.py', status: 'unstaged', added: 1, removed: 0 },
            ],
          }),
          makeRepoDetails({ path: '/home/vi/dev/loja-online/api', rel_path: 'api', branch: null, detached: true, head: 'abc1234' }),
        ],
        limit_reached: false,
      }),
    })
    const rows = w.findAll('[data-test="scm-repo"]')
    expect(rows).toHaveLength(2)
    expect(rows[0]!.find('[data-test="scm-branch"]').text()).toBe('main')
    expect(rows[0]!.findAll('[data-test="scm-file"]')).toHaveLength(2)
    expect(rows[1]!.find('[data-test="scm-branch"]').text()).toBe('abc1234')
    expect(rows[1]!.find('[data-test="scm-body"]').exists()).toBe(false)
  })

  it('sem git avisa', async () => {
    const w = await mountProject(3)
    expect(w.text()).toContain('sem repositório git')
  })

  it('abrir no editor chama a API e mostra erro', async () => {
    const bodies: unknown[] = []
    const w = await mountProject(3, {
      'POST /api/open-in-editor': (init) => {
        bodies.push(JSON.parse(String(init?.body)))
        return jsonResponse({ detail: 'Editor não encontrado.' }, 400)
      },
    })
    await w.find('[data-test="open-editor"]').trigger('click')
    await flushPromises()
    expect(bodies).toEqual([{ path: '/p3' }])
    expect(w.text()).toContain('Editor não encontrado.')
  })
})

describe('novo projeto', () => {
  it('branch ao lado das pastas e repositórios da pasta selecionada', async () => {
    const home = {
      path: '/home/vi', parent: null,
      entries: [
        { name: 'mono', path: '/home/vi/mono', git: true, branch: 'main' },
        { name: 'solta', path: '/home/vi/solta', git: true, branch: 'abc1234', detached: true },
        { name: 'notas', path: '/home/vi/notas', git: false, branch: null },
      ],
    }
    const mono = {
      path: '/home/vi/mono', parent: '/home/vi',
      entries: [
        { name: 'api', path: '/home/vi/mono/api', git: true, branch: 'feat/x' },
        { name: 'docs', path: '/home/vi/mono/docs', git: false, branch: null },
      ],
    }
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/fs/dirs': () => jsonResponse(home),
      'GET /api/fs/dirs?path=%2Fhome%2Fvi%2Fmono': () => jsonResponse(mono),
      'GET /api/fs/repos?path=%2Fhome%2Fvi%2Fmono': () => jsonResponse({
        repos: [
          { name: 'mono', rel_path: '.', path: '/home/vi/mono', branch: 'main', detached: false },
          { name: 'api', rel_path: 'api', path: '/home/vi/mono/api', branch: 'feat/x', detached: false },
        ],
        limit_reached: false,
      }),
    }))
    const router = createAppRouter(createMemoryHistory())
    await router.push('/projects/new')
    const w = mount(NewProjectView, { global: { plugins: [pinia, router] } })
    await flushPromises()
    const dirs = w.findAll('[data-test="dir"]')
    expect(dirs[0]!.find('[data-test="dir-branch"]').text()).toBe('main')
    expect(dirs[1]!.find('[data-test="dir-branch"]').text()).toBe('HEAD solto, abc1234')
    expect(dirs[2]!.find('[data-test="dir-branch"]').exists()).toBe(false)
    await dirs[0]!.trigger('click')
    await flushPromises()
    const found = w.findAll('[data-test="found-repo"]').map((r) => r.text())
    expect(found).toHaveLength(2)
    expect(found[0]).toContain('main')
    expect(found[1]).toContain('api')
    expect(found[1]).toContain('feat/x')
    expect(w.text()).toContain('2 repositórios')
  })
})
