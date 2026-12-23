import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import SidebarSessionRow from '../SidebarSessionRow.vue'
import { createAppRouter } from '../../../router'
import { useLabelsStore } from '../../../stores/labels'
import { useProjectsStore } from '../../../stores/projects'
import { clockNow } from '../../../minuteClock'
import { tomorrowAt9 } from '../../../conversation/marks'
import { makeLabel, makeProject, makeSession } from '../../../test/factories'

enableAutoUnmount(afterEach)
afterEach(() => vi.useRealTimers())
let pinia: Pinia
beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
})

async function mountRow(overrides: Parameters<typeof makeSession>[0], path = '/inbox', extraProps: Record<string, unknown> = {}) {
  const router = createAppRouter(createMemoryHistory())
  await router.push(path)
  await router.isReady()
  const wrapper = mount(SidebarSessionRow, { props: { session: makeSession(overrides), ...extraProps }, global: { plugins: [pinia, router] } })
  await flushPromises()
  return wrapper
}

describe('linha de conversa do menu', () => {
  it('em espera comum mostra há quanto tempo foi a última interação', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-10-02T12:00:00Z'))
    clockNow.value = Date.now()
    const at = Math.floor(Date.now() / 1000) - 3 * 60
    const row = await mountRow({ display_state: 'waiting', last_activity_at: at })
    const age = row.find('[data-test="row-age"]')
    expect(age.text()).toBe('3 min')
    expect(age.attributes('title')).toContain('Última interação')
  })

  it('mostra a bolinha de fechamento', async () => {
    const row = await mountRow({ display_state: 'waiting', closure_verdict: 'incomplete' })
    expect(row.get('[data-test="closure-mark"]').attributes('aria-label')).toBe('Entrega incompleta')
    const none = await mountRow({ display_state: 'waiting', closure_verdict: null })
    expect(none.find('[data-test="closure-mark"]').exists()).toBe(false)
  })

  it('em execução exibe Rodando e mantém a última interação na dica', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-10-02T12:00:00Z'))
    clockNow.value = Date.now()
    const row = await mountRow({ display_state: 'running', last_activity_at: Math.floor(Date.now() / 1000) - 5 })
    expect(row.get('[data-test="row-status"]').text()).toBe('Rodando')
    expect(row.get('[data-test="row-status"]').attributes('title')).toContain('Última interação')
    expect(row.find('[data-test="row-age"]').exists()).toBe(false)
  })

  it('mostra o tempo em toda conversa, mesmo a que nada pede', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-10-02T12:00:00Z'))
    clockNow.value = Date.now()
    const row = await mountRow({ display_state: 'finished', last_activity_at: Math.floor(Date.now() / 1000) - 2 * 3600 })
    expect(row.get('[data-test="row-age"]').text()).toBe('2 h')
  })

  it('o tempo avança sozinho com o relógio', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-10-02T12:00:00Z'))
    clockNow.value = Date.now()
    const at = Math.floor(Date.now() / 1000) - 59 * 60
    const row = await mountRow({ display_state: 'waiting', last_activity_at: at })
    expect(row.find('[data-test="row-age"]').text()).toBe('59 min')
    // the shared interval may have been armed under an earlier test's fake timers, so tick the clock by hand
    // (the 30 s interval itself is covered in minuteClock.spec.ts)
    vi.setSystemTime(Date.now() + 60_000)
    clockNow.value = Date.now()
    await row.vm.$nextTick()
    expect(row.find('[data-test="row-age"]').text()).toBe('1 h')
  })

  it('esconde o quadradinho do projeto com hideProject', async () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1, name: 'loja-online' })]
    const wrapper = await mountRow({ project_id: 1 }, '/inbox', { hideProject: true })
    expect(wrapper.find('[data-test="row-project"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="row-title"]').exists()).toBe(true)
  })

  it('mostra o triângulo discreto quando a conversa aguarda sem novidade', async () => {
    const wrapper = await mountRow({ display_state: 'waiting', unread: false })
    expect(wrapper.find('[data-shape]').classes()).toContain('text-fg-subtle')
    expect(wrapper.find('[data-shape]').classes()).not.toContain('text-secondary')
  })

  it('mostra o triângulo laranja quando a conversa aguarda com novidade', async () => {
    const wrapper = await mountRow({ display_state: 'waiting', unread: true })
    expect(wrapper.find('[data-shape]').classes()).toContain('text-secondary')
    expect(wrapper.find('[data-shape]').classes()).not.toContain('text-fg-subtle')
  })

  it('mantém o triângulo laranja quando há pergunta, permissão ou plano esperando, mesmo vista', async () => {
    for (const kind of ['tool', 'question', 'plan'] as const) {
      const wrapper = await mountRow({ display_state: 'waiting', unread: false, pending_kind: kind })
      expect(wrapper.find('[data-shape]').classes()).toContain('text-secondary')
    }
  })

  it('mantém o triângulo laranja quando a conversa está com erro, mesmo vista', async () => {
    const wrapper = await mountRow({ display_state: 'waiting', unread: false, state: 'error' })
    expect(wrapper.find('[data-shape]').classes()).toContain('text-secondary')
  })

  it('usa fundo card na linha atual e fg-muted nas demais', async () => {
    const current = await mountRow({ session_id: 'x1' }, '/sessions/x1')
    expect(current.classes()).toContain('bg-card')
    expect(current.classes()).not.toContain('bg-elevated')
    const other = await mountRow({ session_id: 'x2' }, '/sessions/x1')
    expect(other.classes()).toContain('text-fg-muted')
    expect(other.classes()).not.toContain('bg-card')
  })

  it('mostra o projeto como quadradinho colorido, com o nome na dica e para leitor de tela', async () => {
    useProjectsStore(pinia).projects = [makeProject({ id: 1, name: 'loja-online', color: '#B28CFF' })]
    const wrapper = await mountRow({ project_id: 1 })
    const project = wrapper.find('[data-test="row-project"]')
    expect(project.attributes('title')).toBe('loja-online')
    expect(project.get('[data-emoji]').attributes('style')).toContain('background-color')
    expect(project.find('.sr-only').text()).toBe('loja-online')
    const html = wrapper.html()
    expect(html.indexOf('row-title')).toBeLessThan(html.indexOf('row-project'))
  })

  it('aninhada: linha compacta e apagada quando não pede nada', async () => {
    const quiet = await mountRow({ session_id: 'q', display_state: 'waiting', unread: false }, '/inbox', { nested: true })
    expect(quiet.classes()).toContain('min-h-7')
    expect(quiet.classes()).toContain('text-fg-subtle')
    expect(quiet.find('[data-test="row-title"]').classes()).toContain('text-[0.78125rem]')
  })

  it('aninhada: fica mais clara quando pede você ou está rodando', async () => {
    const asks = await mountRow({ session_id: 'a', display_state: 'waiting', unread: true }, '/inbox', { nested: true })
    expect(asks.classes()).toContain('text-fg-muted')
    const runs = await mountRow({ session_id: 'r', display_state: 'running' }, '/inbox', { nested: true })
    expect(runs.classes()).toContain('text-fg-muted')
  })

  it('aninhada e atual: fundo card e texto forte', async () => {
    const current = await mountRow({ session_id: 'x1' }, '/sessions/x1', { nested: true })
    expect(current.classes()).toContain('bg-card')
    expect(current.classes()).toContain('text-fg')
  })

  it('sem nested continua com 34px', async () => {
    const row = await mountRow({ session_id: 'n' })
    expect(row.classes()).toContain('min-h-[34px]')
  })
})

