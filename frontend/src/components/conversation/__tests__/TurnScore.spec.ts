import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { AGENTS } from '../../../identity'
import type { Score, ScoreNote } from '../../../conversation/score'
import { REQUEST_EXAMPLES } from '../../../conversation/requestExamples'
import { useProjectsStore } from '../../../stores/projects'
import { makeProject } from '../../../test/factories'
import ConversationStart from '../ConversationStart.vue'
import FoldText from '../FoldText.vue'
import TurnScore from '../TurnScore.vue'
import WorkingBar from '../WorkingBar.vue'

enableAutoUnmount(afterEach)
beforeEach(() => setActivePinia(createPinia()))
afterEach(() => vi.restoreAllMocks())

const note = (id: string, work: ScoreNote['work'], at: number, end: number, status: ScoreNote['status'] = 'ok'): ScoreNote => ({ id, work, at, end, status, text: `passo ${id}`, mono: false })
const notes = [note('a', 'read', 0, 10), note('b', 'command', 10, 60, 'error'), note('c', 'read', 60, 100)]
const score: Score = { start: 0, end: 100, notes, lanes: [{ work: 'read', notes: [notes[0]!, notes[2]!] }, { work: 'command', notes: [notes[1]!] }] }

describe('TurnScore', () => {
  it('desenha uma linha por tipo e uma nota por passo, no lugar e no tamanho do tempo', () => {
    const w = mount(TurnScore, { props: { score } })
    expect(w.findAll('[data-test="score-lane"]')).toHaveLength(2)
    const command = w.get('[data-note="b"]')
    expect(command.attributes('style')).toContain('10%')
    expect(command.attributes('style')).toContain('50%')
    expect(command.attributes('data-status')).toBe('error')
    expect(command.attributes('aria-label')).toMatch(/^Comando, .*50 s, falhou, passo b$/)
  })

  it('tocar numa nota mostra o passo e leva até ele', async () => {
    const w = mount(TurnScore, { props: { score } })
    expect(w.find('[data-test="score-detail"]').exists()).toBe(false)
    await w.get('[data-note="b"]').trigger('click')
    expect(w.get('[data-test="score-detail"]').text()).toContain('passo b')
    await w.get('[data-test="score-open"]').trigger('click')
    expect(w.emitted('open')).toEqual([['b']])
    await w.get('[data-note="b"]').trigger('click')
    expect(w.find('[data-test="score-detail"]').exists()).toBe(false)
  })

  it('as setas andam pelos passos na ordem do tempo, com uma parada só do Tab', async () => {
    const w = mount(TurnScore, { props: { score }, attachTo: document.body })
    expect(w.findAll('[data-test="score-note"]').filter((n) => n.attributes('tabindex') === '0').map((n) => n.attributes('data-note'))).toEqual(['c'])
    await w.get('[data-note="c"]').trigger('keydown', { key: 'ArrowLeft' })
    await flushPromises()
    expect(w.get('[data-test="score-detail"]').text()).toContain('passo b')
    expect(document.activeElement?.getAttribute('data-note')).toBe('b')
  })

  it('tocar na linha escolhe a nota mais próxima', async () => {
    const w = mount(TurnScore, { props: { score } })
    const line = w.get('.score-line')
    vi.spyOn(line.element, 'getBoundingClientRect').mockReturnValue({ left: 0, width: 100 } as DOMRect)
    await line.trigger('click', { clientX: 50 })
    expect(w.get('[data-test="score-detail"]').text()).toContain('passo c')
  })

  it('compacta, é um desenho só, com a descrição para o leitor de tela', () => {
    const w = mount(TurnScore, { props: { score, compact: true } })
    expect(w.findAll('button')).toHaveLength(0)
    expect(w.get('[role="img"]').attributes('aria-label')).toContain('2 de leitura, 1 de comando')
  })
})

describe('FoldText', () => {
  const tall = (height: number) => vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockReturnValue(height)

  it('corta o texto longo e abre ao pedir', async () => {
    tall(900)
    const w = mount(FoldText, { props: { more: 'Ler a resposta inteira' }, slots: { default: '<p>longo</p>' } })
    await flushPromises()
    expect(w.get('[data-test="fold-text"]').attributes('data-cut')).toBe('true')
    await w.get('[data-test="fold-toggle"]').trigger('click')
    expect(w.get('[data-test="fold-text"]').attributes('data-cut')).toBeUndefined()
    expect(w.get('[data-test="fold-toggle"]').text()).toBe('Recolher')
  })

  it('texto curto ou pouco maior que o corte fica inteiro, sem botão', async () => {
    tall(300)
    const w = mount(FoldText, { slots: { default: '<p>curto</p>' } })
    await flushPromises()
    expect(w.find('[data-test="fold-toggle"]').exists()).toBe(false)
  })

  it('o foco dentro do texto cortado abre: nada recebe foco fora da vista', async () => {
    tall(900)
    const w = mount(FoldText, { slots: { default: '<a href="#">link</a>' } })
    await flushPromises()
    await w.get('a').trigger('focusin')
    expect(w.get('[data-test="fold-text"]').attributes('data-cut')).toBeUndefined()
  })
})

describe('ConversationStart', () => {
  it('diz quem trabalha e onde; tocar num exemplo entrega o texto', async () => {
    const projects = useProjectsStore()
    projects.projects = [makeProject({ id: 1, name: 'loja-online' })]
    const w = mount(ConversationStart, { props: { projectId: 1, agent: AGENTS.claude } })
    expect(w.text()).toContain('Claude')
    expect(w.text()).toContain('loja-online')
    const examples = w.findAll('[data-test="start-example"]')
    expect(examples).toHaveLength(REQUEST_EXAMPLES.length)
    await examples[0]!.trigger('click')
    expect(w.emitted('use')).toEqual([[REQUEST_EXAMPLES[0]!.text]])
  })
})

describe('WorkingBar', () => {
  const base = { agent: AGENTS.claude, activity: 'Rodando pnpm test', startedAt: null }

  it('diz quem trabalha, no que e há quanto tempo', () => {
    const w = mount(WorkingBar, { props: { ...base, startedAt: Math.floor(Date.now() / 1000) - 65, tokens: 8400 } })
    expect(w.text()).toContain('Claude')
    expect(w.get('[data-test="turn-live-activity"]').text()).toBe('Rodando pnpm test')
    expect(w.get('[data-test="turn-live-meta"]').text()).toMatch(/1 min 5 s, 8,4 mil tokens/)
  })

  it('esperando a pessoa, leva ao pedido', async () => {
    const w = mount(WorkingBar, { props: { ...base, activity: 'esperando você', waiting: true } })
    await w.get('[data-test="turn-live-request"]').trigger('click')
    expect(w.emitted('request')).toHaveLength(1)
  })
})
