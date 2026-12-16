import { describe, expect, it } from 'vitest'
import * as texts from '../textsSuggestions'

// The literals of the appendix `2026-12-16-orca-parte-4d-textos.md`, section 2.
describe('textsSuggestions (TX 2)', () => {
  it('título e dobra', () => {
    expect(texts.SUGGESTIONS_TITLE).toBe('Sugestões')
    expect(texts.SUGGESTIONS_FOLD).toBe('Recolher Sugestões')
    expect(texts.SUGGESTIONS_UNFOLD).toBe('Expandir Sugestões')
    expect(texts.SUGGESTIONS_NEW_COUNT).toBe('{count} novas')
    expect(texts.SUGGESTIONS_NEW_COUNT_ONE).toBe('1 nova')
  })

  it('passos do Look around e ponto de nova', () => {
    expect(texts.LOOK_STEPS_SHOW).toBe('Mostrar os passos do Look around')
    expect(texts.LOOK_STEPS_HIDE).toBe('Esconder os passos do Look around')
    expect(texts.SUGGESTION_UNSEEN).toBe('Nova')
  })

  it('ações da linha', () => {
    expect(texts.START).toBe('Começar')
    expect(texts.START_NAMED).toBe('Começar “{title}”')
    expect(texts.DISMISS).toBe('Dispensar')
    expect(texts.DISMISS_NAMED).toBe('Dispensar “{title}”')
  })

  it('falhas sem texto do backend', () => {
    expect(texts.START_FAILED).toBe('Essa sugestão não está mais na lista.')
    expect(texts.LOOK_NOW_FAILED).toBe('Não foi possível começar um Look around. Tente de novo.')
  })

  it('contador da barra lateral', () => {
    expect(texts.COUNT_LABEL).toBe('{count} sugestões novas · clique para ver')
    expect(texts.COUNT_LABEL_ONE).toBe('1 sugestão nova · clique para ver')
  })
})
