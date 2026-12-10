import { describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { useBotsStore } from '../stores/bots'
import { makeBot } from '../test/factories'
import { createMemoryHistory } from 'vue-router'
import { createAppRouter } from '../router'

describe('rotas', () => {
  it('abre no Início', async () => {
    const router = createAppRouter(createMemoryHistory())
    await router.push('/')
    expect(router.currentRoute.value.fullPath).toBe('/inicio')
  })

  it('caminho desconhecido vai para o Início', async () => {
    const router = createAppRouter(createMemoryHistory())
    await router.push('/nao-existe')
    expect(router.currentRoute.value.fullPath).toBe('/inicio')
  })

  it('mantém as rotas de conversa, lista, dashboard e projeto', () => {
    const router = createAppRouter(createMemoryHistory())
    expect(router.resolve('/sessions/abc').name).toBe('session')
    expect(router.resolve('/sessions').name).toBe('sessions')
    expect(router.resolve('/dashboard').name).toBe('dashboard')
    expect(router.resolve('/projects/3').name).toBe('project')
  })

  it('as rotas das telas de agentes e tarefas saíram e caem no Início', async () => {
    const router = createAppRouter(createMemoryHistory())
    for (const path of ['/tarefas', '/tarefas/3', '/agentes', '/agentes/1', '/agentes/1?agente=2&aba=tarefas']) {
      expect(router.resolve(path).name, path).toBeUndefined()
      await router.push(path)
      expect(router.currentRoute.value.path, path).toBe('/inicio')
    }
  })

  it('a página de leitura é uma rota sem o shell', () => {
    const router = createAppRouter(createMemoryHistory())
    const route = router.resolve('/sessions/abc/ver?caminho=docs%2Fa.md')
    expect(route.name).toBe('markdown-view')
    expect(route.meta.bare).toBe(true)
    expect(router.resolve('/sessions/abc').name).toBe('session')
  })

  async function projectProps(path: string) {
    const router = createAppRouter(createMemoryHistory())
    await router.push(path)
    const route = router.currentRoute.value
    const props = route.matched[0]!.props.default as (r: typeof route) => Record<string, unknown>
    return props(route)
  }

  it('passa a sessão aberta ao lado do projeto pela query', async () => {
    expect(await projectProps('/projects/3?sessao=abc')).toEqual({ id: 3, session: 'abc' })
  })

  it('ignora sessao ausente, vazia ou repetida', async () => {
    for (const path of ['/projects/3', '/projects/3?sessao=', '/projects/3?sessao=a&sessao=b']) {
      expect(await projectProps(path)).toEqual({ id: 3, session: undefined })
    }
  })
})

describe('a conversa de um bot', () => {
  it('abre na página do bot, e com "Ativar bots" desligado abre como uma conversa comum', async () => {
    setActivePinia(createPinia())
    const bots = useBotsStore()
    bots.bots = [makeBot({ id: 'b1', chat_session_id: 'home1' })]
    bots.loaded = true
    const router = createAppRouter(createMemoryHistory())
    await router.push('/sessions/home1')
    expect(router.currentRoute.value.fullPath).toBe('/bots/b1?chat=home1')
    bots.settings = { ...bots.settings, enabled: false }
    await router.push('/sessions/home1')
    expect(router.currentRoute.value.fullPath).toBe('/sessions/home1')
  })
})
