import { afterEach, describe, expect, it } from 'vitest'
import { enableAutoUnmount, mount } from '@vue/test-utils'
import MascotPicker from '../MascotPicker.vue'
import { COLORS, PICKABLE_MASCOTS } from '../../../bots/mascots'

enableAutoUnmount(afterEach)

function picker(props: { mascot?: string; color?: string } = {}) {
  return mount(MascotPicker, { props: { mascot: 'A1', color: '#b3dbf4', ...props }, attachTo: document.body })
}

const mascotButtons = (w: ReturnType<typeof picker>) => w.findAll('[data-test="mascot-option"]')
const colorButtons = (w: ReturnType<typeof picker>) => w.findAll('[data-test="color-option"]')

describe('MascotPicker', () => {
  it('lista os mascotes que se escolhem e as 11 cores, cada um com rótulo', () => {
    const wrapper = picker()
    expect(mascotButtons(wrapper)).toHaveLength(PICKABLE_MASCOTS.length)
    expect(colorButtons(wrapper)).toHaveLength(COLORS.length)
    expect(mascotButtons(wrapper)[0]!.attributes('aria-label')).toBe('Mascote 1 de 19')
    expect(mascotButtons(wrapper)[18]!.attributes('aria-label')).toBe('Mascote 19 de 19')
    expect(colorButtons(wrapper).map((b) => b.attributes('aria-label'))).toEqual(['Céu', 'Branco', 'Lavanda', 'Rosa', 'Pêssego', 'Manteiga', 'Sálvia', 'Menta', 'Ardósia', 'Grafite', 'Tinta'])
    expect(wrapper.find('[role="group"][aria-label="Imagem"]').exists()).toBe(true)
    expect(wrapper.find('[role="group"][aria-label="Cor de fundo"]').exists()).toBe(true)
  })

  it('marca o mascote e a cor atuais com aria-pressed', () => {
    const wrapper = picker({ mascot: 'B1', color: '#c9b8e8' })
    const pressedMascots = mascotButtons(wrapper).filter((b) => b.attributes('aria-pressed') === 'true')
    expect(pressedMascots).toHaveLength(1)
    expect(pressedMascots[0]!.attributes('aria-label')).toBe('Mascote 2 de 19')
    const pressedColors = colorButtons(wrapper).filter((b) => b.attributes('aria-pressed') === 'true')
    expect(pressedColors.map((b) => b.attributes('aria-label'))).toEqual(['Lavanda'])
    expect(mascotButtons(wrapper).filter((b) => b.attributes('aria-pressed') === 'false')).toHaveLength(18)
  })

  it('um clique no mascote ou na cor emite os dois valores', async () => {
    const wrapper = picker()
    await mascotButtons(wrapper)[2]!.trigger('click')
    expect(wrapper.emitted('update')![0]).toEqual([{ mascot: 'D1', color: '#b3dbf4' }])
    await colorButtons(wrapper)[3]!.trigger('click')
    expect(wrapper.emitted('update')![1]).toEqual([{ mascot: 'A1', color: '#f4c4cf' }])
  })

  it('só o atual entra na ordem do Tab, e as setas movem o foco', async () => {
    const wrapper = picker()
    const first = mascotButtons(wrapper)
    expect(first[0]!.attributes('tabindex')).toBe('0')
    expect(first[1]!.attributes('tabindex')).toBe('-1')
    await first[0]!.trigger('keydown', { key: 'ArrowRight' })
    expect(document.activeElement).toBe(first[1]!.element)
    await first[1]!.trigger('keydown', { key: 'ArrowDown' })
    expect(document.activeElement).toBe(first[6]!.element)
    await first[6]!.trigger('keydown', { key: 'ArrowLeft' })
    expect(document.activeElement).toBe(first[5]!.element)
    await first[5]!.trigger('keydown', { key: 'ArrowUp' })
    expect(document.activeElement).toBe(first[0]!.element)
    await first[0]!.trigger('keydown', { key: 'ArrowLeft' })
    expect(document.activeElement).toBe(first[0]!.element)
    await first[0]!.trigger('keydown', { key: 'End' })
    expect(document.activeElement).toBe(first[18]!.element)
    await first[18]!.trigger('keydown', { key: 'Home' })
    expect(document.activeElement).toBe(first[0]!.element)
    expect(wrapper.emitted('update')).toBeUndefined()
  })

  it('Enter escolhe o que está com o foco, e as setas sozinhas não escolhem', async () => {
    const wrapper = picker()
    const buttons = mascotButtons(wrapper)
    await buttons[0]!.trigger('keydown', { key: 'ArrowRight' })
    await buttons[1]!.trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('update')).toEqual([[{ mascot: 'B1', color: '#b3dbf4' }]])
  })

  it('as setas também andam pelas cores, e Enter escolhe a cor', async () => {
    const wrapper = picker({ color: '#ffffff' })
    const colors = colorButtons(wrapper)
    expect(colors[1]!.attributes('tabindex')).toBe('0')
    await colors[1]!.trigger('keydown', { key: 'ArrowRight' })
    expect(document.activeElement).toBe(colors[2]!.element)
    await colors[2]!.trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('update')).toEqual([[{ mascot: 'A1', color: '#c9b8e8' }]])
  })

  it('um bot com o mascote aposentado (S2) ainda mostra uma opção para entrar com Tab', () => {
    const wrapper = picker({ mascot: 'S2' })
    expect(mascotButtons(wrapper).filter((b) => b.attributes('tabindex') === '0')).toHaveLength(1)
    expect(mascotButtons(wrapper).filter((b) => b.attributes('aria-pressed') === 'true')).toHaveLength(0)
  })
})
