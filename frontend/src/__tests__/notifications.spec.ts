import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { nextTick } from 'vue'
import { FakeAudioContext, FakeNotification, installFakeNotification } from '../test/fakeNotification'
import { flushPromises } from '@vue/test-utils'
import { jsonResponse, makeBot, makeSession } from '../test/factories'
import { useSessionsStore } from '../stores/sessions'
import { useBotsStore } from '../stores/bots'
import { notificationPrefs, setNotificationPref, DEFAULT_NOTIFICATION_PREFS } from '../notificationPrefs'
import {
  bindNotifications,
  notificationPermission,
  notifyItemAsked,
  notifySession,
  playAlertSound,
  reasonOf,
  refreshNotificationPermission,
  requestNotificationPermission,
  sendTestNotification,
  snapshotOf,
  transitionKind,
} from '../notifications'

function setHidden(hidden: boolean) {
  Object.defineProperty(document, 'hidden', { value: hidden, configurable: true })
}

beforeEach(() => {
  localStorage.clear()
  notificationPrefs.value = { ...DEFAULT_NOTIFICATION_PREFS }
  setHidden(true)
  FakeAudioContext.created = []
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  setHidden(false)
})

const asking = (extra = {}) => makeSession({ state: 'awaiting_decision', display_state: 'waiting', pending_kind: 'tool', pending_permission: { prompt_id: 'p1', tool_name: 'Bash', summary: 'pnpm test', can_allow_always: true }, ...extra })
const idle = (extra = {}) => makeSession({ state: 'idle', display_state: 'waiting', ...extra })
const running = (extra = {}) => makeSession({ state: 'running', display_state: 'running', ...extra })

describe('transição que dispara', () => {
  it.each([
    ['permissão', asking(), 'permission'],
    ['pergunta', asking({ pending_kind: 'question', pending_permission: null }), 'question'],
    ['plano', asking({ pending_kind: 'plan', pending_permission: null }), 'plan'],
  ] as const)('entrar em %s dispara o tipo certo', (_name, next, kind) => {
    expect(transitionKind(snapshotOf(running()), snapshotOf(next))).toBe(kind)
  })

  it('o pedido só conta quando o motivo chega, e uma vez', () => {
    // `session.state` chega antes de `pending_kind`: ainda não dá para dizer o que é.
    const early = idle({ state: 'awaiting_decision', pending_kind: null, unread: false })
    expect(transitionKind(snapshotOf(running()), snapshotOf(early))).toBeNull()
    expect(transitionKind(snapshotOf(early), snapshotOf(asking()))).toBe('permission')
    expect(transitionKind(snapshotOf(asking()), snapshotOf(asking({ last_activity_at: 9 })))).toBeNull()
  })

  it('um segundo pedido de permissão na mesma conversa dispara de novo', () => {
    const second = asking({ pending_permission: { prompt_id: 'p2', tool_name: 'Bash', summary: 'ls', can_allow_always: true } })
    expect(transitionKind(snapshotOf(asking()), snapshotOf(second))).toBe('permission')
  })

  it('turno concluído com novidade não vista dispara "finished"', () => {
    expect(transitionKind(snapshotOf(running()), snapshotOf(idle({ unread: true })))).toBe('finished')
  })

  it('uma ronda de automação que para com erro não avisa; com resposta esperando o dono, avisa', () => {
    const ronda = {
      bot: { id: 'b1', name: 'Ana', mascot: 'A1', color: '#b3dbf4', home: false }, automation_run: { automation_id: 'a1', run_id: 'r1', run_number: 1 },
    }
    expect(transitionKind(snapshotOf(running(ronda)), snapshotOf(idle({ ...ronda, state: 'error' })))).toBeNull()
    expect(transitionKind(snapshotOf(running(ronda)), snapshotOf(idle({ ...ronda, state: 'error', unread: true })))).toBe('finished')
    // `session.state` brings the error first; that the owner waits on it comes in the next event.
    expect(transitionKind(snapshotOf(idle({ ...ronda, state: 'error' })), snapshotOf(idle({ ...ronda, state: 'error', unread: true })))).toBe('finished')
  })

  it('parar com erro dispara "finished"', () => {
    expect(transitionKind(snapshotOf(running()), snapshotOf(makeSession({ state: 'error', display_state: 'waiting', error: 'x' })))).toBe('finished')
  })

  it('não dispara: sem mudança, saindo do pedido, marcada, ou sem conhecer a anterior', () => {
    expect(transitionKind(snapshotOf(idle()), snapshotOf(idle()))).toBeNull()
    expect(transitionKind(snapshotOf(asking()), snapshotOf(running()))).toBeNull()
    // Responder o pedido e já ficar parada não é novidade.
    expect(transitionKind(snapshotOf(asking()), snapshotOf(idle({ unread: true })))).toBeNull()
    // Marcada, a novidade não pede você.
    expect(transitionKind(snapshotOf(running()), snapshotOf(idle({ unread: true, mark: 'on_hold' })))).toBeNull()
    // Terminou mas já foi vista.
    expect(transitionKind(snapshotOf(running()), snapshotOf(idle({ unread: false })))).toBeNull()
    expect(transitionKind(undefined, snapshotOf(asking()))).toBeNull()
  })

  it('marcada ainda dispara com um pedido real', () => {
    expect(transitionKind(snapshotOf(running({ mark: 'review' })), snapshotOf(asking({ mark: 'review' })))).toBe('permission')
  })
})

