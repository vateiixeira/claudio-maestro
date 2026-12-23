import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import { defineComponent, h } from 'vue'
import BotsPreferences from '../BotsPreferences.vue'
import { registerLeaveGuard } from '../../../bots/leaveGuard'
import { createAppRouter } from '../../../router'
import { useBotsStore } from '../../../stores/bots'
import { useNewBotStore } from '../../../stores/newBot'
import { jsonResponse, makeBot, routeFetch } from '../../../test/factories'

enableAutoUnmount(afterEach)

// The settings of one bot have their own tests: here they are a mark that says which bot they were opened for.
const SettingsStub = defineComponent({
  name: 'BotSettings',
  props: ['botId'],
  emits: ['deleted'],
  setup: (props: { botId: string }, { emit }) => () => h('div', { 'data-test': 'bot-settings-stub', 'data-bot': props.botId }, [
    h('button', { 'data-test': 'stub-deleted', onClick: () => emit('deleted') }),
  ]),
})

let pinia: Pinia
let settings: { enabled: boolean; confirm_new_home: boolean; confirm_delete_automation: boolean }
let puts: Array<Record<string, unknown>>
let putAnswer: ((body: Record<string, unknown>) => Response) | null
const ana = makeBot({ id: 'ana', name: 'Ana', description: 'Cuida das finanças', mascot: 'A1' })
const caio = makeBot({ id: 'caio', name: 'Caio', description: null, paused: true })

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  settings = { enabled: true, confirm_new_home: true, confirm_delete_automation: true }
  puts = []
  putAnswer = null
  vi.stubGlobal('fetch', routeFetch({
    'GET /api/bots/settings': () => jsonResponse(settings),
    'PUT /api/bots/settings': (init) => {
      const body = JSON.parse(String(init?.body)) as Record<string, unknown>
      puts.push(body)
      if (putAnswer) return putAnswer(body)
      settings = { ...settings, ...body } as typeof settings
      return jsonResponse(settings)
    },
    'GET /api/bots': () => jsonResponse([ana, caio]),
    'GET /api/bots/overview': () => jsonResponse([]),
  }))
})
afterEach(() => vi.unstubAllGlobals())

async function mountTab(at = '/preferencias?aba=bots') {
  const store = useBotsStore(pinia)
  store.bots = [ana, caio]
  store.loaded = true
  const router = createAppRouter(createMemoryHistory())
  await router.push(at)
  await router.isReady()
  const wrapper = mount(BotsPreferences, { global: { plugins: [pinia, router], stubs: { BotSettings: SettingsStub } }, attachTo: document.body })
  await flushPromises()
  return { wrapper, router, store }
}

const toggle = (wrapper: Awaited<ReturnType<typeof mountTab>>['wrapper'], name: string) => wrapper.get(`[data-test="bots-${name}"]`)

describe('BotsPreferences: interruptores', () => {
  it('mostra o título, "Ativar bots" e "Perguntar antes de uma nova conversa principal", cada um com a descrição', async () => {
    const { wrapper } = await mountTab()
    expect(wrapper.get('h2').text()).toBe('Bots')
    expect(wrapper.text()).toContain('Seu colega de IA, com nome e memória.')
    expect(toggle(wrapper, 'enable').attributes('aria-label')).toBe('Ativar bots')
    expect(toggle(wrapper, 'ask-new-home-chat').attributes('aria-label')).toBe('Perguntar antes de uma nova conversa principal')
    expect(wrapper.text()).toContain('Mostra os bots neste computador e deixa que eles recebam mensagens. Desligar esconde os bots; as pastas, a memória e as conversas continuam onde estão.')
    expect(wrapper.text()).toContain('Pede confirmação antes de trocar a conversa que o bot carrega por uma nova.')
    expect(toggle(wrapper, 'enable').attributes('aria-checked')).toBe('true')
    expect(toggle(wrapper, 'ask-new-home-chat').attributes('aria-checked')).toBe('true')
  })

  it('"Perguntar antes de apagar uma automação" mostra a descrição, lê o backend e grava só a sua chave', async () => {
    const { wrapper, store } = await mountTab()
    const key = toggle(wrapper, 'ask-delete-automation')
    expect(key.attributes('aria-label')).toBe('Perguntar antes de apagar uma automação')
    expect(wrapper.text()).toContain('O histórico de execuções também é apagado.')
    expect(key.attributes('aria-checked')).toBe('true')
    await key.trigger('click')
    await flushPromises()
    expect(puts).toEqual([{ confirm_delete_automation: false }])
    expect(store.settings.confirm_delete_automation).toBe(false)
    expect(toggle(wrapper, 'ask-delete-automation').attributes('aria-checked')).toBe('false')
  })

  it('lê os interruptores do backend', async () => {
    settings = { enabled: true, confirm_new_home: false, confirm_delete_automation: true }
    const { wrapper } = await mountTab()
    expect(toggle(wrapper, 'ask-new-home-chat').attributes('aria-checked')).toBe('false')
  })

  it('cada interruptor grava só a sua chave e guarda a resposta na loja', async () => {
    const { wrapper, store } = await mountTab()
    await toggle(wrapper, 'ask-new-home-chat').trigger('click')
    await flushPromises()
    expect(puts).toEqual([{ confirm_new_home: false }])
    expect(store.settings).toEqual({ enabled: true, confirm_new_home: false, confirm_delete_automation: true })
    await toggle(wrapper, 'enable').trigger('click')
    await flushPromises()
    expect(puts[1]).toEqual({ enabled: false })
    expect(toggle(wrapper, 'enable').attributes('aria-checked')).toBe('false')
  })

  it('o interruptor recusado volta ao que estava e mostra o motivo', async () => {
    putAnswer = () => jsonResponse({ detail: { code: 'invalid_argument', message: 'Não deu para gravar.' } }, 400)
    const { wrapper } = await mountTab()
    await toggle(wrapper, 'enable').trigger('click')
    await flushPromises()
    expect(toggle(wrapper, 'enable').attributes('aria-checked')).toBe('true')
    expect(wrapper.get('[data-test="bots-error"]').text()).toBe('Não deu para gravar.')
  })

  it('com os bots desligados só fica o interruptor de ativar', async () => {
    settings = { enabled: false, confirm_new_home: true, confirm_delete_automation: true }
    const { wrapper } = await mountTab()
    expect(toggle(wrapper, 'enable').attributes('aria-checked')).toBe('false')
    expect(wrapper.find('[data-test="bots-ask-new-home-chat"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="bots-ask-delete-automation"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="bots-list"]').exists()).toBe(false)
  })

  it('diz quando não conseguiu ler e deixa tentar de novo', async () => {
    let failing = true
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/bots/settings': () => (failing ? jsonResponse({ detail: 'x' }, 500) : jsonResponse(settings)),
    }))
    const { wrapper } = await mountTab()
    expect(wrapper.find('[data-test="bots-load-error"]').exists()).toBe(true)
    failing = false
    await wrapper.get('[data-test="bots-retry"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="bots-load-error"]').exists()).toBe(false)
    expect(toggle(wrapper, 'enable').attributes('aria-checked')).toBe('true')
  })
})

