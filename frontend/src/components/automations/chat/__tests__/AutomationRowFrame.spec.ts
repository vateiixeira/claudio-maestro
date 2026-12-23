import { afterEach, describe, expect, it } from 'vitest'
import { enableAutoUnmount, mount } from '@vue/test-utils'
import AutomationRowFrame from '../AutomationRowFrame.vue'

enableAutoUnmount(afterEach)

function frame(props: Record<string, unknown> = {}, slots: Record<string, string> = {}) {
  return mount(AutomationRowFrame, {
    props: { mark: 'schedule', lead: 'Agendada', name: 'Resumo', status: 'Todo dia às 08:30', time: '08:30', open: false, ...props },
    slots: { default: '<p data-test="details">detalhes</p>', ...slots },
    attachTo: document.body,
  })
}

describe('AutomationRowFrame', () => {
  it('escreve lead, nome, status e a hora à direita', () => {
    const w = frame()
    expect(w.get('[data-test="automation-row-summary"]').text()).toBe('Agendada, Resumo, Todo dia às 08:30')
    expect(w.get('[data-test="automation-row-time"]').text()).toBe('08:30')
  })

  it('omite as partes que faltam sem deixar ponto médio solto', () => {
    const w = frame({ name: null, status: '', time: null })
    expect(w.get('[data-test="automation-row-summary"]').text()).toBe('Agendada')
    expect(w.find('[data-test="automation-row-time"]').exists()).toBe(false)
  })

  it('fechada não mostra os detalhes; o botão diz aria-expanded', () => {
    const w = frame()
    expect(w.find('[data-test="details"]').exists()).toBe(false)
    expect(w.get('[data-test="automation-row-toggle"]').attributes('aria-expanded')).toBe('false')
  })

  it('o clique pede para abrir e, aberta, mostra os detalhes', async () => {
    const w = frame()
    await w.get('[data-test="automation-row-toggle"]').trigger('click')
    expect(w.emitted('update:open')).toEqual([[true]])
    await w.setProps({ open: true })
    expect(w.find('[data-test="details"]').exists()).toBe(true)
    expect(w.get('[data-test="automation-row-toggle"]').attributes('aria-expanded')).toBe('true')
    expect(w.get('[data-test="automation-row-toggle"]').attributes('aria-controls')).toBe(w.get('[data-test="automation-row-body"]').attributes('id'))
  })

  it('Esc fecha a linha aberta e devolve o foco ao botão', async () => {
    const w = frame({ open: true })
    const inside = w.get('[data-test="details"]')
    inside.element.setAttribute('tabindex', '0')
    ;(inside.element as HTMLElement).focus()
    await inside.trigger('keydown', { key: 'Escape' })
    expect(w.emitted('update:open')).toEqual([[false]])
    expect(document.activeElement).toBe(w.get('[data-test="automation-row-toggle"]').element)
  })

  it('Esc numa linha fechada não faz nada', async () => {
    const w = frame()
    await w.get('[data-test="automation-row-toggle"]').trigger('keydown', { key: 'Escape' })
    expect(w.emitted('update:open')).toBeUndefined()
  })

  it('marca em vermelho a linha que falhou e usa o ícone da marca', () => {
    const w = frame({ mark: 'deadline', failed: true })
    expect(w.get('[data-test="automation-row"]').attributes('data-mark')).toBe('deadline')
    expect(w.find('[data-test="automation-failed-mark"]').exists()).toBe(true)
    expect(frame().find('[data-test="automation-failed-mark"]').exists()).toBe(false)
  })

  it('a nota fica sempre visível e o slot aside fica ao lado do botão', () => {
    const w = frame({}, { note: 'nota', aside: '<span data-test="aside">x</span>' })
    expect(w.get('[data-test="automation-row-note"]').text()).toBe('nota')
    expect(w.find('[data-test="aside"]').exists()).toBe(true)
  })

  it('o nome acessível pode ser trocado', () => {
    const w = frame({ label: 'Execução de automação. Agendada: Resumo.' })
    expect(w.get('[data-test="automation-row-toggle"]').attributes('aria-label')).toBe('Execução de automação. Agendada: Resumo.')
  })
})
