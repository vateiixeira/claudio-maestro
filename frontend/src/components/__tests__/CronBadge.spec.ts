import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import CronBadge from '../CronBadge.vue'
import { makeSession } from '../../test/factories'

const cron = (id: string, prompt = 'diga oi') => ({ id, schedule: '*/5 * * * *', recurring: true, prompt })

describe('selo de agendamento', () => {
  it('um agendamento', () => {
    const w = mount(CronBadge, { props: { session: makeSession({ crons: [cron('a')] }) } })
    expect(w.get('[data-test="cron-badge"]').text()).toBe('1 agendamento')
    expect(w.get('[data-test="cron-badge"]').attributes('title')).toBe('*/5 * * * * · diga oi')
  })

  it('vários, com cada um na dica', () => {
    const w = mount(CronBadge, { props: { session: makeSession({ crons: [cron('a'), cron('b', 'rode os testes'), cron('c')] }) } })
    expect(w.text()).toBe('3 agendamentos')
    expect(w.get('[data-test="cron-badge"]').attributes('title')).toBe('*/5 * * * * · diga oi\n*/5 * * * * · rode os testes\n*/5 * * * * · diga oi')
  })

  it('só o indício, sem lista ainda', () => {
    const w = mount(CronBadge, { props: { session: makeSession({ crons: null, cron_hint: true }) } })
    expect(w.text()).toBe('agendamento')
    expect(w.get('[data-test="cron-badge"]').attributes('aria-label')).toBe('Tem agendamento')
  })

  it('sem agendamento não aparece', () => {
    expect(mount(CronBadge, { props: { session: makeSession({ crons: [] }) } }).find('[data-test="cron-badge"]').exists()).toBe(false)
    expect(mount(CronBadge, { props: { session: makeSession() } }).find('[data-test="cron-badge"]').exists()).toBe(false)
  })

  it('o prompt longo é cortado na dica', () => {
    const w = mount(CronBadge, { props: { session: makeSession({ crons: [cron('a', 'x'.repeat(200))] }) } })
    expect(w.get('[data-test="cron-badge"]').attributes('title')).toBe(`*/5 * * * * · ${'x'.repeat(80)}…`)
  })
})
