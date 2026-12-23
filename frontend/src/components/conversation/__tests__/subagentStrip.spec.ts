import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { jsonResponse, routeFetch } from '../../../test/factories'
import { clockNow } from '../../../minuteClock'
import SubagentStrip from '../SubagentStrip.vue'
import type { SubagentEntry } from '../../../conversation/subagents'

const entry = (id: string, status: SubagentEntry['status'], extra: Partial<SubagentEntry> = {}): SubagentEntry => ({
  id, type: 'agent', kind: 'reviewer', description: `desc ${id}`, status, lastAction: `Read ${id}.py`, startedAt: null, lastActivityAt: null, model: null, ...extra,
})
const rows = (w: ReturnType<typeof mount>) => w.findAll('[data-test="subagent-row"]')

describe('faixa de subagentes', () => {
  it('não renderiza nada sem subagentes', () => {
    const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [] } })
    expect(w.find('[data-test="subagent-strip"]').exists()).toBe(false)
  })

  it('até 3 mostra a lista direto, com tipo, descrição, estado e última ação', () => {
    const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [entry('a', 'running'), entry('b', 'completed'), entry('c', 'failed')] } })
    expect(w.find('[data-test="subagent-summary"]').exists()).toBe(false)
    expect(rows(w)).toHaveLength(3)
    const first = rows(w)[0]!
    expect(first.text()).toContain('reviewer')
    expect(first.text()).toContain('desc a')
    expect(first.text()).toContain('Read a.py')
    expect(first.find('[data-status="running"]').attributes('aria-label')).toBe('Rodando')
    expect(rows(w)[1]!.find('[data-status="completed"]').attributes('aria-label')).toBe('Concluído')
    expect(rows(w)[2]!.find('[data-status="failed"]').attributes('aria-label')).toBe('Com erro')
  })

  it('o hover da linha usa card: fg-subtle (última ação, tempo, estado) não passa de 4,5:1 sobre elevated', () => {
    const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [entry('a', 'completed')] } })
    expect(rows(w)[0]!.classes()).toContain('hover:bg-card')
    expect(rows(w)[0]!.classes()).not.toContain('hover:bg-elevated')
  })

  it('mostra o modelo ao lado do tipo, com o id completo na dica', () => {
    const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [entry('a', 'running', { model: 'claude-sonnet-5-5' })] } })
    const chip = rows(w)[0]!.find('[data-test="model-chip"]')
    expect(chip.text()).toBe('Sonnet 5.5')
    expect(chip.attributes('title')).toBe('claude-sonnet-5-5')
  })

  it('em coluna estreita a descrição cede primeiro, depois o tipo; o modelo, o tempo e o estado não encolhem', () => {
    const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [entry('a', 'running', {
      kind: 'superpowers:code-reviewer-extra-long', model: 'claude-opus-4-7[1m]', startedAt: Math.floor(clockNow.value / 1000) - 60, lastActivityAt: Math.floor(clockNow.value / 1000) - 60,
    })] } })
    const row = rows(w)[0]!
    const kind = row.find('[data-test="subagent-kind"]')
    const chip = row.find('[data-test="model-chip"]')
    const desc = row.find('[data-test="subagent-desc"]')
    // A description with a base of 0 only gets what the others leave, so the chips shrink after it is gone.
    expect(desc.classes()).toEqual(expect.arrayContaining(['min-w-0', 'grow', 'basis-0', 'truncate']))
    expect(kind.classes()).toEqual(expect.arrayContaining(['min-w-0', 'max-w-[10rem]', 'truncate']))
    expect(kind.classes()).not.toContain('shrink-0')
    expect(chip.classes()).toEqual(expect.arrayContaining(['shrink-0', 'max-w-[8rem]', 'truncate']))
    expect(kind.attributes('title')).toBe('superpowers:code-reviewer-extra-long')
    expect(chip.attributes('title')).toBe('claude-opus-4-7[1m]')
    expect(chip.text()).toBe('Opus 4.7 (1M)')
    expect(row.find('[data-test="subagent-time"]').classes()).toContain('shrink-0')
    expect(row.find('[data-test="subagent-state"]').classes()).toContain('shrink-0')
    expect(row.find('[data-test="subagent-state"]').text()).toBe('Rodando')
  })

  it('sem modelo não desenha o chip', () => {
    const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [entry('a', 'running')] } })
    expect(w.find('[data-test="model-chip"]').exists()).toBe(false)
  })

  it('comando não leva chip de modelo', () => {
    const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [entry('a', 'running', { type: 'command', kind: 'Comando', model: 'sonnet' })] } })
    expect(w.find('[data-test="model-chip"]').exists()).toBe(false)
  })

  it('estado parado tem rótulo próprio', () => {
    const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [entry('a', 'running'), entry('b', 'stopped')] } })
    expect(rows(w)[1]!.find('[data-status="stopped"]').attributes('aria-label')).toBe('Parado')
  })

  it('clicar na linha pede para ir ao cartão', async () => {
    const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [entry('a', 'running'), entry('b', 'completed')] } })
    await rows(w)[1]!.trigger('click')
    expect(w.emitted('select')).toEqual([['b']])
  })

  it('mais de 3 mostra o resumo recolhido; clicar abre a lista e de novo recolhe', async () => {
    const entries = [entry('a', 'running'), entry('b', 'running'), entry('c', 'running'), entry('d', 'completed')]
    const w = mount(SubagentStrip, { props: { sessionId: 's1', entries } })
    const summary = w.find('[data-test="subagent-summary"]')
    expect(w.get('[data-test="subagent-counts"]').text()).toBe('3 rodando, 1 concluído')
    expect(summary.element.tagName).toBe('BUTTON')
    expect(summary.attributes('aria-label')).toBe('Ver todos os ajudantes')
    expect(summary.attributes('aria-expanded')).toBe('false')
    expect(rows(w)).toHaveLength(0)
    await summary.trigger('click')
    expect(summary.attributes('aria-expanded')).toBe('true')
    expect(summary.attributes('aria-label')).toBe('Recolher a lista de ajudantes')
    expect(rows(w)).toHaveLength(4)
    await summary.trigger('click')
    expect(rows(w)).toHaveLength(0)
  })

  it('a barra tem rótulo, contagens e a descrição do último item rodando, sem borda própria', () => {
    const entries = [entry('a', 'running', { description: 'primeiro' }), entry('b', 'running', { description: 'segundo' }), entry('c', 'completed', { description: 'terceiro' }), entry('d', 'completed')]
    const w = mount(SubagentStrip, { props: { sessionId: 's1', entries } })
    const bar = w.get('[data-test="subagent-bar"]')
    expect(bar.text()).toContain('Ajudantes')
    expect(w.get('[data-test="subagent-counts"]').text()).toBe('2 rodando, 2 concluídos')
    expect(w.get('[data-test="subagent-current"]').text()).toContain('segundo')
    const strip = w.get('[data-test="subagent-strip"]')
    expect(strip.classes()).not.toContain('border')
    expect(strip.classes()).not.toContain('rounded-lg')
    expect(bar.classes()).toContain('border-b')
  })

  it('o relógio do último item rodando aparece junto da descrição', () => {
    const entries = [entry('x', 'completed'), entry('y', 'completed'), entry('a', 'running', { description: 'um', startedAt: 1000, lastActivityAt: 1000 }), entry('b', 'running', { description: 'dois', startedAt: 1000, lastActivityAt: 1000 })]
    const w = mount(SubagentStrip, { props: { sessionId: 's1', entries } })
    const [desc, clock] = w.get('[data-test="subagent-current"]').findAll('span')
    expect(desc!.text()).toBe('dois')
    expect(clock!.text()).not.toBe('')
    expect(clock!.classes()).toContain('tabular-nums')
  })

  it('sem nada rodando, a barra não mostra a descrição atual nem o botão de parar', () => {
    const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [entry('a', 'completed'), entry('b', 'failed')] } })
    expect(w.find('[data-test="subagent-bar"]').exists()).toBe(true)
    expect(w.find('[data-test="subagent-current"]').exists()).toBe(false)
    expect(w.find('[data-test="subagent-stop"]').exists()).toBe(false)
  })

  it('com 3 itens ou menos a lista aparece direto e não há botão de seta', () => {
    const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [entry('a', 'running'), entry('b', 'completed')] } })
    expect(w.find('[data-test="subagent-summary"]').exists()).toBe(false)
    expect(rows(w)).toHaveLength(2)
  })

  it('o botão de parar fica dentro da barra', () => {
    const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [entry('a', 'running')] } })
    expect(w.get('[data-test="subagent-bar"]').element.contains(w.get('[data-test="subagent-stop"]').element)).toBe(true)
  })

  it('linhas são botões alcançáveis pelo teclado', () => {
    const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [entry('a', 'running')] } })
    const row = rows(w)[0]!
    expect(row.element.tagName).toBe('BUTTON')
    expect(row.attributes('type')).toBe('button')
  })

  it('região nomeada para leitores de tela', () => {
    const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [entry('a', 'running')] } })
    const region = w.find('[data-test="subagent-strip"]')
    expect(region.attributes('role')).toBe('region')
    expect(region.attributes('aria-label')).toBe('Ajudantes')
  })

  it('sem última ação não deixa linha vazia', () => {
    const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [entry('a', 'running', { lastAction: '' })] } })
    expect(w.find('[data-test="subagent-last-action"]').exists()).toBe(false)
  })

  describe('comandos em background', () => {
    const command = (id: string, status: SubagentEntry['status']) => entry(id, status, { type: 'command', kind: 'Comando', lastAction: '' })

    it('a linha mostra "Comando", a descrição e o estado do comando', async () => {
      const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [command('a', 'running'), command('b', 'completed'), command('c', 'failed'), command('d', 'stopped')] } })
      await w.find('[data-test="subagent-summary"]').trigger('click')
      const first = rows(w)[0]!
      expect(first.text()).toContain('Comando')
      expect(first.text()).toContain('desc a')
      expect(first.text()).toContain('Em segundo plano')
      expect(first.find('[data-status="running"]').attributes('aria-label')).toBe('Em segundo plano')
      expect(rows(w)[1]!.text()).toContain('Concluído')
      expect(rows(w)[2]!.text()).toContain('Falhou')
      expect(rows(w)[3]!.text()).toContain('Parado')
      expect(first.find('[data-test="subagent-last-action"]').exists()).toBe(false)
    })

    it('rodando em verde (espera), concluído continua verde', () => {
      const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [command('a', 'running'), entry('b', 'running'), entry('c', 'completed')] } })
      for (const row of [rows(w)[0]!, rows(w)[1]!]) {
        expect(row.find('[data-status="running"] svg').classes()).toContain('text-ok')
        expect(row.find('[data-status="running"] svg').classes()).not.toContain('text-secondary')
        expect(row.find('.text-ok-soft').exists()).toBe(true)
      }
      expect(rows(w)[2]!.find('[data-status="completed"] svg').classes()).toContain('text-ok')
    })

    it('o giro da barra também é verde', () => {
      const entries = [command('a', 'running'), command('b', 'running'), command('c', 'running'), command('d', 'completed')]
      const w = mount(SubagentStrip, { props: { sessionId: 's1', entries } })
      expect(w.find('[data-test="subagent-bar"] svg').classes()).toContain('text-ok')
    })

    it('clicar na linha de um comando pede para ir ao cartão', async () => {
      const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [command('a', 'running')] } })
      await rows(w)[0]!.trigger('click')
      expect(w.emitted('select')).toEqual([['a']])
    })

    it('o botão deixa de falar só em subagentes', () => {
      const stop = (entries: SubagentEntry[]) => mount(SubagentStrip, { props: { sessionId: 's1', entries } }).find('[data-test="subagent-stop"]').text()
      expect(stop([command('a', 'running')])).toBe('Parar comando')
      expect(stop([command('a', 'running'), command('b', 'running')])).toBe('Parar comandos')
      expect(stop([command('a', 'running'), entry('b', 'running')])).toBe('Parar tarefas')
      expect(stop([command('a', 'running'), entry('b', 'completed')])).toBe('Parar comando')
      expect(stop([command('a', 'completed'), entry('b', 'running')])).toBe('Parar ajudante')
    })

    it('a região e o resumo recolhido falam em tarefas em background quando há comandos', () => {
      const only = mount(SubagentStrip, { props: { sessionId: 's1', entries: [entry('a', 'running')] } })
      expect(only.find('[data-test="subagent-strip"]').attributes('aria-label')).toBe('Ajudantes')
      const mixed = mount(SubagentStrip, { props: { sessionId: 's1', entries: [command('a', 'running'), entry('b', 'running'), entry('c', 'running'), entry('d', 'completed')] } })
      expect(mixed.find('[data-test="subagent-strip"]').attributes('aria-label')).toBe('Em segundo plano')
      expect(mixed.find('[data-test="subagent-bar"]').text()).toContain('Em segundo plano')
      expect(mixed.find('[data-test="subagent-counts"]').text()).toBe('3 rodando, 1 concluído')
    })
  })

  describe('parar subagentes', () => {
    afterEach(() => vi.unstubAllGlobals())
    const stop = (w: ReturnType<typeof mount>) => w.find('[data-test="subagent-stop"]')

    it('aparece enquanto algum roda, sem depender do estado da sessão', () => {
      const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [entry('a', 'running'), entry('b', 'running')] } })
      const button = stop(w)
      expect(button.exists()).toBe(true)
      expect(button.element.tagName).toBe('BUTTON')
      expect(button.attributes('type')).toBe('button')
      expect(button.text()).toBe('Parar ajudantes')
    })

    it('com um só subagente rodando o rótulo fica no singular', () => {
      const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [entry('a', 'running'), entry('b', 'failed')] } })
      expect(stop(w).text()).toBe('Parar ajudante')
    })

    it('também aparece com a lista recolhida', () => {
      const entries = [entry('a', 'running'), entry('b', 'running'), entry('c', 'running'), entry('d', 'completed')]
      const w = mount(SubagentStrip, { props: { sessionId: 's1', entries } })
      expect(rows(w)).toHaveLength(0)
      expect(stop(w).text()).toBe('Parar ajudantes')
    })

    it('some quando nenhum roda', async () => {
      const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [entry('a', 'running')] } })
      expect(stop(w).exists()).toBe(true)
      await w.setProps({ entries: [entry('a', 'stopped'), entry('b', 'completed')] })
      expect(stop(w).exists()).toBe(false)
      expect(w.find('[data-test="subagent-strip"]').exists()).toBe(true)
    })

    it('chama a rota da sessão com o cabeçalho do app e fica desabilitado durante o pedido', async () => {
      let release: (r: Response) => void = () => {}
      const fetchMock = routeFetch({
        'POST /api/sessions/s1/subagents/stop': () => new Promise<Response>((r) => { release = r }),
      })
      vi.stubGlobal('fetch', fetchMock)
      const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [entry('a', 'running')] } })
      await stop(w).trigger('click')
      expect(fetchMock).toHaveBeenCalledTimes(1)
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/sessions/s1/subagents/stop',
        expect.objectContaining({ method: 'POST', headers: expect.objectContaining({ 'X-Maestro': '1' }) }),
      )
      expect(stop(w).attributes('disabled')).toBeDefined()
      await stop(w).trigger('click')
      expect(fetchMock).toHaveBeenCalledTimes(1)
      release(jsonResponse({}, 202))
      await flushPromises()
      expect(stop(w).attributes('disabled')).toBeUndefined()
      expect(w.find('[data-test="subagent-stop-error"]').exists()).toBe(false)
    })

    it('mostra o erro do servidor e permite tentar de novo', async () => {
      let status = 500
      vi.stubGlobal('fetch', routeFetch({
        'POST /api/sessions/s1/subagents/stop': () => (status === 500 ? jsonResponse({ detail: 'Não deu para parar.' }, 500) : jsonResponse({}, 202)),
      }))
      const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [entry('a', 'running')] } })
      await stop(w).trigger('click')
      await flushPromises()
      const error = w.find('[data-test="subagent-stop-error"]')
      expect(error.text()).toContain('Não deu para parar.')
      expect(error.attributes('role')).toBe('alert')
      expect(stop(w).attributes('disabled')).toBeUndefined()
      status = 202
      await stop(w).trigger('click')
      await flushPromises()
      expect(w.find('[data-test="subagent-stop-error"]').exists()).toBe(false)
    })
  })

  describe('tempo de cada subagente', () => {
    const NOW = new Date('2026-10-03T12:00:00Z')
    const ago = (minutes: number) => Math.floor(NOW.getTime() / 1000) - minutes * 60
    const time = (w: ReturnType<typeof mount>, index = 0) => rows(w)[index]!.find('[data-test="subagent-time"]')

    beforeEach(() => {
      vi.useFakeTimers()
      vi.setSystemTime(NOW)
      clockNow.value = Date.now()
    })
    afterEach(() => {
      vi.useRealTimers()
    })

    it('mostra há quanto tempo o subagente roda, antes do estado', () => {
      const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [entry('a', 'running', { startedAt: ago(3), lastActivityAt: ago(1) })] } })
      const el = time(w)
      expect(el.text()).toBe('3 min')
      expect(el.classes()).toContain('tabular-nums')
      expect(el.classes()).toContain('tabular-nums')
      expect(el.classes()).toContain('text-fg-subtle')
      expect(el.attributes('title')).toBeUndefined()
      const spans = rows(w)[0]!.findAll('span').map((x) => x.text())
      expect(spans.indexOf('3 min')).toBeLessThan(spans.indexOf('Rodando'))
    })

    it('atualiza com o relógio do minuto', async () => {
      const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [entry('a', 'running', { startedAt: ago(3), lastActivityAt: ago(0) })] } })
      expect(time(w).text()).toBe('3 min')
      vi.setSystemTime(new Date(NOW.getTime() + 2 * 60_000))
      clockNow.value = Date.now()
      await w.vm.$nextTick()
      expect(time(w).text()).toBe('5 min')
    })

    it('rodando sem atividade há mais de 10 minutos: tempo no tom de alerta com aviso', () => {
      const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [entry('a', 'running', { startedAt: ago(30), lastActivityAt: ago(11) })] } })
      expect(time(w).classes()).toContain('text-warning-soft')
      expect(time(w).classes()).not.toContain('text-fg-subtle')
      expect(time(w).attributes('title')).toBe('Sem atividade há algum tempo')
    })

    it('rodando sem sinal há mais de 10 minutos: o estado diz há quanto tempo', () => {
      const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [entry('a', 'running', { startedAt: ago(30), lastActivityAt: ago(12) })] } })
      expect(rows(w)[0]!.find('[data-test="subagent-state"]').text()).toBe('Sem sinal há 12 min')
      expect(rows(w)[0]!.find('[data-status="running"]').attributes('aria-label')).toBe('Sem sinal há 12 min')
    })

    it('comando em background calado continua só "em background"', () => {
      const cmd: SubagentEntry = { ...entry('c', 'running'), type: 'command', kind: 'Comando', startedAt: null, lastActivityAt: ago(60) }
      const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [cmd] } })
      expect(rows(w)[0]!.find('[data-test="subagent-state"]').text()).not.toContain('Sem sinal')
    })

    it('com atividade nos últimos 10 minutos não avisa', () => {
      const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [entry('a', 'running', { startedAt: ago(30), lastActivityAt: ago(9) })] } })
      expect(time(w).classes()).toContain('text-fg-subtle')
      expect(time(w).attributes('title')).toBeUndefined()
    })

    it('sem o momento da última atividade não avisa de parado', () => {
      const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [entry('a', 'running', { startedAt: ago(30), lastActivityAt: null })] } })
      expect(time(w).text()).toBe('30 min')
      expect(time(w).classes()).toContain('text-fg-subtle')
    })

    it('sem started_at o tempo não aparece', () => {
      const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [entry('a', 'running', { startedAt: null, lastActivityAt: null }), entry('b', 'running')] } })
      expect(time(w, 0).exists()).toBe(false)
      expect(time(w, 1).exists()).toBe(false)
    })

    it('comando em background não mostra tempo', () => {
      const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [entry('a', 'running', { type: 'command', startedAt: ago(3), lastActivityAt: ago(3) })] } })
      expect(time(w).exists()).toBe(false)
    })

    it('subagente que terminou mostra quanto durou, sem aviso', () => {
      const w = mount(SubagentStrip, { props: { sessionId: 's1', entries: [entry('a', 'running'), entry('b', 'completed', { startedAt: ago(40), lastActivityAt: ago(30) })] } })
      expect(time(w, 1).text()).toBe('10 min')
      expect(time(w, 1).classes()).toContain('text-fg-subtle')
    })
  })
})