describe('worker de orquestração', () => {
  const worker = { orchestration_role: 'worker' as const }

  it('só o pedido de permissão avisa', () => {
    expect(transitionKind(snapshotOf(running(worker)), snapshotOf(asking(worker)))).toBe('permission')
    // Mesmo sem a transição de "espera você": o pedido chega depois do estado.
    const early = idle({ ...worker, state: 'awaiting_decision', pending_kind: null, unread: false })
    expect(transitionKind(snapshotOf(early), snapshotOf(asking(worker)))).toBe('permission')
  })

  it('fim de turno e parada com erro não avisam', () => {
    expect(transitionKind(snapshotOf(running(worker)), snapshotOf(idle({ ...worker, unread: true })))).toBeNull()
    expect(transitionKind(snapshotOf(running(worker)), snapshotOf(makeSession({ ...worker, state: 'error', display_state: 'background', error: 'x' })))).toBeNull()
  })

  it('pergunta e plano de worker não avisam', () => {
    expect(transitionKind(snapshotOf(running(worker)), snapshotOf(asking({ ...worker, pending_kind: 'question', pending_permission: null })))).toBeNull()
    expect(transitionKind(snapshotOf(running(worker)), snapshotOf(asking({ ...worker, pending_kind: 'plan', pending_permission: null })))).toBeNull()
  })

  it('as outras conversas seguem avisando de tudo', () => {
    const coordinator = { orchestration_role: 'coordinator' as const }
    expect(transitionKind(snapshotOf(running(coordinator)), snapshotOf(makeSession({ ...coordinator, state: 'error', display_state: 'waiting', error: 'x' })))).toBe('finished')
    expect(transitionKind(snapshotOf(running(coordinator)), snapshotOf(idle({ ...coordinator, unread: true })))).toBe('finished')
  })
})

describe('texto do aviso', () => {
  it('descreve o motivo numa frase', () => {
    expect(reasonOf('permission', asking())).toBe('Pede permissão para rodar `pnpm test`')
    expect(reasonOf('permission', asking({ pending_permission: null }))).toBe('Pede permissão')
    expect(reasonOf('question', asking())).toBe('Fez uma pergunta')
    expect(reasonOf('plan', asking())).toBe('Plano para aprovar')
    expect(reasonOf('finished', idle())).toBe('Concluiu o turno')
    expect(reasonOf('finished', makeSession({ state: 'error' }))).toBe('Parou com erro')
    expect(reasonOf('subagent', idle())).toBe('Um subagente falhou')
  })
})

describe('texto do pedido de permissão (o `summary` do backend)', () => {
  const perm = (tool_name: string, summary: string) =>
    asking({ pending_permission: { prompt_id: 'x', tool_name, summary, can_allow_always: false } })

  it('Bash: o comando; um comando longo é cortado', () => {
    expect(reasonOf('permission', perm('Bash', 'git status'))).toBe('Pede permissão para rodar `git status`')
    const long = reasonOf('permission', perm('Bash', `echo ${'a'.repeat(300)}`))
    expect(long.length).toBeLessThanOrEqual(130)
    expect(long.endsWith('…`')).toBe(true)
  })

  it('ferramentas com arquivo, pasta ou URL: o `summary` é esse alvo', () => {
    expect(reasonOf('permission', perm('Edit', '/home/vi/dev/loja/src/a.ts'))).toBe('Pede permissão: Edit /home/vi/dev/loja/src/a.ts')
    expect(reasonOf('permission', perm('WebFetch', 'https://example.com/docs'))).toBe('Pede permissão: WebFetch https://example.com/docs')
  })

  it('sem alvo conhecido o backend manda o input em JSON: mostra só o nome da ferramenta', () => {
    expect(reasonOf('permission', perm('Grep', '{"pattern":"foo","glob":"*.ts"}'))).toBe('Pede permissão: Grep')
    expect(reasonOf('permission', perm('mcp__x__y', '{}'))).toBe('Pede permissão: mcp__x__y')
    expect(reasonOf('permission', perm('Edit', ''))).toBe('Pede permissão: Edit')
  })
})

