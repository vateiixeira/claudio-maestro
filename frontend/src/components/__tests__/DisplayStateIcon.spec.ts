import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import DisplayStateIcon from '../DisplayStateIcon.vue'

type Props = InstanceType<typeof DisplayStateIcon>['$props']
const icon = (props: Props) => mount(DisplayStateIcon, { props }).get('[data-shape]')

describe('DisplayStateIcon', () => {
  it('rodando: o pêndulo se move, em verde', () => {
    const running = icon({ display: 'running' })
    expect(running.attributes('data-shape')).toBe('pendulum')
    expect(running.classes()).toContain('text-ok')
    expect(running.find('.pendulum').exists()).toBe(true)
  })

  it('acompanha o tamanho pedido', () => {
    const svg = icon({ display: 'running', size: 20 }).get('svg')
    expect([svg.attributes('width'), svg.attributes('height')]).toEqual(['20', '20'])
  })

  it('espera você: a fermata, com o ponto, no âmbar que só ela usa', () => {
    const waiting = icon({ display: 'waiting' })
    expect(waiting.attributes('data-shape')).toBe('fermata')
    expect(waiting.classes()).toContain('text-secondary')
    expect(waiting.find('circle').exists()).toBe(true)
    expect(waiting.find('.pendulum').exists()).toBe(false)
  })

  it('já respondeu, sem pedir nada: a pausa, outra forma, sem o âmbar', () => {
    const quiet = icon({ display: 'waiting', quiet: true })
    expect(quiet.attributes('data-shape')).toBe('rest')
    expect(quiet.classes()).toContain('text-fg-subtle')
    expect(quiet.classes()).not.toContain('text-secondary')
    expect(quiet.find('circle').exists()).toBe(false)
  })

  it('parou com erro e não pede nada: o alerta vermelho, no lugar da pausa', () => {
    const failed = icon({ display: 'waiting', quiet: true, failed: true })
    expect(failed.attributes('data-shape')).toBe('error')
    expect(failed.classes()).toContain('text-diff-del-fg')
    expect(failed.classes()).not.toContain('text-secondary')
    expect(icon({ display: 'finished', failed: true }).attributes('data-shape')).toBe('check')
  })

  it('contagem zero de quem espera: a fermata sem o ponto e sem o âmbar', () => {
    const none = icon({ display: 'waiting', none: true })
    expect(none.attributes('data-shape')).toBe('fermata-none')
    expect(none.classes()).toContain('text-fg-subtle')
    expect(none.find('circle').exists()).toBe(false)
  })

  it('contagem zero de rodando: o pêndulo para e perde a cor', () => {
    const quiet = icon({ display: 'running', none: true })
    expect(quiet.attributes('data-shape')).toBe('pendulum')
    expect(quiet.attributes('data-quiet')).toBe('true')
    expect(quiet.classes()).toContain('text-fg-subtle')
    expect(quiet.find('.pendulum').exists()).toBe(false)
  })

  it('rodando sempre balança em verde: `quiet` só fala de quem espera', () => {
    const running = icon({ display: 'running', quiet: true })
    expect(running.classes()).toContain('text-ok')
    expect(running.find('.pendulum').exists()).toBe(true)
  })

  it('terminada: o visto, neutro, mesmo com quiet', () => {
    const finished = icon({ display: 'finished', quiet: true })
    expect(finished.attributes('data-shape')).toBe('check')
    expect(finished.classes()).toContain('text-fg-muted')
  })

  it('segundo plano: forma própria, parada, sem o âmbar', () => {
    const background = icon({ display: 'background' })
    expect(background.attributes('data-shape')).toBe('background')
    expect(background.classes()).toContain('text-ok')
    expect(background.find('.pendulum').exists()).toBe(false)
  })
})
