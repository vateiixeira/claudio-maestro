import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import ConversationHeader from '../ConversationHeader.vue'
import IconGroup from '../../icons/IconGroup.vue'
import { createAppRouter } from '../../../router'
import { useGitStore } from '../../../stores/git'
import { useGroupsStore } from '../../../stores/groups'
import { useLabelsStore } from '../../../stores/labels'
import { useProjectsStore } from '../../../stores/projects'
import { useNoticeStore } from '../../../stores/notice'
import { useSessionsStore } from '../../../stores/sessions'
import { useTerminalStore } from '../../../stores/terminal'
import { jsonResponse, makeGitRepo, makeGroup, makeLabel, makeProject, makeSession, routeFetch } from '../../../test/factories'

enableAutoUnmount(afterEach)
let pinia: Pinia

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  const projects = useProjectsStore(pinia)
  projects.projects = [makeProject({ id: 1 })]
  projects.loaded = true
  useGitStore(pinia).set(1, [])
  useGroupsStore(pinia).groups = [makeGroup({ id: 2, name: 'Checkout' })]
})
afterEach(() => vi.unstubAllGlobals())

const router = createAppRouter(createMemoryHistory())

function mountHeader(groupId: number | null, props: Record<string, unknown> = {}) {
  useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', group_id: groupId })])
  return mount(ConversationHeader, { props: { id: 's1', ...props }, global: { plugins: [pinia, router] } })
}

describe('chip do agrupador no cabeçalho', () => {
  it('mostra o nome do agrupador da sessão', () => {
    expect(mountHeader(2).find('[data-test="header-group"]').text()).toContain('Checkout')
  })

  it('usa um ícone SVG escondido dos leitores de tela, não um caractere', () => {
    const chip = mountHeader(2).find('[data-test="header-group"]')
    const icon = chip.find('svg[aria-hidden="true"]')
    expect(icon.exists()).toBe(true)
    expect(chip.text()).toBe('Checkout')
  })

  it('reaproveita o ícone IconGroup da barra lateral', () => {
    const chip = mountHeader(2).find('[data-test="header-group"]')
    const reference = mount(IconGroup).find('svg path').attributes('d')
    expect(chip.find('svg path').attributes('d')).toBe(reference)
    expect(chip.find('svg polygon').exists()).toBe(false)
  })

  it('não mostra nada sem agrupador ou com agrupador desconhecido', () => {
    expect(mountHeader(null).find('[data-test="header-group"]').exists()).toBe(false)
    expect(mountHeader(99).find('[data-test="header-group"]').exists()).toBe(false)
  })
})

describe('ícone de estado no cabeçalho', () => {
  it('é discreto numa espera comum e laranja quando precisa de você', () => {
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', display_state: 'waiting', unread: false })])
    const calm = mount(ConversationHeader, { props: { id: 's1' }, global: { plugins: [pinia, router] } })
    expect(calm.find('[data-shape]').attributes('data-shape')).toBe('fermata-quiet')

    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', display_state: 'waiting', unread: true })])
    const loud = mount(ConversationHeader, { props: { id: 's1' }, global: { plugins: [pinia, router] } })
    expect(loud.find('[data-shape]').attributes('data-shape')).toBe('fermata')
  })
})