describe('permissão do navegador', () => {
  it('sem Notification o estado é "unsupported"', () => {
    vi.stubGlobal('Notification', undefined)
    refreshNotificationPermission()
    expect(notificationPermission.value).toBe('unsupported')
  })

  it('só pede quando chamada, e guarda a resposta', async () => {
    const fake = installFakeNotification('default')
    refreshNotificationPermission()
    expect(notificationPermission.value).toBe('default')
    expect(fake.requestPermission).not.toHaveBeenCalled()
    fake.answer = 'denied'
    await requestNotificationPermission()
    expect(fake.requestPermission).toHaveBeenCalledOnce()
    expect(notificationPermission.value).toBe('denied')
  })

  it('um requestPermission que falha deixa o estado como estava', async () => {
    const fake = installFakeNotification('default')
    fake.requestPermission.mockRejectedValueOnce(new Error('x'))
    refreshNotificationPermission()
    await expect(requestNotificationPermission()).resolves.toBe('default')
  })
})

describe('notifySession', () => {
  const open = vi.fn()
  beforeEach(() => open.mockReset())

  it('mostra título da conversa, motivo e tag = session_id', () => {
    const fake = installFakeNotification('granted')
    const session = asking({ session_id: 'abc', title: 'Corrigir checkout' })
    expect(notifySession('permission', session, open)).toBe(true)
    expect(fake.instances).toHaveLength(1)
    expect(fake.instances[0]!.title).toBe('Corrigir checkout')
    expect(fake.instances[0]!.options.body).toBe('Pede permissão para rodar `pnpm test`')
    expect(fake.instances[0]!.options.tag).toBe('abc')
  })

  it('clicar foca a janela, fecha o aviso e abre a conversa', () => {
    const fake = installFakeNotification('granted')
    const focus = vi.spyOn(window, 'focus').mockImplementation(() => {})
    notifySession('question', asking({ session_id: 'abc' }), open)
    fake.instances[0]!.click()
    expect(focus).toHaveBeenCalled()
    expect(fake.instances[0]!.closed).toBe(true)
    expect(open).toHaveBeenCalledWith('abc')
    focus.mockRestore()
  })

  it('não mostra sem permissão concedida', () => {
    for (const permission of ['default', 'denied'] as const) {
      const fake = installFakeNotification(permission)
      expect(notifySession('permission', asking(), open)).toBe(false)
      expect(fake.instances).toHaveLength(0)
    }
    vi.stubGlobal('Notification', undefined)
    expect(notifySession('permission', asking(), open)).toBe(false)
  })

  it('respeita o tipo desligado', () => {
    const fake = installFakeNotification('granted')
    expect(notifySession('finished', idle(), open)).toBe(false) // desligado por padrão
    setNotificationPref('question', false)
    expect(notifySession('question', asking(), open)).toBe(false)
    setNotificationPref('finished', true)
    expect(notifySession('finished', idle(), open)).toBe(true)
    setNotificationPref('subagentFailed', false)
    expect(notifySession('subagent', idle(), open)).toBe(false)
    expect(fake.instances).toHaveLength(1)
  })

  it('"só fora de foco" bloqueia com a aba visível e libera com ela oculta', () => {
    const fake = installFakeNotification('granted')
    setHidden(false)
    expect(notifySession('permission', asking(), open)).toBe(false)
    setHidden(true)
    expect(notifySession('permission', asking(), open)).toBe(true)
    setNotificationPref('onlyWhenHidden', false)
    setHidden(false)
    expect(notifySession('permission', asking(), open)).toBe(true)
    expect(fake.instances).toHaveLength(2)
  })

  it('som só com permissão, pergunta e plano, e só se ligado', () => {
    installFakeNotification('granted')
    vi.stubGlobal('AudioContext', FakeAudioContext)
    notifySession('permission', asking(), open)
    expect(FakeAudioContext.created).toHaveLength(0) // desligado por padrão
    setNotificationPref('sound', true)
    notifySession('permission', asking(), open)
    notifySession('question', asking(), open)
    notifySession('plan', asking(), open)
    expect(FakeAudioContext.created).toHaveLength(3)
    notifySession('finished', idle(), open) // desligado, sem aviso nem som
    setNotificationPref('finished', true)
    notifySession('finished', idle(), open)
    expect(FakeAudioContext.created).toHaveLength(3)
  })

  it('um Notification que lança não derruba o app', () => {
    vi.stubGlobal('Notification', Object.assign(function Broken() { throw new Error('x') }, { permission: 'granted' }))
    expect(notifySession('permission', asking(), open)).toBe(false)
  })
})

