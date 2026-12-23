import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { enableAutoUnmount, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import BotFirstScreen from '../BotFirstScreen.vue'
import { makeProject, makeSession } from '../../../test/factories'
import { useProjectsStore } from '../../../stores/projects'
import { useSessionsStore } from '../../../stores/sessions'

enableAutoUnmount(afterEach)
let pinia: Pinia
const bot = { name: 'Ana', mascot: 'A1', color: '#b3dbf4' }

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
})

function screen(props: Record<string, unknown> = {}) {
  return mount(BotFirstScreen, { props: { bot, started: true, ...props }, global: { plugins: [pinia] } })
}

function projects(names: string[], loaded = true) {
  const store = useProjectsStore(pinia)
  store.projects = names.map((name, index) => makeProject({ id: index + 1, name }))
  store.loaded = loaded
}

describe('BotFirstScreen', () => {
  it('mostra o avatar pulsando, o nome e o subtítulo', () => {
    projects([])
    const w = screen()
    const avatar = w.get('[data-test="first-screen-avatar"]')
    expect(avatar.classes()).toContain('motion-safe:animate-pulse')
    expect(avatar.get('[data-test="bot-avatar"]').attributes('style')).toContain('width: 96px')
    expect(w.get('[data-test="first-screen-name"]').text()).toBe('Ana')
    expect(w.get('[data-test="first-screen-subtitle"]').text()).toBe('Seu novo bot, usa o Claude')
  })

  it('o cartão de passos diz o estado de cada um com texto, não só com cor', () => {
    projects([])
    const steps = screen({ started: false }).findAll('[data-test="first-step"]')
    expect(steps.map((step) => step.text())).toEqual(['Criar o bot', 'Iniciar o Claude', 'Primeira mensagem'])
    expect(steps.map((step) => step.attributes('data-state'))).toEqual(['done', 'doing', 'todo'])
    // Shape and position say it too: a check, a turning ring and an empty circle, and the current step is marked for readers.
    expect(steps.map((step) => step.get('svg').attributes('data-shape'))).toEqual(['check', 'pendulum', 'circle'])
    expect(steps.map((step) => step.attributes('aria-current'))).toEqual([undefined, 'step', undefined])
  })

  it('com o Claude iniciado, a primeira mensagem é o passo em andamento', () => {
    projects([])
    const steps = screen({ started: true }).findAll('[data-test="first-step"]')
    expect(steps.map((step) => step.attributes('data-state'))).toEqual(['done', 'done', 'doing'])
  })

  it('lista só os projetos registrados', () => {
    projects(['loja-online', 'painel'])
    useProjectsStore(pinia).projects.push(makeProject({ id: 9, name: 'Sem projeto', kind: 'scratch' }))
    const w = screen()
    expect(w.get('[data-test="first-look-title"]').text()).toBe('Conhecendo seu ambiente')
    expect(w.get('[data-test="first-look-projects"]').text()).toBe('Encontrou 2 projetos: loja-online, painel')
  })

  it('um projeto e nenhum projeto têm texto próprio', () => {
    projects(['loja-online'])
    expect(screen().get('[data-test="first-look-projects"]').text()).toBe('Encontrou 1 projeto: loja-online')
    projects([])
    expect(screen().get('[data-test="first-look-projects"]').text()).toBe('Nenhum projeto no Maestro ainda')
  })

  it('muitos projetos mostram três nomes e "e mais N"', () => {
    projects(['a', 'b', 'c', 'd', 'e'])
    expect(screen().get('[data-test="first-look-projects"]').text()).toBe('Encontrou 5 projetos: a, b, c e mais 2')
  })

  it('enquanto os projetos não chegaram, diz que está olhando', () => {
    projects([], false)
    const w = screen()
    expect(w.get('[data-test="first-look-title"]').text()).toBe('Conhecendo seu ambiente…')
    expect(w.get('[data-test="first-look-projects"]').text()).toBe('Projetos: olhando o que você tem no Maestro…')
  })

  it('conta os workspaces (worktrees) das conversas abertas que a tela conhece, sem os dos bots', () => {
    projects(['loja-online'])
    useSessionsStore(pinia).byProject = {
      1: [
        makeSession({ session_id: 'a', worktree_path: '/w/um' }),
        makeSession({ session_id: 'b', worktree_path: '/w/um' }),
        makeSession({ session_id: 'c', worktree_path: '/w/dois' }),
        makeSession({ session_id: 'd', worktree_path: '/w/tres', finished: true }),
        makeSession({ session_id: 'e', worktree_path: null }),
        makeSession({ session_id: 'f', worktree_path: '/w/do-bot', bot: { id: 'b1', name: 'Ana', mascot: 'A1', color: '#b3dbf4', home: true } }),
      ],
    }
    expect(screen().get('[data-test="first-look-workspaces"]').text()).toBe('Pastas de trabalho: 2 com agente aberto')
  })

  it('um workspace e nenhum workspace têm texto próprio', () => {
    projects([])
    expect(screen().get('[data-test="first-look-workspaces"]').text()).toBe('Nenhuma pasta de trabalho com agente aberto')
    useSessionsStore(pinia).byProject = { 1: [makeSession({ worktree_path: '/w/um' })] }
    expect(screen().get('[data-test="first-look-workspaces"]').text()).toBe('Pastas de trabalho: 1 com agente aberto')
  })

  it('falha na configuração mostra o aviso como alerta', () => {
    projects([])
    expect(screen({ failed: true }).get('[role="alert"]').text()).toBe('Não foi possível concluir a configuração')
    expect(screen().find('[role="alert"]').exists()).toBe(false)
  })
})
