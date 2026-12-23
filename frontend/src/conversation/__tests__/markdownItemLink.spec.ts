import { describe, expect, it } from 'vitest'
import { renderMarkdown } from '../markdown'

function link(text: string): HTMLAnchorElement {
  const el = document.createElement('div')
  el.innerHTML = renderMarkdown(text)
  return el.querySelector('a')!
}

describe('links de item de bot', () => {
  it('item:<n> vira o endereço do item no app, na mesma aba', () => {
    const a = link('Falta responder [Busca lenta](item:2): posso?')
    expect(a.textContent).toBe('Busca lenta')
    expect(a.getAttribute('href')).toBe('/itens/2')
    expect(a.hasAttribute('data-item-link')).toBe(true)
    expect(a.hasAttribute('target')).toBe(false)
  })

  it('na página de leitura abre o app em outra aba', () => {
    const el = document.createElement('div')
    el.innerHTML = renderMarkdown('[Busca](item:2)', { sessionId: 's1', reader: true })
    const a = el.querySelector('a')!
    expect(a.getAttribute('href')).toBe('/itens/2')
    expect(a.getAttribute('target')).toBe('_blank')
    expect(a.hasAttribute('data-item-link')).toBe(false)
  })

  it('o que não é um número de item não vira link do app', () => {
    for (const href of ['item:abc', 'item:', 'item:2/../../x', 'item:-1']) {
      expect(link(`[x](${href})`)?.hasAttribute('data-item-link') ?? false, href).toBe(false)
    }
  })

  it('os outros links continuam abrindo fora', () => {
    const a = link('[site](https://exemplo.com/item:2)')
    expect(a.getAttribute('target')).toBe('_blank')
    expect(a.hasAttribute('data-item-link')).toBe(false)
  })
})