describe('sendTestNotification', () => {
  it('mostra um aviso de teste mesmo com a aba em foco, e só com permissão', () => {
    setHidden(false)
    const fake = installFakeNotification('default')
    expect(sendTestNotification()).toBe(false)
    FakeNotification.permission = 'granted'
    expect(sendTestNotification()).toBe(true)
    expect(fake.instances[0]!.title).toBe('Cláudio Maestro')
    expect(fake.instances[0]!.options.body).toContain('funcionando')
  })
})

describe('som', () => {
  it('bip curto e baixo, sem arquivo de áudio', () => {
    vi.stubGlobal('AudioContext', FakeAudioContext)
    playAlertSound()
    const ctx = FakeAudioContext.created[0]!
    expect(ctx.oscillators[0]!.started).toBe(true)
    expect(ctx.oscillators[0]!.stopped).toBe(true)
    expect(ctx.gains[0]!.peak).toBeLessThanOrEqual(0.15)
    ctx.oscillators[0]!.onended?.()
    expect(ctx.closed).toBe(true)
  })

  it('sem WebAudio, ou com ele quebrado, não faz nada', () => {
    vi.stubGlobal('AudioContext', undefined)
    expect(() => playAlertSound()).not.toThrow()
    vi.stubGlobal('AudioContext', function Broken() { throw new Error('x') })
    expect(() => playAlertSound()).not.toThrow()
  })
})

describe('bindNotifications', () => {
  const open = vi.fn()
  let sessions: ReturnType<typeof useSessionsStore>
  let stop: () => void

  beforeEach(() => {
    setActivePinia(createPinia())
    open.mockReset()
    sessions = useSessionsStore()
  })
  afterEach(() => stop?.())

  const put = (...list: ReturnType<typeof makeSession>[]) => sessions.setForProject(1, list)

  it('não avisa sobre o que já estava lá quando as conversas foram carregadas', async () => {
    const fake = installFakeNotification('granted')
    stop = bindNotifications(sessions, open)
    put(asking({ session_id: 'a' }))
    sessions.loaded = true
    await nextTick()
    expect(fake.instances).toHaveLength(0)
  })

  it('avisa quando uma conversa entra em "espera você" e não repete', async () => {
    const fake = installFakeNotification('granted')
    put(running({ session_id: 'a', title: 'Loja' }))
    sessions.loaded = true
    stop = bindNotifications(sessions, open)
    await nextTick()
    sessions.applyEvent({ session_id: 'a', seq: 1, type: 'session.state', data: { state: 'awaiting_decision', error: null } })
    await nextTick()
    expect(fake.instances).toHaveLength(0) // o motivo ainda não chegou
    sessions.applyEvent({ session_id: 'a', seq: 2, type: 'session.updated', data: asking({ session_id: 'a', title: 'Loja', seq: 2 }) })
    await nextTick()
    expect(fake.instances).toHaveLength(1)
    expect(fake.instances[0]!.title).toBe('Loja')
    expect(fake.instances[0]!.options.tag).toBe('a')
    sessions.applyEvent({ session_id: 'a', seq: 3, type: 'session.updated', data: asking({ session_id: 'a', title: 'Loja', seq: 3, last_activity_at: 99 }) })
    await nextTick()
    expect(fake.instances).toHaveLength(1)
  })

  it('um bot que passa a esperar a pessoa avisa como qualquer conversa', async () => {
    const fake = installFakeNotification('granted')
    const bot = { id: 'b1', name: 'Ana', mascot: 'A1', color: '#b3dbf4', home: true }
    sessions.upsert(running({ session_id: 'bs1', project_id: 90, title: 'Home Chat', bot }))
    sessions.loaded = true
    stop = bindNotifications(sessions, open)
    await nextTick()
    sessions.upsert(asking({ session_id: 'bs1', project_id: 90, title: 'Home Chat', bot }))
    await nextTick()
    expect(fake.instances).toHaveLength(1)
    fake.instances[0]!.click()
    expect(open).toHaveBeenCalledWith('bs1')
  })

  it('o clique no aviso abre a conversa', async () => {
    const fake = installFakeNotification('granted')
    vi.spyOn(window, 'focus').mockImplementation(() => {})
    put(running({ session_id: 'a' }))
    sessions.loaded = true
    stop = bindNotifications(sessions, open)
    await nextTick()
    put(asking({ session_id: 'a' }))
    await nextTick()
    fake.instances[0]!.click()
    expect(open).toHaveBeenCalledWith('a')
  })

  it('turno concluído só avisa com a opção ligada, e a aba visível barra', async () => {
    const fake = installFakeNotification('granted')
    put(running({ session_id: 'a' }))
    sessions.loaded = true
    stop = bindNotifications(sessions, open)
    await nextTick()
    put(idle({ session_id: 'a', unread: true }))
    await nextTick()
    expect(fake.instances).toHaveLength(0) // "Turno concluído" desligado

    setNotificationPref('finished', true)
    put(running({ session_id: 'a' }))
    await nextTick()
    setHidden(false)
    put(idle({ session_id: 'a', unread: true }))
    await nextTick()
    expect(fake.instances).toHaveLength(0) // aba em foco

    put(running({ session_id: 'a' }))
    await nextTick()
    setHidden(true)
    put(idle({ session_id: 'a', unread: true }))
    await nextTick()
    expect(fake.instances).toHaveLength(1)
    expect(fake.instances[0]!.options.body).toBe('Concluiu o turno')
  })

  it('conversa nova, sem anterior conhecida, não avisa; parar de observar também', async () => {
    const fake = installFakeNotification('granted')
    put(running({ session_id: 'a' }))
    sessions.loaded = true
    stop = bindNotifications(sessions, open)
    await nextTick()
    put(running({ session_id: 'a' }), asking({ session_id: 'novo' }))
    await nextTick()
    expect(fake.instances).toHaveLength(0)
    stop()
    put(asking({ session_id: 'a' }))
    await nextTick()
    expect(fake.instances).toHaveLength(0)
  })
})