describe('marcações na linha', () => {
  it('mostra o ícone da marcação e a data curta da espera', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date(2026, 9, 3, 14, 0))
    clockNow.value = Date.now()
    const row = await mountRow({ mark: 'on_hold', mark_until: tomorrowAt9(new Date()) })
    expect(row.find('[data-test="row-mark"]').attributes('aria-label')).toBe('Em espera')
    expect(row.find('[data-test="row-until"]').text()).toBe('amanhã')
  })

  it('bloqueada mostra a nota no title', async () => {
    const row = await mountRow({ mark: 'blocked', mark_note: 'esperando CI' })
    expect(row.find('[data-test="row-mark"]').attributes('title')).toBe('Bloqueada: esperando CI')
  })

  it('prioridade mostra a estrela', async () => {
    const row = await mountRow({ priority: true })
    expect(row.find('[data-test="row-priority"]').attributes('aria-label')).toBe('Prioridade')
  })

  it('sem marcação não mostra ícones', async () => {
    const row = await mountRow({})
    expect(row.find('[data-test="row-mark"]').exists()).toBe(false)
    expect(row.find('[data-test="row-priority"]').exists()).toBe(false)
  })
})

describe('clique direito', () => {
  it('abre o menu de marcação no lugar do menu do navegador', async () => {
    const row = await mountRow({ session_id: 's1' })
    const event = new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 10, clientY: 20 })
    row.find('a').element.dispatchEvent(event)
    await flushPromises()
    expect(event.defaultPrevented).toBe(true)
    expect(document.body.querySelector('[data-test="mark-popover"]')).not.toBeNull()
  })
  it('os ícones de marcação e prioridade são imagens com rótulo', async () => {
    const row = await mountRow({ session_id: 's1', mark: 'review', priority: true })
    expect(row.find('[data-test="row-mark"]').attributes('role')).toBe('img')
    expect(row.find('[data-test="row-priority"]').attributes('role')).toBe('img')
  })
  it('pela tecla de menu (coordenadas 0,0) abre no canto inferior esquerdo da linha', async () => {
    const row = await mountRow({ session_id: 's1' })
    const link = row.find('a').element
    link.getBoundingClientRect = () => ({ left: 30, bottom: 50, top: 30, right: 130, width: 100, height: 20, x: 30, y: 30, toJSON: () => ({}) })
    link.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 0, clientY: 0 }))
    await flushPromises()
    const popover = document.body.querySelector<HTMLElement>('[data-test="mark-popover"]')!
    expect(popover.style.left).toBe('30px')
    expect(popover.style.top).toBe('50px')
  })
})

