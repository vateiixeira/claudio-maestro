import { describe, expect, it } from 'vitest'
import { joinParts, replacePart, splitParts } from '../textParts'

const TEXT = `Quem eu sou.

# Regras

- Fale **pouco**.
- Leia [o guia](docs/a.md).

## Tom

Direto.
\`\`\`md
# isto é código
\`\`\`

# Fim
`

describe('textParts', () => {
  it('corta nos títulos e guarda o que vem antes do primeiro', () => {
    const parts = splitParts(TEXT)
    expect(parts.map((p) => [p.level, p.title])).toEqual([[0, ''], [1, 'Regras'], [2, 'Tom'], [1, 'Fim']])
    expect(parts[0]!.preview).toBe('Quem eu sou.')
    expect(parts[1]!.preview).toBe('Fale pouco. Leia o guia.')
  })

  it('não corta no título que está dentro de um bloco de código', () => {
    expect(splitParts(TEXT)[2]!.source).toContain('# isto é código')
  })

  it.each([TEXT, '', 'uma linha', '\n\n# A\ntexto', '# A\r\ntexto\r\n# B', '# A\n\n\n'])('junta de volta exatamente o que recebeu: %j', (text) => {
    expect(joinParts(splitParts(text))).toBe(text)
  })

  it('troca só o trecho pedido', () => {
    const next = replacePart(TEXT, 2, '## Tom\n\nCalmo.')
    expect(next).toBe(TEXT.replace(/## Tom[\s\S]*?(?=\n\n# Fim)/, '## Tom\n\nCalmo.'))
    expect(splitParts(next).map((p) => p.title)).toEqual(['', 'Regras', 'Tom', 'Fim'])
  })

  it('apagar o texto de um trecho tira o trecho', () => {
    expect(splitParts(replacePart(TEXT, 2, '')).map((p) => p.title)).toEqual(['', 'Regras', 'Fim'])
  })
})