describe('sessão descartada não avisa', () => {
  it('pedido de uma sessão descartada não dispara aviso, nem erro dela', () => {
    expect(transitionKind(snapshotOf(running()), snapshotOf(asking({ mark: 'discarded' })))).toBeNull()
    expect(transitionKind(snapshotOf(running()), snapshotOf(makeSession({ state: 'error', display_state: 'waiting', error: 'x', mark: 'discarded' })))).toBeNull()
  })
  it('restaurar uma sessão com pedido já visto não avisa de novo', () => {
    expect(transitionKind(snapshotOf(asking({ mark: 'discarded' })), snapshotOf(asking()))).toBeNull()
  })
})

describe('os interruptores do bot', () => {
  const open = vi.fn()
  const allOn = { needsPermission: true, taskComplete: true, couldNotFinish: true, muted: false }
  const botOf = (notifications: Partial<typeof allOn> = {}, extra = {}) => ({
    id: 'b1', name: 'Ana', mascot: 'A1', color: '#b3dbf4', home: true, notifications: { ...allOn, ...notifications }, ...extra,
  })
  const errored = (extra = {}) => makeSession({ state: 'error', display_state: 'waiting', error: 'x', ...extra })

  beforeEach(() => {
    setActivePinia(createPinia())
    open.mockReset()
    // "Turno concluído" vem desligado por padrão: aqui só os interruptores do bot decidem.
    notificationPrefs.value = { ...DEFAULT_NOTIFICATION_PREFS, finished: true }
  })

  it.each([
    ['permissão', () => asking({ bot: botOf() }), 'permission', 'needsPermission'],
    ['pergunta', () => asking({ pending_kind: 'question', pending_permission: null, bot: botOf() }), 'question', 'needsPermission'],
    ['plano', () => asking({ pending_kind: 'plan', pending_permission: null, bot: botOf() }), 'plan', 'needsPermission'],
    ['turno concluído', () => idle({ unread: true, bot: botOf() }), 'finished', 'taskComplete'],
    ['turno com erro', () => errored({ bot: botOf() }), 'finished', 'couldNotFinish'],
  ] as const)('%s avisa com o interruptor ligado e cala com ele desligado', (_name, make, kind, key) => {
    const fake = installFakeNotification('granted')
    expect(notifySession(kind, make(), open)).toBe(true)
    expect(fake.instances).toHaveLength(1)
    const off = make()
    off.bot = botOf({ [key]: false })
    expect(notifySession(kind, off, open)).toBe(false)
    expect(fake.instances).toHaveLength(1)
  })

  it('um interruptor desligado não cala os outros tipos', () => {
    const fake = installFakeNotification('granted')
    expect(notifySession('finished', idle({ unread: true, bot: botOf({ needsPermission: false, couldNotFinish: false }) }), open)).toBe(true)
    expect(notifySession('permission', asking({ bot: botOf({ taskComplete: false, couldNotFinish: false }) }), open)).toBe(true)
    expect(fake.instances).toHaveLength(2)
  })

  it('"Silenciar" cala todos os tipos, e o som também', () => {
    const fake = installFakeNotification('granted')
    notificationPrefs.value = { ...DEFAULT_NOTIFICATION_PREFS, finished: true, sound: true }
    vi.stubGlobal('AudioContext', FakeAudioContext)
    const muted = botOf({ muted: true })
    expect(notifySession('permission', asking({ bot: muted }), open)).toBe(false)
    expect(notifySession('question', asking({ pending_kind: 'question', pending_permission: null, bot: muted }), open)).toBe(false)
    expect(notifySession('finished', idle({ unread: true, bot: muted }), open)).toBe(false)
    expect(fake.instances).toHaveLength(0)
    expect(FakeAudioContext.created).toHaveLength(0)
  })

  it('um bot pausado não avisa', () => {
    const fake = installFakeNotification('granted')
    expect(notifySession('permission', asking({ bot: botOf({}, { paused: true }) }), open)).toBe(false)
    expect(fake.instances).toHaveLength(0)
  })

  it('o que a loja de bots leu depois vale mais que o que a sessão trouxe', () => {
    const fake = installFakeNotification('granted')
    const store = useBotsStore()
    store.bots = [makeBot({ id: 'b1', notifications: { ...allOn, muted: true } })]
    // A sessão ainda diz "não silenciado": o `bots.changed` não reemite as sessões.
    expect(notifySession('permission', asking({ bot: botOf() }), open)).toBe(false)
    store.bots = [makeBot({ id: 'b1', notifications: { ...allOn, muted: false } })]
    expect(notifySession('permission', asking({ bot: botOf({ muted: true }) }), open)).toBe(true)
    expect(fake.instances).toHaveLength(1)
  })

  it('uma sessão de bot sem os interruptores avisa como antes', () => {
    installFakeNotification('granted')
    expect(notifySession('permission', asking({ bot: { id: 'zz', name: 'Z', mascot: 'A1', color: '#fff', home: true } }), open)).toBe(true)
  })

  it('bindNotifications: um bot silenciado não avisa; ao desligar o silêncio, avisa', async () => {
    const fake = installFakeNotification('granted')
    const bots = useBotsStore()
    bots.bots = [makeBot({ id: 'b1', notifications: { ...allOn, muted: true } })]
    const sessions = useSessionsStore()
    sessions.upsert(running({ session_id: 'bs1', project_id: 90, bot: botOf() }))
    sessions.loaded = true
    const stop = bindNotifications(sessions, open)
    await nextTick()
    sessions.upsert(asking({ session_id: 'bs1', project_id: 90, bot: botOf() }))
    await nextTick()
    expect(fake.instances).toHaveLength(0)
    bots.bots = [makeBot({ id: 'b1', notifications: allOn })]
    sessions.upsert(running({ session_id: 'bs1', project_id: 90, bot: botOf() }))
    await nextTick()
    sessions.upsert(asking({ session_id: 'bs1', project_id: 90, bot: botOf() }))
    await nextTick()
    expect(fake.instances).toHaveLength(1)
    stop()
  })

  it('com os bots desligados, nenhum bot avisa', async () => {
    const fake = installFakeNotification('granted')
    const bots = useBotsStore()
    bots.settings = { ...bots.settings, enabled: false }
    const sessions = useSessionsStore()
    sessions.upsert(running({ session_id: 'bs1', project_id: 90, bot: botOf() }))
    sessions.loaded = true
    const stop = bindNotifications(sessions, open)
    await nextTick()
    sessions.upsert(asking({ session_id: 'bs1', project_id: 90, bot: botOf() }))
    await nextTick()
    expect(fake.instances).toHaveLength(0)
    stop()
  })

  describe('worker que age por um bot (acting_for_bot)', () => {
    const acting = (notifications: Partial<typeof allOn> = {}) => ({
      id: 'b1', name: 'Ana', mascot: 'A1', color: '#b3dbf4', notifications: { ...allOn, ...notifications },
    })
    const worker = (extra = {}) => asking({ orchestration_role: 'worker', ...extra })

    it('a permissão do worker avisa com "Needs permission" ligado e cala com ele desligado', () => {
      const fake = installFakeNotification('granted')
      expect(notifySession('permission', worker({ acting_for_bot: acting() }), open)).toBe(true)
      expect(notifySession('permission', worker({ acting_for_bot: acting({ needsPermission: false }) }), open)).toBe(false)
      expect(fake.instances).toHaveLength(1)
    })

    it('"Silenciar" cala o worker, e o som também', () => {
      const fake = installFakeNotification('granted')
      notificationPrefs.value = { ...DEFAULT_NOTIFICATION_PREFS, sound: true }
      vi.stubGlobal('AudioContext', FakeAudioContext)
      expect(notifySession('permission', worker({ acting_for_bot: acting({ muted: true }) }), open)).toBe(false)
      expect(fake.instances).toHaveLength(0)
      expect(FakeAudioContext.created).toHaveLength(0)
    })

    it('o erro do worker segue "Couldn’t finish"', () => {
      installFakeNotification('granted')
      const failed = (extra = {}) => makeSession({ state: 'error', display_state: 'waiting', error: 'x', orchestration_role: 'worker', ...extra })
      expect(notifySession('finished', failed({ acting_for_bot: acting({ couldNotFinish: false }) }), open)).toBe(false)
      expect(notifySession('finished', failed({ acting_for_bot: acting() }), open)).toBe(true)
    })

    it('a loja de bots lida depois vale mais, e um bot pausado cala o worker', () => {
      installFakeNotification('granted')
      const store = useBotsStore()
      store.bots = [makeBot({ id: 'b1', notifications: { ...allOn, muted: true } })]
      expect(notifySession('permission', worker({ acting_for_bot: acting() }), open)).toBe(false)
      store.bots = [makeBot({ id: 'b1', paused: true })]
      expect(notifySession('permission', worker({ acting_for_bot: acting() }), open)).toBe(false)
    })

    it('vale também com "Ativar bots" desligado', async () => {
      const fake = installFakeNotification('granted')
      const bots = useBotsStore()
      bots.settings = { ...bots.settings, enabled: false }
      const sessions = useSessionsStore()
      sessions.setForProject(1, [running({ session_id: 'w1', orchestration_role: 'worker', acting_for_bot: acting({ muted: true }) })])
      sessions.loaded = true
      const stop = bindNotifications(sessions, open)
      await nextTick()
      sessions.setForProject(1, [worker({ session_id: 'w1', acting_for_bot: acting({ muted: true }) })])
      await nextTick()
      expect(fake.instances).toHaveLength(0)
      sessions.setForProject(1, [running({ session_id: 'w1', orchestration_role: 'worker', acting_for_bot: acting() })])
      await nextTick()
      sessions.setForProject(1, [worker({ session_id: 'w1', acting_for_bot: acting() })])
      await nextTick()
      expect(fake.instances).toHaveLength(1)
      stop()
    })

    it('um worker de ninguém avisa como antes', () => {
      installFakeNotification('granted')
      expect(notifySession('permission', worker({ acting_for_bot: null }), open)).toBe(true)
    })
  })
})

