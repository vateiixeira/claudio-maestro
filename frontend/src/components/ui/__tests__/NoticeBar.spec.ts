import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import NoticeBar from '../NoticeBar.vue'
import { useNoticeStore } from '../../../stores/notice'

enableAutoUnmount(afterEach)

beforeEach(() => {
  setActivePinia(createPinia())
  vi.useFakeTimers()
})
afterEach(() => vi.useRealTimers())

describe('NoticeBar', () => {
  it('mostra o aviso, fecha pelo botão e some sozinho depois de 8 segundos', async () => {
    const notice = useNoticeStore()
    const wrapper = mount(NoticeBar)
    expect(wrapper.find('[data-test="notice-bar"]').exists()).toBe(false)
    notice.show('Este bot foi apagado.')
    await wrapper.vm.$nextTick()
    expect(wrapper.get('[data-test="notice-text"]').text()).toBe('Este bot foi apagado.')
    await wrapper.get('[data-test="notice-dismiss"]').trigger('click')
    expect(wrapper.find('[data-test="notice-bar"]').exists()).toBe(false)

    notice.show('Outro')
    await wrapper.vm.$nextTick()
    vi.advanceTimersByTime(8000)
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[data-test="notice-bar"]').exists()).toBe(false)
  })

  it('mostrar o mesmo aviso de novo reinicia o tempo', async () => {
    const notice = useNoticeStore()
    const wrapper = mount(NoticeBar)
    notice.show('Igual')
    await wrapper.vm.$nextTick()
    vi.advanceTimersByTime(6000)
    notice.show('Igual')
    await wrapper.vm.$nextTick()
    vi.advanceTimersByTime(6000)
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[data-test="notice-bar"]').exists()).toBe(true)
    vi.advanceTimersByTime(2000)
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[data-test="notice-bar"]').exists()).toBe(false)
  })

  it('a região de status fica sempre montada e não é display: contents', async () => {
    const wrapper = mount(NoticeBar)
    const region = wrapper.get('[role="status"]')
    expect(region.classes()).not.toContain('contents')
    expect(region.find('[data-test="notice-bar"]').exists()).toBe(false)
    useNoticeStore().show('Oi')
    await wrapper.vm.$nextTick()
    expect(wrapper.get('[role="status"]').get('[data-test="notice-text"]').text()).toBe('Oi')
  })
})
