import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import ClosureBadge from '../ClosureBadge.vue'

const s = (closure_verdict: string | null, display_state = 'waiting') => ({ closure_verdict, display_state }) as never

describe('ClosureBadge', () => {
  it('shows the label', () => {
    const w = mount(ClosureBadge, { props: { session: s('user_action') } })
    expect(w.get('[data-test="closure-badge"]').text()).toBe('Passo seu para fechar')
  })
  it('a step of the person before closing is not "Espera você": no fermata and no amber', () => {
    for (const compact of [true, false]) {
      const w = mount(ClosureBadge, { props: { session: s('user_action'), compact } })
      expect(w.html()).not.toContain('secondary')
      expect(w.findComponent({ name: 'IconFermata' }).exists()).toBe(false)
    }
  })
  it('compact shows only a mark with an accessible name', () => {
    const w = mount(ClosureBadge, { props: { session: s('can_close'), compact: true } })
    const mark = w.get('[data-test="closure-mark"]')
    expect(mark.attributes('aria-label')).toBe('Pode fechar')
    expect(mark.attributes('title')).toBe('Pode fechar')
    expect(w.find('[data-test="closure-badge"]').exists()).toBe(false)
  })
  it.each([[null], ['in_progress']])('renders nothing for %s', (v) => {
    expect(mount(ClosureBadge, { props: { session: s(v) } }).html()).toBe('<!--v-if-->')
  })
  it('renders nothing for a running session', () => {
    expect(mount(ClosureBadge, { props: { session: s('can_close', 'running') } }).html()).toBe('<!--v-if-->')
  })
  it('renders nothing for a finished session', () => {
    expect(mount(ClosureBadge, { props: { session: s('can_close', 'finished') } }).html()).toBe('<!--v-if-->')
  })
})