describe('faixa compacta', () => {
  it('título e ações numa faixa; o projeto vem embaixo e leva à página dele', () => {
    const wrapper = mountHeader(null)
    const strip = wrapper.get('[data-test="header-strip"]')
    expect(strip.find('[data-test="conversation-title"]').exists()).toBe(true)
    expect(strip.get('[data-test="toggle-finished"]').text()).toBe('Finalizar')
    expect(strip.find('[data-test="header-menu"]').exists()).toBe(true)
    const project = wrapper.get('[data-test="header-meta"] [data-test="header-project"]')
    expect(project.text()).toBe('loja-online')
    expect(project.attributes('href')).toBe('/projects/1')
  })

  it('no celular as ações da conversa ficam no menu', async () => {
    const wrapper = mountHeader(null)
    expect(wrapper.get('[data-test="header-actions-group"]').classes()).toContain('max-sm:hidden')
    await wrapper.get('[data-test="header-menu"]').trigger('click')
    for (const name of ['menu-rename', 'menu-suggest', 'menu-mark', 'menu-finish', 'menu-discard', 'menu-terminal']) expect(wrapper.get(`[data-test="${name}"]`).classes(), name).toContain('sm:hidden')
    await wrapper.get('[data-test="menu-rename"]').trigger('click')
    expect(wrapper.find('[data-test="title-input"]').exists()).toBe(true)
    expect(wrapper.find('[role="menu"]').exists()).toBe(false)
  })

  it('sem o caminho (embutida) mostra só o título', () => {
    const wrapper = mountHeader(null, { showPath: false })
    expect(wrapper.find('[data-test="header-project"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="conversation-title"]').exists()).toBe(true)
  })

  it('o menu é SVG, não caractere', () => {
    const wrapper = mountHeader(null)
    const menu = wrapper.get('[data-test="header-menu"]')
    expect(menu.find('svg[aria-hidden="true"]').exists()).toBe(true)
    expect(menu.text()).toBe('')
    expect(menu.attributes('aria-label')).toBe('Mais ações')
    expect(wrapper.text()).not.toMatch(/[⋯›▤]/)
  })

  it('o botão "Próxima" fica entre as ações quando outra conversa aguarda você', () => {
    useSessionsStore(pinia).setForProject(1, [
      makeSession({ session_id: 's1' }),
      makeSession({ session_id: 's2', display_state: 'waiting', unread: true }),
    ])
    const wrapper = mount(ConversationHeader, { props: { id: 's1' }, global: { plugins: [pinia, router] } })
    expect(wrapper.get('[data-test="header-strip"] [data-test="next-needs-you"]').text()).toContain('Próxima')
    expect(wrapper.get('[data-test="next-count"]').text()).toBe('1')
    const embedded = mount(ConversationHeader, { props: { id: 's1', showPath: false }, global: { plugins: [pinia, router] } })
    expect(embedded.find('[data-test="next-needs-you"]').exists()).toBe(false)
  })
})

describe('linha de projeto, agrupador, branch e worktree', () => {
  const repo = makeGitRepo({ branch: 'main' })

  function mountWithGit(props: Record<string, unknown>) {
    useGitStore(pinia).set(1, [repo])
    return mountHeader(2, props)
  }

  it('aparece com o painel Detalhes fechado', () => {
    const wrapper = mountWithGit({ detailsOpen: false })
    const meta = wrapper.get('[data-test="header-meta"]')
    expect(meta.get('[data-test="header-group"]').text()).toContain('Checkout')
    expect(meta.text()).toContain('main')
  })

  it('com o painel Detalhes aberto, que já mostra isso, fica só o projeto', () => {
    const wrapper = mountWithGit({ detailsOpen: true })
    expect(wrapper.find('[data-test="header-group"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="header-meta"]').text()).toBe('loja-online')
  })

  it('nomeia dois repositórios e conta os outros', () => {
    useGitStore(pinia).set(1, ['a', 'b', 'c', 'd'].map((branch) => makeGitRepo({ branch, path: `/r/${branch}` })))
    const wrapper = mountHeader(null)
    expect(wrapper.get('[data-test="header-more-repos"]').text()).toBe('mais 2')
  })

  it('no modo embutido não repete o projeto, que é a página em volta', () => {
    const wrapper = mountWithGit({ detailsOpen: false, showPath: false })
    expect(wrapper.find('[data-test="header-project"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="header-meta"]').text()).toContain('main')
  })
})

describe('rótulo de estado', () => {
  it('"Aguardando você" quando pede decisão', () => {
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', state: 'awaiting_decision', display_state: 'waiting' })])
    const wrapper = mount(ConversationHeader, { props: { id: 's1' }, global: { plugins: [pinia, router] } })
    expect(wrapper.get('[data-test="state-live"]').text()).toBe('Aguardando você')
  })
})

