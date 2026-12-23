import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import AutomationDetail from '../AutomationDetail.vue'
import { createAppRouter } from '../../../../router'
import { useAutomationsStore } from '../../../../stores/automations'
import { useBotsStore } from '../../../../stores/bots'
import { useModelsStore } from '../../../../stores/models'
import { useNoticeStore } from '../../../../stores/notice'
import { useProjectsStore } from '../../../../stores/projects'
import { jsonResponse, makeAutomation, makeAutomationRun, makeBot, makeProject, routeFetch } from '../../../../test/factories'
import type { Automation } from '../../../../types/automations'

enableAutoUnmount(afterEach)
afterEach(() => vi.unstubAllGlobals())

const NOW = new Date(2026, 11, 16, 10, 0, 0).getTime()
const at = (day: number, hour: number, minute = 0) => new Date(2026, 11, day, hour, minute, 0).getTime()

let handlers: Record<string, (init?: RequestInit) => Response | Promise<Response>>

async function mountDetail(automation: Automation | null, props: { editable?: boolean } = {}) {
  const store = useAutomationsStore()
  store.automations = automation ? [automation] : []
  useBotsStore().bots = [makeBot({ id: 'b1', name: 'Ana' })]
  useProjectsStore().projects = [makeProject({ id: 7, name: 'loja-online' })]
  vi.stubGlobal('fetch', routeFetch({
    'GET /api/automations/a1/runs?limit=8': () => jsonResponse({ runs: [], nextCursor: null }),
    'GET /api/models': () => jsonResponse([{ value: 'sonnet', displayName: 'Sonnet', description: '' }, { value: 'haiku', displayName: 'Haiku 4.5', description: '' }]),
    ...handlers,
  }))
  const router = createAppRouter(createMemoryHistory())
  await router.push('/')
  const wrapper = mount(AutomationDetail, { props: { automation, now: NOW, ...props }, global: { plugins: [router] } })
  await flushPromises()
  return { wrapper, router }
}

const text = (wrapper: Awaited<ReturnType<typeof mountDetail>>['wrapper'], name: string) => wrapper.get(`[data-test="${name}"]`).text()

beforeEach(() => {
  setActivePinia(createPinia())
  handlers = {}
})

