import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import AutomationRunDetails from '../AutomationRunDetails.vue'
import { createAppRouter } from '../../../../router'
import { useAutomationsStore } from '../../../../stores/automations'
import { useNoticeStore } from '../../../../stores/notice'
import { jsonResponse, makeAutomation, makeAutomationRun, routeFetch } from '../../../../test/factories'
import type { Automation, AutomationRun } from '../../../../types/automations'

enableAutoUnmount(afterEach)
afterEach(() => vi.unstubAllGlobals())

const NOW = new Date(2026, 11, 16, 10, 0, 0).getTime()
const at = (hour: number, minute = 0, second = 0) => new Date(2026, 11, 16, hour, minute, second).getTime()

let posts: string[]
let handlers: Record<string, (init?: RequestInit) => Response | Promise<Response>>

beforeEach(() => {
  setActivePinia(createPinia())
  posts = []
  handlers = {}
})

async function mountRun(run: AutomationRun | null, automation: Automation | null = makeAutomation()) {
  const store = useAutomationsStore()
  store.automations = automation ? [automation] : []
  store.loaded = true
  vi.stubGlobal('fetch', routeFetch({
    'GET /api/automations/runs/r1': () => (run ? jsonResponse({ run }) : jsonResponse({ detail: 'Run não encontrado' }, 404)),
    'POST /api/automations/a1/run': () => { posts.push('run'); return jsonResponse({ run: makeAutomationRun({ id: 'r9' }) }) },
    ...handlers,
  }))
  const router = createAppRouter(createMemoryHistory())
  await router.push('/')
  await router.push('/automacoes/runs/r1')
  const wrapper = mount(AutomationRunDetails, { props: { runId: 'r1', now: NOW }, global: { plugins: [router] } })
  await flushPromises()
  return { wrapper, router }
}

const text = (wrapper: Awaited<ReturnType<typeof mountRun>>['wrapper'], name: string) => wrapper.get(`[data-test="${name}"]`).text()