describe('marcação no cabeçalho', () => {
  it('botão Marcar abre o menu', async () => {
    const w = mountHeader(null)
    await w.find('[data-test="mark-button"]').trigger('click')
    expect(w.findComponent({ name: 'MarkMenu' }).exists()).toBe(true)
  })
  it('etiqueta mostra a marcação e abre o menu ao clicar', async () => {
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', mark: 'blocked', mark_note: 'esperando CI' })])
    const w = mount(ConversationHeader, { props: { id: 's1' }, global: { plugins: [pinia, router] } })
    const chip = w.find('[data-test="mark-chip"]')
    expect(chip.text()).toBe('Bloqueada: esperando CI')
    await chip.trigger('click')
    expect(w.findComponent({ name: 'MarkMenu' }).exists()).toBe(true)
  })
  it('sem marcação não há etiqueta', () => {
    expect(mountHeader(null).find('[data-test="mark-chip"]').exists()).toBe(false)
  })
  it('prioridade aparece como imagem com rótulo, em cinza', () => {
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', priority: true })])
    const w = mount(ConversationHeader, { props: { id: 's1' }, global: { plugins: [pinia, router] } })
    const star = w.find('[data-test="header-priority"]')
    expect(star.attributes('role')).toBe('img')
    expect(star.attributes('aria-label')).toBe('Prioridade')
    expect(star.classes()).toContain('text-fg-muted')
  })
  describe('alternar pelo gatilho', () => {
    const popover = () => document.body.querySelector('[data-test="mark-popover"]')
    const press = (target: Element) => target.dispatchEvent(new Event('pointerdown', { bubbles: true, cancelable: true }))
    afterEach(() => { document.body.innerHTML = '' })

    it('clicar em Marcar com o menu aberto fecha e não reabre', async () => {
      useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1' })])
      const w = mount(ConversationHeader, { props: { id: 's1' }, global: { plugins: [pinia, router] }, attachTo: document.body })
      const button = w.find('[data-test="mark-button"]')
      await button.trigger('click')
      expect(popover()).not.toBeNull()
      expect(button.attributes('aria-expanded')).toBe('true')
      press(button.element)
      await button.trigger('click')
      expect(popover()).toBeNull()
      expect(button.attributes('aria-expanded')).toBe('false')
    })
    it('a etiqueta anuncia que abre um menu e se está aberto', async () => {
      useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', mark: 'review' })])
      const w = mount(ConversationHeader, { props: { id: 's1' }, global: { plugins: [pinia, router] }, attachTo: document.body })
      const chip = w.find('[data-test="mark-chip"]')
      expect(chip.attributes('aria-haspopup')).toBe('menu')
      expect(chip.attributes('aria-expanded')).toBe('false')
      await chip.trigger('click')
      expect(chip.attributes('aria-expanded')).toBe('true')
    })
    it('clicar na etiqueta com o menu aberto pelo botão também fecha', async () => {
      useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', mark: 'review' })])
      const w = mount(ConversationHeader, { props: { id: 's1' }, global: { plugins: [pinia, router] }, attachTo: document.body })
      await w.find('[data-test="mark-button"]').trigger('click')
      const chip = w.find('[data-test="mark-chip"]')
      press(chip.element)
      await chip.trigger('click')
      expect(popover()).toBeNull()
    })
    it('devolve o foco ao botão Marcar ao fechar com Esc', async () => {
      useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1' })])
      const w = mount(ConversationHeader, { props: { id: 's1' }, global: { plugins: [pinia, router] }, attachTo: document.body })
      const button = w.find<HTMLButtonElement>('[data-test="mark-button"]')
      await button.trigger('click')
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
      await w.vm.$nextTick()
      expect(popover()).toBeNull()
      expect(document.activeElement).toBe(button.element)
    })
  })
})