describe('AutomationDetail', () => {
  it('o cabeçalho traz o nome, o selo e a linha cinza com a agenda e o alvo', async () => {
    const { wrapper } = await mountDetail(makeAutomation())
    expect(wrapper.get('h2').text()).toBe('Resumo diário')
    expect(text(wrapper, 'automation-detail-state')).toBe('Ativa')
    expect(text(wrapper, 'automation-detail-line')).toBe('Todo dia às 08:30AnaAtiva')
  })

  it('pausada ganha o selo Pausada e o Próximo run diz Pausada', async () => {
    const { wrapper } = await mountDetail(makeAutomation({ enabled: false, nextRunAt: at(16, 18) }))
    expect(text(wrapper, 'automation-detail-state')).toBe('Pausada')
    expect(text(wrapper, 'health-next')).toBe('Pausada')
  })

  it('a saúde mostra o último e o próximo run', async () => {
    const { wrapper } = await mountDetail(makeAutomation({ nextRunAt: at(16, 18, 30), lastRun: makeAutomationRun({ status: 'completed', startedAt: NOW - 2 * 3600_000 }) }))
    expect(text(wrapper, 'health-last')).toBe('Deu certo há 2 h')
    expect(text(wrapper, 'health-next')).toBe('Hoje às 18:30')
  })

  it('sem run ainda diz Ainda não rodou', async () => {
    const { wrapper } = await mountDetail(makeAutomation({ lastRun: null }))
    expect(text(wrapper, 'health-last')).toBe('Ainda não rodou')
  })

  it('o último run que falhou mostra o aviso com o erro', async () => {
    const { wrapper } = await mountDetail(makeAutomation({ lastRun: makeAutomationRun({ status: 'dispatch_failed', error: 'O bot está pausado.' }) }))
    expect(text(wrapper, 'detail-failed')).toBe('A última execução falhou. O bot está pausado.')
  })

  it('sem falha não há o aviso', async () => {
    const { wrapper } = await mountDetail(makeAutomation({ lastRun: makeAutomationRun({ status: 'completed' }) }))
    expect(wrapper.find('[data-test="detail-failed"]').exists()).toBe(false)
  })

  it('traz os runs recentes', async () => {
    handlers['GET /api/automations/a1/runs?limit=8'] = () => jsonResponse({ runs: [makeAutomationRun({ id: 'r1' })], nextCursor: null })
    const { wrapper } = await mountDetail(makeAutomation())
    expect(wrapper.findAll('[data-test="recent-run"]')).toHaveLength(1)
  })

  describe('prompt', () => {
    it('um prompt curto aparece inteiro, sem Mostrar mais', async () => {
      const { wrapper } = await mountDetail(makeAutomation({ prompt: 'Resuma os PRs.' }))
      expect(text(wrapper, 'detail-prompt')).toBe('Resuma os PRs.')
      expect(wrapper.find('[data-test="prompt-toggle"]').exists()).toBe(false)
    })

    it('um prompt longo vem cortado, com Mostrar mais e Mostrar menos', async () => {
      const { wrapper } = await mountDetail(makeAutomation({ prompt: 'linha\n'.repeat(30) }))
      const toggle = wrapper.get('[data-test="prompt-toggle"]')
      expect(toggle.text()).toBe('Mostrar mais')
      expect(toggle.attributes('aria-expanded')).toBe('false')
      expect(wrapper.get('[data-test="detail-prompt"]').attributes('data-cut')).toBe('true')
      await toggle.trigger('click')
      expect(toggle.text()).toBe('Mostrar menos')
      expect(toggle.attributes('aria-expanded')).toBe('true')
      expect(wrapper.get('[data-test="detail-prompt"]').attributes('data-cut')).toBe('false')
    })

    it('Copiar prompt copia o texto e diz Copiado', async () => {
      const writeText = vi.fn().mockResolvedValue(undefined)
      vi.stubGlobal('navigator', { clipboard: { writeText } })
      const { wrapper } = await mountDetail(makeAutomation({ prompt: 'Resuma os PRs.' }))
      expect(text(wrapper, 'prompt-copy')).toBe('Copiar instruções')
      await wrapper.get('[data-test="prompt-copy"]').trigger('click')
      await flushPromises()
      expect(writeText).toHaveBeenCalledWith('Resuma os PRs.')
      expect(text(wrapper, 'prompt-copy-status')).toBe('Copiado')
    })

    it('editar um trecho salva só as instruções', async () => {
      const bodies: unknown[] = []
      handlers['PATCH /api/automations/a1'] = (init) => {
        const body = JSON.parse(String(init?.body)) as { prompt: string }
        bodies.push(body)
        return jsonResponse({ automation: makeAutomation(body) })
      }
      const { wrapper } = await mountDetail(makeAutomation({ prompt: 'Resuma os PRs.' }), { editable: true })
      await wrapper.get('[data-test="part-edit"]').trigger('click')
      await wrapper.get('[data-test="part-field"]').setValue('Resuma os PRs abertos hoje.')
      await wrapper.get('[data-test="part-save"]').trigger('submit')
      await flushPromises()
      expect(bodies).toEqual([{ prompt: 'Resuma os PRs abertos hoje.' }])
      expect(useAutomationsStore().byId('a1')?.prompt).toBe('Resuma os PRs abertos hoje.')
    })

    it('uma espera só mostra as instruções', async () => {
      const { wrapper } = await mountDetail(makeAutomation({ schedule: null, once: {} }), { editable: true })
      expect(wrapper.find('[data-test="part-edit"]').exists()).toBe(false)
    })

    it('se não deu para copiar, diz isso', async () => {
      vi.stubGlobal('navigator', { clipboard: { writeText: vi.fn().mockRejectedValue(new Error('x')) } })
      const { wrapper } = await mountDetail(makeAutomation())
      await wrapper.get('[data-test="prompt-copy"]').trigger('click')
      await flushPromises()
      expect(text(wrapper, 'prompt-copy-status')).toBe('Não deu para copiar')
    })
  })

  describe('seções', () => {
    it('Agenda mostra Repete, a tolerância e o comando de checagem', async () => {
      const { wrapper } = await mountDetail(makeAutomation({ missedRunGraceMinutes: 180, precheck: { command: 'true', timeoutSeconds: 30 } }))
      const section = wrapper.get('[data-test="section-schedule"]')
      expect(section.text()).toContain('Agenda')
      expect(text(wrapper, 'schedule-repeats')).toBe('Todo dia às 08:30')
      expect(text(wrapper, 'schedule-grace')).toBe('3 horas')
      expect(text(wrapper, 'schedule-precheck')).toBe('Ligado, 30 s')
      expect(text(wrapper, 'schedule-precheck-command')).toBe('true')
    })

    it('Execução de bot: Agente igual ao bot, o Bot e nenhuma linha de Conversa', async () => {
      const { wrapper } = await mountDetail(makeAutomation())
      const section = wrapper.get('[data-test="section-execution"]')
      expect(section.text()).toContain('Como roda')
      expect(text(wrapper, 'execution-agent')).toBe('Igual a Ana')
      expect(text(wrapper, 'execution-target')).toBe('Ana')
      expect(wrapper.get('[data-test="execution-target-label"]').text()).toBe('Bot')
      expect(wrapper.find('[data-test="execution-session"]').exists()).toBe(false)
    })

    it('Execução de bot com agente próprio mostra o nome do modelo e o raciocínio em palavras', async () => {
      const { wrapper } = await mountDetail(makeAutomation({ bot: { botId: 'b1', runsIn: 'new', resultsTo: 'chat', agentSetup: { model: 'sonnet', effort: 'xhigh' } } }))
      expect(text(wrapper, 'execution-agent')).toBe('Sonnet, raciocínio muito alto')
    })

    it('só o raciocínio próprio também aparece, e um modelo que o catálogo não conhece fica como foi salvo', async () => {
      const only = await mountDetail(makeAutomation({ bot: { botId: 'b1', runsIn: 'new', resultsTo: 'chat', agentSetup: { effort: 'low' } } }))
      expect(text(only.wrapper, 'execution-agent')).toBe('Igual a Ana')
      const unknown = await mountDetail(makeAutomation({ bot: { botId: 'b1', runsIn: 'new', resultsTo: 'chat', agentSetup: { model: 'claude-x-9' } } }))
      expect(text(unknown.wrapper, 'execution-agent')).toBe('claude-x-9')
    })

    it('o nome do modelo vem do catálogo, que pode chegar depois', async () => {
      const { wrapper } = await mountDetail(makeAutomation({ bot: { botId: 'b1', runsIn: 'new', resultsTo: 'chat', agentSetup: { model: 'opus' } } }))
      expect(text(wrapper, 'execution-agent')).toBe('opus')
      useModelsStore().apply([{ value: 'opus', displayName: 'Opus 4.7', description: '' }])
      await flushPromises()
      expect(text(wrapper, 'execution-agent')).toBe('Opus 4.7')
    })

    it('Execução de bot apagado diz Bot apagado', async () => {
      const { wrapper } = await mountDetail(makeAutomation({ bot: { botId: 'sumiu', runsIn: 'new', resultsTo: 'chat' } }))
      expect(text(wrapper, 'execution-target')).toBe('Bot apagado')
    })

    it('Execução de projeto: Agente padrão, o Projeto e a Conversa', async () => {
      const { wrapper } = await mountDetail(makeAutomation({ bot: null, projectId: 7, workspacePath: '/x', reuseSession: true }))
      expect(text(wrapper, 'execution-agent')).toBe('Padrão das Preferências')
      expect(wrapper.get('[data-test="execution-target-label"]').text()).toBe('Projeto')
      expect(text(wrapper, 'execution-target')).toBe('loja-online')
      expect(text(wrapper, 'execution-session')).toBe('Continua a última conversa aberta')
    })

    it('a sessão nova a cada run e o modelo da automação', async () => {
      const { wrapper } = await mountDetail(makeAutomation({ bot: null, projectId: 7, reuseSession: false, model: 'haiku', effort: 'high' }))
      expect(text(wrapper, 'execution-session')).toBe('Nova a cada execução')
      expect(text(wrapper, 'execution-agent')).toBe('Haiku 4.5, raciocínio alto')
    })
  })

  describe('ações', () => {
    it('Pausar manda enabled=false e vira Retomar', async () => {
      const bodies: unknown[] = []
      handlers['PATCH /api/automations/a1'] = (init) => {
        bodies.push(JSON.parse(String(init?.body)))
        return jsonResponse({ automation: makeAutomation({ enabled: false }) })
      }
      const { wrapper } = await mountDetail(makeAutomation())
      expect(text(wrapper, 'automation-toggle')).toBe('Pausar')
      await wrapper.get('[data-test="automation-toggle"]').trigger('click')
      await flushPromises()
      expect(bodies).toEqual([{ enabled: false }])
      expect(useAutomationsStore().byId('a1')?.enabled).toBe(false)
      expect(useNoticeStore().action?.label).toBe('Desfazer')
    })

    it('numa pausada o botão diz Retomar e manda enabled=true', async () => {
      const bodies: unknown[] = []
      handlers['PATCH /api/automations/a1'] = (init) => {
        bodies.push(JSON.parse(String(init?.body)))
        return jsonResponse({ automation: makeAutomation({ enabled: true }) })
      }
      const { wrapper } = await mountDetail(makeAutomation({ enabled: false }))
      expect(text(wrapper, 'automation-toggle')).toBe('Retomar')
      await wrapper.get('[data-test="automation-toggle"]').trigger('click')
      await flushPromises()
      expect(bodies).toEqual([{ enabled: true }])
    })

    it('Rodar agora pede o run e fica desabilitado, dizendo Iniciando…, durante o pedido', async () => {
      let release: () => void = () => {}
      handlers['POST /api/automations/a1/run'] = () => new Promise<Response>((resolve) => { release = () => resolve(jsonResponse({ run: makeAutomationRun() })) })
      const { wrapper } = await mountDetail(makeAutomation())
      const button = wrapper.get('[data-test="automation-run-now"]')
      expect(button.text()).toBe('Rodar agora')
      await button.trigger('click')
      expect(button.text()).toBe('Iniciando…')
      expect(button.attributes('disabled')).toBeDefined()
      await button.trigger('click')
      release()
      await flushPromises()
      expect(button.text()).toBe('Rodar agora')
      expect(button.attributes('disabled')).toBeUndefined()
      expect(useNoticeStore().message).toBe('Execução na fila.')
    })

    it('Editar vem desabilitado até quem usa a página ligar o editor, e então avisa', async () => {
      const { wrapper } = await mountDetail(makeAutomation())
      expect(wrapper.get('[data-test="automation-edit"]').attributes('disabled')).toBeDefined()
      expect(wrapper.get('[data-test="automation-edit"]').text()).toBe('Editar')
      await wrapper.setProps({ editable: true })
      await wrapper.get('[data-test="automation-edit"]').trigger('click')
      expect(wrapper.emitted('edit')).toHaveLength(1)
    })

    it('uma espera não tem Editar', async () => {
      const { wrapper } = await mountDetail(makeAutomation({ schedule: null, once: { by: at(18, 17) } }), { editable: true })
      expect(wrapper.find('[data-test="automation-edit"]').exists()).toBe(false)
    })

    it('o menu Ações da automação apaga depois de confirmar e avisa que foi apagada', async () => {
      handlers['DELETE /api/automations/a1'] = () => jsonResponse(undefined, 204)
      const { wrapper } = await mountDetail(makeAutomation())
      const menu = wrapper.get('[data-test="automation-actions"]')
      expect(menu.attributes('aria-label')).toBe('Ações da automação')
      await menu.trigger('click')
      const item = document.body.querySelector<HTMLElement>('[data-test="more-menu-item"][data-id="delete"]')!
      expect(item.textContent).toBe('Apagar automação')
      item.click()
      await flushPromises()
      expect(document.body.querySelector('[role="dialog"] h2')!.textContent).toBe('Apagar a automação “Resumo diário”?')
      expect(document.body.querySelector('[data-test="automation-delete-body"]')!.textContent).toBe('O histórico de execuções também é apagado.')
      document.body.querySelector<HTMLElement>('[data-test="confirm-ok"]')!.click()
      await flushPromises()
      expect(useAutomationsStore().byId('a1')).toBeUndefined()
      expect(wrapper.emitted('deleted')).toHaveLength(1)
    })

    it('enquanto apaga, o detalhe fica na tela e nunca mostra que a automação não existe mais', async () => {
      let release: () => void = () => {}
      handlers['DELETE /api/automations/a1'] = () => new Promise<Response>((resolve) => { release = () => resolve(jsonResponse(undefined, 204)) })
      const { wrapper } = await mountDetail(makeAutomation())
      await wrapper.get('[data-test="automation-actions"]').trigger('click')
      document.body.querySelector<HTMLElement>('[data-test="more-menu-item"][data-id="delete"]')!.click()
      await flushPromises()
      document.body.querySelector<HTMLElement>('[data-test="confirm-ok"]')!.click()
      await flushPromises()
      // The store drops the automation (the screen passes null) before `deleted` takes the page away.
      await wrapper.setProps({ automation: null })
      expect(wrapper.find('[data-test="automation-not-found"]').exists()).toBe(false)
      expect(wrapper.get('h2').text()).toBe('Resumo diário')
      release()
      await flushPromises()
      expect(wrapper.find('[data-test="automation-not-found"]').exists()).toBe(false)
      expect(wrapper.emitted('deleted')).toHaveLength(1)
    })

    it('cancelar a confirmação não apaga', async () => {
      const { wrapper } = await mountDetail(makeAutomation())
      await wrapper.get('[data-test="automation-actions"]').trigger('click')
      document.body.querySelector<HTMLElement>('[data-test="more-menu-item"][data-id="delete"]')!.click()
      await flushPromises()
      document.body.querySelector<HTMLElement>('[data-test="confirm-cancel"]')!.click()
      await flushPromises()
      expect(useAutomationsStore().byId('a1')).toBeDefined()
      expect(wrapper.emitted('deleted')).toBeUndefined()
    })
  })

  it('o link de voltar leva à lista', async () => {
    const { wrapper } = await mountDetail(makeAutomation())
    expect(wrapper.get('[data-test="automation-back"]').attributes('href')).toBe('/automacoes')
  })

  it('uma automação que não existe mais diz isso e leva de volta', async () => {
    const { wrapper } = await mountDetail(null)
    expect(text(wrapper, 'automation-not-found')).toContain('Esta automação não existe mais')
    const back = wrapper.get('[data-test="automation-go-back"]')
    expect(back.text()).toBe('Ir para Automações')
    expect(back.attributes('href')).toBe('/automacoes')
    expect(wrapper.find('[data-test="automation-run-now"]').exists()).toBe(false)
  })
})

it.each([
  ['signed-out', true], ['missing', true], ['unread', true], ['signed-in', false],
])('avisa no detalhe de evento GitHub quando o estado é %s', async (status, warns) => {
  handlers['GET /api/bots/b1/github'] = () => jsonResponse({ status, login: 'ana', watching: { prs: 0, issues: 0, runs: 0, unknown: 0 } })
  const { wrapper } = await mountDetail(makeAutomation({ on: [{ source: 'github', event: 'ci_finished' }] }))
  const note = wrapper.find('[data-test="github-wont-fire"]')
  expect(note.exists()).toBe(warns)
  if (status === 'unread') expect(note.text()).toBe('Não foi possível verificar a conexão com o GitHub neste computador.')
  else if (warns) expect(note.text()).toBe('Não vai disparar: o GitHub não está conectado neste computador')
})
