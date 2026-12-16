import { describe, expect, it } from 'vitest'
import { suggestionLinkLabel, suggestionsRevealRoute } from '../suggestionLink'

describe('suggestionLinkLabel (RA K 9.2)', () => {
  it('um PR do GitHub vira repo#número', () => {
    expect(suggestionLinkLabel('https://github.com/acme/loja/pull/12')).toBe('loja#12')
  })

  it('uma issue do GitHub vira repo#número', () => {
    expect(suggestionLinkLabel('https://github.com/acme/loja/issues/7')).toBe('loja#7')
  })

  it('o repositório do GitHub vira o nome dele', () => {
    expect(suggestionLinkLabel('https://github.com/acme/loja')).toBe('loja')
  })

  it('o www do GitHub não muda a regra', () => {
    expect(suggestionLinkLabel('https://www.github.com/acme/loja/pull/3')).toBe('loja#3')
  })

  it('outro endereço mostra o host sem www.', () => {
    expect(suggestionLinkLabel('https://www.exemplo.com.br/a/b?x=1')).toBe('exemplo.com.br')
    expect(suggestionLinkLabel('https://docs.exemplo.com/a')).toBe('docs.exemplo.com')
  })

  it('um texto que não é endereço fica como veio', () => {
    expect(suggestionLinkLabel('não é link')).toBe('não é link')
  })
})

describe('suggestionsRevealRoute', () => {
  it('é a página do bot com ?reveal=suggestions', () => {
    expect(suggestionsRevealRoute('b1')).toEqual({ name: 'bot', params: { id: 'b1' }, query: { reveal: 'suggestions' } })
  })
})