describe('etiquetas na linha do menu', () => {
  it('mostra um indicador com os nomes inteiros das etiquetas na linha do título', async () => {
    useLabelsStore(pinia).labels = [1, 2, 3, 4].map((id) => makeLabel({ id, slug: id === 1 ? 'subir-e-acompanhar-deploy' : `et${id}` }))
    const row = await mountRow({ label_ids: [1, 2, 3, 4] })
    const labels = row.get('[data-test="row-labels"]')
    expect(labels.attributes('title')).toContain('subir-e-acompanhar-deploy, et2, et3, et4')
    expect(labels.attributes('aria-label')).toBe(labels.attributes('title'))
    expect(labels.element.parentElement).toBe(row.get('[data-test="row-line"]').element)
  })

  it('sem etiquetas conhecidas não mostra indicador', async () => {
    useLabelsStore(pinia).labels = [makeLabel({ id: 1, slug: 'et1' })]
    for (const label_ids of [[], [99]]) {
      const row = await mountRow({ label_ids })
      expect(row.find('[data-test="row-labels"]').exists()).toBe(false)
      expect(row.find('[data-test="label-badges"]').exists()).toBe(false)
    }
  })

  it('a linha comum mantém o título em uma linha', async () => {
    const row = await mountRow({ label_ids: [] })
    expect(row.get('a').classes()).toContain('items-center')
    expect(row.get('[data-test="row-line"]').element.parentElement).toBe(row.get('a').element)
  })

  it('alinha as etiquetas com o título nos dois tamanhos', async () => {
    useLabelsStore(pinia).labels = [makeLabel({ id: 1, slug: 'et1' })]
    for (const nested of [false, true]) {
      const row = await mountRow({ label_ids: [1] }, '/inbox', { nested })
      const line = row.get('[data-test="row-line"]')
      const labels = row.get('[data-test="row-labels"]')
      expect(line.element.parentElement).toBe(row.get('a').element)
      expect(labels.element.parentElement).toBe(line.element)
      expect(row.get('[data-test="row-title"]').element.parentElement).toBe(line.element)
    }
  })
})

describe('marca de worker de orquestração', () => {
  it('conversa de worker ganha um ícone discreto no grupo de detalhes', async () => {
    const row = await mountRow({ orchestration_role: 'worker', display_state: 'waiting', state: 'idle' })
    const mark = row.get('[data-test="row-worker"]')
    expect(mark.attributes('title')).toBe('Ajudante de outra conversa')
    expect(mark.attributes('aria-label')).toBe('Ajudante de outra conversa')
    expect(mark.classes()).toContain('row-detail')
    expect(mark.element.parentElement).toBe(row.get('[data-test="row-line"]').element)
  })

  it('coordenador e conversa comum não têm a marca', async () => {
    for (const orchestration_role of ['coordinator', null] as const) {
      const row = await mountRow({ orchestration_role })
      expect(row.find('[data-test="row-worker"]').exists()).toBe(false)
    }
  })

  it('entra no resumo compacto junto das outras marcas', async () => {
    useLabelsStore(pinia).labels = [makeLabel({ id: 1, slug: 'et1' })]
    const row = await mountRow({ orchestration_role: 'worker', label_ids: [1], display_state: 'waiting', state: 'idle' })
    expect(row.get('[data-test="row-details"]').attributes('title')).toContain('Ajudante de outra conversa')
  })

  it('worker parado não aparece como "Não lida", "Espera você" nem "Em segundo plano"', async () => {
    const row = await mountRow({ orchestration_role: 'worker', display_state: 'waiting', state: 'idle', unread: false })
    expect(row.find('[data-test="row-status"]').exists()).toBe(false)
  })

  it('worker em erro não vira "Espera você" (não chama a pessoa)', async () => {
    const row = await mountRow({ orchestration_role: 'worker', display_state: 'waiting', state: 'error', unread: false })
    expect(row.find('[data-test="row-status"]').exists()).toBe(false)
  })

  it('worker no pedido de ferramenta mostra "Espera você"', async () => {
    const row = await mountRow({ orchestration_role: 'worker', display_state: 'waiting', state: 'awaiting_decision', pending_kind: 'tool', unread: false })
    expect(row.get('[data-test="row-status"]').text()).toBe('Espera você')
  })
})

