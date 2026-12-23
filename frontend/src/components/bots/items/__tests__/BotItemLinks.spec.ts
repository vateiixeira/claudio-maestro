import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import BotItemLinks from '../BotItemLinks.vue'
import { useNoticeStore } from '../../../../stores/notice'
import { jsonResponse, makeBotItem, routeFetch } from '../../../../test/factories'
import type { BotItemAutomationLink, BotItemDispatchLink, BotItemLink } from '../../../../types/api'

enableAutoUnmount(afterEach)

let pinia: Pinia
let calls: Array<{ key: string; body: unknown }> = []
let extra: Record<string, (init?: RequestInit) => Response> = {}
const router = createRouter({
  history: createMemoryHistory(),
  routes: [
    { path: '/sessions/:id', name: 'session', component: { render: () => null } },
    { path: '/bots/:id', name: 'bot', component: { render: () => null } },
    { path: '/automacoes', name: 'automations', component: { render: () => null } },
  ],
})

function worker(overrides: Partial<BotItemDispatchLink> = {}): BotItemDispatchLink {
  return {
    kind: 'dispatch', ref: 'd1', latest: null, title: 'Revisor', state: 'working', sessionId: 's1',
    startedAt: 1_790_000_000_000, settledAt: null, report: null, reason: null, ...overrides,
  }
}

function mountLinks(links: BotItemLink[]) {
  return mount(BotItemLinks, { props: { item: makeBotItem({ links }) }, global: { plugins: [pinia, router] } })
}

function stub() {
  const note = (key: string, make: (init?: RequestInit) => Response) => (init?: RequestInit) => {
    calls.push({ key, body: init?.body ? JSON.parse(String(init.body)) : undefined })
    return make(init)
  }
  vi.stubGlobal('fetch', routeFetch({
    'POST /api/orchestration/dispatches/d1/stop': note('stop-d1', () => jsonResponse({ dispatchId: 'd1', state: 'stopped', alreadySettled: false })),
    'POST /api/orchestration/dispatches/d9/stop': note('stop-d9', () => jsonResponse({ dispatchId: 'd9', state: 'stopped', alreadySettled: false })),
    'POST /api/open-in-editor': note('editor', () => new Response(null, { status: 204 })),
    ...Object.fromEntries(Object.entries(extra).map(([key, handler]) => [key, note(key, handler)])),
  }))
}

beforeEach(async () => {
  pinia = createPinia()
  setActivePinia(pinia)
  calls = []
  extra = {}
  stub()
  await router.push('/bots/b1')
})
afterEach(() => vi.unstubAllGlobals())

const texts = (wrapper: ReturnType<typeof mountLinks>) => wrapper.findAll('[data-test="item-link"]').map((entry) => entry.text())

