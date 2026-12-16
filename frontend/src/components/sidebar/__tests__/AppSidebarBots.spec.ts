import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import { ref } from 'vue'
import type { ConnectionStatus } from '../../../types/events'
import { vi } from 'vitest'

const socketStatus = vi.hoisted(() => ({ current: null as unknown as { value: ConnectionStatus } }))
vi.mock('../../../api/socket', () => ({
  useEventSocket: () => ({ status: socketStatus.current }),
}))

import AppSidebar from '../AppSidebar.vue'
import { createAppRouter } from '../../../router'
import { collapsed } from '../../../sidebarCollapse'
import { sidebarFilter } from '../../../sidebarFilter'
import { useBotsStore } from '../../../stores/bots'
import { useProjectsStore } from '../../../stores/projects'
import { useSessionsStore } from '../../../stores/sessions'
import { makeBot, makeProject, makeSession } from '../../../test/factories'
import type { Session, SessionBot } from '../../../types/api'

enableAutoUnmount(afterEach)
let pinia: Pinia
beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  localStorage.clear()
  collapsed.value = { project: [], group: [], bot: [], section: [] }
  sidebarFilter.value = null
  socketStatus.current = ref<ConnectionStatus>('connected')
})

const ana: SessionBot = { id: 'ana', name: 'Ana', mascot: 'A1', color: '#b3dbf4', home: true }
const caio: SessionBot = { id: 'caio', name: 'Caio', mascot: 'A2', color: '#c9b8e8', home: true }

function botSession(overrides: Partial<Session> & { bot: SessionBot }): Session {
  return makeSession({ project_id: 90, display_state: 'waiting', ...overrides })
}

async function mountSidebar(sessionList: Session[], at = '/inicio') {
  useProjectsStore(pinia).projects = [makeProject({ id: 1, name: 'Loja' })]
  useBotsStore(pinia).bots = [makeBot({ id: 'ana', name: 'Ana', project_id: 90 }), makeBot({ id: 'caio', name: 'Caio', project_id: 91 })]
  useBotsStore(pinia).loaded = true
  useSessionsStore(pinia).setForProject(90, sessionList)
  const router = createAppRouter(createMemoryHistory())
  await router.push(at)
  await router.isReady()
  const wrapper = mount(AppSidebar, { global: { plugins: [pinia, router] } })
  await flushPromises()
  return { wrapper, router }
}

