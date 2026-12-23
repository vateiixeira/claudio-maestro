import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { locateFile } from '../../../api/http'
import type { FileLocation as Location } from '../../../types/api'
import FileLocation from '../FileLocation.vue'

vi.mock('../../../api/http', async (original) => ({ ...(await original<object>()), locateFile: vi.fn() }))

const found = (over: Partial<Location>): Location => ({ kind: 'missing', path: null, entries: [], candidates: [], total: 0, ...over })
const candidate = (relative: string, type: 'file' | 'directory' = 'file') => ({ path: `/p/${relative}`, relative, type })

async function show(location: Location | Error, props: object = {}, hash = '') {
  vi.mocked(locateFile).mockImplementation(async () => {
    if (location instanceof Error) throw location
    return location
  })
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:all(.*)*', component: { template: '<i />' } }] })
  await router.push(`/inicio${hash}`)
  const wrapper = mount(FileLocation, {
    props: { sessionId: 's1', path: 'backend/api.py', error: 'Arquivo indisponível nesta máquina.', ...props },
    global: { plugins: [router] },
  })
  await flushPromises()
  return { wrapper, router }
}

describe('FileLocation', () => {
  beforeEach(() => { vi.mocked(locateFile).mockReset() })

  it('abre direto quando só há um arquivo, com a linha pedida', async () => {
    const { router } = await show(found({ candidates: [candidate('web/backend/api.py')], total: 1 }), { line: '12' })
    expect(router.currentRoute.value.fullPath).toBe('/sessions/s1/arquivo?caminho=/p/web/backend/api.py&linha=12')
  })

  it('mantém a âncora ao abrir o markdown encontrado', async () => {
    const { router } = await show(found({ candidates: [candidate('web/docs/a.md')], total: 1 }), {}, '#fim')
    expect(router.currentRoute.value.path).toBe('/sessions/s1/ver')
    expect(router.currentRoute.value.hash).toBe('#fim')
  })

  it('com vários, deixa escolher e diz quantos ficaram de fora', async () => {
    const { wrapper, router } = await show(found({ candidates: [candidate('a/api.py'), candidate('b/api.py')], total: 60 }), { line: '3' })
    expect(router.currentRoute.value.path).toBe('/inicio')
    expect(wrapper.text()).toContain('60 arquivos')
    expect(wrapper.text()).toContain('Mostrando os 2 primeiros')
    const links = wrapper.findAll('a')
    expect(links.map((link) => link.text())).toEqual(['a/api.py', 'b/api.py'])
    expect(links[0]!.attributes('href')).toBe('/sessions/s1/arquivo?caminho=%2Fp%2Fa%2Fapi.py&linha=3')
  })

  it('mostra o conteúdo da pasta', async () => {
    const { wrapper } = await show(found({
      kind: 'directory', path: '/p/docs', total: 2,
      entries: [{ path: '/p/docs/sub', relative: 'sub', type: 'directory' }, { path: '/p/docs/a.md', relative: 'a.md', type: 'file' }],
    }))
    expect(wrapper.findAll('a').map((link) => [link.text(), link.attributes('href')])).toEqual([
      ['sub/', '/sessions/s1/arquivo?caminho=%2Fp%2Fdocs%2Fsub'], ['a.md', '/sessions/s1/ver?caminho=%2Fp%2Fdocs%2Fa.md'],
    ])
  })

  it('explica por que não abre', async () => {
    expect((await show(found({}))).wrapper.text()).toContain('Não há nenhum arquivo com esse caminho no projeto')
    expect((await show(found({ kind: 'outside' }))).wrapper.text()).toContain('fora dos projetos')
    expect((await show(found({ kind: 'file', path: '/p/x' }))).wrapper.text()).toContain('Arquivo indisponível nesta máquina.')
    expect((await show(found({ kind: 'directory', path: '/p/vazia' }))).wrapper.text()).toContain('pasta está vazia')
    expect((await show(new Error('falhou'))).wrapper.text()).toContain('Arquivo indisponível nesta máquina.')
  })

  it('no scratchpad não procura no projeto', async () => {
    const { wrapper } = await show(found({}), { scratchpad: true })
    expect(locateFile).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('temporário')
  })
})
