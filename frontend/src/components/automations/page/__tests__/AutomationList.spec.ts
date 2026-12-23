import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import AutomationList from '../AutomationList.vue'
import { createAppRouter } from '../../../../router'
import { useAutomationsStore } from '../../../../stores/automations'
import { useBotsStore } from '../../../../stores/bots'
import { useNoticeStore } from '../../../../stores/notice'
import { useProjectsStore } from '../../../../stores/projects'
import { jsonResponse, makeAutomation, makeAutomationRun, makeBot, makeProject, routeFetch } from '../../../../test/factories'
import type { Automation } from '../../../../types/automations'

enableAutoUnmount(afterEach)
afterEach(() => vi.unstubAllGlobals())

const NOW = new Date(2026, 11, 16, 10, 0, 0).getTime()
const at = (day: number, hour: number, minute = 0) => new Date(2026, 11, day, hour, minute, 0).getTime()

let router: ReturnType<typeof createAppRouter>

function mountList(automations: Automation[], props: { bot?: string | null; selected?: string | null } = {}) {
  const bots = useBotsStore()
  bots.bots = [makeBot({ id: 'b1', name: 'Ana' })]
  const projects = useProjectsStore()
  projects.projects = [makeProject({ id: 7, name: 'loja-online' })]
  return mount(AutomationList, { props: { automations, now: NOW, bot: null, ...props }, global: { plugins: [router] } })
}

const rows = (wrapper: ReturnType<typeof mountList>) => wrapper.findAll('[data-test="automation-row"]')
const cell = (row: ReturnType<ReturnType<typeof mountList>['find']>, name: string) => row.get(`[data-test="${name}"]`).text()

beforeEach(async () => {
  setActivePinia(createPinia())
  router = createAppRouter(createMemoryHistory())
  await router.push('/automacoes')
})