describe('etiqueta de commits para baixar', () => {
  const nowSec = () => Math.floor(Date.now() / 1000)

  it('aparece ao lado da branch com a contagem e a dica', () => {
    useGitStore(pinia).set(1, [makeGitRepo({ branch: 'main', upstream: 'origin/main', behind: 3, fetched_at: nowSec() - 150 })])
    const tag = mountHeader(null).get('[data-test="header-meta"] [data-test="header-behind"]')
    expect(tag.text()).toBe('3 para baixar')
    expect(tag.attributes('title')).toBe('3 commits para baixar de origin/main, verificado há 2 min')
    expect(tag.classes()).toEqual(expect.arrayContaining(['text-info-soft', 'tabular-nums']))
    expect(tag.get('svg').attributes('width')).toBe('12')
  })

  it('sai com o painel Detalhes aberto', () => {
    useGitStore(pinia).set(1, [makeGitRepo({ behind: 3 })])
    expect(mountHeader(null, { detailsOpen: true }).find('[data-test="header-behind"]').exists()).toBe(false)
  })

  it('não aparece em dia nem sem remota', () => {
    useGitStore(pinia).set(1, [makeGitRepo({ behind: 0 })])
    expect(mountHeader(null).find('[data-test="header-behind"]').exists()).toBe(false)
    useGitStore(pinia).set(1, [makeGitRepo({ upstream: null, behind: null })])
    expect(mountHeader(null).find('[data-test="header-behind"]').exists()).toBe(false)
  })

  it('sessão em worktree não ganha o aviso', () => {
    useGitStore(pinia).set(1, [makeGitRepo({ behind: 3 })])
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', worktree_name: 'melhorias', worktree_path: '/p/.claude/worktrees/melhorias' })])
    const wrapper = mount(ConversationHeader, { props: { id: 's1' }, global: { plugins: [pinia, router] } })
    expect(wrapper.find('[data-test="header-behind"]').exists()).toBe(false)
  })
})

describe('etiquetas no cabeçalho', () => {
  it('mostra as etiquetas embaixo do título, vindas da sessão da lista', () => {
    useLabelsStore(pinia).labels = [makeLabel({ id: 1, slug: 'urgente' }), makeLabel({ id: 2, slug: 'backend' })]
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', label_ids: [1, 2] })])
    const w = mount(ConversationHeader, { props: { id: 's1' }, global: { plugins: [pinia, router] } })
    const title = w.get('[data-test="header-meta"]')
    expect(title.findAll('[data-test="label-badge"]').map((b) => b.text())).toEqual(['urgente', 'backend'])
  })

  it('sem etiquetas, ou sem a sessão na lista, não mostra nada', () => {
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', label_ids: [] })])
    expect(mount(ConversationHeader, { props: { id: 's1' }, global: { plugins: [pinia, router] } }).find('[data-test="label-badges"]').exists()).toBe(false)
    expect(mount(ConversationHeader, { props: { id: 'desconhecida' }, global: { plugins: [pinia, router] } }).find('[data-test="label-badges"]').exists()).toBe(false)
  })
})

