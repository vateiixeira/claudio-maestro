import { afterEach, describe, expect, it } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import BotItemStatusMenu from '../BotItemStatusMenu.vue'
import type { BotItemStatus } from '../../../../types/api'

enableAutoUnmount(afterEach)

const menu = () => document.querySelector<HTMLElement>('[role="menu"]')
const entries = () => [...document.querySelectorAll<HTMLElement>('[role^="menuitem"]')]

async function open(props: { current: BotItemStatus; count: number }) {
  const wrapper = mount(BotItemStatusMenu, { props, attachTo: document.body })
  await wrapper.get('button').trigger('click')
  await flushPromises()
  return wrapper
}

describe('BotItemStatusMenu', () => {
  it('oferece os seis status, com "Aguardando…" no lugar de Aguardando', async () => {
    await open({ current: 'in_progress', count: 1 })
    expect(entries().map((entry) => entry.textContent?.trim())).toEqual([
      'Planejado', 'Em andamento', 'Aguardando…', 'Precisa de você', 'Feito', 'Cancelado',
    ])
  })

  it('com um item o título diz "Mover 1 item para"', async () => {
    await open({ current: 'planned', count: 1 })
    expect(menu()?.textContent).toContain('Mover 1 item para')
  })

  it('com três itens o título diz "Mover 3 itens para"', async () => {
    await open({ current: 'planned', count: 3 })
    expect(menu()?.textContent).toContain('Mover 3 itens para')
    expect(menu()?.getAttribute('aria-label')).toBe('Mover 3 itens para')
  })

  it('o status atual aparece marcado e desligado, menos Aguardando (que edita a espera)', async () => {
    await open({ current: 'done', count: 1 })
    const done = entries().find((entry) => entry.dataset.id === 'done')!
    expect(done.getAttribute('aria-checked')).toBe('true')
    expect(done.getAttribute('aria-disabled')).toBe('true')
    document.body.innerHTML = ''
    await open({ current: 'waiting', count: 1 })
    const waiting = entries().find((entry) => entry.dataset.id === 'waiting')!
    expect(waiting.getAttribute('aria-checked')).toBe('true')
    expect(waiting.getAttribute('aria-disabled')).toBeNull()
  })

  it('escolher um status emite pick e fecha o menu', async () => {
    const wrapper = await open({ current: 'planned', count: 3 })
    entries().find((entry) => entry.dataset.id === 'needs_you')!.click()
    await flushPromises()
    expect(wrapper.emitted('pick')).toEqual([['needs_you']])
    expect(menu()).toBeNull()
  })

  it('escolher Aguardando emite pick("waiting"); o diálogo de espera é de quem chama', async () => {
    const wrapper = await open({ current: 'planned', count: 1 })
    entries().find((entry) => entry.dataset.id === 'waiting')!.click()
    expect(wrapper.emitted('pick')).toEqual([['waiting']])
  })

  it('o status atual desligado não emite nada', async () => {
    const wrapper = await open({ current: 'planned', count: 1 })
    entries().find((entry) => entry.dataset.id === 'planned')!.click()
    expect(wrapper.emitted('pick')).toBeUndefined()
  })

  it('o botão tem nome, abre com o teclado, navega com as setas e fecha com Esc devolvendo o foco', async () => {
    const wrapper = mount(BotItemStatusMenu, { props: { current: 'planned', count: 1 }, attachTo: document.body })
    const button = wrapper.get('button')
    expect(button.attributes('aria-label')).toBe('Mover para')
    expect(button.attributes('aria-haspopup')).toBe('menu')
    await button.trigger('keydown', { key: 'ArrowDown' })
    await flushPromises()
    // The focus starts on the current status.
    expect(document.activeElement).toBe(entries()[0])
    entries()[0]!.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }))
    expect(document.activeElement).toBe(entries()[1])
    entries()[1]!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await flushPromises()
    expect(menu()).toBeNull()
    expect(document.activeElement).toBe(button.element)
  })

  it('o status atual é descrito ao leitor de tela sem esconder a ação "Mover para"', async () => {
    const wrapper = mount(BotItemStatusMenu, { props: { current: 'in_progress', count: 1 }, attachTo: document.body })
    const button = wrapper.get('button')
    expect(button.attributes('aria-label')).toBe('Mover para')
    const description = document.getElementById(button.attributes('aria-describedby')!)
    expect(description?.textContent).toBe('Em andamento')
    expect(button.element.contains(description)).toBe(true)
  })

  it('sem status atual (itens diferentes) não há descrição', () => {
    const wrapper = mount(BotItemStatusMenu, { props: { current: null, count: 3 }, attachTo: document.body })
    expect(wrapper.get('button').attributes('aria-describedby')).toBeUndefined()
    expect(wrapper.get('button').text()).toBe('Mover para')
  })

  it('o status atual, desligado, recebe foco pelo teclado mas Enter nele não faz nada', async () => {
    const wrapper = await open({ current: 'done', count: 1 })
    const done = entries().find((entry) => entry.dataset.id === 'done')!
    expect(done.getAttribute('aria-disabled')).toBe('true')
    expect(document.activeElement).toBe(done)
    entries()[3]!.focus()
    entries()[3]!.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }))
    expect(document.activeElement).toBe(done)
    done.click()
    await flushPromises()
    expect(wrapper.emitted('pick')).toBeUndefined()
    expect(menu()).not.toBeNull()
  })

  it('o gatilho pode vir do chamador, e então o nome é o do conteúdo', async () => {
    const wrapper = mount(BotItemStatusMenu, {
      props: { current: 'planned', count: 1 },
      slots: { trigger: 'Planejado' },
      attachTo: document.body,
    })
    expect(wrapper.get('button').attributes('aria-label')).toBeUndefined()
    expect(wrapper.get('button').text()).toBe('Planejado')
  })

  it('open() abre o menu por quem tem o atalho de teclado', async () => {
    const wrapper = mount(BotItemStatusMenu, { props: { current: 'planned', count: 1 }, attachTo: document.body })
    ;(wrapper.vm as unknown as { open: () => void }).open()
    await flushPromises()
    expect(menu()).not.toBeNull()
  })
})
