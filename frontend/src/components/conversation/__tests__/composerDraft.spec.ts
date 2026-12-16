import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import MessageComposer from '../MessageComposer.vue'
import { jsonResponse, routeFetch } from '../../../test/factories'
import { setPendingDraft, takePendingDraft } from '../../../conversation/pendingDrafts'
import { loadDraftText, pushDraft, resetComposerDrafts } from '../../../conversation/composerDrafts'
import { resetFileReads, settleReads, trackFileReads } from '../../../test/fileReader'

enableAutoUnmount(afterEach)
beforeEach(() => {
  setActivePinia(createPinia())
  resetComposerDrafts()
  takePendingDraft('s-1')
  trackFileReads()
})
afterEach(() => {
  vi.unstubAllGlobals()
  resetFileReads()
})

function setup(sessionId = 's1', status = 202) {
  const fetchMock = routeFetch({
    [`POST /api/sessions/${sessionId}/messages`]: () => jsonResponse({}, status),
  })
  vi.stubGlobal('fetch', fetchMock)
  const w = mount(MessageComposer, { props: { sessionId, state: 'idle' } })
  return { w, ta: w.find('textarea'), value: () => (w.find('textarea').element as HTMLTextAreaElement).value }
}

function png(name = 'tela.png') {
  return new File([new Uint8Array(3).fill(65)], name, { type: 'image/png' })
}
async function paste(ta: ReturnType<typeof setup>['ta'], files: File[]) {
  await ta.trigger('paste', { clipboardData: { files, items: files.map((f) => ({ kind: 'file', type: f.type, getAsFile: () => f })) } })
  await settleReads()
}

