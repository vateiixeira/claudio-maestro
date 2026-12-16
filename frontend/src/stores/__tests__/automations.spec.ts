import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { jsonResponse, makeAutomation, makeAutomationRun, routeFetch } from '../../test/factories'
import { RUN_QUEUED } from '../../automations/texts'
import { useAutomationsStore } from '../automations'
import { useNoticeStore } from '../notice'

const one = makeAutomation({ id: 'a1', name: 'Resumo', bot: { botId: 'b1', runsIn: 'new', resultsTo: 'chat' } })
const two = makeAutomation({ id: 'a2', name: 'Faxina', bot: { botId: 'b2', runsIn: 'new', resultsTo: 'chat' } })
const project = makeAutomation({ id: 'a3', name: 'Do projeto', bot: null, projectId: 1 })

let reads: number
let listBody: { automations: unknown[]; firedWaits: string[] }
let handlers: Record<string, (init?: RequestInit) => Response | Promise<Response>>

function stub(extra: typeof handlers = {}) {
  handlers = {
    'GET /api/automations': () => { reads++; return jsonResponse(listBody) },
    ...extra,
  }
  vi.stubGlobal('fetch', routeFetch(handlers))
}

beforeEach(() => {
  setActivePinia(createPinia())
  vi.useFakeTimers()
  reads = 0
  listBody = { automations: [one, two, project], firedWaits: ['a2'] }
  stub()
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('useAutomationsStore', () => {
  it('load lê a lista, as esperas já disparadas e sobe a versão', async () => {
    const store = useAutomationsStore()
    expect(store.loaded).toBe(false)
    expect(store.version).toBe(0)
    await store.load()
    expect(store.automations.map((a) => a.id)).toEqual(['a1', 'a2', 'a3'])
    expect(store.firedWaits).toEqual(['a2'])
    expect(store.loaded).toBe(true)
    expect(store.version).toBe(1)
    await store.load()
    expect(store.version).toBe(2)
  })

  it('byId e forBot', async () => {
    const store = useAutomationsStore()
    await store.load()
    expect(store.byId('a2')?.name).toBe('Faxina')
    expect(store.byId('x')).toBeUndefined()
    expect(store.forBot('b1').map((a) => a.id)).toEqual(['a1'])
    expect(store.forBot('b9')).toEqual([])
  })

  it('uma leitura que falha deixa a lista como estava e marca a falha, sem lançar', async () => {
    const store = useAutomationsStore()
    await store.load()
    stub({ 'GET /api/automations': () => jsonResponse({ detail: 'quebrou' }, 500) })
    await store.load()
    expect(store.automations).toHaveLength(3)
    expect(store.failed).toBe(true)
    expect(store.version).toBe(1)
    stub()
    await store.load()
    expect(store.failed).toBe(false)
  })

  it('três reload em 100 ms fazem uma leitura só', async () => {
    const store = useAutomationsStore()
    const first = store.reload()
    await vi.advanceTimersByTimeAsync(50)
    const second = store.reload()
    await vi.advanceTimersByTimeAsync(50)
    const third = store.reload()
    expect(reads).toBe(0)
    await vi.advanceTimersByTimeAsync(300)
    await Promise.all([first, second, third])
    expect(reads).toBe(1)
    expect(store.loaded).toBe(true)
    // A new burst is another reading.
    void store.reload()
    await vi.advanceTimersByTimeAsync(300)
    expect(reads).toBe(2)
  })

  it('uma resposta velha que chega depois da nova não a sobrescreve', async () => {
    const resolvers: Array<(response: Response) => void> = []
    stub({
      'GET /api/automations': () => {
        reads++
        return new Promise<Response>((resolve) => { resolvers.push(resolve) })
      },
    })
    const store = useAutomationsStore()
    const old = store.load()
    void store.reload()
    await vi.advanceTimersByTimeAsync(300)
    expect(resolvers).toHaveLength(2)
    resolvers[1]!(jsonResponse({ automations: [two], firedWaits: [] }))
    await flushPromises()
    expect(store.automations.map((a) => a.id)).toEqual(['a2'])
    const versionAfterNew = store.version
    resolvers[0]!(jsonResponse({ automations: [one, two, project], firedWaits: ['a2'] }))
    await old
    expect(store.automations.map((a) => a.id)).toEqual(['a2'])
    expect(store.firedWaits).toEqual([])
    expect(store.version).toBe(versionAfterNew)
  })

  describe('uma leitura em voo e uma mudança feita aqui', () => {
    /** The next readings wait for the test to answer them, one by one. */
    function slowReads() {
      const answers: Array<(response: Response) => void> = []
      return {
        answers,
        handlers: {
          'GET /api/automations': () => new Promise<Response>((resolve) => { answers.push(resolve) }),
        } as typeof handlers,
      }
    }

    it('setEnabled que termina antes da leitura velha: a leitura velha não o desfaz', async () => {
      const store = useAutomationsStore()
      await store.load()
      const slow = slowReads()
      stub({ ...slow.handlers, 'PATCH /api/automations/a1': () => jsonResponse({ automation: { ...one, enabled: false } }) })
      const old = store.load()
      expect(await store.setEnabled('a1', false)).toBe(true)
      slow.answers[0]!(jsonResponse({ automations: [one, two, project], firedWaits: [] }))
      await old
      expect(store.byId('a1')?.enabled).toBe(false)
    })

    it('remove que termina antes da leitura velha: a automação não volta', async () => {
      const store = useAutomationsStore()
      await store.load()
      const slow = slowReads()
      stub({ ...slow.handlers, 'DELETE /api/automations/a1': () => jsonResponse({ removed: true, id: 'a1' }) })
      const old = store.load()
      expect(await store.remove('a1')).toBe(true)
      slow.answers[0]!(jsonResponse({ automations: [one, two, project], firedWaits: [] }))
      await old
      expect(store.byId('a1')).toBeUndefined()
    })

    it('upsert: uma leitura que já estava em voo não desfaz o que foi inserido, e é refeita', async () => {
      const store = useAutomationsStore()
      await store.load()
      const slow = slowReads()
      stub(slow.handlers)
      const old = store.load()
      store.upsert(makeAutomation({ id: 'a9', name: 'Nova' }))
      slow.answers[0]!(jsonResponse({ automations: [one, two, project], firedWaits: [] }))
      await old
      expect(store.byId('a9')).toBeDefined()
      await vi.advanceTimersByTimeAsync(300)
      expect(slow.answers).toHaveLength(2)
    })

    it('a leitura descartada é refeita: o que o servidor diz agora chega', async () => {
      const store = useAutomationsStore()
      await store.load()
      const slow = slowReads()
      stub({ ...slow.handlers, 'PATCH /api/automations/a1': () => jsonResponse({ automation: { ...one, enabled: false } }) })
      const old = store.load()
      await store.setEnabled('a1', false)
      slow.answers[0]!(jsonResponse({ automations: [one], firedWaits: [] }))
      await old
      await vi.advanceTimersByTimeAsync(300)
      expect(slow.answers).toHaveLength(2)
      slow.answers[1]!(jsonResponse({ automations: [{ ...one, enabled: false }, two], firedWaits: [] }))
      await flushPromises()
      expect(store.automations.map((a) => a.id)).toEqual(['a1', 'a2'])
      expect(store.byId('a1')?.enabled).toBe(false)
    })

    it('sem leitura em voo, uma mudança não manda ler de novo', async () => {
      stub({ 'PATCH /api/automations/a1': () => jsonResponse({ automation: { ...one, enabled: false } }) })
      const store = useAutomationsStore()
      await store.load()
      reads = 0
      await store.setEnabled('a1', false)
      await vi.advanceTimersByTimeAsync(600)
      expect(reads).toBe(0)
    })
  })

  it('a leitura mais nova que falha depois de uma velha descartada mantém a lista e marca a falha', async () => {
    const store = useAutomationsStore()
    await store.load()
    const answers: Array<(response: Response) => void> = []
    let calls = 0
    stub({
      'GET /api/automations': () => {
        calls++
        // The first one waits; the second fails at once.
        if (calls === 1) return new Promise<Response>((resolve) => { answers.push(resolve) })
        return jsonResponse({ detail: 'quebrou' }, 500)
      },
    })
    const old = store.load()
    void store.reload()
    await vi.advanceTimersByTimeAsync(300)
    expect(store.failed).toBe(true)
    answers[0]!(jsonResponse({ automations: [two], firedWaits: [] }))
    await old
    expect(store.automations.map((a) => a.id)).toEqual(['a1', 'a2', 'a3'])
    expect(store.failed).toBe(true)
    expect(store.version).toBe(1)
  })

  describe('setEnabled', () => {
    it('liga ou pausa e põe no lugar a automação que o backend devolveu, mantendo o último run', async () => {
      const lastRun = makeAutomationRun({ automationId: 'a1' })
      listBody = { automations: [{ ...one, lastRun }, two], firedWaits: [] }
      let sent: unknown
      stub({
        'GET /api/automations': () => jsonResponse(listBody),
        'PATCH /api/automations/a1': (init) => { sent = JSON.parse(String(init?.body)); return jsonResponse({ automation: { ...one, enabled: false } }) },
      })
      const store = useAutomationsStore()
      await store.load()
      expect(await store.setEnabled('a1', false)).toBe(true)
      expect(sent).toEqual({ enabled: false })
      expect(store.byId('a1')?.enabled).toBe(false)
      expect(store.byId('a1')?.lastRun).toEqual(lastRun)
    })

    it('um erro mostra o aviso, devolve false e não muda a lista', async () => {
      stub({
        'PATCH /api/automations/a1': () => jsonResponse({ detail: { code: 'automation_invalid', message: 'Não deu para pausar.' } }, 400),
      })
      const store = useAutomationsStore()
      await store.load()
      expect(await store.setEnabled('a1', false)).toBe(false)
      expect(useNoticeStore().message).toBe('Não deu para pausar.')
      expect(store.byId('a1')?.enabled).toBe(true)
    })
  })

  describe('upsert', () => {
    it('insere a automação nova na lista', async () => {
      const store = useAutomationsStore()
      await store.load()
      const fresh = makeAutomation({ id: 'a9', name: 'Nova' })
      store.upsert(fresh)
      expect(store.byId('a9')?.name).toBe('Nova')
      expect(store.automations).toHaveLength(4)
    })

    it('troca a que já existe, mantendo o último run da lista', async () => {
      const run = makeAutomationRun({ id: 'r1', automationId: 'a1' })
      listBody = { automations: [{ ...one, lastRun: run }, two], firedWaits: [] }
      const store = useAutomationsStore()
      await store.load()
      store.upsert({ ...one, name: 'Renomeada' })
      expect(store.automations).toHaveLength(2)
      expect(store.byId('a1')?.name).toBe('Renomeada')
      expect(store.byId('a1')?.lastRun?.id).toBe('r1')
    })

    it('sem leitura em voo não manda ler de novo', async () => {
      const store = useAutomationsStore()
      await store.load()
      reads = 0
      store.upsert(makeAutomation({ id: 'a9' }))
      await vi.advanceTimersByTimeAsync(500)
      expect(reads).toBe(0)
    })
  })

  describe('runNow', () => {
    it('pede o run e avisa que ele entrou na fila', async () => {
      stub({ 'POST /api/automations/a1/run': () => jsonResponse({ run: makeAutomationRun({ status: 'pending', trigger: 'manual' }) }) })
      const store = useAutomationsStore()
      expect(await store.runNow('a1')).toBe(true)
      expect(useNoticeStore().message).toBe(RUN_QUEUED)
    })

    it('um erro mostra o aviso do backend e devolve false', async () => {
      stub({ 'POST /api/automations/a1/run': () => jsonResponse({ detail: { code: 'bot_paused', message: 'O bot está pausado.' } }, 400) })
      const store = useAutomationsStore()
      expect(await store.runNow('a1')).toBe(false)
      expect(useNoticeStore().message).toBe('O bot está pausado.')
    })
  })

  describe('remove', () => {
    it('apaga e tira a automação da lista', async () => {
      stub({ 'DELETE /api/automations/a1': () => jsonResponse({ removed: true, id: 'a1' }) })
      const store = useAutomationsStore()
      await store.load()
      expect(await store.remove('a1')).toBe(true)
      expect(store.byId('a1')).toBeUndefined()
      expect(store.automations).toHaveLength(2)
    })

    it('uma automação que já não existe sai da lista sem aviso', async () => {
      stub({ 'DELETE /api/automations/a1': () => jsonResponse({ detail: { code: 'automation_not_found', message: 'Não achei.' } }, 404) })
      const store = useAutomationsStore()
      await store.load()
      expect(await store.remove('a1')).toBe(true)
      expect(store.byId('a1')).toBeUndefined()
      expect(useNoticeStore().message).toBeNull()
    })

    it('um erro mostra o aviso com o nome e devolve false', async () => {
      stub({ 'DELETE /api/automations/a1': () => jsonResponse({ detail: { code: 'automation_busy', message: 'Tem um run em andamento.' } }, 400) })
      const store = useAutomationsStore()
      await store.load()
      expect(await store.remove('a1')).toBe(false)
      expect(useNoticeStore().message).toBe('Não deu para apagar Resumo: Tem um run em andamento.')
      expect(store.byId('a1')).toBeDefined()
    })
  })
})
