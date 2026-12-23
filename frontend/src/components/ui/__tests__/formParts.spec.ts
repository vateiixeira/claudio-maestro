import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { describe, expect, it, vi } from 'vitest'
import BarRows from '../BarRows.vue'
import ChoiceList from '../ChoiceList.vue'
import SaveBar from '../SaveBar.vue'
import TextField from '../TextField.vue'
import TextParts from '../TextParts.vue'

describe('TextField', () => {
  it('liga o rótulo ao campo, conta os caracteres e avisa o erro', async () => {
    const w = mount(TextField, { props: { modelValue: 'abc', label: 'Nome', max: 10, test: 'name', hint: 'Curto' } })
    const input = w.get('[data-test="name"]')
    expect(w.get('label').attributes('for')).toBe(input.attributes('id'))
    expect(w.get('[data-test="field-counter"]').text()).toBe('3 de 10')
    await input.setValue('abcd')
    expect(w.emitted('update:modelValue')).toEqual([['abcd']])
    await w.setProps({ error: 'Já existe.' })
    expect(input.attributes('aria-invalid')).toBe('true')
    expect(input.attributes('aria-describedby')!.split(' ').map((id) => w.get(`#${id}`).text())).toEqual(['Já existe.', 'Curto'])
  })

  it('várias linhas usa uma caixa de texto; Enter só confirma na de uma linha', async () => {
    const one = mount(TextField, { props: { modelValue: '', label: 'Nome' } })
    await one.get('input').trigger('keydown', { key: 'Enter' })
    expect(one.emitted('enter')).toHaveLength(1)
    const many = mount(TextField, { props: { modelValue: '', label: 'Texto', multiline: true } })
    await many.get('textarea').trigger('keydown', { key: 'Enter' })
    expect(many.emitted('enter')).toBeUndefined()
  })
})

describe('ChoiceList', () => {
  const options = [{ value: 'a', label: 'A' }, { value: 'b', label: 'B', disabled: true }, { value: 'c', label: 'C' }]
  it('mostra todas as opções e as setas pulam a indisponível', async () => {
    const w = mount(ChoiceList, { props: { modelValue: 'a', label: 'Letra', options }, attachTo: document.body })
    const radios = w.findAll('[role="radio"]')
    expect(radios.map((r) => r.attributes('aria-checked'))).toEqual(['true', 'false', 'false'])
    expect(radios.map((r) => r.attributes('tabindex'))).toEqual(['0', '-1', '-1'])
    await radios[0]!.trigger('keydown', { key: 'ArrowRight' })
    expect(w.emitted('update:modelValue')).toEqual([['c']])
    w.unmount()
  })
})

describe('SaveBar', () => {
  it('só aparece quando há o que salvar', async () => {
    const w = mount(SaveBar, { props: { dirty: false } })
    expect(w.find('[data-test="save-bar"]').exists()).toBe(false)
    await w.setProps({ dirty: true })
    await w.get('[data-test="save"]').trigger('click')
    await w.get('[data-test="save-discard"]').trigger('click')
    expect(w.emitted('save')).toHaveLength(1)
    expect(w.emitted('discard')).toHaveLength(1)
  })
})

describe('TextParts', () => {
  const text = '# Papel\n\nCuida dos erros.\n\n# Tom\n\nDireto e **curto**.\n'
  it('abre pelos títulos com a prévia e lê formatado ao tocar', async () => {
    const w = mount(TextParts, { props: { text } })
    const parts = w.findAll('[data-test="text-part"]')
    expect(parts.map((p) => p.get('[data-test="part-preview"]').text())).toEqual(['Cuida dos erros.', 'Direto e curto.'])
    expect(w.find('[data-test="part-body"]').exists()).toBe(false)
    expect(w.find('[data-test="part-edit"]').exists()).toBe(false)
    await parts[1]!.get('[data-test="part-toggle"]').trigger('click')
    expect(parts[1]!.get('[data-test="part-body"] strong').text()).toBe('curto')
  })

  it('edita só o trecho e salva o texto inteiro', async () => {
    const save = vi.fn(async () => undefined)
    const w = mount(TextParts, { props: { text, save } })
    await w.findAll('[data-test="part-edit"]')[1]!.trigger('click')
    const field = w.get('[data-test="part-field"]')
    expect((field.element as HTMLTextAreaElement).value).toBe('# Tom\n\nDireto e **curto**.')
    await field.setValue('# Tom\n\nCalmo.')
    await w.get('form').trigger('submit')
    await flushPromises()
    expect(save).toHaveBeenCalledWith('# Papel\n\nCuida dos erros.\n\n# Tom\n\nCalmo.\n')
    expect(w.find('form').exists()).toBe(false)
  })

  it('o erro ao salvar mantém o que foi escrito', async () => {
    const w = mount(TextParts, { props: { text, save: async () => { throw new Error('Sem espaço') } } })
    await w.findAll('[data-test="part-edit"]')[0]!.trigger('click')
    await w.get('[data-test="part-field"]').setValue('# Papel\n\nOutro.')
    await w.get('form').trigger('submit')
    await flushPromises()
    expect(w.get('[role="alert"]').text()).toBe('Sem espaço')
    expect((w.get('[data-test="part-field"]').element as HTMLTextAreaElement).value).toContain('Outro.')
  })
})

describe('BarRows', () => {
  it('compara na mesma escala e escreve o valor', () => {
    const w = mount(BarRows, { props: { rows: [{ key: 1, label: 'A', value: 10, text: '10 min' }, { key: 2, label: 'B', value: 5 }] }, global: { plugins: [createPinia()] } })
    const rows = w.findAll('[data-test="bar-row"]')
    expect(rows.map((r) => r.text())).toEqual(['A10 min', 'B5'])
    expect(rows.map((r) => r.get('[style]').attributes('style'))).toEqual([expect.stringContaining('width: 100%'), expect.stringContaining('width: 50%')])
  })
})