describe('título e estado da conversa', () => {
  it('conversa que pede um plano mostra Espera você no canto, com o motivo na dica', async () => {
    const row = await mountRow({ display_state: 'waiting', unread: true, pending_kind: 'plan' })
    const status = row.get('[data-test="row-status"]')
    expect(status.text()).toBe('Espera você')
    expect(status.attributes('title')).toContain('Plano para aprovar')
    expect(status.element.parentElement).toBe(row.get('[data-test="row-line"]').element)
    expect(row.find('[data-test="row-activity"]').exists()).toBe(false)
  })

  it('conversa que roda um plano mantém título e estado estáveis', async () => {
    const row = await mountRow({
      display_state: 'running',
      plan: { path: 'p.md', title: 'Plano', total: 5, done: 2, current: { number: 3, title: 'Segunda tarefa' } },
    })
    expect(row.get('[data-test="row-status"]').text()).toBe('Rodando')
    expect(row.text()).not.toContain('Segunda tarefa')
    expect(row.find('[data-test="plan-segments"]').exists()).toBe(false)
  })

  it('espera comum sem resumo não tem linha de atividade', async () => {
    const row = await mountRow({ display_state: 'waiting', unread: false, digest_short: null })
    expect(row.find('[data-test="row-activity"]').exists()).toBe(false)
  })

  it('não lida: título em fg e peso médio; lida: sem os dois', async () => {
    const unread = await mountRow({ display_state: 'waiting', unread: true })
    expect(unread.get('[data-test="row-title"]').classes()).toContain('text-fg')
    expect(unread.get('[data-test="row-title"]').classes()).toContain('font-medium')
    expect(unread.get('[data-test="row-status"]').text()).toBe('Resposta nova')
    const read = await mountRow({ display_state: 'waiting', unread: false })
    expect(read.get('[data-test="row-title"]').classes()).not.toContain('text-fg')
    expect(read.get('[data-test="row-title"]').classes()).not.toContain('font-medium')
  })

  it('o título não lido vence a cor apagada da linha aninhada', async () => {
    const row = await mountRow({ display_state: 'waiting', unread: true }, '/inbox', { nested: true })
    expect(row.get('[data-test="row-title"]').classes()).toContain('text-fg')
  })
})

describe('linha do menu com trabalho que dura', () => {
  beforeEach(() => { clockNow.value = Date.now() })
  it('em segundo plano diz isso, no tom de quem trabalha', async () => {
    const row = await mountRow({ display_state: 'background', state: 'idle' })
    expect(row.get('[data-test="row-status"]').text()).toBe('Em segundo plano')
    expect(row.get('[data-test="row-status"]').classes()).not.toContain('text-secondary-soft')
  })

  it('parece parada aparece no lugar de "Rodando", em amarelo de aviso', async () => {
    const row = await mountRow({ display_state: 'running', state: 'running', stalled_since: Math.floor(Date.now() / 1000) - 360 })
    const status = row.get('[data-test="row-status"]')
    expect(status.text()).toBe('Parece parada')
    expect(status.classes()).toContain('text-warning-soft')
  })

  it('mostra o selo de agendamento', async () => {
    const row = await mountRow({ display_state: 'waiting', crons: [{ id: 'a', schedule: '7 * * * *', recurring: true, prompt: 'diga oi' }] })
    expect(row.get('[data-test="cron-badge"]').attributes('aria-label')).toBe('1 agendamento')
  })

  it('a prop automationRun põe o ícone de agenda; sem ela a linha não muda', async () => {
    const marked = await mountRow({ display_state: 'waiting' }, '/inbox', { automationRun: true })
    const icon = marked.get('[data-test="row-automation-run"]')
    expect(icon.attributes('aria-label')).toBe('Execução de automação')
    expect(icon.attributes('role')).toBe('img')
    const plain = await mountRow({ display_state: 'waiting' })
    expect(plain.find('[data-test="row-automation-run"]').exists()).toBe(false)
  })
})

describe('ronda de automação que parou com erro', () => {
  it('fica com o sinal de erro, sem o âmbar de quem espera', async () => {
    const row = await mountRow({
      bot: { id: 'b1', name: 'Ana', mascot: 'A1', color: '#b3dbf4', home: false }, automation_run: { automation_id: 'a1', run_id: 'r1', run_number: 1 },
      display_state: 'waiting', state: 'error',
    })
    expect(row.get('[data-shape]').attributes('data-shape')).toBe('error')
    const status = row.get('[data-test="row-status"]')
    expect(status.text()).toBe('Erro')
    expect(status.classes()).toContain('text-diff-del-fg')
  })
})
