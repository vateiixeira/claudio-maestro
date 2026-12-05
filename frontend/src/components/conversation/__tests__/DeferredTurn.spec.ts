import { defineComponent, h, nextTick, onMounted } from 'vue'
import { mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import DeferredTurn from '../DeferredTurn.vue'

class MockIntersectionObserver {
  static instances: MockIntersectionObserver[] = []
  readonly observe = vi.fn()
  readonly disconnect = vi.fn()
  readonly options: IntersectionObserverInit
  private readonly callback: IntersectionObserverCallback

  constructor(callback: IntersectionObserverCallback, options: IntersectionObserverInit = {}) {
    this.callback = callback
    this.options = options
    MockIntersectionObserver.instances.push(this)
  }

  intersect() {
    this.callback([{ isIntersecting: true } as IntersectionObserverEntry], this as unknown as IntersectionObserver)
  }
}

const mounted = vi.fn()
const Child = defineComponent({
  setup() {
    onMounted(mounted)
    return () => h('div', { 'data-test': 'deferred-content' }, 'conteúdo')
  },
})

function mountTurn(eager = false) {
  const scroller = document.createElement('div')
  scroller.dataset.test = 'conversation-scroller'
  document.body.appendChild(scroller)
  const wrapper = mount(DeferredTurn, {
    attachTo: scroller,
    props: { eager },
    slots: { default: () => h(Child) },
  })
  return { scroller, wrapper }
}

describe('DeferredTurn', () => {
  beforeEach(() => {
    MockIntersectionObserver.instances = []
    mounted.mockClear()
    vi.stubGlobal('IntersectionObserver', MockIntersectionObserver)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    document.body.innerHTML = ''
  })

  it('monta imediatamente o turno atual', () => {
    const { wrapper } = mountTurn(true)
    expect(wrapper.get('[data-test="deferred-content"]').text()).toBe('conteúdo')
    expect(mounted).toHaveBeenCalledOnce()
    expect(MockIntersectionObserver.instances).toHaveLength(0)
    wrapper.unmount()
  })

  it('reserva espaço e só monta o conteúdo perto da área visível', async () => {
    const { scroller, wrapper } = mountTurn()
    expect(wrapper.find('[data-test="deferred-content"]').exists()).toBe(false)
    expect(wrapper.attributes('style')).toContain('min-height: 600px')
    expect(mounted).not.toHaveBeenCalled()

    const observer = MockIntersectionObserver.instances[0]!
    expect(observer.options.root).toBe(scroller)
    expect(observer.options.rootMargin).toBe('800px 0px')
    observer.intersect()
    await nextTick()

    expect(wrapper.find('[data-test="deferred-content"]').exists()).toBe(true)
    expect(wrapper.attributes('style') ?? '').not.toContain('min-height')
    expect(mounted).toHaveBeenCalledOnce()
    expect(observer.disconnect).toHaveBeenCalledOnce()
    wrapper.unmount()
  })

  it('monta sob demanda quando uma busca precisa do conteúdo', async () => {
    const { wrapper } = mountTurn()
    await wrapper.setProps({ eager: true })
    await nextTick()
    expect(wrapper.find('[data-test="deferred-content"]').exists()).toBe(true)
    expect(mounted).toHaveBeenCalledOnce()
    wrapper.unmount()
  })

  it('desconecta o observador ao sair da conversa', () => {
    const { wrapper } = mountTurn()
    const observer = MockIntersectionObserver.instances[0]!
    wrapper.unmount()
    expect(observer.disconnect).toHaveBeenCalledOnce()
  })
})
