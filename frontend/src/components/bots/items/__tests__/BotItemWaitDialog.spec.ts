import { afterEach, describe, expect, it } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import BotItemWaitDialog from '../BotItemWaitDialog.vue'

enableAutoUnmount(afterEach)

async function mountDialog(props: { title?: string; count: number; initial?: string }) {
  const wrapper = mount(BotItemWaitDialog, { props, attachTo: document.body })
  await flushPromises()
  return wrapper
}
const field = (wrapper: Awaited<ReturnType<typeof mountDialog>>) => wrapper.get('input')
const ok = (wrapper: Awaited<ReturnType<typeof mountDialog>>) => wrapper.get('[data-test="confirm-ok"]')

describe('BotItemWaitDialog', () => {
  it('com um item o título cita o item', async () => {
    const wrapper = await mountDialog({ title: 'Revisar o orçamento', count: 1 })
    expect(wrapper.get('h2').text()).toBe('O que Revisar o orçamento está esperando?')
  })

  it('com vários itens o título conta quantos', async () => {
    const wrapper = await mountDialog({ count: 3 })
    expect(wrapper.get('h2').text()).toBe('O que 3 itens estão esperando?')
  })

  it('o foco começa no campo, que tem nome, texto de exemplo e limite de 200', async () => {
    const wrapper = await mountDialog({ title: 'X', count: 1 })
    expect(document.activeElement).toBe(field(wrapper).element)
    expect(field(wrapper).attributes('maxlength')).toBe('200')
    expect(field(wrapper).attributes('placeholder')).toBe('Ex.: a resposta do cliente')
    expect(wrapper.get(`label[for="${field(wrapper).attributes('id')}"]`).text()).toBe('Espera o quê?')
  })

  it('o botão Mover para Aguardando fica desligado com o campo vazio ou só com espaços', async () => {
    const wrapper = await mountDialog({ title: 'X', count: 1 })
    expect(ok(wrapper).text()).toBe('Mover para Aguardando')
    expect(ok(wrapper).attributes('disabled')).toBeDefined()
    await field(wrapper).setValue('   ')
    expect(ok(wrapper).attributes('disabled')).toBeDefined()
    await ok(wrapper).trigger('click')
    expect(wrapper.emitted('confirm')).toBeUndefined()
  })

  it('com 200 caracteres liga o botão e confirma com o texto sem as pontas', async () => {
    const wrapper = await mountDialog({ title: 'X', count: 1 })
    const text = 'a'.repeat(200)
    await field(wrapper).setValue(` ${text}`)
    expect(ok(wrapper).attributes('disabled')).toBeUndefined()
    await ok(wrapper).trigger('click')
    expect(wrapper.emitted('confirm')).toEqual([[text]])
  })

  it('texto acima de 200 caracteres (colado por fora do limite do campo) não confirma', async () => {
    const wrapper = await mountDialog({ title: 'X', count: 1 })
    await field(wrapper).setValue('a'.repeat(201))
    expect(ok(wrapper).attributes('disabled')).toBeDefined()
  })

  it('Enter no campo confirma; com o campo vazio não faz nada', async () => {
    const wrapper = await mountDialog({ title: 'X', count: 1 })
    await field(wrapper).trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('confirm')).toBeUndefined()
    await field(wrapper).setValue('resposta do cliente')
    await field(wrapper).trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('confirm')).toEqual([['resposta do cliente']])
  })

  it('Enter durante a composição de um acento não confirma', async () => {
    const wrapper = await mountDialog({ title: 'X', count: 1 })
    await field(wrapper).setValue('ação')
    await field(wrapper).trigger('keydown', { key: 'Enter', isComposing: true })
    expect(wrapper.emitted('confirm')).toBeUndefined()
  })

  it('Enter só é ignorado quando isComposing; keyCode 229 sozinho confirma', async () => {
    const wrapper = await mountDialog({ title: 'X', count: 1 })
    await field(wrapper).setValue('ok')
    await field(wrapper).trigger('keydown', { key: 'Enter', keyCode: 229 })
    expect(wrapper.emitted('confirm')).toEqual([['ok']])
  })

  it('Cancelar e Esc emitem cancel', async () => {
    const wrapper = await mountDialog({ title: 'X', count: 1 })
    await wrapper.get('[data-test="confirm-cancel"]').trigger('click')
    await wrapper.get('[role="dialog"]').trigger('keydown', { key: 'Escape' })
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    expect(wrapper.emitted('cancel')?.length).toBeGreaterThanOrEqual(2)
  })

  it('"initial" preenche o campo (editar o que um item Aguardando espera)', async () => {
    const wrapper = await mountDialog({ title: 'X', count: 1, initial: 'o contrato' })
    expect((field(wrapper).element as HTMLInputElement).value).toBe('o contrato')
    expect(ok(wrapper).attributes('disabled')).toBeUndefined()
  })
})
