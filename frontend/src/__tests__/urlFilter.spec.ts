import { flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import { defineComponent, h, nextTick } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { useUrlFilter } from '../urlFilter'

async function setup(path: string) {
  let filters!: { search: ReturnType<typeof useUrlFilter>; state: ReturnType<typeof useUrlFilter> }
  const Page = defineComponent({
    setup() {
      filters = { search: useUrlFilter('busca'), state: useUrlFilter('estado', 'todas', (v) => ['todas', 'ativas'].includes(v)) }
      return () => h('p')
    },
  })
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: Page }] })
  await router.push(path)
  mount(RouterView, { global: { plugins: [router] } })
  await flushPromises()
  return { router, filters }
}

describe('useUrlFilter', () => {
  it('lê do endereço e recusa o valor que a tela não conhece', async () => {
    const { filters } = await setup('/?busca=nota&estado=xyz')
    expect(filters.search.value).toBe('nota')
    expect(filters.state.value).toBe('todas')
  })

  it('duas mudanças no mesmo momento chegam juntas ao endereço, sem perder o resto', async () => {
    const { router, filters } = await setup('/?aba=2')
    filters.search.value = 'nota'
    filters.state.value = 'ativas'
    expect(filters.search.value).toBe('nota')
    await nextTick()
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ aba: '2', busca: 'nota', estado: 'ativas' })
  })

  it('uma mudança com a navegação anterior ainda a caminho não perde a primeira', async () => {
    const { router, filters } = await setup('/')
    filters.search.value = 'nota'
    await nextTick()
    filters.state.value = 'ativas'
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ busca: 'nota', estado: 'ativas' })
    expect(filters.search.value).toBe('nota')
  })

  it('o valor padrão e o vazio saem do endereço', async () => {
    const { router, filters } = await setup('/?busca=nota&estado=ativas')
    filters.search.value = ''
    filters.state.value = 'todas'
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/')
  })

  it('acompanha o endereço quando ele muda por fora', async () => {
    const { router, filters } = await setup('/?busca=nota')
    await router.push('/?busca=outra')
    expect(filters.search.value).toBe('outra')
  })
})