describe('links do item: a ordem e o que cada um mostra', () => {
  it('os workers vêm primeiro, depois os outros links', () => {
    const wrapper = mountLinks([
      { kind: 'url', ref: 'https://www.exemplo.com.br/a/b?x=1' },
      worker({ title: 'Revisor' }),
      { kind: 'pr', ref: 'https://github.com/dono/repo/pull/42' },
      { kind: 'file', ref: '/home/vi/projeto/notas.md' },
    ])
    expect(texts(wrapper)).toEqual(['Revisor', 'exemplo.com.br', 'PR #42', 'notas.md'])
  })

  it('um PR dado só pelo número também vira "PR #n"', () => {
    expect(texts(mountLinks([{ kind: 'pr', ref: '17' }]))).toEqual(['PR #17'])
    expect(texts(mountLinks([{ kind: 'pr', ref: 'dono/repo#18' }]))).toEqual(['PR #18'])
  })

  it('o link de URL abre em outra aba sem passar o opener', () => {
    const anchor = mountLinks([{ kind: 'url', ref: 'https://exemplo.com/x' }]).get('[data-test="item-link"] a')
    expect(anchor.attributes('href')).toBe('https://exemplo.com/x')
    expect(anchor.attributes('target')).toBe('_blank')
    expect(anchor.attributes('rel')).toContain('noopener')
  })

  it('uma URL que não é http nem https não vira link', () => {
    const wrapper = mountLinks([{ kind: 'url', ref: 'javascript:alert(1)' }])
    expect(wrapper.find('a').exists()).toBe(false)
    expect(texts(wrapper)).toEqual(['javascript:alert(1)'])
  })

  it('um worker sem título leva o nome "Ajudante"', () => {
    expect(texts(mountLinks([worker({ title: null })]))).toEqual(['Ajudante'])
  })

  it('o ícone do worker tem o nome do estado', () => {
    const states: Array<[BotItemDispatchLink['state'], string]> = [
      ['working', 'Trabalhando'], ['completed', 'Concluído'], ['failed', 'Falhou'],
      ['stopped', 'Parado'], ['unknown', 'Estado desconhecido'], ['missing', 'Sem registro'],
    ]
    for (const [state, name] of states) {
      const wrapper = mountLinks([worker({ state })])
      expect(wrapper.get('[data-test="worker-state"]').attributes('aria-label')).toBe(name)
      expect(wrapper.get('[data-test="worker-state"]').attributes('role')).toBe('img')
    }
  })

  it('mostra cinco links e depois "Mais N links"; o botão mostra o resto', async () => {
    const links: BotItemLink[] = Array.from({ length: 7 }, (_, i) => ({ kind: 'url' as const, ref: `https://site${i}.com` }))
    const wrapper = mountLinks(links)
    expect(wrapper.findAll('[data-test="item-link"]')).toHaveLength(5)
    const more = wrapper.get('[data-test="links-more"]')
    expect(more.text()).toBe('Mais 2 links')
    await more.trigger('click')
    expect(wrapper.findAll('[data-test="item-link"]')).toHaveLength(7)
    expect(wrapper.find('[data-test="links-more"]').exists()).toBe(false)
  })

  it('no singular, "Mais 1 link"', () => {
    const links: BotItemLink[] = Array.from({ length: 6 }, (_, i) => ({ kind: 'url' as const, ref: `https://site${i}.com` }))
    expect(mountLinks(links).get('[data-test="links-more"]').text()).toBe('Mais 1 link')
  })

  it('com até cinco links não há botão de mais', () => {
    expect(mountLinks([{ kind: 'url', ref: 'https://a.com' }]).find('[data-test="links-more"]').exists()).toBe(false)
  })

  it('sem links não desenha nada', () => {
    expect(mountLinks([]).find('[data-test="item-links"]').exists()).toBe(false)
  })
})

describe('links do item: abrir o worker', () => {
  it('o título leva à sessão do worker', () => {
    const anchor = mountLinks([worker({ sessionId: 's7' })]).get('[data-test="worker-open"]')
    expect(anchor.element.tagName).toBe('A')
    expect(anchor.attributes('href')).toBe('/sessions/s7')
  })

  it('sem sessão o worker fica desligado, sem link', () => {
    const open = mountLinks([worker({ sessionId: null, state: 'missing' })]).get('[data-test="worker-open"]')
    expect(open.element.tagName).not.toBe('A')
    expect(open.attributes('aria-disabled')).toBe('true')
    expect(open.attributes('href')).toBeUndefined()
  })
})

describe('links do item: parar o worker', () => {
  it('só um worker em andamento tem o botão, com o nome dele', () => {
    expect(mountLinks([worker({ state: 'working' })]).get('[data-test="worker-stop"]').attributes('aria-label')).toBe('Parar Revisor')
    for (const state of ['completed', 'failed', 'stopped', 'unknown', 'missing'] as const) {
      expect(mountLinks([worker({ state })]).find('[data-test="worker-stop"]').exists()).toBe(false)
    }
  })

  it('o clique para o worker pelo registro de despacho', async () => {
    const wrapper = mountLinks([worker({ ref: 'd1' })])
    await wrapper.get('[data-test="worker-stop"]').trigger('click')
    await flushPromises()
    expect(calls.map((c) => c.key)).toEqual(['stop-d1'])
  })

  it('numa cadeia de acompanhamentos para o último despacho', async () => {
    const wrapper = mountLinks([worker({ ref: 'd1', latest: 'd9' })])
    await wrapper.get('[data-test="worker-stop"]').trigger('click')
    await flushPromises()
    expect(calls.map((c) => c.key)).toEqual(['stop-d9'])
  })

  it('a recusa do servidor aparece como aviso, sem console.error', async () => {
    const error = vi.spyOn(console, 'error').mockImplementation(() => {})
    extra['POST /api/orchestration/dispatches/d1/stop'] = () => jsonResponse({ detail: 'Não foi possível parar o worker.' }, 409)
    stub()
    const wrapper = mountLinks([worker()])
    await wrapper.get('[data-test="worker-stop"]').trigger('click')
    await flushPromises()
    expect(useNoticeStore().message).toBe('Não foi possível parar o worker.')
    expect(error).not.toHaveBeenCalled()
  })
})