describe('BotsPreferences: lista de bots', () => {
  it('lista cada bot com o rosto, o nome, a descrição e o estado', async () => {
    const { wrapper } = await mountTab()
    const rows = wrapper.findAll('[data-test="bots-row"]')
    expect(rows).toHaveLength(2)
    expect(rows[0]!.text()).toContain('Ana')
    expect(rows[0]!.text()).toContain('Cuida das finanças')
    expect(rows[0]!.text()).toContain('Ativo')
    expect(rows[0]!.find('[data-test="bot-avatar"]').exists()).toBe(true)
    expect(rows[1]!.text()).toContain('Caio')
    expect(rows[1]!.text()).toContain('Pausado')
  })

  it('sem bots diz que ainda não há nenhum', async () => {
    const { wrapper, store } = await mountTab()
    store.bots = []
    await flushPromises()
    expect(wrapper.get('[data-test="bots-empty"]').text()).toBe('Nenhum bot ainda.')
  })

  it('"Novo bot" abre o diálogo de criação', async () => {
    const { wrapper } = await mountTab()
    await wrapper.get('[data-test="bots-new"]').trigger('click')
    expect(useNewBotStore().isOpen).toBe(true)
  })

  it('clicar num bot abre as configurações dele ali mesmo, com ?aba=bots&bot=<id>', async () => {
    const { wrapper, router } = await mountTab()
    await wrapper.findAll('[data-test="bots-row"]')[0]!.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ aba: 'bots', bot: 'ana' })
    expect(wrapper.get('[data-test="bot-settings-stub"]').attributes('data-bot')).toBe('ana')
    expect(wrapper.find('[data-test="bots-list"]').exists()).toBe(false)
    expect(wrapper.get('h2').text()).toBe('Ana')
  })

  it('abrir direto pelo endereço mostra as configurações do bot', async () => {
    const { wrapper } = await mountTab('/preferencias?aba=bots&bot=caio')
    expect(wrapper.get('[data-test="bot-settings-stub"]').attributes('data-bot')).toBe('caio')
  })

  it('um bot que não existe mostra a lista', async () => {
    const { wrapper } = await mountTab('/preferencias?aba=bots&bot=zz')
    expect(wrapper.find('[data-test="bot-settings-stub"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-test="bots-row"]')).toHaveLength(2)
  })

  it('o voltar leva à lista e tira o bot do endereço', async () => {
    const { wrapper, router } = await mountTab('/preferencias?aba=bots&bot=ana')
    const back = wrapper.get('[data-test="bots-back"]')
    expect(back.text()).toBe('Voltar para Bots')
    await back.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ aba: 'bots' })
    expect(wrapper.findAll('[data-test="bots-row"]')).toHaveLength(2)
  })

  it('apagar o bot nas configurações volta à lista', async () => {
    const { wrapper, router } = await mountTab('/preferencias?aba=bots&bot=ana')
    await wrapper.get('[data-test="stub-deleted"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ aba: 'bots' })
  })
})

describe('BotsPreferences: sair com algo por decidir', () => {
  it('o voltar fica onde está quando uma guarda pede para ficar', async () => {
    const { wrapper, router } = await mountTab('/preferencias?aba=bots&bot=ana')
    const off = registerLeaveGuard(async () => false)
    await wrapper.get('[data-test="bots-back"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ aba: 'bots', bot: 'ana' })
    off()
    await wrapper.get('[data-test="bots-back"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ aba: 'bots' })
  })

  it('trocar de aba ou de página também pergunta', async () => {
    const { wrapper, router } = await mountTab('/preferencias?aba=bots&bot=ana')
    const off = registerLeaveGuard(async () => false)
    await router.push('/preferencias?aba=geral').catch(() => {})
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ aba: 'bots', bot: 'ana' })
    await router.push('/inicio').catch(() => {})
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/preferencias')
    off()
    wrapper.unmount()
  })

  it('sem uma guarda nenhuma, a navegação passa', async () => {
    const { wrapper, router } = await mountTab('/preferencias?aba=bots&bot=ana')
    await router.push('/preferencias?aba=geral')
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ aba: 'geral' })
    wrapper.unmount()
  })
})
