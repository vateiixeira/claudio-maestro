import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import type { Component } from 'vue'
import { createMemoryHistory } from 'vue-router'
import AppHeader from '../components/shell/AppHeader.vue'
import BottomBar from '../components/shell/BottomBar.vue'
import AppSidebar from '../components/sidebar/AppSidebar.vue'
import ProjectConversations from '../components/project/ProjectConversations.vue'
import { createAppRouter } from '../router'
import { useBotItemsStore } from '../stores/botItems'
import { useBotsStore } from '../stores/bots'
import { useProjectsStore } from '../stores/projects'
import { useSessionsStore } from '../stores/sessions'
import { jsonResponse, makeBot, makeBotItem, makeBotOverview, makeProject, makeSession } from '../test/factories'
import type { Session } from '../types/api'
import ConversationsView from '../views/ConversationsView.vue'
import DashboardView from '../views/DashboardView.vue'
import InboxView from '../views/InboxView.vue'
import ProjectsView from '../views/ProjectsView.vue'
import StartView from '../views/StartView.vue'

// "Espera você" is one count. Every screen gets the same conversations and the same items here, and has to say the same number;
// where a screen counts a part (a project, the open conversations of the column), the parts have to add up to it.
vi.mock('../stores/realtime', () => ({ loadEverything: vi.fn(() => Promise.resolve()) }))

enableAutoUnmount(afterEach)
let pinia: Pinia
const now = Math.floor(Date.now() / 1000)

const bot = { id: 'ana', name: 'Ana', mascot: 'A1', color: '#b3dbf4', home: true }
const byAna = { id: 'ana', name: 'Ana', mascot: 'A1', color: '#b3dbf4', notifications: { needsPermission: true, taskComplete: true, couldNotFinish: true, muted: false } }
const waiting = (id: string, over: Partial<Session> = {}) =>
  makeSession({ session_id: id, title: id, display_state: 'waiting', state: 'idle', unread: false, last_activity_at: now - 60, ...over })

// Project 1: what waits. Project 2: every way of being stopped that does not wait for the person.
const ASKING = [
  waiting('pergunta', { state: 'awaiting_decision', awaiting_decision: true, pending_kind: 'question' }),
  waiting('erro', { state: 'error' }),
  waiting('resposta-nova', { unread: true }),
  waiting('bloqueada-com-pedido', { mark: 'blocked', state: 'awaiting_decision', awaiting_decision: true, pending_kind: 'plan' }),
  waiting('permissao-do-worker-do-bot', { acting_for_bot: byAna, orchestration_role: 'worker', state: 'awaiting_decision', awaiting_decision: true, pending_kind: 'tool' }),
]
const NOT_ASKING = [
  waiting('so-respondeu', { project_id: 2 }),
  waiting('passo-seu', { project_id: 2, closure_verdict: 'user_action' }),
  waiting('em-espera', { project_id: 2, mark: 'on_hold', unread: true }),
  waiting('descartada', { project_id: 2, mark: 'discarded', unread: true, pending_kind: 'question', state: 'awaiting_decision' }),
  waiting('worker-em-repouso', { project_id: 2, orchestration_role: 'worker', unread: true }),
  waiting('rodando', { project_id: 2, display_state: 'running', state: 'running', unread: true }),
  waiting('finalizada', { project_id: 2, display_state: 'finished', finished: true, unread: true }),
]
const BOT_CHATS = [
  waiting('chat-do-bot', { project_id: 90, bot, unread: true }),
  waiting('chat-lido-do-bot', { project_id: 90, bot: { ...bot, home: false } }),
]
const CONVERSATIONS = 6
const ITEMS = 2
const TOTAL = CONVERSATIONS + ITEMS
const ANSWERED = 3