describe('AutomationList', () => {
  it('mostra os grupos na ordem e a contagem de cada um', () => {
    const wrapper = mountList([
      makeAutomation({ id: 'p', name: 'Pausada', enabled: false }),
      makeAutomation({ id: 'a', name: 'Ativa', nextRunAt: at(16, 18) }),
      makeAutomation({ id: 'f', name: 'Falhou', lastRun: makeAutomationRun({ status: 'dispatch_failed', error: 'x' }) }),
    ])
    const groups = wrapper.findAll('[data-test="automation-group"]')
    expect(groups.map((g) => g.attributes('data-group'))).toEqual(['needs-attention', 'active', 'paused'])
    expect(groups.map((g) => g.get('[data-test="group-header"]').text())).toEqual(['Precisa de atenção1', 'Ativas1', 'Pausadas1'])
    expect(rows(wrapper).map((r) => r.attributes('data-id'))).toEqual(['f', 'a', 'p'])
  })

  it('não desenha um grupo vazio', () => {
    const wrapper = mountList([makeAutomation()])
    expect(wrapper.findAll('[data-test="automation-group"]').map((g) => g.attributes('data-group'))).toEqual(['active'])
  })

  it('cada linha traz nome, agenda, projeto, próximo run e último run', () => {
    const wrapper = mountList([makeAutomation({ nextRunAt: at(16, 18, 30), lastRun: makeAutomationRun({ status: 'completed', startedAt: NOW - 2 * 3600_000 }) })])
    const row = rows(wrapper)[0]!
    expect(cell(row, 'automation-name')).toBe('Resumo diário')
    expect(cell(row, 'automation-schedule')).toBe('Todo dia às 08:30')
    expect(cell(row, 'automation-target')).toBe('Ana')
    expect(cell(row, 'automation-next')).toBe('Hoje às 18:30')
    expect(cell(row, 'automation-last')).toBe('Deu certo há 2 h')
  })

  it('o título das colunas está na tela', () => {
    const wrapper = mountList([makeAutomation()])
    expect(wrapper.get('[data-test="automation-columns"]').text()).toBe('AutomaçãoDe quem éPróxima execuçãoÚltima execução')
  })

  it('automação de bot apagado diz Bot apagado', () => {
    const wrapper = mountList([makeAutomation({ bot: { botId: 'sumiu', runsIn: 'new', resultsTo: 'chat' } })])
    expect(cell(rows(wrapper)[0]!, 'automation-target')).toBe('Bot apagado')
  })

  it('automação de projeto mostra o nome do projeto', () => {
    const wrapper = mountList([makeAutomation({ bot: null, projectId: 7, workspacePath: '/x' })])
    expect(cell(rows(wrapper)[0]!, 'automation-target')).toBe('loja-online')
  })

  it('só eventos diz Roda em eventos, e a pausada diz Pausada', () => {
    const wrapper = mountList([
      makeAutomation({ id: 'e', name: 'Eventos', schedule: null, nextRunAt: null, on: [{}] }),
      makeAutomation({ id: 'p', name: 'Pausada', enabled: false, nextRunAt: at(16, 18) }),
    ])
    const byId = (id: string) => rows(wrapper).find((r) => r.attributes('data-id') === id)!
    expect(cell(byId('e'), 'automation-next')).toBe('Quando algo acontece')
    expect(cell(byId('e'), 'automation-schedule')).toBe('Quando algo acontece')
    expect(cell(byId('p'), 'automation-next')).toBe('Pausada')
  })

  it('o último run que falhou aparece como Falhou', () => {
    const wrapper = mountList([makeAutomation({ lastRun: makeAutomationRun({ status: 'dispatch_failed', startedAt: NOW - 60_000 * 5 }) })])
    expect(cell(rows(wrapper)[0]!, 'automation-last')).toBe('Falhou há 5 min')
  })

  it('clicar numa linha pede para abrir a automação', async () => {
    const wrapper = mountList([makeAutomation({ id: 'a9' })])
    await rows(wrapper)[0]!.trigger('click')
    expect(wrapper.emitted('open')).toEqual([['a9']])
  })

  it('a aberta ao lado fica marcada', () => {
    const wrapper = mountList([makeAutomation({ id: 'a' }), makeAutomation({ id: 'b' })], { selected: 'b' })
    const current = wrapper.findAll('[data-test="automation-name"]').map((name) => name.attributes('aria-current'))
    expect(current).toEqual([undefined, 'true'])
  })

  it('a chave da linha pausa sem abrir a automação, e o aviso desfaz', async () => {
    const bodies: unknown[] = []
    vi.stubGlobal('fetch', routeFetch({
      'PATCH /api/automations/a1': (init?: RequestInit) => {
        const body = JSON.parse(String(init?.body)) as { enabled: boolean }
        bodies.push(body)
        return jsonResponse({ automation: makeAutomation(body) })
      },
    }))
    const automation = makeAutomation()
    useAutomationsStore().automations = [automation]
    const wrapper = mountList([automation])
    const toggle = wrapper.get('[data-test="automation-row-switch"]')
    expect(toggle.attributes('aria-label')).toBe('Pausar Resumo diário')
    await toggle.trigger('click')
    await flushPromises()
    expect(wrapper.emitted('open')).toBeUndefined()
    const notice = useNoticeStore()
    expect(notice.message).toBe('Resumo diário: pausada.')
    expect(notice.action?.label).toBe('Desfazer')
    notice.runAction()
    await flushPromises()
    expect(bodies).toEqual([{ enabled: false }, { enabled: true }])
  })

  describe('busca e filtros', () => {
    const list = () => [
      makeAutomation({ id: 'a', name: 'Resumo diário', prompt: 'Liste os PRs' }),
      makeAutomation({ id: 'b', name: 'Faxina', prompt: 'Limpe', enabled: false, lastRun: makeAutomationRun({ status: 'completed' }) }),
      makeAutomation({ id: 'c', name: 'Auditoria', prompt: 'Revise', bot: null, projectId: 7, lastRun: makeAutomationRun({ status: 'dispatch_failed' }) }),
    ]
    const ids = (wrapper: ReturnType<typeof mountList>) => rows(wrapper).map((r) => r.attributes('data-id'))

    it('buscar filtra pelo nome, pelo prompt e pelo nome do projeto', async () => {
      const wrapper = mountList(list())
      const search = wrapper.get('[data-test="automation-search"]')
      expect(search.attributes('placeholder')).toBe('Nome ou instruções')
      await search.setValue('faxina')
      expect(ids(wrapper)).toEqual(['b'])
      await search.setValue('prs')
      expect(ids(wrapper)).toEqual(['a'])
      await search.setValue('loja')
      expect(ids(wrapper)).toEqual(['c'])
      await search.setValue('Ana')
      expect(ids(wrapper).sort()).toEqual(['a', 'b'])
    })

    it('uma busca longa demais não filtra e avisa', async () => {
      const wrapper = mountList(list())
      await wrapper.get('[data-test="automation-search"]').setValue('x'.repeat(201))
      expect(ids(wrapper)).toHaveLength(3)
      expect(wrapper.get('[data-test="search-too-long"]').text()).toBe('Busca longa demais: a lista está sem filtro')
    })

    it('Pausadas mostra só as pausadas e Ativas só as ativas', async () => {
      const wrapper = mountList(list())
      const chip = (label: string) => wrapper.findAll('[data-test="filter-chip"]').find((c) => c.text().startsWith(label))!
      await chip('Pausadas').trigger('click')
      expect(ids(wrapper)).toEqual(['b'])
      expect(chip('Pausadas').attributes('aria-pressed')).toBe('true')
      await chip('Ativas').trigger('click')
      expect(ids(wrapper).sort()).toEqual(['a', 'c'])
      expect(chip('Pausadas').attributes('aria-pressed')).toBe('false')
      await chip('Ativas').trigger('click')
      expect(ids(wrapper)).toHaveLength(3)
    })

    it('filtra pelo último run', async () => {
      const wrapper = mountList(list())
      const chip = (label: string) => wrapper.findAll('[data-test="filter-chip"]').find((c) => c.text().startsWith(label))!
      await chip('Falhou').trigger('click')
      expect(ids(wrapper)).toEqual(['c'])
      await chip('Deu certo').trigger('click')
      expect(ids(wrapper)).toEqual(['b'])
      await chip('Nunca rodou').trigger('click')
      expect(ids(wrapper)).toEqual(['a'])
    })

    it('a busca e os filtros ficam no endereço e voltam dele', async () => {
      const wrapper = mountList(list())
      await wrapper.get('[data-test="automation-search"]').setValue('limpe')
      await wrapper.get('[data-filter="state-paused"]').trigger('click')
      await wrapper.get('[data-filter="last-succeeded"]').trigger('click')
      await flushPromises()
      expect(router.currentRoute.value.query).toEqual({ busca: 'limpe', estado: 'paused', ultima: 'succeeded' })
      const address = router.currentRoute.value.fullPath
      wrapper.unmount()
      // Unmounting the only app resets its router, so the copied address opens in a new one.
      router = createAppRouter(createMemoryHistory())
      await router.push(address)
      const again = mountList(list())
      expect(ids(again)).toEqual(['b'])
      expect(again.get('[data-filter="state-paused"]').attributes('aria-pressed')).toBe('true')
    })

    it('um filtro que o endereço inventou não vale', async () => {
      await router.push('/automacoes?estado=qualquer&ultima=nada')
      expect(ids(mountList(list()))).toHaveLength(3)
    })

    it('Limpar filtros só aparece com filtro e tira busca e chips', async () => {
      const wrapper = mountList(list())
      expect(wrapper.find('[data-test="filters-clear"]').exists()).toBe(false)
      await wrapper.get('[data-test="automation-search"]').setValue('faxina')
      await wrapper.findAll('[data-test="filter-chip"]').find((c) => c.text().startsWith('Pausadas'))!.trigger('click')
      expect(wrapper.get('[data-test="filters-clear"]').text()).toBe('Limpar filtros')
      await wrapper.get('[data-test="filters-clear"]').trigger('click')
      expect(ids(wrapper)).toHaveLength(3)
      expect((wrapper.get('[data-test="automation-search"]').element as HTMLInputElement).value).toBe('')
      expect(wrapper.find('[data-test="filters-clear"]').exists()).toBe(false)
    })
  })

  describe('filtro de bot', () => {
    it('mostra só as automações do bot, numa pílula que se remove', async () => {
      const wrapper = mountList([
        makeAutomation({ id: 'a', bot: { botId: 'b1', runsIn: 'new', resultsTo: 'chat' } }),
        makeAutomation({ id: 'b', bot: { botId: 'b2', runsIn: 'new', resultsTo: 'chat' } }),
      ], { bot: 'b1' })
      expect(rows(wrapper).map((r) => r.attributes('data-id'))).toEqual(['a'])
      expect(wrapper.get('[data-test="filter-bot"]').text()).toBe('Bot: Ana')
      await wrapper.get('[data-test="filter-bot-remove"]').trigger('click')
      expect(wrapper.emitted('clear-bot')).toHaveLength(1)
      await wrapper.setProps({ bot: null })
      expect(rows(wrapper)).toHaveLength(2)
      expect(wrapper.find('[data-test="filter-bot"]').exists()).toBe(false)
    })

    it('Limpar filtros também tira o bot', async () => {
      const wrapper = mountList([makeAutomation()], { bot: 'b1' })
      await wrapper.get('[data-test="filters-clear"]').trigger('click')
      expect(wrapper.emitted('clear-bot')).toHaveLength(1)
    })

    it('bot apagado na pílula', () => {
      const wrapper = mountList([makeAutomation()], { bot: 'sumiu' })
      expect(wrapper.get('[data-test="filter-bot"]').text()).toBe('Bot: Bot apagado')
    })
  })

  describe('vazios', () => {
    it('sem automação nenhuma', () => {
      const wrapper = mountList([])
      expect(wrapper.get('[data-test="automations-empty"]').text()).toBe('Nenhuma automação ainda. Peça a um bot no chat, ou crie uma aqui.')
    })

    it('a busca não acha nada', async () => {
      const wrapper = mountList([makeAutomation()])
      await wrapper.get('[data-test="automation-search"]').setValue('zzz')
      expect(wrapper.get('[data-test="automations-empty"]').text()).toBe('Nenhuma automação combina com a busca. Tente outro nome ou limpe os filtros.')
    })

    it('os filtros não acham nada', async () => {
      const wrapper = mountList([makeAutomation()])
      await wrapper.findAll('[data-test="filter-chip"]').find((c) => c.text().startsWith('Pausadas'))!.trigger('click')
      expect(wrapper.get('[data-test="automations-empty"]').text()).toBe('Nenhuma automação combina com os filtros. Limpe os filtros para ver todas.')
    })

    it('o filtro de bot sem automação diz que os filtros não acham nada', () => {
      const wrapper = mountList([makeAutomation()], { bot: 'b9' })
      expect(wrapper.get('[data-test="automations-empty"]').text()).toBe('Nenhuma automação combina com os filtros. Limpe os filtros para ver todas.')
    })
  })
})


it('marca só as linhas do GitHub e compartilha a consulta de regras do mesmo bot', async () => {
  const fetch = routeFetch({
    'GET /api/bots/b1/github': () => jsonResponse({ status: 'signed-out', login: null, watching: { prs: 0, issues: 0, runs: 0, unknown: 0 } }),
  })
  vi.stubGlobal('fetch', fetch)
  const on = [{ source: 'github', event: 'ci_finished' }]
  const wrapper = mountList([makeAutomation({ id: 'a1', on }), makeAutomation({ id: 'a2', on }), makeAutomation({ id: 'a3' })])
  await flushPromises()
  expect(wrapper.findAll('[data-test="github-wont-fire"]')).toHaveLength(2)
  expect(wrapper.get('[data-id="a3"]').find('[data-test="github-wont-fire"]').exists()).toBe(false)
  expect(fetch).toHaveBeenCalledTimes(1)
})
