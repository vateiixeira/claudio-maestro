import { afterEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import StalledNotice from '../StalledNotice.vue'
import { jsonResponse, makeSession, routeFetch } from '../../../test/factories'

enableAutoUnmount(afterEach)
afterEach(() => vi.unstubAllGlobals())

describe('aviso de sessão que parece parada', () => {
  it('diz há quanto tempo e interrompe pelo botão', async () => {
    const calls: string[] = []
    vi.stubGlobal('fetch', routeFetch({
      'POST /api/sessions/s1/interrupt': () => { calls.push('interrupt'); return jsonResponse({}) },
    }))
    const w = mount(StalledNotice, { props: { session: makeSession({ session_id: 's1', stalled_since: Math.floor(Date.now() / 1000) - 6 * 60 }) } })
    const notice = w.get('[data-test="stalled-notice"]')
    expect(notice.attributes('role')).toBe('status')
    expect(notice.text()).toContain('Parece parada: o Claude não respondeu depois do último resultado, há 6 min')
    await w.get('[data-test="stalled-interrupt"]').trigger('click')
    await flushPromises()
    expect(calls).toEqual(['interrupt'])
  })

  it('some sem parada', () => {
    const w = mount(StalledNotice, { props: { session: makeSession({ stalled_since: null }) } })
    expect(w.find('[data-test="stalled-notice"]').exists()).toBe(false)
  })

  it('mostra o erro de interromper', async () => {
    vi.stubGlobal('fetch', routeFetch({ 'POST /api/sessions/s1/interrupt': () => jsonResponse({ detail: 'Sem cliente' }, 409) }))
    const w = mount(StalledNotice, { props: { session: makeSession({ session_id: 's1', stalled_since: Math.floor(Date.now() / 1000) - 400 }) } })
    await w.get('[data-test="stalled-interrupt"]').trigger('click')
    await flushPromises()
    expect(w.get('[data-test="stalled-error"]').text()).toContain('Sem cliente')
  })
})
