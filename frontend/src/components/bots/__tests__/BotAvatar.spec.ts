import { afterEach, describe, expect, it } from 'vitest'
import { enableAutoUnmount, mount } from '@vue/test-utils'
import BotAvatar from '../BotAvatar.vue'

enableAutoUnmount(afterEach)

const bot = { name: 'Ana', mascot: 'A1', color: '#c9b8e8' }

function avatar(props: Record<string, unknown> = {}) {
  return mount(BotAvatar, { props: { bot, size: 32, ...props } })
}

describe('BotAvatar', () => {
  it('põe o mascote sobre um quadrado arredondado na cor do bot, com o nome como alt', () => {
    const wrapper = avatar()
    const tile = wrapper.get('[data-test="bot-avatar-tile"]')
    expect(tile.attributes('style')).toContain('background-color: rgb(201, 184, 232)')
    expect(tile.classes().join(' ')).toMatch(/rounded/)
    const img = wrapper.get('img')
    expect(img.attributes('alt')).toBe('Ana')
    expect(img.attributes('src')).toMatch(/A1\.svg/)
  })

  it.each([16, 20, 24, 32, 48, 96] as const)('tem o tamanho %i', (size) => {
    const wrapper = avatar({ size })
    expect(wrapper.get('[data-test="bot-avatar"]').attributes('style')).toContain(`width: ${size}px`)
    expect(wrapper.get('[data-test="bot-avatar"]').attributes('style')).toContain(`height: ${size}px`)
  })

  it('sem selo não desenha selo', () => {
    expect(avatar().find('[data-test="bot-badge"]').exists()).toBe(false)
    expect(avatar({ badge: null }).find('[data-test="bot-badge"]').exists()).toBe(false)
  })

  const cases = [
    { badge: 'replying', shape: 'spinner', label: 'Respondendo' },
    { badge: 'needs_you', shape: 'triangle', label: 'Precisa de você' },
    { badge: 'paused', shape: 'bars', label: 'Pausado' },
    { badge: 'unread', shape: 'dot', label: 'Não lido' },
  ] as const

  it.each(cases)('o selo $badge tem forma própria ($shape) e rótulo acessível', ({ badge, shape, label }) => {
    const wrapper = avatar({ badge })
    const mark = wrapper.get('[data-test="bot-badge"]')
    expect(mark.attributes('data-shape')).toBe(shape)
    expect(mark.attributes('role')).toBe('img')
    expect(mark.attributes('aria-label')).toBe(label)
  })

  it('as quatro formas são diferentes entre si', () => {
    const drawn = cases.map(({ badge }) => avatar({ badge }).get('[data-test="bot-badge"] svg').html())
    expect(new Set(drawn).size).toBe(4)
  })

  it('o selo que gira respeita prefers-reduced-motion e o triângulo é laranja', () => {
    const spinner = avatar({ badge: 'replying' }).get('[data-test="bot-badge"] svg')
    expect(spinner.classes()).toContain('motion-safe:animate-spin')
    const triangle = avatar({ badge: 'needs_you' }).get('[data-test="bot-badge"] svg')
    expect(triangle.html()).toMatch(/secondary/)
  })

  it('decorativo: a imagem tem alt vazio e o nome não é repetido', () => {
    const wrapper = avatar({ decorative: true })
    expect(wrapper.get('img').attributes('alt')).toBe('')
    expect(wrapper.get('[data-test="bot-avatar"]').text()).toBe('')
  })
})