beforeEach(() => {
  window.localStorage.clear()
  pinia = createPinia()
  setActivePinia(pinia)
  vi.stubGlobal('fetch', vi.fn(async (input: string) => {
    const url = String(input)
    if (url.includes('/deliveries')) return jsonResponse({ date: '', agent_enabled: false, deliveries: [], in_progress: [], prev_day: null, next_day: null })
    if (url.includes('/unseen')) return jsonResponse({ unseen: {} })
    return jsonResponse(url.includes('/git') ? { repos: [] } : [])
  }))
  const projects = useProjectsStore(pinia)
  projects.projects = [makeProject({ id: 1, name: 'Loja' }), makeProject({ id: 2, name: 'Painel' })]
  projects.loaded = true
  const sessions = useSessionsStore(pinia)
  sessions.setForProject(1, ASKING)
  sessions.setForProject(2, NOT_ASKING)
  for (const chat of BOT_CHATS) sessions.upsert(chat)
  sessions.loaded = true
  const bots = useBotsStore(pinia)
  bots.settings.enabled = true
  bots.loaded = true
  bots.bots = [makeBot({ id: 'ana', name: 'Ana' })]
  bots.overview = { ana: makeBotOverview({ botId: 'ana', needsYou: ITEMS }) }
  useBotItemsStore(pinia).needsYouAll = Array.from({ length: ITEMS }, (_, i) =>
    makeBotItem({ uid: `it${i}`, number: i + 1, owner: { botId: 'ana', name: 'Ana' }, status: 'needs_you', lastActivityAt: now * 1000 }))
  vi.spyOn(useBotItemsStore(pinia), 'reloadNeedsYou').mockResolvedValue(undefined)
})
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks() })

async function show(component: Component, path: string, props: Record<string, unknown> = {}) {
  const router = createAppRouter(createMemoryHistory())
  await router.push(path)
  const wrapper = mount(component as never, { props: props as never, global: { plugins: [pinia, router] } })
  await flushPromises()
  return wrapper as ReturnType<typeof mount>
}
const numberIn = (text: string) => Number(text.match(/\d+/)?.[0])
const shapes = (w: { findAll: (s: string) => { attributes: (n: string) => string | undefined }[] }, selector: string) => w.findAll(`${selector} [data-shape]`).map((el) => el.attributes('data-shape'))