describe('menu lateral: bots', () => {
  it('a seção Bots vem antes de "Conversas abertas"', async () => {
    const { wrapper } = await mountSidebar([])
    const order = [...wrapper.get('[data-test="sidebar-sections"]').element.children].map((el) => el.getAttribute('data-test') ?? el.getAttribute('aria-labelledby'))
    expect(order[0]).toBe('bots-section')
    expect(order[1]).toBe('sidebar-active-title')
  })

  it('sem os bots lidos ainda, a seção não aparece', async () => {
    const { wrapper } = await mountSidebar([])
    useBotsStore(pinia).loaded = false
    await flushPromises()
    expect(wrapper.find('[data-test="bots-section"]').exists()).toBe(false)
  })

  it('a conversa de um bot aparece em "Conversas abertas", agrupada pelo bot, com o mascote e o nome', async () => {
    const { wrapper } = await mountSidebar([
      botSession({ session_id: 'h1', title: 'Home Chat', bot: ana }),
      botSession({ session_id: 'h2', title: 'Chat lateral', bot: { ...ana, home: false } }),
      botSession({ session_id: 'c1', title: 'Conversa do Caio', bot: caio }),
    ])
    const groups = wrapper.findAll('[data-test="bot-session-group"]')
    expect(groups.map((g) => g.attributes('data-bot-id'))).toEqual(['ana', 'caio'])
    const head = groups[0]!.get('[data-test="bot-session-head"]')
    expect(head.text()).toContain('Ana')
    expect(head.get('[data-test="bot-avatar"]').attributes('style')).toContain('width: 16px')
    expect(head.get('img').attributes('src')).toMatch(/A1\.svg/)
    expect(groups[0]!.findAll('[data-test="project-session"]').map((r) => r.get('[data-test="row-title"]').text())).toEqual(['Home Chat', 'Chat lateral'])
  })

  it('nenhuma linha de projeto do bot, e o parágrafo "Nenhuma conversa aberta" não aparece', async () => {
    const { wrapper } = await mountSidebar([botSession({ session_id: 'h1', bot: ana })])
    expect(wrapper.findAll('[data-test="project"]')).toHaveLength(0)
    expect(wrapper.find('[data-test="project-color"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="no-open"]').exists()).toBe(false)
  })

  it('cada chat abre a página do bot com o chat, e o cabeçalho abre a página do bot', async () => {
    const { wrapper, router } = await mountSidebar([botSession({ session_id: 'h2', title: 'Lateral', bot: { ...ana, home: false } })])
    const row = wrapper.get('[data-test="project-session"]')
    expect(row.attributes('href')).toBe('/bots/ana?chat=h2')
    expect(wrapper.get('[data-test="bot-session-head"]').attributes('href')).toBe('/bots/ana')
    await row.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/bots/ana?chat=h2')
    expect(wrapper.get('[data-test="project-session"]').attributes('aria-current')).toBe('page')
  })

  it('a conversa aberta por um run de automação leva o ícone de agenda com o rótulo "Run de automação"', async () => {
    const { wrapper } = await mountSidebar([
      botSession({ session_id: 'h1', title: 'Home Chat', bot: ana }),
      botSession({ session_id: 'r1', title: 'Resumo da manhã', bot: { ...ana, home: false }, automation_run: { automation_id: 'a1', run_id: 'run1', run_number: 2 } }),
    ])
    const rows = wrapper.findAll('[data-test="project-session"]')
    expect(rows.map((row) => row.find('[data-test="row-automation-run"]').exists())).toEqual([false, true])
    const icon = rows[1]!.get('[data-test="row-automation-run"]')
    expect(icon.attributes('aria-label')).toBe('Run de automação')
    expect(icon.attributes('title')).toBe('Run de automação')
    expect(rows[1]!.attributes('href')).toBe('/bots/ana?chat=r1')
  })

  it('a conversa de um bot encerrada não aparece', async () => {
    const { wrapper } = await mountSidebar([
      botSession({ session_id: 'h1', bot: ana }),
      botSession({ session_id: 'f1', bot: caio, display_state: 'finished' }),
    ])
    expect(wrapper.findAll('[data-test="bot-session-group"]').map((g) => g.attributes('data-bot-id'))).toEqual(['ana'])
  })

  it('sem conversas de bot não há grupo de bots', async () => {
    const { wrapper } = await mountSidebar([])
    expect(wrapper.find('[data-test="bot-session-group"]').exists()).toBe(false)
  })

  it('a conversa de um bot não entra em "Para revisar" nem "Depois"', async () => {
    const { wrapper } = await mountSidebar([botSession({ session_id: 'h1', bot: ana, mark: 'review' })])
    expect(wrapper.find('[data-test="lane-review"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-test="project-session"]')).toHaveLength(1)
  })

  it('só uma linha fica ativa: sem ?chat= a do Home Chat, e a do bot só quando nenhum chat da lista é o aberto', async () => {
    const list = [
      botSession({ session_id: 'h1', title: 'Home Chat', bot: ana }),
      botSession({ session_id: 'h2', title: 'Lateral', bot: { ...ana, home: false } }),
    ]
    const home = await mountSidebar(list, '/bots/ana')
    expect(home.wrapper.get('[data-test="bot-session-head"]').attributes('aria-current')).toBe('false')
    expect(home.wrapper.findAll('[data-test="project-session"]').map((r) => r.attributes('aria-current'))).toEqual(['page', undefined])
    home.wrapper.unmount()
    const side = await mountSidebar(list, '/bots/ana?chat=h2')
    expect(side.wrapper.get('[data-test="bot-session-head"]').attributes('aria-current')).toBe('false')
    expect(side.wrapper.findAll('[data-test="project-session"]').map((r) => r.attributes('aria-current'))).toEqual([undefined, 'page'])
    side.wrapper.unmount()
    const none = await mountSidebar([list[1]!], '/bots/ana')
    expect(none.wrapper.get('[data-test="bot-session-head"]').classes()).toContain('bg-card')
    expect(none.wrapper.get('[data-test="bot-session-head"]').attributes('aria-current')).toBe('page')
  })
})
