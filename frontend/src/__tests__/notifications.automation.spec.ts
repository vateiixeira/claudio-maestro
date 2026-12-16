import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { FakeAudioContext, installFakeNotification } from '../test/fakeNotification'
import { useBotsStore } from '../stores/bots'
import { DEFAULT_NOTIFICATION_PREFS, notificationPrefs, setNotificationPref } from '../notificationPrefs'
import { notifyAutomation } from '../notifications'

function setHidden(hidden: boolean) {
  Object.defineProperty(document, 'hidden', { value: hidden, configurable: true })
}

const notice = (extra = {}) => ({
  id: 'n1',
  kind: 'run_failed',
  botId: 'b1',
  title: 'Ana: o run falhou',
  body: 'Resumo diário não começou.',
  sessionId: 's1',
  ...extra,
})
const open = vi.fn()

beforeEach(() => {
  setActivePinia(createPinia())
  localStorage.clear()
  notificationPrefs.value = { ...DEFAULT_NOTIFICATION_PREFS }
  setHidden(true)
  open.mockClear()
  FakeAudioContext.created = []
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  setHidden(false)
})

describe('notifyAutomation', () => {
  it('um bots.automation_notice vira uma notificação com o título e o corpo que vieram prontos', () => {
    const fake = installFakeNotification('granted')
    expect(notifyAutomation(notice(), open)).toBe(true)
    expect(fake.instances).toHaveLength(1)
    expect(fake.instances[0]!.title).toBe('Ana: o run falhou')
    expect(fake.instances[0]!.options.body).toBe('Resumo diário não começou.')
    expect(fake.instances[0]!.options.tag).toBe('automation-notice:n1')
  })

  it('o clique foca a janela e abre a sessão', () => {
    const fake = installFakeNotification('granted')
    const focus = vi.spyOn(window, 'focus').mockImplementation(() => {})
    notifyAutomation(notice(), open)
    fake.instances[0]!.click()
    expect(focus).toHaveBeenCalled()
    expect(fake.instances[0]!.closed).toBe(true)
    expect(open).toHaveBeenCalledWith('s1')
  })

  it('sem sessão, o clique só foca a janela', () => {
    const fake = installFakeNotification('granted')
    vi.spyOn(window, 'focus').mockImplementation(() => {})
    notifyAutomation(notice({ sessionId: null }), open)
    fake.instances[0]!.click()
    expect(open).not.toHaveBeenCalled()
  })

  it('sem permissão do navegador não mostra nada', () => {
    const fake = installFakeNotification('default')
    expect(notifyAutomation(notice(), open)).toBe(false)
    expect(fake.instances).toHaveLength(0)
  })

  it('com a opção de avisar só fora de foco, a aba à vista não notifica', () => {
    const fake = installFakeNotification('granted')
    setHidden(false)
    expect(notifyAutomation(notice(), open)).toBe(false)
    expect(fake.instances).toHaveLength(0)
    setNotificationPref('onlyWhenHidden', false)
    expect(notifyAutomation(notice(), open)).toBe(true)
  })

  it('com a opção de avisar sobre pedidos desligada, não notifica', () => {
    const fake = installFakeNotification('granted')
    setNotificationPref('permission', false)
    expect(notifyAutomation(notice(), open)).toBe(false)
    expect(fake.instances).toHaveLength(0)
  })

  it('toca o som, se ligado', () => {
    installFakeNotification('granted')
    vi.stubGlobal('AudioContext', FakeAudioContext)
    notifyAutomation(notice(), open)
    expect(FakeAudioContext.created).toHaveLength(0)
    setNotificationPref('sound', true)
    notifyAutomation(notice(), open)
    expect(FakeAudioContext.created).toHaveLength(1)
  })

  it('com os bots desligados não avisa', () => {
    const fake = installFakeNotification('granted')
    const bots = useBotsStore()
    bots.settings = { ...bots.settings, enabled: false }
    expect(notifyAutomation(notice(), open)).toBe(false)
    expect(fake.instances).toHaveLength(0)
  })

  it('um evento sem título ou sem corpo não avisa', () => {
    const fake = installFakeNotification('granted')
    expect(notifyAutomation(null, open)).toBe(false)
    expect(notifyAutomation(notice({ title: '' }), open)).toBe(false)
    expect(notifyAutomation(notice({ body: 3 }), open)).toBe(false)
    expect(notifyAutomation({ title: 'x' }, open)).toBe(false)
    expect(fake.instances).toHaveLength(0)
  })
})
