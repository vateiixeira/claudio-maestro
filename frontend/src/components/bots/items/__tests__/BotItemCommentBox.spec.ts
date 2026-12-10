import { afterEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import BotItemCommentBox from '../BotItemCommentBox.vue'
import type { CommentDraft, SendResult } from '../../../../bots/itemComments'
import { makeBotItem } from '../../../../test/factories'
import type { BotItem } from '../../../../types/api'

enableAutoUnmount(afterEach)

const MB = 1024 * 1024
const asking = (eventId = 'e5'): BotItem =>
  makeBotItem({ status: 'needs_you', question: { eventId, text: 'Posso apagar a pasta?\nDepois eu aviso', gist: 'Posso apagar a pasta?' } })

function png(name = 'a.png', bytes = 3) {
  return new File([new Uint8Array(bytes).fill(65)], name, { type: 'image/png' })
}
function sized(name: string, bytes: number) {
  const file = png(name)
  Object.defineProperty(file, 'size', { value: bytes })
  return file
}

function mountBox(props: { item?: BotItem; replying?: boolean; result?: SendResult; blocked?: string | null } = {}) {
  const send = vi.fn(async (_draft: CommentDraft): Promise<SendResult> => props.result ?? 'sent')
  const wrapper = mount(BotItemCommentBox, {
    props: { item: props.item ?? makeBotItem(), botName: 'Ana', replying: props.replying ?? false, blocked: props.blocked ?? null, send },
  })
  return { wrapper, send }
}

async function type(wrapper: ReturnType<typeof mountBox>['wrapper'], text: string) {
  await wrapper.get('textarea').setValue(text)
}
const enter = (wrapper: ReturnType<typeof mountBox>['wrapper'], init: KeyboardEventInit = {}) =>
  wrapper.get('textarea').trigger('keydown', { key: 'Enter', ...init })

// The images are read by a `FileReader`, which finishes outside the microtasks `flushPromises` waits for.
const settle = async () => {
  await new Promise((resolve) => setTimeout(resolve, 30))
  await flushPromises()
}

async function attach(wrapper: ReturnType<typeof mountBox>['wrapper'], files: File[]) {
  const input = wrapper.get('input[type="file"]')
  Object.defineProperty(input.element, 'files', { value: files, configurable: true })
  await input.trigger('change')
  await settle()
}

describe('caixa de comentário: o texto de ajuda', () => {
  it('sem pergunta, "Escreva um comentário…"', () => {
    expect(mountBox().wrapper.get('textarea').attributes('placeholder')).toBe('Escreva um comentário…')
  })

  it('com pergunta aberta, "Responda ou escolha uma opção"', () => {
    expect(mountBox({ item: asking() }).wrapper.get('textarea').attributes('placeholder')).toBe('Responda ou escolha uma opção')
  })

  it('depois de pedir para responder na caixa, "Responder a Ana…"', () => {
    expect(mountBox({ item: asking(), replying: true }).wrapper.get('textarea').attributes('placeholder')).toBe('Responder a Ana…')
  })

  it('a caixa tem o nome "Comentário"', () => {
    expect(mountBox().wrapper.get('textarea').attributes('aria-label')).toBe('Comentário')
  })
})

describe('caixa de comentário: a faixa "Respondendo a:"', () => {
  it('só aparece com pergunta, com o resumo dela', () => {
    expect(mountBox().wrapper.find('[data-test="replying-strip"]').exists()).toBe(false)
    const strip = mountBox({ item: asking() }).wrapper.get('[data-test="replying-strip"]')
    expect(strip.text()).toContain('Respondendo a:')
    expect(strip.text()).toContain('Posso apagar a pasta?')
    expect(strip.text()).not.toContain('Depois eu aviso')
  })

  it('"Ocultar" esconde a faixa e "Mostrar a pergunta" traz de volta', async () => {
    const { wrapper } = mountBox({ item: asking() })
    await wrapper.get('[data-test="replying-hide"]').trigger('click')
    expect(wrapper.find('[data-test="replying-strip"]').exists()).toBe(false)
    const show = wrapper.get('[data-test="replying-show"]')
    expect(show.text()).toBe('Mostrar a pergunta')
    expect(show.attributes('aria-label')).toBe('Respondendo a: Posso apagar a pasta?. Mostrar a pergunta')
    await show.trigger('click')
    expect(wrapper.find('[data-test="replying-strip"]').exists()).toBe(true)
  })
})

describe('caixa de comentário: enviar', () => {
  it('Enter envia o texto com um id de pedido novo', async () => {
    const { wrapper, send } = mountBox()
    await type(wrapper, 'Pode seguir')
    await enter(wrapper)
    await flushPromises()
    expect(send).toHaveBeenCalledTimes(1)
    const draft = send.mock.calls[0]![0]
    expect(draft).toMatchObject({ text: 'Pode seguir', images: [], answers: null, plain: false })
    expect(draft.requestId).toEqual(expect.any(String))
    expect(draft.requestId.length).toBeGreaterThan(8)
  })

  it('o botão "Comentar" também envia, e fica desligado sem nada para enviar', async () => {
    const { wrapper, send } = mountBox()
    expect(wrapper.get('[data-test="comment-submit"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-test="comment-submit"]').text()).toBe('Comentar')
    await type(wrapper, 'oi')
    await wrapper.get('[data-test="comment-submit"]').trigger('click')
    expect(send).toHaveBeenCalledTimes(1)
  })

  it('Shift+Enter quebra a linha e não envia', async () => {
    const { wrapper, send } = mountBox()
    await type(wrapper, 'oi')
    await enter(wrapper, { shiftKey: true })
    expect(send).not.toHaveBeenCalled()
  })

  it('Enter durante a composição de um IME não envia', async () => {
    const { wrapper, send } = mountBox()
    await type(wrapper, 'に')
    await enter(wrapper, { isComposing: true })
    await enter(wrapper, { keyCode: 229 })
    expect(send).not.toHaveBeenCalled()
  })

  it('Enter com a caixa vazia não envia', async () => {
    const { wrapper, send } = mountBox()
    await enter(wrapper)
    expect(send).not.toHaveBeenCalled()
  })

  it('cada envio leva um id de pedido diferente', async () => {
    const { wrapper, send } = mountBox()
    await type(wrapper, 'um')
    await enter(wrapper)
    await flushPromises()
    await type(wrapper, 'dois')
    await enter(wrapper)
    await flushPromises()
    expect(new Set(send.mock.calls.map((c) => c[0].requestId)).size).toBe(2)
  })

  it('não envia duas vezes enquanto um envio está em andamento', async () => {
    let release: (value: SendResult) => void = () => {}
    const send = vi.fn(() => new Promise<SendResult>((resolve) => { release = resolve }))
    const wrapper = mount(BotItemCommentBox, { props: { item: makeBotItem(), botName: 'Ana', replying: false, blocked: null, send } })
    await type(wrapper, 'oi')
    await enter(wrapper)
    await enter(wrapper)
    expect(send).toHaveBeenCalledTimes(1)
    release('sent')
    await flushPromises()
  })

  it('enviado ou na fila, a caixa esvazia; recusado, mantém o texto e as imagens', async () => {
    for (const [result, kept] of [['sent', false], ['queued', false], ['kept', true]] as const) {
      const { wrapper } = mountBox({ result })
      await attach(wrapper, [png('a.png')])
      await type(wrapper, 'meu texto')
      await enter(wrapper)
      await flushPromises()
      expect((wrapper.get('textarea').element as HTMLTextAreaElement).value).toBe(kept ? 'meu texto' : '')
      expect(wrapper.findAll('[data-test="comment-draft-image"]')).toHaveLength(kept ? 1 : 0)
    }
  })

  it('só imagens, sem texto, também se envia', async () => {
    const { wrapper, send } = mountBox()
    await attach(wrapper, [png('a.png')])
    await enter(wrapper)
    await flushPromises()
    expect(send.mock.calls[0]![0]).toMatchObject({ text: '', images: [expect.objectContaining({ name: 'a.png' })] })
  })

  it('com a ação bloqueada mostra a mensagem e não envia', async () => {
    const { wrapper, send } = mountBox({ blocked: 'Este bot está pausado.' })
    expect(wrapper.get('[data-test="comment-blocked"]').text()).toBe('Este bot está pausado.')
    await type(wrapper, 'oi')
    await enter(wrapper)
    expect(send).not.toHaveBeenCalled()
    expect(wrapper.get('[data-test="comment-submit"]').attributes('disabled')).toBeDefined()
  })
})

describe('caixa de comentário: responder a uma pergunta', () => {
  it('o comentário com pergunta aberta leva o evento da pergunta em answers', async () => {
    const { wrapper, send } = mountBox({ item: asking('e5') })
    await type(wrapper, 'Pode apagar')
    await enter(wrapper)
    await flushPromises()
    expect(send.mock.calls[0]![0]).toMatchObject({ answers: 'e5', plain: false })
  })

  it('com a faixa oculta é um comentário à parte (plain), sem answers', async () => {
    const { wrapper, send } = mountBox({ item: asking('e5') })
    await wrapper.get('[data-test="replying-hide"]').trigger('click')
    await type(wrapper, 'Uma observação')
    await enter(wrapper)
    await flushPromises()
    expect(send.mock.calls[0]![0]).toMatchObject({ answers: null, plain: true })
  })

  it('o evento da pergunta é o que a tela mostrava quando a pessoa começou a escrever', async () => {
    const { wrapper, send } = mountBox({ item: asking('e5') })
    await type(wrapper, 'Pode apagar')
    await wrapper.setProps({ item: asking('e9') })
    await enter(wrapper)
    await flushPromises()
    expect(send.mock.calls[0]![0].answers).toBe('e5')
  })

  it('depois de uma recusa o rascunho passa a responder à pergunta que a tela mostra agora', async () => {
    const { wrapper, send } = mountBox({ item: asking('e5'), result: 'kept' })
    await type(wrapper, 'Pode apagar')
    await enter(wrapper)
    await flushPromises()
    await wrapper.setProps({ item: asking('e9') })
    await enter(wrapper)
    await flushPromises()
    expect(send.mock.calls.map((c) => c[0].answers)).toEqual(['e5', 'e9'])
  })
})

describe('caixa de comentário: imagens (20, 50 MB cada, 64 MB juntas)', () => {
  it('anexa por escolher arquivo, por colar e por soltar', async () => {
    const { wrapper } = mountBox()
    await attach(wrapper, [png('a.png')])
    await wrapper.get('textarea').trigger('paste', { clipboardData: { files: [png('b.png')] } })
    await settle()
    await wrapper.get('[data-test="comment-box"]').trigger('drop', { dataTransfer: { files: [png('c.png')] } })
    await settle()
    expect(wrapper.findAll('[data-test="comment-draft-image"]').map((i) => i.text())).toEqual([
      expect.stringContaining('a.png'), expect.stringContaining('b.png'), expect.stringContaining('c.png'),
    ])
  })

  it('"Remover imagem" tira a miniatura', async () => {
    const { wrapper } = mountBox()
    await attach(wrapper, [png('a.png')])
    await wrapper.get('[data-test="comment-draft-image"] button').trigger('click')
    expect(wrapper.findAll('[data-test="comment-draft-image"]')).toHaveLength(0)
  })

  it('a 21ª imagem é recusada com a mensagem; o texto e as 20 que cabem ficam', async () => {
    const { wrapper } = mountBox()
    await type(wrapper, 'meu texto')
    await attach(wrapper, Array.from({ length: 21 }, (_, i) => png(`c${i}.png`)))
    expect(wrapper.findAll('[data-test="comment-draft-image"]')).toHaveLength(20)
    expect(wrapper.get('[data-test="comment-problem"]').text()).toBe('Até 20 imagens por comentário.')
    expect((wrapper.get('textarea').element as HTMLTextAreaElement).value).toBe('meu texto')
  })

  it('uma imagem de 51 MB é recusada; uma de 50 MB passa', async () => {
    const { wrapper } = mountBox()
    await attach(wrapper, [sized('enorme.png', 51 * MB), sized('limite.png', 50 * MB)])
    expect(wrapper.findAll('[data-test="comment-draft-image"]').map((i) => i.text())).toEqual([expect.stringContaining('limite.png')])
    expect(wrapper.get('[data-test="comment-problem"]').text()).toContain('enorme.png passa de 50 MB.')
  })

  it('mais de 64 MB juntas: recusa o que passa e mantém o que cabe', async () => {
    const { wrapper } = mountBox()
    await type(wrapper, 'texto')
    await attach(wrapper, [sized('a.png', 33 * MB), sized('b.png', 33 * MB)])
    expect(wrapper.findAll('[data-test="comment-draft-image"]')).toHaveLength(1)
    expect(wrapper.get('[data-test="comment-problem"]').text()).toBe('As imagens de um comentário somam no máximo 64 MB.')
    expect((wrapper.get('textarea').element as HTMLTextAreaElement).value).toBe('texto')
  })

  it('o envio leva as imagens em base64 com o tipo', async () => {
    const { wrapper, send } = mountBox()
    await attach(wrapper, [png('a.png')])
    await enter(wrapper)
    await flushPromises()
    const image = send.mock.calls[0]![0].images[0]!
    expect(image.mediaType).toBe('image/png')
    expect(image.url).toMatch(/^data:image\/png;base64,/)
  })
})