describe('rascunho por sessão', () => {
  it('fills an empty composer when a pending draft arrives after mount', async () => {
    const a = setup('s-1')
    setPendingDraft('s-1', { text: 'oi', error: 'falhou', images: [] })
    await flushPromises()
    expect(a.value()).toBe('oi')
    expect(a.w.find('[role="alert"]').text()).toBe('falhou')
    expect(takePendingDraft('s-1')).toBeNull()
  })

  it('keeps typed text when a pending draft arrives after mount', async () => {
    const a = setup('s-1')
    await a.ta.setValue('outra coisa')
    setPendingDraft('s-1', { text: 'oi', error: 'falhou' })
    await flushPromises()
    expect(a.value()).toBe('outra coisa')
    expect(a.w.find('[role="alert"]').text()).toBe('falhou')
  })

  it('restores pending images into an empty composer after mount', async () => {
    const a = setup('s-1')
    setPendingDraft('s-1', { text: 'oi', error: 'falhou', images: [
      { id: 100, name: 'primeira.png', size: 3, mediaType: 'image/png', url: 'data:image/png;base64,QUFB' },
    ] })
    await flushPromises()
    expect(a.value()).toBe('oi')
    expect(a.w.find('[data-test="attachment-draft"]').text()).toContain('primeira.png')
  })

  it('keeps attached images when a pending draft arrives after mount', async () => {
    const a = setup('s-1')
    await paste(a.ta, [png('nova.png')])
    setPendingDraft('s-1', { text: 'oi', error: 'falhou', images: [] })
    await flushPromises()
    expect(a.value()).toBe('')
    expect(a.w.find('[data-test="attachment-draft"]').text()).toContain('nova.png')
    expect(a.w.find('[role="alert"]').text()).toBe('falhou')
  })

  it('stops listening after unmount', () => {
    const a = setup('s-1')
    a.w.unmount()
    const draft = { text: 'oi', error: 'falhou', images: [] }
    setPendingDraft('s-1', draft)
    expect(takePendingDraft('s-1')).toEqual(draft)
  })

  it('o texto volta ao montar outro campo da mesma sessão', async () => {
    const a = setup()
    await a.ta.setValue('metade da frase')
    a.w.unmount()
    const b = setup()
    expect(b.value()).toBe('metade da frase')
  })

  it('persiste no localStorage (sobrevive a recarregar a página)', async () => {
    const a = setup()
    await a.ta.setValue('guardado')
    expect(localStorage.getItem('maestro:composer-draft:s1')).toBe('guardado')
  })

  it('sessões diferentes não se misturam', async () => {
    const a = setup('s1')
    await a.ta.setValue('da um')
    a.w.unmount()
    const b = setup('s2')
    expect(b.value()).toBe('')
    await b.ta.setValue('da dois')
    b.w.unmount()
    expect(setup('s1').value()).toBe('da um')
    expect(setup('s2').value()).toBe('da dois')
  })

  it('apagar o texto remove o rascunho', async () => {
    const a = setup()
    await a.ta.setValue('x')
    await a.ta.setValue('')
    expect(localStorage.getItem('maestro:composer-draft:s1')).toBeNull()
  })

  it('envio bem-sucedido limpa o rascunho', async () => {
    const a = setup()
    await a.ta.setValue('olá')
    await a.ta.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(localStorage.getItem('maestro:composer-draft:s1')).toBeNull()
    a.w.unmount()
    expect(setup().value()).toBe('')
  })

  it('envio com erro mantém o rascunho', async () => {
    const a = setup('s1', 500)
    await a.ta.setValue('olá')
    await a.ta.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(a.value()).toBe('olá')
    a.w.unmount()
    expect(setup('s1', 500).value()).toBe('olá')
  })

  it('o que foi digitado durante o envio fica salvo', async () => {
    let release!: () => void
    const gate = new Promise<void>((r) => (release = r))
    vi.stubGlobal(
      'fetch',
      routeFetch({ 'POST /api/sessions/s1/messages': async () => (await gate, jsonResponse({}, 202)) }),
    )
    const w = mount(MessageComposer, { props: { sessionId: 's1', state: 'idle' } })
    const ta = w.find('textarea')
    await ta.setValue('primeira')
    await ta.trigger('keydown', { key: 'Enter' })
    await ta.setValue('primeira e mais')
    release()
    await flushPromises()
    expect((ta.element as HTMLTextAreaElement).value).toBe('primeira e mais')
    expect(localStorage.getItem('maestro:composer-draft:s1')).toBe('primeira e mais')
  })

  it('preserva o rascunho salvo quando o primeiro prompt falha', async () => {
    localStorage.setItem('maestro:composer-draft:s1', 'antigo')
    setPendingDraft('s1', { text: 'prompt que falhou', error: 'falhou' })
    const a = setup()
    expect(a.value()).toBe('antigo')
    expect(a.w.find('[role="alert"]').text()).toBe('falhou')
    await flushPromises()
    expect(localStorage.getItem('maestro:composer-draft:s1')).toBe('antigo')
  })

  it('as imagens anexadas sobrevivem a remontar, mas não vão para o localStorage', async () => {
    const a = setup()
    await paste(a.ta, [png('a.png')])
    expect(a.w.findAll('[data-test="attachment-draft"]')).toHaveLength(1)
    expect(localStorage.length).toBe(0)
    a.w.unmount()
    const b = setup()
    const chips = b.w.findAll('[data-test="attachment-draft"]')
    expect(chips).toHaveLength(1)
    expect(chips[0]!.text()).toContain('a.png')
    expect(setup('s2').w.find('[data-test="attachment-draft"]').exists()).toBe(false)
  })

  it('remover a imagem também a tira do rascunho', async () => {
    const a = setup()
    await paste(a.ta, [png('a.png')])
    await a.w.find('button[aria-label="Remover imagem a.png"]').trigger('click')
    a.w.unmount()
    expect(setup().w.find('[data-test="attachment-draft"]').exists()).toBe(false)
  })

  it('enviar as imagens as tira do rascunho', async () => {
    const a = setup()
    await paste(a.ta, [png('a.png')])
    await a.ta.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    a.w.unmount()
    expect(setup().w.find('[data-test="attachment-draft"]').exists()).toBe(false)
  })

  it('trocar de sessão com o envio pendente: ao responder, o rascunho (texto e imagens) some', async () => {
    let release!: () => void
    const gate = new Promise<void>((r) => (release = r))
    vi.stubGlobal(
      'fetch',
      routeFetch({ 'POST /api/sessions/s1/messages': async () => (await gate, jsonResponse({}, 202)) }),
    )
    const w = mount(MessageComposer, { props: { sessionId: 's1', state: 'idle' } })
    const ta = w.find('textarea')
    await ta.setValue('já enviada')
    await paste(ta, [png('a.png')])
    await ta.trigger('keydown', { key: 'Enter' })
    w.unmount()
    expect(localStorage.getItem('maestro:composer-draft:s1')).toBe('já enviada')
    release()
    await flushPromises()
    expect(localStorage.getItem('maestro:composer-draft:s1')).toBeNull()
    const again = setup()
    expect(again.value()).toBe('')
    expect(again.w.find('[data-test="attachment-draft"]').exists()).toBe(false)
  })

  it('envio com erro depois de desmontar mantém o rascunho', async () => {
    let release!: () => void
    const gate = new Promise<void>((r) => (release = r))
    vi.stubGlobal(
      'fetch',
      routeFetch({ 'POST /api/sessions/s1/messages': async () => (await gate, jsonResponse({}, 500)) }),
    )
    const w = mount(MessageComposer, { props: { sessionId: 's1', state: 'idle' } })
    await w.find('textarea').setValue('vai falhar')
    await w.find('textarea').trigger('keydown', { key: 'Enter' })
    w.unmount()
    release()
    await flushPromises()
    expect(localStorage.getItem('maestro:composer-draft:s1')).toBe('vai falhar')
  })
})

