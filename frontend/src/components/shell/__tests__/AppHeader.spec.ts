import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import { nextTick } from 'vue'
import AppHeader from '../AppHeader.vue'
import BottomBar from '../BottomBar.vue'
import MoreSheet from '../MoreSheet.vue'
import { createAppRouter } from '../../../router'
import { useBotsStore } from '../../../stores/bots'
import { useNewBotStore } from '../../../stores/newBot'
import { useNewConversationStore } from '../../../stores/newConversation'
import { useProjectsStore } from '../../../stores/projects'
import { useSearchStore } from '../../../stores/search'
import { useSessionsStore } from '../../../stores/sessions'
import { makeBot, makeBotOverview, makeProject, makeSession } from '../../../test/factories'

vi.mock('../../../api/socket', async () => {
  const { ref } = await import('vue')
  return { useEventSocket: () => ({ status: ref('connected') }) }
})

enableAutoUnmount(afterEach)
let pinia: Pinia
beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
})

function mountHeader(props: { compact?: boolean } = {}) {
  const router = createAppRouter(createMemoryHistory())
  return mount(AppHeader, { props, global: { plugins: [pinia, router] }, attachTo: document.body })
}
function withBots(...ids: string[]) {
  const bots = useBotsStore(pinia)
  bots.loaded = true
  bots.settings = { ...bots.settings, enabled: true }
  bots.bots = ids.map((id) => makeBot({ id }))
  return bots
}
// The menu is drawn at the end of the page, over everything.
const item = (test: string) => document.body.querySelector<HTMLElement>(`[data-test="${test}"]`)
async function create(wrapper: VueWrapper, test: string) {
  await wrapper.get('[data-test="create-menu"]').trigger('click')
  item(test)!.click()
  await flushPromises()
}