describe('terminal no cabeçalho', () => {
  function mountTerminalHeader() {
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', display_state: 'waiting' })])
    return mount(ConversationHeader, { props: { id: 's1' }, global: { plugins: [pinia, router] } })
  }

  it('o botão Terminal pede para abrir o painel do terminal da sessão', async () => {
    const wrapper = mountTerminalHeader()
    const store = useTerminalStore(pinia)
    const button = wrapper.get('[data-test="terminal-button"]')
    expect(button.attributes('aria-label')).toBe('Abrir o terminal')
    expect(button.find('svg').exists()).toBe(true)
    expect(store.panelRequest).toBeNull()

    await button.trigger('click')
    expect(store.panelRequest?.sessionId).toBe('s1')
    // The click is a gesture: the pane that mounts for it may start the shell.
    expect(store.takeOpenRequest('s1')).toBe(true)
  })

  it('o botão Terminal vem antes do menu e do botão de detalhes', () => {
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1' })])
    const wrapper = mount(ConversationHeader, {
      props: { id: 's1' },
      slots: { 'details-toggle': '<button data-test="slot-toggle">d</button>' },
      global: { plugins: [pinia, router] },
    })
    const html = wrapper.get('[data-test="header-actions"]').html()
    expect(html.indexOf('data-test="terminal-button"')).toBeLessThan(html.indexOf('data-test="slot-toggle"'))
    expect(html.indexOf('data-test="terminal-button"')).toBeLessThan(html.indexOf('data-test="header-menu"'))
  })

  it('Finalizar sem comando rodando segue direto', async () => {
    const fetchMock = routeFetch({ 'PATCH /api/sessions/s1': () => jsonResponse(makeSession({ session_id: 's1', display_state: 'finished' })) })
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountTerminalHeader()

    await wrapper.get('[data-test="toggle-finished"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('Finalizar com comando rodando pede confirmação antes do PATCH', async () => {
    const fetchMock = routeFetch({ 'PATCH /api/sessions/s1': () => jsonResponse(makeSession({ session_id: 's1', display_state: 'finished' })) })
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountTerminalHeader()
    useTerminalStore(pinia).sessions = { s1: { connected: true, busy: true, exited: false, closed: false, closeCode: null, buffer: '' } }

    await wrapper.get('[data-test="toggle-finished"]').trigger('click')
    await flushPromises()
    const dialog = wrapper.get('[role="dialog"]')
    expect(dialog.text()).toContain('Finalizar com o terminal rodando?')
    expect(dialog.text()).toContain('Há um comando rodando no terminal desta conversa. Finalizar encerra o terminal e o comando.')
    expect(dialog.get('[data-test="confirm-ok"]').text()).toBe('Finalizar')
    expect(fetchMock).not.toHaveBeenCalled()

    await dialog.get('[data-test="confirm-ok"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(JSON.parse((fetchMock.mock.calls[0]![1] as RequestInit).body as string)).toEqual({ finished: true })
  })

  it('Cancelar o diálogo não finaliza a sessão', async () => {
    const fetchMock = routeFetch({})
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountTerminalHeader()
    useTerminalStore(pinia).sessions = { s1: { connected: true, busy: true, exited: false, closed: false, closeCode: null, buffer: '' } }

    await wrapper.get('[data-test="toggle-finished"]').trigger('click')
    await wrapper.get('[data-test="confirm-cancel"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('Reabrir uma sessão finalizada não pergunta nada, mesmo com comando rodando', async () => {
    const fetchMock = routeFetch({ 'PATCH /api/sessions/s1': () => jsonResponse(makeSession({ session_id: 's1' })) })
    vi.stubGlobal('fetch', fetchMock)
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', display_state: 'finished' })])
    const wrapper = mount(ConversationHeader, { props: { id: 's1' }, global: { plugins: [pinia, router] } })
    useTerminalStore(pinia).sessions = { s1: { connected: true, busy: true, exited: false, closed: false, closeCode: null, buffer: '' } }

    await wrapper.get('[data-test="toggle-finished"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })
})

describe('sem a organização de agentes', () => {
  it('o cabeçalho não tem selo de agente, de tarefa nem link para configurar agente', () => {
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1' })])
    const wrapper = mount(ConversationHeader, { props: { id: 's1' }, global: { plugins: [pinia, router] } })
    for (const id of ['agent-badge', 'main-badge', 'task-badge', 'configure-agent']) {
      expect(wrapper.find(`[data-test="${id}"]`).exists(), id).toBe(false)
    }
  })

  it('não chama a API de execuções de agente', async () => {
    const fetchMock = routeFetch({})
    vi.stubGlobal('fetch', fetchMock)
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1' })])
    mount(ConversationHeader, { props: { id: 's1' }, global: { plugins: [pinia, router] } })
    await flushPromises()
    expect(fetchMock.mock.calls.filter(([url]) => String(url).startsWith('/api/agents') || String(url).startsWith('/api/routines'))).toHaveLength(0)
  })
})

describe('grupo de ações da conversa', () => {
  const names = (group: ReturnType<ReturnType<typeof mountHeader>['get']>) => group.findAll('button').map((b) => b.attributes('data-test'))

  it('reúne Marcar, Finalizar e Descartar, nessa ordem, num grupo', () => {
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1' })])
    const wrapper = mount(ConversationHeader, { props: { id: 's1' }, global: { plugins: [pinia, router] } })
    const group = wrapper.get('[data-test="header-actions-group"]')
    expect(group.attributes('role')).toBe('group')
    expect(group.attributes('aria-label')).toBe('Ações da conversa')
    expect(names(group)).toEqual(['mark-button', 'toggle-finished', 'header-discard'])
    for (const button of group.findAll('button')) expect(button.find('svg[aria-hidden="true"]').exists()).toBe(true)
    expect(group.get('[data-test="mark-button"]').text()).toBe('Marcar')
    expect(group.get('[data-test="toggle-finished"]').text()).toBe('Finalizar')
    expect(group.get('[data-test="header-discard"]').text()).toBe('Descartar')
  })

  it('numa conversa descartada o grupo não tem Descartar', () => {
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', mark: 'discarded' })])
    const wrapper = mount(ConversationHeader, { props: { id: 's1' }, global: { plugins: [pinia, router] } })
    const group = wrapper.get('[data-test="header-actions-group"]')
    expect(names(group)).toEqual(['mark-button', 'toggle-finished'])
    expect(group.find('[data-test="header-discard"]').exists()).toBe(false)
  })

  it('numa conversa finalizada o segundo botão é Reabrir', () => {
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', display_state: 'finished' })])
    const wrapper = mount(ConversationHeader, { props: { id: 's1' }, global: { plugins: [pinia, router] } })
    const reopen = wrapper.get('[data-test="header-actions-group"] [data-test="toggle-finished"]')
    expect(reopen.text()).toBe('Reabrir')
  })

  it('botões sem borda própria', () => {
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1' })])
    const wrapper = mount(ConversationHeader, { props: { id: 's1' }, global: { plugins: [pinia, router] } })
    const group = wrapper.get('[data-test="header-actions-group"]')
    for (const button of group.findAll('button')) {
      expect(button.classes()).not.toContain('border')
      expect(button.classes()).toContain('text-fg-muted')
    }
  })

  it('"⋯" e terminal são ícones sem borda, com alvo de 44px no toque', () => {
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1' })])
    const wrapper = mount(ConversationHeader, { props: { id: 's1' }, global: { plugins: [pinia, router] } })
    for (const test of ['header-menu', 'terminal-button']) {
      const button = wrapper.get(`[data-test="${test}"]`)
      expect(button.classes()).toEqual(expect.arrayContaining(['size-9', 'pointer-coarse:size-11', 'rounded-lg']))
      expect(button.classes()).not.toContain('border')
    }
  })
})

describe('sem confirmação, com "Desfazer"', () => {
  it('descartar age na hora e o aviso devolve a marcação que havia', async () => {
    const wrapper = mountHeader(null)
    const sessions = useSessionsStore(pinia)
    const setMark = vi.spyOn(sessions, 'setMark').mockResolvedValue()
    await wrapper.get('[data-test="header-discard"]').trigger('click')
    await flushPromises()
    expect(setMark).toHaveBeenLastCalledWith('s1', 'discarded')
    const notice = useNoticeStore(pinia)
    expect(notice.message).toBe('Conversa descartada.')
    expect(notice.action?.label).toBe('Desfazer')
    notice.runAction()
    await flushPromises()
    expect(setMark).toHaveBeenLastCalledWith('s1', null)
  })
})
