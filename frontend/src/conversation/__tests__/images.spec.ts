import { describe, expect, it } from 'vitest'
import { COMMENT_IMAGE_LIMITS, MESSAGE_IMAGE_LIMITS, attachImages, imageProblem } from '../images'

function png(name = 'a.png', bytes = 3, type = 'image/png') {
  return new File([new Uint8Array(bytes).fill(65)], name, { type })
}
function sized(name: string, bytes: number) {
  const file = png(name)
  Object.defineProperty(file, 'size', { value: bytes })
  return file
}

describe('attachImages', () => {
  it('lê as imagens aceitas e não dá erro', async () => {
    const result = await attachImages([], [png('a.png'), png('b.webp', 3, 'image/webp')])
    expect(result.error).toBeNull()
    expect(result.added.map((i) => i.name)).toEqual(['a.png', 'b.webp'])
    expect(result.added[0]!.url).toMatch(/^data:image\/png;base64,/)
  })

  it('recusa formato e tamanho, mas aceita o resto', async () => {
    const result = await attachImages([], [png('doc.pdf', 3, 'application/pdf'), sized('grande.png', 5 * 1024 * 1024 + 1), png('ok.png')])
    expect(result.added.map((i) => i.name)).toEqual(['ok.png'])
    expect(result.error).toContain('doc.pdf')
    expect(result.error).toContain('5 MB')
  })

  it('respeita o limite de 10 imagens contando as já anexadas', async () => {
    const current = (await attachImages([], Array.from({ length: 8 }, (_, i) => png(`c${i}.png`)))).added
    const result = await attachImages(current, Array.from({ length: 4 }, (_, i) => png(`n${i}.png`)))
    expect(result.added).toHaveLength(2)
    expect(result.error).toContain('10 imagens')
  })

  it('respeita o limite de 30 MB somando as imagens', async () => {
    const result = await attachImages([], Array.from({ length: 7 }, (_, i) => sized(`g${i}.png`, 5 * 1024 * 1024)))
    expect(result.added).toHaveLength(6)
    expect(result.error).toContain('30 MB')
  })

  it('acrescenta as imagens aceitas à lista recebida', async () => {
    const current: Awaited<ReturnType<typeof attachImages>>['added'] = []
    const result = await attachImages(current, [png('a.png'), png('b.png')])
    expect(current).toEqual(result.added)
    expect(current).toHaveLength(2)
  })

  it('duas chamadas ao mesmo tempo nunca passam de 10 imagens', async () => {
    const current: Awaited<ReturnType<typeof attachImages>>['added'] = []
    const [a, b] = await Promise.all([
      attachImages(current, Array.from({ length: 6 }, (_, i) => png(`a${i}.png`))),
      attachImages(current, Array.from({ length: 6 }, (_, i) => png(`b${i}.png`))),
    ])
    expect(current).toHaveLength(10)
    expect(a.added.length + b.added.length).toBe(10)
    expect([a.error, b.error].filter(Boolean).join(' ')).toContain('10 imagens')
  })

  it('duas chamadas ao mesmo tempo nunca passam de 30 MB', async () => {
    const current: Awaited<ReturnType<typeof attachImages>>['added'] = []
    const batch = (tag: string) => Array.from({ length: 4 }, (_, i) => sized(`${tag}${i}.png`, 4 * 1024 * 1024))
    const [a, b] = await Promise.all([attachImages(current, batch('a')), attachImages(current, batch('b'))])
    expect(current.reduce((sum, i) => sum + i.size, 0)).toBeLessThanOrEqual(30 * 1024 * 1024)
    expect(current).toHaveLength(7)
    expect([a.error, b.error].filter(Boolean).join(' ')).toContain('30 MB')
  })
})

describe('limites de imagem: mensagem e comentário', () => {
  const MB = 1024 * 1024

  it('o padrão são os limites da mensagem', () => {
    expect(MESSAGE_IMAGE_LIMITS).toMatchObject({ maxCount: 10, maxBytes: 5 * MB, maxTotalBytes: 30 * MB })
    expect(COMMENT_IMAGE_LIMITS).toMatchObject({ maxCount: 20, maxBytes: 50 * MB, maxTotalBytes: 64 * MB })
  })

  it('uma imagem de 6 MB passa no comentário e não na mensagem', async () => {
    const big = sized('seis.png', 6 * MB)
    expect(imageProblem(big)).toContain('5 MB')
    expect(imageProblem(big, COMMENT_IMAGE_LIMITS)).toBeNull()
    const result = await attachImages([], [sized('seis.png', 6 * MB)], COMMENT_IMAGE_LIMITS)
    expect(result.added).toHaveLength(1)
    expect(result.error).toBeNull()
  })

  it('no comentário recusa a 21ª imagem e mantém as 20 que cabem', async () => {
    const current: Awaited<ReturnType<typeof attachImages>>['added'] = []
    const result = await attachImages(current, Array.from({ length: 21 }, (_, i) => png(`c${i}.png`)), COMMENT_IMAGE_LIMITS)
    expect(current).toHaveLength(20)
    expect(result.added).toHaveLength(20)
    expect(result.error).toBe('Até 20 imagens por comentário.')
  })

  it('no comentário recusa uma imagem de 51 MB e mantém a outra', async () => {
    const result = await attachImages([], [sized('enorme.png', 51 * MB), png('ok.png')], COMMENT_IMAGE_LIMITS)
    expect(result.added.map((i) => i.name)).toEqual(['ok.png'])
    expect(result.error).toContain('enorme.png')
    expect(result.error).toContain('50 MB')
  })

  it('no comentário recusa o que passa de 64 MB juntas e mantém o que cabe', async () => {
    const result = await attachImages([], [sized('a.png', 33 * MB), sized('b.png', 33 * MB), png('c.png')], COMMENT_IMAGE_LIMITS)
    expect(result.added.map((i) => i.name)).toEqual(['a.png'])
    expect(result.error).toBe('As imagens de um comentário somam no máximo 64 MB.')
  })

  it('as mensagens da mensagem continuam como eram', async () => {
    const result = await attachImages([], Array.from({ length: 11 }, (_, i) => png(`m${i}.png`)))
    expect(result.error).toBe('Até 10 imagens por mensagem.')
  })
})
