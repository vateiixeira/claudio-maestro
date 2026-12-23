import { afterEach, describe, expect, it } from 'vitest'
import { enableAutoUnmount, mount } from '@vue/test-utils'
import BotItemStatusIcon from '../BotItemStatusIcon.vue'
import {
  ITEM_STATUS_CANCELED, ITEM_STATUS_DONE, ITEM_STATUS_NEEDS_YOU, ITEM_STATUS_PLANNED, ITEM_STATUS_WAITING, ITEM_STATUS_WORKING,
} from '../../../../bots/textsItems'
import type { BotItemStatus } from '../../../../types/api'

enableAutoUnmount(afterEach)

const NAMES: Record<BotItemStatus, string> = {
  planned: ITEM_STATUS_PLANNED,
  in_progress: ITEM_STATUS_WORKING,
  waiting: ITEM_STATUS_WAITING,
  needs_you: ITEM_STATUS_NEEDS_YOU,
  done: ITEM_STATUS_DONE,
  canceled: ITEM_STATUS_CANCELED,
}

describe('BotItemStatusIcon', () => {
  it.each(Object.entries(NAMES))('o glifo de %s se chama %s para o leitor de tela', (status, name) => {
    const wrapper = mount(BotItemStatusIcon, { props: { status: status as BotItemStatus } })
    const glyph = wrapper.get('[role="img"]')
    expect(glyph.attributes('aria-label')).toBe(name)
    expect(wrapper.find('title').exists()).toBe(false)
  })

  it('cada status tem um glifo de forma própria (não depende só da cor)', () => {
    const shapes = Object.keys(NAMES).map((status) => mount(BotItemStatusIcon, { props: { status: status as BotItemStatus } }).html())
    expect(new Set(shapes).size).toBe(6)
  })

  it('Espera você é a fermata: um arco com o ponto embaixo', () => {
    const wrapper = mount(BotItemStatusIcon, { props: { status: 'needs_you' } })
    expect(wrapper.findAll('path')).toHaveLength(1)
    expect(wrapper.get('circle').attributes('fill')).toBe('currentColor')
  })

  it('mede 10 px por padrão e aceita outro tamanho', () => {
    const small = mount(BotItemStatusIcon, { props: { status: 'done' } }).get('[role="img"]')
    expect(small.attributes('width')).toBe('10')
    expect(small.attributes('height')).toBe('10')
    const big = mount(BotItemStatusIcon, { props: { status: 'done', size: 16 } }).get('[role="img"]')
    expect(big.attributes('width')).toBe('16')
  })

  it('Espera você parado perde a cor de alerta, mas não o nome', () => {
    const live = mount(BotItemStatusIcon, { props: { status: 'needs_you' } }).get('[role="img"]')
    const stale = mount(BotItemStatusIcon, { props: { status: 'needs_you', stale: true } }).get('[role="img"]')
    expect(live.classes()).toContain('text-secondary')
    expect(stale.classes()).not.toContain('text-secondary')
    expect(stale.attributes('aria-label')).toBe(ITEM_STATUS_NEEDS_YOU)
  })
})
