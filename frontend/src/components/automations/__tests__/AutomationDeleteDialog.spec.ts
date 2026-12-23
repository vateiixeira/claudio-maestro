import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { defineComponent, h } from 'vue'
import { useAutomationDelete } from '../../../automations/useAutomationDelete'
import { DELETE_SKIP_NOTICE } from '../../../automations/texts'
import { useBotsStore } from '../../../stores/bots'
import { useNoticeStore } from '../../../stores/notice'
import { jsonResponse, makeAutomation, routeFetch } from '../../../test/factories'
import type { Automation } from '../../../types/automations'
import AutomationDeleteDialog from '../AutomationDeleteDialog.vue'

let puts: Array<Record<string, unknown>>
let putFails = false
let answer: boolean | null

// What a screen does: `ask`, then delete if the answer is yes, with the dialog drawn by the screen.
const Host = defineComponent({
  props: { automation: { type: Object as () => Automation, required: true } },
  setup(props) {
    const { ask, dialog, confirm, cancel } = useAutomationDelete()
    return () => h('div', [
      h('button', { 'data-test': 'ask', onClick: async () => { answer = await ask(props.automation) } }),
      dialog.value
        ? h(AutomationDeleteDialog, { name: dialog.value.name, kind: dialog.value.kind, onConfirm: confirm, onCancel: cancel })
        : null,
    ])
  },
})

beforeEach(() => {
  setActivePinia(createPinia())
  puts = []
  putFails = false
  answer = null
  vi.stubGlobal('fetch', routeFetch({
    'PUT /api/bots/settings': (init) => {
      puts.push(JSON.parse(String(init?.body)) as Record<string, unknown>)
      if (putFails) return jsonResponse({ detail: { code: 'x', message: 'Não deu para gravar.' } }, 400)
      return jsonResponse({ enabled: true, confirm_new_home: true, confirm_delete_automation: false })
    },
  }))
})
afterEach(() => vi.unstubAllGlobals())

function mountHost(automation = makeAutomation({ name: 'Resumo' })) {
  return mount(Host, { props: { automation }, attachTo: document.body })
}

describe('useAutomationDelete e AutomationDeleteDialog', () => {
  it('pergunta antes de apagar: título, corpo do bot e "Não perguntar de novo"', async () => {
    const wrapper = mountHost()
    await wrapper.get('[data-test="ask"]').trigger('click')
    await flushPromises()
    const dialog = document.body.querySelector('[role="dialog"]')!
    expect(dialog.querySelector('h2')!.textContent).toBe('Apagar a automação “Resumo”?')
    expect(dialog.textContent).toContain('O histórico de execuções também é apagado.')
    expect(dialog.textContent).not.toContain('As conversas que ela abriu')
    expect(dialog.textContent).toContain('Não perguntar de novo')
    expect(dialog.querySelector('[data-test="confirm-ok"]')!.textContent).toBe('Apagar')
    wrapper.unmount()
  })

  it('o corpo de uma automação de projeto avisa que as conversas não são apagadas', async () => {
    const wrapper = mountHost(makeAutomation({ name: 'Faxina', bot: null, projectId: 1 }))
    await wrapper.get('[data-test="ask"]').trigger('click')
    await flushPromises()
    expect(document.body.querySelector('[role="dialog"]')!.textContent).toContain(
      'O histórico de execuções também é apagado. As conversas que ela abriu continuam.',
    )
    wrapper.unmount()
  })

  it('confirmar resolve true e fecha, sem mexer nas preferências', async () => {
    const wrapper = mountHost()
    await wrapper.get('[data-test="ask"]').trigger('click')
    await flushPromises()
    ;(document.body.querySelector('[data-test="confirm-ok"]') as HTMLElement).click()
    await flushPromises()
    expect(answer).toBe(true)
    expect(document.body.querySelector('[role="dialog"]')).toBeNull()
    expect(puts).toEqual([])
    wrapper.unmount()
  })

  it('cancelar resolve false e fecha', async () => {
    const wrapper = mountHost()
    await wrapper.get('[data-test="ask"]').trigger('click')
    await flushPromises()
    ;(document.body.querySelector('[data-test="confirm-cancel"]') as HTMLElement).click()
    await flushPromises()
    expect(answer).toBe(false)
    expect(document.body.querySelector('[role="dialog"]')).toBeNull()
    wrapper.unmount()
  })

  it('com confirm_delete_automation falso, resolve true sem abrir o diálogo', async () => {
    useBotsStore().settings = { enabled: true, confirm_new_home: true, confirm_delete_automation: false }
    const wrapper = mountHost()
    await wrapper.get('[data-test="ask"]').trigger('click')
    await flushPromises()
    expect(answer).toBe(true)
    expect(document.body.querySelector('[role="dialog"]')).toBeNull()
    wrapper.unmount()
  })

  it('marcar "Não perguntar de novo" grava confirm_delete_automation: false, avisa e resolve true', async () => {
    const wrapper = mountHost()
    await wrapper.get('[data-test="ask"]').trigger('click')
    await flushPromises()
    const check = document.body.querySelector('[data-test="dont-ask"]') as HTMLInputElement
    check.click()
    await flushPromises()
    ;(document.body.querySelector('[data-test="confirm-ok"]') as HTMLElement).click()
    await flushPromises()
    expect(puts).toEqual([{ confirm_delete_automation: false }])
    expect(useBotsStore().settings.confirm_delete_automation).toBe(false)
    expect(useNoticeStore().message).toBe(DELETE_SKIP_NOTICE)
    expect(answer).toBe(true)
    wrapper.unmount()
  })

  it('cancelar com a caixa marcada não grava nada', async () => {
    const wrapper = mountHost()
    await wrapper.get('[data-test="ask"]').trigger('click')
    await flushPromises()
    ;(document.body.querySelector('[data-test="dont-ask"]') as HTMLInputElement).click()
    ;(document.body.querySelector('[data-test="confirm-cancel"]') as HTMLElement).click()
    await flushPromises()
    expect(puts).toEqual([])
    expect(answer).toBe(false)
    wrapper.unmount()
  })

  it('se a preferência não grava, mostra o motivo e ainda assim confirma o apagar', async () => {
    putFails = true
    const wrapper = mountHost()
    await wrapper.get('[data-test="ask"]').trigger('click')
    await flushPromises()
    ;(document.body.querySelector('[data-test="dont-ask"]') as HTMLInputElement).click()
    ;(document.body.querySelector('[data-test="confirm-ok"]') as HTMLElement).click()
    await flushPromises()
    expect(useNoticeStore().message).toBe('Não deu para gravar.')
    expect(useBotsStore().settings.confirm_delete_automation).toBe(true)
    expect(answer).toBe(true)
    wrapper.unmount()
  })

  it('um segundo pedido com o diálogo aberto dispensa o primeiro', async () => {
    const wrapper = mountHost()
    await wrapper.get('[data-test="ask"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-test="ask"]').trigger('click')
    await flushPromises()
    expect(answer).toBe(false)
    expect(document.body.querySelectorAll('[role="dialog"]')).toHaveLength(1)
    wrapper.unmount()
  })

  it('a tela que some com o diálogo aberto resolve o pedido como cancelado', async () => {
    const wrapper = mountHost()
    await wrapper.get('[data-test="ask"]').trigger('click')
    await flushPromises()
    expect(document.body.querySelector('[role="dialog"]')).not.toBeNull()
    wrapper.unmount()
    await flushPromises()
    expect(answer).toBe(false)
  })
})