describe('"Espera você" conta o mesmo em todas as telas', () => {
  it('cabeçalho, barra do celular, Caixa e Painel dão o total, com os itens dos bots', async () => {
    const counts = {
      header: numberIn((await show(AppHeader, '/inicio')).get('[data-test="inbox-count"]').text()),
      bar: numberIn((await show(BottomBar, '/inicio')).get('[data-test="inbox-count"]').text()),
      inbox: numberIn((await show(InboxView, '/inbox')).get('[data-test="inbox-tab"][data-tab="pede-voce"] [data-test="inbox-tab-count"]').text()),
      dashboard: numberIn((await show(DashboardView, '/dashboard')).get('[data-test="figure-waiting"]').text()),
    }
    expect(counts).toEqual({ header: TOTAL, bar: TOTAL, inbox: TOTAL, dashboard: TOTAL })
  })

  it('no Painel o rótulo diz quantos são itens de bots', async () => {
    const w = await show(DashboardView, '/dashboard')
    expect(w.get('[data-test="figure-waiting"]').text()).toBe(`${TOTAL}Espera você${ITEMS} são itens de bots`)
  })

  it('no Início o título e a seção dizem o total, e a lista tem uma linha por conversa', async () => {
    const w = await show(StartView, '/inicio')
    expect(w.get('[data-test="start-headline"]').text()).toBe(`${CONVERSATIONS} conversas e ${ITEMS} itens esperam você`)
    expect(w.get('[data-test="start-waiting-count"]').text()).toBe(String(TOTAL))
    expect(w.findAll('[data-test="start-waiting"]')).toHaveLength(CONVERSATIONS)
    expect(shapes(w, '[data-test="start-waiting"]')).toEqual(Array(CONVERSATIONS).fill('fermata'))
  })

  it('em Conversas o filtro conta as conversas e avisa dos itens que ficam na Caixa', async () => {
    const w = await show(ConversationsView, '/sessions?estado=espera-voce')
    expect(numberIn(w.get('[data-state="espera-voce"]').text())).toBe(CONVERSATIONS)
    expect(w.findAll('[data-test="conversation-row"]')).toHaveLength(CONVERSATIONS)
    expect(numberIn(w.get('[data-test="conversations-items"] a').text())).toBe(ITEMS)
  })

  it('as listas da Caixa e de Conversas são as mesmas conversas', async () => {
    const titles = (w: ReturnType<typeof mount>) => w.findAll('[data-test="row-link"]').map((el) => el.text()).sort()
    expect(titles(await show(InboxView, '/inbox'))).toEqual(titles(await show(ConversationsView, '/sessions?estado=espera-voce')))
  })

  it('por projeto: a lista de Projetos e a página do projeto contam as conversas dele', async () => {
    const list = await show(ProjectsView, '/projects')
    expect(list.findAll('[data-test="project-waiting"]').map((el) => el.text())).toEqual([`${ASKING.length} esperam você`])
    const page = await show(ProjectConversations, '/projects/1', { projectId: 1, available: true })
    expect(page.get('[data-section="waiting"] [data-test="conversation-section-count"]').text()).toBe(String(ASKING.length))
    const other = await show(ProjectConversations, '/projects/2', { projectId: 2, available: true })
    expect(other.find('[data-section="waiting"]').exists()).toBe(false)
  })

  it('no menu lateral, o filtro conta o que "Conversas abertas" mostra e o bot conta tudo o que é dele', async () => {
    const w = await show(AppSidebar, '/inicio')
    const chip = w.get('[data-test="sidebar-filter"][data-filter="waiting"]')
    // The worker the bot started is listed under the bot, not in "Conversas abertas".
    expect(chip.attributes('aria-label')).toBe(`${CONVERSATIONS - 1} conversas abertas esperam você`)
    const rows = shapes(w, '[data-test="project-session"]').filter((shape) => shape === 'fermata')
    expect(rows).toHaveLength(CONVERSATIONS - 1)
    // The items, its chat and its worker.
    expect(w.get('[data-test="bot-second-line"]').text()).toBe(`${ITEMS + 2} esperam você`)
    // The column as a whole: no conversation is missing, and none is there twice with the fermata.
    const amber = w.findAll('[data-test="project-session"], [data-test="bot-worker"]').filter((row) => row.find('[data-shape="fermata"]').exists())
    expect(amber.map((row) => row.get('[data-test="row-title"]').text()).sort()).toEqual(
      [...ASKING, BOT_CHATS[0]!].map((s) => s.title).sort(),
    )
  })

  it('o que só respondeu tem outro nome, outro sinal e o mesmo número no Início e em Conversas', async () => {
    const start = await show(StartView, '/inicio')
    expect(start.get('[data-test="start-answered-count"]').text()).toBe(String(ANSWERED))
    const list = await show(ConversationsView, '/sessions?estado=ja-responderam')
    expect(numberIn(list.get('[data-state="ja-responderam"]').text())).toBe(ANSWERED)
    expect(new Set(shapes(list, '[data-test="row-grid"]'))).toEqual(new Set(['rest']))
    expect(list.text()).toContain('Passo seu para fechar')
  })

  it('nada do que não espera você aparece com a fermata ou o âmbar', async () => {
    useSessionsStore(pinia).setForProject(1, [])
    for (const chat of BOT_CHATS) useSessionsStore(pinia).upsert({ ...chat, unread: false })
    useBotsStore(pinia).overview = { ana: makeBotOverview({ botId: 'ana' }) }
    useBotItemsStore(pinia).needsYouAll = []
    const screens: [Component, string, Record<string, unknown>?][] = [
      [AppHeader, '/inicio'], [BottomBar, '/inicio'], [StartView, '/inicio'], [InboxView, '/inbox?aba=todas'], [DashboardView, '/dashboard'],
      [ConversationsView, '/sessions'], [ProjectsView, '/projects'], [ProjectConversations, '/projects/2', { projectId: 2, available: true }], [AppSidebar, '/inicio'],
    ]
    for (const [component, path, props] of screens) {
      const html = (await show(component, path, props)).html()
      expect(html, path).not.toContain('data-shape="fermata"')
      expect(html, path).not.toMatch(/(text|bg|border)-secondary/)
    }
  })
})