describe('aviso de pergunta de um item (bots.item_asked)', () => {
  const open = vi.fn()
  const asked = (extra = {}) => ({ botId: 'b1', uid: 'it7', number: 7, title: 'Publicar a versão', question: 'Posso publicar agora?', eventId: 'e9', ...extra })

  beforeEach(() => {
    setActivePinia(createPinia())
    open.mockReset()
    useBotsStore().bots = [makeBot({ id: 'b1', name: 'Ana' })]
  })

  it('mostra "{bot} perguntou a você" com "#N título, pergunta"', () => {
    const fake = installFakeNotification('granted')
    expect(notifyItemAsked(asked(), open)).toBe(true)
    expect(fake.instances).toHaveLength(1)
    expect(fake.instances[0]!.title).toBe('Ana perguntou a você')
    expect(fake.instances[0]!.options.body).toBe('#7 Publicar a versão, Posso publicar agora?')
    expect(fake.instances[0]!.options.tag).toBe('bot-item:it7')
  })

  it('sem pergunta o corpo é só "#N título"', () => {
    const fake = installFakeNotification('granted')
    notifyItemAsked(asked({ question: '' }), open)
    expect(fake.instances[0]!.options.body).toBe('#7 Publicar a versão')
  })

  it('clicar foca a janela, fecha o aviso e abre o item do bot', () => {
    const fake = installFakeNotification('granted')
    const focus = vi.spyOn(window, 'focus').mockImplementation(() => {})
    notifyItemAsked(asked(), open)
    fake.instances[0]!.click()
    expect(focus).toHaveBeenCalled()
    expect(fake.instances[0]!.closed).toBe(true)
    expect(open).toHaveBeenCalledWith('b1', 'it7')
    focus.mockRestore()
  })

  it('segue a preferência de "Precisa de permissão": desligada, não avisa', () => {
    const fake = installFakeNotification('granted')
    setNotificationPref('permission', false)
    expect(notifyItemAsked(asked(), open)).toBe(false)
    setNotificationPref('permission', true)
    expect(notifyItemAsked(asked(), open)).toBe(true)
    // As outras categorias não mudam nada.
    setNotificationPref('question', false)
    expect(notifyItemAsked(asked(), open)).toBe(true)
    expect(fake.instances).toHaveLength(2)
  })

  it('não mostra sem permissão do navegador, nem com a aba visível e "só fora de foco"', () => {
    for (const permission of ['default', 'denied'] as const) {
      const fake = installFakeNotification(permission)
      expect(notifyItemAsked(asked(), open)).toBe(false)
      expect(fake.instances).toHaveLength(0)
    }
    const fake = installFakeNotification('granted')
    setHidden(false)
    expect(notifyItemAsked(asked(), open)).toBe(false)
    setNotificationPref('onlyWhenHidden', false)
    expect(notifyItemAsked(asked(), open)).toBe(true)
    expect(fake.instances).toHaveLength(1)
  })

  it('toca o som das perguntas, se ligado', () => {
    installFakeNotification('granted')
    vi.stubGlobal('AudioContext', FakeAudioContext)
    notifyItemAsked(asked(), open)
    expect(FakeAudioContext.created).toHaveLength(0)
    setNotificationPref('sound', true)
    notifyItemAsked(asked(), open)
    expect(FakeAudioContext.created).toHaveLength(1)
  })

  it('com os bots desligados não avisa', () => {
    const fake = installFakeNotification('granted')
    const bots = useBotsStore()
    bots.settings = { ...bots.settings, enabled: false }
    expect(notifyItemAsked(asked(), open)).toBe(false)
    expect(fake.instances).toHaveLength(0)
  })

  it('não filtra por pausa nem por silêncio: o backend já decidiu', () => {
    const fake = installFakeNotification('granted')
    useBotsStore().bots = [makeBot({ id: 'b1', name: 'Ana', paused: true, notifications: { needsPermission: false, taskComplete: true, couldNotFinish: true, muted: true } })]
    expect(notifyItemAsked(asked(), open)).toBe(true)
    expect(fake.instances).toHaveLength(1)
  })

  it('um evento sem o que mostrar não avisa', () => {
    const fake = installFakeNotification('granted')
    expect(notifyItemAsked(null, open)).toBe(false)
    expect(notifyItemAsked({ botId: 'b1' }, open)).toBe(false)
    expect(notifyItemAsked(asked({ number: 'x' }), open)).toBe(false)
    expect(fake.instances).toHaveLength(0)
  })

  describe('um bot que ainda não está na lista', () => {
    const botsList = (names: Record<string, string>) => vi.fn(async (url: string) =>
      url === '/api/bots' ? jsonResponse(Object.entries(names).map(([id, name]) => makeBot({ id, name })))
        : url === '/api/bots/settings' ? jsonResponse({ enabled: true, confirm_new_home: true })
        : jsonResponse([]),
    )

    it('relê os bots e mostra o aviso, com o nome, em seguida', async () => {
      vi.useFakeTimers()
      const fake = installFakeNotification('granted')
      const fetchMock = botsList({ b1: 'Ana', novo: 'Duda' })
      vi.stubGlobal('fetch', fetchMock)
      expect(notifyItemAsked(asked({ botId: 'novo' }), open)).toBe(false)
      expect(fake.instances).toHaveLength(0)
      await vi.advanceTimersByTimeAsync(400)
      await flushPromises()
      expect(fake.instances.map((n) => [n.title, n.options.body])).toEqual([['Duda perguntou a você', '#7 Publicar a versão, Posso publicar agora?']])
      vi.useRealTimers()
    })

    it('o clique desse aviso abre o item', async () => {
      vi.useFakeTimers()
      const fake = installFakeNotification('granted')
      vi.stubGlobal('fetch', botsList({ novo: 'Duda' }))
      vi.spyOn(window, 'focus').mockImplementation(() => {})
      notifyItemAsked(asked({ botId: 'novo' }), open)
      await vi.advanceTimersByTimeAsync(400)
      await flushPromises()
      fake.instances[0]!.click()
      expect(open).toHaveBeenCalledWith('novo', 'it7')
      vi.useRealTimers()
    })

    it('se o bot continua fora da lista (foi apagado), não avisa nem insiste', async () => {
      vi.useFakeTimers()
      const fake = installFakeNotification('granted')
      const fetchMock = botsList({ b1: 'Ana' })
      vi.stubGlobal('fetch', fetchMock)
      notifyItemAsked(asked({ botId: 'fantasma' }), open)
      await vi.advanceTimersByTimeAsync(2000)
      await flushPromises()
      expect(fake.instances).toHaveLength(0)
      expect(fetchMock.mock.calls.filter(([url]) => url === '/api/bots')).toHaveLength(1)
      vi.useRealTimers()
    })

    it('uma leitura que falha não derruba nada', async () => {
      vi.useFakeTimers()
      const fake = installFakeNotification('granted')
      vi.stubGlobal('fetch', vi.fn(async () => { throw new Error('offline') }))
      notifyItemAsked(asked({ botId: 'novo' }), open)
      await vi.advanceTimersByTimeAsync(400)
      await flushPromises()
      expect(fake.instances).toHaveLength(0)
      vi.useRealTimers()
    })

    it('com os bots desligados não relê a lista', () => {
      const fetchMock = vi.fn()
      vi.stubGlobal('fetch', fetchMock)
      const bots = useBotsStore()
      bots.settings = { ...bots.settings, enabled: false }
      expect(notifyItemAsked(asked({ botId: 'novo' }), open)).toBe(false)
      expect(fetchMock).not.toHaveBeenCalled()
    })
  })

  it('um Notification que lança não derruba o app', () => {
    vi.stubGlobal('Notification', Object.assign(function Broken() { throw new Error('x') }, { permission: 'granted' }))
    expect(notifyItemAsked(asked(), open)).toBe(false)
  })
})