describe('AutomationRunDetails', () => {
  it('run concluído: título, pílula, linha do horário e a saída em markdown', async () => {
    const { wrapper } = await mountRun(makeAutomationRun({
      runNumber: 3, status: 'completed', scheduledFor: at(9), startedAt: at(9, 0, 5), outputSnapshot: 'Tudo **certo** hoje.',
    }))
    expect(text(wrapper, 'run-title')).toBe('Execução 3')
    expect(text(wrapper, 'run-status')).toBe('Deu certo')
    expect(text(wrapper, 'run-meta')).toBe('Prevista para 09h, Agendada')
    expect(wrapper.get('[data-test="run-output-body"] strong').text()).toBe('certo')
    expect(text(wrapper, 'run-output-title')).toBe('Resposta')
    expect(wrapper.find('[data-test="run-failed"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="run-precheck"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="run-output-truncated"]').exists()).toBe(false)
  })

  it('escapa HTML cru da saída', async () => {
    const { wrapper } = await mountRun(makeAutomationRun({ outputSnapshot: '<img src=x onerror=alert(1)>' }))
    expect(wrapper.find('[data-test="run-output-body"] img').exists()).toBe(false)
  })

  it('começou mais de um minuto depois do agendado: mostra os dois horários', async () => {
    const { wrapper } = await mountRun(makeAutomationRun({ scheduledFor: at(9), startedAt: at(9, 3), trigger: 'scheduled' }))
    expect(text(wrapper, 'run-meta')).toBe('Prevista para 09h, Começou 09:03, Agendada')
  })

  it('run manual, sem horário agendado, diz quando iniciou', async () => {
    const { wrapper } = await mountRun(makeAutomationRun({ scheduledFor: null, startedAt: at(9, 30), trigger: 'manual' }))
    expect(text(wrapper, 'run-meta')).toBe('Começou 09:30, A pedido')
  })

  it('sem número, o título é o horário agendado', async () => {
    const { wrapper } = await mountRun(makeAutomationRun({ runNumber: 0, scheduledFor: at(9, 30) }))
    expect(text(wrapper, 'run-title')).toBe('09:30')
  })

  it('run que falhou: o erro vem junto, e a saída diz que não há', async () => {
    const { wrapper } = await mountRun(makeAutomationRun({ status: 'dispatch_failed', error: 'O agente não respondeu.' }))
    expect(text(wrapper, 'run-failed')).toBe('A execução falhou. O agente não respondeu.')
    expect(text(wrapper, 'run-no-output')).toBe('Sem resposta guardada.')
    expect(wrapper.get('[data-test="run-status"]').attributes('data-status')).toBe('dispatch_failed')
  })

  it('a execução que não achou nada diz isso com palavras, e não com o código do agente', async () => {
    const { wrapper } = await mountRun(makeAutomationRun({ status: 'completed', outputSnapshot: 'NO_REPLY\n' }))
    expect(text(wrapper, 'run-no-output')).toBe('Rodou e não achou nada para contar.')
    expect(wrapper.text()).not.toContain('NO_REPLY')
  })

  it('run que falhou sem erro usa o texto de reserva', async () => {
    const { wrapper } = await mountRun(makeAutomationRun({ status: 'dispatch_failed', error: null }))
    expect(text(wrapper, 'run-failed')).toBe('A execução falhou.')
  })

  it('pulado pelo precheck: o código e o fim da saída do comando', async () => {
    const lines = Array.from({ length: 30 }, (_, i) => `linha ${i + 1}`).join('\n')
    const { wrapper } = await mountRun(makeAutomationRun({
      status: 'skipped_precheck', error: 'O comando de checagem saiu com o código 2.',
      precheckResult: { exitCode: 2, timedOut: false, error: null, stdout: lines, stderr: 'deu ruim\n' },
    }))
    expect(text(wrapper, 'run-status')).toBe('Pulada pela checagem')
    expect(wrapper.get('[data-test="run-precheck-title"]').text()).toBe('Comando de checagem')
    expect(text(wrapper, 'run-precheck-exit')).toBe('Saiu com o código 2')
    const tail = text(wrapper, 'run-precheck-output')
    expect(tail).toContain('deu ruim')
    expect(tail).toContain('linha 30')
    expect(tail).not.toContain('linha 10\n')
    expect(tail.startsWith('linha 12')).toBe(true)
    expect(wrapper.find('[data-test="run-failed"]').exists()).toBe(false)
  })

  it('precheck sem código (não rodou) não mostra a linha do código', async () => {
    const { wrapper } = await mountRun(makeAutomationRun({
      status: 'skipped_precheck', precheckResult: { exitCode: null, timedOut: true, error: null, stdout: '', stderr: '' },
    }))
    expect(wrapper.find('[data-test="run-precheck"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="run-precheck-exit"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="run-precheck-output"]').exists()).toBe(false)
  })

  it('saída cortada avisa do limite', async () => {
    const { wrapper } = await mountRun(makeAutomationRun({ outputSnapshot: 'abc', outputTruncated: true }))
    expect(text(wrapper, 'run-output-truncated')).toBe('Resposta cortada em 8.000 caracteres.')
  })

  it('run ainda andando chama a saída de última saída salva', async () => {
    const { wrapper } = await mountRun(makeAutomationRun({ status: 'dispatched', outputSnapshot: 'parcial' }))
    expect(text(wrapper, 'run-output-title')).toBe('Última resposta guardada')
  })

  it.each([
    ['dispatch_failed', true],
    ['skipped_unavailable', true],
    ['skipped_needs_interactive_auth', true],
    ['completed', false],
    ['skipped_precheck', false],
    ['skipped_missed', false],
    ['pending', false],
    ['dispatching', false],
    ['dispatched', false],
  ] as const)('"Rodar de novo" no status %s: %s', async (status, shown) => {
    const { wrapper } = await mountRun(makeAutomationRun({ status }))
    expect(wrapper.find('[data-test="run-rerun"]').exists()).toBe(shown)
  })

  it('"Rodar de novo" roda a automação do run agora e avisa que entrou na fila', async () => {
    const { wrapper } = await mountRun(makeAutomationRun({ status: 'dispatch_failed' }))
    await wrapper.get('[data-test="run-rerun"]').trigger('click')
    await flushPromises()
    expect(posts).toEqual(['run'])
    expect(useNoticeStore().message).toBe('Execução na fila.')
  })

  it('"Abrir automação" leva ao detalhe da automação', async () => {
    const { wrapper } = await mountRun(makeAutomationRun())
    const link = wrapper.get('[data-test="run-open-automation"]')
    expect(link.text()).toBe('Abrir automação')
    expect(link.attributes('href')).toBe('/automacoes?automation=a1')
  })

  it('"Ver conversa" de run de bot abre o chat do run na página do bot', async () => {
    const { wrapper } = await mountRun(makeAutomationRun({ sessionId: 's1' }), makeAutomation({ bot: { botId: 'b1', runsIn: 'new', resultsTo: 'chat' } }))
    const link = wrapper.get('[data-test="run-view-conversation"]')
    expect(link.text()).toBe('Ver conversa')
    expect(link.attributes('href')).toBe('/bots/b1?chat=s1')
    expect(wrapper.find('[data-test="run-answered-in-chat"]').exists()).toBe(false)
  })

  it('run de bot que roda no chat diz que respondeu na conversa do bot', async () => {
    const { wrapper } = await mountRun(
      makeAutomationRun({ sessionId: 's1' }),
      makeAutomation({ bot: { botId: 'b1', runsIn: 'chat', resultsTo: 'chat', chat: { sessionId: 's1' } } }),
    )
    expect(text(wrapper, 'run-answered-in-chat')).toBe('Respondido na conversa do bot')
    expect(wrapper.get('[data-test="run-view-conversation"]').attributes('href')).toBe('/bots/b1?chat=s1')
  })

  it('"Ver conversa" de run de projeto abre a sessão', async () => {
    const { wrapper } = await mountRun(makeAutomationRun({ sessionId: 's7' }), makeAutomation({ bot: null, projectId: 7 }))
    expect(wrapper.get('[data-test="run-view-conversation"]').attributes('href')).toBe('/sessions/s7')
  })

  it('sem conversa, não há "Ver conversa"', async () => {
    const { wrapper } = await mountRun(makeAutomationRun({ sessionId: null }))
    expect(wrapper.find('[data-test="run-view-conversation"]').exists()).toBe(false)
  })

  it('run que não existe: avisa e oferece voltar', async () => {
    const { wrapper } = await mountRun(null)
    expect(text(wrapper, 'run-not-found')).toContain('Esta execução não existe mais')
    const back = wrapper.get('[data-test="run-go-back"]')
    expect(back.text()).toBe('Ir para Automações')
    expect(back.attributes('href')).toBe('/automacoes')
    expect(wrapper.find('[data-test="run-detail"]').exists()).toBe(false)
  })

  it('lê de novo quando a lista das automações muda', async () => {
    let status = 'dispatched'
    handlers['GET /api/automations/runs/r1'] = () => jsonResponse({ run: makeAutomationRun({ status: status as 'dispatched' }) })
    const { wrapper } = await mountRun(null)
    status = 'completed'
    useAutomationsStore().version++
    await flushPromises()
    expect(text(wrapper, 'run-status')).toBe('Deu certo')
  })

  it('Esc volta à página de onde veio', async () => {
    const { router } = await mountRun(makeAutomationRun())
    // The memory history does not keep `back` as the browser's does: the state says there is a page behind.
    Object.defineProperty(router.options.history, 'state', { value: { back: '/inicio' } })
    const back = vi.spyOn(router, 'back').mockImplementation(() => {})
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }))
    await flushPromises()
    expect(back).toHaveBeenCalledOnce()
    expect(router.currentRoute.value.path).toBe('/automacoes/runs/r1')
  })

  it('Esc sem histórico vai ao detalhe da automação', async () => {
    const store = useAutomationsStore()
    store.automations = [makeAutomation()]
    store.loaded = true
    vi.stubGlobal('fetch', routeFetch({ 'GET /api/automations/runs/r1': () => jsonResponse({ run: makeAutomationRun() }) }))
    const router = createAppRouter(createMemoryHistory())
    await router.push('/automacoes/runs/r1')
    mount(AutomationRunDetails, { props: { runId: 'r1', now: NOW }, global: { plugins: [router] } })
    await flushPromises()
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }))
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/automacoes?automation=a1')
  })

  it('Esc num campo de texto não volta', async () => {
    const { router, wrapper } = await mountRun(makeAutomationRun())
    const input = document.createElement('input')
    document.body.appendChild(input)
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    await flushPromises()
    input.remove()
    expect(router.currentRoute.value.path).toBe('/automacoes/runs/r1')
    expect(wrapper.exists()).toBe(true)
  })
})