describe('links do item: abrir um arquivo', () => {
  it('abre pelo editor, que valida se o caminho está num projeto', async () => {
    const wrapper = mountLinks([{ kind: 'file', ref: '/home/vi/projeto/notas.md' }])
    await wrapper.get('[data-test="link-file"]').trigger('click')
    await flushPromises()
    expect(calls).toEqual([{ key: 'editor', body: { path: '/home/vi/projeto/notas.md' } }])
  })

  it('o arquivo fora de um projeto (403) mostra o caminho e a recusa', async () => {
    extra['POST /api/open-in-editor'] = () => jsonResponse({ detail: 'O caminho precisa estar dentro de um projeto.' }, 403)
    stub()
    const wrapper = mountLinks([{ kind: 'file', ref: '/etc/passwd' }])
    await wrapper.get('[data-test="link-file"]').trigger('click')
    await flushPromises()
    expect(useNoticeStore().message).toBe('/etc/passwd não está num projeto do Maestro')
  })

  it('uma pasta (caminho que termina em barra) não abre: diz que é uma pasta', async () => {
    const wrapper = mountLinks([{ kind: 'file', ref: '/home/vi/projeto/docs/' }])
    await wrapper.get('[data-test="link-file"]').trigger('click')
    await flushPromises()
    expect(calls).toEqual([])
    expect(useNoticeStore().message).toBe('/home/vi/projeto/docs/ é uma pasta')
  })

  it('outra falha do editor mostra a mensagem do servidor', async () => {
    extra['POST /api/open-in-editor'] = () => jsonResponse({ detail: 'Comando do editor não encontrado: code' }, 400)
    stub()
    const wrapper = mountLinks([{ kind: 'file', ref: '/home/vi/projeto/a.md' }])
    await wrapper.get('[data-test="link-file"]').trigger('click')
    await flushPromises()
    expect(useNoticeStore().message).toBe('Comando do editor não encontrado: code')
  })
})

describe('links do item: automações', () => {
  const link = (overrides: Partial<BotItemAutomationLink> = {}): BotItemAutomationLink =>
    ({ kind: 'automation', ref: 'a1', name: 'Resposta da Nora', active: true, ...overrides })

  it('o chip mostra o nome, o ícone de agenda e abre a página na automação', async () => {
    const wrapper = mountLinks([link()])
    expect(texts(wrapper)).toEqual(['Resposta da Nora'])
    expect(wrapper.find('[data-test="link-automation-icon"]').exists()).toBe(true)
    const open = wrapper.get('[data-test="link-automation"]')
    expect(open.attributes('href')).toBe('/automacoes?automation=a1')
    await open.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/automacoes?automation=a1')
  })

  it('automação desligada leva ", pausada"', () => {
    const wrapper = mountLinks([link({ active: false })])
    expect(texts(wrapper)).toEqual(['Resposta da Nora, pausada'])
    expect(wrapper.find('[data-test="link-automation"]').exists()).toBe(true)
  })

  it('automação com nome vazio leva "Automação"', () => {
    expect(texts(mountLinks([link({ name: '' })]))).toEqual(['Automação'])
    expect(texts(mountLinks([link({ name: '', active: false })]))).toEqual(['Automação, pausada'])
  })

  it('automação apagada diz "Automação apagada" e não é link', () => {
    const wrapper = mountLinks([link({ name: null, active: false })])
    expect(texts(wrapper)).toEqual(['Automação apagada'])
    expect(wrapper.find('[data-test="link-automation"]').exists()).toBe(false)
    expect(wrapper.find('a').exists()).toBe(false)
    expect(wrapper.find('[data-test="link-automation-gone"]').exists()).toBe(true)
  })

  it('vem depois dos workers e junto com os outros links', () => {
    const wrapper = mountLinks([link(), { kind: 'url', ref: 'https://exemplo.com' }, worker({ title: 'Revisor' })])
    expect(texts(wrapper)).toEqual(['Revisor', 'Resposta da Nora', 'exemplo.com'])
  })
})