describe('rascunho vindo de fora (pushDraft)', () => {
  function mountAttached(sessionId: string) {
    vi.stubGlobal('fetch', routeFetch({}))
    return mount(MessageComposer, { props: { sessionId, state: 'idle' }, attachTo: document.body })
  }
  const field = (w: ReturnType<typeof mountAttached>) => w.get('textarea').element as HTMLTextAreaElement

  it('um composer montado troca o texto, ganha o foco e põe o cursor no fim', async () => {
    const w = mountAttached('s1')
    await w.get('textarea').setValue('algo que estava aqui')
    pushDraft('s1', 'Monte uma automação que ')
    await flushPromises()
    expect(field(w).value).toBe('Monte uma automação que ')
    expect(document.activeElement).toBe(field(w))
    expect(field(w).selectionStart).toBe('Monte uma automação que '.length)
    expect(field(w).selectionEnd).toBe('Monte uma automação que '.length)
    expect(loadDraftText('s1')).toBe('Monte uma automação que ')
  })

  it('o composer de outra sessão não muda', async () => {
    const w = mountAttached('s2')
    await w.get('textarea').setValue('meu texto')
    pushDraft('s1', 'de outro chat')
    await flushPromises()
    expect(field(w).value).toBe('meu texto')
    expect(document.activeElement).not.toBe(field(w))
    expect(loadDraftText('s1')).toBe('de outro chat')
    expect(loadDraftText('s2')).toBe('meu texto')
  })

  it('um composer montado depois lê o rascunho salvo', async () => {
    pushDraft('s1', 'Monte uma automação que ')
    const w = mountAttached('s1')
    await flushPromises()
    expect(field(w).value).toBe('Monte uma automação que ')
  })

  it('depois de desmontado o composer não escuta mais', async () => {
    const w = mountAttached('s1')
    w.unmount()
    expect(() => pushDraft('s1', 'x')).not.toThrow()
    expect(loadDraftText('s1')).toBe('x')
  })
})