describe('cabeçalho', () => {
  it('escreve o nome de cada tela e leva a ela', () => {
    withBots('b1')
    const wrapper = mountHeader()
    const links = wrapper.findAll('nav[aria-label="Telas"] a').map((a) => [a.text(), a.attributes('href')])
    expect(links).toEqual([
      ['Início', '/inicio'], ['Caixa', '/inbox'], ['Conversas', '/sessions'], ['Projetos', '/projects'], ['Entregas', '/entregas'],
      ['Bots', '/bots/b1'], ['Automações', '/automacoes'], ['Painel', '/dashboard'],
    ])
    expect(wrapper.get('[data-test="preferences"]').attributes('href')).toBe('/preferencias')
  })

  it('sem nenhum bot, ou com os bots desligados, não mostra Bots', async () => {
    const bots = withBots()
    const wrapper = mountHeader()
    expect(wrapper.find('[data-test="nav-bots"]').exists()).toBe(false)
    bots.bots = [makeBot({ id: 'b1' })]
    await nextTick()
    expect(wrapper.find('[data-test="nav-bots"]').exists()).toBe(true)
    bots.settings = { ...bots.settings, enabled: false }
    await nextTick()
    expect(wrapper.find('[data-test="nav-bots"]').exists()).toBe(false)
  })

  it('estreito, deixa as telas para a barra de baixo e fica com a busca e o Criar', () => {
    const wrapper = mountHeader({ compact: true })
    expect(wrapper.find('nav').exists()).toBe(false)
    expect(wrapper.find('[data-test="search-toggle"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="create-menu"]').exists()).toBe(true)
  })

  it('Buscar abre a busca geral', async () => {
    await mountHeader().get('[data-test="search-toggle"]').trigger('click')
    expect(useSearchStore(pinia).isOpen).toBe(true)
  })

  it('a entrada Automações leva a /automacoes e acende nas páginas das automações', async () => {
    const router = createAppRouter(createMemoryHistory())
    const wrapper = mount(AppHeader, { global: { plugins: [pinia, router] } })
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

  it('conta na Caixa as conversas que aguardam você', () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1 })]
    useSessionsStore(pinia).setForProject(1, [
      makeSession({ session_id: 'a', display_state: 'waiting', unread: true }),
      makeSession({ session_id: 'b', display_state: 'waiting', pending_kind: 'question' }),
      makeSession({ session_id: 'c', display_state: 'running' }),
      makeSession({ session_id: 'd', display_state: 'waiting', unread: false }),
    ])
    const wrapper = mountHeader()
    expect(wrapper.find('[data-test="inbox-count"]').text()).toBe('2')
    expect(wrapper.find('[data-test="nav-inbox"] .sr-only').text()).toContain('aguardando você')
  })

  it('soma na Caixa os itens que esperam você de todos os bots às conversas que aguardam você', () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1 })]
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 'a', display_state: 'waiting', unread: true })])
    useBotsStore(pinia).overview = {
      b1: makeBotOverview({ botId: 'b1', needsYou: 2 }),
      b2: makeBotOverview({ botId: 'b2', needsYou: 3 }),
      b3: makeBotOverview({ botId: 'b3', needsYou: 0 }),
    }
    const wrapper = mountHeader()
    expect(wrapper.find('[data-test="inbox-count"]').text()).toBe('6')
    expect(wrapper.get('[data-test="nav-inbox"]').attributes('href')).toBe('/inbox?aba=pede-voce')
  })

  it('só itens que esperam você também acendem o selo da Caixa', () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1 })]
    useBotsStore(pinia).overview = { b1: makeBotOverview({ botId: 'b1', needsYou: 1 }) }
    expect(mountHeader().find('[data-test="inbox-count"]').text()).toBe('1')
  })

  it('com os bots desligados os itens não contam', () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1 })]
    const bots = useBotsStore(pinia)
    bots.overview = { b1: makeBotOverview({ botId: 'b1', needsYou: 4 }) }
    bots.settings = { ...bots.settings, enabled: false }
    expect(mountHeader().find('[data-test="inbox-count"]').exists()).toBe(false)
  })

  it('com o selo de aguardando você, a Caixa abre direto nessa aba; sem selo, abre sem aba', async () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1 })]
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 'a', display_state: 'running' })])
    const wrapper = mountHeader()
    expect(wrapper.get('[data-test="nav-inbox"]').attributes('href')).toBe('/inbox')
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 'b', display_state: 'waiting', pending_kind: 'question' })])
    await nextTick()
    expect(wrapper.find('[data-test="inbox-count"]').exists()).toBe(true)
    expect(wrapper.get('[data-test="nav-inbox"]').attributes('href')).toBe('/inbox?aba=pede-voce')
  })

  it('Criar, Nova conversa: abre o modal', async () => {
    const wrapper = mountHeader()
    await create(wrapper, 'nav-new')
    expect(useNewConversationStore(pinia).isOpen).toBe(true)
  })

  it('Criar, Nova conversa: numa conversa abre o modal no agrupador dela', async () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1 })]
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', project_id: 1, group_id: 4 })])
    const router = createAppRouter(createMemoryHistory())
    await router.push('/sessions/s1')
    const wrapper = mount(AppHeader, { global: { plugins: [pinia, router] } })
    await create(wrapper, 'nav-new')
    const store = useNewConversationStore(pinia)
    expect(store.presetProjectId).toBe(1)
    expect(store.presetGroupId).toBe(4)
  })

  it('Criar, Nova conversa: numa conversa sem agrupador pede "Nenhum" (null)', async () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1 })]
    useSessionsStore(pinia).setForProject(1, [makeSession({ session_id: 's1', project_id: 1, group_id: null })])
    const router = createAppRouter(createMemoryHistory())
    await router.push('/sessions/s1')
    const wrapper = mount(AppHeader, { global: { plugins: [pinia, router] } })
    await create(wrapper, 'nav-new')
    expect(useNewConversationStore(pinia).presetGroupId).toBeNull()
  })

  it('Criar, Nova conversa: fora de uma conversa não indica agrupador (undefined)', async () => {
    const wrapper = mountHeader()
    await create(wrapper, 'nav-new')
    expect(useNewConversationStore(pinia).presetGroupId).toBeUndefined()
  })

  it('Criar oferece bot, automação e projeto, cada um com uma linha do que é', async () => {
    withBots('b1')
    const wrapper = mountHeader()
    await wrapper.get('[data-test="create-menu"]').trigger('click')
    for (const id of ['nav-new', 'create-bot', 'create-automation', 'create-project']) expect(item(id)?.textContent, id).toBeTruthy()
    item('create-bot')!.click()
    await flushPromises()
    expect(useNewBotStore(pinia).isOpen).toBe(true)
  })
})

describe('barra de baixo e folha Mais', () => {
  it('a barra tem quatro telas e Mais', () => {
    const router = createAppRouter(createMemoryHistory())
    const wrapper = mount(BottomBar, { props: { moreOpen: false }, global: { plugins: [pinia, router] } })
    expect(wrapper.findAll('a').map((a) => a.text())).toEqual(['Início', 'Caixa', 'Conversas', 'Projetos'])
    expect(wrapper.get('[data-test="nav-more"]').text()).toBe('Mais')
  })

  it('a folha traz as outras telas; atrás de uma conversa, traz todas e a busca', async () => {
    const router = createAppRouter(createMemoryHistory())
    const wrapper = mount(MoreSheet, { global: { plugins: [pinia, router] }, attachTo: document.body })
    const names = () => wrapper.findAll('nav[aria-label="Outras telas"] a').map((a) => a.text())
    expect(names()).toEqual(['Entregas', 'Automações', 'Painel', 'Preferências'])
    expect(wrapper.find('[data-test="sheet-search"]').exists()).toBe(false)
    await wrapper.setProps({ everywhere: true })
    expect(names()).toContain('Início')
    await wrapper.get('[data-test="sheet-search"]').trigger('click')
    expect(useSearchStore(pinia).isOpen).toBe(true)
    expect(wrapper.emitted('close')).toEqual([[false]])
  })

  it('Escape fecha a folha e devolve o foco', () => {
    const router = createAppRouter(createMemoryHistory())
    const wrapper = mount(MoreSheet, { global: { plugins: [pinia, router] }, attachTo: document.body })
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    expect(wrapper.emitted('close')).toEqual([[true]])
  })
})
