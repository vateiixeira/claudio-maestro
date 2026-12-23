import { afterEach, describe, expect, it } from 'vitest'
import { enableAutoUnmount, mount } from '@vue/test-utils'
import BotItemsFilter from '../BotItemsFilter.vue'

enableAutoUnmount(afterEach)

const CHATS = [
  { id: 'chat:home1', label: 'Conversa principal' },
  { id: 'chat:s2', label: 'Conversa da loja' },
]

function mountFilter(filter = { chatIds: [] as string[], needsYou: false }) {
  return mount(BotItemsFilter, { props: { filter, chats: CHATS }, attachTo: document.body })
}

describe('BotItemsFilter', () => {
  it('o botão se chama "Filtrar itens" e abre a lista com o filtro e os chats', async () => {
    const wrapper = mountFilter()
    const toggle = wrapper.get('[data-test="filter-toggle"]')
    expect(toggle.attributes('aria-label')).toBe('Filtrar itens')
    expect(toggle.text()).toBe('Filtrar')
    expect(wrapper.find('[data-test="filter-menu"]').exists()).toBe(false)
    await toggle.trigger('click')
    expect(toggle.attributes('aria-expanded')).toBe('true')
    expect(wrapper.get('[data-test="filter-needs-you"]').text()).toBe('Só o que espera você')
    expect(wrapper.findAll('[data-test="filter-chat"]').map((entry) => entry.text())).toEqual(['Conversa principal', 'Conversa da loja'])
  })

  it('marcar "Só o que espera você" e um chat emite a mudança, sem fechar o menu', async () => {
    const wrapper = mountFilter()
    await wrapper.get('[data-test="filter-toggle"]').trigger('click')
    await wrapper.get('[data-test="filter-needs-you"]').trigger('click')
    expect(wrapper.emitted('update')![0]).toEqual([{ needsYou: true }])
    await wrapper.findAll('[data-test="filter-chat"]')[1]!.trigger('click')
    expect(wrapper.emitted('update')![1]).toEqual([{ chatIds: ['chat:s2'] }])
    expect(wrapper.find('[data-test="filter-menu"]').exists()).toBe(true)
  })

  it('as entradas ligadas ficam marcadas e desmarcar tira só aquele chat', async () => {
    const wrapper = mountFilter({ chatIds: ['chat:home1', 'chat:s2'], needsYou: true })
    await wrapper.get('[data-test="filter-toggle"]').trigger('click')
    expect(wrapper.get('[data-test="filter-needs-you"]').attributes('aria-checked')).toBe('true')
    expect(wrapper.findAll('[data-test="filter-chat"]').map((entry) => entry.attributes('aria-checked'))).toEqual(['true', 'true'])
    await wrapper.findAll('[data-test="filter-chat"]')[0]!.trigger('click')
    expect(wrapper.emitted('update')![0]).toEqual([{ chatIds: ['chat:s2'] }])
  })

  it('cada filtro ligado vira um chip com o botão "Remover o filtro …"', async () => {
    const wrapper = mountFilter({ chatIds: ['chat:s2'], needsYou: true })
    const chips = wrapper.findAll('[data-test="filter-chip"]')
    expect(chips.map((chip) => chip.text())).toEqual(['Espera você', 'Conversa da loja'])
    const remove = wrapper.findAll('[data-test="filter-chip-remove"]')
    expect(remove.map((button) => button.attributes('aria-label'))).toEqual([
      'Remover o filtro Espera você', 'Remover o filtro Conversa da loja',
    ])
    await remove[0]!.trigger('click')
    expect(wrapper.emitted('update')![0]).toEqual([{ needsYou: false }])
    await remove[1]!.trigger('click')
    expect(wrapper.emitted('update')![1]).toEqual([{ chatIds: [] }])
  })

  it('"Limpar filtros" só aparece com filtro e limpa tudo', async () => {
    const wrapper = mountFilter()
    expect(wrapper.find('[data-test="filter-clear"]').exists()).toBe(false)
    await wrapper.setProps({ filter: { chatIds: [], needsYou: true } })
    const clear = wrapper.get('[data-test="filter-clear"]')
    expect(clear.text()).toBe('Limpar filtros')
    await clear.trigger('click')
    expect(wrapper.emitted('clear')).toHaveLength(1)
  })

  it('Esc fecha o menu e devolve o foco ao botão', async () => {
    const wrapper = mountFilter()
    const toggle = wrapper.get('[data-test="filter-toggle"]')
    await toggle.trigger('click')
    await wrapper.get('[data-test="filter-menu"]').trigger('keydown', { key: 'Escape' })
    expect(wrapper.find('[data-test="filter-menu"]').exists()).toBe(false)
    expect(document.activeElement).toBe(toggle.element)
  })

  it('um chat que não aparece mais nos itens continua como chip, com o nome de antes', async () => {
    const wrapper = mountFilter({ chatIds: ['chat:gone'], needsYou: false })
    expect(wrapper.get('[data-test="filter-chip"]').text()).toBe('Conversa')
  })
})
